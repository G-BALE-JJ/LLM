"""Run the frozen S1024 B5/B6 pair with the final RMSNorm exchange omitted."""
import argparse
from functools import partial
import os
from pathlib import Path
import struct
import sys

DEFAULT_WORK = Path(__file__).resolve().parent
EXPERIMENT = DEFAULT_WORK.parent.parent
sys.path[:0] = [str(EXPERIMENT / 'static_prefill'), str(EXPERIMENT)]

from audit import role, rows, times
from campaign import ROOT, accepted, digest, plan_files, private_nodes, read, run, write
from cohort_analysis import audit_graph
from graph import Storage, read_tasks, require, schedule
from lifetimes import readers, remote
from v02_l1 import WORK as ORIGINAL, contract, reserve_space

POLICIES = ('b5', 'b6')
EXCHANGES = 'ltcm_prefill_exchanges.bin'
PREFIX = 's1024-direct+page+dma+'


def original(policy):
    return ORIGINAL / 'runs' / (PREFIX + policy)


def exchange_records(raw):
    version, count = struct.unpack_from('<2Q', raw)
    require(version == 1, 'Unknown exchange format')
    pos = 16
    records = {}
    for _ in range(count):
        begin = pos
        producer, *header = struct.unpack_from('<9Q', raw, pos)
        pos += 72
        for _ in range(header[-1]):
            dest = struct.unpack_from('<6Q', raw, pos)
            pos += 8 * (6 + dest[-1])
        require(producer not in records and pos <= len(raw), 'Malformed exchange record')
        records[producer] = raw[begin:pos]
    require(pos == len(raw), 'Trailing exchange bytes')
    return records


def exchange_output_bytes(record):
    _, _, rows, columns, _, _, element_bytes, _, _ = struct.unpack_from('<9Q', record)
    require(element_bytes == 2, 'Expected FP16 exchange output')
    return rows * columns * element_bytes


def prepare(work):
    require(not (work / 'inputs').exists() and not (work / 'runs').exists(),
            'Use a fresh experiment directory')
    work.mkdir(parents=True, exist_ok=True)
    reserve_space(work, 18)
    (work / 'inputs').mkdir()
    (work / 'runs').mkdir()
    (work / 'runs/s1024-standard').symlink_to(ORIGINAL / 'runs/s1024-standard', target_is_directory=True)
    (work / 'planning.json').symlink_to(ORIGINAL / 'planning.json')
    for policy in POLICIES:
        src = original(policy)
        require(accepted(src), 'Missing accepted original')
        old = read(src / 'complete.json')
        for name, checksum in old['inputs'].items():
            require(name == 'manifest.json' or digest(src / name) == checksum, 'Input changed: ' + name)
        manifest = read(src / 'manifest.json')
        contract(manifest['config'], 's1024')
        _, tasks = read_tasks(src / 'program.bin')
        dependencies = schedule(src)
        storage = Storage(manifest['checks'])
        consumers = [i for i,t in enumerate(tasks) if role(t, storage) == 'logits']
        require(len(consumers) == 32 and len({tasks[i][4] for i in consumers}) == 1,
                'Unexpected LM activation consumers')
        exchanges = remote(src, tasks)
        candidates = [i for i, workers in exchanges.items()
                      if sorted(j for users,_ in workers.values() for j in users) == consumers]
        require(len(candidates) == 1, 'No unique last-row RMSNorm exchange')
        producer, = candidates
        require(role(tasks[producer], storage) == 'finalnorm' and
                all(producer in dependencies[i] or any(producer in dependencies[j] for j in dependencies[i])
                    for i in consumers), 'Unexpected LM readiness')
        require(all(i != producer for i,_ in readers(src)), 'Final RMSNorm has another resident plan')
        raw = (src / EXCHANGES).read_bytes()
        records = exchange_records(raw)
        require(len(records) == manifest['dataflow']['ltcm_prefill_exchanges'], 'Manifest count mismatch')
        removed = records.pop(producer)
        new_raw = struct.pack('<2Q', 1, len(records)) + b''.join(records.values())
        require(exchange_records(new_raw) == records, 'Unrelated exchange record changed')
        dst = work / 'inputs' / policy
        dst.mkdir()
        for name in old['inputs']:
            if name not in ('manifest.json', EXCHANGES):
                os.link(src / name, dst / name)
        with (dst / EXCHANGES).open('xb') as output:
            output.write(new_raw)
        manifest['dataflow']['ltcm_prefill_exchanges'] = len(records)
        write(dst / 'manifest.json', manifest)
        audit_graph(dst, tasks, storage, manifest)
        write(dst / 'control.json', dict(
            original=str(src), producer=producer, consumers=consumers,
            output_bytes=exchange_output_bytes(removed),
            activation_bytes_per_task=4096, removed_bytes=len(removed),
            exchange_sha256=digest(dst / EXCHANGES), original_exchange_sha256=digest(src / EXCHANGES),
            unchanged_input_sha256={n:h for n,h in old['inputs'].items() if n not in ('manifest.json', EXCHANGES)}))
    a, b = [read(work / 'inputs' / key / 'control.json') for key in POLICIES]
    require(all(a[k] == b[k] for k in ('producer','consumers','exchange_sha256','activation_bytes_per_task')),
            'Mismatched controlled routes')
    print('prepared two policies; same omitted exchange, 32 readers', flush=True)


