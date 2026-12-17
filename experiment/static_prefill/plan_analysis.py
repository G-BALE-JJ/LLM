"""Full-graph and rendezvous checks for the bounded FFN planner."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from audit import rows, table
from campaign import accepted, read, write, digest
from cohort_analysis import audit_case
from ffn_planner import owner_stripes, bind, profile, select
from graph import require
from group_timing import read_case
from pipeline_trace import values


def late_tasks(path, plans, policy):
    """Join actual HBM writes, local closes and weight-release waits at each stage."""
    stripes = owner_stripes(path)
    if not stripes:
        return [], []
    _, _, timing = read_case(path)
    ends, waits = {}, {}
    writes = Counter()
    closes = {}
    for r in rows(path/'trace.csv.hbm_writes.csv'):
        writes[int(r['task'])] += int(r['bytes'])
    for r in rows(path/'trace.csv.admission.csv'):
        if r['event']=='reader_close':
            closes[int(r['object_task'])] = int(r['cycle'])
    with (path/'sst.log').open('rb') as log:
        for line in log:
            if line.startswith(b'[HYBRID_GEMM_DIAGNOSTIC]'):
                f = values(line)
                ends[f['task']] = f['end']
            elif line.startswith(b'[GEMM_WINDOW_FLOW]'):
                f = values(line)
                waits[f['epoch']] = f['wait_output']
    out, summary = [], []
    for plan in plans:
        a,b = plan['leader'],plan['peer']
        expected = plan.get(policy,[[0,1],[0,1]])
        stages = []
        for k, members in enumerate(zip(stripes[a][16:],stripes[b][16:],strict=True)):
            ids = [m['task'] for m in members]
            ready = max(timing[i]['ready_cycle'] for i in ids)
            dispatch = min(timing[i]['dispatch_cycle'] for i in ids)
            end = max(ends[i] for i in ids)
            retire = max(timing[i]['retire_cycle'] for i in ids)
            require(ready<=dispatch<=end<=retire, 'Producer sequence broken')
            stages.append((dispatch,end,retire))
            for side,obj in enumerate(members):
                i = obj['task']
                actual = writes[i]==0
                require(writes[i] in (0,obj['bytes']) and actual==(i in closes),
                        'Unaccounted producer output')
                users = obj['readers']
                last_ack = max(timing[j]['retire_cycle'] for j in users)
                require(not actual or closes[i]==last_ack, 'Bad suffix release')
                selected = k in expected[side]
                require(not actual or selected, 'Retained unscheduled object')
                out.append(dict(case=path.name, policy=policy, leader=a, **obj,
                       selected=int(selected), local=int(actual), fallback=int(selected and not actual),
                       written=writes[i], dispatch=timing[i]['dispatch_cycle'], gemm_end=ends[i],
                       wait_output=waits[i], rendezvous_skew=end-ends[i], retire=timing[i]['retire_cycle'],
                       first_swi=min(timing[j]['dispatch_cycle'] for j in users),
                       last_swi=last_ack, hold=last_ack-timing[i]['retire_cycle']))
        require(all(p[2]<=q[0] for p,q in zip(stages,stages[1:])), 'Overlapping shared epochs')
        summary.append(dict(case=path.name, policy=policy, leader=a, peer=b, begin=stages[0][0],
                    end=stages[-1][2], span=stages[-1][2]-stages[0][0],
                    producer_sum=sum(e-d for d,e,r in stages), release_sum=sum(r-e for d,e,r in stages),
                    next_dispatch_sum=sum(q[0]-p[2] for p,q in zip(stages,stages[1:]))))
    return out, summary


def verify_plan(path,case,spec,plans):
    root = Path(spec['base'])
    shape, _ = case.split(':')
    source = root/'inputs'/shape
    require(digest(source/'hashes.json')==spec['frozen'], 'Mismatched planning source')
    old = read(source/'manifest.json')
    m = read(path/'manifest.json')
    policy = spec['policy']
    toggled = bind(source,plans,policy) if policy!='b3' else []
    require(toggled==spec['toggled'] and
            set(old['dataflow'].get('ffn_hbm',[])) ^ set(toggled) == set(m['dataflow'].get('ffn_hbm',[]))
            and set(old['dataflow']['resident_tasks']) ^ set(toggled) == set(m['dataflow']['resident_tasks']),
            'Different actions or logical budget')
    require(m['config']['persistent_weights']==1+spec['dma'] and
            m['config']['seed']==old['config']['seed'], 'Wrong path or seed')
    if not spec['aligned']:
        require(digest(path/'program.bin')==read(source/'hashes.json')['program.bin'], 'Program drift')


def measure(item):
    case, spec, root, plans, design = item
    path = Path(spec['path']) if 'path' in spec else root/'runs'/case.replace(':','-')
    verify_plan(path,case,spec,plans)
    extra = [spec] if 'path' in spec else []
    data = audit_case((path,Path(spec['base']),design,'planner',*extra))
    tasks, groups = late_tasks(path,plans,spec['policy'])
    data['suffix_tasks'] = tasks
    data['suffix_groups'] = groups
    m = data['summary'][0]
    m.update(strategy=spec['policy'], aligned=int(spec['aligned']), source_path=str(path),
             candidate_count=sum(r['selected'] for r in tasks),
             actual_count=sum(r['local'] for r in tasks),
             suffix_hbm=sum(r['written'] for r in tasks),
             suffix_last=max((r['end'] for r in groups),default=0),
             suffix_span_sum=sum(r['span'] for r in groups),
             producer_sum=sum(r['producer_sum'] for r in groups),
             release_sum=sum(r['release_sum'] for r in groups),
             next_dispatch_sum=sum(r['next_dispatch_sum'] for r in groups),
             suffix_wait_output=sum(r['wait_output'] for r in tasks),
             suffix_skew=sum(r['rendezvous_skew'] for r in tasks))
    require(m['suffix_span_sum']==m['producer_sum']+m['release_sum']+m['next_dispatch_sum'],
            'Rendezvous accounting')
    require(not groups or len(groups)==8 and m['candidate_count']==32, 'Unmatched budget')
    for part in data.values():
        for r in part:
            r['plan_case'] = case
    return data


def compare(data,plans):
    cases = defaultdict(dict)
    groups = {(r['plan_case'],r['leader']):r for r in data['suffix_groups']}
    for r in data['summary']:
        if r['candidate_count']:
            cases[r['shape'],r['matched_dma'],r['aligned']][r['strategy']] = r
    for (shape,dma,aligned), strategies in sorted(cases.items()):
        require(set(strategies)=={'b3','b4','b5','b6'}, 'Missing planning controls')
        for baseline in ('b3','b4','b5'):
            a,b = strategies[baseline],strategies['b6']
            delta = {f'd_{k}':b[k]-a[k] for k in ('ttft','pre_lm','lm_span','post_lm','critical_output',
                'critical_mac','critical_other','hbm_bytes','noc_link_byte_hops','resident_consumer_bytes',
                'suffix_last','suffix_span_sum','producer_sum','release_sum','next_dispatch_sum','down_end',
                'suffix_wait_output','suffix_skew','suffix_hbm','actual_count','partner_gap','after_group')}
            require(delta['d_ttft']==delta['d_pre_lm']+delta['d_lm_span']+delta['d_post_lm'], 'TTFT')
            data['comparison'].append(dict(shape=shape,dma=dma,aligned=aligned,baseline=baseline,
                                      reference=a['ttft'],joint=b['ttft'],**delta))
            if baseline!='b5':
                continue
            for p in plans:
                x,y = [groups[r['plan_case'],p['leader']] for r in (a,b)]
                predicted = p['predicted_drain_reduction']
                expected = predicted['b6']-predicted['b5']
                actual = x['producer_sum']-y['producer_sum']
                data['prediction'].append(dict(shape=shape, dma=dma, aligned=aligned, leader=p['leader'],
                        changed=int(p['b5']!=p['b6']), expected_gain=expected, actual_gain=actual,
                        error=actual-expected, span_gain=x['span']-y['span'], end_gain=x['end']-y['end']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--split', choices=['train','holdout'])
    args = parser.parse_args()
    root = args.work.resolve()
    design = read(root/'design.json')
    require(design['profile_hash']==digest(root/'profile.json') and
            design['search_hash']==digest(root/'search.json'),'Stale decisions')
    costs = profile(Path(design['train']))
    require(costs==read(root/'profile.json'), 'Profile mismatch')
    plans = read(root/'search.json')['plans']
    for before,after in zip(plans,select(costs),strict=True):
        require(all(v==after[k] for k,v in before.items() if k!='host_ns'),'Decision drift')
    items = [(case,spec,root,plans,design) for case,spec in
             (design['cases']|design['controls']).items()
             if not args.split or case.startswith('s1024:')==(args.split=='train')]
    require(all(accepted(Path(s['path']) if 'path' in s else root/'runs'/c.replace(':','-'))
                for c,s,*_ in items), 'Missing planned executions')
    data = defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for item,out in zip(items,pool.map(measure,items),strict=True):
            print(item[0],out['summary'][0]['ttft'],flush=True)
            for k,part in out.items():
                data[k].extend(part)
    compare(data,plans)
    args.out.mkdir(parents=True)
    for k, part in data.items():
        table(args.out/(k+'.csv'),part)
    write(args.out/'audit.json',dict(design=digest(root/'design.json'), split=args.split,
          cases=[item[0] for item in items], units='cycles',
          scripts={p.name:digest(p) for p in Path(__file__).parent.glob('*.py')}))


if __name__=='__main__':
    main()
