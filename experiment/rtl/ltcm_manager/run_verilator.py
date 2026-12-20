"""Build and verify the independent single-worker LTCM controller."""
import argparse
import os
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
    parser.add_argument('--verilator-root', default=os.environ.get('VERILATOR_ROOT'),
                        help='Verilator installation root, for packaged tools outside /usr')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--geometry', type=geometry, action='append')
    parser.add_argument('--page-bytes', type=int, choices=(2048, 4096), default=4096)
    parser.add_argument('--trace', action='store_true', help='enable VCD output')
    parser.add_argument('--mode', choices=('legacy', 'fixed', 'split', 'stream', 'direct'), default='stream')
    parser.add_argument('--single-page-commit', type=int, choices=(0, 1),
                        help='Early commit for a standalone single-page CHECK')
    args = parser.parse_args()
    commit = int(args.mode == 'direct') if args.single_page_commit is None else args.single_page_commit
    if commit and args.mode in ('legacy', 'fixed'):
        parser.error('Early commit requires split or stream scheduling')
    args.out.mkdir(parents=True, exist_ok=True)
    for entries, segments in args.geometry or DEFAULT_GEOMETRIES:
        name = f'd{entries}-seg{segments}' if args.geometry else f'seg{segments}'
        directory = (args.out / name).resolve()
        directory.mkdir(exist_ok=True)
        with (directory / 'build.log').open('w') as log:
            verilator_command = [args.verilator, '--cc', '--exe', '--top-module', 'ltcm_manager', '--unroll-count', str(entries),
                 f'-GLTCM_MODE={"legacy fixed split stream direct".split().index(args.mode)}', f"-GSINGLE_PAGE_COMMIT=1'b{commit}", f'-GSEGMENTS={segments}', f'-GSLOTS={entries}', f'-GPAGE_BYTES={args.page_bytes}',
                 *(('--trace',) if args.trace else ()),
                 '--Mdir', str(directory), '-CFLAGS',
                 f'-DTEST_SINGLE_PAGE_COMMIT={commit} -DTEST_STREAM={int(args.mode in ("stream", "direct"))} -DTEST_SPLIT={int(args.mode in ("split", "stream", "direct"))} -DTEST_INTERVAL={8 if args.mode == "fixed" else 1} -DTEST_SEGMENTS={segments} -DTEST_SLOTS={entries} -DTEST_PAGE_BYTES={args.page_bytes}' + (' -DTEST_VCD=1' if args.trace else ''),
                 str(HERE / 'ltcm_manager.sv'), str(HERE / 'test_ltcm_manager.cc')]
            make = ['make', '-C', str(directory), '-f', 'Vltcm_manager.mk', '-j4']
            if args.verilator_root:
                make.append(f'VERILATOR_ROOT={Path(args.verilator_root).resolve()}')
            for command in (verilator_command, make):
                subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
        events = directory / 'events.txt'
        waveform = directory / 'ltcm_manager.vcd'
        run_args = [directory / 'Vltcm_manager', events]
        if args.trace:
            run_args.append(waveform)
        result = subprocess.check_output(run_args, text=True)
        rows = events.read_text().splitlines(keepends=True)
        rows.sort(key=lambda row: (int(row.split(' ', 1)[0]),
                                   0 if row.split(' ', 2)[1] == 'free' else 1))
        events.write_text(''.join(rows))
        (directory / 'timing.txt').write_text(result)
        print(result, end='', flush=True)


if __name__ == '__main__':
    main()
