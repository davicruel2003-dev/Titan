package com.titan.companion

import android.app.Service
import android.content.Intent
import android.os.IBinder

/**
 * Lightweight task watcher. When the user swipes TITAN Companion out of Recents,
 * hide the floating orb. stopWithTask=false keeps this service alive long enough
 * to receive onTaskRemoved.
 */
class CompanionTaskCleanupService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        FloatingOrbController.hideForTaskRemoved()
        stopSelf()
        super.onTaskRemoved(rootIntent)
    }
}
