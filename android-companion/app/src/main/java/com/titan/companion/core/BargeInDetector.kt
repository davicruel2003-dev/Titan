package com.titan.companion.core

import kotlin.math.sqrt

/**
 * PROPOSTA (não compilada) — GB-157. Item G (barge-in).
 *
 * Pure Kotlin energy detector used while the TTS is speaking.
 * The microphone hears the phone speaker (echo of Jarvis' own voice), so the
 * detector first learns the echo level during a calibration window and only
 * fires when the input stays clearly above that echo for several consecutive
 * frames. This keeps Jarvis from interrupting himself.
 *
 * Input: 16-bit little-endian mono PCM frames (same layout as
 * OrbAudioLevel.pcmRmsLevel, but without its silence floor so calibration can
 * measure quiet echo).
 */
class BargeInDetector(
    private val calibrationFrames: Int = 12,
    private val requiredLoudFrames: Int = 5,
    private val echoMultiplier: Double = 2.8,
    private val absoluteFloor: Double = 0.035
) {
    private var framesSeen = 0
    private var echoSum = 0.0
    private var echoLevel = 0.0
    private var loudFrames = 0
    var triggered: Boolean = false
        private set

    fun reset() {
        framesSeen = 0
        echoSum = 0.0
        echoLevel = 0.0
        loudFrames = 0
        triggered = false
    }

    /** Current threshold (RMS 0..1) above which a frame counts as user speech. */
    fun threshold(): Double = maxOf(absoluteFloor, echoLevel * echoMultiplier)

    /** Returns true once, on the frame where sustained user speech is confirmed. */
    fun onFrame(pcm: ByteArray, length: Int = pcm.size): Boolean {
        if (triggered) return false
        val rms = rms(pcm, length)
        framesSeen++
        if (framesSeen <= calibrationFrames) {
            echoSum += rms
            echoLevel = echoSum / framesSeen
            return false
        }
        if (rms > threshold()) {
            loudFrames++
        } else {
            loudFrames = 0
            // Slowly follow the echo downwards/upwards while nobody talks.
            echoLevel = echoLevel * 0.95 + rms * 0.05
        }
        if (loudFrames >= requiredLoudFrames) {
            triggered = true
            return true
        }
        return false
    }

    companion object {
        fun rms(pcm: ByteArray, length: Int = pcm.size): Double {
            val limit = minOf(length, pcm.size)
            if (limit < 2) return 0.0
            var sum = 0.0
            var count = 0
            var i = 0
            while (i + 1 < limit) {
                val sample = (pcm[i].toInt() and 0xFF) or (pcm[i + 1].toInt() shl 8)
                val signed = sample.toShort().toInt()
                sum += signed.toDouble() * signed.toDouble()
                count++
                i += 2
            }
            if (count == 0) return 0.0
            return sqrt(sum / count) / 32768.0
        }
    }
}
