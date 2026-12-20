"""Matched TileMC v0.2 L1 controls, immutable graph inputs, isolated SST outputs."""
import argparse
import os
from pathlib import Path
import shutil
from functools import partial

from campaign import ROOT, SHAPES, digest, read, write, run, run_config, private_nodes, plan_files, accepted
from architecture import (PREFILL_MODEL, PREFILL_PROJECTION_CONFIG, PREFILL_LTCM_CONFIG,
                          PREFILL_SELECTED_CONFIG, LTCM_BASE_CONFIG)
from scheduling import spread_vectors, tile_ffn_producers
from replay_pipeline import Replay
from graph import read_tasks, Storage, require

REFERENCE = ROOT/'experiment/results/projection_v02_baseline_verify_20261218'
WORK = ROOT/'experiment/results/v02_pipeline_20261218_01'
DIRECT = dict(ltcm_page_bytes=4096, ltcm_segments=8, ltcm_directory_entries=64,
              ltcm_unified_sram_admission=True, ltcm_qk_workspace_progress=True,
              ltcm_rtl_timing=True, ltcm_rtl_direct=True,
              ltcm_rtl_stream=False, ltcm_length_encoding='bytes')


def contract(cfg, shape):
    n = int(shape.split('-')[0][1:])
    expected = dict(PREFILL_PROJECTION_CONFIG, prompt=n, layers=1, decode=0, workers=16,
                    managers=4, hidden=1024 if shape.endswith('-h1024') else 2048,
                    seed=11, dim=64, sfu_precision='fp16')
    require(all(cfg.get(k)==v for k,v in expected.items()), 'Unexpected L1 shape or Projection contract')


def reserve_space(root, gib):
    require(shutil.disk_usage(root).free >= (400+gib)*2**30, 'Space guard: preserve 400 GiB free')


def setup(root, ref):
    run_config()
    import reference_gemm
    reference_gemm.BUILD = root/'host_build'
    reference_gemm.BUILD.mkdir(exist_ok=True)
    os.environ.update(HYBRID_PRIVATE_BACKING='1', GOLEM_GEMM_WAIT_DIAG='1')
    prov = read(ref/'s1024/provenance.json')
    for name,h in prov['sha256'].items():
        # This driver bypasses the standard CLI and checks each replay image separately.
        if not name.endswith(('/program.bin','experiment/run.py','experiment/prefill_optimized.py')):
            require(digest(ROOT/name)==h, 'Source or library drift: '+name)
    libs = list(map(Path,prov['library_paths']))
    run.build = lambda:libs[0]
    run.network_libraries = lambda:libs[1:]
    run.prepare_hbm = private_nodes
    libs_expected={Path(k).name:v for k,v in prov['sha256'].items() if k.endswith('.so')}
    # record_provenance enumerates host oracle helpers present at run time.
    helper = libs[0]/'libreference_gemm.so'
    if helper.exists():
        libs_expected[helper.name]=digest(helper)
        current=reference_gemm.BUILD/helper.name
        if current.exists():
            require(digest(current)==libs_expected[helper.name], 'Host oracle library drift')
    return libs_expected


def prepare(work, shape, ref):
    dest = work/'graphs'/shape
    require(not dest.exists(), 'Use fresh graph')
    n = int(shape.split('-')[0][1:])
    if shape in ('s512','s1024'):
        src = ref/shape
        contract(read(src/'manifest.json')['config'],shape)
        dest.mkdir()
        for f in [src/'program.bin',src/'golden.bin',*plan_files(src)]:
            os.link(f,dest/f.name)
        write(dest/'manifest.json',read(src/'manifest.json'))
    else:
        src = work/'oracle'/shape
        opts = dict(PREFILL_MODEL)
        if shape.endswith('-h1024'):
            opts.update(heads=16,kv_heads=4,intermediate=4096)
        require(not src.exists(),'Use a fresh oracle')
        run.Program(prompt=n,decode=0,capacity=n+3,**opts,**{
            'projection_contract':PREFILL_PROJECTION_CONFIG['projection_contract']}).build().save(src)
        model = Replay(src,pipeline=True,prefill=True,retain_prefill_input=True,exact_dependencies=True)
        spread_vectors(model)
        tile_ffn_producers(model,512)
        model.config.update(LTCM_BASE_CONFIG,**PREFILL_PROJECTION_CONFIG,
                            prefill_n_split=True,ltcm_verify_frames=False,compact_artifacts=True)
        model.config.update(PREFILL_LTCM_CONFIG)
        model.config.update(PREFILL_SELECTED_CONFIG,ltcm_down_trace=True)
        model.save(dest)
    manifest=read(dest/'manifest.json')
    contract(manifest['config'],shape)
    freeze(dest)


def freeze(dest):
    write(dest/'frozen.json',{p.name:digest(p) for p in
          [dest/'program.bin',dest/'golden.bin',dest/'manifest.json',*plan_files(dest)]})


