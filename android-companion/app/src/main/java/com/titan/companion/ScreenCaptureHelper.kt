package com.titan.companion

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.media.projection.MediaProjectionManager
import android.util.Base64
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.concurrent.TimeUnit

/**
 * Optional full-screen capture hook for ULTRON VISION (/api/ultron/vision/analyze).
 * Requires Android's explicit per-session MediaProjection consent prompt from the user.
 */
object ScreenCaptureHelper {
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .build()

    @Volatile var fullScreenVisionEnabled: Boolean = false

    fun createConsentIntent(context: Context): Intent {
        val mgr = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        return mgr.createScreenCaptureIntent()
    }

    fun uploadFrameAsync(
        serverUrl: String,
        appPassword: String,
        bitmap: Bitmap,
        activeAsset: String?
    ) {
        if (!fullScreenVisionEnabled || serverUrl.isBlank() || appPassword.isBlank()) return
        Thread {
            try {
                val out = ByteArrayOutputStream()
                bitmap.compress(Bitmap.CompressFormat.JPEG, 70, out)
                val b64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                val creds = Base64.encodeToString("titan:$appPassword".toByteArray(Charsets.UTF_8), Base64.NO_WRAP)
                val payload = JSONObject()
                    .put("image_base64", b64)
                    .put("symbol", activeAsset ?: "BTCUSDT.OTC")
                    .put("source", "android_companion_full_screen")
                val url = serverUrl.trim().trimEnd('/') + "/api/ultron/vision/analyze"
                val req = Request.Builder()
                    .url(url)
                    .header("Authorization", "Basic $creds")
                    .post(payload.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
                    .build()
                httpClient.newCall(req).execute().close()
            } catch (_: Throwable) {
            }
        }.start()
    }
}
