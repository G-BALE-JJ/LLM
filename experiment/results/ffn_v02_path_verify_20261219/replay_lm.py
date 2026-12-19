"""Repeat frozen S1024 policies with narrow, passive GM/HBM trace windows."""
import argparse
from functools import partial
import os
from pathlib import Path
import sys

WORK = Path(__file__).resolve().parent
EXPERIMENT = WORK.parent.parent
sys.path[:0] = [str(EXPERIMENT / 'static_prefill'), str(EXPERIMENT)]
from campaign import ROOT, accepted, digest, plan_files, private_nodes, read, run, write
from graph import require
from group_timing import read_case
from intervals import merged
from matched_l1 import CONTROL_FILES
from pipeline_trace import logits, native_projection
from v02_l1 import WORK as ORIGINAL, contract


class Replay:
    def __init__(self, source):
        self.source = source
        self.manifest = read(source / 'manifest.json')
        self.config = self.manifest['config']
        contract(self.config, 's1024')
        self.config['compact_artifacts'] = False
        self.initial = range((source / 'golden.bin').stat().st_size)

    def save(self, target):
        target.mkdir()
        for f in [self.source / 'program.bin', self.source / 'golden.bin', *plan_files(self.source)]:
            os.link(f, target / f.name)
        write(target / 'manifest.json', self.manifest)
        write(target / 'schedule_env.json', {
            k: v for k, v in os.environ.items() if k.startswith(('HYBRID_', 'GOLEM_'))
        })
        return target / 'program.bin'


def trace_windows(source):
    jobs = logits(source, *read_case(source))
    earliest = min(r['worker_start'] for r in jobs)
    intervals = native_projection(source, earliest, 1)
    windows = []
    samples = []
    for r in jobs:
        if r['worker'] not in (0, 13):
            continue
        if r['write_request'] is not None:
            windows.append((r['write_request'] - 1, r['worker_end'] + 2))
        seq = [pair for pair in intervals[r['worker']]
               if r['worker_start'] <= pair[0] < r['worker_end']]
        require(len(seq) == r['launches'], 'Incomplete native intervals')
        for index in (0, 512, 1024, 1536, 2047):
            start, done = seq[index]
            windows.append((start - 640, done + 4))
            samples.append(dict(task=r['task'], worker=r['worker'], wave=r['wave'],
                                native_index=index, start=start, done=done))
    return merged(windows), samples


def replay(policy):
    source = ORIGINAL / 'runs' / ('s1024-direct+page+dma+' + policy)
    require(accepted(source), 'Missing accepted control')
    meta = read(source / 'complete.json')
    provenance = read(source / 'provenance.json')
    files = {n: digest(source / n) for n in meta['inputs'] if n != 'manifest.json'}
    require(all(meta['inputs'][n] == h for n, h in files.items()), 'Input drift')
    require({f.name: files[f.name] for f in plan_files(source)} == meta['plans'], 'Plan drift')
    for name, checksum in provenance['sha256'].items():
        if name.endswith(('.so', '.yaml')) or name in ('experiment/real_config.py', 'experiment/architecture.py'):
            require(digest(ROOT / name) == checksum, 'Frozen model drift: ' + name)
    libraries = [Path(p) for p in provenance['library_paths']]
    run.build = lambda: libraries[0]
    run.network_libraries = lambda: libraries[1:]
    run.prepare_hbm = partial(private_nodes, init_control=source)
    for k in tuple(os.environ):
        if k.startswith(('GOLEM_', 'HYBRID_')):
            del os.environ[k]
    os.environ.update(read(source / 'schedule_env.json'))
    old_ld = os.environ.get('LD_LIBRARY_PATH')
    os.environ['LD_LIBRARY_PATH'] = '/local/packages/dramsim3' + (':' + old_ld if old_ld else '')
    periods, samples = trace_windows(source)
    os.environ.update(GOLEM_RESOURCE_TRACE_DOMAINS='gm,hbm',
                      GOLEM_RESOURCE_TRACE_CYCLE_WINDOWS=','.join(f'{a}:{b}' for a,b in periods))
    target = WORK / 'replays' / source.name
    try:
        run.run_prepared(Replay(source), target, sim_timeout=7200, max_cycles=10**10, nodes_only=True)
    except AssertionError as err:
        if str(err) != 'Missing native TU compute tracing':
            raise
    original_manifest = read(source / 'manifest.json')
    original_manifest['config']['compact_artifacts'] = False
    require(original_manifest == read(target / 'manifest.json'), 'Graph changed')
    matched = {}
    for name in (*CONTROL_FILES, 'resolved_network.json', 'events.csv', 'resident_observed.bin',
                 'assembled.json', 'validation.json'):
        matched[name] = digest(target / name)
        require(matched[name] == digest(source / name), 'Replay affected ' + name)
    libs = {Path(k).name:v for k,v in read(target / 'provenance.json')['sha256'].items() if k.endswith('.so')}
    require(libs == meta['libraries'], 'Library drift')
    write(target / 'observation.json', dict(
        original=str(source), matched_hashes=matched, trace_windows=periods, samples=samples,
        ttft_cycles=meta['cycles'], libraries=libs, replay_driver=digest(Path(__file__))))
    print(policy, meta['cycles'], 'cycles, matched', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('policy', choices=('b4', 'b5', 'b6'))
    replay(parser.parse_args().policy)
