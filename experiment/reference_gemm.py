"""Independent Projection oracles with NumPy and optional SIMD execution."""
import ctypes
import fcntl
import hashlib
import subprocess

import numpy as np

from build import BUILD, ROOT

_lib = None


def operands(a, b):
    a = np.ascontiguousarray(np.asarray(a, dtype='f2'), dtype='f4')
    b = np.ascontiguousarray(np.asarray(b, dtype='f2'), dtype='f4')
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != b.shape[0]:
        raise ValueError('GEMM shape mismatch')
    return a, b


def projection_operands(a, b, initial, tile):
    a, b = operands(a, b)
    shape = (a.shape[0], b.shape[1])
    output = np.zeros(shape, dtype='f4') if initial is None else np.array(
        initial, dtype='f4', order='C', copy=True)
    if tile < 1 or output.shape != shape:
        raise ValueError('Invalid Projection K tile or initial C shape')
    return a, b, output


def projection_gemm(a, b, initial=None, tile=64):
    a, b, output = projection_operands(a, b, initial, tile)
    for start in range(0, a.shape[1], tile):
        even, odd = output, np.zeros_like(output)
        for k in range(start, min(start + tile, a.shape[1])):
            lane = odd if (k - start) % 2 else even
            np.add(lane, np.multiply(a[:, k, None], b[None, k, :]), out=lane)
        np.add(even, odd, out=output)
    return output


def _simd():
    global _lib
    if _lib is None:
        src = ROOT / 'experiment/reference_gemm.cpp'
        out = BUILD / 'libreference_gemm.so'
        sig = out.with_suffix('.sha256')
        flags = ['-O3', '-shared', '-fPIC', '-mavx2', '-mf16c', '-ffp-contract=off', '-fopenmp']
        digest = hashlib.sha256(src.read_bytes() + ' '.join(flags).encode()).hexdigest()
        BUILD.mkdir(parents=True, exist_ok=True)
        with (BUILD / '.reference.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not out.exists() or not sig.exists() or sig.read_text() != digest:
                temporary = out.with_suffix('.so.tmp')
                subprocess.run(['g++', *flags, str(src), '-o', str(temporary)], check=True)
                temporary.replace(out)
                sig.write_text(digest)
            _lib = ctypes.CDLL(str(out))
        _lib.legacy_gemm.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_int] * 3
        _lib.legacy_gemm.restype = None
        _lib.projection_gemm.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_int] * 4
        _lib.projection_gemm.restype = None
    return _lib


def projection_gemm_simd(a, b, initial=None, tile=64):
    a, b, output = projection_operands(a, b, initial, tile)
    _simd().projection_gemm(a.ctypes.data, b.ctypes.data, output.ctypes.data,
                            a.shape[0], a.shape[1], b.shape[1], tile)
    return output


def fp16_gemm(a, b, initial=None, tile=64):
    """Historical SIMD oracle for the legacy per-operation FP16 contract."""
    if initial is not None or tile != 64:
        raise ValueError('Legacy SIMD oracle requires zero initial and K tile 64')
    a, b = operands(a, b)
    output = np.empty((a.shape[0], b.shape[1]), dtype='f4')
    _simd().legacy_gemm(a.ctypes.data, b.ctypes.data, output.ctypes.data,
                        a.shape[0], a.shape[1], b.shape[1])
    return output.astype('f8')
