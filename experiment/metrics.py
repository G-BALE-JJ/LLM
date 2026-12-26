"""Architectural-cycle metrics from manager-visible token completions."""
import csv
import json
import re
import struct
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from architecture import projection_tu_params
from sst_log import open_sst_log


def summarize(trace, events, expected_decode=None, real=False):
    def cycle(e):
        return int(e['cycle'])
    begins=[e for e in events if e['event']=='request_begin']
    ends=[e for e in events if e['event']=='request_end']
    tokens=[e for e in events if e['event']=='token_ready']
    if len(begins)!=1 or len(ends)!=1 or not tokens:
        raise AssertionError('Missing or duplicate request/token events')
    tokens.sort(key=lambda e:int(e['step']))
    if [int(t['step']) for t in tokens]!=list(range(len(tokens))):
        raise AssertionError('Token steps must be complete and unique')
    n=len(tokens)-1
    if expected_decode is not None and n!=expected_decode:
        raise AssertionError('Decode token count differs from requested steps')
    start,end=cycle(begins[0]),cycle(ends[0])
    times=list(map(cycle,tokens))
    if not start<=times[0] or times[-1]>end or any(a>=b for a,b in zip(times,times[1:])):
        raise AssertionError('Invalid token time ordering')
    switches={name:[e for e in events if e['event']==name]
              for name in ('mode_transition_begin','mode_transition_end')}
    transition=0
    prefill_retirement=times[0]
    decode_after=None
    if n:
        if any(len(x)!=1 for x in switches.values()):
            raise AssertionError('Mode transition must occur exactly once')
        switch_begin=cycle(switches['mode_transition_begin'][0])
        switch_end=cycle(switches['mode_transition_end'][0])
        if not times[0]<=switch_begin<=switch_end<=times[1]:
            raise AssertionError('Mode transition crosses token/phase boundaries')
        transition=switch_end-switch_begin
        drains=[cycle(e) for e in events if e['event']=='phase0_drained']
        if drains:
            if len(drains)!=1 or not times[0]<=drains[0]<=switch_begin:
                raise AssertionError('Invalid drained Prefill boundary')
            prefill_retirement=drains[0]
            decode_after=switch_end
    elif any(switches.values()):
        raise AssertionError('Unexpected mode transition in a Prefill-only run')

    def counters(rows):
        return dict(
            tasks=len(rows),
            gemm_gemv_tasks=sum(r['kind']=='1' for r in rows),
            sfu_vector_tasks=sum(r['kind'] in ('2','9') for r in rows),
            attention_softmax_tasks=sum(r['kind']=='4' for r in rows),
            hbm_read_bytes=sum(int(r['hbm_read_bytes']) for r in rows),
            hbm_write_bytes=sum(int(r['hbm_write_bytes']) for r in rows),
            reuse_windows=sum(int(r['reuse_windows']) for r in rows),
            array_launches=sum(int(r['array_launches']) for r in rows),
            worker_service_sum_cycles=sum(int(r['worker_end_cycle'])-int(r['worker_start_cycle']) for r in rows),
            dispatch_reply_sum_cycles=sum(int(r['worker_start_cycle'])-int(r['start_cycle'])+
                                          int(r['end_cycle'])-int(r['worker_end_cycle']) for r in rows),
        )
    for r in trace:
        a,b,c,d=(int(r[k]) for k in ('start_cycle','worker_start_cycle','worker_end_cycle','end_cycle'))
        step=int(r['step'])
        if not a<=b<=c<=d or not 0<=step<=n or r['mode']!=str(int(step>0)):
            raise AssertionError('Invalid task timeline or phase assignment')
        lower=start if step==0 else times[step-1]
        upper=times[step] if step else prefill_retirement
        if not lower<=a<=d<=upper:
            raise AssertionError('Task crosses a token boundary')
        if step==1 and decode_after is not None and a<decode_after:
            raise AssertionError('Decode task dispatched before the mode switch completed')
    pre=[r for r in trace if r['mode']=='0']
    dec=[r for r in trace if r['mode']=='1']
    intervals=[b-a for a,b in zip(times,times[1:])]
    steps=[]
    for i,delta in enumerate(intervals,1):
        rows=[r for r in dec if int(r['step'])==i]
        if not rows:raise AssertionError('Missing Decode tasks')
        steps.append(dict(step=i,start_cycle=times[i-1],token_ready_cycle=times[i],
                          latency_cycles=delta,task_start_cycle=min(int(r['start_cycle']) for r in rows),
                          **counters(rows)))
    ttft=times[0]-start
    decode=times[-1]-times[0]
    drain=end-times[-1]
    total=end-start
    if total!=ttft+decode+drain or decode!=sum(intervals):
        raise AssertionError('Stage latency accounting does not close')
    for key in ('hbm_read_bytes','hbm_write_bytes','tasks'):
        if counters(pre)[key]+counters(dec)[key]!=counters(trace)[key]:
            raise AssertionError('Stage resource accounting does not close')
    return dict(
        unit='cycle',ticks_per_cycle=1000,accelerator_clock='1GHz',
        request_start_cycle=start,request_end_cycle=end,token_ready_cycles=times,
        generated_tokens=len(tokens),decode_steps=n,
        ttft_cycles=ttft,tpot_cycles=decode/n if n else None,
        tpot_min_cycles=min(intervals,default=None),tpot_max_cycles=max(intervals,default=None),
        prefill=dict(start_cycle=start,end_cycle=times[0],latency_cycles=ttft,**counters(pre)),
        decode=dict(start_cycle=times[0],end_cycle=times[-1],latency_cycles=decode,
                    mode_transition_cycles=transition,steps=steps,**counters(dec)),
        final_drain_cycles=drain,total_latency_cycles=total,total_counters=counters(trace),
        accounting_closed=True,
        token_boundary='greedy token HBM write ACK plus completion received by owning manager',
        request_boundary='HBM-resident prompt tokens admitted to final manager completion; excludes initialization/tokenizer/CPU instruction simulation',
        transport='production_GlobalMemory_Merlin_Directory_MemController_Ramulator2' if real else 'interface_model',
    )


