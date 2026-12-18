"""Static layout/placement controls using existing graph and descriptor semantics."""
import argparse
import os
from pathlib import Path

from v02_l1 import WORK, SHAPES, contract, freeze, reserve_space, run_config, read, write, digest
from compiler import Compiled
from graph import require
from audit import validate_layout
from cohort_analysis import audit_graph


def prepare(work, shape, page):
    run_config()
    src=work/('inputs' if page else 'graphs')/(shape+('+page' if page else ''))
    dest=work/'inputs'/(shape+'+static'+('+page' if page else ''))
    require(not dest.exists(),'Use a fresh destination')
    reserve_space(work,6)
    m=read(src/'manifest.json')
    cfg=m['config']
    contract(cfg,shape)
    # Original projection and SwiGLU order, original K. Rebalance the last
    # vocabulary wave, use existing full-tile Gate/Up and Q layouts, and
    # suppress redundant speculative RMS2 replicas only on eligible graphs.
    flags='lm+pack+sharedA'
    if cfg['prompt']>=64:
        flags+='+headq'
    model=Compiled(src,flags)
    require(model.order==list(range(len(model.tasks))) and not model.skip_residency,
            'Task permutation or unexpected residency change')
    require(model.manifest['cache']==m['cache'] and model.manifest['tokens']==m['tokens'],
            'Token or KV changed')
    model.save(dest)
    require(digest(src/'schedule.bin')==digest(dest/'schedule.bin'),'New dependency')
    audit_graph(dest,model.tasks,model.storage,model.manifest)
    validate_layout(dest,src,model.manifest,model.tasks,model.storage)
    freeze(dest)
    print(dest.name,model.layouts,len(model.skip_exchanges),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work',type=Path,default=WORK)
    parser.add_argument('shapes',nargs='+',choices=SHAPES)
    parser.add_argument('--page',action='store_true')
    args=parser.parse_args()
    for name in args.shapes:
        prepare(args.work.resolve(),name,args.page)
