"""Audit the Gate contrast and LM controls using full-graph records, in cycles."""
import argparse
from collections import defaultdict, Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path

from audit import analyze, rows, table
from campaign import accepted, read, write, plan_files, digest, SHAPES
from graph import require, read_tasks, Dependencies
from group_timing import read_case, gates, aggregate_groups
from lm_columns import lm_plan, apply
from matched_l1 import MODE
from pipeline_trace import ff_flow, logits, lm_metrics
from window_budget import compare_budget


def retired_prefix(path, launch):
    """Include exactly the events retired before the earliest LM dispatch.

    Other Down jobs, residuals and norm writes may still contend with LM.
    """
    h = sha256()
    count = 0
    for r in rows(path/'trace.csv.tasks.csv'):
        if int(r['retire_cycle']) < launch:
            h.update((','.join(r.values())+'\n').encode())
            count += 1
    return count, h.hexdigest()


def audit_graph(path, tasks, st, manifest):
    g = Dependencies(tasks, st, manifest['config']['workers'])
    g.check_coverage(manifest['config'], manifest.get('validation_views', {}))
    g.add_lanes()
    deps = g.check_schedule(path)
    objects = g.check_residency(path)
    g.check_tiles(path, deps)
    g.check_exchanges(path)
    g.down_plans(path, deps)
    require(len(objects) == manifest['dataflow']['resident_outputs'], 'Reader count')


def observed_fifth(path, lives, trace, groups, lm):
    timelines = {}
    for r in groups:
        if r['label']=='l0.down':
            timelines[r['worker']] = r
    checks = {}
    for r in rows(path/'trace.csv.window_checks.csv'):
        if r['early']=='1':
            w = int(r['worker'])
            require(w not in checks, 'Second early attempt')
            checks[w] = r
    writers = Counter()
    for r in rows(path/'trace.csv.hbm_writes.csv'):
        writers[int(r['task'])] += int(r['bytes'])
    grants = {int(r['task']):int(r['grant_cycle']) for r in rows(path/'trace.csv.admission.csv')
              if r['path']=='peer_a_early' and r['result']=='granted'}
    points = []
    for r in lives:
        if r['pair'] != 5:
            continue
        w = r['worker']
        g, u = r['gate'], r['up']
        c = checks[w]
        consumer, producer = int(c['consumer']), int(c['producer'])
        require(consumer == timelines[w]['task'] and trace[producer]['dispatch_cycle']==r['dispatch']
                and r['ready']==max(trace[i]['retire_cycle'] for i in (g,u))
                and writers[g] in (0, 65536) and not writers[u] and writers[g]==65536*r['spills'],
                'Incorrect fifth Gate observation')
        points.append(dict(case=path.name, worker=w, leader=timelines[w]['leader'], gate=g, up=u,
                      gate_write=writers[g], up_write=writers[u], producer=producer, down=consumer,
                      ready=r['ready'], check=int(c['cycle']), free=int(c['free_pages']),
                      entries=int(c['free_entries']), required=int(c['required_pages']),
                      required_entries=int(c['required_entries']), protected=int(c['protected_free_pages']),
                      occupied=int(c['occupied_frames']), early_grant=grants.get(producer,0),
                      dispatch=r['dispatch'], swi_wait=r['wait'], last_swi=r['last_ack'],
                      down_ready=timelines[w]['local_ready'], down_group=timelines[w]['group_ready'],
                      down_dispatch=timelines[w]['dispatch'], down_retire=timelines[w]['retire'],
                      lm_end=max(x['retire'] for x in lm if x['worker']==w)))
    require(len(points) == len(checks) == 16, 'Incomplete single-reader cohort')
    return points


