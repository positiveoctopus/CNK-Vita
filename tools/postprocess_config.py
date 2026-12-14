#!/usr/bin/env python3
"""Restrict recompilation to the real code regions.

The boot ELF keeps code and data in one PROGBITS section, so the analyzer also "finds" functions
inside data and the recompiler emits garbage (and thousands of unhandled-opcode errors) for them.
config/code_regions.txt lists the address ranges that really hold EE code for a given build;
every function the analyzer reports outside them is added to `skip`, and a function map CSV
(the format PS2Recomp reads from a Ghidra export: name,start,end,size) is written for the functions
inside them, each ending at the next function's start and never past its region's end. The map is
written next to the config and referenced from general.ghidra_output.

Usage: postprocess_config.py <config.toml> <code_regions.txt> <elf-sha1>
Function names and addresses come from the analyzer's own output, never from this repository.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path


def load_tables(path: Path, sha1: str) -> list[tuple[int, int]]:
    """Lines 'table lo-hi': arrays of u32 function pointers (e.g. C++ constructor tables)."""
    tables, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            active = line[1:-1].strip() == sha1
            continue
        if active and line.startswith("table "):
            lo, hi = (int(x, 16) for x in line.split()[1].split("-"))
            tables.append((lo, hi))
    return tables


def table_targets(elf: Path, tables: list[tuple[int, int]]) -> list[int]:
    """Read pointers out of the ELF's PT_LOAD segments."""
    import struct
    data = elf.read_bytes()
    phoff, = struct.unpack_from("<I", data, 0x1C)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x2A)
    segs = []
    for i in range(phnum):
        p_type, p_offset, p_vaddr, _, p_filesz = struct.unpack_from("<5I", data, phoff + i * phentsize)
        if p_type == 1:
            segs.append((p_vaddr, p_offset, p_filesz))
    out = []
    for lo, hi in tables:
        for addr in range(lo, hi, 4):
            for vaddr, off, size in segs:
                if vaddr <= addr < vaddr + size:
                    target, = struct.unpack_from("<I", data, off + addr - vaddr)
                    if target and target % 4 == 0:
                        out.append(target)
    return out


def load_scans(path: Path, sha1: str) -> list[tuple[int, int]]:
    """Lines 'scan lo-hi': data ranges searched for pointers to function starts (vtables etc.)."""
    scans, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            active = line[1:-1].strip() == sha1
            continue
        if active and line.startswith("scan "):
            lo, hi = (int(x, 16) for x in line.split()[1].split("-"))
            scans.append((lo, hi))
    return scans


JR_RA = 0x03E00008


