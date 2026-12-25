#!/usr/bin/env python3
"""Write fast C++ versions of the recompiled VU1 blocks.

    tools/vu1_fast.py generated/vu1 generated/vu1fast

Reads the microcode words of every AOT block (vu1_*.cpp, written by PS2X_VU1_AOT_EMIT) and writes vu1fast_NN.cpp using
runtime/ps2_vu1_fast.h. The pipeline is simulated here: an instruction's issue cycle inside the block and the DIV, EFU,
CLIP and FMAC results visible to each reader are decided now, not at run time. Both directories hold code derived from
the game: never commit them.
"""
import glob
import os
import re
import sys

PER_FILE = 24
ENTRY = None  # a value that was queued before the block

IALU_DELAY = "delay"


def s11(i):
    v = i & 0x7FF
    return v - 0x800 if v & 0x400 else v


def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


class Unsupported(Exception):
    pass


class Op:
    """Decoded half of a pair: registers read/written (VF as (reg, lanes)), latencies and a kind."""

    def __init__(self):
        self.vfr = []
        self.vfw = None
        self.vir = set()
        self.viw = None
        self.accr = 0
        self.accw = 0
        self.vflat = 4
        self.vilat = 1
        self.kind = "nop"
        self.delay = False  # an integer result the next branch does not see
        self.a = {}


SHAPES7 = ["add", "sub", "madd", "msub", "max", "min", "mul"]


def upper(u):
    o = Op()
    op = u & 0x3F
    dest = (u >> 21) & 0xF
    ft, fs, fd = (u >> 16) & 31, (u >> 11) & 31, (u >> 6) & 31
    o.a = dict(dest=dest, ft=ft, fs=fs)
    src = None
    if op <= 0x2F:
        dst = fd
        acc = False
        if op <= 0x1B:
            shape, src = SHAPES7[op >> 2], ("bc", op & 3)
        else:
            shape, src = {
                0x1C: ("mul", "q"), 0x1D: ("max", "i"), 0x1E: ("mul", "i"), 0x1F: ("min", "i"),
                0x20: ("add", "q"), 0x21: ("madd", "q"), 0x22: ("add", "i"), 0x23: ("madd", "i"),
                0x24: ("sub", "q"), 0x25: ("msub", "q"), 0x26: ("sub", "i"), 0x27: ("msub", "i"),
                0x28: ("add", "t"), 0x29: ("madd", "t"), 0x2A: ("mul", "t"), 0x2B: ("max", "t"),
                0x2C: ("sub", "t"), 0x2D: ("msub", "t"), 0x2E: ("opmsub", "t"), 0x2F: ("min", "t")}[op]
    elif op >= 0x3C:
        sp = (u & 3) | ((u >> 4) & 0x7C)
        if sp in (0x2F, 0x30):
            return o
        if 0x10 <= sp <= 0x17 or sp == 0x1D:
            o.kind = "abs" if sp == 0x1D else ("itof" if sp <= 0x13 else "ftoi")
            o.a["n"] = sp & 3
            o.vfr = [(fs, dest)]
            o.vfw = (ft, dest) if ft and dest else None
            return o
        if sp == 0x1F:
            o.kind = "clip"
            o.vfr = [(fs, 0xE), (ft, 1)]
            return o
        dst = None
        acc = True
        if sp <= 0xF or 0x18 <= sp <= 0x1B:
            shape, src = SHAPES7[sp >> 2], ("bc", sp & 3)
        else:
            t = {0x1C: ("mul", "q"), 0x1E: ("mul", "i"), 0x20: ("add", "q"), 0x21: ("madd", "q"),
                 0x22: ("add", "i"), 0x23: ("madd", "i"), 0x24: ("sub", "q"), 0x25: ("msub", "q"),
                 0x26: ("sub", "i"), 0x27: ("msub", "i"), 0x28: ("add", "t"), 0x29: ("madd", "t"),
                 0x2A: ("mul", "t"), 0x2C: ("sub", "t"), 0x2D: ("msub", "t"), 0x2E: ("opmula", "t")}
            if sp not in t:
                raise Unsupported("upper special %x" % sp)
            shape, src = t[sp]
    else:
        raise Unsupported("upper %x" % op)
    o.kind = "fmac"
    o.a.update(shape=shape, src=src, acc=acc, fd=dst)
    o.vfr = [(fs, dest)]
    if isinstance(src, tuple):
        o.vfr.append((ft, 8 >> src[1]))
    elif src == "t":
        o.vfr.append((ft, 0xE if shape in ("opmsub", "opmula") else dest))
    if shape in ("opmsub", "opmula"):
        o.a["cross"] = True
    if shape in ("madd", "msub", "opmsub"):
        o.accr = dest
    if acc:
        o.accw = dest
    elif dst and dest:
        o.vfw = (dst, dest)
    return o


