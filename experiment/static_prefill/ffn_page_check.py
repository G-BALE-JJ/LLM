"""Audit residency versus page layout interaction by reusing exactly the planned decisions."""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import argparse

from audit import table
from campaign import read, write, digest, accepted
from cohort_analysis import audit_case
from graph import require
from matched_l1 import MODE
from lm_placement_check import verify_graph
from plan_analysis import late_tasks, compare


def observe(item):
    path, paired, ref, cfg, design, policy, dma, plans = item
    require(accepted(path) and accepted(paired), 'Incomplete combined control')
    meta = read(path/'complete.json')
    old = read(paired/'complete.json')
    require(old['plans']==meta['plans'] and digest(path/'schedule.bin')==meta['plans']['schedule.bin'],
            'FFN plan differs across LM address placement')
    require((path/'program.bin').samefile(ref/'program.bin') and
            (path/'golden.bin').samefile(ref/'golden.bin'), 'Different weights, task list or oracle')
    if policy!='b3':
        require(meta['script']==cfg['script'] and meta['design']==cfg['design_hash'], 'Wrong compiler')
    spec = dict(path=str(path),dma=dma)
    # The shifted graph uses the validated page control as the numerical oracle.
    # Analyze with that source graph and the same real memory network.
    base = Path(cfg['placement'])
    from audit import analyze
    from group_timing import read_case, gates, aggregate_groups
    from cohort_analysis import audit_graph, observed_fifth, retired_prefix
    from window_budget import compare_budget
    from pipeline_trace import ff_flow, logits, lm_metrics
    require(meta['libraries']==old['libraries']==read(ref/'complete.json')['libraries'], 'Mixed builds')
    manifest = read(path/'manifest.json')
    require(manifest['config']==read(ref/'manifest.json')['config'], 'Configuration mismatch')
    data = analyze(path,l1=True,graph_root=base,control=ref)
    tasks, storage, trace = read_case(path)
    audit_graph(path,tasks,storage,manifest)
    lm = logits(path,tasks,storage,trace)
    data['lm_workers']=lm
    data['flows'],data['hbm_nodes']=ff_flow(path,tasks,storage)
    data['groups']=gates(path,tasks,storage,trace)
    data['readiness']=list(aggregate_groups(data['groups']))
    data['fifth']=observed_fifth(path,data['lifetimes'],trace,data['groups'],lm)
    data['budget']=compare_budget(path,tasks,storage,manifest,data['fifth'])
    m = data['summary'][0]
    m.update(lm_metrics(lm,read(path/'performance.json')))
    require(m['down_c_claims']==16 and m['verified_down_tiles']==2048 and len(data['groups'])==528,
            'Missed Down or FFN participation')
    require(retired_prefix(path,m['lm_start'])==retired_prefix(paired,m['lm_start']),
            'Unexpected prefix change after LM relocation')
    tail, groups = late_tasks(path,plans,policy)
    data['suffix_tasks'],data['suffix_groups']=tail,groups
    m.update(strategy=policy, aligned=0, matched_dma=int(dma), layers=1,
             source_path=str(path),candidate_count=sum(r['selected'] for r in tail),
             actual_count=sum(r['local'] for r in tail),suffix_hbm=sum(r['written'] for r in tail),
             suffix_last=max(r['end'] for r in groups),suffix_span_sum=sum(r['span'] for r in groups),
             producer_sum=sum(r['producer_sum'] for r in groups),release_sum=sum(r['release_sum'] for r in groups),
             next_dispatch_sum=sum(r['next_dispatch_sum'] for r in groups),
             suffix_wait_output=sum(r['wait_output'] for r in tail),
             suffix_skew=sum(r['rendezvous_skew'] for r in tail),
             down_end=max(r['end'] for r in data['operators'] if r['label']=='l0.down'),
             partner_gap=sum(r['partner_gap'] for r in data['groups']),
             after_group=sum(r['after_group'] for r in data['groups']))
    require(m['candidate_count']==32, 'Unmatched plan cardinality')
    for part in data.values():
        for r in part:
            r['plan_case']='s1024-page:'+policy+('+dma' if dma else '')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--jobs',type=int,default=2)
    args = parser.parse_args()
    work = args.work.resolve()
    cfg = read(work/'design.json')
    cfg['design_hash']=digest(work/'design.json')
    planner = Path(cfg['planner'])
    design = read(planner/'design.json')
    plans = read(planner/'search.json')['plans']
    require(cfg['prior_design']==digest(planner/'design.json'),'Changed decisions')
    verify_graph(Path(cfg['source']),Path(cfg['original']))
    items=[]
    for policy in ('b3','b4','b5','b6'):
        for dma in (False,True):
            name=policy+('+dma' if dma else '')
            ref=Path(cfg['placement'])/'runs'/('s1024-page-'+('dma' if dma else 'base'))
            case='s1024:'+name
            original=design['controls'].get(case)
            paired=Path(original['path']) if original else planner/'runs'/case.replace(':','-')
            path=ref if policy=='b3' else work/'runs'/('s1024-page-'+name)
            items.append((path,paired,ref,cfg,design,policy,dma,plans))
    data=defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for item,out in zip(items,pool.map(observe,items),strict=True):
            print(item[0].name,out['summary'][0]['ttft'],flush=True)
            for k,part in out.items():
                data[k].extend(part)
    compare(data,plans)
    args.out.mkdir(parents=True)
    for k,part in data.items():
        table(args.out/(k+'.csv'),part)
    write(args.out/'audit.json',dict(design=cfg['design_hash'],cases=[str(x[0]) for x in items],
          scripts={p.name:digest(p) for p in Path(__file__).parent.glob('*.py')}))


if __name__=='__main__':
    main()
