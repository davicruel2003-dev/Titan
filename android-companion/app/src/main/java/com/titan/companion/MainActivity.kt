package com.titan.companion

import android.Manifest
import android.animation.AnimatorSet
import android.animation.ObjectAnimator
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.speech.SpeechRecognizer
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.animation.DecelerateInterpolator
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
import com.titan.companion.core.OrbState

class MainActivity : AppCompatActivity() {

    private lateinit var statusBadge: TextView
    private lateinit var telemetryText: TextView
    private lateinit var modeStatusText: TextView
    private lateinit var transcriptText: TextView
    private lateinit var diagnosticText: TextView
    private lateinit var urlInput: EditText
    private lateinit var passwordInput: EditText
    private lateinit var btnArm: Button
    private lateinit var btnOrb: Button
    private lateinit var btnListen: Button
    private lateinit var orbPreview: UltronOrbView
    private lateinit var orbPreviewLabel: TextView
    private lateinit var waveform: UltronWaveformView
    private lateinit var dotWs: View
    private lateinit var dotA11y: View
    private lateinit var dotMic: View
    private lateinit var dotOrb: View

    private val stateListener: () -> Unit = {
        runOnUiThread { refreshUi() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val prefs = getSharedPreferences("titan_companion_prefs", Context.MODE_PRIVATE)
        val savedUrl = prefs.getString("server_url", "https://titan-vision-ai-production.up.railway.app") ?: ""
        val savedPass = prefs.getString("app_password", "") ?: ""
        CompanionStateHolder.floatingOrbEnabled = prefs.getBoolean("floating_orb_enabled", true)
        CompanionStateHolder.voiceListenEnabled = prefs.getBoolean("voice_listen_enabled", true)

        val scroll = ScrollView(this)
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(22), dp(18), dp(36))
        }
        val background = HudBackgroundLayout(this)
        scroll.addView(root)
        background.addView(scroll)

        val title = TextView(this).apply {
            text = "TITAN  ·  ULTRON"
            textSize = 13f
            letterSpacing = 0.18f
            gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#7DD3FC"))
        }
        root.addView(title)

