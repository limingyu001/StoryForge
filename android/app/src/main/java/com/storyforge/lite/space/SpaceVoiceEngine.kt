package com.storyforge.lite.space

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AudioEffect
import android.media.audiofx.NoiseSuppressor
import android.util.Log
import com.storyforge.lite.analysis.AnalysisConfig
import com.storyforge.lite.data.StoryForgePaths
import kotlin.math.max

/** 拾音模式：NORMAL 常听；BARGE_IN 用于 TTS 播报/思考期间的打断监听（更高阈值、更长起始，见 [SpaceVoiceSegmenter.BARGE_IN]）。 */
enum class Mode { NORMAL, BARGE_IN }

/**
 * 空间常听拾音引擎（16 kHz / 单声道 / PCM16 → Silero 流式 VAD → 语音分段）。
 *
 * 线程模型：
 * - [start] 启动一个专用后台线程（线程名 `SpaceVoiceEngine`），所有 `AudioRecord.read`、VAD 推理、分段与回调都在该线程完成；
 * - 回调（[onSpeechStart]/[onSpeechEnd]/[onUtterance]/[onError]）均在后台音频线程触发，调用方自行切主线程；
 *   回调抛出的异常会被吞掉并记日志，不会终止拾音；
 * - [mode]/[setMode] 可在任意线程调用：通过 [segmenterLock] 与音频线程的 `accept` 互斥，并重置两个分段器；
 * - [setPaused]/[stop] 只写易失标志：暂停时由音频线程释放 AudioRecord，恢复（或每段新拾音开始）时重置分段器与 VAD 状态；
 * - [stop] 置 `running=false`、等待音频线程退出（最多 500 ms），随后幂等地释放 AudioRecord 并关闭 [SpaceStreamingVad]；
 *   若线程在 500 ms 内未退出（例如首次加载 ONNX 模型），则由该线程退出时在 finally 中完成释放与关闭，避免并发关闭正在推理的会话。
 *
 * 失败处理（不崩溃，均上报一次 onError 并结束本次运行）：
 * - 打不开麦克风 / 读取错误：`无法打开麦克风：...` / `无法读取麦克风：...`；
 * - VAD 模型或分段推理异常：`语音检测失败：...`。
 */
