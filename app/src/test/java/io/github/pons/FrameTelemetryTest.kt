package io.github.pons

import io.github.pons.display.FrameTelemetry
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class FrameTelemetryTest {
    @Test fun computesFpsPercentilesAndStutters() {
        val out = File.createTempFile("pons-telemetry-", ".jsonl")
        try {
            var underruns = 2
            val t = FrameTelemetry(out) { underruns }
            var now = 1_000_000_000L
            t.onFrame("ahb", 1920, 1200, now)
            // 59 smooth 16.6ms frames + 1 slow 60ms stutter frame (~1.04s total)
            for (i in 0 until 59) {
                now += 16_666_667L
                t.onFrame("ahb", 1920, 1200, now)
            }
            now += 60_000_000L
            t.onFrame("ahb", 1920, 1200, now)

            val lines = out.readLines().filter { it.isNotBlank() }
            assertTrue("expected 1 flushed summary line, got ${lines.size}", lines.size == 1)
            val line = lines.first()
            assertTrue(line.contains("\"mode\":\"ahb\""))
            assertTrue(line.contains("\"w\":1920,\"h\":1200"))
            assertTrue(line.contains("\"stutter_50ms\":1"))
            assertTrue(line.contains("\"audio_underruns\":2"))
            assertTrue(line.contains("\"fps_1pct_low\":16.67"))
        } finally {
            out.delete()
        }
    }
}
