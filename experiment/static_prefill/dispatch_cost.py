#!/usr/bin/env python3
"""Isolated serialization workload on the project's RV64 guest. No TTFT adjustment."""
import argparse
import csv
import os
from pathlib import Path
import re
import struct
import subprocess

from campaign import HERE, ROOT, digest, write, accepted
from cost import TOOLS, SST
from graph import read_tasks, require


def materialize(run, directory, group):
    _, tasks = read_tasks(run/'program.bin')
    events = []
    image = bytearray()
    ids = {}
    for i, t in enumerate(tasks):
        if t[1]//4 != group:
            continue
        t[39] = i
        ids[i] = len(ids)
        image.extend(struct.pack('<40Q', *t))
    with (run/'trace.csv.tasks.csv').open() as stream:
        for r in csv.DictReader(stream):
            i = int(r['task'])
            if i not in ids:
                continue
            t = tasks[i]
            lane = t[1]%4*2 + int(t[3] in (2,4))
            for name, is_start in [('dispatch_cycle', 1), ('retire_cycle', 0)]:
                events.append((int(r[name]), is_start, ids[i], lane))
    events.sort()
    require(len(events) == len(ids)*2, 'Incomplete workload')
    with (directory/'events.bin').open('xb') as f:
        for _, start, i, lane in events:
            f.write(struct.pack('<II', i, lane if start else lane+8))
        f.write(image)
    return len(ids)


def single(run, directory, group, mode):
    target = directory / str(group) / mode
    target.mkdir(parents=True)
    count = materialize(run, target, group)
    binary = target / 'dispatch'
    subprocess.run([str(TOOLS/'riscv64-linux-musl-gcc'), '-std=c11', '-O2', '-static', '-no-pie',
                    f'-DCOUNT={count}', *(['-DSTAGE'] if mode != 'events' else []),
                    *(['-funroll-loops'] if mode == 'unrolled' else []),
                    *(['-DALL_WORDS'] if mode == 'straight' else []), str(HERE/'dispatch_cost.c'),
                    '-o', str(binary)], cwd=target, check=True)
    libraries = [ROOT/'build/hybrid-elements/src/sst/elements/memHierarchy/.libs',
                 ROOT/'install/lib/sst-elements-library']
    env = os.environ.copy()
    env['PREFILL_COST_GUEST'] = str(binary)
    env['LD_LIBRARY_PATH'] = ':'.join(map(str, [ROOT/'deps/ramulator2-2.1', *libraries,
                                        '/local/packages/dramsim3', env.get('LD_LIBRARY_PATH', '')]))
    with (target/'run.log').open('x') as log:
        subprocess.run([SST, '--no-env-config', '--lib-path=' + ':'.join(map(str, libraries)),
                        str(HERE/'cost_config.py')], cwd=target, stdout=log, stderr=subprocess.STDOUT,
                       env=env, timeout=1800, check=True)
    with (target/'stats.csv').open() as stream:
        stats = {r['StatisticName']: int(r['Sum.u64']) for r in csv.DictReader(stream, skipinitialspace=True)
                 if r['ComponentName'] == 'prefill_host'}
    match = re.search(r'DISPATCH tasks=(\d+) cycles=(\d+)', '\n'.join(
            f.read_text() for f in [target/'run.log', *target.glob('stdout*')]))
    require(match and int(match[1]) == count and 0 < int(match[2]) <= stats['cycles'], 'Incomplete guest')
    result = dict(group=group, mode=mode, tasks=count, guest_cycles=int(match[2]),
                  per_task=int(match[2])/count, stats=stats, hashes={
                      str(p): digest(p) for p in (target/'events.bin', binary, HERE/'dispatch_cost.py',
                      HERE/'dispatch_cost.c', HERE/'cost_config.py', HERE.parent/'prefill_guest_config.py',
                      libraries[0]/'libmemHierarchy.so', libraries[1]/'libvanadis.so', libraries[1]/'libmmu.so')})
    write(target/'result.json', result)
    print(run.name, group, result['mode'], count, result['guest_cycles'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('cases', nargs='+')
    parser.add_argument('--groups', type=int, nargs='+', choices=range(4), default=list(range(4)))
    parser.add_argument('--modes', nargs='+', choices=('events','full','unrolled','straight'), default=['events', 'full'])
    args = parser.parse_args()
    work = args.workspace.resolve()
    for case in args.cases:
        path = work / 'runs' / case
        require(path.parent == work/'runs' and accepted(path), 'Unverified case')
        for group in args.groups:
            for mode in args.modes:
                single(path, work/'dispatch'/case, group, mode)
