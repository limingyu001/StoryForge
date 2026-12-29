package com.storyforge.lite.library

import android.content.Context
import android.util.Log
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.editing.ArtTextSupport
import com.storyforge.lite.editing.EditingWorkbenchService
import com.storyforge.lite.editing.FontSupport
import com.storyforge.lite.editing.LibrarySupport
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.settings.ModelSettingsStore
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.URLEncoder
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager
import kotlin.math.max

class LibraryException(
    val code: String,
    message: String,
    val httpStatus: Int = 422,
) : Exception(message)

class OnlineContentStream(
    val statusCode: Int,
    val contentType: String?,
    val contentLength: Long?,
    val contentRange: String?,
    val acceptRanges: String?,
    val etag: String?,
    private val response: Response,
) : Closeable {
    val stream: InputStream = response.body?.byteStream() ?: ByteArrayInputStream(ByteArray(0))
    override fun close() {
        runCatching { response.close() }
    }
}

/**
 * P18 offline/online asset library.
 *
 * Contract: upstream only stores assets and serves per-type/global indexes + content streams
 * (`{base}/index`, `{base}/assets/{id}/content`, `{base}/asset-types`) with Bearer auth, matching
 * the PC AssetLibraryClient. All keyword/category/paging search is performed locally by the client;
 * this service never implements search endpoints. ETag conditional requests cache the online index;
 * failures fall back to the bundled offline index with a readable reason.
 */
