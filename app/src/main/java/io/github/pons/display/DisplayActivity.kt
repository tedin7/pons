package io.github.pons.display

import android.app.Activity
import android.opengl.GLSurfaceView
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.view.Choreographer
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowInsets
import android.view.WindowInsetsController
import io.github.pons.BuildConfig
import io.github.pons.linux.GameLibrary
import io.github.pons.linux.LinuxPaths
import io.github.pons.session.DisplaySettings
import io.github.pons.session.LinuxSession
import io.github.pons.ui.LoadingView
import java.io.File

/** Full-screen view of the Linux desktop, with touch acting as a mouse. */
class DisplayActivity : Activity() {

    private lateinit var surface: GLSurfaceView
    private lateinit var renderer: FramebufferRenderer
    private lateinit var loading: LoadingView

    private lateinit var thermal: ThermalGovernor
    private var dismissed = false
    private var autoDismiss = false
    private var seenRunning = false
    private var vsyncCount = 0L

    /**
     * Each vsync: redraw when the game published a new frame; when no game presents,
     * refresh the desktop every other vsync (it has no frame counter to watch).
     */
    private val vsyncDriver = object : Choreographer.FrameCallback {
        override fun doFrame(frameTimeNanos: Long) {
            vsyncCount++
            val desktopTick = !renderer.gameIsPresenting() && vsyncCount % DESKTOP_VSYNC_DIVIDER == 0L
            if (renderer.hasNewGameFrame() || desktopTick) surface.requestRender()
            Choreographer.getInstance().postFrameCallback(this)
        }
    }

