"""Full L1 verification and critical-path evidence for TileMC v0.2."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from plan_analysis import late_tasks

from v02_l1 import WORK, DIRECT, contract, read, write, plan_files, accepted, digest
from graph import require, read_tasks, Storage
from audit import rows, table, times, spans, role, log_metrics
from group_timing import gates, aggregate_groups
from cohort_analysis import audit_graph, retired_prefix
from pipeline_trace import down, ff_flow, logits, lm_metrics, values
from tu_analysis import intervals
from lifetimes import fences, verify_wo
from report import pressure, stage_residency
from intervals import native


def check_transport(p, m, cfg):
    alloc=list(rows(p/'trace.csv.ltcm.csv'))
    dma=[r for r in rows(p/'trace.csv.ltcm.csv.dma.csv') if r['mode']=='0']
    landing=list(rows(p/'trace.csv.ltcm.csv.dma_landing.csv'))
    mapped=list(rows(p/'trace.csv.ltcm.csv.persistent.csv'))
    for data in (alloc,dma,landing,mapped):
        require(sorted(int(r['worker']) for r in data)==list(range(16)),'Worker counters')
    require(all(r['allocations']==r['closes'] and int(r['peak_directory_entries'])<=cfg.get('ltcm_directory_entries', 64)
                and int(r['peak_frames'])<=512 and r['claimed_frames_end']=='0' for r in alloc),
            'Unclosed or overcommitted LTCM')
    require(all(r['allocations']==r['releases'] for r in landing),'Landing leak')
    require(all(r['mapped_tiles']==r['mapped_acks'] and int(r['mapped_bytes'])==8192*int(r['mapped_tiles'])
                and r['bindings']==r['resumed']=='0' for r in mapped),'DMA completion')
    def total(key,data=alloc):
        return sum(int(r[key]) for r in data)
    for k in ('capacity','segment','directory'):
        m['allocator_'+k+'_denials']=total(k+'_misses')
    m.update(peak_pages=max(int(r['peak_frames']) for r in alloc),
             peak_entries=max(int(r['peak_directory_entries']) for r in alloc),
             allocated_pct=100*total('claimed_byte_cycles')/(total('cycles')*2097152),
             dma_pages=total('page_cycles',dma),dma_busy=total('busy_cycles',dma),
             dma_idle_byte_cycles=4096*total('idle_page_cycles',landing),
             **{k:total(k) for k in ('allocations','translation_backpressure','borrowed_byte_cycles')},
             **{k:total(k,mapped) for k in ('mapped_tiles','read_spans','write_spans','full_cycles','issue_slot_cycles')})
    require(bool(m['mapped_tiles'])==bool(cfg.get('persistent_weights')), 'Mapped path did not match')
    claims,rejected=pressure(p,m,partial_trace=not cfg.get('ltcm_unified_sram_admission'))
    m['unattributed_denials']=sum(r['attempts'] for r in rejected if r['path']=='unattributed')
    credits=[]
    channels=set()
    with (p/'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'GOLEM_MEMNIC_DMA_CREDIT_CONSERVATION '):
                credits.append(values(line))
            elif line.startswith(b'RAMULATOR2_COMMAND_SUMMARY '):
                d=values(line)
                channels.add((d['node'],d['channel']))
    require(len(channels)==32 and credits and all(v['pending']==0 and v['admitted']==v['released']
            and v['available']==v['cap'] for v in credits),'Transport did not drain')
    return claims,rejected


def check_down(p, cfg, ts, tasks, claims):
    single={}
    peers={}
    for r in rows(p/'trace.csv.ltcm.csv.peer.csv'):
        if r['state']!='ltcm':
            continue
        require(int(r['grant_cycle'])<=int(r['first_source_read_cycle'])<=int(r['last_write_ack_cycle']),
                'Peer activation lifetime')
        if not r['reader1']:
            single[int(r['reader0'])]=r
        for k in ('reader0','reader1'):
            if r[k]:
                peers[int(r[k])]=r
    protected={int(r['task']):r['protect'] for r in claims}
    require(set(protected)==(set(single) if cfg.get('ltcm_unified_sram_admission') else set()),
            'Incomplete split C protection')
    grants=defaultdict(list)
    for r in rows(p/'trace.csv.admission.csv'):
        if r['event']=='reserve' and r['result']=='granted':
            if r['path']=='peer_activation' and r['progress_mode']=='protect':
                require(r['progress_requests']=='2:458752' and min(int(r[k]) for k in
                        ('page_headroom','directory_headroom'))>=1,'Missing C or DMA protection')
            if r['path'] in ('peer_activation','peer_window_c') and any(
                    t.startswith('2:') for t in r['requests'].split('|')):
                grants[int(r['worker'])].append(r)
    valid=set()
    for i,peer in peers.items():
        w=tasks[i][1]
        require(any(int(r['grant_cycle'])<=ts[i]['worker_start_cycle'] and
                   (int(r['task'])==i if i in single else int(r['grant_cycle'])<=int(peer['grant_cycle']))
                   for r in grants[w]), 'No actual C grant')
        valid.update((i,k) for k in range(tasks[i][9]//64))
    for r in rows(p/'trace.csv.ltcm.csv.peer_tiles.csv'):
        i,k=int(r['task']),int(r['kt'])
        a,b,c=(int(r[name]) for name in ('write_ack_cycle','last_read_ack_cycle','close_cycle'))
        require((i,k) in valid and int(r['worker'])==tasks[i][1] and
                protected.get(i,1)<=a<=b<=c<=ts[i]['retire_cycle'],'Bad A tile ACK')
        valid.remove((i,k))
    require(not valid,'Missing peer tile')
    return len(peers),sum(tasks[i][9]//64 for i in peers)


def measure(p):
    meta=read(p/'complete.json')
    shape,policy=meta['case'].split(':')
    flags=policy.split('+')
    work=p.parent.parent
    src=Path(meta['source'])
    m=read(p/'manifest.json')
    cfg=m['config']
    contract(cfg,shape)
    expected=read(work/'runs'/(shape+'-standard')/'manifest.json')['config']
    if 'static' in flags:
        expected['static_prefill']='lm+pack+sharedA'
        if expected['prompt']>=64:
            expected.update(frontend_head_major_q=True, static_prefill='lm+pack+sharedA+headq')
        if expected['prompt']%64==0 and expected['intermediate']==8192:
            expected['ffn_packed_512']=True
    if flags[0]=='direct':
        expected.update(DIRECT)
    if 'dma' in flags or 'shared' in flags:
        expected.update(persistent_weights=2 if 'dma' in flags else 1)
    require(cfg==expected and accepted(p),'Unexpected settings')
    require(read(p/'resolved_network.json')==read(work/'runs/s1024-standard/resolved_network.json'),
            'Network drift')
    perf=read(p/'performance.json')
    require(perf['ttft_cycles']==meta['cycles']==perf['token_ready_cycles'][0]-perf['request_start_cycle']
            and perf['ticks_per_cycle']==1000 and perf['accounting_closed'],'Timing mismatch')
    require({f.name:digest(f) for f in plan_files(p)}==meta['plans'],'Changed plans')
    require(all((p/n).samefile(src/n) for n in meta['inputs'] if n!='manifest.json'),'Input drift')
    require(len(list(p.glob('hbm_*_node*.bin')))==8 and all(f.stat().st_size==cfg['hbm_node_mib']<<20
            for f in p.glob('hbm_*_node*.bin')),'Missing nodes')
    require(read(p/'assembled.json')['size']==(p/'golden.bin').stat().st_size,'Incomplete assembly')
    _,jobs=read_tasks(p/'program.bin')
    st=Storage(m['checks'])
    audit_graph(p,jobs,st,m)
    ts=times(p,jobs)
    stages,ops=spans(p,ts,jobs,[role(t,st) for t in jobs])
    trace=dict(enumerate(ts))
    tu=read(p/'tu_utilization.json')
    result=dict(case=p.name,shape=shape,policy=policy,ttft=meta['cycles'],token=m['tokens'][0],
                tensors=read(p/'validation.json')['bitwise_tensors'],tasks=len(jobs),
                tu_pct=tu['phases']['prefill']['compute_utilization_percent'],
                launches=tu['complete_tu_launches'])
    require(result['tensors']==len(m['checks']) and result['tasks']==perf['prefill']['tasks'],'Task mismatch')
    for key in ('hbm_read_bytes','hbm_write_bytes'):
        result[key]=sum(r[key] for r in ts)
        require(result[key]==perf['prefill'][key],'Logical traffic')
    result.update(log_metrics(p))
    require(result['commits']==cfg['kv_heads'],'KV mismatch')
    result.update(native(p))
    result.update(fences(p,jobs,ts,64))
    result.update(verify_wo(p,jobs,st,ts))
    claims,reject=check_transport(p,result,cfg)
    count,tiles=check_down(p,cfg,ts,jobs,claims)
    result.update(peer_tasks=count,verified_tiles=tiles)
    groups=gates(p,jobs,st,trace)
    lm=logits(p,jobs,st,ts)
    result.update(lm_metrics(lm,perf))
    lm_start=min(r['dispatch'] for r in lm)
    result['lm_start']=lm_start
    result['lm_skew']=max(r['retire'] for r in lm if r['wave']==2)-min(r['retire'] for r in lm if r['wave']==2)
    result['prefix_tasks'],result['prefix_hash']=retired_prefix(p,lm_start)
    result['down_end']=max(ts[i]['retire_cycle'] for i in stages['l0.down'])
    result['down_after_lm']=sum(ts[i]['retire_cycle']>lm_start for i in stages['l0.down'])
    result['groups']=len(groups)//2
    result['partner_gap']=sum(r['partner_gap'] for r in groups)
    result['after_group']=sum(r['after_group'] for r in groups)
    occupancy=stage_residency(p,[('all',perf['request_start_cycle'],perf['token_ready_cycles'][0])])
    result['published_pct']=occupancy['all']['published_residency_percent']
    flows,hbm=ff_flow(p,jobs,st)
    gaps,_=intervals(p)
    out=dict(summary=[result],operators=ops,groups=groups,readiness=list(aggregate_groups(groups)),
             lm_workers=lm,claims=claims,rejections=reject,flows=flows,hbm_nodes=hbm,gaps=gaps)
    if flags[-1] in ('cap','b3','b4','b5','b6'):
        plans=read(work/'planning.json')['decision']
        tasks,episodes=late_tasks(p,[dict(g,cap=[[],[]]) for g in plans],flags[-1])
        require(len(episodes)==8 and len(tasks)==256,'Incomplete FFN plan')
        require(sum(t['selected'] for t in tasks)==(0 if flags[-1]=='cap' else 32),'Candidate budget')
        out.update(suffix_tasks=tasks,suffix_groups=episodes)
        result.update(suffix_local=sum(t['local'] for t in tasks),
                      suffix_hold=sum(t['hold'] for t in tasks if t['local']),
                      suffix_end=max(e['end'] for e in episodes),
                      suffix_span_sum=sum(e['span'] for e in episodes),
                      suffix_producer_sum=sum(e['producer_sum'] for e in episodes))
    if count:
        data=down(p)
        out.update(down_summary=data['down_summary'],down_ports=data['down_ports'])
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('--work',type=Path,default=WORK)
    parser.add_argument('--jobs',type=int,default=3)
    parser.add_argument('--cases',nargs='+')
    args=parser.parse_args()
    root=args.work.resolve()
    paths=sorted(root/'runs'/k for k in args.cases) if args.cases else sorted((root/'runs').iterdir())
    require(paths and all(accepted(p) for p in paths),'Incomplete executions')
    require(len({tuple(sorted(read(p/'complete.json')['libraries'].items())) for p in paths})==1,
            'Mixed builds')
    tables=defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for p,out in zip(paths,pool.map(measure,paths),strict=True):
            print(p.name,out['summary'][0]['ttft'],flush=True)
            for k,rows_ in out.items():
                tables[k].extend(rows_)
    args.out.mkdir(parents=True)
    for name,records in tables.items():
        table(args.out/(name+'.csv'),records)
    write(args.out/'verification.json',dict(cases=[p.name for p in paths],
          sources={f.name:digest(f) for f in Path(__file__).parent.glob('*.py')}))


if __name__=='__main__':
    main()
