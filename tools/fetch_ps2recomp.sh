#!/usr/bin/env bash
# Clone PS2Recomp (GPL-3.0) at the pinned commit into third_party/PS2Recomp and apply our patches.
# The repository carries only the pin and its own patch series, never a copy of upstream.
set -euo pipefail

PIN=a25c97a4284aab547cbf6f50758238c8cf4ac827
URL=https://github.com/ran-j/PS2Recomp.git
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/third_party/PS2Recomp"
PATCHES="$ROOT/patches/PS2Recomp"

if [ -d "$DEST/.git" ]; then
  if [ -n "$(git -C "$DEST" status --porcelain)" ]; then
    echo "error: $DEST has local changes; refusing to re-patch an unknown tree" >&2
    exit 1
  fi
else
  git clone --recurse-submodules "$URL" "$DEST"
fi

git -C "$DEST" fetch --quiet origin "$PIN"
git -C "$DEST" checkout --quiet "$PIN"
git -C "$DEST" submodule update --init --recursive --quiet

if [ -d "$PATCHES" ] && ls "$PATCHES"/*.patch >/dev/null 2>&1; then
  for p in "$PATCHES"/*.patch; do
    if ! git -C "$DEST" apply --check "$p"; then
      echo "error: $p no longer applies: the pin or the patch series changed; regenerate the patches, do not skip them" >&2
      exit 1
    fi
    git -C "$DEST" apply "$p"
  done
fi

echo "PS2Recomp at $(git -C "$DEST" rev-parse HEAD)"
