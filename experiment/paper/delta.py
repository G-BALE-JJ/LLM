"""Lossless page streams for a frozen Wave program and volatile HBM output."""
import hashlib
import os
import struct
import zlib

from .registry import digest


PAGE = 4096
HEADER = struct.Struct('<QI')
CHUNK = 4 << 20


def pack(base, target, delta, *, max_output_bytes=None):
    """Compare all logical bytes and seal exact input/output hashes."""
    before, after = hashlib.sha256(), hashlib.sha256()
    changed = offset = 0
    with base.open('rb') as x, target.open('rb') as y, delta.open('xb') as o:
        compressor = zlib.compressobj(level=6)
        def write_block(data):
            if max_output_bytes is not None and o.tell()+len(data)>max_output_bytes:
                raise ValueError('HBM page archive exceeds the available case budget')
            o.write(data)
        while left := x.read(CHUNK):
            right = y.read(len(left))
            if len(right) != len(left):
                raise ValueError('Delta target length differs')
            before.update(left)
            after.update(right)
            if left != right:
                for i in range(0, len(left), PAGE):
                    data = right[i:i + PAGE]
                    if left[i:i + PAGE] != data:
                        write_block(compressor.compress(HEADER.pack(offset+i, len(data)) + data))
                        changed += 1
            offset += len(left)
        if y.read(1):
            raise ValueError('Delta target length differs')
        write_block(compressor.flush())
    return dict(base_sha256=before.hexdigest(), target_sha256=after.hexdigest(),
                delta_sha256=digest(delta), bytes=offset, changed_pages=changed)


def pages(delta, size):
    with delta.open('rb') as stream:
        decoder = zlib.decompressobj()
        buf = b''
        previous = -1
        while block := stream.read(1 << 16):
            if decoder.eof:
                raise ValueError('Extra compressed data')
            buf += decoder.decompress(block)
            while len(buf) >= HEADER.size:
                offset, n = HEADER.unpack_from(buf)
                if offset <= previous or offset % PAGE or n != min(PAGE, size-offset) or not n:
                    raise ValueError('Invalid page extent')
                if len(buf) < HEADER.size + n:
                    break
                data = buf[HEADER.size:HEADER.size + n]
                buf = buf[HEADER.size + n:]
                previous = offset
                yield offset, data
        if not decoder.eof or decoder.unused_data or buf:
            raise ValueError('Truncated or extra page stream data')


def materialize(base, delta, output, expected):
    with base.open('rb') as src, output.open('xb') as out:
        while block := src.read(CHUNK):
            if block.strip(b'\0'):
                out.write(block)
            else:
                out.seek(len(block), os.SEEK_CUR)
        size = src.tell()
        out.truncate(size)
        for offset, data in pages(delta, size):
            out.seek(offset)
            out.write(data)
    if digest(output) != expected:
        raise ValueError('Restored image SHA-256 mismatch')


def verify(base, target, delta, meta):
    """Verify the complete reversible delta without materializing a second image."""
    if digest(delta) != meta['delta_sha256']:
        raise ValueError('Stored delta SHA-256 mismatch')
    iterator = iter(pages(delta, meta['bytes']))
    patch = next(iterator, None)
    total = count = 0
    before, after = hashlib.sha256(), hashlib.sha256()
    with base.open('rb') as x, target.open('rb') as y:
        while left := x.read(CHUNK):
            right = y.read(len(left))
            before.update(left)
            after.update(right)
            reconstructed = bytearray(left)
            while patch and patch[0] < total + len(left):
                index = patch[0]-total
                reconstructed[index:index+len(patch[1])] = patch[1]
                count += 1
                patch = next(iterator, None)
            if reconstructed != right:
                raise ValueError('Lossless HBM reconstruction differs')
            total += len(left)
        if y.read(1) or patch or total != meta['bytes'] or count != meta['changed_pages']:
            raise ValueError('Unexpected node image extent or page count')
    if before.hexdigest() != meta['base_sha256'] or after.hexdigest() != meta['target_sha256']:
        raise ValueError('Lossless node SHA-256 verification failed')
