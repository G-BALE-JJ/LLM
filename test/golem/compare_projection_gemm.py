#!/usr/bin/env python3
"""Compare actual TileMC descriptor GEMM and Hybrid projection TU events."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess

ROOT = Path(__file__).resolve().parents[2]
UNIT = ROOT / 'test/golem/unit'
CASES = ((3, 3), (17, 17), (64, 64), (128, 128), (64, 3))
ROWS = 64
TUS = 2
SST = Path('/local/sstcore')
HYBRID_WIDTH = 64
CXX = ('g++', '-std=c++17', '-O1', '-shared', '-fPIC', '-Wno-deprecated-declarations',
       f'-I{SST / "include"}')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_fixture(src, sources, out, log, flags=(), library=None):
    link = [f'-L{library}', f'-Wl,-rpath,{library}', '-lgolem'] if library else []
    with log.open('x') as stream:
        subprocess.run([*CXX, *flags, f'-I{src}', *map(str, sources), *link, '-o', str(out)],
                       stdout=stream, stderr=subprocess.STDOUT, check=True)


def parse_records(log, ks):
    text = log.read_text()
    mv = [tuple(int(v, 16 if i == 6 else 10) for i, v in enumerate(row))
          for row in re.findall(r'\[MV\] panel=(\d+) tu=(\d+) row=(\d+) k=(\d+) '
                                r'packets=(\d+) cycles=(\d+) fp32=([a-f0-9]{8})', text)]
    final = [tuple(int(v, 10 if i == 0 else 16) for i, v in enumerate(row))
             for row in re.findall(r'\[FINAL\] index=(\d+) bits=([a-f0-9]{8}) fp16=([a-f0-9]{4})', text)]
    outputs = ROWS * TUS
    if len(mv) != len(ks)*outputs or len(final) != outputs or len({row[:3] for row in mv}) != len(mv):
        raise AssertionError(f'Missing or duplicate GEMM outputs in {log}')
    for panel, tu, row, k, packets, cycles, _ in mv:
        if not (k == ks[panel] and packets == (k + 1)//2 and cycles == packets + 4
                and 0 <= tu < TUS and 0 <= row < ROWS):
            raise AssertionError(f'Invalid launch/completion record in {log}')
    for idx, fp32, _ in final:
        if next(v for panel, tu, row, *_, v in mv if (panel, tu*ROWS+row) == (1, idx)) != fp32:
            raise AssertionError(f'Writeback does not match final TU completion in {log}')
    return sorted(mv), sorted(final)


def exercise(folder, libs, config, mode, ks):
    case = folder / f'{mode}_k{ks[0]}_{ks[1]}'
    case.mkdir()
    env = dict(os.environ, ALIGN_K=str(ks[0]), ALIGN_LAST_K=str(ks[1]),
               ALIGN_HYBRID=str(int(mode.startswith('hybrid'))),
               HYBRID_HOST_FP16_SIMD=str(int(mode == 'hybrid_simd')))
    with (case/'sst.log').open('x') as log:
        subprocess.run([str(SST/'bin/sst'), '--no-env-config', '--lib-path=' + ':'.join(map(str, libs)),
                        str(config)], cwd=case, env=env, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=60)
    records = parse_records(case/'sst.log', ks)
    if mode in ('reference', 'native') and ks[0] == ks[1]:
        data = (case/'fusion_c_core0.bin').read_bytes()
        size = ROWS * TUS * 4
        if len(data) != 16+size:
            raise AssertionError(f'Missing native TE fusion tile in {case}')
        _, width, *bits = struct.unpack(f'<QQ{ROWS*TUS}I', data)
        if width != size or bits != [row[1] for row in records[1]]:
            raise AssertionError(f'Native TE fusion writeback differs in {case}')
    return records


def ieee_fp16(bits):
    value, = struct.unpack('<f', struct.pack('<I', bits))
    return int.from_bytes(struct.pack('<e', value), 'little')


def compare_writeback(reference, current, ks, mode):
    if reference[0] != current[0]:
        first = next((a, b) for a, b in zip(reference[0], current[0]) if a != b)
        raise AssertionError(f'{mode} MV differs for K panels {ks}: {first}')
    differences = []
    for (idx, raw, base_half), (other, actual, llm_half) in zip(reference[1], current[1], strict=True):
        expected = ieee_fp16(raw)
        if (idx, raw, expected) != (other, actual, llm_half):
            raise AssertionError(f'{mode} final FP32/IEEE FP16 differs for K panels {ks}, index {idx}')
        if base_half != llm_half:
            differences.append(dict(index=idx, fp32=f'0x{raw:08x}',
                                    base_fp16=f'0x{base_half:04x}', llm_fp16=f'0x{llm_half:04x}'))
    # The unmodified base helper flushes the FP32 exponent -25 unconditionally.
    expected_diffs = ([(126, '0x33002000', '0x0000', '0x0001'),
                       (127, '0xb3002000', '0x8000', '0x8001')] if ks == (3, 3) else [])
    if differences and [tuple(d.values()) for d in differences] != expected_diffs:
        raise AssertionError(f'Unexpected base FP16 encoder differences for K panels {ks}: {differences}')
    return differences


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--llm-build', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    base = args.reference.resolve()
    llm = args.llm_build.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True)
    ref_lib = out/'reference'
    llm_fixture = out/'fixture'
    ref_lib.mkdir()
    llm_fixture.mkdir()
    ref_registration = ref_lib/'elements.cpp'
    ref_registration.write_text(
        '#include <sst/elements/golem/tileengine/tileEngine.h>\n'
        'using namespace SST::Golem;\n'
        '#include <sst/elements/golem/tileunit/tileUnitArray.h>\n')
    (ref_lib/'sst_config.h').write_text('// Isolated SST element fixture build.\n')
    ref_golem = base/'src/sst/elements/golem'
    compile_fixture(base/'src', [ref_registration, ref_golem/'globalmemory/globalmemory.cc',
                    ref_golem/'requestscheduler/requestscheduler.cc'],
                    ref_lib/'libgolem.so', out/'reference_build.log', (f'-I{ref_lib}',))
    driver = UNIT/'projection_gemm_driver.cpp'
    compile_fixture(base/'src', [driver], ref_lib/'libgemmalign.so', out/'reference_fixture_build.log',
                    ('-DTILEMC_REFERENCE',), library=ref_lib)
    compile_fixture(ROOT/'src', [driver], llm_fixture/'libgemmalign.so',
                    out/'llm_fixture_build.log', library=llm)
    cfg = out/'config.py'
    cfg.write_text("""import os