def audit_case(item):
    path, base, design, kind, *reference = item
    meta = read(path/'complete.json')
    shape, policy = meta['case'].split(':')
    ref = base/'runs'/(shape+'-'+MODE)
    require(meta['libraries'] == read(ref/'complete.json')['libraries'], 'Mixed hardware')
    require(accepted(path) and (path/'golden.bin').samefile(ref/'golden.bin'), 'Unmatched oracle')
    spec = design['cases'].get(meta['case'])
    if reference:
        spec, = reference
        require(Path(spec['path']) == path, 'Incorrect paired control')
    elif path.parent.parent == Path(design['overlap']):
        spec = None
    else:
        require(spec is not None and meta['scripts'] == design['scripts']
                and meta['design_hash'] == digest(path.parent.parent/'design.json'),
                'Wrong design or script')
    out = analyze(path, l1=True, graph_root=base, control=ref)
    m = out['summary'][0]
    require(m['ttft'] == meta['cycles'], 'Inconsistent TTFT')
    manifest = read(path / 'manifest.json')
    expected = read(ref/'manifest.json')['config']
    if 'dma' in policy.split('+'):
        expected['persistent_weights'] = 2
    require(expected == manifest['config'], 'Configuration drift')
    tasks, st, trace = read_case(path)
    _,original = read_tasks(ref/'program.bin')
    if spec and (kind == 'lm' or spec.get('aligned')):
        require(spec['plan'] == lm_plan(original, st, read(ref/'manifest.json')), 'LM plan drift')
        apply(original, spec['plan'])
    require(tasks == original and digest(path/'schedule.bin') == digest(ref/'schedule.bin'),
            'Unexpected descriptor or dependency change')
    audit_graph(path, tasks, st, manifest)
    groups = gates(path, tasks, st, trace)
    out['groups'] = groups
    out['readiness'] = list(aggregate_groups(groups))
    out['flows'], out['hbm_nodes'] = ff_flow(path, tasks, st)
    lm = logits(path, tasks, st, trace)
    out['lm_workers'] = lm
    perf = read(path/'performance.json')
    m.update(lm_metrics(lm, perf))
    m['pre_lm_retired'],m['pre_lm_hash'] = retired_prefix(path,m['lm_start'])
    m['down_after_lm'] = sum(trace[i]['retire_cycle']>m['lm_start'] for i,t in enumerate(tasks)
                              if t[3]==1 and st.name(t[6]).endswith('.down'))
    m.update(layers=manifest['config']['layers'], matched_dma=int(expected['persistent_weights']==2),
             ffn_pairs=len(groups)//2, partner_gap=sum(r['partner_gap'] for r in groups),
             after_group=sum(r['after_group'] for r in groups),
             max_partner_gap=max((r['partner_gap'] for r in groups),default=0),
             checks_failed=sum(r['denials'] for r in groups),
             down_end=max(r['end'] for r in out['operators'] if r['label']=='l0.down'))
    if kind == 'cohort' or (kind == 'planner' and m['down_c_claims']):
        out['fifth'] = observed_fifth(path, out['lifetimes'], trace, groups, lm)
        out['budget'] = compare_budget(path,tasks,st,manifest,out['fifth'])
        require(m['ffn_pairs'] == 264 and m['down_c_claims'] == 16 and m['verified_down_tiles']==2048,
                'Lost FFN coverage')
        if spec and kind == 'cohort':
            change = set(read(path/'offline_plan.json').get('toggled',[]))
            old = set(read(ref/'manifest.json')['dataflow']['ffn_hbm'])
            new = set(manifest['dataflow']['ffn_hbm'])
            require(change == old ^ new, 'Unexpected Gate decisions')
    return out


