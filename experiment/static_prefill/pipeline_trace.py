"""Attribute L1 steady-state intervals and LM output waits to measured events."""
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import re

from audit import rows, role, table
from campaign import read
from graph import require
from group_timing import read_case
from metrics import projection_trace_mode, tu_timing, validate_tu_interval
from sst_log import open_sst_log
from tu_analysis import MAC

FIELDS = re.compile(rb'(\w+)=(\d+)')


def values(line):
    return {k.decode():int(v) for k,v in FIELDS.findall(line)}


def native_projection(path, first, group_size):
    config = read(path / 'manifest.json')['config']
    tpc = read(path / 'performance.json')['ticks_per_cycle']
    mode = projection_trace_mode(config)
    native = defaultdict(list)
    with open_sst_log(path, binary=True) as stream:
        for line in stream:
            if not line.startswith(b'[RESOURCE_INTERVAL] domain=array resource=compute '):
                continue
            worker, start, done, count = map(int, MAC.search(line).groups())
            if count != group_size or start < first*tpc:
                continue
            fields = dict(re.findall(r'(\w+)=([^\s]+)', line.decode()))
            if fields.get('compute_mode', mode) != mode:
                continue
            require(start % tpc == 0 and done % tpc == 0, 'Invalid native Projection ticks')
            validate_tu_interval(fields, config, tpc)
            native[worker].append((start//tpc, done//tpc))
    for seq in native.values():
        seq.sort()
    return native


def logits(path, tasks, storage, trace):
    """Split LM into exact non-overlapping per-worker portions, not booked as TTFT savings."""
    jobs = [i for i,t in enumerate(tasks) if t[31] and storage.name(t[6]) == 'prefill.logits']
    writers = defaultdict(list)
    first = min(trace[i]['worker_start_cycle'] for i in jobs)
    write_trace = path / 'trace.csv.hbm_writes.csv'
    if write_trace.exists():
        for row in rows(write_trace):
            writers[int(row['task'])].append(row)
    native = native_projection(path, first, 1)
    data = []
    previous = {}
    indices = Counter()
    for i in jobs:
        t, r = tasks[i], trace[i]
        w = t[1]
        tiles = t[8]//64
        require(t[7] == 1 and t[8] % 64 == t[9] % 64 == 0 and t[31] == 5 and t[38] == 1,
                'Expected packed streaming LM GEMV')
        begin, end = r['worker_start_cycle'], r['worker_end_cycle']
        seq = native[w]
        intervals = seq[bisect_left(seq, (begin,)):bisect_left(seq, (end,))]
        times = [start for start, _ in intervals]
        last_done = intervals[-1][1] if intervals else None
        require(len(times) == tiles*t[9]//64, f'Wrong LM MAC count {i}')
        require(last_done <= end, 'LM worker completed before its last MAC')
        # Some shapes retain the argmax owner's logits locally.
        write = writers[i]
        issue = None
        if write:
            require(len(write) == 1 and int(write[0]['bytes']) == 2*t[8]
                    and int(write[0]['address']) == t[6], 'Unexpected output write')
            issue = int(write[0]['cycle'])
            require(last_done <= issue <= end, 'Invalid write interval')
        prior = previous.get(w)
        if prior is not None:
            require(prior <= r['dispatch_cycle'], 'LM waves overlap on same TE')
        indices[w] += 1
        data.append(dict(case=path.name, task=i, worker=w, wave=indices[w], tiles=tiles,
            output=t[6], weight=t[5], bytes=2*t[8], launches=len(times),
            dispatch=r['dispatch_cycle'], worker_start=begin, first_mac=times[0],
            last_mac_done=last_done, write_request=issue, worker_end=end,
            retire=r['retire_cycle'], pre_mac=times[0]-begin, mac_span=last_done-times[0],
            max_start_gap=max((b-a for a,b in zip(times,times[1:])), default=0),
            write_to_end=end-issue if issue is not None else None,
            end_after_mac=end-last_done, return_cycles=r['retire_cycle']-end,
            after_previous=r['dispatch_cycle']-prior if prior is not None else None))
        previous[w] = r['retire_cycle']
    return data


def lm_metrics(data, perf):
    workers = defaultdict(list)
    for r in data:
        workers[r['worker']].append(r)
    first = min(r['dispatch'] for r in data)
    prior = first - perf['request_start_cycle']
    last = max(data, key=lambda r:r['retire'])
    span = last['retire']-first
    suffix = perf['token_ready_cycles'][0]-last['retire']
    require(prior + span + suffix == perf['ttft_cycles'], 'TTFT does not close')
    out = dict(pre_lm=prior, lm_span=span, post_lm=suffix, lm_last_worker=last['worker'])
    critical = workers[last['worker']]
    for k, j in enumerate(critical, 1):
        batch = [r for r in data if r['wave']==k]
        key = f'lm{k}_'
        out.update({key+'last_mac':max(r['last_mac_done'] for r in batch),
                    key+'max_write':max((r['write_to_end'] for r in batch
                                         if r['write_to_end'] is not None), default=None),
                    key+'first_retire':min(r['retire'] for r in batch),
                    key+'last_retire':max(r['retire'] for r in batch),
                    key+'critical_mac_span':j['mac_span'],
                    key+'critical_out':j['end_after_mac']})
    m = sum(r['mac_span'] for r in critical)
    o = sum(r['end_after_mac'] for r in critical)
    out.update(critical_mac=m, critical_output=o, critical_other=span-m-o)
    return out


def ff_flow(path, tasks, storage):
    """Validate disjoint state-machine phase counts and acquisition subcounters."""
    flows, waits = {}, {}
    hbm = []
    with open_sst_log(path, binary=True) as stream:
        for line in stream:
            if line.startswith(b'[GEMM_WINDOW_FLOW]'):
                v = values(line)
                flows[v['epoch']] = v
            elif line.startswith(b'[GEMM_WAIT_DIAG]'):
                v = values(line)
                waits[v['task']] = v
            elif line.startswith(b'RAMULATOR2_BACKEND_SUMMARY '):
                v = values(line)
                require(v['pending'] == 0, 'HBM queue not empty')
                hbm.append(dict(case=path.name, **{k:v[k] for k in
                    ('node','read_count','write_count','read_bytes','write_bytes',
                     'dependency_read_blocked','dependency_write_blocked','pending')}))
    require(len(hbm) == len({r['node'] for r in hbm}) == 4, 'Missing HBM node')
    buckets = defaultdict(Counter)
    for i,t in enumerate(tasks):
        if t[3] != 1 or t[31]:
            continue
        label = role(t, storage)
        f, w = flows[i], waits[i]
        require(f['core'] == w['core'] == t[1], 'GEMM ownership')
        phases = {k:v for k,v in f.items() if k.startswith('phase_')}
        acq = {k:v for k,v in w.items() if k.startswith('acquire_')}
        matrix = {k:v for k,v in w.items() if k.startswith('matrix_')}
        require(sum(phases.values()) == f['active_cycles'] and sum(acq.values()) == f['phase_acquire']
                and sum(matrix.values()) == f['phase_matrix'], f'GEMM counters do not close {i}')
        counter = buckets[label]
        counter.update(dict(tasks=1, active=f['active_cycles'], **phases, **acq, **matrix))
        counter.update({k:f[k] for k in ('wait_a','wait_b_dma','wait_b_gm','wait_output',
                                         'wait_array','output_pending','output_compute_overlap')})
    return [dict(case=path.name, label=label, **counter) for label,counter in buckets.items()], hbm


def down(path):
    """Find native split-group launches for every K tile of on-chip peer Down."""
    tasks, storage, trace = read_case(path)
    jobs = {i:t for i,t in enumerate(tasks) if t[3] == 1 and role(t,storage)=='l0.down'}
    peer = path / 'trace.csv.ltcm.csv.peer.csv'
    if peer.exists():
        readers = {int(r[key]) for r in rows(peer) if r['state'] == 'ltcm'
                   for key in ('reader0', 'reader1') if r[key]}
        require(readers <= set(jobs), 'Expected peer Down readers')
        jobs = {i: jobs[i] for i in readers}
    require(jobs, 'No on-chip peer Down jobs')
    earliest = min(trace[i]['worker_start_cycle'] for i in jobs)
    macs = native_projection(path, earliest, 32)
    mode = projection_trace_mode(read(path / 'manifest.json')['config'])
    tpc = read(path / 'performance.json')['ticks_per_cycle']
    _, full_mac_cycles = tu_timing(mode, 64)
    operands = defaultdict(list)
    ports = defaultdict(Counter)
    with open_sst_log(path, binary=True) as stream:
        for line in stream:
            if line.startswith(b'[PREFILL_DOWN_OPERANDS]'):
                d = values(line)
                operands[d['task']].append(d)
            elif line.startswith(b'[PREFILL_DOWN_GM_READ]'):
                d = values(line)
                kind = 'b' if b' role=b ' in line else 'c'
                wait, service = d['start_tick']-d['submit_tick'], d['done_tick']-d['start_tick']
                require(wait >= 0 and service > 0 and wait % tpc == service % tpc == 0,
                        'Invalid GM stamps')
                ports[kind].update(requests=1, bytes=d['bytes'], wait=wait//tpc,
                                   service=service//tpc)
    require(set(jobs) == set(operands), 'Missing Down trace')
    results = defaultdict(Counter)
    events = []
    for i,t in jobs.items():
        w = t[1]
        first, end = (trace[i][k+'_cycle'] for k in ('worker_start','worker_end'))
        launches = [(start, done) for start, done in macs[w] if first <= start < end]
        seq = sorted(operands[i], key=lambda d:d['launch'])
        require(len(launches) == 2*len(seq) == 2*(t[8]//64)*(t[9]//64)
                and len({(d['nt'],d['kt']) for d in seq}) == len(seq), 'Incomplete Down')
        for j,d in enumerate(seq):
            (start, first_done), (second, _) = launches[2*j:2*j+2]
            require(d['worker']==w and d['launch']+1 == start and second>start and
                    d['a_write'] <= d['a_read'] <= start and
                    d['b_issue'] <= d['b_write'] <= d['b_read'] <= start, 'Operand mismatch')
            if not j:
                continue
            prev, prev_first_done = launches[2*j-2]
            _, close = launches[2*j-1]
            k = d['kt']
            if k % 32:
                require(k == seq[j-1]['kt']+1 and d['nt']==seq[j-1]['nt'], 'Unexpected K order')
                kind = 'inside'
            else:
                kind = 'k_switch' if k//32 != seq[j-1]['kt']//32 else 'n_switch'
                require(d['prev_mac_done'] == close and close <= d['demand'], 'Window predecessor')
            if mode == 'projection_fp16':
                # Bound B readiness after observed same-group completion, demand and A read.
                # The residual includes subsequent programming and scheduling.
                baseline = prev
                frontier = max(prev_first_done, d['demand'], d['a_read'])
                b_gap = max(0, d['b_read'] - frontier)
                exposed_write = max(0, d['b_write'] - frontier)
            else:
                # Historical split-32 programming and ACK calibration.
                baseline = prev + full_mac_cycles + 61
                frontier = max(baseline, d['demand'] + 61)
                b_gap = max(0, d['b_read'] + 62 - frontier)
                exposed_write = max(0, d['b_write'] + 62 - frontier)
            other = start - frontier - b_gap
            require(other >= 0, 'Negative residual, split schedule changed')
            row = dict(task=i, worker=w, nt=d['nt'], kt=k, kind=kind,
                       start_interval=start-prev, idle=max(0, start-close),
                       until_demand=max(0, d['demand']-close),
                       b_before_local=exposed_write, b_local_and_queue=b_gap-exposed_write,
                       b_exposed=b_gap, residual=other, late_b=int(b_gap > 0),
                       late_a_raw=int(d['a_read']>d['demand']), b_later=int(d['b_read']>=d['a_read']),
                       wait_after_demand=start-d['demand'], extra_before_b=frontier-baseline,
                       simultaneous=int(second < first_done), write_a_slack=d['demand']-d['a_write'])
            require(row['start_interval'] == baseline-prev + row['extra_before_b'] + b_gap + other,
                    'Unaccounted interval')
            bucket = results[kind]
            bucket.update({key:value for key,value in row.items() if key not in
                           ('task','worker','nt','kt','kind')})
            bucket['count'] += 1
            if kind != 'inside' or b_gap or other:
                events.append(dict(case=path.name, **row))
    return dict(down_summary=[dict(case=path.name, kind=k, **v) for k,v in results.items()],
                down_ports=[dict(case=path.name, role=k, **v) for k,v in ports.items()],
                down_events=events)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('runs', type=Path, nargs='+')
    args = parser.parse_args()
    data = defaultdict(list)
    for p in args.runs:
        for name, part in down(p).items():
            data[name].extend(part)
    args.out.mkdir(parents=True)
    for name, part in data.items():
        table(args.out/(name+'.csv'), part)
