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
import com.titan.companion.core.OrbAudioLevel
import com.titan.companion.core.OrbState
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

/**
 * JARVIS orb anatomy:
 * - center: static 3D dotted-globe sphere
 * - inner ring: thin faint perfect circle, never deformed
 * - outer ring: multi-strand cyan energy ribbon whose wave amplitude follows audioLevel
 */
class UltronOrbView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    private var targetState: OrbState = OrbState.IDLE
    private var phase: Float = 0f
    private var displayedLevel: Float = 0f
    private var lastFrameNs: Long = 0L
    private var showReadout: Boolean = false

    private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
    }
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val ribbonPath = Path()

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
        if (targetState != OrbState.STOPPED) {
            phase += dt * 1.6f
        }
        val target = if (targetState == OrbState.STOPPED) 0f else CompanionStateHolder.currentAudioLevel()
        displayedLevel = OrbAudioLevel.smooth(displayedLevel, target, OrbAudioLevel.SMOOTHING)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 2f || h <= 2f) return
        val cx = w / 2f
        val cy = h / 2f
        val radius = min(w, h) * 0.46f
        val cyan = if (targetState == OrbState.STOPPED) Color.parseColor("#F59E0B") else Color.parseColor("#00FFFF")
        val level = if (targetState == OrbState.STOPPED) 0f else displayedLevel

        drawOuterRibbon(canvas, cx, cy, radius * 0.92f, cyan, level)
        drawInnerRing(canvas, cx, cy, radius * 0.62f, cyan)
        drawDottedGlobe(canvas, cx, cy, radius * 0.46f, cyan)
    }

    private fun drawDottedGlobe(canvas: Canvas, cx: Float, cy: Float, coreR: Float, cyan: Int) {
        fill.shader = null
        fill.color = Color.parseColor("#E6000A10")
        canvas.drawCircle(cx, cy, coreR, fill)

        val latSteps = 11
        val lonSteps = 22
        for (lat in 1 until latSteps) {
            val v = lat / latSteps.toFloat()
            val phi = (v - 0.5f) * Math.PI.toFloat()
            val ringR = cos(phi)
            val y = sin(phi)
            for (lon in 0 until lonSteps) {
                val theta = (lon / lonSteps.toFloat()) * Math.PI.toFloat() * 2f
                val x = ringR * cos(theta)
                val z = ringR * sin(theta)
                if (z < -0.15f) continue
                val front = ((z + 1f) / 2f).coerceIn(0f, 1f)
                val radial = kotlin.math.sqrt(x * x + y * y).coerceIn(0f, 1f)
                val closeness = (front * (1f - 0.55f * radial)).coerceIn(0f, 1f)
                val px = cx + x * coreR * 0.92f
                val py = cy + y * coreR * 0.92f
                val dot = coreR * (0.012f + 0.036f * closeness)
                fill.color = withAlpha(cyan, (55 + 200 * closeness).toInt())
                canvas.drawCircle(px, py, dot, fill)
            }
        }

        stroke.style = Paint.Style.STROKE
        stroke.strokeWidth = coreR * 0.03f
        stroke.color = withAlpha(cyan, 160)
        stroke.maskFilter = null
        canvas.drawCircle(cx, cy, coreR, stroke)
    }

    private fun drawInnerRing(canvas: Canvas, cx: Float, cy: Float, ringR: Float, cyan: Int) {
        stroke.style = Paint.Style.STROKE
        stroke.pathEffect = null
        stroke.maskFilter = null
        stroke.strokeWidth = (ringR * 0.018f).coerceAtLeast(1f)
        stroke.color = withAlpha(Color.parseColor("#00E5FF"), 110)
        canvas.drawCircle(cx, cy, ringR, stroke)
    }

    private fun drawOuterRibbon(canvas: Canvas, cx: Float, cy: Float, radius: Float, cyan: Int, level: Float) {
        val amp = OrbAudioLevel.ribbonAmplitude(radius, level)
        val strands = 3
        for (strand in 0 until strands) {
            ribbonPath.reset()
            val steps = 160
            val strandOffset = (strand - 1) * radius * 0.018f
            val phaseShift = strand * 0.7f
            for (i in 0..steps) {
                val t = (i.toFloat() / steps) * (Math.PI.toFloat() * 2f)
                val distort = if (amp <= 0.001f) {
                    0f
                } else {
                    sin(t * 5f + phase * 2.4f + phaseShift) * amp +
                        sin(t * 9f - phase * 1.7f + phaseShift) * amp * 0.42f
                }
                val rr = radius + strandOffset + distort
                val x = cx + cos(t) * rr
                val y = cy + sin(t) * rr
                if (i == 0) ribbonPath.moveTo(x, y) else ribbonPath.lineTo(x, y)
            }
            ribbonPath.close()
            stroke.style = Paint.Style.STROKE
            stroke.pathEffect = null
            val glow = 0.35f + 0.65f * level
            stroke.strokeWidth = radius * (0.028f + 0.012f * level)
            stroke.color = withAlpha(cyan, (70 + 120 * glow).toInt().coerceIn(40, 230))
            stroke.maskFilter = BlurMaskFilter(radius * (0.035f + 0.045f * level), BlurMaskFilter.Blur.NORMAL)
            canvas.drawPath(ribbonPath, stroke)
            stroke.maskFilter = null
            stroke.strokeWidth = radius * 0.014f
            stroke.color = withAlpha(Color.parseColor("#00E5FF"), (160 + 80 * level).toInt().coerceIn(140, 255))
            canvas.drawPath(ribbonPath, stroke)
            if (strand == 1) {
                stroke.strokeWidth = radius * 0.006f
                stroke.color = withAlpha(Color.parseColor("#D8FFFF"), (190 + 60 * level).toInt().coerceIn(180, 255))
                canvas.drawPath(ribbonPath, stroke)
            }
        }
        stroke.maskFilter = BlurMaskFilter(radius * (0.08f + 0.05f * level), BlurMaskFilter.Blur.NORMAL)
        stroke.strokeWidth = radius * (0.05f + 0.02f * level)
        stroke.color = withAlpha(Color.parseColor("#00E5FF"), (55 + 70 * level).toInt().coerceIn(40, 160))
        canvas.drawCircle(cx, cy, radius, stroke)
        stroke.maskFilter = null
    }

    private fun withAlpha(color: Int, alpha: Int): Int {
        return (color and 0x00FFFFFF) or (alpha.coerceIn(0, 255) shl 24)
    }
}