class AssetLibraryService(
    private val context: Context,
    private val paths: StoryForgePaths,
    private val settings: ModelSettingsStore,
    private val workbench: EditingWorkbenchService,
) {
    private val json = Json { ignoreUnknownKeys = true }
    private val lock = Any()
    private val cacheDir = File(paths.dataDir, "asset_library_cache")
    private val offlineRuntimeDir = File(paths.dataDir, "asset_library_runtime")
    private var offlineCache: JsonObject? = null
    private var lastOnlineIndex: JsonObject? = null
    private var lastOnlineBaseUrl: String? = null
    @Volatile private var cachedClient: OkHttpClient? = null
    @Volatile private var cachedClientVerifyTls: Boolean? = null

    // --- configuration helpers -----------------------------------------------------

    private fun config(): ModelSettingsStore.AssetLibraryConfig = settings.assetLibraryConfig()

    private fun clientFor(verifyTls: Boolean): OkHttpClient = synchronized(this) {
        val existing = cachedClient
        if (existing != null && cachedClientVerifyTls == verifyTls) return existing
        val builder = OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .callTimeout(60, TimeUnit.SECONDS)
            .followRedirects(true)
            .retryOnConnectionFailure(true)
        if (!verifyTls) {
            val trustAll = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val sslContext = SSLContext.getInstance("TLS")
            sslContext.init(null, arrayOf(trustAll), SecureRandom())
            builder.sslSocketFactory(sslContext.socketFactory, trustAll)
            builder.hostnameVerifier { _, _ -> true }
        }
        val built = builder.build()
        cachedClient = built
        cachedClientVerifyTls = verifyTls
        built
    }

    private fun encodePath(value: String): String = URLEncoder.encode(value, "UTF-8").replace("+", "%20")

    private fun requestBuilder(config: ModelSettingsStore.AssetLibraryConfig, path: String): Request.Builder {
        val builder = Request.Builder()
            .url(config.baseUrl.trimEnd('/') + path)
            .header("Accept", "application/json, */*")
            .header("Accept-Encoding", "identity")
        if (config.agentKey.isNotBlank()) builder.header("Authorization", "Bearer ${config.agentKey}")
        if (config.hostHeader.isNotBlank()) builder.header("Host", config.hostHeader)
        return builder
    }

    private fun readableHttpError(status: Int): String = when (status) {
        401, 403 -> "在线素材库鉴权失败（HTTP $status），请检查设置中的素材库 Key"
        404 -> "在线素材库接口不存在（HTTP 404），请检查素材库地址"
        413 -> "在线素材超过大小上限（HTTP 413）"
        415 -> "在线素材格式不受支持（HTTP 415）"
        in 500..599 -> "在线素材库服务异常（HTTP $status）"
        else -> "在线素材库返回异常状态（HTTP $status）"
    }

    // --- offline bundled index/content ---------------------------------------------

    private fun offlineIndexRaw(): JsonObject {
        val cached = offlineCache
        if (cached != null) return cached
        val payload = try {
            val text = context.assets.open("asset_library/index.json").bufferedReader(Charsets.UTF_8).use { it.readText() }
            json.parseToJsonElement(text) as? JsonObject
        } catch (error: Exception) {
            Log.w(TAG, "offline library index failed", error)
            null
        }
        val normalized = if (payload != null) {
            runCatching { LibrarySupport.normalizeIndex(payload) }.getOrElse { error ->
                Log.w(TAG, "offline library index invalid", error)
                emptyIndex("离线素材库索引无效：${error.message ?: "格式错误"}")
            }
        } else {
            emptyIndex("离线素材库索引缺失")
        }
        offlineCache = normalized
        return normalized
    }

    private fun emptyIndex(message: String): JsonObject = buildJsonObject {
        put("schema_version", "1.0.0")
        put("generated_at", "")
        put("asset_count", 0)
        put("assets", JsonArray(emptyList()))
        put("types", LibrarySupport.typesJson(emptyList()))
        put("warning", message)
    }

    private fun offlineResponse(degraded: Boolean, message: String?, config: ModelSettingsStore.AssetLibraryConfig): JsonObject {
        val base = offlineIndexRaw()
        return buildJsonObject {
            base.forEach { (key, value) -> put(key, value) }
            put("source", "offline")
            put("degraded", degraded)
            put("message", message?.let { JsonPrimitive(it) } ?: JsonNull)
            put("cached_at", "")
            put("etag_cached", false)
            put("online_configured", config.baseUrl.isNotBlank() && config.agentKey.isNotBlank())
            put("base_url", config.baseUrl)
        }
    }

    private fun offlineAssetBytes(asset: JsonObject): ByteArray {
        val type = asset.strVal("type") ?: throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "素材缺少类型", 404)
        val fileName = LibrarySupport.safeFileName(asset.strVal("filename") ?: asset.strVal("name"), LibrarySupport.formatOf(asset))
        return try {
            context.assets.open("asset_library/$type/$fileName").use { it.readBytes() }
        } catch (error: Exception) {
            throw LibraryException("ASSET_LIBRARY_CONTENT_MISSING", "离线素材文件缺失：$fileName", 404)
        }
    }

    private fun offlinePreviewFile(asset: JsonObject): File {
        val type = asset.strVal("type") ?: throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "素材缺少类型", 404)
        val fileName = LibrarySupport.safeFileName(asset.strVal("filename") ?: asset.strVal("name"), LibrarySupport.formatOf(asset))
        val target = File(File(offlineRuntimeDir, type), fileName)
        if (target.isFile && target.length() > 0L) return target
        val bytes = offlineAssetBytes(asset)
        target.parentFile?.mkdirs()
        AnalysisJson.writeAtomically(target, bytes)
        return target
    }

    // --- online index cache (ETag) -------------------------------------------------

    private fun metaFile(): File = File(cacheDir, "online_index_meta.json")
    private fun indexCacheFile(): File = File(cacheDir, "online_index.json")

    private data class CachedIndex(val index: JsonObject, val etag: String?, val fetchedAt: String?)

    private fun readCachedIndex(baseUrl: String): CachedIndex? {
        val meta = metaFile()
        val body = indexCacheFile()
        if (!meta.isFile || !body.isFile) return null
        return try {
            val metaObj = json.parseToJsonElement(meta.readText(Charsets.UTF_8)) as? JsonObject ?: return null
            if (metaObj.strVal("base_url") != baseUrl) return null
            val parsed = json.parseToJsonElement(body.readText(Charsets.UTF_8)) as? JsonObject ?: return null
            CachedIndex(
                index = LibrarySupport.normalizeIndex(parsed),
                etag = metaObj.strVal("etag"),
                fetchedAt = metaObj.strVal("fetched_at"),
            )
        } catch (error: Exception) {
            Log.w(TAG, "online library cache unreadable", error)
            null
        }
    }

    private fun saveCachedIndex(baseUrl: String, index: JsonObject, etag: String?, fetchedAt: String) {
        runCatching {
            cacheDir.mkdirs()
            AnalysisJson.writeAtomically(indexCacheFile(), json.encodeToString(JsonObject.serializer(), index).toByteArray(Charsets.UTF_8))
            val meta = buildJsonObject {
                put("base_url", baseUrl)
                put("etag", etag?.let { JsonPrimitive(it) } ?: JsonNull)
                put("fetched_at", fetchedAt)
            }
            AnalysisJson.writeAtomically(metaFile(), json.encodeToString(JsonObject.serializer(), meta).toByteArray(Charsets.UTF_8))
        }
    }

    private sealed class FetchOutcome {
        data class Success(val index: JsonObject, val etag: String?, val cached: Boolean, val fetchedAt: String) : FetchOutcome()
        data class Failure(val message: String) : FetchOutcome()
    }

    private fun fetchOnlineIndex(config: ModelSettingsStore.AssetLibraryConfig): FetchOutcome {
        if (config.baseUrl.isBlank()) return FetchOutcome.Failure("未配置素材库地址，已使用离线素材库")
        if (config.agentKey.isBlank()) return FetchOutcome.Failure("未配置素材库访问 Key，已使用离线素材库")
        val cached = readCachedIndex(config.baseUrl)
        val builder = requestBuilder(config, "/index").get()
        if (cached?.etag != null) builder.header("If-None-Match", cached.etag)
        val response = try {
            clientFor(config.verifyTls).newCall(builder.build()).execute()
        } catch (error: IOException) {
            return FetchOutcome.Failure("无法连接在线素材库（${error.message ?: "网络不可用"}），已降级为离线素材库")
        }
        response.use { resp ->
            if (resp.code == 304) {
                if (cached != null) {
                    lastOnlineIndex = cached.index
                    lastOnlineBaseUrl = config.baseUrl
                    return FetchOutcome.Success(cached.index, cached.etag, cached = true, fetchedAt = cached.fetchedAt ?: TimeUtil.nowIso())
                }
                return FetchOutcome.Failure("在线素材库返回 304 但本地无索引缓存，已降级为离线素材库")
            }
            if (resp.code != 200) return FetchOutcome.Failure(readableHttpError(resp.code) + "，已降级为离线素材库")
            val body = try {
                resp.body?.bytes() ?: ByteArray(0)
            } catch (error: IOException) {
                return FetchOutcome.Failure("读取在线素材库索引失败（${error.message ?: "网络中断"}），已降级为离线素材库")
            }
            if (body.isEmpty()) return FetchOutcome.Failure("在线素材库返回空索引，已降级为离线素材库")
            if (body.size > MAX_INDEX_BYTES) return FetchOutcome.Failure("在线素材库索引过大，已降级为离线素材库")
            val parsed = try {
                json.parseToJsonElement(body.toString(Charsets.UTF_8)) as? JsonObject
            } catch (_: Exception) {
                null
            } ?: return FetchOutcome.Failure("在线素材库返回了非 JSON 索引，已降级为离线素材库")
            val normalized = try {
                LibrarySupport.normalizeIndex(parsed)
            } catch (error: Exception) {
                return FetchOutcome.Failure("在线素材库索引格式异常（${error.message ?: "缺少 assets"}），已降级为离线素材库")
            }
            val etag = resp.header("ETag")
            val now = TimeUtil.nowIso()
            lastOnlineIndex = normalized
            lastOnlineBaseUrl = config.baseUrl
            saveCachedIndex(config.baseUrl, normalized, etag, now)
            return FetchOutcome.Success(normalized, etag, cached = false, fetchedAt = now)
        }
    }

    private fun absoluteContentPath(baseUrl: String, raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        val trimmed = raw.trim()
        val base = baseUrl.trimEnd('/')
        if (trimmed.startsWith(base + "/")) return trimmed.removePrefix(base)
        if (trimmed.startsWith("/")) {
            val basePath = runCatching { java.net.URI(base).path ?: "" }.getOrDefault("")
            return if (basePath.isNotBlank() && trimmed.startsWith(basePath)) trimmed.removePrefix(basePath) else trimmed
        }
        return null
    }

    private fun fetchOnlineTypesProbe(config: ModelSettingsStore.AssetLibraryConfig): JsonObject {
        val started = System.currentTimeMillis()
        fun result(ok: Boolean, code: String?, message: String): JsonObject = buildJsonObject {
            put("ok", ok)
            put("code", code?.let { JsonPrimitive(it) } ?: JsonNull)
            put("message", message)
            put("elapsed_ms", (System.currentTimeMillis() - started).toInt())
        }
        if (config.baseUrl.isBlank()) return result(false, "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED", "尚未配置在线素材库地址，请先保存素材库地址")
        if (config.agentKey.isBlank()) return result(false, "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED", "尚未配置素材库访问 Key，请先填写素材库 Key")
        val response = try {
            clientFor(config.verifyTls).newCall(requestBuilder(config, "/asset-types").get().build()).execute()
        } catch (error: IOException) {
            val timeout = error.message?.contains("timeout", ignoreCase = true) == true
            return if (timeout) result(false, "ASSET_LIBRARY_TIMEOUT", "连接在线素材库超时，请检查网络或稍后重试")
            else result(false, "ASSET_LIBRARY_UNREACHABLE", "无法连接在线素材库，请检查素材库地址和网络")
        }
        response.use { resp ->
            if (resp.code == 401 || resp.code == 403) return result(false, "ASSET_LIBRARY_AUTH_FAILED", "在线素材库访问 Key 认证失败，请检查 Key 是否正确或已失效")
            if (resp.code == 404) return result(false, "ASSET_LIBRARY_ENDPOINT_NOT_FOUND", "在线素材库接口不存在（HTTP 404），请检查素材库地址")
            if (resp.code >= 500) return result(false, "ASSET_LIBRARY_UPSTREAM_ERROR", "在线素材库服务异常（HTTP ${resp.code}），请稍后重试")
            if (resp.code != 200) return result(false, "ASSET_LIBRARY_HTTP_ERROR", "在线素材库返回异常状态（HTTP ${resp.code}）")
            val body = runCatching { resp.body?.string() }.getOrNull().orEmpty()
            val parsed = runCatching { json.parseToJsonElement(body) }.getOrNull()
            if (parsed == null) return result(false, "ASSET_LIBRARY_INVALID_RESPONSE", "在线素材库返回了非 JSON 响应，请检查素材库地址")
            return result(true, null, "连接成功，素材库 Key 有效")
        }
    }

    // --- public API ----------------------------------------------------------------

    fun index(forceRefresh: Boolean = false): JsonObject = synchronized(lock) {
        val config = config()
        if (config.baseUrl.isBlank()) return@synchronized offlineResponse(true, "未配置素材库地址，已使用离线素材库", config)
        val outcome = fetchOnlineIndex(config)
        when (outcome) {
            is FetchOutcome.Failure -> offlineResponse(true, outcome.message, config)
            is FetchOutcome.Success -> buildJsonObject {
                outcome.index.forEach { (key, value) -> put(key, value) }
                put("source", "online")
                put("degraded", false)
                put("message", JsonNull)
                put("cached_at", outcome.fetchedAt)
                put("etag_cached", outcome.etag != null)
                put("index_from_cache", outcome.cached)
                put("online_configured", true)
                put("base_url", config.baseUrl)
            }
        }
    }

    fun testConnection(): JsonObject = synchronized(lock) { fetchOnlineTypesProbe(config()) }

    fun refreshSettingsCache() {
        synchronized(this) {
            cachedClient?.dispatcher?.executorService?.shutdown()
            cachedClient = null
            cachedClientVerifyTls = null
        }
        lastOnlineIndex = null
        lastOnlineBaseUrl = null
    }

    private fun currentOnlineIndex(config: ModelSettingsStore.AssetLibraryConfig, allowFetch: Boolean): JsonObject? {
        val memory = lastOnlineIndex
        if (memory != null && lastOnlineBaseUrl == config.baseUrl) return memory
        val cached = readCachedIndex(config.baseUrl)
        if (cached != null) {
            lastOnlineIndex = cached.index
            lastOnlineBaseUrl = config.baseUrl
            return cached.index
        }
        if (!allowFetch) return null
        return when (val outcome = fetchOnlineIndex(config)) {
            is FetchOutcome.Success -> outcome.index
            is FetchOutcome.Failure -> null
        }
    }

    fun offlinePreviewFile(assetId: String): Pair<File, String> {
        val index = offlineIndexRaw()
        val asset = LibrarySupport.findAsset(index, assetId)
            ?: throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "离线素材不存在：$assetId", 404)
        val file = offlinePreviewFile(asset)
        return file to LibrarySupport.contentTypeFor(asset)
    }

    fun onlineContentStream(assetId: String, rangeHeader: String?): OnlineContentStream = synchronized(lock) {
        if (!Regex("^[A-Za-z0-9_\\-]{1,120}$").matches(assetId)) {
            throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "素材 ID 非法", 404)
        }
        val config = config()
        if (config.baseUrl.isBlank() || config.agentKey.isBlank()) {
            throw LibraryException("ASSET_LIBRARY_NOT_CONFIGURED", "在线素材库未配置地址或访问 Key", 503)
        }
        val builder = requestBuilder(config, "/assets/${encodePath(assetId)}/content").get()
        if (!rangeHeader.isNullOrBlank()) builder.header("Range", rangeHeader.trim())
        val response = try {
            clientFor(config.verifyTls).newCall(builder.build()).execute()
        } catch (error: IOException) {
            throw LibraryException("ASSET_LIBRARY_UNAVAILABLE", "无法连接在线素材库：${error.message ?: "网络不可用"}", 502)
        }
        if (response.code != 200 && response.code != 206) {
            val code = response.code
            response.close()
            throw LibraryException(
                when (code) {
                    401, 403 -> "ASSET_LIBRARY_AUTH_FAILED"
                    404 -> "ASSET_LIBRARY_ASSET_NOT_FOUND"
                    else -> "ASSET_LIBRARY_UNAVAILABLE"
                },
                readableHttpError(code),
                if (code == 404) 404 else 502,
            )
        }
        OnlineContentStream(
            statusCode = response.code,
            contentType = response.header("Content-Type"),
            contentLength = response.header("Content-Length")?.toLongOrNull(),
            contentRange = response.header("Content-Range"),
            acceptRanges = response.header("Accept-Ranges"),
            etag = response.header("ETag"),
            response = response,
        )
    }

    private fun downloadOnlineContent(config: ModelSettingsStore.AssetLibraryConfig, assetId: String): ByteArray {
        val builder = requestBuilder(config, "/assets/${encodePath(assetId)}/content").get()
        val response = try {
            clientFor(config.verifyTls).newCall(builder.build()).execute()
        } catch (error: IOException) {
            throw LibraryException("ASSET_LIBRARY_UNAVAILABLE", "下载在线素材失败：${error.message ?: "网络不可用"}", 502)
        }
        response.use { resp ->
            if (resp.code != 200) {
                throw LibraryException(
                    when (resp.code) {
                        401, 403 -> "ASSET_LIBRARY_AUTH_FAILED"
                        404 -> "ASSET_LIBRARY_ASSET_NOT_FOUND"
                        else -> "ASSET_LIBRARY_UNAVAILABLE"
                    },
                    "下载在线素材失败：${readableHttpError(resp.code)}",
                    if (resp.code == 404) 404 else 502,
                )
            }
            val declared = resp.header("Content-Length")?.toLongOrNull()
            if (declared != null && declared > LibrarySupport.MAX_DOWNLOAD_BYTES) {
                throw LibraryException("ASSET_LIBRARY_TOO_LARGE", "素材超过 60MB 上限", 413)
            }
            val body = resp.body ?: throw LibraryException("ASSET_LIBRARY_INVALID_CONTENT", "在线素材内容为空", 502)
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(64 * 1024)
            var total = 0L
            try {
                val input = body.byteStream()
                while (true) {
                    val read = input.read(buffer)
                    if (read <= 0) break
                    total += read
                    if (total > LibrarySupport.MAX_DOWNLOAD_BYTES) {
                        throw LibraryException("ASSET_LIBRARY_TOO_LARGE", "素材超过 60MB 上限", 413)
                    }
                    output.write(buffer, 0, read)
                }
            } catch (error: IOException) {
                throw LibraryException("ASSET_LIBRARY_UNAVAILABLE", "下载在线素材中断：${error.message ?: "网络错误"}", 502)
            }
            if (total == 0L) throw LibraryException("ASSET_LIBRARY_INVALID_CONTENT", "在线素材内容为空", 422)
            return output.toByteArray()
        }
    }

    fun importAsset(projectId: String, libraryAssetId: String, source: String): JsonObject = synchronized(lock) {
        if (libraryAssetId.isBlank() || libraryAssetId.length > 120) {
            throw LibraryException("ASSET_LIBRARY_INVALID", "素材 ID 非法", 422)
        }
        val existing = workbench.existingLibraryImport(projectId, libraryAssetId)
        if (existing != null) return existing
        val mode = source.trim().lowercase().ifEmpty { "online" }
        val config = config()
        val index: JsonObject
        val bytes: ByteArray
        if (mode == "offline") {
            index = offlineIndexRaw()
            val asset = LibrarySupport.findAsset(index, libraryAssetId)
                ?: throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "离线素材不存在：$libraryAssetId", 404)
            bytes = offlineAssetBytes(asset)
            return registerAsset(projectId, asset, bytes)
        }
        if (mode != "online") throw LibraryException("ASSET_LIBRARY_INVALID", "source 仅支持 online 或 offline", 422)
        if (config.baseUrl.isBlank()) throw LibraryException("ASSET_LIBRARY_NOT_CONFIGURED", "在线素材库地址未配置", 503)
        if (config.agentKey.isBlank()) throw LibraryException("ASSET_LIBRARY_NOT_CONFIGURED", "在线素材库访问 Key 未配置，请在设置中填写", 503)
        val online = currentOnlineIndex(config, allowFetch = true)
            ?: throw LibraryException("ASSET_LIBRARY_UNAVAILABLE", "在线素材库索引不可用，请刷新素材库后重试", 502)
        val asset = LibrarySupport.findAsset(online, libraryAssetId)
            ?: throw LibraryException("ASSET_LIBRARY_ASSET_NOT_FOUND", "在线素材不存在：$libraryAssetId", 404)
        bytes = downloadOnlineContent(config, libraryAssetId)
        return registerAsset(projectId, asset, bytes)
    }

    private fun registerAsset(projectId: String, asset: JsonObject, bytes: ByteArray): JsonObject {
        val error = LibrarySupport.validateImportBytes(asset, bytes)
        if (error != null) {
            val code = if (error.contains("WOFF")) "ASSET_LIBRARY_FONT_UNSUPPORTED" else "ASSET_LIBRARY_INVALID_CONTENT"
            throw LibraryException(code, error, 422)
        }
        val type = asset.strVal("type") ?: throw LibraryException("ASSET_LIBRARY_INVALID", "素材类型缺失", 422)
        if (type == "fonts") {
            val inspection = FontSupport.inspect(bytes, "font.${LibrarySupport.formatOf(asset)}")
            if (inspection.error != null) throw LibraryException("ASSET_LIBRARY_INVALID_CONTENT", inspection.error, 422)
            val family = (asset["extra"] as? JsonObject)?.strVal("family")
                ?: inspection.family
                ?: asset.strVal("name")
                ?: "字体"
            return workbench.importLibraryFont(projectId, asset, bytes, family, inspection.format ?: LibrarySupport.formatOf(asset))
        }
        return workbench.importLibraryAsset(projectId, asset, bytes)
    }

    companion object {
        private const val TAG = "StoryForgeLibrary"
        private const val MAX_INDEX_BYTES = 20L * 1024L * 1024L
    }
}
