"""Check the equal-route experiment and decompose the measured TTFT contrast."""
import argparse
import sys
from pathlib import Path

from run_control import DEFAULT_WORK, EXPERIMENT, EXCHANGES, ORIGINAL, POLICIES, PREFIX, original

sys.path[:0] = [str(EXPERIMENT / 'static_prefill'), str(EXPERIMENT)]
from audit import rows, table
from campaign import accepted, digest, read, write
from cohort_analysis import retired_prefix
from graph import require

COLUMNS = ('ttft', 'down_end', 'pre_lm', 'lm_span', 'post_lm', 'lm_last_worker',
           'dma_pages', 'dma_busy', 'suffix_hold', 'suffix_local', 'suffix_span_sum',
           'hbm_read_bytes', 'hbm_write_bytes', 'tensors', 'down_c_claims', 'verified_tiles')


def records(path):
    return {key: {k:int(r[k]) for k in COLUMNS} for r in rows(path)
            for key in POLICIES if r['case'] == PREFIX + key}


def trace_row(path, key):
    return next(r for r in rows(path / 'trace.csv.tasks.csv') if int(r['task']) == key)


def compare(work, target):
    raw_metrics = records(ORIGINAL / 'final/summary.csv')
    new_metrics = records(work / 'audit/summary.csv')
    variants = {}
    route_rows = []
    pairs = []
    for policy in POLICIES:
        src = original(policy)
        p = work / 'runs' / (PREFIX + policy)
        require(accepted(p), 'Incomplete simulation')
        info = read(p / 'lm_input_route.json')
        pairs.append(info)
        metrics = new_metrics[policy]
        require(metrics['tensors'] == 26705 and metrics['verified_tiles'] == 2048
                and metrics['down_c_claims'] == 16 and metrics['suffix_local'] == 32,
                'Numerics, Down C, or budget mismatch')
        for d in (raw_metrics[policy], metrics):
            require(sum(d[k] for k in ('pre_lm','lm_span','post_lm')) == d['ttft'], 'TTFT did not close')
        for name, checksum in info['unchanged_input_sha256'].items():
            require((p / name).samefile(src / name) and digest(p / name) == checksum, 'Unexpected input change')
        require(digest(p / EXCHANGES) == info['exchange_sha256'], 'Changed common exchange plan')
        m = read(src / 'manifest.json')
        m['dataflow']['ltcm_prefill_exchanges'] -= 1
        require(m == read(p / 'manifest.json'), 'Unexpected manifest change')
        producer = info['producer']
        cutoff = min(int(trace_row(d, producer)['ready_cycle']) for d in (src,p))
        baseline_prefix, control_prefix = [retired_prefix(d,cutoff) for d in (src,p)]
        require(control_prefix == baseline_prefix, 'Changed retired prefix before RMSNorm eligibility')
        original_tasks = [r for r in rows(ORIGINAL / 'final/suffix_tasks.csv') if r['case']==PREFIX+policy]
        controlled_tasks = [r for r in rows(work / 'audit/suffix_tasks.csv') if r['case']==PREFIX+policy]
        require(original_tasks == controlled_tasks, 'FFN residency behavior changed before control')
        consumers = set(info['consumers'])
        for r in rows(p / 'trace.csv.tasks.csv'):
            i = int(r['task'])
            if i not in consumers:
                continue
            route_rows.append(dict(policy=policy, task=i, worker=r['worker'],
                activation_hbm_bytes=info['actual_hbm_reads'][str(i)],
                first_matrix_ack_after_worker_start_cycles=int(r['first_matrix_ack_cycle'])-int(r['worker_start_cycle'])))
        matched_artifacts = []
        for name in ('performance.json','trace.csv','trace.csv.tasks.csv','trace.csv.admission.csv',
                     'trace.csv.hbm_writes.csv','events.csv','assembled.json','resident_observed.bin',
                     'tu_utilization.json','validation.json'):
            if digest(src / name) == digest(p / name):
                matched_artifacts.append(name)
        variants[policy] = dict(cutoff_cycle=cutoff, identical_retired_prefix_tasks=control_prefix[0],
            retired_prefix_sha256=control_prefix[1], identical_runtime_artifacts=matched_artifacts,
            original_metrics=raw_metrics[policy], hbm_control_metrics=metrics,
            hbm_control_minus_original={k:metrics[k]-raw_metrics[policy][k] for k in COLUMNS if k!='lm_last_worker'})
    a,b = pairs
    require(a['actual_hbm_reads']==b['actual_hbm_reads'] and
            a['actual_hbm_write']['bytes']==b['actual_hbm_write']['bytes'] and
            a['actual_hbm_write']['address']==b['actual_hbm_write']['address'], 'Unequal activation traffic')
    differences = {}
    for tag, metrics in (('original',raw_metrics),('common_hbm',new_metrics)):
        differences[tag] = {k:metrics['b6'][k]-metrics['b5'][k] for k in COLUMNS if k!='lm_last_worker'}
    interaction = {k:differences['common_hbm'][k]-differences['original'][k] for k in differences['original']}
    target.mkdir()
    write(target / 'comparison.json', dict(policies=variants, b6_minus_b5=differences,
          change_in_b6_minus_b5=interaction, total_activation_hbm_read_bytes=sum(a['actual_hbm_reads'].values()),
          rmsnorm_hbm_write_bytes=int(a['actual_hbm_write']['bytes'])))
    table(target / 'lm_activation.csv', route_rows)
    table(target / 'contrast.csv', [
        dict(metric=k, original_b5=raw_metrics['b5'][k], original_b6=raw_metrics['b6'][k],
             common_hbm_b5=new_metrics['b5'][k], common_hbm_b6=new_metrics['b6'][k],
             common_hbm_b6_minus_b5=differences['common_hbm'].get(k),
             change_in_b6_minus_b5=interaction.get(k)) for k in COLUMNS])
    print('Matched-route B6 minus B5 TTFT:', differences['common_hbm']['ttft'], 'cycles', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work', type=Path, default=DEFAULT_WORK)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    work = args.work.resolve()
    compare(work, (args.out or work / 'comparison').resolve())