def scan_function_pointers(elf: Path, scans, regions, exclude: set[int],
                           known_starts: set[int]) -> list[int]:
    """Pointers in data that look like function starts.

    A value is accepted when it points into a code region, is 8-aligned, is not a jump-table case
    label (exclude), and either opens a stack frame (addiu sp,sp,-N) or directly follows the end of
    another function: jr ra, its delay slot, then at least one word of zero padding.
    """
    import struct
    data = elf.read_bytes()
    phoff, = struct.unpack_from("<I", data, 0x1C)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x2A)
    segs = []
    for i in range(phnum):
        p_type, p_offset, p_vaddr, _, p_filesz = struct.unpack_from("<5I", data, phoff + i * phentsize)
        if p_type == 1:
            segs.append((p_vaddr, p_offset, p_filesz))

    def word(addr):
        for vaddr, off, size in segs:
            if vaddr <= addr < vaddr + size - 3:
                return struct.unpack_from("<I", data, off + addr - vaddr)[0]
        return None

    def looks_like_start(t):
        first = word(t)
        if first is not None and (first >> 16) == 0x27BD and (first & 0x8000):
            return True                                   # addiu sp,sp,-N
        a, zeros = t - 4, 0
        while zeros < 8 and word(a) == 0:
            a -= 4
            zeros += 1
        # a is now the last non-zero word before t; it must be the delay slot of a function's last
        # control transfer, with at least one padding word between that delay slot and t. The last
        # transfer is jr ra (return), j (tail call: thin forwarding methods end this way, e.g. the
        # vtable entry 0x535D10) or jr <reg> (indirect tail call).
        def ends_function(insn):
            return insn is not None and (insn == JR_RA or (insn >> 26) == 0x02 or
                                         ((insn >> 26) == 0 and (insn & 0x3F) == 0x08))
        if ends_function(word(a - 4)) and a + 4 < t:
            return True
        if ends_function(word(a)) and zeros >= 2:         # transfer; nop (delay); padding...
            return True
        return False

    def branch_target(a):
        i = word(a)
        if i is None:
            return None
        op, off = i >> 26, ((i & 0xFFFF) ^ 0x8000) - 0x8000
        if op in (4, 5, 6, 7, 20, 21, 22, 23) or (op == 1 and ((i >> 16) & 31) in (0, 1, 2, 3, 16, 17, 18, 19)) \
                or (op == 17 and ((i >> 21) & 31) == 8):
            return a + 4 + off * 4
        return None

    def crosses_branch(t, prev_start, next_start):
        """True if splitting [prev_start, next_start) at t would cut a local branch in two."""
        for a in range(prev_start, t, 4):
            b = branch_target(a)
            if b is not None and t < b < next_start:
                return True
        for a in range(t, next_start, 4):
            b = branch_target(a)
            if b is not None and prev_start <= b < t:
                return True
        return False

    found = set()
    # Addresses built in code: lui rX,hi then (within a few instructions, rX not overwritten)
    # addiu/ori rY,rX,lo. Used for callbacks passed as arguments (e.g. array constructor loops).
    for rlo, rhi in regions:
        for a in range(rlo, rhi, 4):
            i = word(a)
            if i is None or (i >> 26) != 0x0F:          # lui
                continue
            rx, hi16 = (i >> 16) & 31, i & 0xFFFF
            for b in range(a + 4, min(a + 36, rhi), 4):
                j = word(b)
                if j is None:
                    break
                op, rs, rt = j >> 26, (j >> 21) & 31, (j >> 16) & 31
                if op in (0x09, 0x0D) and rs == rx:      # addiu / ori using rX
                    lo16 = j & 0xFFFF
                    t = ((hi16 << 16) + ((lo16 ^ 0x8000) - 0x8000 if op == 0x09 else lo16)) & 0xFFFFFFFF
                    if t % 8 == 0 and t not in exclude and any(x <= t < y for x, y in regions) \
                            and looks_like_start(t):
                        found.add(t)
                    break
                # stop if rX is redefined (rough: any I-type with rt==rX, or R-type with rd==rX)
                if (op != 0 and op not in (0x2B, 0x28, 0x29, 0x3F, 0x1F) and rt == rx) or \
                        (op == 0 and ((j >> 11) & 31) == rx):
                    break
    for lo, hi in scans:
        for addr in range(lo, hi, 4):
            t = word(addr)
            if t is None or t % 8 or t in exclude:
                continue
            if any(rlo <= t < rhi for rlo, rhi in regions) and looks_like_start(t):
                found.add(t)

    # Tail calls: j <target> that leaves the function it is in. The analyzer registers jal targets
    # as functions but not j targets; sixth host boot stopped at one (0x42EC90, reached by j from
    # the forwarding method 0x535D10).
    import bisect
    known_sorted = sorted(known_starts)
    for rlo, rhi in regions:
        for a in range(rlo, rhi, 4):
            i = word(a)
            if i is None or (i >> 26) != 0x02:
                continue
            t = ((a + 4) & 0xF0000000) | ((i & 0x03FFFFFF) << 2)
            if t % 4 or t in exclude or t in known_starts or not any(x <= t < y for x, y in regions):
                continue
            k = bisect.bisect_right(known_sorted, a) - 1
            f_lo = known_sorted[k] if k >= 0 else rlo
            f_hi = known_sorted[k + 1] if k + 1 < len(known_sorted) else rhi
            if not (f_lo <= t < f_hi):                    # leaves the enclosing function
                found.add(t)

    # Safety net: drop any candidate that would cut a local branch of the function it sits in.
    known = known_sorted
    kept = []
    for t in sorted(found):
        if t in known_starts:
            kept.append(t)
            continue
        k = bisect.bisect_right(known, t) - 1
        if 0 <= k < len(known) - 1 and crosses_branch(t, known[k], known[k + 1]):
            continue
        kept.append(t)
    rejected = len(found) - len(kept)
    if rejected:
        print(f"postprocess: {rejected} pointer candidate(s) rejected: would split a function at a branch")
    return kept


