"""Analyze actual executions only. No estimated cycles enter the simulator."""
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from statistics import median
import argparse
import re
from pathlib import Path

from audit import analyze, rows, table, role
from campaign import read, write, digest, accepted
from graph import Storage, read_tasks, require
from overlap_l1 import BASE, MODE
from tu_analysis import MAC
from intervals import merged, overlap


def down_trace(path, jobs):
    # Relate native array times, including both split groups, to scheduler
    # timestamps. The launch event in the operand log is the TE submission.
    by_worker=defaultdict(list)
    timing={}
    with (path/'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[PREFILL_DOWN_OPERANDS]'):
                d={k.decode():int(v) for k,v in re.findall(rb'(\w+)=(\d+)',line)}
                key=d['worker'],d['launch']+1
                require(key not in timing and d['a_write']<=d['a_read']<=d['launch']
                        and d['b_issue']<=d['b_write']<=d['b_read']<=d['launch'],'Down order')
                timing[key]=d
            elif line.startswith(b'[RESOURCE_INTERVAL] domain=array resource=compute '):
                w,a,b,n=map(int,MAC.search(line).groups())
                by_worker[w].append((a//1000,b//1000))
    boundaries=[]
    for w,seq in by_worker.items():
        previous=None
        for a,b in sorted(seq):
            d=timing.pop((w,a),None)
            if d and d['kt']%32==0 and d['kt'] and not d['nt']:
                require(d['prev_mac_done']==previous and d['task'] in jobs,'Missing predecessor')
                ready=max(d['demand'],d['b_read'],d['a_read'])
                require(previous<=d['demand']<=ready<=a,'Negative critical interval')
                boundaries.append(dict(case=path.name,worker=w,kt=d['kt'],idle=a-previous,
                     until_demand=d['demand']-previous,operand_wait=ready-d['demand'],
                     after_ready=a-ready,write_slack=d['demand']-d['a_write'],
                     b_issue_offset=d['b_issue']-previous,b_last=int(d['b_read']>=d['a_read'])))
            previous=b
    require(not timing,'Unmatched Down launch')
    return boundaries


def measure(item):
    p,base=item
    meta=read(p/'complete.json')
    shape,policy=meta['case'].split(':')
    ref=base/'runs'/(shape+'-'+MODE)
    data=analyze(p,l1=True,graph_root=base,control=ref)
    m=data['summary'][0]
    m['layers']=1
    cfg=read(p/'manifest.json')['config']
    expected=dict(read(ref/'manifest.json')['config'])
    if 'dma' in policy.split('+'):
        expected['persistent_weights']=2
    if 'trace' in policy.split('+'):
        expected['ltcm_down_trace']=True
    require(expected==cfg, f'Configuration drift: {p.name} {set(k for k in cfg.keys()|expected.keys() if cfg.get(k)!=expected.get(k))}')
    old=read(ref/'complete.json')
    require(meta['libraries']==old['libraries'] and (p/'golden.bin').samefile(ref/'golden.bin'),
            'Build or oracle mismatch')
    st=Storage(read(p/'manifest.json')['checks'])
    _,tasks=read_tasks(p/'program.bin')
    _,original=read_tasks(ref/'program.bin')
    require(Counter(map(tuple,tasks))==Counter(map(tuple,original)),'Descriptor changes')
    if 'lead' not in policy and 'two' not in policy:
        require(tasks==original,'Unplanned task order')
    m['gain_pct']=round(100*(1-m['ttft']/old['cycles']),4)
    trace={int(r['task']):r for r in rows(p/'trace.csv.tasks.csv')}
    def time(i,k):
        return int(trace[i][k+'_cycle'])
    epochs=defaultdict(dict)
    jobs=set()
    workers=defaultdict(lambda:defaultdict(list))
    for i,t in enumerate(tasks):
        label=role(t,st).split('.')[-1]
        if label in ('gate','up','down') and t[7]==64 and t[38] and (
                t[9]>2048 or t[8]>=4096 or (t[9]==2048 and t[8]>=256)):
            epochs[t[1]//2,t[5]][t[1]]=i
        if label=='down':
            jobs.add(i)
        if label in ('score','pv','p','old','out','down','swiglu','logits','finalnorm'):
            workers[t[1]][label].append((time(i,'worker_start'),time(i,'worker_end')))
    cohorts=[]
    for (pair,addr),group in epochs.items():
        if len(group)!=2:
            continue
        a,b=[group[j] for j in (pair*2,pair*2+1)]
        for i,j in ((a,b),(b,a)):
            cohorts.append(dict(case=p.name,worker=tasks[i][1],partner=tasks[j][1],
                   label=role(tasks[i],st),weight=addr,task=i,partner_task=j,
                   dag_ready=time(i,'ready'),peer_dag_ready=time(j,'ready'),
                   dispatch=time(i,'dispatch'),peer_dispatch=time(j,'dispatch'),
                   retire=time(i,'retire'),peer_retire=time(j,'retire'),
                   cohort_denials=int(trace[i]['cohort_denials']),
                   allocator_denials=int(trace[i]['allocator_busy_denials'])))
    shared=set()
    with (p/'sst.log').open() as log:
        for line in log:
            if line.startswith('[HYBRID_WEIGHT_SHARE]'):
                fields={k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',line)}
                shared.add((fields['core'],fields['epoch']))
    require(all((r['worker'],r['weight']) in shared for r in cohorts),'Missing shared weight epoch')
    data['cohorts']=cohorts
    m['ffn_cohort_pairs']=len(cohorts)//2
    m['partner_denials']=sum(r['cohort_denials'] for r in cohorts)
    m['ffn_dispatch_skew_max']=max((abs(r['dispatch']-r['peer_dispatch']) for r in cohorts),default=0)
    for key,x,y in [('attention',['score','pv'],['p','old','out']),
                    ('down_swi',['down'],['swiglu']),('lm_norm',['logits'],['finalnorm'])]:
        m[key+'_overlap']=sum(overlap(merged(sum((g[l] for l in x),[])),
                                     merged(sum((g[l] for l in y),[]))) for g in workers.values())
    for n in (5,9,16):
        for parity in (0,1):
            group=[r for r in data['lifetimes'] if r['pair']==n and r['worker']%2==parity]
            if group:
                m[f'pair{n}_wait_{parity}']=median(r['wait'] for r in group)
                m[f'pair{n}_spills_{parity}']=sum(r['spills'] for r in group)
    for r in data['operators']:
        if r['label'] in ('l0.pv','l0.down','l0.up','l0.gate','logits','l0.residual1'):
            m[r['label']+'_begin']=r['begin']
            m[r['label']+'_end']=r['end']
    if shape=='s1024':
        checks={int(r['worker']):r for r in rows(p/'trace.csv.window_checks.csv') if r['early']=='1'}
        info=[]
        for w in (12,13):
            fifth=next(r for r in data['lifetimes'] if r['worker']==w and r['pair']==5)
            down=next(i for i in jobs if tasks[i][1]==w)
            info.append(dict(case=p.name,worker=w,gate=fifth['gate'],up=fifth['up'],
                        spills=fifth['spills'],pages=checks[w]['free_pages'],entries=checks[w]['free_entries'],
                        ready=fifth['ready'],dispatch=fifth['dispatch'],wait=fifth['wait'],
                        down_dispatch=time(down,'dispatch'),down_retire=time(down,'retire'),
                        lm_start=m['lm_start'],ttft=m['ttft']))
        data['pair12']=info
    if 'trace' in policy:
        data['boundaries']=down_trace(p,jobs)
        if shape=='s1024':
            require(len(data['boundaries'])==48,'Missing window switch')
    if policy.endswith('+trace'):
        reference=p.with_name(p.name.removesuffix('+trace'))
        for f in ('trace.csv','trace.csv.tasks.csv','trace.csv.admission.csv','performance.json'):
            require(digest(reference/f)==digest(p/f),'Observation drift')
    return data


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--jobs',type=int,default=4)
    args=parser.parse_args()
    paths=sorted(f.parent for f in args.work.glob('runs/*/complete.json'))
    require(paths and all(accepted(p) for p in (args.work/'runs').iterdir()),'Incomplete runs')
    require(len(paths)==len(list(args.work.glob('logs/*.log'))),'Missing case')
    require(len({tuple(sorted(read(p/'complete.json')['libraries'].items())) for p in paths})==1,
            'Mixed builds')
    tables=defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for p,data in zip(paths,pool.map(measure,[(p,args.base) for p in paths]),strict=True):
            for k,v in data.items():
                tables[k].extend(v)
            print(p.name,data['summary'][0]['ttft'],flush=True)
    args.out.mkdir(parents=True)
    for k,v in tables.items():
        table(args.out/(k+'.csv'),v)
