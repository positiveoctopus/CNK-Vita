#!/usr/bin/env python3
"""Second stage of tools/ee_locals.py: optimised C++ for the recompiled EE functions a race spends its time in.

What it does beyond keeping registers in locals:
- a GPR is two 32-bit locals (gN, hN). A forward pass finds where a register holds a sign-extended 32-bit value; there the
  upper half is never computed, and 64-bit compares and logic become 32-bit ones.
- a guest call writes back only what can be read: callee-saved registers, what the callee (and what it calls) reads before
  writing, and what this function reads afterwards. A return writes back callee-saved registers and those any caller of
  the game reads after a call. Both sets come from a pass over all functions (summary()).
- a loop's checkpoint writes the registers back only when it stops the function.
- memory accesses relative to the stack pointer have no range test: a stack is always in main RAM.
- functions without calls and loops get a direct form (NAME_leaf) callers use without the dispatcher.

A function whose text holds something unknown is left to ee_locals.py.
"""
import multiprocessing
import os
import pickle
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ee_locals as E
from ee_locals import Unknown, close_paren

SAVED = {16, 17, 18, 19, 20, 21, 22, 23, 28, 29, 30, 31}
SAVED_F = set(range(20, 32))
ABI_ARGS = {"g%d" % n for n in range(2, 12)} | {"f%d" % n for n in range(12, 20)}
PTR_ARGS = {"g%d" % n for n in range(4, 12)} | {"f%d" % n for n in range(12, 20)}
ALL_TEMP = {"g%d" % n for n in range(1, 32) if n not in SAVED} | {"f%d" % n for n in range(20)} | {"acc", "fc"}

GPR = r"GPR_([US])(32|64)\(ctx, ?(\d+)\)"
MOVE_RE = re.compile(r"^\(uint64_t\)GPR_U64\(ctx, (\d+)\) \+ \(uint64_t\)GPR_U64\(ctx, (\d+)\)$")
LOGIC_RE = re.compile(r"^GPR_U64\(ctx, (\d+)\) ([&|^]) GPR_U64\(ctx, (\d+)\)$")
LOGICI_RE = re.compile(r"^GPR_U64\(ctx, (\d+)\) ([&|^]) \(uint64_t\)\(uint16_t\)(\d+)$")
CMP_RE = re.compile(r"^\(\((u?)int64_t\)GPR_[US]64\(ctx, (\d+)\) < \(u?int64_t\)(?:GPR_[US]64\(ctx, (\d+)\)|(?:\(int64_t\))?\(int32_t\)(-?\d+))\) \? 1 : 0$")
SHL32_RE = re.compile(r"^GPR_U64\(ctx, (\d+)\) << \(32 \+ (\d+)\)$")
SHR32_RE = re.compile(r"^GPR_([US])64\(ctx, (\d+)\) >> \(32 \+ (\d+)\)$")
LI_RE = re.compile(r"^\(int64_t\)GPR_S64\(ctx, 0\) \+ \(int64_t\)\(int32_t\)(-?\d+)$")
SPADD_RE = re.compile(r"^\(int32_t\)ADD32\(GPR_U32\(ctx, (\d+)\), (\d+)\)$")
EQ_RE = re.compile(r"GPR_U64\(ctx, (\d+)\) (==|!=) GPR_U64\(ctx, (\d+)\)")
SIGN_RE = re.compile(r"GPR_S64\(ctx, (\d+)\) (<=|>=|<|>) 0\b")
MEM_RE = re.compile(r"\b(READ|WRITE)(8|16|32|64|128)\(ADD32\(GPR_U32\(ctx, (\d+)\), (\d+)\)")
CHECK_RE = re.compile(r"^\s*if \(runtime->eeCheckpointDue\(\)\) \{$")
EECALL_RE = re.compile(r"ee_call\(rdram, ctx, runtime, (\w+)\)")


def small(k):
    return k < 0x8000 or k >= 0xFFFF8000


class Node:
    pass


def sets_of(s):
    """[(start, end, kind, reg, value)] of the SET_GPR calls in a line."""
    out, at = [], 0
    while True:
        m = E.SET_RE.search(s, at)
        if not m:
            return out
        end = close_paren(s, m.end())
        out.append((m.start(), end + 1, m.group(1), int(m.group(2)), s[m.end():end]))
        at = end + 1


def flow(value, kind, S, P):
    """(sign-extended?, stack address?) of a value set to a register."""
    if kind in ("SET_GPR_S32", "SET_GPR_U32"):
        m = SPADD_RE.match(value)
        return True, bool(m and P >> int(m.group(1)) & 1 and small(int(m.group(2))))
    if kind == "SET_GPR_ZE32":
        return value.startswith(("(uint8_t)", "(uint16_t)")), False
    m = MOVE_RE.match(value)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a and b:
            return False, False
        return bool(S >> (a | b) & 1), bool(P >> (a | b) & 1)
    m = LOGIC_RE.match(value)
    if m:
        return bool(S >> int(m.group(1)) & 1 and S >> int(m.group(3)) & 1), False
    m = LOGICI_RE.match(value)
    if m:
        return m.group(2) == "&" or bool(S >> int(m.group(1)) & 1), False
    if CMP_RE.match(value) or LI_RE.match(value):
        return True, False
    m = SHR32_RE.match(value)
    if m:
        return m.group(1) == "S" or int(m.group(3)) > 0, False
    return False, False


def lo(n):
    return "g%d" % n if n else "0u"


def hi(n, S):
    if not n:
        return "0u"
    return "PS2_EE_HI(g%d)" % n if S >> n & 1 else "h%d" % n


def expand(s, S, use):
    """The register reads of an expression."""
    def eq(m):
        a, b = int(m.group(1)), int(m.group(3))
        if S >> a & 1 and S >> b & 1:
            use.update({x for x in (lo(a), lo(b)) if x[0] == "g"})
            return "%s %s %s" % (lo(a), m.group(2), lo(b))
        return m.group(0)

    def sign(m):
        a = int(m.group(1))
        if a and S >> a & 1:
            use.add(lo(a))
            return "static_cast<int32_t>(%s) %s 0" % (lo(a), m.group(2))
        if a and m.group(2) in ("<", ">="):
            use.add("h%d" % a)
            return "static_cast<int32_t>(h%d) %s 0" % (a, m.group(2))
        return m.group(0)

    def get(m):
        kind, n = m.group(1), int(m.group(2))
        if n == 0:
            return E.GETS[kind][1]
        use.add("g%d" % n)
        if kind in ("GPR_U32", "getRegU32"):
            return "g%d" % n
        if kind == "GPR_S32":
            return "static_cast<int32_t>(g%d)" % n
        if S >> n & 1:
            return ("PS2_EE_SX32(g%d)" if kind == "GPR_U64" else "static_cast<int64_t>(static_cast<int32_t>(g%d))") % n
        use.add("h%d" % n)
        return ("PS2_EE_U64(g%d, h%d)" if kind == "GPR_U64" else "static_cast<int64_t>(PS2_EE_U64(g%d, h%d))") % (n, n)
    return E.GET_RE.sub(get, SIGN_RE.sub(sign, EQ_RE.sub(eq, s)))


