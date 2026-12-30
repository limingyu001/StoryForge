package com.storyforge.lite.space

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.Surface
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import java.io.File

/** 新视频会话的 Surface 交接：新 Surface 已由 GL 线程创建，旧 Surface/SurfaceTexture 在新播放器接管前释放。 */
class VideoSurfaceHandoff(
    val newSurface: Surface?,
    val releasePrevious: () -> Unit,
    val onPreviousReleased: () -> Unit = {},
)

/**
 * 空间内唯一的视频播放器（Media3 ExoPlayer）：
 * - 同一时刻只准备/播放一个素材；墙与环绕轨道永远只用封面纹理；
 * - 每次切换/重新打开视频都完全释放旧 ExoPlayer（清空 Surface、移除监听、stop、clearMediaItems、release）
 *   并新建播放器与新 SurfaceTexture 会话，避免旧解码器/渲染器、旧 SurfaceTexture 缓冲队列或旧监听回调残留；
 * - 所有 ExoPlayer 调用都在主线程执行，GL 线程通过易失状态读取播放意图。
 */
class SpaceVideoPlayer(context: Context) {
    private val appContext = context.applicationContext
    private val mainHandler = Handler(Looper.getMainLooper())
    private var player: ExoPlayer? = null
    private var currentSurface: Surface? = null
    private var sessions = 0

    @Volatile
    var wantsPlay: Boolean = false
        private set

    @Volatile
    var isPlaying: Boolean = false
        private set

    @Volatile
    var currentPath: String? = null
        private set

    @Volatile
    var hasMedia: Boolean = false
        private set

    @Volatile
    var renderedFirstFrame: Boolean = false
        private set

    @Volatile
    var playbackState: Int = Player.STATE_IDLE
        private set

    @Volatile
    var lastError: String? = null
        private set

    /** 播放状态变化回调（仅在真正变化时触发，主线程调用；用于语音防误触与打断）。 */
    var onPlayingChanged: ((Boolean) -> Unit)? = null

    @Volatile
    private var ducked: Boolean = false

    private fun updatePlaying(playing: Boolean) {
        val changed = isPlaying != playing
        isPlaying = playing
        if (changed) {
            val cb = onPlayingChanged
            if (cb != null) {
                runCatching { cb(playing) }.onFailure { Log.w(TAG, "onPlayingChanged failed: " + it.message) }
            }
        }
    }

    /** AI 说话时自动压低视频音量，结束后恢复；用户暂停/恢复不受影响。 */
    fun setDucked(value: Boolean) {
        runOnMain {
            if (ducked == value) return@runOnMain
            ducked = value
            player?.volume = if (value) DUCK_VOLUME else 1f
            Log.d(TAG, "duck=" + value + " path=" + currentPath)
        }
    }

    private fun attachListener(p: ExoPlayer) {
        p.addListener(object : Player.Listener {
            override fun onIsPlayingChanged(playing: Boolean) {
                if (player !== p) return
                updatePlaying(playing)
                Log.d(TAG, "isPlaying=" + playing + " path=" + currentPath)
            }

            override fun onPlaybackStateChanged(state: Int) {
                if (player !== p) return
                playbackState = state
                if (state == Player.STATE_READY) hasMedia = true
                Log.d(TAG, "state=" + stateName(state) + " path=" + currentPath)
            }

            override fun onRenderedFirstFrame() {
                if (player !== p) return
                renderedFirstFrame = true
                Log.d(TAG, "firstFrame path=" + currentPath)
            }

            override fun onPlayerError(error: PlaybackException) {
                if (player !== p) return
                lastError = error.errorCodeName + ": " + (error.message ?: error.javaClass.simpleName)
                updatePlaying(false)
                wantsPlay = false
                hasMedia = false
                Log.e(TAG, "error path=" + currentPath + " " + lastError, error)
            }
        })
    }

