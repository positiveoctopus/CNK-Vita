#!/usr/bin/env python3
"""Build and run the differential test of tools/ee_opt.py on this machine.

  tools/test_ee_opt.py ORIGINAL_DIR OPTIMISED_DIR WORK_DIR [--seeds N] [--only NAME [--seed S]]

OPTIMISED_DIR holds only files ee_opt.py wrote (plus its .ee_summary). Everything stays on this machine: the sources come
from the game."""
import argparse
import concurrent.futures as cf
import os
import pickle
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ee_opt as O  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("src")
ap.add_argument("opt")
ap.add_argument("work")
ap.add_argument("--seeds", type=int, default=24)
ap.add_argument("--only")
ap.add_argument("--seed", default="0")
ap.add_argument("--cache")
ap.add_argument("--no-build", action="store_true")
a = ap.parse_args()
a.cache = a.cache or os.path.join(a.opt, ".ee_summary")
a.opt = os.path.join(a.opt, "hot")
RT = os.path.join(HERE, "..", "third_party", "PS2Recomp", "ps2xRuntime")
W = a.work
os.makedirs(W, exist_ok=True)
flags = ["-std=c++20", "-O1", "-w", "-msse4.1", "-fno-strict-aliasing", "-DPS2X_EE_CHECK=1", "-DPS2X_GUEST_WRITE_TRACE=0", "-I" + RT + "/include", "-I" + RT + "/../ps2xIOP/include", "-I" + RT + "/src/lib/Kernel", "-I" + a.src]
names = sorted(f[:-4] for f in os.listdir(a.opt) if re.search(r"_0x[0-9a-f]+\.cpp$", f))


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(" ".join(cmd[-4:]) + "\n" + r.stderr[:3000])


if not a.no_build:
    info = O.summary(a.src, a.cache or os.path.join(a.opt, ".ee_summary"))
    livein, returned, simple, (entry, rets), clobbers = info
    g = lambda s: sum(1 << int(x[1:]) for x in s if x[0] == "g")
    f = lambda s: sum(1 << int(x[1:]) for x in s if re.match(r"f\d", x))
    x = lambda s: ("acc" in s) | ("fc" in s) << 1
    with open(W + "/masks.txt", "w") as o:
        for ad in livein:
            i, r = livein[ad], returned[ad]
            o.write("%x %x %x %x %x %x %x %x %x\n" % (ad, g(i), f(i), g(r), f(r), x(i), x(r), ad in rets, entry.get(ad, 0) >> 4 & 255))
    size = 30
    groups = [names[i::(len(names) + size - 1) // size] for i in range((len(names) + size - 1) // size)]
    inc = '#include <stdexcept>\n#include "ps2_runtime_macros.h"\n#include "ps2_runtime.h"\n#include "ps2_ee_locals.h"\n' \
        '#include <ps2_recompiled_functions.h>\n#include <ps2_recompiled_stubs.h>\n#include "ps2_syscalls.h"\n#include "ps2_stubs.h"\n' \
        '// Overwrites what a leaf left in registers no caller may count on: that differs, and must not matter.\n' \
        'void test_scrub(uint32_t leaf, R5900Context *ctx);\n'
    open(W + "/pre.h", "w").write(inc)
    run(["g++"] + flags + ["-x", "c++-header", W + "/pre.h", "-o", W + "/pre.h.gch"])
    rows, jobs = [], []
    for k, group in enumerate(groups):
        t = ""
        for n in group:
            old, new = open("%s/%s.cpp" % (a.src, n)).read(), open("%s/%s.cpp" % (a.opt, n)).read()
            old, new = (re.sub(r"ps2TraceGuestWrite\([^;]*, ctx\);", "", t_) for t_ in (old, new))
            # ee_locals.no_trap() on purpose drops the overflow exception.
            old = old.replace("if (ov) runtime->SignalException(ctx, EXCEPTION_INTEGER_OVERFLOW); else ", "")
            old = re.sub(r"if \(result > INT32_MAX \|\| result < INT32_MIN\) \{ +runtime->SignalException\(ctx, EXCEPTION_INTEGER_OVERFLOW\); +\} else ", "", old)
            strip = lambda s: re.sub(r"^#include.*$", "", s, flags=re.M)
            t += strip(re.sub(r"^( +)(\w+?_0x([0-9a-f]+)_leaf)\(rdram, ctx, runtime\);", r"\1\2(rdram, ctx, runtime); test_scrub(0x\3u, ctx);", new, flags=re.M)) + "\n" + re.sub(r"^void %s\(" % n, "void before_%s(" % n, strip(old), flags=re.M) + "\n"
            points = re.findall(r"case (0x[0-9a-f]+)u: goto", new.split("default: break;")[0]) if "[[unlikely]] {" in new else []
            rows.append((n, points, "void %s_leaf(uint8_t* rdram, R5900Context* ctx, PS2Runtime *runtime) {" % n in new))
        p = "%s/g%03d.cpp" % (W, k)
        if not os.path.exists(p) or open(p).read() != t or not os.path.exists(p[:-3] + "o"):
            open(p, "w").write(t)
            jobs.append(["g++"] + flags + ["-include", W + "/pre.h", "-c", p, "-o", p[:-3] + "o"])
    with open(W + "/table.cpp", "w") as o:
        o.write('#include "pre.h"\ntypedef void (*Fn)(uint8_t *, R5900Context *, PS2Runtime *);\n'
                "struct TestRow { const char *name; uint32_t addr; Fn now, before; const uint32_t *resume; int resumes; bool leaf; };\n")
        for n, p, leaf in rows:
            o.write("void before_%s(uint8_t *, R5900Context *, PS2Runtime *);\n" % n)
            if p:
                o.write("static const uint32_t r_%s[] = {%s};\n" % (n, ", ".join(p)))
        o.write("extern const TestRow g_rows[] = {\n")
        for n, p, leaf in rows:
            o.write('{"%s", 0x%s, %s, before_%s, %s, %d, %s},\n' % (n, n.split("_0x")[1], n, n, "r_" + n if p else "nullptr", len(p), "true" if leaf else "false"))
        o.write("};\nextern const int g_rowCount = %d;\n" % len(rows))
    jobs.append(["g++"] + flags + ["-I" + W, "-c", W + "/table.cpp", "-o", W + "/table.o"])
    jobs.append(["g++"] + flags + ["-c", HERE + "/test_ee_opt.cpp", "-o", W + "/main.o"])
    with cf.ThreadPoolExecutor(os.cpu_count()) as ex:
        list(ex.map(run, jobs))
    run(["g++", "-no-pie"] + ["%s/g%03d.o" % (W, k) for k in range(len(groups))] +
        [W + "/table.o", W + "/main.o", "-Wl,--unresolved-symbols=ignore-all", "-o", W + "/test"])
if a.only:
    sys.exit(subprocess.run([W + "/test", W + "/masks.txt", "0", "1", str(a.seeds), a.only, a.seed]).returncode)
n = os.cpu_count()
ps = [subprocess.Popen([W + "/test", W + "/masks.txt", str(k), str(n), str(a.seeds)], stdout=subprocess.PIPE, text=True) for k in range(n)]
out = [p.communicate()[0] for p in ps]
print("".join(out))
sys.exit(any(p.returncode for p in ps))