def set_text(kind, n, value, S, use, want):
    """Statement(s) for one register write. want: the halves that are read later."""
    if n == 0:
        return "(void)(%s)" % expand(value, S, use)
    L, H = "g%d" % n in want, "h%d" % n in want
    low = high = None
    sign = "static_cast<uint32_t>(static_cast<int32_t>(g%d) >> 31)" % n
    if kind in ("SET_GPR_S32", "SET_GPR_U32"):
        low, high = "static_cast<uint32_t>(%s)" % value, sign
    elif kind == "SET_GPR_ZE32":
        low, high = "static_cast<uint32_t>(%s)" % value, "0u"
    else:
        m = MOVE_RE.match(value)
        if m and not (int(m.group(1)) and int(m.group(2))):
            a = int(m.group(1)) | int(m.group(2))
            low, high = "GPR_U32(ctx, %d)" % a, (a,)
        m = LOGIC_RE.match(value)
        if m:
            a, op, b = int(m.group(1)), m.group(2), int(m.group(3))
            low, high = "GPR_U32(ctx, %d) %s GPR_U32(ctx, %d)" % (a, op, b), (a, op, b)
        m = LOGICI_RE.match(value)
        if m:
            a, op, k = int(m.group(1)), m.group(2), m.group(3)
            low, high = "GPR_U32(ctx, %d) %s %su" % (a, op, k), "0u" if op == "&" else (a,)
        m = LI_RE.match(value)
        if m:
            low, high = "static_cast<uint32_t>(static_cast<int32_t>(%s))" % m.group(1), sign
        m = CMP_RE.match(value)
        if m:
            u, a = m.group(1), int(m.group(2))
            b = int(m.group(3)) if m.group(3) else None
            high = "0u"
            if S >> a & 1 and (b is None or S >> b & 1):
                t = "uint32_t" if u else "int32_t"
                rhs = "static_cast<%s>(static_cast<int32_t>(%s))" % (t, m.group(4)) if b is None else \
                    "static_cast<%s>(GPR_U32(ctx, %d))" % (t, b)
                low = "static_cast<%s>(GPR_U32(ctx, %d)) < %s ? 1u : 0u" % (t, a, rhs)
            else:
                low = "static_cast<uint32_t>(%s)" % value
        m = SHL32_RE.match(value)
        if m:
            low, high = "0u", "GPR_U32(ctx, %s) << %s" % (m.group(1), m.group(2))
        m = SHR32_RE.match(value)
        if m:
            a, k = int(m.group(2)), m.group(3)
            h = hi(a, S)
            if a:
                use.add("g%d" % a if S >> a & 1 else h)
            if m.group(1) == "S":
                low, high = "static_cast<uint32_t>(static_cast<int32_t>(%s) >> %s)" % (h, k), sign
            else:
                low, high = "%s >> %s" % (h, k), "0u"
    if low is None:
        if not L and not H:
            return "(void)(%s)" % expand(value, S, use) if "READ" in value or "runtime" in value else "(void)0"
        t = "{ const uint64_t wide_ = static_cast<uint64_t>(%s);" % expand(value, S, use)
        return t + (" g%d = static_cast<uint32_t>(wide_);" % n if L else "") + \
            (" h%d = static_cast<uint32_t>(wide_ >> 32);" % n if H else "") + " }"
    if not L and not H:
        return "(void)(%s)" % expand(value, S, use) if "READ" in value or "runtime" in value else "(void)0"
    # The high half first when it comes from registers this write may replace; last when it is the sign of the result.
    parts = []
    if H and high is not sign:
        if isinstance(high, tuple):
            for r in high[::2]:
                if r:
                    use.add("g%d" % r if S >> r & 1 else "h%d" % r)
            high = hi(high[0], S) if len(high) == 1 else "%s %s %s" % (hi(high[0], S), high[1], hi(high[2], S))
        else:
            high = expand(high, S, use)
        parts.append("const uint32_t high_ = %s;" % high)
    if L or high is sign:
        parts.append("g%d = %s;" % (n, expand(low, S, use)))
    if H:
        parts.append("h%d = %s;" % (n, "high_" if high is not sign else sign))
    return parts[0][:-1] if len(parts) == 1 else "{ " + " ".join(parts) + " }"


def fpr_text(s, use, gen):
    def fpr(m):
        n = "f%d" % int(m.group(1))
        before, after = s0[:m.start()], s0[m.end():]
        if before.endswith("&"):
            if before.endswith("std::memcpy(&"):
                gen.add(n)
            else:
                use.add(n)
                if not re.search(r"std::memcpy\(&\w+, &$", before):
                    gen.add(n)
        elif re.match(r"\s*=[^=]", after):
            gen.add(n)
        else:
            use.add(n)
        return "e" + n
    s0 = s
    s = E.FPR_RE.sub(fpr, s)
    m = re.search(r"\bFPU_SET_ACC\(ctx, ", s)
    if m:
        end = close_paren(s, m.end())
        s = s[:m.start()] + "(facc = " + s[m.end():end] + ")" + s[end + 1:]
        gen.add("acc")
    if "ctx->f_acc" in s:
        use.add("acc")
        s = s.replace("ctx->f_acc", "facc")
    if "EE_CC" in s:
        (gen if re.match(r"^\s*EE_CC = ", s) else use).add("fc")
        s = s.replace("EE_CC", "fcc")
    return s


def emit(node, want, trace):
    """Text of a node with the registers in locals; fills in node.use and node.gen (halves)."""
    s, S, P = node.src, node.S, node.P
    use, gen = set(), set()
    # Accesses relative to the stack pointer.
    out, at = "", 0
    for m in MEM_RE.finditer(s):
        if P >> int(m.group(3)) & 1 and small(int(m.group(4))):
            out += s[at:m.start()] + "S" + m.group(0)
            at = m.end()
    s = out + s[at:]
    if s.lstrip().startswith(("ctx->", "{", "SET_", "FPU", "WRITE", "SWRITE", "do", "const", "if", "FAST")):
        pass
    done, at = [], 0
    for a, b, kind, n, value in sets_of(s):
        done.append(expand(s[at:a], S, use))
        done.append(set_text(kind, n, value, S, use, want))
        if n:
            gen |= {"g%d" % n, "h%d" % n}
        at = b
    done.append(expand(s[at:], S, use))
    s = "".join(done)
    s = fpr_text(s, use, gen)
    node.use, node.gen = use, gen
    # A dead float result costs its computation; the compiler removes it.
    return s


CC_SET = re.compile(r"^(\s*)ctx->fcr31 = \((FPU_C_\w+\(.*\))\) \? \(ctx->fcr31 \| 0x800000\) : \(ctx->fcr31 & ~0x800000\);\s*$")
CC_GET = re.compile(r"\(ctx->fcr31 & 0x800000\)")
DZ_SET = re.compile(r"ctx->fcr31 \|= 0x\w+;")
WHOLE_RE = re.compile(r"^\s*\{ (?:uint32_t bits|int32_t tmp|float f)\b(?:(?!\bif\b|\?).)*\}$")


def condition(l):
    """The compare flag of the FPU as a variable of its own (ctx->condition): the other bits of fcr31 stay in ctx."""
    if "ctx->fcr31" not in l:
        return l
    m = CC_SET.match(l)
    if m:
        return "%sEE_CC = %s;" % m.groups()
    l = CC_GET.sub("(EE_CC)", l)
    if "ctx->fcr31" in DZ_SET.sub("", l):
        raise Unknown("fcr31")
    return DZ_SET.sub(lambda m: m.group(0).replace("ctx->fcr31", "PS2_EE_FCR31(ctx)"), l)


