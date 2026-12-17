#!/usr/bin/env python3
"""Reconcile full Prefill results and attribute effects by task ID and tensor."""
import argparse
from collections import Counter, defaultdict
import csv
from itertools import zip_longest
import json
from pathlib import Path
import re
from statistics import median
import struct

from campaign import accepted, digest, read, check_config, plan_files, source
from graph import read_tasks, require, Storage, lanes, schedule
from dataflow_plan import memory_views
from lifetimes import fences, verify_wo
from intervals import native
from report import stage_residency, interval_bounds, pressure


def rows(path):
    with path.open(newline='') as f:
        yield from csv.DictReader(f, skipinitialspace=True)


def table(path, records):
    if not records:
        return
    with path.open('x', newline='') as f:
        out = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for item in records for k in item)))
        out.writeheader()
        out.writerows(records)


def role(t, st):
    if t[3] == 8:
        return f'l{t[20]}.commit'
    name = st.name(t[6]).removeprefix('prefill.')
    if t[3] == 3 and '.head' in name:
        return name.split('.')[0] + '.join'
    if '.head' in name or re.fullmatch(r'l\d+\.h\d+\.[KV]', name):
        return name.split('.')[0] + '.' + name.split('.')[-1]
    return name


def times(path, tasks):
    # Both rows are emitted in the same retirement callback. Validate the
    # bijection using task ID, full timestamps and lane, never just a wave.
    result = [None] * len(tasks)
    for a, b in zip_longest(rows(path/'trace.csv.tasks.csv'), rows(path/'trace.csv')):
        require(a and b, 'Mismatched trace lengths')
        i = int(a['task'])
        t = tasks[i]
        require(result[i] is None and int(a['output_address']) == t[6] and int(a['operation']) == t[16]
                and int(a['worker']) == t[1] and int(a['kind']) == t[3] and int(b['wave']) == t[0],
                f'Task mismatch {i}')
        for col, other in [('worker', 'worker'), ('kind', 'kind'), ('mode', 'mode'),
                           ('dispatch_cycle', 'start_cycle'), ('retire_cycle', 'end_cycle'),
                           ('worker_start_cycle', 'worker_start_cycle'), ('worker_end_cycle', 'worker_end_cycle')]:
            require(a[col] == b[other], f'Unexpected trace join {i}, {col}')
        result[i] = {k: int(a[k]) for k in ('ready_cycle', 'dispatch_cycle', 'worker_start_cycle',
                     'worker_end_cycle', 'retire_cycle', 'lane_denials', 'cohort_denials', 'allocator_busy_denials')}
        result[i].update({k: int(b[k]) for k in ('hbm_read_bytes', 'hbm_write_bytes')})
        require(int(b['tu_group_max']) <= 64 and int(b['weight_slot_high_water']) <= 4 and
                b['tu_launch_mask'] == b['tu_completion_mask'], f'Incomplete GEMV {i}')
    require(all(result), 'Missing retirement')
    return result


def spans(path, ts, tasks, labels):
    stages = defaultdict(list)
    deps = schedule(path)
    last = {}
    blocked = Counter()
    for i, (t, label, row) in enumerate(zip(tasks, labels, ts, strict=True)):
        stages[label].append(i)
        # Estimate the exclusive lane wait from completed data predecessors.
        # A lane predecessor may itself be a data predecessor: only remove an
        # edge when there is no RAW access, KV fence or Softmax dependency.
        lane_deps = {last[t[1], lane] for lane in lanes(t) if (t[1], lane) in last}
        for lane in lanes(t):
            last[t[1], lane] = i
        require(lane_deps <= set(deps[i]), f'Missing lane {i}')
        explicit = set(deps[i]) - lane_deps
        for j in lane_deps:
            p = tasks[j]
            # Exact RAW computed below using the actual serialized views.
            if t[3] == p[3] == 4 and p[23] == t[23]:
                explicit.add(j)
            for v in memory_views(t)[0]:
                for w in memory_views(p)[1]:
                    # Compare byte rectangles in a common row pitch. Use an
                    # overestimate when the transposed pitch is ambiguous.
                    if overlaps(w, v):
                        explicit.add(j)
        done = max((ts[j]['retire_cycle'] for j in explicit), default=1)
        lane_done = max((ts[j]['retire_cycle'] for j in lane_deps), default=1)
        blocked[label] += max(0, min(lane_done, row['dispatch_cycle']) - done)
    output = []
    for label, ids in stages.items():
        start = min(ts[i]['dispatch_cycle'] for i in ids)
        end = max(ts[i]['retire_cycle'] for i in ids)
        output.append(dict(case=path.name, label=label, tasks=len(ids),
            workers=len({tasks[i][1] for i in ids}), begin=start, end=end, span=end-start,
            lane_wait_task_cycles=blocked[label], **{
                k: sum(ts[i][k] for i in ids) for k in ('hbm_read_bytes', 'hbm_write_bytes',
                'lane_denials', 'cohort_denials', 'allocator_busy_denials')}))
    return stages, output


