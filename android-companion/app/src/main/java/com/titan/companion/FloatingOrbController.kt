package com.titan.companion

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import com.titan.companion.core.OrbOverlayMath
import com.titan.companion.core.OrbSingletonState
import com.titan.companion.core.OrbState
import kotlin.math.abs

/**
 * Single draggable floating ULTRON orb hosted by the accessibility service.
 * Uses TYPE_ACCESSIBILITY_OVERLAY so no extra overlay permission is required.
 */
class FloatingOrbController(private val service: AccessibilityService) {

    private val windowManager = service.getSystemService(WindowManager::class.java)
    private val handler = Handler(Looper.getMainLooper())
    private var root: LinearLayout? = null
    private var orbView: UltronOrbView? = null
    private var pill: TextView? = null
    private var params: WindowManager.LayoutParams? = null
    private var dismissView: FrameLayout? = null
    private var dismissLabel: TextView? = null
    private var dismissParams: WindowManager.LayoutParams? = null

    private val stateListener: () -> Unit = {
        handler.post { syncFromState() }
    }

    fun attach() {
        synchronized(lock) {
            val previous = active
            if (previous != null && previous !== this) {
                previous.detachLocked()
            }
            active = this
            CompanionStateHolder.addListener(stateListener)
            syncFromState()
        }
    }

    fun detach() {
        synchronized(lock) {
            detachLocked()
            if (active === this) active = null
        }
    }

    private fun detachLocked() {
        CompanionStateHolder.removeListener(stateListener)
        hideDismissTarget()
        removeOverlay()
    }

    private fun syncFromState() {
        val show = CompanionStateHolder.floatingOrbEnabled &&
            CompanionStateHolder.accessibilityConnected &&
            !CompanionStateHolder.orbHiddenForSession
        if (show) {
            showOverlay()
            applyState()
        } else {
            hideDismissTarget()
            removeOverlay()
        }
    }

    private fun showOverlay() {
        val wm = windowManager ?: return
        if (root != null && root?.isAttachedToWindow == true) {
            OrbSingletonState.requestOrbAttach()
            return
        }
        if (root != null) {
            removeOverlay()
        }
        if (!OrbSingletonState.requestOrbAttach() && OrbSingletonState.orbAttached) {
            // Another logical attach is recorded but this controller has no view.
            // Drop the stale flag and continue with exactly one view.
            OrbSingletonState.releaseOrb()
            OrbSingletonState.requestOrbAttach()
        }

        val density = service.resources.displayMetrics.density
        val orbSize = (92 * density).toInt()

        val container = LinearLayout(service).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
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
        }

        val prefs = service.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val screen = screenSize()
        val savedX = prefs.getInt(KEY_X, (16 * density).toInt())
        val savedY = prefs.getInt(KEY_Y, (180 * density).toInt())
        val estimatedW = (110 * density).toInt()
        val estimatedH = (124 * density).toInt()
        val clamped = OrbOverlayMath.clampPosition(savedX, savedY, estimatedW, estimatedH, screen.first, screen.second)
        lp.x = clamped.first
        lp.y = clamped.second

