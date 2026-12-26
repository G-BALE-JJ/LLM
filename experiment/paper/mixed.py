"""Lower a sealed mixed graph using independent Prefill and Decode phases."""
import json
import os
import shutil
import struct
from types import SimpleNamespace

from .baselines import configuration
from .planner import expose_core, link_input
from .registry import digest, read, write

RECIPES = {
    'B0-mixed': ('B0', False, False),
    'Ours-SW-mixed-scatter': ('Ours-SW', False, False),
    'Ours-SW-mixed-bcast': ('Ours-SW', False, True),
    'Ours-Full-mixed-bcast': ('Ours-Full', True, True),
    'Ours-Full-mixed-gqa1': ('Ours-Full', True, True),
    'Ours-Full-mixed-gqa4': ('Ours-Full', True, True),
}


def write_schedule(file, deps):
    with file.open('wb') as out:
        out.write(struct.pack('<Q', len(deps)))
        for row in deps:
            out.write(struct.pack(f'<{len(row)+1}Q',len(row),*row))


def add_phase_dependencies(tasks, dependencies, switch):
    """Seal the hardware mode and authoritative-KV ordering edges."""
    require=len(tasks)==len(dependencies) and tasks[switch][3]==7
    if not require:
        raise ValueError('Missing mixed phase boundary')
    commits={}
    current_step=-1
    for i,t in enumerate(tasks):
        if i==switch:
            dependencies[i]=[switch-1]
            continue
        if i>switch:
            if t[30]!=current_step:
                commits.clear()
                current_step=t[30]
            deps=set(dependencies[i])
            deps.add(switch)
            if t[3]==8:
                commits[t[4]]=i
                commits[t[5]]=i
            if t[3]==1 and t[16] in (1,2):
                # The appropriate per-head commit supplies the last append.
                # All append commits are already earlier in this step.
                if not commits:
                    raise ValueError('Decode attention precedes KV commit')
                deps.update(commits.values())
            dependencies[i]=sorted(deps)
    return dependencies


def shared_readonly_image(source, destination, manifest, header, tasks, model, seal):
    """Seal one common HBM payload with the aligned Prefill read-only placement."""
    from compiler import serialize

    tensors = {row['name']: row for row in manifest['checks']}
    lm, gamma = (tensors[name] for name in ('lm_head', 'final.gamma'))
    base = lm['address']
    page = model.hardware.page_bytes
    jobs = [t for t in tasks if t[2]==0 and base <= t[5] < base+lm['rows']*lm['rs']]
    if base % page == 0 or not jobs or any(not (t[3]==1 and t[31] and t[38]) for t in jobs):
        return source, header

    grain = model.capability.hbm_nodes * model.capability.hbm_stripe_bytes
    size = header[3]
    gamma_at = size + (gamma['address']-size) % grain
    gamma_end = gamma_at + gamma['rows']*gamma['rs']
    aligned_lm = base - base % page
    lm_at = gamma_end + (aligned_lm-gamma_end) % grain
    new_size = lm_at + lm['rows']*lm['rs']
    if new_size > model.capability.hbm_nodes * (manifest['config']['hbm_node_mib'] << 20):
        raise ValueError('Aligned mixed read-only tensors exceed the existing HBM capacity')
    copies = (
        (gamma, dict(gamma, name='prefill.final_gamma_aligned', address=gamma_at)),
        (lm, dict(lm, name='prefill.lm_head_aligned', address=lm_at)),
    )
    record = dict(source_seal=seal['files'], size_bytes=new_size, copies=[
        dict(source=old['address'], destination=new['address'], bytes=old['rows']*old['rs'])
        for old, new in copies])
    if not destination.exists():
        destination.mkdir()
        serialize(destination/'program.bin', source, header, tasks)
        shutil.copyfile(source/'golden.bin', destination/'golden.bin')
        with (destination/'program.bin').open('r+b') as program, \
             (destination/'golden.bin').open('r+b') as golden, \
             (source/'program.bin').open('rb') as source_program, \
             (source/'golden.bin').open('rb') as source_golden:
            for old, new in copies:
                length = old['rows']*old['rs']
                source_program.seek(32+old['address'])
                source_golden.seek(old['address'])
                program.seek(32+new['address'])
                golden.seek(new['address'])
                while length:
                    count = min(length, 4<<20)
                    payload = source_program.read(count)
                    if len(payload)!=count or source_golden.read(count)!=payload:
                        raise ValueError('Aligned tensor must be initialized, immutable, and oracle-exact')
                    program.write(payload)
                    golden.write(payload)
                    length -= count
            program.seek(0)
            program.write(struct.pack('<4Q', *header[:3], new_size))
            program.seek(32+new_size)
            for task in tasks:
                program.write(struct.pack('<40Q', *task))
        write(destination/'readonly_placement.json', record)
    elif read(destination/'readonly_placement.json') != record:
        raise ValueError('Common HBM layout differs from the sealed source')
    manifest['checks'].extend(new for _,new in copies)
    manifest['prefill_readonly_placement'] = record
    return destination, (*header[:3],new_size)


