package io.github.pons.session

import android.content.Context
import android.util.Log
import io.github.pons.display.InputBridge
import io.github.pons.linux.ComponentInstaller
import io.github.pons.linux.Components
import io.github.pons.linux.LinuxPaths
import io.github.pons.linux.NetworkConfig
import io.github.pons.linux.PackageSetup
import io.github.pons.linux.ProotCommand
import java.io.File
import java.util.concurrent.CopyOnWriteArrayList

/**
 * The running Linux desktop: Xvfb (the screen), the input helper, and one program.
 * Lives as long as [LinuxSessionService] keeps the app in the foreground.
 */
object LinuxSession {

    private const val TAG = "Pons"
    private const val MAX_LOG_LINES = 400
    private const val MB = 1_048_576L
    private const val DETAIL_CHARS = 90
    private val APT_PROGRESS = Regex("^(Get:|Unpacking |Setting up )")
    private val STEAM_DOWNLOAD = Regex("Downloading update \\(([0-9,]+) of ([0-9,]+) KB\\)")
    private val STEAM_PERCENT = Regex("Set (percent complete|status message):")
    private val COMPONENT_NAMES = mapOf(
        "rootfs" to "Linux system",
        "mesa" to "graphics driver",
        "box64" to "x86 translator",
        "proton" to "Windows layer (Proton)",
        "tools" to "Pons helpers",
    )

    private val processes = CopyOnWriteArrayList<Process>()
    private val logLines = ArrayDeque<String>()
    private val listeners = CopyOnWriteArrayList<(String) -> Unit>()

    /** Box64 checks the flush file every 2 s; then writing the cache takes a moment. */
    private const val FLUSH_WAIT_MS = 4_000L

    @Volatile var input: InputBridge? = null
        private set

    @Volatile private var audio: AudioBridge? = null

    @Volatile var running = false
        private set

    /** The program the current session runs, null when idle. */
    @Volatile var program: String? = null
        private set

    /** When the current program was launched (uptime ms), 0 while installing or idle. */
    @Volatile var programStartedAt = 0L
        private set

    /** What the session is doing, for the loading screen. [fraction] null = no measure. */
    data class Stage(val title: String, val detail: String = "", val fraction: Float? = null, val failed: Boolean = false)

    /** Empty title while the program itself is starting (the screen names it). */
    @Volatile var stage = Stage("Starting Linux")

    /** Set by [stop]: errors after it are just the program being torn down. */
    @Volatile private var stopped = false
    @Volatile private var flushFile: File? = null
    @Volatile private var memory: MemoryGuard? = null
    @Volatile private var stopDnsFollow: (() -> Unit)? = null

    fun audioUnderruns(): Int = audio?.underruns ?: 0

    fun log(): List<String> = synchronized(logLines) { logLines.toList() }

    fun addListener(listener: (String) -> Unit) = listeners.add(listener)

    fun removeListener(listener: (String) -> Unit) = listeners.remove(listener)

    /**
     * Started by the launcher when Pons opens, so Steam is already signed in when Play
     * is pressed (Steam's own start takes ~20 s). Games then join this session.
     */
    const val STEAM_BACKGROUND = "pons-steam -silent"

    /** False once the background Steam process has exited (it is not restarted). */
    @Volatile private var steamAlive = false

    /** Which output pump may update the loading screen's detail line. */
    @Volatile private var stageSource = "program"

    /**
     * Claims the running background-Steam session for [next], atomically: true only if
     * Steam is alive and idle and [next] needs nothing more installed. A second Play
     * (or a Stop) racing this call sees the claim and gets false.
     */
    @Synchronized
    fun claim(context: Context, next: String): Boolean {
        if (!running || !steamAlive || program != STEAM_BACKGROUND || next == STEAM_BACKGROUND) return false
        val paths = LinuxPaths(context)
        if (ComponentInstaller(context, paths).missing(Components.forProgram(next)).isNotEmpty()) return false
        val packages = PackageSetup(context, paths)
        if (!PackageSetup.groupsFor(next).all(packages::isDone)) return false
        program = next
        programStartedAt = android.os.SystemClock.uptimeMillis()
        stage = Stage("")
        stageSource = "game"
        return true
    }

