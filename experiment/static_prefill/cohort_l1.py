"""Preregister and run the two-member Gate placement factorial on frozen L1 graphs."""
import argparse
from collections import defaultdict
from pathlib import Path
import re

from audit import rows
from campaign import read, write, digest
from graph import read_tasks, require, Storage
from matched_l1 import BASE, OVERLAP, driver_files, execute, launch

PILOT = 12


def shared_epochs(path):
    groups = defaultdict(dict)
    with (path / 'sst.log').open('rb') as log:
        for line in log:
            if not line.startswith(b'[HYBRID_WEIGHT_SHARE]'):
                continue
            fields = {k.decode():int(v) for k,v in re.findall(rb'(\w+)=(\d+)', line)}
            w = fields['core']
            group = groups[fields['epoch'], fields['leader']]
            require(w not in group and fields['released'] == 1 and fields['slots'] == 4
                    and fields['cohort'] == 2, 'Invalid sharing record')
            group[w] = fields
    for (_, leader), pair in groups.items():
        require(len(pair) == 2 and leader in pair, 'Incomplete shared epoch')
        peer, = set(pair) - {leader}
        require(pair[leader]['server_requests'] == pair[leader]['requests'] + pair[peer]['requests']
                and pair[peer]['hbm_bytes'] == 0, 'Unexpected sharing traffic')
    return groups


def find_groups(overlap):
    """Use reported leader and complete cohort membership, never worker parity."""
    target = overlap / 'runs/s1024-base'
    manifest = read(target / 'manifest.json')
    cfg = manifest['config']
    require((cfg['layers'], cfg['decode'], cfg['prompt']) == (1, 0, 1024), 'Not the L1 pilot')
    _, tasks = read_tasks(target / 'program.bin')
    storage = Storage(manifest['checks'])
    active = shared_epochs(target)
    fifth = {int(r['worker']):int(r['gate']) for r in rows(overlap / 'final/lifetimes.csv')
             if r['case'] == target.name and r['pair'] == '5'}
    groups = []
    for (epoch, leader), pair in sorted(active.items()):
        if leader not in fifth or tasks[fifth[leader]][5] != epoch:
            continue
        peer, = set(pair) - {leader}
        for w in (leader, peer):
            task = tasks[fifth[w]]
            tensor = storage.find(task[6])
            require(task[1] == w and task[5] == epoch and tensor['name'].endswith('.gate')
                    and task[7:10] == [64, 512, 2048] and tensor['rs'] == 1024
                    and (task[6] - tensor['address']) % (8192 * 64 * 2) == 4 * 65536
                    and (fifth[w] in manifest['dataflow']['ffn_hbm']) == (w == leader),
                    'Wrong fifth Gate or control')
        groups.append(dict(leader=leader, peer=peer, epoch=epoch,
                           leader_gate=fifth[leader], peer_gate=fifth[peer]))
    require(sorted(w for g in groups for w in (g['leader'], g['peer'])) == list(range(cfg['workers'])),
            'Missing or repeated FFN group')
    return groups


def design(work, base, overlap):
    require(not any(work.iterdir()), 'Use a fresh design directory')
    groups = find_groups(overlap)
    cases = {}
    for dma in (False, True):
        name = 'dma' if dma else 'base'
        cases['s1024:' + name] = dict(dma=dma, repeat=str(overlap / 'runs' / ('s1024-' + name)))
    for group in groups:
        if group['leader'] == PILOT:
            continue
        for dma in (False, True):
            for action in ('L', 'P', 'LP'):
                name = f"s1024:g{group['leader']:02d}{action}" + ('+dma' if dma else '')
                cases[name] = dict(group, action=action, dma=dma)
    # Direct transfer of the pilot signs, including the opposite signs for the
    # pre-LM milestone. Evaluate each contrast, not a best-of-four selection.
    predictions = [
        dict(dma=dma, peer_spills=spills, ttft_sign=1 if dma != spills else -1,
             lm_start_sign=1 if spills else -1, down_retire_sign=1 if spills else -1,
             leader_free_pages_before=80, leader_free_pages_after=64, leader_early_after=0)
        for dma in (False, True) for spills in (False, True)]
    write(work / 'design.json', dict(base=str(base), overlap=str(overlap), groups=groups,
          pilot=PILOT, holdout=['s128', 's2048', 's1024-h1024', 's1024-ffn4096', 's1024-kv4'],
          contrast='Keep leader Gate minus spill leader Gate, within path and peer state',
          primary='ttft_cycles', tie='zero is not a signed hit', predictions=predictions,
          cases=cases, order=list(cases), scripts=driver_files(__file__),
          input_hash=digest(base / 'inputs/s1024/hashes.json'),
          pilot_summary_hash=digest(overlap / 'final/summary.csv')))
    print(len(cases), 'new executions, design sha256', digest(work / 'design.json'))


def configure(model, spec):
    if 'action' not in spec:
        return
    require(spec['action'] in ('L', 'P', 'LP'), 'Bad Gate decision')
    toggled = []
    for member in ('leader', 'peer'):
        i = spec[member + '_gate']
        task = model.tasks[i]
        require(task[1] == spec[member] and task[5] == spec['epoch']
                and model.storage.name(task[6]).endswith('.gate')
                and (i in model.skip_residency) == (member == 'leader'),
                'Decision does not match original Gate')
        if member[0].upper() in spec['action']:
            toggled.append(i)
    model.skip_residency.symmetric_difference_update(toggled)
    model.proof['toggled'] = sorted(toggled)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--overlap', type=Path, default=OVERLAP)
    parser.add_argument('--design', action='store_true')
    parser.add_argument('--one', help=argparse.SUPPRESS)
    parser.add_argument('--cases', nargs='+')
    parser.add_argument('--jobs', type=int, default=6)
    args = parser.parse_args()
    root = args.work.resolve()
    if args.design:
        root.mkdir(parents=True, exist_ok=True)
        design(root, args.base.resolve(), args.overlap.resolve())
    elif args.one:
        execute(root, args.one, configure, __file__)
    else:
        raise SystemExit(launch(root, __file__, args.jobs, args.cases))
