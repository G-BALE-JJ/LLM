#!/usr/bin/env bash
# Usage: bash replay_ltcm_mode.sh OUTPUT_DIR [ENTRIES SEGMENTS PAGE_BYTES [legacy|fixed|split|stream|direct]]
# Run from the LLM workspace after building the project's Merlin dependency.
set -euo pipefail
out=$(realpath -m "${1:?specify output directory}")
entries=${2:-72}
segments=${3:-4}
page=${4:-4096}
mode=${5:-stream}
export LTCM_TEST_RTL_STREAM=0
export LTCM_TEST_RTL_DIRECT=0
case "$mode" in
    legacy) export LTCM_TEST_LTCM_MODE_FIXED_INTERVAL=0 LTCM_TEST_RTL_SPLIT=0 ;;
    fixed) export LTCM_TEST_LTCM_MODE_FIXED_INTERVAL=1 LTCM_TEST_RTL_SPLIT=0 ;;
    split) export LTCM_TEST_LTCM_MODE_FIXED_INTERVAL=0 LTCM_TEST_RTL_SPLIT=1 ;;
    stream) export LTCM_TEST_LTCM_MODE_FIXED_INTERVAL=0 LTCM_TEST_RTL_SPLIT=0 LTCM_TEST_RTL_STREAM=1 ;;
    direct) export LTCM_TEST_LTCM_MODE_FIXED_INTERVAL=0 LTCM_TEST_RTL_SPLIT=0 LTCM_TEST_RTL_DIRECT=1 ;;
    *) echo "Expected legacy, fixed, split, stream or direct" >&2; exit 2 ;;
esac
commit=${SINGLE_PAGE_COMMIT:-$LTCM_TEST_RTL_DIRECT}
export LTCM_TEST_SINGLE_PAGE_COMMIT=$commit
cd "$(dirname "$0")"
root=$(realpath ../../..)
merlin=$root/build/hybrid-elements/src/sst/elements/merlin/.libs
mkdir -p "$out"
python3 run_verilator.py --geometry "$entries:$segments" --page-bytes "$page" \
    --mode "$mode" --single-page-commit "$commit" --out "$out/rtl-$page"
dir=$out/rtl-$page/d$entries-seg$segments
export HYBRID_BUILD_DIRECTORY=$out/build
python3 ../../build.py
g++ -std=c++17 -O1 -shared -fPIC -Wno-deprecated-declarations \
    -I/local/sstcore/include -I"$out/build" -I"$root/src" \
    ../../tests/ltcm_fragmentation.cc -L"$out/build" -lgolem -o "$out/build/libltcmtest.so"
export LTCM_TEST_DIRECTORY_ENTRIES=$entries LTCM_TEST_GEOMETRY_SEGMENTS=$segments
export LTCM_TEST_PAGE_BYTES=$page
export LTCM_TEST_RTL_EVENTS=$dir/events.txt LTCM_TEST_RTL_FREE_TRACE=$dir/sst-ownership.csv
LD_LIBRARY_PATH="$out/build:${LD_LIBRARY_PATH:-}" sst --no-env-config \
    --lib-path="$out/build:$merlin" ../../tests/ltcm_fragmentation.py >"$dir/sst-replay.log" 2>&1
grep 'RTL/SST replay PASS' "$dir/sst-replay.log"
python3 -c 'from verify_results import verify_releases
from pathlib import Path
import sys
print(verify_releases(Path(sys.argv[1])), "frame releases match")' "$dir"
