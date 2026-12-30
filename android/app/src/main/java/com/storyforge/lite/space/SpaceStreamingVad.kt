package com.storyforge.lite.space

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import ai.onnxruntime.TensorInfo
import android.content.Context
import com.storyforge.lite.analysis.AnalysisConfig
import com.storyforge.lite.data.StoryForgePaths
import java.io.Closeable
import java.io.File
import java.io.FileOutputStream
import java.nio.FloatBuffer
import java.nio.LongBuffer

/**
 * 常听拾音用的流式 Silero VAD（与 [com.storyforge.lite.analysis.SileroVadEngine] 同一模型契约）：
 * - 模型 `<dataDir>/models/silero_vad.onnx`，缺失/过小时从 `assets/models/silero_vad.onnx` 解压（临时文件原子改名）；
 * - 每块 512 采样（32ms @16kHz）；输入 `input[1,576] = prevContext[64] + samples[512]`；
 * - 循环状态 `state[2,1,128]`、采样率 `sr`（标量或 `[1]`，按模型输入形状适配）；
 * - 输出 `[prob, nextState]`：返回本块语音概率，并把 nextState 与当前块最后 64 个采样写回内部状态；
 * - `state`/`prevContext` 跨块维护，调用 [reset] 清零。
 *
 * 推理必须在单线程调用（音频线程），内部不加推理锁；初始化与 [close] 互斥，避免释放时与建会话并发。
 * 推理异常原样向上抛，由调用方（[SpaceVoiceEngine]）上报并停止。
 */
class SpaceStreamingVad(
    private val context: Context,
    private val paths: StoryForgePaths,
) : Closeable {
    @Volatile
    private var env: OrtEnvironment? = null

    @Volatile
    private var options: OrtSession.SessionOptions? = null

    @Volatile
    private var session: OrtSession? = null

    @Volatile
    private var outputNames: Set<String> = emptySet()

    /** 模型 `sr` 输入为标量形状（[]）时为 true；为 `[1]` 时为 false（同 SileroVadEngine）。 */
    @Volatile
    private var srIsScalar: Boolean = true

    /** Silero 循环状态，展平为 [2,1,128]。 */
    private val state = FloatArray(STATE_SIZE)

    /** 上一块最后 [CONTEXT_SAMPLES] 个采样。 */
    private val prevContext = FloatArray(CONTEXT_SAMPLES)

    /** 每次推理复用的输入缓冲：[prevContext 64] + [samples 512]。 */
    private val input = FloatArray(INPUT_SIZE)

    /**
     * 输入恰好 [CHUNK_SAMPLES]（512）个 [-1,1] 采样，返回本块语音概率（0..1）。
     *
     * @throws IllegalArgumentException 采样数不是 512
     */
    fun probability(samples: FloatArray): Float {
        require(samples.size == CHUNK_SAMPLES) {
            "SpaceStreamingVad 需要 $CHUNK_SAMPLES 个采样（实际 ${samples.size}）"
        }
        val ort = ensureSession()
        val environment = env ?: error("OrtEnvironment 未初始化")
        System.arraycopy(prevContext, 0, input, 0, CONTEXT_SAMPLES)
        System.arraycopy(samples, 0, input, CONTEXT_SAMPLES, CHUNK_SAMPLES)

        val inputTensor = OnnxTensor.createTensor(
            environment,
            FloatBuffer.wrap(input),
            longArrayOf(1, INPUT_SIZE.toLong()),
        )
        val stateTensor = OnnxTensor.createTensor(
            environment,
            FloatBuffer.wrap(state),
            longArrayOf(2, 1, 128),
        )
        val srTensor = if (srIsScalar) {
            OnnxTensor.createTensor(environment, LongBuffer.wrap(longArrayOf(SAMPLE_RATE.toLong())), longArrayOf())
        } else {
            OnnxTensor.createTensor(environment, LongBuffer.wrap(longArrayOf(SAMPLE_RATE.toLong())), longArrayOf(1))
        }
        try {
            ort.run(
                mapOf("input" to inputTensor, "state" to stateTensor, "sr" to srTensor),
                outputNames,
            ).use { result ->
                val output = result.get(0) as? OnnxTensor ?: error("Silero VAD 未输出概率张量")
                val buffer = output.floatBuffer
                val value = if (buffer.hasRemaining()) buffer.get(0) else 0f
                val nextState = result.get(1) as? OnnxTensor ?: error("Silero VAD 未输出 nextState")
                nextState.floatBuffer.get(state, 0, state.size)
                // 只有本次推理成功后才推进 prevContext，保证 state 与 context 同步。
                System.arraycopy(samples, CHUNK_SAMPLES - CONTEXT_SAMPLES, prevContext, 0, CONTEXT_SAMPLES)
                return value
            }
        } finally {
            runCatching { inputTensor.close() }
            runCatching { stateTensor.close() }
            runCatching { srTensor.close() }
        }
    }

    /** 清空循环状态与上下文（每段新拾音/恢复拾音前调用）。 */
    fun reset() {
        state.fill(0f)
        prevContext.fill(0f)
    }

    /** 关闭 ONNX 会话与选项；可重复调用，失败忽略。 */
    @Synchronized
    override fun close() {
        val oldSession = session
        session = null
        outputNames = emptySet()
        runCatching { oldSession?.close() }
        val oldOptions = options
        options = null
        runCatching { oldOptions?.close() }
        reset()
    }

    private fun ensureSession(): OrtSession = session ?: createSession()

    @Synchronized
    private fun createSession(): OrtSession {
        session?.let { return it }
        val environment = env ?: OrtEnvironment.getEnvironment().also { env = it }
        val opts = options ?: OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(1)
            setInterOpNumThreads(1)
            setOptimizationLevel(OrtSession.SessionOptions.OptLevel.BASIC_OPT)
        }.also { options = it }
        val modelFile = ensureModel()
        val created = environment.createSession(modelFile.absolutePath, opts)
        val srShape = (created.inputInfo["sr"]?.info as? TensorInfo)?.shape
        srIsScalar = srShape == null || srShape.isEmpty()
        outputNames = created.outputNames
        session = created
        return created
    }

    /** 与 SileroVadEngine.ensureModel 相同：>1MB 直接复用；否则从 assets 解压到临时文件后原子改名。 */
    private fun ensureModel(): File {
        val target = File(paths.dataDir, "models/silero_vad.onnx")
        if (target.isFile && target.length() > 1_000_000L) return target
        target.parentFile?.mkdirs()
        val temp = File(target.parentFile, target.name + ".tmp")
        try {
            context.assets.open("models/silero_vad.onnx").use { input ->
                FileOutputStream(temp).use { output ->
                    input.copyTo(output)
                    output.flush()
                    output.fd.sync()
                }
            }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                temp.copyTo(target, overwrite = true)
                temp.delete()
            }
        } finally {
            if (temp.exists()) temp.delete()
        }
        return target
    }

    private companion object {
        const val CHUNK_SAMPLES = AnalysisConfig.VAD_CHUNK_SAMPLES
        const val CONTEXT_SAMPLES = AnalysisConfig.VAD_CONTEXT_SAMPLES
        const val INPUT_SIZE = CONTEXT_SAMPLES + CHUNK_SAMPLES
        const val STATE_SIZE = 2 * 128
        const val SAMPLE_RATE = AnalysisConfig.VAD_SAMPLE_RATE
    }
}