def parse(lines):
    """Nodes, labels and structure of a function body (after ee_locals.calls and entry_switch)."""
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
    raw = []
    for l in body:
        t = l.strip()
        if not t or t.startswith("//"):
            continue
        t = re.sub(r"\s*// .*$", "", l) if "//" in l else l
        if "PS2_PC(" in t or "PS2_PC_DELAY_SLOT" in t:
            if re.match(r"^\s*PS2_PC(_DELAY_SLOT(_END)?)?\([^)]*\);\s*$", t):
                continue
            raise Unknown("pc macro")
        # Direct calls of a known target through the function itself ("name(rdram, ctx, runtime); return;") stay as they are.
        raw.append(condition(E.TRACE_RE.sub("", t)))
    # "b": always taken.
    always = set()
    for i, l in enumerate(raw):
        m = re.match(r"^\s*const bool (\w+) = \(GPR_U64\(ctx, (\d+)\) == GPR_U64\(ctx, (\d+)\)\);$", l)
        if m and m.group(2) == m.group(3):
            always.add("if (%s) {" % m.group(1))
            raw[i] = "    ;"
        elif l.strip() in always:
            raw[i] = "    if (true) {"
    raw.append("    ;")
    n = len(raw)
    if n == 1:
        raise Unknown("empty")
    nodes = []
    for l in raw:
        r = Node()
        r.src = l
        old = E.convert(l.replace("PS2_EE_FCR31(ctx)", "fcr_"))
        if WHOLE_RE.match(l):
            old.kill = old.gen - old.use | (old.gen if re.search(r"(?:ctx->f\[\d+\] = [^;]*|std::memcpy\(&ctx->f\[\d+\], &\w+, sizeof\(\w+\)\)); \}$", l) else set())
        if "EE_CC" in l:
            if re.match(r"^\s*EE_CC = ", l):
                old.gen, old.kill = old.gen | {"fc"}, old.kill | {"fc"}
            else:
                old.use = old.use | {"fc"}
        r.barrier, r.ret, r.pcset, r.pcuse = old.barrier, old.ret, old.pcset, old.pcuse
        if r.barrier and "ctx->sa" in l:
            r.barrier = re.search(r"\bctx\b", re.sub(r"ctx->sa\b|GPR_[US]\d+\(ctx,", "", E.HARMLESS_CTX.sub("", l))) is not None
        r.vget, r.vset, r.simple = old.vget, old.vset, bool(old.kill) or (not old.gen)
        r.kill1, r.use1, r.gen1 = old.kill, old.use, old.gen
        r.check = CHECK_RE.match(l) is not None
        if r.check:
            r.barrier = False
        m = EECALL_RE.search(l)
        r.call = None
        if m:
            r.call = int(m.group(1).rstrip("u"), 16) if m.group(1).startswith("0x") else "abi"
        r.sets = [(k, reg, v) for _, _, k, reg, v in sets_of(l)]
        r.other = ({int(x[1:]) for x in old.gen if x[0] == "g"} - {q[1] for q in r.sets}) | old.vset
        nodes.append(r)
    labels, stack, close = {}, [], {}
    for i, l in enumerate(raw):
        t = l.strip()
        m = E.LABEL_RE.match(t)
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
    # The resume switch: taken out of the flow; its labels are the resume points.
    resume = []
    sw = None
    for i, l in enumerate(raw):
        if l.strip() == "switch (ctx->pc) {":
            sw = (i, close[i])
            for k in range(i + 1, close[i]):
                m = re.match(r"^case (0x[0-9a-f]+)u: goto (\w+);$", raw[k].strip())
                if m:
                    resume.append((m.group(1), m.group(2)))
                elif raw[k].strip() != "default: break;":
                    raise Unknown("switch")
            break
        if l.strip() and not re.match(r"^\s*ctx->pc = ", l):
            break
    for i, l in enumerate(raw):
        t, r = l.strip(), nodes[i]
        r.close = close.get(i)
        if sw and sw[0] <= i <= sw[1]:
            r.succ, r.ends, r.skip = ({sw[1] + 1} if i == sw[0] else set()), i != sw[0], True
            r.barrier = r.ret = r.pcset = r.pcuse = False
            r.src = ";"
            r.use1 = r.gen1 = r.kill1 = set()
            continue
        r.skip = False
        gotos = E.GOTO_RE.findall(t)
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
        if i in close and t not in ("{", "if (true) {") and close[i] + 1 < n:
            succ.add(close[i] + 1)
        if r.ret and r.barrier and not r.ends:
            raise Unknown("return with call")
        r.loadafter = i
        if (r.barrier or r.check) and t.endswith("{"):
            c = close[i]
            if raw[c - 1].strip() != "return;" or c != i + 2:
                raise Unknown("call block")
            r.loadafter = c
        r.succ = succ
    # Which returns are the function's own ("jr $ra")?
    for i, r in enumerate(nodes):
        r.jr = False
        if raw[i].strip() == "return;" and not r.skip and i >= 1 and raw[i - 1].strip() == "ctx->pc = jumpTarget;":
            for k in range(i - 2, max(-1, i - 8), -1):
                if "const uint32_t jumpTarget" in raw[k]:
                    r.jr = "GPR_U32(ctx, 31)" in raw[k]
                    break
    return head, raw, nodes, resume, labels, sw


def body_of(text):
    m = re.search(r"^void (\w+)\(uint8_t\* rdram, R5900Context\* ctx, PS2Runtime \*runtime\) \{\n", text, re.M)
    if not m or text.count("PS2Runtime *runtime) {\n") != 1:
        raise Unknown("signature")
    end = text.rstrip().rfind("\n}")
    body = E.calls(text[m.end():end].split("\n"))
    entry = None
    for l in body:
        x = re.match(r"^\s*ctx->pc = (0x[0-9a-fA-F]+)u;$", l)
        if x:
            entry = x.group(1)
            break
    return m, body, entry


def order_nodes(nodes):
    pred = [[] for _ in nodes]
    for i, r in enumerate(nodes):
        for s in r.succ:
            pred[s].append(i)
    return pred


def outside(raw, nodes, i):
    """What code reads when control leaves the function at node i other than by "jr $ra": a function's address, "abi" or "all"."""
    t = raw[i].strip()
    m = re.match(r"^\w+_0x([0-9a-f]+)\(rdram, ctx, runtime\); return;$", t)
    if m:
        return int(m.group(1), 16)
    if "handleBreak" in t or "handleTrap" in t or "IndirectJump" in t and raw[i - 1].strip() == "}":
        return None  # does not go on; a jump table whose cases are all in the function
    if re.search(r"runtime->(Load|Store)\d+\(", t):
        return None
    if nodes[i].succ and nodes[i].barrier:
        return "abi"
    if "ps2_syscalls::" in t or "ps2_stubs::" in t or "handleSyscall" in t:
        return "abi"
    for k in range(i, max(-1, i - 4), -1):
        m = re.match(r"^ctx->pc = (0x[0-9a-fA-F]+)u;$", raw[k].strip())
        if m:
            return int(m.group(1), 16)
        if raw[k].strip() == "ctx->pc = jumpTarget;":
            return "abi"
    return "all"


