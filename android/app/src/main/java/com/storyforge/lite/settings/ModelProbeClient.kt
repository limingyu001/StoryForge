package com.storyforge.lite.settings

import android.util.Base64
import com.storyforge.lite.editing.AudioStudioSupport
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.contentOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.ByteArrayOutputStream
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit

data class ProbeResult(
    val ok: Boolean,
    val message: String,
    val latencyMs: Long,
    val supported: Boolean = true,
)

class ModelProbeClient {
    private val json = Json { ignoreUnknownKeys = true }
    private val client = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(35, TimeUnit.SECONDS)
        .writeTimeout(35, TimeUnit.SECONDS)
        .build()

    suspend fun probe(target: PurposeConfig): ProbeResult = withContext(Dispatchers.IO) {
        val meta = ModelCatalog.byKey[target.purpose]
            ?: return@withContext ProbeResult(false, "未知用途：${target.purpose}", 0, supported = false)
        if (target.apiKey.isBlank()) {
            return@withContext ProbeResult(false, "请先填写并保存 API Key", 0)
        }
        if (!target.baseUrl.startsWith("http://") && !target.baseUrl.startsWith("https://")) {
            return@withContext ProbeResult(false, "base_url 必须以 http:// 或 https:// 开头", 0)
        }
        if (target.model.isBlank()) {
            return@withContext ProbeResult(false, "模型名不能为空", 0)
        }
        val started = System.nanoTime()
        try {
            val result = when (meta.kind) {
                "chat" -> probeChat(target)
                "embedding" -> probeEmbedding(target)
                "asr" -> probeAsr(target)
                "tts" -> probeTts(target)
                else -> ProbeResult(false, "暂不支持测试该用途", 0, supported = false)
            }
            result.copy(latencyMs = (System.nanoTime() - started) / 1_000_000)
        } catch (error: SocketTimeoutException) {
            elapsed(started, "连接超时，请检查网络或 base_url")
        } catch (error: UnknownHostException) {
            elapsed(started, "域名无法解析，请检查 base_url")
        } catch (error: Exception) {
            val message = error.message.orEmpty()
            val hint = if (message.contains("CLEARTEXT", ignoreCase = true)) {
                "Android 仅允许 HTTPS 云端地址（本机调试地址除外）"
            } else {
                "网络请求失败：" + sanitize(message.ifBlank { error.javaClass.simpleName }, target.apiKey)
            }
            elapsed(started, hint.take(220))
        }
    }

    private fun elapsed(started: Long, message: String): ProbeResult =
        ProbeResult(false, message, (System.nanoTime() - started) / 1_000_000)

    private fun probeChat(target: PurposeConfig): ProbeResult {
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        val body = buildJsonObject {
            put("model", target.model)
            put("messages", buildJsonArray {
                add(buildJsonObject {
                    put("role", "user")
                    put("content", "仅回复 OK")
                })
            })
            put("max_tokens", 8)
            put("temperature", 0)
            put("stream", false)
        }
        val parsed = execute(target, url, body) ?: return lastFailure
        val choices = parsed["choices"] as? JsonArray
        if (choices.isNullOrEmpty()) return ProbeResult(false, "响应中没有 choices，请确认是 OpenAI 兼容接口", 0)
        return ProbeResult(true, "连接成功 · " + target.model, 0)
    }

    private fun probeEmbedding(target: PurposeConfig): ProbeResult {
        val protocol = target.protocol ?: "dashscope_native"
        val url: String
        val body: JsonObject
        if (protocol == "dashscope_native") {
            url = dashscopeNativeUrl(target.baseUrl)
            body = buildJsonObject {
                put("model", target.model)
                put("input", buildJsonObject {
                    put("texts", buildJsonArray { add(JsonPrimitive("ping")) })
                })
                put("parameters", buildJsonObject { put("text_type", "query") })
            }
        } else {
            url = target.baseUrl.trimEnd('/') + "/embeddings"
            body = buildJsonObject {
                put("model", target.model)
                put("input", buildJsonArray { add(JsonPrimitive("ping")) })
            }
        }
        val parsed = execute(target, url, body) ?: return lastFailure
        val vector = extractEmbedding(parsed, protocol)
        if (vector == null) return ProbeResult(false, "响应中没有向量字段", 0)
        if (vector.size != ModelCatalog.EMBEDDING_DIM) {
            return ProbeResult(false, "向量维度为 ${vector.size}，Android 固定需要 ${ModelCatalog.EMBEDDING_DIM} 维", 0)
        }
        return ProbeResult(true, "连接成功 · 1024 维向量", 0)
    }

    private fun probeAsr(target: PurposeConfig): ProbeResult {
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        val wav = silentWavBase64()
        val body = buildJsonObject {
            put("model", target.model)
            put("messages", buildJsonArray {
                add(buildJsonObject {
                    put("role", "user")
                    put("content", buildJsonArray {
                        add(buildJsonObject {
                            put("type", "input_audio")
                            put("input_audio", buildJsonObject {
                                put("data", "data:audio/wav;base64,$wav")
                            })
                        })
                    })
                })
            })
            put("asr_options", buildJsonObject { put("language", "auto") })
        }
        val parsed = execute(target, url, body) ?: return lastFailure
        if (parsed["choices"] !is JsonArray) {
            return ProbeResult(false, "响应中没有 choices，请确认 ASR 接口兼容 MiMo input_audio", 0)
        }
        return ProbeResult(true, "连接成功 · " + target.model, 0)
    }

