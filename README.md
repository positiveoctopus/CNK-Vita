# CNK-Vita

Crash Nitro Kart recompilation targeting PlayStation Vita hardware.

The port statically recompiles the **PS2** executable to C++ with
[PS2Recomp](https://github.com/ran-j/PS2Recomp) (GPL-3.0), then builds that code natively for the
Vita's ARM CPU. The PS2 hardware (GS/VIF/VU1 graphics, SPU2 audio, IOP, pads, memory card) is
reimplemented on the Vita. This repository ships no game code or data. You run the recompiler on
your own copy of the game.

## Status

| Stage | State |
|---|---|
| 0. Boot shell VPK (toolchain, title ID, LiveArea, data check) | **Builds** (VitaSDK, GCC 15.2), passes both gates. **Not yet run on a Vita.** |
| 1. Recompile `SLES_515.11` and run it on a PC host | **Recompiles** (23k functions, 0 errors). On a Linux host the game **boots, plays the intro FMVs and the opening cutscene, and runs the whole front end**: 3D menus, text, track preview movies, character select, memory card save/load (patches 0001–0018). |
| 2. Function map plus per-build config | **Done** (`tools/postprocess_config.py`, `config/code_regions.txt`). |
| 3. PS2 runtime on the Vita | **Builds** as `ps2EntryRunner.vpk` (title `CNKV00001`) via `tools/build_vita.sh`. No game linked yet. **Not run on a Vita.** |
| 4. Gameplay (first race) | **In progress.** A Quick Race now loads and the race is drawn (scratchpad crash fixed by patches 0020–0021), but it runs slowly on the PC host (about 11% of real speed with the new VU1 block recompiler, patch 0024; about 6% before). Character models are also untextured in races. Details and next steps in [HANDOFF.md](HANDOFF.md). |
| 5. Vita build of the recompiled code, memory and performance work | Started: the Vita host layer on vitaGL builds (patch 0031); never run on a Vita |

Latest fixes: patch 0016 aligns `LQ`/`SQ` 128-bit accesses (the R5900 ignores the low 4 address bits; without
this the front end was flat colour panels). Debug switches and the full history are in [HANDOFF.md](HANDOFF.md).
To continue the work with another AI agent, see [AGENT_HANDOFF_PROMPT.md](AGENT_HANDOFF_PROMPT.md).

## End users

1. Install the VPK (title ID `CNKV00001`).
2. Copy files from **your own** PS2 disc to the Vita:
   ```
   ux0:data/cnk/SLES_515.11     <- the boot executable named in your disc's SYSTEM.CNF
   ux0:data/cnk/disc/           <- the rest of the disc contents
   ```
   That is the PAL release (Europe, En/Fr/De/Es/It/Nl), the one this port targets. Other releases
   use a different name: use the one
   on the `BOOT2` line of your `SYSTEM.CNF`.
3. The GS is drawn with vitaGL, whose shaders are compiled on the console by `libshacccg.suprx`:
   extract it from your own console to `ur0:data/libshacccg.suprx` (for example with
   ShaRKBR33D). It is never bundled. Compiled shaders are cached in `ux0:data/cnk/shader_cache/`;
   messages from the runtime go to `ux0:data/cnk/stderr.log`.

## Developers

```bash
# VitaSDK
export VITASDK=$HOME/vitasdk PATH=$VITASDK/bin:$PATH
git clone https://github.com/vitasdk/vdpm && (cd vdpm && ./bootstrap-vitasdk.sh && ./install-all.sh)

# Vita build
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release && cmake --build build
python3 tools/check_vpk.py build/cnk_vita.vpk            # will it install?
python3 tools/check_vpk_contents.py build/cnk_vita.vpk   # may it be shipped? (no game data/modules)

# Recompiler (host PC)
tools/fetch_ps2recomp.sh                                  # pinned commit, plus patches/PS2Recomp/*.patch
# Linux host deps: libxrandr-dev libxinerama-dev libxcursor-dev libxi-dev libgl-dev libasound2-dev
#                  libavcodec-dev libavformat-dev libavutil-dev libswresample-dev libswscale-dev
env -u VITASDK cmake -S third_party/PS2Recomp -B third_party/PS2Recomp/out/build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DPS2X_BUILD_STUDIO=OFF
cmake --build third_party/PS2Recomp/out/build
tools/recomp.sh /path/to/your/extracted/disc              # writes generated/ (git-ignored)

# Vita runtime: builds vitaGL from source at a pinned commit (tools/build_vitagl.sh), then the VPK
tools/build_vita.sh
```

For retail (stripped) ELFs, export a function map with PS2Recomp's Ghidra script
(`ps2xRecomp/tools/ghidra/ExportPS2Functions.java`) and commit the resulting config as
`config/cnk.toml`, using `@ELF@`/`@OUT@` placeholders. Commit addresses and names only, never code.
Record the SHA-1 that `tools/recomp.sh` prints in `config/known_builds.txt`.

Never commit `generated/`, the ELF or disc files. Never put them in a VPK.

## Native functions (hot paths)

Recompiled code is literal: one C++ statement per MIPS instruction. The plan, following Celosia
(Shadow of the Colossus), is to replace only the functions a profile shows are hot with hand-written
native C++, one at a time:

1. Profile the recompiled game and rank functions by share of frame time (not call count).
2. Write the replacement in `native/fn_<name>.cpp` from what the function does: its inputs, outputs
   and the guest memory it touches. Do not copy the generated C.
3. Run with `CNK_NATIVE_VERIFY=1` on the host build. Each call runs the recompiled version on a
   snapshot and the native one on the live state, and stops at the first difference in registers
   or guest RAM. This works only for leaf functions with no syscalls or runtime calls.
4. Add the function to `kNativeFunctions` in `native/cnk_overrides.cpp`. That uses PS2Recomp's game
   override hook (`registerFunction` replaces the recompiled function at that address) and applies
   only when the ELF name, entry point and CRC32 match the supported build.

Track progress as the share of guest calls and of game-thread time spent in native code, not as a
count of functions ported.

## Credits and licences

- PS2Recomp by ran-j, GPL-3.0. Because the recompiled build links its runtime, the port is GPL-3.0 too.
- VitaSDK; vitaGL and vitaShaRK by Rinnegatamante (vitaShaRK is LGPL-3.0), linked statically.
- celosia by HenryKun55 (GPL-3.0): the Vita host layer (`platform/vita/raylib`, patch 0031) and the
  GS-on-vitaGL scheme follow its code; see `docs/riferimento_celosia.md`.
- raylib (desktop host). The older Vita host path (Quenom's raylib port on PVR_PSP2 + gl4es4vita)
  is still in PS2Recomp behind `-DPS2X_VITA_VITAGL_SHIM=OFF`; the default VPK bundles no GL modules.
