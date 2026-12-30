package com.storyforge.lite.space

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.SystemClock
import android.util.Log
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/**
 * 空间常听/TTS 播放器：在专用后台线程用 AudioTrack（MODE_STREAM）播放 PCM 16-bit WAV（单声道/双声道、任意常见采样率）。
 *
 * 契约：
 * - [play] 先解析 WAV（非法输入只回调该次 listener 的 [Listener.onTtsError] 并返回 false，不打断正在播放的旧音频）；
 * - 合法输入时先 [stop] 正在播放的旧音频（旧 listener 只收到一次 `onTtsFinished(true)`），再启动新会话；
 * - 播放期间按约 60ms 的块写入，每块回调 [Listener.onTtsAmplitude]（PCM 混合单声道后的 RMS，0..1）；
 * - 正常播完回调 `onTtsFinished(false)`，异常/初始化失败回调 `onTtsError`；
 * - 每路会话终态回调（finished / error）通过 [Session.terminated] 保证恰好一次；
 * - [stop] 可随时在任意线程（含主线程）调用：置中断标志、立刻停止并释放 AudioTrack/音频焦点，
 *   并由调用线程投递该会话的 `onTtsFinished(true)`；播放线程随后安全退出且不重复回调；
 * - [release] 等价 stop + 标记释放，之后 [play] 直接 `onTtsError("TTS 播放器已释放")` 返回 false。
 *
 * 回调线程：正常播放期间的回调在播放线程；[stop]/[play] 触发的旧会话中断回调与参数校验错误在调用线程。
 * listener 内不要同步重入 [play]；回调抛出的异常会被吞掉并记录日志，不影响播放器状态。
 */
class SpaceTtsPlayer(context: Context) {
    interface Listener {
        fun onTtsStarted()
        fun onTtsAmplitude(level: Float)
        fun onTtsFinished(interrupted: Boolean)
        fun onTtsError(message: String)
    }

    private val appContext: Context = context.applicationContext
    private val audioManager: AudioManager? = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
    private val lock = Any()
    private var current: Session? = null
    private var nextId = 0L

    @Volatile
    private var released = false

    /** 当前是否有播放会话（[play] 接受请求后即为 true，正常结束/出错/停止/释放后为 false）。 */
    val isSpeaking: Boolean
        get() = synchronized(lock) { current != null }

    /**
     * 播放一段 WAV。
     *
     * @return true 已接受并启动后台播放线程；false 表示输入非法、播放器已释放或线程启动失败（已回调 onTtsError）。
     */
    fun play(wavBytes: ByteArray, listener: Listener): Boolean {
        if (released) {
            deliverError(listener, "TTS 播放器已释放")
            return false
        }
        val clip = try {
            parsePcmWav(wavBytes)
        } catch (e: Exception) {
            deliverError(listener, e.message ?: "TTS 音频数据非法")
            return false
        }
        // 新播放开始前先停掉旧会话：旧 listener 只收到一次 onTtsFinished(true)。
        stop()
        val session = synchronized(lock) {
            if (released) {
                null
            } else {
                Session(++nextId, listener).also { current = it }
            }
        }
        if (session == null) {
            deliverError(listener, "TTS 播放器已释放")
            return false
        }
        return try {
            Thread({ runSession(session, clip, wavBytes) }, "SpaceTtsPlayer-${session.id}").start()
            true
        } catch (e: Exception) {
            detach(session)
            finishSession(session, interrupted = false, error = "无法启动 TTS 播放线程：${e.message ?: e.javaClass.simpleName}")
            false
        }
    }

    /** 立即停止当前播放；可在主线程调用。正在播放的会话只回调一次 `onTtsFinished(true)`。 */
    fun stop() {
        val session = synchronized(lock) {
            val active = current
            current = null
            active
        } ?: return
        session.interrupted = true
        releaseTrack(session)
        abandonFocus(session)
        finishSession(session, interrupted = true, error = null)
    }

    /** 等价于 [stop] 并标记释放；此后 [play] 一律返回 false 并回调 onTtsError。可重复调用。 */
    fun release() {
        synchronized(lock) { released = true }
        stop()
    }

    // --- 播放线程 ------------------------------------------------------------------------------

