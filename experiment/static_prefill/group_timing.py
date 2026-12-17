"""Reconstruct FFN input predicates from serialized dependencies and actual ACKs.

This is retrospective analysis. No timing from this module drives SST.
"""
from collections import defaultdict
import re

from audit import rows, role
from campaign import read
from cohort_l1 import shared_epochs
from graph import Storage, read_tasks, require, schedule, take, words


def peer_plans(path):
    data = words(path / 'ltcm_peer_activations.bin')
    version = next(data)
    require(version in (1, 2), 'Invalid peer version')
    for _ in range(next(data)):
        readers = take(data) if version == 2 else [next(data), next(data)]
        members = take(data)
        require(len(readers) in (1, 2) and len(set(members)) == len(members) == 64, 'Peer plan')
        yield tuple(readers), set(members)
    require(next(data, None) is None, 'Trailing peer data')


def tile_plans(path):
    data = words(path / 'ltcm_gemm_input_tiles.bin')
    version = next(data)
    require(version in (1, 2), 'Invalid tile plan')
    result = {}
    for _ in range(next(data)):
        reader, barriers, ntiles = next(data), next(data), next(data)
        gates = [next(data) for _ in range(barriers)]
        writers = [take(data) for _ in range(ntiles)]
        require(reader not in result and writers, 'Invalid reader')
        result[reader] = (gates, writers[0])
    norms = set(take(data)) if version == 2 else set()
    require(next(data, None) is None, 'Trailing tile metadata')
    return result, norms


def peer_ready(readers, members, deps, retire, first_ack):
    """Mirror loadPeerDownPrerequisites and peerDownCanStart, including both copies."""
    external = {i for j in members.union(readers) for i in deps[j]} - members
    barrier = max((retire[i] for i in external), default=0)
    landing = max(first_ack[i] for i in readers)
    return max(barrier, landing), barrier, landing, len(external)


def eligibility(dag, tiles=None, peer=None):
    """canDispatch accepts the first true input predicate. Lanes and grants follow."""
    return min((value, name) for name,value in (
        ('dag', dag), ('tiles', tiles), ('peer', peer)) if value is not None)


def reconstruct(path, tasks, trace):
    deps = schedule(path)
    retire = {i:t['retire_cycle'] for i,t in trace.items()}
    plans, norms = tile_plans(path)
    first_norm = {}
    with (path / 'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[PREFILL_NORM_TILES]') and b' first=0 ' in line:
                i, ack = map(int, re.search(rb'task=(\d+) .*?ack=(\d+)', line).groups())
                require(i in norms and i not in first_norm and ack <= retire[i], 'Bad RMSNorm ACK')
                first_norm[i] = ack
    first_ack = {int(r['task']):int(r['write_ack_cycle'])
                 for r in rows(path / 'trace.csv.ltcm.csv.peer_tiles.csv') if r['kt'] == '0'}
    active = {tuple(int(r[k]) for k in ('reader0', 'reader1') if r[k])
              for r in rows(path / 'trace.csv.ltcm.csv.peer.csv') if r['state'] == 'ltcm'}
    streams = {}
    for readers, members in peer_plans(path):
        if readers in active:
            times = peer_ready(readers, members, deps, retire, first_ack)
            for i in readers:
                streams[i] = times
    require(set(first_ack) == set(streams), 'Missing A destination')
    out = {}
    for i,t in enumerate(tasks):
        if t[3] != 1 or t[16] or t[31]:
            continue
        dag = max((retire[j] for j in deps[i]), default=0)
        require(dag == trace[i]['ready_cycle'], f'Unexplained DAG readiness {i}')
        tiled = barrier = ack = None
        if i in plans:
            barriers, first = plans[i]
            barrier = max((retire[j] for j in barriers), default=0)
            ack = max((first_norm.get(j, retire[j]) for j in first), default=0)
            tiled = max(barrier, ack)
        peer, prerequisites, written, count = streams.get(i, (None, None, None, None))
        cycle, source = eligibility(dag, tiled, peer)
        require(cycle <= trace[i]['dispatch_cycle'], f'Premature dispatch {i}')
        out[i] = dict(dag_ready=dag, tile_barriers=barrier, tile0_ready=ack,
                      peer_external=prerequisites, peer_tile0_ack=written, peer_pred_count=count,
                      local_ready=cycle, route=source)
    return out


def gates(path, tasks, storage, trace):
    info = reconstruct(path, tasks, trace)
    shared = shared_epochs(path)
    index = {(t[5],t[1]):i for i,t in enumerate(tasks)
             if t[3] == 1 and t[38] and not t[31] and not t[16] and t[7] == 64}
    result = []
    for (epoch, leader), group in shared.items():
        peer, = set(group) - {leader}
        ids = [index[epoch, w] for w in (leader, peer)]
        label = role(tasks[ids[0]], storage)
        if label not in ('l0.gate', 'l0.up', 'l0.down'):
            continue
        together = max(info[j]['local_ready'] for j in ids)
        for i, j in (ids, ids[::-1]):
            entry = trace[i]
            w = tasks[i][1]
            skew = together - info[i]['local_ready']
            after = entry['dispatch_cycle'] - together
            require(after >= 0 and role(tasks[j], storage) == label, 'Invalid group launch')
            result.append(dict(case=path.name, task=i, worker=w, leader=leader, partner=tasks[j][1],
                          peer_task=j, label=label, epoch=epoch, **info[i], group_ready=together,
                          partner_gap=skew, dispatch=entry['dispatch_cycle'], after_group=after,
                          retire=entry['retire_cycle'], denials=entry['cohort_denials'],
                          lane_denials=entry['lane_denials'], allocator_denials=entry['allocator_busy_denials'],
                          hbm_bytes=group[w]['hbm_bytes'], local_read=group[w]['gm_read'],
                          local_write=group[w]['gm_write']))
    return result


def read_case(path):
    config = read(path / 'manifest.json')
    require((config['config']['layers'], config['config']['decode']) == (1, 0), 'Not pure Prefill L1')
    storage = Storage(config['checks'])
    _, tasks = read_tasks(path / 'program.bin')
    trace = {int(r['task']):{k:int(v) for k,v in r.items() if k.endswith(('_cycle','_denials'))}
             for r in rows(path / 'trace.csv.tasks.csv')}
    require(len(tasks) == len(trace), 'Incomplete timeline')
    return tasks, storage, trace


def aggregate_groups(values):
    buckets = defaultdict(list)
    for row in values:
        buckets[row['case'], row['label']].append(row)
    for (case, label), items in sorted(buckets.items()):
        yield dict(case=case, label=label, pairs=len(items)//2,
                   early_tasks=sum(r['dispatch'] < r['dag_ready'] for r in items),
                   partner_gap_sum=sum(r['partner_gap'] for r in items),
                   partner_gap_max=max(r['partner_gap'] for r in items),
                   after_group_sum=sum(r['after_group'] for r in items),
                   after_group_max=max(r['after_group'] for r in items),
                   checks_failed=sum(r['denials'] for r in items),
                   nonmatching_denials=sum(r['denials'] != r['partner_gap'] for r in items))