BRANCH = {0x20: "b", 0x21: "bal", 0x24: "jr", 0x25: "jalr", 0x28: "==", 0x29: "!=", 0x2C: "<", 0x2D: ">", 0x2E: "<=", 0x2F: ">="}


def lower(w):
    o = Op()
    if w in (0, 0x8000033C):
        return o
    h = w >> 25
    dest = (w >> 21) & 0xF
    ft, fs = (w >> 16) & 31, (w >> 11) & 31
    it, is_, id_ = ft & 15, fs & 15, (w >> 6) & 15
    o.a = dict(dest=dest, ft=ft, fs=fs, it=it, is_=is_, id=id_, imm=s11(w), w=w)

    def ri(*r):
        o.vir |= {x for x in r if x}

    def wi(r, lat=1):
        o.viw = r if r else None
        o.vilat = lat

    if h == 0x00:
        o.kind = "lq"; ri(is_); o.vfw = (ft, dest) if ft and dest else None
    elif h == 0x01:
        o.kind = "sq"; ri(it); o.vfr = [(fs, dest)]
    elif h == 0x04:
        o.kind = "ilw"; ri(is_); wi(it, 4)
    elif h == 0x05:
        o.kind = "isw"; ri(is_, it)
    elif h in (0x08, 0x09):
        o.kind = "iaddi"; ri(is_); wi(it); o.delay = True
        imm = s16((w & 0x7FF) | ((w >> 10) & 0x7800))
        o.a["imm"] = imm if h == 0x08 else -imm
    elif h in (0x10, 0x12, 0x13):
        o.kind = {0x10: "fceq", 0x12: "fcand", 0x13: "fcor"}[h]; wi(1)
    elif h == 0x11:
        o.kind = "fcset"
    elif h == 0x1C:
        o.kind = "fcget"; wi(it)
    elif h == 0x16:
        o.kind = "fsand"; wi(it)
        o.a["imm12"] = (((w >> 21) & 1) << 11) | (w & 0x7FF)
        if o.a["imm12"] & 0xFC0:
            raise Unsupported("sticky status")
    elif h in (0x18, 0x1A, 0x1B):
        o.kind = {0x18: "fmeq", 0x1A: "fmand", 0x1B: "fmor"}[h]; ri(is_); wi(it)
    elif h in BRANCH:
        o.kind = "branch"
        o.a["cond"] = BRANCH[h]
        if h in (0x24, 0x25):
            ri(is_)
        elif h in (0x28, 0x29):
            ri(is_, it)
        elif h >= 0x2C:
            ri(is_)
        if h in (0x21, 0x25):
            wi(it)
    elif h == 0x40:
        f = w & 0x3F
        if f in (0x30, 0x31, 0x34, 0x35):
            o.kind = "ialu"; o.a["op"] = {0x30: "+", 0x31: "-", 0x34: "&", 0x35: "|"}[f]
            ri(is_, it); wi(id_); o.delay = True
        elif f == 0x32:
            o.kind = "iaddi"; ri(is_); wi(it); o.delay = True
            v = (w >> 6) & 31
            o.a["imm"] = v - 32 if v & 16 else v
        elif f >= 0x3C:
            f2 = (w & 3) | ((w >> 4) & 0x7C)
            fsf, ftf = (w >> 21) & 3, (w >> 23) & 3
            o.a.update(fsf=fsf, ftf=ftf)
            if f2 in (0x30, 0x31):
                o.kind = "move" if f2 == 0x30 else "mr32"
                o.vfr = [(fs, dest if f2 == 0x30 else 0xF)]
                o.vfw = (ft, dest) if ft and dest else None
            elif f2 in (0x34, 0x36):
                o.kind = "lqi" if f2 == 0x34 else "lqd"
                ri(is_); wi(is_); o.delay = True
                o.vfw = (ft, dest) if ft and dest else None
            elif f2 in (0x35, 0x37):
                o.kind = "sqi" if f2 == 0x35 else "sqd"
                ri(it); wi(it); o.delay = True
                o.vfr = [(fs, dest)]
            elif f2 == 0x38:
                o.kind = "div"; o.vfr = [(fs, 8 >> fsf), (ft, 8 >> ftf)]; o.a["lat"] = 7
            elif f2 == 0x39:
                o.kind = "sqrt"; o.vfr = [(ft, 8 >> ftf)]; o.a["lat"] = 7
            elif f2 == 0x3A:
                o.kind = "rsqrt"; o.vfr = [(fs, 8 >> fsf), (ft, 8 >> ftf)]; o.a["lat"] = 13
            elif f2 == 0x3B:
                o.kind = "waitq"
            elif f2 == 0x3C:
                o.kind = "mtir"; o.vfr = [(fs, 8 >> fsf)]; wi(it); o.delay = True
            elif f2 == 0x3D:
                o.kind = "mfir"; ri(is_); o.vfw = (ft, dest) if ft and dest else None
            elif f2 == 0x3E:
                o.kind = "ilwr"; ri(is_); wi(it, 4)
            elif f2 == 0x3F:
                o.kind = "iswr"; ri(is_, it)
            elif f2 == 0x64:
                o.kind = "mfp"; o.vfw = (ft, dest) if ft and dest else None
            elif f2 in (0x68, 0x69):
                o.kind = "xtop" if f2 == 0x68 else "xitop"; wi(it)
            elif f2 == 0x6C:
                o.kind = "xgkick"; ri(is_)
            elif f2 in (0x72, 0x73):
                o.kind = "eleng" if f2 == 0x72 else "erleng"; o.vfr = [(fs, 0xE)]; o.a["lat"] = 18 if f2 == 0x72 else 24
            elif f2 == 0x7A:
                o.kind = "ercpr"; o.vfr = [(fs, 8 >> fsf)]; o.a["lat"] = 12
            elif f2 == 0x7B:
                o.kind = "waitp"
            else:
                raise Unsupported("lower special %x" % f2)
        else:
            raise Unsupported("lower %x" % f)
    else:
        raise Unsupported("lower %x" % h)
    return o


