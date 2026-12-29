package com.storyforge.lite.editing

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.text.SimpleDateFormat
import java.util.Base64
import java.util.Date
import java.util.Locale
import kotlin.math.PI
import kotlin.math.max
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * Pure (Android-free, JVM-testable) helpers for P16 audio studio: strict WAV parsing/validation for
 * recordings and TTS output, PC-compatible file naming, MiMo TTS payload/response conversion.
 */
object AudioStudioSupport {
    const val MAX_RECORDING_BYTES = 100L * 1024 * 1024
    const val MAX_RECORDING_DURATION_MS = 600_000
    const val RECORDING_SAMPLE_RATE = 48_000
    const val RECORDING_BITS = 16
    val RECORDING_CHANNELS = setOf(1, 2)

    const val DEFAULT_RECORDING_STEM = "录音"
    const val DEFAULT_TTS_MAX_CHARS = 2000
    const val MAX_TTS_VOICE_CHARS = 64
    const val MAX_TTS_STYLE_CHARS = 500
    const val TTS_SNIPPET_CHARS = 20
    const val MAX_FILE_NAME_CHARS = 100
    const val DEFAULT_TTS_VOICE = "mimo_default"
    const val TTS_STEM_PREFIX = "配音"

    data class WavInfo(
        val durationMs: Int,
        val sampleRate: Int,
        val channels: Int,
        val bitsPerSample: Int,
        val frames: Long,
        val dataBytes: Long,
    )

    data class AudioFileNaming(val stem: String, val fileName: String)

    data class TtsRequest(val text: String, val voice: String, val style: String?)

    class WavFormatException(message: String) : Exception(message)
    class AudioTooLargeException(message: String) : Exception(message)
    class AudioValidationException(val code: String, override val message: String) : Exception(message)
    class TtsResponseException(message: String) : Exception(message)

    private val json = Json { ignoreUnknownKeys = true }
    private val UNSAFE_NAME_CHARS = Regex("""[\\/:*?"<>|\x00-\x1f]""")
    private val WHITESPACE = Regex("""\s+""")

    // --- WAV parsing / validation --------------------------------------------

    fun isRiffWave(bytes: ByteArray): Boolean =
        bytes.size >= 12 &&
            String(bytes, 0, 4, Charsets.US_ASCII) == "RIFF" &&
            String(bytes, 8, 4, Charsets.US_ASCII) == "WAVE"

    /** Any valid PCM WAV (used for TTS output); rejects non-RIFF/WAVE, non-PCM, empty or truncated data. */
    fun parseWav(bytes: ByteArray): WavInfo {
        if (!isRiffWave(bytes)) {
            throw WavFormatException("不是合法的 WAV 文件（缺少 RIFF/WAVE 头）")
        }
        var audioFormat = -1
        var channels = 0
        var sampleRate = 0
        var bitsPerSample = 0
        var blockAlignFromFmt = 0
        var dataSize = -1L
        var fmtFound = false
        var dataFound = false
        var offset = 12
        while (offset + 8 <= bytes.size) {
            val chunkId = String(bytes, offset, 4, Charsets.US_ASCII)
            val chunkSize = u32(bytes, offset + 4)
            val chunkStart = offset + 8
            if (chunkSize < 0L || chunkSize > (bytes.size - chunkStart).toLong()) {
                throw WavFormatException("WAV 数据块被截断：$chunkId")
            }
            when (chunkId) {
                "fmt " -> {
                    if (chunkSize < 16L) throw WavFormatException("WAV fmt 块长度不足")
                    audioFormat = u16(bytes, chunkStart)
                    channels = u16(bytes, chunkStart + 2)
                    sampleRate = u32(bytes, chunkStart + 4).toInt()
                    blockAlignFromFmt = u16(bytes, chunkStart + 12)
                    bitsPerSample = u16(bytes, chunkStart + 14)
                    fmtFound = true
                }
                "data" -> {
                    dataSize = chunkSize
                    dataFound = true
                }
            }
            val advance = chunkSize + (chunkSize and 1L)
            val next = chunkStart.toLong() + advance
            offset = if (next > bytes.size) bytes.size else next.toInt()
        }
        if (!fmtFound) throw WavFormatException("WAV 缺少 fmt 块")
        if (!dataFound) throw WavFormatException("WAV 缺少 data 块")
        if (audioFormat != 1) throw WavFormatException("仅支持 PCM WAV（audioFormat=$audioFormat）")
        if (channels <= 0) throw WavFormatException("WAV 声道数非法")
        if (sampleRate <= 0) throw WavFormatException("WAV 采样率非法")
        if (bitsPerSample != 8 && bitsPerSample != 16 && bitsPerSample != 24 && bitsPerSample != 32) {
            throw WavFormatException("WAV 位深非法：$bitsPerSample")
        }
        val blockAlign = channels * (bitsPerSample / 8)
        if (blockAlign <= 0) throw WavFormatException("WAV blockAlign 非法")
        if (blockAlignFromFmt != 0 && blockAlignFromFmt != blockAlign) {
            throw WavFormatException("WAV blockAlign 非法")
        }
        if (dataSize <= 0L) throw WavFormatException("WAV 音频数据为空")
        val frames = dataSize / blockAlign
        if (frames <= 0L) throw WavFormatException("WAV 音频帧数为空")
        val durationMsLong = (frames * 1000L + sampleRate - 1L) / sampleRate
        if (durationMsLong <= 0L) throw WavFormatException("WAV 时长非法")
        val durationMs = if (durationMsLong > Int.MAX_VALUE.toLong()) Int.MAX_VALUE else durationMsLong.toInt()
        return WavInfo(durationMs, sampleRate, channels, bitsPerSample, frames, dataSize)
    }