def contrast(before, after, group, predicted, fifth):
    metrics = ('ttft','pre_lm','lm_span','post_lm','critical_output','critical_mac','critical_other',
               'down_end','partner_gap','after_group','hbm_bytes','noc_link_byte_hops',
               'resident_consumer_bytes','allocator_capacity_denials','early_grants')
    delta = {f'd_{key}':after[key]-before[key] for key in metrics}
    leader, peer = group['leader'], group['peer']
    before_rows = [fifth[before['case'],w] for w in (leader, peer)]
    after_rows = [fifth[after['case'],w] for w in (leader, peer)]
    for a, b in ((before_rows,65536), (after_rows,0)):
        require([r['gate'] for r in a] == [group['leader_gate'],group['peer_gate']]
                and a[0]['gate_write'] == b and a[1]['gate_write']==65536*predicted['peer_spills'],
                'Intended contrast did not occur')
    require(delta['d_ttft']==sum(delta[k] for k in ('d_pre_lm','d_lm_span','d_post_lm'))
            and delta['d_lm_span']==sum(delta[k] for k in
                ('d_critical_output','d_critical_mac','d_critical_other')), 'Contrast accounting')
    def difference(k):
        return max(r[k] for r in after_rows)-max(r[k] for r in before_rows)
    down = difference('down_retire')
    pages = (before_rows[0]['free'], after_rows[0]['free'])
    return dict(leader=leader, peer=peer, dma=int(predicted['dma']), peer_spills=int(predicted['peer_spills']),
                before=before['case'], after=after['case'], ttft_before=before['ttft'], ttft_after=after['ttft'],
                pages_before=pages[0], pages_after=pages[1],
                pages_hit=int(pages==(predicted['leader_free_pages_before'],predicted['leader_free_pages_after'])),
                early_hit=int(bool(after_rows[0]['early_grant'])==predicted['leader_early_after']),
                d_swi_wait=after_rows[0]['swi_wait']-before_rows[0]['swi_wait'],
                d_group_ready=difference('down_ready'), d_group_dispatch=difference('down_dispatch'),
                d_group_retire=down, **delta,
                pred_ttft=predicted['ttft_sign'], ttft_hit=int(delta['d_ttft']*predicted['ttft_sign']>0),
                pre_hit=int(delta['d_pre_lm']*predicted['lm_start_sign']>0),
                down_hit=int(down*predicted['down_retire_sign']>0),
                lm_sign=int(delta['d_lm_span']*delta['d_ttft']>0),
                lm_larger=int(abs(delta['d_lm_span'])>abs(delta['d_pre_lm'])))


def cohort_results(data, design):
    summaries = {r['case']:r for r in data['summary']}
    fifth = {(r['case'], r['worker']):r for r in data['fifth']}
    flips = []
    for group in design['groups']:
        leader = group['leader']
        pilot = leader == design['pilot']
        for dma in (0,1):
            contrasts = []
            for peer_spills in (0,1):
                pred, = (p for p in design['predictions'] if p['dma']==dma and p['peer_spills']==peer_spills)
                def case(keep):
                    if not keep and not peer_spills:
                        name = 'base'
                    elif pilot:
                        name = '+'.join(k for k,v in (('leader',keep),('peer',peer_spills)) if v)
                    else:
                        name = f'g{leader:02d}' + 'L'*keep + 'P'*peer_spills
                    if dma:
                        name = 'dma' if name=='base' else name+'+dma'
                    return summaries['s1024-'+name]
                r = contrast(case(0), case(1), group, pred, fifth)
                r.update(pilot=int(pilot))
                contrasts.append(r)
                data['contrasts'].append(r)
            a,b = contrasts
            flips.append(dict(leader=leader, peer=group['peer'], dma=dma, pilot=int(pilot),
                on_keep=a['d_ttft'], on_spill=b['d_ttft'], interaction=b['d_ttft']-a['d_ttft'],
                flip=int(a['d_ttft']*b['d_ttft']<0), both_hit=a['ttft_hit']*b['ttft_hit'],
                flip_pre=int(a['d_pre_lm']*b['d_pre_lm']<0),
                flip_local=int(a['d_group_retire']*b['d_group_retire']<0)))
    data['flips'] = flips
    # Mapped LM weights are expected to act only at the very end for S1024.
    for a in summaries.values():
        if a['matched_dma']:
            continue
        b = summaries['s1024-dma' if a['policy']=='base' else a['case']+'+dma']
        require(all(a[k]==b[k] for k in ('pre_lm','down_end','hbm_bytes','partner_gap','after_group')),
                'Pre-LM or traffic divergence')
        require([r for r in data['groups'] if r['case']==b['case']] ==
                [dict(r,case=b['case']) for r in data['groups'] if r['case']==a['case']],
                'Shared-group timing changed before LM')


