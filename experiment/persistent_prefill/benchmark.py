"""Run frozen Prefill DAGs using the calibrated direct manager. No oracle regeneration."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

from inputs import (DEFAULT, EXPT, GEOMETRY, Prepared, prepared, generate, run_config,
                    run_prepared, SHAPES, ROOT)
from persistent_policy import options, parameters

Q = dict(q_tiles=4)
A = dict(attention=1)
F = dict(ffn=1)
L = dict(q_packed=1)
D = dict(landing=8)
S = dict(finish_first=1)
ADAPT = dict(adaptive=1)
B = dict(leader=1)
C = dict(context=1)
CORE = Q | A | L | F | C
W = dict(weights=2)
FULL = B | CORE | D | ADAPT | W
POLICIES = {
    'weights': W, 'shared': dict(weights=1), 'full': FULL, 'lean': W | A | B | C,
    'nodma': CORE | B | W, 'noq': {k:v for k,v in FULL.items() if k!='q_tiles'},
    'leader': B, 'ctx': CORE, 'group': A | C, 'groupq': Q | A | C,
    'leadctx': B | CORE, 'leadpool': B | CORE | D,
    'joint': B | CORE | D | ADAPT, 'total': B | CORE | D | S | ADAPT,
    'base': {}, 'q1': dict(q_tiles=1), 'q2': dict(q_tiles=2), 'q': Q, 'q8': dict(q_tiles=8),
    'packed': L, 'attn': A, 'ffn': F, 'landing': D, 'finish': S,
    'adaptive': D | ADAPT, 'qa': Q | A, 'qal': Q | A | L,
    'qaf': Q | A | F, 'qad': Q | A | D, 'qafd': Q | A | F | D,
    'fixed': Q | A | F | D | L | S,
    'all': Q | A | F | D | L | S | ADAPT,
}


def configure(shape, name):
    model = Prepared(prepared(GEOMETRY, shape), 4096, 72)
    model.config.update(memory_backend="merlin_ramulator2",ltcm_rtl_timing=True, ltcm_segments=4, ltcm_rtl_stream=False,
                        ltcm_rtl_direct=True, **options(trace=1, **POLICIES[name]))
    parameters(model.manifest | {'config': model.config})
    return model


def one(workspace, shape, name):
    run_config()
    model = configure(shape, name)
    out = workspace / 'runs' / f'{shape}-{name}'
    result = run_prepared(model, out, sim_timeout=10800, max_cycles=10000000000)
    if not (result['passed'] and result['cache_exact'] and result['architecture_audit']=='PASS' and
            result['total_tensors']==result['bitwise_tensors']):
        raise RuntimeError(f'Validation failed for {out}')
    print(out.name, result['performance']['ttft_cycles'], 'cycles', flush=True)


def launch(workspace, shape, name):
    out = workspace / 'runs' / f'{shape}-{name}'
    if (out / 'host_timing.json').exists():
        result = json.loads((out / 'validation.json').read_text())
        cfg = json.loads((out / 'manifest.json').read_text())['config']
        if not result['passed'] or result['architecture_audit'] != 'PASS' or any(
                cfg[k] != v for k,v in configure(shape,name).config.items() if k != 'max_cycles'):
            raise RuntimeError(f'Cannot reuse {out}')
        return True
    if out.exists():
        raise RuntimeError(f'Preserve incomplete run for diagnosis: {out}')
    if shutil.disk_usage(workspace).free < 18 * 2**30:
        raise RuntimeError('Insufficient space for another HBM installation')
    print('Started', out.name, flush=True)
    with (workspace/'logs'/f'{out.name}.log').open('w') as log:
        code = subprocess.call([sys.executable, str(Path(__file__).resolve()), '--workspace',
                    str(workspace), '--one', shape, name], stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
    print('Finished', out.name, code, flush=True)
    return not code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shape', nargs='+', choices=SHAPES, default=list(reversed(SHAPES)))
    parser.add_argument('--policy', nargs='+', choices=POLICIES, default=['base','full'])
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--workspace', type=Path, default=DEFAULT)
    parser.add_argument('--one', nargs=2)
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    for folder in ('runs', 'logs', 'build'):
        (workspace/folder).mkdir(parents=True,exist_ok=True)
    os.environ['HYBRID_BUILD_DIRECTORY']=str(workspace/'build')
    # build.py reads HYBRID_BUILD_DIRECTORY when first imported by run.py.
    import build
    build.BUILD=workspace/'build'
    if args.one:
        one(workspace, *args.one)
        return
    cases=list(dict.fromkeys((s,p) for s in args.shape for p in args.policy))
    for shape in dict.fromkeys(args.shape):
        generate(shape)
    if args.jobs < 1:
        parser.error('jobs must be positive')
    # Conservative upper bound per case for the temporary HBM installation.
    jobs=min(args.jobs,max(1,shutil.disk_usage(workspace).free//(15*2**30)))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results=list(pool.map(lambda c: launch(workspace,*c), cases))
    raise SystemExit(0 if all(results) else 1)


if __name__=='__main__':
    main()
