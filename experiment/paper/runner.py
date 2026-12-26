"""Run SST in a write-limited namespace that cannot see old result batches."""
import argparse
import csv
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

from . import delta, metrics, planner, mixed
from .registry import PROJECT, OLD_RESULTS, Registry, digest, read, write


GIB = 1 << 30
PROFILES = ('legacy', 'rtl_v1')
REQUIRED_LIBRARIES = ('libgolem.so','libhybrid.so','libmerlin.so','libmemHierarchy.so',
                      'libramulator.so','libdramsim3.so')

PAPER = Path(__file__).resolve().parent
RESULTS = PROJECT/'experiment/results'
RUNS = RESULTS/'paper_runs'


class Prepared:
    def __init__(self, path):
        self.path = path
        self.manifest = read(path/'manifest.json')
        self.config = self.manifest['config']
        self.initial = range(self.manifest.get('decode_panel_hbm_size',(path/'golden.bin').stat().st_size))

    def save(self, path):
        path.mkdir()
        for f in self.path.iterdir():
            if f.suffix == '.bin' or f.name in ('schedule_env.json','layout.json','planner_audit.json','workspace_plan_audit.json'):
                planner.link_input(f,path/f.name)
        write(path/'manifest.json',self.manifest)
        return path/'program.bin'


def allocated(path):
    return sum(p.lstat().st_blocks*512 for p in path.rglob('*')
               if not p.is_relative_to(path/'volatile'))


