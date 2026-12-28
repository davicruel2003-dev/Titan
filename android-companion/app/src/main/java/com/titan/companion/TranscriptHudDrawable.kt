package com.titan.companion

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.drawable.Drawable

class TranscriptHudDrawable(private val density: Float) : Drawable() {
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#CC030C11")
        style = Paint.Style.FILL
    }
    private val thin = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#00F3FF")
        style = Paint.Style.STROKE
        strokeWidth = 1.5f * density
    }
    private val thick = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#00F3FF")
        style = Paint.Style.STROKE
        strokeWidth = 5f * density
    }

    override fun draw(canvas: Canvas) {
        val b = bounds
        canvas.drawRect(b, fill)
        val inset = thin.strokeWidth
        canvas.drawLine(b.left + inset, b.top + inset, b.right - inset, b.top + inset, thin)
        canvas.drawLine(b.left + inset, b.top.toFloat(), b.left + inset, b.bottom.toFloat(), thin)
        canvas.drawLine(b.right - inset, b.top.toFloat(), b.right - inset, b.bottom.toFloat(), thin)
        canvas.drawLine(b.left.toFloat(), b.bottom - thick.strokeWidth / 2f, b.right.toFloat(), b.bottom - thick.strokeWidth / 2f, thick)
    }

    override fun setAlpha(alpha: Int) {}
    override fun setColorFilter(colorFilter: android.graphics.ColorFilter?) {}
    @Deprecated("Deprecated in Java")
    override fun getOpacity(): Int = android.graphics.PixelFormat.TRANSLUCENT
}
