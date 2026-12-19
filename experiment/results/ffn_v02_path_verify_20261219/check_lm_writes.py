"""Join both Worker 13 logits writes to GM and Ramulator2 request intervals."""
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import sys

WORK = Path(__file__).resolve().parent
EXPERIMENT = WORK.parent.parent
sys.path[:0] = [str(EXPERIMENT / 'static_prefill'), str(EXPERIMENT)]
from audit import table
from campaign import read
from graph import require
from group_timing import read_case
from lm_transport import PAGE, logical
from pipeline_trace import logits, values

TICKS_PER_CYCLE = 1000
REQUEST_BYTES = 32
STAGES = ('before_gm', 'gm_queue', 'send_to_backend_attempt', 'backend_admission',
          'admission_to_first_command', 'command_to_backend_done', 'backend_done_to_gm',
          'gm_to_worker_end')


def sample_transport(target, original_jobs):
    jobs = [r for r in original_jobs if r['worker'] == 13]
    require(len(jobs) == 2 and all(r['write_request'] is not None for r in jobs),
            'Missing Worker 13 write requests')
    job_for_addr = {a: r for r in jobs for a in range(
        r['output'], r['output'] + r['bytes'], REQUEST_BYTES)}
    weight_ranges = sorted((r['weight'], r['weight'] + r['launches'] * 8192) for r in original_jobs)
    require(all(first[1] <= second[0] for first, second in zip(weight_ranges, weight_ranges[1:])),
            'Overlapping packed LM weights')
    weight_starts = [start for start, _ in weight_ranges]
    arch = read(target / 'resolved_network.json')
    require(arch['ticks_per_cycle'] == TICKS_PER_CYCLE and arch['hbm_nodes'] == 4,
            'Unknown HBM mapping')
    gm = defaultdict(list)
    admitted, writes = {}, {}
    reads = Counter()
    weight_reads = Counter()
    read_queue_depth = Counter()
    with (target / 'sst.log').open('rb') as stream:
        for line in stream:
            if line.startswith(b'[RESOURCE_INTERVAL] domain=gm resource=dma_write_transport core=13 '):
                event = values(line)
                node, local = divmod(event['address'], arch['hbm_node_bytes'])
                addr = logical(node, local)
                if addr in job_for_addr:
                    r = job_for_addr[addr]
                    event.update(logical=addr, node=node)
                    gm[r['task']].append(event)
            if not line.startswith(b'[RESOURCE_INTERVAL] domain=hbm '):
                continue
            if b' resource=dram_read ' in line:
                event = values(line)
                for r in jobs:
                    if r['write_request'] * TICKS_PER_CYCLE <= event['start_tick'] < r['worker_end'] * TICKS_PER_CYCLE:
                        key = r['task'], event['core']
                        reads[key] += event['bytes']
                        addr = logical(event['core'], event['address'])
                        index = bisect_right(weight_starts, addr) - 1
                        if index >= 0 and addr < weight_ranges[index][1]:
                            weight_reads[key] += event['bytes']
                        read_queue_depth[key] = max(read_queue_depth[key], event['queue_depth'])
                continue
            if b' client=1 ' not in line:
                continue
            event = values(line)
            addr = logical(event['core'], event['address'])
            if addr not in job_for_addr:
                continue
            require(event['bytes'] == REQUEST_BYTES, 'Unexpected HBM request width')
            if b' resource=backend_admission ' in line:
                slot = admitted
            else:
                require(b' resource=dram_write ' in line, 'Missing first DRAM command')
                slot = writes
            require(addr not in slot, 'Duplicate logits write')
            slot[addr] = event
    require(job_for_addr.keys() == admitted.keys() == writes.keys(), 'Missing HBM write requests')
    summary, fragments = [], []
    for r in jobs:
        cursor = r['output']
        boundaries = []
        for f in sorted(gm[r['task']], key=lambda e: e['logical']):
            require(f['logical'] == cursor and f['bytes'] % REQUEST_BYTES == 0
                    and f['logical'] % PAGE + f['bytes'] <= PAGE, 'Unmatched GM fragment')
            requests = []
            for addr in range(cursor, cursor + f['bytes'], REQUEST_BYTES):
                entry, cmd = admitted[addr], writes[addr]
                require(entry['request'] == cmd['request'] and entry['core'] == cmd['core'] == f['node'],
                        'Request identity mismatch')
                require(f['start_tick'] <= entry['submit_tick'] <= entry['done_tick'] == cmd['submit_tick']
                        <= cmd['start_tick'] <= cmd['done_tick'] <= f['done_tick'], 'Noncausal request')
                requests.append((entry, cmd, addr))
            cursor += f['bytes']
            entry, cmd, addr = max(requests, key=lambda e: e[1]['done_tick'])
            chain = (r['write_request'] * TICKS_PER_CYCLE, f['submit_tick'], f['start_tick'],
                     entry['submit_tick'], entry['done_tick'], cmd['start_tick'], cmd['done_tick'],
                     f['done_tick'], r['worker_end'] * TICKS_PER_CYCLE)
            require(list(chain) == sorted(chain), 'Noncausal write chain')
            fragments.append(dict(case=target.name, task=r['task'], wave=r['wave'], logical=f['logical'],
                                  bytes=f['bytes'], node=f['node'], last_logical=addr,
                                  last_backend_request=entry['request'], gm_submit_tick=chain[1],
                                  gm_send_tick=chain[2], backend_attempt_tick=chain[3],
                                  backend_admitted_tick=chain[4], first_command_tick=chain[5],
                                  backend_done_tick=chain[6], gm_done_tick=chain[7]))
            boundaries.append((chain, f['node'], addr, entry['request']))
        require(cursor == r['output'] + r['bytes'], 'Incomplete GM write')
        chain, node, addr, request = max(boundaries, key=lambda x: x[0][-2])
        costs = {label: (end - start) / TICKS_PER_CYCLE
                 for label, start, end in zip(STAGES, chain, chain[1:])}
        require(round(sum(costs.values()), 3) == r['write_to_end'], 'Write interval does not close')
        summary.append(dict(case=target.name, task=r['task'], wave=r['wave'], last_node=node,
                            last_logical=addr, last_backend_request=request, fragments=len(boundaries),
                            write_request=r['write_request'], worker_end=r['worker_end'],
                            total_cycles=r['write_to_end'], **costs))
    contention = [dict(case=target.name, task=r['task'], wave=r['wave'], node=node,
                       read_bytes_with_first_command_during_write=reads[r['task'], node],
                       lm_weight_bytes_with_first_command_during_write=weight_reads[r['task'], node],
                       max_observed_read_depth=read_queue_depth[r['task'], node])
                  for r in jobs for node in range(4)]
    return summary, fragments, contention


def main():
    data = defaultdict(list)
    for policy in ('b4', 'b5', 'b6'):
        target = WORK / 'replays' / ('s1024-direct+page+dma+' + policy)
        observation = read(target / 'observation.json')
        source = Path(observation['original'])
        joined = sample_transport(target, logits(source, *read_case(source)))
        for name, records in zip(('lm_write', 'lm_write_fragments', 'lm_write_read_overlap'), joined):
            data[name].extend(records)
    for name, records in data.items():
        table(WORK / (name + '.csv'), records)


if __name__ == '__main__':
    main()
