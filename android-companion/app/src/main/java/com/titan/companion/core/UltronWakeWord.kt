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
 * Detects the hands-free wake word "Jarvis" (Ultron remains a secondary alias) and routes the utterance.
 * Pure Kotlin so JVM unit tests can cover it.
 */
object UltronWakeWord {
    private val wakeToken = Regex(
        "\\b(?:ei|ola|olá|oi|o|fala|hey|ok)?\\s*(?:jarvis|javis|javes|jarves|jarvis|javis|javes|jarves|ultron|ultro|autron|ultronn|otron)\\b",
        RegexOption.IGNORE_CASE
    )

    private val wakeOnly = Regex(
        "^\\s*(?:(?:ei|ola|olá|oi|o|fala|hey|ok)\\s+)?(?:jarvis|javis|javes|jarves|ultron|ultro|autron|ultronn|otron)\\s*[.!?]*\\s*$",
        RegexOption.IGNORE_CASE
    )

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
        val n = normalize(text)
        return Regex("\\b(?:jarvis|javis|javes|jarves|ultron|ultro|autron|ultronn|otron)\\b").containsMatchIn(n)
    }

    fun isWakeOnly(text: String?): Boolean {
        if (text.isNullOrBlank()) return false
        val n = normalize(text)
        return Regex("^\\s*(?:(?:ei|ola|oi|o|fala|hey|ok)\\s+)?(?:jarvis|javis|javes|jarves|ultron|ultro|autron|ultronn|otron)\\s*[.!?]*\\s*$").matches(n)
    }

    fun stripWakeWord(text: String): String {
        val n = text.trim()
        return n.replace(
            Regex("(?i)\\b(?:ei|ola|olá|oi|o|fala|hey|ok)?\\s*(?:jarvis|javis|javes|jarves|ultron|ultro|autron|ultronn|otron)\\b[,:;.!?]*"),
            " "
        ).replace(Regex("\\s+"), " ").trim()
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
