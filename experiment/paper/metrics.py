"""Accepted full-request cycle counts and separately scoped body metrics."""
import csv
import re
from collections import Counter, defaultdict

from .planner import expose_core
from .registry import read


EXPECTED = {'s17': (305, 44018), 's512': (7249, 38477), 's1024': (26705, 94533)}


NA = 'N/A'
ROLES = ('activation', 'weight', 'accumulator', 'score', 'kv', 'dma', 'output', 'cohort')
GM_COUNTERS = {
    f'local_sram_{direction}_{name}': f'gmem_local_{direction}_{counter}'
    for direction in ('read', 'write')
    for name, counter in (('bytes', 'bytes'), ('requests', 'requests'),
                          ('queue_ticks', 'queue_cycles'))
}


def optional_json(path):
    return read(path) if path.is_file() else {}


def csv_rows(path):
    if path.is_file():
        with path.open(newline='') as stream:
            yield from csv.DictReader(stream, skipinitialspace=True)


def log_counters(path):
    """Use terminal reports once per core or node/channel pair."""
    gm, commands, residency = defaultdict(list), defaultdict(list), []
    if path.is_file():
        with path.open('rb') as stream:
            for line in stream:
                if not line.startswith((b'GOLEM_LOCAL_GM_STATS ', b'RAMULATOR2_COMMAND_SUMMARY ',
                                        b'[HYBRID_RESIDENCY] ')):
                    continue
                row = {k.decode(): int(v) for k, v in re.findall(rb'(\w+)=(\d+)(?=\s|$)', line)}
                if line.startswith(b'GOLEM_LOCAL_GM_STATS ') and 'core' in row:
                    gm[row['core']].append(row)
                elif line.startswith(b'RAMULATOR2_COMMAND_SUMMARY ') and {'node','channel'} <= row.keys():
                    commands[row['node'], row['channel']].append(row)
                elif line.startswith(b'[HYBRID_RESIDENCY] '):
                    residency.append(row)
    return gm, commands, residency


def sum_complete(records, name):
    if records and all(row.get(name) not in (None, '') for row in records):
        return sum(int(row[name]) for row in records)
    return NA


def collected_rows(path, workers):
    records = list(csv_rows(path))
    return records if sorted(int(row['worker']) for row in records) == list(range(workers)) else []


def divide(numerator, denominator, scale=1):
    if isinstance(numerator, (int, float)) and isinstance(denominator, (int, float)) and denominator > 0:
        return scale * numerator / denominator
    return NA


def add_bytes(a, b):
    return a + b if isinstance(a, int) and isinstance(b, int) else NA


def put(target, scope, **values):
    for key, value in values.items():
        target[key] = value
        target[key+'_scope'] = scope


def hbm_geometry(network):
    """Resolve a known backend profile or explicit resolved geometry."""
    if network.get('backend') != 'ramulator2':
        return None
    known = network.get('hbm_config') == 'hbm2e_2500.yaml'
    fields = (network.get('hbm_nodes'), network.get('hbm_channels_per_node',8 if known else None),
              network.get('hbm_bytes_per_command',32 if known else None),
              network.get('hbm_clock','1.25GHz' if known else ''),
              network.get('accelerator_clock',''))
    nodes, channels, width, memory_clock, accelerator_clock = fields

    def hz(clock):
        m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(Hz|MHz|GHz)', str(clock))
        return float(m[1])*{'Hz':1,'MHz':10**6,'GHz':10**9}[m[2]] if m else 0

    if all(isinstance(x,int) and x>0 for x in (nodes,channels,width)) and hz(memory_clock) and hz(accelerator_clock):
        return nodes,channels,width,nodes*channels*width*hz(memory_clock)/hz(accelerator_clock)
    return None


def sampled_occupancy(path, workers, start, end, page_bytes):
    groups = defaultdict(list)
    if end > start and page_bytes:
        for row in csv_rows(path/'trace.csv.ltcm_samples.csv'):
            cycle = int(row['cycle'])
            if start <= cycle < end:
                groups[cycle].append(row)
    points = sorted(groups)
    if not points or points[0]!=start or any(
        sorted(int(row['worker']) for row in group)!=list(range(workers)) for group in groups.values()
    ):
        return {field:NA for field in ('published_resident_bytes','occupied_frames',*(r+'_frames' for r in ROLES))}
    result={}
    for field in ('published_resident_bytes','occupied_frames',*(r+'_frames' for r in ROLES)):
        values=[sum_complete(groups[cycle],field) for cycle in points]
        area=sum((hi-lo)*v for lo,hi,v in zip(points,points[1:]+[end],values)) if NA not in values else NA
        result[field]=divide(area,workers*(end-start),1 if field=='published_resident_bytes' else page_bytes)
    return result


