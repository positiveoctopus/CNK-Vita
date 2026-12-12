#!/usr/bin/env bash
# Recompile YOUR OWN copy of the game's PS2 executable to C++ on a PC (host step, not on the Vita).
#
#   tools/recomp.sh /path/to/your/disc-root
#
# Output goes to generated/ (git-ignored). It is derived from the game's code: do not commit it and
# do not put it in a VPK. tools/check_vpk_contents.py refuses a VPK that contains it.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DISC="${1:?usage: tools/recomp.sh <disc-root>}"
OUT="$ROOT/generated"
TOOLS="$ROOT/third_party/PS2Recomp"

# The boot ELF is named on the BOOT2 line of SYSTEM.CNF, e.g. BOOT2 = cdrom0:\SLES_515.11;1
CNF="$DISC/SYSTEM.CNF"
[ -f "$CNF" ] || { echo "error: $CNF not found; pass the root of your extracted disc" >&2; exit 1; }
ELF_NAME="$(sed -n 's/^BOOT2[[:space:]]*=[[:space:]]*cdrom0:\\\([^;]*\);.*/\1/p' "$CNF" | tr -d '\r')"
[ -n "$ELF_NAME" ] || { echo "error: no BOOT2 line in $CNF" >&2; exit 1; }
ELF="$DISC/$ELF_NAME"
[ -f "$ELF" ] || { echo "error: $ELF missing" >&2; exit 1; }

mkdir -p "$OUT"
SHA="$(sha1sum "$ELF" | cut -d' ' -f1)"
echo "game executable: $ELF_NAME sha1=$SHA"
# Record the input so later stages and bug reports can name the exact build.
printf 'elf_name=%s\nsha1=%s\n' "$ELF_NAME" "$SHA" > "$OUT/input.txt"

KNOWN="$ROOT/config/known_builds.txt"
if [ -f "$KNOWN" ] && ! grep -q "$SHA" "$KNOWN"; then
  echo "warning: this ELF is not in config/known_builds.txt; addresses in config/ may not match" >&2
fi

[ -x "$TOOLS/out/build/ps2xAnalyzer/ps2_analyzer" ] || {
  echo "error: build PS2Recomp first: tools/fetch_ps2recomp.sh && cmake -S third_party/PS2Recomp -B third_party/PS2Recomp/out/build && cmake --build third_party/PS2Recomp/out/build" >&2
  exit 1
}

CONFIG="$OUT/config.toml"
if [ -f "$ROOT/config/cnk.toml" ]; then
  sed -e "s#@ELF@#$ELF#g" -e "s#@OUT@#$OUT/src#g" "$ROOT/config/cnk.toml" > "$CONFIG"
else
  # First pass: let the analyzer discover functions. Retail ELFs are stripped, so the
  # Ghidra export (see README) gives much better boundaries; use this only to get started.
  "$TOOLS/out/build/ps2xAnalyzer/ps2_analyzer" "$ELF" "$CONFIG"
fi

# First pass goes to its own dir: it only provides function names for the post-processing step,
# and writing it over output/ would touch every file and force a full rebuild.
PASS1="$OUT/output.pass1"
rm -rf "$PASS1"
sed -i "s#^output = .*#output = \"$PASS1/\"#" "$CONFIG"
"$TOOLS/out/build/ps2xRecomp/ps2_recomp" "$CONFIG"

# Second pass: keep only real code regions (data in the same section decodes as garbage).
PP_OUT="$(python3 "$ROOT/tools/postprocess_config.py" "$CONFIG" "$ROOT/config/code_regions.txt" "$SHA")"
echo "$PP_OUT"
if [[ "$PP_OUT" == *"function map"* ]]; then
  # Regenerate into a staging dir and copy only files whose content changed, so an incremental
  # host/Vita build recompiles just those instead of all ~16k units.
  STAGE="$OUT/output.new"
  rm -rf "$STAGE"
  sed "s#^output = .*#output = \"$STAGE/\"#" "$CONFIG" > "$OUT/config.stage.toml"
  "$TOOLS/out/build/ps2xRecomp/ps2_recomp" "$OUT/config.stage.toml"
  mkdir -p "$OUT/output"
  rsync -a --checksum --delete "$STAGE/" "$OUT/output/" --itemize-changes | grep -c '^>f' | sed 's/^/changed files: /'
  rm -rf "$STAGE" "$OUT/config.stage.toml"
fi
rm -rf "$PASS1"
echo "recompiled output in $OUT"
