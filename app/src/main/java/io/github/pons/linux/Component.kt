package io.github.pons.linux

/**
 * A piece of the Linux environment shipped as a .tar.xz.
 * [assetName] is used when bundled in the APK, otherwise [url] is downloaded and
 * checked against [sha256]. [intoRootfs] unpacks over the Debian tree instead of
 * creating it. [replaces] lists rootfs paths wiped before an upgrade, so files
 * dropped by a new version do not linger.
 */
data class Component(
    val id: String,
    val version: String,
    val sizeBytes: Long,
    val sha256: String,
    val url: String? = null,
    val assetName: String? = null,
    val intoRootfs: Boolean = true,
    val replaces: List<String> = emptyList(),
)

object Components {
    private val BASE = io.github.pons.BuildConfig.COMPONENTS_BASE_URL

    val ROOTFS = Component(
        id = "rootfs",
        version = "trixie-20261027",
        sizeBytes = 41_653_836,
        sha256 = "879affce4b258622af8eb4b09f1475408e21a251abed9bf3a29653bf3c656e4c",
        url = "${BASE}debian-slim.tar.xz",
        intoRootfs = false,
    )

    val MESA = Component(
        id = "mesa",
        // Mesa main (27.0-devel, 0f46dfc): Adreno 830 entries, UBWC 5, VK 1.4.370,
        // VK_EXT_graphics_pipeline_library & VK_EXT_pipeline_robustness (for DXVK 3.2),
        // Pons direct present, softpipe GLX, and async software present.
        version = "main-0f46dfc-pp11",
        sizeBytes = 7_219_332,
        sha256 = "ca930c2fc610e1930f3f27b84867e0b2fba1da24d23d9e3cfce65f2abc3910e0",
        url = "${BASE}mesa-main-0f46dfc-pp11-pons.tar.xz",
        replaces = listOf("opt/pons/mesa"),
    )

    val BOX64 = Component(
        id = "box64",
        // Box64 main (2efc5e2, v0.4.5+) from tedin7/box64 pons-perf: LRCPC/LRCPC2,
        // super-optimized call_n (prolog xEmu slot, xR9-11 save, single-check zero-MRS
        // rounding, exact arg/ret MOVs, skip PUSH1/POP1 & dead XMM0 spill, live xEmu
        // RSP/RBP/eflags sync for synchronous native->x86 callbacks like libpulse),
        // x87_setround guard, COW jump-table leaves (~0.6 GB less RAM), Android SELinux
        // W^X fallback for Wine PE loading, and 1-op ARM64 NEON fast paths for
        // PSHUFD/VPSHUFD/SHUFPS.
        version = "main-2efc5e2-pp16",
        sizeBytes = 8_723_280,
        sha256 = "734f69b62eb34099dd12982a0190c5d10fd59f764747d66d90d7a00c406ba594",
        url = "${BASE}box64-main-2efc5e2-pp16-pons.tar.xz",
    )

    val PROTON = Component(
        id = "proton",
        // Wine Proton 11.0-3 (WoW64: 32-bit and 64-bit Windows games without 32-bit Unix
        // libraries) + DXVK 3.2 (D3D8-11 over Vulkan) + Wine-Mono 11.3.0 (.NET) + Proton
        // lsteamclient/steam.exe Steamworks IPC bridge + /opt/pons/share/PonsProton.
        version = "11.0-3-dxvk-3.2-b2",
        sizeBytes = 143_607_064L,
        sha256 = "43b8294250b1ab42a9bee54fd73f223d80570a5f51f5151da1114cdaf60daa30",
        url = "${BASE}pons-proton-11.0-3-dxvk-3.2-b2.tar.xz",
        replaces = listOf("opt/pons/wine", "opt/pons/dxvk", "opt/pons/share/PonsProton"),
    )

    val TOOLS = Component(
        id = "tools",
        // 49: Android seccomp SYS_faccessat + SELinux X_OK fastpath (fp-08), scoped Steam
        // download fastpath (fp-07), multi-process Box64 libpons-robust.so, Proton
        // lsteamclient/steam.exe bridge + dxgi.syncInterval=0, CompatToolMapping seeding,
        // 3D pons-input, pons-gpuperf, Bannerlord profile (MMAP32=0).
        version = "49",
        sizeBytes = 272_480L,
        sha256 = "ec777accba5ba4d9799f2307f93a14b257c968dd18a69cd8bd084567479be2e4",
        url = "${BASE}pons-tools-49.tar.xz",
    )

    /** Core components every Linux program needs, in install order. */
    val CORE = listOf(ROOTFS, MESA, BOX64, TOOLS)

    /** Order matters: the rootfs must exist before anything unpacks into it. */
    val ALL = listOf(ROOTFS, MESA, BOX64, TOOLS, PROTON)

    /** Components [program] needs: Proton is downloaded only when Steam or a game runs. */
    fun forProgram(program: String): List<Component> =
        if (needsProton(program)) ALL else CORE

    private fun needsProton(program: String): Boolean =
        "pons-steam" in program || "pons-game" in program || "pons-ck3" in program || "pons-proton" in program
}