def flowdata(path):
    m = re.search(r"_0x([0-9a-f]+)\.cpp$", os.path.basename(path))
    if not m:
        return None
    text = open(path).read()
    try:
        _, body, _ = body_of(text)
        return int(m.group(1), 16), parse(body)
    except Unknown:
        return int(m.group(1), 16), None


def reads_of(target, livein):
    if target == "ptr":
        return PTR_ARGS
    if target == "abi":
        return ABI_ARGS
    if target == "all":
        return ALL_TEMP
    return livein.get(target, ALL_TEMP)


def exits(raw, nodes, i):
    """The code outside this function that node i hands the registers to, if any."""
    r = nodes[i]
    if r.skip:
        return None
    if r.call is not None:
        return "ptr" if r.call == "abi" else r.call
    if r.barrier:
        return outside(raw, nodes, i)
    if r.ret and not r.jr:
        k = i - 1  # the return of a call or checkpoint block: the function will be entered again
        while k >= 0 and nodes[k].pcset:
            k -= 1
        if k >= 0 and raw[k].strip().endswith("{") and (nodes[k].check or nodes[k].call is not None or nodes[k].barrier):
            return None
        return outside(raw, nodes, i)
    if not r.succ and not r.ends:
        return outside(raw, nodes, i)
    return None


def local_summary(path):
    """(temporaries read before written, [(temporaries that reach an exit undefined, target)], forward code only?)."""
    got = flowdata(path)
    if got is None or got[1] is None:
        return got
    addr, (head, raw, nodes, resume, labels, sw) = got
    n = len(nodes)
    everything = frozenset(ALL_TEMP)
    state = [None] * n
    state[0] = everything
    work = [0]
    while work:
        i = work.pop()
        out = state[i] - nodes[i].kill1 - {"g%d" % v for v in nodes[i].vset}
        for s in nodes[i].succ:
            new = out if state[s] is None else state[s] | out
            if new != state[s]:
                state[s] = new
                work.append(s)
    ue, calls = set(), []
    for i, r in enumerate(nodes):
        if state[i] is None or r.skip:
            continue
        ue |= state[i] & (r.use1 | {"g%d" % v for v in r.vget})
        x = exits(raw, nodes, i)
        if x is not None:
            calls.append((state[i], x))
    simple = all(not r.barrier and not r.check for r in nodes) and all(
        min(r.succ, default=i + 1) > i for i, r in enumerate(nodes))
    return addr, (frozenset(ue), calls, simple)


def after_calls(args):
    """[(target, temporaries read after the call, temporaries that can reach this function's return)]."""
    path, livein = args
    addr, got = flowdata(path)
    if got is None:
        return addr, None
    head, raw, nodes, resume, labels, sw = got
    n = len(nodes)
    pred = order_nodes(nodes)
    fixed, kill = [], []
    for i, r in enumerate(nodes):
        x = exits(raw, nodes, i)
        u = (r.use1 | {"g%d" % v for v in r.vget}) & ALL_TEMP
        if x is not None:
            # Arguments of the next call were written by this function on purpose, not left there by an earlier call.
            pass
        fixed.append((frozenset(u), frozenset(ALL_TEMP) if r.jr else frozenset()))
        kill.append(r.kill1 | {"g%d" % v for v in r.vset})
    live = [(frozenset(), frozenset())] * n
    work, inq = list(range(n)), [True] * n
    while work:
        i = work.pop()
        inq[i] = False
        o, p = frozenset(), frozenset()
        for s in nodes[i].succ:
            o |= live[s][0]
            p |= live[s][1]
        new = ((o - kill[i]) | fixed[i][0], (p - kill[i]) | fixed[i][1])
        if new != live[i]:
            live[i] = new
            for q in pred[i]:
                if not inq[q]:
                    inq[q] = True
                    work.append(q)
    out = {}
    for i, r in enumerate(nodes):
        if r.skip:
            continue
        x = exits(raw, nodes, i)
        if x is None or x in ("all", "ptr"):
            continue
        if r.call is None and (r.ret or not r.succ):
            a, b = frozenset(), frozenset(ALL_TEMP)  # a tail jump: the target returns to this function's caller
        else:
            c = r.loadafter
            a, b = live[c + 1] if c != i and c + 1 < n else (frozenset(), frozenset()) if not r.succ else \
                (frozenset().union(*[live[s][0] for s in r.succ]), frozenset().union(*[live[s][1] for s in r.succ]))
        q = out.get(x, (frozenset(), frozenset()))
        out[x] = (q[0] | a, q[1] | b)
    return addr, [(k, v[0], v[1]) for k, v in out.items()]


def summary(src, cache):
    """(livein, returned, simple): the temporaries each function reads before writing them, those a caller may read after it,
    and the functions made of forward code only."""
    if os.path.exists(cache) and os.path.getmtime(cache) > max(os.path.getmtime(__file__), os.path.getmtime(E.__file__),
                                                              os.path.getmtime(os.path.join(src, E.TABLE_FILE))):
        return pickle.load(open(cache, "rb"))
    files = [os.path.join(src, f) for f in sorted(os.listdir(src)) if re.search(r"_0x[0-9a-f]+\.cpp$", f)]
    livein, deps, simple = {}, {}, set()
    with multiprocessing.Pool() as pool:
        for addr, s in pool.map(local_summary, files, chunksize=64):
            if s is None:
                livein[addr] = frozenset(ABI_ARGS)
                continue
            livein[addr], deps[addr], plain = s
            if plain and not s[1]:
                simple.add(addr)
    strict = dict(livein)
    for table, unknown in ((livein, True), (strict, False)):
        changed = True
        while changed:
            changed = False
            for addr, calls in deps.items():
                new = table[addr]
                for state, target in calls:
                    if unknown:
                        new = new | (state & reads_of(target, table))
                    elif target in table:
                        new = new | (state & table[target])
                if new != table[addr]:
                    table[addr] = new
                    changed = True
    with multiprocessing.Pool(initializer=_init, initargs=(strict,)) as pool:
        sites = dict(pool.map(_after, files, chunksize=64))
    # A function that was not understood: its calls may be followed by reads of anything a call can return.
    returned = {a: frozenset({"g2", "g3", "f0", "f1"}) for a in livein}
    returned["abi"] = frozenset({"g2", "g3", "f0", "f1"})
    # What a caller itself reads after the call.
    for calls in sites.values():
        for target, after, _ in calls or ():
            # After a call through a pointer the compiler could count on the return registers only.
            if target in returned and target != "abi":
                returned[target] = returned[target] | (after - {"g1"})
    returned = {a: v | returned["abi"] for a, v in returned.items()}
    # And, for what is read beyond the return registers, the functions it may come from: the callee's own callees. One step
    # is enough for the hand-written code that does this; compiled code reads such a register only on paths that set it.
    direct = dict(returned)
    for addr, calls in sites.items():
        extra = direct.get(addr, frozenset()) - direct["abi"]
        for target, _, through in (calls or ()) if extra else ():
            if target != "abi" and target in returned:
                returned[target] = returned[target] | (extra & through)
    result = (livein, returned, simple, facts_of(files), clobbered(files))
    pickle.dump(result, open(cache, "wb"))
    return result


_LIVEIN = None
_FACTS = None


