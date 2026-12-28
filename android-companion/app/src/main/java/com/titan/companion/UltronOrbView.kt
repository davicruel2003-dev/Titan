package com.titan.companion

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.BlurMaskFilter
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator
import com.titan.companion.core.OrbState
import com.titan.companion.core.OrbVisualParams
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * Hollow 3D wireframe ULTRON orb: four continuous intersecting parametric wave loops,
 * electric cyan/blue neon glow, drifting micro-particles.
 * Drawn with Canvas only (no heavy dependencies).
 */
class UltronOrbView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    private var targetState: OrbState = OrbState.IDLE
    private var displayed: OrbVisualParams = OrbState.IDLE.visual()
    private var mutedBlend: Float = 0f
    private var phase: Float = 0f
    private var wavePhase: Float = 0f
    private var lastFrameNs: Long = 0L

    private val glowPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val midPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val corePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val path = Path()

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
        // Software layer so BlurMaskFilter glow renders on devices that skip hardware blur.
        setLayerType(LAYER_TYPE_SOFTWARE, null)
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    fun setOrbState(state: OrbState) {
        if (targetState == state) return
        targetState = state
        invalidate()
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

    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        if (visibility == VISIBLE) {
            if (isAttachedToWindow && !animator.isStarted) animator.start()
        } else if (animator.isStarted) {
            animator.cancel()
        }
    }

    private fun stepFrame() {
        val now = System.nanoTime()
        val dt = if (lastFrameNs == 0L) 0.016f else ((now - lastFrameNs) / 1_000_000_000f).coerceIn(0.001f, 0.05f)
        lastFrameNs = now

        val target = targetState.visual()
        // Exponential ease so state changes never snap or reset the phase.
        val blend = 1f - kotlin.math.exp((-dt * 4.2f).toDouble()).toFloat()
        displayed = displayed.lerp(target, blend)
        val mutedTarget = if (target.muted) 1f else 0f
        mutedBlend += (mutedTarget - mutedBlend) * blend

        if (displayed.animated || displayed.rotationSpeed > 0.01f) {
            phase += dt * displayed.rotationSpeed
            wavePhase += dt * displayed.waveSpeed
        }
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 1f || h <= 1f) return

        val cx = w / 2f
        val cy = h / 2f
        val baseR = min(w, h) * 0.36f * displayed.scale
        val glow = displayed.glow

        val cyan = mixColor(COLOR_CYAN, COLOR_STOPPED_A, mutedBlend)
        val blue = mixColor(COLOR_BLUE, COLOR_STOPPED_B, mutedBlend)
        val core = mixColor(COLOR_CORE, COLOR_STOPPED_CORE, mutedBlend)

        drawParticles(canvas, cx, cy, baseR, blue, glow)

        val loops = 4
        for (i in 0 until loops) {
            buildLoop(i, cx, cy, baseR)
            val widthGlow = baseR * (0.16f + 0.06f * glow)
            glowPaint.strokeWidth = widthGlow
            glowPaint.color = withAlpha(if (i % 2 == 0) cyan else blue, (70 + 90 * glow).toInt())
            glowPaint.maskFilter = BlurMaskFilter(baseR * 0.10f + 2f, BlurMaskFilter.Blur.NORMAL)
            canvas.drawPath(path, glowPaint)

            midPaint.strokeWidth = baseR * 0.045f
            midPaint.color = withAlpha(if (i % 2 == 0) blue else cyan, (150 + 70 * glow).toInt().coerceAtMost(255))
            midPaint.maskFilter = null
            canvas.drawPath(path, midPaint)

            corePaint.strokeWidth = baseR * 0.018f
            corePaint.color = withAlpha(core, (200 + 55 * glow).toInt().coerceAtMost(255))
            canvas.drawPath(path, corePaint)
        }

        if (displayed.coreVisible || mutedBlend > 0.6f) {
            val coreR = baseR * if (mutedBlend > 0.6f) 0.16f else 0.11f
            fillPaint.maskFilter = BlurMaskFilter(coreR * 1.8f, BlurMaskFilter.Blur.NORMAL)
            fillPaint.color = withAlpha(cyan, (90 + 80 * glow).toInt())
            canvas.drawCircle(cx, cy, coreR * 1.7f, fillPaint)
            fillPaint.maskFilter = null
            fillPaint.color = withAlpha(core, 230)
            canvas.drawCircle(cx, cy, coreR * 0.55f, fillPaint)
            corePaint.strokeWidth = baseR * 0.02f
            corePaint.color = withAlpha(cyan, 220)
            canvas.drawCircle(cx, cy, coreR, corePaint)
        }

        if (mutedBlend > 0.45f) {
            corePaint.strokeWidth = baseR * 0.035f
            corePaint.color = withAlpha(COLOR_STOPPED_A, (180 * mutedBlend).toInt())
            canvas.drawCircle(cx, cy, baseR * 1.02f, corePaint)
        }
    }

    private fun buildLoop(index: Int, cx: Float, cy: Float, radius: Float) {
        path.reset()
        val steps = 96
        val tilt = 0.55f + index * 0.18f
        val axis = phase * (0.7f + index * 0.23f) + index * 0.9f
        val amp = displayed.waveAmplitude
        val freq = 3f + index
        for (s in 0..steps) {
            val t = (s.toFloat() / steps) * (Math.PI.toFloat() * 2f)
            val wobble = amp * sin(freq * t + wavePhase * (1f + index * 0.17f) + index)
            val rr = 1f + wobble
            // Lissajous-like 3D loop
            var x = cos(t) * rr
            var y = sin(t) * rr * tilt
            var z = sin(2f * t + index * 0.7f + wavePhase * 0.35f) * 0.55f * rr

            // rotate around Y
            val cosA = cos(axis)
            val sinA = sin(axis)
            val x1 = x * cosA + z * sinA
            val z1 = -x * sinA + z * cosA
            x = x1
            z = z1

            // rotate around X
            val tiltAxis = axis * 0.65f + index * 0.4f
            val cosB = cos(tiltAxis)
            val sinB = sin(tiltAxis)
            val y1 = y * cosB - z * sinB
            val z2 = y * sinB + z * cosB
            y = y1
            z = z2

            // rotate around Z for a third axis
            val cosC = cos(axis * 0.35f)
            val sinC = sin(axis * 0.35f)
            val x2 = x * cosC - y * sinC
            val y2 = x * sinC + y * cosC

            val perspective = 1f / (1.6f - z * 0.35f)
            val px = cx + x2 * radius * perspective
            val py = cy + y2 * radius * perspective
            if (s == 0) path.moveTo(px, py) else path.lineTo(px, py)
        }
        path.close()
    }

    private fun drawParticles(canvas: Canvas, cx: Float, cy: Float, radius: Float, color: Int, glow: Float) {
        val count = 18
        fillPaint.maskFilter = null
        for (i in 0 until count) {
            val seed = i * 1.618f
            val drift = if (displayed.animated) phase * (0.25f + (i % 5) * 0.05f) else 0f
            val ang = seed + drift
            val dist = radius * (1.05f + 0.28f * ((i % 4) / 3f) + 0.04f * sin(wavePhase + seed))
            val px = cx + cos(ang) * dist
            val py = cy + sin(ang * 0.92f + seed) * dist * 0.86f
            val pr = radius * (0.012f + (i % 3) * 0.006f)
            fillPaint.color = withAlpha(color, (40 + 70 * glow).toInt())
            canvas.drawCircle(px, py, pr, fillPaint)
        }
    }

    private fun withAlpha(color: Int, alpha: Int): Int {
        val a = alpha.coerceIn(0, 255)
        return (color and 0x00FFFFFF) or (a shl 24)
    }

    private fun mixColor(from: Int, to: Int, t: Float): Int {
        val k = t.coerceIn(0f, 1f)
        fun ch(shift: Int): Int {
            val a = (from shr shift) and 0xFF
            val b = (to shr shift) and 0xFF
            return (a + ((b - a) * k)).toInt().coerceIn(0, 255)
        }
        return Color.argb(255, ch(16), ch(8), ch(0))
    }

    companion object {
        private val COLOR_CYAN = Color.parseColor("#00FFFF")
        private val COLOR_BLUE = Color.parseColor("#00BFFF")
        private val COLOR_CORE = Color.parseColor("#E6FFFF")
        private val COLOR_STOPPED_A = Color.parseColor("#F59E0B")
        private val COLOR_STOPPED_B = Color.parseColor("#EF4444")
        private val COLOR_STOPPED_CORE = Color.parseColor("#FDE68A")
    }
}
