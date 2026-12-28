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
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.titan.companion.core.AccountMode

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
    private lateinit var voiceNameText: TextView
    private lateinit var btnDownloadMaleVoice: Button
    private lateinit var btnMode: Button
    private lateinit var orbPreview: JarvisHudView
    private lateinit var connectionCard: LinearLayout

    private var launchPermissionPrompted = false
    private var accessibilityDialogShown = false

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
            setPadding(dp(16), dp(14), dp(16), dp(32))
        }
        val hudRoot = HudBackgroundLayout(this)
        scroll.addView(root)
        hudRoot.addView(scroll)

        root.addView(JarvisHeaderView(this).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(52))
        })

        orbPreview = JarvisHudView(this).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(300))
        }
        root.addView(orbPreview)

        transcriptText = label(14f, "#FFFFFF")
        val transcriptCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(14), dp(12), dp(14), dp(10))
            background = TranscriptHudDrawable(resources.displayMetrics.density)
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.topMargin = dp(8)
            layoutParams = lp
        }
        transcriptCard.addView(transcriptText)
        root.addView(transcriptCard)

        diagnosticText = label(12f, "#52737A")
        root.addView(diagnosticText)

        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(12), 0, dp(6))
        }
        btnOrb = hudButton("◎") {
            CompanionStateHolder.floatingOrbEnabled = !CompanionStateHolder.floatingOrbEnabled
            if (CompanionStateHolder.floatingOrbEnabled) CompanionStateHolder.orbHiddenForSession = false
            prefs.edit().putBoolean("floating_orb_enabled", CompanionStateHolder.floatingOrbEnabled).apply()
            CompanionStateHolder.notifyChanged()
        }
        val btnTalk = hudButton("◉") {
            CompanionStateHolder.awaitingFollowUp = true
            CompanionStateHolder.updateListening(true)
            CompanionStateHolder.lastStatusMessage = "OUVINDO..."
            ensureMicThenListen(pushToTalk = true)
        }
        btnTalk.textSize = 16f
        btnMode = hudButton("◇") {
            if (CompanionStateHolder.selectedMode == AccountMode.REAL) {
                CompanionStateHolder.selectedMode = AccountMode.DEMO
                CompanionStateHolder.lastStatusMessage = "Modo DEMO selecionado"
                CompanionWebSocketClient.sendModeUpdate(AccountMode.DEMO, true)
                CompanionStateHolder.notifyChanged()
            } else {
                confirmSwitchToReal()
            }
        }
        val btnKill = hudButton("⚙") {
            CompanionStateHolder.triggerKillSwitch("Botão Kill-Switch pressionado")
            CompanionWebSocketClient.sendKillSwitch("manual_apk_kill_switch")
        }
        btnKill.setTextColor(Color.parseColor("#FCA5A5"))
        for (b in listOf(btnMode, btnTalk, btnOrb, btnKill)) {
            b.layoutParams = LinearLayout.LayoutParams(0, dp(58), 1f).apply { marginEnd = dp(6) }
            bar.addView(b)
        }
        root.addView(bar)
        root.addView(View(this).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(2)).apply { topMargin = dp(4) }
            setBackgroundColor(Color.parseColor("#00F3FF"))
        })

        btnListen = hudButton("Escuta por Voz ('Jarvis')") {
            CompanionStateHolder.voiceListenEnabled = !CompanionStateHolder.voiceListenEnabled
            prefs.edit().putBoolean("voice_listen_enabled", CompanionStateHolder.voiceListenEnabled).apply()
            if (CompanionStateHolder.voiceListenEnabled) {
                ensureMicThenListen(pushToTalk = false)
            } else {
                stopService(Intent(this, UltronVoiceService::class.java))
                BeepSuppressor.get(this).restoreAll()
                CompanionStateHolder.lastStatusMessage = "Escuta por voz desligada"
            }
            CompanionStateHolder.notifyChanged()
        }
        root.addView(btnListen)

        voiceNameText = label(12f, "#00F3FF")
        root.addView(voiceNameText)
        root.addView(hudButton("Testar voz do Jarvis") {
            val intent = Intent(this, UltronVoiceService::class.java).setAction(UltronVoiceService.ACTION_TEST_VOICE)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(intent) else startService(intent)
        })
        root.addView(hudButton("Trocar voz") {
            val catalog = prefs.getString("jarvis_tts_voice_catalog", "").orEmpty()
                .split('\n').map { it.trim() }.filter { it.isNotEmpty() }
            if (catalog.isEmpty()) {
                CompanionStateHolder.lastStatusMessage = "As vozes instaladas aparecem depois que o Jarvis falar uma vez."
                CompanionStateHolder.notifyChanged()
            } else {
                val current = prefs.getString(com.titan.companion.core.JarvisVoiceSelector.PREF_VOICE, CompanionStateHolder.selectedVoiceName)
                val index = catalog.indexOfFirst { it.equals(current, ignoreCase = true) }
                val next = catalog[if (index < 0) 0 else (index + 1) % catalog.size]
                prefs.edit().putString(com.titan.companion.core.JarvisVoiceSelector.PREF_VOICE, next).apply()
                CompanionStateHolder.selectedVoiceName = next
                CompanionStateHolder.lastStatusMessage = "Voz selecionada: " + next
                CompanionStateHolder.notifyChanged()
            }
        })
        btnDownloadMaleVoice = hudButton("Baixar voz masculina pt-BR (Google)") {
            try {
                startActivity(Intent(android.speech.tts.TextToSpeech.Engine.ACTION_INSTALL_TTS_DATA))
            } catch (_: Throwable) {
                CompanionStateHolder.lastStatusMessage = "Não foi possível abrir a instalação de vozes."
                CompanionStateHolder.notifyChanged()
            }
        }
        root.addView(btnDownloadMaleVoice)

        btnArm = hudButton("Armar Companion (DEMO)") {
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

        statusBadge = label(12f, "#FFFFFF")
        modeStatusText = label(12f, "#00F3FF")
        telemetryText = label(12f, "#52737A")

        val toggleConnection = hudButton("Conexão / PasswordGate") {
            connectionCard.visibility = if (connectionCard.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }
        root.addView(toggleConnection)

        connectionCard = card()
        connectionCard.addView(section("CONEXÃO  ·  PASSWORD GATE"))
        urlInput = EditText(this).apply {
            hint = "URL do TITAN no Railway"
            setText(savedUrl)
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#52737A"))
        }
        passwordInput = EditText(this).apply {
            hint = "Senha do TITAN (salva apenas localmente)"
            setText(savedPass)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#52737A"))
        }
        connectionCard.addView(urlInput)
        connectionCard.addView(passwordInput)
        connectionCard.addView(hudButton("Conectar ao TITAN") {
            val u = urlInput.text.toString().trim()
            val p = passwordInput.text.toString()
            prefs.edit().putString("server_url", u).putString("app_password", p).apply()
            CompanionWebSocketClient.connect(u, p)
        })
        connectionCard.addView(hudButton("Abrir Acessibilidade Android") {
            if (isAccessibilityServiceEnabled()) {
                CompanionStateHolder.lastStatusMessage = "Acessibilidade já está ativa"
                CompanionStateHolder.notifyChanged()
            } else {
                startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
            }
        })
        connectionCard.addView(hudButton("Visão de Tela Completa") {
            if (ScreenCaptureHelper.fullScreenVisionEnabled) {
                ScreenCaptureHelper.fullScreenVisionEnabled = false
                CompanionStateHolder.lastStatusMessage = "Visão de tela completa desativada"
                CompanionStateHolder.notifyChanged()
            } else {
                @Suppress("DEPRECATION")
                startActivityForResult(ScreenCaptureHelper.createConsentIntent(this@MainActivity), 2002)
            }
        })
        connectionCard.addView(statusBadge)
        connectionCard.addView(modeStatusText)
        connectionCard.addView(telemetryText)
        connectionCard.visibility = View.GONE
        root.addView(connectionCard)

        val notice = label(11f, "#52737A")
        notice.text = "Android 14+: se a acessibilidade estiver bloqueada, abra Informações do app > Permitir configurações restritas. O APK só toca se o modo da tela coincidir com DEMO ou REAL selecionado."
        root.addView(notice)

        val settingsContent = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(18), dp(16), dp(28))
            setBackgroundColor(Color.parseColor("#F2030C11"))
        }
        val transcriptCardView = transcriptText.parent as View
        val moving = ArrayList<View>()
        for (i in 0 until root.childCount) {
            val child = root.getChildAt(i)
            if (child !== root.getChildAt(0) && child !== orbPreview && child !== transcriptCardView && child !== bar) {
                moving.add(child)
            }
        }
        for (child in moving) {
            root.removeView(child)
            settingsContent.addView(child)
        }
        val settingsPanel = ScrollView(this).apply {
            visibility = View.GONE
            addView(settingsContent)
            setBackgroundColor(Color.parseColor("#F2000000"))
        }
        hudRoot.addView(settingsPanel, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        btnKill.setOnClickListener {
            settingsPanel.visibility = if (settingsPanel.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }
        btnMode.setOnLongClickListener {
            CompanionStateHolder.triggerKillSwitch("Toque longo no escudo")
            CompanionWebSocketClient.sendKillSwitch("manual_apk_kill_switch")
            true
        }

        setContentView(hudRoot)
        startTaskCleanupWatcher()
        CompanionStateHolder.addListener(stateListener)
        stagger(root)
        refreshUi()
    }

    private fun missingRuntimePermissions(): Array<String> {
        val missing = ArrayList<String>()
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            missing.add(Manifest.permission.RECORD_AUDIO)
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            missing.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        return missing.toTypedArray()
    }

    private fun continuePermissionChain() {
        if (!isAccessibilityServiceEnabled()) {
            if (!accessibilityDialogShown) {
                accessibilityDialogShown = true
                AlertDialog.Builder(this)
                    .setTitle("Ativar leitura de tela e esfera flutuante JARVIS")
                    .setMessage("O TITAN Companion precisa da Acessibilidade para ler o gráfico e exibir a esfera flutuante JARVIS.")
                    .setPositiveButton("OK") { _, _ ->
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    }
                    .setNegativeButton("Agora não", null)
                    .show()
            }
            return
        }
        val missing = missingRuntimePermissions()
        if (missing.isNotEmpty()) {
            if (!launchPermissionPrompted) {
                launchPermissionPrompted = true
                ActivityCompat.requestPermissions(this, missing, 1001)
            }
            return
        }
        UltronVoiceService.startIfAllowed(this)
        CompanionStateHolder.notifyChanged()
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
            val micGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
            if (micGranted) {
                UltronVoiceService.startIfAllowed(this)
            } else {
                CompanionStateHolder.voiceDiagnostic = "Microfone sem permissão. A escuta por voz 'Jarvis' não pode começar."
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
        continuePermissionChain()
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
        btnArm.text = if (CompanionStateHolder.armed) "Desarmar Companion" else "Armar Companion (" + mode.name + ")"
        telemetryText.text = "Tela: " + (snap?.accountMode?.name ?: "AGUARDANDO") + " | Ativo: " + (snap?.activeAsset ?: "--") + " | Banca: " + (snap?.balanceText ?: "--")

        CompanionStateHolder.refreshOrbState()
        orbPreview.setOrbState(CompanionStateHolder.orbState)
        btnOrb.text = if (CompanionStateHolder.floatingOrbEnabled) "◎" else "○"
        btnMode.text = if (mode == AccountMode.REAL) "◆" else "◇"
        btnListen.text = if (CompanionStateHolder.voiceListenEnabled) "Escuta por Voz ('Jarvis'): ON" else "Escuta por Voz ('Jarvis'): OFF"
        val voiceLabel = CompanionStateHolder.selectedVoiceName.ifBlank { "padrão do aparelho" }
        voiceNameText.text = "Voz do Jarvis: " + voiceLabel
        btnDownloadMaleVoice.visibility = if (CompanionStateHolder.maleVoiceInstalled) View.GONE else View.VISIBLE

        val heard = CompanionStateHolder.lastHeardText.ifBlank { "—" }
        val reply = CompanionStateHolder.lastUltronReply.ifBlank { "Sim, senhor. Estou ouvindo." }
        transcriptText.text = "Ouvido: " + heard + "\nJARVIS: " + reply

        val micGranted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val recognizer = SpeechRecognizer.isRecognitionAvailable(this)
        val diag = buildString {
            if (!micGranted) append("Microfone sem permissão. Autorize o microfone para dizer Jarvis.\n")
            if (!recognizer) append("Nenhum serviço de reconhecimento de voz está instalado neste aparelho.\n")
            if (CompanionStateHolder.voiceDiagnostic.isNotBlank()) append(CompanionStateHolder.voiceDiagnostic)
        }.trim()
        diagnosticText.text = diag
        diagnosticText.visibility = if (diag.isBlank()) View.GONE else View.VISIBLE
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
        setTextColor(Color.parseColor("#00F3FF"))
    }

    private fun card(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(14), dp(12), dp(14), dp(12))
        background = GradientDrawable().apply {
            cornerRadius = dp(8).toFloat()
            setColor(Color.parseColor("#CC030C11"))
            setStroke(dp(1).coerceAtLeast(1), Color.parseColor("#00F3FF"))
        }
        val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        lp.topMargin = dp(10)
        layoutParams = lp
    }

    private fun hudButton(text: String, click: () -> Unit): Button {
        return Button(this).apply {
            this.text = text
            setTextColor(Color.parseColor("#00F3FF"))
            background = GradientDrawable().apply {
                cornerRadius = dp(6).toFloat()
                setColor(Color.parseColor("#66030C11"))
                setStroke(dp(1).coerceAtLeast(1), Color.parseColor("#00F3FF"))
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

    private fun stagger(root: LinearLayout) {
        for (i in 0 until root.childCount) {
            val child = root.getChildAt(i)
            child.alpha = 0f
            child.translationY = dp(16).toFloat()
            val anim = AnimatorSet()
            anim.playTogether(
                ObjectAnimator.ofFloat(child, View.ALPHA, 0f, 1f),
                ObjectAnimator.ofFloat(child, View.TRANSLATION_Y, dp(16).toFloat(), 0f)
            )
            anim.startDelay = i * 40L
            anim.duration = 380L
            anim.interpolator = DecelerateInterpolator()
            anim.start()
        }
    }
}
