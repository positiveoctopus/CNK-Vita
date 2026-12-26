#!/usr/bin/env python3
"""Write C++ for whole sections of VU1 microcode.

    tools/vu1_sections.py game/disc/SLES_515.11 patches/vu1_entries.txt generated/vu1sec
    tools/vu1_sections.py --entries game/disc/SLES_515.11 generated/vu1 patches/vu1_entries.txt

The game keeps a library of VU1 routines in its executable and links those a material needs into VU1 memory at run time,
wherever there is room: above 0x260 the same routine is at another address in every race. So this compiles the library,
not images of VU1 memory, and the code is relative to the address the section is entered at (S.pc); Vu1Aot::bindImage finds
the sections by their contents.

The game's VU1 programs enter at a few addresses and go from one routine to the next with JR. A section is everything
reachable from such an address without a JR (returns from BAL inside the section excepted). It becomes one C++ function:
VF, VI, ACC, Q and the clip flags are local variables across its branches and loops, where the blocks of vu1_fast.py
load and store them all around every branch.

  vu1_entries.txt   where in the library sections begin, besides after every JR and JALR: offsets that --entries finds from the
                    blocks PS2X_VU1_AOT_EMIT wrote in some races

The pipeline is followed along the branches: a block is generated once for every state it is entered in (which DIV, CLIP
or FMAC results are still in flight, and for how long). Which lanes are still needed is worked out over the section, so
".xyz" operations seldom have to preserve w. Operands and results are not clamped to the VU's largest value: NEON flushes
denormals as the VU does, divisions are clamped, and vu1Replay compares the packets with the interpreter's.
Both the inputs and the output are derived from the game: never commit them.
"""
import glob
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vu1_fast as F

ENTRIES = (0x0, 0x80, 0x1D0, 0x230)  # MSCAL addresses the game uses
PER_FILE = 6
LIBRARY, LIBRARY_SIZE = 0x5F4210, 0x12170  # guest address of the routines in SLES_515.11
MAX_STATES = 12
_lower, _upper = {}, {}


def dec_lower(lo, up):
    if up >> 31:
        o = F.Op()
        o.kind = "loi"
        o.a = dict(w=lo)
        return o
    if lo not in _lower:
        _lower[lo] = F.lower(lo)
    return _lower[lo]


def dec_upper(up):
    u = up & 0x7FFFFFF
    if u not in _upper:
        _upper[u] = F.upper(u)
    if up & 0x18000000:
        raise F.Unsupported("D/T bit")
    return _upper[u]


def target_of(pc, o):
    t = pc + 8 + o.a["imm"] * 8
    if t < 0:
        raise F.Unsupported("branch out of the library")
    return t


