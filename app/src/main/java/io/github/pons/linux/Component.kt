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
        // rounding, exact arg/ret MOVs, skip PUSH1/POP1 & dead XMM0 spill), x87_setround
        // guard, COW jump-table leaves (~0.6 GB less RAM), and Android SELinux W^X
        // fallback for Wine PE loading.
        version = "main-2efc5e2-pp14",
        sizeBytes = 8_731_528,
        sha256 = "b90a744e0421017dfb7d655e504774eecdf6a3a89b2df97360fdd0a0d6c60852",
        url = "${BASE}box64-main-2efc5e2-pp14-pons.tar.xz",
    )

    val PROTON = Component(
        id = "proton",
        // Wine Proton 11.0-3 (WoW64: 32-bit and 64-bit Windows games without 32-bit Unix
        // libraries) + DXVK 3.2 (D3D8-11 over Vulkan) + Wine-Mono 11.3.0 (.NET) + Steam
        // compatibility tool templates (/opt/pons/share/PonsProton). Built by tools/wine/build.sh.
        version = "11.0-3-dxvk-3.2",
        sizeBytes = 141_915_232L,
        sha256 = "a74ded4f6b5a8fba143b994d4482d45e794e017a64d27fd1b9f7da857c3a07cf",
        url = "${BASE}pons-proton-11.0-3-dxvk-3.2.tar.xz",
        replaces = listOf("opt/pons/wine", "opt/pons/dxvk", "opt/pons/share/PonsProton"),
    )

    val TOOLS = Component(
        id = "tools",
        // 45: PonsProton + Bannerlord profile, auto-registers PonsProton in Steam,
        // Wine/file fastpath fp-01..fp-06 (x5-cleared inline svc, fast close/fstat/getxattr/
        // /proc/self/fd readlink/getcwd, 12x faster open/close, -44% Wine proot stops).
        version = "45",
        sizeBytes = 268_852L,
        sha256 = "2f3002f60907c61c9fd0ab99d6fde8a54ec8b38bec7cc1b15e63c86a79c59969",
        url = "${BASE}pons-tools-45.tar.xz",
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
