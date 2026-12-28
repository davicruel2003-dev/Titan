package com.titan.companion

import com.titan.companion.core.AccountMode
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
    @Volatile var speaking: Boolean = false
    @Volatile var orbMonitoringPaused: Boolean = false
    @Volatile var orbHiddenForSession: Boolean = false
    @Volatile var orbState: OrbState = OrbState.IDLE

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

    fun refreshOrbState() {
        orbState = OrbState.resolve(
            killSwitch = killSwitch,
            speaking = speaking,
            monitoring = accessibilityConnected && !orbMonitoringPaused && !killSwitch
        )
    }

    fun updateSpeaking(value: Boolean) {
        speaking = value
        notifyChanged()
    }

    fun triggerKillSwitch(reason: String = "Kill-Switch acionado") {
        killSwitch = true
        armed = false
        speaking = false
        lastStatusMessage = "PARADO (KILL-SWITCH): $reason"
        notifyChanged()
    }
}