def phase_occupancy(path, cfg, start, end, windows):
    """Integrate physical GM frame occupancy over the sampled phase windows."""
    fields = ('attn_sram_avg_pct', 'attn_sram_peak_pct',
              'ffn_sram_avg_pct', 'ffn_sram_peak_pct', 'lm_sram_avg_pct')
    result = dict.fromkeys(fields, NA)
    workers = cfg['workers']
    capacity = cfg.get('ltcm', {}).get('gm_sram', {}).get('bytes')
    if not cfg.get('ltcm_segments') or not capacity or end <= start:
        return result

    groups = defaultdict(list)
    for row in csv_rows(path/'trace.csv.ltcm_samples.csv'):
        cycle = int(row['cycle'])
        if start <= cycle < end:
            groups[cycle].append(row)
    points = sorted(groups)
    if not points or points[0] != start or any(
        sorted(int(row['worker']) for row in group) != list(range(workers))
        or any(row.get(field) in (None, '') for row in group
               for field in ('occupied_frames', 'kv_frames'))
        for group in groups.values()
    ):
        return result

    areas, durations, peaks = Counter(), Counter(), Counter()
    for lo, hi in zip(points, points[1:] + [end]):
        group = groups[lo]
        frames = sum(int(row['occupied_frames']) for row in group)
        active = {}
        if any(int(row['kv_frames']) > 0 for row in group):
            active['attn'] = hi - lo
        for phase, (first, last) in windows.items():
            active[phase] = max(0, min(hi, last) - max(lo, first))
        for phase, duration in active.items():
            if duration:
                durations[phase] += duration
                areas[phase] += frames * duration
                peaks[phase] = max(peaks[phase], frames)

    scale = 100 * cfg.get('ltcm_page_bytes', 4096) / (workers * capacity)
    for phase in durations:
        result[f'{phase}_sram_avg_pct'] = scale * areas[phase] / durations[phase]
        if phase != 'lm':
            result[f'{phase}_sram_peak_pct'] = scale * peaks[phase]
    return result


def derived_metrics(path, *, program=None, manifest=None, performance=None):
    """Derive descriptor work and phase occupancy from saved, read-only evidence."""
    manifest = manifest if manifest is not None else read(path/'manifest.json')
    perf = performance if performance is not None else read(path/'performance.json')
    cfg = manifest['config']
    program = program if program is not None else path/'program.bin'
    start = perf.get('request_start_cycle', 0)
    end = start + (perf.get('ttft_cycles') or 0)
    macs, windows = NA, {}
    if program.is_file():
        expose_core()
        from audit import role
        from co_design_metrics_20261221 import BANDS
        from graph import Storage, read_tasks

        _, tasks = read_tasks(program)
        macs = sum(t[7] * t[8] * t[9] for t in tasks if t[3] == 1 and t[2] == 0)
        if cfg.get('ltcm_segments') and (path/'trace.csv.tasks.csv').is_file():
            storage = Storage(manifest['checks'])
            phase_by_role = {name: phase for phase in ('ffn', 'lm') for name in BANDS[phase]}
            for row in csv_rows(path/'trace.csv.tasks.csv'):
                task = tasks[int(row['task'])]
                if task[2] != 0:
                    continue
                phase = phase_by_role.get(role(task, storage).rsplit('.', 1)[-1])
                if phase is not None:
                    lo, hi = int(row['dispatch_cycle']), int(row['retire_cycle'])
                    first, last = windows.get(phase, (lo, hi))
                    windows[phase] = min(first, lo), max(last, hi)

    logical = perf.get('prefill', {})
    hbm_bytes = add_bytes(logical.get('hbm_read_bytes', NA), logical.get('hbm_write_bytes', NA))
    result = {}
    put(result, 'Prefill GEMM/GEMV descriptor M × N × K, includes nominal QK and PV',
        total_descriptor_macs=macs)
    put(result, 'Prefill nominal descriptor MACs / logical task-attributed HBM bytes',
        effective_arithmetic_intensity_mac_per_hbm_byte=divide(macs, hbm_bytes))
    occupancy = phase_occupancy(path, cfg, start, end, windows)
    for key, value in occupancy.items():
        window = ('any Worker has kv_frames > 0' if key.startswith('attn_')
                  else 'first phase task dispatch to last phase task retirement')
        put(result, 'Left-held physical occupied frames from complete Worker snapshots / total '
            'Worker GM SRAM capacity, within Prefill and '+window, **{key: value})
    return result


