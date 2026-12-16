"""Evaluate one additional Down A window using ordinary managed SRAM."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import shutil

from ffn_pressure import ROOT, build, configure, limit_backlog, run_config, run_prepared

OUT=ROOT/'experiment/results/ffn_early_20261216'


def execute(shape, mode):
    run_config()
    build.BUILD=OUT/'build'
    model=configure(shape,'base')
    output=OUT/f'{shape}-{mode}'
    if mode.startswith('packed'):
        from ffn_packed import save_packed
        model.config['ffn_packed_512']=True
        model.save=lambda path: save_packed(model,path)
        mode=mode[6:]
    model.config.update(observe_dma_pages=True,ltcm_protect_dma_window=mode!='base',
                        ltcm_early_second_window=mode in ('early','seven','nine'))
    if mode in ('weight','nineweight','prevweight'):
        model.config['persistent_weights']=1
        model.config['ltcm_early_second_window']=mode=='nineweight'
    if mode in ('previous','seven','nine','late9','nineweight','prevweight'):
        original=model.save
        def save(path):
            image=original(path)
            limit_backlog(path,9 if mode in ('nine','late9','nineweight') else 7)
            return image
        model.save=save
    result=run_prepared(model,output,sim_timeout=10800,max_cycles=10000000000)
    print(result['passed'],result['architecture_audit'],result['performance']['ttft_cycles'])


def launch(pair):
    name='-'.join(pair)
    if (OUT/name/'host_timing.json').exists():
        return 0
    if shutil.disk_usage(OUT).free<20*2**30:
        raise RuntimeError('Insufficient disk for another image')
    with (OUT/(name+'.log')).open('x') as log:
        code=subprocess.call([sys.executable,__file__,'--one',*pair],stdout=log,stderr=subprocess.STDOUT)
    print(name,code,flush=True)
    return code


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--one',nargs=2)
    parser.add_argument('--layout-study',action='store_true')
    parser.add_argument('--weight-study',action='store_true')
    parser.add_argument('--jobs',type=int,default=6)
    args=parser.parse_args()
    if args.one:
        execute(*args.one)
    else:
        OUT.mkdir(parents=True,exist_ok=True)
        cases=[('s1024',m) for m in ('base','previous','window','early','seven','nine','late9')]
        cases.extend((s,m) for s in ('s512','s256','s65','s65-h1024','s64','s17') for m in ('base','early'))
        if args.weight_study:
            cases=[('s1024',m) for m in ('weight','prevweight','nineweight')]
        if args.layout_study:
            cases=[('s1024',m) for m in ('packedbase','packedprevious','packednineweight')]
        with ThreadPoolExecutor(args.jobs) as pool:
            codes=list(pool.map(launch,cases))
        sys.exit(any(codes))
