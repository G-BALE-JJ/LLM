#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
out=$(realpath -m "${1:?specify output workspace}")
mkdir -p "$out/build" "$out/logs" "$out/port-test"
export HYBRID_BUILD_DIRECTORY="$out/build"
python3 experiment/build.py
g++ -std=c++17 -O1 -shared -fPIC -Wno-deprecated-declarations \
    -I/local/sstcore/include -I"$out/build" -Isrc \
    experiment/tests/ltcm_fragmentation.cc -L"$out/build" -lgolem -o "$out/port-test/libltcmtest.so"
net="$PWD/build/hybrid-elements/src/sst/elements"
lib="$out/port-test:$out/build:$net/merlin/.libs:$net/memHierarchy/.libs"
export LD_LIBRARY_PATH="$lib:$PWD/deps/ramulator2-2.1:/local/packages/dramsim3:${LD_LIBRARY_PATH:-}"
for test in 0 1; do
    LTCM_TEST_DMA_LANDING=1 LTCM_TEST_MAPPED_WEIGHT="$test" /local/sstcore/bin/sst \
        --no-env-config --lib-path="$lib" experiment/tests/ltcm_fragmentation.py \
        > "$out/logs/port-$test.log" 2>&1
    grep -E 'PASS|serialized cycles=' "$out/logs/port-$test.log"
done
grep -q 'Managed B contention and drain PASS' "$out/logs/port-1.log"
