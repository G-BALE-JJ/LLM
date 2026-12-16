"""Replay direct with passive per-attempt DMA page tracing."""
import argparse
from pathlib import Path
from benchmark import configure, ROOT, run_config, run_prepared
import build

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument("--mode",choices=["base","layout","replica","both"],default="base")
    parser.add_argument('--shape',default='s1024',choices=['s1024','s512','s65','s17'])
    args=parser.parse_args()
    run_config()
    build.BUILD=args.out.resolve().parent/'build'
    model=configure(args.shape,'base')
    model.config.update(observe_dma_pages=True)
    model.config.update(ltcm_direct_replicas=args.mode in ("replica","both"))
    if args.mode in ("layout","both"):
        from frontend import Frontend
        model=Frontend(model)
    r=run_prepared(model,args.out,sim_timeout=7200)
    print(r['passed'],r['architecture_audit'],r['performance']['ttft_cycles'])
