package com.titan.companion

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.graphics.Rect
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import com.titan.companion.core.AccountMode
import com.titan.companion.core.ButtonBox
import com.titan.companion.core.CompanionSafetyEngine
import com.titan.companion.core.ParsedScreenSnapshot
import com.titan.companion.core.ScreenTreeParser
import com.titan.companion.core.UiTextNode
import org.json.JSONObject

class TitanAccessibilityService : AccessibilityService() {

    @Volatile private var lastSnapshotSentMs: Long = 0L
    private var orbController: FloatingOrbController? = null

    override fun onServiceConnected() {
        super.onServiceConnected()
        CompanionWebSocketClient.onServerCommand = { cmd -> handleServerCommand(cmd) }
        CompanionStateHolder.accessibilityConnected = true
        CompanionStateHolder.orbMonitoringPaused = false
        val prefs = getSharedPreferences("titan_companion_prefs", MODE_PRIVATE)
        CompanionStateHolder.floatingOrbEnabled = prefs.getBoolean("floating_orb_enabled", true)
        CompanionStateHolder.lastStatusMessage = "Acessibilidade ativa (Modo ${CompanionStateHolder.selectedMode.name})"
        CompanionStateHolder.notifyChanged()
        orbController = FloatingOrbController(this).also { it.attach() }
        UltronVoiceService.startIfAllowed(this)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        val now = System.currentTimeMillis()
        if (now - lastSnapshotSentMs < 150L) return
        val root = rootInActiveWindow ?: return
        val pkgName = root.packageName?.toString().orEmpty()
        if (pkgName == packageName) return

        val nodes = ArrayList<UiTextNode>(64)
        collectNodes(root, nodes, 0)
        val parsed = ScreenTreeParser.parseNodes(nodes)
        CompanionStateHolder.markMonitoring()
        CompanionStateHolder.lastSnapshot = parsed
        CompanionStateHolder.notifyChanged()

        if (CompanionStateHolder.wsConnected) {
            lastSnapshotSentMs = now
            CompanionWebSocketClient.sendSnapshot(parsed, pkgName)
        }
    }

    override fun onInterrupt() {
        CompanionStateHolder.triggerKillSwitch("Serviço de acessibilidade interrompido")
    }

    override fun onDestroy() {
        orbController?.detach()
        orbController = null
        CompanionStateHolder.accessibilityConnected = false
        CompanionStateHolder.notifyChanged()
        CompanionWebSocketClient.onServerCommand = null
        super.onDestroy()
    }

    private fun collectNodes(node: AccessibilityNodeInfo?, out: MutableList<UiTextNode>, depth: Int) {
        if (node == null || depth > 14 || out.size >= 120) return
        val txt = node.text?.toString()?.trim().orEmpty()
        val desc = node.contentDescription?.toString()?.trim().orEmpty()
        val label = if (txt.isNotEmpty()) txt else desc
        if (label.isNotEmpty()) {
            val rect = Rect()
            node.getBoundsInScreen(rect)
            val box = if (rect.width() > 0 && rect.height() > 0 && rect.left >= 0 && rect.top >= 0) {
                ButtonBox(
                    x = rect.left.toDouble(),
                    y = rect.top.toDouble(),
                    w = rect.width().toDouble(),
                    h = rect.height().toDouble()
                )
            } else {
                null
            }
            out.add(UiTextNode(label, box))
        }
        for (i in 0 until node.childCount) {
            collectNodes(node.getChild(i), out, depth + 1)
        }
    }

    private fun handleServerCommand(cmd: JSONObject) {
        val commandId = cmd.optString("command_id", "")
        val action = cmd.optString("action", "NOOP")
        if (action == "NOOP" || commandId.isBlank()) return

        val startMs = System.currentTimeMillis()
        val snap = readFreshSnapshot()
        val detectedMode = snap?.accountMode ?: AccountMode.UNKNOWN
        val marketClosed = snap?.marketClosed ?: false

        // Local independent safety guard: verify selectedMode == detectedMode && !killSwitch && armed && !marketClosed
        val guard = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = CompanionStateHolder.selectedMode,
            detectedScreenMode = detectedMode,
            armed = CompanionStateHolder.armed,
            killSwitch = CompanionStateHolder.killSwitch,
            marketClosed = marketClosed,
            visibleErrors = snap?.visibleErrors ?: emptyList()
        )

        if (!guard.allowed) {
            val latency = (System.currentTimeMillis() - startMs).toDouble()
            CompanionWebSocketClient.sendAck(
                commandId = commandId,
                executed = false,
                status = guard.reason,
                latencyMs = latency,
                accountMode = detectedMode,
                postBalanceText = snap?.balanceText,
                detail = "Bloqueado localmente pelo APK: ${guard.reason}"
            )
            return
        }

        val tapObj = cmd.optJSONObject("tap") ?: return
        val tapX = tapObj.optDouble("x", -1.0).toFloat()
        val tapY = tapObj.optDouble("y", -1.0).toFloat()
        if (tapX < 0f || tapY < 0f) return

        val path = Path().apply { moveTo(tapX, tapY) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 45L)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()

        dispatchGesture(gesture, object : GestureResultCallback() {
            override fun onCompleted(gestureDescription: GestureDescription?) {
                val postSnap = readFreshSnapshot()
                val latency = (System.currentTimeMillis() - startMs).toDouble()
                CompanionWebSocketClient.sendAck(
                    commandId = commandId,
                    executed = true,
                    status = "EXECUTED",
                    latencyMs = latency,
                    accountMode = postSnap?.accountMode ?: detectedMode,
                    postBalanceText = postSnap?.balanceText,
                    detail = "Toque executado em ($tapX, $tapY)"
                )
            }

            override fun onCancelled(gestureDescription: GestureDescription?) {
                val latency = (System.currentTimeMillis() - startMs).toDouble()
                CompanionWebSocketClient.sendAck(
                    commandId = commandId,
                    executed = false,
                    status = "GESTURE_CANCELLED",
                    latencyMs = latency,
                    accountMode = detectedMode,
                    postBalanceText = snap?.balanceText,
                    detail = "Gesto cancelado pelo Android"
                )
            }
        }, null)
    }

    private fun readFreshSnapshot(): ParsedScreenSnapshot? {
        val root = rootInActiveWindow ?: return CompanionStateHolder.lastSnapshot
        val nodes = ArrayList<UiTextNode>(64)
        collectNodes(root, nodes, 0)
        return ScreenTreeParser.parseNodes(nodes)
    }
}