def _facts(facts):
    global _FACTS
    _FACTS = facts


def sign_facts(path):
    """What this function passes to each callee and returns, given _FACTS."""
    addr, got = flowdata(path)
    if got is None:
        return addr, {}, False
    head, raw, nodes, resume, labels, sw = got
    st = signs(nodes, resume, labels, addr, _FACTS)
    passed, ret = {}, True
    mask = sum(1 << k for k in ARGS)
    for i, r in enumerate(nodes):
        if st[i] is None or r.skip:
            continue
        if r.jr:
            ret = ret and bool(st[i][0] >> 2 & 1)
            continue
        x = exits(raw, nodes, i)
        if x is None:
            continue
        if isinstance(x, int):
            passed[x] = passed.get(x, mask) & st[i][0]
        if r.call is None and not r.succ:
            ret = False
    return addr, passed, ret


def facts_of(files):
    """Greatest fixed point: arguments sign-extended at every direct call, $v0 sign-extended at every return."""
    byaddr = {int(re.search(r"_0x([0-9a-f]+)\.cpp$", f).group(1), 16): f for f in files}
    mask = sum(1 << k for k in ARGS)
    entry, rets = {a: mask for a in byaddr}, set(byaddr)
    known, todo, callers = {}, set(byaddr), {}
    while todo:
        with multiprocessing.Pool(initializer=_facts, initargs=((entry, rets),)) as pool:
            for addr, passed, ret in pool.map(sign_facts, [byaddr[a] for a in sorted(todo)], chunksize=32):
                known[addr] = (passed, ret)
                for t in passed:
                    callers.setdefault(t, set()).add(addr)
        new = {}
        for passed, _ in known.values():
            for t, m in passed.items():
                new[t] = new.get(t, mask) & m
        todo = set()
        for a in byaddr:
            m = new.get(a, 0)  # no direct caller: nothing known
            if m != entry[a]:
                entry[a] = m
                todo.add(a)
        gone = {a for a in rets if not known[a][1]}
        rets = rets - gone
        for a in gone:
            todo |= callers.get(a, set())
    return entry, rets


def _init(livein):
    global _LIVEIN
    _LIVEIN = livein


def _after(path):
    return after_calls((path, _LIVEIN))


def order(regs):
    return sorted(regs, key=lambda x: (x[0] not in "gh", x[0] == "a", int(re.sub(r"\D", "", x) or 99), x))


def load_of(x):
    if x == "fc":
        return "fcc = (ctx->fcr31 & 0x800000u) != 0u;"
    if x == "acc":
        return "facc = ctx->f_acc;"
    if x[0] == "f":
        return "e%s = ctx->f[%s];" % (x, x[1:])
    return "%s = PS2_EE_%s(ctx, %s);" % (x, "LO" if x[0] == "g" else "UP", x[1:])


def store_of(x, S):
    if x == "fc":
        return "ctx->fcr31 = (ctx->fcr31 & ~0x800000u) | (fcc ? 0x800000u : 0u);"
    if x == "acc":
        return "ctx->f_acc = facc;"
    if x[0] == "f":
        return "ctx->f[%s] = e%s;" % (x[1:], x)
    if x[0] == "g":
        return "PS2_EE_LO(ctx, %s) = %s;" % (x[1:], x)
    n = int(x[1:])
    return "PS2_EE_UP(ctx, %d) = %s;" % (n, hi(n, S))


def halves(regs):
    out = set()
    for x in regs:
        out.add(x)
        if x[0] == "g":
            out.add("h" + x[1:])
    return out


ALWAYS = 1 | 1 << 28 | 1 << 29 | 1 << 31  # $zero, $gp, $sp and $ra
ARGS = range(4, 12)


def signs(nodes, resume, labels, addr, facts):
    """Forward: per node (registers that hold a sign-extended 32-bit value, registers that hold a stack address), as bits.

    facts: (arguments that every caller passes sign-extended, functions whose $v0 comes back sign-extended)."""
    n = len(nodes)
    KEEP = sum(1 << k for k in SAVED)
    entry, rets = facts
    st = [None] * n

    def run(start, state):
        st[start] = state
        work = [start]
        while work:
            i = work.pop()
            S, P = st[i]
            r = nodes[i]
            if not r.skip:
                sets = r.sets
                for kind, reg, value in sets:
                    if not reg:
                        continue
                    s1, p1 = flow(value, kind, S, P)
                    if "g%d" % reg not in r.kill1:
                        s1, p1 = s1 and S >> reg & 1, p1 and P >> reg & 1
                    S = S | 1 << reg if s1 else S & ~(1 << reg)
                    P = P | 1 << reg if p1 else P & ~(1 << reg)
                for reg in r.other:
                    S &= ~(1 << reg)
                    P &= ~(1 << reg)
                if r.barrier:
                    S &= KEEP | 1
                    P &= KEEP
                    if r.call in rets:
                        S |= 1 << 2
            S |= ALWAYS
            P |= 1 << 29
            r.S_after = S
            for s in r.succ:
                new = (S, P) if st[s] is None else (S & st[s][0], P & st[s][1])
                if new != st[s]:
                    st[s] = new
                    work.append(s)
    run(0, (ALWAYS | entry.get(addr, 0), 1 << 29))
    # A resume point that nothing else reaches: ctx holds whole registers, nothing is known about them.
    for _, l in resume:
        if st[labels[l]] is None:
            run(labels[l], (ALWAYS, 1 << 29))
    return st


def clobbered_one(path):
    """(address, saved registers the function writes without putting them back, saved registers it puts back, direct callees)."""
    text = open(path).read()
    a = int(re.search(r"_0x([0-9a-f]+)\.cpp$", path).group(1), 16)
    wrote = {"g" + k for k in re.findall(r"SET_GPR_\w+\(ctx, (1[6-9]|2[0-3]|28|30),", text)}
    wrote |= {"f" + k for k in re.findall(r"ctx->f\[(2\d|3[01])\] = ", text)}
    wrote |= {"f" + k for k in re.findall(r"memcpy\(&ctx->f\[(2\d|3[01])\]", text)}
    kept = {"g" + k for k in re.findall(r"WRITE(?:128|64)\(ADD32\(GPR_U32\(ctx, 29\), \d+\), GPR_(?:VEC|U64)\(ctx, (\d+)\)\)", text)}
    back = {"g" + k for k in re.findall(r"SET_GPR_(?:VEC|U64)\(ctx, (\d+), READ(?:128|64)\(ADD32\(GPR_U32\(ctx, 29\), \d+\)\)\)", text)}
    fkept = {"f" + k for k in re.findall(r"float f = ctx->f\[(\d+)\]; uint32_t bits; std::memcpy\(&bits, &f, sizeof\(bits\)\); WRITE32\(ADD32\(GPR_U32\(ctx, 29\)", text)}
    fback = {"f" + k for k in re.findall(r"READ32\(ADD32\(GPR_U32\(ctx, 29\), \d+\)\); float f; std::memcpy\(&f, &bits, sizeof\(f\)\); ctx->f\[(\d+)\] = f;", text)}
    safe = (kept & back) | (fkept & fback)
    calls = {int(x, 16) for x in re.findall(r"dispatchGuestBranch\(rdram, ctx, (0x[0-9A-Fa-f]+)u", text)}
    if re.search(r"ps2_stubs|ps2_syscalls", text):
        calls = set()  # a native stub: it returns through $ra and leaves the rest alone
    return a, frozenset(wrote - safe), frozenset(safe), calls