class SpaceVoiceEngine(
    context: Context,
    private val paths: StoryForgePaths,
    private val onSpeechStart: () -> Unit,
    private val onSpeechEnd: () -> Unit,
    private val onUtterance: (FloatArray) -> Unit,
    private val onError: (String) -> Unit,
) {
    private val appContext: Context = context.applicationContext
    private val vad = SpaceStreamingVad(appContext, paths)

    private val lifecycleLock = Any()
    private val segmenterLock = Any()
    private val recordLock = Any()

    private val normalSegmenter = SpaceVoiceSegmenter(SpaceVoiceSegmenter.NORMAL)
    private val bargeInSegmenter = SpaceVoiceSegmenter(SpaceVoiceSegmenter.BARGE_IN)

    @Volatile
    private var modeValue: Mode = Mode.NORMAL

    /** 当前拾音模式（易失读）。 */
    val currentMode: Mode
        get() = modeValue

    @Volatile
    private var paused: Boolean = false

    @Volatile
    private var running: Boolean = false

    /** 仅由 [start] / 音频线程 finally 写，读写时持有 [lifecycleLock]。 */
    private var thread: Thread? = null

    /** 仅受 [recordLock] 保护。 */
    private var activeRecord: AudioRecord? = null
    private var echoCanceler: AcousticEchoCanceler? = null
    private var noiseSuppressor: NoiseSuppressor? = null

    /** 音频线程复用的 PCM16 字节缓冲（512 采样 = 1024 字节）。 */
    private val pcmBytes = ByteArray(CHUNK_BYTES)

    /** 音频线程复用的浮点块（送 VAD 与分段器；分段器内部会 copyOf，安全复用）。 */
    private val chunk = FloatArray(CHUNK_SAMPLES)

    /** 拾音线程是否仍在运行。 */
    val isRunning: Boolean
        get() = running

    /** 启动拾音线程；已运行时忽略。 */
    fun start() {
        val worker = synchronized(lifecycleLock) {
            if (running) return
            running = true
            Thread({ runLoop() }, THREAD_NAME).also { thread = it }
        }
        try {
            worker.start()
        } catch (e: Exception) {
            synchronized(lifecycleLock) {
                if (thread === worker) thread = null
            }
            running = false
            reportError("无法启动拾音线程：${e.message ?: e.javaClass.simpleName}")
        }
    }

    /** 同步更新拾音模式并重置分段器（丢弃进行中的候选/语音段）。 */
    fun setMode(mode: Mode) {
        synchronized(segmenterLock) {
            modeValue = mode
            normalSegmenter.reset()
            bargeInSegmenter.reset()
        }
    }

    /** 暂停（true）时由音频线程释放 AudioRecord，真正不占用麦克风；恢复（false）时重置分段器与 VAD 状态。 */
    fun setPaused(paused: Boolean) {
        this.paused = paused
    }

    /** 停止拾音：置 `running=false`，join 音频线程（最多 500 ms），释放 AudioRecord 并关闭 VAD。可重复调用。 */
    fun stop() {
        running = false
        val worker = synchronized(lifecycleLock) { thread }
        if (worker != null && worker !== Thread.currentThread()) {
            runCatching { worker.join(JOIN_TIMEOUT_MS) }
        }
        // 幂等释放：线程已退出时是空操作；线程被阻塞在 read 时释放 Record 可将其唤醒（stop 场景下不会与推理并发）。
        releaseRecord()
        // 只有音频线程确实已结束才在这里关闭 VAD；否则由线程 finally 关闭，避免关掉正在推理的会话。
        if (worker == null || !worker.isAlive) {
            closeVad()
        }
    }

    // --- 音频线程 ------------------------------------------------------------------------------

    private fun runLoop() {
        // 每次（重新）开始采集前重置分段器与 VAD 状态：首次启动、暂停恢复、重新 start 都走这里。
        var needsReset = true
        try {
            while (running) {
                if (paused) {
                    releaseRecord()
                    needsReset = true
                    sleepQuietly(PAUSE_POLL_MS)
                    continue
                }
                if (needsReset) {
                    resetPipeline()
                    needsReset = false
                }
                val active = currentRecord() ?: openRecord()
                if (active == null) {
                    // openRecord 已上报 onError("无法打开麦克风：...")
                    running = false
                    break
                }
                if (!running) break
                if (paused) {
                    needsReset = true
                    continue
                }

                val bytesRead = try {
                    active.read(pcmBytes, 0, pcmBytes.size)
                } catch (e: Exception) {
                    if (!running) {
                        Log.d(TAG, "read aborted after stop: ${e.message ?: e.javaClass.simpleName}")
                        break
                    }
                    reportError("无法读取麦克风：${e.message ?: e.javaClass.simpleName}")
                    running = false
                    break
                }
                if (!running) break
                if (paused) {
                    needsReset = true
                    continue
                }
                if (bytesRead < 0) {
                    reportError("无法读取麦克风：错误码 $bytesRead")
                    running = false
                    break
                }
                if (bytesRead == 0) continue

                // PCM16（小端）→ FloatArray(512)：/32768f；短读补零，不足一个采样的尾部字节忽略。
                val samplesRead = bytesRead / 2
                for (i in 0 until samplesRead) {
                    val lo = pcmBytes[i * 2].toInt() and 0xff
                    val hi = pcmBytes[i * 2 + 1].toInt() shl 8
                    chunk[i] = (lo or hi).toShort() / 32768f
                }
                for (i in samplesRead until CHUNK_SAMPLES) chunk[i] = 0f

                var outcome: SpaceVoiceSegmentOutcome = SpaceVoiceSegmentOutcome.None
                try {
                    val probability = vad.probability(chunk)
                    outcome = synchronized(segmenterLock) {
                        val segmenter = if (currentMode == Mode.BARGE_IN) bargeInSegmenter else normalSegmenter
                        segmenter.accept(chunk, probability)
                    }
                } catch (e: Exception) {
                    if (!running) break
                    Log.w(TAG, "vad failed: ${e.message ?: e.javaClass.simpleName}", e)
                    reportError("语音检测失败：${e.message ?: e.javaClass.simpleName}")
                    running = false
                    break
                }

                when (outcome) {
                    SpaceVoiceSegmentOutcome.SpeechStarted -> dispatch("onSpeechStart") { onSpeechStart() }
                    is SpaceVoiceSegmentOutcome.Utterance -> {
                        dispatch("onSpeechEnd") { onSpeechEnd() }
                        val utterance = outcome.samples
                        dispatch("onUtterance") { onUtterance(utterance) }
                    }
                    SpaceVoiceSegmentOutcome.None -> Unit
                }
            }
        } catch (t: Throwable) {
            // 兜底：后台线程绝不能让未捕获异常冒出去杀进程。
            if (running) {
                Log.e(TAG, "voice loop failed: ${t.message ?: t.javaClass.simpleName}", t)
                running = false
                reportError("语音检测失败：${t.message ?: t.javaClass.simpleName}")
            }
        } finally {
            releaseRecord()
            closeVad()
            running = false
            synchronized(lifecycleLock) {
                if (thread === Thread.currentThread()) thread = null
            }
        }
    }

    private fun resetPipeline() {
        runCatching { vad.reset() }
        synchronized(segmenterLock) {
            normalSegmenter.reset()
            bargeInSegmenter.reset()
        }
    }

    private fun closeVad() {
        runCatching { vad.close() }
    }

    private fun dispatch(name: String, action: () -> Unit) {
        try {
            action()
        } catch (t: Throwable) {
            Log.w(TAG, "$name callback threw: ${t.message ?: t.javaClass.simpleName}")
        }
    }

    private fun reportError(message: String) {
        Log.w(TAG, message)
        dispatch("onError") { onError(message) }
    }

    private fun sleepQuietly(ms: Long) {
        try {
            Thread.sleep(ms)
        } catch (e: InterruptedException) {
            // 本线程不使用 interrupt 作为停止信号（用 running 标志）；吞掉即可。
            Log.d(TAG, "sleep interrupted")
        }
    }

    // --- 麦克风（AudioRecord + 音效） -------------------------------------------------------------

    private fun currentRecord(): AudioRecord? = synchronized(recordLock) { activeRecord }

    @SuppressLint("MissingPermission")
    private fun openRecord(): AudioRecord? {
        val minBufferBytes = try {
            AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        } catch (e: Exception) {
            Log.w(TAG, "getMinBufferSize failed: ${e.message ?: e.javaClass.simpleName}")
            AudioRecord.ERROR
        }
        if (minBufferBytes <= 0) {
            if (running) reportError("无法打开麦克风：设备不支持 $SAMPLE_RATE Hz 单声道 PCM16 录音（minBuffer=$minBufferBytes）")
            return null
        }
        val bufferBytes = max(minBufferBytes, MIN_BUFFER_BYTES)

        var lastFailure: Throwable? = null
        var created: AudioRecord? = null
        for (source in MIC_SOURCES) {
            try {
                val candidate = buildRecord(source, bufferBytes)
                if (candidate != null) {
                    created = candidate
                    break
                }
            } catch (e: SecurityException) {
                lastFailure = e
                Log.w(TAG, "AudioRecord source=$source denied: ${e.message ?: e.javaClass.simpleName}")
            } catch (e: Exception) {
                lastFailure = e
                Log.w(TAG, "AudioRecord source=$source failed: ${e.message ?: e.javaClass.simpleName}")
            }
        }
        val record = created
        if (record == null) {
            val reason = lastFailure?.let { e ->
                e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName
            } ?: "AudioRecord 初始化失败"
            if (running) reportError("无法打开麦克风：$reason")
            return null
        }

        try {
            record.startRecording()
        } catch (e: Exception) {
            runCatching { record.release() }
            if (running) reportError("无法打开麦克风：${e.message ?: e.javaClass.simpleName}")
            return null
        }
        if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
            runCatching { record.release() }
            if (running) reportError("无法打开麦克风：麦克风未进入录音状态")
            return null
        }
        if (!running) {
            // 打开期间已 stop：不再发布/启用音效，直接释放。
            runCatching { record.stop() }
            runCatching { record.release() }
            return null
        }

        // 先启用音效（内部使用 sessionId），再发布给停止/暂停路径，避免与 release 竞争。
        val effects = setupEffects(record)
        synchronized(recordLock) {
            activeRecord = record
            echoCanceler = effects.first
            noiseSuppressor = effects.second
        }
        Log.d(TAG, "mic opened source=${record.audioSource} sampleRate=$SAMPLE_RATE aec=${effects.first != null} ns=${effects.second != null}")
        return record
    }

    /** 用 AudioRecord.Builder 构造并校验初始化状态；未初始化返回 null（已释放）。 */
    private fun buildRecord(source: Int, bufferBytes: Int): AudioRecord? {
        val candidate = AudioRecord.Builder()
            .setAudioSource(source)
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(SAMPLE_RATE)
                    .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                    .build()
            )
            .setBufferSizeInBytes(bufferBytes)
            .build()
        if (candidate.state != AudioRecord.STATE_INITIALIZED) {
            val state = candidate.state
            runCatching { candidate.release() }
            Log.w(TAG, "AudioRecord not initialized for source=$source (state=$state)")
            return null
        }
        return candidate
    }

    /** 可用时创建并启用 AcousticEchoCanceler 与 NoiseSuppressor；失败一律忽略。 */
    private fun setupEffects(record: AudioRecord): Pair<AcousticEchoCanceler?, NoiseSuppressor?> {
        val aec: AcousticEchoCanceler? = if (runCatching { AcousticEchoCanceler.isAvailable() }.getOrDefault(false)) {
            val effect = runCatching { AcousticEchoCanceler.create(record.audioSessionId) }.getOrNull()
            if (effect != null && applyEffect(effect)) {
                effect
            } else {
                runCatching { effect?.release() }
                null
            }
        } else null
        val ns: NoiseSuppressor? = if (runCatching { NoiseSuppressor.isAvailable() }.getOrDefault(false)) {
            val effect = runCatching { NoiseSuppressor.create(record.audioSessionId) }.getOrNull()
            if (effect != null && applyEffect(effect)) {
                effect
            } else {
                runCatching { effect?.release() }
                null
            }
        } else null
        return aec to ns
    }

    private fun applyEffect(effect: AudioEffect): Boolean {
        if (runCatching { effect.enabled = true }.isFailure) return false
        return runCatching { effect.enabled }.getOrDefault(false)
    }

    /** 幂等释放音效与 AudioRecord（任意线程安全调用）。 */
    private fun releaseRecord() {
        val snapshot = synchronized(recordLock) {
            val taken = Triple(activeRecord, echoCanceler, noiseSuppressor)
            activeRecord = null
            echoCanceler = null
            noiseSuppressor = null
            taken
        }
        val record = snapshot.first
        val aec = snapshot.second
        val ns = snapshot.third
        if (record == null && aec == null && ns == null) return
        runCatching { aec?.release() }
        runCatching { ns?.release() }
        if (record != null) {
            runCatching { record.stop() }
            runCatching { record.release() }
        }
        Log.d(TAG, "mic released")
    }

    private companion object {
        const val TAG = "SpaceVoiceEngine"
        const val THREAD_NAME = "SpaceVoiceEngine"
        const val SAMPLE_RATE = AnalysisConfig.VAD_SAMPLE_RATE
        const val CHUNK_SAMPLES = AnalysisConfig.VAD_CHUNK_SAMPLES
        const val CHUNK_BYTES = CHUNK_SAMPLES * 2
        /** 录制缓冲至少 8 块（512*2*8 = 8192 字节），且不小于系统最小缓冲。 */
        const val MIN_BUFFER_BYTES = CHUNK_BYTES * 8
        const val PAUSE_POLL_MS = 20L
        const val JOIN_TIMEOUT_MS = 500L
        /** 优先 VOICE_COMMUNICATION（带听筒/回声消除通路），失败回退 MIC。 */
        val MIC_SOURCES = intArrayOf(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            MediaRecorder.AudioSource.MIC,
        )
    }
}
