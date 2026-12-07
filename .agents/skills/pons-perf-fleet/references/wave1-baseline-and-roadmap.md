# Wave 1 Baselines, Current Pins & Wave 2+ Optimization Roadmap

## 1. Wave 1 Verified Baselines vs Wave 1 Final (OnePlus Pad 3, Android 16)

Hardware: Snapdragon 8 Elite (8× Oryon up to 4.32 GHz), Adreno 830, 15 GB RAM.

| Metric | Wave 1 Baseline (`v0.5.2` / `box64 pp13` / `mesa pp10` / `tools 40`) | Wave 1 Final (`v0.5.3` / `box64 pp14` / `mesa pp11` / `tools 46` / `proton 11.0-3 + dxvk 3.2`) | Delta |
|---|---:|---:|---:|
| `syscall open_close-native-fast` | 69,646 ns (MAD 2,638) | **5,713 ns** | **-91.8% (12.2×)** |
| `syscall open_close-box64-fast` | 91,450 ns (MAD 2,288) | **8,865 ns** | **-90.3% (10.3×)** |
| `syscall stat-native-fast` | 2,193 ns | **1,333 ns** | **-39.2% (1.65×)** |
| `syscall stat-box64-fast` | 2,213 ns | **1,707 ns** | **-22.9% (1.30×)** |
| `loadsim-x86_64` wall / sys CPU / proot stops | 3.3 s / 1.22 s / 12,402 (`close`: 11,100) | **1.1 s (0.6 s warm) / 0.07 s / 1,707 (`close`: 417)** | **-86.2% stops, 17× less sys CPU** |
| Wine+DXVK 3.2 `dxdiag` proot stops | 26,012 (`fp-04`) | **14,519 (`fp-06`)** (`readlinkat` 4,799→0, `getxattr` 1,064→0, `fstat` 8,029→2,454) | **-44.2% stops** |
| `bridge exp_direct-box64` | 6.05 ns (MAD 0.341) | **4.54 ns** | **-25.0% (1.33×)** |
| `bridge fabs_direct-box64` | 6.70 ns | **5.71 ns** | **-14.8% (1.17×)** |
| `box64 threads` (% native) | 68% | **80%** | **+12 pp (+17.6%)** |
| `box64 libm` (% native) | 39% | **40%** | Recovered upstream `2efc5e2` regression & beat `pp13` |
| QEMU `libm` exact insns | 987.3M (upstream `2efc5e2`) / 889.5M (`pp13`) | **851.4M (`2.04`)** | **-135.9M (-13.8%) vs upstream** |
| QEMU `economy` exact insns | 884.1M (upstream) / 844.5M (`pp13`) | **847.2M (`0.88`)** | **-36.9M (-4.2%) vs upstream** |
| QEMU `matrix` exact insns | 571.3M (upstream) / 428.1M (`pp13`) | **429.6M (`1.47`)** | **-141.7M (-24.8%) vs upstream** |
| QEMU `pathfinding` exact insns | 879.8M (upstream) / 854.7M (`pp13`) | **859.3M (`1.59`)** | **-20.5M (-2.3%) vs upstream** |

Anti-Goodhart `fidelity_check.py`:
- `box64_bridge_exp_ns`: `STATUS: HEALTHY`, Spearman `rho = 1.0`, Agreement `1.0`, gain `1.51 ns` > `min_detectable_delta = 0.682 ns`.
- `fastpath_open_close_box64_ns`: `STATUS: HEALTHY`, Spearman `rho = 1.0`, Agreement `1.0`, gain `82,580 ns` > `min_detectable_delta = 4,575 ns`.

## 2. Current Pinned Component Versions (`v0.5.5`, `versionCode=10`, GitHub `components` release)

- `box64-main-2efc5e2-pp16-pons.tar.xz` — `8,723,280` B — `734f69b62eb34099dd12982a0190c5d10fd59f764747d66d90d7a00c406ba594` (fork `tedin7/box64` branch `pons-perf-2efc5e2` @ `56883f820`: adds `b64-04` 1-op NEON `PSHUFD`/`VPSHUFD`/`SHUFPS` fast paths + `Pons 0021` `call_n` `xEmu` RSP/RBP/eflags sync for synchronous native→x86 callbacks such as `libpulse`)
- `mesa-main-0f46dfc-pp11-pons.tar.xz` — `7,219,332` B — `ca930c2fc610e1930f3f27b84867e0b2fba1da24d23d9e3cfce65f2abc3910e0` (Vulkan 1.4.370, Mesa 27.0.0-devel)
- `pons-proton-11.0-3-dxvk-3.2-b2.tar.xz` — `143,607,064` B — `43b8294250b1ab42a9bee54fd73f223d80570a5f51f5151da1114cdaf60daa30` (Proton 11.0-3 WoW64 + DXVK 3.2 + Wine-Mono 11.3.0 + GE-Proton11-17 genuine Steamworks `lsteamclient`/`steam.exe` bridge)
- `pons-tools-49.tar.xz` — `272,480` B — `ec777accba5ba4d9799f2307f93a14b257c968dd18a69cd8bd084567479be2e4` (`fp-08` Android seccomp `SYS_faccessat` + SELinux `X_OK` fallback, `fp-07` scoped Steam download fastpath 484–866 Mbps, multi-process `libpons-robust.so`, `pons-proton` `dxgi.syncInterval=0` + `steam.exe` bridge, `CompatToolMapping` seeding, Bannerlord `BOX64_MMAP32=0`)

