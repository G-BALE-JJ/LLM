"""Native same-Worker TU activity and SFU vector request overlap in cycles."""
from collections import Counter, defaultdict
import re

from graph import require


_ARRAY = re.compile(rb'core=(\d+).*? start_tick=(\d+) done_tick=(\d+)')
_VECTOR = re.compile(rb'core=(\d+) op=(\d+).*? submit_tick=(\d+) done_tick=(\d+)')


def merged(items):
    out = []
    for a,b in sorted(items):
        if out and a <= out[-1][1]:
            out[-1] = out[-1][0],max(b,out[-1][1])
        else:
            out.append((a,b))
    return out


def overlap(left, right):
    i = j = result = 0
    while i < len(left) and j < len(right):
        x, y = left[i]
        a, b = right[j]
        result += max(0, min(y,b)-max(x,a))
        if y <= b:
            i += 1
        else:
            j += 1
    return result


def native(path):
    """Do not sum parallel TU requests. Vector spans include the SFU's internal stalls."""
    arrays = defaultdict(list)
    vectors = defaultdict(list)
    with (path/'sst.log').open('rb') as f:
        for line in f:
            if line.startswith(b'[RESOURCE_INTERVAL] domain=array resource=compute '):
                core, start, finish = map(int,_ARRAY.search(line).groups())
                arrays[core].append((start,finish))
            elif line.startswith(b'[SFU_VECTOR_OP]'):
                core, op, start, finish = map(int,_VECTOR.search(line).groups())
                vectors[core,op].append((start,finish))
    require(len(arrays) == 16 and vectors, 'Missing native compute evidence')
    totals = Counter()
    for core, items in arrays.items():
        actual = merged(items)
        totals['tu_any_busy_worker_cycles'] += sum(b-a for a,b in actual)
        for op, name in ((1, 'rope'),(2, 'norm'),(6, 'swiglu')):
            spans = merged(vectors[core,op])
            totals[name+'_vector_worker_cycles'] += sum(b-a for a,b in spans)
            totals[name+'_tu_overlap_worker_cycles'] += overlap(actual,spans)
    require(all(t % 1000 == 0 for t in totals.values()), 'Non-integral cycle count')
    return {k:t//1000 for k,t in totals.items()}
