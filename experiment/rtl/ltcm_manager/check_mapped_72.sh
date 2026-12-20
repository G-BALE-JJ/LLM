#!/usr/bin/env bash
# Zero-delay differential simulation. Defaults: 72 entries, 4 segments, 4 KiB.
set -euo pipefail
out=$(realpath "${1:?specify the output of replay_ltcm_mode.sh}")
liberty=$(realpath "${2:?specify the mapping Liberty file}")
cd "$(dirname "$0")"
stream=0
direct=0
case ${3:-stream} in
    legacy) interval=1; split=0 ;;
    fixed) interval=8; split=0 ;;
    split) interval=1; split=1 ;;
    stream) interval=1; split=1; stream=1 ;;
    direct) interval=1; split=1; stream=1; direct=1 ;;
    *) echo "Expected legacy, fixed, split, stream or direct" >&2; exit 2 ;;
esac
entries=${4:-72}
segments=${5:-4}
mapped=$out/synth/d$entries-s$segments-p4096/mapped.v
dest=$out/net
mkdir -p "$dest"
yosys -p "read_liberty -ignore_miss_func -ignore_miss_dir \"$liberty\"; write_verilog -noattr \"$dest/cells.v\"" > "$dest/cells.log"
# Split vector aliases so Verilator sees the individual, acyclic bit paths.
yosys -p "read_verilog \"$dest/cells.v\" \"$mapped\"; hierarchy -top ltcm_manager; proc; flatten; splitnets; opt_clean -purge; check -assert; write_verilog -noattr \"$dest/flat.v\"" > "$dest/flatten.log"
verilator --cc --exe --top-module ltcm_manager --output-split 8000 --Mdir "$dest" \
    -CFLAGS "-DTEST_SINGLE_PAGE_COMMIT=${SINGLE_PAGE_COMMIT:-$direct} -DTEST_STREAM=$stream -DTEST_INTERVAL=$interval -DTEST_SPLIT=$split -DTEST_SLOTS=$entries -DTEST_SEGMENTS=$segments -DTEST_PAGE_BYTES=4096" \
    "$dest/flat.v" "$PWD/test_ltcm_manager.cc"
make -C "$dest" ${VERILATOR_ROOT:+VERILATOR_ROOT="$VERILATOR_ROOT"} -f Vltcm_manager.mk -j8 OPT_FAST=-O1
"$dest/Vltcm_manager" "$dest/raw"
sort -s -n -k1,1 "$dest/raw" > "$dest/events.txt"
cmp "$dest/events.txt" "$out/rtl-4096/d$entries-seg$segments/events.txt"
echo 'Gate events match RTL'
