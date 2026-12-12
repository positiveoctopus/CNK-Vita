#!/usr/bin/env python3
"""Refuse a VPK that must not be shipped.

Fails (exit 1) when the archive:
  - has no eboot.bin
  - contains a Sony module (*.suprx other than ones we build, e.g. libshacccg.suprx)
  - contains a disc image (.iso/.ciso/.cso/.bin+.cue/.chd/.gcm/.rvz/.wia)
  - contains the user's game files: a PS2 executable (SLUS_/SLES_/SCUS_/SCES_ etc.), an ELF,
    an IRX module, SYSTEM.CNF, or anything under a disc/ folder
  - contains recompiled output (generated/ or *_recomp* sources)

Usage: check_vpk_contents.py game.vpk
"""
from __future__ import annotations

import re
import sys
import zipfile

DISC_IMAGE = re.compile(r"\.(iso|ciso|cso|chd|cue|gcm|rvz|wia|mdf|nrg|img)$", re.I)
PS2_EXEC = re.compile(r"(^|/)(SLUS|SLES|SCUS|SCES|SLPS|SLPM|SCPS|SLKA|SCKA)_\d{3}\.\d{2}$", re.I)
SONY_MODULE = re.compile(r"\.(suprx|skprx)$", re.I)
# Open-source GL stack the PS2Recomp Vita runtime ships in app0:module/ (PVR_PSP2 by GrapheneCt,
# gl4es4vita by SonicMastr). Exact names only; anything else ending in .suprx is still refused.
ALLOWED_MODULES = {
    "module/libGLESv1_CM.suprx", "module/libGLESv2.suprx", "module/libIMGEGL.suprx",
    "module/libgpu_es4_ext.suprx", "module/libpvr2d.suprx", "module/libpvrPSP2_WSEGL.suprx",
    "module/libGL.suprx",
}


def problems(names: list[str]) -> list[str]:
    out = []
    if "eboot.bin" not in names:
        out.append("no eboot.bin in archive")
    for n in names:
        low = n.lower()
        if SONY_MODULE.search(n) and n not in ALLOWED_MODULES:
            out.append(f"{n}: Sony/kernel module must not be redistributed")
        if DISC_IMAGE.search(n):
            out.append(f"{n}: disc image")
        if PS2_EXEC.search(n):
            out.append(f"{n}: PS2 game executable (user-supplied, never bundled)")
        if low.endswith((".elf", ".irx")) or low.endswith("system.cnf"):
            out.append(f"{n}: game binary or disc file")
        if low.startswith(("disc/", "data/disc/")) or "/disc/" in low:
            out.append(f"{n}: disc contents")
        if low.startswith("generated/") or "_recomp" in low:
            out.append(f"{n}: recompiled game code")
    return out


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    try:
        with zipfile.ZipFile(sys.argv[1]) as z:
            names = z.namelist()
    except (OSError, zipfile.BadZipFile) as e:
        print(f"ERROR: cannot open VPK: {e}")
        return 1
    bad = problems(names)
    for b in bad:
        print(f"ERROR: {b}")
    print(f"{len(names)} entries; {len(bad)} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
