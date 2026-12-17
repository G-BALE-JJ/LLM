"""Matched B3/B4/B5/B6 suffix experiments. Compare paths and LM mappings separately."""
import argparse
from pathlib import Path
import resource
from time import perf_counter_ns

from campaign import SHAPES, read, write, digest
from graph import read_tasks, require, Storage
from matched_l1 import BASE, OVERLAP, MODE, driver_files, execute, launch
from ffn_planner import profile, select, bind, owner_stripes
from lm_columns import lm_plan, configure as align


def code_hashes():
    return {s:digest(Path(__file__).with_name(s+'.py')) for s in
            ('ffn_planner','lm_columns','group_timing','pipeline_trace','cohort_l1')}


def design(root, base, overlap, lm, hold):
    require(not any(root.iterdir()), 'Use an empty plan directory')
    train = overlap / 'runs/s1024-drop'
    begin = perf_counter_ns()
    groups = profile(train)
    extracted = perf_counter_ns()
    plans = select(groups)
    solved = perf_counter_ns()
    write(root / 'profile.json', groups)
    write(root / 'search.json', dict(plans=plans, host_profile_ns=extracted-begin,
          host_solve_with_exhaustive_ns=solved-extracted,
          max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))
    cases, controls, ignored = {}, {}, {}
    for shape in (*SHAPES, 's128', 's1024-kv4'):
        graph = (base if shape in SHAPES else hold)
        src = graph / 'inputs' / shape
        owners = owner_stripes(src)
        if not owners:
            ignored[shape] = 'No single-reader full-width FFN chain. Keep previous residency.'
            if shape != 's128':
                continue
        else:
            require(len(owners)==16, 'Unexpected partial topology')
        manifest = read(src/'manifest.json')
        _, tasks = read_tasks(src/'program.bin')
        columns = lm_plan(tasks,Storage(manifest['checks']),manifest)
        for policy in (('b3','b4','b5','b6') if owners else ('b3',)):
            changes = bind(src,plans,policy) if policy!='b3' else []
            for aligned in (False,True):
                for dma in (False,True):
                    name = policy + ('+aligned' if aligned else '') + ('+dma' if dma else '')
                    case = shape + ':' + name
                    spec = dict(base=str(graph), policy=policy, toggled=changes,
                                aligned=aligned, dma=dma, compiler=code_hashes(),
                                frozen=digest(src/'hashes.json'))
                    if aligned:
                        require(columns['prefix'], 'Unexpected no-op LM plan')
                        spec['plan'] = columns
                    existing = None
                    if shape=='s1024':
                        if policy=='b3':
                            if aligned:
                                existing = lm/'runs'/('s1024-aligned'+('+dma' if dma else ''))
                            else:
                                existing = overlap/'runs'/('s1024-dma' if dma else 's1024-base')
                        elif policy=='b4' and not aligned:
                            existing = overlap/'runs'/('s1024-tail'+('+dma' if dma else ''))
                            require(set(read(existing/'manifest.json')['dataflow']['ffn_hbm']) ==
                                    set(manifest['dataflow']['ffn_hbm']) ^ set(changes),
                                    'Greedy policy differs from historic tail, schedule a fresh run')
                    elif policy=='b3' and not aligned and not dma:
                        existing = graph/'runs'/(shape+'-'+MODE)
                    if existing:
                        controls[case] = dict(spec,path=str(existing))
                    else:
                        cases[case] = spec
    write(root/'design.json',dict(base=str(base), overlap=str(overlap), holdout=str(hold),
          cases=cases, order=list(cases), controls=controls, ignored=ignored, scripts=driver_files(__file__),
          train=str(train), profile_hash=digest(root/'profile.json'), search_hash=digest(root/'search.json'),
          primary='B6 minus B5 ttft_cycles, within input/LM assignment/weight path',
          secondary='Late Gate and Up service through last producer completion, pre-LM and LM split',
          procedure='Keep two out of 16 late 64 KiB objects on each worker eligible. No guaranteed grants.'))
    print(len(cases), 'new runs',len(controls),'matched controls',digest(root/'design.json'))


def configure(model, spec):
    require(code_hashes()==spec['compiler'] and digest(model.source/'hashes.json')==spec['frozen'],
            'Compiler or input changed')
    if spec['aligned']:
        align(model,spec)
    model.skip_residency.symmetric_difference_update(spec['toggled'])
    model.proof['toggled'] = spec['toggled']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--design', action='store_true')
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--overlap', type=Path, default=OVERLAP)
    parser.add_argument('--lm', type=Path)
    parser.add_argument('--hold', type=Path)
    parser.add_argument('--one', help=argparse.SUPPRESS)
    parser.add_argument('--split', choices=['train','holdout'])
    parser.add_argument('--jobs', type=int, default=5)
    args = parser.parse_args()
    root = args.work.resolve()
    if args.design:
        root.mkdir(parents=True,exist_ok=True)
        design(root,args.base.resolve(),args.overlap.resolve(),args.lm.resolve(),args.hold.resolve())
    elif args.one:
        execute(root,args.one,configure,__file__)
    else:
        cases = [c for c in read(root/'design.json')['order'] if not args.split
                 or c.startswith('s1024:') == (args.split=='train')]
        require(cases, 'Empty split')
        raise SystemExit(launch(root,__file__,args.jobs,cases))
