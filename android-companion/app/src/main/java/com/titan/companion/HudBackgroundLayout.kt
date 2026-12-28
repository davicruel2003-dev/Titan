package com.titan.companion

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.util.AttributeSet
import android.widget.FrameLayout

class HudBackgroundLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : FrameLayout(context, attrs) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

    override fun dispatchDraw(canvas: Canvas) {
        val cx = width * 0.5f
        val cy = height * 0.18f
        paint.shader = RadialGradient(
            cx, cy, (width.coerceAtLeast(height) * 0.85f),
            intArrayOf(Color.parseColor("#123056"), Color.parseColor("#0B132B"), Color.parseColor("#050914")),
            floatArrayOf(0f, 0.45f, 1f),
            Shader.TileMode.CLAMP
        )
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
        paint.shader = null
        super.dispatchDraw(canvas)
    }
}
