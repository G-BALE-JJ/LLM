#!/usr/bin/env bash
# Zero-delay differential simulation of the 72-entry, 4-segment, 4 KiB netlist.
set -euo pipefail
out=$(realpath "${1:?specify the output of replay_pipeline.sh}")
liberty=$(realpath "${2:?specify the mapping Liberty file}")
cd "$(dirname "$0")"
stream=0
direct=0
case ${3:-pipeline} in
    pipeline) interval=8; split=0 ;;
    split) interval=1; split=1 ;;
    stream) interval=1; split=1; stream=1 ;;
    direct) interval=1; split=1; stream=1; direct=1 ;;
    *) echo "Expected pipeline, split, stream or direct" >&2; exit 2 ;;
esac
mapped=$out/synth/d72-s4-p4096/mapped.v
dest=$out/net
mkdir -p "$dest"
yosys -p "read_liberty -ignore_miss_func -ignore_miss_dir \"$liberty\"; write_verilog -noattr \"$dest/cells.v\"" > "$dest/cells.log"
# Split vector aliases so Verilator sees the individual, acyclic bit paths.
yosys -p "read_verilog \"$dest/cells.v\" \"$mapped\"; hierarchy -top ltcm_manager; proc; flatten; splitnets; opt_clean -purge; check -assert; write_verilog -noattr \"$dest/flat.v\"" > "$dest/flatten.log"
verilator --cc --exe --top-module ltcm_manager --output-split 8000 --Mdir "$dest" \
    -CFLAGS "-DTEST_DIRECT=$direct -DTEST_STREAM=$stream -DTEST_INTERVAL=$interval -DTEST_SPLIT=$split -DTEST_SLOTS=72 -DTEST_SEGMENTS=4 -DTEST_PAGE_BYTES=4096" \
    "$dest/flat.v" "$PWD/test_ltcm_manager.cc"
make -C "$dest" -f Vltcm_manager.mk -j8 OPT_FAST=-O1
"$dest/Vltcm_manager" "$dest/raw"
sort -s -n -k1,1 "$dest/raw" > "$dest/events.txt"
cmp "$dest/events.txt" "$out/rtl-4096/d72-seg4/events.txt"
echo 'Gate events match RTL'
