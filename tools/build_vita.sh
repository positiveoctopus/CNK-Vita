#!/usr/bin/env bash
# Build the PS2Recomp runtime VPK for the Vita with this project's title ID and LiveArea.
#
#   tools/build_vita.sh
#
# Needs: VitaSDK with $VITASDK exported and PS2Recomp fetched (tools/fetch_ps2recomp.sh). vitaGL is built from
# source at a pinned commit (tools/build_vitagl.sh); the host layer is platform/vita/raylib on vitaGL (patch 0031),
# no PowerVR GLES modules. Output:
#   third_party/PS2Recomp/outvita/ps2xRuntime/ps2EntryRunner.vpk
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PS2R="$ROOT/third_party/PS2Recomp"
[ -d "$PS2R" ] || { echo "error: run tools/fetch_ps2recomp.sh first" >&2; exit 1; }
: "${VITASDK:?export VITASDK first}"
export PATH="$VITASDK/bin:$PATH"

# Recompiled game code (local only, from tools/recomp.sh) plus hand-written native functions.
RUNNER_DIRS="$ROOT/native"
if [ -f "$ROOT/generated/output/register_functions.cpp" ]; then
  # The recompiler's functions, rewritten to be smaller and faster (tools/ee_locals.py). EE_LOCALS=0 builds them as they are.
  EE_DIR="$("$ROOT/tools/ee_fast.sh")"
  RUNNER_DIRS="$EE_DIR;$RUNNER_DIRS"
  # The game's VU1 routines, one C++ function each, from its executable (tools/vu1_sections.py). Without them every vertex
  # that ps2_vu1_native.cpp does not know goes through the interpreter.
  if [ -f "$ROOT/game/disc/SLES_515.11" ]; then
    python3 "$ROOT/tools/vu1_sections.py" "$ROOT/game/disc/SLES_515.11" "$ROOT/patches/vu1_entries.txt" "$ROOT/generated/vu1sec"
  fi
  if ls "$ROOT"/generated/vu1sec/vu1sec_*.cpp >/dev/null 2>&1; then
    RUNNER_DIRS="$RUNNER_DIRS;$ROOT/generated/vu1sec"
  else
    echo "warning: no generated/vu1sec; VU1 programs will be interpreted (very slow)" >&2
  fi
else
  echo "warning: no generated/output; building the runtime without game code" >&2
fi

python3 "$ROOT/tools/check_cg_shaders.py" "$PS2R/ps2xRuntime/src/lib/gs/gs_gpu_backend.cpp"
"$ROOT/tools/build_vitagl.sh"

cmake -S "$PS2R" -B "$PS2R/outvita" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$VITASDK/share/vita.toolchain.cmake" \
  -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF \
  -DPS2X_ENABLE_SCCACHE=OFF \
  -DPS2X_ENABLE_RUNTIME_LOGS=OFF -DPS2X_ENABLE_AGRESSIVE_LOGS=OFF -DPS2X_ENABLE_IOP_RPC_TRACE=OFF \
  -DPS2X_DEFAULT_BOOT_ELF="ux0:data/cnk/SLES_515.11" \
  -DPS2X_VITA_TITLEID=CNKV00001 "-DPS2X_VITA_APP_NAME=CNK Vita" -DPS2X_VITA_VERSION=00.14 \
  -DPS2X_VITA_SCE_SYS_DIR="$ROOT/sce_sys" \
  -DPS2X_VITA_VITAGL_SHIM=ON -DPS2X_VITA_VITAGL_DIR="$ROOT/third_party/vitaGL" \
  "-DPS2X_RUNNER_SOURCE_DIRS=$RUNNER_DIRS"
cmake --build "$PS2R/outvita" -j"$(nproc)"

VPK="$PS2R/outvita/ps2xRuntime/ps2EntryRunner.vpk"
python3 "$ROOT/tools/check_vita_stack.py" "$PS2R/outvita/ps2xRuntime/ps2EntryRunner"
python3 "$ROOT/tools/check_vita_codegen.py" "$PS2R/outvita/ps2xRuntime/ps2EntryRunner"
python3 "$ROOT/tools/check_vpk.py" "$VPK"
python3 "$ROOT/tools/check_vpk_contents.py" "$VPK"
echo "built $VPK"
