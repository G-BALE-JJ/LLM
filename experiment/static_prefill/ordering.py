"""Static permutations and tile mappings. No dispatch-time decisions."""
from collections import defaultdict

from graph import require


def stripe_projections(tasks, st, cfg):
    """Issue Q,K,V for four KV heads at a time, retaining whole K reductions.

    Only split aligned, full-width triples. The producer's A and all of its
    old consumers retain their physical views. Projected N ranges partition
    the original output and packed weight columns exactly.
    """
    groups = defaultdict(list)
    for i, t in enumerate(tasks):
        name = st.name(t[6])
        tag, _, role = name.rpartition('.')
        if role in ('q', 'k', 'v') and name.startswith('prefill.') and t[3] == 1:
            groups[tag].append(i)
    replacements = {}
    for tag, positions in groups.items():
        items = [tasks[i] for i in positions]
        expected = {'q':cfg['hidden'], 'k':cfg['kv_heads']*cfg['dim'], 'v':cfg['kv_heads']*cfg['dim']}
        if cfg['kv_heads'] < 8 or not all(
                t[7] == 64 and t[8] == expected[st.name(t[6]).split('.')[-1]] and t[8] % 128 == 0
                and t[9] == cfg['hidden'] and t[12] == 2 and t[13] == t[9]*2
                and t[15] == 2 and t[16] == 0 and t[38] == 1 and not t[31] for t in items):
            continue
        require(positions == list(range(positions[0],positions[-1]+1)), 'Interleaved source projections')
        require(len(items) == 3*cfg['workers'], 'Incomplete QKV wave')
        for i, t in zip(positions,items,strict=True):
            parts = []
            for half in range(2):
                v = t.copy()
                v[8] //= 2
                v[5] += half*v[8]*t[13]
                v[6] += half*v[8]*t[15]
                parts.append(v)
            replacements[i] = parts
    result, original = [], []
    for i,t in enumerate(tasks):
        for v in replacements.get(i, (t,)):
            result.append(v)
            original.append(i)
    return result, original


