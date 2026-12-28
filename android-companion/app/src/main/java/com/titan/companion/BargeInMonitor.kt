package com.titan.companion

import android.annotation.SuppressLint
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Handler
import android.os.Looper
import com.titan.companion.core.BargeInDetector

/**
 * PROPOSTA (não compilada) — GB-157. Item G (barge-in).
 *
 * Captures microphone PCM with AudioRecord ONLY while the TTS is speaking and
 * calls [onUserSpeech] on the main thread when BargeInDetector confirms that
 * the user started talking. The SpeechRecognizer is intentionally NOT used
 * here: UltronVoiceService stops it in onStart() of each utterance, and running
 * both at once would make them compete for the microphone.
 *
 * Limitations (must be validated on the Galaxy S24 FE):
 * - Without a working echo canceller the speaker output can leak into the mic.
 *   The detector calibrates against that echo, but loud TTS + loud speaker
 *   volume can still reduce sensitivity.
 * - AudioRecord and SpeechRecognizer cannot reliably share the mic; stop() is
 *   always called (and joined) before the recognizer is restarted.
 */
class BargeInMonitor(private val onUserSpeech: () -> Unit) {

    private val mainHandler = Handler(Looper.getMainLooper())
    @Volatile private var running = false
    private var worker: Thread? = null
    private var record: AudioRecord? = null
    private var aec: AcousticEchoCanceler? = null
    private var ns: NoiseSuppressor? = null

    val isRunning: Boolean get() = running

    @SuppressLint("MissingPermission") // Caller checks RECORD_AUDIO before starting the service.
    @Synchronized
    fun start() {
        if (running) return
        val sampleRate = SAMPLE_RATE
        val minBuffer = AudioRecord.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuffer <= 0) return
        val frameBytes = FRAME_SAMPLES * 2
        val bufferSize = maxOf(minBuffer, frameBytes * 4)
        val recorder = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_COMMUNICATION,
                sampleRate,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                bufferSize
            )
        } catch (_: Throwable) {
            return
        }
        if (recorder.state != AudioRecord.STATE_INITIALIZED) {
            recorder.release()
            return
        }
        record = recorder
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                aec = AcousticEchoCanceler.create(recorder.audioSessionId)?.also { it.enabled = true }
            }
            if (NoiseSuppressor.isAvailable()) {
                ns = NoiseSuppressor.create(recorder.audioSessionId)?.also { it.enabled = true }
            }
        } catch (_: Throwable) {
        }
        try {
            recorder.startRecording()
        } catch (_: Throwable) {
            releaseEffects()
            recorder.release()
            record = null
            return
        }
        running = true
        val detector = BargeInDetector()
        worker = Thread({
            val buffer = ByteArray(frameBytes)
            while (running) {
                val read = try {
                    recorder.read(buffer, 0, buffer.size)
                } catch (_: Throwable) {
                    -1
                }
                if (read <= 0) {
                    if (read < 0) break
                    continue
                }
                if (detector.onFrame(buffer, read)) {
                    running = false
                    mainHandler.post { onUserSpeech() }
                    break
                }
            }
        }, "jarvis-barge-in").also { it.start() }
    }

    @Synchronized
    fun stop() {
        running = false
        val recorder = record
        try {
            recorder?.stop()
        } catch (_: Throwable) {
        }
        val thread = worker
        if (thread != null && thread !== Thread.currentThread()) {
            try {
                thread.join(300L)
            } catch (_: InterruptedException) {
            }
        }
        worker = null
        releaseEffects()
        try {
            recorder?.release()
        } catch (_: Throwable) {
        }
        record = null
    }

    private fun releaseEffects() {
        try {
            aec?.release()
        } catch (_: Throwable) {
        }
        try {
            ns?.release()
        } catch (_: Throwable) {
        }
        aec = null
        ns = null
    }

    companion object {
        const val SAMPLE_RATE = 16_000
        /** 20 ms at 16 kHz. */
        const val FRAME_SAMPLES = 320
    }
}