    /**
     * Runs [next], already [claim]ed, in the running session; blocking until it exits.
     * Steam keeps running afterwards, so the next game starts just as fast; if Steam
     * died meanwhile, the session ends with the game.
     */
    fun join(context: Context, next: String) {
        emit("▶ $next")
        try {
            if (running) {
                val code = launch(LinuxPaths(context), next, "game").waitFor()
                emit("■ exited with code $code")
            }
        } catch (e: Exception) {
            Log.e(TAG, "Joined program failed", e)
            if (!stopped) emit("ERROR: ${e.message ?: e.javaClass.simpleName}")
        } finally {
            if (!release(next)) stop()
        }
    }

    /** Back to background Steam after [next]; false if Steam is gone (end the session). */
    @Synchronized
    private fun release(next: String): Boolean {
        if (program != next || !running) return true
        stageSource = "program"
        programStartedAt = 0L
        if (!steamAlive) return false
        program = STEAM_BACKGROUND
        return true
    }

    /** Blocking until the program exits: call from a background thread. */
    fun start(context: Context, program: String) {
        stop()
        stopped = false
        this.program = program
        val paths = LinuxPaths(context)
        flushFile = paths.dynacacheFlush
        val guard = MemoryGuard(context, ::emit).also { memory = it }
        try {
            stage = Stage("Starting Linux")
            installMissing(context, paths, program)
            guard.makeRoom()
            stage = Stage("Starting the Linux screen")
            startScreen(paths, DisplaySettings(context).resolution)
            startInput(paths)
            startAudioAndBus(paths)
            running = true
            programStartedAt = android.os.SystemClock.uptimeMillis()
            stage = Stage("")
            emit("▶ $program")
            stageSource = "program"
            steamAlive = program == STEAM_BACKGROUND
            val payload = launch(paths, program, "program")
            guard.watch { stop() }
            stopDnsFollow = NetworkConfig.follow(context, paths)
            val code = payload.waitFor()
            steamAlive = false
            emit("■ exited with code $code")
        } catch (e: Exception) {
            Log.e(TAG, "Session failed", e)
            if (!stopped) {
                emit("ERROR: ${e.message ?: e.javaClass.simpleName}")
                stage = Stage("Something went wrong", e.message ?: e.javaClass.simpleName, failed = true)
            }
        } finally {
            // A game that joined background Steam owns the session now; it ends with
            // the session's Stop, not when this (Steam) process exits.
            if (this.program == program || this.program == STEAM_BACKGROUND || this.program == null) stop()
        }
    }

    /** Safe from any thread; makes a blocked [start] return. */
    fun stop() {
        stopped = true
        steamAlive = false
        stageSource = "program"
        memory?.stop()
        stopDnsFollow?.invoke()
        stopDnsFollow = null
        memory = null
        input?.close()
        input = null
        audio?.stop()
        audio = null
        saveTranslations()
        processes.forEach { it.destroy() }
        processes.clear()
        ProcessTree.killDescendants()
        running = false
        programStartedAt = 0L
        program = null
    }

    /**
     * Asks Box64 to save its translations before the kill: the next start then
     * loads them instead of translating the whole game again (minutes of every
     * core at full load). Box64 polls the file every 2 s.
     */
    private fun saveTranslations() {
        val file = flushFile ?: return
        if (!running) return
        runCatching {
            file.writeText(System.nanoTime().toString())
            file.setLastModified(System.currentTimeMillis())
            Thread.sleep(FLUSH_WAIT_MS)
        }
    }

    private fun installMissing(context: Context, paths: LinuxPaths, program: String) {
        val installer = ComponentInstaller(context, paths)
        val missing = installer.missing(Components.forProgram(program))
        missing.forEachIndexed { i, component ->
            emit("Installing ${component.id}…")
            val title = "Setting up Linux, step ${i + 1} of ${missing.size}"
            val label = COMPONENT_NAMES[component.id] ?: component.id
            val total = component.sizeBytes.coerceAtLeast(1)
            stage = Stage(title, "Downloading the $label", 0f)
            installer.install(component, { status -> emit("  $status") },
                onBytes = { done ->
                    stage = Stage(title, "Downloading the $label · ${done / MB} of ${total / MB} MB", done.toFloat() / total)
                },
                onFiles = { n -> stage = Stage(title, "Unpacking the $label · $n files") })
        }
        // Before apt and the program: both look up names (see NetworkConfig).
        NetworkConfig.write(context, paths)
        val packages = PackageSetup(context, paths)
        PackageSetup.groupsFor(program).filterNot(packages::isDone).forEach { group ->
            emit("Installing Linux packages: ${group.name.lowercase()} (first time only)…")
            val title = "Installing Linux packages (first time only)"
            stage = Stage(title, group.name.lowercase())
            packages.install(group) { line ->
                emit("  $line")
                // apt's "Get:", "Unpacking", "Setting up" lines say what it is on.
                if (APT_PROGRESS.containsMatchIn(line)) stage = Stage(title, line.trim().take(DETAIL_CHARS))
            }
        }
    }

