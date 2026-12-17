"""Recheck logical weight identity and full-graph metrics after static placement."""
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from pathlib import Path
import argparse

from audit import analyze, rows, table
from campaign import SHAPES, read, write, accepted, digest, plan_files
from cohort_analysis import audit_graph, retired_prefix
from graph import read_tasks, require, Storage
from group_timing import read_case
from lm_placement import placement, verify_bytes, PAGE
from matched_l1 import BASE, MODE
from pipeline_trace import ff_flow, logits, lm_metrics


def verify_graph(src, original):
    meta = read(src/'placement.json')
    graph = read(src/'manifest.json')
    baseline = read(original/'manifest.json')
    original_header, old = read_tasks(original/'program.bin')
    header, changed = read_tasks(src/'program.bin')
    record = placement(baseline,original_header[3],meta['aligned'])
    require(all(meta[k]==v for k,v in record.items()) and
            original_header[:3]==header[:3] and header[3]==meta['new_size'], 'Wrong image')
    require(meta['source_hashes']==read(original/'hashes.json') and
            all(digest(original/f)==h for f,h in meta['source_hashes'].items()), 'Stale original')
    for name,offset in [('golden.bin',0),('program.bin',32)]:
        verify_bytes(original/name, src/name, record, offset)
    st = Storage(graph['checks'])
    restored = deepcopy(graph)
    next(s for s in restored['checks'] if s['name']=='lm_head')['address']=record['old']
    require(restored==baseline and st.end==header[3], 'Unexpected graph metadata')
    columns = []
    out = st.by_name['prefill.logits']['address']
    for before,after in zip(old,changed,strict=True):
        row = after.copy()
        if after[31]:
            column = (after[6]-out)//2
            require(after[6]==out+column*2 and after[5]==meta['new']+column*after[13],
                    'Mismatched immutable column')
            columns.append((column,column+after[8]))
            row[5] -= meta['new']-meta['old']
        require(row==before, 'Descriptor other than LM weight base changed')
    prev = 0
    for start,end in sorted(columns):
        require(start==prev and end>start, 'Gaps or overlaps in vocabulary')
        prev=end
    require(prev==graph['config']['vocab'], 'Incomplete vocabulary')
    audit_graph(src,changed,st,graph)
    return record


def observe(item):
    p, ref, baseline, mapping = item
    meta = read(p/'complete.json')
    orig = read(ref/'complete.json')
    source = p.parent.parent/'graphs'/meta['case'].split(':')[0]
    require(meta['libraries']==orig['libraries'] and meta['plans']==orig['plans']
            and all(digest(p/f)==h for f,h in meta['inputs'].items() if f!='manifest.json')
            and (p/'golden.bin').samefile(source/'golden.bin'), 'Unmatched run')
    expected = read(ref/'manifest.json')['config']
    mode = meta['case'].split(':')[1]
    if mode=='dma':
        expected['persistent_weights']=2
    require(expected==read(p/'manifest.json')['config'], 'Config drift')
    # The new graph has already been proven equivalent to the frozen one.
    data = analyze(p,l1=True,graph_root=p.parent.parent,control=ref)
    t,s,tr = read_case(p)
    m = data['summary'][0]
    data['lm_workers'] = logits(p,t,s,tr)
    data['flows'],data['hbm_nodes'] = ff_flow(p,t,s)
    m.update(lm_metrics(data['lm_workers'],read(p/'performance.json')))
    count,h = retired_prefix(p,m['lm_start'])
    require(count==int(baseline['pre_lm_retired']) and h==baseline['pre_lm_hash']
            and m['pre_lm']==int(baseline['pre_lm']), 'Pre-LM trace changed')
    tiles = sum(r['launches'] for r in data['lm_workers'])
    def fragments(addr):
        return tiles*((addr%PAGE+8192+PAGE-1)//PAGE)
    old = {k:float(baseline[k]) for k in ('ttft','lm_span','post_lm','lm1_max_write','read_spans',
           'issue_slot_cycles','full_cycles','hbm_bytes','noc_link_byte_hops','tu_pct','critical_output',
           'critical_mac','critical_other','translation_backpressure')}
    changes = {'d_'+k:round(m[k]-v,5) if k=='tu_pct' else m[k]-int(v) for k,v in old.items()}
    require(changes['d_ttft']==changes['d_lm_span']+changes['d_post_lm'],'Accounting drift')
    data['placement'] = [dict(case=p.name,original=baseline['case'],aligned=int(mapping['aligned']),
        dma=int(mode=='dma'), old=round(old['ttft']), new=m['ttft'], pre_lm_retired=count, tiles=tiles,
        old_fragments=fragments(mapping['old']),new_fragments=fragments(mapping['new']),**changes)]
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    parser.add_argument('lm',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--base',type=Path,default=BASE)
    parser.add_argument('--jobs',type=int,default=2)
    args = parser.parse_args()
    work = args.work.resolve()
    base = args.base.resolve()
    metrics = {r['case']:r for r in rows(args.lm/'final/summary.csv')}
    items, graphs = [], {}
    for shape in SHAPES:
        source = base/'inputs'/shape
        old = Storage(read(source/'manifest.json')['checks']).by_name['lm_head']
        if old['address']%PAGE==0:
            graphs[shape] = dict(unchanged=True,reason='Weight already page aligned')
            continue
        for suffix in (['page','shift'] if shape=='s1024' else ['page']):
            name = shape+'-'+suffix
            graphs[name] = verify_graph(work/'graphs'/name,source)
            for policy in ('base','dma'):
                p = work/'runs'/(name+'-'+policy)
                require(accepted(p), 'Missing case '+p.name)
                items.append((p,base/'runs'/(shape+'-'+MODE),metrics[shape+'-'+policy],graphs[name]))
    require(len(items)==len(list((work/'runs').iterdir())), 'Incomplete matrix')
    tables = defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for item, data in zip(items,pool.map(observe,items),strict=True):
            print(item[0].name, data['summary'][0]['ttft'],flush=True)
            for k,part in data.items():
                tables[k].extend(part)
    args.out.mkdir(parents=True)
    write(args.out/'verified_inputs.json',graphs)
    for name, part in tables.items():
        table(args.out/(name+'.csv'),part)


if __name__=='__main__':
    main()
