"""Check actual ACK fences against the independent per-object reader lists."""
from collections import Counter, defaultdict
import csv

from graph import require, take, words


def readers(path):
    records = words(path/'residency.bin')
    objects = words(path/'ltcm_objects.bin')
    count = next(records)
    require((next(objects), next(objects)) == (1, count), 'Resident file count')
    out = {}
    for _ in range(count):
        task, _, _, addr, rows, cols, _, _, elem = [next(records) for _ in range(9)]
        users = take(objects)
        require((task, addr) not in out and users and users == sorted(set(users)), 'Malformed local readers')
        out[task, addr] = users, rows*cols*elem
    require(next(records, None) is None and next(objects, None) is None, 'Trailing object data')
    return out


def remote(path, tasks):
    data = words(path/'ltcm_prefill_exchanges.bin')
    require(next(data) == 1, 'Unknown exchange version')
    out = defaultdict(dict)
    for _ in range(next(data)):
        producer, _, rows, cols, _, _, elem, _ = [next(data) for _ in range(8)]
        for _ in range(next(data)):
            worker, r0, r1, c0, c1 = [next(data) for _ in range(5)]
            users = take(data)
            require(worker not in out[producer] and users and users == sorted(set(users))
                    and r0 < r1 <= rows and c0 < c1 <= cols, 'Invalid remote layout')
            # The producer Worker keeps its whole local output. Only other
            # Workers receive cropped replicas (loadPrefillExchanges).
            size = rows*cols*elem if tasks[producer][1] == worker else (r1-r0)*(c1-c0)*elem
            out[producer][worker] = users, size
    require(next(data, None) is None, 'Trailing remote readers')
    return out


def fences(path, tasks, timing, entries=72):
    slot_bits=(entries-1).bit_length()
    generation_bits=63-21-slot_bits
    local = readers(path)
    destinations = remote(path, tasks)
    observed = set()
    stats = Counter()
    def retire(i):
        return timing[i]['retire_cycle']
    with (path/'trace.csv.admission.csv').open() as f:
        for r in csv.DictReader(f):
            if r['event'] != 'reader_close':
                continue
            key = (int(r['object_task']), int(r['object_address']))
            users, size = local[key]
            last, close = int(r['task']), int(r['cycle'])
            handle, w = int(r['handles']), int(r['worker'])
            require(key not in observed and last in users and tasks[key[0]][1] == w
                    and all(tasks[j][1] == w for j in users) and handle >> 63
                    and (handle >> 21 & ((1 << slot_bits)-1)) < entries
                    and (handle >> (21+slot_bits) & ((1 << generation_bits)-1)) > 0,
                    f'Invalid local handle/owner {key}')
            require(retire(last) == max(map(retire, users)) == close, f'Premature local close {key}')
            observed.add(key)
            stats['local_ack_objects'] += 1
            stats['local_ack_bytes'] += size
            stats['local_multi_reader_objects'] += int(len(users)>1)
            stats['nonmaximum_id_closes'] += int(last != max(users))
            stats['cross_lane_readers'] += int(len({tasks[j][3] == 1 for j in users}) > 1)
    with (path/'trace.csv.ltcm.csv.exchanges.csv').open() as f:
        for r in csv.DictReader(f):
            if r['state'] != 'ltcm':
                continue
            producer = int(r['producer'])
            dest = destinations[producer]
            users = [j for worker, (ids, _) in dest.items() for j in ids]
            require(len(dest) == int(r['destinations']) and users
                    and all(tasks[j][1] == worker for worker, (ids, _) in dest.items() for j in ids)
                    and 0 < int(r['grant_cycle']) <= int(r['publish_cycle']) <= retire(producer)
                    and max(map(retire, users)) == int(r['close_cycle']), f'Bad exchange close {producer}')
            stats['exchange_ack_objects'] += 1
            stats['exchange_payload_bytes'] += int(r['payload_bytes'])
    with (path/'trace.csv.ltcm.csv.deferred.csv').open() as f:
        for r in csv.DictReader(f):
            if r['grant_cycle'] == '0':
                continue
            producer, w = int(r['producer']), int(r['worker'])
            ids, size = destinations[producer][w]
            grant, publish, close = (int(r[k]) for k in ('grant_cycle', 'publish_cycle', 'close_cycle'))
            require(all(tasks[j][1] == w for j in ids) and size == int(r['bytes']) and
                    max(map(retire, ids)) == close and grant <= publish <= close,
                    f'Deferred replica close {producer}, {w}')
            stats['deferred_ack_objects'] += 1
            stats['deferred_available_reader_count'] += int(r['available'])
            stats['deferred_unused_bytes'] += size * (not int(r['available']))
    return stats


def verify_wo(path, tasks, storage, timing):
    """Check concrete K=0 visibility before issue, plus every tile before retirement."""
    data = words(path/'ltcm_gemm_input_tiles.bin')
    require(next(data) == 2, 'Unexpected tile plan')
    result = Counter()
    for _ in range(next(data)):
        reader, nb, nk = next(data), next(data), next(data)
        barriers = [next(data) for _ in range(nb)]
        producers = [take(data) for _ in range(nk)]
        if not storage.name(tasks[reader][6]).endswith('.wo'):
            continue
        launch = timing[reader]['dispatch_cycle']
        finish = timing[reader]['retire_cycle']
        ready = [max(timing[i]['retire_cycle'] for i in ids) for ids in producers]
        require(max([ready[0], *[timing[i]['retire_cycle'] for i in barriers]]) <= launch
                and max(ready) <= finish, f'Wo visibility mismatch {reader}')
        result['wo_tiles'] += nk
        result['wo_started_before_all_inputs'] += int(max(ready) > launch)
    require(result['wo_tiles'] > 0, 'No Wo checks')
    return result
