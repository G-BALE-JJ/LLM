"""Build and verify the independent single-worker LTCM controller."""
import argparse
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
DEFAULT_GEOMETRIES = [(64, 4), (64, 8)]


def geometry(value):
    entries, segments = map(int, value.split(':'))
    if (entries, segments) != (72, 4) and (entries not in (64, 96) or segments not in (2, 4, 8)):
        raise argparse.ArgumentTypeError('expected 72:4 or 64/96 entries with 2/4/8 segments')
    return entries, segments


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verilator', default='verilator')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--geometry', type=geometry, action='append')
    parser.add_argument('--page-bytes', type=int, choices=(2048, 4096), default=4096)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--pipeline', action='store_true')
    modes.add_argument('--split', action='store_true')
    modes.add_argument('--stream', action='store_true')
    modes.add_argument('--direct', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for entries, segments in args.geometry or DEFAULT_GEOMETRIES:
        name = f'd{entries}-seg{segments}' if args.geometry else f'seg{segments}'
        directory = (args.out / name).resolve()
        directory.mkdir(exist_ok=True)
        with (directory / 'build.log').open('w') as log:
            commands = (
                [args.verilator, '--cc', '--exe', '--top-module', 'ltcm_manager', '--unroll-count', str(entries),
                 f'-GPIPELINE={4 if args.direct else 3 if args.stream else 2 if args.split else int(args.pipeline)}', f'-GSEGMENTS={segments}', f'-GSLOTS={entries}', f'-GPAGE_BYTES={args.page_bytes}',
                 '--Mdir', str(directory), '-CFLAGS',
                 f'-DTEST_DIRECT={int(args.direct)} -DTEST_STREAM={int(args.direct or args.stream)} -DTEST_SPLIT={int(args.direct or args.stream or args.split)} -DTEST_INTERVAL={8 if args.pipeline else 1} -DTEST_SEGMENTS={segments} -DTEST_SLOTS={entries} -DTEST_PAGE_BYTES={args.page_bytes}',
                 str(HERE / 'ltcm_manager.sv'), str(HERE / 'test_ltcm_manager.cc')],
                ['make', '-C', str(directory), '-f', 'Vltcm_manager.mk', '-j4'],
            )
            for command in commands:
                subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
        events = directory / 'events.txt'
        result = subprocess.check_output([directory / 'Vltcm_manager', events], text=True)
        rows = events.read_text().splitlines(keepends=True)
        events.write_text(''.join(sorted(rows, key=lambda row: int(row.split(' ', 1)[0]))))
        (directory / 'timing.txt').write_text(result)
        print(result, end='', flush=True)


if __name__ == '__main__':
    main()
