"""Static Gate/Up output packing with the same original logical oracle."""
from collections import Counter

import numpy as np

from graph import require


def pack_producers(tasks, st, cfg):
    if cfg['prompt'] % 64 or cfg['intermediate'] != 8192:
        return []
    layouts = []
    stride = cfg['intermediate'] * 2
    for name, s in st.by_name.items():
        if not name.startswith('prefill.') or not name.endswith(('.gate', '.up')):
            continue
        require(s['rs'] == stride and s['rows'] == cfg['prompt'], 'Unsupported Gate/Up layout')
        start = s['address']
        end = start + s['rows'] * stride
        counts = Counter()
        for t in tasks:
            for fld in (4, 5, 6):
                if not start <= t[fld] < end:
                    continue
                row, col = divmod(t[fld] - start, stride)
                require(col % 1024 == 0 and t[8] == 512 and t[2*fld+2] == stride,
                        'Misaligned Gate/Up tile')
                if fld == 6:
                    require(t[3] == 1 and t[7] == 64 and row%64 == 0, 'Invalid producer')
                else:
                    require(t[3] == 2 and t[16] == 6 and t[7] == 16 and row%16 == 0, 'Invalid consumer')
                counts[fld == 6] += 1
                t[fld] = start + (row // 64)*64*stride + col*64 + row%64*1024
                t[2*fld+2] = 1024
        tiles = cfg['prompt']//64*16
        require(counts == {True: tiles, False: 4*tiles}, 'Incomplete packing')
        layouts.append((start, s['rows'], stride, 'ffn'))
        s.update(rows=s['rows']*16, cols=512, rs=1024)
    require(len(layouts) == cfg['layers'] * 2, 'Missing Gate/Up matrices')
    cfg['ffn_packed_512'] = True
    return sorted(layouts)


def packed_oracle(src, out, layouts):
    """Write only a fresh oracle. Zero-initialized HBM is invariant under packing."""
    with (src / 'golden.bin').open('rb') as old, (out / 'golden.bin').open('xb') as dst, \
            (src / 'program.bin').open('rb') as program:
        for start, rows, stride, kind in sorted(layouts):
            while old.tell() < start:
                n = min(start-old.tell(), 4 << 20)
                block = old.read(n)
                require(len(block) == n, 'Short oracle')
                dst.write(block)
            size = rows*stride
            program.seek(32+start)
            zero = program.read(size)
            require(len(zero) == size and not zero.strip(b'\0'), 'Nonzero initial output')
            require(old.tell() == start, 'Overlapping matrices')
            if kind == 'ffn':
                shape, axis = (rows//64, 64, 16, 512), 1
            elif kind == 'q':
                shape, axis = (rows, stride//128, 64), 0
            else:
                raise ValueError(kind)
            data = np.frombuffer(old.read(size), dtype='<u2').reshape(shape)
            packed = data.swapaxes(axis, axis+1).copy()
            dst.write(packed)
            require(np.array_equal(packed.swapaxes(axis, axis+1), data), 'Packed oracle does not invert')
        while block := old.read(4 << 20):
            dst.write(block)
