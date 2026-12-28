package com.titan.companion

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView
import com.titan.companion.core.OrbState
import kotlin.math.abs

/**
 * Draggable floating ULTRON orb hosted by the accessibility service.
 * Uses TYPE_ACCESSIBILITY_OVERLAY so no extra "draw over other apps" permission is required.
 */
class FloatingOrbController(private val service: AccessibilityService) {

    private val windowManager = service.getSystemService(WindowManager::class.java)
    private val handler = Handler(Looper.getMainLooper())
    private var root: LinearLayout? = null
    private var orbView: UltronOrbView? = null
    private var pill: TextView? = null
    private var params: WindowManager.LayoutParams? = null
    private var attached = false

    private val stateListener: () -> Unit = {
        handler.post { syncFromState() }
    }

    fun attach() {
        CompanionStateHolder.addListener(stateListener)
        syncFromState()
    }

    fun detach() {
        CompanionStateHolder.removeListener(stateListener)
        removeOverlay()
    }

    private fun syncFromState() {
        if (CompanionStateHolder.floatingOrbEnabled && CompanionStateHolder.accessibilityConnected) {
            showOverlay()
            applyState()
        } else {
            removeOverlay()
        }
    }

    private fun showOverlay() {
        if (attached || windowManager == null) return
        val density = service.resources.displayMetrics.density
        val orbSize = (92 * density).toInt()

        val container = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(0, 0, 0, 0)
        }
        val orb = UltronOrbView(service).apply {
            layoutParams = LinearLayout.LayoutParams(orbSize, orbSize)
        }
        val status = TextView(service).apply {
            textSize = 10f
            setTextColor(Color.parseColor("#E6FFFF"))
            gravity = Gravity.CENTER
            setPadding((8 * density).toInt(), (2 * density).toInt(), (8 * density).toInt(), (3 * density).toInt())
            background = GradientDrawable().apply {
                cornerRadius = 20 * density
                setColor(Color.parseColor("#CC0B1220"))
                setStroke((1 * density).toInt().coerceAtLeast(1), Color.parseColor("#6600FFFF"))
            }
        }
        container.addView(orb)
        container.addView(status)

        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS or
                WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (16 * density).toInt()
            y = (180 * density).toInt()
        }

        installGestures(container, lp)
        try {
            windowManager.addView(container, lp)
            root = container
            orbView = orb
            pill = status
            params = lp
            attached = true
        } catch (_: Throwable) {
            attached = false
        }
    }

    private fun removeOverlay() {
        val view = root ?: return
        try {
            windowManager?.removeView(view)
        } catch (_: Throwable) {
        }
        root = null
        orbView = null
        pill = null
        params = null
        attached = false
    }

    private fun applyState() {
        CompanionStateHolder.refreshOrbState()
        val state = CompanionStateHolder.orbState
        orbView?.setOrbState(state)
        pill?.text = state.label
        val color = if (state == OrbState.STOPPED) "#FDBA74" else "#E6FFFF"
        pill?.setTextColor(Color.parseColor(color))
    }

    private fun installGestures(view: View, lp: WindowManager.LayoutParams) {
        val slop = ViewConfiguration.get(service).scaledTouchSlop
        val longPressMs = ViewConfiguration.getLongPressTimeout().toLong()
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var dragging = false
        var longFired = false
        val longPress = Runnable {
            if (!dragging) {
                longFired = true
                CompanionStateHolder.triggerKillSwitch("Toque longo no orbe flutuante")
                CompanionWebSocketClient.sendKillSwitch("floating_orb_long_press")
            }
        }

        view.setOnTouchListener { _, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.rawX
                    downY = event.rawY
                    startX = lp.x
                    startY = lp.y
                    dragging = false
                    longFired = false
                    handler.postDelayed(longPress, longPressMs)
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = event.rawX - downX
                    val dy = event.rawY - downY
                    if (!dragging && (abs(dx) > slop || abs(dy) > slop)) {
                        dragging = true
                        handler.removeCallbacks(longPress)
                    }
                    if (dragging) {
                        lp.x = startX + dx.toInt()
                        lp.y = startY + dy.toInt()
                        try {
                            windowManager?.updateViewLayout(view, lp)
                        } catch (_: Throwable) {
                        }
                    }
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    handler.removeCallbacks(longPress)
                    if (event.actionMasked == MotionEvent.ACTION_UP && !dragging && !longFired) {
                        onShortTap()
                    }
                    true
                }
                else -> false
            }
        }
    }

    private fun onShortTap() {
        if (CompanionStateHolder.killSwitch) {
            CompanionStateHolder.lastStatusMessage = "PARADO (KILL-SWITCH). Toque longo mantém a parada; rearme pelo app."
            CompanionStateHolder.notifyChanged()
            return
        }
        if (CompanionStateHolder.orbMonitoringPaused) {
            CompanionStateHolder.orbMonitoringPaused = false
            CompanionStateHolder.lastStatusMessage = "Monitoramento ativo (toque no orbe)"
        } else {
            CompanionStateHolder.orbMonitoringPaused = true
            CompanionStateHolder.lastStatusMessage = "Monitoramento em espera (toque no orbe)"
        }
        startVoiceListen()
        CompanionStateHolder.notifyChanged()
    }

    private fun startVoiceListen() {
        if (CompanionStateHolder.voiceServiceRunning) return
        try {
            val intent = Intent(service, UltronVoiceService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                service.startForegroundService(intent)
            } else {
                service.startService(intent)
            }
        } catch (_: Throwable) {
            CompanionStateHolder.lastStatusMessage = "Não foi possível iniciar a escuta de voz"
        }
    }
}