EFU = ("eleng", "erleng", "ercpr")
FDIV = ("div", "sqrt", "rsqrt")


class Block:
    def __init__(self, pc, words):
        self.pc = pc
        self.words = words
        self.n = len(words) // 2
        self.out = []
        self.tmp = 0
        self.vf = {}      # reg -> C expression of its current value
        self.vfdirty = set()
        self.vfused = set()
        self.clean = {}   # reg -> lanes known to be normalised
        self.vi = {}
        self.viused = set()
        self.vidirty = set()
        self.accused = False
        self.accdirty = False
        self.accclean = 0

    def new(self, prefix="t"):
        self.tmp += 1
        return "%s%d" % (prefix, self.tmp)

    def e(self, line):
        self.out.append(line)

    # --- register access
    def rvf(self, r):
        if r == 0:
            return "kVf0"
        self.vfused.add(r)
        return "f%d" % r

    def nvf(self, r, lanes):
        """A normalised view of the lanes needed."""
        x = self.rvf(r)
        if r == 0 or (self.clean.get(r, 0) & lanes) == lanes:
            return x
        return "norm(%s)" % x

    def rvi(self, r):
        if r == 0:
            return "0"
        self.viused.add(r)
        return "i%d" % r

    def wvi(self, r, expr):
        if r:
            self.viused.add(r)
            self.vidirty.add(r)
            self.e("i%d = %s;" % (r, expr))

    def addr(self, r, imm):
        if r == 0:
            return "vuData + %du" % ((imm & 0x3FF) << 4)
        return "vuData + at(%s%s)" % (self.rvi(r), " + (%d)" % imm if imm else "")

    # --- the block
    def generate(self):
        ops = []
        ended = False
        branch_at = None
        for k in range(self.n):
            lo, up = self.words[2 * k], self.words[2 * k + 1]
            if up & 0x18000000:
                raise Unsupported("D/T bit")
            U = upper(up & 0x7FFFFFF)
            if up >> 31:
                L = Op()
                L.kind = "loi"
                L.a = dict(w=lo)
            else:
                L = lower(lo)
            if (up >> 30) & 1:
                if k != self.n - 2:
                    raise Unsupported("E bit inside")
                ended = True
            if L.kind == "branch":
                if k != self.n - 2 or ended:
                    raise Unsupported("branch position")
                branch_at = k
            ops.append((U, L))
        if any(L.kind == "branch" for _, L in ops[self.n - 1:]):
            raise Unsupported("branch in delay slot")

        # Issue cycles.
        vfr, vir, accr = {}, {}, [0] * 4
        fdiv = efu_busy = efu_ready = 0
        fdiv_seen = efu_seen = False
        t = -1
        cyc = []
        for U, L in ops:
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
            if L.kind in FDIV or L.kind == "waitq":
                r = max(r, fdiv)
            if L.kind in EFU:
                r = max(r, efu_busy)
            if L.kind == "waitp":
                r = max(r, efu_ready, efu_busy)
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
            if L.kind in FDIV:
                fdiv = t + L.a["lat"]
            if L.kind in EFU:
                efu_ready = t + L.a["lat"]
                efu_busy = efu_ready - 1
        end = t + 1

        # Result queues: (ready cycle, name). A reader at cycle t sees the newest entry with ready <= t.
        qev, pev, cev, mev = [], [], [], []
        # FMACs whose MAC flags somebody can see: those read inside, and those visible or pending at the end.
        fm = [(cyc[k] + 4, k) for k, (U, L) in enumerate(ops) if U.kind == "fmac" and U.a["shape"] not in ("max", "min") and U.a["dest"]]
        need = {k for r, k in fm if r > end}
        done = [k for r, k in fm if r <= end]
        if done:
            need.add(done[-1])
        for k, (U, L) in enumerate(ops):
            if L.kind in ("fmeq", "fmand", "fmor", "fsand"):
                before = [j for r, j in fm if r <= cyc[k]]
                if before:
                    need.add(before[-1])

        def visible(ev, t):
            v = [x for x in ev if x[0] <= t]
            return v[-1] if v else ENTRY

        committed = {"to": -1}

        def commit(t):
            if committed["to"] < t:
                self.e("A::commitAt(v, C + %du);" % t)
                committed["to"] = t

        def readq(t):
            v = visible(qev, t)
            if v:
                return v[1]
            commit(t)
            return "S.q"

        def readclip(t):
            v = visible(cev, t)
            if v:
                return v[1]
            commit(t)
            return "S.clip"

        cond = target = None
        prevold = None  # (vi reg, name of its value before the previous pair)
        for k, (U, L) in enumerate(ops):
            t = cyc[k]
            self.e("// %04x +%d  %08x %08x" % (self.pc + 8 * k, t, self.words[2 * k], self.words[2 * k + 1]))
            pend = []  # register writes after both halves have read
            sup = U.vfw and L.vfw and U.vfw[0] == L.vfw[0]
            # A divide or WAITQ waits for the running one: its result is Q from here on.
            if (L.kind in FDIV or L.kind == "waitq") and not qev:
                self.e("A::commitDivider(v);")
            if (L.kind in EFU or L.kind == "waitp") and not pev:
                self.e("A::commitEfu(v);")
            self.upper(U, k, t, pend, readq, cev, need, mev)
            oldvi = None
            if L.viw and L.delay:
                oldvi = (L.viw, "o%d" % k)
                self.e("const int32_t o%d = %s; (void)o%d;" % (k, self.rvi(L.viw), k))
            a = L.a
            kd = L.kind
            if kd == "nop":
                pass
            elif kd == "loi":
                bits = a["w"]
                ex = bits & 0x7F800000
                if ex == 0:
                    bits &= 0x80000000
                elif ex == 0x7F800000:
                    bits = (bits & 0x80000000) | 0x7F7FFFFF
                pend.append("S.i = A::fromBits(0x%08xu);" % bits)
            elif kd in ("lq", "lqi", "lqd"):
                if kd == "lqd":
                    self.wvi(a["is_"], "static_cast<int16_t>(%s - 1)" % self.rvi(a["is_"]))
                if L.vfw and not sup:
                    n = self.new("l")
                    self.e("const V4 %s = load(%s);" % (n, self.addr(a["is_"], a["imm"] if kd == "lq" else 0)))
                    pend.append(("vf", L.vfw, n, 0))
                if kd == "lqi":
                    self.wvi(a["is_"], "static_cast<int16_t>(%s + 1)" % self.rvi(a["is_"]))
            elif kd in ("sq", "sqi", "sqd"):
                if kd == "sqd":
                    self.wvi(a["it"], "static_cast<int16_t>(%s - 1)" % self.rvi(a["it"]))
                if a["dest"]:
                    self.e("storeVec<%d>(%s, %s);" % (a["dest"], self.addr(a["it"], a["imm"] if kd == "sq" else 0), self.rvf(a["fs"])))
                if kd == "sqi":
                    self.wvi(a["it"], "static_cast<int16_t>(%s + 1)" % self.rvi(a["it"]))
            elif kd in ("ilw", "ilwr"):
                d = a["dest"]
                comp = 0 if d & 8 else 1 if d & 4 else 2 if d & 2 else 3
                if a["it"]:
                    self.wvi(a["it"], "load16(%s + %d)" % (self.addr(a["is_"], a["imm"] if kd == "ilw" else 0), comp * 4))
            elif kd in ("isw", "iswr"):
                self.e("storeInt<%d>(%s, %s);" % (a["dest"], self.addr(a["is_"], a["imm"] if kd == "isw" else 0), self.rvi(a["it"])))
            elif kd == "iaddi":
                self.wvi(a["it"], "static_cast<int16_t>(%s + (%d))" % (self.rvi(a["is_"]), a["imm"]))
            elif kd == "ialu":
                x = "%s %s %s" % (self.rvi(a["is_"]), a["op"], self.rvi(a["it"]))
                self.wvi(a["id"], "static_cast<int16_t>(%s)" % x if a["op"] in "+-" else x)
            elif kd == "fceq":
                self.wvi(1, "(%s & 0xFFFFFFu) == 0x%xu ? 1 : 0" % (readclip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcand":
                self.wvi(1, "(%s & 0x%xu) != 0u ? 1 : 0" % (readclip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcor":
                self.wvi(1, "(%s | 0x%xu) == 0xFFFFFFu ? 1 : 0" % (readclip(t), a["w"] & 0xFFFFFF))
            elif kd == "fcget":
                self.wvi(a["it"], "static_cast<int32_t>(%s & 0xFFFu)" % readclip(t))
            elif kd == "fcset":
                n = self.new("c")
                self.e("const uint32_t %s = 0x%xu; A::workingClip(v) = %s;" % (n, a["w"] & 0xFFFFFF, n))
                if cev and cev[-1][0] == t + 4:
                    cev.pop()
                cev.append((t + 4, n))
            elif kd in ("fmeq", "fmand", "fmor", "fsand"):
                m = visible(mev, t)
                if not m:
                    commit(t)
                if kd == "fsand":
                    # D/I come with Q; the other bits with the newest FMAC.
                    q = visible(qev, t)
                    if not q or not m:
                        commit(t)
                    cur = "(%s >> 16)" % m[1] if m else "(S.status & 0xFu)"
                    di = q[2] if q else "(S.status & 0x30u)"
                    self.wvi(a["it"], "static_cast<int32_t>(((%s & 0xFu) | %s) & 0x%xu)" % (cur, di, a["imm12"]))
                else:
                    mac = "(%s & 0xFFFFu)" % m[1] if m else "(S.mac & 0xFFFFu)"
                    s = "static_cast<uint32_t>(static_cast<uint16_t>(%s))" % self.rvi(a["is_"])
                    if kd == "fmeq":
                        self.wvi(a["it"], "%s == %s ? 1 : 0" % (mac, s))
                    else:
                        self.wvi(a["it"], "static_cast<int32_t>(%s %s %s)" % (mac, "&" if kd == "fmand" else "|", s))
            elif kd == "move":
                if L.vfw and not sup:
                    n = self.new("l")
                    self.e("const V4 %s = %s;" % (n, self.rvf(a["fs"])))
                    pend.append(("vf", L.vfw, n, 0xF if a["fs"] == 0 else self.clean.get(a["fs"], 0)))
            elif kd == "mr32":
                if L.vfw and not sup:
                    n = self.new("l")
                    self.e("const V4 %s = rotate(%s);" % (n, self.rvf(a["fs"])))
                    c = 0xF if a["fs"] == 0 else self.clean.get(a["fs"], 0)
                    pend.append(("vf", L.vfw, n, ((c << 1) & 0xF) | (c >> 3)))
            elif kd == "mfir":
                if L.vfw and not sup:
                    n = self.new("l")
                    self.e("const V4 %s = splatBits(static_cast<uint32_t>(static_cast<int32_t>(static_cast<int16_t>(%s))));" % (n, self.rvi(a["is_"])))
                    pend.append(("vf", L.vfw, n, 0))
            elif kd == "mtir":
                self.wvi(a["it"], "static_cast<int16_t>(laneBits<%d>(%s))" % (a["fsf"], self.rvf(a["fs"])))
            elif kd in FDIV:
                n = self.new("q")
                fs, ft = "lane<%d>(%s)" % (a["fsf"], self.rvf(a["fs"])), "lane<%d>(%s)" % (a["ftf"], self.rvf(a["ft"]))
                call = {"div": "divide(%s, %s, d%s)" % (fs, ft, n), "sqrt": "squareRoot(%s, d%s)" % (ft, n),
                        "rsqrt": "reciprocalRoot(%s, %s, d%s)" % (fs, ft, n)}[kd]
                self.e("uint32_t d%s; const float %s = %s;" % (n, n, call))
                qev.append((t + a["lat"], n, "d" + n))
            elif kd in ("waitq", "waitp"):
                pass
            elif kd in EFU:
                n = self.new("p")
                if kd == "ercpr":
                    self.e("const float %s = reciprocal(lane<%d>(%s));" % (n, a["fsf"], self.rvf(a["fs"])))
                else:
                    self.e("const float %s = length(%s, %s);" % (n, self.rvf(a["fs"]), "true" if kd == "erleng" else "false"))
                pev.append((t + a["lat"], n))
            elif kd == "mfp":
                p = visible(pev, t)
                if not p:
                    commit(t)
                if L.vfw and not sup:
                    n = self.new("l")
                    self.e("const V4 %s = splat(%s);" % (n, p[1] if p else "S.p"))
                    pend.append(("vf", L.vfw, n, 0xF if p else 0))
            elif kd in ("xtop", "xitop"):
                self.wvi(a["it"], "static_cast<int32_t>(S.%s & 0x3FFu)" % kd[1:])
            elif kd == "xgkick":
                self.e("A::kick(v, %s);" % self.rvi(a["is_"]))
            elif kd == "branch":
                c = a["cond"]

                def bvi(r):
                    if r == 0:
                        return "0"
                    if k == 0:
                        return "A::branchVi(v, %d, %s)" % (r, self.rvi(r))
                    if prevold and prevold[0] == r:
                        return prevold[1]
                    return self.rvi(r)
                pc = self.pc + 8 * k
                tgt = "0x%xu" % ((pc + 8 + a["imm"] * 8) & 0x3FFF)
                if c in ("b", "bal"):
                    target = tgt
                elif c in ("jr", "jalr"):
                    self.e("const uint32_t target = (static_cast<uint32_t>(static_cast<uint16_t>(%s)) * 8u) & 0x3FFFu;" % bvi(a["is_"]))
                    target = "target"
                else:
                    rhs = "static_cast<int16_t>(%s)" % bvi(a["it"]) if c in ("==", "!=") else "0"
                    self.e("const bool taken = static_cast<int16_t>(%s) %s %s;" % (bvi(a["is_"]), c, rhs))
                    cond, target = "taken", tgt
                if c in ("bal", "jalr"):
                    self.wvi(a["it"], "%d" % ((pc + 16) // 8))
            else:
                raise Unsupported(kd)
            for p in pend:
                if isinstance(p, str):
                    self.e(p)
                    continue
                what, (reg, lanes), name, clean = p
                self.vfused.add(reg)
                self.vfdirty.add(reg)
                self.e("f%d = %s;" % (reg, name if lanes == 0xF else "blend<%d>(f%d, %s)" % (lanes, reg, name)))
                self.clean[reg] = (self.clean.get(reg, 0) & ~lanes) | (clean & lanes)
            prevold = oldvi

        # What is visible at the end, and what is still in flight.
        self.e("// end +%d" % end)
        old = [x for x in (qev, pev, cev, mev) if x]
        if old:
            self.e("A::commitAt(v, C + %du);" % end)
        for r, n, d in qev[-2:]:
            if r <= end:
                self.e("A::setQ(v, %s, %s);" % (n, d))
            else:
                self.e("A::pushQ(v, C + %du, %s, %s);" % (r, n, d))
        for i, (r, n) in enumerate(pev):
            if r <= end:
                if i == len(pev) - 1 or pev[i + 1][0] > end:
                    self.e("S.p = %s;" % n)
            else:
                self.e("A::pushP(v, C + %du, %s);" % (r, n))
        for i, (r, n) in enumerate(cev):
            if r <= end:
                if i == len(cev) - 1 or cev[i + 1][0] > end:
                    self.e("S.clip = %s;" % n)
            else:
                self.e("A::pushClip(v, C + %du, %s);" % (r, n))
        ml = []
        for i, (r, n) in enumerate(mev):
            if r <= end:
                if i == len(mev) - 1 or mev[i + 1][0] > end:
                    ml.append("A::setMac(v, %s);" % n)
            else:
                ml.append("A::pushMac(v, C + %du, %s);" % (r, n))
        if ml:
            self.e("if (flags) { %s }" % " ".join(ml))
        self.e("A::branchBackupClear(v);")
        if prevold:
            self.e("A::branchBackupRecord(v, %d, %s);" % prevold)
        self.e("C += %du;" % end)
        nxt = "0x%xu" % ((self.pc + 8 * self.n) & 0x3FFF)
        selfloop = branch_at is not None and target == "0x%xu" % self.pc
        return dict(end=end, ended=ended, cond=cond, target=target, next=nxt, loop=selfloop)

    def upper(self, U, k, t, pend, readq, cev, need, mev):
        a = U.a
        if U.kind == "nop":
            return
        dest = a["dest"]
        if U.kind == "clip":
            n = self.new("c")
            self.e("const uint32_t %s = ((A::workingClip(v) << 6) | clipBits(%s, dup<3>(%s))) & 0xFFFFFFu; A::workingClip(v) = %s;"
                   % (n, self.rvf(a["fs"]), self.rvf(a["ft"]), n))
            cev.append((t + 4, n))
            return
        if U.kind in ("itof", "ftoi", "abs"):
            if not U.vfw:
                return
            n = self.new("u")
            if U.kind == "itof":
                self.e("const V4 %s = itof(%s, %s);" % (n, self.rvf(a["fs"]), ["1.0f", "1.0f / 16.0f", "1.0f / 4096.0f", "1.0f / 32768.0f"][a["n"]]))
                clean = 0xF
            elif U.kind == "ftoi":
                self.e("const V4 %s = ftoi(%s, %s);" % (n, self.nvf(a["fs"], dest), ["1.0f", "16.0f", "4096.0f", "32768.0f"][a["n"]]))
                clean = 0
            else:
                self.e("const V4 %s = abs4(%s);" % (n, self.nvf(a["fs"], dest)))
                clean = 0xF
            pend.append(("vf", U.vfw, n, clean))
            return
        if dest == 0:
            return
        shape, src = a["shape"], a["src"]
        cross = "cross" in a
        if isinstance(src, tuple):
            T = "dup<%d>(%s)" % (src[1], self.nvf(a["ft"], 8 >> src[1]))
        elif src == "q":
            q = readq(t)
            T = "splat(%s)" % (q if q != "S.q" else "n1(S.q)")
        elif src == "i":
            T = "splat(n1(S.i))"
        else:
            T = self.nvf(a["ft"], 0xE if cross else dest)
        s = self.nvf(a["fs"], 0xE if cross else dest)
        acc = "acc" if (self.accclean & dest) == dest else "norm(acc)"
        if shape in ("madd", "msub", "opmsub"):
            self.accused = True
        if cross:
            m = "mul(crossL(%s), crossR(%s))" % (s, T)
            x = m if shape == "opmula" else "sub(%s, %s)" % (acc, m)
            if dest & 1:
                x = "blend<1>(%s, splat(0.0f))" % x
        else:
            x = {"add": "add(%s, %s)" % (s, T), "sub": "sub(%s, %s)" % (s, T), "mul": "mul(%s, %s)" % (s, T),
                 "madd": "add(%s, mul(%s, %s))" % (acc, s, T), "msub": "sub(%s, mul(%s, %s))" % (acc, s, T),
                 "max": "vmaxVu(%s, %s)" % (s, T), "min": "vminVu(%s, %s)" % (s, T)}[shape]
        n = self.new("u")
        self.e("const V4 %s = %s;" % (n, x))
        if shape not in ("max", "min"):
            if k in need:
                m = self.new("m")
                self.e("const uint32_t %s = flags ? macOf(%s, %du) : 0u;" % (m, n, dest))
                mev.append((t + 4, m))
            res = "norm(%s)" % n
        else:
            res = n
        if a["acc"]:
            if dest != 0xF:
                self.accused = True
            self.accused = self.accdirty = True
            pend.append("acc = %s;" % (res if dest == 0xF else "blend<%d>(acc, %s)" % (dest, res)))
            self.accclean |= dest
        elif U.vfw:
            r = self.new("r")
            self.e("const V4 %s = %s;" % (r, res))
            pend.append(("vf", U.vfw, r, 0xF))


def emit(pc, words, index):
    b = Block(pc, words)
    i = b.generate()
    if i["loop"]:
        # Lanes known to be normalised hold for the first iteration only from what the body does: generate again is
        # not needed, the analysis started with nothing known and registers are re-read at the top.
        pass
    o = []
    o.append("const uint32_t kWords%d[] = {%s};" % (index, ", ".join("0x%08xu" % w for w in words)))
    o.append("int block%d(VU1Interpreter &v, uint8_t *vuData, uint32_t, GS &, PS2Memory *, uint64_t budgetEnd)\n{" % index)
    o.append("    A::enter(v);\n    VU1State &S = A::st(v);\n    uint64_t C = A::cyc(v);")
    o.append("    if (C >= budgetEnd || A::stopRequested(v)) { A::pairsRun(v) = 0u; return A::kExit; }")
    o.append("    const bool flags = A::flagsLive(); (void)flags;")
    o.append("    const V4 kVf0 = load(S.vf[0]); (void)kVf0;")
    for r in sorted(b.vfused):
        o.append("    V4 f%d = load(S.vf[%d]);" % (r, r))
    if b.accused:
        o.append("    V4 acc = load(S.acc);")
    for r in sorted(b.viused):
        o.append("    int32_t i%d = S.vi[%d];" % (r, r))
    body = ["    " + l for l in b.out]
    spill = ["    store(S.vf[%d], f%d);" % (r, r) for r in sorted(b.vfdirty)]
    if b.accdirty:
        spill.append("    store(S.acc, acc);")
    spill += ["    S.vi[%d] = i%d;" % (r, r) for r in sorted(b.vidirty)]
    if i["loop"]:
        o.append("    for (;;)\n    {")
        o += ["    " + l for l in body]
        taken = i["cond"] or "true"
        o.append("        if (%s && C < budgetEnd && !A::stopRequested(v)) continue;" % taken)
        o += ["    " + l for l in spill]
        o.append("        S.pc = %s;" % ("%s ? %s : %s" % (i["cond"], i["target"], i["next"]) if i["cond"] else i["target"]))
        o.append("        break;\n    }")
    else:
        o += body + spill
        if i["target"] is None:
            o.append("    S.pc = %s;" % i["next"])
        elif i["cond"]:
            o.append("    S.pc = %s ? %s : %s;" % (i["cond"], i["target"], i["next"]))
        else:
            o.append("    S.pc = %s;" % i["target"])
    o.append("    A::finish(v, C);\n    A::pairsRun(v) = %uu;" % b.n)
    o.append("    return A::%s;\n}" % ("kEnded" if i["ended"] else "kContinue"))
    o.append("const Vu1AotBlockInfo kInfo%d = {0x%xu, %du, kWords%d, &block%d, Vu1Aot::kBlockFast};" % (index, pc, b.n, index, index))
    o.append("Vu1AotRegistrar kRegistrar%d(&kInfo%d);" % (index, index))
    return "\n".join(o), i


def main():
    src, dst = sys.argv[1], sys.argv[2]
    only = set(sys.argv[3:])
    os.makedirs(dst, exist_ok=True)
    texts, rejected, loops = [], {}, 0
    for path in sorted(glob.glob(os.path.join(src, "vu1_*.cpp"))):
        if only and os.path.basename(path)[4:8] not in only:
            continue
        text = open(path).read()
        pc = int(re.search(r"kInfo = \{0x([0-9a-f]+)u", text).group(1), 16)
        words = [int(x, 16) for x in re.findall(r"0x([0-9a-f]+)u", re.search(r"kWords\[\] = \{([^}]*)\}", text).group(1))]
        try:
            code, info = emit(pc, words, len(texts))
        except Unsupported as why:
            rejected[str(why)] = rejected.get(str(why), 0) + 1
            continue
        loops += info["loop"]
        texts.append(code)
    wanted = {}
    for k in range(0, len(texts), PER_FILE):
        wanted["vu1fast_%03d.cpp" % (k // PER_FILE)] = (
            "// Generated by CNK-Vita tools/vu1_fast.py from game microcode: do not commit.\n"
            '#include "runtime/ps2_vu1_fast.h"\n\nnamespace\n{\nusing namespace vu1fast;\nusing A = Vu1Aot;\n\n'
            + "\n\n".join(texts[k:k + PER_FILE]) + "\n}\n")
    for old in glob.glob(os.path.join(dst, "vu1fast_*.cpp")):
        if os.path.basename(old) not in wanted:
            os.remove(old)
    for name, text in wanted.items():
        p = os.path.join(dst, name)
        if not os.path.exists(p) or open(p).read() != text:
            open(p, "w").write(text)
    print("%d fast blocks (%d loops) in %d files; rejected: %s" % (len(texts), loops, len(wanted), rejected or "none"))


if __name__ == "__main__":
    main()
