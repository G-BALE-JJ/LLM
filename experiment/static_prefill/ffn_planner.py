"""Profile-guided, bounded selection of late Gate/Up residency candidates.

Only an offline list of existing logical candidates is changed. The minimax
proxy describes the last producer drain at a shared-weight rendezvous. It
does not predict later ACKs, fragmentation or arbitration under a new plan.
"""
from collections import Counter, defaultdict
from itertools import combinations, product
from statistics import median
from time import perf_counter_ns

from audit import rows
from campaign import read
from graph import Storage, read_tasks, require, schedule
from group_timing import peer_plans, read_case
from cohort_l1 import shared_epochs
from pipeline_trace import values


def owner_stripes(path):
    """Map (worker, logical pair, role) to the four real SwiGLU consumers."""
    m = read(path / 'manifest.json')
    cfg = m['config']
    require((cfg['layers'],cfg['decode'])==(1,0), 'Need L1 pure Prefill')
    _, tasks = read_tasks(path / 'program.bin')
    st = Storage(m['checks'])
    deps = schedule(path)
    result = {}
    for readers, pieces in peer_plans(path):
        if len(readers)!=1:
            continue
        down, = readers
        t = tasks[down]
        worker = t[1]
        if t[7:10] != [64,2048,8192] or not st.name(t[6]).endswith('.down'):
            continue
        outputs = defaultdict(set)
        for j in pieces:
            u = tasks[j]
            require(u[1]==worker and u[7:9]==[16,512] and u[16]==6, 'Nonlocal single reader')
            offset = (u[6]-t[4]) % u[14]
            require(offset % 1024 == 0, 'Invalid SwiGLU column')
            for i in deps[j]:
                p = tasks[i]
                if p[3]!=1:
                    continue
                tensor = st.name(p[6]).split('.')[-1]
                if tensor in ('gate','up'):
                    require(p[1]==worker and p[7:10]==[64,512,2048] and p[38] and not p[31],
                            'Unexpected producer shape')
                    outputs[offset//1024+1, tensor, i].add(j)
        require(len(outputs)==32 and worker not in result, 'Need one complete FFN band per worker')
        stripe = []
        for (pair,tensor,i), users in sorted(outputs.items()):
            p = tasks[i]
            require(len(users)==4, 'FFN reader mismatch')
            stripe.append(dict(task=i, pair=pair, role=tensor, readers=sorted(users),
                worker=worker, down=down, weight=p[5], address=p[6], rows=p[7], cols=p[8],
                row_stride=p[14], col_stride=p[15], bytes=p[7]*p[8]*p[26]))
        require([(r['pair'],r['role']) for r in stripe]==list(product(range(1,17),('gate','up')))
                and all(r['bytes']==65536 for r in stripe), 'Unbalanced FFN chain')
        result[worker] = stripe
    return result


def profile(path):
    """Read only the all-late-spill control. Training never reads the test workload."""
    stripes = owner_stripes(path)
    shared = shared_epochs(path)
    _, _, trace = read_case(path)
    writes = Counter()
    for r in rows(path/'trace.csv.hbm_writes.csv'):
        writes[int(r['task'])] += int(r['bytes'])
    ids = {r['task'] for stripe in stripes.values() for r in stripe}
    flow, end = {}, {}
    with (path/'sst.log').open('rb') as log:
        for line in log:
            if line.startswith(b'[GEMM_WINDOW_FLOW]'):
                f = values(line)
                if f['epoch'] in ids:
                    flow[f['epoch']] = f
            elif line.startswith(b'[HYBRID_GEMM_DIAGNOSTIC]'):
                f = values(line)
                if f['task'] in ids:
                    end[f['task']] = f['end']
    groups = []
    for (epoch, leader), pair in sorted(shared.items()):
        if leader not in stripes or epoch != stripes[leader][0]['weight']:
            continue
        peer, = set(pair)-{leader}
        costs = []
        for worker in (leader,peer):
            stripe = stripes[worker]
            local = [flow[r['task']]['wait_output'] for r in stripe[:16] if not writes[r['task']]]
            require(local, 'Missing per-worker calibration')
            calib = median(local)
            member = []
            for obj in stripe[16:]:
                i = obj['task']
                require(writes[i]==obj['bytes'] and set(shared[obj['weight'],leader])==set(pair),
                        'Training profile must spill the entire suffix in the same cohort')
                require(end[i]+1==trace[i]['worker_start_cycle']+flow[i]['active_cycles']
                        and end[i] < trace[i]['worker_end_cycle'], 'Invalid release boundary')
                held = max(trace[j]['retire_cycle'] for j in obj['readers'])-trace[i]['retire_cycle']
                require(held > 0, 'Negative logical hold')
                member.append(dict(obj, end=end[i], wait=flow[i]['wait_output'], calibration=calib,
                              saving=flow[i]['wait_output']-calib, hold=held))
            costs.append(member)
        groups.append(dict(leader=leader,peer=peer,costs=costs))
    require(sorted(w for g in groups for w in (g['leader'],g['peer']))==sorted(stripes)
            and groups, 'Incomplete paired training set')
    return groups


def benefit(a, b, x, y, joint):
    if not joint:
        return x*a['saving'] + y*b['saving']
    return max(a['end'],b['end']) - max(a['end']-x*a['saving'], b['end']-y*b['saving'])


def solve(costs, limit, joint):
    """At fixed cardinality, B5's objective separates into two independent maximizations.

    The two policies use identical transition loops and count budgets. Tie
    breaks are lexicographic on each worker's selected indices.
    """
    require(len(costs)==2 and len(costs[0])==len(costs[1]) and 0<=limit<=len(costs[0]), 'Bad budget')
    states = {(0,0):(0,(),())}
    expanded = 0
    for index,(a,b) in enumerate(zip(*costs, strict=True)):
        following = {}
        for (left,right),(value,l,r) in states.items():
            for x,y in product((0,1),repeat=2):
                key = left+x, right+y
                if max(key)>limit or min(key)+len(costs[0])-index-1 < limit:
                    continue
                expanded += 1
                score = value + benefit(a,b,x,y,joint)
                candidate = score, l+((index,) if x else ()), r+((index,) if y else ())
                current = following.get(key)
                if current is None or score>current[0] or (score==current[0] and candidate[1:]<current[1:]):
                    following[key] = candidate
        states = following
    value,l,r = states[limit,limit]
    return dict(score=value, selected=[list(l),list(r)], transitions=expanded)


def evaluate(costs, selected, joint=True):
    left, right = map(set,selected)
    return sum(benefit(a,b,i in left,i in right,joint)
               for i,(a,b) in enumerate(zip(*costs,strict=True)))


def exhaustive(costs, limit):
    """Small-graph reference: evaluate the two finish times explicitly per episode."""
    options = list(combinations(range(len(costs[0])),limit))
    totals = [sum(max(a['end'],b['end'])-max(a['end']-a['saving']*(i in x),
                  b['end']-b['saving']*(i in y)) for i,(a,b) in enumerate(zip(*costs,strict=True)))
              for x,y in product(options, repeat=2)]
    return max(totals), len(totals)


def select(groups, limit=2):
    plans = []
    for group in groups:
        costs = group['costs']
        start = perf_counter_ns()
        greedy = [sorted(sorted(range(len(side)),key=lambda i:side[i]['hold'])[:limit]) for side in costs]
        t1 = perf_counter_ns()
        solo = solve(costs,limit,False)
        t2 = perf_counter_ns()
        joint = solve(costs,limit,True)
        t3 = perf_counter_ns()
        best, count = exhaustive(costs,limit)
        t4 = perf_counter_ns()
        local = [sorted(sorted(range(len(side)),key=lambda i:-side[i]['saving'])[:limit]) for side in costs]
        require(solo['selected']==local and joint['score']==best and
                solo['transitions']==joint['transitions'], 'Solver/objective mismatch')
        plan = dict(leader=group['leader'], peer=group['peer'], b4=greedy, b5=local, b6=joint['selected'],
                    paired_max=best, exhaustive_pairs=count, dp_transitions=joint['transitions'],
                    host_ns=dict(b4=t1-start, b5=t2-t1, b6=t3-t2, exhaustive=t4-t3))
        plan['predicted_drain_reduction'] = {k:evaluate(costs,plan[k]) for k in ('b4','b5','b6')}
        plans.append(plan)
    return plans


def bind(path, plans, policy):
    """Apply the chosen logical suffix indices only to compatible shared owner stripes."""
    stripes = owner_stripes(path)
    if not stripes:
        return []
    require(policy in ('b4','b5','b6'), 'Unknown strategy')
    skip = set(read(path/'manifest.json')['dataflow'].get('ffn_hbm',[]))
    changes = []
    for group in plans:
        l, r = group['leader'], group['peer']
        if l not in stripes or r not in stripes:
            continue
        require([a['weight'] for a in stripes[l]] == [a['weight'] for a in stripes[r]],
                'Profile mapped to different weight views')
        for worker, selected in zip((l,r),group[policy],strict=True):
            tail = stripes[worker][16:]
            was = {j for j,obj in enumerate(tail) if obj['task'] not in skip}
            require(len(set(selected))==len(was)==2 and all(0<=k<len(tail) for k in selected),
                    'Insufficient or mismatched candidate budget')
            changes.extend(tail[j]['task'] for j in was ^ set(selected))
    return sorted(changes)