def clobbered(files):
    """{address: saved registers a call to it may change}. Compiled code never does; hand-written code may."""
    with multiprocessing.Pool() as pool:
        rows = pool.map(clobbered_one, files, chunksize=64)
    own = {a: w for a, w, _, _ in rows}
    out = dict(own)
    changed = True
    while changed:
        changed = False
        for a, w, safe, calls in rows:
            new = out[a].union(*[out.get(c, frozenset()) - safe for c in calls]) if calls else out[a]
            if new != out[a]:
                out[a] = new
                changed = True
    return {a: v for a, v in out.items() if v}


def loop_weight(nodes):
    """How often each node runs, as far as the nesting of backward branches tells: 8 times per level."""
    n = len(nodes)
    depth = [0] * (n + 1)
    heads = {}
    for i, r in enumerate(nodes):
        for s in r.succ:
            if s <= i:
                heads[s] = max(heads.get(s, 0), i)
    for s, i in heads.items():
        depth[s] += 1
        depth[i + 1] -= 1
    d, out = 0, []
    for i in range(n):
        d += depth[i]
        out.append(8 ** min(d, 4))
    return out


ACCESS_RE = re.compile(r"(?<![A-Z_])(READ|WRITE)(8|16|32|64|128)\(ADD32\((g\d+), (\d+)\)")
STACK_RE = re.compile(r"\bS(READ|WRITE)(8|16|32|64)\(ADD32\(g29, (\d+)\)")
STACK128_RE = (re.compile(r"SWRITE128\(ADD32\(g29, (\d+)\), GPR_VEC\(ctx, (\d+)\)\);"),
               re.compile(r"SET_GPR_VEC\(ctx, (\d+), SREAD128\(ADD32\(g29, (\d+)\)\)\);"))
NOT_PLAIN_RE = re.compile(r"\b(goto|return|if|switch|case|jumpTarget|ee_call|runtime|do|while|for)\b|_leaf\(|const bool|ctx->pc|^\w+:|^#|//")
DEF_RE = re.compile(r"\b(g\d+) = ")
FAR = 32768  # PS2_RAM_TAIL bytes follow main RAM


def plain(line):
    t = line.strip()
    return t.endswith(("; }", ";", "};")) and t.count("{") == t.count("}") and t.count("(") == t.count(")") and not NOT_PLAIN_RE.search(t)


def group_accesses(lines):
    """Straight-line statements that go through the same few registers: test those registers once, then use plain pointers. The
    statements as they were follow for when one of them points at a register or the scratchpad."""
    out, i, n = [], 0, len(lines)
    while i < n:
        j = i
        while j < n and plain(lines[j]):
            j += 1
        if j == i:
            out.append(lines[i])
            i += 1
        else:
            out += group_run(lines[i:j])
            i = j
    return out


def usable(m):
    return int(m.group(4)) < FAR


def group_run(run):
    n = len(run)
    defs = [set(DEF_RE.findall(l)) for l in run]
    uses = [[m for m in ACCESS_RE.finditer(l) if usable(m)] for l in run]
    # A register loaded here and used twice or more: a new group starts after the load.
    cuts = {0, n}
    for k in range(n):
        for b in defs[k]:
            count = 0
            for q in range(k + 1, n):
                count += sum(m.group(3) == b for m in uses[q])
                if b in defs[q]:
                    break
            if count >= 2:
                cuts.add(k + 1)
    cuts = sorted(cuts)
    out = []
    for a, b in zip(cuts, cuts[1:]):
        out += group_segment(run[a:b], defs[a:b], uses[a:b])
    return out


def group_segment(seg, defs, uses):
    gone, good = set(), []
    for k in range(len(seg)):
        good.append({m.start() for m in uses[k] if m.group(3) not in gone})
        gone |= defs[k]
    hit = [k for k in range(len(seg)) if good[k]]
    if sum(map(len, good)) < 2:
        return seg
    a, b = hit[0], hit[-1] + 1
    bases = []
    for k in range(a, b):
        for m in uses[k]:
            if m.start() in good[k] and m.group(3) not in bases:
                bases.append(m.group(3))
    pointers = set()

    def fast(k):
        def one(m):
            if m.start() not in good[k]:
                return m.group(0)
            if m.group(2) == "128":
                return "P%s128(%s, %su" % (m.group(1), m.group(3), m.group(4))
            pointers.add(m.group(3))
            return "P%s%s(p%s + %s" % (m.group(1), m.group(2), m.group(3)[1:], m.group(4))
        return ACCESS_RE.sub(one, seg[k])
    quick = [fast(k) for k in range(a, b)]
    # PREAD128(g, off) has taken the closing bracket of ADD32() along.
    top = ["    if (PS2_LIKELY((%s) < PS2_RAM_SIZE)) {" % " | ".join(bases)]
    top += ["        uint8_t *const p%s = ps2EePtr(rdram, %s);" % (x[1:], x) for x in bases if x in pointers]
    return seg[:a] + top + ["    " + l for l in quick] + ["    } else {"] + ["    " + l for l in seg[a:b]] + ["    }"] + seg[b:]


def stack_pointer(lines):
    """Accesses to the stack through one pointer, set wherever $sp changes. Returns the lines and whether it is needed."""
    count = sum(len(STACK_RE.findall(l)) + sum(len(x.findall(l)) for x in STACK128_RE) for l in lines)
    if count < 3:
        return lines, False
    out = []
    for l in lines:
        l = STACK_RE.sub(lambda m: "P%s%s(stack + %s" % (m.group(1), m.group(2), m.group(3)), l)
        l = STACK128_RE[0].sub(r"ps2EeCopy16(stack + \1, &ctx->r[\2]);", l)
        l = STACK128_RE[1].sub(r"ps2EeCopy16(&ctx->r[\1], stack + \2);", l)
        out.append(l)
        if re.search(r"\bg29 = ", l):
            out.append("    stack = ps2EeStack(rdram, g29);")
    return out, True


