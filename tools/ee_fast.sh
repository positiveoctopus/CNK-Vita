#!/usr/bin/env bash
# Print the directory of recompiled EE code to build: generated/eefast, made from generated/output by tools/ee_locals.py when it
# is missing or older than what it is made from. EE_LOCALS=0: generated/output itself.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IN="$ROOT/generated/output"; OUT="$ROOT/generated/eefast"; LIST="$ROOT/patches/ee_locals.txt"; HOT="$ROOT/patches/ee_opt.txt"
if [ "${EE_LOCALS:-1}" = 0 ]; then echo "$IN"; exit 0; fi
if [ ! -f "$OUT/.made" ] || [ "$ROOT/tools/ee_locals.py" -nt "$OUT/.made" ] || [ "$LIST" -nt "$OUT/.made" ] ||
   [ "$ROOT/tools/ee_opt.py" -nt "$OUT/.made" ] || [ "$HOT" -nt "$OUT/.made" ] ||
   [ "$IN/register_functions.cpp" -nt "$OUT/.made" ]; then
  # The functions a race spends its time in go through the second stage (tools/ee_opt.py). EE_OPT=0: not.
  if [ "${EE_OPT:-1}" = 0 ]; then
    python3 "$ROOT/tools/ee_locals.py" --locals "$LIST" "$IN" "$OUT" >&2
  else
    python3 "$ROOT/tools/ee_locals.py" --locals "$LIST" --skip "$HOT" "$IN" "$OUT" >&2
    python3 "$ROOT/tools/ee_opt.py" "$IN" "$OUT" --list "$HOT" >&2
  fi
  touch "$OUT/.made"
fi
echo "$OUT"
