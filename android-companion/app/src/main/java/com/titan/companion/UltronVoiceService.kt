package com.titan.companion

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.titan.companion.core.AccountMode
import com.titan.companion.core.JarvisConversationGate
import com.titan.companion.core.JarvisLocalResponder
import com.titan.companion.core.OrbAudioLevel
import com.titan.companion.core.UltronVoiceProfile
import com.titan.companion.core.UltronWakeWord
import com.titan.companion.core.VoiceCommandParser
import com.titan.companion.core.VoiceIntent
import com.titan.companion.core.WakeRoute
import java.util.Locale
import kotlin.math.min

class UltronVoiceService : Service(), TextToSpeech.OnInitListener {

    private var speechRecognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady: Boolean = false
    private val handler = Handler(Looper.getMainLooper())
    @Volatile private var active: Boolean = false
    @Volatile private var ttsSpeaking: Boolean = false
    private var backoffStep: Int = 0
    private var listenGeneration: Int = 0
    @Volatile private var pcmAudioSeen: Boolean = false
    private var syllableDrop: Runnable? = null
    private var beepSuppressor: BeepSuppressor? = null
    private var followUpClear: Runnable? = null
    private var partialWakeHandled = false
    private var activeConversationMode = false

    // PROPOSTA GB-157 (não compilada): barge-in, época de resposta e preferência de interrupção.
    private var bargeInMonitor: BargeInMonitor? = null
    private var replyEpoch: Int = 0
    private var bargeInRearm: Runnable? = null