class Input:
    def __init__(self, src, shape, direct, weights):
        self.source=src
        self.hashes=read(src/'frozen.json')
        for name,h in self.hashes.items():
            require(digest(src/name)==h,'Stale source: '+name)
        self.manifest=read(src/'manifest.json')
        self.config=self.manifest['config']
        contract(self.config,shape)
        if direct:
            self.config.update(DIRECT)
        if weights:
            require(direct and weights in (1,2),'Mapped B requires direct LTCM')
            self.config.update(persistent_weights=weights)
        self.initial=range((src/'golden.bin').stat().st_size)
        require(read_tasks(src/'program.bin')[0][3]==len(self.initial),'Mismatched HBM size')

    def save(self, path):
        path.mkdir()
        for k in self.hashes:
            if k!='manifest.json':
                os.link(self.source/k,path/k)
        write(path/'manifest.json',self.manifest)
        write(path/'schedule_env.json',{k:v for k,v in os.environ.items()
              if k.startswith(('HYBRID_', 'GOLEM_'))})
        return path/'program.bin'


def execute(work, case, ref):
    shape,policy=case.split(':')
    require(shape in SHAPES, 'Unknown shape')
    for sub in ('graphs','oracle','inputs','runs','logs'):
        (work/sub).mkdir(parents=True,exist_ok=True)
    reserve_space(work,12)
    libs=setup(work,ref)
    if policy=='prepare':
        prepare(work,shape,ref)
        return
    flags=policy.split('+')
    plans={'cap','b3','b4','b5','b6'}
    if plans.intersection(flags):
        require(shape=='s1024' and flags[:3]==['direct','page','dma'] and len(flags)==4
                and flags[3] in plans,'Unexpected FFN planning background')
    require(flags[0] in ('standard','direct') and set(flags[1:]) <= {'page','dma','shared','static','seam','split','gamma'}|plans,
            'Bad variant')
    require(not ('shared' in flags and 'dma' in flags),'Conflicting DMA paths')
    suffix=''.join('+'+k for k in ('static','page','gamma','cap','b3','b4','b5','b6') if k in flags)
    src=work/('inputs' if suffix else 'graphs')/(shape+suffix)
    obj=Input(src,shape,flags[0]=='direct',2 if 'dma' in flags else int('shared' in flags))
    if 'seam' in flags:
        os.environ['GOLEM_REUSE_WINDOW_OVERLAP_N']='1'
    if 'split' in flags:
        os.environ.update(GOLEM_REUSE_WINDOW_SCATTER_WAVE='0',GOLEM_REUSE_WINDOW_ARRAY_GROUPS='2')
    out=work/'runs'/case.replace(':','-')
    require(not out.exists(),'Preserve previous execution')
    ctrl=work/'runs'/(shape+'-standard'+('+page' if 'page' in flags else ''))
    if 'gamma' not in flags and accepted(ctrl):
        run.prepare_hbm=partial(private_nodes,init_control=ctrl)
    result=run.run_prepared(obj,out,sim_timeout=10800,max_cycles=10**10,nodes_only=True)
    certify(work,case,ref,obj,out,libs,result)


def certify(work,case,ref,obj,out,libs,result):
    shape,policy=case.split(':')
    src=obj.source
    require(read(out/'manifest.json')['checks']==obj.manifest['checks']
            and digest(out/'program.bin')==obj.hashes['program.bin']
            and digest(out/'golden.bin')==obj.hashes['golden.bin'],'Input mismatch')
    require(result['passed'] and result['architecture_audit']=='PASS' and result['cache_exact']
            and result['bitwise_tensors']==result['total_tensors']==len(obj.manifest['checks'])
            and result['performance']['accounting_closed'], 'Invalid full graph')
    require(read(out/'resolved_network.json')==read(ref/'s1024/resolved_network.json'),'Network drift')
    actual={Path(k).name:v for k,v in read(out/'provenance.json')['sha256'].items() if k.endswith('.so')}
    require(actual==libs,'Build drift')
    if shape in ('s512','s1024') and policy=='standard':
        for f in ('trace.csv','trace.csv.tasks.csv','trace.csv.admission.csv','performance.json',
                  'events.csv','resident_observed.bin','tu_utilization.json'):
            require(digest(out/f)==digest(ref/shape/f),'Control mismatch '+f)
        require(read(out/'assembled.json')['sha256']==digest(ref/shape/'output.bin'),'Assembly drift')
    write(out/'complete.json',dict(case=case,cycles=result['performance']['ttft_cycles'],libraries=libs,
          inputs=obj.hashes,source=str(src),script=digest(Path(__file__)),
          plans={p.name:digest(p) for p in plan_files(out)}))
    print(case,result['performance']['ttft_cycles'],'cycles',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case')
    parser.add_argument('--work',type=Path,default=WORK)
    parser.add_argument('--reference',type=Path,default=REFERENCE)
    args=parser.parse_args()
    execute(args.work.resolve(),args.case,args.reference.resolve())