def write_metrics(path):
    path=Path(path)
    manifest=json.loads((path/'manifest.json').read_text())
    trace=list(csv.DictReader((path/'trace.csv').open()))
    events=list(csv.DictReader((path/'events.csv').open()))
    result=summarize(trace,events,manifest['config']['decode'],
                     manifest['config']['memory_backend']=='merlin_ramulator2')
    (path/'performance.json').write_text(json.dumps(result,indent=2)+'\n')
    with (path/'phases.csv').open('w') as f:
        fields=['phase','step','start_cycle','end_cycle','latency_cycles','hbm_read_bytes','hbm_write_bytes']
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for name in (('prefill','decode') if result['decode_steps'] else ('prefill',)):
            data=result[name]
            writer.writerow({k:v for k,v in dict(phase=name,step=0 if name=='prefill' else 'all',**data).items() if k in fields})
        for step in result['decode']['steps']:
            data=dict(step);data['end_cycle']=data.pop('token_ready_cycle')
            writer.writerow({k:v for k,v in dict(phase='decode_step',**data).items() if k in fields})
    return result


@lru_cache(maxsize=1)
def fp16_pe_timing():
    timing = Path(__file__).resolve().parents[1] / 'src/sst/elements/golem/computeunit/peTiming.def'
    return tuple(map(int, re.search(r'TILEMC_PE_TIMING\(Fp16, fp16, (\d+), (\d+), (\d+)\)',
                                    timing.read_text()).groups()))


def projection_trace_mode(config):
    params = projection_tu_params(config)
    if params['projectionV02Timing']:
        return 'projection_fp16'
    return 'projection_fp16_legacy_timing' if params['projectionFp32'] else 'projection_legacy'


def tu_timing(mode, k):
    """Expected packet count and completion cycles for Hybrid TU traces."""
    if mode in ('legacy', 'projection_legacy'):
        return 0, 64 if mode == 'projection_legacy' else k
    if mode in ('projection_fp16', 'projection_fp16_legacy_timing'):
        packets = (k + 1) // 2
        ii, latency, _ = fp16_pe_timing()
        cycles = (packets - 1) * ii + latency if mode == 'projection_fp16' else 64
        return packets, cycles
    raise AssertionError(f'Unexpected Hybrid TU mode {mode}')


def validate_tu_interval(fields, config, ticks_per_cycle):
    a,b = (int(fields[k]) for k in ('start_tick', 'done_tick'))
    mode = fields.get('compute_mode')
    expected_mode = projection_trace_mode(config)
    if mode is None:
        if expected_mode != 'projection_legacy' or b-a != 64*ticks_per_cycle:
            raise AssertionError('Unexpected historical TU timing')
        return 'historical', 64, 0, 64
    k = int(fields['active_k'])
    if not 0 < k <= 64 or mode not in ('legacy', expected_mode):
        raise AssertionError(f'Unexpected TU mode or active K {mode}/{k}')
    packets, cycles = tu_timing(mode, k)
    if int(fields['packets']) != packets or b-a != cycles*ticks_per_cycle:
        raise AssertionError(f'Unexpected native TU timing for {mode}/K{k}')
    return mode, k, packets, cycles