    companion object {
        private const val CHANNEL_ID = "titan_ultron_voice_channel"
        private const val NOTIFICATION_ID = 14801
        const val ACTION_PUSH_TO_TALK = "com.titan.companion.PUSH_TO_TALK"
        const val PREFS = "titan_companion_prefs"
        const val KEY_LISTEN = "voice_listen_enabled"
        const val ACTION_TEST_VOICE = "com.titan.companion.TEST_VOICE"
        const val TEST_PHRASE = "Bom dia, senhor. Sistemas TITAN operacionais e prontos."
        /** Preferência (SharedPreferences) para ligar/desligar a interrupção por voz. Padrão: ligada. */
        const val KEY_BARGE_IN = "jarvis_barge_in_enabled"

        fun hasMicPermission(context: Context): Boolean {
            return ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        }

        fun startIfAllowed(context: Context) {
            val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val enabled = prefs.getBoolean(KEY_LISTEN, true)
            CompanionStateHolder.voiceListenEnabled = enabled
            if (!enabled) return
            if (!hasMicPermission(context)) {
                CompanionStateHolder.voiceDiagnostic = "Microfone sem permissão. Autorize RECORD_AUDIO no TITAN Companion."
                CompanionStateHolder.notifyChanged()
                return
            }
            if (!SpeechRecognizer.isRecognitionAvailable(context)) {
                CompanionStateHolder.voiceDiagnostic = "Nenhum serviço de reconhecimento de voz está disponível neste aparelho."
                CompanionStateHolder.notifyChanged()
                return
            }
            try {
                val intent = Intent(context, UltronVoiceService::class.java)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            } catch (_: Throwable) {
                CompanionStateHolder.voiceDiagnostic = "Não foi possível iniciar a escuta de voz."
                CompanionStateHolder.notifyChanged()
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        beepSuppressor = BeepSuppressor.get(this)
        tts = createTts()
    }

    override fun onInit(status: Int) {
        val engine = tts ?: return
        if (status != TextToSpeech.SUCCESS) {
            ttsReady = false
            CompanionStateHolder.voiceDiagnostic = "Síntese de voz indisponível neste aparelho."
            CompanionStateHolder.notifyChanged()
            return
        }
        val locale = Locale("pt", "BR")
        val result = engine.setLanguage(locale)
        ttsReady = result != TextToSpeech.LANG_MISSING_DATA && result != TextToSpeech.LANG_NOT_SUPPORTED
        applySelectedVoice(engine)
        engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {
                handler.post {
                    ttsSpeaking = true
                    pcmAudioSeen = false
                    stopRecognizer()
                    CompanionStateHolder.updateSpeaking(true)
                    startBargeInMonitor()
                }
            }

            override fun onDone(utteranceId: String?) {
                handler.post { finishSpeaking() }
            }

            override fun onStop(utteranceId: String?, interrupted: Boolean) {
                handler.post { finishSpeaking() }
            }

            override fun onRangeStart(utteranceId: String?, start: Int, end: Int, frame: Int) {
                handler.post { onSpokenRange(start, end) }
            }

            override fun onAudioAvailable(utteranceId: String?, audio: ByteArray?) {
                val level = OrbAudioLevel.pcmRmsLevel(audio)
                handler.post {
                    if (!ttsSpeaking) return@post
                    pcmAudioSeen = true
                    CompanionStateHolder.updateAudioLevel(level)
                }
            }

            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) {
                handler.post { finishSpeaking() }
            }
        })
    }

    private fun createTts(): TextToSpeech {
        val googleInstalled = try {
            packageManager.getPackageInfo("com.google.android.tts", 0)
            true
        } catch (_: Throwable) {
            false
        }
        return if (googleInstalled) {
            TextToSpeech(this, this, "com.google.android.tts")
        } else {
            TextToSpeech(this, this)
        }
    }

    private fun applySelectedVoice(engine: TextToSpeech) {
        val voices = try { engine.voices } catch (_: Throwable) { null }
        val candidates = voices?.map { voice ->
            com.titan.companion.core.VoiceCandidate(
                name = voice.name ?: "",
                language = voice.locale?.language ?: "",
                country = voice.locale?.country ?: "",
                networkRequired = voice.isNetworkConnectionRequired
            )
        } ?: emptyList()
        val preferred = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(com.titan.companion.core.JarvisVoiceSelector.PREF_VOICE, null)
        val choice = com.titan.companion.core.JarvisVoiceSelector.pickBestMalePtBrVoice(candidates, preferred)
        val match = voices?.firstOrNull { it.name == choice.name }
        if (match != null) {
            try { engine.voice = match } catch (_: Throwable) {}
        } else {
            try { engine.language = Locale("pt", "BR") } catch (_: Throwable) {}
        }
        engine.setPitch(choice.pitch)
        engine.setSpeechRate(choice.speechRate)
        CompanionStateHolder.maleVoiceInstalled = choice.maleVoiceInstalled
        CompanionStateHolder.selectedVoiceName = choice.name ?: ""
        val catalog = com.titan.companion.core.JarvisVoiceSelector.portugueseVoices(candidates).joinToString("\n") { it.name }
        getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString("jarvis_tts_voice_catalog", catalog).apply()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val testOnly = intent?.action == ACTION_TEST_VOICE && !hasMicPermission(this)
        if (!hasMicPermission(this) && !testOnly) {
            CompanionStateHolder.voiceDiagnostic = "Microfone sem permissão. Autorize o microfone no TITAN Companion."
            CompanionStateHolder.notifyChanged()
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            startForeground(NOTIFICATION_ID, buildNotification())
        } catch (_: Throwable) {
            CompanionStateHolder.voiceDiagnostic = "O Android bloqueou o serviço de microfone em primeiro plano."
            CompanionStateHolder.notifyChanged()
            stopSelf()
            return START_NOT_STICKY
        }
        active = true
        CompanionStateHolder.voiceServiceRunning = true
        CompanionStateHolder.voiceDiagnostic = "Escuta por voz ativa. Diga Jarvis."
        CompanionStateHolder.lastStatusMessage = "Escuta por voz ativa. Diga Jarvis."
        if (intent?.action == ACTION_TEST_VOICE) {
            speak(TEST_PHRASE)
        }
        if (intent?.action == ACTION_PUSH_TO_TALK) {
            enterConversation()
            CompanionStateHolder.lastStatusMessage = "OUVINDO..."
        }
        CompanionStateHolder.notifyChanged()
        val listenEnabled = getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_LISTEN, true)
        if (!testOnly && listenEnabled) {
            handler.post { startListening() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        active = false
        CompanionStateHolder.voiceServiceRunning = false
        CompanionStateHolder.listening = false
        CompanionStateHolder.updateAudioLevel(0f)
        CompanionStateHolder.updateSpeaking(false)
        handler.removeCallbacksAndMessages(null)
        replyEpoch += 1
        stopBargeInMonitor()
        stopRecognizer()
        tts?.stop()
        tts?.shutdown()
        tts = null
        beepSuppressor?.restoreAll()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Ultron Voz (TITAN Companion)",
                NotificationManager.IMPORTANCE_LOW
            )
            val nm = getSystemService(NotificationManager::class.java)
            nm?.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("TITAN Companion — Voz Jarvis")
            .setContentText("Escuta mãos-livres: diga Jarvis")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .build()
    }

    private fun onSpokenRange(start: Int, end: Int) {
        if (!ttsSpeaking || pcmAudioSeen) return
        val span = (end - start).coerceAtLeast(1)
        val level = (0.42f + 0.08f * (span % 5)).coerceIn(0.35f, 0.92f)
        CompanionStateHolder.updateAudioLevel(level)
        syllableDrop?.let { handler.removeCallbacks(it) }
        val drop = Runnable {
            if (ttsSpeaking && !pcmAudioSeen) CompanionStateHolder.updateAudioLevel(0f)
        }
        syllableDrop = drop
        val holdMs = (90L + span * 28L).coerceIn(110L, 260L)
        handler.postDelayed(drop, holdMs)
    }

    private fun finishSpeaking() {
        stopBargeInMonitor()
        ttsSpeaking = false
        syllableDrop?.let { handler.removeCallbacks(it) }
        syllableDrop = null
        pcmAudioSeen = false
        CompanionStateHolder.updateAudioLevel(0f)
        CompanionStateHolder.updateSpeaking(false)
        if (activeConversationMode) {
            // Mantém a conversa aberta: a próxima frase do Jeff é aceita sem repetir "Jarvis".
            CompanionStateHolder.awaitingFollowUp = true
            scheduleConversationExpiry()
        } else {
            CompanionStateHolder.updateAudioLevel(0f)
        }
        if (active) {
            handler.postDelayed({ startListening() }, 350L)
        }
    }

    private fun speak(text: String) {
        val engine = tts
        CompanionStateHolder.lastUltronReply = text
        if (engine == null || !ttsReady) {
            CompanionStateHolder.voiceDiagnostic = "Não consegui falar: síntese de voz indisponível."
            CompanionStateHolder.notifyChanged()
            return
        }
        stopRecognizer()
        stopBargeInMonitor()
        beepSuppressor?.restoreAll()
        ttsSpeaking = true
        applySelectedVoice(engine)
        CompanionStateHolder.updateSpeaking(true)
        val spoken = engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, "ultron-" + System.currentTimeMillis())
        if (spoken != TextToSpeech.SUCCESS) {
            finishSpeaking()
        }
    }

    private fun stopRecognizer() {
        listenGeneration += 1
        beepSuppressor?.muteForBeep()
        try {
            speechRecognizer?.cancel()
        } catch (_: Throwable) {
        }
        try {
            speechRecognizer?.destroy()
        } catch (_: Throwable) {
        }
        speechRecognizer = null
    }

    private fun scheduleRestart(error: Int?) {
        if (!active || ttsSpeaking) return
        val delay = if (error == null) {
            600L
        } else {
            backoffStep = (backoffStep + 1).coerceAtMost(4)
            min(8000L, 700L * (1L shl backoffStep))
        }
        val gen = listenGeneration
        handler.postDelayed({
            if (active && !ttsSpeaking && gen == listenGeneration) startListening()
        }, delay)
    }

    private fun startListening() {
        if (!active || ttsSpeaking) return
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            CompanionStateHolder.voiceDiagnostic = "Nenhum serviço de reconhecimento de voz está disponível neste aparelho."
            CompanionStateHolder.notifyChanged()
            return
        }
        stopRecognizer()
        val gen = listenGeneration
        speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
            setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    // PROPOSTA: o bipe de início pode tocar alguns ms depois de onReadyForSpeech
                    // em alguns aparelhos/versões do app Google; 650 ms dá margem maior.
                    handler.postDelayed({
                        if (!ttsSpeaking) beepSuppressor?.restoreAll()
                    }, 650L)
                }
                override fun onBeginningOfSpeech() {
                    if (CompanionStateHolder.awaitingFollowUp) {
                        CompanionStateHolder.updateListening(true)
                    }
                }
                override fun onRmsChanged(rmsdB: Float) {
                    if (ttsSpeaking) return
                    if (!JarvisConversationGate.drivesMicLevel(activeConversationMode, ttsSpeaking)) {
                        CompanionStateHolder.updateAudioLevel(0f)
                        return
                    }
                    CompanionStateHolder.updateAudioLevel(OrbAudioLevel.normalizeMicRms(rmsdB))
                }
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {
                    if (!ttsSpeaking) {
                        CompanionStateHolder.updateAudioLevel(0f)
                        beepSuppressor?.muteForBeep()
                    }
                }
                override fun onEvent(eventType: Int, params: Bundle?) {}

                override fun onPartialResults(partialResults: Bundle?) {
                    val matches = partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    val spoken = matches?.firstOrNull().orEmpty()
                    if (spoken.isNotBlank() && JarvisConversationGate.acceptsUtterance(spoken, activeConversationMode)) {
                        CompanionStateHolder.lastHeardText = spoken
                        if (UltronWakeWord.containsWakeWord(spoken)) {
                            CompanionStateHolder.listening = true
                        }
                        CompanionStateHolder.notifyChanged()
                        // PROPOSTA: não responder em resultado parcial. Um parcial "Jarvis"
                        // pode ser só o começo de "Jarvis, que horas são?"; responder ali
                        // fazia o Jarvis falar por cima da pergunta. A saudação sai no
                        // resultado final (onResults), quando a frase inteira é conhecida.

                    }
                }

                override fun onError(error: Int) {
                    if (gen != listenGeneration) return
                    if (active && !ttsSpeaking) scheduleRestart(error)
                }

                override fun onResults(results: Bundle?) {
                    if (gen != listenGeneration) return
                    val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    val spoken = matches?.firstOrNull().orEmpty()
                    val alreadyAcknowledged = partialWakeHandled
                    partialWakeHandled = false
                    if (spoken.isNotBlank() && JarvisConversationGate.acceptsUtterance(spoken, activeConversationMode)) {
                        backoffStep = 0
                        handleSpokenText(spoken, alreadyAcknowledged)
                    } else if (!activeConversationMode) {
                        CompanionStateHolder.updateAudioLevel(0f)
                        CompanionStateHolder.listening = false
                    }
                    if (active && !ttsSpeaking) scheduleRestart(null)
                }
            })
        }

        val recognizerIntent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, false)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 2500L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 2000L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS, 3000L)
        }
        beepSuppressor?.muteForBeep()
        try {
            speechRecognizer?.startListening(recognizerIntent)
        } catch (_: Throwable) {
            scheduleRestart(SpeechRecognizer.ERROR_CLIENT)
        }
    }


    private fun enterConversation() {
        activeConversationMode = true
        CompanionStateHolder.awaitingFollowUp = true
        CompanionStateHolder.updateListening(true)
    }

    private fun leaveConversation() {
        activeConversationMode = false
        CompanionStateHolder.awaitingFollowUp = false
        CompanionStateHolder.listening = false
        CompanionStateHolder.updateAudioLevel(0f)
        followUpClear?.let { handler.removeCallbacks(it) }
        followUpClear = null
    }

    private fun scheduleConversationExpiry() {
        followUpClear?.let { handler.removeCallbacks(it) }
        val clear = Runnable {
            if (!ttsSpeaking) leaveConversation()
        }
        followUpClear = clear
        handler.postDelayed(clear, JarvisConversationGate.FOLLOW_UP_WINDOW_MS)
    }

    private fun acknowledgeWake() {
        enterConversation()
        CompanionStateHolder.lastStatusMessage = "OUVINDO..."
        CompanionStateHolder.notifyChanged()
        speak(JarvisLocalResponder.WAKE_REPLY)
    }

    private fun bargeInEnabled(): Boolean {
        return getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_BARGE_IN, true)
    }

    private fun startBargeInMonitor() {
        if (!active || !ttsSpeaking || !bargeInEnabled()) return
        if (!hasMicPermission(this)) return
        if (!getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_LISTEN, true)) return
        val monitor = bargeInMonitor ?: BargeInMonitor { onBargeIn() }.also { bargeInMonitor = it }
        monitor.start()
    }

    private fun stopBargeInMonitor() {
        bargeInMonitor?.stop()
    }

    /** Jeff começou a falar enquanto o Jarvis falava: corta a fala e volta a ouvir. */
    private fun onBargeIn() {
        if (!ttsSpeaking) return
        replyEpoch += 1 // descarta resposta de rede que chegar depois da interrupção
        stopBargeInMonitor()
        try {
            tts?.stop()
        } catch (_: Throwable) {
        }
        ttsSpeaking = false
        CompanionStateHolder.updateSpeaking(false)
        CompanionStateHolder.updateAudioLevel(0f)
        if (activeConversationMode) {
            CompanionStateHolder.awaitingFollowUp = true
            CompanionStateHolder.updateListening(true)
        }
        CompanionStateHolder.lastStatusMessage = "OUVINDO..."
        CompanionStateHolder.notifyChanged()
        // Pequena espera para o AudioRecord liberar o microfone antes do SpeechRecognizer.
        bargeInRearm?.let { handler.removeCallbacks(it) }
        val rearm = Runnable { if (active && !ttsSpeaking) startListening() }
        bargeInRearm = rearm
        handler.postDelayed(rearm, 250L)
    }

    private fun handleSpokenText(spoken: String, alreadyAcknowledged: Boolean = false) {
        if (UltronWakeWord.containsWakeWord(spoken) || activeConversationMode) {
            activeConversationMode = true
        }
        CompanionStateHolder.lastHeardText = spoken
        val followUpOpen = CompanionStateHolder.awaitingFollowUp || activeConversationMode
        val decision = UltronWakeWord.route(spoken, followUpOpen)
        if (decision.route != WakeRoute.IGNORE && decision.route != WakeRoute.WAKE_ONLY &&
            JarvisLocalResponder.isEndConversation(spoken)
        ) {
            speak(JarvisLocalResponder.endConversationReply())
            leaveConversation()
            UltronChatClient.resetConversation(this)
            return
        }
        when (decision.route) {
            WakeRoute.IGNORE -> {
                CompanionStateHolder.notifyChanged()
            }
            WakeRoute.WAKE_ONLY -> {
                if (!alreadyAcknowledged) acknowledgeWake()
            }
            WakeRoute.CONTROL_COMMAND -> {
                CompanionStateHolder.awaitingFollowUp = false
                CompanionStateHolder.listening = false
                handleControl(spoken, decision.payload)
            }
            WakeRoute.CHAT -> {
                val local = com.titan.companion.core.JarvisLocalResponder.replyFor(
                    spoken,
                    CompanionStateHolder.lastUltronReply
                )
                if (local != null) {
                    CompanionStateHolder.awaitingFollowUp = false
                    CompanionStateHolder.listening = false
                    speak(local)
                    return
                }
                CompanionStateHolder.awaitingFollowUp = false
                CompanionStateHolder.listening = false
                CompanionStateHolder.lastStatusMessage = "Consultando o TITAN..."
                CompanionStateHolder.notifyChanged()
                val question = if (decision.heardWakeWord) spoken else decision.payload
                val epoch = replyEpoch
                UltronChatClient.ask(this, question) { reply ->
                    handler.post {
                        if (epoch == replyEpoch && active) speak(reply)
                    }
                }
            }
        }
    }

    private fun handleControl(original: String, payload: String) {
        val parsed = VoiceCommandParser.parse(payload.ifBlank { original })
        if (parsed.intent == VoiceIntent.STOP) {
            CompanionStateHolder.triggerKillSwitch("Comando de voz: $original")
            CompanionWebSocketClient.sendKillSwitch("voice_stop:$original")
            speak("Parando tudo.")
            return
        }
        val lower = payload.lowercase()
        if (Regex("\\bmodo\\s+real\\b").containsMatchIn(lower)) {
            CompanionStateHolder.lastStatusMessage = "Modo REAL exige confirmação explícita no aplicativo"
            CompanionStateHolder.notifyChanged()
            speak("O modo real exige confirmação explícita no aplicativo.")
            return
        }
        if (Regex("\\bmodo\\s+demo\\b").containsMatchIn(lower)) {
            CompanionStateHolder.selectedMode = AccountMode.DEMO
            CompanionStateHolder.lastStatusMessage = "Modo DEMO selecionado por voz"
            CompanionWebSocketClient.sendModeUpdate(AccountMode.DEMO, true)
            CompanionStateHolder.notifyChanged()
            speak("Modo demo selecionado.")
            return
        }
        CompanionStateHolder.lastStatusMessage = "Voz recebida: $original"
        CompanionStateHolder.notifyChanged()
        CompanionWebSocketClient.sendVoiceCommand(original)
        speak("Entendido. Estou acompanhando.")
    }
}
