package com.titan.companion

import com.titan.companion.core.AccountMode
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

    private val listeners = CopyOnWriteArrayList<() -> Unit>()

    fun addListener(listener: () -> Unit) {
        listeners.add(listener)
    }

    fun removeListener(listener: () -> Unit) {
        listeners.remove(listener)
    }

    fun notifyChanged() {
        for (l in listeners) {
            try {
                l()
            } catch (_: Throwable) {
            }
        }
    }

    fun triggerKillSwitch(reason: String = "Kill-Switch acionado") {
        killSwitch = true
        armed = false
        lastStatusMessage = "PARADO (KILL-SWITCH): $reason"
        notifyChanged()
    }
}
