"""Join existing split+seam detailed TE and Down operand records without replay."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse

from audit import rows, table
from campaign import read, digest
from graph import require
from matched_l1 import BASE, OVERLAP, MODE, CONTROL_FILES
from pipeline_trace import values


def boundaries(detail, operands):
    require(read(detail/'complete.json')['libraries']==read(operands/'complete.json')['libraries'],
            'Different builds')
    for name in (*CONTROL_FILES,'program.bin','resolved_network.json'):
        require(digest(detail/name)==digest(operands/name),'Observation drift: '+name)
    times = defaultdict(list)
    with (operands/'sst.log').open('rb') as log:
        for line in log:
            if line.startswith(b'[PREFILL_DOWN_OPERANDS]'):
                f=values(line)
                if not f['kt']%32:
                    times[f['worker']].append(f)
    jobs = {v[0]['task'] for v in times.values()}
    windows = {int(r['worker']):(int(r['worker_start_cycle'])*1000, int(r['worker_end_cycle'])*1000)
               for r in rows(operands/'trace.csv.tasks.csv') if int(r['task']) in jobs}
    commands = {}
    ops = defaultdict(list)
    with (detail/'sst.log').open('rb') as log:
        for line in log:
            if not line.startswith(b'[RESOURCE_INTERVAL]') or b' traffic=19 ' not in line:
                continue
            v=values(line)
            w=v['core']
            first,last=windows[w]
            if not first<=v['submit_tick']<=v['done_tick']<=last:
                continue
            k=w,v['tag']
            if b'domain=te resource=command_queue ' in line:
                require(k not in commands and v['client'] in (5,7),'Unexpected TE transfer')
                commands[k]=v
            elif b'domain=array resource=output_scatter_gather ' in line:
                cmd=commands.pop(k)
                require(cmd['done_tick']==v['submit_tick'] and v['ok']==1, 'TE/array mismatch')
                ops[w].append((cmd['client'],cmd['submit_tick']//1000,v['start_tick']//1000,
                               v['done_tick']//1000, v['bytes']))
    events=[]
    for w,seq in sorted(times.items()):
        require(len(seq)==128 and len(ops[w])==224, 'Missing FP32 drain/restore')
        q=iter(ops[w])
        for j,cur in enumerate(seq):
            drain = next(q)
            last = cur['kt']==96
            require(drain[0]==7 and drain[-1]==(8192 if last else 16384),'Unexpected drain')
            if j+1==len(seq):
                continue
            nxt=seq[j+1]
            restore = next(q) if nxt['kt'] else None
            start, end=nxt['prev_mac_done'],nxt['demand']
            if restore:
                require(restore[0]==5 and restore[-1]==16384, 'Unmatched C restore')
            data = dict(worker=w, task=cur['task'], from_nt=cur['nt'], to_nt=nxt['nt'],
                        from_kt=cur['kt'], to_kt=nxt['kt'], k_switch=int(nxt['kt']!=cur['kt']),
                        old_c=('final' if last else 'private' if cur['nt']<4 else 'ltcm'),
                        new_c=('zero' if not restore else 'private' if nxt['nt']<4 else 'ltcm'))
            parts = dict(before_drain=drain[1]-start, drain_issue=drain[2]-drain[1],
                    drain_port=drain[3]-drain[2], between=(restore[1] if restore else end)-drain[3],
                    restore_issue=restore[2]-restore[1] if restore else 0,
                    restore_port=restore[3]-restore[2] if restore else 0,
                    restore_to_demand=end-restore[3] if restore else 0)
            require(min(parts.values())>=0 and sum(parts.values())==end-start,'Invalid C boundary')
            events.append(dict(**data,**parts,mac_to_demand=end-start,
                    b_tail=max(0,nxt['b_read']-end), idle=nxt['launch']+1-start))
    require(not commands and len(events)==2032, 'Incomplete boundary coverage')
    return events


def summary(events):
    store=defaultdict(Counter)
    for r in events:
        key=r['k_switch'],r['old_c'],r['new_c']
        store[key].update({k:r[k] for k in list(r)[9:]})
        store[key]['count']+=1
    return [dict(k_switch=k,old_c=a,new_c=b,**v) for (k,a,b),v in sorted(store.items())]


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--overlap',type=Path,default=OVERLAP)
    args=parser.parse_args()
    events=boundaries(args.base/'runs'/('s1024-'+MODE+'+detail'),args.overlap/'runs/s1024-trace')
    table(args.out/'c_boundaries.csv',events)
    table(args.out/'c_summary.csv',summary(events))