def budget(path, copy_limit, projected=0):
    free = shutil.disk_usage(path).free
    reserve = max(GIB, free//20)
    if free-reserve < projected or allocated(path)+projected > copy_limit:
        raise ValueError('Dynamic disk budget would be exceeded')


def runtime_env(campaign):
    vol = campaign/'volatile'
    env = {'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','HOME':str(vol),
           'TMPDIR':str(vol),'OMPI_MCA_orte_tmpdir_base':str(vol),
           'PYTHONPATH':str(PROJECT),'PYTHONDONTWRITEBYTECODE':'1',
           'OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1'}
    return env


def run_campaign(name, shape, cases, limit, smoke=False, retry_startup=False,
                 jobs=1, allow_idealized=False, candidate_lib_dir=None,
                 sfu_timing_profile='legacy'):
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*',name):
        raise ValueError('Invalid campaign name')
    if smoke and shape!='s17':
        raise ValueError('Exact smoke acceptance is registered only for s17')
    cases=[(shape,case) for case in cases] if shape else cases
    cases=[(*case,sfu_timing_profile) if len(case)==2 else tuple(case) for case in cases]
    if not cases or len(set(cases))!=len(cases) or limit<=0 or any(
            not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*',s)
            or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*',c)
            or profile not in PROFILES for s,c,profile in cases):
        raise ValueError('Invalid or duplicate campaign cases')
    if not candidate_lib_dir and any(profile!='legacy' for _,_,profile in cases):
        raise ValueError('rtl_v1 requires explicit candidate libraries')
    campaign = RUNS/name
    if candidate_lib_dir:
        candidate_lib_dir=Path(candidate_lib_dir).resolve(strict=True)
        if not candidate_lib_dir.is_relative_to(campaign) or candidate_lib_dir==campaign:
            raise ValueError('Candidate library directory must be under the campaign')
        if retry_startup:
            raise ValueError('The registered startup retry uses locked libraries')

    if RESULTS.resolve()!=RESULTS or RUNS.is_symlink():
        raise ValueError('Unsafe result path')
    RUNS.mkdir(exist_ok=True)
    attempt = 0
    if retry_startup:
        startup_log = campaign/'s17-off/sst.log'
        failure_dirs = sorted((campaign/'s17-off').glob('retry-*'))
        if (not smoke or (campaign/'acceptance.json').exists()
                or (campaign/'s17-on').exists()
                or any((p/'pair_result.json').exists() for p in failure_dirs)
                or 'ERROR: Directory specified with --output-directory' not in startup_log.read_text()):
            raise ValueError('Only the recorded incomplete S17 case may be retried')
        attempt = len(failure_dirs)+1
    else:
        campaign.mkdir(exist_ok=bool(candidate_lib_dir))
        (campaign/'volatile').mkdir()
    commands = ['/usr/bin/bwrap','--die-with-parent','--unshare-net','--ro-bind','/','/',
                '--proc','/proc','--dev','/dev','--tmpfs',str(RESULTS),
                '--dir',str(RUNS),'--bind',str(campaign),str(campaign),
                '--tmpfs',str(campaign/'volatile'),'--chdir',str(PROJECT),
                sys.executable,'-B','-m','experiment.paper.runner',name,str(limit),
                '--jobs',str(jobs),*(':'.join(case) for case in cases)]
    if candidate_lib_dir:
        commands.extend(['--candidate-lib-dir',str(candidate_lib_dir)])
    if smoke:
        commands.append('--smoke')
    if attempt:
        commands.extend(['--attempt',str(attempt)])
    if allow_idealized:
        commands.append('--allow-idealized')
    subprocess.run(commands,cwd=PROJECT,env=runtime_env(campaign),check=True)
    return read(campaign/'acceptance.json')


def library_inputs(registry, candidate=None):
    lib = candidate or registry.build_locked()
    result = {}
    for name in REQUIRED_LIBRARIES:
        path = lib/name
        canonical = path.resolve(strict=True)
        if candidate and name in ('libgolem.so','libhybrid.so'):
            if canonical != path or not path.is_file():
                raise ValueError(f'Candidate library must be a regular file: {path}')
        else:
            frozen = registry.verify(f'build_locked/lib/{name}')
            if canonical != frozen and digest(canonical) != registry.index['assets'][f'build_locked/lib/{name}']['sha256']:
                raise ValueError(f'Non-candidate library differs from frozen input: {path}')
        result[name] = canonical
    return lib, result


def trace_runtime(command, kwargs, terminal, registry, library, inputs):
    args = list(command)
    if (len(args)!=4 or args[0]!=registry.index['runtime']['sst'] or
            args[2] != '--lib-path='+str(library)):
        raise ValueError('Unexpected SST execution command')
    args[-1] = str(PAPER/'sst_entry.py')
    env = kwargs['env'].copy()
    env['LD_LIBRARY_PATH'] = str(library)
    env['PAPER_HBM_CONFIG'] = str(registry.verify(registry.index['runtime']['hbm_yaml']))
    env['HYBRID_BUILD_DIRECTORY'] = str(library)
    out = Path(env['HYBRID_PROGRAM']).parent
    args.insert(-1,'--output-directory='+str(out))
    attach = terminal/'sst-files.strace'
    subprocess.run(['/usr/bin/strace','-f','-yy','-s','360','-e','trace=%file,mmap',
                    '-o',str(attach),*args],**(kwargs|{'env':env,'cwd':out}))
    attest_runtime(attach, terminal, registry, library, inputs, args[0])


def attest_runtime(attach, terminal, registry, library, inputs, sst):
    listing = attach.read_bytes()
    yaml = str(registry.verify(registry.index['runtime']['hbm_yaml']))
    campaign = os.fsencode(terminal.relative_to(RUNS).parts[0])
    old = []
    result_path = re.compile(rb'experiment/results/paper_runs/([^/"<>\s]+)')
    for line in listing.splitlines():
        if OLD_RESULTS.search(line) or any(match != campaign for match in result_path.findall(line)):
            old.append(line)
    if old:
        raise ValueError(f'SST referenced {len(old)} historical result paths')
    mapped = {}
    for line in listing.splitlines():
        if b'mmap(' in line:
            for path in re.findall(rb'<(/[^<>]+?\.so(?:\.[0-9]+)*)>',line):
                mapped.setdefault(Path(os.fsdecode(path)),line.decode(errors='replace'))
    approved = set(inputs.values())
    system = tuple(map(Path,('/lib','/lib64','/usr/lib','/usr/lib64','/local/sstcore/lib',
                              '/local/packages/OpenMPI-4.1.6/lib')))
    unexpected = [str(path) for path in mapped if path not in approved and
                  not any(path.is_relative_to(prefix) for prefix in system)]
    if unexpected:
        raise ValueError(f'Unexpected non-system shared libraries: {unexpected}')
    loaded = {}
    for name, canonical in inputs.items():
        if canonical not in mapped:
            raise ValueError(f'Missing mmap proof for {canonical}')
        loaded[name] = dict(path=str(canonical),mmap_evidence=mapped[canonical])
    if os.fsencode(yaml) not in listing:
        raise ValueError('Missing pool YAML access')
    write(terminal/'runtime_paths.json',dict(loaded=loaded,hbm_yaml=yaml,historical_references=0,
          trace=attach.name,stable_sst=sst,environment_paths=dict(LD_LIBRARY_PATH=str(library)),
          provenance='kernel strace of SST process and descendants'))


def provenance(path,libraries,backend,registry,inputs):
    pins={name:digest(binary) for name,binary in inputs.items()}
    write(path/'provenance.json',dict(backend=backend,library_paths=list(map(str,libraries)),
          registry_sha256=digest(registry.root/'registry.json'),
          libraries=pins,
          hbm_yaml=str(registry.asset(registry.index['runtime']['hbm_yaml'])),
          configuration=str(PAPER/'sst_entry.py'),
          real_config_sha256=digest(PROJECT/'experiment/real_config.py'),
          program_sha256=digest(path/'program.bin'),golden_sha256=digest(path/'golden.bin')))


def prepare_case(registry,campaign,shape,case,smoke,attempt,allow_idealized,
                 profile='legacy',candidate=None):
    volatile = campaign/'volatile'
    case_tag = f'{shape}-{case}-{profile}' if candidate else f'{shape}-{case}'
    terminal = campaign/case_tag
    if attempt and case=='off':
        terminal=terminal/f'retry-{attempt:02d}'
    terminal.mkdir()
    plan = volatile/(case_tag+'-plan')
    scratch = volatile/case_tag
    with patch.dict(os.environ):
        if smoke:
            environment, expected = planner.wave_plan(registry,plan,case=='on')
        elif case in mixed.RECIPES:
            environment, expected = mixed.input_plan(registry,plan,shape,case)
        elif case=='prepared-mixed':
            environment, expected = planner.prepared_mixed_plan(registry,plan,shape)
        else:
            environment, expected = planner.paper_plan(registry,plan,shape,case,
                                                       allow_idealized=allow_idealized)
    planner.seal(plan,terminal/'plan_seal.json')
    return dict(shape=shape,case=case,profile=profile,plan=plan,scratch=scratch,terminal=terminal,
                environment=environment,expected=expected)


def check_pairs(plans):
    by_case={(p['shape'],p['case'],p['profile']):p for p in plans}
    for (shape,case,profile),sw in by_case.items():
        if case!='Ours-SW' or (shape,'Ours-Full',profile) not in by_case:
            continue
        full=by_case[(shape,'Ours-Full',profile)]
        a,b=(read(p['plan']/'manifest.json') for p in (sw,full))
        if a['config']['ltcm_slot_reuse_enable'] is not False or b['config'].pop('ltcm_slot_reuse_enable') is not True:
            raise ValueError('Invalid software/hardware ablation flags')
        del a['config']['ltcm_slot_reuse_enable']
        x,y=(read(p['terminal']/'plan_seal.json')['files'] for p in (sw,full))
        common={k:v for k,v in y.items() if k not in ('manifest.json','ltcm_workspace_slots.bin','workspace_plan_audit.json')}
        if a!=b or common!={k:v for k,v in x.items() if k!='manifest.json'}:
            raise ValueError(f'{shape} ablation differs outside the slot contract')


def do_case(p,*,registry,campaign,limit,case_limit,library,inputs):
    planner.expose_core()
    import run

    shape,case,plan,scratch,terminal,environment,expected=(p[k] for k in
        ('shape','case','plan','scratch','terminal','environment','expected'))
    case_tag=terminal.name
    budget(campaign,limit,128<<20)
    sealed=read(terminal/'plan_seal.json')['files']
    if any(digest(plan/n)!=h for n,h in sealed.items()):
        raise ValueError(f'{case_tag} plan seal mismatch')
    print(f'START {case_tag}',flush=True)
    lib = library
    env = runtime_env(campaign)|environment|{'HYBRID_BUILD_DIRECTORY':str(lib),'LD_LIBRARY_PATH':str(lib),
                                              'HYBRID_SFU_TIMING_PROFILE':p['profile']}
    with patch.dict(os.environ,env,clear=True), \
         patch.object(run,'build',lambda:lib), \
         patch.object(run,'network_libraries',list), \
         patch.object(run,'prepare_hbm',run.prepare_private_hbm), \
         patch.object(run,'record_provenance',lambda path,libraries,backend:provenance(path,libraries,backend,registry,inputs)), \
         patch.object(run,'subprocess',argparse.Namespace(STDOUT=subprocess.STDOUT,
             run=lambda command,**kwargs:trace_runtime(command,kwargs,terminal,registry,lib,inputs))):
        try:
            run.run_prepared(Prepared(plan),scratch,nodes_only=True,sim_timeout=3600,max_cycles=10**10)
            result = metrics.collect(scratch,case,shape)
            if expected:
                for k,v in expected.items():
                    if result[k]!=v:
                        raise ValueError(f'{case_tag} acceptance differs for {k}: {result[k]} vs {v}')
            persist_case(plan, scratch, terminal, result, lib,
                         limit-allocated(campaign) if case in mixed.RECIPES else case_limit, p['profile'])
            print(f"DONE {case_tag} {result['status']} {result['ttft_cycles']} cycles",flush=True)
            return result
        finally:
            if scratch.is_dir():
                for p in sorted(scratch.iterdir()):
                    if p.is_file() and not p.is_symlink() and not p.name.startswith(('hbm_init_node','hbm_out_node')):
                        if case in mixed.RECIPES and p.suffix in ('.log','.csv','.bin'):
                            with p.open('rb') as source, gzip.open(terminal/(p.name+'.gz'),'xb',compresslevel=1) as target:
                                shutil.copyfileobj(source,target)
                            budget(campaign,limit)
                        else:
                            budget(campaign,limit,p.stat().st_blocks*512)
                            if case not in mixed.RECIPES and allocated(terminal)+p.stat().st_blocks*512>case_limit:
                                raise ValueError(f'{case_tag} exceeded its retained output budget')
                            shutil.copyfile(p,terminal/p.name)


def persist_case(plan, scratch, terminal, result, library, case_limit, profile):
    backing = {}
    for node in range(4):
        initial=scratch/f'hbm_init_node{node}.bin'
        final=scratch/f'hbm_out_node{node}.bin'
        packed=terminal/f'hbm_out_node{node}.pages'
        room=case_limit-allocated(terminal)
        backing[str(node)] = delta.pack(initial,final,packed,max_output_bytes=room)
        delta.verify(initial,final,packed,backing[str(node)])
    write(terminal/'hbm_archive.json',dict(format='zlib pages <u64 offset,u32 size,payload>',
          initialization='Recreate round-robin 4 KiB nodes from the registered program and manifest',
          base_size_source='manifest config hbm_node_mib', program_sha256=digest(plan/'program.bin'),
          nodes=backing,complete_byte_reconstruction_verified=True))
    if (plan/'ltcm_workspace_slots.bin').is_file():
        shutil.copyfile(plan/'ltcm_workspace_slots.bin',terminal/'ltcm_workspace_slots.bin')
    result.update(path=str(terminal),sfu_timing_profile=profile,build_libgolem_sha256=digest(library/'libgolem.so'),
                  build_libhybrid_sha256=digest(library/'libhybrid.so'))
    write(terminal/'pair_result.json',result)


def run_record(p,**kwargs):
    try:
        return do_case(p,**kwargs)
    except Exception as error:
        manifest=read(p['plan']/'manifest.json')
        failure=dict(status='FAILED',case=p['case'],shape=p['shape'],
                     workload_id=p['shape'],sfu_timing_profile=p['profile'],path=str(p['terminal']),reason=str(error),
                     sensitivity_only=manifest.get('sensitivity_only',False),
                     hardware_qualified=manifest.get('hardware_qualified',True),
                     directory_entries=manifest['config'].get('ltcm_directory_entries'),
                     attention_directory_headroom=manifest['config'].get('ltcm_attention_directory_headroom'))
        write(p['terminal']/'failure.json',dict(result=failure,traceback=traceback.format_exc()))
        print(f"FAIL {p['shape']}-{p['case']} {error}",flush=True)
        return failure


def attach_allocation_deltas(results):
    by_case={(r.get('workload_id'),r['case'],r.get('sfu_timing_profile','legacy')):r
             for r in results if r['status']!='FAILED'}
    for (shape,case,profile),full in by_case.items():
        if case!='Ours-Full' or (shape,'Ours-SW',profile) not in by_case:
            continue
        before=by_case[(shape,'Ours-SW',profile)]['allocations']
        full['physical_allocation_reduction']=before-full['allocations']
        full['physical_allocation_reduction_pct']=100*(before-full['allocations'])/before if before else None


def inside():
    parser=argparse.ArgumentParser()
    parser.add_argument('campaign')
    parser.add_argument('limit',type=int)
    parser.add_argument('cases',nargs='+')
    parser.add_argument('--smoke',action='store_true')
    parser.add_argument('--attempt',type=int,default=0)
    parser.add_argument('--jobs',type=int,default=1)
    parser.add_argument('--allow-idealized',action='store_true')
    parser.add_argument('--candidate-lib-dir',type=Path)
    args=parser.parse_intermixed_args()
    campaign=RUNS/args.campaign
    if sorted(p.name for p in RESULTS.iterdir())!=['paper_runs'] or not (campaign/'volatile').is_mount():
        raise ValueError('Historical result directories must be masked and backing must be volatile')
    registry=Registry()
    if shutil.disk_usage(campaign/'volatile').free < 12*GIB:
        raise ValueError('Insufficient volatile scratch capacity')
    pairs=[item.split(':') for item in args.cases]
    candidate=args.candidate_lib_dir
    library,inputs=library_inputs(registry,candidate)
    plans=[prepare_case(registry,campaign,s,c,args.smoke,args.attempt,args.allow_idealized,profile,candidate)
           for s,c,profile in pairs]
    check_pairs(plans)
    write(campaign/'campaign_plan_seal.json',dict(plan_seals={
        p["terminal"].name:digest(p['terminal']/'plan_seal.json') for p in plans},
        all_plans_before_first_sst=True, profile_inputs=[], timing_inputs=[],
        persistent_budget_bytes=args.limit))
    print(f'SEALED {len(plans)} before SST',flush=True)
    case_limit=(args.limit-allocated(campaign)-8*1024*1024)//len(plans)
    execute=partial(run_record,registry=registry,campaign=campaign,
                    limit=args.limit,case_limit=case_limit,library=library,inputs=inputs)
    if args.jobs==1:
        results=list(map(execute,plans))
    else:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            results=list(pool.map(execute,plans))
    attach_allocation_deltas(results)
    budget(campaign,args.limit)
    with (campaign/'summary.csv').open('x',newline='') as out:
        csvout=csv.DictWriter(out,fieldnames=list(dict.fromkeys(k for r in results for k in r)))
        csvout.writeheader()
        csvout.writerows(results)
    write(campaign/'acceptance.json',dict(cases=results,masked_history=True,
          allocated_bytes=allocated(campaign),persisted_hbm_format='verified page deltas'))
    if any(r['status']=='FAILED' for r in results):
        raise SystemExit(1)


if __name__=='__main__':
    inside()