        installGestures(container, lp)
        try {
            wm.addView(container, lp)
            root = container
            orbView = orb
            pill = status
            params = lp
            container.post { clampAndPersist(container, lp, persist = false) }
        } catch (_: Throwable) {
            OrbSingletonState.releaseOrb()
            root = null
        }
    }

    private fun removeOverlay() {
        val view = root
        if (view != null) {
            try {
                windowManager?.removeView(view)
            } catch (_: Throwable) {
            }
        }
        root = null
        orbView = null
        pill = null
        params = null
        OrbSingletonState.releaseOrb()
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
                        showDismissTarget()
                    }
                    if (dragging) {
                        val screen = screenSize()
                        val w = if (view.width > 0) view.width else view.measuredWidth
                        val h = if (view.height > 0) view.height else view.measuredHeight
                        val clamped = OrbOverlayMath.clampPosition(
                            startX + dx.toInt(),
                            startY + dy.toInt(),
                            w.coerceAtLeast(1),
                            h.coerceAtLeast(1),
                            screen.first,
                            screen.second
                        )
                        lp.x = clamped.first
                        lp.y = clamped.second
                        try {
                            windowManager?.updateViewLayout(view, lp)
                        } catch (_: Throwable) {
                        }
                        highlightDismissIfNeeded(view, lp)
                    }
                    true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    handler.removeCallbacks(longPress)
                    if (dragging) {
                        val inside = event.actionMasked == MotionEvent.ACTION_UP && isOverDismiss(view, lp)
                        hideDismissTarget()
                        if (inside) {
                            dismissForSession()
                        } else {
                            clampAndPersist(view, lp, persist = true)
                        }
                    } else if (event.actionMasked == MotionEvent.ACTION_UP && !longFired) {
                        onShortTap()
                    }
                    true
                }
                else -> false
            }
        }
    }

    private fun dismissForSession() {
        CompanionStateHolder.orbHiddenForSession = true
        CompanionStateHolder.lastStatusMessage = "Orbe flutuante dispensado nesta sessão"
        CompanionStateHolder.notifyChanged()
    }

    private fun clampAndPersist(view: View, lp: WindowManager.LayoutParams, persist: Boolean) {
        val screen = screenSize()
        val w = if (view.width > 0) view.width else view.measuredWidth.coerceAtLeast(1)
        val h = if (view.height > 0) view.height else view.measuredHeight.coerceAtLeast(1)
        val clamped = OrbOverlayMath.clampPosition(lp.x, lp.y, w, h, screen.first, screen.second)
        lp.x = clamped.first
        lp.y = clamped.second
        try {
            if (view.isAttachedToWindow) windowManager?.updateViewLayout(view, lp)
        } catch (_: Throwable) {
        }
        if (persist) {
            service.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
                .edit()
                .putInt(KEY_X, lp.x)
                .putInt(KEY_Y, lp.y)
                .apply()
        }
    }

    private fun showDismissTarget() {
        val wm = windowManager ?: return
        if (dismissView != null && dismissView?.isAttachedToWindow == true) return
        if (dismissView != null) hideDismissTarget()
        OrbSingletonState.requestDismissAttach()

        val density = service.resources.displayMetrics.density
        val size = (64 * density).toInt()
        val margin = (28 * density).toInt()
        val screen = screenSize()
        val center = OrbOverlayMath.dismissZoneCenter(screen.first, screen.second, size, margin)

        val label = TextView(service).apply {
            text = "X"
            textSize = 22f
            gravity = Gravity.CENTER
            setTextColor(Color.WHITE)
        }
        val zone = FrameLayout(service).apply {
            background = dismissBackground(highlighted = false, density = density)
            addView(label, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        }
        val lp = WindowManager.LayoutParams(
            size,
            size,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (center.first - size / 2f).toInt()
            y = (center.second - size / 2f).toInt()
        }
        try {
            wm.addView(zone, lp)
            dismissView = zone
            dismissLabel = label
            dismissParams = lp
        } catch (_: Throwable) {
            OrbSingletonState.releaseDismiss()
        }
    }

    private fun hideDismissTarget() {
        val view = dismissView
        if (view != null) {
            try {
                windowManager?.removeView(view)
            } catch (_: Throwable) {
            }
        }
        dismissView = null
        dismissLabel = null
        dismissParams = null
        OrbSingletonState.releaseDismiss()
    }

    private fun highlightDismissIfNeeded(view: View, lp: WindowManager.LayoutParams) {
        val highlighted = isOverDismiss(view, lp)
        val density = service.resources.displayMetrics.density
        dismissView?.background = dismissBackground(highlighted, density)
        dismissLabel?.setTextColor(if (highlighted) Color.parseColor("#0B0F17") else Color.WHITE)
    }

    private fun isOverDismiss(view: View, lp: WindowManager.LayoutParams): Boolean {
        val zone = dismissView ?: return false
        val zlp = dismissParams ?: return false
        val density = service.resources.displayMetrics.density
        val orbW = if (view.width > 0) view.width else view.measuredWidth
        val orbH = if (view.height > 0) view.height else view.measuredHeight
        val zoneW = if (zone.width > 0) zone.width else (64 * density).toInt()
        val zoneH = if (zone.height > 0) zone.height else zoneW
        val orbCx = lp.x + orbW / 2f
        val orbCy = lp.y + orbH / 2f
        val zoneCx = zlp.x + zoneW / 2f
        val zoneCy = zlp.y + zoneH / 2f
        val radius = (zoneW.coerceAtLeast(zoneH) / 2f) + 12f * density
        return OrbOverlayMath.isInsideDismissZone(orbCx, orbCy, zoneCx, zoneCy, radius)
    }

    private fun dismissBackground(highlighted: Boolean, density: Float): GradientDrawable {
        return GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(Color.parseColor(if (highlighted) "#F8FAFC" else "#CC111827"))
            setStroke((2 * density).toInt().coerceAtLeast(1), Color.parseColor(if (highlighted) "#EF4444" else "#E6FFFF"))
        }
    }

    private fun screenSize(): Pair<Int, Int> {
        val wm = windowManager
        if (wm != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.currentWindowMetrics.bounds
            return Pair(bounds.width(), bounds.height())
        }
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm?.defaultDisplay?.getRealMetrics(metrics)
        if (metrics.widthPixels > 0 && metrics.heightPixels > 0) {
            return Pair(metrics.widthPixels, metrics.heightPixels)
        }
        val dm = service.resources.displayMetrics
        return Pair(dm.widthPixels, dm.heightPixels)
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
        if (androidx.core.content.ContextCompat.checkSelfPermission(service, android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            CompanionStateHolder.lastStatusMessage = "Permita o microfone no TITAN Companion para a escuta de voz"
            return
        }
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

    companion object {
        private val lock = Any()
        private var active: FloatingOrbController? = null
        const val PREFS = "titan_companion_prefs"
        const val KEY_X = "floating_orb_x"
        const val KEY_Y = "floating_orb_y"

        fun hideForTaskRemoved() {
            CompanionStateHolder.orbHiddenForSession = true
            CompanionStateHolder.lastStatusMessage = "Orbe oculto porque o TITAN Companion foi removido dos recentes"
            CompanionStateHolder.notifyChanged()
            synchronized(lock) {
                active?.let {
                    it.hideDismissTarget()
                    it.removeOverlay()
                }
            }
        }
    }
}