    /**
     * While Linux installs or a program is still starting (its window can take a
     * while to appear), show the loading screen instead of a silent black screen.
     * Once the Linux screen has something on it, a tap dismisses it.
     */
    private val statusUpdater = object : Runnable {
        override fun run() {
            val stage = LinuxSession.stage
            if (LinuxSession.running) seenRunning = true
            // If the program exited cleanly after starting, return to the launcher
            // instead of leaving a black GLSurfaceView behind.
            if (seenRunning && !LinuxSession.running && !stage.failed) {
                finish()
                return
            }
            val started = LinuxSession.programStartedAt
            val starting = started != 0L && SystemClock.uptimeMillis() - started < STARTING_MS
            val ready = renderer.shown != null && LinuxSession.running
            if (autoDismiss && ready && !stage.failed) dismissed = true
            val waiting = !dismissed && (!ready || starting || stage.failed)
            loading.visibility = if (waiting) View.VISIBLE else View.GONE
            if (waiting) {
                val name = intent.getStringExtra(EXTRA_TITLE) ?: "the program"
                loading.show(stage.title.ifEmpty { "Starting $name" }, stage.detail, stage.fraction, ready, stage.failed)
            }
            loading.postDelayed(this, STATUS_REFRESH_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AhbFrames.startServer()
        val paths = LinuxPaths(this)
        autoDismiss = BuildConfig.DEBUG && intent.getBooleanExtra(EXTRA_AUTO_DISMISS, false)
        val benchLogName = if (BuildConfig.DEBUG) intent.getStringExtra(EXTRA_BENCH_LOG) else null
        val telemetry = benchLogName?.takeIf { it.isNotBlank() && '/' !in it }?.let { name ->
            FrameTelemetry(File(paths.tmp, name), LinuxSession::audioUnderruns)
        }
        renderer = FramebufferRenderer(paths.framebuffer, paths.present, DisplaySettings(this).sharpness, telemetry)
        thermal = ThermalGovernor(
            this, renderer::gameIsPresenting, renderer::setFpsCap,
            enabled = { DisplaySettings(this).thermalGovernor })
        surface = GLSurfaceView(this).apply {
            setEGLContextClientVersion(2)
            setRenderer(renderer)
            // Draw only when there is something new (see vsyncDriver): redrawing the
            // upscaled screen at the panel's 144 Hz for a 30 fps game only made heat.
            renderMode = GLSurfaceView.RENDERMODE_WHEN_DIRTY
        }
        val mouse = TouchMouse({ LinuxSession.input }, ::toScreen)
        val desktop = DesktopInput({ LinuxSession.input }, ::toScreen).also { desktopInput = it }
        // A real mouse or touchpad: pointer, buttons and wheel as on a PC; fingers: TouchMouse.
        surface.setOnTouchListener { _, event -> desktop.onMotion(event) || mouse.onTouch(event) }
        surface.setOnGenericMotionListener { _, event -> desktop.onMotion(event) }
        val keyboard = SoftKeyboard(this) { LinuxSession.input }
        val keyboardButton = Button(this).apply {
            text = "⌨"
            textSize = 20f
            alpha = 0.6f
            setOnClickListener { keyboard.toggle() }
        }
        loading = LoadingView(this).apply {
            setBackdrop(null)
            setOnClickListener {
                when {
                    LinuxSession.stage.failed -> finish()
                    renderer.shown != null && LinuxSession.running -> { dismissed = true; visibility = View.GONE }
                }
            }
        }
        intent.getStringExtra(EXTRA_APP_ID)?.let { appId ->
            Thread({
                val library = GameLibrary(paths)
                val art = library.games().firstOrNull { it.appId == appId }
                    ?.let { library.art(it, resources.displayMetrics.widthPixels) }
                runOnUiThread { loading.setBackdrop(art) }
            }, "pons-backdrop").start()
        }
        setContentView(FrameLayout(this).apply {
            addView(keyboard.view, FrameLayout.LayoutParams(1, 1))
            addView(surface)
            addView(keyboardButton, FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP or Gravity.END))
        })
        addContentView(loading, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        hideSystemBars()
        // 120 Hz paces 30 fps (4x), 40 fps (3x), and 60 fps (2x) evenly with no
        // 3:2 judder while halving vsync snap quantization vs 60 Hz (8.33 ms vs 16.67 ms).
        window.attributes = window.attributes.apply { preferredRefreshRate = PREFERRED_REFRESH_HZ }
    }

    override fun onResume() {
        super.onResume()
        // The screen can come back from the menu or another app with the bars
        // (and the tablet taskbar) showing over the game: hide them every time.
        hideSystemBars()
        surface.onResume()
        loading.post(statusUpdater)
        Choreographer.getInstance().postFrameCallback(vsyncDriver)
        thermal.start()
    }

    override fun onPause() {
        thermal.stop()
        loading.removeCallbacks(statusUpdater)
        Choreographer.getInstance().removeFrameCallback(vsyncDriver)
        surface.onPause()
        super.onPause()
    }

    /** Maps a touch point on the view to X screen pixels, or null outside the image. */
    private fun toScreen(x: Float, y: Float): Pair<Int, Int>? {
        val area = renderer.shown ?: return null
        val (vx, vyFromBottom, vw, vh) = renderer.viewport.toList()
        if (vw == 0 || vh == 0) return null
        val vyTop = surface.height - vyFromBottom - vh
        val sx = ((x - vx) / vw * area.width).toInt()
        val sy = ((y - vyTop) / vh * area.height).toInt()
        if (sx !in 0 until area.width || sy !in 0 until area.height) return null
        return (area.x + sx) to (area.y + sy)
    }

    private var desktopInput: DesktopInput? = null

    /** Hardware keyboard keys go to the game as key presses and releases. */
    override fun dispatchKeyEvent(event: KeyEvent): Boolean =
        desktopInput?.onKey(event) == true || super.dispatchKeyEvent(event)

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) hideSystemBars()
    }

    private fun hideSystemBars() {
        window.insetsController?.let {
            it.hide(WindowInsets.Type.systemBars())
            it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        }
    }

    companion object {
        /** Name shown while the program starts ("Starting Steam"). */
        const val EXTRA_TITLE = "title"
        /** Steam app id: its artwork becomes the loading screen's background. */
        const val EXTRA_APP_ID = "app_id"
        /** Debug-only: write 1 Hz JSONL frame-time & audio telemetry to cache/proot-tmp/<name>. */
        const val EXTRA_BENCH_LOG = "bench_log"
        /** Debug-only: hide loading overlay as soon as the first frame appears (autonomous bench). */
        const val EXTRA_AUTO_DISMISS = "auto_dismiss"
        private const val STATUS_REFRESH_MS = 250L
        private const val STARTING_MS = 45_000L
        private const val DESKTOP_VSYNC_DIVIDER = 4L
        private const val PREFERRED_REFRESH_HZ = 120f
    }
}