    private fun runSession(session: Session, clip: WavClip, pcm: ByteArray) {
        try {
            if (session.interrupted || session.isTerminated()) return
            val channelMask = if (clip.channels == 1) AudioFormat.CHANNEL_OUT_MONO else AudioFormat.CHANNEL_OUT_STEREO
            val minBufferBytes = AudioTrack.getMinBufferSize(
                clip.sampleRate,
                channelMask,
                AudioFormat.ENCODING_PCM_16BIT,
            )
            if (minBufferBytes <= 0) {
                throw IllegalStateException("AudioTrack 不支持该音频格式（${clip.sampleRate} Hz / ${clip.channels} 声道）")
            }
            val blockFrames = max(1, clip.sampleRate * BLOCK_MS / 1000)
            val blockBytes = blockFrames * clip.bytesPerFrame
            val bufferBytes = max(minBufferBytes, blockBytes * 2)
            val attributes = mediaAttributes()
            val track = AudioTrack.Builder()
                .setAudioAttributes(attributes)
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(clip.sampleRate)
                        .setChannelMask(channelMask)
                        .build()
                )
                .setBufferSizeInBytes(bufferBytes)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build()
            if (track.state != AudioTrack.STATE_INITIALIZED) {
                val state = track.state
                runCatching { track.release() }
                throw IllegalStateException("AudioTrack 初始化失败（state=$state）")
            }
            session.track.set(track)
            if (session.interrupted || session.isTerminated()) return
            acquireFocus(session, attributes)
            if (session.interrupted || session.isTerminated()) return
            track.play()
            if (track.playState != AudioTrack.PLAYSTATE_PLAYING) {
                throw IllegalStateException("AudioTrack 无法开始播放（playState=${track.playState}）")
            }
            if (!notifyStarted(session)) return

            val dataStart = clip.dataOffset
            val dataEnd = clip.dataOffset + clip.dataBytes
            var cursor = dataStart
            while (cursor < dataEnd) {
                if (session.interrupted || session.isTerminated()) return
                val remaining = dataEnd - cursor
                val count = min(blockBytes, remaining)
                // 只写整帧；data 块尾部不足一帧的残留字节忽略。
                val aligned = count - (count % clip.bytesPerFrame)
                if (aligned <= 0) break
                val level = blockRms(pcm, cursor, aligned, clip.channels)
                val written = track.write(pcm, cursor, aligned)
                if (session.interrupted || session.isTerminated()) return
                if (written != aligned) {
                    throw IllegalStateException("AudioTrack 写入失败（$written/$aligned 字节）")
                }
                notifyAmplitude(session, level)
                cursor += aligned
            }
            if (session.interrupted || session.isTerminated()) return
            waitForPlaybackTail(session, track, clip.totalFrames, bufferBytes, clip)
            if (session.interrupted || session.isTerminated()) return
            releaseTrack(session)
            abandonFocus(session)
            finishSession(session, interrupted = false, error = null)
        } catch (t: Throwable) {
            if (!session.interrupted && !session.isTerminated()) {
                Log.w(TAG, "playback failed: ${t.message ?: t.javaClass.simpleName}")
                releaseTrack(session)
                abandonFocus(session)
                finishSession(session, interrupted = false, error = "TTS 播放失败：${t.message ?: t.javaClass.simpleName}")
            } else {
                Log.d(TAG, "playback abandoned after interruption: ${t.message ?: t.javaClass.simpleName}")
            }
        } finally {
            releaseTrack(session)
            abandonFocus(session)
        }
    }

    /** 等 AudioTrack 把已写入缓冲的尾部播完（最多约缓冲时长 + 500ms），避免正常结束过早截断尾音。 */
    private fun waitForPlaybackTail(
        session: Session,
        track: AudioTrack,
        totalFrames: Int,
        bufferBytes: Int,
        clip: WavClip,
    ) {
        val bytesPerSecond = clip.sampleRate.toLong() * clip.bytesPerFrame
        val tailMs = if (bytesPerSecond > 0) bufferBytes * 1000L / bytesPerSecond + 500L else 1000L
        val deadline = SystemClock.elapsedRealtime() + tailMs
        val targetFrames = totalFrames.toLong()
        while (!session.interrupted && !session.isTerminated()) {
            val head = track.playbackHeadPosition.toLong() and 0xffffffffL
            if (head >= targetFrames) return
            if (SystemClock.elapsedRealtime() >= deadline) return
            try {
                Thread.sleep(10L)
            } catch (e: InterruptedException) {
                Thread.currentThread().interrupt()
                return
            }
        }
    }

    // --- 会话终态 / 回调 ------------------------------------------------------------------------

    private fun notifyStarted(session: Session): Boolean = synchronized(session) {
        if (session.interrupted || session.isTerminated()) return false
        runCatching { session.listener.onTtsStarted() }
            .onFailure { Log.w(TAG, "onTtsStarted threw: ${it.message ?: it.javaClass.simpleName}") }
        true
    }

    private fun notifyAmplitude(session: Session, level: Float) {
        synchronized(session) {
            if (session.interrupted || session.isTerminated()) return
            val clamped = if (level.isFinite()) level.coerceIn(0f, 1f) else 0f
            runCatching { session.listener.onTtsAmplitude(clamped) }
                .onFailure { Log.w(TAG, "onTtsAmplitude threw: ${it.message ?: it.javaClass.simpleName}") }
        }
    }

    /** 投递唯一终态回调（finished 或 error）；同一会话只有第一个调用者生效。 */
    private fun finishSession(session: Session, interrupted: Boolean, error: String?) {
        synchronized(session) {
            if (!session.terminated.compareAndSet(false, true)) return
            detach(session)
            runCatching {
                if (error != null) {
                    session.listener.onTtsError(error)
                } else {
                    session.listener.onTtsFinished(interrupted)
                }
            }.onFailure { Log.w(TAG, "terminal callback threw: ${it.message ?: it.javaClass.simpleName}") }
        }
    }

    private fun detach(session: Session) {
        synchronized(lock) {
            if (current === session) current = null
        }
    }

    private fun deliverError(listener: Listener, message: String) {
        runCatching { listener.onTtsError(message) }
            .onFailure { Log.w(TAG, "onTtsError threw: ${it.message ?: it.javaClass.simpleName}") }
    }

    // --- 资源（AudioTrack / 音频焦点） -----------------------------------------------------------

    private fun mediaAttributes(): AudioAttributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()

    /** 请求 AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK；未授予/异常一律忽略，不阻止播放。 */
    private fun acquireFocus(session: Session, attributes: AudioAttributes) {
        val manager = audioManager ?: return
        val request = runCatching {
            AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                .setAudioAttributes(attributes)
                .setAcceptsDelayedFocusGain(false)
                .setWillPauseWhenDucked(false)
                .build()
        }.getOrNull() ?: return
        val result = runCatching { manager.requestAudioFocus(request) }
            .getOrDefault(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
        if (result != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) {
            Log.d(TAG, "audio focus not granted (result=$result), continue playback")
            return
        }
        session.focusRequest.set(request)
        // stop() 可能已在 request 期间抢先做过 abandon：这里再检查一次，避免焦点泄漏。
        if (session.interrupted || session.isTerminated()) abandonFocus(session)
    }

    private fun abandonFocus(session: Session) {
        val request = session.focusRequest.getAndSet(null) ?: return
        val manager = audioManager ?: return
        runCatching { manager.abandonAudioFocusRequest(request) }
    }

    /** 取出并释放会话持有的 AudioTrack；stop() 与播放线程 finally 竞争时只有一方真正释放。 */
    private fun releaseTrack(session: Session) {
        val track = session.track.getAndSet(null) ?: return
        // 立即停止语义：pause + flush 丢弃未播数据，再 stop/release；各步单独容错。
        runCatching { track.pause() }
        runCatching { track.flush() }
        runCatching { track.stop() }
        runCatching { track.release() }
    }

    private class Session(val id: Long, val listener: Listener) {
        val terminated = AtomicBoolean(false)

        @Volatile
        var interrupted: Boolean = false

        val track = AtomicReference<AudioTrack?>(null)
        val focusRequest = AtomicReference<AudioFocusRequest?>(null)

        fun isTerminated(): Boolean = terminated.get()
    }

    private companion object {
        const val TAG = "SpaceTtsPlayer"
        /** 每块约 60ms（50-100ms 区间内），每块回调一次 onTtsAmplitude。 */
        const val BLOCK_MS = 60
    }
}