    private fun startScreen(paths: LinuxPaths, resolution: Resolution) {
        File(paths.tmp, ".X11-unix/X0").delete()
        File(paths.tmp, ".X0-lock").delete()
        paths.framebuffer.delete()
        paths.present.delete()
        launch(paths,
            "Xvfb ${ProotCommand.DISPLAY} -screen 0 ${resolution.width}x${resolution.height}x24 " +
                "-fbdir /tmp -nolisten tcp -ac +extension GLX", "xvfb")
        val deadline = System.currentTimeMillis() + 15_000
        while (!File(paths.tmp, ".X11-unix/X0").exists()) {
            check(System.currentTimeMillis() < deadline) { "The Linux screen did not start" }
            Thread.sleep(100)
        }
    }

    /** PulseAudio piped to Android, plus the D-Bus session bus desktop programs expect. */
    private fun startAudioAndBus(paths: LinuxPaths) {
        File(paths.tmp, "dbus-session").delete()
        File(paths.tmp, "pulse-native").delete()
        paths.audioFifo.delete()
        launch(paths, "exec dbus-daemon --session --nofork --address=unix:path=/tmp/dbus-session", "dbus")
        launch(paths,
            "exec pulseaudio -n --daemonize=no --exit-idle-time=-1 --disallow-exit " +
                "--disable-shm=yes --resample-method=speex-float-1 " +
                "--default-fragments=4 --default-fragment-size-msec=10 --log-target=stderr " +
                "-L 'module-native-protocol-unix auth-anonymous=1 socket=/tmp/pulse-native' " +
                "-L 'module-pipe-sink file=/tmp/pons-audio format=s16le rate=${AudioBridge.RATE} " +
                "channels=2 sink_name=android sink_properties=device.description=Android' " +
                "-L module-always-sink", "audio")
        audio = AudioBridge(paths.audioFifo).also { it.start() }
    }

    private fun startInput(paths: LinuxPaths) {
        val process = ProotCommand.build(paths, "exec pons-input").start()
        processes += process
        pump(process, "input")
        input = InputBridge(process.outputStream)
    }

    private fun launch(paths: LinuxPaths, script: String, name: String): Process {
        val process = ProotCommand.build(paths, script).start()
        processes += process
        pump(process, name)
        return process
    }

    /**
     * Turns a line of the program's output into the loading screen's text. Steam's own
     * updater says "Downloading update (A of B KB)..." and "Set percent complete: N".
     */
    private fun programStage(line: String): Stage {
        STEAM_DOWNLOAD.find(line)?.let { m ->
            val done = m.groupValues[1].replace(",", "").toLong()
            val total = m.groupValues[2].replace(",", "").toLong().coerceAtLeast(1)
            return Stage("", "Updating Steam · ${done / 1024} of ${total / 1024} MB", done.toFloat() / total)
        }
        if (STEAM_PERCENT.containsMatchIn(line)) return stage
        return Stage("", line.trim().take(DETAIL_CHARS))
    }

    private fun pump(process: Process, name: String) {
        Thread({
            runCatching {
                process.inputStream.bufferedReader().useLines { lines ->
                    lines.forEach { line ->
                        emit("[$name] $line")
                        // The program's own messages ("Waiting for your Steam account…") say how far it got.
                        if (name == stageSource && stage.title.isEmpty() && line.isNotBlank()) stage = programStage(line)
                    }
                }
            }
        }, "pons-log-$name").start()
    }

    private fun emit(line: String) {
        Log.i(TAG, line)
        synchronized(logLines) {
            logLines.addLast(line)
            while (logLines.size > MAX_LOG_LINES) logLines.removeFirst()
        }
        listeners.forEach { it(line) }
    }
}
