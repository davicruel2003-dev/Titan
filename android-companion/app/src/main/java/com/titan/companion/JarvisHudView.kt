package com.titan.companion

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.BlurMaskFilter
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator
import com.titan.companion.core.OrbState
import com.titan.companion.core.OrbAudioLevel
import com.titan.companion.core.OrbVisualParams
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * Holographic JARVIS HUD: honeycomb core, counter-rotating rings, dashed tracks,
 * segmented arcs, outer sine waveform ring, and drifting cyan particles.
 */
class JarvisHudView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    private var targetState: OrbState = OrbState.IDLE
    private var displayed: OrbVisualParams = OrbState.IDLE.visual()
    private var phase: Float = 0f
    private var wavePhase: Float = 0f
    private var lastFrameNs: Long = 0L
    private var showReadout: Boolean = true
    private var displayedLevel: Float = 0f

    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
    }
    private val wavePath = Path()
    private val arcBox = RectF()
    private val clock = SimpleDateFormat("HH:mm", Locale("pt", "BR"))

    private val animator = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 16_000L
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener {
            stepFrame()
            invalidate()
        }
    }

    init {
        setLayerType(LAYER_TYPE_SOFTWARE, null)
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    fun setOrbState(state: OrbState) {
        if (targetState == state) return
        targetState = state
        invalidate()
    }

    fun setShowReadout(show: Boolean) {
        showReadout = show
    }

    fun currentOrbState(): OrbState = targetState

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        lastFrameNs = 0L
        if (!animator.isStarted) animator.start()
    }

    override fun onDetachedFromWindow() {
        animator.cancel()
        super.onDetachedFromWindow()
    }

    private fun stepFrame() {
        val now = System.nanoTime()
        val dt = if (lastFrameNs == 0L) 0.016f else ((now - lastFrameNs) / 1_000_000_000f).coerceIn(0.001f, 0.05f)
        lastFrameNs = now
        val target = targetState.visual()
        val blend = 1f - kotlin.math.exp((-dt * 4.2f).toDouble()).toFloat()
        displayed = displayed.lerp(target, blend)
        if (targetState != OrbState.STOPPED) {
            phase += dt * displayed.rotationSpeed
            wavePhase += dt * displayed.waveSpeed
        }
        val audioTarget = if (targetState == OrbState.STOPPED) 0f else CompanionStateHolder.currentAudioLevel()
        displayedLevel = OrbAudioLevel.smooth(displayedLevel, audioTarget, OrbAudioLevel.SMOOTHING)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 2f || h <= 2f) return
        val cx = w / 2f
        val cy = h / 2f
        val radius = min(w, h) * 0.46f * displayed.scale.coerceAtMost(1.05f)
        val cyan = if (targetState == OrbState.STOPPED) Color.parseColor("#F59E0B") else Color.parseColor("#00F3FF")
        val energy = displayedLevel

        drawParticles(canvas, cx, cy, radius, cyan)
        drawWaveRing(canvas, cx, cy, radius * 0.98f, cyan, energy)
        drawRings(canvas, cx, cy, radius, cyan)
        drawCore(canvas, cx, cy, radius * 0.42f, cyan)
        if (showReadout && min(w, h) > 140f) {
            drawReadout(canvas, cx, cy, radius)
        }
    }

    private fun drawCore(canvas: Canvas, cx: Float, cy: Float, coreR: Float, cyan: Int) {
        fill.shader = null
        fill.color = Color.parseColor("#E6030C11")
        canvas.drawCircle(cx, cy, coreR, fill)
        stroke.style = Paint.Style.STROKE
        stroke.strokeWidth = coreR * 0.035f
        stroke.color = withAlpha(cyan, 210)
        stroke.maskFilter = BlurMaskFilter(coreR * 0.08f, BlurMaskFilter.Blur.NORMAL)
        canvas.drawCircle(cx, cy, coreR, stroke)
        stroke.maskFilter = null

        stroke.strokeWidth = 1.2f
        stroke.color = withAlpha(cyan, 90)
        val hex = coreR * 0.16f
        var row = -4
        while (row <= 4) {
            var col = -4
            while (col <= 4) {
                val hx = cx + col * hex * 1.55f + if (row % 2 == 0) 0f else hex * 0.78f
                val hy = cy + row * hex * 1.32f
                val dx = hx - cx
                val dy = hy - cy
                if (dx * dx + dy * dy < (coreR * 0.86f) * (coreR * 0.86f)) {
                    drawHex(canvas, hx, hy, hex * 0.48f)
                }
                col++
            }
            row++
        }
    }

    private fun drawHex(canvas: Canvas, cx: Float, cy: Float, r: Float) {
        val path = Path()
        for (i in 0..5) {
            val a = Math.toRadians((60 * i - 30).toDouble())
            val x = cx + cos(a).toFloat() * r
            val y = cy + sin(a).toFloat() * r
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        path.close()
        canvas.drawPath(path, stroke)
    }

    private fun drawReadout(canvas: Canvas, cx: Float, cy: Float, radius: Float) {
        textPaint.textSize = radius * 0.16f
        textPaint.color = Color.WHITE
        canvas.drawText("JARVIS", cx, cy - radius * 0.04f, textPaint)
        textPaint.textSize = radius * 0.09f
        textPaint.color = Color.parseColor("#00F3FF")
        val status = if (targetState == OrbState.IDLE) clock.format(Date()) else targetState.label
        canvas.drawText(status, cx, cy + radius * 0.12f, textPaint)
    }

    private fun drawRings(canvas: Canvas, cx: Float, cy: Float, radius: Float, cyan: Int) {
        stroke.maskFilter = null
        stroke.pathEffect = null
        stroke.style = Paint.Style.STROKE

        stroke.strokeWidth = radius * 0.012f
        stroke.color = withAlpha(cyan, 200)
        canvas.drawCircle(cx, cy, radius * 0.50f, stroke)

        stroke.pathEffect = DashPathEffect(floatArrayOf(radius * 0.08f, radius * 0.05f), phase * radius * 0.4f)
        stroke.strokeWidth = radius * 0.016f
        stroke.color = withAlpha(cyan, 180)
        canvas.drawCircle(cx, cy, radius * 0.60f, stroke)
        stroke.pathEffect = null

        arcBox.set(cx - radius * 0.70f, cy - radius * 0.70f, cx + radius * 0.70f, cy + radius * 0.70f)
        stroke.strokeWidth = radius * 0.028f
        stroke.color = withAlpha(cyan, 220)
        val spin = Math.toDegrees(phase.toDouble()).toFloat()
        canvas.drawArc(arcBox, spin, 68f, false, stroke)
        canvas.drawArc(arcBox, spin + 120f, 42f, false, stroke)
        canvas.drawArc(arcBox, spin + 230f, 54f, false, stroke)

        arcBox.set(cx - radius * 0.80f, cy - radius * 0.80f, cx + radius * 0.80f, cy + radius * 0.80f)
        stroke.strokeWidth = radius * 0.014f
        stroke.color = withAlpha(Color.parseColor("#008B8B"), 210)
        val counter = -spin * 1.35f
        canvas.drawArc(arcBox, counter, 90f, false, stroke)
        canvas.drawArc(arcBox, counter + 140f, 36f, false, stroke)
        canvas.drawArc(arcBox, counter + 250f, 48f, false, stroke)

        stroke.pathEffect = DashPathEffect(floatArrayOf(radius * 0.03f, radius * 0.045f), -phase * radius * 0.25f)
        stroke.strokeWidth = radius * 0.01f
        stroke.color = withAlpha(cyan, 150)
        canvas.drawCircle(cx, cy, radius * 0.88f, stroke)
        stroke.pathEffect = null
    }

    private fun drawWaveRing(canvas: Canvas, cx: Float, cy: Float, radius: Float, cyan: Int, energy: Float) {
        wavePath.reset()
        val steps = 140
        val amp = radius * (0.012f + 0.070f * energy)
        for (i in 0..steps) {
            val t = (i.toFloat() / steps) * (Math.PI.toFloat() * 2f)
            val distort = sin(t * 6f + wavePhase * 2.2f) * amp + sin(t * 11f - wavePhase * 1.4f) * amp * 0.45f
            val rr = radius + distort
            val x = cx + cos(t) * rr
            val y = cy + sin(t) * rr
            if (i == 0) wavePath.moveTo(x, y) else wavePath.lineTo(x, y)
        }
        wavePath.close()
        stroke.style = Paint.Style.STROKE
        stroke.strokeWidth = radius * (0.045f + 0.03f * energy)
        stroke.color = withAlpha(cyan, (90 + 70 * energy).toInt())
        stroke.maskFilter = BlurMaskFilter(radius * 0.06f, BlurMaskFilter.Blur.NORMAL)
        canvas.drawPath(wavePath, stroke)
        stroke.maskFilter = null
        stroke.strokeWidth = radius * 0.018f
        stroke.color = withAlpha(cyan, 230)
        canvas.drawPath(wavePath, stroke)
    }

    private fun drawParticles(canvas: Canvas, cx: Float, cy: Float, radius: Float, cyan: Int) {
        fill.maskFilter = null
        for (i in 0 until 28) {
            val seed = i * 1.37f
            val drift = if (targetState == OrbState.STOPPED) 0f else phase * (0.15f + (i % 4) * 0.04f)
            val ang = seed + drift
            val dist = radius * (0.55f + (i % 7) * 0.07f)
            val px = cx + cos(ang) * dist
            val py = cy + sin(ang * 0.93f + seed) * dist
            fill.color = withAlpha(cyan, 70 + (i % 5) * 25)
            canvas.drawCircle(px, py, radius * (0.006f + (i % 3) * 0.003f), fill)
        }
    }

    private fun withAlpha(color: Int, alpha: Int): Int {
        return (color and 0x00FFFFFF) or (alpha.coerceIn(0, 255) shl 24)
    }
}