def hardware_metrics(path, *, manifest=None, performance=None):
    """Read saved counters without requiring HBM backing or changing the run."""
    manifest = manifest if manifest is not None else read(path/'manifest.json')
    perf = performance if performance is not None else read(path/'performance.json')
    cfg = manifest['config']
    net = optional_json(path/'resolved_network.json')
    workers = cfg['workers']
    gm_bytes = cfg.get('ltcm',{}).get('gm_sram',{}).get('bytes')
    ttft = perf.get('ttft_cycles') or 0
    prefill_only = cfg.get('decode') == 0
    start = perf.get('request_start_cycle',0)
    layer_limit = start + ttft
    logical = perf.get('prefill',{})
    hr,hw = (logical.get(f'hbm_{d}_bytes',NA) for d in ('read','write'))
    ht = add_bytes(hr,hw)
    out = {}
    put(out,'performance.json prefill logical task-attributed HBM bytes',hbm_read_bytes=hr,hbm_write_bytes=hw,hbm_total_bytes=ht)
    gm,commands,residency = log_counters(path/'sst.log')
    geo = hbm_geometry(net)
    expected = {(n,c) for n in range(geo[0]) for c in range(geo[1])} if geo else set()
    cmd_rows = [commands[k][0] for k in expected] if expected and expected==commands.keys() and all(
        len(commands[k])==1 for k in expected) else []
    rd,wr = sum_complete(cmd_rows,'rd'),sum_complete(cmd_rows,'wr')
    total = add_bytes(rd,wr)
    physical = total * geo[2] if total != NA else NA
    peak = geo[3] if geo else NA
    put(out,'sst.log RAMULATOR2_COMMAND_SUMMARY, terminal across complete node/channel grid',
        hbm_dram_rd_cmds=rd,hbm_dram_wr_cmds=wr,hbm_physical_dram_bytes=physical)
    put(out,'resolved HBM geometry and clock, nominal one column command per channel per controller tick',
        hbm_nominal_bytes_per_cycle=peak,
        hbm_channels_per_node=geo[1] if geo else NA,hbm_command_bytes=geo[2] if geo else NA)
    put(out,'logical Prefill bytes divided by TTFT and nominal HBM bytes/cycle',
        hbm_effective_bw_utilization_pct=divide(ht,ttft*peak if geo else NA,100))
    put(out,'terminal DRAM command payload divided by Prefill TTFT and nominal peak; pure Prefill only, includes terminal drain',
        hbm_physical_bw_utilization_pct=divide(physical,ttft*peak if geo and prefill_only else NA,100))
    put(out,'terminal DRAM command payload / logical Prefill bytes; pure Prefill only, distinct accounting boundaries',
        hbm_physical_to_logical_ratio=divide(physical,ht if prefill_only else NA))

    # real_config assigns worker LTCM core IDs [0, workers), then manager GM IDs.
    # Check that the saved SST component list actually contains those worker endpoints.
    endpoints={row['ComponentName'].strip() for row in csv_rows(path/'stats.csv')}
    worker_set=set(range(workers))
    endpoint_set={f'hybrid_request:ltcm[{i}]' for i in worker_set}
    gm_rows = [gm[i][0] for i in worker_set] if endpoint_set<=endpoints and all(
        len(gm[i])==1 for i in worker_set) else []
    local={name:sum_complete(gm_rows,key) for name,key in GM_COUNTERS.items()}
    lr,lw=(local[f'local_sram_{d}_bytes'] for d in ('read','write'))
    lt=add_bytes(lr,lw)
    put(out,'terminal GOLEM_LOCAL_GM_STATS for Worker golem.LTCM (GlobalMemoryImplement); successful local API payload; manager and private TE/SFU excluded',
        local_sram_read_bytes=lr, local_sram_write_bytes=lw, local_sram_total_bytes=lt)
    for d in ('read','write'):
        put(out,'GOLEM_LOCAL_GM_STATS accepted local API requests (not reserved pages or completions)',
            **{f'local_sram_{d}_requests':local[f'local_sram_{d}_requests']})
        ticks=local[f'local_sram_{d}_queue_ticks']
        put(out,'terminal GM request queue wait; SST ticks, converted using resolved ticks_per_cycle; overlaps across requests',
            **{f'local_sram_{d}_queue_ticks':ticks,
               f'local_sram_{d}_queue_cycles':divide(ticks,net.get('ticks_per_cycle',NA))})
        put(out,'full Worker GM local API service busy cycles unavailable; stats.csv busy union is attention-cluster-specific',
            **{f'local_sram_{d}_service_cycles':NA})
        bus=net.get('ltcm_local_bytes_per_cycle')
        ports=net.get(f'ltcm_{d}_ports')
        denom=workers*bus*ports*ttft if prefill_only and bus and ports else NA
        put(out,'terminal Worker GM completed payload / (workers × resolved port count × bytes/cycle × Prefill TTFT); pure Prefill only',
            **{f'local_sram_{d}_bw_util_pct':divide(local[f'local_sram_{d}_bytes'],denom,100)})
    put(out,'terminal local API payload / task-attributed logical Prefill HBM; pure Prefill only; includes DMA landing/extraction, not a reuse-only counter',
        onchip_to_offchip_traffic_ratio=divide(lt,ht if prefill_only else NA),
        onchip_read_share_pct=divide(lr,add_bytes(lr,hr) if prefill_only else NA,100))

    alloc=collected_rows(path/'trace.csv.ltcm.csv',workers) if cfg.get('ltcm_segments') else []
    page_bytes=cfg.get('ltcm_page_bytes',4096)
    snapshots=sampled_occupancy(path,workers,start,layer_limit,page_bytes) if alloc else {}
    claimed=sum_complete(alloc,'claimed_byte_cycles')
    norm=workers*ttft if prefill_only else NA
    put(out,'LTCMPageManager terminal time-integral of all allocated physical frames, including scratch, DMA, and closing occupancy',
        claimed_byte_cycles=claimed)
    put(out,'LTCMPageManager terminal time-integral of requested payload bytes; excludes page rounding',
        requested_byte_cycles=sum_complete(alloc,'requested_byte_cycles'))
    put(out,'terminal time-integral normalized by summed Worker allocator clock cycles, including drain',
        avg_claimed_sram_bytes_per_worker_allocator_window=divide(claimed,sum_complete(alloc,'cycles')))
    put(out,'terminal physical claimed byte-cycle integral normalized by workers × Prefill TTFT; includes end-of-run drain; pure Prefill only',
        avg_claimed_sram_bytes_per_worker=divide(claimed,norm),
        avg_claimed_sram_utilization_pct=divide(claimed,norm*gm_bytes if prefill_only and gm_bytes else NA,100))
    for role in ROLES:
        put(out,'physical claimed role byte-cycle integral normalized by workers × Prefill TTFT; dynamic allocator only',
            **{f'avg_claimed_{role}_bytes_per_worker':divide(sum_complete(alloc,role+'_byte_cycles'),norm)})
    for key, val in snapshots.items():
        put(out,'trace.csv.ltcm_samples.csv complete Worker snapshots; left-held TTFT time average, physical frames × page bytes',
            **{'sampled_'+key.replace('_frames','_bytes')+'_per_worker':val})
    for field in ('published_resident_bytes','occupied_frames',*(r+'_frames' for r in ROLES)):
        if field not in snapshots:
            put(out,'complete dynamic Worker snapshots unavailable',**{'sampled_'+field.replace('_frames','_bytes')+'_per_worker':NA})
    published=snapshots.get('published_resident_bytes',NA)
    published_scope='sampled dynamic live views only, left-held over TTFT'
    if not cfg.get('ltcm_segments') and ttft>0 and (path/'trace.csv.memory.csv').is_file():
        expose_core()
        from co_design_metrics_20261221 import static_metrics
        # The archived fixed-model helper integrates only acquire/release events.
        published=static_metrics(path,manifest,perf)['published_resident_avg_bytes']
        published_scope='fixed published view acquire/release integral, no private scratch or DMA pages'
    put(out,published_scope,published_resident_avg_bytes=published,
        published_resident_avg_bytes_per_worker=published)
    counters={short:sum_complete(alloc,long) for short,long in
              (('page_misses','capacity_misses'),('dir_misses','directory_misses'),('seg_misses','segment_misses'))}
    count=sum(counters.values()) if NA not in counters.values() else NA
    peak_frames=max((int(row['peak_frames']) for row in alloc),default=NA)
    peak_pct=divide(peak_frames,gm_bytes/page_bytes if gm_bytes else NA,100)
    dma=collected_rows_filtered_dma(path,workers) if alloc else []
    dma_waits={f'dma_{name}_wait':sum_complete(dma,key) for name,key in
               (('page','page_cycles'),('dir','directory_cycles'),('busy','busy_cycles'))}
    put(out,'sum Worker DMA mode 0 wait counters; overlapping worker-cycles',**dma_waits)
    put(out,'terminal dynamic allocator; capacity + directory + segment misses, does not add admission or DMA counters again',
        **counters,total_rejections=count,peak_frames_pct=peak_pct)
    put(out,'observed peak as percent of physical frames, only when zero allocator misses and zero DMA page wait',
        peak_safe_frames_pct=peak_pct if count==0 and dma_waits['dma_page_wait']==0 else NA)
    resident=sum_complete(residency,'read_bytes') if len(residency)==1 and prefill_only else NA
    put(out,'terminal HYBRID_RESIDENCY read_bytes; published-view consumer reads',
        resident_consumer_bytes=resident)
    put(out,'published-view consumer read bytes per million physical claimed byte-cycles; dynamic pure Prefill only',
        resident_turnover_bytes_per_mbyte_cycle=divide(resident,claimed,1e6) if prefill_only else NA)
    busy=sum_complete(alloc,'allocator_busy_cycles')
    put(out,'terminal allocator counts normalized by Prefill TTFT, worker busy-cycles summed over workers; pure Prefill only',
        allocations_per_1m_cycles=divide(sum_complete(alloc,'allocations'),ttft,1e6) if prefill_only else NA,
        allocator_busy_cycles_per_worker_pct=divide(busy,norm,100))
    leases=collected_rows(path/'trace.csv.ltcm.csv.workspace_slots.csv',workers) if cfg.get('ltcm_slot_reuse_enable') else []
    hits,cold=(sum_complete(leases,k) for k in ('hits','cold'))
    put(out,'terminal per-Worker workspace slot statistics, only when enabled and all workers present',
        lease_hits=hits,lease_hit_pct=divide(hits,add_bytes(hits,cold),100))
    tu=optional_json(path/'tu_utilization.json').get('phases',{})
    put(out,'tu_utilization.json phases.end_to_end native TU busy interval occupancy / total TU-cycle capacity',
        tu_busy_utilization_pct=tu.get('end_to_end',{}).get('compute_utilization_percent',NA))
    put(out,'tu_utilization.json phases.prefill native TU busy interval occupancy / Prefill TU-cycle capacity',
        tu_prefill_busy_utilization_pct=tu.get('prefill',{}).get('compute_utilization_percent',NA))
    put(out,'tu_utilization.json phases.decode native TU busy interval occupancy, when present',
        tu_decode_busy_utilization_pct=tu.get('decode',{}).get('compute_utilization_percent',NA))
    out.update(derived_metrics(path, manifest=manifest, performance=perf))
    return out


