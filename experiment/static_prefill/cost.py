"""RV64 replay of observed precheck paths. Never add these numbers to TTFT."""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import subprocess

from campaign import ROOT, HERE, digest, write, read
from graph import require, read_tasks

TOOLS = Path('/local/scratch/src/riscv64-linux-musl-cross/bin')
SST = '/local/sstcore/bin/sst'


def observations(run):
    _, tasks = read_tasks(run / 'program.bin')
    checks = []
    with (run / 'trace.csv.admission.csv').open() as stream:
        grants = {(int(r['task']), int(r['cycle'])): int(r['handles'])
                  for r in csv.DictReader(stream) if r['path'] == 'peer_a_early' and r['result'] == 'granted'}
    with (run / 'trace.csv.window_checks.csv').open() as stream:
        for r in csv.DictReader(stream):
            if r['early'] != '1':
                continue
            worker, producer, consumer, pages, entries, cycle, reclaimed = (
                int(r[k]) for k in ('worker', 'producer', 'consumer', 'free_pages',
                                    'free_entries', 'cycle', 'reclaimed_frames'))
            handle = grants.pop((producer, cycle), 0)
            slot = (handle >> 21) & 127
            require(slot < 72 and (not handle or (pages >= 80 and entries >= 17)), 'Invalid grant')
            checks.append([tasks[producer][6], tasks[consumer][4], tasks[producer][14],
                           consumer, consumer, reclaimed, handle, slot, worker, 0, pages, entries])
    require(len(checks) == 32 and not grants, 'Unmatched checks')
    return checks


def run_cost(src, work, group):
    out = work / group
    out.mkdir(parents=True)
    data = observations(src)
    if group != 'all':
        data = [r for r in data if r[8] // 4 == int(group)]
    expected = sum(bool(r[6]) for r in data)
    with (out / 'observations.h').open('x') as stream:
        stream.write('struct observation { uint64_t destination,base,stride,consumer,protected_consumer,'
                     'reclaimed,handle,slot,worker,dispatched,pages,entries; };\n')
        stream.write(f'#define NOBS {len(data)}\n#define EXPECTED {expected}\n')
        stream.write('static const struct observation observations[NOBS] = {\n')
        for row in data:
            stream.write('{' + ','.join(f'{v}ULL' for v in row) + '},\n')
        stream.write('};\n')
    libs = [ROOT/'build/hybrid-elements/src/sst/elements/memHierarchy/.libs',
            ROOT/'install/lib/sst-elements-library']
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = ':'.join(map(str, [ROOT/'deps/ramulator2-2.1', *libs,
                                  '/local/packages/dramsim3', env.get('LD_LIBRARY_PATH', '')]))
    results = []
    for n in (1, 33):
        target = out / str(n)
        target.mkdir()
        binary = target / 'replay'
        subprocess.run([str(TOOLS/'riscv64-linux-musl-gcc'), '-std=c11', '-O2', '-static', '-no-pie',
                        '-I', str(out), f'-DREPS={n}', str(HERE/'window_cost.c'), '-o', str(binary)], check=True)
        env['PREFILL_COST_GUEST'] = str(binary)
        with (target / 'run.log').open('x') as log:
            subprocess.run([SST, '--no-env-config', '--lib-path=' + ':'.join(map(str, libs)),
                            str(HERE / 'cost_config.py')], env=env, cwd=target, stdout=log,
                           stderr=subprocess.STDOUT, timeout=300, check=True)
        with (target / 'stats.csv').open() as stream:
            stats = {r['StatisticName']: int(r['Sum.u64']) for r in csv.DictReader(stream, skipinitialspace=True)
                     if r['ComponentName'] == 'prefill_host'}
        result_files = [target/'run.log', *target.glob('stdout*')]
        match = re.search(r'RESULT decisions=(\d+) granted=(\d+) cycles=(\d+) warmup=(\d+)',
                          '\n'.join(f.read_text() for f in result_files))
        require(match is not None, 'Missing guest measurement')
        decisions, accepted, elapsed, warm = map(int, match.groups())
        require((decisions, accepted, warm) == (n * len(data), expected*n, expected), 'Decision mismatch')
        results.append(dict(repetitions=n, decisions=decisions, accepted=accepted,
                            elapsed=elapsed, stats=stats, binary=digest(binary)))
    total = results[1]['decisions'] - results[0]['decisions']
    delta = {k: (results[1]['stats'][k]-results[0]['stats'][k])/total for k in
             ('instructions_retired', 'cycles', 'loads_issued', 'stores_issued', 'branch_mispredicts')}
    delta['rdcycle'] = (results[1]['elapsed'] - results[0]['elapsed'])/total
    files = [HERE/'window_cost.c', HERE/'cost_config.py', HERE/'cost.py', HERE.parent/'prefill_guest_config.py',
             out/'observations.h', libs[0]/'libmemHierarchy.so', libs[1]/'libvanadis.so', libs[1]/'libmmu.so']
    record = dict(group=group, trace=str(src), samples=results, incremental_per_decision=delta,
                  hashes={str(p): digest(p) for p in files})
    write(out/'cost.json', record)
    print(group, delta, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--groups', nargs='+', choices=('all', '0', '1', '2', '3'), default=['all'])
    args = parser.parse_args()
    for group in args.groups:
        run_cost(args.source.resolve(), args.output.resolve(), group)
