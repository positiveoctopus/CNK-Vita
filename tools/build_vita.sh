#!/usr/bin/env bash
# Build the PS2Recomp runtime VPK for the Vita with this project's title ID and LiveArea.
#
#   tools/build_vita.sh
#
# Needs: VitaSDK with $VITASDK exported, PS2Recomp fetched (tools/fetch_ps2recomp.sh) and its Vita
# GL stack installed once (third_party/PS2Recomp/vita/setup.sh). Output:
#   third_party/PS2Recomp/outvita/ps2xRuntime/ps2EntryRunner.vpk
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PS2R="$ROOT/third_party/PS2Recomp"
[ -d "$PS2R" ] || { echo "error: run tools/fetch_ps2recomp.sh first" >&2; exit 1; }
: "${VITASDK:?export VITASDK first}"
export PATH="$VITASDK/bin:$PATH"

cmake -S "$PS2R" -B "$PS2R/outvita" -G Ninja \
  -DCMAKE_TOOLCHAIN_FILE="$VITASDK/share/vita.toolchain.cmake" \
  -DCMAKE_BUILD_TYPE=Release \
  -DPS2X_BUILD_RECOMP=OFF -DPS2X_BUILD_ANALYZER=OFF -DPS2X_BUILD_TEST=OFF -DPS2X_BUILD_STUDIO=OFF \
  -DPS2X_ENABLE_SCCACHE=OFF \
  -DPS2X_DEFAULT_BOOT_ELF="ux0:data/cnk/SLES_515.11" \
  -DPS2X_VITA_TITLEID=CNKV00001 "-DPS2X_VITA_APP_NAME=CNK Vita" -DPS2X_VITA_VERSION=00.02 \
  -DPS2X_VITA_SCE_SYS_DIR="$ROOT/sce_sys"
cmake --build "$PS2R/outvita" -j"$(nproc)"

VPK="$PS2R/outvita/ps2xRuntime/ps2EntryRunner.vpk"
python3 "$ROOT/tools/check_vpk.py" "$VPK"
python3 "$ROOT/tools/check_vpk_contents.py" "$VPK"
echo "built $VPK"
