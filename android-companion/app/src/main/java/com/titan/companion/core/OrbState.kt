package com.titan.companion.core

/**
 * Visual states of the floating ULTRON holographic orb.
 * Pure Kotlin (no Android framework types) so the parameters are unit-testable on the JVM.
 */
enum class OrbState(val label: String) {
    IDLE("EM ESPERA"),
    MONITORING("MONITORANDO"),
    SPEAKING("FALANDO"),
    LISTENING("OUVINDO"),
    STOPPED("PARADO");

    fun visual(): OrbVisualParams = when (this) {
        IDLE -> OrbVisualParams(
            scale = 0.78f,
            rotationSpeed = 0.35f,
            waveSpeed = 0.55f,
            waveAmplitude = 0.045f,
            glow = 0.55f,
            coreVisible = false,
            animated = true,
            muted = false
        )
        MONITORING -> OrbVisualParams(
            scale = 0.92f,
            rotationSpeed = 0.75f,
            waveSpeed = 1.05f,
            waveAmplitude = 0.085f,
            glow = 0.85f,
            coreVisible = true,
            animated = true,
            muted = false
        )
        SPEAKING -> OrbVisualParams(
            scale = 1.05f,
            rotationSpeed = 1.25f,
            waveSpeed = 1.85f,
            waveAmplitude = 0.16f,
            glow = 1.0f,
            coreVisible = true,
            animated = true,
            muted = false
        )
        LISTENING -> OrbVisualParams(
            scale = 1.00f,
            rotationSpeed = 1.05f,
            waveSpeed = 1.45f,
            waveAmplitude = 0.12f,
            glow = 1.0f,
            coreVisible = true,
            animated = true,
            muted = false
        )
        STOPPED -> OrbVisualParams(
            scale = 0.72f,
            rotationSpeed = 0f,
            waveSpeed = 0f,
            waveAmplitude = 0f,
            glow = 0.35f,
            coreVisible = false,
            animated = false,
            muted = true
        )
    }

    companion object {
        /**
         * Kill-switch wins over everything. Speaking wins over monitoring.
         * Once accessibility is enabled the screen is being monitored, so that maps to MONITORING.
         */
        fun resolve(
            killSwitch: Boolean,
            speaking: Boolean,
            monitoring: Boolean,
            listening: Boolean = false
        ): OrbState = when {
            killSwitch -> STOPPED
            speaking -> SPEAKING
            listening -> LISTENING
            monitoring -> MONITORING
            else -> IDLE
        }
    }
}

data class OrbVisualParams(
    val scale: Float,
    val rotationSpeed: Float,
    val waveSpeed: Float,
    val waveAmplitude: Float,
    val glow: Float,
    val coreVisible: Boolean,
    val animated: Boolean,
    val muted: Boolean
) {
    fun lerp(target: OrbVisualParams, t: Float): OrbVisualParams {
        val k = t.coerceIn(0f, 1f)
        fun mix(a: Float, b: Float) = a + (b - a) * k
        return OrbVisualParams(
            scale = mix(scale, target.scale),
            rotationSpeed = mix(rotationSpeed, target.rotationSpeed),
            waveSpeed = mix(waveSpeed, target.waveSpeed),
            waveAmplitude = mix(waveAmplitude, target.waveAmplitude),
            glow = mix(glow, target.glow),
            coreVisible = if (k < 0.5f) coreVisible else target.coreVisible,
            animated = if (k < 0.5f) animated else target.animated,
            muted = if (k < 0.5f) muted else target.muted
        )
    }
}

/** Calm, lower-pitched pt-BR voice profile for JARVIS (system TTS, not a cloned voice). */
object UltronVoiceProfile {
    const val PITCH: Float = 0.90f
    const val SPEECH_RATE: Float = 0.96f
    const val LANGUAGE: String = "pt-BR"
}
