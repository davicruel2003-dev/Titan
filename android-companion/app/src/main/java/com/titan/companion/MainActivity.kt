package com.titan.companion

import android.Manifest
import android.content.Context
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.titan.companion.core.AccountMode
import android.view.Gravity

class MainActivity : AppCompatActivity() {

    private lateinit var statusBadge: TextView
    private lateinit var telemetryText: TextView
    private lateinit var modeStatusText: TextView
    private lateinit var urlInput: EditText
    private lateinit var passwordInput: EditText
    private lateinit var btnModeDemo: Button
    private lateinit var btnModeReal: Button
    private lateinit var btnArm: Button
    private lateinit var btnOrb: Button
    private lateinit var orbPreview: UltronOrbView
    private lateinit var orbPreviewLabel: TextView

    private val stateListener: () -> Unit = {
        runOnUiThread { refreshUi() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val prefs = getSharedPreferences("titan_companion_prefs", Context.MODE_PRIVATE)
        val savedUrl = prefs.getString("server_url", "https://titan-vision-ai-production.up.railway.app") ?: ""
        val savedPass = prefs.getString("app_password", "") ?: ""

        val scroll = ScrollView(this).apply { setBackgroundColor(Color.parseColor("#0B0F17")) }
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 48, 40, 64)
        }
        scroll.addView(root)

        val title = TextView(this).apply {
            text = "TITAN ANDROID COMPANION"
            textSize = 20f
            setTextColor(Color.parseColor("#F8FAFC"))
        }
        root.addView(title)

        statusBadge = TextView(this).apply {
            textSize = 14f
            setPadding(0, 12, 0, 12)
            setTextColor(Color.parseColor("#38BDF8"))
        }
        root.addView(statusBadge)

        modeStatusText = TextView(this).apply {
            textSize = 14f
            setPadding(0, 8, 0, 16)
            setTextColor(Color.parseColor("#22C55E"))
        }
        root.addView(modeStatusText)

        telemetryText = TextView(this).apply {
            textSize = 13f
            setPadding(0, 0, 0, 20)
            setTextColor(Color.parseColor("#CBD5E1"))
        }
        root.addView(telemetryText)

        urlInput = EditText(this).apply {
            hint = "URL do TITAN no Railway"
            setText(savedUrl)
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
        }
        root.addView(urlInput)

        passwordInput = EditText(this).apply {
            hint = "Senha do TITAN (salva apenas localmente)"
            setText(savedPass)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
        }
        root.addView(passwordInput)

        val btnConnect = Button(this).apply {
            text = "Conectar ao TITAN"
            setOnClickListener {
                val u = urlInput.text.toString().trim()
                val p = passwordInput.text.toString()
                prefs.edit().putString("server_url", u).putString("app_password", p).apply()
                CompanionWebSocketClient.connect(u, p)
            }
        }
        root.addView(btnConnect)

        val btnAccessibility = Button(this).apply {
            text = "Abrir Acessibilidade Android"
            setOnClickListener {
                if (isAccessibilityServiceEnabled()) {
                    CompanionStateHolder.lastStatusMessage = "Acessibilidade já está ativa"
                    CompanionStateHolder.notifyChanged()
                } else {
                    startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                }
            }
        }
        root.addView(btnAccessibility)

        val modeRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        btnModeDemo = Button(this).apply {
            text = "Modo DEMO (Padrão)"
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnClickListener {
                CompanionStateHolder.selectedMode = AccountMode.DEMO
                CompanionStateHolder.lastStatusMessage = "Modo DEMO selecionado"
                CompanionWebSocketClient.sendModeUpdate(AccountMode.DEMO, true)
                CompanionStateHolder.notifyChanged()
            }
        }
        btnModeReal = Button(this).apply {
            text = "Modo REAL"
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnClickListener { confirmSwitchToReal() }
        }
        modeRow.addView(btnModeDemo)
        modeRow.addView(btnModeReal)
        root.addView(modeRow)

