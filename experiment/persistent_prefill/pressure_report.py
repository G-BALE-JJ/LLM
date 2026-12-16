"""Reconcile DMA page failures by tensor, direction and real page budget."""
import csv
import json
import re
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path


def rows(p):
    with p.open() as stream:
        yield from csv.DictReader(stream)


def audit(p):
    info=json.loads((p/'validation.json').read_text())
    assert info['passed'] and info['cache_exact'] and info['architecture_audit']=='PASS'
    assert info['bitwise_tensors']==info['total_tensors']
    manifest=json.loads((p/'manifest.json').read_text())
    tensors=sorted(manifest['checks'],key=lambda x:x['address'])
    bases=[x['address'] for x in tensors]
    waits=Counter()
    counts=Counter()
    for r in rows(p/'trace.csv.dma_pages.csv'):
        addr=int(r['address'])
        t=tensors[bisect_right(bases,addr)-1]
        end=t['address']+(t['rows']-1)*t['rs']+(t['cols']-1)*t['cs']+t['elem']
        name=t['name'] if t['address']<=addr and addr+int(r['bytes'])<=end else 'other'
        counts[name,'read' if int(r['read']) else 'write',r['bytes'],r['free'],r['protected_free']]+=1
        waits[r['worker']]+=1
    for r in rows(p/'trace.csv.ltcm.csv.dma.csv'):
        if r['mode']=='0':
            assert waits[r['worker']]==int(r['page_cycles'])
    with (p/'page_sources.csv').open('w') as f:
        w=csv.writer(f)
        w.writerow(['tensor','direction','bytes','free','protected_free','attempts'])
        for k,n in counts.most_common():
            w.writerow([*k,n])
    mgr=list(rows(p/'trace.csv.ltcm.csv'))
    assert all(r['allocations']==r['closes'] and r['claimed_frames_end']=='0' for r in mgr)
    assert all(r['allocations']==r['releases'] for r in rows(p/'trace.csv.ltcm.csv.dma_landing.csv'))
    claims={}
    active={}
    for r in rows(p/'trace.csv.admission.csv'):
        if r['event']!='reserve' or r['result']!='granted':continue
        worker=r['worker']
        if r['path']=='peer_activation' and r['progress_mode']=='protect':
            assert worker not in active
            active[worker]=int(r['grant_cycle'])
        if r['path']=='peer_window_c' and r['progress_mode']=='claim':
            claims[worker,r['task']]=active.pop(worker),int(r['grant_cycle'])
    nclaims=len(claims)
    for r in rows(p/'trace.csv.ltcm.csv.peer_tiles.csv'):
        key=r['worker'],r['task']
        if r['kt']=='0' and key in claims:
            a,b=claims.pop(key)
            assert a<=int(r['write_ack_cycle'])<=b<=int(r['first_launch_cycle'])
    assert not claims and not active
    with (p/'sst.log').open() as f:
        sizes=[int(line.split('bytes=')[-1]) for line in f if line.startswith('[DIRECT_REPLICA]')]
    perf=info['performance']
    q=[int(r['qk_spans']) for r in rows(p/'trace.csv.tasks.csv') if r['qk_operand']=='Q' and r['qk_route']=='hbm']
    return dict(run=p.name,ttft=perf['ttft_cycles'],dma_pages=sum(waits.values()),
                writes=sum(n for k,n in counts.items() if k[1]=='write'),claims=nclaims,
                q_first=len(q),q_spans=sum(q),replicas=len(sizes),replica_bytes=sum(sizes),
                **{k:sum(int(r[k]) for r in mgr) for k in ('capacity_misses','directory_misses','segment_misses')},
                allocated_pct=round(100*sum(int(r['claimed_byte_cycles']) for r in mgr)/
                                    (2097152*sum(int(r['cycles']) for r in mgr)),3))


if __name__=='__main__':
    data=[audit(Path(p)) for p in sys.argv[1:]]
    w=csv.DictWriter(sys.stdout,fieldnames=data[0].keys())
    w.writeheader()
    w.writerows(data)