import sst
sst.setProgramOption('timebase', '1ps')
c = sst.Component('gemm', 'gemmalign.Driver')
hybrid = int(os.environ['ALIGN_HYBRID'])
k = int(os.environ['ALIGN_K'])
last = int(os.environ['ALIGN_LAST_K'])
c.addParams({'k': os.environ['ALIGN_K'], 'last_k': os.environ['ALIGN_LAST_K'],
             'hybrid': hybrid})
a = c.setSubComponent('array', 'gemmalign.ObservedArray')
a.addParams({'verbose': 0, 'clock': '1GHz', 'numTileUnits': 64 if hybrid else 2,
             'tuKCapacity': 64 if hybrid else k if k == last else 128,
             'cusPerTileUnit': 64, 'inputOperandSize': 4, 'outputOperandSize': 4,
             'modeledComputeCycles': 64})
t = c.setSubComponent('engine', 'golem.TileEngineLocal')
t.addParams({'verbose': 0, 'dtype_is_float': 1, 'output_mode': 'fusion',
             'fusion_dump_enable': 1, 'fusion_dump_dir': '.',
             'c_buffer_bytes': 4096, 'window_k_tiles': 1})
c.setSubComponent('memory', 'llmnative.Memory')
c.setSubComponent('scheduler', 'llmnative.Scheduler')
""")
    tests = []
    for ks in CASES:
        ref = exercise(out, [ref_lib], cfg, 'reference', ks)
        modes = ('native', 'hybrid_scalar', 'hybrid_simd') if max(ks) <= HYBRID_WIDTH else ('native',)
        for mode in modes:
            current = exercise(out, [llm_fixture, llm], cfg, mode, ks)
            differences = compare_writeback(ref, current, ks, mode)
        tests.append(dict(k_panels=ks, completion_cycles=[(k+1)//2+4 for k in ks], checked=modes,
                          native_events=len(ref[0])//ROWS, fp32_results=len(ref[0]),
                          fp16_results=len(ref[1]), base_fp16_encoder_differences=differences,
                          transport='native_descriptor_te' if ks[0] == ks[1] else 'direct_packed_tu'))
        print(f'PASS K panels {ks} with {", ".join(modes)}', flush=True)
    sha = {str(p): digest(p) for p in (driver, UNIT/'native_engine_fixture.h', cfg, ref_registration,
           ref_lib/'libgolem.so', ref_lib/'libgemmalign.so', llm/'libgolem.so', llm_fixture/'libgemmalign.so')}
    result = dict(
        reference_head=subprocess.check_output(['git', '-C', str(base), 'rev-parse', 'HEAD'], text=True).strip(),
        llm_head=subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip(),
        sha256=sha, unit='cycles', sst_ticks_per_cycle=1000, cases=tests)
    (out/'comparison.json').write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
