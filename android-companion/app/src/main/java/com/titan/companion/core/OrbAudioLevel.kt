package com.titan.companion.core

import kotlin.math.sqrt

/**
 * Pure audio-level math for the voice-reactive outer orb ribbon.
 * No Android framework types, so JVM unit tests can cover it.
 */
object OrbAudioLevel {
    const val STALE_MS: Long = 180L
    const val SMOOTHING: Float = 0.30f

    fun clamp01(value: Float): Float = value.coerceIn(0f, 1f)

    /**
     * SpeechRecognizer RMS is roughly -2 dB in silence and up to about 10 dB for loud speech.
     * Values at or below the silence floor become exactly 0 so the ribbon stays a calm circle.
     */
    fun normalizeMicRms(rmsdB: Float): Float {
        val floor = 1.5f
        val ceiling = 10f
        if (rmsdB <= floor) return 0f
        return clamp01((rmsdB - floor) / (ceiling - floor))
    }

    /** RMS of 16-bit little-endian PCM, normalized to 0..1. Silence stays 0. */
    fun pcmRmsLevel(audio: ByteArray?): Float {
        if (audio == null || audio.size < 2) return 0f
        var sum = 0.0
        var count = 0
        var i = 0
        while (i + 1 < audio.size) {
            val sample = (audio[i].toInt() and 0xFF) or (audio[i + 1].toInt() shl 8)
            val signed = sample.toShort().toInt()
            sum += signed.toDouble() * signed.toDouble()
            count++
            i += 2
        }
        if (count == 0) return 0f
        val rms = sqrt(sum / count) / 32768.0
        if (rms < 0.012) return 0f
        return clamp01((rms / 0.22).toFloat())
    }

    fun smooth(current: Float, target: Float, factor: Float = SMOOTHING): Float {
        val f = factor.coerceIn(0f, 1f)
        val next = current + (target - current) * f
        return if (target <= 0f && next < 0.012f) 0f else clamp01(next)
    }

    fun effectiveLevel(level: Float, updatedAtMs: Long, nowMs: Long, staleMs: Long = STALE_MS): Float {
        if (updatedAtMs <= 0L) return 0f
        if (nowMs - updatedAtMs > staleMs) return 0f
        return clamp01(level)
    }

    /** Outer ribbon radial distortion. Zero level means a perfect circle. */
    fun ribbonAmplitude(radius: Float, level: Float): Float {
        return radius * 0.085f * clamp01(level)
    }
}
