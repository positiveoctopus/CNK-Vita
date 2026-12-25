#!/usr/bin/env bash
# Build the recompiled game for the host PC (Linux), to test it before the Vita.
#
#   tools/build_host.sh            then:  third_party/PS2Recomp/out/game/ps2xRuntime/ps2EntryRunner game/disc/SLES_515.11
#
# -O1 and no LTO on purpose: with LTO, GCC 13 spent 35+ minutes in a single lto1 process on the
# 1.3M-entry function table and never finished. The host build is for correctness, not speed.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PS2R="$ROOT/third_party/PS2Recomp"
[ -f "$ROOT/generated/output/register_functions.cpp" ] || { echo "error: run tools/recomp.sh first" >&2; exit 1; }
EE_DIR="$("$ROOT/tools/ee_fast.sh")" # EE_LOCALS=0: the recompiler's own output
env -u VITASDK cmake -S "$PS2R" -B "$PS2R/out/game" -G Ninja \
  -DCMAKE_BUILD_TYPE= "-DCMAKE_C_FLAGS=-O1 -g1" "-DCMAKE_CXX_FLAGS=-O1 -g1" \
  -DPS2X_BUILD_STUDIO=OFF -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF \
  -DPS2X_ENABLE_RUNNER_UNITY_BUILD=ON \
  "-DPS2X_RUNNER_SOURCE_DIRS=$EE_DIR;$ROOT/native"
cmake --build "$PS2R/out/game" -j"$(nproc)"
