#!/usr/bin/env python3
"""Rewrites the recompiled EE functions so that they keep the guest registers in C++ locals.

PS2Recomp's output reads and writes ctx->r[] / ctx->f[] in memory for every guest instruction. The compiler cannot keep
those values in host registers, because any call (even the cold slow path of a memory access) might change ctx. Here each
function loads the registers it uses into locals, works on them, and writes back only the registers it may have changed,
at the places where other code looks at ctx: guest calls, syscalls and returns. The needed write-backs and reloads come
from two data-flow passes over the function's lines (which registers may differ from ctx, which are read later).

The values are the same as before at every such place. What is not kept up to date is ctx during the slow path of a
memory access, which only uses it for diagnostics.

A function whose text holds something this script does not know is copied unchanged (and counted).

With many calls in a function the write-backs can cost more than they save on a CPU with few registers. --locals names the
functions worth it (patches/ee_locals.txt, chosen by comparing the ARM code of both forms); the rest get the light form.

Usage: ee_locals.py IN_DIR OUT_DIR [--locals LIST] [--jobs N] [names...]
"""
import argparse
import multiprocessing
import os
import re
import sys

TABLE_FILE = "register_functions.cpp"
MAX_BYTES = 300_000

GETS = {
    "GPR_U32": ("static_cast<uint32_t>(%s)", "0u"),
    "GPR_S32": ("static_cast<int32_t>(static_cast<uint32_t>(%s))", "0"),
    "GPR_U64": ("%s", "0ull"),
    "GPR_S64": ("static_cast<int64_t>(%s)", "0ll"),
    "getRegU32": ("static_cast<uint32_t>(%s)", "0u"),
}
SETS = {
    "SET_GPR_U32": "PS2_EE_SX32", "SET_GPR_S32": "PS2_EE_SX32", "SET_GPR_ZE32": "PS2_EE_ZX32",
    "SET_GPR_U64": "PS2_EE_64", "SET_GPR_S64": "PS2_EE_64",
}
SET_RE = re.compile(r"\b(SET_GPR_(?:U32|S32|ZE32|U64|S64))\(ctx, ?(\d+), ?")
GET_RE = re.compile(r"\b(GPR_U32|GPR_S32|GPR_U64|GPR_S64|getRegU32)\(ctx, ?(\d+)\)")
VGET_RE = re.compile(r"(?<!SET_)GPR_VEC\(ctx, ?(\d+)\)")
VSET_RE = re.compile(r"SET_GPR_VEC\(ctx, ?(\d+)")
FPR_RE = re.compile(r"ctx->f\[(\d+)\]")
CALL_RE = re.compile(
    r"runtime->dispatchGuestBranch\(rdram, ctx, (\w+), (0x[0-9A-Fa-f]+)u, (0x[0-9A-Fa-f]+)u, "
    r"PS2Runtime::GuestBranchKind::(?:Direct|Indirect)Call, \"\w+\"\)")
GOTO_RE = re.compile(r"\bgoto (\w+);")
LABEL_RE = re.compile(r"^(\w+):$")
# What may still mention ctx once the registers are gone, without other code looking at the registers in it.
HARMLESS_CTX = re.compile(r"ctx->(?:vu0_\w+|hi1?|lo1?|pc|in_delay_slot|branch_pc|cop0_\w+)\b|GPR_VEC\(ctx,")


class Unknown(Exception):
    pass