    fun ensureRecordingSize(sizeBytes: Long) {
        if (sizeBytes > MAX_RECORDING_BYTES) {
            throw AudioTooLargeException("录音文件超过 100MB 上限")
        }
    }

    /** Strict recording WAV validation: 48 kHz / 16-bit / mono or stereo, <= 10 minutes, <= 100 MB. */
    fun parseRecordingWav(bytes: ByteArray): WavInfo {
        ensureRecordingSize(bytes.size.toLong())
        val info = parseWav(bytes)
        if (info.sampleRate != RECORDING_SAMPLE_RATE) {
            throw WavFormatException("录音格式不支持：采样率需为 $RECORDING_SAMPLE_RATE Hz（当前 ${info.sampleRate} Hz）")
        }
        if (info.bitsPerSample != RECORDING_BITS) {
            throw WavFormatException("录音格式不支持：位深需为 $RECORDING_BITS bit（当前 ${info.bitsPerSample} bit）")
        }
        if (info.channels !in RECORDING_CHANNELS) {
            throw WavFormatException("录音格式不支持：声道数需为 1 或 2（当前 ${info.channels}）")
        }
        if (info.frames * 1000L > MAX_RECORDING_DURATION_MS.toLong() * info.sampleRate.toLong()) {
            throw AudioValidationException(
                "RECORDING_TOO_LONG",
                "录音时长不能超过 ${MAX_RECORDING_DURATION_MS / 60_000} 分钟",
            )
        }
        return info
    }

