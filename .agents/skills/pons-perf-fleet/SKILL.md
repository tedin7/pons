---
name: pons-perf-fleet
description: >-
  Multi-node build, benchmarking, profiling, and release toolkit for Pons (Android Steam
  gaming app: Box64 fork tedin7/box64, Mesa Turnip Adreno 830, PonsProton Wine 11.0-3 + DXVK 3.2,
  pons-fastpath, and Gradle APK). Activate whenever optimizing Pons or running/tuning Windows or
  Linux Steam games (e.g. Mount & Blade II: Bannerlord, CK3), building Box64/Mesa/tools/APK fast
  across proxmox + arvos-next + tablet, or running Wave 2+ autonomous optimization loops.
---

# Pons Performance & Build Fleet

Fast 3-node workflow for iterating on Pons (Box64, Mesa Turnip, Wine/DXVK, `pons-fastpath`, and the Android APK) with minimum build turnaround (~8–55 s incremental Box64, ~12 s tools, ~31 s APK) and strict Two-Loop verification (`autonomous-codebase-optimization`).

## 3-Node Topology & Parallelism Rules

Always parallelize independent work across all 3 nodes simultaneously:

| Node | Hardware | Role | Key Paths |
|---|---|---|---|
| **Tablet (local)** | OnePlus Pad 3, Snapdragon 8 Elite Oryon @ 4.32 GHz, Adreno 830, 15 GB RAM, Android 16 | Clean-room Outer Loop (`pp-suite.sh`, `pp-prof.sh`), live Wine/DXVK/game FPS profiling, **exclusive loopback ADB** (`100.69.75.43:5555`) | `/root/projects/pons`, `/root/.gemini/config/skills/pons-perf-fleet` |
| **`proxmox`** | 12 cores x86_64 (low load ~1) | **Fast Build Farm**: incremental Release Ninja Box64 (`~8–55 s`), Mesa Turnip, Gradle 8.11.1 + Android SDK 35 + NDK 27.2 APK builds (`~31 s`) | `/root/pons-work/box64-latest-{src,cache}`, `/root/pons-bench/build_box64_delta.sh`, `/root/pons`, `/opt/android-sdk`, `/opt/gradle-8.11.1`, `/root/pons-work/keys` |
| **`arvos-next`** | 16 cores x86_64 | **Deterministic Yardsticks & Publishing**: `pons-qemu` exact ARM64 insn counter (`inflation.sh`, immune to host CPU load), `pons-box64test` 36-test suite, `eval_fastpath_immutable.sh`, `pons-tools` (`~12 s`), `tools/wine/build.sh` (cached), `tedin7/box64` fork, `gh` CLI (`tedin7`), ledger | `/root/pons`, `/root/pons-wt-{box64,fastpath}`, `/root/pons-work/{tedin7-box64,wine-cache,out,release-out}`, `/root/pons-bench/` |

> **Never open a new tmux window on `arvos-next`** unless the user asks — orchestrate `proxmox` and `arvos-next` directly over SSH from this session.

## Helper Scripts (`scripts/`)

Run [scripts/fleet-status.sh](./scripts/fleet-status.sh) first in any new wave to confirm ADB, build caches, and load across all 3 nodes:

1. **[scripts/fleet-status.sh](./scripts/fleet-status.sh)** — 2-second health check of tablet ADB/thermals, `proxmox` load/caches/SDK, and `arvos-next` Docker/worktrees/ledger.
2. **[scripts/box64-trial.sh](./scripts/box64-trial.sh)** `<trial-id> [apply.py]` — Push `apply.py` to `proxmox`, run incremental delta Release Ninja build (`build_box64_delta.sh`), stream tarball to `arvos-next`, run deterministic `inflation.sh` + 36-test suite `tools/box64/test/run.sh`.
3. **[scripts/fastpath-trial.sh](./scripts/fastpath-trial.sh)** `<tools-ver> [worktree]` — Run immutable `eval_fastpath_immutable.sh` (hard gate: `x5_leaked_mask=0`, `parity_ok=1`, `svc_total == svc_x5_cleared`), build `pons-tools-<ver>.tar.xz` (~12 s), print exact bytes + SHA-256.
4. **[scripts/tablet-deploy.sh](./scripts/tablet-deploy.sh)** `[--check] <tar.xz ...>` — Pull `.tar.xz` from `arvos-next:` (or local path), decompress locally with `xz -dc` (Android `toybox tar` lacks `xz`), loopback `adb push` (150–770 MB/s), extract into `-C $ROOTFS`, clean temp files, optionally run `pp-fastpath-check.sh`.
5. **[scripts/tablet-outer-loop.sh](./scripts/tablet-outer-loop.sh)** `<tag> [N=3]` — Run clean-room Outer Loop on OnePlus Pad 3: `pp-fastpath-check.sh`, `loadsim-x86_64` via `pp-prof.sh`, and N runs of `pp-suite.sh` with median/MAD summary ready for `fidelity_check.py`.
6. **[scripts/apk-build-release.sh](./scripts/apk-build-release.sh)** `[--publish] [--install]` — Verify `Component.kt` SHA-256 pins against `arvos-next:/root/pons-work/release-out/`, sync repo to `proxmox:/root/pons`, run Gradle 8.11.1 (`testDebugUnitTest verifyPaparazziDebug assembleDebug assembleRelease`), pull APKs to `/root/projects/pons/out/`, optionally upload to `tedin7/pons` `components` release and/or install Debug APK on tablet.
7. **[scripts/game-profile.sh](./scripts/game-profile.sh)** `<label> <command...>` — Profile a real game or Wine+DXVK workload on the tablet via `pp-prof.sh` + thermal/GPU telemetry.
8. **[scripts/pons-autobench.sh](./scripts/pons-autobench.sh)** `<launch|stop|see|act|record>` — **Full Autonomous Game Debug & Benchmark Harness**:
   - `launch <program> [--title ...] [--bench-log pons-bench-frames.jsonl] [--hud]` — launches the game through the real Pons Debug APK (`AhbFrames` zero-copy + `AudioBridge` + `ThermalGovernor`), auto-dismissing the loading overlay and writing 1 Hz JSONL frame-time / 1% low / stutter / `audio_underruns` telemetry (`FrameTelemetry.kt`).
   - `see [out.png]` — captures real compositor screenshot via `adb exec-out screencap -p` (works even with Vulkan zero-copy `AhbFrames`, unlike `Xvfb_screen0`) so the agent can visually inspect menus/HUD/FPS.
   - `act "<macro>" | --file <macro>` — injects scripted absolute clicks, typing, key holds, and **3D relative camera motion** (`R <dx> <dy>`, `orbit`) into live `DISPLAY=:0` via `pons-input`.
   - `record <tag> <seconds> [--macro resources/bannerlord-orbit.macro]` — runs repeatable movement macro while simultaneously recording APK `FrameTelemetry` JSONL, Adreno 830 hardware counters (`pons-gpuperf`), CPU/thermals, and start/mid/end screenshots into a structured `summary.json` archived to `arvos-next:/root/pons-bench/runs/<tag>/`.
   - `stop` — cleanly stops the session via `am start --ez stop true`.

## Two-Loop Optimization Discipline

Pair this skill with `autonomous-codebase-optimization` for every Wave 2+ optimization:

| Target | Fast Yardstick (Inner Loop) | Hard Invariants | True Metric (Outer Loop, N=3) |
|---|---|---|---|
| **Box64 (`tedin7/box64`)** | `arvos-next`: `tools/box64/qemu/inflation.sh` (deterministic ARM64 insn count) | `tools/box64/test/run.sh` matches upstream `2efc5e2` (`feround`, `fpu_rounding`, `x87cache`, `x87pc`, `mxcsr_rounding_interpreter`, `longjumpInSignals_nocosim`, `lock`, `avx_intrinsics`) | Tablet `pp-suite.sh` (`box64 score/libm/threads/pathfinding/matrix`, `bridge exp_direct-box64`) + game FPS |
| **Fastpath (`tools/compat/`)** | `arvos-next`: `/root/pons-bench/eval_fastpath_immutable.sh` | `x5_leaked_mask=0`, `parity_ok=1`, `svc_total == svc_x5_cleared`, tablet `pp-fastpath-check.sh` 114/114 `SAME` | Tablet `pp-suite.sh` (`open_close`, `stat`), `loadsim-x86_64`, Wine `pp-prof.sh` proot stops |
| **Mesa Turnip / DXVK / Game FPS** | Shader compile / `vkmark` / `pons-gpuperf` | No Vulkan validation crashes, `vulkaninfo` Turnip Adreno 830 + `VK_EXT_graphics_pipeline_library` | In-game frame time (median & 1% low), GPU/skin thermals, `pp-prof.sh` |

