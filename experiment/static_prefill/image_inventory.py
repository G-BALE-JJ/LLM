"""Read-only audit of 4 KiB interleaved HBM backing data, with optional restoration.

Never deletes, punches holes in or overwrites any file. The source output.bin
is the raw HBM image before the resident observation overlay, not the oracle.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import struct

from campaign import accepted, digest, read, write
from graph import require


def compare(path, kind):
    """Verify all bytes, including partial pages and zero node tails."""
    init = kind == 'init'
    source = path / ('program.bin' if init else 'output.bin')
    meta = read(path/'manifest.json')
    node_size = meta['config']['hbm_node_mib'] << 20
    with ExitStack() as stack:
        stream = stack.enter_context(source.open('rb'))
        count = struct.unpack('<4Q',stream.read(32))[3] if init else source.stat().st_size
        require(count <= node_size*4, 'Node overflow')
        files = [path/f'hbm_{kind}_node{w}.bin' for w in range(4)]
        nodes = [stack.enter_context(p.open('rb')) for p in files]
        hashes = [sha256() for _ in nodes]
        assembled = sha256()
        for first in range(0,count,4*1024*1024):
            n = min(count-first,4*1024*1024)
            buf = stream.read(n)
            require(len(buf)==n, f'Short image {source}')
            assembled.update(buf)
            for j, f in enumerate(nodes):
                chunk = b''.join(buf[p:p+4096] for p in range(j*4096,n,4*4096))
                require(f.read(len(chunk)) == chunk, f'Node mismatch {files[j]} {first}')
                hashes[j].update(chunk)
        records = []
        for p, f, h in zip(files, nodes, hashes, strict=True):
            st = p.stat()
            require(not p.is_symlink() and st.st_size == node_size, f'Unexpected file {p}')
            data_bytes = f.tell()
            while block := f.read(4 << 20):
                require(block.count(0) == len(block), f'Nonzero padding {p}')
                h.update(block)
            require(f.tell()==node_size,f'Short node {p}')
            records.append(dict(path=str(p), node_data_bytes=data_bytes, size=st.st_size,
                                allocated=st.st_blocks*512, links=st.st_nlink, inode=st.st_ino,
                                sha256=h.hexdigest()))
    return dict(source=str(source), offset=32 if init else 0, bytes=count,
                sha256=assembled.hexdigest(), nodes=records)


def inventory(work, out):
    out.mkdir(exist_ok=True,parents=True)
    for marker in sorted((work/'runs').glob('*/complete.json')):
        path = marker.parent
        info = out/(path.name+'.json')
        if info.exists():
            continue
        require(accepted(path), f'Unverified case {path.name}')
        record = {kind:compare(path,kind) for kind in ('init','out')}
        require(record['init']['bytes'] == record['out']['bytes'], 'Incomplete collected output')
        write(info, record)
        print(path.name, 'node images match', flush=True)


def restore(record, target):
    """Create only new files, using the verified source and zero tail."""
    target.mkdir(parents=True)
    for kind in ('init','out'):
        entry = record[kind]
        with ExitStack() as stack:
            source = stack.enter_context(Path(entry['source']).open('rb'))
            source.seek(entry['offset'])
            files = [target/f'hbm_{kind}_node{i}.bin' for i in range(4)]
            outputs = [stack.enter_context(p.open('xb')) for p in files]
            h = sha256()
            for addr in range(0,entry['bytes'],4096):
                data = source.read(min(4096,entry['bytes']-addr))
                h.update(data)
                f = outputs[(addr//4096)%4]
                if data.count(0) == len(data):
                    f.seek(len(data),1)
                else:
                    f.write(data)
            require(h.hexdigest() == entry['sha256'], 'Source checksum mismatch')
            for f, info in zip(outputs, entry['nodes'], strict=True):
                f.truncate(info['size'])
        for p, info in zip(files, entry['nodes'], strict=True):
            require(digest(p) == info['sha256'], f'Restored checksum mismatch {p}')
    print('Eight restored images verified', target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--restore', action='store_true', help='Read one inventory JSON and write a fresh directory')
    args = parser.parse_args()
    if args.restore:
        restore(read(args.source),args.target.resolve())
    else:
        inventory(args.source.resolve(),args.target.resolve())