def optimise(text, info, leaves):
    livein, returned, facts, clobbers = info
    sig, body, entry = body_of(text)
    name = sig.group(1)
    head, raw, nodes, resume, labels, sw = parse(body)
    n = len(nodes)
    pred = order_nodes(nodes)
    addr = int(re.search(r"_0x([0-9a-f]+)$", name).group(1), 16)

    for r in nodes:
        if r.barrier and r.gen1:
            raise Unknown("call that writes a register")
        r.isleaf = r.call in leaves
    st = signs(nodes, resume, labels, addr, facts)
    for i, r in enumerate(nodes):
        r.S, r.P = st[i] or (1, 1 << 29)

    everything = set()
    for r in nodes:
        r.use, r.gen = set(), set()
        if not r.skip:
            emit(r, {"g%d" % k for k in range(32)} | {"h%d" % k for k in range(32)}, False)
            everything |= r.use | r.gen
        everything |= halves({"g%d" % v for v in r.vget | r.vset})
        r.kill = halves(r.kill1) | halves({"g%d" % v for v in r.vset})
        # A write whose value reads the register itself.
        if not r.simple:
            r.kill = set(r.kill)
    # Forward: halves that may differ from ctx.
    saved = {"g%d" % k for k in SAVED} | {"h%d" % k for k in SAVED} | {"f%d" % k for k in SAVED_F}
    back = saved | halves(returned.get(addr, ALL_TEMP))

    def forward(through_regs):
        dirty = [set() for _ in range(n)]
        out = [None] * n
        pending = [True] * n
        work = list(reversed(range(n)))
        while work:
            i = work.pop()
            pending[i] = False
            r = nodes[i]
            v = halves({"g%d" % x for x in r.vget | r.vset})
            d = set() if r.barrier else dirty[i] - v
            d |= r.gen - halves({"g%d" % x for x in r.vset}) - through_regs
            if d == out[i]:
                continue
            out[i] = d
            for s in r.succ:
                if not d <= dirty[s]:
                    dirty[s] |= d
                    if not pending[s]:
                        pending[s] = True
                        work.append(s)
        return dirty

    # A saved register is stored where it changes when that is cheaper than storing it at every call where it may have changed.
    dirty = forward(frozenset())
    weight = loop_weight(nodes)
    cost = {}
    for i, r in enumerate(nodes):
        for x in dirty[i] & saved if r.barrier else ():
            cost[x] = cost.get(x, 0) + weight[i]
    for i, r in enumerate(nodes):
        for x in r.gen & saved if not r.skip and r.succ else ():
            if x in cost:
                cost[x] -= weight[i]
    # Both halves the same way: they are stored together.
    onwrite = frozenset(x for x in cost if cost[x] > 0 and (x[0] == "f" or cost.get(("h" if x[0] == "g" else "g") + x[1:], 1) > 0))
    onwrite = frozenset(x for x in onwrite if x[0] == "f" or (("h" if x[0] == "g" else "g") + x[1:]) in onwrite)
    if any(r.gen & onwrite and (not r.succ or r.barrier or r.check or r.ret) for r in nodes):
        onwrite = frozenset()
    if onwrite:
        dirty = forward(onwrite)
    # The return inside "if (!ee_call(...)) {" and "if (checkpoint) {".
    inside = {}
    for i, r in enumerate(nodes):
        if (r.barrier or r.check) and raw[i].strip().endswith("{") and not r.skip:
            inside[i + 1] = i
    # Backward: temporaries that, left in ctx here, can reach this function's caller (through calls that do not write them).
    through = [frozenset()] * n
    pending = [True] * n
    work = list(range(n))
    outward = frozenset(back - saved)
    direct = {r.call: frozenset(halves(livein.get(r.call, ()))) for r in nodes if isinstance(r.call, int)}
    while work:
        i = work.pop()
        pending[i] = False
        r = nodes[i]
        t = outward if r.jr else frozenset().union(*[through[s] for s in r.succ]) - r.kill
        if isinstance(r.call, int):
            t = t | direct.get(r.call, frozenset())
        if t != through[i]:
            through[i] = t
            for p in pred[i]:
                if not pending[p]:
                    pending[p] = True
                    work.append(p)
    # Backward: halves read later, by this function or from ctx.
    live = [set() for _ in range(n)]
    liveout = [set() for _ in range(n)]
    pcin = [False] * n
    pcout = [False] * n
    flush = [set() for _ in range(n)]
    pending, done = [True] * n, [False] * n
    work = list(range(n))
    while work:
        i = work.pop()
        pending[i] = False
        r = nodes[i]
        o, po = set(), False
        for s in r.succ:
            o |= live[s]
            po = po or pcin[s]
        if not r.succ:
            po = True
        f = set()
        if r.barrier:
            f = set(dirty[i])
            if r.call is not None:
                reads = PTR_ARGS if r.call == "abi" else reads_of(r.call, livein)
                c = r.loadafter
                later = (live[c + 1] | through[c + 1]) if c + 1 < n else o
                f &= saved | halves(reads) | later
        elif r.ret:
            f = set(dirty[i])
            if r.jr:
                f &= back
        elif not r.succ and not r.ends:
            f = set(dirty[i] | r.gen)
        else:
            f = dirty[i] & halves({"g%d" % x for x in r.vget | r.vset})
        flush[i] = f
        if onwrite and not r.skip and r.gen & onwrite:
            o = o | {("g" + x[1:]) if x[0] == "h" and r.S_after >> int(x[1:]) & 1 else x for x in r.gen & onwrite}
        liveout[i], pcout[i] = o, po
        reads = {("g" + x[1:]) if x[0] == "h" and r.S >> int(x[1:]) & 1 else x for x in f}
        li = set() if r.barrier else o - r.kill
        if r.barrier and not r.ends and r.call is not None and r.call != "all":
            # Locals of saved registers stay good across the call, see `after` below.
            lost = clobbers.get(r.call, frozenset()) if isinstance(r.call, int) else frozenset()
            c = r.loadafter
            li |= ((live[c + 1] if c + 1 < n else o) if c != i else o) & (saved - halves(lost))
        li |= r.use | reads
        call = r.call is not None
        if r.skip:
            pi = po
        elif r.pcset:
            pi = "ctx->pc" in r.src.split("=", 1)[1]
        else:
            pi = r.pcuse or r.ret or (r.barrier and not call) or (po and not call)
        if done[i] and li == live[i] and pi == pcin[i]:
            continue
        done[i] = True
        live[i], pcin[i] = li, pi
        for p in pred[i]:
            if not pending[p]:
                pending[p] = True
                work.append(p)

    isleaf = addr in leaves
    # Text.
    lines = []
    declared = set()
    after = {}
    keep = {"g29"} | {"h29"}
    for i, r in enumerate(nodes):
        if r.skip:
            continue
        if r.barrier and not r.ends:
            c = r.loadafter
            later = liveout[i] if c == i else (live[c + 1] if c + 1 < n else set())
            got = set(later)
            if r.call is not None:
                got -= keep
                if r.call != "all":
                    lost = clobbers.get(r.call, frozenset()) if isinstance(r.call, int) else frozenset()
                    got -= saved - halves(lost)
            after[c] = " ".join(load_of(x) for x in order(got))
        elif r.vset and halves({"g%d" % v for v in r.vset}) & liveout[i]:
            after[i] = " ".join(load_of(x) for x in order(halves({"g%d" % v for v in r.vset}) & liveout[i]))
    skip = set()
    for i, r in enumerate(nodes):
        if r.skip or i in skip:
            continue
        t = raw[i].strip()
        if st[i] is None and not E.LABEL_RE.match(t) and t not in ("}", "{", "return;") and not t.endswith("{"):
            continue  # not reached
        if flush[i] and not (r.barrier and i in inside):
            lines.append("    " + " ".join(store_of(x, r.S) for x in order(flush[i])))
        if r.pcset and (not pcout[i] or isleaf):
            pass
        elif r.pcset and i + 1 < n and nodes[i + 1].check:
            pass  # goes into the checkpoint's block
        elif r.check:
            lines.append(r.src)
            if i and nodes[i - 1].pcset:
                lines.append(raw[i - 1])
        else:
            s = emit(r, liveout[i] | {x for x in r.gen if not r.succ}, False)
            if r.isleaf and "ee_call(" in s:
                lines.append("    %s_leaf(rdram, ctx, runtime);" % leaves[r.call])
                skip |= {i + 1, i + 2}
                if after.get(r.loadafter):
                    lines.append("    " + after[r.loadafter])
                continue
            if isleaf and "jumpTarget" in s:
                pass
            elif s.strip() not in ("(void)0;", ";", "(void)(0u);"):
                lines.append(s)
        if after.get(i):
            lines.append("    " + after[i])
        if onwrite and r.gen & onwrite:
            lines.append("    " + " ".join(store_of(x, r.S_after) for x in order(r.gen & onwrite)))
    lines, stacked = stack_pointer(group_accesses(lines))
    text2 = "\n".join(lines)
    names = set(re.findall(r"\b([gh]\d+)\b", text2))
    fnames = set(re.findall(r"\be(f\d+)\b", text2))
    top = list(head)
    entrylive = live[0]
    resumelive = set()
    for _, l in resume:
        resumelive |= live[labels[l]]
    names |= {x for x in resumelive | entrylive if x[0] in "gh"}
    fnames |= {x for x in resumelive | entrylive if re.match(r"f\d", x)}
    decl = []
    if names:
        decl.append("    uint32_t " + ", ".join(order(names)) + ";")
    if fnames:
        decl.append("    float " + ", ".join("e" + x for x in order(fnames)) + ";")
    if re.search(r"\bfacc\b", text2) or "acc" in resumelive | entrylive:
        decl.append("    float facc;")
    if re.search(r"\bfcc\b", text2) or "fc" in resumelive | entrylive:
        decl.append("    bool fcc;")
    if stacked:
        decl.append("    uint8_t *stack;")
        names.add("g29")
    top += decl
    if resume and entry:
        top.append("    if (ctx->pc != %su) [[unlikely]] {" % entry)
        top.append("        " + " ".join(load_of(x) for x in order(resumelive)))
        if stacked:
            top.append("        stack = ps2EeStack(rdram, PS2_EE_LO(ctx, 29));")
        top.append("        switch (ctx->pc) {")
        top += ["            case %su: goto %s;" % x for x in resume]
        top.append("            default: break;")
        top.append("        }")
        top.append("    }")
    elif resume:
        raise Unknown("no entry")
    if entrylive:
        top.append("    " + " ".join(load_of(x) for x in order(entrylive)))
    if stacked:
        top.append("    stack = ps2EeStack(rdram, PS2_EE_LO(ctx, 29));")
    pre = text[:sig.start()].replace('#include "ps2_runtime.h"\n', '#include "ps2_runtime.h"\n#include "ps2_ee_locals.h"\n', 1)
    used = {leaves[r.call] for r in nodes if r.isleaf}
    pre += "".join("void %s_leaf(uint8_t* rdram, R5900Context* ctx, PS2Runtime *runtime);\n" % x for x in sorted(used))
    if isleaf:
        return pre + "void %s_leaf(uint8_t* rdram, R5900Context* ctx, PS2Runtime *runtime) {\n" % name + \
            "\n".join(top) + "\n" + text2 + "\n}\n" + sig.group(0) + \
            "    const uint32_t returnPc = PS2_EE_LO(ctx, 31);\n    %s_leaf(rdram, ctx, runtime);\n    ctx->pc = returnPc;\n}\n" % name
    return pre + sig.group(0) + "\n".join(top) + "\n" + text2 + "\n}\n"


