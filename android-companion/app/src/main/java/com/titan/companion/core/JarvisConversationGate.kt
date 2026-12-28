package com.titan.companion.core

/**
 * Passive standby accepts only the wake word.
 * Follow-up speech is accepted only after Jarvis was explicitly activated.
 */
object JarvisConversationGate {
    const val FOLLOW_UP_WINDOW_MS: Long = 9_000L

    fun acceptsUtterance(text: String?, activeConversationMode: Boolean): Boolean {
        if (text.isNullOrBlank()) return false
        if (activeConversationMode) return true
        return UltronWakeWord.containsWakeWord(text)
    }

    fun drivesMicLevel(activeConversationMode: Boolean, ttsSpeaking: Boolean): Boolean {
        return activeConversationMode || ttsSpeaking
    }
}