Git branches:
- `tedin7/pons`: `feat/proton-apk` / `feat/proton-apk-v0.5.3`
- `tedin7/box64`: `pons-perf-2efc5e2` @ `56883f820`

## 2.5 Wave 2 Verified Bannerlord 400-Troop Battle Benchmark (`1280x904`, High/Very High, Identical Settings)

Deterministic in-game `CPUBenchmarkMission` (`benchmark_battle_11`, ~100–110 s) on OnePlus Pad 3 via real Pons Debug APK (`Zero-upload AHB`, Turnip Adreno 830, DXVK 3.2, genuine Valve Steamworks):

| Trial / Build | Audio | Display | Avg FPS | Median FPS | Avg 1% Low | Med P50 Frametime | Stutters >50ms | Audio Underruns | Battery Temp | Decision |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `v0.5.4` (`pp14`, `tools-48`) | Broken (PA CLI bug) | 60 Hz | 36.60 | 36.00 | 25.33 | 33.30 ms | 108 | — | 22.4°C | Baseline |
| `W2T1` (`cachedDynamicBuffers` + `maxFrameLatency=2` + `WEAKBARRIER=2`/`ALIGNED_ATOMICS=1`) | Off | 60 Hz | 34.74 | 31.68 | 23.75 | — | 224 | — | — | **DISCARDED** (Adreno 830 flush stalls + .NET 6 instability) |
| `v0.5.5` (`pp15`, `tools-49`) | Off | 120 Hz | **37.04** | **36.55** | **25.80** | 25.04 ms (-24.8%) | 49 (-54.6%) | — | 22.8°C | Kept |
| **`v0.5.5` Final (`pp16`, `tools-49`, `AudioBridge` + `ProcessTree` fixes)** | **PulseAudio Live (FMOD 48 kHz)** | **120 Hz** | **36.83** | **35.97** | **25.64** | **21.47 ms (-35.5%)** | **27 (-75.0%)** | **0** | **21.4°C** | **KEPT (Final)** |