def overlaps(v, w):
    def normal(x):
        a, n, m, rs, cs, e = x
        if rs == e and cs != e:
            n, m, rs, cs = m, n, cs, rs
        return a, n, m * e, rs
    a, r, width, pitch = normal(v)
    b, n, size, stride = normal(w)
    if a >= b + (n-1)*stride + size or b >= a + (r-1)*pitch + width:
        return False
    if pitch != stride:
        return True
    row, col = divmod(b-a, pitch)
    return (col < width and row < r and row+n > 0) or (col+size > pitch and row+1 < r and row+n+1 > 0)


def log_metrics(path):
    out = Counter()
    cores = set()
    kv = set()
    with (path/'sst.log').open() as stream:
        for line in stream:
            if not line.startswith(('GOLEM_LOCAL_GM_STATS ', '[HYBRID_RESIDENCY]',
                                    '[HYBRID_WEIGHT_SHARE]', '[KV_COMMIT]', '[PREFILL_A_WINDOW]')):
                continue
            f = {k: int(v) for k, v in re.findall(r'(\w+)=(\d+)', line)}
            if line.startswith('GOLEM_LOCAL_GM_STATS '):
                if f['core'] < 16:
                    cores.add(f['core'])
                    for k in ('gmem_local_read_bytes', 'gmem_local_write_bytes', 'gmem_local_queue_rejected',
                              'gmem_dma_landing_backpressure_retries', 'gmem_local_read_requests',
                              'gmem_local_write_requests'):
                        out[k] += f[k]
            elif line.startswith('[HYBRID_WEIGHT_SHARE]'):
                require(f['slots'] == 4 and f['released'] == 1, 'Unreleased shared weight')
                for k in ('gm_read', 'gm_write', 'hbm_bytes', 'requests'):
                    out['shared_'+k] += f[k]
            elif line.startswith('[HYBRID_RESIDENCY]'):
                out['resident_consumer_bytes'] = f['read_bytes']
                out['resident_written_bytes'] = f['write_bytes']
            elif line.startswith('[PREFILL_A_WINDOW]'):
                out['window_recycles'] += f['recycled']
            else:
                require(f['prefix_unchanged'] == 1 and (f['layer'], f['head']) not in kv, 'Bad KV commit')
                kv.add((f['layer'], f['head']))
    require(len(cores) == 16 and 'resident_consumer_bytes' in out, 'Missing GM evidence')
    out['commits'] = len(kv)
    for r in rows(path/'stats.csv'):
        if r['StatisticName'] == 'send_bit_count' and r['ComponentName'].startswith('rtr_'):
            bits = int(r['Sum.u64'])
            require(bits%8 == 0, 'Unexpected packet size')
            out['noc_endpoint_bytes' if r['StatisticSubId'] == 'port4'
                else 'noc_link_byte_hops'] += bits//8
    return out