        orbPreview = UltronOrbView(this).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(230))
        }
        root.addView(orbPreview)

        orbPreviewLabel = TextView(this).apply {
            textSize = 15f
            gravity = Gravity.CENTER
            setPadding(0, dp(2), 0, dp(6))
            setTextColor(Color.parseColor("#E6FFFF"))
        }
        root.addView(orbPreviewLabel)

        waveform = UltronWaveformView(this).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(36))
        }
        root.addView(waveform)

        val chips = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setPadding(0, dp(8), 0, dp(8))
        }
        dotWs = statusDot()
        dotA11y = statusDot()
        dotMic = statusDot()
        dotOrb = statusDot()
        chips.addView(chip("WebSocket", dotWs))
        chips.addView(chip("Acesso", dotA11y))
        chips.addView(chip("Escuta", dotMic))
        chips.addView(chip("Esfera", dotOrb))
        root.addView(chips)

        statusBadge = label(13f, "#BAE6FD")
        modeStatusText = label(13f, "#86EFAC")
        telemetryText = label(12f, "#CBD5E1")
        root.addView(card().also {
            it.addView(statusBadge)
            it.addView(modeStatusText)
            it.addView(telemetryText)
        })

        transcriptText = label(13f, "#E2E8F0")
        root.addView(card().also {
            it.addView(section("TRANSCRIÇÃO AO VIVO"))
            it.addView(transcriptText)
        })

        diagnosticText = label(12f, "#FDE68A")
        root.addView(diagnosticText)

        val btnTalk = glowButton("Falar com ULTRON", "#083344") {
            CompanionStateHolder.awaitingFollowUp = true
            CompanionStateHolder.updateListening(true)
            CompanionStateHolder.lastStatusMessage = "OUVINDO..."
            ensureMicThenListen(pushToTalk = true)
        }
        root.addView(btnTalk)

        val modeRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val btnModeDemo = glowButton("DEMO", "#052E1A") {
            CompanionStateHolder.selectedMode = AccountMode.DEMO
            CompanionStateHolder.lastStatusMessage = "Modo DEMO selecionado"
            CompanionWebSocketClient.sendModeUpdate(AccountMode.DEMO, true)
            CompanionStateHolder.notifyChanged()
        }
        val btnModeReal = glowButton("REAL", "#3B2206") { confirmSwitchToReal() }
        btnModeDemo.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        btnModeReal.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        modeRow.addView(btnModeDemo)
        modeRow.addView(btnModeReal)
        root.addView(modeRow)

        btnOrb = glowButton("Botão Flutuante ULTRON", "#0B1B33") {
            CompanionStateHolder.floatingOrbEnabled = !CompanionStateHolder.floatingOrbEnabled
            if (CompanionStateHolder.floatingOrbEnabled) CompanionStateHolder.orbHiddenForSession = false
            prefs.edit().putBoolean("floating_orb_enabled", CompanionStateHolder.floatingOrbEnabled).apply()
            CompanionStateHolder.notifyChanged()
        }
        root.addView(btnOrb)

        btnListen = glowButton("Escuta por Voz ('Ultron')", "#0B1B33") {
            CompanionStateHolder.voiceListenEnabled = !CompanionStateHolder.voiceListenEnabled
            prefs.edit().putBoolean("voice_listen_enabled", CompanionStateHolder.voiceListenEnabled).apply()
            if (CompanionStateHolder.voiceListenEnabled) {
                ensureMicThenListen(pushToTalk = false)
            } else {
                stopService(Intent(this, UltronVoiceService::class.java))
                CompanionStateHolder.lastStatusMessage = "Escuta por voz desligada"
            }
            CompanionStateHolder.notifyChanged()
        }
        root.addView(btnListen)

        btnArm = glowButton("Armar Companion (DEMO)", "#0B1B33") {
            if (CompanionStateHolder.armed) {
                CompanionStateHolder.armed = false
                CompanionStateHolder.lastStatusMessage = "Companion desarmado manualmente"
            } else {
                CompanionStateHolder.killSwitch = false
                CompanionStateHolder.armed = true
                CompanionStateHolder.lastStatusMessage = "Armado em modo " + CompanionStateHolder.selectedMode.name
            }
            CompanionStateHolder.notifyChanged()
        }
        root.addView(btnArm)

        val connection = card()
        connection.addView(section("CONEXÃO  ·  PASSWORD GATE"))
        urlInput = EditText(this).apply {
            hint = "URL do TITAN no Railway"
            setText(savedUrl)
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#64748B"))
        }
        passwordInput = EditText(this).apply {
            hint = "Senha do TITAN (salva apenas localmente)"
            setText(savedPass)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#64748B"))
        }
        connection.addView(urlInput)
        connection.addView(passwordInput)
        connection.addView(glowButton("Conectar ao TITAN", "#0E3A4D") {
            val u = urlInput.text.toString().trim()
            val p = passwordInput.text.toString()
            prefs.edit().putString("server_url", u).putString("app_password", p).apply()
            CompanionWebSocketClient.connect(u, p)
        })
        connection.addView(glowButton("Abrir Acessibilidade Android", "#0E3A4D") {
            if (isAccessibilityServiceEnabled()) {
                CompanionStateHolder.lastStatusMessage = "Acessibilidade já está ativa"
                CompanionStateHolder.notifyChanged()
            } else {
                startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            }
        })
        connection.addView(glowButton("Visão de Tela Completa", "#0E3A4D") {
            if (ScreenCaptureHelper.fullScreenVisionEnabled) {
                ScreenCaptureHelper.fullScreenVisionEnabled = false
                CompanionStateHolder.lastStatusMessage = "Visão de tela completa desativada"
                CompanionStateHolder.notifyChanged()
            } else {
                @Suppress("DEPRECATION")
                startActivityForResult(ScreenCaptureHelper.createConsentIntent(this@MainActivity), 2002)
            }
        })
        root.addView(connection)

        val btnKill = glowButton("PARAR TUDO / KILL-SWITCH", "#7F1D1D") {
            CompanionStateHolder.triggerKillSwitch("Botão Kill-Switch pressionado")
            CompanionWebSocketClient.sendKillSwitch("manual_apk_kill_switch")
        }
        btnKill.setTextColor(Color.WHITE)
        root.addView(btnKill)
        pulse(btnKill)

        val notice = label(11f, "#94A3B8")
        notice.text = "Android 14+: se a acessibilidade estiver bloqueada, abra Informações do app > Permitir configurações restritas. O APK só toca se o modo da tela coincidir com DEMO ou REAL selecionado."
        root.addView(notice)

        setContentView(background)
        startTaskCleanupWatcher()
        CompanionStateHolder.addListener(stateListener)
        stagger(root)
        refreshUi()
        maybeRequestMicOnce()
    }

    private fun maybeRequestMicOnce() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            UltronVoiceService.startIfAllowed(this)
            return
        }
        val prefs = getSharedPreferences("titan_companion_prefs", Context.MODE_PRIVATE)
        if (!prefs.getBoolean("mic_prompted", false)) {
            prefs.edit().putBoolean("mic_prompted", true).apply()
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 1001)
        }
    }

    private fun ensureMicThenListen(pushToTalk: Boolean) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this, arrayOf(Manifest.permission.RECORD_AUDIO), 1001)
            return
        }
        if (pushToTalk) {
            val intent = Intent(this, UltronVoiceService::class.java).setAction(UltronVoiceService.ACTION_PUSH_TO_TALK)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(intent) else startService(intent)
        } else {
            UltronVoiceService.startIfAllowed(this)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == 1001) {
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) {
                UltronVoiceService.startIfAllowed(this)
            } else {
                CompanionStateHolder.voiceDiagnostic = "Microfone sem permissão. A escuta por voz 'Ultron' não pode começar."
                CompanionStateHolder.notifyChanged()
            }
        }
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

    override fun onResume() {
        super.onResume()
        restoreOrbIfAllowed()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            UltronVoiceService.startIfAllowed(this)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        restoreOrbIfAllowed()
    }

    override fun onDestroy() {
        CompanionStateHolder.removeListener(stateListener)
        super.onDestroy()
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

    private fun refreshUi() {
        val mode = CompanionStateHolder.selectedMode
        val snap = CompanionStateHolder.lastSnapshot
        val wsLabel = if (CompanionStateHolder.wsConnected) "ONLINE" else "OFFLINE"
        val lat = CompanionStateHolder.lastLatencyMs?.let { it.toString() + " ms" } ?: "--"
        statusBadge.text = "WebSocket: " + wsLabel + " | Latência: " + lat + " | " + CompanionStateHolder.lastStatusMessage
        modeStatusText.text = "Seletor: " + mode.name + " | Armado: " + CompanionStateHolder.armed + " | Kill-Switch: " + CompanionStateHolder.killSwitch
        modeStatusText.setTextColor(
            when {
                CompanionStateHolder.killSwitch -> Color.parseColor("#EF4444")
                mode == AccountMode.REAL -> Color.parseColor("#F59E0B")
                else -> Color.parseColor("#22C55E")
            }
        )
        btnArm.text = if (CompanionStateHolder.armed) "Desarmar Companion" else "Armar Companion (" + mode.name + ")"
        telemetryText.text = "Tela: " + (snap?.accountMode?.name ?: "AGUARDANDO") + " | Ativo: " + (snap?.activeAsset ?: "--") + " | Banca: " + (snap?.balanceText ?: "--")

        CompanionStateHolder.refreshOrbState()
        val orb = CompanionStateHolder.orbState
        orbPreview.setOrbState(orb)
        val hero = when {
            CompanionStateHolder.wsConnected && orb == OrbState.IDLE -> "CONECTADO"
            else -> orb.label
        }
        orbPreviewLabel.text = hero
        waveform.setEnergy(
            when (orb) {
                OrbState.SPEAKING -> 1f
                OrbState.LISTENING -> 0.85f
                OrbState.MONITORING -> 0.45f
                else -> 0.18f
            }
        )
        btnOrb.text = if (CompanionStateHolder.floatingOrbEnabled) "Botão Flutuante ULTRON: ON" else "Botão Flutuante ULTRON: OFF"
        btnListen.text = if (CompanionStateHolder.voiceListenEnabled) "Escuta por Voz ('Ultron'): ON" else "Escuta por Voz ('Ultron'): OFF"

        val heard = CompanionStateHolder.lastHeardText.ifBlank { "—" }
        val reply = CompanionStateHolder.lastUltronReply.ifBlank { "—" }
        transcriptText.text = "Ouvido: " + heard + "\nULTRON: " + reply

        val micGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val recognizer = SpeechRecognizer.isRecognitionAvailable(this)
        val diag = buildString {
            if (!micGranted) append("Microfone sem permissão. Autorize o microfone para dizer Ultron.\n")
            if (!recognizer) append("Nenhum serviço de reconhecimento de voz está instalado neste aparelho.\n")
            if (CompanionStateHolder.voiceDiagnostic.isNotBlank()) append(CompanionStateHolder.voiceDiagnostic)
        }.trim()
        diagnosticText.text = diag
        diagnosticText.visibility = if (diag.isBlank()) View.GONE else View.VISIBLE

        paintDot(dotWs, CompanionStateHolder.wsConnected)
        paintDot(dotA11y, isAccessibilityServiceEnabled())
        paintDot(dotMic, micGranted && CompanionStateHolder.voiceListenEnabled && CompanionStateHolder.voiceServiceRunning)
        paintDot(dotOrb, CompanionStateHolder.floatingOrbEnabled && !CompanionStateHolder.orbHiddenForSession)
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun label(size: Float, color: String): TextView = TextView(this).apply {
        textSize = size
        setTextColor(Color.parseColor(color))
        setPadding(0, dp(3), 0, dp(3))
    }

    private fun section(text: String): TextView = TextView(this).apply {
        this.text = text
        textSize = 11f
        letterSpacing = 0.12f
        setTextColor(Color.parseColor("#67E8F9"))
    }

    private fun card(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(14), dp(12), dp(14), dp(12))
        background = GradientDrawable().apply {
            cornerRadius = dp(18).toFloat()
            setColor(Color.parseColor("#CC101B33"))
            setStroke(dp(1).coerceAtLeast(1), Color.parseColor("#5500E5FF"))
        }
        val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        lp.topMargin = dp(10)
        layoutParams = lp
    }

    private fun glowButton(text: String, fill: String, click: () -> Unit): Button {
        return Button(this).apply {
            this.text = text
            setTextColor(Color.parseColor("#E6FFFF"))
            background = GradientDrawable().apply {
                cornerRadius = dp(16).toFloat()
                setColor(Color.parseColor(fill))
                setStroke(dp(1).coerceAtLeast(1), Color.parseColor("#6600FFFF"))
            }
            setOnClickListener { click() }
            setOnTouchListener { v, event ->
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> v.animate().scaleX(0.96f).scaleY(0.96f).setDuration(80).start()
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> v.animate().scaleX(1f).scaleY(1f).setDuration(120).start()
                }
                false
            }
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.topMargin = dp(8)
            layoutParams = lp
        }
    }

    private fun statusDot(): View = View(this).apply {
        val size = dp(9)
        layoutParams = LinearLayout.LayoutParams(size, size).apply { marginEnd = dp(4) }
        background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(Color.parseColor("#334155"))
        }
    }

    private fun chip(text: String, dot: View): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(8), dp(4), dp(8), dp(4))
        addView(dot)
        addView(TextView(this@MainActivity).apply {
            this.text = text
            textSize = 11f
            setTextColor(Color.parseColor("#CBD5E1"))
        })
    }

    private fun paintDot(dot: View, on: Boolean) {
        val drawable = dot.background as? GradientDrawable ?: return
        drawable.setColor(Color.parseColor(if (on) "#22D3EE" else "#475569"))
        if (on) {
            dot.animate().alpha(0.45f).scaleX(1.25f).scaleY(1.25f).setDuration(700).withEndAction {
                dot.animate().alpha(1f).scaleX(1f).scaleY(1f).setDuration(700).start()
            }.start()
        } else {
            dot.alpha = 1f
        }
    }

    private fun pulse(view: View) {
        view.animate().alpha(0.72f).setDuration(900).withEndAction {
            view.animate().alpha(1f).setDuration(900).withEndAction { pulse(view) }.start()
        }.start()
    }

    private fun stagger(root: LinearLayout) {
        for (i in 0 until root.childCount) {
            val child = root.getChildAt(i)
            child.alpha = 0f
            child.translationY = dp(18).toFloat()
            val anim = AnimatorSet()
            anim.playTogether(
                ObjectAnimator.ofFloat(child, View.ALPHA, 0f, 1f),
                ObjectAnimator.ofFloat(child, View.TRANSLATION_Y, dp(18).toFloat(), 0f)
            )
            anim.startDelay = i * 45L
            anim.duration = 420L
            anim.interpolator = DecelerateInterpolator()
            anim.start()
        }
    }
}
