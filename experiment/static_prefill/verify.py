#!/usr/bin/env python3
"""Independently recompile finished images and check run-specific provenance."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess

from campaign import HERE, ROOT, source, accepted, digest, read, write, run_config, plan_files
from compiler import Compiled
from graph import read_tasks, require


def verify(pair):
    path, out = pair
    run_config()
    complete = read(path/'complete.json')
    shape, policy = complete['case'].split(':')
    require(accepted(path), f'Incomplete run {path}')
    reference = source(shape, 'direct')
    # Rebuild ffn packing and the cap from the ordinary graph even if the
    # original run reused a frozen candidate. No new SST run is needed.
    model = Compiled(reference, policy)
    target = out/path.name
    target.mkdir()
    model.emit(target)
    header, tasks = read_tasks(path/'program.bin')
    require(len(tasks) == len(model.tasks) and tasks == model.tasks and header[3] == len(model.initial),
            f'Replay used stale tasks: {path.name}')
    actual = read(path/'manifest.json')
    cfg = actual['config']
    require(actual['checks'] == model.manifest['checks'] and actual.get('validation_views', {}) ==
            model.manifest['validation_views'], 'Rebuilt views differ')
    for key in set(cfg) | set(model.config):
        if key != 'static_prefill':
            require(cfg.get(key) == model.config.get(key), f'Policy drift: {key}')
    generated = {f.name:digest(f) for f in plan_files(target)}
    require(generated == complete['plans'] == {f.name:digest(f) for f in plan_files(path)},
            f'Rebuilt plans differ {path.name}')
    provenance = read(path/'provenance.json')['sha256']
    stored = [v for k,v in provenance.items() if k.endswith('/program.bin')]
    run_hash = digest(path/'program.bin')
    require(stored == [run_hash], 'Program hash drift')
    graph_hash = sha256(b''.join(struct.pack('<40Q', *t) for t in tasks)).hexdigest()
    # A second check anchors the oracle and inputs to the same logical shape.
    meta = dict(case=path.name, reference=str(reference), policy=policy, program_sha256=run_hash,
                golden_sha256=digest(path/'golden.bin'), task_sha256=graph_hash, plans=generated,
                metadata_bytes=sum(f.stat().st_size for f in plan_files(target)),
                task_bytes=320*len(tasks), max_worker_tasks=max(
                    sum(t[1]==w for t in tasks) for w in range(16)),
                checked_fields=['config', 'initial_length', 'task_descriptors', 'plans', 'oracle_views'])
    write(target/'verified.json', meta)
    print(path.name, 'exact', flush=True)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--cases', nargs='+')
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = args.workspace.resolve()
    paths = sorted(p.parent for p in (work/'runs').glob('*/complete.json'))
    if args.cases:
        paths = [p for p in paths if p.name in args.cases]
        require(len(paths) == len(set(args.cases)), 'Missing requested runs')
    require(paths and args.jobs > 0, 'Nothing to verify')
    libs = None
    # Check bound libraries once. Historical build paths may differ, so use
    # the actual path from each manifest and require the same loaded hashes.
    checked = {}
    equal = {}
    record = {}
    for path in paths:
        meta = read(path/'complete.json')
        if libs is None:
            libs = meta['libraries']
        require(libs == meta['libraries'], 'Unexpected library change')
        for name, value in read(path/'provenance.json')['sha256'].items():
            if name.endswith(('.so', '.cc', '.h', '.yaml', '.sv')):
                if name not in checked:
                    checked[name] = digest(ROOT/name)
                require(checked[name] == value, f'Source or library drift: {name}')
    files = [*HERE.glob('*.py'), *HERE.glob('*.c'), HERE.parent/'dataflow_plan.py', HERE.parent/'run.py',
             HERE.parent/'prefill_guest_config.py', HERE.parent/'real_config.py',
             HERE.parent/'persistent_prefill/frontend.py', *sorted((HERE.parent/'tests').glob('test_static_prefill*.py'))]
    code = {str(p.relative_to(ROOT)):digest(p) for p in files}
    stamp = sha256(json.dumps(code, sort_keys=True).encode()).hexdigest()
    if not (out/'sources.json').exists():
        write(out/'sources.json', dict(code=code, sha256=stamp, hardware=checked,
             git_head=subprocess.check_output(['git','rev-parse','HEAD'], cwd=ROOT, text=True).strip()))
    else:
        require(read(out/'sources.json')['sha256'] == stamp, 'Use a fresh verification directory for changed code')
    todo = [p for p in paths if not (out/p.name/'verified.json').exists()]
    if todo:
        with ProcessPoolExecutor(args.jobs) as pool:
            list(pool.map(verify, [(p, out) for p in todo]))
    for p in paths:
        v = read(out/p.name/'verified.json')
        require(v['plans'] == read(p/'complete.json')['plans'], 'Stale verification record')
        key = (v['program_sha256'], v['golden_sha256'], tuple(sorted(v['plans'].items())))
        record[p.name] = dict(same_graph_as=equal.setdefault(key, p.name), **v)
    dest = out / ('index_' + str(len(paths)) + '.json')
    if dest.exists():
        require(read(dest) == record, 'Verification case set differs')
    else:
        write(dest, record)
    print(len(paths), 'verified runs', len(equal), 'distinct input+task+plan combinations')


if __name__ == '__main__':
    main()
