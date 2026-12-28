package com.titan.companion.core

enum class WakeRoute {
    IGNORE,
    WAKE_ONLY,
    CONTROL_COMMAND,
    CHAT
}

data class WakeDecision(
    val route: WakeRoute,
    val heardWakeWord: Boolean,
    val payload: String,
    val reason: String
)

/**
 * Detects only the exact hands-free wake word "Jarvis" and routes the utterance.
 * Pure Kotlin so JVM unit tests can cover it.
 */
object UltronWakeWord {
    // Standby is intentionally strict: only the spoken word "Jarvis" wakes the assistant.
    // No phonetic aliases ("javis", "ultron", etc.) are accepted, reducing false activations.
    private val wakeToken = Regex("\\bjarvis\\b", RegexOption.IGNORE_CASE)
    private val wakeOnly = Regex("^\\s*jarvis\\s*[.!?,;:]*\\s*$", RegexOption.IGNORE_CASE)

    fun normalize(text: String): String {
        return text.trim()
            .lowercase()
            .replace('á', 'a')
            .replace('à', 'a')
            .replace('â', 'a')
            .replace('ã', 'a')
            .replace('é', 'e')
            .replace('ê', 'e')
            .replace('í', 'i')
            .replace('ó', 'o')
            .replace('ô', 'o')
            .replace('õ', 'o')
            .replace('ú', 'u')
    }

    fun containsWakeWord(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        return wakeToken.containsMatchIn(normalize(text))
    }

    fun isWakeOnly(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        return wakeOnly.matches(normalize(text))
    }

    fun stripWakeWord(text: String): String {
        return normalize(text)
            .replace(wakeToken, " ")
            .replace(Regex("\\s+"), " ")
            .trim(' ', ',', ';', ':', '.', '!', '?')
    }

    fun route(text: String?, awaitingFollowUp: Boolean): WakeDecision {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) {
            return WakeDecision(WakeRoute.IGNORE, false, "", "EMPTY")
        }
        val woke = containsWakeWord(raw)
        if (!woke && !awaitingFollowUp) {
            return WakeDecision(WakeRoute.IGNORE, false, raw, "NO_WAKE_WORD")
        }
        if (woke && isWakeOnly(raw)) {
            return WakeDecision(WakeRoute.WAKE_ONLY, true, "", "WAKE_ONLY")
        }
        val payload = if (woke) stripWakeWord(raw) else raw
        if (payload.isBlank()) {
            return WakeDecision(WakeRoute.WAKE_ONLY, woke, "", "WAKE_ONLY")
        }
        val parsed = VoiceCommandParser.parse(payload)
        val modeCommand = Regex("(?i)\\bmodo\\s+(demo|real)\\b").containsMatchIn(payload)
        if (parsed.intent == VoiceIntent.STOP || parsed.intent == VoiceIntent.OPERATE || modeCommand) {
            return WakeDecision(WakeRoute.CONTROL_COMMAND, woke, payload, "CONTROL_COMMAND")
        }
        return WakeDecision(WakeRoute.CHAT, woke, payload, "GENERAL_CHAT")
    }
}

object OrbHysteresis {
    const val HOLD_MS: Long = 15_000L

    fun monitoringActive(
        accessibilityConnected: Boolean,
        paused: Boolean,
        lastMonitoringAtMs: Long,
        nowMs: Long,
        holdMs: Long = HOLD_MS
    ): Boolean {
        if (paused) return false
        if (accessibilityConnected) return true
        if (lastMonitoringAtMs <= 0L) return false
        return nowMs - lastMonitoringAtMs in 0 until holdMs
    }
}
