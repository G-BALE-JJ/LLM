"""Correlate LM HBM writes with every GM fragment and 32-byte backend request."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

from audit import table
from campaign import read, write
from graph import require
from group_timing import read_case
from lm_trace import verify_observation
from matched_l1 import OVERLAP
from pipeline_trace import logits, values

PAGE = 4096


def logical(node, local):
    page, offset = divmod(local, PAGE)
    return (4*page+node)*PAGE+offset


def match(source, target):
    control = verify_observation(source, target)
    jobs = logits(source, *read_case(source))
    arch = read(target / 'resolved_network.json')
    require(arch['ticks_per_cycle'] == 1000 and arch['hbm_nodes'] == 4, 'Wrong network')
    owner = {}
    for r in jobs:
        if r['write_request'] is None:
            continue
        require(r['output'] % 32 == 0 and r['bytes'] % 32 == 0, 'Unaligned LM transaction')
        for addr in range(r['output'], r['output']+r['bytes'], 32):
            require(addr not in owner, 'Aliased LM write')
            owner[addr] = r['task']
    gm = defaultdict(list)
    writes, admissions = {}, {}
    read_bins = Counter()
    with (target / 'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[RESOURCE_INTERVAL] domain=gm resource=dma_write_transport '):
                f = values(line)
                node, local = divmod(f['address'], arch['hbm_node_bytes'])
                addr = logical(node, local)
                if addr not in owner:
                    continue
                require((local%PAGE)+f['bytes'] <= PAGE and f['bytes']%32 == 0, 'Bad GM span')
                gm[owner[addr]].append(dict(f, logical=addr, node=node))
            elif line.startswith(b'[RESOURCE_INTERVAL] domain=hbm '):
                if b' resource=dram_read ' in line:
                    # These are windowed completions. Only use the sample for
                    # observed concurrency; never infer full bandwidth.
                    f = values(line)
                    for k, (a,b) in enumerate(control['trace_windows']):
                        if a*1000 <= f['start_tick'] < b*1000:
                            read_bins[k,f['core']] += f['bytes']
                            break
                    continue
                if b' client=1 ' not in line:
                    continue
                f = values(line)
                addr = logical(f['core'], f['address'])
                if addr not in owner:
                    continue
                require(f['bytes']==32, 'Unexpected backend width')
                if b' resource=backend_admission ' in line:
                    slot = admissions
                else:
                    require(b' resource=dram_write ' in line, 'No first command stamp')
                    slot = writes
                require(addr not in slot, 'Duplicate logits write')
                slot[addr] = f
    require(len(owner) == len(admissions) == len(writes), 'Missing LM transactions in sampled windows')
    summary, fragments = [], []
    for r in jobs:
        if r['write_request'] is None:
            continue
        task = r['task']
        spans = sorted(gm[task], key=lambda x:x['logical'])
        cursor = r['output']
        for f in spans:
            require(f['core'] == r['worker'] and cursor == f['logical'], 'Noncontiguous GM trace')
            cursor += f['bytes']
            seq = []
            for addr in range(f['logical'], cursor, 32):
                a,w = admissions[addr],writes[addr]
                require(w['request']==a['request'] and
                        f['start_tick'] <= a['submit_tick'] <= a['done_tick'] == w['submit_tick']
                        <= w['start_tick'] <= w['done_tick'] <= f['done_tick'], 'Causality mismatch')
                seq.append(w)
            last = max(seq, key=lambda x:x['done_tick'])
            latest_admission = admissions[logical(last['core'],last['address'])]
            fragments.append(dict(case=target.name, task=task, worker=f['core'], wave=r['wave'],
                logical=f['logical'], node=f['node'], bytes=f['bytes'], requests=len(seq),
                gm_submit=f['submit_tick']/1000, send=f['start_tick']/1000,
                last_request=last['request'], attempt=latest_admission['submit_tick']/1000,
                admitted=last['submit_tick']/1000, first_command=last['start_tick']/1000,
                backend_done=last['done_tick']/1000, gm_done=f['done_tick']/1000,
                max_to_first=max(w['start_tick']-w['submit_tick'] for w in seq)/1000))
        require(cursor == r['output']+r['bytes'], 'Incomplete GM trace')
        tail = max((f for f in fragments if f['task']==task),key=lambda f:f['gm_done'])
        require(r['write_request'] <= tail['gm_submit'] <= tail['gm_done'] <= r['worker_end'],
                'Invalid task interval')
        chain = (r['write_request'], tail['gm_submit'], tail['send'], tail['attempt'],
                 tail['admitted'], tail['first_command'], tail['backend_done'],
                 tail['gm_done'], r['worker_end'])
        labels = ('before_gm','gm_queue','send_to_last_attempt','admission','to_first_command',
                  'command_to_backend_done','to_gm_reply','to_worker_end')
        costs = {k:round(b-a,3) for k,a,b in zip(labels,chain,chain[1:])}
        require(abs(sum(costs.values())-r['write_to_end']) < 1e-5, 'Interval accounting')
        summary.append(dict(case=target.name, task=task, worker=r['worker'], wave=r['wave'],
            write_request=r['write_request'], worker_end=r['worker_end'], total=r['write_to_end'],
            fragments=len(spans), node=tail['node'], last_request=tail['last_request'], **costs))
    windows = [dict(case=target.name, start=a, end=b, node=n, read_first_command_bytes=read_bins[k,n])
               for k,(a,b) in enumerate(control['trace_windows']) for n in range(4)]
    return control, summary, fragments, windows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--overlap', type=Path, default=OVERLAP)
    args = parser.parse_args()
    cases = sorted((args.work/'runs').iterdir())
    require(cases, 'Missing traces')
    controls = {}
    tables = defaultdict(list)
    for p in cases:
        control, summary, fragments, windows = match(args.overlap/'runs'/p.name, p)
        controls[p.name] = control
        tables['lm_write'].extend(summary)
        tables['fragments'].extend(fragments)
        tables['sampled_reads'].extend(windows)
        print(p.name, len(fragments), sum(r['requests'] for r in fragments),
              max(summary,key=lambda r:r['total']), flush=True)
    args.out.mkdir(parents=True)
    write(args.out/'checks.json',controls)
    for name, records in tables.items():
        table(args.out/(name+'.csv'), records)
