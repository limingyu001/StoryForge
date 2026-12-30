package com.storyforge.lite.space

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.Surface
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import java.io.File

/**
 * 空间内唯一的视频播放器（Media3 ExoPlayer）：
 * 同一时刻只准备/播放一个素材；墙与环绕轨道永远只用封面纹理。
 * 所有 ExoPlayer 调用都在主线程执行，GL 线程通过易失状态读取播放意图。
 */
class SpaceVideoPlayer(context: Context) {
    private val appContext = context.applicationContext
    private val mainHandler = Handler(Looper.getMainLooper())
    private var player: ExoPlayer? = null
    private var currentSurface: Surface? = null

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

    private val listener = object : Player.Listener {
        override fun onIsPlayingChanged(playing: Boolean) {
            isPlaying = playing
        }

        override fun onPlaybackStateChanged(playbackState: Int) {
            if (playbackState == Player.STATE_IDLE) {
                isPlaying = false
                wantsPlay = false
            }
        }

        override fun onPlayerError(error: PlaybackException) {
            isPlaying = false
            wantsPlay = false
        }
    }

    private fun ensurePlayer(): ExoPlayer {
        player?.let { return it }
        val p = ExoPlayer.Builder(appContext).build()
        p.repeatMode = Player.REPEAT_MODE_ONE
        p.addListener(listener)
        p.setVideoSurface(currentSurface)
        player = p
        return p
    }

    fun setSurface(surface: Surface?) {
        runOnMain {
            currentSurface = surface
            player?.setVideoSurface(surface)
        }
    }

    fun playMedia(path: String) {
        runOnMain {
            if (path.isBlank()) return@runOnMain
            val file = File(path)
            if (!file.isFile) return@runOnMain
            val p = ensurePlayer()
            if (currentPath == path && hasMedia) {
                p.playWhenReady = true
                wantsPlay = true
                return@runOnMain
            }
            p.stop()
            p.clearMediaItems()
            currentPath = path
            hasMedia = false
            wantsPlay = true
            p.setMediaItem(MediaItem.fromUri(Uri.fromFile(file)))
            p.prepare()
            p.playWhenReady = true
        }
    }

    fun pause() {
        runOnMain {
            player?.let { it.playWhenReady = false }
            wantsPlay = false
            isPlaying = false
        }
    }

    fun resume() {
        runOnMain {
            val p = player ?: return@runOnMain
            if (hasMedia && p.mediaItemCount > 0) {
                p.playWhenReady = true
                wantsPlay = true
            }
        }
    }

    fun toggle(): Boolean {
        if (wantsPlay) {
            pause()
            return false
        }
        resume()
        return hasMedia
    }

    fun stop() {
        runOnMain {
            player?.let {
                it.stop()
                it.clearMediaItems()
            }
            currentPath = null
            hasMedia = false
            wantsPlay = false
            isPlaying = false
        }
    }

    fun release() {
        runOnMain {
            player?.setVideoSurface(null)
            player?.release()
            player = null
            currentSurface = null
            currentPath = null
            hasMedia = false
            wantsPlay = false
            isPlaying = false
        }
    }

    private fun runOnMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            mainHandler.post(block)
        }
    }
}
