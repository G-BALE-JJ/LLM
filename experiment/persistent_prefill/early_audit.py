"""Verify Down window publication and count consumption before the first MAC."""
import json
import numpy as np
from collections import Counter
from statistics import median
from early_window import OUT
from ffn_audit import measure, rows, write


def check(path, libraries, life, stages):
    if 'packed' in path.name:
        ref=OUT/'s1024-base'
        for t in json.loads((ref/'manifest.json').read_text())['checks']:
            if t['name'].startswith('prefill.') and t['name'].endswith(('.gate','.up')):
                a=np.memmap(ref/'golden.bin',dtype='<u2',mode='r',offset=t['address'],shape=(16,64,16,512))
                b=np.memmap(path/'golden.bin',dtype='<u2',mode='r',offset=t['address'],shape=(16,16,64,512))
                assert np.array_equal(a,b.swapaxes(1,2))
    runs=[]
    data=measure(path,libraries,runs,stages,root=OUT)
    life.extend(runs)
    grants=Counter(r['result'] for r in rows(path/'trace.csv.admission.csv')
                   if r['path']=='peer_a_early')
    tiles=list(rows(path/'trace.csv.ltcm.csv.peer_tiles.csv'))
    seen=set()
    for t in tiles:
        key=t['task'],t['kt']
        assert key not in seen
        seen.add(key)
        assert 0<int(t['write_ack_cycle'])<=int(t['last_read_ack_cycle'])<=int(t['close_cycle'])
    if path.name.startswith('s1024-'):
        assert len(seen)==32*128 and len(runs)==512
        fifth=[r for r in runs if r['gate'] in range(25928,25944)]
        assert len(fifth)==16
        data['layer0_fifth_delay']=median(r['dispatch']-r['ready'] for r in fifth)
    data.update(early_grants=grants['granted'],tile_count=len(seen),
                early_tiles=sum(int(t['kt'])>=32 and int(t['write_ack_cycle'])<int(t['first_launch_cycle'])
                                for t in tiles),
                local_pairs=sum(not r['spilled'] for r in runs),
                hbm_bytes=data['hbm_read_bytes']+data['hbm_write_bytes'])
    return data


if __name__=='__main__':
    libraries={}
    life=[]
    stages=[]
    paths=sorted([*OUT.glob('s*/host_timing.json'),*OUT.glob('replay/s*/host_timing.json')])
    assert len(paths)==len({f.parent.name for f in paths})==25
    summary=[check(f.parent,libraries,life,stages) for f in paths]
    target=OUT/'complete'
    target.mkdir(exist_ok=True)
    write(target/'lifetimes.csv',life)
    write(target/'stages.csv',stages)
    write(target/'summary.csv',summary)
    print(len(summary),'graphs',sum(r['tensors'] for r in summary),'bitwise tensors')
    for r in summary:
        print(r['run'],r['ttft'],r['dma_pages'],r['early_grants'],r['local_pairs'],r['hbm_bytes'])
