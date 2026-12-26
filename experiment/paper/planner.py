"""Freeze the paper configuration and emit existing planner formats."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from .baselines import RECIPES, configuration, coupled_settings, qualification
from .delta import materialize
from .registry import digest, read, write


EXPERIMENT = Path(__file__).resolve().parents[1]


def expose_core():
    for path in (EXPERIMENT, EXPERIMENT / 'static_prefill'):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def link_input(source, destination):
    destination.symlink_to(source.resolve(strict=True))


def wave_plan(registry, path, enabled):
    expose_core()
    from global_memory_planner import emit_workspace_slots

    name = registry.index['smoke_recipe']
    wave = registry.asset(name+'/lock.json').parent
    lock = read(registry.verify(name+'/lock.json'))
    base = registry.verify('workloads/s17/program.bin')
    golden = registry.verify('workloads/s17/golden.bin')
    if digest(base) != lock['base_program_sha256'] or digest(golden) != lock['golden_sha256']:
        raise ValueError('Wave backing does not match its frozen base')
    path.mkdir()
    materialize(base, registry.verify(name+'/program.pages'), path/'program.bin', lock['program_sha256'])
    link_input(golden,path/'golden.bin')
    for p in sorted(wave.glob('*.bin')):
        link_input(registry.verify(name+'/'+p.name),path/p.name)
    manifest = read(registry.verify(name+'/manifest.json'))
    cfg = manifest['config']
    if (cfg['prompt'],cfg['layers'],cfg['decode'],cfg['workers'],cfg['managers'],
        cfg['ltcm_directory_entries'],cfg['ltcm_segments'],cfg['ltcm_page_bytes'],
        cfg['ltcm_rtl_stream'],cfg['ltcm_single_page_commit']) != (17,1,0,16,4,72,4,4096,True,True):
        raise ValueError('Wave control hardware contract changed')
    environment = read(registry.verify(name+'/schedule_env.json'))
    cfg['ltcm_slot_reuse_enable'] = enabled
    write(path/'manifest.json',manifest)
    write(path/'schedule_env.json',environment)
    if enabled:
        emit_workspace_slots(path,path)
        if digest(path/'ltcm_workspace_slots.bin') != lock['workspace_slots_sha256']:
            raise ValueError('Blind workspace plan differs from the registered campaign')
    return environment, lock['expected']['on' if enabled else 'off']


def paper_plan(registry, path, shape, case, *, allow_idealized=False):
    expose_core()
    from architecture import LTCM_BASE_CONFIG
    from global_memory_planner import GlobalMemoryPlanner, HardwareContract, emit_image, emit_workspace_slots
    from graph import read_tasks

    recipe = RECIPES[case]
    labels = qualification(case, allow_idealized)
    src = registry.workload(shape)
    program = registry.verify(f'workloads/{shape}/program.bin')
    golden = registry.verify(f'workloads/{shape}/golden.bin')
    with (src/'manifest.json').open() as stream:
        manifest = json.load(stream)
    cfg = manifest['config']
    if cfg.get('decode'):
        raise ValueError('A mixed-request workload needs a registered phase-capable planner and metric adapter')
    wave_name = registry.index['smoke_recipe']
    wave = read(registry.verify(wave_name+'/manifest.json'))['config']
    cfg = configuration(cfg,case,LTCM_BASE_CONFIG,wave=wave,allow_idealized=allow_idealized)
    manifest['config'] = cfg
    manifest.update(labels)
    environment = read(registry.verify(wave_name+'/schedule_env.json'))
    environment.update(GOLEM_REUSE_WINDOW_RETAIN_A='1', GOLEM_REUSE_WINDOW_A_PREFETCH='1',
                       GOLEM_REUSE_WINDOW_EARLY_A='1', GOLEM_REUSE_WINDOW_B_WINDOW_BRIDGE='1',
                       GOLEM_RESOURCE_TRACE_COMPUTE_ONLY='1', GOLEM_SST_ENABLE_ALL_STATS='1')
    if not recipe.coupled:
        environment.update(GOLEM_HYBRID_WEIGHT_SHARE='0', GOLEM_FFN_ROTATE_RESIDENT='0',
                           GOLEM_HYBRID_WEIGHT_SHARE_TILED='0')
    if not recipe.dynamic:
        environment['GOLEM_LTCM_PROFILE'] = 'events'
    path.mkdir()
    header, tasks = read_tasks(program)
    hw = HardwareContract(cfg['workers'],cfg['managers'],directory_entries=recipe.directory_entries)
    model = GlobalMemoryPlanner(hw,version=max(1,recipe.planner_version))
    if case=='B0':
        link_input(program,path/'program.bin')
        link_input(golden,path/'golden.bin')
    else:
        permutations, mapping, evidence = model.lower_layout(tasks,manifest,header)
        emit_image(program,path/'program.bin',header,tasks,permutations,mapping)
        if not (mapping or permutations):
            link_input(golden,path/'golden.bin')
        else:
            emit_image(golden,path/'golden.bin',header,tasks,permutations,mapping,golden=True)
        if read_tasks(path/'program.bin')[1]!=tasks:
            raise ValueError('Materialized plan descriptors differ')
        write(path/'layout.json',evidence)
    expected = coupled_settings(cfg)
    plan = model.build(tasks,manifest,environment) if recipe.planner_version else None
    if recipe.coupled:
        found = coupled_settings(cfg)
        # Sharing is optional on graphs without a compatible residual reader set.
        if (recipe.residual_sharing and plan is not None
                and not plan.audit['directory']['enable_adjacent_extension']):
            expected['ltcm_share_residual_entries'] = False
        diff = sorted(k for k in expected.keys() | found.keys() if expected.get(k) != found.get(k))
        if diff:
            raise ValueError(f'{case} certified Wave contract differs: {diff}')
    if not all(k.startswith(('GOLEM_','HYBRID_')) and isinstance(v,str) for k,v in environment.items()):
        raise ValueError('Unexpected planner environment')
    os.environ.update(environment)
    if plan is None:
        from dataflow_plan import plan as encode
        from graph import Dependencies, Storage
        from ordering import ffn_placement, redundant_input_replicas

        skip_residency, skip_exchanges = set(), set()
        if case in ('B3','Ref'):
            dependencies=Dependencies(tasks,Storage(manifest['checks']),cfg['workers'])
            skip_residency=ffn_placement(dependencies,set(),keep_pairs=6 if case=='Ref' else 16)
            skip_exchanges=redundant_input_replicas(dependencies)
        inputs=SimpleNamespace(tasks=tasks,manifest=manifest,config=cfg,workers=cfg['workers'],
            checks=[(row['name'],SimpleNamespace(**row)) for row in manifest['checks']],
            cache_records=manifest['cache'],skip_residency=skip_residency,skip_exchanges=skip_exchanges)
        manifest['dataflow']=encode(inputs,path)
        if skip_residency:
            manifest['dataflow']['ffn_hbm']=sorted(skip_residency)
    else:
        plan.emit(path)
    write(path/'manifest.json',manifest)
    write(path/'schedule_env.json',environment)
    if recipe.slot_reuse:
        emit_workspace_slots(path,path)
    return environment, None


def prepared_mixed_plan(registry, path, shape):
    """Accept a registered mixed-request graph with compiler sidecars already sealed."""
    source = registry.workload(shape)
    prefix = f'workloads/{shape}'
    manifest = read(registry.verify(prefix+'/manifest.json'))
    config = manifest['config']
    if (manifest.get('paper_runtime_profile') != 'mixed-prepared-v1' or config.get('decode',0)<1
            or config.get('ltcm_slot_reuse_enable') or config.get('persistent_q_packed')):
        raise ValueError('Mixed execution requires a sealed mixed-prepared-v1 graph without Prefill-only leases')
    environment = read(registry.verify(prefix+'/schedule_env.json'))
    if any(not k.startswith(('GOLEM_','HYBRID_')) or not isinstance(v,str)
           for k,v in environment.items()):
        raise ValueError('Unapproved mixed runtime environment')
    if environment.get('HYBRID_PREFILL_ROCC') == '1':
        raise ValueError('Mixed profiles must use the locked host configuration')
    path.mkdir()
    for p in sorted(source.glob('*.bin')):
        if p.name.startswith('hbm_') or p.name=='output.bin':
            raise ValueError('Register inputs and plan sidecars separately from outputs')
        link_input(registry.verify(prefix+'/'+p.name),path/p.name)
    for n in ('program.bin','golden.bin','schedule.bin'):
        if not (path/n).is_file():
            raise ValueError(f'Mixed profile lacks {n}')
    write(path/'manifest.json',manifest)
    write(path/'schedule_env.json',environment)
    return environment, None


def seal(path, destination):
    files = {p.name:digest(p) for p in sorted(path.iterdir()) if p.is_file()}
    write(destination,dict(files=files,profile_inputs=[],timing_inputs=[]))
    return files
