"""Read existing fixed/dynamic Prefill observations with explicit metric scopes."""
from collections import Counter, defaultdict
import re

from audit import role, rows
from campaign import read
from graph import Storage, read_tasks, require

NA = 'N/A'
FIELDS = ('case shape status ttft_cycles delta_vs_B0_pct delta_vs_B2_pct '
          'peak_frames peak_frames_pct peak_dir_entries peak_dir_pct '
          'static_residency_region_bytes static_peak_live_bytes '
          'claimed_byte_cycles requested_byte_cycles published_resident_avg_bytes '
          'resident_consumer_bytes hbm_read_bytes hbm_write_bytes hbm_total_bytes '
          'page_misses dir_misses seg_misses alloc_wait_total dma_page_wait dma_busy_wait '
          'attn_span ffn_span norm_span lm_dispatch lm_span').split()
BANDS = {
    'attn': {'q', 'k', 'v', 'qr', 'kr', 'K', 'V', 'commit', 'head', 'join', 'attention', 'score', 'p', 'pv', 'old', 'out', 'wo'},
    'ffn': {'gate', 'up', 'swiglu', 'down'},
    'norm': {'rms1', 'rms2', 'finalnorm', 'residual1', 'residual2'},
    'lm': {'logits'},
}


def static_metrics(path, manifest, perf):
    """Track only published fixed residency. Scratch lies outside this measure."""
    area = 0
    live = defaultdict(int)
    peak = 0
    start = perf['request_start_cycle']
    # Mixed requests carry one Prefill boundary followed by Decode token
    # boundaries.  Static residency is a phase-0 quantity, so close the
    # integral at the first token instead of unpacking the whole sequence.
    end = perf.get('prefill', {}).get('end_cycle')
    if end is None:
        end = perf['token_ready_cycles'][0]
    previous = start
    for row in rows(path / 'trace.csv.memory.csv'):
        event = row['event']
        if event not in ('resident_acquire', 'resident_release'):
            continue
        cycle = min(end, max(start, int(row['cycle'])))
        area += sum(live.values()) * (cycle - previous)
        previous = cycle
        worker = int(row['worker'])
        live[worker] += int(row['bytes']) * (1 if event == 'resident_acquire' else -1)
        require(live[worker] >= 0, 'Unbalanced static residency events')
        peak = max(peak, live[worker])
    area += sum(live.values()) * (end - previous)
    require(not any(live.values()), 'Static resident views did not drain')
    return dict(static_residency_region_bytes=manifest['dataflow']['reserved_bytes'],
                static_peak_live_bytes=peak,
                published_resident_avg_bytes=area / (end-start) / manifest['config']['workers'],
                published_scope='static_event_integral_live_views')


