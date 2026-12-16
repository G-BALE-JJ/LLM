"""Auditable Prefill dependencies, independent of the serialized lane order."""
from bisect import bisect_right
from collections import Counter, defaultdict
import gzip
import json
import re
import struct

from dataflow_plan import memory_views


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_tasks(path):
    with path.open('rb') as stream:
        magic, workers, count, size = struct.unpack('<4Q', stream.read(32))
        require(magic == 0x4859425249443031, 'Bad program header')
        stream.seek(size, 1)
        tasks = [list(t) for t in struct.iter_unpack('<40Q', stream.read())]
    require(len(tasks) == count, 'Incorrect task image size')
    return (magic, workers, count, size), tasks


def words(path):
    return (n for n, in struct.iter_unpack('<Q', path.read_bytes()))


def take(data):
    return [next(data) for _ in range(next(data))]


def schedule(path):
    data = words(path / 'schedule.bin')
    deps = [take(data) for _ in range(next(data))]
    require(next(data, None) is None, 'Trailing dependencies')
    return deps


def lanes(t):
    # Mirrors the selected Prefill policy: concurrent deep Attention and FFN.
    if t[3] == 1:
        return ('te',)
    if t[3] in (2, 4):
        return ('sfu',)
    return ('te', 'sfu')


class Storage:
    """Only support views that can be proven to stay inside a single tensor."""
    def __init__(self, checks):
        self.items = sorted(checks, key=lambda s: s['address'])
        self.bases = [s['address'] for s in self.items]
        self.by_name = {s['name']: s for s in checks}
        require(len(self.by_name) == len(self.items), 'Duplicate tensor name')
        end = 0
        for s in self.items:
            require(s['address'] >= end and s['rs'] == s['cols'] * s['elem']
                    and s['cs'] == s['elem'], f'Invalid physical layout {s}')
            end = s['address'] + s['rows'] * s['rs']
        self.end = end

    def find(self, addr):
        pos = bisect_right(self.bases, addr) - 1
        s = self.items[pos]
        require(pos >= 0 and addr < s['address'] + s['rows'] * s['rs'],
                f'Unknown tensor address {addr}')
        return s

    def name(self, addr):
        return self.find(addr)['name'] if addr else ''

    def rectangle(self, view):
        a, r, c, rs, cs, elem = view
        s = self.find(a)
        if rs == elem and cs != elem:
            r, c, rs, cs = c, r, cs, rs
        y, x = divmod(a - s['address'], s['rs'])
        require(elem == s['elem'] == cs and x % elem == 0 and min(r, c) > 0 and
                (r == 1 or rs == s['rs']) and y + r <= s['rows'] and x + c * elem <= s['rs'],
                f'Out-of-bounds or unsupported view {view} in {s["name"]}')
        return s['name'], (y, y + r, x, x + c * elem)


def intersection(a, b):
    return (max(0, min(a[1], b[1]) - max(a[0], b[0]))
            * max(0, min(a[3], b[3]) - max(a[2], b[2])))