    /** P16 TTS probe: synthesize "你好" and verify the response audio decodes to a RIFF/WAVE payload. */
    private fun probeTts(target: PurposeConfig): ProbeResult {
        val url = target.baseUrl.trimEnd('/') + "/chat/completions"
        // PurposeConfig carries no params on Android; always fall back to the MiMo default voice.
        val body = AudioStudioSupport.buildMimoTtsPayload(
            model = target.model,
            text = "你好",
            voice = AudioStudioSupport.DEFAULT_TTS_VOICE,
            style = null,
        )
        val parsed = execute(target, url, body) ?: return lastFailure
        val bytes = try {
            AudioStudioSupport.parseMimoTtsResponse(parsed)
        } catch (error: Exception) {
            return ProbeResult(false, (error.message ?: "响应中没有可用的音频数据").take(220), 0)
        }
        if (!AudioStudioSupport.isRiffWave(bytes)) {
            return ProbeResult(false, "响应音频不是合法 WAV（缺少 RIFF/WAVE 头）", 0)
        }
        return ProbeResult(true, "连接成功 · " + target.model, 0)
    }

    private var lastFailure: ProbeResult = ProbeResult(false, "请求失败", 0)

    private fun execute(target: PurposeConfig, url: String, body: JsonObject): JsonObject? {
        val requestBuilder = Request.Builder()
            .url(url)
            .header("Accept", "application/json")
            .post(body.toString().toRequestBody(JSON_MEDIA))
        if (target.authHeader == "api-key") {
            requestBuilder.header("api-key", target.apiKey)
        } else {
            requestBuilder.header("Authorization", "Bearer " + target.apiKey)
        }
        client.newCall(requestBuilder.build()).execute().use { response ->
            val text = response.body?.string().orEmpty()
            if (!response.isSuccessful) {
                val message = when (response.code) {
                    401, 403 -> "API Key 无效或无权限（HTTP ${response.code}）"
                    404 -> "接口或模型不存在（HTTP 404）"
                    429 -> "请求过于频繁或额度不足（HTTP 429）"
                    else -> "上游返回 HTTP ${response.code}：" + upstreamMessage(text)
                }
                lastFailure = ProbeResult(false, sanitize(message, target.apiKey).take(240), 0)
                return null
            }
            return runCatching {
                json.parseToJsonElement(text) as? JsonObject
            }.getOrNull() ?: run {
                lastFailure = ProbeResult(false, "响应不是合法 JSON", 0)
                null
            }
        }
    }

    private fun upstreamMessage(body: String): String {
        val parsed = runCatching { json.parseToJsonElement(body) as? JsonObject }.getOrNull()
        val message = parsed?.let { root ->
            val error = root["error"]
            (error as? JsonObject)?.str("message")
                ?: (error as? JsonPrimitive)?.contentOrNull
                ?: root.str("message")
                ?: root.str("detail")
        }
        return (message?.takeIf { it.isNotBlank() } ?: body.take(180)).replace("\n", " ").take(180)
    }

    private fun sanitize(text: String, key: String): String =
        if (key.isBlank()) text else text.replace(key, "***")

    private fun extractEmbedding(root: JsonObject, protocol: String): List<Double>? {
        val array: JsonArray? = if (protocol == "dashscope_native") {
            val output = root["output"] as? JsonObject
            val embeddings = output?.get("embeddings") as? JsonArray
                ?: output?.get("data") as? JsonArray
                ?: root["data"] as? JsonArray
            val first = embeddings?.firstOrNull() as? JsonObject
            (first?.get("embedding") ?: first?.get("vector")) as? JsonArray
        } else {
            val first = (root["data"] as? JsonArray)?.firstOrNull() as? JsonObject
            first?.get("embedding") as? JsonArray
        }
        return array?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull() }
    }

    private fun dashscopeNativeUrl(baseUrl: String): String {
        var root = baseUrl.trim().trimEnd('/')
        for (suffix in listOf("/compatible-mode/v1", "/compatible-mode")) {
            if (root.endsWith(suffix)) root = root.removeSuffix(suffix)
        }
        root = root.removeSuffix("/")
        return if (root.endsWith("/api/v1")) {
            "$root/services/embeddings/text-embedding/text-embedding"
        } else {
            "$root/api/v1/services/embeddings/text-embedding/text-embedding"
        }
    }

    /** 0.1s of 16kHz mono 16-bit silent PCM in a WAV container. */
    private fun silentWavBase64(): String {
        val sampleRate = 16_000
        val samples = 1_600
        val dataSize = samples * 2
        val header = ByteArrayOutputStream().apply {
            write("RIFF".toByteArray(Charsets.US_ASCII))
            writeIntLe(36 + dataSize)
            write("WAVE".toByteArray(Charsets.US_ASCII))
            write("fmt ".toByteArray(Charsets.US_ASCII))
            writeIntLe(16)
            writeShortLe(1)
            writeShortLe(1)
            writeIntLe(sampleRate)
            writeIntLe(sampleRate * 2)
            writeShortLe(2)
            writeShortLe(16)
            write("data".toByteArray(Charsets.US_ASCII))
            writeIntLe(dataSize)
        }.toByteArray()
        val wav = header + ByteArray(dataSize)
        return Base64.encodeToString(wav, Base64.NO_WRAP)
    }

    private fun ByteArrayOutputStream.writeIntLe(value: Int) {
        write(value and 0xff)
        write((value ushr 8) and 0xff)
        write((value ushr 16) and 0xff)
        write((value ushr 24) and 0xff)
    }

    private fun ByteArrayOutputStream.writeShortLe(value: Int) {
        write(value and 0xff)
        write((value ushr 8) and 0xff)
    }

    companion object {
        private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
    }
}