// --- WAV 解析（RIFF/WAVE，16-bit PCM，单/双声道） -------------------------------------------------

private class WavClip(
    val sampleRate: Int,
    val channels: Int,
    val dataOffset: Int,
    val dataBytes: Int,
) {
    val bytesPerFrame: Int = channels * 2
    val totalFrames: Int = dataBytes / bytesPerFrame
}

/** 遍历 RIFF chunk 找 fmt 与 data；任何不满足 16-bit PCM 单/双声道契约的输入都抛 IllegalArgumentException。 */
private fun parsePcmWav(bytes: ByteArray): WavClip {
    if (bytes.size < 12 ||
        ascii(bytes, 0) != "RIFF" ||
        ascii(bytes, 8) != "WAVE"
    ) {
        throw IllegalArgumentException("不是合法的 WAV 文件（缺少 RIFF/WAVE 头）")
    }
    var audioFormat = -1
    var channels = 0
    var sampleRate = 0
    var bitsPerSample = 0
    var fmtFound = false
    var dataFound = false
    var dataOffset = -1
    var dataBytes = 0
    var offset = 12
    while (offset + 8 <= bytes.size) {
        val chunkId = ascii(bytes, offset)
        val chunkSize = readS32(bytes, offset + 4).toLong() and 0xffffffffL
        val chunkStart = offset + 8
        val available = (bytes.size - chunkStart).toLong()
        when (chunkId) {
            "fmt " -> {
                if (chunkSize < 16L || chunkSize > available) {
                    throw IllegalArgumentException("WAV fmt 块非法（size=$chunkSize）")
                }
                audioFormat = readU16(bytes, chunkStart)
                channels = readU16(bytes, chunkStart + 2)
                sampleRate = readS32(bytes, chunkStart + 4)
                bitsPerSample = readU16(bytes, chunkStart + 14)
                fmtFound = true
            }
            "data" -> {
                if (chunkSize > available) {
                    throw IllegalArgumentException("WAV data 块被截断（声明 $chunkSize 字节，实际 $available 字节）")
                }
                dataOffset = chunkStart
                dataBytes = chunkSize.toInt()
                dataFound = true
            }
        }
        val next = chunkStart.toLong() + chunkSize + (chunkSize and 1L)
        if (next > bytes.size.toLong()) break
        offset = next.toInt()
    }
    if (!fmtFound) throw IllegalArgumentException("WAV 缺少 fmt 块")
    if (!dataFound) throw IllegalArgumentException("WAV 缺少 data 块")
    if (audioFormat != 1) throw IllegalArgumentException("仅支持 PCM WAV（audioFormat=$audioFormat）")
    if (channels != 1 && channels != 2) throw IllegalArgumentException("仅支持单声道或双声道 WAV（channels=$channels）")
    if (bitsPerSample != 16) throw IllegalArgumentException("仅支持 16-bit PCM WAV（bitsPerSample=$bitsPerSample）")
    if (sampleRate !in 4_000..192_000) throw IllegalArgumentException("WAV 采样率非法（$sampleRate Hz）")
    val clip = WavClip(sampleRate, channels, dataOffset, dataBytes)
    if (clip.totalFrames <= 0) throw IllegalArgumentException("WAV 音频数据为空")
    return clip
}