def append_decode_residency(prefill, full, switch):
    """Append Phase 1 placements with the exact reader lists from the full DAG."""
    from graph import require, take, words

    count = 0
    records = bytearray()
    reader_lists = bytearray()
    resident = words(full/'residency.bin')
    readers = words(full/'ltcm_objects.bin')
    entries = next(resident)
    require((next(readers),next(readers))==(1,entries), 'Mixed residency object table count')
    for _ in range(entries):
        entry = tuple(next(resident) for _ in range(9))
        users = take(readers)
        if entry[0] > switch:
            require(all(user > entry[0] for user in users), 'Invalid Decode reader order')
            records.extend(struct.pack('<9Q',*entry))
            reader_lists.extend(struct.pack(f'<{len(users)+1}Q',len(users),*users))
            count += 1
    require(next(resident,None) is None and next(readers,None) is None,
            'Trailing mixed residency object records')
    for name, words_in_header, suffix in (('residency.bin',1,records),('ltcm_objects.bin',2,reader_lists)):
        path = prefill/name
        data = bytearray(path.read_bytes())
        count_offset = 8*(words_in_header-1)
        initial, = struct.unpack_from('<Q',data,count_offset)
        struct.pack_into('<Q',data,count_offset,initial+count)
        data.extend(suffix)
        path.write_bytes(data)
    return count


def decode_output_leases(path, tasks, deps, switch, reserved_slots):
    from global_memory_planner import WorkspaceLeaseObject, workspace_lease_chains
    from graph import take, words

    ancestors = [0]*len(tasks)
    for i in range(switch+1,len(tasks)):
        for j in deps[i]:
            ancestors[i] |= (1 << j) | ancestors[j]
    resident = words(path/'residency.bin')
    readers = words(path/'ltcm_objects.bin')
    count = next(resident)
    if (next(readers),next(readers))!=(1,count):
        raise ValueError('Invalid Decode lease input')
    objects = []
    for _ in range(count):
        i,_,_,address,rows,cols,_,_,elem = (next(resident) for _ in range(9))
        users = tuple(take(readers))
        task = tasks[i]
        # PV may be allocated by the paired recurrence reservation. Keep it
        # on the existing path so the allocation and release ACK still agree.
        isolated = task[3]==4 or (task[3],task[16]) in ((1,1),(2,3))
        if i>switch and isolated:
            objects.append(WorkspaceLeaseObject(task[1],i,6,rows*cols*elem,address,users))
    for chains in workspace_lease_chains(objects,ancestors,capacity=16-reserved_slots).values():
        for slot,chain in enumerate(chains,reserved_slots):
            for obj in chain:
                yield obj.producer,obj.use,obj.address,slot


