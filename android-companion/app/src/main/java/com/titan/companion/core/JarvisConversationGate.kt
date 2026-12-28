package com.titan.companion.core

/** Passive standby accepts only a clear transcription containing the exact wake word Jarvis.
 * Follow-up speech is accepted only during the short conversation window opened by Jarvis.
 */
object JarvisConversationGate {
    const val FOLLOW_UP_WINDOW_MS: Long = 9_000L

    fun acceptsUtterance(text: String?, activeConversationMode: Boolean): Boolean {
        if (text.isNullOrBlank()) return false
        return if (activeConversationMode) true else UltronWakeWord.containsWakeWord(text)
    }

    fun drivesMicLevel(activeConversationMode: Boolean, ttsSpeaking: Boolean): Boolean {
        return activeConversationMode || ttsSpeaking
    }
}
