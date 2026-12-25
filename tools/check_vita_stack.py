#!/usr/bin/env python3
"""Fail when a function of the Vita executable needs a stack frame larger than LIMIT, or when the main thread's stack size
is not set. A Vita app's main thread has 256 KiB by default and pthreads less; the PC's 8 MiB hide such a frame.

    check_vita_stack.py ELF [LIMIT_BYTES]        (needs arm-vita-eabi-objdump and -nm in PATH)
"""
import re
import subprocess
import sys

elf, limit = sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 48 * 1024
names = subprocess.run(["arm-vita-eabi-nm", elf], capture_output=True, text=True, check=True).stdout
bad = 0
if not re.search(r"\bsceUserMainThreadStackSize$", names, re.M):
    print("error: sceUserMainThreadStackSize is not defined")
    bad += 1
dump = subprocess.Popen(["arm-vita-eabi-objdump", "-d", "-C", "--no-show-raw-insn", elf], stdout=subprocess.PIPE, text=True)
label = re.compile(r"^[0-9a-f]+ <(.*)>:$")
frame = re.compile(r"\tsub[a-z.]*\tsp, (?:sp, )?#(\d+)")
function, worst = "?", (0, "?")
for line in dump.stdout:
    if "\tsp, " in line:
        m = frame.search(line)
        if m:
            size = int(m.group(1))
            worst = max(worst, (size, function))
            if size > limit:
                print("error: %d bytes of stack in %s" % (size, function))
                bad += 1
    elif line[0] != " ":
        m = label.match(line)
        if m:
            function = m.group(1)
if dump.wait():
    sys.exit("objdump failed")
print("largest stack frame: %d bytes in %s; %d error(s)" % (*worst, bad))
sys.exit(1 if bad else 0)
