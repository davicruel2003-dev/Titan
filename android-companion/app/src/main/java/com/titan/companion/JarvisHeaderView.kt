package com.titan.companion

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.AttributeSet
import android.view.View

class JarvisHeaderView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#00F3FF")
        strokeWidth = 2f * resources.displayMetrics.density
        style = Paint.Style.STROKE
    }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#00F3FF")
        style = Paint.Style.FILL
    }
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        textAlign = Paint.Align.CENTER
        isFakeBoldText = true
        letterSpacing = 0.25f
        textSize = 22f * resources.displayMetrics.scaledDensity
    }

    override fun onDraw(canvas: Canvas) {
        val cx = width / 2f
        val cy = height / 2f
        canvas.drawText("JARVIS", cx, cy + text.textSize * 0.35f, text)
        val gap = text.measureText("JARVIS") / 2f + 18f * resources.displayMetrics.density
        val y = cy
        val leftEnd = cx - gap
        val rightStart = cx + gap
        canvas.drawLine(8f, y, leftEnd, y, line)
        canvas.drawLine(rightStart, y, width - 8f, y, line)
        canvas.drawCircle(8f, y, 4f * resources.displayMetrics.density, dot)
        canvas.drawCircle(width - 8f, y, 4f * resources.displayMetrics.density, dot)
        val b = 10f * resources.displayMetrics.density
        canvas.drawLine(leftEnd - b, y - b, leftEnd, y, line)
        canvas.drawLine(leftEnd - b, y + b, leftEnd, y, line)
        canvas.drawLine(rightStart + b, y - b, rightStart, y, line)
        canvas.drawLine(rightStart + b, y + b, rightStart, y, line)
    }
}