class Dependencies:
    """Construct RAW/WAR/WAW and online-state edges *before* adding lane order.

    Pure Prefill uses single-assignment rectangles. Repeated writes are
    represented explicitly, and disallowed in the optimized layouts.
    """
    def __init__(self, tasks, storage, workers):
        self.tasks = tasks
        self.storage = storage
        self.users = defaultdict(set)
        self.inputs = defaultdict(list)
        self.outputs = {}
        self.edges = [defaultdict(set) for _ in tasks]
        self.workers = workers
        writers, readers = defaultdict(list), defaultdict(list)
        state, commits = {}, set()
        self.views = [memory_views(t) for t in tasks]
        for i, (t, (rr, ww)) in enumerate(zip(tasks, self.views, strict=True)):
            require(not t[2] and 0 <= t[1] < workers and t[3] in (1, 2, 3, 4, 5, 6, 8, 9),
                    f'Unsupported task {i}')
            if t[3] == 4:
                tile, total, job, key_begin, q = t[21:26]
                require(0 <= tile < total and key_begin == tile * 64 and total == 1 + q // 64,
                        f'Invalid causal tile {i}')
                if job in state:
                    prior, worker, n, last = state[job]
                    require(worker == t[1] and n == tile and total == last, f'Online state order {job}')
                    self.edges[i][prior].add('state')
                else:
                    require(tile == 0, f'Missing state initialization {job}')
                state[job] = (i, t[1], tile + 1, total)
            if t[3] == 8:
                key = tuple(t[20:22])
                require(key not in commits and t[16] == 0, f'Duplicate KV commit {key}')
                commits.add(key)
                for addr, role in zip(t[4:6], 'KV', strict=True):
                    s = storage.find(addr)
                    require(s['name'] == f'l{key[0]}.h{key[1]}.{role}' and s['address'] == addr
                            and s['rows'] == t[9] and t[7] <= t[9], f'KV bounds {i}')
            if t[3] == 5:
                # Dynamic token indexing is confined to this read-only table.
                table = storage.find(t[5])
                require(table['name'] == 'embedding' and table['address'] == t[5] and
                        table['rows'] == t[9] and table['cols'] == t[8], 'Bad embedding table')
            for v in rr:
                key, rect = storage.rectangle(v)
                for writer, slot, prev in writers[key]:
                    if intersection(rect, prev):
                        self.edges[i][writer].add('RAW')
                        if t[3] == 8:
                            self.edges[i][writer].add('KV_commit')
                        self.users[writer, slot].add(i)
                        self.inputs[i].append((writer, slot))
                readers[key].append((i, rect))
            for slot, v in enumerate(ww):
                key, rect = storage.rectangle(v)
                for writer, _, prev in writers[key]:
                    if intersection(rect, prev):
                        self.edges[i][writer].add('WAW')
                for reader, prev in readers[key]:
                    if reader != i and intersection(rect, prev):
                        self.edges[i][reader].add('WAR')
                self.outputs[i, slot] = (key, v)
                writers[key].append((i, slot, rect))
        require(all(n == last for _, _, n, last in state.values()), 'Incomplete online recurrence')
        self.commits = len(commits)
        self.jobs = len(state)
        self.writers = writers
        self.readers = readers

    def check_coverage(self, config, aliases):
        require(self.commits == config['layers'] * config['kv_heads'], 'Missing KV commit')
        require(self.jobs == config['heads'] * config['layers'] * ((config['prompt'] + 63) // 64),
                'Missing online update')
        # Inputs are immutable. Every computed tensor must have one write per
        # element, including unused rows of Final Norm. KV padding stays intact.
        for s in self.storage.items:
            name = s['name']
            kv = bool(re.fullmatch(r'l\d+\.h\d+\.[KV]', name))
            computed = name.startswith('prefill.') and not name.endswith(('.zero', '.rope_table'))
            if name in aliases:
                require(name not in self.writers or not self.writers[name], f'Live alias writer {name}')
                require(not self.readers[name], f'Live alias reader {name}')
                continue
            if not (computed or kv):
                require(not self.writers.get(name), f'Immutable tensor modified: {name}')
                continue
            limit = config['prompt'] if kv else s['rows']
            covered = 0
            for i, slot, rect in self.writers.get(name, []):
                require(rect[1] <= limit, f'KV capacity write {i}')
                covered += (rect[1] - rect[0]) * (rect[3] - rect[2])
            require(covered == limit * s['rs'], f'Incomplete output {name}: {covered}')
        for i, row in enumerate(self.edges):
            for j, reasons in row.items():
                require(j < i and not reasons.intersection(('WAW', 'WAR')),
                        f'Unexpected overwrite or read before definition {j}->{i}: {reasons}')

    def add_lanes(self):
        last = {}
        for i, t in enumerate(self.tasks):
            for lane in lanes(t):
                key = (t[1], lane)
                if key in last:
                    self.edges[i][last[key]].add(lane)
                last[key] = i

    def check_schedule(self, path):
        deps = schedule(path)
        require(len(deps) == len(self.tasks), 'Schedule length mismatch')
        for i, (edges, row) in enumerate(zip(self.edges, deps, strict=True)):
            # Online state can be ordered transitively by intervening SFU tasks.
            expected = {j for j, reasons in edges.items() if reasons != {'state'}}
            require(row == sorted(expected), f'Schedule mismatch at {i}: {expected ^ set(row)}')
            for j, reasons in edges.items():
                if 'state' in reasons:
                    cursor = i
                    while cursor > j:
                        cursor = next((p for p, r in self.edges[cursor].items() if 'sfu' in r), -1)
                    require(cursor == j, f'Missing state fence {j}->{i}')
        return deps

    def check_residency(self, path):
        records = words(path / 'residency.bin')
        consumers = words(path / 'ltcm_objects.bin')
        count = next(records)
        require((next(consumers), next(consumers)) == (1, count), 'Object count mismatch')
        resident = set()
        for _ in range(count):
            i, local, last = next(records), next(records), next(records)
            v = tuple(next(records) for _ in range(6))
            slot = self.views[i][1].index(v)
            users = take(consumers)
            require(local == 0 and users and users == sorted(self.users[i, slot]) and last == max(users)
                    and (i, slot) not in resident and all(self.tasks[j][1] == self.tasks[i][1] for j in users),
                    f'Invalid readers or physical ownership at {i}')
            resident.add((i, slot))
        require(next(records, None) is None and next(consumers, None) is None, 'Trailing resident records')
        return resident

    def check_tiles(self, path, deps):
        data = words(path / 'ltcm_gemm_input_tiles.bin')
        require(next(data) == 2, 'Expected Norm tile plan')
        tiled = set()
        for _ in range(next(data)):
            reader, nbar, ntiles = next(data), next(data), next(data)
            t = self.tasks[reader]
            require(reader not in tiled and ntiles == (t[9] + 63) // 64, 'Invalid tile count')
            tiled.add(reader)
            barriers = {next(data) for _ in range(nbar)}
            a = self.views[reader][0][0]
            name, rect = self.storage.rectangle(a)
            writers = [(i, other) for i, _, other in self.writers[name] if intersection(rect, other)]
            writer_ids = {i for i, _ in writers}
            require(writer_ids and writer_ids <= set(deps[reader]) and
                    (set(deps[reader]) - writer_ids) <= barriers, f'Missing launch fence {reader}')
            for i in writer_ids:
                p = self.tasks[i]
                if p[3] not in (2, 3) or (p[1] == t[1] and p[3] != 2):
                    require(i in barriers, f'Producer needs the same lane: {i}->{reader}')
                else:
                    require(set(deps[i]) - writer_ids <= barriers, f'Missing producer fence {reader}')
            for k in range(ntiles):
                tile = (rect[0], rect[1], rect[2] + 128*k, min(rect[3], rect[2] + 128*(k+1)))
                expected = {i for i, other in writers if intersection(tile, other)}
                actual = take(data)
                require(expected and len(expected) == len(actual) and set(actual) == expected,
                        f'Incomplete K-tile producers for {reader}, tile {k}')
        for i in take(data):
            t = self.tasks[i]
            require(t[3] == 2 and t[16] == 2 and t[8] == 2048, 'Invalid Norm streaming task')
        require(next(data, None) is None, 'Trailing tile metadata')
        for i, t in enumerate(self.tasks):
            if t[3] == 1 and self.storage.name(t[6]).endswith('.wo'):
                require(i in tiled, f'Missing Wo tile plan {i}')
        return len(tiled)

    def check_exchanges(self, path):
        """All local and remote consumers must see their full intersection."""
        data = words(path / 'ltcm_prefill_exchanges.bin')
        require(next(data) == 1, 'Exchange file version')
        count = next(data)
        seen = set()
        for _ in range(count):
            i = next(data)
            view = tuple(next(data) for _ in range(6))
            kv, n = next(data), next(data)
            require(i not in seen and self.views[i][1] == [view] and n > 0, 'Invalid exchange producer')
            seen.add(i)
            name, area = self.storage.rectangle(view)
            require(bool(kv) == bool(re.fullmatch(r'l\d+\.h\d+\.[KV]', name)), 'KV HBM persistence')
            by_worker = defaultdict(list)
            for j in sorted(self.users[i, 0]):
                if self.tasks[j][3] != 8:
                    by_worker[self.tasks[j][1]].append(j)
            for _ in range(n):
                w, y0, y1, x0, x1 = [next(data) for _ in range(5)]
                ids = take(data)
                require(ids and ids == by_worker.pop(w, []) and 0 <= y0 < y1 <= view[1]
                        and 0 <= x0 < x1 <= view[2], f'Remote reader mismatch {i}, {w}')
                replica = (area[0]+y0, area[0]+y1, area[2]+x0*view[5], area[2]+x1*view[5])
                for j in ids:
                    for v in self.views[j][0]:
                        other, access = self.storage.rectangle(v)
                        if name == other:
                            require(intersection(area,access) == intersection(replica,access),
                                    f'Incomplete exchange view {i}->{j}')
            require(not by_worker, 'Missing destination')
        require(next(data,None) is None, 'Trailing exchange metadata')
        return count

    def down_plans(self, path, deps):
        """Show the mandatory footprint independently of optional occupancies.

        The actual admit/borrow/claim decision remains in LTCM. Check that
        waiting for an external TE producer never requires a later Down.
        """
        if not (path/'ltcm_peer_activations.bin').exists():
            return []
        data = words(path/'ltcm_peer_activations.bin')
        require(next(data) == 2, 'Unsupported activation plan')
        plans = []
        for _ in range(next(data)):
            consumers, producers = take(data), take(data)
            require(len(consumers) in (1, 2) and len(producers) == len(set(producers)) == 64,
                    'Invalid Down input partition')
            first = self.tasks[consumers[0]]
            owners = {self.tasks[i][1] for i in consumers}
            require(len(owners) == len(consumers), 'Duplicate Down owner')
            pieces = defaultdict(list)
            for j in producers:
                p = self.tasks[j]
                row, col = divmod(p[6]-first[4],first[10])
                require(p[3] == 2 and p[16] == 6 and p[1] in owners and p[7:9] == [16,512]
                        and p[14:16] == first[10:12] and self.users[j,0] == set(consumers)
                        and 0 <= row < 64 and row % 16 == 0 and 0 <= col < 16384 and col%1024 == 0,
                        f'Invalid A producer {j}')
                pieces[col//4096].append((row, col, j))
            require(len({(r,c) for part in pieces.values() for r,c,_ in part}) == 64,
                    'Overlapping A writes')
            external = sorted({p for j in [*producers, *consumers] for p in deps[j]} - set(producers))
            require(max([*external, *producers]) < min(consumers), 'Down prerequisite cycle')
            for i in consumers:
                t = self.tasks[i]
                require(t[3] == 1 and t[16] == 0 and t[7] == 64 and t[9] == 8192 and
                        t[4] == first[4] and t[10:12] == first[10:12] and t[8] % 64 == 0,
                        'Unsupported Down layout')
                # Only a single owner uses the deferred-C window protocol.
                windowed = len(consumers) == 1
                private = 65536 if windowed else 0
                c = (t[8]//64*64*256-private) if windowed else min(4,t[8]//64)*64*256
                a = 262144 if windowed else 1048576
                # Upper bound for the existing four shared slots on leaders.
                cohort = 32768 if t[1]%2 == 0 else 0
                components = [a,32768,c,cohort,4096]
                entries = sum(bool(n) for n in components)
                require(0 < c and sum(components) <= 2097152 and entries <= 72,
                        'Required Down footprint exceeds the physical budget')
                plans.append(dict(id=f'down.{i}',worker=t[1],producer=sorted(producers),
                                  role='Down A and workspace',readers=[i],trigger=external,
                                  bytes=sum(components),layout=self.views[i][0][0],min_dma_pages=1,
                                  first_A_bytes=a,B_bytes=32768,cohort_upper_bytes=cohort,
                                  protected_C_bytes=c if windowed else 0,private_C_bytes=private,
                                  workspace_C_bytes=c,entries_including_demand=entries,
                                  pages_including_demand=sum(components)//4096,
                                  pieces=[[j for _,_,j in sorted(pieces[k])] for k in range(4)],
                                  admission='protect_then_claim' if windowed else 'peer_group',
                                  fallback='HBM_before_admission_then_wait_for_mandatory_scratch',
                                  reuse_after_ack='last_read_of_current_window' if windowed else None,
                                  second_A_optional=windowed,
                                  release_after_ack=[i]))
        require(next(data,None) is None,'Trailing Down metadata')
        return plans

    def export(self, path):
        self.add_lanes()
        deps = self.check_schedule(path)
        resident = self.check_residency(path)
        tiles = self.check_tiles(path, deps)
        exchanges = self.check_exchanges(path)
        down = self.down_plans(path, deps)
        reasons = Counter()
        chains, previous = [], {}
        query_versions = defaultdict(list)
        with gzip.open(path / 'edges.csv.gz', 'xt', compresslevel=3) as edges, \
                gzip.open(path / 'objects.jsonl.gz', 'xt', compresslevel=3) as objects:
            edges.write('source,target,reasons\n')
            for obj in down:
                objects.write(json.dumps(obj, separators=(',',':')) + '\n')
            for name, s in self.storage.by_name.items():
                if self.writers.get(name):
                    continue
                users = sorted({i for i,_ in self.readers.get(name,[])})
                if name == 'embedding':
                    users = [i for i,t in enumerate(self.tasks) if t[3] == 5]
                if not users:
                    continue
                obj = dict(id='input.'+name,worker='HBM',role=name,bytes=s['rows']*s['rs'],
                           layout=s,producer='initial',readers=users,trigger=[],reuse_after_ack=None,
                           admission='immutable',fallback='demand_read')
                objects.write(json.dumps(obj, separators=(',',':')) + '\n')
            for i, t in enumerate(self.tasks):
                for j, kinds in sorted(self.edges[i].items()):
                    reasons.update(kinds)
                    edges.write(f'{j},{i},{"|".join(sorted(kinds))}\n')
                if t[3] == 1 and t[16] in (1, 2):
                    w = t[1]
                    if t[16] == 1:
                        query = self.views[i][0][0]
                        name = self.storage.name(query[0])
                        version = tuple(sorted(j for j,slot in self.inputs[i]
                                               if self.outputs[j,slot][0] == name))
                        require(version and all(j < i for j in version), 'Missing Q version')
                        query_versions[w,query,version].append(i)
                    prior = previous.get(w)
                    if prior is None or prior[-1] not in deps[i]:
                        prior = []
                        chains.append(prior)
                        previous[w] = prior
                    old = prior[-1] if prior else None
                    if old is not None:
                        require('te' in self.edges[i][old], 'Private B must be serial on its owner')
                        edges.write(f'{old},{i},B_reuse_candidate\n')
                    prior.append(i)
                    # Scratch may be overwritten only after all prior ACKs.
                    # Never make a retained-content or physical binding claim.
                    obj = dict(id=f'b.{w}.{i}', worker=w, role='private_B', bytes=32768,
                               layout=dict(slots=4, slot_bytes=8192), producer=i, readers=[i],
                               trigger=deps[i], reuse_after_ack=old, content_valid=False,
                               admission='required', fallback='wait_for_allocator', bound=False)
                    objects.write(json.dumps(obj, separators=(',', ':')) + '\n')
            for number, ((w,query,version), users) in enumerate(query_versions.items()):
                obj = dict(id=f'Q.{number}',worker=w,role='Q_view',layout=query,
                           bytes=query[1]*query[2]*query[5],producer=version,readers=users,
                           trigger=version,reuse_after_ack=None,admission='read_only_view',
                           fallback='normal_operand_read',retained=False)
                objects.write(json.dumps(obj, separators=(',',':')) + '\n')
            for (i, slot), (name, v) in self.outputs.items():
                users = sorted(self.users[i, slot])
                optional = (i, slot) in resident
                obj = dict(id=f'out.{i}.{slot}', worker=self.tasks[i][1], role=name,
                           bytes=v[1]*v[2]*v[5], layout=v, producer=i, readers=users,
                           trigger=deps[i], reuse_after_ack=None,
                           admission='local_candidate' if optional else 'logical_output',
                           fallback='write_HBM', release_after_ack=users or [i])
                objects.write(json.dumps(obj, separators=(',', ':')) + '\n')
        return dict(tasks=len(self.tasks), edges=sum(map(len, deps)), reasons=dict(reasons),
                    outputs=len(self.outputs), local_candidates=len(resident), gemm_readers=tiles,
                    exchange_producers=exchanges,
                    down_readers=len(down),query_versions=len(query_versions),
                    max_down_plan_pages=max((d['pages_including_demand'] for d in down),default=0),
                    kv_commits=self.commits, online_jobs=self.jobs, private_B_chains=len(chains),
                    private_B_tasks=sum(map(len, chains)), private_B_runtime_binding=False,
                    remote_reader_edges=sum(self.tasks[i][1] != self.tasks[j][1]
                                            for (i, _), users in self.users.items() for j in users))