def input_plan(registry, path, shape, recipe):
    expose_core()
    from architecture import LTCM_BASE_CONFIG
    from dataflow_plan import plan as encode
    from global_memory_planner import (GlobalMemoryPlanner, HardwareContract, emit_image,
                                       emit_workspace_slots)
    from graph import read_tasks, schedule

    base,leases,broadcast=RECIPES[recipe]
    panel = recipe=='Ours-Full-mixed-gqa4'
    decode_residency = panel or recipe=='Ours-Full-mixed-gqa1'
    source=next(parent/'inputs'/shape for parent in path.parents
                if (parent/'inputs'/shape/'input_seal.json').is_file())
    sealed=read(source/'input_seal.json')
    if any(digest(source/name)!=sha for name,sha in sealed['files'].items()):
        raise ValueError('Unsealed mixed input')
    manifest=read(source/'manifest.json')
    header,tasks=read_tasks(source/'program.bin')
    original_decode = [t[1:] for t in tasks if t[2]]
    switch,=(i for i,t in enumerate(tasks) if t[3]==7)
    config=manifest['config']
    if (config['layers'],config['workers'])!=(1,16) or config['decode'] not in (2,4):
        raise ValueError('Invalid mixed graph geometry')
    wave=registry.index['smoke_recipe']
    wf=read(registry.verify(wave+'/manifest.json'))['config']
    cfg=configuration(config,base,LTCM_BASE_CONFIG,wave=wf)
    cfg.update(optimized_dataflow=True,ltcm_kv_cache_slots=16)
    env=read(registry.verify(wave+'/schedule_env.json'))
    env.update(GOLEM_REUSE_WINDOW_RETAIN_A='1',GOLEM_REUSE_WINDOW_A_PREFETCH='1',
               GOLEM_REUSE_WINDOW_EARLY_A='1',GOLEM_REUSE_WINDOW_B_WINDOW_BRIDGE='1',
               GOLEM_RESOURCE_TRACE_COMPUTE_ONLY='1',GOLEM_SST_ENABLE_ALL_STATS='1')
    if base=='B0':
        env.update(GOLEM_HYBRID_WEIGHT_SHARE='0',GOLEM_FFN_ROTATE_RESIDENT='0',
                   GOLEM_HYBRID_WEIGHT_SHARE_TILED='0',GOLEM_LTCM_PROFILE='events')
    path.mkdir()
    full=path.with_name(path.name+'-dependencies')
    full.mkdir()
    model=GlobalMemoryPlanner(HardwareContract(16,4),version=3)
    workspace = base != 'B0'
    image_source, header = shared_readonly_image(
        source, path.parent/(shape+'-common-input'), manifest, header, tasks, model, sealed)
    if workspace:
        # Replay only the phase-0 frontend.  The phase-aware flag keeps
        # Decode descriptors and their GEMV mapping unchanged while the
        # accepted Prefill pipeline, vector spread and FFN N tiling run on the
        # same full request image.
        from architecture import PREFILL_FFN_TILE_N, PREFILL_SELECTED_CONFIG
        from replay_pipeline import Replay
        from scheduling import spread_vectors, tile_ffn_producers
        os.environ.update(env)
        replay=Replay(source,pipeline=True,prefill=True,retain_prefill_input=True,
                      prefill_n_split=True,exact_dependencies=True,
                      phase_aware_mixed=True)
        spread_vectors(replay)
        tile_ffn_producers(replay,PREFILL_FFN_TILE_N)
        tasks=replay.tasks
        switch,=(i for i,t in enumerate(tasks) if t[3]==7)
        cfg.update({k:v for k,v in replay.config.items()
                    if k.startswith(('attention_', 'ffn_', 'prefill_', 'gemv_', 'packed_',
                                     'retain_', 'exact_', 'phase_aware_'))})
        cfg.update(PREFILL_SELECTED_CONFIG, ltcm_slot_reuse_enable=True)
        cfg['attention_kv_affinity'] = bool(cfg['attention_kv_affinity_jobs'])
        cfg['decode']=config['decode']
        if decode_residency:
            cfg['decode_residency']=True
        manifest['config']=cfg
    else:
        link_input(image_source/'program.bin',path/'program.bin')
        link_input(image_source/'golden.bin',path/'golden.bin')
    manifest['tasks']=len(tasks)
    manifest['waves']=1+max(t[0] for t in tasks)
    if workspace:
        layout_tasks = tasks[:switch] if image_source != source else tasks
        permutations,mapping,layout=model.lower_layout(layout_tasks,manifest,header)
        if original_decode != [t[1:] for t in tasks if t[2]]:
            raise ValueError('Prefill layout changed a Decode descriptor')
        from attention import update_assignments
        from graph import Storage
        prefill_attention = {'attention': [r for r in manifest['attention'] if r['phase']==0]}
        update_assignments(prefill_attention, tasks[:switch], Storage(manifest['checks']))
        manifest['attention'] = prefill_attention['attention'] + [
            r for r in manifest['attention'] if r['phase']==1]
        image = path.parent / (shape+'-prefill-layout')
        if not image.exists():
            image.mkdir()
            emit_image(image_source/'program.bin',image/'program.bin',header,tasks,permutations,mapping)
            emit_image(image_source/'golden.bin',image/'golden.bin',header,tasks,permutations,mapping,golden=True)
        if read_tasks(image/'program.bin')[1] != tasks:
            raise ValueError('Shared mixed input has different descriptors')
        if not panel:
            link_input(image/'program.bin',path/'program.bin')
        link_input(image/'golden.bin',path/'golden.bin')
        write(path/'layout.json',layout)
    checks=[(row['name'],SimpleNamespace(**row)) for row in manifest['checks']]
    temporary=dict(cfg)
    # This pass is used solely for data dependencies outside the Prefill phase.
    temporary.update({k:False for k in temporary if k.startswith(('ltcm_prefill_', 'ltcm_peer_'))})
    os.environ.update(env)
    full_manifest=encode(SimpleNamespace(
        tasks=tasks, config=temporary, checks=checks, workers=16, cache_records=manifest['cache'],
        skip_residency=(),skip_exchanges=()),full)
    deps=schedule(full)
    if panel:
        from .decode_panel import describe, lower
        from compiler import serialize
        from graph import require

        sidecar = describe(tasks,manifest,add_phase_dependencies(tasks,deps,switch),4)
        original_header,_ = read_tasks(image/'program.bin')
        tasks = lower(tasks,manifest,sidecar,original_header[3])
        panel_size = manifest['decode_panel_hbm_size']
        require(panel_size <= 4*(cfg['hbm_node_mib']<<20), 'Decode panel views exceed HBM geometry')
        program = path/'program.bin'
        serialize(program,image,original_header,tasks)
        with program.open('r+b') as stream:
            stream.truncate(32+original_header[3])
            stream.seek(0)
            stream.write(struct.pack('<4Q',*original_header[:2],len(tasks),panel_size))
            stream.seek(32+panel_size)
            for task in tasks:
                stream.write(struct.pack('<40Q',*task))
        manifest.update(tasks=len(tasks),waves=1+max(t[0] for t in tasks))
        cfg['decode_gqa_panel']=True
        write(path/'decode_gqa_panel.json',sidecar)
        full=path.with_name(path.name+'-panel-dependencies')
        full.mkdir()
        checks += [(row['name'],SimpleNamespace(**row)) for row in manifest['decode_panel_storage_views']]
        full_manifest=encode(SimpleNamespace(
            tasks=tasks,config=temporary,checks=checks,workers=16,cache_records=manifest['cache'],
            skip_residency=(),skip_exchanges=()),full)
        deps=schedule(full)
    if base=='B0':
        link_input(full/'residency.bin',path/'residency.bin')
        manifest['dataflow']=full_manifest
        cfg.update({k:v for k,v in temporary.items() if k.startswith('attention_')})
    else:
        cfg['decode']=0
        manifest['config']=cfg
        selected=model.build(tasks[:switch],manifest,env)
        os.environ.update(env)
        selected.emit(path)
        deps[:switch]=schedule(path)
        write(path/'manifest.json',manifest)
        write(path/'schedule_env.json',env)
        emit_workspace_slots(path,path,tasks=tasks[:switch])
        slots=path/'ltcm_workspace_slots.bin'
        data=slots.read_bytes()
        version,_,count,fences=struct.unpack_from('<4Q',data)
        extra=[(i,use,0,use) for i,t in enumerate(tasks) if i>switch and t[3]==1 and t[31]
               for use in (0,1)] if leases else []
        if decode_residency:
            extra.extend((i,use,0,use) for i,t in enumerate(tasks)
                         if i>switch and t[3]==1 and t[16] in (1,2) and t[7]==1
                         and 0<t[8]<=64 and 0<t[9]<=64 for use in (0,1,2))
            if panel:
                for i,t in enumerate(tasks):
                    if i>switch and t[3]==1 and t[29]:
                        extra.extend(((i,0,0,3),(i,2,0,4)))
                        if t[16]==1:
                            extra.append((i,1,0,1))
            count_resident = append_decode_residency(path,full,switch)
            manifest['dataflow']['resident_outputs'] += count_resident
            manifest['dataflow']['decode_resident_outputs'] = count_resident
            extra.extend(decode_output_leases(path,tasks,deps,switch,5 if panel else 3))
        extra.sort()
        old_end=32+32*count
        slots.write_bytes(struct.pack('<4Q',version,len(tasks),count+len(extra),fences)+data[32:old_end]+
                          b''.join(struct.pack('<4Q',*row) for row in extra)+data[old_end:])
    cfg.update(decode=config['decode'],phase_aware_mixed=True,gemv_input_broadcast=broadcast,
               ltcm_slot_reuse_enable=workspace, decode_workspace_reuse=leases)
    manifest['config']=cfg
    manifest['paper_runtime_profile']='mixed-phase-aware-v1'
    manifest['dataflow']['dependency_edges']=sum(map(len,add_phase_dependencies(tasks,deps,switch)))
    write_schedule(path/'schedule.bin',deps)
    for name,value in (('manifest.json',manifest),('schedule_env.json',env)):
        target=path/name
        if target.exists():
            target.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
        else:
            write(target,value)
    return env,None
