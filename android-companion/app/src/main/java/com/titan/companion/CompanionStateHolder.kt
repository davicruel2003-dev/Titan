package com.titan.companion

import com.titan.companion.core.AccountMode
import com.titan.companion.core.OrbAudioLevel
import com.titan.companion.core.OrbHysteresis
import com.titan.companion.core.OrbState
import com.titan.companion.core.ParsedScreenSnapshot
import java.util.concurrent.CopyOnWriteArrayList

object CompanionStateHolder {
    @Volatile var selectedMode: AccountMode = AccountMode.DEMO
    @Volatile var armed: Boolean = false
    @Volatile var killSwitch: Boolean = false
    @Volatile var wsConnected: Boolean = false
    @Volatile var lastLatencyMs: Long? = null
    @Volatile var lastSnapshot: ParsedScreenSnapshot? = null
    @Volatile var lastStatusMessage: String = "Pronto em modo DEMO (desarmado)"
    @Volatile var voiceServiceRunning: Boolean = false
    @Volatile var accessibilityConnected: Boolean = false
    @Volatile var floatingOrbEnabled: Boolean = true
    @Volatile var voiceListenEnabled: Boolean = true
    @Volatile var speaking: Boolean = false
    @Volatile var listening: Boolean = false
    @Volatile var awaitingFollowUp: Boolean = false
    @Volatile var orbMonitoringPaused: Boolean = false
    @Volatile var orbHiddenForSession: Boolean = false
    @Volatile var lastMonitoringAtMs: Long = 0L
    @Volatile var orbState: OrbState = OrbState.IDLE
    @Volatile var lastHeardText: String = ""
    @Volatile var lastUltronReply: String = ""
    @Volatile var voiceDiagnostic: String = ""
    @Volatile var audioLevel: Float = 0f
    @Volatile var audioLevelUpdatedAtMs: Long = 0L
    @Volatile var maleVoiceInstalled: Boolean = false
    @Volatile var selectedVoiceName: String = ""

    private val listeners = CopyOnWriteArrayList<() -> Unit>()

    fun addListener(listener: () -> Unit) {
        listeners.add(listener)
    }

    fun removeListener(listener: () -> Unit) {
        listeners.remove(listener)
    }

    fun notifyChanged() {
        refreshOrbState()
        for (l in listeners) {
            try {
                l()
            } catch (_: Throwable) {
            }
        }
    }

    fun markMonitoring(nowMs: Long = System.currentTimeMillis()) {
        lastMonitoringAtMs = nowMs
    }

    fun refreshOrbState(nowMs: Long = System.currentTimeMillis()) {
        if (accessibilityConnected && !orbMonitoringPaused) {
            lastMonitoringAtMs = nowMs
        }
        val monitoring = OrbHysteresis.monitoringActive(
            accessibilityConnected = accessibilityConnected,
            paused = orbMonitoringPaused,
            lastMonitoringAtMs = lastMonitoringAtMs,
            nowMs = nowMs
        )
        orbState = OrbState.resolve(
            killSwitch = killSwitch,
            speaking = speaking,
            monitoring = monitoring && !killSwitch,
            listening = listening && !speaking && !killSwitch
        )
    }

    fun updateSpeaking(value: Boolean) {
        speaking = value
        if (value) listening = false
        notifyChanged()
    }

    fun updateListening(value: Boolean) {
        listening = value
        notifyChanged()
    }

    fun updateAudioLevel(level: Float, nowMs: Long = System.currentTimeMillis()) {
        audioLevel = OrbAudioLevel.clamp01(level)
        audioLevelUpdatedAtMs = nowMs
    }

    fun currentAudioLevel(nowMs: Long = System.currentTimeMillis()): Float {
        return OrbAudioLevel.effectiveLevel(audioLevel, audioLevelUpdatedAtMs, nowMs)
    }

    fun triggerKillSwitch(reason: String = "Kill-Switch acionado") {
        killSwitch = true
        armed = false
        BeepSuppressor.restoreIfCreated()
        speaking = false
        listening = false
        awaitingFollowUp = false
        audioLevel = 0f
        audioLevelUpdatedAtMs = 0L
        lastStatusMessage = "PARADO (KILL-SWITCH): $reason"
        notifyChanged()
    }
}