def leaf_names(src, info, chosen, excluded):
    """Functions of forward code only, ending in "jr $ra": {address: name}."""
    out = {}
    for f in chosen:
        m = re.search(r"_0x([0-9a-f]+)$", f)
        a = int(m.group(1), 16)
        if a not in info[2] or a in excluded:
            continue
        t = open(os.path.join(src, f + ".cpp")).read()
        try:
            _, body, _ = body_of(t)
            _, raw, nodes, resume, _, _ = parse(body)
        except Unknown:
            continue
        ok = all(r.jr or not r.ret for r in nodes) and any(r.jr for r in nodes) and "$ra" not in \
            re.sub(r"(?i)jr +\$ra", "", t)
        # Something after the last return (padding, an alternate entry) must not fall out of the function.
        if ok and not resume:
            out[a] = f
    return out


def one(args):
    src, dst, info, leaves = args
    text = open(src).read()
    try:
        return os.path.basename(src)[:-4], None, optimise(text, info, leaves)
    except Unknown as e:
        try:
            return os.path.basename(src)[:-4], str(e), E.transform_file(text, False)
        except Unknown:
            return os.path.basename(src)[:-4], str(e), text


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--list", required=True, help="functions to optimise, one name per line")
    ap.add_argument("--cache", default=None)
    ap.add_argument("--speed", type=int, default=400, help="how many of them, from the top, to build for speed")
    a = ap.parse_args()
    info = summary(a.src, a.cache or os.path.join(a.dst, ".ee_summary"))
    chosen = [l.strip() for l in open(a.list) if l.strip() and not l.startswith("#")]
    chosen = [c for c in chosen if os.path.exists(os.path.join(a.src, c + ".cpp"))]
    leaves = leaf_names(a.src, info, chosen, set())
    small_info = (info[0], info[1], info[3], info[4])
    with multiprocessing.Pool(initializer=_share, initargs=(small_info, leaves)) as pool:
        got = pool.map(_one, [os.path.join(a.src, c + ".cpp") for c in chosen], chunksize=8)
    bad = {}
    os.makedirs(os.path.join(a.dst, "hot"), exist_ok=True)
    for name, why, text in got:
        if why:
            bad.setdefault(why, []).append(name)
        # The checkpoint's common case in line.
        text = text.replace("runtime->eeCheckpointDue()", "ps2EeDue(runtime)") if "ps2_ee_locals.h" in text else text
        write(os.path.join(a.dst, "hot", name + ".cpp"), text)
        if os.path.exists(os.path.join(a.dst, name + ".cpp")):
            os.remove(os.path.join(a.dst, name + ".cpp"))
    # Built in groups, the hottest first, so that they lie together in the program. The build optimises eespeed_* for speed and
    # eesize_* for size.
    wanted = set()
    for kind, names in (("eespeed", chosen[:a.speed]), ("eesize", chosen[a.speed:])):
        for k in range(0, len(names), GROUP):
            f = "%s_%03d.cpp" % (kind, k // GROUP)
            wanted.add(f)
            write(os.path.join(a.dst, f), "".join('#include "hot/%s.cpp"\n' % x for x in names[k:k + GROUP]))
    for f in os.listdir(a.dst):
        if re.fullmatch(r"ee(speed|size)_\d+\.cpp", f) and f not in wanted:
            os.remove(os.path.join(a.dst, f))
    for f in os.listdir(os.path.join(a.dst, "hot")):
        if f[:-4] not in set(chosen):
            os.remove(os.path.join(a.dst, "hot", f))
    print("ee_opt: %d of %d functions, %d leaves; left alone: %s" % (len(got) - sum(map(len, bad.values())), len(chosen), len(leaves),
                                                                     {k: (len(v), v[:3]) for k, v in bad.items()}))


GROUP = 8  # functions per source file


def write(path, text):
    if not os.path.exists(path) or open(path).read() != text:
        open(path, "w").write(text)


def _share(info, leaves):
    global _INFO
    _INFO = (info, leaves)


def _one(path):
    return one((path, None, _INFO[0], _INFO[1]))


if __name__ == "__main__":
    sys.exit(main())