def dynamic_metrics(path, cfg, perf, timeline):
    alloc = list(rows(path / 'trace.csv.ltcm.csv'))
    dma = [r for r in rows(path / 'trace.csv.ltcm.csv.dma.csv') if r['mode'] == '0']
    landing = list(rows(path / 'trace.csv.ltcm.csv.dma_landing.csv'))
    persistent = list(rows(path / 'trace.csv.ltcm.csv.persistent.csv'))
    workers = cfg['workers']
    for data in (alloc, dma, landing, persistent):
        require(sorted(int(r['worker']) for r in data) == list(range(workers)), 'Invalid per-worker accounting')
    frames = cfg['ltcm']['gm_sram']['bytes'] // cfg['ltcm_page_bytes']
    entries = cfg['ltcm_directory_entries']
    require(all(r['claimed_frames_end'] == '0' and r['allocations'] == r['closes']
                and int(r['peak_frames']) <= frames and int(r['peak_directory_entries']) <= entries
                for r in alloc), 'LTCM allocations or geometry do not close')
    require(all(r['allocations'] == r['releases'] for r in landing), 'DMA landing slots did not drain')
    require(all(r['mapped_tiles'] == r['mapped_acks'] and int(r['mapped_bytes']) == 8192 * int(r['mapped_acks'])
                for r in persistent), 'Mapped DMA ACKs do not close')
    sums = lambda data, field: sum(int(r[field]) for r in data)
    peaks = max(int(r['peak_frames']) for r in alloc), max(int(r['peak_directory_entries']) for r in alloc)
    snapshots = defaultdict(dict)
    start = perf['request_start_cycle']
    end, = perf['token_ready_cycles']
    for r in rows(path / 'trace.csv.ltcm_samples.csv'):
        cycle = int(r['cycle'])
        if start <= cycle < end:
            snapshots[cycle][int(r['worker'])] = int(r['published_resident_bytes'])
    stamps = sorted(snapshots)
    require(stamps[0] == start and all(len(a) == workers for a in snapshots.values()), 'Incomplete occupancy sampling')
    area = sum(sum(snapshots[a].values()) * (b-a) for a,b in zip(stamps, stamps[1:] + [end]))
    waits = list(rows(path / 'trace.csv.allocation_wait.csv'))
    require(len(waits) == len(timeline) == len({int(r['task']) for r in waits}), 'Incomplete Busy attribution')
    busy = {int(r['task']): int(r['allocator_busy_denials']) for r in timeline}
    reasons = ('issue_edge', 'pending_allocation', 'reclaim_commit', 'retiring')
    require(all(sum(int(r[k]) for k in reasons) == busy[int(r['task'])] for r in waits),
            'Busy attribution does not close')
    admission = Counter(r['result'] for r in rows(path / 'trace.csv.admission.csv') if r['event'] == 'reserve')
    return dict(peak_frames=peaks[0], peak_frames_pct=100*peaks[0]/frames, peak_dir_entries=peaks[1],
                peak_dir_pct=100*peaks[1]/entries, claimed_byte_cycles=sums(alloc, 'claimed_byte_cycles'),
                requested_byte_cycles=sums(alloc, 'requested_byte_cycles'),
                published_resident_avg_bytes=area/(end-start)/workers, published_scope='dynamic_sampled_live_views',
                page_misses=sums(alloc, 'capacity_misses'), dir_misses=sums(alloc, 'directory_misses'),
                seg_misses=sums(alloc, 'segment_misses'), alloc_wait_total=sum(busy.values()),
                dma_page_wait=sums(dma, 'page_cycles'), dma_busy_wait=sums(dma, 'busy_cycles'),
                dma_dir_wait=sums(dma, 'directory_cycles'), dma_seg_wait=sums(dma, 'segment_cycles'),
                alloc_wait_worker_cycles=sums(alloc, 'allocator_busy_cycles'),
                allocator_port_backpressure=sums(alloc, 'allocation_backpressure'),
                admission_pages=admission['pages'], admission_dir=admission['directory'],
                admission_seg=admission['segments'], allocations=sums(alloc, 'allocations'),
                mapped_tiles=sums(persistent, 'mapped_tiles'))


def log_metrics(path):
    credits, nodes = {}, {}
    result = Counter()
    for line in (path / 'sst.log').open('rb'):
        pattern = (b'GOLEM_MEMNIC_DMA_CREDIT_CONSERVATION ', b'RAMULATOR2_BACKEND_SUMMARY ',
                   b'[HYBRID_RESIDENCY]', b'[PREFILL_EARLY_RELEASE]', b'[HYBRID_WEIGHT_SHARE]')
        if not line.startswith(pattern):
            continue
        fields = dict(re.findall(rb'(\w+)=([^\s]+)', line))
        if line.startswith(pattern[0]):
            credits[fields[b'name']] = (fields[b'pending'] == b'0' and fields[b'available'] == fields[b'cap']
                                        and fields[b'admitted'] == fields[b'released'])
        elif line.startswith(pattern[1]):
            nodes[int(fields[b'node'])] = fields[b'pending'] == b'0'
        elif line.startswith(pattern[2]):
            result['resident_consumer_bytes'] = int(fields[b'read_bytes'])
            result['residency_record'] += 1
        elif line.startswith(pattern[3]):
            result['release_events'] += 1
            if fields[b'role'] != b'gemm_a':
                result['non_a_release_events'] += 1
        else:
            require(fields[b'released'] == b'1', 'A shared B cohort did not release')
            result['cohort_events'] += 1
    require(len(credits) == 4 and all(credits.values()) and set(nodes) == set(range(4)) and all(nodes.values()),
            'NoC credits or HBM requests did not drain')
    require(result['residency_record'] == 1, 'Missing terminal residence statistics')
    return result


