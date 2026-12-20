"""Search existing LTCM geometries and offline placement controls on frozen v0.2 L1 graphs."""
import argparse
import os
from pathlib import Path
from types import SimpleNamespace

from campaign import ROOT, SHAPES, digest, read, write, run, run_config, private_nodes
from v02_l1 import Input, REFERENCE, WORK, reserve_space, contract
from cohort_analysis import audit_graph
from graph import read_tasks, Dependencies, Storage, require
from ordering import ffn_placement, redundant_input_replicas
from dataflow_plan import plan
from persistent_policy import parameters

GEOMETRIES = {64: 8, 72: 4, 96: 4}


def frozen(shape, layout):
    raw = WORK/'graphs'/shape
    contract(read(raw/'manifest.json')['config'], shape)
    if layout == 'base':
        return raw
    pad = Storage(read(raw/'manifest.json')['checks']).by_name['lm_head']['address'] % 4096
    suffix = ('+static' if layout == 'static' else '') + ('+page' if pad else '')
    return WORK/'inputs'/(shape+suffix) if suffix else raw


def prepare(obj, out, pairs, share):
    """Rebuild metadata only. Each omitted output follows the existing HBM path."""
    meta = obj.manifest
    _, tasks = read_tasks(obj.source/'program.bin')
    storage = Storage(meta['checks'])
    deps = Dependencies(tasks, storage, 16)
    skip = ffn_placement(deps, set(), keep_pairs=pairs)
    replicas = redundant_input_replicas(deps) if 'sharedA' in obj.config.get('static_prefill', '').split('+') else set()
    original = set(meta['dataflow']['resident_tasks'])
    require(skip <= original, 'Rejected an ineligible producer')
    obj.config['ltcm_share_residual_entries'] = share
    obj.tasks, obj.workers, obj.cache_records = tasks, 16, meta['cache']
    obj.checks = [(row['name'], SimpleNamespace(**row)) for row in meta['checks']]
    obj.skip_residency, obj.skip_exchanges = skip, replicas
    out.mkdir()
    meta['dataflow'] = plan(obj, out)
    if skip:
        meta['dataflow']['ffn_hbm'] = sorted(skip)
    require(set(meta['dataflow']['resident_tasks']) == original - skip, 'Candidate drift')
    for name, checksum in obj.hashes.items():
        if name == 'manifest.json':
            continue
        if name in ('program.bin', 'golden.bin'):
            os.link(obj.source/name, out/name)
        elif name != 'ltcm_resident_groups.bin' and not (skip and name in (
                'residency.bin', 'ltcm_objects.bin', 'ltcm_ffn_groups.bin')):
            require(digest(out/name) == checksum, f'Unexpected plan drift in {name}')
    write(out/'manifest.json', meta)
    audit_graph(out, tasks, storage, meta)
    write(out/'schedule_env.json', {k:v for k,v in os.environ.items() if k.startswith(('HYBRID_', 'GOLEM_'))})
    return out/'program.bin'


def count_rejections(path):
    import csv
    manager=list(csv.DictReader(open(path/'trace.csv.ltcm.csv')))
    admissions=list(csv.DictReader(open(path/'trace.csv.admission.csv')))
    counters={k:sum(int(row[k]) for row in manager) for k in ('capacity_misses','directory_misses','segment_misses')}
    counters['admission_pages']=sum(row['result']=='pages' for row in admissions)
    counters['admission_directory']=sum(row['result']=='directory' for row in admissions)
    counters['admission_segments']=sum(row['result']=='segments' for row in admissions)
    if any(counters.values()):
        raise ValueError(f'Rejection-free acceptance failed {path}: {counters}')
    return counters


def execute(args):
    work, shape = args.work.resolve(), args.shape
    work.mkdir(exist_ok=True, parents=True)
    reserve_space(work, 12)
    run_config()
    os.environ.update(HYBRID_PRIVATE_BACKING='1', GOLEM_GEMM_WAIT_DIAG='1')
    prov = read(REFERENCE/'s1024/provenance.json')
    for name, checksum in prov['sha256'].items():
        if name.endswith(('libmerlin.so', 'libmemHierarchy.so', 'libramulator.so', '.yaml')):
            require(digest(ROOT/name)==checksum, 'Network drift: '+name)
    run.network_libraries = lambda: list(map(Path, prov['library_paths'][1:]))
    run.prepare_hbm = private_nodes
    src = frozen(shape, args.layout)
    obj = Input(src, shape, True, args.weights)
    # The archived mapped-B contract requires the direct preset, i.e. stream + early commit.
    obj.config.update(ltcm_attention_directory_headroom=args.attention_headroom, ltcm_directory_entries=args.entries, ltcm_segments=GEOMETRIES[args.entries],
                      ltcm_rtl_timing=True, ltcm_rtl_direct=True, ltcm_rtl_stream=True,
                      ltcm_single_page_commit=True, ltcm_protect_dma_window=args.window)
    require(obj.config['ltcm_unified_sram_admission'] and obj.config['ltcm_qk_workspace_progress']
            and obj.config['ltcm_page_bytes']==4096, 'Unprotected configuration')
    parameters(obj.manifest)
    tag = (f'{shape}-d{args.entries}-{args.layout}-w{args.weights}-k{args.pairs}'
           f'-r{int(args.share)}-a{args.attention_headroom}-g{int(args.window)}')
    out = work/tag
    require(not out.exists(), f'Preserve {out}')
    obj.save = lambda path: prepare(obj, path, args.pairs, args.share)
    result = run.run_prepared(obj, out, sim_timeout=10800, max_cycles=10**10, nodes_only=True)
    rejections = count_rejections(out)
    require(result['passed'] and result['architecture_audit']=='PASS' and result['cache_exact']
            and result['bitwise_tensors']==result['total_tensors']==len(obj.manifest['checks'])
            and result['performance']['accounting_closed'], 'Invalid full graph')
    require(read(out/'resolved_network.json')==read(REFERENCE/'s1024/resolved_network.json'),'Network drift')
    perf = read(out/'performance.json')
    require(perf['ttft_cycles']==perf['token_ready_cycles'][0]-perf['request_start_cycle']
            and perf['ticks_per_cycle']==1000, 'Timing boundary')
    for name in ('program.bin','golden.bin','schedule.bin'):
        require(digest(out/name)==obj.hashes[name], 'Input mismatch: '+name)
    write(out/'complete.json',dict(case=tag, shape=shape, cycles=perf['ttft_cycles'], inputs=obj.hashes,
          source=str(src), script=digest(Path(__file__)), pairs=args.pairs, layout=args.layout, rejections=rejections,
          plans={p.name:digest(p) for p in out.glob('ltcm_*.bin')}))
    print(tag, perf['ttft_cycles'], 'cycles')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('shape', choices=SHAPES)
    parser.add_argument('--layout', choices=('base','page','static'), default='static')
    parser.add_argument('--entries', type=int, choices=GEOMETRIES, default=72)
    parser.add_argument('--weights', type=int, choices=(0,1,2), default=2)
    parser.add_argument('--pairs', type=int, choices=range(1,17), default=6)
    parser.add_argument('--share', action='store_true')
    parser.add_argument('--attention-headroom', type=int, choices=(8,12,16), default=16)
    parser.add_argument('--window', action='store_true')
    execute(parser.parse_args())
