package com.titan.companion

import android.content.Context
import android.util.Base64
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

object UltronChatClient {
    private val client = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .build()

    fun ask(context: Context, message: String, onReply: (String) -> Unit) {
        val prefs = context.getSharedPreferences("titan_companion_prefs", Context.MODE_PRIVATE)
        val base = (prefs.getString("server_url", "") ?: "").trim().trimEnd('/')
        val password = prefs.getString("app_password", "") ?: ""
        if (base.isBlank() || password.isBlank()) {
            onReply("Conecte-se ao servidor TITAN no aplicativo para conversar comigo.")
            return
        }
        val httpBase = when {
            base.startsWith("wss://") -> "https://" + base.removePrefix("wss://")
            base.startsWith("ws://") -> "http://" + base.removePrefix("ws://")
            base.startsWith("http://") || base.startsWith("https://") -> base
            else -> "https://" + base
        }
        val body = JSONObject()
            .put("message", message)
            .put("voice_origin", true)
            .toString()
            .toRequestBody("application/json; charset=utf-8".toMediaType())
        val creds = Base64.encodeToString("titan:$password".toByteArray(Charsets.UTF_8), Base64.NO_WRAP)
        val request = Request.Builder()
            .url("$httpBase/api/ultron/chat")
            .header("Authorization", "Basic $creds")
            .post(body)
            .build()
        client.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                onReply("Conecte-se ao servidor TITAN no aplicativo para conversar comigo.")
            }

            override fun onResponse(call: Call, response: Response) {
                response.use {
                    if (!it.isSuccessful) {
                        onReply("Conecte-se ao servidor TITAN no aplicativo para conversar comigo.")
                        return
                    }
                    val raw = it.body?.string().orEmpty()
                    val reply = try {
                        val json = JSONObject(raw)
                        json.optString("reply").ifBlank {
                            json.optString("response").ifBlank { json.optString("message") }
                        }
                    } catch (_: Throwable) {
                        ""
                    }
                    if (reply.isBlank()) {
                        onReply("Não recebi uma resposta do TITAN agora.")
                    } else {
                        onReply(reply)
                    }
                }
            }
        })
    }
}
