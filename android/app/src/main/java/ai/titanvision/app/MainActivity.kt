package ai.titanvision.app

import android.Manifest
import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.content.ContextCompat

class MainActivity : Activity() {
    private lateinit var status: TextView
    private var speechRecognizer: SpeechRecognizer? = null
    private var pendingVoicePermission = false
    private val jarvisMemory by lazy { JarvisMemory(applicationContext) }

    private val ocrReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                ScreenCaptureService.ACTION_CAPTURE_STATUS -> {
                    status.text = intent.getStringExtra(ScreenCaptureService.EXTRA_STATUS) ?: "Estado da captura atualizado."
                }
                ScreenCaptureService.ACTION_OCR_RESULT -> {
                    val text = intent.getStringExtra(ScreenCaptureService.EXTRA_TEXT).orEmpty()
                    if (text.isNotBlank()) renderSnapshot(ScreenTextParser.parse(text), System.currentTimeMillis())
                }
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildScreen()
    }

    override fun onStart() {
        super.onStart()
        ContextCompat.registerReceiver(
            this,
            ocrReceiver,
            IntentFilter().apply {
                addAction(ScreenCaptureService.ACTION_OCR_RESULT)
                addAction(ScreenCaptureService.ACTION_CAPTURE_STATUS)
            },
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
        restoreLatestSnapshot()
    }

    override fun onStop() {
        runCatching { unregisterReceiver(ocrReceiver) }
        super.onStop()
    }

    override fun onDestroy() {
        speechRecognizer?.destroy()
        speechRecognizer = null
        super.onDestroy()
    }

    private fun buildScreen() {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 40, 32, 32)
            gravity = Gravity.TOP
        }
        content.addView(TextView(this).apply {
            text = "TITAN VISION AI"
            textSize = 25f
        })
        content.addView(TextView(this).apply {
            text = "Assistente Android · captura autorizada · OCR local"
            textSize = 14f
            setPadding(0, 8, 0, 24)
        })
        status = TextView(this).apply {
            text = "Pronto. A captura só começa depois da sua autorização do Android."
            textSize = 15f
            setPadding(0, 8, 0, 24)
        }
        content.addView(status, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        content.addView(actionButton("Iniciar captura de tela") { requestScreenCapture() })
        content.addView(actionButton("Parar captura") {
            startService(Intent(this, ScreenCaptureService::class.java).setAction(ScreenCaptureService.ACTION_STOP))
            status.text = "Solicitando encerramento da captura..."
        })
        content.addView(actionButton("Mostrar bolha JARVIS") { enableOverlay() })
        content.addView(actionButton("Ocultar bolha JARVIS") {
            stopService(Intent(this, JarvisOverlayService::class.java))
        })
        content.addView(actionButton("Falar com JARVIS") { requestVoice() })
        content.addView(actionButton("Ver memórias do JARVIS") {
            status.text = jarvisMemory.memories().takeLast(10).joinToString("\n").ifBlank { "Ainda não há memórias salvas." }
        })
        content.addView(actionButton("Ver tarefas do JARVIS") {
            status.text = jarvisMemory.tasks().joinToString("\n").ifBlank { "Nenhuma tarefa registrada." }
        })
        content.addView(actionButton("Limpar resultado") { status.text = "Pronto." })
        setContentView(ScrollView(this).apply { addView(content) })
    }

    private fun restoreLatestSnapshot() {
        val prefs = getSharedPreferences(ScreenCaptureService.PREFS_CAPTURE, MODE_PRIVATE)
        val updatedAt = prefs.getLong(ScreenCaptureService.KEY_OCR_UPDATED_AT, 0L)
        if (updatedAt > 0L) {
            renderSnapshot(
                ScreenSnapshot(
                    symbol = prefs.getString(ScreenCaptureService.KEY_SYMBOL, null),
                    timeframe = prefs.getString(ScreenCaptureService.KEY_TIMEFRAME, null),
                    decimalValue = prefs.getString(ScreenCaptureService.KEY_DECIMAL_VALUE, null),
                    timer = prefs.getString(ScreenCaptureService.KEY_TIMER, null),
                    showsBuy = prefs.getBoolean(ScreenCaptureService.KEY_SHOWS_BUY, false),
                    showsSell = prefs.getBoolean(ScreenCaptureService.KEY_SHOWS_SELL, false)
                ),
                updatedAt
            )
        } else {
            status.text = prefs.getString(ScreenCaptureService.KEY_STATUS, "Pronto.")
        }
    }

    private fun renderSnapshot(snapshot: ScreenSnapshot, updatedAt: Long) {
        status.text = buildString {
            append("Última leitura OCR (ms): $updatedAt\n")
            append("Ativo visível: ${snapshot.symbol ?: "não identificado"}\n")
            append("Período visível: ${snapshot.timeframe ?: "não identificado"}\n")
            append("Valor decimal: ${snapshot.decimalValue ?: "não identificado"}\n")
            append("Temporizador: ${snapshot.timer ?: "não identificado"}\n")
            append("Rótulo COMPRA: ${if (snapshot.showsBuy) "presente" else "ausente"}\n")
            append("Rótulo VENDA: ${if (snapshot.showsSell) "presente" else "ausente"}\n")
            append("Somente extração visual; nenhum sinal ou ordem foi gerado.")
        }
    }

    private fun actionButton(label: String, action: () -> Unit): Button =
        Button(this).apply {
            text = label
            isAllCaps = false
            setOnClickListener { action() }
        }

    private fun requestScreenCapture() {
        val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        status.text = "Aguardando sua autorização para compartilhar a tela."
        startActivityForResult(manager.createScreenCaptureIntent(), REQUEST_CAPTURE)
    }

    private fun enableOverlay() {
        if (Settings.canDrawOverlays(this)) {
            val overlayIntent = Intent(this, JarvisOverlayService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(overlayIntent) else startService(overlayIntent)
            status.text = "Solicitando ativação da bolha JARVIS."
        } else {
            val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            startActivityForResult(intent, REQUEST_OVERLAY)
        }
    }

    private fun requestVoice() {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            status.text = "Reconhecimento de voz não está disponível neste aparelho."
            return
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            pendingVoicePermission = true
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQUEST_AUDIO)
            return
        }
        startVoiceRecognition()
    }

    private fun startVoiceRecognition() {
        speechRecognizer?.destroy()
        speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this).also { recognizer ->
            recognizer.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    status.text = "Ouvindo. Diga: Jarvis, seguido do comando."
                }
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() { status.text = "Interpretando comando..." }
                override fun onError(error: Int) { status.text = "Não foi possível reconhecer a fala (código $error)." }
                override fun onResults(results: Bundle?) {
                    val phrase = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                    val command = VoiceCommandParser.commandAfterWakeWord(phrase)
                    status.text = if (command == null) {
                        "Frase recebida: $phrase\nDiga JARVIS antes do comando para identificá-lo."
                    } else {
                        interpretVoiceCommand(command)
                    }
                }
                override fun onPartialResults(partialResults: Bundle?) {}
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
            val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, "pt-BR")
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
            }
            recognizer.startListening(request)
        }
    }

    private fun interpretVoiceCommand(command: String): String =
        when {
            command.startsWith("lembrar que ") || command.startsWith("lembre que ") -> {
                val note = command.substringAfter("que ").trim()
                jarvisMemory.remember(note)
                "JARVIS: informação salva na memória local deste aparelho."
            }
            command.startsWith("adicionar tarefa ") || command.startsWith("criar tarefa ") -> {
                val task = command.substringAfter("tarefa ").trim()
                jarvisMemory.addTask(task)
                "JARVIS: tarefa registrada."
            }
            command.contains("o que voce lembra") || command.contains("minhas memorias") ->
                jarvisMemory.memories().takeLast(10).joinToString("\n").ifBlank { "JARVIS: ainda não há memórias salvas." }
            command.contains("minhas tarefas") || command.contains("listar tarefas") ->
                jarvisMemory.tasks().joinToString("\n").ifBlank { "JARVIS: nenhuma tarefa registrada." }
            command.contains("parar captura") -> {
                stopService(Intent(this, ScreenCaptureService::class.java))
                "JARVIS: solicitei o encerramento da captura."
            }
            command.contains("abrir titan") || command.contains("abrir aplicativo") ->
                "JARVIS: o TITAN já está aberto."
            command.contains("iniciar captura") ->
                "JARVIS: para iniciar a captura, toque no botão e confirme a permissão do Android."
            else -> "JARVIS recebeu: $command. Nenhuma ação sensível foi executada."
        }

    @Deprecated("Activity result API retained for broad Android compatibility")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        when (requestCode) {
            REQUEST_CAPTURE -> {
                if (resultCode == RESULT_OK && data != null) {
                    val service = Intent(this, ScreenCaptureService::class.java).apply {
                        putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, resultCode)
                        putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, data)
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(service) else startService(service)
                    status.text = "Permissão concedida. Solicitando inicialização do serviço de captura..."
                } else {
                    status.text = "Permissão de captura negada. Nenhuma tela foi capturada."
                }
            }
            REQUEST_OVERLAY -> {
                if (Settings.canDrawOverlays(this)) enableOverlay()
                else status.text = "Permissão da bolha não concedida."
            }
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_AUDIO && pendingVoicePermission) {
            pendingVoicePermission = false
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) startVoiceRecognition()
            else status.text = "Permissão do microfone negada."
        }
    }

    companion object {
        private const val REQUEST_CAPTURE = 201
        private const val REQUEST_OVERLAY = 202
        private const val REQUEST_AUDIO = 203
    }
}
