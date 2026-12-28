package com.titan.companion

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.AttributeSet
import android.widget.FrameLayout
import kotlin.math.cos
import kotlin.math.sin

class HudBackgroundLayout @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : FrameLayout(context, attrs) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

    override fun dispatchDraw(canvas: Canvas) {
        canvas.drawColor(Color.parseColor("#000000"))
        paint.style = Paint.Style.FILL
        paint.color = Color.parseColor("#66030C11")
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)

        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 1f
        paint.color = Color.parseColor("#2200F3FF")
        val hex = 28f * resources.displayMetrics.density
        var row = 0
        var y = 0f
        while (y < height + hex) {
            var x = if (row % 2 == 0) 0f else hex * 0.75f
            while (x < width + hex) {
                drawHex(canvas, x, y, hex * 0.48f)
                x += hex * 1.5f
            }
            y += hex * 0.86f
            row++
        }
        paint.color = Color.parseColor("#1400F3FF")
        paint.strokeWidth = 1.2f
        val span = width + height
        var d = -height.toFloat()
        while (d < span) {
            canvas.drawLine(d, 0f, d + height, height.toFloat(), paint)
            d += 86f * resources.displayMetrics.density
        }
        super.dispatchDraw(canvas)
    }

    private fun drawHex(canvas: Canvas, cx: Float, cy: Float, r: Float) {
        val path = android.graphics.Path()
        for (i in 0..5) {
            val a = Math.toRadians((60 * i).toDouble())
            val px = cx + cos(a).toFloat() * r
            val py = cy + sin(a).toFloat() * r
            if (i == 0) path.moveTo(px, py) else path.lineTo(px, py)
        }
        path.close()
        canvas.drawPath(path, paint)
    }
}
