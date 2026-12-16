#!/usr/bin/env bash
# Run from LLM/. Choose a new directory for a clean rerun.
set -euo pipefail
out=$(realpath -m "${1:?provide a workspace}")
mkdir -p "$out/build"
g++ -std=c++17 -Wall -Wextra -O2 -Isrc experiment/tests/persistent_prefill.cc -o "$out/build/test_pool"
"$out/build/test_pool"
python3 -m unittest discover -s experiment/tests -p 'test*.py'
bash experiment/persistent_prefill/verify_ports.sh "$out"
python3 experiment/persistent_prefill/benchmark.py --workspace "$out" --jobs "${JOBS:-3}" \
    --policy base full
python3 experiment/persistent_prefill/report.py --workspace "$out" --require-pairs
python3 experiment/persistent_prefill/verify.py --workspace "$out"
if [[ -d experiment/results/ltcm_single_20261214/runs/s1024-direct ]]; then
    python3 experiment/persistent_prefill/compare_disabled.py --workspace "$out"
fi