def lm_results(data, design):
    summaries = {r['case']:r for r in data['summary']}
    for shape, plan in design['plans'].items():
        for dma in (False,True):
            ref = shape + ('-dma' if dma else '-base')
            case = shape + '-aligned' + ('+dma' if dma else '')
            a,b = summaries[ref], summaries[case] if plan['prefix'] else summaries[ref]
            require(a['pre_lm']==b['pre_lm'] and a['pre_lm_hash']==b['pre_lm_hash'],
                    'Task retirement before LM changed')
            left = {r['label']:r for r in data['operators'] if r['case']==ref}
            right = {r['label']:r for r in data['operators'] if r['case']==b['case']}
            require(left.keys()==right.keys(), 'Inconsistent operators')
            for label, old in left.items():
                new = right[label]
                changes = {k:new[k]-old[k] for k in ('hbm_read_bytes','hbm_write_bytes','end')}
                if max(old['end'],new['end']) < a['lm_start']:
                    require(not any(changes.values()), 'Earlier operator divergence')
                if any(changes.values()):
                    data['concurrent_changes'].append(dict(shape=shape,dma=int(dma),label=label,
                                                     before=ref,after=b['case'],**changes))
            for name, expected in ((ref,'first_pages_before'),(b['case'],'first_pages')):
                actual = sum((r['output']%4096+r['bytes']+4095)//4096 for r in data['lm_workers']
                             if r['case']==name and r['wave']==1 and r['write_request'] is not None)
                require(actual == plan[expected], f'Unexpected LM fragments {name}')
            data['alignment'].append(dict(shape=shape, dma=int(dma), active=int(plan['prefix']>0),
                 before=a['case'], after=b['case'], fragments_before=plan['first_pages_before'],
                 fragments_after=plan['first_pages'], ttft_before=a['ttft'], ttft_after=b['ttft'],
                 down_after_lm=a['down_after_lm'],pre_lm_retired=a['pre_lm_retired'],
                 **{'d_'+k:b[k]-a[k] for k in ('ttft','pre_lm','lm_span','post_lm','critical_output',
                     'down_end','hbm_bytes',
                     'critical_mac','critical_other','lm1_max_write','noc_link_byte_hops')}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args()
    root = args.work.resolve()
    design = read(root/'design.json')
    kind = 'cohort' if 'predictions' in design else 'lm'
    base, overlap = Path(design['base']), Path(design['overlap'])
    require(sorted(p.name for p in (root/'runs').iterdir()) ==
            sorted(c.replace(':','-') for c in design['order']), 'Incomplete design')
    paths = sorted((root/'runs').iterdir())
    if kind == 'cohort':
        paths += [overlap/'runs'/('s1024-'+name+suffix) for name in ('leader','peer','leader+peer')
                  for suffix in ('','+dma')]
    else:
        paths += [overlap/'runs'/(s+'-'+name) for s in SHAPES for name in ('base','dma')]
    require(all(accepted(p) for p in paths), 'Incomplete run')
    data = defaultdict(list)
    with ProcessPoolExecutor(args.jobs) as pool:
        for p, result in zip(paths, pool.map(audit_case, [(p,base,design,kind) for p in paths]), strict=True):
            print(p.name,result['summary'][0]['ttft'],flush=True)
            for k, part in result.items():
                data[k].extend(part)
    if kind == 'cohort':
        cohort_results(data, design)
    else:
        lm_results(data, design)
    args.out.mkdir(parents=True)
    for key,part in data.items():
        table(args.out/(key+'.csv'), part)
    write(args.out/'audit.json',dict(design=digest(root/'design.json'), cases=[str(p) for p in paths],
          units='cycles', scripts={p.name:digest(p) for p in Path(__file__).parent.glob('*.py')}))


if __name__ == '__main__':
    main()
