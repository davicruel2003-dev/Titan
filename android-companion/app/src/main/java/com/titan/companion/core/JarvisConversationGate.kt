package com.titan.companion.core

/**
 * Passive standby accepts only the wake word.
 * Follow-up speech is accepted only after Jarvis was explicitly activated.
 */
object JarvisConversationGate {
    // PROPOSTA GB-157: 15 s (antes 9 s) para dar tempo de formular a próxima pergunta.
    const val FOLLOW_UP_WINDOW_MS: Long = 15_000L

    fun acceptsUtterance(text: String?, activeConversationMode: Boolean): Boolean {
        if (text.isNullOrBlank()) return false
        if (activeConversationMode) return true
        return UltronWakeWord.containsWakeWord(text)
    }

    fun drivesMicLevel(activeConversationMode: Boolean, ttsSpeaking: Boolean): Boolean {
        return activeConversationMode || ttsSpeaking
    }
}
