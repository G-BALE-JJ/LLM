"""Collect compact, nonduplicated evidence for one-layer pipeline comparisons."""
from collections import Counter
from math import prod
from pathlib import Path
import argparse

from audit import rows, table
from campaign import ROOT, SHAPES, accepted, digest, read, write, plan_files
from graph import require
from matched_l1 import BASE, MODE

REPORT = ('ttft','pre_lm','lm_span','post_lm','lm_last_worker','lm_skew',
          'lm1_max_write','lm2_max_write','critical_mac','critical_output','critical_other',
          'tu_pct','hbm_read_bytes','hbm_write_bytes','noc_link_byte_hops','resident_consumer_bytes',
          'peak_pages','peak_entries','allocated_pct','published_pct','allocator_capacity_denials',
          'allocator_directory_denials','allocator_segment_denials','dma_pages','dma_busy',
          'translation_backpressure','dma_idle_byte_cycles','early_grants','down_c_claims',
          'verified_down_tiles','tasks','tensors','token')


def shape_table(standard, weights):
    baseline = {r['case']:r for r in rows(standard/'final/summary.csv')}
    mapping = {r['case']:r for r in rows(weights/'final/summary.csv')}
    out = []
    for s in SHAPES:
        plain, dma = baseline[s+'-base'],baseline[s+'-dma']
        active = s+'-page-base' in mapping
        aligned = mapping.get(s+'-page-base',plain)
        direct = mapping.get(s+'-page-dma',dma)
        require(all(v['token']==plain['token'] for v in [dma,aligned,direct]), 'Token drift')
        out.append(dict(shape=s, moved=int(active), original=int(plain['ttft']),direct=int(dma['ttft']),
                   page=int(aligned['ttft']),page_direct=int(direct['ttft']),
                   chosen_case=direct['case'], gain=int(plain['ttft'])-int(direct['ttft'])))
    return out


def ratios(points):
    def ratio(after,before):
        return prod(r[after]/r[before] for r in points)**(1/len(points))
    return dict(direct_vs_original=ratio('direct','original'),page_vs_original=ratio('page','original'),
                page_direct_vs_original=ratio('page_direct','original'),
                page_direct_vs_direct=ratio('page_direct','direct'),
                page_direct_vs_page=ratio('page_direct','page'))


def collect(work, audits, libraries, base, holdout):
    summary = {}
    for source in audits:
        for r in rows(source/'final/summary.csv'):
            if not r['case'] in {p.name for p in (work/'runs').iterdir()}:
                continue
            if r['case'] in summary:
                require(all(r[k]==summary[r['case']][k] for k in REPORT), 'Control mismatch')
            summary[r['case']] = r
    out = []
    for p in sorted((work/'runs').iterdir()):
        require(accepted(p) and p.name in summary,'Unverified result '+p.name)
        complete = read(p/'complete.json')
        m = read(p/'manifest.json')
        config = m['config']
        perf = read(p/'performance.json')
        result = read(p/'validation.json')
        network = read(p/'resolved_network.json')
        row = summary[p.name]
        shape = 's'+str(config['prompt'])
        if config['kv_heads']==4 and config['hidden']==2048:
            shape+='-kv4'
        elif config['hidden']==1024:
            shape+='-h1024'
        src = (holdout if config['seed']==23 else base)/'inputs'/shape
        plans = {f.name:digest(f) for f in plan_files(p)}
        require(complete['libraries']==libraries and plans==complete['plans']
                and plans['schedule.bin']==read(src/'hashes.json')['schedule.bin'],
                'Build, dependency or plan drift '+p.name)
        require((config['layers'],config['decode'])==(1,0) and config['architecture']['tu_per_worker']==64
                and config['sfu_precision']=='fp16' and perf['accounting_closed']
                and int(row['ttft'])==complete['cycles']==perf['ttft_cycles']
                ==perf['token_ready_cycles'][0]-perf['request_start_cycle']
                and int(row['token'])==m['tokens'][0]
                and int(row['tensors'])==result['bitwise_tensors']==len(m['checks'])
                and int(row['tasks'])==m['tasks'] and network['ticks_per_cycle']==1000
                and network['ltcm_local_bytes_per_cycle']==256 and
                network['ltcm_read_ports']==network['ltcm_write_ports']==1,'Contract violation')
        node_files = {f'hbm_{k}_node{i}.bin' for k in ('init','out') for i in range(4)}
        require({p.name for p in p.glob('hbm_*_node*.bin')}==node_files and
                all((p/name).stat().st_size==network['hbm_node_bytes'] for name in node_files)
                and all((p/name).stat().st_nlink==1 for name in node_files if '_out_' in name)
                and (p/'output.bin').is_file() and (p/'sst.log').is_file(), 'Missing raw evidence')
        out.append(dict(work=work.name,case=p.name,shape=shape,seed=config['seed'],kv_heads=config['kv_heads'],
                   layers=config['layers'], decode=config['decode'],weights=config['persistent_weights'],
                   **{k:row[k] for k in REPORT}, schedule=plans['schedule.bin'],
                   path=str(p.resolve().relative_to(ROOT))))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    for name in ('cohort','columns','weights','planner','holdout','cross'):
        parser.add_argument('--'+name, type=Path,required=True)
    parser.add_argument('--base',type=Path,default=BASE)
    args=parser.parse_args()
    libs=read(args.base/'runs'/('s1024-'+MODE)/'complete.json')['libraries']
    cases = []
    for work,expected in ((args.cohort,44),(args.columns,8),(args.weights,12),
                          (args.planner,28),(args.holdout,2),(args.cross,6)):
        results=collect(work.resolve(),[args.planner if work==args.holdout else work],
                        libs,args.base,args.holdout)
        require(len(results)==expected,'Missing execution '+work.name)
        cases.extend(results)
    require(len({r['path'] for r in cases})==len(cases),'Duplicate executions')
    scores=shape_table(args.columns,args.weights)
    counts={k:sum(int(r[k]) for r in cases) for k in ('tasks','tensors','down_c_claims',
            'verified_down_tiles','dma_pages','allocator_capacity_denials','allocator_directory_denials',
            'allocator_segment_denials')}
    out=args.out
    out.mkdir(parents=True)
    table(out/'verified.csv',cases)
    table(out/'shapes.csv',scores)
    write(out/'summary.json',dict(runs=len(cases),by_shape=Counter(r['shape'] for r in cases),
          libraries=libs,**counts,ratios=ratios(scores),audit_script=digest(Path(__file__))))
    print(len(cases),counts,ratios(scores))


if __name__=='__main__':
    main()