def collected_rows_filtered_dma(path, workers):
    records = [row for row in csv_rows(path/'trace.csv.ltcm.csv.dma.csv') if row['mode']=='0']
    return records if sorted(int(row['worker']) for row in records)==list(range(workers)) else []


def admission_busy(path):
    expose_core()
    from audit import rows
    return sum(row['event']=='reserve' and row['result']=='busy'
               for row in rows(path/'trace.csv.admission.csv'))


def collect(path, case, shape):
    expose_core()
    from audit import rows
    from co_design_metrics_20261221 import collect as accepted_metrics

    manifest = read(path/'manifest.json')
    cfg = manifest['config']
    perf = read(path/'performance.json')
    if cfg['decode']:
        return collect_mixed(path,case,shape,manifest,perf)
    tensors,token=EXPECTED.get(shape,(len(manifest['checks']),manifest['tokens'][0]))
    if len(manifest['checks'])!=tensors or manifest['tokens']!=[token]:
        raise ValueError(f'{shape} frozen tensor/token contract changed')
    result = accepted_metrics(path,case,cfg['prompt'],tensors,token)
    result['workload_id'] = shape
    result.update(sensitivity_only=manifest.get('sensitivity_only',False),
                  hardware_qualified=manifest.get('hardware_qualified',True),
                  directory_entries=cfg.get('ltcm_directory_entries'),
                  segments=cfg.get('ltcm_segments'), page_bytes=cfg.get('ltcm_page_bytes'),
                  attention_directory_headroom=cfg.get('ltcm_attention_directory_headroom'))
    result.update(transformer_body(path,path/'program.bin'))
    result['admission_busy_attempts'] = admission_busy(path) if cfg.get('ltcm_segments') else None
    result['effective_sram_utilization_pct'] = (
        100*result['published_resident_avg_bytes']/cfg['ltcm']['gm_sram']['bytes'])
    result['effective_sram_scope'] = result['published_scope']+' / per-worker GM capacity'
    hit = Counter()
    slots = path/'trace.csv.ltcm.csv.workspace_slots.csv'
    if cfg.get('ltcm_slot_reuse_enable'):
        workers=list(rows(slots))
        if sorted(int(row['worker']) for row in workers)!=list(range(cfg['workers'])):
            raise ValueError('Missing per-worker workspace slot statistics')
        for row in workers:
            hit.update({k:int(row[k]) for k in ('hits','cold','parks','evictions','drains')})
    result.update({f'lease_{k}':hit[k] for k in ('hits','cold','parks','evictions','drains')})
    result['lease_hit_pct'] = 100*hit['hits']/max(1,hit['hits']+hit['cold'])
    enhanced = hardware_metrics(path,manifest=manifest,performance=perf)
    # Preserve acceptance fields and separately scoped supplemental readings.
    for key, value in enhanced.items():
        result.setdefault(key,value)
    return result


