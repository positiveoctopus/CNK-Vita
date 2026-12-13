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
| 0. Boot shell VPK (toolchain, title ID, LiveArea, data check) | **Builds** (VitaSDK, GCC 15.2). **Not yet run on a Vita.** |
| 1. Recompile the ELF on a PC host and boot it there | **Recompiles** `SLES_515.11` (23k functions, 0 recompiler errors) and **boots on a Linux host** through heap setup, C++ constructors, SIF RPC, IOP module loading (LIBSD real IRX; USBD and the Logitech wheel driver replaced by a no-device HLE, patch 0004) through the first disc reads (`POOLS.CSV`, `ASSETS.GFC`, `ASSETS.GOB`), loading the real pad, memory card and audio IRX modules (PADMAN, MCMAN, CRI ADX, SDRDRV, VVAA), and **draws the first screen** (legal notice). Patch 0005 adds the GS interrupt (CSR.VSINT on INTC 0), which the game's frame loop waits on. After the legal screen the frame loop now keeps running (thousands of frames, double-buffered at FBP 0/0x90): `tools/postprocess_config.py` drops 59 false-positive "self-modifying code" NOP patches from the analyzer (one of them, 0x424254, re-armed the GS-ready flag 0x649310 and its loss stalled the VIF1 queue after two frames); the Logitech wheel HLE answers port enumeration with "no more devices" (a zero reply looped forever); a GS FINISH raised while the previous one is still pending is held and raised after the guest clears CSR.FINISH (patch 0008). Patch 0010 fixes a runtime bug in `dispatchGuestBranch`: when a checkpoint unwound a recursive call chain, an outer call to the same function took the pending resume pc for a normal return and continued with the callee's stack frame (the game later returned to $ra = 0); five runs out of five now keep running. Patch 0011 lets the emulated clock catch up with the host clock when it falls behind (`PS2X_REALTIME=0` turns this off): the runtime charges guest code a small fixed cost per call, so while CNK spun in its boot loop polling its T1-based clock, its 4-second wait took about 35 s of wall time. The main loop now runs one iteration per vsync (60 per second, was about 12.5) and the boot state machine (`0x10A2B0`, state in `[0x750AE0]`) leaves state 0 after about 5 s, loads the memory card modules and reaches state 0xB. The same patch latches an INTC/DMAC cause raised while masked and delivers it when the cause is re-enabled, as the hardware does. State 0xB is the intro (`UI/INTRO*` data: logos, controller check, language select); it waits for input. Pressing X in the window (keyboard X = cross, Enter = Start; F1 hides the runtime debugger panel) gets past the intro: the game plays its FMVs from `VIDEO\` (CRI Sofdec: `INTRO\ALCHEMY.SFD` and the following movies) and then **draws its 3D scenes**. Three fixes got the movies playing: patch 0013 caps the realtime catch-up at 3x the executed cycles (an interrupt handler that cost more host time than a frame got a new VBLANK every slice and the interrupted loop never finished); CRI Sofdec feeds the IPU itself through DMA channel 4, so `config/code_regions.txt` now has `unstub sceMpeg`/`_sceMpeg`/`sceIpu` lines (read by `tools/postprocess_config.py`) and the game's own libmpeg runs on the runtime's emulated IPU instead of the HLE stubs; the HLE `sceMpegGetPicture` (still used by other games) now calls the registered nodata callback. Patch 0015 presents the picture at the TV's 4:3 aspect (the PS2 stretches its 512-pixel scan-out across the screen; `PS2X_ASPECT=16:9` or `square` override it), reuses the invocation stacks of deleted threads (CRI creates threads for every movie and the never-released 16 KiB stacks ran out after the `SEQ01` cutscene) and implements `sceSdTransToIOP`. The game now runs past the intro movies and the opening cutscene, loads the front end and scans the track preview movies (`VIDEO\TRACKS\*.SFD`) for 200+ s without stopping; Patch 0016 fixed the front end, which was drawn as flat colour panels: `LQ`/`SQ` (and `LQC2`/`SQC2`) ignore the low four address bits on the R5900, the runtime used the raw address, so the game's unaligned `LQ`+`QFSRV` load idiom shifted its matrices twice and every VU1 vertex collapsed to one point. The **front end now renders fully** (3D background, text, menus, track preview movies, character select), and the memory card save is created, saved and loaded. Starting a Quick Race shows the loading screen and then the main thread calls a null virtual method (`0x1ec674`): an object allocated by the pool allocator at `0x510530` gets its vtable from its class descriptor (`+0x60`), and that descriptor holds a scratchpad address instead of a vtable; the game runs on the Intrinsic Alchemy engine, the descriptor is the `igMetaObject` of `igGeometryAttr1_5` (a class loaded with the track data) and its instance vtable field holds `0x70000bf8`; this is under investigation (`PS2X_RAM_DUMP_ON_FAULT=1` dumps RAM and scratchpad at the first such fault, patch 0017). Debug switches: `PS2X_EE_TRACE`, `PS2X_IOP_TRACE`, `PS2X_CD_TRACE`, `PS2X_DMA_TRACE`, `PS2X_CALL_PROFILE` (patch 0006), `PS2X_WATCH_CALLS`/`PS2X_WATCH_MEM`/`PS2X_WATCH_RA`/`PS2X_WATCH_WRITE` (patch 0007), `PS2X_VRAM_DUMP=N` (patch 0008), `PS2X_WATCH_QUIET=1` with a crash dump of the last writes, calls and dispatches (patches 0009-0010), `PS2X_PIPE_STATS=1` (VIF codes, XGKICKs, GIF packets and primitive kicks per 300 vsyncs, plus VIF1/DMA registers), `PS2X_XGKICK_DUMP=N`/`PS2X_XGKICK_SKIP=N` (hex dump of PATH1 packets), `PS2X_WATCH_EVERY=N` (log every Nth watched call), `PS2X_TIMER_TRACE=1` (patch 0011), `PS2X_WATCH_STR=1` (print watched-call arguments that point at strings, patch 0012), `PS2X_EE_THREADS=1` (guest thread list every 300 vsyncs, patch 0013), `PS2X_DEBUG_UI=0` (start with the debugger panel hidden, patch 0014), `PS2X_PRMODE_TRACE`, `PS2X_TRX_TRACE`/`PS2X_TRX_TRACE_FROM` (GS image uploads), `PS2X_PRIM_FBP`, `PS2X_PRIM_FROM`/`PS2X_PRIM_N` (every primitive with its vertices from a vsync), `PS2X_PRIM_BIG`/`PS2X_PRIM_TBP_LO`/`PS2X_PRIM_TBP_HI`/`PS2X_PRIM_AFTER`, `PS2X_GS_ZPASS`, `PS2X_PEEK=addr,...` (guest words and per-channel DMA starts every 300 vsyncs), `PS2X_RAM_DUMP_AT=vsync`, `PS2X_VU1_DUMP_AT=vsync`/`PS2X_VU1_DUMP_N`, `PS2X_UNPACK_TRACE_FROM`/`PS2X_UNPACK_TRACE_MAXADDR`, `PS2X_CHAIN_TRACE_FROM`, `PS2X_CD_TRACE_MAX` (patch 0016), `PS2X_RAM_DUMP_ON_FAULT=1` (patch 0017), `PS2X_WATCH_ARG=hex` (log only watched calls whose a0, a1 or a2 equals the value, patch 0018) |
| 2. Function map plus per-build config | **Done**: `tools/postprocess_config.py` builds the map from `config/code_regions.txt` (code regions, constructor table, vtable/pointer scan, `lui`+`addiu` pairs, tail-call targets) |
| 3. PS2 runtime on the Vita | **Builds** as `ps2EntryRunner.vpk` (title `CNKV00001`, passes both gates) via `tools/build_vita.sh`, with our patches: ARMv7 NEON fallback, mpg123 link fix, LiveArea assets. No game linked yet. **Not run on a Vita.** Graphics path: raylib on SDL2 + PVR_PSP2 GLES + gl4es |
| 4. Audio, pads, memory card, disc file reads | Not started |
| 5. Vita build of the recompiled code, memory and performance work | Not started |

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
3. Whether the GLES path (PVR_PSP2 + gl4es) needs `libshacccg.suprx` in `ur0:data/` is not yet
   checked on hardware. If it does, extract it
   from your own console. It is never bundled.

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

# Vita runtime (once: third_party/PS2Recomp/vita/setup.sh installs the GL stack into $VITASDK)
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
- VitaSDK, vita2d, raylib (Quenom's Vita port), SDL2.
- PVR_PSP2 (GrapheneCt) and gl4es4vita (SonicMastr): GL modules bundled by the runtime VPK and
  allowlisted by name in `tools/check_vpk_contents.py`.
