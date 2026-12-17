#!/usr/bin/env python3
"""Run pure Prefill controls and static variants in fresh directories with a pinned network."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
EXPT = HERE.parent
ROOT = EXPT.parent
sys.path[:0] = [str(EXPT), str(EXPT / 'persistent_prefill')]
from inputs import SHAPES, run_config
import build
import run

ARCHIVE = EXPT / 'results/ffn_early_20261216'


def digest(path):
    h = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 << 20), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, record):
    with path.open('x') as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write('\n')


def source(shape, policy):
    if shape not in SHAPES:
        raise ValueError(shape)
    if 'ffn' in policy.split('+') and shape == 's1024':
        return ARCHIVE / 'replay/s1024-packednineweight'
    return ARCHIVE / f'{shape}-base'


def setup(work):
    run_config()
    build.BUILD = work / 'build'
    # Avoid network_build's shared build tree and log overwrites. These two
    # libraries and the DRAM backend must match the archived control exactly.
    ref = read(ARCHIVE / 's1024-base/provenance.json')
    dirs = [Path(d) for d in ref['library_paths'][1:]]
    for name, ref_hash in ref['sha256'].items():
        if name.endswith(('libmerlin.so', 'libmemHierarchy.so', 'libramulator.so', '.yaml')):
            if digest(ROOT / name) != ref_hash:
                raise RuntimeError(f'Network reference changed: {name}')
    run.network_libraries = lambda: dirs
    run.prepare_hbm = private_nodes
    os.environ['HYBRID_PRIVATE_BACKING'] = '1'


def private_nodes(path, size, node_bytes, *, init_control=None):
    """Keep separate init and output files, with zero extents sparse from birth."""
    if size > 4 * node_bytes or node_bytes % 4096:
        raise ValueError('Invalid node capacity')
    control = init_control or path.with_name(path.name.rsplit('-', 1)[0] + '-direct')
    shared = control != path and accepted(control)
    if init_control is not None and (not shared or any(
            (control / f'hbm_init_node{node}.bin').stat().st_size != node_bytes for node in range(4))):
        raise ValueError('Invalid reference for immutable node initialization')
    with ExitStack() as stack:
        source = stack.enter_context((path / 'program.bin').open('rb'))
        source.seek(32)
        pairs = []
        for node in range(4):
            pair = []
            for kind in ('init', 'out'):
                target = path / f'hbm_{kind}_node{node}.bin'
                if shared and kind == 'init':
                    os.link(control / target.name, target)
                    continue
                f = stack.enter_context(open(target, 'xb', opener=lambda p, flags: os.open(p, flags, 0o600)))
                f.truncate(node_bytes)
                pair.append(f)
            pairs.append(pair)
        for offset in range(0, size, 4096):
            n = min(size-offset, 4096)
            page = source.read(n)
            if len(page) != n:
                raise ValueError('Truncated program image')
            if page.strip(b'\0'):
                for f in pairs[(offset//4096) % 4]:
                    f.seek((offset//16384) * 4096)
                    f.write(page)
    # Verify the initial bytes before SST is allowed to map the private file.
    for node in range(4):
        with (path / f'hbm_init_node{node}.bin').open('rb') as initial, \
                (path / f'hbm_out_node{node}.bin').open('rb') as actual:
            while block := initial.read(4 << 20):
                if actual.read(len(block)) != block:
                    raise ValueError(f'Private backing differs at node {node}')
    write(path / 'host_backing.json', dict(method='private preinitialized mmap', bytes_per_node=node_bytes,
                                          shared_init=shared, byte_equal_before_load=True))


def plan_files(path):
    return sorted(f for f in path.glob('*.bin') if f.name.startswith('ltcm_') or
                  f.name in ('schedule.bin', 'residency.bin'))


def check_config(cfg, *, layers=2):
    expected = dict(ltcm_page_bytes=4096, ltcm_segments=4, ltcm_directory_entries=72,
                    ltcm_unified_sram_admission=True, ltcm_qk_workspace_progress=True,
                    ltcm_share_residual_entries=True, ltcm_rtl_timing=True, ltcm_rtl_direct=True,
                    ltcm_rtl_stream=False, decode=0, managers=4, workers=16, dim=64, layers=layers)
    for k, v in expected.items():
        if cfg.get(k) != v:
            raise ValueError((k, cfg.get(k), v))


class Control:
    """No changes to the task image or to the immutable oracle."""
    def __init__(self, src):
        self.source = src
        self.config = read(src / 'manifest.json')['config']
        check_config(self.config)
        with (src / 'program.bin').open('rb') as stream:
            self.initial = range(struct.unpack('<4Q', stream.read(32))[3])

    def save(self, out):
        out.mkdir()
        for f in [self.source / 'program.bin', self.source / 'golden.bin', *plan_files(self.source)]:
            os.link(f, out / f.name)  # read-only inputs, no later patching
        shutil.copyfile(self.source / 'manifest.json', out / 'manifest.json')
        if self.config != read(out / 'manifest.json')['config']:
            raise ValueError('Archived configuration mismatch')
        return out / 'program.bin'


def accepted(path):
    if not (path / 'complete.json').is_file():
        return False
    r = read(path / 'validation.json')
    return (r['passed'] and r['architecture_audit'] == 'PASS' and r['cache_exact']
            and r['total_tensors'] == r['bitwise_tensors'] and r['performance']['accounting_closed']
            and (path / 'host_timing.json').exists())


def one(work, case):
    shape, policy = case.split(':')
    src = source(shape, policy)
    out = work / 'runs' / case.replace(':', '-')
    setup(work)
    validator = run.validate
    frozen = policy == 'direct' or (shape, policy) == ('s1024', 'ffn')
    if frozen:
        model = Control(src)
    else:
        from compiler import Compiled
        model = Compiled(src, policy)
        validator = model.validate
    check_config(model.config)
    scripts = {p.name: digest(p) for p in HERE.glob('*.py')}
    result = run.run_prepared(model, out, validator=validator, sim_timeout=10800, max_cycles=10**10)
    if not (result['passed'] and result['cache_exact'] and result['architecture_audit'] == 'PASS'
            and result['bitwise_tensors'] == result['total_tensors'] and result['performance']['accounting_closed']):
        raise RuntimeError('Validation failed')
    if frozen:
        for name in ('trace.csv.tasks.csv', 'trace.csv', 'trace.csv.admission.csv',
                     'program.bin', 'golden.bin', 'resolved_network.json'):
            if digest(out / name) != digest(src / name):
                raise RuntimeError(f'Control drift: {name}')
    provenance = read(out / 'provenance.json')['sha256']
    write(out / 'complete.json', dict(case=case, source=str(src), frozen_trace_match=frozen,
          scripts=scripts, plans={f.name: digest(f) for f in plan_files(out)},
          libraries={Path(k).name: v for k, v in provenance.items() if k.endswith('.so')},
          cycles=result['performance']['ttft_cycles']))
    print(case, result['performance']['ttft_cycles'], 'cycles', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--one', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('cases', nargs='+', metavar='SHAPE:POLICY')
    args = parser.parse_args()
    work = args.workspace.resolve()
    for name in ('logs', 'runs'):
        (work / name).mkdir(exist_ok=True, parents=True)
    if args.one:
        one(work, *args.cases)
        return
    if args.jobs < 1:
        parser.error('jobs must be positive')
    jobs = []
    for case in dict.fromkeys(args.cases):
        shape, policy = case.split(':')
        if shape not in SHAPES or not policy.replace('+', '').replace('_', '').isalnum():
            parser.error(f'Invalid case {case}')
        name = case.replace(':', '-')
        out = work / 'runs' / name
        if accepted(out):
            print('Already verified', case)
            continue
        if out.exists() or (work / 'logs' / (name + '.log')).exists():
            raise RuntimeError(f'Preserve incomplete case {name}. Use a fresh workspace for this case.')
        jobs.append(case)
    if not jobs:
        return
    # The SST backend can allocate all four 2 GiB output files, even for S17.
    # Also allow for initialization, assembled output, program, logs and traces.
    if shutil.disk_usage(work).free < (20 + 16 * len(jobs)) * 2**30:
        raise RuntimeError('Insufficient headroom. Run a smaller batch.')
    def launch(case):
        log = work / 'logs' / (case.replace(':', '-') + '.log')
        print('Starting', case, flush=True)
        with log.open('x') as stream:
            code = subprocess.call([sys.executable, str(Path(__file__).resolve()), '--workspace',
                                    str(work), '--one', case], cwd=ROOT, stdout=stream,
                                   stderr=subprocess.STDOUT)
        print(case, 'exit', code, flush=True)
        return code
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        codes = list(pool.map(launch, jobs))
    raise SystemExit(any(codes))


if __name__ == '__main__':
    main()
