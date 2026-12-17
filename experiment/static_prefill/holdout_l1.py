"""Fresh, untuned L1 inputs with an unchanged SST library set and isolated oracles."""
import argparse
import os
from pathlib import Path
import shutil

from campaign import ROOT, accepted, setup, run, read, write, digest, plan_files
from graph import require
from matched_l1 import BASE, MODE
from tu_l1 import Frozen, settings, prepare, PREFILL_MODEL

# The FFN cost model is trained solely on the old S1024/seed 11/HKV8 drop trace.
HOLDOUT = {'s1024-kv4': dict(kv_heads=4, seed=23), 's128': dict(seed=23)}


def build_input(work, shape, base):
    require(shutil.disk_usage(work).free > 45 * 2**30, 'Insufficient headroom')
    for name in ('oracle','graphs','inputs','runs'):
        (work / name).mkdir(exist_ok=True)
    # Local process only. Restore the shared module constant even on failure.
    original = dict(PREFILL_MODEL)
    try:
        PREFILL_MODEL.update(HOLDOUT[shape])
        prepare(work, shape)
    finally:
        PREFILL_MODEL.update(original)
    model = Frozen(work / 'inputs' / shape, MODE)
    cfg = model.config
    require((cfg['layers'],cfg['decode'],cfg['prompt'],cfg['seed']) ==
            (1,0,int(shape.split('-')[0][1:]),HOLDOUT[shape]['seed'])
            and cfg['kv_heads']==HOLDOUT[shape].get('kv_heads',original['kv_heads']),
            'Unexpected holdout input')
    ref = base / 'runs' / ('s1024-' + MODE)
    require(accepted(ref), 'Missing original build')
    setup(work)
    os.environ.update(settings(MODE))
    old = read(ref/'provenance.json')
    libs = [Path(p) for p in old['library_paths']]
    for name,h in old['sha256'].items():
        if name.endswith(('.so','.cc','.h','.cpp','.yaml','.sv','.py')):
            require(digest(ROOT/name)==h, 'Source drift: '+name)
    run.build = lambda: libs[0]
    run.network_libraries = lambda: libs[1:]
    target = work / 'runs' / (shape+'-'+MODE)
    r = run.run_prepared(model,target,sim_timeout=10800,max_cycles=10**10)
    require(r['passed'] and r['cache_exact'] and r['architecture_audit']=='PASS'
            and r['bitwise_tensors']==r['total_tensors'] and r['performance']['accounting_closed'],
            'Invalid holdout result')
    hashes = read(target/'provenance.json')['sha256']
    actual = {Path(k).name:v for k,v in hashes.items() if k.endswith('.so')}
    require(actual==read(ref/'complete.json')['libraries']
            and read(target/'resolved_network.json')==read(ref/'resolved_network.json'),
            'Inconsistent build or hardware')
    write(target/'complete.json',dict(case=shape+':'+MODE, cycles=r['performance']['ttft_cycles'],
          inputs=model.hashes, plans={p.name:digest(p) for p in plan_files(target)},libraries=actual,
          script=digest(Path(__file__))))
    print(shape,r['performance']['ttft_cycles'],'cycles',flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('shape', choices=HOLDOUT)
    parser.add_argument('--base', type=Path, default=BASE)
    args = parser.parse_args()
    root = args.work.resolve()
    root.mkdir(parents=True,exist_ok=True)
    build_input(root, args.shape, args.base.resolve())
