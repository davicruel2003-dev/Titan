package com.titan.companion

import android.content.Context
import android.media.AudioManager

/**
 * Temporarily mutes the streams used by SpeechRecognizer start/stop beeps.
 * Only streams that were audible before we muted them are restored, and the
 * fact that we muted them is persisted so a killed process can restore volume
 * on the next launch.
 */
class BeepSuppressor(context: Context) {
    private val app = context.applicationContext
    private val audio = app.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val mutedByUs = BooleanArray(STREAMS.size)

    init {
        restorePersisted()
    }

    @Synchronized
    fun muteForBeep() {
        for (i in STREAMS.indices) {
            if (mutedByUs[i]) continue
            val stream = STREAMS[i]
            try {
                if (audio.isStreamMute(stream)) continue
                audio.adjustStreamVolume(stream, AudioManager.ADJUST_MUTE, 0)
                mutedByUs[i] = true
            } catch (_: Throwable) {
            }
        }
        persist()
    }

    @Synchronized
    fun unmuteMusic() {
        unmuteIndex(0)
        persist()
    }

    @Synchronized
    fun restoreAll() {
        for (i in STREAMS.indices) unmuteIndex(i)
        persist()
    }

    private fun unmuteIndex(i: Int) {
        if (!mutedByUs[i]) return
        try {
            audio.adjustStreamVolume(STREAMS[i], AudioManager.ADJUST_UNMUTE, 0)
        } catch (_: Throwable) {
        }
        mutedByUs[i] = false
    }

    private fun persist() {
        val editor = prefs.edit()
        for (i in STREAMS.indices) editor.putBoolean(KEYS[i], mutedByUs[i])
        editor.apply()
    }

    private fun restorePersisted() {
        for (i in STREAMS.indices) {
            if (!prefs.getBoolean(KEYS[i], false)) continue
            try {
                audio.adjustStreamVolume(STREAMS[i], AudioManager.ADJUST_UNMUTE, 0)
            } catch (_: Throwable) {
            }
            prefs.edit().putBoolean(KEYS[i], false).apply()
        }
    }

    companion object {
        private const val PREFS = "titan_beep_suppressor"
        private val STREAMS = intArrayOf(
            AudioManager.STREAM_MUSIC,
            AudioManager.STREAM_NOTIFICATION,
            AudioManager.STREAM_SYSTEM
        )
        private val KEYS = arrayOf("muted_music", "muted_notification", "muted_system")

        @Volatile private var instance: BeepSuppressor? = null

        fun get(context: Context): BeepSuppressor {
            val existing = instance
            if (existing != null) return existing
            return synchronized(this) {
                instance ?: BeepSuppressor(context).also { instance = it }
            }
        }

        fun restoreIfCreated() {
            instance?.restoreAll()
        }
    }
}
