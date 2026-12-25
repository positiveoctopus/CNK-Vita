#!/usr/bin/env bash
# Print the directory of recompiled EE code to build: generated/eefast, made from generated/output by tools/ee_locals.py when it
# is missing or older than what it is made from. EE_LOCALS=0: generated/output itself.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IN="$ROOT/generated/output"; OUT="$ROOT/generated/eefast"; LIST="$ROOT/patches/ee_locals.txt"
if [ "${EE_LOCALS:-1}" = 0 ]; then echo "$IN"; exit 0; fi
if [ ! -f "$OUT/.made" ] || [ "$ROOT/tools/ee_locals.py" -nt "$OUT/.made" ] || [ "$LIST" -nt "$OUT/.made" ] ||
   [ "$IN/register_functions.cpp" -nt "$OUT/.made" ]; then
  python3 "$ROOT/tools/ee_locals.py" --locals "$LIST" "$IN" "$OUT" >&2
  touch "$OUT/.made"
fi
echo "$OUT"
