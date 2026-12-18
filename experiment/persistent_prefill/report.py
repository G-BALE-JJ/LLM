"""Reconcile real-backend persistent Prefill runs with their controls."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import statistics

from inputs import DEFAULT, GEOMETRY, prepared
from prefill_lookahead_analysis import operator_milestones
from role_attribution import task_image, tensor_for, logical_role


def rows(path):
    with path.open(newline="") as f:
        yield from csv.DictReader(f)


def interval_bounds(milestones, ttft, layers=2):
    marks = [('Embedding', 'prefill.embedding'), ('L0 Attn', 'prefill.l0.residual1'),
             ('L0 FFN', 'prefill.l0.residual2'), ('L1 Attn', 'prefill.l1.residual1'),
             ('L1 FFN', 'prefill.l1.residual2'), ('Final', 'ttft')]
    if layers == 1:
        marks = marks[:3] + marks[-1:]
    start = 1
    bounds = []
    for name, tensor in marks:
        end = ttft + 1 if tensor=='ttft' else milestones[tensor]
        assert end > start, (name,start,end)
        bounds.append((name,start,end))
        start = end
    return bounds


def stage_residency(run, bounds):
    # Integrate actual sample durations, clipping both ends at each milestone.
    snapshots = defaultdict(dict)
    for r in rows(run/'trace.csv.ltcm_samples.csv'):
        snapshots[int(r['cycle'])][r['worker']] = (
            int(r['occupied_frames'])*4096, int(r['published_resident_bytes']))
    cycles=sorted(snapshots)
    assert cycles[0]==1 and all(len(v)==16 for v in snapshots.values())
    totals={t:tuple(map(sum,zip(*v.values()))) for t,v in snapshots.items()}
    metrics={}
    for name,start,end in bounds:
        measured=[0,0]
        for t,t2 in zip(cycles,cycles[1:]+[end]):
            elapsed=max(0,min(t2,end)-max(start,t))
            for i,value in enumerate(totals[t]):
                measured[i]+=elapsed*value
        scale=100/((end-start)*16*2097152)
        metrics[name]=dict(allocated_sram_percent=scale*measured[0],
                           published_residency_percent=scale*measured[1])
    return metrics


def summarize(run, src):
    cfg=load(run/'manifest.json')['config']
    check=load(run/'validation.json')
    assert check['passed'] and check['cache_exact'] and check['architecture_audit']=='PASS'
    assert check['bitwise_tensors']==check['total_tensors']
    assert not list(run.glob('hbm_*node*.bin'))
    for name in ('program.bin','golden.bin','schedule.bin','residency.bin'):
        assert (src/name).samefile(run/name)
    manager=list(rows(run/'trace.csv.ltcm.csv'))
    landings=list(rows(run/'trace.csv.ltcm.csv.dma_landing.csv'))
    assert len(manager)==len(landings)==16
    assert all(r['claimed_frames_end']=='0' and r['allocations']==r['closes'] for r in manager)
    assert all(r['allocations']==r['releases'] for r in landings)
    def total(key):
        return sum(int(r[key]) for r in manager)
    traffic=load(run/'performance.json')['prefill']
    hw={k:v for k,v in load(run/'provenance.json')['sha256'].items() if k.endswith(('.so','.yaml'))}
    m=dict(case=run.name,prompt=cfg['prompt'],hidden=cfg['hidden'],ffn=cfg['intermediate'],
           page_bytes=cfg['ltcm_page_bytes'],entries=cfg['ltcm_directory_entries'],
           segments=cfg['ltcm_segments'],ttft_cycles=traffic['latency_cycles'],tensors=check['bitwise_tensors'],
           peak_entries=max(int(r['peak_directory_entries']) for r in manager),
           peak_page_percent=100*max(int(r['peak_frames']) for r in manager)/512,
           allocated_percent=100*total('claimed_byte_cycles')/(total('cycles')*2097152),
           allocator_busy_percent=100*total('allocator_busy_cycles')/total('cycles'),
           allocator_capacity_denials=total('capacity_misses'),allocator_directory_denials=total('directory_misses'),
           allocator_segment_denials=total('segment_misses'),hbm_read_bytes=traffic['hbm_read_bytes'],
           hbm_write_bytes=traffic['hbm_write_bytes'])
    histogram=Counter()
    for r in rows(run/'trace.csv.ltcm.csv.dma_queue.csv'):
        histogram[int(r['wait_cycles'])]+=int(r['spans'])
    seen=0
    m['demand_landing_wait_p95_cycles']=0
    for value,n in sorted(histogram.items()):
        seen+=n
        if seen*100>=95*sum(histogram.values()):
            m['demand_landing_wait_p95_cycles']=value
            break
    return hw,m


def write(path, records):
    if records:
        with path.open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=dict.fromkeys(k for row in records for k in row))
            writer.writeheader()
            writer.writerows(records)


def load(path):
    return json.loads(path.read_text())


def percentile(data, q):
    return data[(q * len(data)-1)//100] if data else None


def quantiles(values):
    values = sorted(values)
    return dict(count=len(values), total=sum(values), mean=round(statistics.mean(values),3),
                p50=percentile(values,50),p95=percentile(values,95),p99=percentile(values,99),maximum=values[-1])


def pressure(run, metrics, *, partial_trace=False):
    held, active, evidence = {}, {}, []
    rejected = Counter()
    for row in rows(run/'trace.csv.admission.csv'):
        if row['event'] != 'reserve':
            continue
        route, status = row['path'], row['result']
        worker, task = row['worker'], row['task']
        if status in ('pages','segments','directory'):
            rejected[status,route]+=1
        if route=='peer_activation' and row['progress_mode']=='protect' and status=='granted':
            assert worker not in held
            held[worker]=int(row['grant_cycle'])
        if route=='peer_window_c' and row['progress_mode']=='claim' and status=='granted':
            assert (worker,task) not in active
            active[worker,task]=held.pop(worker),int(row['grant_cycle'])
    for r in rows(run/'trace.csv.ltcm.csv.peer_tiles.csv'):
        if r['kt']!='0' or (r['worker'],r['task']) not in active:
            continue
        start,grant=active.pop((r['worker'],r['task']))
        ack,launch=int(r['write_ack_cycle']),int(r['first_launch_cycle'])
        assert start<=ack<=grant<=launch
        evidence.append(dict(case=run.name,worker=r['worker'],task=r['task'],protect=start,ack=ack,
                             claim=grant,launch=launch))
    assert not active and not held
    metrics['down_c_claims']=len(evidence)
    metrics['down_c_hold_median_cycles']=statistics.median(r['claim']-r['protect'] for r in evidence) if evidence else None
    for r in rows(run/'trace.csv.ltcm.csv.dma.csv'):
        if r['mode']=='0':
            for k,f in [('pages','page'),('directory','directory'),('segments','segment')]:
                rejected[k,'dma']+=int(r[f+'_cycles'])
    for k,f in [('pages','capacity'),('directory','directory'),('segments','segment')]:
        missing=metrics['allocator_'+f+'_denials']-sum(n for (reason,_),n in rejected.items() if reason==k)
        if missing:
            # The standard non-unified path calls reserveDetailed directly for
            # exchange/lookahead. Only report the difference, never guess a route.
            if not partial_trace or missing < 0:
                raise ValueError(f'Unreconciled {k} for {run}: {missing}')
            rejected[k,'unattributed']=missing
    return evidence,[dict(case=run.name,reason=k,path=route,attempts=n)
                     for (k,route),n in sorted(rejected.items()) if n]


def analyze(run):
    shape,policy=run.name.rsplit('-',1)
    src=prepared(GEOMETRY,shape)
    assert all((run/p.name).samefile(p) for p in src.glob('ltcm_*.bin'))
    hw, m=summarize(run,src)
    m.update(shape=shape,policy=policy)
    cfg=load(run/'manifest.json')
    assert cfg['config']['ltcm_rtl_direct'] and cfg['config']['ltcm_qk_workspace_progress']
    perf=load(run/'performance.json')
    assert perf['accounting_closed'] and perf['ticks_per_cycle']==1000
    m['tu_percent']=load(run/'tu_utilization.json')['phases']['prefill']['compute_utilization_percent']
    bounds=interval_bounds(operator_milestones(run,cfg),m['ttft_cycles'])
    assert perf['ttft_cycles']==m['ttft_cycles']
    res=stage_residency(run,bounds)
    m['published_percent']=sum(res[k]['published_residency_percent']*(z-a) for k,a,z in bounds)/m['ttft_cycles']
    phase={name:dict(case=run.name,stage=name,cycles=end-start,**res[name],queue=0,service=0,
                     hbm_read_bytes=0,hbm_write_bytes=0) for name,start,end in bounds}
    def stage(end):
        return next(phase[k] for k,_,stop in bounds if end<=stop)
    for r in rows(run/'trace.csv'):
        s=stage(int(r['end_cycle']))
        for f in ['hbm_read_bytes','hbm_write_bytes']:
            s[f]+=int(r[f])
    for f in ['hbm_read_bytes','hbm_write_bytes']:
        assert sum(s[f] for s in phase.values())==m[f]
    for name,keys in [
        ('', ['translations','allocation_backpressure','translation_backpressure','allocations','single_dma',
              'allocator_busy_cycles','grant_cycles','single_dma_cycles']),
        ('.dma',['busy_cycles']),('.dma_landing',['reuses','idle_page_cycles']),
        ('.persistent',[])]:
        table=list(rows(run/('trace.csv.ltcm.csv'+name+('.csv' if name else ''))))
        if not keys:
            keys=[k for k in table[0] if k!='worker']
            assert len(table)==cfg['config']['workers']
            for row in table:
                assert int(row['hits'])+int(row['closed'])==int(row['puts'])
                assert int(row['peak'])<=24 and int(row['reused_byte_cycles'])<=int(row['idle_byte_cycles'])
        for k in keys:
            vals=[int(r[k]) for r in table if r.get('mode','0')=='0']
            m['ffn_rebind' if k=='ffn' else k]=max(vals) if k=='peak' else sum(vals)
    m['reused_idle_percent']=100*m['reused_byte_cycles']/max(1,m['idle_byte_cycles'])
    m['issue_percent']=100*m['issue_slot_cycles']/(16*cfg['config']['workers']*perf['total_latency_cycles'])
    claims, rejections=pressure(run,m)
    _,tasks=task_image(run)
    tensors=sorted(cfg['checks'],key=lambda t:t['address'])
    addresses=[t['address'] for t in tensors]
    ops=defaultdict(Counter)
    dist=defaultdict(list)
    qk={}
    for row in rows(run/'trace.csv.tasks.csv'):
        i=int(row['task'])
        t=tasks[i]
        tensor=tensor_for(t[6],tensors,addresses)
        role=logical_role(tensor['name'] if tensor else '',t[3]) if t[3]!=8 else 'commit'
        ready,dispatch,worker,read,ack,end,retire=[int(row[k+'_cycle']) for k in (
            'ready','dispatch','worker_start','first_matrix_read','first_matrix_ack','worker_end','retire')]
        queue=max(0,dispatch-max(1,ready))
        service=end-worker
        ops[role].update(tasks=1,queue=queue,service=service,allocator_busy=int(row['allocator_busy_denials']))
        s=stage(retire)
        s['service']+=service
        s['queue']+=queue
        for k,val in [('service',service),('queue',queue),('dispatch',worker-dispatch),('reply',retire-end)]:
            dist[role,k].append(val)
        if read:
            assert worker<=read<=ack<=end,(run,i)
            dist[role,'matrix_ack'].append(ack-read)
        if t[3]==1 and t[16]==1:
            capture=int(row['q_capture_cycle'])
            hit=int(row['q_hit'])
            assert ready<=dispatch<=worker<=capture<=end and (not hit or row['qk_operand']!='Q')
            qk[i]=dict(case=run.name,task=i,worker=t[1],key=t[4],hit=hit,bytes=t[7]*t[9]*2,
                       start=worker,ready=ready,capture=capture,first=row['qk_operand'],path=row['qk_route'],
                       first_ack=ack-read if read else None,spans=int(row['qk_spans']),
                       ready_to_capture=capture-ready,start_to_capture=capture-worker,retire=retire,
                       ready_to_retire=retire-ready)
            for field in ('ready_to_capture','start_to_capture','ready_to_retire'):
                dist[role,field].append(qk[i][field])
    assert sum(r['service'] for r in ops.values())==perf['prefill']['worker_service_sum_cycles']
    assert sum(r['tasks'] for r in ops.values())==len(tasks)
    assert sum(r['hit'] for r in qk.values())==m['queries']
    assert sum(r['bytes'] for r in qk.values() if r['hit'])==m['q_bytes']
    by_key={}
    for r in sorted(qk.values(),key=lambda x:x['start']):
        key=r['worker'],r['key']
        if r['hit']:
            assert key in by_key and by_key[key]<=r['start']
        by_key[key]=r['retire']
    for field in ('queue','service'):
        m[field]=sum(r[field] for r in ops.values())
    m['qk_count']=len(qk)
    m['qk_distinct']=len(by_key)
    for field in ('ready_to_capture','start_to_capture','ready_to_retire'):
        m[field+'_p95']=percentile(sorted(r[field] for r in qk.values()),95)
    m['qk_first_none']=sum(r['first']=='none' for r in qk.values())
    m['qk_q_hbm_first']=sum(r['first']=='Q' and r['path']=='hbm' for r in qk.values())
    m['qk_first_p95']=percentile(sorted(r['first_ack'] for r in qk.values() if r['first_ack'] is not None),95)
    remaining={i:r['spans'] for i,r in qk.items() if r['spans']}
    samples=[]
    for r in rows(run/'trace.csv.qk_fragments.csv'):
        i=int(r['task'])
        queued,select,submit,land,ack=[int(r[k]) for k in ('queued','selected','submitted','landed','ack')]
        assert queued<=select<=submit<=land<=ack
        remaining[i]-=1
        if r['last']=='1':
            assert not remaining.pop(i)
            c={k:int(r[k]) for k in ('window_full','allocator_busy','pages','directory','segments')}
            rest=select-queued-sum(c.values())
            assert rest>=0,(run,i,rest)
            samples.append(dict(case=run.name,task=i,operand=qk[i]['first'],spans=qk[i]['spans'],
                                queue_to_ack=ack-queued,queue_to_select=select-queued,**c,other=rest,
                                select_to_submit=submit-select,submit_to_land=land-submit,readback=ack-land))
    assert not remaining
    for k in ('window_full','allocator_busy','queue_to_select','select_to_submit','submit_to_land','readback'):
        vals=[r[k] for r in samples if r['operand']=='Q']
        if vals: dist['q_hbm',k]=vals
    profiles=[dict(case=run.name,role=role,measure=field,**quantiles(values))
              for (role,field),values in sorted(dist.items())]
    build=load(run/'provenance.json')['sha256']
    return hw,dict(summary=[m],stages=list(phase.values()),claims=claims,pressure=rejections,
                   operators=[dict(case=run.name,role=role,**c) for role,c in sorted(ops.items())],
                   latency=profiles,qk=list(qk.values()),fragments=samples,
                   builds=[dict(case=run.name,**{Path(k).name:v for k,v in build.items()
                          if k.endswith(('.so','ltcm_manager.sv','hybridRuntime.cc','networkMemory.h',
                                         'persistentPrefill.h','weightShare.h','persistent_policy.py','program.bin'))})])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace',type=Path,default=DEFAULT)
    parser.add_argument('--require-pairs',action='store_true')
    args=parser.parse_args()
    w=args.workspace.resolve()
    tables=defaultdict(list)
    hardware=None
    runs=sorted(p.parent for p in (w/'runs').glob('*/host_timing.json'))
    assert runs
    for run in runs:
        hw,records=analyze(run)
        if hardware is None: hardware=hw
        assert hw==hardware,run
        for name,data in records.items():tables[name].extend(data)
        print(run.name,records['summary'][0]['ttft_cycles'],flush=True)
    ref={r['shape']:r for r in tables['summary'] if r['policy']=='base'}
    for b in tables['summary']:
        if b['policy']=='base':continue
        if b['shape'] not in ref:
            if args.require_pairs:raise RuntimeError('Missing control for '+b['case'])
            continue
        a=ref[b['shape']]
        tables['pairs'].append(dict(shape=b['shape'],policy=b['policy'],base=a['ttft_cycles'],
             ttft=b['ttft_cycles'],saved=a['ttft_cycles']-b['ttft_cycles'],
             percent=round(100*(1-b['ttft_cycles']/a['ttft_cycles']),4),
             hbm_delta_bytes=sum(b[k]-a[k] for k in ('hbm_read_bytes','hbm_write_bytes')),
             q_hits=b['queries'],q_capture_p95=b['start_to_capture_p95'],tu_percent=b['tu_percent']))
    for name,rows_ in tables.items():write(w/(name+'.csv'),rows_)


if __name__=='__main__':
    main()
