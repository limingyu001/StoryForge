package com.storyforge.lite.audio

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.storyforge.lite.MainActivity
import com.storyforge.lite.StoryForgeApp

/**
 * P16 foreground service (foregroundServiceType microphone) that keeps the process alive while a
 * native recording runs and exposes a "停止" action from the notification. Capture lives in the
 * process-scoped RecordingController; this service starts the pending take only after
 * startForeground() so the microphone is never opened before the foreground notification.
 */
class RecordingService : Service() {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var foregroundStarted = false

    private val controller: RecordingController?
        get() = (application as? StoryForgeApp)?.container?.recordingController

    private val stateListener: (String) -> Unit = { _ ->
        mainHandler.post { stopIfControllerInactive() }
    }

    override fun onCreate() {
        super.onCreate()
        ensureChannel(this)
        controller?.setStateListener(stateListener)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val controller = controller
        if (controller == null) {
            stopSelf(startId)
            return START_NOT_STICKY
        }
        when (intent?.action) {
            ACTION_STOP -> {
                controller.stop()
                stopIfControllerInactive()
                return START_NOT_STICKY
            }
            ACTION_START -> Unit
            else -> {
                stopSelf(startId)
                return START_NOT_STICKY
            }
        }

        if (!startAsForeground(buildNotification(this))) {
            controller.onServiceStartFailed("无法启动录音前台服务，请重试")
            stopForegroundCompat()
            stopSelf()
            return START_NOT_STICKY
        }
        foregroundStarted = true
        controller.startIfPending()
        val state = controller.currentState()
        if (state != RecordingController.STATE_STARTING && state != RecordingController.STATE_RECORDING) {
            stopForegroundCompat()
            stopSelf()
        }
        return START_NOT_STICKY
    }

    /**
     * Calls the platform startForeground(id, notification, type) directly (same workaround as
     * AnalysisForegroundService) so no androidx.core type masking can zero the microphone bit.
     */
    private fun startAsForeground(notification: Notification): Boolean {
        return try {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            true
        } catch (e: RuntimeException) {
            Log.w(TAG, "startForeground(microphone) failed: " + e.javaClass.simpleName + ": " + e.message)
            false
        }
    }

    /** Main-thread check serialized with onStartCommand; never stops while a capture is active. */
    private fun stopIfControllerInactive() {
        val state = controller?.currentState()
        if (state == RecordingController.STATE_STARTING || state == RecordingController.STATE_RECORDING) return
        stopForegroundCompat()
        stopSelf()
    }

    private fun stopForegroundCompat() {
        if (foregroundStarted) {
            foregroundStarted = false
            runCatching { stopForeground(STOP_FOREGROUND_REMOVE) }
        }
    }

    override fun onDestroy() {
        val controller = controller
        controller?.clearStateListener(stateListener)
        if (controller?.hasActiveCapture() == true) {
            // Never leave the microphone open without the foreground notification. A pending start
            // without a capture session belongs to a newer start request and must not be cancelled.
            controller.stop()
        }
        stopForegroundCompat()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val TAG = "StoryForgeRecording"
        const val ACTION_START = "com.storyforge.lite.audio.action.START"
        const val ACTION_STOP = "com.storyforge.lite.audio.action.STOP"
        const val CHANNEL_ID = "sf_recording"
        const val NOTIFICATION_ID = 4301

        fun ensureChannel(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java) ?: return
            if (manager.getNotificationChannel(CHANNEL_ID) != null) return
            val channel = NotificationChannel(CHANNEL_ID, "录音", NotificationManager.IMPORTANCE_LOW).apply {
                description = "正在使用麦克风录音"
                setShowBadge(false)
            }
            manager.createNotificationChannel(channel)
        }

        fun start(context: Context): Boolean {
            val appContext = context.applicationContext
            ensureChannel(appContext)
            return runCatching {
                ContextCompat.startForegroundService(
                    appContext,
                    Intent(appContext, RecordingService::class.java).setAction(ACTION_START),
                )
                true
            }.getOrElse {
                Log.w(TAG, "Unable to start recording foreground service: " + it.message)
                false
            }
        }

        fun stop(context: Context) {
            val appContext = context.applicationContext
            runCatching { appContext.stopService(Intent(appContext, RecordingService::class.java)) }
                .onFailure { Log.w(TAG, "Unable to stop recording foreground service: " + it.message) }
        }

        fun buildNotification(context: Context): Notification {
            val openIntent = Intent(context, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
            val contentPending = PendingIntent.getActivity(
                context,
                0,
                openIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            val stopIntent = Intent(context, RecordingService::class.java).setAction(ACTION_STOP)
            val stopPending = PendingIntent.getService(
                context,
                1,
                stopIntent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
            return NotificationCompat.Builder(context, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("正在录音")
                .setContentText("正在使用麦克风录音，点击“停止”结束")
                .setOnlyAlertOnce(true)
                .setOngoing(true)
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .setContentIntent(contentPending)
                .addAction(
                    NotificationCompat.Action.Builder(
                        android.R.drawable.ic_menu_close_clear_cancel,
                        "停止",
                        stopPending,
                    ).build(),
                )
                .build()
        }
    }
}
