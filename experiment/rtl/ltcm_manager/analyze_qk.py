"""Break down QK readiness, workspace admission and the first matrix ACK.

Use the final completing fragment for the HBM breakdown. Do not add independent
quantiles or sum task service times to infer a critical path.
"""
import argparse
from collections import defaultdict
import csv
from pathlib import Path
from statistics import mean


def rows(path):
    with path.open(newline='') as stream:
        yield from csv.DictReader(stream)


def read_tasks(run):
    tasks = {r['task']: r for r in rows(run/'trace.csv.tasks.csv')
             if r['mode'] == '0' and r['kind'] == '1' and r['operation'] == '1'}
    admitted = {}
    for r in rows(run/'trace.csv.admission.csv'):
        task = r['task']
        if (task in tasks and r['event'] == 'reserve' and r['result'] == 'granted'
                and r['path'] in ('outputs', 'workspace')
                and r['grant_cycle'] == tasks[task]['grant_cycle']):
            if task in admitted:
                raise ValueError(f'Duplicate admission for {run}/{task}')
            admitted[task] = int(r['cycle'])
    if not tasks or tasks.keys() != admitted.keys():
        raise ValueError(f'QK admission coverage mismatch in {run}: {len(admitted)}/{len(tasks)}')

    for task, r in tasks.items():
        ready, grant, dispatch, read, ack = (int(r[k]) for k in (
            'ready_cycle', 'grant_cycle', 'dispatch_cycle', 'first_matrix_read_cycle',
            'first_matrix_ack_cycle'))
        start = admitted[task]
        captured = int(r.get('q_capture_cycle',0))
        if captured and not dispatch <= int(r['worker_start_cycle']) <= captured <= int(r['worker_end_cycle']):
            raise ValueError(f'Invalid QK capture for {run}/{task}')
        if not read and not ack and captured and r.get('q_hit') == '1' and r['qk_route'] == 'none':
            if not ready <= start <= grant <= dispatch:
                raise ValueError(f'Invalid persistent QK admission for {run}/{task}')
            # A retained Q and ready K can skip the whole matrix request. Do
            # not synthesize a zero-latency ACK or change the p95 denominator.
            yield dict(case=run.name, task=task, worker=r['worker'], operand='Q',
                       route='retained', ready_to_accept=start-ready, accept_to_grant=grant-start,
                       busy_denials=int(r['allocator_busy_denials']),
                       ready_to_capture=captured-ready, q_hit=1)
            continue
        if not ready <= start <= grant <= dispatch <= read <= ack <= int(r['worker_end_cycle']):
            raise ValueError(f'Invalid QK milestone order for {run}/{task}: {r}')
        item = dict(case=run.name, task=task, worker=r['worker'], operand=r['qk_operand'],
                    route=r['qk_route'], size=int(r['qk_bytes']), spans=int(r['qk_spans']),
                    fresh=int(r['qk_fresh']), ready_to_accept=start-ready,
                    accept_to_grant=grant-start, grant_to_read=read-grant,
                    first_read_ack=ack-read, ready_to_ack=ack-ready,
                    busy_denials=int(r['allocator_busy_denials']))
        if captured:
            item.update(ready_to_capture=captured-ready,q_hit=int(r['q_hit']))
        if r['qk_route'] == 'hbm':
            selected, submitted, landed = (int(r['qk_'+k]) for k in ('selected','submitted','landed'))
            if not read <= selected <= submitted <= landed <= ack or not item['spans']:
                raise ValueError(f'Invalid last-fragment order for {run}/{task}: {r}')
            item.update(read_to_select=selected-read, select_to_submit=submitted-selected,
                        submit_to_land=landed-submitted, local_readback=ack-landed)
        yield item


def summarize(group, data):
    result = dict(group=group, tasks=len(data))
    if any('ready_to_capture' in r for r in data):
        result['matrix_samples'] = sum('first_read_ack' in r for r in data)
        result['q_hits'] = sum(r.get('q_hit',0) for r in data)
    for field in ('ready_to_accept', 'accept_to_grant', 'grant_to_read', 'first_read_ack',
                  'ready_to_ack', 'busy_denials', 'spans', 'read_to_select',
                  'select_to_submit', 'submit_to_land', 'local_readback', 'ready_to_capture'):
        values = sorted(r[field] for r in data if field in r)
        if not values:
            continue
        result[field+'_sum'] = sum(values)
        result[field+'_mean'] = round(mean(values), 3)
        for q in (50, 95, 99):
            result[f'{field}_p{q}'] = values[(q*len(values)-1)//100]
    return result


def write(path, records):
    fields = dict.fromkeys(key for r in records for key in r)
    with path.open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(fields))
        writer.writeheader()
        writer.writerows(records)


def paired(records):
    """Separate changes within a route from changes in the mix of requests."""
    by_case = defaultdict(dict)
    for row in records:
        by_case[row['case']][row['task']] = row
    for case, new in sorted(by_case.items()):
        if not case.endswith('-direct'):
            continue
        shape = case[:-7]
        base = by_case.get(shape+'-stream')
        if not base:
            continue
        if new.keys() != base.keys():
            raise ValueError(f'Task set differs for {shape}')
        cohorts = defaultdict(list)
        for task, b in new.items():
            a = base[task]
            if a['worker'] != b['worker']:
                raise ValueError(f'Worker differs for {shape}/{task}')
            name = 'changed'
            if 'first_read_ack' not in a or 'first_read_ack' not in b:
                continue
            if all(a[k] == b[k] for k in ('operand', 'route', 'size', 'spans')):
                name = b['route']
            cohorts[name].append((a, b))
            if name == 'hbm':
                cohorts[b['operand']+'/hbm'].append((a, b))
        for name, cohort in sorted(cohorts.items()):
            row = dict(shape=shape, cohort=name, tasks=len(cohort))
            for field in ('first_read_ack', 'ready_to_ack', 'read_to_select',
                          'select_to_submit', 'submit_to_land', 'local_readback'):
                if not all(field in a and field in b for a, b in cohort):
                    continue
                for i, arm in enumerate(('stream', 'direct')):
                    row[arm+'_'+field] = sum(pair[i][field] for pair in cohort)
                row['saved_'+field] = row['stream_'+field] - row['direct_'+field]
            row['faster'] = sum(a['first_read_ack'] > b['first_read_ack'] for a,b in cohort)
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('runs', type=Path, nargs='+')
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    detail, summary = [], []
    for run in args.runs:
        data = list(read_tasks(run))
        detail.extend(data)
        groups = defaultdict(list)
        for r in data:
            groups['all'].append(r)
            groups[r['route']].append(r)
            groups[r['operand']+'/'+r['route']].append(r)
            if r['route'] == 'hbm':
                groups['hbm/fresh' if r['fresh'] else 'hbm/reused'].append(r)
        # Keep ties at p95 and measure components on the same tail requests.
        times = sorted(r["first_read_ack"] for r in data if "first_read_ack" in r)
        cutoff = times[(95*len(times)-1)//100] if times else 0
        for r in data:
            if "first_read_ack" in r and r["first_read_ack"] >= cutoff:
                groups["tail/all"].append(r)
                groups["tail/"+r["operand"]+"/"+r["route"]].append(r)
        for group, subset in sorted(groups.items()):
            summary.append(dict(case=run.name, **summarize(group, subset)))
    write(args.out/'qk_first.csv', detail)
    write(args.out/'qk_summary.csv', summary)
    matches = list(paired(detail))
    if matches:
        write(args.out/'qk_pairs.csv', matches)


if __name__ == '__main__':
    main()
