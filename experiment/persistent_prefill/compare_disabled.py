"""Regression check against archived direct runs for a disabled candidate."""
import argparse
import csv
from pathlib import Path
from hashlib import sha256
from inputs import DEFAULT, EXPT, SHAPES

ARCHIVE=EXPT/'results/ltcm_single_20261214/runs'


def check(shape,workspace,reference):
    old=reference/(shape+'-direct')
    new=workspace/'runs'/(shape+'-base')
    mismatches=[]
    for name in ['trace.csv','trace.csv.ltcm.csv','trace.csv.ltcm.csv.dma.csv',
                 'trace.csv.ltcm.csv.dma_landing.csv','trace.csv.admission.csv',
                 'trace.csv.ltcm_samples.csv','performance.json']:
        if sha256((new/name).read_bytes()).digest()!=sha256((old/name).read_bytes()).digest():
            mismatches.append(name)
    with (old/'trace.csv.tasks.csv').open() as a,(new/'trace.csv.tasks.csv').open() as b:
        expected=list(csv.DictReader(a))
        actual=csv.DictReader(b)
        for row in expected:
            candidate=next(actual,None)
            if candidate is None or any(candidate[k]!=v for k,v in row.items()):
                mismatches.append('trace.csv.tasks.csv task '+row['task'])
                break
        else:
            assert next(actual,None) is None
    print(shape, ', '.join(mismatches) if mismatches else 'exact', flush=True)
    return not mismatches


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shape',nargs='+',choices=SHAPES,default=SHAPES)
    ap.add_argument('--workspace',type=Path,default=DEFAULT)
    ap.add_argument('--reference',type=Path,default=ARCHIVE)
    args=ap.parse_args()
    ok=[check(shape,args.workspace,args.reference) for shape in args.shape]
    raise SystemExit(0 if all(ok) else 1)
