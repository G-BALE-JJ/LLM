"""Count page-bounded DMA spans for a 64x512 Gate/Up tile spilled to HBM."""
from early_window import OUT
from report import write
import json


def spans(base, rows, cols, rs, cs):
    # Same contiguous and transpose orders as NetworkMemory::submit.
    if rs == 2:
        rows,cols,rs,cs=cols,rows,cs,rs
    assert cs == 2
    count=0
    last=None
    for row in range(rows):
        start=base+row*rs
        end=start+2*cols
        while start<end:
            if last!=start or start%4096==0:
                count+=1
            start=min(end,(start//4096+1)*4096)
            last=start
    return count


if __name__=='__main__':
    checks=json.loads((OUT/'s1024-base/manifest.json').read_text())['checks']
    result=[]
    for name,rs,cs in [('original',16384,2),('row_major_512',1024,2),('column_major_512',2,128)]:
        reads=writes=tiles=0
        for t in checks:
            if not t['name'].startswith('prefill.') or not t['name'].endswith(('.gate','.up')):
                continue
            assert t['rows']==1024 and t['cols']==8192
            for row in range(0,1024,64):
                for col in range(0,8192,512):
                    base=t['address']+(row*8192+col if name=='original' else row*8192+col*64)*2
                    writes+=sum(spans(base+n*cs,64,64,rs,cs) for n in range(0,512,64))
                    reads+=sum(spans(base+m*rs,16,512,rs,cs) for m in range(0,64,16))
                    tiles+=1
        assert tiles==1024
        result.append(dict(layout=name,tiles=tiles,writes_per_tile=writes/tiles,
                           reads_per_tile=reads/tiles,total_per_tile=(writes+reads)/tiles))
    write(OUT/'layout.csv',result)
    print(result)
