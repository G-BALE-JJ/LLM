"""Offline upper bounds for the equal-cardinality two-worker drain objective."""
import argparse
from pathlib import Path

from audit import table
from campaign import read
from ffn_planner import benefit
from graph import require


def paired_bound(costs, limit):
    """Relax exclusivity between paired and single-sided selections for an upper bound."""
    left,right = costs
    require(0 < limit <= len(left) == len(right), 'Incompatible candidate counts')
    def rank(x,y):
        scored = [benefit(a,b,x,y,True) for a,b in zip(left,right,strict=True)]
        return sorted(range(len(scored)),key=lambda i:-scored[i]),scored
    def prefix(x,y):
        order,values = rank(x,y)
        return [sum(values[i] for i in order[:n]) for n in range(limit+1)]

    both = prefix(1,1)
    a,b = prefix(1,0),prefix(0,1)
    # Any legal solution with u unpaired selections per side has exactly
    # limit-u paired selections. Independent top-k sums overestimate its
    # value because the three lists can choose the same index.
    bounds = [both[limit-u]+a[u]+b[u] for u in range(limit+1)]
    chosen = sorted(rank(1,1)[0][:limit])
    return dict(chosen=chosen, score=both[limit], upper=max(bounds), by_unpaired=bounds,
                certified=both[limit]==max(bounds))


def summarize(root):
    groups = read(root/'profile.json')
    plans = read(root/'search.json')['plans']
    result = []
    for g,p in zip(groups,plans,strict=True):
        result_row = paired_bound(g['costs'],len(p['b6'][0]))
        require(result_row['score'] <= p['paired_max'] <= result_row['upper'], 'Broken relaxation')
        result.append(dict(leader=p['leader'],peer=p['peer'],greedy=result_row['chosen'],
            same_plan=int(p['b6']==[result_row['chosen']]*2), certified=int(result_row['certified']),
            greedy_score=result_row['score'], exhaustive_score=p['paired_max'], upper=result_row['upper'],
            **{f'bound_{u}_unpaired':v for u,v in enumerate(result_row['by_unpaired'])}))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    table(args.out,summarize(args.plan))
