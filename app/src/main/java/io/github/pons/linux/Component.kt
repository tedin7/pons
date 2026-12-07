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
        // Mesa main (27.0-devel): Adreno 830 entries, UBWC 5, Pons direct present
        // (triple-buffered full-screen frames handed to the app without the X server), softpipe so
        // Xvfb can offer GLX while games render through Zink on the GPU, and async software
        // present (the GPU wait moved off the game's thread).
        version = "main-f01e9b0-pp10",
        sizeBytes = 7_205_888,
        sha256 = "abc4782241d750e72ae1d15b9be2e156ac724b5fce05ec59a7298035fed93259",
        url = "${BASE}mesa-main-f01e9b0-pp10-pons.tar.xz",
        replaces = listOf("opt/pons/mesa"),
    )

    val BOX64 = Component(
        id = "box64",
        // Box64 main after v0.4.4 (LRCPC/LRCPC2 on Arm64) plus Pons's patch that
        // skips FPCR rounding switches on exact int32 -> double conversions (and, since
        // pp12, whenever the rounding mode does not change), and one that saves the
        // translation cache while the game runs (games here are killed, not exited).
        // pp13: jump tables share their untouched pages (copy-on-write), ~0.6 GB less.
        version = "main-30d5c771-pp13",
        sizeBytes = 8_553_300,
        sha256 = "7329f1bedea9d0d1bc535ac43c6e8f8abc03d013914850f5b3cf50368817e54d",
        url = "${BASE}box64-main-30d5c771-pp13-pons.tar.xz",
    )

    val PROTON = Component(
        id = "proton",
        // Wine Proton 11.0-3 (WoW64: 32-bit and 64-bit Windows games without 32-bit Unix
        // libraries) + DXVK 3.2 (D3D8-11 over Vulkan) + Wine-Mono 11.3.0 (.NET) + Steam
        // compatibility tool templates (/opt/pons/share/PonsProton). Built by tools/wine/build.sh.
        version = "11.0-3-dxvk-3.2",
        sizeBytes = 150_000_000L, // PENDING_SIZE: replace with exact byte count from tools/wine/build.sh
        sha256 = "PENDING_SHA256",
        url = "${BASE}pons-proton-11.0-3-dxvk-3.2.tar.xz",
        replaces = listOf("opt/pons/wine", "opt/pons/dxvk", "opt/pons/share/PonsProton"),
    )

    val TOOLS = Component(
        id = "tools",
        // 41: adds pons-proton, auto-registers PonsProton in Steam, tracks Wine game processes.
        version = "41",
        sizeBytes = 265_000L, // PENDING_SIZE: replace with exact byte count from tools/input/build.sh 41
        sha256 = "PENDING_SHA256",
        url = "${BASE}pons-tools-41.tar.xz",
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