    /** Builds a valid PCM WAV in memory (test/helper use); toneHz null produces silence. */
    fun generateWav(
        sampleRate: Int,
        channels: Int,
        bitsPerSample: Int,
        durationMs: Int,
        toneHz: Double? = null,
        amplitude: Double = 0.3,
    ): ByteArray {
        require(sampleRate > 0 && channels > 0 && durationMs >= 0) { "invalid wav parameters" }
        require(bitsPerSample == 8 || bitsPerSample == 16 || bitsPerSample == 24 || bitsPerSample == 32) {
            "unsupported bitsPerSample: $bitsPerSample"
        }
        val bytesPerSample = bitsPerSample / 8
        val frames = max(1, (sampleRate.toDouble() * durationMs / 1000.0).roundToInt())
        val blockAlign = channels * bytesPerSample
        val dataSize = frames * blockAlign
        val out = ByteArray(44 + dataSize)
        fun writeAscii(offset: Int, text: String) {
            for (i in text.indices) out[offset + i] = text[i].code.toByte()
        }
        fun writeIntLe(offset: Int, value: Int) {
            out[offset] = (value and 0xff).toByte()
            out[offset + 1] = ((value ushr 8) and 0xff).toByte()
            out[offset + 2] = ((value ushr 16) and 0xff).toByte()
            out[offset + 3] = ((value ushr 24) and 0xff).toByte()
        }
        fun writeShortLe(offset: Int, value: Int) {
            out[offset] = (value and 0xff).toByte()
            out[offset + 1] = ((value ushr 8) and 0xff).toByte()
        }
        writeAscii(0, "RIFF")
        writeIntLe(4, 36 + dataSize)
        writeAscii(8, "WAVE")
        writeAscii(12, "fmt ")
        writeIntLe(16, 16)
        writeShortLe(20, 1)
        writeShortLe(22, channels)
        writeIntLe(24, sampleRate)
        writeIntLe(28, sampleRate * blockAlign)
        writeShortLe(32, blockAlign)
        writeShortLe(34, bitsPerSample)
        writeAscii(36, "data")
        writeIntLe(40, dataSize)
        if (toneHz != null) {
            var pos = 44
            for (frame in 0 until frames) {
                val sample = sin(2.0 * PI * toneHz * frame / sampleRate) * amplitude
                when (bitsPerSample) {
                    8 -> {
                        val v = ((sample * 127.0) + 128.0).roundToInt().coerceIn(0, 255)
                        for (c in 0 until channels) out[pos++] = v.toByte()
                    }
                    16 -> {
                        val v = (sample * 32767.0).roundToInt().coerceIn(-32768, 32767)
                        for (c in 0 until channels) {
                            out[pos++] = (v and 0xff).toByte()
                            out[pos++] = ((v shr 8) and 0xff).toByte()
                        }
                    }
                    24 -> {
                        val v = (sample * 8388607.0).roundToInt().coerceIn(-8388608, 8388607)
                        for (c in 0 until channels) {
                            out[pos++] = (v and 0xff).toByte()
                            out[pos++] = ((v shr 8) and 0xff).toByte()
                            out[pos++] = ((v shr 16) and 0xff).toByte()
                        }
                    }
                    32 -> {
                        val v = (sample * 2147483647.0).roundToInt()
                        for (c in 0 until channels) {
                            out[pos++] = (v and 0xff).toByte()
                            out[pos++] = ((v ushr 8) and 0xff).toByte()
                            out[pos++] = ((v ushr 16) and 0xff).toByte()
                            out[pos++] = ((v ushr 24) and 0xff).toByte()
                        }
                    }
                }
            }
        }
        return out
    }

    // --- file naming ----------------------------------------------------------

    fun defaultRecordingStem(now: Date = Date()): String =
        DEFAULT_RECORDING_STEM + "-" + SimpleDateFormat("yyyyMMdd-HHmmss", Locale.US).format(now)

    private fun sanitizeStemText(raw: String?): String {
        var text = raw?.trim().orEmpty()
        val slash = max(text.lastIndexOf('/'), text.lastIndexOf('\\'))
        if (slash >= 0) text = text.substring(slash + 1)
        text = text.replace(UNSAFE_NAME_CHARS, "_")
        text = text.trim().trim(' ', '.')
        if (text.endsWith(".wav", ignoreCase = true)) text = text.dropLast(4)
        return text.trim().trim(' ', '.')
    }

    /** PC-compatible recording file name: default 录音-YYYYMMDD-HHMMSS, sanitized, capped, .wav suffix. */
    fun recordingFileName(rawName: String?, defaultStem: String = defaultRecordingStem()): AudioFileNaming {
        val fallback = sanitizeStemText(defaultStem).ifEmpty { DEFAULT_RECORDING_STEM }
        val stem = sanitizeStemText(rawName).ifEmpty { fallback }.take(MAX_FILE_NAME_CHARS)
        return AudioFileNaming(stem, "$stem.wav")
    }

    // --- TTS validation / naming ---------------------------------------------