class Control:
    def __init__(self, source):
        self.source = source
        self.manifest = read(source / 'manifest.json')
        self.config = self.manifest['config']
        self.initial = range((source / 'golden.bin').stat().st_size)

    def save(self, target):
        target.mkdir()
        for f in [self.source / 'program.bin', self.source / 'golden.bin', *plan_files(self.source)]:
            os.link(f, target / f.name)
        write(target / 'manifest.json', self.manifest)
        write(target / 'schedule_env.json', {
            k:v for k,v in os.environ.items() if k.startswith(('GOLEM_', 'HYBRID_'))
        })
        return target / 'program.bin'


def execute(work, policy, audit_only=False):
    source = work / 'inputs' / policy
    control = read(source / 'control.json')
    orig = original(policy)
    provenance = read(orig / 'provenance.json')
    for name, checksum in provenance['sha256'].items():
        if name.endswith(('.so','.yaml')) or name in ('experiment/real_config.py','experiment/architecture.py'):
            require(digest(ROOT / name) == checksum, 'Frozen simulator drift: ' + name)
    require(digest(source / EXCHANGES) == control['exchange_sha256']
            and all(digest(source / n) == h for n,h in control['unchanged_input_sha256'].items()),
            'Prepared inputs changed')
    directories = [Path(d) for d in provenance['library_paths']]
    run.build = lambda: directories[0]
    run.network_libraries = lambda: directories[1:]
    run.prepare_hbm = partial(private_nodes, init_control=orig)
    for k in tuple(os.environ):
        if k.startswith(('GOLEM_', 'HYBRID_')):
            del os.environ[k]
    experiment_env = read(orig / 'schedule_env.json')
    os.environ.update(experiment_env)
    local_ld = os.environ.get('LD_LIBRARY_PATH')
    os.environ['LD_LIBRARY_PATH'] = '/local/packages/dramsim3' + (':' + local_ld if local_ld else '')
    target = work / 'runs' / (PREFIX + policy)
    if not audit_only:
        run.run_prepared(Control(source), target, sim_timeout=7200, max_cycles=10**10, nodes_only=True)
    require((target / 'host_timing.json').is_file(), 'Simulator or validation incomplete')
    certify(source, target, orig, control, experiment_env)


def certify(source, target, orig, control, experiment_env):
    meta = read(orig / 'complete.json')
    result = read(target / 'validation.json')
    require(result['passed'] and result['bitwise_tensors'] == result['total_tensors'] == 26705
            and result['cache_exact'] and result['tokens'] == [94533]
            and result['architecture_audit'] == 'PASS' and result['performance']['accounting_closed'],
            'Failed full-graph validation')
    require(read(target / 'manifest.json') == read(source / 'manifest.json')
            and read(target / 'resolved_network.json') == read(orig / 'resolved_network.json')
            and read(target / 'schedule_env.json') == experiment_env, 'Environment or graph drift')
    found = {Path(k).name:v for k,v in read(target / 'provenance.json')['sha256'].items() if k.endswith('.so')}
    require(found == meta['libraries'], 'Different simulator library')
    _, tasks = read_tasks(target / 'program.bin')
    timing = times(target, tasks)
    p = control['producer']
    writes = [r for r in rows(target / 'trace.csv.hbm_writes.csv') if int(r['task']) == p]
    require(len(writes) == 1 and int(writes[0]['address']) == tasks[p][6]
            and int(writes[0]['bytes']) == timing[p]['hbm_write_bytes'] == control['output_bytes'],
            'Missing final RMSNorm HBM write')
    require(not any(int(r['producer']) == p for r in rows(target / 'trace.csv.ltcm.csv.exchanges.csv')),
            'Unexpected exchange for final RMSNorm')
    require(not any(int(r['producer']) == p for r in rows(target / 'trace.csv.ltcm.csv.deferred.csv')),
            'Unexpected deferred replica for final RMSNorm')
    actual = {}
    for i in control['consumers']:
        weight = tasks[i][8] * tasks[i][9] * 2
        require(timing[i]['hbm_read_bytes'] == weight + control['activation_bytes_per_task']
                and timing[i]['dispatch_cycle'] >= timing[p]['retire_cycle'], 'LM HBM read or readiness mismatch')
        actual[str(i)] = timing[i]['hbm_read_bytes'] - weight
    write(target / 'lm_input_route.json', dict(control, actual_hbm_reads=actual, actual_hbm_write=writes[0]))
    inputs = {**control['unchanged_input_sha256'], EXCHANGES:digest(source / EXCHANGES),
              'manifest.json':digest(source / 'manifest.json')}
    write(target / 'complete.json', dict(
        case=meta['case'], cycles=result['performance']['ttft_cycles'], source=str(source),
        libraries=found, inputs=inputs, plans={f.name:inputs[f.name] for f in plan_files(source)},
        script=digest(Path(__file__))))
    print(target.name, result['performance']['ttft_cycles'], 'cycles; 32 HBM activation readers', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=('prepare', *POLICIES))
    parser.add_argument('--work', type=Path, default=DEFAULT_WORK)
    parser.add_argument('--audit-only', action='store_true')
    args = parser.parse_args()
    if args.case == 'prepare':
        prepare(args.work.resolve())
    else:
        execute(args.work.resolve(), args.case, args.audit_only)
