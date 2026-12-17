"""Assign complete LM N stripes so the first batch writes cross fewer HBM pages."""
import argparse
from itertools import product
from pathlib import Path

from campaign import SHAPES, read, write, digest
from graph import Dependencies, read_tasks, require, Storage
from matched_l1 import BASE, OVERLAP, driver_files, execute, launch

PAGE = 4096


def page_count(addr, size):
    return (addr % PAGE + size + PAGE - 1) // PAGE


def assignment(widths, base, local):
    """Keep jobs and sizes fixed. Pack a subset of second-wave stripes at the low end.

    Search a canonical prefix of each width class, preserving order inside the
    prefix and remainder. This is exact only for this restricted candidate set.
    """
    n = len(widths) // 2
    require(len(widths) == n*2 and all(v == 8192 for v in widths[:n])
            and all(0 < v <= 8192 and v % 128 == 0 for v in widths), 'Expected full LM stripes')
    groups = [[i for i in range(n, 2*n) if widths[i] == width]
              for width in sorted(set(widths[n:]))]
    require(len(groups) <= 2, 'Expected a balanced second wave')

    def evaluate(prefix):
        order = sorted(prefix) + [i for i in range(2*n) if i not in prefix]
        cursor = base
        pages = [0, 0]
        starts = [None] * (2*n)
        for i in order:
            starts[i] = cursor
            if i not in local:
                pages[int(i >= n)] += page_count(cursor, widths[i])
            cursor += widths[i]
        return (*pages, len(prefix), tuple(starts))

    original = evaluate(set())
    candidates = [evaluate({i for g,c in zip(groups, lengths, strict=True) for i in g[:c]})
                  for lengths in product(*(range(len(g)+1) for g in groups))]
    best = min(candidates)
    if best[0] >= original[0]:
        best = original
    return dict(starts=list(best[-1]), first_pages_before=original[0], first_pages=best[0],
                second_pages_before=original[1], second_pages=best[1],
                prefix=best[2], evaluated=len(candidates))


def lm_plan(tasks, storage, manifest):
    cfg = manifest['config']
    n = cfg['workers']
    ids = [i for i,t in enumerate(tasks) if t[3] == 1 and storage.name(t[6]) == 'prefill.logits']
    require(len(ids) == 2*n and cfg['layers'] == 1 and cfg['decode'] == 0, 'Wrong LM graph')
    weights = storage.by_name['lm_head']['address']
    output = storage.by_name['prefill.logits']['address']
    widths = []
    local = set()
    cursor = 0
    residents = set(manifest['dataflow']['resident_tasks'])
    for index, i in enumerate(ids):
        t = tasks[i]
        require(t[1] == index % n and t[31] == 5 and t[38] == 1 and t[7] == 1
                and t[8] % 64 == 0 and t[9] == cfg['hidden'] and t[13] == t[9]*2 and t[15] == 2
                and t[5] == weights + cursor*t[13] and t[6] == output + cursor*t[15], 'LM view mismatch')
        if i in residents:
            local.add(index)
        widths.append(t[8]*t[15])
        cursor += t[8]
    require(cursor == cfg['vocab'], 'Missing columns')
    decision = assignment(widths, output, local)
    return dict(decision, jobs=ids, widths=widths, output=output, weights=weights, local=sorted(local))


def apply(tasks, decision):
    """A paired permutation of read-only weights and their destination columns."""
    starts = decision['starts']
    cursor = decision['output']
    for j in sorted(range(len(starts)), key=starts.__getitem__):
        addr = starts[j]
        t = tasks[decision['jobs'][j]]
        require(cursor == addr and (addr-decision['output']) % 128 == 0
                and decision['widths'][j] == 2*t[8], 'Unaligned or overlapping logits')
        cursor += decision['widths'][j]
        t[6] = addr
        t[5] = decision['weights'] + ((addr-decision['output'])//2) * t[13]


def configure(model, spec):
    decision = lm_plan(model.tasks, model.storage, model.manifest)
    require(decision == spec['plan'], 'Compile-time LM plan drift')
    apply(model.tasks, decision)
    graph = Dependencies(model.tasks, model.storage, model.workers)
    graph.check_coverage(model.config, model.manifest.get('validation_views', {}))
    graph.add_lanes()
    graph.check_schedule(model.source)  # Exact same launch dependencies as the original.
    model.allow_task_changes = True
    model.proof['address_fields'] = [5,6]


def design(work, base, overlap):
    require(not any(work.iterdir()), 'Use a fresh plan directory')
    cases = {}
    plans = {}
    for shape in SHAPES:
        source = base / 'inputs' / shape
        manifest = read(source / 'manifest.json')
        _,tasks = read_tasks(source / 'program.bin')
        storage = Storage(manifest['checks'])
        plan = lm_plan(tasks, storage, manifest)
        plans[shape] = plan
        apply(tasks, plan)
        unchanged = tasks == read_tasks(source / 'program.bin')[1]
        require(unchanged == (plan['prefix'] == 0), 'Unexpected no-op')
        print(shape, plan['first_pages_before'], '->', plan['first_pages'],
              'second', plan['second_pages_before'], '->', plan['second_pages'])
        for dma in (False, True):
            policy = 'aligned' + ('+dma' if dma else '')
            if not unchanged:
                cases[shape + ':' + policy] = dict(plan=plan, dma=dma)
    write(work / 'design.json',dict(base=str(base), overlap=str(overlap), scripts=driver_files(__file__),
          plans=plans, cases=cases, order=list(cases), primary='ttft_cycles',
          prediction='Fewer first-wave write fragments reduce LM output stalls and span',
          no_op='Use matched base or dma if task list, schedule, inputs and policies identical'))
    print('design sha256', digest(work / 'design.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--design', action='store_true')
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--overlap', type=Path, default=OVERLAP)
    parser.add_argument('--one', help=argparse.SUPPRESS)
    parser.add_argument('--cases', nargs='+')
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args()
    root = args.work.resolve()
    if args.design:
        root.mkdir(parents=True, exist_ok=True)
        design(root, args.base.resolve(), args.overlap.resolve())
    elif args.one:
        execute(root, args.one, configure, __file__)
    else:
        raise SystemExit(launch(root, __file__, args.jobs, args.cases))