### Critical Wave 2 Root-Cause Lessons (Never Repeat!)
1. **Box64 `call_n` synchronous native→x86 callbacks (`Pons 0021`)**: `b64-02` kept `xRSP`/`xRBP` in `xR10`/`xR11` without syncing `xEmu->regs[_SP/_BP]` or `xEmu->eflags` before `BLR`. Any `GO(...)` wrapped library that synchronously calls back into x86 via `RunFunctionFmt` (such as `libpulse`'s `pa_stream_connect_playback -> pulse_stream_state`) ran on stale `emu->regs[_SP]`, jumping into `GSBASE+0x3000` (`SIGSEGV` -> `mmdevapi_private.h:120 _wassert` -> deadlocked `pulse_mutex` in `futex_lock_pi`). Fixed with 2 L1D stores in `call_n` (and `-8` RSP adjustment on Site 2 when `0019` skips `PUSH1`), zero FPS regression, 0 audio underruns.
2. **Android 16 `untrusted_app` seccomp trap**: `adb shell run-as` lacks app seccomp; `SYS_faccessat2 (439)` returned `-ENOSYS` inside the real APK (`fp-08` switched to `SYS_faccessat (48)` + SELinux `X_OK` mode-bit fallback). Always validate syscall/fastpath changes inside the real APK.
3. **Wine daemon orphans (`PPID=1`)**: `wineserver` and `.exe` children reparent to PID 1; `ProcessTree.kt` now kills matching Pons/Wine/Steam daemons owned by our UID on `LinuxSession.stop()` so subsequent launches never block on `wineserver -w`.
4. **DXVK `VK_PRESENT_MODE_FIFO_KHR` menu stall**: Bannerlord's "Force VSync in Menus" stalled Mesa `MESA_VK_WSI_DEBUG=sw` + `PONS_AHB=1`. Fixed by defaulting `DXVK_CONFIG="dxgi.syncInterval=0"` in `pons-proton`.
5. **Adreno 830 DXVK anti-pattern**: `d3d11.cachedDynamicBuffers=True` regresses FPS & doubles stutters (`HOST_CACHED` flush overhead). Keep it disabled.

## 3. Wave 2+ Optimization Backlog (Bannerlord FPS & General Pons Speed)

### Wave 2A — Bannerlord In-Game Profiling & Runtime Tuning (Highest Immediate FPS Impact)
1. **Profile live Bannerlord battle & campaign map** using `scripts/game-profile.sh`:
   - Enable `DXVK_HUD=fps,frametimes,gpuload,pipelines,compiler,memory` and `pp-prof.sh` + `pons-gpuperf` (`arvos-next:/root/pons/tools/dev/gpuperf/pons-gpuperf.c`).
   - Identify CPU-bound (Box64 / Wine / DXVK worker threads) vs GPU-bound (Turnip / shader compilation / resolution scaling) vs I/O-bound (proot stops loading `.tpac` assets).
2. **DXVK 3.2 tuning in `$WINEPREFIX/dxvk.conf`** (ship defaults in `bannerlord.conf` / `pons-proton`):
   - Confirm `dxvk.enableGraphicsPipelineLibrary = True` (Turnip `pp11` supports `VK_EXT_graphics_pipeline_library`!) to kill shader stutter.
   - Tune `dxvk.numCompilerThreads` (test 2 vs 4 on 8-core Oryon so shader compilation doesn't starve the render thread), `d3d11.maxFrameLatency = 1` or `2`, `d3d11.relaxedBarriers = True`, `d3d11.cachedDynamicBuffers = True` (measure with `fidelity_check`!).
3. **`.box64rc` Bannerlord tuning**:
   - Sweep `BOX64_DYNAREC_STRONGMEM` (`0` vs `1` — huge FPS gain on .NET/C++ if `0` is stable!), `BOX64_DYNAREC_CALLRET` (`1` vs `2`), `BOX64_DYNAREC_FASTROUND` (`1` vs `2`, skips even our 4-insn rounding check in `call_n`!), `BOX64_DYNAREC_BIGBLOCK` (`2` vs `3`), `BOX64_DYNAREC_FORWARD` (`512` vs `1024`).

### Wave 2B — Box64 ARM64 Dynarec Wave 2 (`tedin7/box64`)
1. **`pathfinding` (`1.59` → `<1.40`) & `matrix` (`1.47` → `<1.25`)**:
   - Dump hot loops of `transbench pathfinding`, `matrix`, and real Bannerlord `.NET`/C++ hot blocks (`BOX64_DYNAREC_DUMP=1` + `pons_callstats`!).
   - Target candidates:
     - `CALLRET` / indirect branch / virtual dispatch in C++/.NET (`JMP Ed`, `CALL Ed`) — inspect jump-table lookup sequence on Oryon.
     - `LOCK` / `CMPXCHG` / `XADD` atomic sequences (critical for `.NET` GC, Wine critical sections, and multi-threaded battle AI — `threads` is 80%, headroom to 95%+!).
     - SSE/AVX scalar/packed math (`ADDSD`/`MULSD`/`VFMADD` redundant register moves and `XMMH_UNNEEDED` tracking).
     - `call_n` when `BOX64_DYNAREC_FASTROUND >= 1` for pure-integer wrappers (`malloc`, `free`, `strlen`, `memcpy`, `pthread_mutex_lock` — zero rounding check needed!).

### Wave 2C — Wine/Proot Fastpath Wave 2 (`tools/compat/`)
Remaining top Wine proot stops in `fp-06`: `4,640 close`, `3,291 openat`, `2,454 fstat`, `921 sendmsg`, `799 fstatat64`, `186 fchdir`, `185 getcwd`.
1. **Cache `dir_path(dirfd)` hits**: In `fp-06`, `SCM_RIGHTS` / `F_DUPFD` dirfds resolve via `/proc/self/fd/<dirfd>` every call; cache `(dev, ino, path)` in `fd_paths[dirfd]` (invalidated on `close`/`dup2`/`dup3`) so repeated `openat(dirfd, ...)` skips `fast_readlink`!
2. **Track `fchdir(fd)` -> `cwd_cache`**: If `dir_path(fd)` succeeds, issue `fast_fchdir(fd)` (1-arg syscall, proot doesn't track shadow cwd) and update `cwd_cache` directly (eliminates `186 fchdir` + `185 getcwd` stops).
3. **Investigate remaining `3,291 openat` & `4,640 close` in Wine**: Check via `PROOT_SYSCALL_STATS` / quick trace which flags/paths still miss `resolve_at_ex` (likely `O_CREAT` non-existent files, `fcntl(F_DUPFD_CLOEXEC)`, or `socketpair` fds closed without fast_close bit — remember `proot` `PR_close` only cares about `auxv_fd`, `AF_NETLINK`, and `S_ISFIFO`!).
4. **`sendmsg`/`recvmsg` fastpath in `pons-sockfast.c`**: Wine `wineserver` IPC uses Unix domain `sendmsg` (`921` stops); non-`SCM_RIGHTS` `sendmsg` on tracked Unix sockets can bypass proot safely.

### Wave 2D — Mesa Turnip & Presentation Pipeline (`tools/mesa/` & `DisplayActivity`)
1. Profile GPU frame times with `pons-gpuperf` on Adreno 830 (Turnip `pp11`).
2. Benchmark `PONS_PRESENT` async present + `ThermalGovernor` + `PREFERRED_REFRESH_HZ` (60 vs 90 vs 120 Hz) for Bannerlord frame pacing and thermal sustainability (< 40°C skin).
3. Check if `DisplayActivity` / `FramebufferRenderer` has any overhead during Vulkan direct present (`AhbFrames`).
