# Draft patches (not applied)

Backup of work in progress. `tools/fetch_ps2recomp.sh` applies only `patches/PS2Recomp/`, never this folder.

- `0033-draft.patch`: applies on top of 0032. **Not compiled in full and not run, on PC or on a Vita.** Fewer resume
  labels in the generated code, batched EE timers, scheduler and dispatch fast paths, scalar GPR access, one-compare RAM
  access, NEON helpers, no pc store before simple instructions, runtime logs off on the Vita, core 3 test (CapUnlocker).
  Register, memory and NEON helpers and the core 3 test are adapted from celosia
  (https://github.com/HenryKun55/celosia, GPL-3.0). It moves to `patches/PS2Recomp/` once boot, menus and race pass.
