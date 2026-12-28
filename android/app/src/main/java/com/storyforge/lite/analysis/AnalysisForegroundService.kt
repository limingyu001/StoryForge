package com.storyforge.lite.analysis

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.storyforge.lite.MainActivity

/**
 * Foreground service (mediaProcessing) that keeps the process alive while a local analysis runs and
 * mirrors progress into a notification. The task itself lives in AnalysisManager (process scoped).
 */
class AnalysisForegroundService : Service() {
    override fun onCreate() {
        super.onCreate()
        ensureChannel(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val notification = buildNotification(this, currentTitle, currentText, currentProgress)
        startAsForeground(notification)
        isRunning = true
        return START_NOT_STICKY
    }

    /**
     * Calls the platform startForeground(id, notification, type) directly instead of
     * ServiceCompat.startForeground(): androidx.core 1.15 masks the type with
     * FOREGROUND_SERVICE_TYPE_ALLOWED_SINCE_U (0x40000FFF) on API 34+, which zeroes out
     * FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING (0x2000, added in API 35). The platform then sees
     * type NONE and throws InvalidForegroundServiceTypeException on targetSdk >= 34.
     *
     * If a ROM still rejects the preferred type, fall back to dataSync so a foreground-service
     * failure can never crash the process.
     */
    private fun startAsForeground(notification: Notification) {
        val preferred = foregroundServiceTypeForSdk(Build.VERSION.SDK_INT)
        for (type in intArrayOf(preferred, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC).distinct()) {
            try {
                startForeground(NOTIFICATION_ID, notification, type)
                return
            } catch (e: RuntimeException) {
                Log.w(TAG, "startForeground(type=" + type + ") failed: " + e.javaClass.simpleName + ": " + e.message)
            }
        }
    }

    override fun onDestroy() {
        isRunning = false
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val TAG = "StoryForgeAnalysis"
        const val CHANNEL_ID = "sf_analysis"
        const val NOTIFICATION_ID = 4201

        /** mediaProcessing exists from Android 15 (API 35); older releases only know dataSync. */
        fun foregroundServiceTypeForSdk(sdkInt: Int): Int =
            if (sdkInt >= Build.VERSION_CODES.VANILLA_ICE_CREAM) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING
            } else {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            }

        @Volatile private var isRunning = false
        @Volatile private var currentTitle = "素材分析中"
        @Volatile private var currentText = "准备中…"
        @Volatile private var currentProgress = 0
        private val holders = java.util.Collections.synchronizedSet(HashSet<String>())

        /** Foreground-service lease used by newer task managers (export): stop() is ignored until released. */
        fun acquire(context: Context, holder: String, title: String, text: String, progress: Int) {
            holders.add(holder)
            ensureChannel(context)
            currentTitle = title
            currentText = text
            currentProgress = progress.coerceIn(0, 100)
            if (isRunning) {
                val manager = context.getSystemService(NotificationManager::class.java)
                runCatching { manager?.notify(NOTIFICATION_ID, buildNotification(context, title, text, currentProgress)) }
                    .onFailure { Log.w(TAG, "Unable to refresh foreground notification: " + it.message) }
            } else {
                runCatching {
                    ContextCompat.startForegroundService(context, Intent(context, AnalysisForegroundService::class.java))
                }.onFailure { Log.w(TAG, "Unable to start analysis foreground service: " + it.message) }
            }
        }

        fun updateHolder(context: Context, holder: String, title: String, text: String, progress: Int) {
            if (!holders.contains(holder)) return
            currentTitle = title
            currentText = text
            currentProgress = progress.coerceIn(0, 100)
            if (!isRunning) return
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            runCatching { manager.notify(NOTIFICATION_ID, buildNotification(context, title, text, currentProgress)) }
                .onFailure { Log.w(TAG, "Unable to update foreground notification: " + it.message) }
        }

        fun release(context: Context, holder: String) {
            holders.remove(holder)
            if (holders.isEmpty()) stop(context)
        }

        fun ensureChannel(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            if (manager.getNotificationChannel(CHANNEL_ID) != null) return
            val channel = NotificationChannel(CHANNEL_ID, "素材分析", NotificationManager.IMPORTANCE_LOW).apply {
                description = "显示本地素材分析进度"
                setShowBadge(false)
            }
            manager.createNotificationChannel(channel)
        }

        fun start(context: Context) {
            ensureChannel(context)
            runCatching {
                ContextCompat.startForegroundService(context, Intent(context, AnalysisForegroundService::class.java))
            }.onFailure { Log.w(TAG, "Unable to start analysis foreground service: " + it.message) }
        }

        fun update(context: Context, title: String, text: String, progress: Int) {
            currentTitle = title
            currentText = text
            currentProgress = progress.coerceIn(0, 100)
            // The manager starts the service before enqueueing work; only refresh the notification if it is up.
            if (!isRunning) return
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            runCatching { manager.notify(NOTIFICATION_ID, buildNotification(context, currentTitle, currentText, currentProgress)) }
                .onFailure { Log.w(TAG, "Unable to update analysis notification: " + it.message) }
        }

        fun stop(context: Context) {
            if (holders.isNotEmpty()) return
            isRunning = false
            runCatching { context.stopService(Intent(context, AnalysisForegroundService::class.java)) }
        }

        fun buildNotification(context: Context, title: String, text: String, progress: Int): Notification {
            val intent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
            val pending = PendingIntent.getActivity(
                context,
                0,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            return NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle(title)
                .setContentText(text)
                .setOnlyAlertOnce(true)
                .setOngoing(true)
                .setProgress(100, progress.coerceIn(0, 100), progress <= 0)
                .setContentIntent(pending)
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .build()
        }
    }
}
