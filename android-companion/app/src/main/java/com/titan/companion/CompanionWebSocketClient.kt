package com.titan.companion

import android.os.Handler
import android.os.Looper
import android.util.Base64
import com.titan.companion.core.AccountMode
import com.titan.companion.core.ParsedScreenSnapshot
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

object CompanionWebSocketClient {
    private val client = OkHttpClient.Builder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    private val mainHandler = Handler(Looper.getMainLooper())
    @Volatile private var webSocket: WebSocket? = null
    @Volatile private var shouldReconnect: Boolean = false
    @Volatile private var baseUrl: String = ""
    @Volatile private var password: String = ""
    @Volatile var onServerCommand: ((JSONObject) -> Unit)? = null

    private val pingRunnable = object : Runnable {
        override fun run() {
            if (CompanionStateHolder.wsConnected) {
                val ping = JSONObject()
                    .put("type", "ping")
                    .put("client_ts_ms", System.currentTimeMillis())
                sendJson(ping)
                mainHandler.postDelayed(this, 5000L)
            }
        }
    }

    fun connect(serverUrl: String, appPassword: String) {
        baseUrl = serverUrl.trim().trimEnd('/')
        password = appPassword
        shouldReconnect = true
        openSocket()
    }

    fun disconnect() {
        shouldReconnect = false
        mainHandler.removeCallbacks(pingRunnable)
        webSocket?.close(1000, "user_disconnect")
        webSocket = null
        CompanionStateHolder.wsConnected = false
        CompanionStateHolder.lastStatusMessage = "Desconectado do TITAN"
        CompanionStateHolder.notifyChanged()
    }

    private fun toWsUrl(httpOrWs: String): String {
        val normalized = when {
            httpOrWs.startsWith("https://") -> "wss://" + httpOrWs.removePrefix("https://")
            httpOrWs.startsWith("http://") -> "ws://" + httpOrWs.removePrefix("http://")
            httpOrWs.startsWith("wss://") || httpOrWs.startsWith("ws://") -> httpOrWs
            else -> "wss://$httpOrWs"
        }
        return if (normalized.endsWith("/api/companion/ws")) {
            "$normalized?device_id=android-companion"
        } else {
            "$normalized/api/companion/ws?device_id=android-companion"
        }
    }

    private fun openSocket() {
        if (baseUrl.isBlank() || password.isBlank()) return
        val wsUrl = toWsUrl(baseUrl)
        val creds = Base64.encodeToString("titan:$password".toByteArray(Charsets.UTF_8), Base64.NO_WRAP)
        val request = Request.Builder()
            .url(wsUrl)
            .header("Authorization", "Basic $creds")
            .build()

        webSocket?.cancel()
        webSocket = client.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                CompanionStateHolder.wsConnected = true
                CompanionStateHolder.lastStatusMessage = "Conectado ao TITAN (${CompanionStateHolder.selectedMode.name})"
                CompanionStateHolder.notifyChanged()
                mainHandler.post(pingRunnable)
            }

            override fun onMessage(ws: WebSocket, text: String) {
                try {
                    val json = JSONObject(text)
                    when (json.optString("type")) {
                        "pong" -> {
                            if (json.has("latency_ms") && !json.isNull("latency_ms")) {
                                CompanionStateHolder.lastLatencyMs = json.optDouble("latency_ms").toLong()
                                CompanionStateHolder.notifyChanged()
                            }
                        }
                        "kill_switch" -> {
                            CompanionStateHolder.triggerKillSwitch("Kill-Switch remoto do servidor")
                        }
                        "mode_updated" -> {
                            val modeStr = json.optString("selected_mode", "DEMO")
                            CompanionStateHolder.selectedMode = runCatching { AccountMode.valueOf(modeStr) }.getOrDefault(AccountMode.DEMO)
                            CompanionStateHolder.notifyChanged()
                        }
                        "command" -> {
                            onServerCommand?.invoke(json)
                        }
                    }
                } catch (_: Throwable) {
                }
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                CompanionStateHolder.wsConnected = false
                CompanionStateHolder.lastStatusMessage = "Reconectando ao TITAN..."
                CompanionStateHolder.notifyChanged()
                if (shouldReconnect) {
                    mainHandler.postDelayed({ if (shouldReconnect) openSocket() }, 3000L)
                }
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                CompanionStateHolder.wsConnected = false
                CompanionStateHolder.notifyChanged()
                if (shouldReconnect) {
                    mainHandler.postDelayed({ if (shouldReconnect) openSocket() }, 3000L)
                }
            }
        })
    }

    fun sendJson(payload: JSONObject): Boolean {
        return webSocket?.send(payload.toString()) ?: false
    }

    fun sendModeUpdate(mode: AccountMode, confirmed: Boolean) {
        val msg = JSONObject()
            .put("type", "set_mode")
            .put("mode", mode.name)
            .put("confirmed", confirmed)
        sendJson(msg)
    }

    fun sendKillSwitch(reason: String) {
        val msg = JSONObject()
            .put("type", "kill_switch")
            .put("reason", reason)
        sendJson(msg)
    }

    fun sendVoiceCommand(text: String) {
        val msg = JSONObject()
            .put("type", "voice_command")
            .put("device_id", "android-companion")
            .put("text", text)
        sendJson(msg)
    }

    fun sendSnapshot(snapshot: ParsedScreenSnapshot, packageName: String) {
        val textsArr = JSONArray()
        snapshot.visibleTexts.forEach { textsArr.put(it) }
        val buttonsObj = JSONObject()
        snapshot.detectedButtons.forEach { (k, box) ->
            buttonsObj.put(
                k,
                JSONObject()
                    .put("x", box.x)
                    .put("y", box.y)
                    .put("w", box.w)
                    .put("h", box.h)
            )
        }
        val msg = JSONObject()
            .put("type", "snapshot")
            .put("device_id", "android-companion")
            .put("account_mode", snapshot.accountMode.name)
            .put("visible_texts", textsArr)
            .put("active_asset", snapshot.activeAsset ?: "")
            .put("balance_text", snapshot.balanceText ?: "")
            .put("market_closed", snapshot.marketClosed)
            .put("countdown_seconds", snapshot.countdownSeconds ?: JSONObject.NULL)
            .put("visible_errors", JSONArray(snapshot.visibleErrors))
            .put("live_price", snapshot.livePrice ?: JSONObject.NULL)
            .put("live_price_raw", snapshot.livePriceRaw ?: "")
            .put("live_price_y", snapshot.livePriceY ?: JSONObject.NULL)
            .put("detected_buttons", buttonsObj)
            .put("package_name", packageName)
            .put("client_ts_ms", System.currentTimeMillis())
        sendJson(msg)
    }

    fun sendAck(
        commandId: String,
        executed: Boolean,
        status: String,
        latencyMs: Double,
        accountMode: AccountMode,
        postBalanceText: String?,
        detail: String
    ) {
        val msg = JSONObject()
            .put("type", "ack")
            .put("command_id", commandId)
            .put("device_id", "android-companion")
            .put("executed", executed)
            .put("status", status)
            .put("execution_latency_ms", latencyMs)
            .put("account_mode", accountMode.name)
            .put("post_balance_text", postBalanceText ?: "")
            .put("detail", detail)
        sendJson(msg)
    }
}