def collect(path, case, shape, tensors, expected_token):
    manifest = read(path / 'manifest.json')
    cfg = manifest['config']
    perf = read(path / 'performance.json')
    val = read(path / 'validation.json')
    start = perf['request_start_cycle']
    end, = perf['token_ready_cycles']
    require(perf['ttft_cycles'] == end-start and perf['ticks_per_cycle'] == 1000
            and perf['decode_steps'] == 0 and perf['accounting_closed'], 'TTFT accounting')
    require(val['passed'] and val['bitwise_tensors'] == val['total_tensors'] == tensors
            and val['architecture_audit'] == 'PASS' and val['cache_exact'], 'Numerical/architecture acceptance failed')
    check, = (c for c in manifest['checks'] if c['name'] == 'prefill.token')
    page, offset = divmod(check['address'], 4096)
    with (path / f'hbm_out_node{page % 4}.bin').open('rb') as image:
        image.seek(page//4*4096 + offset)
        token = int.from_bytes(image.read(check['elem']), 'little')
    require(token == expected_token, 'First-token payload mismatch')
    totals = log_metrics(path)
    _, tasks = read_tasks(path / 'program.bin')
    timeline = list(rows(path / 'trace.csv.tasks.csv'))
    require(len(timeline) == len(tasks) == len({int(r['task']) for r in timeline}), 'Incomplete timeline')
    by_role = defaultdict(list)
    storage = Storage(manifest['checks'])
    for row in timeline:
        name = role(tasks[int(row['task'])], storage).rsplit('.', 1)[-1]
        by_role[re.sub(r'^head\d+$', 'head', name)].append(row)
    result = dict.fromkeys(FIELDS, NA)
    result.update(case=case, shape=shape, status='PASS', ttft_cycles=end-start, bitwise=tensors, token=token,
                  cache_exact=True, architecture_audit='PASS', drained=True, path=str(path),
                  resident_consumer_bytes=totals['resident_consumer_bytes'],
                  release_events=totals['release_events'], non_a_release_events=totals['non_a_release_events'],
                  cohort_events=totals['cohort_events'])
    if cfg['ltcm_segments']:
        result.update(dynamic_metrics(path, cfg, perf, timeline))
    else:
        require(not (path / 'trace.csv.ltcm.csv').exists(), 'Unexpected dynamic manager on fixed case')
        result.update(static_metrics(path, manifest, perf))
    for band, names in BANDS.items():
        group = [r for name in names for r in by_role[name]]
        first = min(int(r['dispatch_cycle']) for r in group)
        last = max(group, key=lambda r: int(r['retire_cycle']))
        result[f'{band}_span'] = int(last['retire_cycle']) - first
        if band == 'lm':
            result.update(lm_dispatch=first-start, lm_last_worker=int(last['worker']))
    read_bytes, write_bytes = (perf['prefill'][f'hbm_{k}_bytes'] for k in ('read','write'))
    result.update(hbm_read_bytes=read_bytes, hbm_write_bytes=write_bytes, hbm_total_bytes=read_bytes+write_bytes)
    if cfg['ltcm_segments']:
        rejection_keys = ('page_misses', 'dir_misses', 'seg_misses', 'admission_pages', 'admission_dir',
                          'admission_seg', 'dma_page_wait', 'dma_dir_wait', 'dma_seg_wait')
        if any(result[key] for key in rejection_keys):
            result['status'] = 'PASS_WITH_REJECTIONS'
    return result