# --- which sections exist -------------------------------------------------------------------------------------------
def find_roots(im, blocks):
    """The entries among the blocks seen: those no other one leads to."""
    size, here = len(im) // 2 * 8, {}
    first = {}
    for pc in range(0, size, 8):
        first.setdefault(im[pc // 4:pc // 4 + 2], []).append(pc)
    for w in blocks:
        for pc in first.get(w[:2], ()):
            if im[pc // 4:pc // 4 + len(w)] == w:
                here[pc] = max(here.get(pc, 0), len(w) // 2)
    edges = {}
    for pc, n in here.items():
        out = [pc + 8 * n]
        if n >= 2:
            a = pc + 8 * (n - 2)
            if im[a // 4 + 1] >> 30 & 1:
                out = []
            else:
                try:
                    o = dec_lower(im[a // 4], im[a // 4 + 1])
                except F.Unsupported:
                    o = F.Op()
                if o.kind == "branch":
                    c = o.a["cond"]
                    out = [] if c in ("jr", "jalr") else [target_of(a, o)] if c == "b" else [target_of(a, o), a + 16]
        edges[pc] = [t for t in out if t in here]
    reach = {}
    for p in here:
        s, st = set(), [p]
        while st:
            for t in edges[st.pop()]:
                if t not in s:
                    s.add(t)
                    st.append(t)
        reach[p] = s
    return sorted(p for p in here if not any(p in reach[q] and q not in reach[p] for q in here if q != p)
                  and p == min([q for q in reach[p] if p in reach[q]] + [p]))


def implied_roots(im):
    """What follows the end of a routine (JR, B or the E bit) begins another; what follows a JALR is where that returns."""
    out = set(ENTRIES)
    for pc in range(0, len(im) * 4 - 24, 8):
        lo, up = im[pc // 4], im[pc // 4 + 1]
        try:
            o = dec_lower(lo, up)
        except F.Unsupported:
            continue
        cond = o.a.get("cond") if o.kind == "branch" else None
        if cond == "jalr":
            out.add(pc + 16)
        elif cond in ("jr", "b") or up >> 30 & 1:
            a = pc + 16
            while a % 16 or (im[a // 4] == 0x8000033C and im[a // 4 + 1] & 0x7FFFFFF == 0x2FF and a < len(im) * 4 - 16):
                a += 8
            out.add(a)
    return out


def section_words(im, start):
    seen, st = {}, [start]
    while st:
        pc = st.pop()
        while pc not in seen:
            if pc + 16 > len(im) * 4:
                raise F.Unsupported("runs out of the library")
            lo, up = im[pc // 4], im[pc // 4 + 1]
            seen[pc] = (lo, up)
            dec_upper(up)
            o = dec_lower(lo, up)
            branch = o.kind == "branch"
            if branch or up >> 30 & 1:
                d = pc + 8
                seen.setdefault(d, (im[d // 4], im[d // 4 + 1]))
                dec_upper(im[d // 4 + 1])
                if dec_lower(im[d // 4], im[d // 4 + 1]).kind == "branch":
                    raise F.Unsupported("branch in delay slot")
                if up >> 30 & 1:
                    if branch:
                        raise F.Unsupported("branch with E bit")
                    break
                c = o.a["cond"]
                if c in ("jr", "jalr"):
                    break
                st.append(target_of(pc, o))
                if c == "b":
                    break
                pc += 16
                continue
            pc += 8
    return seen


# --- one section ----------------------------------------------------------------------------------------------------
class Section:
    def __init__(self, start, words, index):
        self.start, self.w, self.index = start, words, index
        self.blocks = {}   # pc -> list of (pc, U, L)
        self.succ = {}     # pc -> [(kind, target)]
        self.vf, self.vi = set(), set()       # used
        self.vfd, self.vid = set(), set()     # written
        self.acc = self.accd = self.idirty = False
        self.versions, self.order = {}, []
        self.vars = set()

    def where(self, pc):
        return "((B + 0x%xu) & 0x3FFFu)" % ((pc - self.start) & 0x3FFF)

    def build(self):
        w = self.w
        ops = {pc: (dec_upper(u), dec_lower(l, u)) for pc, (l, u) in w.items()}
        leaders, returns, links = {self.start}, set(), set()
        for pc, (U, L) in ops.items():
            if L.kind == "branch":
                c = L.a["cond"]
                if c not in ("jr", "jalr"):
                    leaders.add(target_of(pc, L))
                if c == "bal":
                    returns.add(pc + 16)
                    links.add(L.viw)
                if c not in ("jr", "jalr", "b"):
                    leaders.add(pc + 16)
        leaders = {l for l in leaders if l in w}
        self.readsflags = any(L.kind in ("fmeq", "fmand", "fmor", "fsand") for _, L in ops.values())
        self.readsdi = any(L.kind == "fsand" for _, L in ops.values())
        todo, done = [self.start], set()
        while todo:
            b = todo.pop()
            if b in done:
                continue
            done.add(b)
            pairs, pc = [], b
            while True:
                if pc not in w:
                    raise F.Unsupported("section runs off")
                U, L = ops[pc]
                pairs.append((pc, U, L))
                ebit = w[pc][1] >> 30 & 1
                if ebit or L.kind == "branch":
                    pairs.append((pc + 8,) + ops[pc + 8])
                    if w[pc + 8][1] >> 30 & 1:
                        raise F.Unsupported("E bit in delay slot")
                    if ebit:
                        self.succ[b] = [("end", pc + 16)]
                    else:
                        c = L.a["cond"]
                        if c in ("jr", "jalr"):
                            cand = sorted(returns & leaders) if c == "jr" and L.a["is_"] in links else []
                            self.succ[b] = [("case", t) for t in cand] + [("jr", None)]
                        elif c in ("b", "bal"):
                            self.succ[b] = [("go", target_of(pc, L))]
                        else:
                            self.succ[b] = [("taken", target_of(pc, L)), ("go", pc + 16)]
                    break
                pc += 8
                if pc in leaders:
                    self.succ[b] = [("go", pc)]
                    break
            self.blocks[b] = pairs
            todo += [t for k, t in self.succ[b] if k in ("go", "taken", "case")]
        self.liveness()
        self.flow()

    # Lanes needed after every pair: {pc: {reg: lanes}}; ACC is register "a".
    def liveness(self):
        full = {r: 0xF for r in range(1, 32)}
        full["a"] = 0xF
        livein = {b: {} for b in self.blocks}
        self.after = {}
        changed = True
        while changed:
            changed = False
            for b in sorted(self.blocks, reverse=True):
                live = {}
                for k, t in self.succ[b]:
                    for r, l in (full if k in ("end", "jr") else livein[t]).items():
                        live[r] = live.get(r, 0) | l
                for pc, U, L in reversed(self.blocks[b]):
                    self.after[(b, pc)] = dict(live)
                    sup = U.vfw and L.vfw and U.vfw[0] == L.vfw[0]
                    for o in (U, L):
                        if o.vfw and not (o is L and sup):
                            live[o.vfw[0]] = live.get(o.vfw[0], 0) & ~o.vfw[1]
                    if U.accw:
                        live["a"] = live.get("a", 0) & ~U.accw
                    for o in (U, L):
                        for r, l in o.vfr:
                            if r:
                                live[r] = live.get(r, 0) | l
                    if U.accr:
                        live["a"] = live.get("a", 0) | U.accr
                live = {r: l for r, l in live.items() if l}
                if live != livein[b]:
                    livein[b] = live
                    changed = True

    # --- versions of the blocks
    CLEAN = ((), (), 0, 0, 0, (), (), (), (), None)

    def flow(self):
        todo = [(self.start, self.CLEAN)]
        count = {}
        self.names = {}
        while todo:
            key = todo.pop()
            if key in self.names:
                continue
            count[key[0]] = count.get(key[0], 0) + 1
            if count[key[0]] > MAX_STATES:
                raise F.Unsupported("too many pipeline states")
            self.names[key] = "L%x_%d" % (key[0], count[key[0]])
            code, nexts = Gen(self, key).run()
            self.versions[key] = (code, nexts)
            self.order.append(key)
            todo += [n[2] for n in reversed(nexts) if n[2]]

    def emit(self):
        i = self.index
        o = []
        pcs = sorted(self.w)
        ranges = []
        for pc in pcs:
            if ranges and ranges[-1][1] == pc:
                ranges[-1][1] = pc + 8
            else:
                ranges.append([pc, pc + 8])
        words = [x for pc in pcs for x in self.w[pc]]
        o.append("const uint32_t kWords%d[] = {%s};" % (i, ", ".join("0x%08xu" % x for x in words)))
        o.append("const int16_t kRanges%d[] = {%s};" % (i, ", ".join("%d, %d" % (a - self.start, b - self.start) for a, b in ranges)))
        o.append("int section%d(VU1Interpreter &v, uint8_t *vuData, uint32_t, GS &, PS2Memory *, uint64_t budgetEnd)\n{" % i)
        o.append("    A::enter(v);\n    VU1State &S = A::st(v);\n    const uint64_t C = A::cyc(v);\n    A::commitAt(v, C + 64u);\n    const uint32_t B = S.pc; (void)B; // where the section was loaded")
        o.append("    const V4 kVf0 = {0.0f, 0.0f, 0.0f, 1.0f}; (void)kVf0;")
        for r in sorted(self.vf):
            o.append("    V4 f%d = load(S.vf[%d]);" % (r, r))
        if self.acc:
            o.append("    V4 acc = load(S.acc);")
        for r in sorted(self.vi):
            o.append("    int32_t i%d = S.vi[%d];" % (r, r))
        decl = {"q": "float q = S.q", "p": "float p = S.p", "c": "uint32_t c = S.clip & 0xFFFFFFu", "si": "float si = S.i",
                "m": "uint32_t m = (S.mac & 0xFFFFu) | ((S.status & 0xFu) << 16)", "dq": "uint32_t dq = S.status & 0x30u"}
        for x in sorted(self.vars | {"q"}):
            if x in decl:
                o.append("    %s;" % decl[x])
            elif x[0] == "o":
                o.append("    int32_t %s = 0;" % x)
            elif x[:2] in ("cp", "mp", "dq"):
                o.append("    uint32_t %s = 0u;" % x)
            else:
                o.append("    float %s = 0.0f;" % x)
        o.append("    uint32_t npc; int rc = A::kContinue; int32_t fuel = 200000;")
        labels = {n[2] for _, ns in self.versions.values() for n in ns if n[2]}
        for j, key in enumerate(self.order):
            code, nexts = self.versions[key]
            if key in labels:
                o.append("%s:" % self.names[key])
            o.append("    {")
            o += ["        " + l for l in code]
            nextkey = self.order[j + 1] if j + 1 < len(self.order) else None
            for kind, text, tk in nexts:
                if kind == "exit":
                    o.append("        " + text)
                    continue
                go = "goto %s;" % self.names[tk]
                if tk[0] <= key[0]:
                    go = "{ if (--fuel < 0) { npc = %s; rc = A::kExit; goto done; } goto %s; }" % (self.where(tk[0]), self.names[tk])
                if text:
                    o.append("        if (%s) %s" % (text, go))
                elif tk != nextkey or tk[0] <= key[0]:
                    o.append("        " + go)
            o.append("    }")
        o.append("done:")
        for r in sorted(self.vfd):
            o.append("    store(S.vf[%d], f%d);" % (r, r))
        if self.accd:
            o.append("    store(S.acc, acc);")
        for r in sorted(self.vid):
            o.append("    S.vi[%d] = static_cast<int16_t>(i%d);" % (r, r))
        o.append("    S.q = q;")
        if "p" in self.vars:
            o.append("    S.p = p;")
        if "si" in self.vars:
            o.append("    S.i = si;")
        if "c" in self.vars:
            o.append("    S.clip = c; A::workingClip(v) = c;")
        if "m" in self.vars:
            o.append("    A::setMac(v, m);")
        if "dq" in self.vars:
            o.append("    S.status = (S.status & 0xFCFu) | dq | (dq << 6);")
        o.append("    S.pc = npc;\n    A::branchBackupClear(v);")
        o.append("    A::finish(v, rc == A::kExit ? budgetEnd : C + 16u);\n    A::pairsRun(v) = 1u;\n    return rc;\n}")
        o.append("const Vu1SectionInfo kInfo%d = {0x%xu, %du, kRanges%d, kWords%d, &section%d};" % (i, self.start, len(ranges), i, i, i))
        o.append("Vu1SectionRegistrar kRegistrar%d(&kInfo%d);" % (i, i))
        return "\n".join(o)


class Gen:
    """One block entered in one pipeline state."""

    def __init__(self, sec, key):
        self.s = sec
        self.pc, st = key
        self.vfst, self.vist, self.fdiv0, self.efub0, self.efur0, self.qp, self.pp, self.cp, self.mp, self.prev = st
        self.out, self.tmp = [], 0
        self.iconst = None

    def e(self, x):
        self.out.append(x)

    def new(self, p):
        self.tmp += 1
        return "%s%d_" % (p, self.tmp)

    def var(self, x):
        self.s.vars.add(x)
        return x

    def vf(self, r):
        if r == 0:
            return "kVf0"
        self.s.vf.add(r)
        return "f%d" % r

    def vi(self, r):
        if r == 0:
            return "0"
        self.s.vi.add(r)
        return "i%d" % r

    def wvi(self, r, x):
        if r:
            self.s.vi.add(r)
            self.s.vid.add(r)
            self.e("i%d = %s;" % (r, x))

    def addr(self, r, imm):
        if r == 0:
            return "vuData + %du" % ((imm & 0x3FF) << 4)
        return "vuData + at(%s%s)" % (self.vi(r), " + (%d)" % imm if imm else "")

    def run(self):
        s = self.s
        pairs = s.blocks[self.pc]
        n = len(pairs)
        # Issue cycles, from the state at the entry.
        vfr = {(r, c): t for r, c, t in self.vfst}
        vir = dict(self.vist)
        accr = [0] * 4
        fdiv, efub, efur = self.fdiv0, self.efub0, self.efur0
        t, cyc = -1, []
        for pc, U, L in pairs:
            r = t + 1
            for o in (U, L):
                for reg, lanes in o.vfr:
                    for c in range(4):
                        if lanes & (8 >> c):
                            r = max(r, vfr.get((reg, c), 0))
                for reg in o.vir:
                    r = max(r, vir.get(reg, 0))
                for c in range(4):
                    if o.accr & (8 >> c):
                        r = max(r, accr[c])
            if L.kind in F.FDIV or L.kind == "waitq":
                r = max(r, fdiv)
            if L.kind in F.EFU:
                r = max(r, efub)
            if L.kind == "waitp":
                r = max(r, efur, efub)
            t = r
            cyc.append(t)
            sup = U.vfw and L.vfw and U.vfw[0] == L.vfw[0]
            for o in (L, U):
                if o.vfw and not (o is L and sup):
                    for c in range(4):
                        if o.vfw[1] & (8 >> c):
                            vfr[(o.vfw[0], c)] = t + 4
            if L.viw:
                vir[L.viw] = t + L.vilat
            for c in range(4):
                if U.accw & (8 >> c):
                    accr[c] = t + 1
            if L.kind in F.FDIV:
                fdiv = t + L.a["lat"]
            if L.kind in F.EFU:
                efur = t + L.a["lat"]
                efub = efur - 1
        end = t + 1
        self.qev = [(-99, "q", "dq")] + [(r, "qp%d" % i, "dqp%d" % i) for i, r in enumerate(self.qp)]
        self.pev = [(-99, "p")] + [(r, "pp%d" % i) for i, r in enumerate(self.pp)]
        self.cev = [(-99, "c")] + [(r, "cp%d" % i) for i, r in enumerate(self.cp)]
        self.mev = [(-99, "m")] + [(r, "mp%d" % i) for i, r in enumerate(self.mp)]
        prev = (self.prev, "ov") if self.prev else None
        cond = jt = None
        for k, (pc, U, L) in enumerate(pairs):
            t = cyc[k]
            self.e("// %04x +%d  %08x %08x" % ((pc, t) + s.w[pc]))
            live = s.after[(self.pc, pc)]
            pend = []
            sup = U.vfw and L.vfw and U.vfw[0] == L.vfw[0]
            self.upper(U, t, pend)
            old = None
            nextbranch = k + 1 < n and pairs[k + 1][2].kind == "branch" or k + 1 == n
            if L.viw and L.delay and nextbranch:
                old = (L.viw, "o%d_" % k)
                self.e("const int32_t o%d_ = %s; (void)o%d_;" % (k, self.vi(L.viw), k))
            a, kd = L.a, L.kind
            vfw = L.vfw if L.vfw and not sup else None
            if kd == "nop" or kd in ("waitq", "waitp"):
                pass
            elif kd == "loi":
                bits = a["w"]
                ex = bits & 0x7F800000
                if ex == 0:
                    bits &= 0x80000000
                elif ex == 0x7F800000:
                    bits = (bits & 0x80000000) | 0x7F7FFFFF
                pend.append(("i", bits))
            elif kd in ("lq", "lqi", "lqd"):
                if kd == "lqd":
                    self.wvi(a["is_"], "%s - 1" % self.vi(a["is_"]))
                if vfw:
                    x = self.new("l")
                    self.e("const V4 %s = load(%s);" % (x, self.addr(a["is_"], a["imm"] if kd == "lq" else 0)))
                    pend.append(("vf", vfw, x))
                if kd == "lqi":
                    self.wvi(a["is_"], "%s + 1" % self.vi(a["is_"]))
            elif kd in ("sq", "sqi", "sqd"):
                if kd == "sqd":
                    self.wvi(a["it"], "%s - 1" % self.vi(a["it"]))
                if a["dest"]:
                    self.e("storeLanes<%d>(%s, %s);" % (a["dest"], self.addr(a["it"], a["imm"] if kd == "sq" else 0), self.vf(a["fs"])))
                if kd == "sqi":
                    self.wvi(a["it"], "%s + 1" % self.vi(a["it"]))
            elif kd in ("ilw", "ilwr"):
                d = a["dest"]
                comp = 0 if d & 8 else 1 if d & 4 else 2 if d & 2 else 3
                if a["it"]:
                    self.wvi(a["it"], "load16(%s + %d)" % (self.addr(a["is_"], a["imm"] if kd == "ilw" else 0), comp * 4))
            elif kd in ("isw", "iswr"):
                self.e("storeInt<%d>(%s, %s);" % (a["dest"], self.addr(a["is_"], a["imm"] if kd == "isw" else 0), self.vi(a["it"])))
            elif kd == "iaddi":
                self.wvi(a["it"], "%s + (%d)" % (self.vi(a["is_"]), a["imm"]))
            elif kd == "ialu":
                self.wvi(a["id"], "%s %s %s" % (self.vi(a["is_"]), a["op"], self.vi(a["it"])))
            elif kd == "fceq":
                self.wvi(1, "%s == 0x%xu ? 1 : 0" % (self.clip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcand":
                self.wvi(1, "(%s & 0x%xu) != 0u ? 1 : 0" % (self.clip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcor":
                self.wvi(1, "(%s | 0x%xu) == 0xFFFFFFu ? 1 : 0" % (self.clip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcget":
                self.wvi(a["it"], "static_cast<int32_t>(%s & 0xFFFu)" % self.clip(t))
            elif kd == "fcset":
                self.var("c")
                if self.cev[-1][0] == t + 4:
                    self.cev.pop()
                self.cev.append((t + 4, "0x%xu" % (a["w"] & 0xFFFFFF)))
            elif kd in ("fmeq", "fmand", "fmor", "fsand"):
                m = self.see(self.mev, t)
                if kd == "fsand":
                    q = self.see(self.qev, t, 2)
                    self.wvi(a["it"], "static_cast<int32_t>((((%s >> 16) & 0xFu) | %s) & 0x%xu)" % (m, q, a["imm12"]))
                else:
                    x = "(%s & 0xFFFFu)" % m
                    y = "static_cast<uint32_t>(static_cast<uint16_t>(%s))" % self.vi(a["is_"])
                    if kd == "fmeq":
                        self.wvi(a["it"], "%s == %s ? 1 : 0" % (x, y))
                    else:
                        self.wvi(a["it"], "static_cast<int32_t>(%s %s %s)" % (x, "&" if kd == "fmand" else "|", y))
            elif kd in ("move", "mr32"):
                if vfw:
                    x = self.new("l")
                    self.e("const V4 %s = %s;" % (x, ("%s" if kd == "move" else "rotate(%s)") % self.vf(a["fs"])))
                    pend.append(("vf", vfw, x))
            elif kd == "mfir":
                if vfw:
                    x = self.new("l")
                    self.e("const V4 %s = splatBits(static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(%s))));" % (x, self.vi(a["is_"])))
                    pend.append(("vf", vfw, x))
            elif kd == "mtir":
                self.wvi(a["it"], "static_cast<int32_t>(laneBits<%d>(%s))" % (a["fsf"], self.vf(a["fs"])))
            elif kd in F.FDIV:
                x = self.new("q")
                fs, ft = "lane<%d>(%s)" % (a["fsf"], self.vf(a["fs"])), "lane<%d>(%s)" % (a["ftf"], self.vf(a["ft"]))
                one = a["fs"] == 0 and a["fsf"] == 3
                if s.readsdi:
                    call = {"div": "divide(%s, %s, d%s)" % (fs, ft, x), "sqrt": "squareRoot(%s, d%s)" % (ft, x),
                            "rsqrt": "reciprocalRoot(%s, %s, d%s)" % (fs, ft, x)}[kd]
                    self.e("uint32_t d%s; const float %s = %s;" % (x, x, call))
                else:
                    call = {"div": "divideFast(%s, %s)" % ("1.0f" if one else fs, ft), "sqrt": "rootFast(%s)" % ft,
                            "rsqrt": "divideFast(%s, rootFast(%s))" % ("1.0f" if one else fs, ft)}[kd]
                    self.e("const float %s = %s;" % (x, call))
                self.qev.append((t + a["lat"], x, "d" + x))
            elif kd in F.EFU:
                x = self.new("p")
                self.var("p")
                if kd == "ercpr":
                    self.e("const float %s = reciprocal(lane<%d>(%s));" % (x, a["fsf"], self.vf(a["fs"])))
                else:
                    self.e("const float %s = length(%s, %s);" % (x, self.vf(a["fs"]), "true" if kd == "erleng" else "false"))
                self.pev.append((t + a["lat"], x))
            elif kd == "mfp":
                if vfw:
                    x = self.new("l")
                    self.e("const V4 %s = splat(%s);" % (x, self.see(self.pev, t)))
                    pend.append(("vf", vfw, x))
            elif kd in ("xtop", "xitop"):
                self.wvi(a["it"], "static_cast<int32_t>(S.%s & 0x3FFu)" % kd[1:])
            elif kd == "xgkick":
                self.e("A::kick(v, static_cast<int16_t>(%s));" % self.vi(a["is_"]))
            elif kd == "branch":
                def bvi(r):
                    if r and prev and prev[0] == r:
                        return prev[1]
                    return self.vi(r)
                c = a["cond"]
                if prev and prev[1] == "ov":
                    self.var("ov")
                if c in ("jr", "jalr"):
                    self.e("const uint32_t jt = (static_cast<uint32_t>(static_cast<uint16_t>(%s)) * 8u) & 0x3FFFu;" % bvi(a["is_"]))
                    jt = True
                elif c not in ("b", "bal"):
                    rhs = "static_cast<int16_t>(%s)" % bvi(a["it"]) if c in ("==", "!=") else "0"
                    self.e("const bool taken = static_cast<int16_t>(%s) %s %s;" % (bvi(a["is_"]), c, rhs))
                    cond = True
                if c in ("bal", "jalr"):
                    self.wvi(a["it"], "static_cast<int32_t>(%s / 8u)" % s.where(pc + 16))
            else:
                raise F.Unsupported(kd)
            for p in pend:
                if p[0] == "i":
                    s.vars.add("si")
                    self.e("si = A::fromBits(0x%08xu);" % p[1])
                    self.iconst = p[1]
                    continue
                if p[0] == "acc":
                    keep = live.get("a", 0) & ~p[1]
                    s.acc = s.accd = True
                    self.e("acc = %s;" % (p[2] if not keep else "blend<%d>(acc, %s)" % (p[1], p[2])))
                    continue
                reg, lanes = p[1]
                self.vf(reg)
                s.vfd.add(reg)
                keep = live.get(reg, 0) & ~lanes
                self.e("f%d = %s;" % (reg, p[2] if not keep else "blend<%d>(f%d, %s)" % (lanes, reg, p[2])))
            prev = old

        # Leaving: canonical variables hold what is visible at the end, *pN what is in flight.
        nexts = []
        going = [x for x in s.succ[self.pc] if x[0] in ("go", "taken", "case")]
        leaving = [x for x in s.succ[self.pc] if x[0] in ("end", "jr")]
        state = None
        if going:
            q = self.hand(self.qev, end, "q", 3)
            p = self.hand(self.pev, end, "p", 2)
            c = self.hand(self.cev, end, "c", 2)
            m = self.hand(self.mev, end, "m", 2) if s.readsflags else ()
            self.assign()
            flight = q or p or c or m or fdiv > end or efur > end
            vfst = tuple(sorted((r, x, t - end) for (r, x), t in vfr.items() if t > end)) if flight else ()
            vist = tuple(sorted((r, t - end) for r, t in vir.items() if t > end)) if flight else ()
            for kind, tpc in going:
                prevreg = None
                first = s.blocks[tpc][0][2]
                if prev and first.kind == "branch" and prev[0] in (first.a.get("is_"), first.a.get("it")) and first.a["cond"] not in ("b", "bal"):
                    prevreg = prev[0]
                state = (vfst, vist, max(fdiv - end, 0), max(efub - end, 0), max(efur - end, 0), q, p, c, m, prevreg)
                if prevreg:
                    self.var("ov")
                    self.e("ov = %s;" % prev[1])
                text = {"go": None, "taken": "taken", "case": "jt == %s" % s.where(tpc)}[kind]
                nexts.append((kind, text, (tpc, state)))
        if leaving:
            # Everything in flight becomes visible.
            fin = []
            for ev, v in ((self.qev, "q"), (self.pev, "p"), (self.cev, "c"), (self.mev, "m")):
                if ev[-1][1] != v:
                    if v != "m" or s.readsflags:
                        self.var(v)
                        # after the hand-over above the newest result may be in a pending variable
                        fin.append("%s = %s;" % (v, self.newest.get(v, ev[-1][1]) if going else ev[-1][1]))
                        if v == "q" and s.readsdi:
                            self.var("dq")
                            fin.append("dq = %s;" % (self.newest.get("dq", ev[-1][2]) if going else ev[-1][2]))
            kind, tpc = leaving[0]
            if kind == "end":
                fin.append("npc = %s; rc = A::kEnded; goto done;" % s.where(tpc))
            else:
                fin.append("npc = jt; goto done;")
            nexts.append(("exit", " ".join(fin), None))
        return self.out, nexts

    def see(self, ev, t, field=1):
        x = [e for e in ev if e[0] <= t][-1][field]
        if x in ("q", "p", "c", "m", "dq") or x[:2] in ("qp", "pp", "cp", "mp") and x[2:].isdigit() or x[:3] == "dqp":
            self.var(x)
        return x

    def clip(self, t):
        return self.see(self.cev, t)

    # Which result is in the visible variable at the end and which are pending; the moves are emitted by assign().
    def hand(self, ev, end, v, width):
        if not hasattr(self, "moves"):
            self.moves, self.newest = [], {}
        vis = [x for x in ev if x[0] <= end][-1]
        fly = [x for x in ev if x[0] > end]
        names = [(v, vis)] + [("%sp%d" % (v, i), x) for i, x in enumerate(fly)]
        for name, x in names:
            if x[1] != name:
                self.moves.append((name, x[1], "float" if v in "qp" else "uint32_t"))
            if v == "q" and self.s.readsdi and x[2] != "d" + name:
                self.moves.append(("d" + name, x[2], "uint32_t"))
        self.newest[v] = names[-1][0]
        if v == "q":
            self.newest["dq"] = "d" + names[-1][0]
        return tuple(x[0] - end for x in fly)

    def assign(self):
        tmp = []
        for i, (name, x, typ) in enumerate(self.moves):
            self.var(name)
            if re.fullmatch(r"d?[qpcm]p\d|q|p|c|m|dq", x):
                self.var(x)
            tmp.append("const %s h%d_ = %s;" % (typ, i, x))
        if tmp:
            self.e(" ".join(tmp))
            self.e(" ".join("%s = h%d_;" % (m[0], i) for i, m in enumerate(self.moves)))

    def upper(self, U, t, pend):
        a = U.a
        if U.kind == "nop":
            return
        dest = a["dest"]
        if U.kind == "clip":
            x = self.new("c")
            self.var("c")
            work = self.cev[-1][1]
            if work == "c" or work[:2] == "cp":
                self.var(work)
            self.e("const uint32_t %s = ((%s << 6) | clipFast<%d>(%s, %s)) & 0xFFFFFFu;" % (x, work, 3, self.vf(a["fs"]), self.vf(a["ft"])))
            self.cev.append((t + 4, x))
            return
        if U.kind in ("itof", "ftoi", "abs"):
            if not U.vfw:
                return
            x = self.new("u")
            fs = self.vf(a["fs"])
            if U.kind == "abs":
                self.e("const V4 %s = abs4(%s);" % (x, fs))
            else:
                self.e("const V4 %s = %sFixed<%d>(%s);" % (x, U.kind, [0, 4, 12, 15][a["n"]], fs))
            pend.append(("vf", U.vfw, x))
            return
        if dest == 0:
            return
        s = self.s
        shape, src = a["shape"], a["src"]
        cross = "cross" in a
        fs = self.vf(a["fs"])
        if shape in ("madd", "msub", "opmsub"):
            s.acc = True
        zero = one = False
        scalar = lane = None
        if isinstance(src, tuple):
            lane = src[1]
            ft = self.vf(a["ft"])
            if a["ft"] == 0:
                zero, one = lane < 3, lane == 3
            T = "dup<%d>(%s)" % (lane, ft)
        elif src == "q":
            scalar = self.see(self.qev, t)
            T = "splat(%s)" % scalar
        elif src == "i":
            s.vars.add("si")
            scalar = "si" if self.iconst is None else "%s" % ("A::fromBits(0x%08xu)" % self.iconst)
            T = "splat(%s)" % scalar
        else:
            T = self.vf(a["ft"])
        if cross:
            m = "crossL(%s), crossR(%s)" % (fs, T)
            x = "mul(%s)" % m if shape == "opmula" else "msub(acc, %s)" % m
            if dest & 1:
                x = "blend<1>(%s, splat(0.0f))" % x
        elif shape in ("mul", "madd", "msub"):
            if one:
                x = {"mul": "mulN(%s, 1.0f)" % fs, "madd": "add(acc, %s)" % fs, "msub": "sub(acc, %s)" % fs}[shape]
            elif zero:
                x = {"mul": "splat(0.0f)", "madd": "acc", "msub": "acc"}[shape]
            elif lane is not None:
                x = {"mul": "mulLane<%d>(%s, %s)", "madd": "maddLane<%d>(acc, %s, %s)", "msub": "msubLane<%d>(acc, %s, %s)"}[shape] % (lane, fs, ft)
            elif scalar is not None:
                x = {"mul": "mulN(%s, %s)", "madd": "maddN(acc, %s, %s)", "msub": "msubN(acc, %s, %s)"}[shape] % (fs, scalar)
            else:
                x = {"mul": "mul(%s, %s)", "madd": "madd(acc, %s, %s)", "msub": "msub(acc, %s, %s)"}[shape] % (fs, T)
        elif shape in ("add", "sub"):
            # Not a copy even with a zero: the VU's adder turns denormals (small integers) into 0.
            if zero:
                x = "%s(%s, splat(0.0f))" % (shape, fs)
            elif shape == "add" and a["fs"] == 0 and not dest & 1:
                x = "add(%s, splat(0.0f))" % T
            else:
                x = "%s(%s, %s)" % (shape, fs, T)
        else:
            x = "%s(%s, %s)" % ({"max": "vmaxVu", "min": "vminVu"}[shape], fs, T)
        r = self.new("u")
        self.e("const V4 %s = %s;" % (r, x))
        if shape not in ("max", "min") and s.readsflags:
            m = self.new("m")
            self.e("const uint32_t %s = macFast<%d>(%s);" % (m, dest, r))
            self.mev.append((t + 4, m))
        if a["acc"]:
            pend.append(("acc", dest, r))
        elif U.vfw:
            pend.append(("vf", U.vfw, r))


def library(path):
    elf = open(path, "rb").read()
    phoff, phnum = struct.unpack_from("<I", elf, 28)[0], struct.unpack_from("<H", elf, 44)[0]
    for k in range(phnum):
        kind, offset, vaddr, _, size = struct.unpack_from("<5I", elf, phoff + 32 * k)
        if kind == 1 and vaddr <= LIBRARY and LIBRARY + LIBRARY_SIZE <= vaddr + size:
            return struct.unpack_from("<%dI" % (LIBRARY_SIZE // 4), elf, offset + LIBRARY - vaddr)
    sys.exit("%s: no VU1 routines at 0x%x" % (path, LIBRARY))


def write_entries(elf, blockdir, out):
    im, blocks = library(elf), set()
    for path in glob.glob(os.path.join(blockdir, "vu1_*.cpp")):
        text = open(path).read()
        blocks.add(tuple(int(x, 16) for x in re.findall(r"0x([0-9a-f]+)u", re.search(r"kWords\[\] = \{([^}]*)\}", text).group(1))))
    known = implied_roots(im)
    roots = [r for r in find_roots(im, blocks) if r not in known]
    old = {int(x, 16) for x in open(out) if x[0] != "#"} if os.path.exists(out) else set()
    with open(out, "w") as f:
        f.write("# Offsets in the game's VU1 routines where programs enter, for tools/vu1_sections.py (written by its --entries).\n")
        f.writelines("0x%05x\n" % r for r in sorted(old | set(roots)))
    print("%d blocks, %d entries (%d new) and %d implied ones" % (len(blocks), len(old | set(roots)), len(set(roots) - old), len(known)))


def main():
    if sys.argv[1] == "--entries":
        return write_entries(*sys.argv[2:5])
    elf, entries, dst = sys.argv[1:4]
    im = library(elf)
    seen, sections, rejected = set(), [], {}
    for root in sorted(implied_roots(im) | {int(x, 16) for x in open(entries) if x[0] != "#"}):
        try:
            w = section_words(im, root)
            key = tuple(sorted((p - root,) + x for p, x in w.items()))
            if key in seen:
                continue
            seen.add(key)
            if max(w) - root > 0x3FF8 or root - min(w) > 0x3FF8:
                raise F.Unsupported("too long")
            s = Section(root, w, len(sections))
            s.build()
            sections.append((s, s.emit()))
        except F.Unsupported as why:
            rejected[(root, str(why))] = 1
    os.makedirs(dst, exist_ok=True)
    files = {}
    for i in range(0, len(sections), PER_FILE):
        body = "\n\n".join(t for _, t in sections[i:i + PER_FILE])
        files["vu1sec_%03d.cpp" % (i // PER_FILE)] = (
            "// Generated by CNK-Vita tools/vu1_sections.py from game microcode: do not commit.\n"
            "#include \"runtime/ps2_vu1_fast.h\"\n\nnamespace\n{\nusing namespace vu1fast;\nusing A = Vu1Aot;\n\n" + body + "\n}\n")
    for name in set(os.path.basename(p) for p in glob.glob(os.path.join(dst, "vu1sec_*.cpp"))) - set(files):
        os.remove(os.path.join(dst, name))
    for name, text in files.items():
        path = os.path.join(dst, name)
        if not os.path.exists(path) or open(path).read() != text:
            open(path, "w").write(text)
    nv = sum(len(s.versions) for s, _ in sections)
    nb = sum(len(s.blocks) for s, _ in sections)
    print("%d sections, %d blocks, %d block versions, %d files" % (len(sections), nb, nv, len(files)))
    for (root, why), n in sorted(rejected.items()):
        print("rejected 0x%x: %s" % (root, why))


if __name__ == "__main__":
    main()
