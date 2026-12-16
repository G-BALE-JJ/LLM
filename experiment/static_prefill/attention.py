"""Lower the final causal updates onto existing strided SFU/Copy descriptors."""
from collections import Counter
import re

import numpy as np

from graph import require


def tile_view(t, output):
    a, stride = (6, 14) if output else (4, 10)
    return t[a], t[7], t[8], t[stride], t[stride + 1]


def chains(graph, cfg):
    """Prove each Update -> head Copy -> matrix Copy chain and its exact readers."""
    st, tasks = graph.storage, graph.tasks
    d, rows, hidden = cfg['dim'], cfg['prompt'], cfg['hidden']
    require(d == 64 and hidden == cfg['heads'] * d and not cfg['decode'], 'Expected d64 Prefill')
    by_score = {}
    for i, t in enumerate(tasks):
        if t[3] == 4:
            by_score[st.name(t[4])] = i
    seen = set()
    for j, t in enumerate(tasks):
        if t[3] != 3 or not st.name(t[6]).endswith('.attention'):
            continue
        dest = st.find(t[6])
        tag = dest['name'].removesuffix('.attention')
        row, col = divmod(t[6] - dest['address'], 2 * hidden)
        head, rem = divmod(col, 2 * d)
        count = min(rows - row, 64)
        key = (tag, head, row)
        require(row % 64 == rem == 0 and key not in seen and head < cfg['heads']
                and tile_view(t, True)[1:] == (count, d, hidden * 2, 2), f'Bad final copy {j}')
        seen.add(key)
        head_name = f'{tag}.head{head}'
        joined = st.by_name[head_name]
        require(len(graph.inputs[j]) == 1 and
                tile_view(t, False) == (joined['address'] + row*d*2, count, d, d*2, 2),
                f'Bad join source {j}')
        first, slot = graph.inputs[j][0]
        p = tasks[first]
        require(p[3] == 3 and tile_view(p, True) == tile_view(t, False) and
                graph.users[first, slot] == {j} and len(graph.inputs[first]) == 1,
                f'Unexpected head Copy readers {first}')
        update, slot = graph.inputs[first][0]
        u = tasks[update]
        base = f'{head_name}.q{row}.k{row//64}'
        soft = tasks[by_score[base + '.score']]
        require(u[3] == 2 and u[16] == 3 and u[1] == soft[1] and
                soft[21] + 1 == soft[22] and soft[25] == row and
                st.name(u[6]) == base + '.out' and st.name(u[4]) == base + '.old' and
                st.name(u[5]) == base + '.pv' and tile_view(u, True) == tile_view(p, False)
                and graph.users[update, slot] == {first}, f'Not the final online update {update}')
        require(graph.users[j, 0] and all(tasks[i][3] == 1 and st.name(tasks[i][6]) == tag + '.wo'
                                        for i in graph.users[j, 0]), f'Unexpected Wo readers at {j}')
        yield dict(layer=int(tag.split('.l')[-1]), row=row, head=head, rows=count, width=d,
                   update=update, first=first, second=j, final=t[6], stride=t[14],
                   online=u[6], joined=p[6], readers=sorted(graph.users[j, 0]))
    require(len(seen) == cfg['layers'] * cfg['heads'] * ((rows + 63)//64),
            'Missing Attention output tiles')


def lower(graph, cfg, mode):
    """Use the existing mapping of the first copy, or eliminate both copies."""
    tasks = graph.tasks
    tiles = list(chains(graph, cfg))
    removed, aliases = set(), {}
    workers = Counter()
    for tile in tiles:
        first, second = tile['first'], tile['second']
        u, p, t = (tasks[tile[k]] for k in ('update', 'first', 'second'))
        if mode == 'spread':
            t[1] = p[1]
        elif mode == 'owner':
            p[1] = t[1] = u[1]
        elif mode in ('inline', 'single'):
            removed.add(second)
            if mode == 'inline':
                removed.add(first)
            # Keep logical checks and their original golden addresses. Only
            # actual observed views are redirected, never data for execution.
            intermediate = [(p[6], tile['row'])]
            if mode == 'inline':
                intermediate.append((u[6], 0))
            for addr, row in intermediate:
                alias = dict(address=t[6] - row*t[14], rs=t[14], cs=t[15])
                name = graph.storage.name(addr)
                require(aliases.setdefault(name, alias) == alias, f'Inconsistent alias {name}')
            writer = u if mode == 'inline' else p
            writer[6], writer[14], writer[15] = t[6], t[14], t[15]
        elif mode != 'original':
            raise ValueError(mode)
        final = u if mode == 'inline' else p if mode == 'single' else t
        workers[(tile['layer'], final[1])] += 1
    return tiles, removed, aliases, {f'{l}.{w}': n for (l, w), n in sorted(workers.items())}


def oracle_tiles(path, tiles):
    """Compare both original intermediate outputs with the independent final oracle."""
    data = np.memmap(path, dtype='u1', mode='r')
    for tile in tiles:
        shape = (tile['rows'], tile['width'])
        def view(key, stride):
            return np.ndarray(shape, dtype='<u2', buffer=data, offset=tile[key], strides=(stride, 2))
        target = view('final', tile['stride'])
        for key in ('online', 'joined'):
            require(np.array_equal(target, view(key, shape[1] * 2)),
                    f'Original oracle outputs differ for {tile}')


def update_assignments(manifest, tasks, storage):
    """Older frozen manifests describe pre-affinity workers. Resolve actual ownership."""
    records = []
    for t in tasks:
        if t[3] != 4 or t[21]:
            continue
        match = re.fullmatch(r'prefill\.l(\d+)\.head(\d+)\.q(\d+)\.k0\.score', storage.name(t[4]))
        require(match, 'Missing Attention job label')
        layer, head, row = map(int, match.groups())
        records.append(dict(phase=0, layer=layer, head=head, query_begin=row, worker=t[1], manager=t[1]//4))
    require(len(records) == len(manifest['attention']), 'Attention job count changed')
    manifest['attention'] = records