def allocation(path, metrics, tasks, timing, cfg):
    mgr = list(rows(path/'trace.csv.ltcm.csv'))
    land = list(rows(path/'trace.csv.ltcm.csv.dma_landing.csv'))
    persistent = list(rows(path/'trace.csv.ltcm.csv.persistent.csv'))
    dma = [r for r in rows(path/'trace.csv.ltcm.csv.dma.csv') if r['mode'] == '0']
    for trace in (mgr, land, persistent, dma):
        require(len(trace) == 16 and {int(r['worker']) for r in trace} == set(range(16)), 'Missing worker')
    require(all(r['claimed_frames_end'] == '0' and r['allocations'] == r['closes'] and
                int(r['peak_frames']) <= 512 and int(r['peak_directory_entries']) <= 72 for r in mgr),
            'Unclosed or overcommitted LTCM')
    require(all(r['allocations'] == r['releases'] for r in land), 'Unclosed DMA')
    require(all(r['mapped_tiles'] == r['mapped_acks'] and int(r['mapped_bytes']) == 8192 * int(r['mapped_acks'])
                and r['bindings'] == r['resumed'] == '0' for r in persistent), 'Bad persistent path')
    def total(key, table=mgr):
        return sum(int(r[key]) for r in table)
    metrics.update(peak_pages=max(int(r['peak_frames']) for r in mgr),
                   peak_entries=max(int(r['peak_directory_entries']) for r in mgr),
                   allocated_pct=round(100*total('claimed_byte_cycles')/(total('cycles')*2097152), 5),
                   dma_idle_byte_cycles=4096*total('idle_page_cycles', land),
                   dma_pages=total('page_cycles', dma), dma_busy=total('busy_cycles', dma),
                   allocator_capacity_denials=total('capacity_misses'),
                   allocator_directory_denials=total('directory_misses'),
                   allocator_segment_denials=total('segment_misses'),
                   **{k:total(k) for k in ('borrowed_byte_cycles', 'translations', 'translation_backpressure',
                      'allocator_busy_cycles', 'allocations', 'allocation_backpressure')},
                   **{k:total(k, persistent) for k in ('read_spans', 'write_spans', 'mapped_tiles',
                      'issue_slot_cycles', 'full_cycles')})
    require(metrics['mapped_tiles'] == 0 or cfg.get('persistent_weights') in (1,2), 'Unexpected weight path')
    claims, rejected = pressure(path, metrics)
    claimed = {(int(r['worker']), int(r['task'])):r for r in claims}
    checks = [r for r in rows(path/'trace.csv.window_checks.csv') if r['early'] == '1']
    granted, attempts = set(), set()
    for r in rows(path/'trace.csv.admission.csv'):
        if r['event'] != 'reserve':
            continue
        if r['path'] == 'peer_a_early':
            key = (r['task'], r['cycle'])
            attempts.add(key)
            if r['result'] == 'granted':
                granted.add(key)
                require(int(r['grant_cycle']) > int(r['cycle']) and r['requests'] == '6:262144',
                        'Invalid early window')
        if r['path'] == 'peer_activation' and r['progress_mode'] == 'protect' and r['result'] == 'granted':
            require(int(r['page_headroom']) >= 1 and int(r['directory_headroom']) >= 1 and
                    r['progress_requests'] == '2:458752', 'Down progress headroom missing')
        if r['result'] == 'granted' and r['requests']:
            handles = r['handles'].split('|')
            requested = r['requests'].split('|')
            require(len(handles) == len(requested) and all(int(h) for h in handles),
                    'Partial reservation')
            for req in requested:
                kind = int(req.split(':')[0])
                if kind >= 8:
                    require(kind in (9, 10, 15) and tasks[int(r['task'])][3] == 1, 'Illegal C loan')
    eligible = set()
    for r in checks:
        require((r['required_pages'], r['required_entries']) == ('80', '17') and
                int(r['free_pages']) + int(r['protected_free_pages']) + int(r['occupied_frames']) == 512,
                'Budget mismatch')
        if int(r['free_pages']) >= 80 and int(r['free_entries']) >= 17:
            eligible.add((r['producer'], r['cycle']))
    require(eligible == attempts, 'Allocator submissions disagree with precheck')
    metrics.update(early_checks=len(checks), early_grants=len(granted), early_precheck_failed=len(checks)-len(eligible))
    seen = set()
    for r in rows(path/'trace.csv.ltcm.csv.peer_tiles.csv'):
        worker, task, kt = (int(r[k]) for k in ('worker', 'task', 'kt'))
        key = worker, task, kt
        write, last, close = (int(r[k]) for k in ('write_ack_cycle', 'last_read_ack_cycle', 'close_cycle'))
        require(key not in seen and 0 < write <= last <= close <= timing[task]['retire_cycle'],
                f'Down ACK mismatch {key}')
        seen.add(key)
        if (worker, task) in claimed:
            require(write >= claimed[worker, task]['protect'], 'A tile written before C protection')
    expected = set()
    must_protect = set()
    for p in rows(path/'trace.csv.ltcm.csv.peer.csv'):
        if p['state'] != 'ltcm':
            continue
        require(int(p['grant_cycle']) <= int(p['first_source_read_cycle']) <= int(p['last_write_ack_cycle']),
                'Bad A admission')
        for value in (p['reader0'], p['reader1']):
            if not value:
                continue
            task = int(value)
            worker = tasks[task][1]
            expected.update((worker, task, k) for k in range(tasks[task][9]//64))
            if not p['reader1']:
                must_protect.add((worker, task))
    require(seen == expected and set(claimed) == must_protect, 'Missing Down tiles or C claims')
    metrics['verified_down_tiles'] = len(seen)
    metrics['C_protected_byte_cycles'] = sum(458752*(r['claim']-r['protect']) for r in claims)
    return claims, rejected


def validate_layout(path, reference, manifest, tasks, st):
    cfg = manifest['config']
    orig = read(reference / 'manifest.json')
    require([r['name'] for r in orig['checks']] == [r['name'] for r in manifest['checks']] and
            orig['tokens'] == manifest['tokens'] and orig['cache'] == manifest['cache'], 'Changed oracle set')
    if not (path/'golden.bin').samefile(reference/'golden.bin'):
        import numpy as np
        with (reference/'golden.bin').open('rb') as old, (path/'golden.bin').open('rb') as new:
            cursor = 0
            for s in orig['checks']:
                if not s['name'].startswith('prefill.') or not s['name'].endswith(('.gate', '.up', '.qr')):
                    continue
                if st.by_name[s['name']] == s:
                    continue
                n = s['address'] - cursor
                while n:
                    size = min(n, 4 << 20)
                    require(old.read(size) == new.read(size), 'Unrelated oracle bytes changed')
                    n -= size
                size = s['rows'] * s['rs']
                a = np.frombuffer(old.read(size), dtype='<u2')
                b = np.frombuffer(new.read(size), dtype='<u2')
                if s['name'].endswith('.qr'):
                    a = a.reshape(cfg['prompt'], cfg['heads'], 64)
                    b = b.reshape(cfg['heads'], cfg['prompt'], 64).transpose(1, 0, 2)
                else:
                    a = a.reshape(-1,64,16,512)
                    b = b.reshape(-1,16,64,512).transpose(0, 2, 1, 3)
                require(np.array_equal(a, b), 'Inverse layout')
                cursor = s['address'] + size
            require(old.read() == new.read(), 'Changed tail')
    with (path / 'program.bin').open('rb') as left, (reference / 'program.bin').open('rb') as right:
        a, b = (struct.unpack('<4Q', f.read(32)) for f in (left, right))
        require(a[:2] == b[:2] and a[3] == b[3], 'Input shape changed')
        if not (path / 'program.bin').samefile(reference / 'program.bin'):
            n = a[3]
            while n:
                size = min(n, 4 << 20)
                require(left.read(size) == right.read(size), 'Changed HBM initialization')
                n -= size
    aliases = manifest.get('validation_views', {})
    if not aliases:
        return
    expected = {}
    for r in read(path / 'attention_tiles.json'):
        row, head, layer, tile = r['row'], r['head'], r['layer'], r['writer']
        dest = st.by_name[f'prefill.l{layer}.attention']
        base = dest['address'] + 2*head*cfg['dim']
        name = f'prefill.l{layer}.head{head}'
        pitch = 2*cfg['hidden']
        expected[name] = dict(address=base, rs=pitch, cs=2)
        addr = base + row*pitch
        inline = 'inline' in cfg['static_prefill'].split('+')
        if inline:
            expected[name+f'.q{row}.k{row//64}.out'] = dict(address=addr, rs=pitch, cs=2)
        t = tasks[tile]
        require(t[6] == addr and t[14:16] == [pitch,2] and t[7:9] == [min(64,cfg['prompt']-row),64]
                and (t[3], t[16]) == ((2,3) if inline else (3,0)), 'Wrong Attention destination')
    require(expected == aliases, 'Unproven oracle aliases')


def analyze(path, *, l1=False, graph_root=None, control=None):
    complete = read(path / 'complete.json')
    shape, policy = complete['case'].split(':')
    reference = (graph_root or path.parent.parent)/'graphs'/shape if l1 else source(shape, 'direct')
    m = read(path/'manifest.json')
    cfg = m['config']
    check_config(cfg, layers=1 if l1 else 2)
    require(accepted(path), 'Incomplete validation')
    require({p.name:digest(p) for p in plan_files(path)} == complete['plans'], 'Stale plan')
    network = (control or path.with_name(shape+'-wave')) if l1 else reference
    require(read(path/'resolved_network.json') == read(network/'resolved_network.json'), 'Network drift')
    node_files = list(path.glob('hbm_*_node*.bin'))
    if len(node_files) == 8:
        require(all(f.stat().st_size == (cfg['hbm_node_mib'] << 20) for f in node_files), 'HBM size')
    else:
        inventory = path.parent.parent/'inventory'/(path.name+'.json')
        require(not node_files and inventory.is_file(), 'Missing or partial HBM images')
        backed = read(inventory)
        require(digest(path/'output.bin') == backed['out']['sha256'], 'Missing exact collected HBM output')
        require(all(len(backed[k]['nodes']) == 4 for k in ('init','out')), 'Incomplete node inventory')
        stored = read(path/'provenance.json')['sha256']
        require([v for k,v in stored.items() if k.endswith('/program.bin')] == [digest(path/'program.bin')],
                'Unverified initialization image')
    _, tasks = read_tasks(path/'program.bin')
    st = Storage(m['checks'])
    validate_layout(path, reference, m, tasks, st)
    perf = read(path / 'performance.json')
    validation = read(path / 'validation.json')
    metrics = dict(case=path.name, shape=shape, policy=policy, ttft=perf['ttft_cycles'],
                   tensors=validation['bitwise_tensors'], tasks=len(tasks), token=m['tokens'][0],
                   tu_pct=round(read(path/'tu_utilization.json')['phases']['prefill']['compute_utilization_percent'],5),
                   sim_wall_s=read(path/'host_timing.json')['simulation'])
    metrics.update({k: perf['prefill'][k] for k in ('hbm_read_bytes', 'hbm_write_bytes', 'worker_service_sum_cycles',
                                                   'dispatch_reply_sum_cycles')})
    metrics['hbm_bytes'] = metrics['hbm_read_bytes'] + metrics['hbm_write_bytes']
    metrics.update(log_metrics(path))
    metrics.update(native(path))
    require(metrics['commits'] == cfg['layers'] * cfg['kv_heads'], 'KV commit count')
    ts = times(path, tasks)
    metrics.update(fences(path, tasks, ts))
    metrics.update(verify_wo(path, tasks, st, ts))
    labels = [role(t, st) for t in tasks]
    stages, operators = spans(path, ts, tasks, labels)
    require(len(ts) == perf['prefill']['tasks'] == m['tasks'] and
            all(sum(r[k] for r in ts) == metrics[k] for k in ('hbm_read_bytes', 'hbm_write_bytes')),
            'Task traffic sum')
    claims, rejects = allocation(path, metrics, tasks, ts, cfg)
    marks = {'prefill.' + r['label']:r['end'] for r in operators}
    bounds = interval_bounds(marks, metrics['ttft'], layers=cfg['layers'])
    occupancy = stage_residency(path, bounds)
    intervals = [dict(case=path.name, stage=name, begin=a, end=b, cycles=b-a, **occupancy[name])
                 for name, a, b in bounds]
    metrics['published_pct'] = round(sum((b-a)*occupancy[k]['published_residency_percent']
                                         for k,a,b in bounds) / metrics['ttft'], 5)
    metrics['ready_wait'] = sum(max(0,r['dispatch_cycle']-max(1,r['ready_cycle'])) for r in ts)
    metrics['lane_wait_estimate'] = sum(r['lane_wait_task_cycles'] for r in operators)
    metrics['dispatch_descriptor_B'] = len(tasks)*320
    metrics['completion_id_B'] = 8*sum(t[3] in (2,4) for t in tasks)
    lm_finish = defaultdict(int)
    for i in stages['logits']:
        lm_finish[tasks[i][1]] = max(lm_finish[tasks[i][1]], ts[i]['retire_cycle'])
    metrics['lm_skew'] = max(lm_finish.values()) - min(lm_finish.values())
    metrics['last_norm'] = ts[max(stages['finalnorm'], key=lambda i: tasks[i][6])]['retire_cycle']
    metrics['lm_start'] = min(ts[i]['dispatch_cycle'] for i in stages['logits'])
    for layer in range(cfg['layers']):
        prefix = f'l{layer}.'
        attn = stages[prefix+'attention']
        wo = stages[prefix+'wo']
        metrics[prefix+'first_qk'] = min(ts[i]['dispatch_cycle'] for i in stages[prefix+'score'])
        metrics[prefix+'attn_workers'] = len({tasks[i][1] for i in attn})
        metrics[prefix+'wo_start'] = min(ts[i]['dispatch_cycle'] for i in wo)
        metrics[prefix+'matrix_end'] = max(ts[i]['retire_cycle'] for i in attn)
        metrics[prefix+'wo_end'] = max(ts[i]['retire_cycle'] for i in wo)
    lifecycle = []
    writes = {int(r['task']) for r in rows(path/'trace.csv.hbm_writes.csv')}
    pairs = defaultdict(list)
    for i, t in enumerate(tasks):
        if labels[i].split('.')[-1] in ('gate', 'up'):
            # Index by the actual SwiGLU output coordinates via its inputs.
            pairs[st.name(t[6]), t[6]].append(i)
    members = defaultdict(list)
    for i, t in enumerate(tasks):
        if t[3] == 2 and t[16] == 6 and t[7:9] == [16,512]:
            base, col = divmod(t[6] - st.find(t[6])['address'], t[14])
            members[labels[i], base//64, col//1024].append(i)
    for (key, band, col), users in sorted(members.items()):
        t = tasks[min(users, key=lambda i: tasks[i][6])]
        producers = [pairs[st.name(addr), addr] for addr in t[4:6]]
        require(len(users) == 4 and all(len(x) == 1 for x in producers), 'Bad FFN join')
        gate, up = (x[0] for x in producers)
        ready = max(ts[i]['retire_cycle'] for i in (gate, up))
        dispatch = min(ts[i]['dispatch_cycle'] for i in users)
        last = max(ts[i]['retire_cycle'] for i in users)
        require(ready <= dispatch <= last, 'SwiGLU before inputs')
        lifecycle.append(dict(case=path.name, tensor=key, band=band, pair=col+1,
                         worker=t[1], gate=gate, up=up, ready=ready, dispatch=dispatch, last_ack=last,
                         wait=dispatch-ready, hold=last-ready, spills=sum(i in writes for i in (gate,up))))
    metrics['gate_up_hbm_tasks'] = sum(i in writes for p in pairs.values() for i in p)
    metrics['full_local_pairs'] = sum(not r['spills'] for r in lifecycle)
    for parity in (0,1):
        wait = [r['wait'] for r in lifecycle if r['worker']%2 == parity and r['pair'] == 5 and r['tensor']=='l0.swiglu']
        metrics[f'fifth_delay_{parity}'] = median(wait) if wait else None
    return dict(summary=[metrics], claims=claims, rejections=rejects, operators=operators,
                stages=intervals, lifetimes=lifecycle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('--cases', nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    tables = defaultdict(list)
    libs = None
    paths = sorted((args.workspace/'runs').glob('*/complete.json'))
    if args.cases:
        paths = [p for p in paths if p.parent.name in args.cases]
        require(len(paths) == len(set(args.cases)), 'Missing requested cases')
    require(paths, 'No completed cases')
    for marker in paths:
        current = read(marker)['libraries']
        if libs is None:
            libs = current
        require(current == libs, 'Mismatched libraries')
        result = analyze(marker.parent)
        for key, value in result.items():
            tables[key].extend(value)
        m = result['summary'][0]
        print(m['case'], m['ttft'], m['dma_pages'], m['tensors'], flush=True)
    for name, values in tables.items():
        table(args.output / f'{name}.csv', values)
    (args.output / 'libraries.json').write_text(json.dumps(libs, indent=2)+'\n')


if __name__ == '__main__':
    main()