def permutations(graph, ids, cfg, flags):
    """Reorder independent tasks in their original phase before adding lane edges."""
    st = graph.storage
    tasks = graph.tasks
    groups = defaultdict(list)
    priority = {}
    for pos, i in enumerate(ids):
        t = tasks[i]
        name = st.name(t[6])
        tag, _, role = name.rpartition('.')
        if 'last' in flags and name == 'prefill.finalnorm':
            rows = st.find(t[6])
            offset = (t[6] - rows['address']) // rows['rs']
            # Preserve the entire per-row reduction, including a short last band.
            groups[tag, role].append(pos)
            priority[i] = (offset + t[7] != rows['rows'],)
        if 'norm' in flags and role in ('rms1', 'rms2'):
            # Complete one 64-row input band before rotating to the next one.
            # This only affects workers owning multiple independent row bands.
            row = (t[6] - st.find(t[6])['address']) // t[14]
            groups[tag, role].append(pos)
            priority[i] = (row // 64, row % 64)
        if 'rope' in flags or 'qkv' in flags:
            if role in ('qr', 'kr'):
                row, col = divmod(t[6] - st.find(t[6])['address'], t[14])
                head = col // (cfg['dim'] * 2)
                group = head // (cfg['heads']//cfg['kv_heads']) if role == 'qr' else head
                key = (tag, 'rope')
                rank = (group, 3 if role == 'qr' else 4, row, head)
            elif role in ('K', 'V'):
                layer, head, _ = name.split('.')
                row = (t[6] - st.find(t[6])['address']) // t[14]
                key = ('prefill.' + layer, 'rope')
                rank = (int(head[1:]), 5, row, role)
            elif t[3] == 8:
                key = (f'prefill.l{t[20]}', 'rope')
                rank = (t[21], 6)
            elif 'qkv' in flags and role in ('q', 'k', 'v'):
                row, col = divmod(t[6] - st.find(t[6])['address'], t[14])
                # A projection may serve multiple heads: schedule it by its
                # first consumer. Keep the existing full-K GEMM and A reuse.
                width = cfg['hidden']//cfg['kv_heads'] if role == 'q' else cfg['dim']
                key = (tag, 'rope')
                rank = (col // (width * 2), ('q', 'k', 'v').index(role), row, col)
            else:
                continue
            groups[key].append(pos)
            priority[i] = rank
        if 'upfirst' in flags and role in ('gate', 'up') and t[7:9] == [64, 512]:
            # Only exchange the order within a pair. Do not cross a K window
            # or split the full-K accumulation. All cohort peers move together.
            groups[tag, 'ffn', t[1]].append(pos)
    old = ids.copy()
    for key, places in groups.items():
        selected = [ids[p] for p in places]
        if key[1] == 'ffn':
            require(len(selected) % 2 == 0, 'Incomplete Gate/Up')
            for p in range(0, len(selected), 2):
                a, b = selected[p:p+2]
                require(st.name(tasks[a][6]).endswith('.gate') and st.name(tasks[b][6]).endswith('.up')
                        and graph.users[a, 0] == graph.users[b, 0], 'Non-paired FFN outputs')
                selected[p:p+2] = [b, a]
        else:
            selected.sort(key=lambda i: priority[i])
        for p, i in zip(places, selected, strict=True):
            ids[p] = i
    return sum(i != j for i, j in zip(ids, old, strict=True))


def balance_logits(tasks, st, cfg):
    """Redistribute whole N tiles across existing tasks without altering argmax order."""
    jobs = [t for t in tasks if st.name(t[6]) == 'prefill.logits']
    workers = cfg['workers']
    ntiles, tail = divmod(cfg['vocab'], 64)
    require(not tail and len(jobs) == workers * 2 and workers*64 < ntiles <= workers*128,
            'LM mapping requires two complete worker waves')
    weight = st.by_name['lm_head']['address']
    output = st.by_name['prefill.logits']['address']
    cursor = 0
    for i, t in enumerate(jobs):
        require(t[1] == i % workers and t[31] == 5 and t[38] == 1 and t[7] == 1 and
                t[9] == cfg['hidden'] and t[13] == t[9]*2 and t[15] == 2, 'Unexpected LM job')
        # Retain the full first wave, balance all remaining tiles.
        n = 64 if i < workers else ntiles//workers - 64 + int(t[1] < ntiles % workers)
        require(1 <= n <= 64, 'Invalid LM TU count')
        t[5] = weight + cursor * t[13]
        t[6] = output + cursor * t[15]
        t[8] = 64*n
        cursor += t[8]
    require(cursor == cfg['vocab'], 'Incomplete LM coverage')


def ffn_placement(graph, flags, *, keep_pairs=None):
    """Cap only same-owner A-window plans. Leave multi-reader/partial tiles unchanged."""
    if keep_pairs is not None:
        require(1 <= keep_pairs <= 16 and not flags, 'Use a single, explicit Gate/Up pair budget')
    elif not flags.intersection(('ffn', 'cap7', 'role', 'rolepair', 'limit', 'budget')):
        return set()
    omit = set()
    tasks = graph.tasks
    members = {(t[5], t[1]) for t in tasks if t[3] == 1 and t[16] == 0 and
               t[38] and not t[31] and t[7:10] == [64, 512, 2048]}
    for reader, t in enumerate(tasks):
        if t[3] != 1 or t[7:10] != [64, 2048, 8192] or not graph.storage.name(t[6]).endswith('.down'):
            continue
        pieces = graph.inputs[reader]
        if len(pieces) != 64 or any(graph.users[j, s] != {reader} or tasks[j][1] != t[1]
                                    or tasks[j][3] != 2 or tasks[j][16] != 6
                                    or tasks[j][7:9] != [16, 512] for j, s in pieces):
            continue
        cap = keep_pairs if keep_pairs is not None else (7 if flags.intersection(('cap7', 'limit', 'budget')) else 9)
        for j, _ in pieces:
            p = tasks[j]
            col = (p[6] - t[4]) % p[14]
            pair, rem = divmod(col, 512 * 2)
            require(rem == 0 and 0 <= pair < 16 and len(graph.inputs[j]) == 2, 'Invalid FFN column')
            for i, _ in graph.inputs[j]:
                prod = tasks[i]
                role = graph.storage.name(prod[6]).split('.')[-1]
                require(role in ('gate', 'up') and prod[1] == t[1] and prod[7:9] == [64, 512],
                        'Unexpected FFN owner')
                # At the second window boundary, leaders hold two extra
                # 4 x 8 KiB B cohorts. One 64 x 512 FP16 tile costs 16 pages.
                leader = t[1] % 2 == 0 and (prod[5], t[1]+1) in members
                if pair >= cap - int(leader and 'budget' in flags) or (leader and pair == 4 and (
                        'rolepair' in flags or ('role' in flags and role == 'gate'))):
                    omit.add(i)
    return omit


def redundant_input_replicas(graph):
    """A full-K retained A already serves consecutive Gate/Up readers.

    With two Down owners the 1 MiB peer activation and the leader cohort
    coincide with this scratch. Avoid a second speculative RMS2 replica.
    Keep the original HBM output and all consumers' ordinary demand reads.
    """
    result = set()
    for (i, slot), (name, view) in graph.outputs.items():
        if not name.endswith('.rms2') or view[2] != 2048:
            continue
        by_owner = defaultdict(list)
        for j in sorted(graph.users[i,slot]):
            t = graph.tasks[j]
            by_owner[t[1]].append(t)
        if len(by_owner) != 2:
            continue
        if all(len(jobs) == 16 and all(t[3] == 1 and t[16] == 0 and t[7:10] == [64,512,2048]
               and t[4] == jobs[0][4] and t[10:12] == jobs[0][10:12] for t in jobs)
               for jobs in by_owner.values()):
            result.add(i)
    return result