def transformer_body(path, program):
    expose_core()
    from audit import role, rows
    from graph import Storage, read_tasks

    _, tasks = read_tasks(program)
    storage = Storage(read(path/'manifest.json')['checks'])
    timeline = [(r,role(tasks[int(r['task'])],storage)) for r in rows(path/'trace.csv.tasks.csv')]
    layer = [r for r,name in timeline if re.match(r'l\d+\.',name)]
    lm = [r for r,name in timeline if name=='logits']
    first = min(int(r['dispatch_cycle']) for r in layer)
    last = max(int(r['retire_cycle']) for r in layer)
    lm_first = min(int(r['dispatch_cycle']) for r in lm)
    lm_last = max(lm,key=lambda r:int(r['retire_cycle']))
    return dict(transformer_body_cycles=last-first,
                transformer_body_scope='first Transformer-layer dispatch to last Transformer-layer retirement',
                transformer_to_lm_dispatch_cycles=lm_first-first,
                first_transformer_dispatch_cycle=first,last_transformer_retire_cycle=last,
                first_lm_dispatch_cycle=lm_first,lm_last_worker=int(lm_last['worker']))


def _mixed_evidence(path, manifest, perf):
    import struct
    from graph import read_tasks
    cfg=manifest['config']
    _,tasks=read_tasks(path/'program.bin')
    by_cache={(r['layer'],r['head']):r for r in manifest['cache']}
    commits=set()
    with (path/'output.bin.kv_commits.bin').open('rb') as observed, (path/'golden.bin').open('rb') as golden:
        while header := observed.read(40):
            step,layer,head,length,dim=struct.unpack('<5Q',header)
            cache=by_cache[layer,head]
            key=step,layer,head
            if key in commits or step>cfg['decode'] or length!=cfg['prompt']+step or dim!=cache['dim']:
                raise ValueError(f'Invalid KV checkpoint {key}')
            commits.add(key)
            for name in ('k_address','v_address'):
                golden.seek(cache[name])
                if observed.read(length*dim*2)!=golden.read(length*dim*2):
                    raise ValueError(f'KV checkpoint differs: {key} {name}')
    if len(commits)!=(cfg['decode']+1)*len(by_cache):
        raise ValueError('Missing KV checkpoints')
    events=list(csv_rows(path/'events.csv'))
    acks=[row for row in events if row['event']=='mode_worker_ack']
    drain,begin,end=([int(row['cycle']) for row in events if row['event']==event]
                     for event in ('phase0_drained','mode_transition_begin','mode_transition_end'))
    if (len(drain),len(begin),len(end))!=(1,1,1) or not drain[0]<=begin[0]<=end[0]:
        raise ValueError('Missing mixed mode timing')
    if sorted(int(row['worker']) for row in acks)!=list(range(cfg['workers'])) or any(
            row['step']!='1' or not begin[0]<=int(row['cycle'])<=end[0] for row in acks):
        raise ValueError('Mode acknowledgements incomplete')
    traffic={}
    gm={}
    leases={}
    panel_acks={}
    with (path/'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[DECODE_PANEL_KV] '):
                report=dict(item.split('=',1) for item in line.decode().split()[1:])
                key=int(report['panel']),report['phase']
                if key in panel_acks:
                    raise ValueError('Duplicate Decode panel completion')
                panel_acks[key]=report
                continue
            if not line.startswith((b'[DECODE_GEMV_INPUT] ',b'[MIXED_WORKER_GM] ',b'[MIXED_WORKSPACE] ')):
                continue
            tag, rest=line.decode().split(maxsplit=1)
            r={name:int(value) for name,value in (x.split('=') for x in rest.split())}
            if tag=='[DECODE_GEMV_INPUT]':
                t=tasks[r['task']]
                sink=((t[8]+63)//64)*((t[9]+63)//64)*128
                if (r['task'] in traffic or not t[2] or r['sink']!=sink or
                        r['ingress']!=128*r['commands'] or r['weight_slots']>4 or
                        bool(r['broadcast'])!=bool(cfg['gemv_input_broadcast'])):
                    raise ValueError('GEMV input accounting does not reconcile')
                traffic[r['task']]=r
            elif tag=='[MIXED_WORKER_GM]':
                gm[r['boundary'],r['core']]=r
            else:
                leases[r['phase'],r['core']]=r
    if cfg['ltcm_slot_reuse_enable'] and len(leases)!=2*cfg['workers']:
        raise ValueError('Missing per-phase hardware lease statistics')
    tu=read(path/'tu_utilization.json')['phases']
    result=dict(kv_bitwise_checkpoints=len(commits),mode_acks=len(acks),
                gemv_input_ingress_bytes=sum(r['ingress'] for r in traffic.values()),
                gemv_input_sink_bytes=sum(r['sink'] for r in traffic.values()),
                gemv_input_commands=sum(r['commands'] for r in traffic.values()),
                decode_gemv_jobs=len(traffic))
    if cfg.get('decode_gqa_panel'):
        expected={(t[29], 'qk' if t[16]==1 else 'pv'): t for t in tasks
                  if t[2]==1 and t[3]==1 and t[29]}
        if len(expected)==0 or panel_acks.keys()!=expected.keys():
            raise ValueError('Incomplete Decode panel acknowledgement lifetimes')
        actual_reads={}
        for detail, traffic_row in zip(csv_rows(path/'trace.csv.tasks.csv'),
                                       csv_rows(path/'trace.csv'),strict=True):
            if (detail['worker'],detail['retire_cycle'])!=(traffic_row['worker'],traffic_row['end_cycle']):
                raise ValueError('Cannot reconcile Decode panel task traffic')
            task=tasks[int(detail['task'])]
            if task[2]==1 and task[3]==1 and task[29]:
                actual_reads[task[29], 'qk' if task[16]==1 else 'pv']=int(traffic_row['hbm_read_bytes'])
        for key, task in expected.items():
            ack=panel_acks[key]
            if int(ack['bytes'])!=task[8]*task[9]*2 or int(ack['worker'])!=task[1]:
                raise ValueError('Decode panel operand dimensions disagree with completion')
            excess=actual_reads[key]-int(ack['bytes'])
            if not 0<=excess<=(task[7]*task[9]*2 if key[1]=='qk' else 0):
                raise ValueError('Decode panel caused unplanned K/V or P HBM reads')
            if key[1]=='pv':
                qk=panel_acks[key[0],'qk']
                if (ack['worker'],ack['handle'])!=(qk['worker'],qk['handle']) or int(ack['cycle'])<=int(qk['cycle']):
                    raise ValueError('Decode panel KV handle did not survive all QK/PV acknowledgements')
        result['decode_panel_shared_kv_bytes']=sum(int(ack['bytes']) for ack in panel_acks.values())
        result['decode_panel_count']=len(expected)//2
    hbm=hardware_metrics(path,manifest=manifest,performance=perf)
    result['hbm_physical_dram_bytes']=hbm['hbm_physical_dram_bytes']
    result['prefill_tu_busy_pct']=tu['prefill']['compute_utilization_percent']
    result['decode_tu_busy_pct']=tu['decode']['compute_utilization_percent']
    for phase, label in enumerate(('prefill','decode')):
        result[label+'_logical_hbm_bytes']=sum(perf[label]['hbm_'+kind+'_bytes'] for kind in ('read','write'))
        result[label+'_descriptor_macs']=sum(t[7]*t[8]*t[9] for t in tasks if t[3]==1 and t[2]==phase)
        result[label+'_mac_per_logical_hbm_byte']=divide(result[label+'_descriptor_macs'],result[label+'_logical_hbm_bytes'])
        if len(gm)==2*cfg['workers']:
            cum=[sum(r['read_bytes']+r['write_bytes'] for (boundary,_),r in gm.items() if boundary==i)
                 for i in (0,1)]
            result[label+'_worker_sram_bytes']=cum[0] if phase==0 else cum[1]-cum[0]
        if leases:
            phase_rows=[r for (mode,_),r in leases.items() if mode==phase]
            hits=sum(r['hits'] for r in phase_rows)
            cold=sum(r['cold'] for r in phase_rows)
            result[label+'_lease_hit_pct']=divide(hits,hits+cold,100)
    attn=[r for r in csv_rows(path/'trace.csv.tasks.csv')
          if r['mode']=='1' and (r['kind']=='4' or r['kind']=='1' and r['operation'] in ('1','2'))]
    if attn:
        intervals=sorted((int(r['dispatch_cycle']),int(r['retire_cycle'])) for r in attn)
        last=active=0
        for begin,end in intervals:
            active+=max(0,end-max(begin,last))
            last=max(last,end)
        result['decode_attention_active_span_cycles']=active
        result['decode_attention_active_span_pct']=divide(active,perf['decode']['latency_cycles'],100)
        result['decode_attention_kv_logical_bytes']=sum(t[8]*t[9]*2 for t in tasks if t[2]==1 and t[3]==1 and t[16] in (1,2))
        result['decode_attention_kv_logical_pct']=divide(result['decode_attention_kv_logical_bytes'],result['decode_logical_hbm_bytes'],100)
    return result


def collect_mixed(path,case,shape,manifest,perf):
    expose_core()
    from audit import rows
    from co_design_metrics_20261221 import log_metrics

    cfg = manifest['config']
    validation = read(path/'validation.json')
    tokens = manifest['tokens']
    ready = perf['token_ready_cycles']
    wanted = cfg['decode']+1
    if (not validation['passed'] or not validation['cache_exact'] or validation['architecture_audit']!='PASS'
            or validation['bitwise_tensors']!=validation['total_tensors']
            or validation['total_tensors']!=len(manifest['checks'])
            or len(tokens)!=wanted or len(ready)!=wanted or perf['decode_steps']!=wanted-1
            or perf['ttft_cycles']!=ready[0]-perf['request_start_cycle'] or not perf['accounting_closed']):
        raise ValueError('Mixed-request accounting or validation did not pass')
    checks = {r['name']:r for r in manifest['checks']}
    for i, expected in enumerate(tokens):
        entry = checks['prefill.token' if not i else f'decode{i}.token']
        page, offset = divmod(entry['address'],4096)
        with (path/f'hbm_out_node{page%4}.bin').open('rb') as image:
            image.seek((page//4)*4096+offset)
            if int.from_bytes(image.read(entry['elem']),'little')!=expected:
                raise ValueError(f'Mixed-request token {i} differs')
    log_metrics(path)
    if cfg.get('ltcm_segments'):
        allocation = list(rows(path/'trace.csv.ltcm.csv'))
        if len(allocation)!=cfg['workers'] or any(r['claimed_frames_end']!='0'
                or r['allocations']!=r['closes'] for r in allocation):
            raise ValueError('Mixed-request allocator did not drain')
    info=dict(case=case,shape=cfg['prompt'],workload_id=shape,status='PASS',
                ttft_cycles=perf['ttft_cycles'],tpot_cycles=perf['tpot_cycles'],
                total_latency_cycles=perf['total_latency_cycles'],bitwise=validation['bitwise_tensors'],
                token_sequence=tokens,cache_exact=True,architecture_audit='PASS',drained=True)
    if cfg.get('phase_aware_mixed'):
        info.update(_mixed_evidence(path,manifest,perf))
        for step in perf['decode']['steps']:
            info[f'tpot_step_{step["step"]}_cycles']=step['latency_cycles']
    return info