/** 计算 [offset, offset+byteCount) 内整帧 PCM 的 RMS（双声道按 (L+R)/2 混合），结果限制在 0..1。 */
private fun blockRms(bytes: ByteArray, offset: Int, byteCount: Int, channels: Int): Float {
    val frameBytes = channels * 2
    val frames = byteCount / frameBytes
    if (frames <= 0) return 0f
    var sumSquares = 0.0
    var pos = offset
    for (i in 0 until frames) {
        val left = readS16(bytes, pos) / 32768f
        val mono = if (channels == 2) (left + readS16(bytes, pos + 2) / 32768f) * 0.5f else left
        sumSquares += mono.toDouble() * mono.toDouble()
        pos += frameBytes
    }
    val rms = sqrt(sumSquares / frames).toFloat()
    return if (rms.isFinite()) rms.coerceIn(0f, 1f) else 0f
}

private fun ascii(bytes: ByteArray, offset: Int): String =
    String(bytes, offset, 4, Charsets.US_ASCII)

private fun readU16(bytes: ByteArray, offset: Int): Int =
    (bytes[offset].toInt() and 0xff) or ((bytes[offset + 1].toInt() and 0xff) shl 8)

private fun readS16(bytes: ByteArray, offset: Int): Int =
    ((bytes[offset].toInt() and 0xff) or (bytes[offset + 1].toInt() shl 8)).toShort().toInt()

private fun readS32(bytes: ByteArray, offset: Int): Int =
    (bytes[offset].toInt() and 0xff) or
        ((bytes[offset + 1].toInt() and 0xff) shl 8) or
        ((bytes[offset + 2].toInt() and 0xff) shl 16) or
        ((bytes[offset + 3].toInt() and 0xff) shl 24)