def summarize_tu_utilization(path):
    """Measure TU occupancy from native compute intervals over each phase."""
    # The client field counts simultaneously launched TUs in array records.
    path=Path(path)
    config=json.loads((path/'manifest.json').read_text())['config']
    performance=json.loads((path/'performance.json').read_text())
    workers=config['workers'];total_tus=workers*64;tpc=performance['ticks_per_cycle']
    intervals=[]
    observed=Counter()
    timing_rows=Counter()
    with open_sst_log(path) as log:
        for line in log:
            if '[RESOURCE_INTERVAL]' not in line:continue
            f=dict(re.findall(r'(\w+)=([^\s]+)',line))
            if f.get('domain')!='array' or f.get('resource')!='compute':continue
            a,b,n,core=(int(f[k]) for k in ('start_tick','done_tick','client','core'))
            if not 0<=core<workers or not 0<n<=64 or b<=a or f['ok']!='1':
                raise AssertionError('Invalid native TU interval')
            mode, k, packets, cycles = validate_tu_interval(f, config, tpc)
            observed[mode, k] += n
            timing_rows[mode, k, packets, cycles] += n
            intervals.append((a,b,n,core))
    if not intervals:raise AssertionError('Missing native TU compute tracing')
    # Check trace completeness against every GEMM task, including valid M rows.
    counts = Counter()
    projection_mode = projection_trace_mode(config)
    with (path/'program.bin').open('rb') as image:
        header = struct.unpack('<4Q', image.read(32))
        image.seek(32+header[3])
        for _ in range(header[2]):
            t = struct.unpack('<40Q', image.read(320))
            if t[3] != 1:
                continue
            full, tail = divmod(t[9], 64)
            mode = 'legacy' if t[16] else projection_mode
            launches = t[7] * ((t[8]+63)//64)
            if full:
                counts[mode, 64] += full * launches
            if tail:
                k = 64 if mode in ('legacy', 'projection_legacy') else tail
                counts[mode, k] += launches
    expected = sum(counts.values())
    assert sum(n for _,_,n,_ in intervals)==expected,'Missing/duplicate TU launches'
    if observed != Counter({('historical', 64): expected}) and observed != counts:
        raise AssertionError(f'TU launch mode/K counts differ: {observed} != {counts}')

    def region(start,end):
        lo,hi=start*tpc,end*tpc
        changes=defaultdict(int);busy=0;per_core=defaultdict(int)
        for a,b,n,core in intervals:
            a,b=max(a,lo),min(b,hi)
            if a>=b:continue
            busy+=(b-a)*n;per_core[core]+=(b-a)*n
            changes[a]+=n;changes[b]-=n
        active=peak=occupied=integral=0;last=lo
        for tick,delta in sorted(changes.items()):
            integral+=(tick-last)*active
            if active:occupied+=tick-last
            active+=delta
            assert 0<=active<=total_tus
            peak=max(peak,active);last=tick
        assert active==0 and integral==busy
        duration=end-start
        return dict(start_cycle=start,end_cycle=end,duration_cycles=duration,
                    tu_busy_cycles=busy/tpc,total_tus=total_tus,
                    compute_utilization_percent=100*busy/((hi-lo)*total_tus),
                    mean_active_tus=busy/(hi-lo),peak_simultaneously_computing_tus=peak,
                    peak_spatial_utilization_percent=100*peak/total_tus,
                    any_tu_computing_cycles=occupied/tpc,
                    mean_active_tus_when_any_computes=busy/occupied if occupied else 0,
                    per_worker_compute_utilization_percent={str(c):100*per_core[c]/((hi-lo)*64) for c in range(workers)})

    phases=('prefill','decode') if performance['decode']['end_cycle']>performance['decode']['start_cycle'] else ('prefill',)
    result=dict(definition='sum actual TU compute busy cycles / (phase cycles * workers * 64 TU)',
                source='native TileUnitArrayModel traceMacBegin/traceMacDone; start_tick/done_tick and group count client',
                ticks_per_cycle=tpc,complete_tu_launches=expected,
                native_timing=[dict(mode=mode, active_k=k, packets=packets, completion_cycles=cycles,
                                    launches=n) for (mode,k,packets,cycles),n in sorted(timing_rows.items())],
                limitation='Measures modeled TU compute occupancy, not worker service time or CU useful-MAC utilization; excludes weight programming, memory waiting, SFU and DMA from numerator',
                phases={name:region(performance[name]['start_cycle'],performance[name]['end_cycle']) for name in phases})
    result['phases']['end_to_end']=region(performance['request_start_cycle'],performance['request_end_cycle'])
    result['decode_steps']=[dict(step=s['step'],**region(s['start_cycle'],s['token_ready_cycle'])) for s in performance['decode']['steps']]
    (path/'tu_utilization.json').write_text(json.dumps(result,indent=2)+'\n')
    return result