        btnArm = Button(this).apply {
            text = "Armar Companion (DEMO)"
            setOnClickListener {
                if (CompanionStateHolder.armed) {
                    CompanionStateHolder.armed = false
                    CompanionStateHolder.lastStatusMessage = "Companion desarmado manualmente"
                } else {
                    CompanionStateHolder.killSwitch = false
                    CompanionStateHolder.armed = true
                    CompanionStateHolder.lastStatusMessage = "Armado em modo ${CompanionStateHolder.selectedMode.name}"
                }
                CompanionStateHolder.notifyChanged()
            }
        }
        root.addView(btnArm)

        val btnVoice = Button(this).apply {
            text = "Ativar / Parar Voz Ultron"
            setOnClickListener { toggleVoiceService() }
        }
        root.addView(btnVoice)

        val btnVision = Button(this).apply {
            text = "Visão de Tela Completa (MediaProjection)"
            setOnClickListener {
                if (ScreenCaptureHelper.fullScreenVisionEnabled) {
                    ScreenCaptureHelper.fullScreenVisionEnabled = false
                    CompanionStateHolder.lastStatusMessage = "Visão de tela completa desativada"
                    CompanionStateHolder.notifyChanged()
                } else {
                    @Suppress("DEPRECATION")
                    startActivityForResult(ScreenCaptureHelper.createConsentIntent(this@MainActivity), 2002)
                }
            }
        }
        root.addView(btnVision)

        CompanionStateHolder.floatingOrbEnabled = prefs.getBoolean("floating_orb_enabled", true)