def load_unstubs(path: Path, sha1: str) -> list[str]:
    """Lines 'unstub prefix': library functions to recompile from the game's own code instead of
    binding them to the runtime's HLE stub (e.g. libmpeg, which then drives the emulated IPU)."""
    prefixes, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            active = line[1:-1].strip() == sha1
            continue
        if active and line.startswith("unstub "):
            prefixes.append(line.split()[1])
    return prefixes


def load_patches(path: Path, sha1: str) -> list[tuple[int, int]]:
    """Lines 'patch addr value': replace one EE instruction word before recompiling."""
    patches, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line.startswith("[") and line.endswith("]"):
            active = line[1:-1].strip() == sha1
            continue
        if active and line.startswith("patch "):
            _, addr, value = line.split()
            patches.append((int(addr, 16), int(value, 16)))
    return patches


def load_regions(path: Path, sha1: str) -> list[tuple[int, int]]:
    regions, active = [], False
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            active = line[1:-1].strip() == sha1
            continue
        if active and not line.startswith(("table ", "scan ", "unstub ", "patch ")):
            lo, hi = (int(x, 16) for x in line.split("-"))
            regions.append((lo, hi))
    return regions


def main() -> int:
    if len(sys.argv) != 4:
        print(__doc__)
        return 2
    cfg_path, regions_path, sha1 = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    regions = load_regions(regions_path, sha1)
    if not regions:
        print(f"postprocess: no code regions for sha1 {sha1}; config left unchanged")
        return 0

    cfg = cfg_path.read_text()
    out_dir = re.search(r'^output\s*=\s*"([^"]+)"', cfg, re.M)
    if not out_dir:
        print("postprocess: no output path in config", file=sys.stderr)
        return 1

    # Function names are taken from the previous pass's output files: <name>_0x<addr>.cpp
    names = []
    for f in Path(out_dir.group(1)).glob("*_0x*.cpp"):
        m = re.match(r"(.+)_0x([0-9a-fA-F]+)\.cpp$", f.name)
        if not m:
            continue
        addr = int(m.group(2), 16)
        if not any(lo <= addr < hi for lo, hi in regions):
            names.append(f"{m.group(1)}@0x{addr:08X}")
    names.sort(key=lambda n: int(n.split("@0x")[1], 16))

    inside = []
    for f in Path(out_dir.group(1)).glob("*_0x*.cpp"):
        m = re.match(r"(.+)_0x([0-9a-fA-F]+)\.cpp$", f.name)
        if m:
            addr = int(m.group(2), 16)
            if any(lo <= addr < hi for lo, hi in regions):
                inside.append((addr, m.group(1)))
    # Functions reached only through pointer tables (never called directly) are invisible to the
    # analyzer: add them from the tables listed in code_regions.txt.
    elf_m = re.search(r'^input\s*=\s*"([^"]+)"', cfg, re.M)
    if elf_m:
        elf_path = Path(elf_m.group(1))
        if not elf_path.is_absolute():
            elf_path = Path.cwd() / elf_path
        extra = table_targets(elf_path, load_tables(regions_path, sha1))
        inside += [(a, f"tblfn_{a:08X}") for a in extra if any(lo <= a < hi for lo, hi in regions)]
        if extra:
            print(f"postprocess: {len(extra)} function pointer(s) from tables")

        # Jump-table case labels point into the middle of functions: never treat them as starts.
        case_labels = set()
        jt = cfg.split("[jump_tables]", 1)
        if len(jt) == 2:
            for v in re.findall(r"0x[0-9a-fA-F]+", jt[1]):
                case_labels.add(int(v, 16))
        known = {a for a, _ in inside}
        ptrs = scan_function_pointers(elf_path, load_scans(regions_path, sha1), regions, case_labels, known)
        new_ptrs = [a for a in ptrs if a not in known]
        inside += [(a, f"ptrfn_{a:08X}") for a in new_ptrs]
        print(f"postprocess: pointer scan (data + lui/addiu in code): {len(ptrs)} candidate start(s), {len(new_ptrs)} new")

    # One entry per address. The analyzer can report an "entry_<caller>" alias at the same address
    # as the real function; two rows with one start give one of them size 0 and the recompiler then
    # emits no body for that address (seen at 0x445A90, the kCopy syscall wrapper).
    by_addr: dict[int, str] = {}
    for addr, name in sorted(set(inside)):
        prev = by_addr.get(addr)
        if prev is None or (prev.startswith("entry_") and not name.startswith("entry_")):
            by_addr[addr] = name
    inside = sorted(by_addr.items())
    rows = ["name,start,end,size"]
    for i, (addr, name) in enumerate(inside):
        region_end = next(hi for lo, hi in regions if lo <= addr < hi)
        nxt = inside[i + 1][0] if i + 1 < len(inside) else region_end
        end = min(nxt, region_end)
        rows.append(f"{name},0x{addr:08X},0x{end:08X},{end - addr}")
    map_path = cfg_path.with_name("function_map.csv")
    map_path.write_text("\n".join(rows) + "\n")
    cfg, n_map = re.subn(r'^ghidra_output\s*=\s*"[^"]*"', f'ghidra_output = "{map_path}"', cfg,
                         count=1, flags=re.M)
    if n_map != 1:
        print("postprocess: no ghidra_output entry in config", file=sys.stderr)
        return 1
    print(f"postprocess: function map with {len(inside)} function(s) -> {map_path}")

    body = ",\n".join(f'  "{n}"' for n in names)
    new_skip = f"skip = [\n{body}\n]" if names else "skip = []"
    cfg, n = re.subn(r"^skip\s*=\s*\[[^\]]*\]", new_skip, cfg, count=1, flags=re.M)
    if n != 1:
        print("postprocess: no skip = [...] entry in config", file=sys.stderr)
        return 1
    # The analyzer's "self-modifying code" heuristic replaces any `sw` followed by j/jal with a NOP
    # when the store address lies in the (single, code+data) PROGBITS section. On this ELF every
    # hit is an ordinary store to a global (59 of them, e.g. 0x424254 re-arms the GS-ready flag
    # 0x649310 in the FINISH handler; without it the VIF1 queue stalls after two frames). A static
    # recompile cannot honour self-modifying code anyway, so drop these patches.
    cfg, n_smc = re.subn(r'^\s*\{[^}\n]*\},?\s*#\s*Potential self-modifying code\s*\n', "", cfg,
                         flags=re.M)
    if n_smc:
        print(f"postprocess: dropped {n_smc} false-positive self-modifying-code NOP patch(es)")
    unstubs = load_unstubs(regions_path, sha1)
    if unstubs:
        m = re.search(r"^stubs\s*=\s*\[([^\]]*)\]", cfg, re.M)
        if m:
            entries = re.findall(r'"([^"]+)"', m.group(1))
            kept_stubs = [e for e in entries if not any(e.split("@")[0].startswith(p) for p in unstubs)]
            body = ",\n".join(f'  "{e}"' for e in kept_stubs)
            cfg = cfg[:m.start()] + f"stubs = [\n{body}\n]" + cfg[m.end():]
            print(f"postprocess: {len(entries) - len(kept_stubs)} stub(s) removed by unstub {' '.join(unstubs)}")
    patches = load_patches(regions_path, sha1)
    if patches:
        m = re.search(r"^instructions\s*=\s*\[", cfg, re.M)
        if not m:
            print("postprocess: no [patches] instructions = [...] entry in config", file=sys.stderr)
            return 1
        body = "".join(f'\n  {{ address = "0x{a:X}", value = "0x{v:08X}" }},' for a, v in patches)
        cfg = cfg[:m.end()] + body + cfg[m.end():]
        print(f"postprocess: {len(patches)} instruction patch(es) from code_regions.txt")
    cfg_path.write_text(cfg)
    print(f"postprocess: {len(names)} data-region function(s) added to skip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
