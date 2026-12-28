package com.titan.companion

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.AttributeSet
import android.view.View
import android.view.animation.LinearInterpolator
import kotlin.math.sin

class UltronWaveformView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {
    private var phase = 0f
    private var energy = 0.18f
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#00E5FF")
        strokeCap = Paint.Cap.ROUND
    }
    private val animator = ValueAnimator.ofFloat(0f, 1f).apply {
        duration = 1400L
        repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
        addUpdateListener {
            phase += 0.18f
            invalidate()
        }
    }

    fun setEnergy(value: Float) {
        energy = value.coerceIn(0.12f, 1f)
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (!animator.isStarted) animator.start()
    }

    override fun onDetachedFromWindow() {
        animator.cancel()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        val bars = 18
        val gap = width / (bars * 2f)
        paint.strokeWidth = gap
        for (i in 0 until bars) {
            val wave = (sin(phase + i * 0.55f) + 1f) / 2f
            val h = height * (0.18f + wave * 0.72f * energy)
            val x = gap + i * gap * 2f
            val top = (height - h) / 2f
            paint.alpha = (120 + 120 * energy).toInt().coerceAtMost(255)
            canvas.drawLine(x, top, x, top + h, paint)
        }
    }
}
