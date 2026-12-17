"""Replay a verified L1 run with existing GM and Ramulator2 trace windows only."""
from functools import partial
from pathlib import Path
import argparse
import os
import shutil

from audit import rows
from campaign import ROOT, accepted, setup, read, write, digest, plan_files, private_nodes, run, check_config
from graph import read_tasks, require
from intervals import merged
from matched_l1 import BASE, MODE, CONTROL_FILES
from tu_l1 import settings


def windows(source):
    _, tasks = read_tasks(source / 'program.bin')
    ids = {i for i,t in enumerate(tasks) if t[31] == 5}
    issues = {int(r['task']):int(r['cycle']) for r in rows(source / 'trace.csv.hbm_writes.csv')
              if int(r['task']) in ids}
    require(issues, 'Missing LM writes')
    ends = {int(r['task']):int(r['worker_end_cycle']) for r in rows(source / 'trace.csv.tasks.csv')
            if int(r['task']) in issues}
    longest = max(issues, key=lambda i:ends[i]-issues[i])
    # Include all writes at entry, plus the return of the longest one and a
    # central window. Filtering uses intersecting intervals, not event starts.
    periods = [(t-1, t+768) for t in issues.values()]
    middle = (ends[longest] + issues[longest]) // 2
    periods += [(middle-500, middle+500), (ends[longest]-1000, ends[longest]+500)]
    return merged(periods)


class TraceInput:
    def __init__(self, source):
        self.source = source
        self.manifest = read(source / 'manifest.json')
        self.config = self.manifest['config']
        check_config(self.config, layers=1)
        self.config['compact_artifacts'] = False  # Allow passive non-compute events.
        self.initial = range((source / 'golden.bin').stat().st_size)

    def save(self, path):
        path.mkdir()
        for p in (self.source / 'program.bin', self.source / 'golden.bin', *plan_files(self.source)):
            os.link(p, path / p.name)
        write(path / 'manifest.json', self.manifest)
        write(path / 'schedule_env.json', {k:v for k,v in os.environ.items()
                                           if k.startswith(('HYBRID_', 'GOLEM_'))})
        return path / 'program.bin'


def verify_observation(source, target):
    """Keep a partial resource trace out of the performance campaign."""
    require(accepted(source), 'Missing full control')
    original = read(source / 'complete.json')
    result = read(target / 'validation.json')
    require(result['passed'] and result['cache_exact'] and result['architecture_audit'] == 'PASS'
            and result['bitwise_tensors'] == result['total_tensors']
            and result['performance']['accounting_closed'], 'Trace validation')
    names = (*CONTROL_FILES, 'resolved_network.json', 'output.bin', 'resident_observed.bin',
             'program.bin', 'golden.bin', 'validation.json', *(p.name for p in plan_files(source)))
    matches = {}
    for f in names:
        matches[f] = digest(target / f)
        require((target / f).samefile(source / f) or matches[f] == digest(source / f),
                'Trace affected ' + f)
    hashes = read(target / 'provenance.json')['sha256']
    require(original['libraries'] == {Path(k).name:v for k,v in hashes.items() if k.endswith('.so')},
            'Build changed')
    before, after = [read(d / 'manifest.json') for d in (source,target)]
    before['config']['compact_artifacts'] = False
    require(before == after, 'Trace changed graph')
    return dict(source=str(source), matched_hashes=matches, trace_windows=windows(source),
                ttft=result['performance']['ttft_cycles'], libraries=original['libraries'],
                observation='Windowed GM and HBM only. See original run for TU occupancy.')


def replay(source, work, base):
    require(accepted(source), 'Trace needs a verified original')
    meta = read(source / 'complete.json')
    shape, _ = meta['case'].split(':')
    ref = base / 'runs' / (shape + '-' + MODE)
    setup(work)
    prov = read(source / 'provenance.json')
    libraries = [Path(p) for p in prov['library_paths']]
    require({p.name:digest(p) for p in plan_files(source)} == meta['plans'], 'Original plans changed')
    for name,h in prov['sha256'].items():
        if name.endswith(('.so', '.cc', '.h', '.cpp', '.sv', '.yaml', '.py', '/program.bin')):
            require(digest(ROOT / name) == h, 'Build drift: ' + name)
    run.build = lambda: libraries[0]
    run.network_libraries = lambda: libraries[1:]
    if (ref / 'hbm_init_node0.bin').is_file():
        run.prepare_hbm = partial(private_nodes, init_control=ref)
    os.environ.update(settings(MODE))
    env_path = source / 'schedule_env.json'
    if not env_path.is_file():
        # Early Compiled.save did not write an environment snapshot. Only
        # accept its exact driver and same schedule, then match actual traces.
        require(digest(Path(__file__).with_name('overlap_l1.py')) == meta['script']
                and read(source / 'manifest.json')['config']['tu_schedule'] == settings(MODE)
                and digest(source / 'schedule.bin') == digest(ref / 'schedule.bin'),
                'Unidentified historical compiler environment')
        env_path = ref / 'schedule_env.json'
    require(read(env_path) == {k:v for k,v in os.environ.items()
            if k.startswith(('HYBRID_', 'GOLEM_'))}, 'Mismatched software schedule')
    periods = windows(source)
    os.environ.update(GOLEM_RESOURCE_TRACE_DOMAINS='gm,hbm',
                      GOLEM_RESOURCE_TRACE_CYCLE_WINDOWS=','.join(f'{a}:{b}' for a,b in periods))
    target = work / 'runs' / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    require(not target.exists() and shutil.disk_usage(work).free > 40 * 2**30, 'Need space or fresh path')
    try:
        run.run_prepared(TraceInput(source), target, sim_timeout=10800, max_cycles=10**10)
    except AssertionError as err:
        # Generic postprocessing asks for all array intervals after validation.
        # This filtered replay deliberately emits only GM/HBM. Never fabricate
        # TU counters, a successful host timing, or a full-run completion file.
        if str(err) != 'Missing native TU compute tracing':
            raise
    evidence = verify_observation(source, target)
    write(target / 'observation.json', dict(evidence, trace_script=digest(Path(__file__)),
          environment_reference=str(env_path)))
    print(source.name, evidence['ttft'], 'cycles, matched', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('work', type=Path)
    parser.add_argument('--base', type=Path, default=BASE)
    args = parser.parse_args()
    replay(args.source.resolve(), args.work.resolve(), args.base.resolve())
