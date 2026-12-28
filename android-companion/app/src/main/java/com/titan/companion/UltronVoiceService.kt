package com.titan.companion

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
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
import com.titan.companion.core.UltronVoiceProfile
import com.titan.companion.core.VoiceCommandParser
import com.titan.companion.core.VoiceIntent
import java.util.Locale

class UltronVoiceService : Service(), TextToSpeech.OnInitListener {

    private var speechRecognizer: SpeechRecognizer? = null
    private var tts: TextToSpeech? = null
    private var ttsReady: Boolean = false
    private val handler = Handler(Looper.getMainLooper())
    @Volatile private var active: Boolean = false

    companion object {
        private const val CHANNEL_ID = "titan_ultron_voice_channel"
        private const val NOTIFICATION_ID = 14801
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        tts = TextToSpeech(this, this)
    }

    override fun onInit(status: Int) {
        val engine = tts ?: return
        if (status != TextToSpeech.SUCCESS) {
            ttsReady = false
            return
        }
        val locale = Locale("pt", "BR")
        val result = engine.setLanguage(locale)
        ttsReady = result != TextToSpeech.LANG_MISSING_DATA && result != TextToSpeech.LANG_NOT_SUPPORTED
        preferAdultMalePtBrVoice(engine, locale)
        engine.setPitch(UltronVoiceProfile.PITCH)
        engine.setSpeechRate(UltronVoiceProfile.SPEECH_RATE)
        engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {
                handler.post { CompanionStateHolder.updateSpeaking(true) }
            }

            override fun onDone(utteranceId: String?) {
                handler.post { CompanionStateHolder.updateSpeaking(false) }
            }

            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) {
                handler.post { CompanionStateHolder.updateSpeaking(false) }
            }
        })
    }


    /**
     * Prefer an adult male pt-BR system voice when the device exposes one.
     * This only selects among installed Android TTS voices; it does not clone any actor voice.
     */
    private fun preferAdultMalePtBrVoice(engine: TextToSpeech, locale: Locale) {
        val voices = try {
            engine.voices
        } catch (_: Throwable) {
            null
        } ?: return
        val ptBr = voices.filter { voice ->
            val loc = voice.locale ?: return@filter false
            loc.language.equals("pt", ignoreCase = true) &&
                (loc.country.equals("BR", ignoreCase = true) || loc.toLanguageTag().contains("BR", ignoreCase = true))
        }
        if (ptBr.isEmpty()) return
        val maleHints = listOf("male", "masculin", "masculino", "homem", "#male", "pte")
        val femaleHints = listOf("female", "femin", "mulher", "#female")
        val ranked = ptBr.sortedByDescending { voice ->
            val name = (voice.name ?: "").lowercase()
            val features = voice.features?.joinToString(" ")?.lowercase().orEmpty()
            val blob = name + " " + features
            var score = 0
            val female = femaleHints.any { blob.contains(it) }
            if (!female && maleHints.any { blob.contains(it) }) score += 5
            if (female) score -= 6
            if (!voice.isNetworkConnectionRequired) score += 1
            score
        }
        val chosen = ranked.firstOrNull() ?: return
        val chosenBlob = ((chosen.name ?: "") + " " + (chosen.features?.joinToString(" ") ?: "")).lowercase()
        val chosenFemale = femaleHints.any { chosenBlob.contains(it) }
        if (chosenFemale || maleHints.none { chosenBlob.contains(it) }) return
        try {
            engine.voice = chosen
        } catch (_: Throwable) {
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(NOTIFICATION_ID, buildNotification())
        active = true
        CompanionStateHolder.voiceServiceRunning = true
        CompanionStateHolder.lastStatusMessage = "Voz Ultron ativa em segundo plano"
        CompanionStateHolder.notifyChanged()
        handler.post { startListening() }
        return START_STICKY
    }

    override fun onDestroy() {
        active = false
        CompanionStateHolder.voiceServiceRunning = false
        CompanionStateHolder.updateSpeaking(false)
        handler.removeCallbacksAndMessages(null)
        speechRecognizer?.destroy()
        speechRecognizer = null
        tts?.stop()
        tts?.shutdown()
        tts = null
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
            .setContentTitle("TITAN Companion — Voz Ultron")
            .setContentText("Escutando comandos: 'Ultron, operar...' ou 'Ultron, parar'")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setOngoing(true)
            .build()
    }

    private fun speak(text: String) {
        val engine = tts ?: return
        if (!ttsReady) return
        engine.setPitch(UltronVoiceProfile.PITCH)
        engine.setSpeechRate(UltronVoiceProfile.SPEECH_RATE)
        CompanionStateHolder.updateSpeaking(true)
        val spoken = engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, "ultron-" + System.currentTimeMillis())
        if (spoken != TextToSpeech.SUCCESS) {
            CompanionStateHolder.updateSpeaking(false)
        }
    }

    private fun startListening() {
        if (!active || !SpeechRecognizer.isRecognitionAvailable(this)) return
        speechRecognizer?.destroy()
        speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
            setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {}
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}

                override fun onError(error: Int) {
                    if (active) {
                        handler.postDelayed({ startListening() }, 1200L)
                    }
                }

                override fun onResults(results: Bundle?) {
                    val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                    val spoken = matches?.firstOrNull().orEmpty()
                    if (spoken.isNotBlank()) {
                        handleSpokenText(spoken)
                    }
                    if (active) {
                        handler.postDelayed({ startListening() }, 500L)
                    }
                }
            })
        }

        val recognizerIntent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        }
        try {
            speechRecognizer?.startListening(recognizerIntent)
        } catch (_: Throwable) {
            if (active) handler.postDelayed({ startListening() }, 2000L)
        }
    }

    private fun handleSpokenText(spoken: String) {
        val parsed = VoiceCommandParser.parse(spoken)
        if (parsed.intent == VoiceIntent.STOP) {
            CompanionStateHolder.triggerKillSwitch("Comando de voz: " + spoken)
            CompanionWebSocketClient.sendKillSwitch("voice_stop:" + spoken)
            speak("Parando tudo.")
            return
        }
        if (spoken.contains("ultron", ignoreCase = true) || parsed.intent == VoiceIntent.OPERATE) {
            CompanionStateHolder.lastStatusMessage = "Voz recebida: " + spoken
            CompanionStateHolder.notifyChanged()
            CompanionWebSocketClient.sendVoiceCommand(spoken)
            speak("Entendido. Estou acompanhando.")
        }
    }
}
