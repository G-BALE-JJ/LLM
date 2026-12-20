"""Check paired v0.2 runs before reporting worker-cycle sums and TTFT."""
import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from graph import Storage


def load(path):
    return json.loads(path.read_text())


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def measure(path):
    done = load(path/'complete.json')
    val = load(path/'validation.json')
    tu = load(path/'tu_utilization.json')['phases']['prefill']
    manager = rows(path/'trace.csv.ltcm.csv')
    dma = rows(path/'trace.csv.ltcm.csv.dma.csv')
    queue = rows(path/'trace.csv.ltcm.csv.dma_queue.csv')
    if not (val['passed'] and val['cache_exact'] and val['architecture_audit'] == 'PASS'
            and val['total_tensors'] == val['bitwise_tensors'] and val['performance']['accounting_closed']
            and done['cycles'] == val['performance']['ttft_cycles'] == tu['duration_cycles']
            and len(manager) == 16 and all(x['allocations'] == x['closes'] and int(x['claimed_frames_end']) == 0
                                           for x in manager)):
        raise ValueError(f'Validation or drain failed in {path}')
    result = dict(case=path.name, ttft_cycles=done['cycles'], token=val['tokens'][0],
                  tensors=val['total_tensors'], tu_busy_cycles=int(tu['tu_busy_cycles']),
                  tu_pct=round(tu['compute_utilization_percent'], 6))
    storage = Storage(load(path/'manifest.json')['checks'])
    logits = [row for row in rows(path/'trace.csv.tasks.csv')
              if storage.name(int(row['output_address'])) == 'prefill.logits']
    first = min(int(x['dispatch_cycle']) for x in logits)
    last = max(int(x['retire_cycle']) for x in logits)
    result.update(pre_lm=first-tu['start_cycle'], lm_span=last-first, post_lm=tu['end_cycle']-last)
    for key in ('hbm_read_bytes', 'hbm_write_bytes'):
        result[key] = val['performance']['prefill'][key]
    for key in ('allocator_busy_cycles', 'grant_cycles', 'single_dma', 'single_dma_cycles',
                'translations', 'translation_backpressure'):
        result[key] = sum(int(x[key]) for x in manager)
    for key in ('busy_cycles', 'page_cycles', 'directory_cycles', 'segment_cycles'):
        result['dma_'+key] = sum(int(x[key]) for x in dma)
    result['dma_queue_span_cycles'] = sum(int(x['wait_cycles'])*int(x['spans']) for x in queue)
    cfg = load(path/'manifest.json')['config']
    for key in ('ltcm_page_bytes', 'ltcm_directory_entries', 'ltcm_segments'):
        result[key] = cfg[key]
    for key in ('capacity_misses', 'directory_misses', 'segment_misses'):
        result[key] = sum(int(x[key]) for x in manager)
    result['peak_directory_entries'] = max(int(x['peak_directory_entries']) for x in manager)
    return result


def pair(root, shape):
    controls = []
    data = []
    for bit in (0, 1):
        path = root/f'{shape}-commit{bit}'
        manifest = load(path/'manifest.json')
        cfg = manifest['config']
        if not (cfg.pop('ltcm_single_page_commit') == bool(bit) and cfg['ltcm_rtl_stream']
                and not cfg['ltcm_rtl_direct'] and cfg['ltcm_rtl_timing'] and cfg['layers'] == 1
                and cfg['projection_timing'] == 'tilemc-v02' and cfg['decode'] == 0):
            raise ValueError(f'Mode mismatch in {path}')
        hashes = load(path/'provenance.json')['sha256']
        controls.append((manifest, load(path/'resolved_network.json'), load(path/'schedule_env.json'),
                         load(path/'complete.json')['inputs'],
                         {k: v for k, v in hashes.items() if not k.endswith('/program.bin')}))
        data.append(measure(path))
        if data[-1]['single_dma_cycles'] != (8 if bit else 26)*data[-1]['single_dma']:
            raise ValueError('Unexpected single DMA timing')
    if controls[0] != controls[1] or data[0]['token'] != data[1]['token']:
        raise ValueError(f'Unmatched controls or token: {shape}')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('shapes', nargs='+')
    args = parser.parse_args()
    data = [row for shape in args.shapes for row in pair(args.root, shape)]
    writer = csv.DictWriter(sys.stdout, fieldnames=data[0], lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)
