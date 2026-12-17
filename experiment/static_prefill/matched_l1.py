"""Run predeclared offline changes against a frozen one-layer SST build."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

from campaign import (ROOT, accepted, digest, plan_files, private_nodes, read, run,
                      setup, write)
from compiler import serialize
from dataflow_plan import plan
from graph import read_tasks, require, Storage
from tu_l1 import Frozen, settings

MODE = 'split+seam'
BASE = ROOT / 'experiment/results/tu_l1_20261217_01'
OVERLAP = ROOT / 'experiment/results/overlap_l1_20261217_01'
CONTROL_FILES = ('trace.csv', 'trace.csv.tasks.csv', 'trace.csv.admission.csv',
                 'trace.csv.window_checks.csv', 'trace.csv.hbm_writes.csv',
                 'trace.csv.ltcm.csv.peer_tiles.csv', 'performance.json')


class OfflinePlan(Frozen):
    """Rebuild reader and residency plans. Shared files are only ever opened for reading."""
    def __init__(self, source):
        super().__init__(source, MODE)
        self.header, self.tasks = read_tasks(source / 'program.bin')
        self.workers = self.config['workers']
        self.checks = [(s['name'], SimpleNamespace(**s)) for s in self.manifest['checks']]
        self.storage = Storage(self.manifest['checks'])
        self.cache_records = self.manifest['cache']
        self.skip_residency = set(self.manifest['dataflow'].get('ffn_hbm', []))
        self.skip_exchanges = set(read(source / 'compile.json')['omitted_replicas'])
        self.proof = {}
        self.allow_task_changes = False
        require(self.header[1:] == (self.workers, self.manifest['tasks'], len(self.initial)),
                'Frozen HBM image or task count mismatch')

    def save(self, path):
        path.mkdir()
        _, original = read_tasks(self.source / 'program.bin')
        image = path / 'program.bin'
        if self.tasks == original:
            os.link(self.source / 'program.bin', image)
        else:
            require(self.allow_task_changes, 'Unexpected descriptor changes')
            initial = serialize(image, self.source, self.header, self.tasks)
            require(initial == (self.source / 'initial.sha256').read_text().strip(),
                    'Initial HBM bytes changed')
        os.link(self.source / 'golden.bin', path / 'golden.bin')
        self.manifest['tasks'] = len(self.tasks)
        self.manifest['dataflow'] = plan(self, path)
        if self.skip_residency:
            self.manifest['dataflow']['ffn_hbm'] = sorted(self.skip_residency)
        if self.tasks == original:
            require(digest(path / 'schedule.bin') == self.hashes['schedule.bin'],
                    'A residency experiment changed dependencies')
            before = set(read(self.source / 'manifest.json')['dataflow']['resident_tasks'])
            after = set(self.manifest['dataflow']['resident_tasks'])
            require(before ^ after == set(self.proof.get('toggled', [])),
                    'Unexpected change to the resident set')
        write(path / 'manifest.json', self.manifest)
        write(path / 'offline_plan.json', self.proof)
        write(path / 'schedule_env.json', {k:v for k,v in os.environ.items()
                                           if k.startswith(('HYBRID_', 'GOLEM_'))})
        return image


def driver_files(script):
    scripts = [Path(script), Path(__file__), *[Path(__file__).with_name(s + '.py')
               for s in ('tu_l1', 'campaign', 'compiler', 'graph')]]
    return {p.name: digest(p) for p in scripts}


def execute(work, case, configure, script):
    record = read(work / 'design.json')
    require(driver_files(script) == record['scripts'], 'Driver changed after preregistration')
    spec = record['cases'][case]
    base = Path(spec.get('base', record['base']))
    shape, policy = case.split(':')
    ref = base / 'runs' / (shape + '-' + MODE)
    meta = read(ref / 'complete.json')
    require(accepted(ref), 'Invalid control')
    setup(work)
    os.environ.update(settings(MODE))
    frozen = OfflinePlan(base / 'inputs' / shape)
    require(frozen.hashes == meta['inputs'], 'Wrong L1 input')
    prov = read(ref / 'provenance.json')
    libs = [Path(p) for p in prov['library_paths']]
    for name, h in prov['sha256'].items():
        if name.endswith(('.so', '.cc', '.cpp', '.h', '.yaml', '.sv', '.py')):
            require(digest(ROOT / name) == h, 'Source or build drift: ' + name)
    run.build = lambda: libs[0]
    run.network_libraries = lambda: libs[1:]
    if all((ref / f'hbm_init_node{i}.bin').is_file() for i in range(4)):
        # The four outputs remain private mmap files. private_nodes regenerates
        # and compares every byte against the linked read-only initial images.
        run.prepare_hbm = partial(private_nodes, init_control=ref)
    configure(frozen, spec)
    frozen.proof.update(case=case, decision=spec, design_hash=digest(work / 'design.json'))
    if spec.get('dma'):
        frozen.config['persistent_weights'] = 2
    target = work / 'runs' / case.replace(':', '-')
    result = run.run_prepared(frozen, target, sim_timeout=10800, max_cycles=10**10)
    require(result['passed'] and result['cache_exact'] and result['architecture_audit'] == 'PASS'
            and result['bitwise_tensors'] == result['total_tensors']
            and result['performance']['accounting_closed'], 'Full graph validation failed')
    actual = {Path(k).name:v for k,v in read(target / 'provenance.json')['sha256'].items()
              if k.endswith('.so')}
    require(meta['libraries'] == actual, 'Library changed')
    require(read(ref / 'resolved_network.json') == read(target / 'resolved_network.json'),
            'Network changed')
    require(read(ref / 'schedule_env.json') == read(target / 'schedule_env.json'),
            'Environment changed')
    if spec.get('repeat'):
        prior = Path(spec['repeat'])
        require(accepted(prior), 'Missing repeat control')
        for name in (*CONTROL_FILES, *(f.name for f in plan_files(prior))):
            require(digest(prior / name) == digest(target / name), f'Control drift: {name}')
    cycles = result['performance']['ttft_cycles']
    write(target / 'complete.json', dict(case=case, cycles=cycles, source=str(frozen.source),
          libraries=actual, design_hash=digest(work / 'design.json'), scripts=record['scripts'],
          plans={p.name:digest(p) for p in plan_files(target)}))
    print(case, cycles, 'cycles', flush=True)


def launch(work, script, jobs, cases=()):
    record = read(work / 'design.json')
    require(jobs >= 1 and record['scripts'] == driver_files(script), 'Bad jobs or source change')
    for folder in ('runs', 'logs'):
        (work / folder).mkdir(exist_ok=True)
    queue = []
    for case in dict.fromkeys(cases or record['order']):
        require(case in record['cases'] and '/' not in case and case.count(':') == 1,
                f'Bad case {case}')
        name = case.replace(':', '-')
        out = work / 'runs' / name
        log = work / 'logs' / (name + '.log')
        if accepted(out):
            require(read(out / 'complete.json')['design_hash'] == digest(work / 'design.json'),
                    'Completed run from different design')
            continue
        require(not out.exists() and not log.exists(), 'Preserve partial run: ' + name)
        queue.append((case, log))

    def run_one(item):
        case, log = item
        require(shutil.disk_usage(work).free > (20 + 12 * jobs) * 2**30, 'Insufficient headroom')
        with log.open('x') as stream:
            print('Start', case, flush=True)
            code = subprocess.call([sys.executable, str(Path(script).resolve()), str(work),
                                    '--one', case], cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT)
        print('End', case, code, flush=True)
        return code
    with ThreadPoolExecutor(jobs) as pool:
        codes = list(pool.map(run_one, queue))
    return int(any(codes))
