#!/usr/bin/env python3
"""Refuse a Vita ELF holding a comparison that GCC compiled wrongly.

GCC 15.2 for ARM turns "a 32-bit value, sign-extended to 64 bits, is -1" into

    cmp r0, #-1 ; it eq ; cmpeq r0, #0

which can never be true (seen in Thumb code with -Os and -O1: the combine pass, on 64-bit values that
-fsplit-wide-types has split in two). Recompiled EE code is full of that test: Crash Nitro Kart's language menu ignored
every confirmation because of it. The build passes -fno-split-wide-types; this looks at the result: one register
compared for equality with two different constants in a row is always such a fault.

usage: check_vita_codegen.py ELF [--list]
"""
import re
import subprocess
import sys

FUNC = re.compile(r'^[0-9a-f]+ <(.+)>:$')
CMP = re.compile(r'\t(cmp|cmn)(eq)?(?:\.w|\.n)?\t(\w+), #(\d+)')


def scan(lines):
    """Yield (function, first line, second line) for each impossible pair."""
    func, first = '?', None
    for line in lines:
        m = FUNC.match(line)
        if m:
            func, first = m[1], None
            continue
        m = CMP.search(line)
        if m:
            value = int(m[4]) & 0xffffffff
            key = (m[3], value if m[1] == 'cmp' else -value & 0xffffffff)
            if m[2]:
                if first and first[0][0] == key[0] and first[0][1] != key[1]:
                    yield func, first[1].strip(), line.strip()
                first = None
            else:
                first = (key, line)
        elif first and not re.search(r'\tit\teq', line):
            first = None


def main():
    args = [a for a in sys.argv[1:] if a != '--list']
    if len(args) != 1:
        sys.exit(__doc__)
    dump = subprocess.Popen(['arm-vita-eabi-objdump', '-d', '--no-show-raw-insn', args[0]], stdout=subprocess.PIPE, text=True)
    found = list(scan(dump.stdout))
    if dump.wait():
        sys.exit('check_vita_codegen: objdump failed')
    if not found:
        print('check_vita_codegen: no impossible comparison')
        return
    names = {f for f, _, _ in found}
    print(f'check_vita_codegen: {len(found)} impossible comparisons in {len(names)} functions', file=sys.stderr)
    for f, a, b in found if '--list' in sys.argv else found[:10]:
        print(f'  {f}: {a} / {b}'.replace('\t', ' '), file=sys.stderr)
    sys.exit(1)


main()
