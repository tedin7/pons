package io.github.pons.session

import android.system.Os
import android.system.OsConstants
import java.io.File

/**
 * Stops every Linux process the app started. proot ignores SIGTERM, and killing it
 * alone would leave its traced programs running, so we kill the whole tree below
 * the app process, deepest processes first.
 */
object ProcessTree {

    fun killDescendants(root: Int = Os.getpid()) {
        val parents = readParents()
        val depth = HashMap<Int, Int>()
        fun depthOf(pid: Int): Int {
            depth[pid]?.let { return it }
            var d = 0
            var at = pid
            while (true) {
                val parent = parents[at] ?: return -1
                d++
                if (parent == root) break
                at = parent
                if (d > MAX_DEPTH) return -1
            }
            depth[pid] = d
            return d
        }
        parents.keys
            .filter { it != root && (depthOf(it) > 0 || isOrphanedSessionProcess(it, parents[it])) }
            .sortedByDescending { depthOf(it).coerceAtLeast(0) }
            .forEach { pid -> runCatching { Os.kill(pid, OsConstants.SIGKILL) } }
    }

    /**
     * Wine daemonises wineserver and child .exe processes (reparented to PPID 1),
     * so walking only direct descendants of our PID leaves them alive and blocks
     * the next launch on `wineserver -w`. Match only Pons/Wine/Steam Linux daemons
     * owned by our UID so an interactive `run-as` shell is never touched.
     */
    private fun isOrphanedSessionProcess(pid: Int, ppid: Int?): Boolean {
        if (ppid != 1) return false
        val cmdline = runCatching { File("/proc/$pid/cmdline").readText() }.getOrNull() ?: return false
        val lower = cmdline.lowercase()
        return ORPHAN_MARKERS.any { lower.contains(it) }
    }

    /** pid -> parent pid for every process we may see (our own uid). */
    private fun readParents(): Map<Int, Int> {
        val result = HashMap<Int, Int>()
        File("/proc").listFiles()?.forEach { dir ->
            val pid = dir.name.toIntOrNull() ?: return@forEach
            val stat = runCatching { File(dir, "stat").readText() }.getOrNull() ?: return@forEach
            // Fields after the parenthesised command name: state, ppid, ...
            val rest = stat.substringAfterLast(") ").split(' ')
            rest.getOrNull(1)?.toIntOrNull()?.let { result[pid] = it }
        }
        return result
    }

    private const val MAX_DEPTH = 64
    private val ORPHAN_MARKERS = listOf(
        "wineserver",
        ".exe",
        "/opt/pons/",
        "box64",
        "libproot.so",
        "steamwebhelper",
        "/.local/share/steam/",
        "pulseaudio",
        "dbus-daemon",
        "xvfb",
    )
}
