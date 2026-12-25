#!/usr/bin/env bash
# Builds vitaGL from source at a fixed commit for the Vita GS backend (patch 0030 onwards), with the options celosia
# uses for its GS on vitaGL (github.com/HenryKun55/celosia): Z buffers stored across scenes (STORE_DEPTH_STENCIL; every
# framebuffer switch ends a GXM scene), compiled shaders kept on ux0 (HAVE_SHADER_CACHE), no error checks, the shader
# compiler's messages available to glGetShaderInfoLog (HAVE_SHARK_LOG; nothing to do once a shader is compiled).
#
#   tools/build_vitagl.sh        -> third_party/vitaGL/libvitaGL.a (+ source/vitaGL.h)
#
# Needs VitaSDK ($VITASDK). third_party/ is not committed; this script is the record.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${VITASDK:?export VITASDK first}"
export PATH="$VITASDK/bin:$PATH"
REV=bc2d8142a60e3c80beb2c04b837174c39505cfeb   # 2026-12-13
DIR="$ROOT/third_party/vitaGL"
FLAGS=(NO_DEBUG=1 STORE_DEPTH_STENCIL=1 NO_SPLASHSCREEN=1 HAVE_VERTEX_LAYOUT_CACHE=1 HAVE_SHADER_CACHE=1 HAVE_SHARK_LOG=1)
STAMP="$REV ${FLAGS[*]}"
if [ -f "$DIR/libvitaGL.a" ] && [ "$(cat "$DIR/.cnk-stamp" 2>/dev/null)" = "$STAMP" ]; then
  echo "vitaGL up to date ($DIR/libvitaGL.a)"; exit 0
fi
[ -d "$DIR/.git" ] || git clone -q https://github.com/Rinnegatamante/vitaGL "$DIR"
git -C "$DIR" fetch -q origin "$REV" 2>/dev/null || true
git -C "$DIR" checkout -q -f "$REV"
make -C "$DIR" clean >/dev/null 2>&1 || true
make -C "$DIR" -j"$(nproc)" "${FLAGS[@]}"
echo "$STAMP" > "$DIR/.cnk-stamp"
echo "built $DIR/libvitaGL.a"
