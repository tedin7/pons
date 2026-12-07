package io.github.pons.display

import java.io.File
import java.io.FileWriter
import java.util.Locale

/**
 * Lightweight per-second frame-time & audio-underrun telemetry for autonomous
 * benchmarking (Debug/Bench Mode). Only allocated when [DisplayActivity.EXTRA_BENCH_LOG]
 * is passed; zero allocations in the normal user hot path.
 */
class FrameTelemetry(
    private val outputFile: File,
    private val audioUnderruns: () -> Int,
) {
    private val deltasNs = LongArray(MAX_WINDOW_FRAMES)
    private var count = 0
    private var lastFrameNs = 0L
    private var windowStartNs = 0L
    private var lastMode = "none"
    private var lastWidth = 0
    private var lastHeight = 0

    init {
        outputFile.parentFile?.mkdirs()
        // Truncate any stale log from a previous run.
        runCatching { outputFile.writeText("") }
    }

    /** Called on the GL thread each time a new frame is presented (Ahb, SHM, or Xvfb). */
    fun onFrame(mode: String, width: Int, height: Int, nowNs: Long = System.nanoTime()) {
        lastMode = mode
        lastWidth = width
        lastHeight = height
        if (lastFrameNs == 0L) {
            lastFrameNs = nowNs
            windowStartNs = nowNs
            return
        }
        val dt = nowNs - lastFrameNs
        lastFrameNs = nowNs
        if (dt > 0L && count < MAX_WINDOW_FRAMES) {
            deltasNs[count++] = dt
        }
        if (nowNs - windowStartNs >= WINDOW_NS && count > 0) {
            flush(nowNs)
        }
    }

    private fun flush(nowNs: Long) {
        val n = count
        val elapsedSec = (nowNs - windowStartNs) / 1e9
        val copy = deltasNs.copyOf(n)
        copy.sort()
        val p50Ms = copy[n / 2] / 1e6
        val p95Ms = copy[((n - 1) * 95) / 100] / 1e6
        val p99Ms = copy[((n - 1) * 99) / 100] / 1e6
        // 1% low FPS = 1000 / mean of slowest 1% frames (at least 1 frame).
        val slowCount = maxOf(1, n / 100)
        var slowSumNs = 0L
        for (i in (n - slowCount) until n) slowSumNs += copy[i]
        val fps1PctLow = if (slowSumNs > 0L) (slowCount * 1e9) / slowSumNs else 0.0
        var stutter33 = 0
        var stutter50 = 0
        for (i in 0 until n) {
            if (copy[i] >= 33_333_333L) stutter33++
            if (copy[i] >= 50_000_000L) stutter50++
        }
        val fps = if (elapsedSec > 0.0) n / elapsedSec else 0.0
        val line = String.format(
            Locale.US,
            "{\"ts_ms\":%d,\"mode\":\"%s\",\"w\":%d,\"h\":%d,\"frames\":%d,\"fps\":%.2f," +
                "\"ft_p50_ms\":%.2f,\"ft_p95_ms\":%.2f,\"ft_p99_ms\":%.2f,\"fps_1pct_low\":%.2f," +
                "\"stutter_33ms\":%d,\"stutter_50ms\":%d,\"audio_underruns\":%d}\n",
            System.currentTimeMillis(), lastMode, lastWidth, lastHeight, n, fps,
            p50Ms, p95Ms, p99Ms, fps1PctLow, stutter33, stutter50, audioUnderruns(),
        )
        runCatching { FileWriter(outputFile, true).use { it.write(line) } }
        count = 0
        windowStartNs = nowNs
    }

    companion object {
        private const val MAX_WINDOW_FRAMES = 512
        private const val WINDOW_NS = 1_000_000_000L
    }
}