    fun validateTtsRequest(
        text: String?,
        voice: String?,
        style: String?,
        maxChars: Int = DEFAULT_TTS_MAX_CHARS,
        defaultVoice: String = DEFAULT_TTS_VOICE,
    ): TtsRequest {
        val cleanText = text?.trim().orEmpty()
        if (cleanText.isEmpty()) {
            throw AudioValidationException("TTS_TEXT_EMPTY", "请输入要合成的文字")
        }
        if (cleanText.length > maxChars) {
            throw AudioValidationException("TTS_TEXT_TOO_LONG", "文字过长：最多 $maxChars 字（当前 ${cleanText.length} 字）")
        }
        val cleanVoice = voice?.trim().orEmpty().ifEmpty { defaultVoice.trim().ifEmpty { DEFAULT_TTS_VOICE } }
        if (cleanVoice.length > MAX_TTS_VOICE_CHARS) {
            throw AudioValidationException("TTS_VOICE_INVALID", "音色名称不能超过 $MAX_TTS_VOICE_CHARS 个字符")
        }
        val cleanStyle = style?.trim()?.takeIf { it.isNotEmpty() }
        if (cleanStyle != null && cleanStyle.length > MAX_TTS_STYLE_CHARS) {
            throw AudioValidationException("TTS_STYLE_TOO_LONG", "风格描述不能超过 $MAX_TTS_STYLE_CHARS 个字符")
        }
        return TtsRequest(cleanText, cleanVoice, cleanStyle)
    }

    fun ttsSnippet(text: String): String {
        val collapsed = text.trim().replace(WHITESPACE, " ")
        val raw = collapsed.take(TTS_SNIPPET_CHARS)
        val safe = raw.replace(UNSAFE_NAME_CHARS, "_").trim().trim(' ', '.')
        return if (safe.trim(' ', '.', '_').isEmpty()) TTS_STEM_PREFIX else safe
    }

    fun ttsFileName(text: String): AudioFileNaming {
        val stem = (TTS_STEM_PREFIX + "-" + ttsSnippet(text))
            .take(MAX_FILE_NAME_CHARS)
            .trim()
            .trim(' ', '.')
            .ifEmpty { TTS_STEM_PREFIX }
        return AudioFileNaming(stem, "$stem.wav")
    }

    // --- MiMo TTS payload / response -----------------------------------------

    fun buildMimoTtsPayload(model: String, text: String, voice: String?, style: String?): JsonObject {
        val cleanStyle = style?.trim()?.takeIf { it.isNotEmpty() }
        val cleanVoice = voice?.trim()?.takeIf { it.isNotEmpty() } ?: DEFAULT_TTS_VOICE
        return buildJsonObject {
            put("model", model)
            put("messages", buildJsonArray {
                if (cleanStyle != null) {
                    add(buildJsonObject {
                        put("role", "user")
                        put("content", cleanStyle)
                    })
                }
                add(buildJsonObject {
                    put("role", "assistant")
                    put("content", text)
                })
            })
            put("audio", buildJsonObject {
                put("format", "wav")
                put("voice", cleanVoice)
            })
        }
    }

    /** Decodes choices[0].message.audio.data (base64 WAV) from a MiMo TTS chat completion body. */
    fun parseMimoTtsResponse(body: String): ByteArray {
        val root = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
            ?: throw TtsResponseException("语音合成响应不是合法 JSON")
        return parseMimoTtsResponse(root)
    }

    fun parseMimoTtsResponse(root: JsonObject): ByteArray {
        val choices = root["choices"] as? JsonArray
        if (choices == null || choices.isEmpty()) {
            throw TtsResponseException("语音合成响应缺少 choices")
        }
        val message = (choices[0] as? JsonObject)?.get("message") as? JsonObject
            ?: throw TtsResponseException("语音合成响应缺少 message")
        val audio = message["audio"] as? JsonObject
            ?: throw TtsResponseException("语音合成响应缺少 audio 字段")
        val data = (audio["data"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            ?.replace(WHITESPACE, "")
            .orEmpty()
        if (data.isEmpty()) {
            throw TtsResponseException("语音合成响应缺少音频数据")
        }
        val bytes = try {
            Base64.getDecoder().decode(data)
        } catch (_: IllegalArgumentException) {
            throw TtsResponseException("语音合成音频数据不是合法 Base64")
        }
        if (bytes.isEmpty()) {
            throw TtsResponseException("语音合成音频数据为空")
        }
        return bytes
    }

    // --- little-endian helpers ------------------------------------------------

    private fun u16(bytes: ByteArray, offset: Int): Int =
        (bytes[offset].toInt() and 0xff) or ((bytes[offset + 1].toInt() and 0xff) shl 8)

    private fun u32(bytes: ByteArray, offset: Int): Long =
        (bytes[offset].toLong() and 0xff) or
            ((bytes[offset + 1].toLong() and 0xff) shl 8) or
            ((bytes[offset + 2].toLong() and 0xff) shl 16) or
            ((bytes[offset + 3].toLong() and 0xff) shl 24)
}