        orbPreview = UltronOrbView(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                (220 * resources.displayMetrics.density).toInt()
            )
        }
        root.addView(orbPreview)

        orbPreviewLabel = TextView(this).apply {
            textSize = 13f
            gravity = Gravity.CENTER
            setPadding(0, 4, 0, 12)
            setTextColor(Color.parseColor("#67E8F9"))
        }
        root.addView(orbPreviewLabel)

        btnOrb = Button(this).apply {
            setOnClickListener {
                CompanionStateHolder.floatingOrbEnabled = !CompanionStateHolder.floatingOrbEnabled
                if (CompanionStateHolder.floatingOrbEnabled) {
                    CompanionStateHolder.orbHiddenForSession = false
                }
                prefs.edit().putBoolean("floating_orb_enabled", CompanionStateHolder.floatingOrbEnabled).apply()
                CompanionStateHolder.lastStatusMessage = if (CompanionStateHolder.floatingOrbEnabled) {
                    "Botao flutuante ULTRON ligado"
                } else {
                    "Botao flutuante ULTRON desligado"
                }
                CompanionStateHolder.notifyChanged()
            }
        }
        root.addView(btnOrb)

        val btnKill = Button(this).apply {
            text = "PARAR TUDO / KILL-SWITCH"
            setBackgroundColor(Color.parseColor("#DC2626"))
            setTextColor(Color.WHITE)
            setOnClickListener {
                CompanionStateHolder.triggerKillSwitch("Botão Kill-Switch pressionado")
                CompanionWebSocketClient.sendKillSwitch("manual_apk_kill_switch")
            }
        }
        root.addView(btnKill)

        val notice = TextView(this).apply {
            text = "\nAndroid 14+ (Configurações Restritas):\n" +
                "1. Instale o APK normalmente.\n" +
                "2. Abra Configurações > Apps > TITAN Companion > menu (⋮) > Permitir configurações restritas.\n" +
                "3. Volte aqui e toque em 'Abrir Acessibilidade Android' para ativar o serviço.\n" +
                "4. Segurança: o APK só executa toques se o modo detectado na tela (DEMO ou REAL) coincidir exatamente com o modo selecionado acima."
            textSize = 12f
            setTextColor(Color.parseColor("#94A3B8"))
        }
        root.addView(notice)

        setContentView(scroll)
        startTaskCleanupWatcher()
        CompanionStateHolder.addListener(stateListener)
        refreshUi()
    }

    @Deprecated("MediaProjection consent callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode == 2002 && resultCode == RESULT_OK && data != null) {
            ScreenCaptureHelper.fullScreenVisionEnabled = true
            CompanionStateHolder.lastStatusMessage = "Visão de Tela Completa autorizada (sessão atual)"
            CompanionStateHolder.notifyChanged()
        }
    }

    override fun onDestroy() {
        CompanionStateHolder.removeListener(stateListener)
        super.onDestroy()
    }

    private fun confirmSwitchToReal() {
        AlertDialog.Builder(this)
            .setTitle("Confirmar troca para Modo REAL")
            .setMessage("Você está trocando o seletor do TITAN Companion de DEMO para REAL. O aplicativo ainda exigirá que a tela da corretora mostre Conta REAL e o Kill-Switch permanece ativo o tempo todo. Deseja confirmar?")
            .setPositiveButton("Confirmar REAL") { _, _ ->
                CompanionStateHolder.selectedMode = AccountMode.REAL
                CompanionStateHolder.lastStatusMessage = "Modo REAL confirmado pelo usuário"
                CompanionWebSocketClient.sendModeUpdate(AccountMode.REAL, true)
                CompanionStateHolder.notifyChanged()
            }
            .setNegativeButton("Manter DEMO", null)
            .show()
    }

    private fun toggleVoiceService() {
        if (CompanionStateHolder.voiceServiceRunning) {
            stopService(Intent(this, UltronVoiceService::class.java))
            return
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 1001)
            return
        }
        val intent = Intent(this, UltronVoiceService::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            startForegroundService(intent)
        } else {
            startService(intent)
        }
    }

    private fun refreshUi() {
        val mode = CompanionStateHolder.selectedMode
        val snap = CompanionStateHolder.lastSnapshot
        val wsLabel = if (CompanionStateHolder.wsConnected) "ONLINE" else "OFFLINE"
        val lat = CompanionStateHolder.lastLatencyMs?.let { "${it} ms" } ?: "--"

        statusBadge.text = "WebSocket: $wsLabel | Latência: $lat | ${CompanionStateHolder.lastStatusMessage}"
        modeStatusText.text = "Seletor Ativo: ${mode.name} | Armado: ${CompanionStateHolder.armed} | Kill-Switch: ${CompanionStateHolder.killSwitch}"
        modeStatusText.setTextColor(
            when {
                CompanionStateHolder.killSwitch -> Color.parseColor("#EF4444")
                mode == AccountMode.REAL -> Color.parseColor("#F59E0B")
                else -> Color.parseColor("#22C55E")
            }
        )
        btnArm.text = if (CompanionStateHolder.armed) "Desarmar Companion" else "Armar Companion (${mode.name})"
        CompanionStateHolder.refreshOrbState()
        val orb = CompanionStateHolder.orbState
        orbPreview.setOrbState(orb)
        orbPreviewLabel.text = "Orbe ULTRON: " + orb.label
        btnOrb.text = if (CompanionStateHolder.floatingOrbEnabled) {
            "Botão Flutuante ULTRON: ON"
        } else {
            "Botão Flutuante ULTRON: OFF"
        }
        telemetryText.text = "Tela detectada: ${snap?.accountMode?.name ?: "AGUARDANDO"} | Ativo: ${snap?.activeAsset ?: "--"} | Banca: ${snap?.balanceText ?: "--"} | Mercado Fechado: ${snap?.marketClosed ?: false}"
    }

    override fun onResume() {
        super.onResume()
        restoreOrbIfAllowed()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        restoreOrbIfAllowed()
    }

    private fun restoreOrbIfAllowed() {
        val prefs = getSharedPreferences("titan_companion_prefs", Context.MODE_PRIVATE)
        CompanionStateHolder.floatingOrbEnabled = prefs.getBoolean("floating_orb_enabled", true)
        if (CompanionStateHolder.floatingOrbEnabled) {
            CompanionStateHolder.orbHiddenForSession = false
            CompanionStateHolder.notifyChanged()
        }
    }

    private fun startTaskCleanupWatcher() {
        try {
            startService(Intent(this, CompanionTaskCleanupService::class.java))
        } catch (_: Throwable) {
        }
    }

    private fun isAccessibilityServiceEnabled(): Boolean {
        if (CompanionStateHolder.accessibilityConnected) return true
        val enabled = Settings.Secure.getString(contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) ?: return false
        val expected = ComponentName(this, TitanAccessibilityService::class.java)
        return enabled.split(':').any { entry ->
            val component = ComponentName.unflattenFromString(entry)
            component == expected || entry.contains("TitanAccessibilityService")
        }
    }
}