def close_paren(s, start):
    depth = 1
    for i in range(start, len(s)):
        if s[i] == "(":
            depth += 1
        elif s[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    raise Unknown("unbalanced")


class Line:
    __slots__ = ("text", "use", "gen", "kill", "vget", "vset", "barrier", "ret", "ends", "succ", "flush", "load",
                 "pcset", "pcuse", "loadafter")


TRACE_RE = re.compile(r"ps2TraceGuestWrite\([^;]*, ctx\);")


def convert(line):
    """Registers of one source line: returns a Line with the text rewritten."""
    r = Line()
    use, gen = set(), set()
    s = TRACE_RE.sub("", line)
    simple = re.match(r"^\s*(SET_GPR_|ctx->f\[|FPU_SET_ACC|ctx->fcr31 = )", s) is not None and s.rstrip().endswith(";")
    r.vget = {int(n) for n in VGET_RE.findall(s)} - {0}
    r.vset = {int(n) for n in VSET_RE.findall(s)} - {0}
    while True:
        m = SET_RE.search(s)
        if not m:
            break
        end = close_paren(s, m.end())
        value, n = s[m.end():end], int(m.group(2))
        if n == 0:
            s = s[:m.start()] + "(void)(" + value + ")" + s[end + 1:]
        else:
            s = s[:m.start()] + "(g%d = %s(%s))" % (n, SETS[m.group(1)], value) + s[end + 1:]
            gen.add("g%d" % n)

    def get(m):
        n = int(m.group(2))
        if n == 0:
            return GETS[m.group(1)][1]
        use.add("g%d" % n)
        return GETS[m.group(1)][0] % ("g%d" % n)
    s = GET_RE.sub(get, s)

    # FPRs: an assignment target is written, everything else (also through &) counts as both when its address is taken.
    def fpr(m):
        n = "f%d" % int(m.group(1))
        before, after = s[:m.start()], s[m.end():]
        assigned = re.match(r"\s*=[^=]", after) is not None
        if before.endswith("&"):
            if before.endswith("std::memcpy(&"):
                gen.add(n)
            else:
                use.add(n)
                if not re.search(r"std::memcpy\(&\w+, &$", before):
                    gen.add(n)
        elif assigned:
            gen.add(n)
        else:
            use.add(n)
        return "e" + n
    s = FPR_RE.sub(fpr, s)
    m = re.search(r"\bFPU_SET_ACC\(ctx, ", s)
    if m:
        end = close_paren(s, m.end())
        s = s[:m.start()] + "(facc = " + s[m.end():end] + ")" + s[end + 1:]
        gen.add("acc")
    if "ctx->f_acc" in s:
        use.add("acc")
        s = s.replace("ctx->f_acc", "facc")
    if "ctx->fcr31" in s:
        if re.search(r"ctx->fcr31\s*=[^=]", s):
            gen.add("fc")
        if len(re.findall(r"ctx->fcr31(?!\s*=[^=])", s)):
            use.add("fc")
        s = s.replace("ctx->fcr31", "fcc")
    r.text, r.use, r.gen = s, use, gen
    r.kill = set(gen) if simple and "?" not in s.split("=")[0] else set()
    rest = HARMLESS_CTX.sub("", s)
    r.barrier = re.search(r"\bctx\b", rest) is not None
    if re.match(r"^\s*\{ uint32_t bits = [^;]*; std::memcpy\(&ctx->f\[\d+\], &bits, sizeof\(bits\)\); \}$", line):
        r.kill = gen - use  # mtc1
    r.ret = "return;" in s
    r.pcset = re.match(r"^\s*ctx->pc = [^;]*;\s*$", s) is not None
    r.pcuse = "ctx->pc" in s and not r.pcset
    return r


def load_of(n, declare=False):
    if n == "fc":
        return "fcc = ctx->fcr31;"
    if n == "acc":
        return "facc = ctx->f_acc;"
    if n[0] == "f":
        return "e%s = ctx->f[%s];" % (n, n[1:])
    return "%s = Ps2GprU64(ctx, %s);" % (n, n[1:])


def store_of(n):
    if n == "fc":
        return "ctx->fcr31 = fcc;"
    if n == "acc":
        return "ctx->f_acc = facc;"
    if n[0] == "f":
        return "ctx->f[%s] = e%s;" % (n[1:], n)
    return "Ps2SetGpr64(ctx, %s, %s);" % (n[1:], n)


def order(regs):
    return sorted(regs, key=lambda n: (n[0], int(n[1:]) if n[1:].isdigit() else 99))


def transform_function(lines, locals_mode):
    """lines: body between the signature and the closing brace."""
    # The entry: log macros, then "switch (ctx->pc) {...}" with resume points.
    out = []
    # Drop the strict-return alternative.
    i, body = 0, []
    while i < len(lines):
        l = lines[i]
        if l.lstrip().startswith("#if defined(PS2X_STRICT_RETURN_DIAGNOSTICS)"):
            while not lines[i].lstrip().startswith("#else"):
                i += 1
            i += 1
            while not lines[i].lstrip().startswith("#endif"):
                body.append(lines[i])
                i += 1
            i += 1
            continue
        body.append(l)
        i += 1
    head = []
    while body and (body[0].startswith("#") or "PS_LOG_ENTRY" in body[0] or not body[0].strip()):
        head.append(body.pop(0))
    if any(l.lstrip().startswith("#") for l in body):
        raise Unknown("preprocessor")

    nodes, raw = [], []
    for l in body:
        t = l.strip()
        if not t or t.startswith("//"):
            continue
        t = re.sub(r"\s*// .*$", "", l) if "//" in l else l
        if "PS2_PC(" in t or "PS2_PC_DELAY_SLOT" in t:
            if re.match(r"^\s*PS2_PC(_DELAY_SLOT(_END)?)?\([^)]*\);\s*$", t):
                continue
            raise Unknown("pc macro")
        raw.append(t)
        nodes.append(convert(t))
    raw.append("    ;")
    nodes.append(convert(raw[-1]))
    n = len(nodes)
    if n == 1:
        raise Unknown("empty")

    # Control flow.
    labels, stack, close = {}, [], {}
    for i, l in enumerate(raw):
        t = l.strip()
        m = LABEL_RE.match(t)
        if m and t != "default:":
            labels[m.group(1)] = i
        elif re.match(r"^\w+:\S", t):
            raise Unknown("label")
        opened, closed = t.count("{"), t.count("}")
        if t == "}":
            if not stack:
                raise Unknown("brace")
            close[stack.pop()] = i
        elif t.startswith("}"):
            raise Unknown("else")
        elif opened == closed + 1 and t.endswith("{"):
            if t != "{" and not re.match(r"^(if|switch) \(.*\) \{$", t):
                raise Unknown("block " + t[:40])
            stack.append(i)
        elif opened != closed:
            raise Unknown("braces")
        if t.startswith(("while", "for", "else")) or (t.startswith("do ") and not t.endswith("} while (0);")):
            raise Unknown("loop")
    if stack:
        raise Unknown("open block")
    for i, l in enumerate(raw):
        t, r = l.strip(), nodes[i]
        gotos = GOTO_RE.findall(t)
        for g in gotos:
            if g not in labels:
                raise Unknown("goto")
        succ = {labels[g] for g in gotos}
        r.ends = t == "return;" or (gotos and re.match(r"^goto \w+;$", t) is not None) or \
            (r.ret and re.match(r"^\w+\(rdram, ctx, runtime\); return;$", t) is not None)
        if t == "break;":
            raise Unknown("break")
        if not r.ends and i + 1 < n:
            succ.add(i + 1)
        if i in close and t != "{":
            if close[i] + 1 < n:
                succ.add(close[i] + 1)
        if r.ret and r.barrier and not r.ends:
            raise Unknown("return with call")
        # A call that opens a block: the block must only return, and the registers are read again after it.
        r.loadafter = i
        if r.barrier and t.endswith("{"):
            c = close[i]
            if c != i + 2 or raw[i + 1].strip() != "return;":
                raise Unknown("call block")
            r.loadafter = c
        r.succ = succ

    used = set()
    for r in nodes:
        used |= r.use | r.gen | {"g%d" % v for v in r.vget | r.vset}
    pred = [[] for _ in range(n)]
    for i, r in enumerate(nodes):
        for s in r.succ:
            pred[s].append(i)

    # Forward: registers whose local may differ from ctx.
    bit = {name: 1 << k for k, name in enumerate(order(used))}
    mask = lambda names: sum(bit[x] for x in names)
    vec = [mask({"g%d" % v for v in r.vget | r.vset}) for r in nodes]
    vset = [mask({"g%d" % v for v in r.vset}) for r in nodes]
    use, gen, kill = [mask(r.use) for r in nodes], [mask(r.gen) for r in nodes], [mask(r.kill) for r in nodes]
    dirty_in = [0] * n
    work, pending = list(range(n)), [True] * n
    from collections import deque
    work = deque(work)
    out_state = [None] * n
    while work:
        i = work.popleft()
        pending[i] = False
        r = nodes[i]
        d = dirty_in[i] & ~vec[i]
        d = (0 if r.barrier else d) | (gen[i] & ~vset[i])
        if r.barrier and gen[i]:
            raise Unknown("call that writes a register")
        if out_state[i] == d:
            continue
        out_state[i] = d
        for s in r.succ:
            if d & ~dirty_in[s]:
                dirty_in[s] |= d
                if not pending[s]:
                    pending[s] = True
                    work.append(s)
    everything = mask(used)
    flush = []
    for i, r in enumerate(nodes):
        f = dirty_in[i] if (r.barrier or r.ret) else dirty_in[i] & vec[i]
        flush.append(f)
    # Backward: registers whose local is read later (also by a write-back), and whether ctx->pc is.
    live_in, live_out = [0] * n, [0] * n
    pc_in, pc_out = [False] * n, [False] * n
    work, pending = deque(reversed(range(n))), [True] * n
    done = [False] * n
    while work:
        i = work.popleft()
        pending[i] = False
        r = nodes[i]
        lo, po = 0, False
        for s in r.succ:
            lo |= live_in[s]
            po = po or pc_in[s]
        if not r.succ:
            po = True
            if not r.ends:
                lo |= out_state[i] or 0  # written back at the closing brace
        live_out[i], pc_out[i] = lo, po
        li = 0 if r.barrier else lo & ~kill[i] & ~vset[i]
        li |= use[i] | flush[i]
        call = "ee_call(" in r.text or "runtime->dispatchGuestBranch(" in r.text
        if r.pcset:
            pi = "ctx->pc" in r.text.split("=", 1)[1]
        else:
            pi = r.pcuse or r.ret or (r.barrier and not call) or (po and not call)
        if done[i] and li == live_in[i] and pi == pc_in[i]:
            continue
        done[i] = True
        live_in[i], pc_in[i] = li, pi
        for p in pred[i]:
            if not pending[p]:
                pending[p] = True
                work.append(p)

    names = {b: name for name, b in bit.items()}

    def listed(m):
        return order({names[1 << k] for k in range(m.bit_length()) if m >> k & 1})

    after = {}
    for i, r in enumerate(nodes):
        if r.barrier and not r.ends:
            c = r.loadafter
            live = live_out[i] if c == i else (live_in[c + 1] if c + 1 < n else 0)
            after[c] = after.get(c, "") + " ".join(load_of(x) for x in listed(live & everything))
        elif vset[i] & live_out[i]:
            after[i] = after.get(i, "") + " ".join(load_of(x) for x in listed(vset[i] & live_out[i]))

    text = list(head)
    if not locals_mode:
        return text + [raw[i] for i, r in enumerate(nodes[:-1]) if not (r.pcset and not pc_out[i])]
    gprs = [x for x in order(used) if x[0] == "g"]
    fprs = [x for x in order(used) if x[0] == "f" and x != "fc"]
    if gprs:
        text.append("    uint64_t " + ", ".join(gprs) + ";")
    if fprs:
        text.append("    float " + ", ".join("e" + x for x in fprs) + ";")
    if "acc" in used:
        text.append("    float facc;")
    if "fc" in used:
        text.append("    uint32_t fcc;")
    if live_in[0]:
        text.append("    " + " ".join(load_of(x) for x in listed(live_in[0])))
    for i, r in enumerate(nodes):
        if flush[i]:
            text.append("    " + " ".join(store_of(x) for x in listed(flush[i])))
        if not (r.pcset and not pc_out[i]):
            text.append(r.text)
        if i in after and after[i]:
            text.append("    " + after[i])
        if not r.succ and not r.ends and out_state[i]:
            text.append("    " + " ".join(store_of(x) for x in listed(out_state[i])))
    return text


OV_RE = re.compile(r"\{ uint32_t tmp; bool ov; (ADD|SUB)32_OV\((GPR_U32\(ctx, \d+\)), (?:\(int32_t\))?(\d+|GPR_U32\(ctx, \d+\)), tmp, ov\); if \(ov\) "
                   r"runtime->SignalException\(ctx, EXCEPTION_INTEGER_OVERFLOW\); else SET_GPR_S32\(ctx, (\d+), \(int32_t\)tmp\); \}")
OV64_RE = re.compile(r"\{ +int32_t rs_val = GPR_S32\(ctx, (\d+)\); +int32_t rt_val = GPR_S32\(ctx, (\d+)\); +int64_t result = \(int64_t\)rs_val ([+-]) "
                     r"\(int64_t\)rt_val; +if \(result > INT32_MAX \|\| result < INT32_MIN\) \{ +runtime->SignalException\(ctx, "
                     r"EXCEPTION_INTEGER_OVERFLOW\); +\} else \{ +SET_GPR_S32\(ctx, (\d+), \(int32_t\)result\); +\} \}")


def no_trap(l):
    """add, addi and sub as addu, addiu and subu: the game has no handler for the overflow exception, it would stop there."""
    l = OV_RE.sub(lambda m: "SET_GPR_S32(ctx, %s, (int32_t)%s32(%s, %s));" % (m.group(4), m.group(1), m.group(2), m.group(3)), l)
    return OV64_RE.sub(lambda m: "SET_GPR_S32(ctx, %s, (int32_t)%s32(GPR_U32(ctx, %s), GPR_U32(ctx, %s)));" %
                       (m.group(4), "ADD" if m.group(3) == "+" else "SUB", m.group(1), m.group(2)), l)


def calls(body):
    """The short call for guest calls whose return address is in $ra."""
    out = [no_trap(l) if "EXCEPTION_INTEGER_OVERFLOW" in l else l for l in body]
    for i, l in enumerate(out):
        m = CALL_RE.search(l)
        if not m:
            continue
        want = "SET_GPR_U32(ctx, 31, %su);" % m.group(3)
        if any(want.lower() in x.lower() for x in out[max(0, i - 14):i]):
            out[i] = l[:m.start()] + "ps2EeCall(rdram, ctx, runtime, %s)" % m.group(1) + l[m.end():]
            out[i] = out[i].replace("ps2EeCall(", "ee_call(")
    return out


def entry_switch(body):
    """The resume switch runs only when the function is entered at a resume point."""
    out = list(body)
    for i, l in enumerate(out):
        if l.strip() == "switch (ctx->pc) {":
            for k in range(i, min(len(out), i + 5000)):
                m = re.match(r"^\s*ctx->pc = (0x[0-9a-fA-F]+)u;$", out[k])
                if m:
                    return out, m.group(1), i
            break
    return out, None, None


def transform_file(text, locals_mode=True):
    m = re.search(r"^void (\w+)\(uint8_t\* rdram, R5900Context\* ctx, PS2Runtime \*runtime\) \{\n", text, re.M)
    if not m or text.count("PS2Runtime *runtime) {\n") != 1:
        raise Unknown("signature")
    end = text.rstrip().rfind("\n}")
    body = text[m.end():end].split("\n")
    body = calls(body)
    body, entry, at = entry_switch(body)
    new = transform_function(body, locals_mode)
    if entry:
        for i, l in enumerate(new):
            if l.strip() == "switch (ctx->pc) {":
                new[i] = "    if (!PS2_LIKELY(ctx->pc == %su)) switch (ctx->pc) {" % entry
                break
    head = text[:m.end()].replace('#include "ps2_runtime.h"\n', '#include "ps2_runtime.h"\n#include "ps2_ee_locals.h"\n', 1)
    return head + "\n".join(new) + "\n}\n"


def table_as_data(text):
    """register_functions.cpp: 155,000 assignments in a constructor (minutes to compile, 2 MB of code that runs once) as a table."""
    row = re.compile(r"^\s*g_ps2RecompiledFunctionTable\[(\d+)\] = (\w+);.*$", re.M)
    rows = row.findall(text)
    start = text.index("namespace {\nstruct GeneratedFunctionTableInitializer")
    rest = row.sub("", text[start:])
    if not rows or re.sub(r"\s+", " ", rest).strip() != ("namespace { struct GeneratedFunctionTableInitializer { "
            "GeneratedFunctionTableInitializer() { } }; static const GeneratedFunctionTableInitializer "
            "g_generatedFunctionTableInitializer; }"):
        raise Unknown("table")
    return (text[:start] + "namespace {\nstruct GeneratedFunctionTableRow { uint32_t slot; void (*function)(uint8_t *, R5900Context *, PS2Runtime *); };\n"
            + "const GeneratedFunctionTableRow g_generatedFunctionTableRows[] = {\n"
            + "".join("{%su, %s},\n" % r for r in rows) + "};\n"
            "struct GeneratedFunctionTableInitializer {\n    GeneratedFunctionTableInitializer() {\n"
            "        for (const GeneratedFunctionTableRow &row : g_generatedFunctionTableRows)\n"
            "            g_ps2RecompiledFunctionTable[row.slot] = row.function;\n    }\n};\n"
            "static const GeneratedFunctionTableInitializer g_generatedFunctionTableInitializer;\n}\n")


def one(args):
    src, dst, chosen = args
    text = open(src).read()
    reason = None
    if os.path.basename(src) == TABLE_FILE:
        text = table_as_data(text)
    elif src.endswith(".cpp"):
        try:
            if len(text) > MAX_BYTES:
                raise Unknown("large")
            text = transform_file(text, chosen is None or os.path.basename(src)[:-4] in chosen)
        except Unknown as e:
            reason = str(e)
    if "ps2_ee_locals.h" in text:
        text = text.replace("runtime->eeCheckpointDue()", "ps2EeDue(runtime)")  # its common case in line
    old = open(dst).read() if os.path.exists(dst) else None
    if old != text:
        with open(dst, "w") as f:
            f.write(text)
    return os.path.basename(src), reason


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--jobs", type=int, default=os.cpu_count())
    ap.add_argument("--locals", help="file with the functions that get locals (default: all); the others only get the "
                    "short calls, the cheap entry and no dead writes of ctx->pc")
    ap.add_argument("--skip", help="file with functions another tool writes")
    a = ap.parse_args()
    chosen = None
    if a.locals is not None:
        chosen = {l.strip() for l in open(a.locals) if l.strip() and not l.startswith("#")}
    os.makedirs(a.dst, exist_ok=True)
    names = a.names or sorted(os.listdir(a.src))
    if a.skip:
        skip = {l.strip() + ".cpp" for l in open(a.skip) if l.strip() and not l.startswith("#")}
        names = [n for n in names if n not in skip]
    with multiprocessing.Pool(a.jobs) as pool:
        results = pool.map(one, [(os.path.join(a.src, n), os.path.join(a.dst, n), chosen) for n in names], chunksize=64)
    reasons = {}
    for name, reason in results:
        if reason:
            reasons.setdefault(reason.split(" ")[0], []).append(name)
    print("%d files, unchanged: %s" % (len(results), {k: (len(v), v[:3]) for k, v in reasons.items()}))


if __name__ == "__main__":
    sys.exit(main())