Always log every trial to `arvos-next:/root/pons-bench/optimization_ledger.jsonl` and run `fidelity_check.py --direction lower|higher --baseline-samples '[...]'` before promoting changes.

## Hard-Won Gotchas (Never Repeat These)

1. **Exclusive ADB ownership**: Android `adbd` on TCP port 5555 allows only **one** client at a time. Keep ADB connected **only** on the tablet loopback (`100.69.75.43:5555`). Disconnect remote `adb` on `arvos-next`/`proxmox`. If wireless debugging port changes after reboot, reconnect with `adb connect <ip>:<port> && adb tcpip 5555 && adb connect 100.69.75.43:5555`.
2. **Fast Box64 builds**: Never use `-DCMAKE_BUILD_TYPE=RelWithDebInfo` in inner loops (`gtkclass.c` DWARF-5 stalls 1 core for >7 min). Use `proxmox:/root/pons-bench/build_box64_delta.sh` (`Release` + `rsync -rlpc` checksum-only mtime updates). Avoid editing shared headers (`arm64_mapping.h`, `dynarec_arm64_helper.h`) during inner-loop exploration so Ninja recompiles only ~18 `.o` files (~8–55 s).
3. **Tar extraction on Android**: Android `toybox tar` has **no `xz`**. Always decompress locally (`xz -dc`) before `adb push`. Always extract into **`-C $ROOTFS`** (never `-C $ROOTFS/opt/pons`, because `pons-tools`, `box64`, `mesa`, and `proton` tarballs already contain `opt/` or `usr/` prefixes).
4. **`pp-run.sh` vs `pp-prof.sh` arguments**: `pp-run.sh 'multi-line script'` takes **one** quoted script argument (`$1`, base64-encoded). `pp-prof.sh <label> <cmd> [args...]` takes an executable and its arguments (`pp-prof.sh lbl env VAR=1 /path/bin ...`).
5. **`pons-fastpath` `x5` register invariant**: Every syscall carrying `PROOT_FASTPATH_MAGIC` in `x5` **must** go through `pons_marked_syscall()` (`svc #0; mov x5, xzr` in `tools/compat/pons-syscall.h`), never glibc `syscall()`. Leaving `x5` dirty breaks subsequent `<6`-arg syscalls like `rename()`/`unlinkat()`.
6. **Box64 `2efc5e2+` test baselines**: The `pons-box64test` image still carries `30d5c771` `ref12.txt` (`fpu`) and `ref22.txt` (`x87`); upstream `2efc5e2` fixed both, so `passed 34, failed 2` with identical `fpu`/`x87` diff vs unpatched `2efc5e2` equals **36/36 match**. Always confirm `feround`, `fpu_rounding`, and `mxcsr_rounding_interpreter` are `ok`.
7. **Wine/Proton on Android 16**: Needs Box64 patch `0015` (SELinux W^X `EACCES` retry without `PROT_EXEC` in `my_mmap64`/`my_mprotect`), `WINEFSYNC=1` (works natively on kernel 6.6+), `BOX64_MMAP32=0`, and headless `DISPLAY="" WINEDLLOVERRIDES="mshtml=d;winemenubuilder.exe=d"` during `wineboot --init` so Wine never pops up a Gecko/Mono dialog over Steam.
8. **Gradle on `proxmox`**: Always run `/opt/gradle-8.11.1/bin/gradle --no-daemon` with `ANDROID_HOME=/opt/android-sdk` (NOT `/opt/gradle` 8.4 which is too old, and NOT `gradle-9.7.1` which breaks AGP 8.7 `testDebugUnitTest`).
9. **Open-source forks & releases**: Push Box64 optimizations to `tedin7/box64` (`pons-perf-*`), not AI-written PRs to `ptitSeb/box64`. Upload verified `.tar.xz` components to `tedin7/pons` release `components` so any installed APK downloads them cleanly with SHA-256 checks.

## References

- [references/wave1-baseline-and-roadmap.md](./references/wave1-baseline-and-roadmap.md) — Exact Wave 1 measured baselines (`pp13` vs `pp14`, `tools 40` vs `46`, Wine proot profiles, SHA-256 pins) and concrete Wave 2+ optimization backlog for Bannerlord FPS, Box64, Wine fastpath, and Turnip.
