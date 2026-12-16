"""Task mapping and scheduling across the existing workers and TUs."""
from bisect import bisect_right
from collections import defaultdict
from itertools import groupby


def partition_n(columns, workers, mapping='parallel_n_prefetch', tu_limit=64):
    if columns <= 0 or workers <= 0 or not 1 <= tu_limit <= 64:
        raise ValueError('positive dimensions and TU limit 1..64 required')
    if mapping not in ('serial_n','parallel_n','parallel_n_prefetch'):
        raise ValueError('unknown Decode mapping')
    tiles=(columns+63)//64
    per_worker=1 if mapping=='serial_n' else min(tu_limit,max(1,(tiles+workers-1)//workers))
    width=64*per_worker
    return [(job%workers,start,min(width,columns-start))
            for job,start in enumerate(range(0,columns,width))]


def split_n(tasks, workers):
    result=[]
    for _, wave in groupby(tasks,key=lambda t:t[0]):
        group=list(wave)
        eligible=(len(group)*2<=workers and any(t[7]>1 for t in group) and
                  all(t[2]==0 and t[3]==1 and t[16]==0 and not t[31] for t in group) and
                  sorted(t[1] for t in group)==list(range(len(group))) and
                  len({(t[5],t[8],t[9],t[12],t[13]) for t in group})==1)
        if not eligible:
            result.extend(group)
            continue
        tiles=(group[0][8]+63)//64
        stripes=min(workers//len(group),tiles)
        width=64*((tiles+stripes-1)//stripes)
        for old in group:
            for stripe,col in enumerate(range(0,old[8],width)):
                t=old.copy()
                t[1]=old[1]+stripe*len(group)
                t[5]+=col*t[13]
                t[6]+=col*t[15]
                t[8]=min(width,old[8]-col)
                result.append(t)
    return result


def spread_vectors(replay):
    """Distribute independent Norm and RoPE work across the existing workers."""
    assert replay.workers == 16
    next_worker = defaultdict(int)
    moved = 0
    for task in replay.tasks:
        if task[2] != 0 or task[3] != 2 or task[16] not in (1, 2):
            continue
        # Carry the assignment across waves so both worker halves receive work.
        key = task[16], task[8], task[9]
        worker = next_worker[key] % replay.workers
        next_worker[key] += 1
        moved += int(worker != task[1])
        task[1] = worker
    replay.config.update(prefill_vector_spread=True, prefill_vector_moved_tasks=moved)


def tile_ffn_producers(replay, width):
    """Tile Gate, Up and SwiGLU in N while preserving full K and FP16 boundaries."""
    assert width in (256, 512, 1024)
    checks = sorted(replay.checks, key=lambda check: check[1].address)
    addresses = [tensor.address for _, tensor in checks]
    tensor_addresses = {name: tensor.address for name, tensor in checks}

    def output_name(task):
        return checks[bisect_right(addresses, task[6]) - 1][0]

    tasks = replay.tasks
    tiled = []
    index = 0
    while index < len(tasks):
        task = tasks[index]
        name = output_name(task)
        if task[2] != 0 or not name.endswith('.gate'):
            tiled.append(task)
            index += 1
            continue

        prefix = name[:-4]
        stages = {prefix + name: [] for name in ('gate', 'up', 'swiglu')}
        end = index
        while end < len(tasks):
            stage = stages.get(output_name(tasks[end]))
            if stage is None:
                break
            stage.append(tasks[end])
            end += 1
        gate, up, swiglu = stages.values()
        stripe_width = gate[0][8]
        prompt = replay.config['prompt']
        if (prompt % 64 or stripe_width % width or
                any(task[7] != 64 or task[8] != stripe_width for task in gate + up)):
            tiled.extend(tasks[index:end])
            index = end
            continue

        producer_count = (prompt // 64) * (8192 // stripe_width)
        assert len(gate) == len(up) == producer_count
        assert len(swiglu) == prompt
        gate_base, up_base, swi_base = (tensor_addresses[name] for name in stages)
        # Interleave N chunks across stripes before issuing same-worker SwiGLU.
        rows_per_request = min(64, 8192 // width)
        for offset in range(0, stripe_width, width):
            for original in gate + up:
                task = original.copy()
                task[5] += offset * task[13]
                task[6] += offset * task[15]
                task[8] = width
                tiled.append(task)
            for original in gate:
                row, col = divmod(original[6] - gate_base, original[14])
                col = col // 2 + offset
                for row_offset in range(0, 64, rows_per_request):
                    current_row = row + row_offset
                    task = swiglu[0].copy()
                    task[1], task[7], task[8] = original[1], rows_per_request, width
                    task[4] = gate_base + current_row * task[10] + col * task[11]
                    task[5] = up_base + current_row * task[12] + col * task[13]
                    task[6] = swi_base + current_row * task[14] + col * task[15]
                    tiled.append(task)
        index = end

    replay.tasks = tiled
    replay.config.update(ffn_producer_tile_n=width,
                         ffn_producer_owner='same worker as Gate/Up N stripe',
                         ffn_full_k_preserved=True)
