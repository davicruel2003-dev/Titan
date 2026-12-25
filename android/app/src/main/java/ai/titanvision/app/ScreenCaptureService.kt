package ai.titanvision.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.WindowManager
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions

class ScreenCaptureService : Service() {
    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var worker: HandlerThread? = null
    private var handler: Handler? = null
    private val recognizer by lazy { TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS) }
    @Volatile private var processing = false
    @Volatile private var lastProcessedAtMs = 0L
    @Volatile private var stopReason: String? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopReason = "Captura encerrada pelo usuário."
            sendStatus(stopReason!!)
            stopSelf()
            return START_NOT_STICKY
        }
        createNotificationChannel()
        startForeground(NOTIFICATION_ID, buildNotification())
        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, 0) ?: 0
        val data = if (Build.VERSION.SDK_INT >= 33) {
            intent?.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_RESULT_DATA)
        }
        if (data == null || resultCode != RESULT_OK) {
            sendStatus("Falha: autorização de captura ausente ou inválida.")
            stopSelf()
            return START_NOT_STICKY
        }
        return try {
            startProjection(resultCode, data)
            START_NOT_STICKY
        } catch (error: Exception) {
            sendStatus("Falha ao iniciar captura: ${error.javaClass.simpleName}")
            stopSelf()
            START_NOT_STICKY
        }
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        projection = manager.getMediaProjection(resultCode, data)
        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        (getSystemService(WINDOW_SERVICE) as WindowManager).defaultDisplay.getRealMetrics(metrics)
        val width = metrics.widthPixels.coerceAtLeast(1)
        val height = metrics.heightPixels.coerceAtLeast(1)
        worker = HandlerThread("TitanScreenOCR").also { it.start() }
        handler = Handler(worker!!.looper)
        imageReader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2).also { reader ->
            reader.setOnImageAvailableListener({ source -> processLatestImage(source) }, handler)
        }
        projection?.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                if (stopReason == null) sendStatus("Captura interrompida pelo Android.")
                releaseCapture(stopProjection = false)
                stopSelf()
            }
        }, handler)
        virtualDisplay = projection?.createVirtualDisplay(
            "TitanVisionCapture",
            width,
            height,
            metrics.densityDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            imageReader?.surface,
            null,
            handler
        )
        if (virtualDisplay == null) throw IllegalStateException("VirtualDisplay não foi criado")
        sendStatus("Captura ativa. OCR processando quadros em memória.")
    }

    private fun processLatestImage(source: ImageReader) {
        val image = try { source.acquireLatestImage() } catch (_: Exception) { null } ?: return
        val now = System.currentTimeMillis()
        if (processing || now - lastProcessedAtMs < 1000L) {
            image.close()
            return
        }
        processing = true
        lastProcessedAtMs = now
        var bitmap: Bitmap? = null
        try {
            val plane = image.planes.first()
            val paddedWidth = plane.rowStride / plane.pixelStride
            val padded = Bitmap.createBitmap(paddedWidth, image.height, Bitmap.Config.ARGB_8888)
            padded.copyPixelsFromBuffer(plane.buffer)
            val frameBitmap = if (paddedWidth == image.width) padded else Bitmap.createBitmap(padded, 0, 0, image.width, image.height).also { padded.recycle() }
            bitmap = frameBitmap
            val input = InputImage.fromBitmap(frameBitmap, 0)
            recognizer.process(input)
                .addOnSuccessListener { result ->
                    saveSnapshot(result.text)
                    sendBroadcast(
                        Intent(ACTION_OCR_RESULT)
                            .setPackage(packageName)
                            .putExtra(EXTRA_TEXT, result.text)
                    )
                }
                .addOnCompleteListener {
                    bitmap?.recycle()
                    image.close()
                    processing = false
                }
        } catch (_: Exception) {
            bitmap?.recycle()
            image.close()
            processing = false
        }
    }

    private fun saveSnapshot(text: String) {
        val parsed = ScreenTextParser.parse(text)
        getSharedPreferences(PREFS_CAPTURE, Context.MODE_PRIVATE).edit()
            .putString(KEY_SYMBOL, parsed.symbol)
            .putString(KEY_TIMEFRAME, parsed.timeframe)
            .putString(KEY_DECIMAL_VALUE, parsed.decimalValue)
            .putString(KEY_TIMER, parsed.timer)
            .putBoolean(KEY_SHOWS_BUY, parsed.showsBuy)
            .putBoolean(KEY_SHOWS_SELL, parsed.showsSell)
            .putLong(KEY_OCR_UPDATED_AT, System.currentTimeMillis())
            .apply()
    }

    private fun sendStatus(message: String) {
        getSharedPreferences(PREFS_CAPTURE, Context.MODE_PRIVATE).edit()
            .putString(KEY_STATUS, message)
            .putLong(KEY_STATUS_UPDATED_AT, System.currentTimeMillis())
            .apply()
        sendBroadcast(
            Intent(ACTION_CAPTURE_STATUS)
                .setPackage(packageName)
                .putExtra(EXTRA_STATUS, message)
        )
    }

    private fun buildNotification(): Notification {
        val stopIntent = Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP)
        val stopPendingIntent = PendingIntent.getService(
            this,
            NOTIFICATION_ID + 1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val openPendingIntent = PendingIntent.getActivity(
            this,
            NOTIFICATION_ID + 2,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setContentTitle("TITAN VISION AI")
            .setContentText("Captura autorizada ativa.")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setContentIntent(openPendingIntent)
            .setOngoing(true)
            .addAction(android.R.drawable.ic_media_pause, "Parar", stopPendingIntent)
            .build()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Captura de tela", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    private fun releaseCapture(stopProjection: Boolean = true) {
        val currentProjection = projection
        projection = null
        virtualDisplay?.release()
        virtualDisplay = null
        imageReader?.close()
        imageReader = null
        if (stopProjection) currentProjection?.stop()
    }

    override fun onDestroy() {
        releaseCapture()
        worker?.quitSafely()
        worker = null
        handler = null
        runCatching { recognizer.close() }
        super.onDestroy()
    }

    override fun onBind(intent: Intent?) = null

    companion object {
        const val ACTION_OCR_RESULT = "ai.titanvision.app.OCR_RESULT"
        const val EXTRA_TEXT = "ocr_text"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
        const val ACTION_STOP = "ai.titanvision.app.STOP_CAPTURE"
        const val ACTION_CAPTURE_STATUS = "ai.titanvision.app.CAPTURE_STATUS"
        const val EXTRA_STATUS = "capture_status"
        const val PREFS_CAPTURE = "titan_capture_state"
        const val KEY_SYMBOL = "symbol"
        const val KEY_TIMEFRAME = "timeframe"
        const val KEY_DECIMAL_VALUE = "decimal_value"
        const val KEY_TIMER = "timer"
        const val KEY_SHOWS_BUY = "shows_buy"
        const val KEY_SHOWS_SELL = "shows_sell"
        const val KEY_OCR_UPDATED_AT = "ocr_updated_at"
        const val KEY_STATUS = "capture_status_message"
        const val KEY_STATUS_UPDATED_AT = "status_updated_at"
        private const val CHANNEL_ID = "titan_screen_capture"
        private const val NOTIFICATION_ID = 4101
        private const val RESULT_OK = -1
    }
}
