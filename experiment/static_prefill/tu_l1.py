"""Matched single-layer array scheduling experiments using existing TE/TU switches."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys

from campaign import (ROOT, SHAPES, setup, run, read, write, digest, plan_files,
                      check_config, run_config, accepted)
from architecture import (PREFILL_MODEL, PREFILL_LTCM_CONFIG, PREFILL_SELECTED_CONFIG,
                          PREFILL_FFN_TILE_N, LTCM_BASE_CONFIG)
from compiler import Compiled
from graph import require
from scheduling import spread_vectors, tile_ffn_producers
from replay_pipeline import Replay

MODES = {'wave': (1, 2), 'single': (0, 1), 'split': (0, 2)}
OPTIONS = {'seam': 'GOLEM_REUSE_WINDOW_OVERLAP_N',
           'afirst': 'GOLEM_FFN_A_FIRST', 'demand': 'GOLEM_FFN_DEMAND_B'}


def prepare(work, shape):
    run_config()
    model = dict(PREFILL_MODEL, layers=1)
    if shape.endswith('-h1024'):
        model.update(heads=16, kv_heads=4, intermediate=4096)
    n = int(shape.split('-')[0][1:])
    raw, graph, frozen = (work / k / shape for k in ('oracle', 'graphs', 'inputs'))
    require(not any(p.exists() for p in (raw, graph, frozen)), 'Use a fresh input directory')
    run.Program(prompt=n, decode=0, capacity=n+3, **model).build().save(raw)
    replay = Replay(raw, pipeline=True, prefill=True, retain_prefill_input=True, exact_dependencies=True)
    spread_vectors(replay)
    tile_ffn_producers(replay, PREFILL_FFN_TILE_N)
    replay.config.update(LTCM_BASE_CONFIG, prefill_n_split=True)
    replay.config.update(PREFILL_LTCM_CONFIG)
    replay.config.update(PREFILL_SELECTED_CONFIG, ltcm_down_trace=False)
    replay.config.update(ltcm_page_bytes=4096, ltcm_directory_entries=72, ltcm_segments=4,
        ltcm_unified_sram_admission=True, ltcm_qk_workspace_progress=True, ltcm_share_residual_entries=True,
        ltcm_rtl_timing=True, ltcm_rtl_direct=True, ltcm_rtl_stream=False, ltcm_length_encoding='bytes',
        persistent_trace=1, observe_dma_pages=True, compact_artifacts=True, memory_backend='merlin_ramulator2')
    replay.save(graph)
    compiled = Compiled(graph, 'joint+role')
    check_config(compiled.config, layers=1)
    compiled.save(frozen)
    write(frozen/'hashes.json', {p.name:digest(p) for p in
          [frozen/'program.bin', frozen/'golden.bin', frozen/'manifest.json', *plan_files(frozen)]})


def settings(mode):
    base, *options = mode.split('+')
    wave, groups = MODES[base]
    env = dict(GOLEM_REUSE_WINDOW_SCATTER_WAVE=str(wave),
               GOLEM_REUSE_WINDOW_ARRAY_GROUPS=str(groups), GOLEM_GEMM_WAIT_DIAG='1')
    for option in options:
        if option == 'detail':
            env['GOLEM_RESOURCE_TRACE_DOMAINS'] = 'te,array'
        elif option != 'repeat':
            env[OPTIONS[option]] = '1'
    return env


class Frozen:
    def __init__(self, src, mode):
        self.source = src
        self.manifest = read(src/'manifest.json')
        self.config = self.manifest['config']
        check_config(self.config, layers=1)
        self.config['compact_artifacts'] = 'detail' not in mode.split('+')
        self.config['tu_schedule'] = settings(mode)
        self.initial = range((src/'golden.bin').stat().st_size)
        self.hashes = read(src/'hashes.json')
        for name, expected in self.hashes.items():
            require(digest(src/name) == expected, 'Frozen input drift: '+name)

    def save(self, path):
        path.mkdir()
        for name in self.hashes:
            if name != 'manifest.json':
                os.link(self.source/name, path/name)
        write(path/'manifest.json', self.manifest)
        write(path/'schedule_env.json', {k:v for k,v in os.environ.items()
                                        if k.startswith(('HYBRID_', 'GOLEM_'))})
        return path/'program.bin'


def execute(work, case):
    shape, mode = case.split(':')
    if mode == 'prepare':
        prepare(work, shape)
        return
    setup(work)
    import build
    build.BUILD = work / "build_seam"
    os.environ.update(settings(mode))
    obj = Frozen(work/'inputs'/shape, mode)
    target = work/'runs'/case.replace(':','-')
    result = run.run_prepared(obj, target, sim_timeout=10800, max_cycles=10**10)
    require(result['passed'] and result['architecture_audit']=='PASS' and result['cache_exact']
            and result['total_tensors']==result['bitwise_tensors']
            and result['performance']['accounting_closed'], 'Failed validation')
    libs = {Path(k).name:v for k,v in read(target/'provenance.json')['sha256'].items() if k.endswith('.so')}
    write(target/'complete.json', dict(case=case, cycles=result['performance']['ttft_cycles'],
          libraries=libs, plans={p.name:digest(p) for p in plan_files(target)},
          inputs=obj.hashes, script=digest(Path(__file__))))
    print(case, result['performance']['ttft_cycles'], 'cycles')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('cases',nargs='+')
    parser.add_argument('--jobs',type=int,default=3)
    parser.add_argument('--one',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    work=args.work.resolve()
    for name in ('logs','runs','oracle','graphs','inputs'):
        (work/name).mkdir(exist_ok=True,parents=True)
    for case in args.cases:
        shape,mode=case.split(':')
        require(shape in SHAPES, 'Unknown shape')
        if mode!='prepare':
            settings(mode)
    if args.one:
        execute(work,*args.cases)
    else:
        def launch(case):
            shape,mode=case.split(':')
            name=case.replace(':','-')
            if accepted(work/'runs'/name) or (mode=='prepare' and (work/'inputs'/shape/'hashes.json').exists()):
                return 0
            require(shutil.disk_usage(work).free > (20+args.jobs*10)*2**30, 'Insufficient space')
            with (work/'logs'/(name+'.log')).open('x') as log:
                print('Start',case,flush=True)
                code=subprocess.call([sys.executable,str(Path(__file__).resolve()),str(work),case,'--one'],
                                     cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
                print(case,code,flush=True)
                return code
        with ThreadPoolExecutor(args.jobs) as pool:
            codes=list(pool.map(launch,dict.fromkeys(args.cases)))
        sys.exit(any(codes))