    private fun ensurePlayerLocked(): ExoPlayer {
        val p = ExoPlayer.Builder(appContext).build()
        p.repeatMode = Player.REPEAT_MODE_ONE
        p.volume = if (ducked) DUCK_VOLUME else 1f
        attachListener(p)
        player = p
        sessions++
        p.setVideoSurface(currentSurface)
        Log.d(TAG, "createPlayer session=" + sessions + " hasSurface=" + (currentSurface != null))
        return p
    }

    /** 完全释放当前播放器：先置空引用并摘除 Surface，再 stop/clear/release；旧回调因 player !== p 被忽略。 */
    private fun releasePlayerLocked() {
        val old = player
        player = null
        val oldPath = currentPath
        if (old != null) {
            runCatching { old.clearVideoSurface() }
            runCatching { old.stop() }
            runCatching { old.clearMediaItems() }
            runCatching { old.release() }
            Log.d(TAG, "releasePlayer session=" + sessions + " path=" + oldPath)
        }
        updatePlaying(false)
        hasMedia = false
        renderedFirstFrame = false
        playbackState = Player.STATE_IDLE
    }

    fun setSurface(surface: Surface?) {
        runOnMain {
            if (currentSurface === surface) return@runOnMain
            currentSurface = surface
            player?.setVideoSurface(surface)
            Log.d(TAG, "setSurface hasSurface=" + (surface != null) + " hasPlayer=" + (player != null))
        }
    }

    /**
     * 开始播放一个视频：先完全释放旧播放器与旧 SurfaceTexture 会话，再用新 Surface 新建播放器。
     * 同一路径重复打开也会走完整重建，避免状态残留。
     */
    fun playMedia(path: String, handoff: VideoSurfaceHandoff? = null) {
        runOnMain {
            val h = handoff
            releasePlayerLocked()
            h?.releasePrevious?.invoke()
            val file = File(path)
            if (path.isBlank() || !file.isFile) {
                currentPath = null
                wantsPlay = false
                lastError = "missing file: " + path
                Log.w(TAG, "playMedia missing path=" + path)
                h?.onPreviousReleased?.invoke()
                return@runOnMain
            }
            if (h?.newSurface != null) currentSurface = h.newSurface
            currentPath = path
            wantsPlay = true
            hasMedia = false
            renderedFirstFrame = false
            playbackState = Player.STATE_IDLE
            lastError = null
            updatePlaying(false)
            val p = ensurePlayerLocked()
            p.setMediaItem(MediaItem.fromUri(Uri.fromFile(file)))
            p.prepare()
            p.playWhenReady = true
            Log.d(TAG, "playMedia path=" + path + " session=" + sessions)
            h?.onPreviousReleased?.invoke()
        }
    }

    fun pause() {
        runOnMain {
            player?.let { it.playWhenReady = false }
            wantsPlay = false
            updatePlaying(false)
            Log.d(TAG, "pause path=" + currentPath)
        }
    }

    fun resume() {
        runOnMain {
            val p = player ?: return@runOnMain
            if (p.mediaItemCount > 0 && currentPath != null) {
                p.playWhenReady = true
                wantsPlay = true
                Log.d(TAG, "resume path=" + currentPath)
            }
        }
    }

    fun toggle(): Boolean {
        if (wantsPlay) {
            pause()
            return false
        }
        resume()
        return true
    }

    fun stop() {
        runOnMain {
            val oldPath = currentPath
            releasePlayerLocked()
            currentPath = null
            wantsPlay = false
            Log.d(TAG, "stop path=" + oldPath)
        }
    }

    fun release() {
        runOnMain {
            releasePlayerLocked()
            currentSurface = null
            currentPath = null
            wantsPlay = false
            Log.d(TAG, "release")
        }
    }

    private fun stateName(state: Int): String = when (state) {
        Player.STATE_IDLE -> "IDLE"
        Player.STATE_BUFFERING -> "BUFFERING"
        Player.STATE_READY -> "READY"
        Player.STATE_ENDED -> "ENDED"
        else -> state.toString()
    }

    private fun runOnMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            mainHandler.post(block)
        }
    }

    companion object {
        private const val TAG = "SpaceVideoPlayer"
        private const val DUCK_VOLUME = 0.16f
    }
}
