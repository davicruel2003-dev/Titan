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

/**
 * PROPOSTA (não compilada) — GB-157. Item E/H.
 * Envia e guarda o conversation_id devolvido por POST /api/ultron/chat
 * (campo aceito por UltronChatBody em backend/app/ultron_routes.py, linhas 12-17,
 * e devolvido como "conversation_id" na resposta), para o servidor manter o
 * contexto entre perguntas da mesma conversa.
 */
object UltronChatClient {
    private const val PREFS = "titan_companion_prefs"
    private const val KEY_CONVERSATION = "jarvis_conversation_id"

    /** Esquece o contexto (por exemplo ao dizer "tchau" ou desligar a escuta). */
    fun resetConversation(context: Context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().remove(KEY_CONVERSATION).apply()
    }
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
        val previousConversation = prefs.getString(KEY_CONVERSATION, null)
        val bodyJson = JSONObject()
            .put("message", message)
            .put("voice_origin", true)
        if (!previousConversation.isNullOrBlank()) {
            bodyJson.put("conversation_id", previousConversation)
        }
        val body = bodyJson.toString()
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
                        val convId = json.optString("conversation_id")
                        if (convId.isNotBlank() && convId != "null") {
                            prefs.edit().putString(KEY_CONVERSATION, convId).apply()
                        }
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
