package io.github.pons.session

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Process
import android.util.Log
import java.io.File
import java.io.FileInputStream

/**
 * Plays Linux sound on Android. PulseAudio inside Linux writes everything it plays
 * into a FIFO (module-pipe-sink, 48 kHz stereo s16le); we read it and feed an
 * AudioTrack. There is no Android audio backend for Debian's PulseAudio, so this
 * pipe is the bridge.
 */
class AudioBridge(private val fifo: File) {

    @Volatile private var running = true
    @Volatile var underruns: Int = 0
        private set
    private val thread = Thread(::pump, "pons-audio")

    fun start() = thread.start()

    fun stop() {
        running = false
        thread.interrupt()
    }

    private fun pump() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
        val deadline = System.currentTimeMillis() + FIFO_WAIT_MS
        while (running && !fifo.exists()) {
            if (System.currentTimeMillis() > deadline) return
            // stop() interrupts this wait; an uncaught InterruptedException here
            // used to crash the whole app and orphan the Linux processes.
            try {
                Thread.sleep(100)
            } catch (e: InterruptedException) {
                return
            }
        }
        val minBuffer = AudioTrack.getMinBufferSize(RATE, CHANNELS, ENCODING)
        // Larger 240 ms buffer absorbs proot / Wine / Steam scheduling jitter without underruns.
        val bufferBytes = maxOf(minBuffer * 2, CHUNK_BYTES * BUFFER_CHUNKS)
        val track = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_GAME)
                .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                .build())
            .setAudioFormat(AudioFormat.Builder()
                .setSampleRate(RATE)
                .setChannelMask(CHANNELS)
                .setEncoding(ENCODING)
                .build())
            .setBufferSizeInBytes(bufferBytes)
            .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_NONE)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
        try {
            FileInputStream(fifo).use { input ->
                val buffer = ByteArray(CHUNK_BYTES)
                var prebuffered = 0
                var started = false
                while (running) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    if (read > 0) {
                        track.write(buffer, 0, read, AudioTrack.WRITE_BLOCKING)
                        if (!started) {
                            prebuffered += read
                            if (prebuffered >= PREBUFFER_BYTES) {
                                track.play()
                                started = true
                            }
                        } else {
                            underruns = track.underrunCount
                        }
                    }
                }
            }
        } catch (e: Exception) {
            if (running) Log.w(TAG, "Audio bridge stopped", e)
        } finally {
            track.release()
        }
    }

    companion object {
        private const val TAG = "Pons"
        const val RATE = 48_000
        private const val CHANNELS = AudioFormat.CHANNEL_OUT_STEREO
        private const val ENCODING = AudioFormat.ENCODING_PCM_16BIT
        /** 10 ms of 48 kHz stereo 16-bit audio (matches PulseAudio 10 ms fragment size). */
        private const val CHUNK_BYTES = RATE / 100 * 4
        /** 240 ms AudioTrack ring buffer to eliminate proot/CPU jitter underruns. */
        private const val BUFFER_CHUNKS = 24
        /** Pre-fill 60 ms before track.play() so playback never starts in underrun. */
        private const val PREBUFFER_BYTES = CHUNK_BYTES * 6
        private const val FIFO_WAIT_MS = 15_000L
    }
}
