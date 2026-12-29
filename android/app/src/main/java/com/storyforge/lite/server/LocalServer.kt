package com.storyforge.lite.server

import android.util.Log
import com.storyforge.lite.AppContainer
import com.storyforge.lite.BuildConfig
import com.storyforge.lite.analysis.AnalysisConflictException
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.analysis.AnalysisNotFoundException
import com.storyforge.lite.analysis.ModelCallException
import com.storyforge.lite.agent.AgentConflictException
import com.storyforge.lite.agent.AgentNotFoundException
import com.storyforge.lite.agent.AgentRead
import com.storyforge.lite.agent.AgentValidationException
import com.storyforge.lite.analysis.ModelNotConfiguredException
import com.storyforge.lite.core.TextSafety
import com.storyforge.lite.editing.AudioStudioException
import com.storyforge.lite.editing.AudioStudioNotFoundException
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.EditingIds
import com.storyforge.lite.editing.WorkbenchLockedException
import com.storyforge.lite.editing.WorkbenchNotFoundException
import com.storyforge.lite.media.WaveformResult
import com.storyforge.lite.library.LibraryException
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.render.CoverGenerator
import com.storyforge.lite.render.CoverImageException
import com.storyforge.lite.render.ExportOptions
import com.storyforge.lite.render.RenderConflictException
import com.storyforge.lite.render.RenderJob
import com.storyforge.lite.render.RenderOptionsException
import com.storyforge.lite.data.MediaRecord
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectView
import com.storyforge.lite.settings.ModelCatalog
import com.storyforge.lite.settings.PurposeConfig
import com.storyforge.lite.settings.str
import com.storyforge.lite.settings.strOrNull
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.PartData
import io.ktor.server.application.Application
import io.ktor.server.application.ApplicationCall
import io.ktor.server.application.install
import io.ktor.server.request.header
import io.ktor.server.request.path
import io.ktor.server.request.receiveMultipart
import io.ktor.server.request.receiveText
import io.ktor.server.plugins.partialcontent.PartialContent
import io.ktor.server.plugins.statuspages.StatusPages
import io.ktor.server.plugins.statuspages.exception
import io.ktor.server.response.header
import io.ktor.server.response.respondFile
import io.ktor.server.response.respond
import io.ktor.server.response.respondBytes
import io.ktor.server.response.respondOutputStream
import io.ktor.server.response.respondRedirect
import io.ktor.server.response.respondText
import io.ktor.server.routing.delete
import io.ktor.server.routing.get
import io.ktor.server.routing.post
import io.ktor.server.routing.put
import io.ktor.server.routing.route
import io.ktor.server.routing.routing
import io.ktor.utils.io.jvm.javaio.toInputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File
import java.io.FileInputStream
import java.io.FileNotFoundException
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.security.MessageDigest
import java.util.UUID
import kotlin.math.max
import kotlin.math.min

private const val COOKIE_NAME = "sf_local_session"
private const val MAX_UPLOAD_BYTES = 1024L * 1024L * 1024L // 1 GiB per media on phone
private const val TAG = "StoryForgeServer"

private val json = Json { ignoreUnknownKeys = true }

private val VIDEO_EXTENSIONS = setOf("mp4", "mov", "avi", "mkv", "webm", "m4v", "3gp")
private val IMAGE_EXTENSIONS = setOf("png", "jpg", "jpeg", "webp", "gif", "heic", "heif")

fun Application.androidLiteModule(container: AppContainer, token: String, generation: String) {
    install(PartialContent)
    install(StatusPages) {
        exception<Throwable> { call, cause ->
            if (isClientDisconnect(cause)) {
                // WebView aborts range/media requests when a thumbnail scrolls away; not a server failure.
                Log.d(TAG, "Client disconnected path=" + call.request.path())
                runCatching { call.respond(HttpStatusCode(499, "Client Closed Request")) }
                return@exception
            }
            Log.e(TAG, "Unhandled request failure path=" + call.request.path(), cause)
            runCatching {
                call.respondError(HttpStatusCode.InternalServerError, "INTERNAL_ERROR", "本地服务处理请求失败，请重试")
            }
        }
    }
    routing {
        get("/__bootstrap") {
            val supplied = call.request.queryParameters["token"]
            if (supplied == null || !constantTimeEquals(supplied, token)) {
                call.respondText("无效的本地会话", ContentType.Text.Plain, HttpStatusCode.Forbidden)
                return@get
            }
            call.response.header(HttpHeaders.CacheControl, "no-store")
            call.response.header(
                HttpHeaders.SetCookie,
                "$COOKIE_NAME=$token; Path=/; HttpOnly; SameSite=Strict",
            )
            call.respondRedirect("/", permanent = false)
        }

        route("/api") {
            get("/health") {
                if (!call.authorize(token)) return@get
                call.respondJson(buildJsonObject {
                    put("status", "ok")
                    put("service", "storyforge-android-lite")
                    put("version", BuildConfig.VERSION_NAME)
                    put("database", "ok")
                    put("storage", "ok")
                    put("image_analysis_enabled", true)
                    put("analysis_enabled", true)
                    put("editing_enabled", true)
                    put("workbench_enabled", true)
                    put("agent_enabled", true)
                    put("render_enabled", true)
                    put("preview_enabled", true)
                })
            }

            route("/projects") {
                get {
                    if (!call.authorize(token)) return@get
                    val payload = withContext(Dispatchers.IO) {
                        JsonArray(container.projects.listProjects().map {
                            projectJson(it, container.analysisRepository.projectBrief(it.project.id))
                        })
                    }
                    call.respondJson(payload)
                }

                post {
                    if (!call.authorize(token)) return@post
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    val name = body.str("name").replace(Regex("\\s+"), " ")
                    if (name.isBlank()) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "项目名称不能为空")
                        return@post
                    }
                    if (name.length > 120) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "项目名称不能超过 120 个字符")
                        return@post
                    }
                    val orientation = body.str("orientation").ifBlank { "landscape" }
                    if (orientation !in setOf("landscape", "portrait", "square")) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "orientation 只能是 landscape/portrait/square")
                        return@post
                    }
                    val agentMode = body.strOrNull("agent_mode")?.takeIf { it.isNotBlank() }
                    if (agentMode != null && agentMode !in setOf("storyboard", "shot_list")) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "agent_mode 只能是 storyboard 或 shot_list")
                        return@post
                    }
                    val view = try {
                        withContext(Dispatchers.IO) { container.projects.createProject(name, orientation, agentMode) }
                    } catch (error: Exception) {
                        Log.e(TAG, "Create project failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "PROJECT_CREATE_FAILED", "创建项目失败，请重试")
                        return@post
                    }
                    call.respondJson(projectJson(view), HttpStatusCode.Created)
                }

                get("/{projectId}") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val view = withContext(Dispatchers.IO) { container.projects.getProjectView(projectId) }
                    if (view == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@get
                    }
                    val brief = withContext(Dispatchers.IO) { container.analysisRepository.projectBrief(projectId) }
                    call.respondJson(projectJson(view, brief))
                }

                delete("/{projectId}") {
                    if (!call.authorize(token)) return@delete
                    val projectId = call.parameters["projectId"].orEmpty()
                    val deleted = withContext(Dispatchers.IO) { container.projects.deleteProject(projectId) }
                    if (!deleted) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@delete
                    }
                    call.respond(HttpStatusCode.NoContent)
                }

                post("/{projectId}/upload") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val outcome = withContext(Dispatchers.IO) { receiveUpload(call, container, project) }
                    when (outcome) {
                        is UploadOutcome.Success -> call.respondJson(mediaJson(outcome.media), HttpStatusCode.Created)
                        is UploadOutcome.Failure -> call.respondError(outcome.status, outcome.code, outcome.message)
                    }
                }

                delete("/{projectId}/media/{mediaId}") {
                    if (!call.authorize(token)) return@delete
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val deleted = withContext(Dispatchers.IO) { container.projects.deleteMedia(projectId, mediaId) }
                    if (!deleted) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@delete
                    }
                    call.respond(HttpStatusCode.NoContent)
                }

                get("/{projectId}/media/{mediaId}/content") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@get
                    }
                    val file = container.paths.resolveProjectFile(projectId, media.filePath)
                    if (file == null || !file.isFile) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_FILE_MISSING", "素材文件不存在或无法访问")
                        return@get
                    }
                    call.response.header(HttpHeaders.CacheControl, "private, max-age=3600")
                    call.respondFile(file)
                }

                get("/{projectId}/media/{mediaId}/waveform") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@get
                    }
                    val points = call.request.queryParameters["points"]?.toIntOrNull()?.coerceIn(1, 4000) ?: 120
                    val file = container.paths.resolveProjectFile(projectId, media.filePath)?.takeIf { it.isFile }
                    val cacheKey = media.contentSha256?.takeIf { it.isNotBlank() } ?: media.id
                    val result = if (file != null) {
                        withContext(Dispatchers.IO) { container.mediaCache.waveform(file, cacheKey, points) }
                    } else null
                    call.respondJson(waveformJson("media_id", mediaId, points, result))
                }

                get("/{projectId}/media/{mediaId}/thumbnail") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val timeMs = call.request.queryParameters["t_ms"]?.toLongOrNull()?.coerceAtLeast(0L) ?: 0L
                    val heightPx = call.request.queryParameters["h"]?.toIntOrNull()?.coerceIn(48, 480) ?: 160
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@get
                    }
                    val file = container.paths.resolveProjectFile(projectId, media.filePath)
                    if (file == null || !file.isFile) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_FILE_MISSING", "素材文件不存在或无法访问")
                        return@get
                    }
                    val cacheKey = media.contentSha256?.takeIf { it.isNotBlank() } ?: media.id
                    val thumb = withContext(Dispatchers.IO) {
                        container.mediaCache.thumbnail(file, cacheKey, media.fileType, timeMs, heightPx)
                    }
                    if (thumb == null || !thumb.isFile) {
                        call.respondError(HttpStatusCode.NotFound, "THUMBNAIL_UNAVAILABLE", "无法生成缩略图")
                        return@get
                    }
                    call.response.header(HttpHeaders.CacheControl, "private, max-age=3600")
                    call.respondFile(thumb)
                }

                get("/{projectId}/proxy-status") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val view = withContext(Dispatchers.IO) { container.projects.getProjectView(projectId) }
                    if (view == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@get
                    }
                    call.respondJson(buildJsonObject {
                        put("project_id", projectId)
                        put("items", buildJsonObject {
                            view.media.forEach { media -> put(media.id, directProxyJson(media.id)) }
                        })
                    })
                }

                get("/{projectId}/media/{mediaId}/proxy") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@get
                    }
                    call.respondJson(directProxyJson(mediaId))
                }

                post("/{projectId}/media/{mediaId}/proxy/retry") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@post
                    }
                    call.respondJson(directProxyJson(mediaId))
                }
                get("/{projectId}/analysis") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val exists = withContext(Dispatchers.IO) { container.projects.getProject(projectId) != null }
                    if (!exists) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@get
                    }
                    val runs = withContext(Dispatchers.IO) { container.analysisManager.listLatestRuns(projectId) }
                    call.respondJson(JsonArray(runs.map { container.analysisManager.runReadJson(it) }))
                }

                post("/{projectId}/analysis/start-all") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) { container.analysisManager.startAll(project) }
                        call.respondJson(result, HttpStatusCode.Accepted)
                    } catch (error: Exception) {
                        Log.e(TAG, "Start all analysis failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "ANALYSIS_START_FAILED", "启动批量分析失败，请重试")
                    }
                }

                post("/{projectId}/analysis/search") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    val queryElement = body["query"]
                    val query = (queryElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                    if (query == null || query.length !in 1..500) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "query 长度需在 1–500 之间")
                        return@post
                    }
                    val topKElement = body["top_k"]
                    val topK = if (topKElement == null || topKElement is JsonNull) 8 else {
                        val value = (topKElement as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
                        if (value == null || value !in 1..50) {
                            call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "top_k 必须在 1–50 之间")
                            return@post
                        }
                        value
                    }
                    val mediaIdElement = body["media_id"]
                    val mediaId = if (mediaIdElement == null || mediaIdElement is JsonNull) null
                    else (mediaIdElement as? JsonPrimitive)?.takeIf { it.isString }?.content
                    if (mediaIdElement != null && mediaIdElement !is JsonNull && mediaId == null) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "media_id 必须是字符串")
                        return@post
                    }
                    if (mediaId != null) {
                        val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                        if (media == null) {
                            call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                            return@post
                        }
                    }
                    val kindsElement = body["kinds"]
                    val kinds = ArrayList<String>()
                    if (kindsElement != null && kindsElement !is JsonNull) {
                        val array = kindsElement as? JsonArray
                        if (array == null || array.any { it !is JsonPrimitive || !(it as JsonPrimitive).isString }) {
                            call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "kinds 必须是字符串数组")
                            return@post
                        }
                        kinds.addAll(array.map { (it as JsonPrimitive).content })
                    }
                    fun optionalInt(key: String): Pair<Boolean, Int?> {
                        val element = body[key] ?: return true to null
                        if (element is JsonNull) return true to null
                        val value = (element as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toIntOrNull()
                        if (value == null || value < 0) return false to null
                        return true to value
                    }
                    val (startValid, startMs) = optionalInt("start_ms")
                    val (endValid, endMs) = optionalInt("end_ms")
                    if (!startValid || !endValid) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "start_ms/end_ms 必须是非负整数")
                        return@post
                    }
                    if (startMs != null && endMs != null && startMs >= endMs) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "start_ms 必须小于 end_ms")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) {
                            container.analysisManager.search(projectId, query, mediaId, kinds, startMs, endMs, topK)
                        }
                        call.respondJson(result)
                    } catch (error: ModelNotConfiguredException) {
                        call.respondError(HttpStatusCode.BadGateway, "MODEL_NOT_CONFIGURED", error.message ?: "未配置向量模型")
                    } catch (error: ModelCallException) {
                        call.respondError(HttpStatusCode.BadGateway, "EMBEDDING_UNAVAILABLE", "向量化服务不可用：" + (error.message ?: "调用失败"))
                    } catch (error: Exception) {
                        Log.e(TAG, "Analysis search failed", error)
                        call.respondError(HttpStatusCode.BadGateway, "RETRIEVAL_FAILED", "检索失败，请稍后重试")
                    }
                }

                post("/{projectId}/media/{mediaId}/analysis") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val mediaId = call.parameters["mediaId"].orEmpty()
                    val force = call.request.queryParameters["force"]?.lowercase() in setOf("true", "1", "yes")
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val media = withContext(Dispatchers.IO) { container.projects.findMedia(projectId, mediaId) }
                    if (media == null) {
                        call.respondError(HttpStatusCode.NotFound, "MEDIA_NOT_FOUND", "素材不存在")
                        return@post
                    }
                    try {
                        val run = withContext(Dispatchers.IO) { container.analysisManager.startAnalysis(project, media, force) }
                        call.respondJson(container.analysisManager.runReadJson(run), HttpStatusCode.Accepted)
                    } catch (error: AnalysisConflictException) {
                        call.respondError(HttpStatusCode.Conflict, "ANALYSIS_CONFLICT", error.message ?: "无法开始分析")
                    } catch (error: Exception) {
                        Log.e(TAG, "Start analysis failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "ANALYSIS_START_FAILED", "启动分析失败，请重试")
                    }
                }

                // --- P3: editing document (timeline) ---
                get("/{projectId}/editing/project") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val draftId = call.request.queryParameters["draft_id"]?.takeIf { it.isNotBlank() }
                    val result = withContext(Dispatchers.IO) { container.agentManager.editingProjection(projectId, draftId) }
                    if (result == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@get
                    }
                    call.respondJson(result.first)
                }

                // --- P5: editable workbench (shared EditingDocument 1.7 + draft/undo) ---
                get("/{projectId}/workbench") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val draftId = call.request.queryParameters["draft_id"]?.takeIf { it.isNotBlank() }
                    try {
                        val state = withContext(Dispatchers.IO) { container.workbenchEditing.state(projectId, draftId) }
                        call.respondJson(state)
                    } catch (error: WorkbenchNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
                    } catch (error: EditingException) {
                        call.respondError(HttpStatusCode.Conflict, error.code, error.message)
                    }
                }

                get("/{projectId}/workbench/speech-intervals") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val draftId = call.request.queryParameters["draft_id"]?.takeIf { it.isNotBlank() }
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.speechIntervals(projectId, draftId) }
                        call.respondJson(result)
                    } catch (error: WorkbenchNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
                    } catch (error: EditingException) {
                        call.respondError(HttpStatusCode.Conflict, error.code, error.message)
                    }
                }

                post("/{projectId}/editing/ops") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody() ?: JsonObject(emptyMap())
                    val draftId = body.strVal("draft_id")?.takeIf { it.isNotBlank() }
                    try {
                        val state = withContext(Dispatchers.IO) { container.workbenchEditing.applyOp(projectId, draftId, body) }
                        call.respondJson(state)
                    } catch (error: WorkbenchLockedException) {
                        call.respondError(HttpStatusCode.Conflict, "EDITING_LOCKED_AGENT_RUNNING", error.message ?: "AI 任务运行中，手动编辑已锁定")
                    } catch (error: WorkbenchNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
                    } catch (error: EditingException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, error.code, error.message)
                    } catch (error: IllegalArgumentException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "EDITING_VALIDATION_FAILED", error.message ?: "操作参数非法")
                    }
                }

                // --- P17: versions / checkpoints / recent changes ---
                get("/{projectId}/editing/versions") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    try {
                        val versions = withContext(Dispatchers.IO) { container.workbenchEditing.listVersions(projectId) }
                        call.respondJson(versions)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                post("/{projectId}/editing/versions") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.createVersion(projectId, body) }
                        call.respondJson(result, HttpStatusCode.Created)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                post("/{projectId}/editing/versions/{versionId}/restore") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val versionId = call.parameters["versionId"].orEmpty()
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.restoreVersion(projectId, versionId) }
                        call.respondJson(result)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                delete("/{projectId}/editing/versions/{versionId}") {
                    if (!call.authorize(token)) return@delete
                    val projectId = call.parameters["projectId"].orEmpty()
                    val versionId = call.parameters["versionId"].orEmpty()
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.deleteVersion(projectId, versionId) }
                        call.respondJson(result)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                get("/{projectId}/editing/checkpoints") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    try {
                        val checkpoints = withContext(Dispatchers.IO) { container.workbenchEditing.listCheckpoints(projectId) }
                        call.respondJson(checkpoints)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                post("/{projectId}/editing/checkpoints") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.createCheckpoint(projectId, body) }
                        call.respondJson(result, HttpStatusCode.Created)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                post("/{projectId}/editing/checkpoints/{checkpointId}/restore") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val checkpointId = call.parameters["checkpointId"].orEmpty()
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.restoreCheckpoint(projectId, checkpointId) }
                        call.respondJson(result)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                delete("/{projectId}/editing/checkpoints/{checkpointId}") {
                    if (!call.authorize(token)) return@delete
                    val projectId = call.parameters["projectId"].orEmpty()
                    val checkpointId = call.parameters["checkpointId"].orEmpty()
                    try {
                        val result = withContext(Dispatchers.IO) { container.workbenchEditing.deleteCheckpoint(projectId, checkpointId) }
                        call.respondJson(result)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                get("/{projectId}/editing/changes") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val sinceRaw = call.request.queryParameters["since_revision"] ?: "0"
                    val limitRaw = call.request.queryParameters["limit"] ?: "100"
                    val since = sinceRaw.toIntOrNull()
                    val limit = limitRaw.toIntOrNull()
                    if (since == null || since < 0 || limit == null || limit < 1) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "EDITING_OP_INVALID", "since_revision/limit 非法")
                        return@get
                    }
                    try {
                        val result = withContext(Dispatchers.IO) {
                            container.workbenchEditing.changes(projectId, since, limit.coerceAtMost(500))
                        }
                        call.respondJson(result)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                // --- P16: local recording save + TTS synthesis ---
                post("/{projectId}/editing/recordings") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) {
                            container.audioStudio.saveRecording(
                                projectId,
                                body.strVal("recording_id").orEmpty(),
                                body.strVal("name"),
                            )
                        }
                        call.respondJson(result, HttpStatusCode.Created)
                    } catch (error: WorkbenchNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
                    } catch (error: WorkbenchLockedException) {
                        call.respondError(HttpStatusCode.Conflict, "EDITING_LOCKED_AGENT_RUNNING", error.message ?: "AI 任务运行中，手动编辑已锁定")
                    } catch (error: AudioStudioNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "RECORDING_NOT_FOUND", error.message ?: "录音文件不存在或已过期")
                    } catch (error: AudioStudioException) {
                        call.respondError(HttpStatusCode.fromValue(error.httpStatus), error.code, error.message)
                    } catch (error: Exception) {
                        Log.e(TAG, "Save recording failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "RECORDING_SAVE_FAILED", "保存录音失败，请重试")
                    }
                }

                post("/{projectId}/editing/tts") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    try {
                        val result = withContext(Dispatchers.IO) {
                            container.audioStudio.synthesizeTts(
                                projectId,
                                body.strVal("text").orEmpty(),
                                body.strVal("voice"),
                                body.strVal("style"),
                            )
                        }
                        call.respondJson(result, HttpStatusCode.Created)
                    } catch (error: WorkbenchNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
                    } catch (error: WorkbenchLockedException) {
                        call.respondError(HttpStatusCode.Conflict, "EDITING_LOCKED_AGENT_RUNNING", error.message ?: "AI 任务运行中，手动编辑已锁定")
                    } catch (error: ModelNotConfiguredException) {
                        call.respondError(
                            HttpStatusCode.ServiceUnavailable,
                            "TTS_NOT_CONFIGURED",
                            error.message ?: "未配置「语音合成」模型：请到「设置 → 模型服务」填写 API Key 后重试",
                        )
                    } catch (error: ModelCallException) {
                        call.respondError(HttpStatusCode.BadGateway, "TTS_FAILED", "TTS 合成失败：" + (error.message ?: "请稍后重试"))
                    } catch (error: AudioStudioException) {
                        call.respondError(HttpStatusCode.fromValue(error.httpStatus), error.code, error.message)
                    } catch (error: Exception) {
                        Log.e(TAG, "TTS synthesis failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "TTS_FAILED", "TTS 合成失败，请稍后重试")
                    }
                }

                get("/{projectId}/assets/{assetId}/thumbnail") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val assetId = call.parameters["assetId"].orEmpty()
                    val timeMs = call.request.queryParameters["t_ms"]?.toLongOrNull()?.coerceAtLeast(0L) ?: 0L
                    val heightPx = call.request.queryParameters["h"]?.toIntOrNull()?.coerceIn(48, 480) ?: 160
                    val prepared = withContext(Dispatchers.IO) {
                        val asset = container.workbenchEditing.resolveAsset(projectId, assetId) ?: return@withContext null
                        val file = container.workbenchEditing.resolveAssetFile(projectId, asset) ?: return@withContext null
                        Triple(asset, file, asset.strVal("type") ?: "video")
                    }
                    if (prepared == null) {
                        call.respondError(HttpStatusCode.NotFound, "ASSET_NOT_FOUND", "素材不存在或文件缺失")
                        return@get
                    }
                    val (asset, file, mediaType) = prepared
                    val cacheKey = asset.objVal("source")?.strVal("sha256")?.takeIf { it.isNotBlank() }
                        ?: asset.objVal("source")?.strVal("media_id")?.takeIf { it.isNotBlank() }
                        ?: assetId
                    val thumb = withContext(Dispatchers.IO) {
                        container.mediaCache.thumbnail(file, cacheKey, mediaType, timeMs, heightPx)
                    }
                    if (thumb == null || !thumb.isFile) {
                        call.respondError(HttpStatusCode.NotFound, "THUMBNAIL_UNAVAILABLE", "无法生成缩略图")
                        return@get
                    }
                    call.response.header(HttpHeaders.CacheControl, "private, max-age=3600")
                    call.respondFile(thumb)
                }

                get("/{projectId}/assets/{assetId}/waveform") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val assetId = call.parameters["assetId"].orEmpty()
                    val points = call.request.queryParameters["points"]?.toIntOrNull()?.coerceIn(1, 4000) ?: 200
                    val prepared = withContext(Dispatchers.IO) {
                        val asset = container.workbenchEditing.resolveAsset(projectId, assetId) ?: return@withContext null
                        val file = container.workbenchEditing.resolveAssetFile(projectId, asset) ?: return@withContext null
                        val cacheKey = asset.objVal("source")?.strVal("sha256")?.takeIf { it.isNotBlank() }
                            ?: asset.objVal("source")?.strVal("media_id")?.takeIf { it.isNotBlank() }
                            ?: assetId
                        file to cacheKey
                    }
                    if (prepared == null) {
                        call.respondError(HttpStatusCode.NotFound, "ASSET_NOT_FOUND", "素材不存在或文件缺失")
                        return@get
                    }
                    val result = withContext(Dispatchers.IO) {
                        container.mediaCache.waveform(prepared.first, prepared.second, points)
                    }
                    call.respondJson(waveformJson("asset_id", assetId, points, result))
                }

                // --- P3: agent sessions / turns / drafts ---
                post("/{projectId}/agent/sessions") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val session = withContext(Dispatchers.IO) { container.agentManager.getOrCreateSession(projectId) }
                    call.respondJson(AgentRead.session(session))
                }

                get("/{projectId}/agent/sessions/{sessionId}") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val sessionId = call.parameters["sessionId"].orEmpty()
                    try {
                        val session = withContext(Dispatchers.IO) { container.agentManager.getSession(projectId, sessionId) }
                        call.respondJson(AgentRead.session(session))
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_SESSION_NOT_FOUND", error.message ?: "会话不存在")
                    }
                }

                get("/{projectId}/agent/sessions/{sessionId}/messages") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val sessionId = call.parameters["sessionId"].orEmpty()
                    val limit = call.request.queryParameters["limit"]?.toIntOrNull()?.coerceIn(1, 500) ?: 200
                    try {
                        val payload = withContext(Dispatchers.IO) {
                            val session = container.agentManager.getSession(projectId, sessionId)
                            val messages = container.agentManager.listMessages(sessionId, limit)
                            buildJsonObject {
                                put("session_id", session.id)
                                put("active_draft_id", session.activeDraftId?.let { JsonPrimitive(it) } ?: JsonNull)
                                put("current_turn_id", session.currentTurnId?.let { JsonPrimitive(it) } ?: JsonNull)
                                put("messages", JsonArray(messages.map { AgentRead.message(it) }))
                            }
                        }
                        call.respondJson(payload)
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_SESSION_NOT_FOUND", error.message ?: "会话不存在")
                    }
                }

                post("/{projectId}/agent/sessions/{sessionId}/messages") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val sessionId = call.parameters["sessionId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    val text = body.strVal("text")?.trim()
                    if (text.isNullOrEmpty() || text.length > 20000) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "text 长度需在 1–20000 之间")
                        return@post
                    }
                    val clientMessageId = body.strVal("client_message_id")?.takeIf { it.isNotBlank() }
                    if (clientMessageId != null && clientMessageId.length > 64) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "client_message_id 过长")
                        return@post
                    }
                    val playhead = body.intVal("playhead_ms")
                    if (playhead != null && playhead < 0) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "playhead_ms 必须为非负整数")
                        return@post
                    }
                    val selection = body.objVal("selection")
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    try {
                        val (turn, duplicate) = withContext(Dispatchers.IO) {
                            container.agentManager.startTurn(project, sessionId, text, clientMessageId, playhead, selection)
                        }
                        call.respondJson(
                            buildJsonObject {
                                put("turn_id", turn.id)
                                put("session_id", turn.sessionId ?: sessionId)
                                put("status", turn.status)
                                put("duplicate", duplicate)
                            },
                            HttpStatusCode.Accepted,
                        )
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_SESSION_NOT_FOUND", error.message ?: "会话不存在")
                    } catch (error: AgentConflictException) {
                        call.respondError(HttpStatusCode.Conflict, "AGENT_TURN_ACTIVE", error.message ?: "当前还有 AI 任务在运行")
                    } catch (error: AgentValidationException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", error.message ?: "参数校验失败")
                    }
                }

                get("/{projectId}/agent/turns/{turnId}") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val turnId = call.parameters["turnId"].orEmpty()
                    try {
                        val job = withContext(Dispatchers.IO) { container.agentManager.getTurn(projectId, turnId) }
                        call.respondJson(AgentRead.job(job))
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_TURN_NOT_FOUND", error.message ?: "AI 任务不存在")
                    }
                }

                get("/{projectId}/agent/turns/{turnId}/events") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val turnId = call.parameters["turnId"].orEmpty()
                    val sinceSeq = call.request.queryParameters["since_seq"]?.toIntOrNull()?.coerceAtLeast(0) ?: 0
                    val limit = call.request.queryParameters["limit"]?.toIntOrNull()?.coerceIn(1, 2000) ?: 500
                    try {
                        val payload = withContext(Dispatchers.IO) {
                            val job = container.agentManager.getTurn(projectId, turnId)
                            val events = container.agentManager.listEvents(projectId, turnId, sinceSeq, limit)
                            buildJsonObject {
                                put("turn_id", turnId)
                                put("status", job.status)
                                put("events", JsonArray(events.map { AgentRead.event(it) }))
                            }
                        }
                        call.respondJson(payload)
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_TURN_NOT_FOUND", error.message ?: "AI 任务不存在")
                    }
                }

                post("/{projectId}/agent/turns/{turnId}/cancel") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val turnId = call.parameters["turnId"].orEmpty()
                    try {
                        val job = withContext(Dispatchers.IO) { container.agentManager.cancelTurn(projectId, turnId) }
                        call.respondJson(AgentRead.job(job))
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_TURN_NOT_FOUND", error.message ?: "AI 任务不存在")
                    }
                }

                get("/{projectId}/agent/artifacts/{artifactId}") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val artifactId = call.parameters["artifactId"].orEmpty()
                    try {
                        val artifact = withContext(Dispatchers.IO) { container.agentManager.getArtifact(projectId, artifactId) }
                        call.respondJson(AgentRead.artifact(artifact))
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_ARTIFACT_NOT_FOUND", error.message ?: "产物不存在")
                    }
                }

                post("/{projectId}/agent/drafts/{draftId}/keep") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val draftId = call.parameters["draftId"].orEmpty()
                    try {
                        val payload = withContext(Dispatchers.IO) { container.agentManager.keepDraft(projectId, draftId) }
                        call.respondJson(payload)
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_DRAFT_NOT_FOUND", error.message ?: "草稿不存在或已失效")
                    } catch (error: AgentValidationException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "EDITING_VALIDATION_FAILED", error.message ?: "草稿校验失败")
                    }
                }

                post("/{projectId}/agent/drafts/{draftId}/discard") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val draftId = call.parameters["draftId"].orEmpty()
                    try {
                        val payload = withContext(Dispatchers.IO) { container.agentManager.discardDraft(projectId, draftId) }
                        call.respondJson(payload)
                    } catch (error: AgentNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "AGENT_DRAFT_NOT_FOUND", error.message ?: "草稿不存在或已失效")
                    }
                }

                // --- P4: 720p export jobs (preview composition is built natively) ---
                post("/{projectId}/renders") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody() ?: JsonObject(emptyMap())
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val bgm = body.boolVal("bgm") ?: true
                    val subtitles = body.boolVal("subtitles") ?: true
                    val draftId = body.strVal("draft_id")?.takeIf { it.isNotBlank() }
                    val options = try {
                        ExportOptions.parse(body)
                    } catch (error: RenderOptionsException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "RENDER_OPTIONS_INVALID", error.message ?: "导出参数非法")
                        return@post
                    }
                    try {
                        val job = withContext(Dispatchers.IO) {
                            container.renderManager.startRender(project, bgm, subtitles, draftId, options)
                        }
                        call.respondJson(renderJobJson(job), HttpStatusCode.Accepted)
                    } catch (error: RenderConflictException) {
                        call.respondError(HttpStatusCode.Conflict, "RENDER_ACTIVE", error.message ?: "已有导出任务在进行")
                    } catch (error: RenderOptionsException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "RENDER_OPTIONS_INVALID", error.message ?: "导出参数非法")
                    } catch (error: IllegalArgumentException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "RENDER_TIMELINE_INVALID", error.message ?: "时间线校验失败")
                    } catch (error: Exception) {
                        Log.e(TAG, "Start render failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "RENDER_START_FAILED", "启动导出失败，请重试")
                    }
                }

                post("/{projectId}/renders/covers") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val bytes = when (val outcome = receiveCoverUpload(call)) {
                        is CoverUploadOutcome.Success -> outcome.bytes
                        is CoverUploadOutcome.Failure -> {
                            call.respondError(outcome.status, outcome.code, outcome.message)
                            return@post
                        }
                    }
                    val saved = withContext(Dispatchers.IO) { saveNormalizedCover(container, projectId, bytes) }
                    when (saved) {
                        is CoverSaveOutcome.Success -> call.respondJson(buildJsonObject {
                            put("cover_id", saved.coverId)
                        }, HttpStatusCode.Created)
                        is CoverSaveOutcome.Failure -> call.respondError(saved.status, saved.code, saved.message)
                    }
                }

                post("/{projectId}/renders/covers/from-asset") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody() ?: JsonObject(emptyMap())
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val assetId = body.strVal("asset_id")?.trim().orEmpty()
                    if (assetId.isEmpty()) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "COVER_INVALID", "缺少素材编号")
                        return@post
                    }
                    val prepared = withContext(Dispatchers.IO) {
                        val asset = container.workbenchEditing.resolveAsset(projectId, assetId) ?: return@withContext null
                        val file = container.workbenchEditing.resolveAssetFile(projectId, asset) ?: return@withContext null
                        asset.strVal("type") to file
                    }
                    if (prepared == null) {
                        call.respondError(HttpStatusCode.NotFound, "ASSET_NOT_FOUND", "素材不存在或文件缺失")
                        return@post
                    }
                    if (prepared.first != "image") {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "COVER_INVALID", "只能选择图片素材作为封面")
                        return@post
                    }
                    val bytes = withContext(Dispatchers.IO) {
                        runCatching { CoverGenerator.normalizeFile(prepared.second) }
                    }
                    val normalizedBytes = bytes.getOrElse { error ->
                        val message = (error as? CoverImageException)?.message ?: "无法识别封面图片，请使用 JPG、PNG 或 WebP"
                        call.respondError(HttpStatusCode.UnprocessableEntity, "COVER_INVALID", message)
                        return@post
                    }
                    val saved = withContext(Dispatchers.IO) { saveNormalizedCover(container, projectId, normalizedBytes) }
                    when (saved) {
                        is CoverSaveOutcome.Success -> call.respondJson(buildJsonObject {
                            put("cover_id", saved.coverId)
                        }, HttpStatusCode.Created)
                        is CoverSaveOutcome.Failure -> call.respondError(saved.status, saved.code, saved.message)
                    }
                }

                get("/{projectId}/renders/covers/{coverId}/file") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val coverId = call.parameters["coverId"].orEmpty()
                    if (!ExportOptions.COVER_ID_PATTERN.matches(coverId)) {
                        call.respondError(HttpStatusCode.NotFound, "COVER_NOT_FOUND", "封面图片不存在")
                        return@get
                    }
                    val file = withContext(Dispatchers.IO) {
                        container.paths.resolveProjectFile(projectId, "covers/$coverId.jpg")?.takeIf { it.isFile }
                    }
                    if (file == null) {
                        call.respondError(HttpStatusCode.NotFound, "COVER_NOT_FOUND", "封面图片不存在")
                        return@get
                    }
                    call.respondMediaFile(file, ContentType.parse("image/jpeg"))
                }

                get("/{projectId}/renders") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val project = withContext(Dispatchers.IO) { container.projects.getProject(projectId) }
                    if (project == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@get
                    }
                    val jobs = withContext(Dispatchers.IO) { container.renderManager.listRenders(projectId) }
                    call.respondJson(JsonArray(jobs.map { renderJobJson(it) }))
                }

                get("/{projectId}/renders/{renderId}") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val renderId = call.parameters["renderId"].orEmpty()
                    val job = withContext(Dispatchers.IO) { container.renderManager.getRender(projectId, renderId) }
                    if (job == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_NOT_FOUND", "导出任务不存在")
                        return@get
                    }
                    call.respondJson(renderJobJson(job))
                }

                post("/{projectId}/renders/{renderId}/cancel") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val renderId = call.parameters["renderId"].orEmpty()
                    val job = withContext(Dispatchers.IO) { container.renderManager.cancelRender(projectId, renderId) }
                    if (job == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_NOT_FOUND", "导出任务不存在")
                        return@post
                    }
                    call.respondJson(renderJobJson(job))
                }

                get("/{projectId}/renders/{renderId}/cover") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val renderId = call.parameters["renderId"].orEmpty()
                    val job = withContext(Dispatchers.IO) { container.renderManager.getRender(projectId, renderId) }
                    if (job == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_NOT_FOUND", "导出任务不存在")
                        return@get
                    }
                    val coverPath = job.coverPath
                    if (coverPath == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_COVER_MISSING", "封面尚未生成")
                        return@get
                    }
                    val file = withContext(Dispatchers.IO) {
                        container.paths.resolveProjectFile(projectId, coverPath)?.takeIf { it.isFile }
                    }
                    if (file == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_COVER_MISSING", "封面文件不存在")
                        return@get
                    }
                    call.respondMediaFile(file, ContentType.parse("image/jpeg"))
                }

                delete("/{projectId}/renders/{renderId}") {
                    if (!call.authorize(token)) return@delete
                    val projectId = call.parameters["projectId"].orEmpty()
                    val renderId = call.parameters["renderId"].orEmpty()
                    try {
                        val deleted = withContext(Dispatchers.IO) { container.renderManager.deleteRender(projectId, renderId) }
                        if (!deleted) {
                            call.respondError(HttpStatusCode.NotFound, "RENDER_NOT_FOUND", "导出任务不存在")
                            return@delete
                        }
                        call.respond(HttpStatusCode.NoContent)
                    } catch (error: RenderConflictException) {
                        call.respondError(HttpStatusCode.Conflict, "RENDER_ACTIVE", error.message ?: "导出进行中，无法删除")
                    }
                }

                get("/{projectId}/renders/{renderId}/file") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val renderId = call.parameters["renderId"].orEmpty()
                    val job = withContext(Dispatchers.IO) { container.renderManager.getRender(projectId, renderId) }
                    if (job == null) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_NOT_FOUND", "导出任务不存在")
                        return@get
                    }
                    if (job.status != "succeeded" || job.outputPath == null) {
                        call.respondError(HttpStatusCode.Conflict, "RENDER_NOT_READY", "导出尚未完成")
                        return@get
                    }
                    val file = container.paths.resolveProjectFile(projectId, job.outputPath)
                    if (file == null || !file.isFile) {
                        call.respondError(HttpStatusCode.NotFound, "RENDER_FILE_MISSING", "导出文件不存在")
                        return@get
                    }
                    call.respondMediaFile(file, ContentType.parse("video/mp4"))
                }

                // --- P18: online/offline library import & project fonts ---
                post("/{projectId}/asset-library/import") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@post
                    }
                    val libraryAssetId = body.strVal("library_asset_id")?.trim().orEmpty()
                    if (libraryAssetId.isBlank() || libraryAssetId.length > 120) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "ASSET_LIBRARY_INVALID", "缺少合法的 library_asset_id")
                        return@post
                    }
                    val source = body.strVal("source")?.trim()?.lowercase()?.ifEmpty { null } ?: "online"
                    try {
                        val result = withContext(Dispatchers.IO) {
                            container.assetLibrary.importAsset(projectId, libraryAssetId, source)
                        }
                        call.respondJson(result)
                    } catch (error: LibraryException) {
                        call.respondLibraryFailure(error)
                    } catch (error: Exception) {
                        call.respondEditingFailure(error)
                    }
                }

                get("/{projectId}/fonts/{fontId}/content") {
                    if (!call.authorize(token)) return@get
                    val projectId = call.parameters["projectId"].orEmpty()
                    val fontId = call.parameters["fontId"].orEmpty()
                    val prepared = withContext(Dispatchers.IO) {
                        val font = container.workbenchEditing.resolveProjectFont(projectId, fontId) ?: return@withContext null
                        val relative = font.strVal("relative_path") ?: return@withContext null
                        val file = container.paths.resolveProjectFile(projectId, relative) ?: return@withContext null
                        if (!file.isFile) return@withContext null
                        val format = (font.strVal("format") ?: relative.substringAfterLast('.', "")).lowercase()
                        val mime = when (format) {
                            "otf" -> "font/otf"
                            "woff" -> "font/woff"
                            "woff2" -> "font/woff2"
                            else -> "font/ttf"
                        }
                        file to mime
                    }
                    if (prepared == null) {
                        call.respondError(HttpStatusCode.NotFound, "FONT_NOT_FOUND", "字体不存在或文件缺失")
                        return@get
                    }
                    call.respondMediaFile(prepared.first, ContentType.parse(prepared.second))
                }

                post("/{projectId}/fonts/upload") {
                    if (!call.authorize(token)) return@post
                    val projectId = call.parameters["projectId"].orEmpty()
                    if (withContext(Dispatchers.IO) { container.projects.getProject(projectId) } == null) {
                        call.respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", "项目不存在")
                        return@post
                    }
                    val outcome = receiveFontUpload(call)
                    when (outcome) {
                        is FontUploadOutcome.Failure -> {
                            call.respondError(outcome.status, outcome.code, outcome.message)
                            return@post
                        }
                        is FontUploadOutcome.Success -> {
                            val upload = outcome.upload
                            val libraryAsset = upload.fields["library_asset"]?.takeIf { it.isNotBlank() }?.let { raw ->
                                try {
                                    json.parseToJsonElement(raw) as? JsonObject
                                } catch (_: Exception) {
                                    null
                                }
                            }
                            try {
                                val result = withContext(Dispatchers.IO) {
                                    container.workbenchEditing.importLocalFont(
                                        projectId = projectId,
                                        fileName = upload.fileName,
                                        bytes = upload.bytes,
                                        libraryAsset = libraryAsset,
                                        familyOverride = upload.fields["family"],
                                    )
                                }
                                call.respondJson(result, HttpStatusCode.Created)
                            } catch (error: LibraryException) {
                                call.respondLibraryFailure(error)
                            } catch (error: Exception) {
                                call.respondEditingFailure(error)
                            }
                        }
                    }
                }
            }

            // --- P18 offline/online asset library (index + content proxy + settings) ---
            route("/asset-library") {
                get("/index") {
                    if (!call.authorize(token)) return@get
                    val refresh = call.request.queryParameters["refresh"]?.lowercase() in setOf("1", "true", "yes")
                    try {
                        val payload = withContext(Dispatchers.IO) { container.assetLibrary.index(refresh) }
                        call.respondJson(payload)
                    } catch (error: LibraryException) {
                        call.respondLibraryFailure(error)
                    } catch (error: Exception) {
                        Log.e(TAG, "Asset library index failed", error)
                        call.respondError(HttpStatusCode.BadGateway, "ASSET_LIBRARY_UNAVAILABLE", "读取素材库索引失败，请稍后重试")
                    }
                }

                get("/assets/{assetId}/content") {
                    if (!call.authorize(token)) return@get
                    val assetId = call.parameters["assetId"].orEmpty()
                    val source = call.request.queryParameters["source"]?.trim()?.lowercase().orEmpty().ifEmpty { "offline" }
                    if (source == "offline") {
                        try {
                            val (file, mime) = withContext(Dispatchers.IO) { container.assetLibrary.offlinePreviewFile(assetId) }
                            call.respondMediaFile(file, ContentType.parse(mime))
                        } catch (error: LibraryException) {
                            call.respondLibraryFailure(error)
                        } catch (error: Exception) {
                            Log.e(TAG, "Offline library content failed", error)
                            call.respondError(HttpStatusCode.NotFound, "ASSET_LIBRARY_CONTENT_MISSING", "离线素材文件不存在")
                        }
                        return@get
                    }
                    if (source != "online") {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "ASSET_LIBRARY_INVALID", "source 仅支持 online 或 offline")
                        return@get
                    }
                    val range = call.request.headers[HttpHeaders.Range]
                    val stream = try {
                        withContext(Dispatchers.IO) { container.assetLibrary.onlineContentStream(assetId, range) }
                    } catch (error: LibraryException) {
                        call.respondLibraryFailure(error)
                        return@get
                    } catch (error: Exception) {
                        Log.e(TAG, "Online library stream failed", error)
                        call.respondError(HttpStatusCode.BadGateway, "ASSET_LIBRARY_UNAVAILABLE", "读取在线素材失败，请稍后重试")
                        return@get
                    }
                    try {
                        val contentType = stream.contentType?.let { runCatching { ContentType.parse(it) }.getOrNull() } ?: ContentType.Application.OctetStream
                        call.response.header(HttpHeaders.CacheControl, "private, max-age=60")
                        stream.acceptRanges?.let { call.response.header(HttpHeaders.AcceptRanges, it) }
                        stream.etag?.let { call.response.header(HttpHeaders.ETag, it) }
                        stream.contentRange?.let { call.response.header(HttpHeaders.ContentRange, it) }
                        stream.contentLength?.let { call.response.header(HttpHeaders.ContentLength, it.toString()) }
                        val status = if (stream.statusCode == 206) HttpStatusCode.PartialContent else HttpStatusCode.OK
                        call.respondOutputStream(contentType, status) {
                            stream.stream.copyTo(this, 64 * 1024)
                        }
                    } catch (error: Exception) {
                        Log.w(TAG, "Online library stream copy interrupted", error)
                    } finally {
                        stream.close()
                    }
                }
            }

            route("/mobile/settings/asset-library") {
                get {
                    if (!call.authorize(token)) return@get
                    val payload = withContext(Dispatchers.IO) { container.settings.publicAssetLibrary() }
                    call.respondJson(payload)
                }

                put {
                    if (!call.authorize(token)) return@put
                    val body = call.parseJsonBody()
                    if (body == null) {
                        call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                        return@put
                    }
                    try {
                        val payload = withContext(Dispatchers.IO) { container.settings.updateAssetLibrary(body) }
                        withContext(Dispatchers.IO) { container.assetLibrary.refreshSettingsCache() }
                        call.respondJson(payload)
                    } catch (error: IllegalArgumentException) {
                        call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", error.message ?: "素材库设置不合法")
                    } catch (error: Exception) {
                        Log.e(TAG, "Save asset library settings failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "SETTINGS_SAVE_FAILED", "保存素材库设置失败，请重试")
                    }
                }

                post("/test") {
                    if (!call.authorize(token)) return@post
                    val result = withContext(Dispatchers.IO) { container.assetLibrary.testConnection() }
                    call.respondJson(result)
                }
            }

            // Minimal PC-compatible shape for ModelKeyNotice (no auth key values are exposed).
            get("/settings/models") {
                if (!call.authorize(token)) return@get
                val snapshot = withContext(Dispatchers.IO) { container.settings.publicSnapshot() }
                call.respondJson(buildJsonObject {
                    put("purposes", snapshot["purposes"] ?: JsonArray(emptyList()))
                    put("storage_path", "应用私有目录（Android Keystore 加密）")
                })
            }

            route("/mobile") {
                get("/diagnostics") {
                    if (!call.authorize(token)) return@get
                    val payload = withContext(Dispatchers.IO) {
                        val base = container.serverManager.diagnostics()
                        buildJsonObject {
                            base.forEach { (key, value) -> put(key, value) }
                            put("server_generation", generation)
                            put("app_version", BuildConfig.VERSION_NAME)
                        }
                    }
                    call.respondJson(payload)
                }

                route("/settings/models") {
                    get {
                        if (!call.authorize(token)) return@get
                        val snapshot = withContext(Dispatchers.IO) { container.settings.publicSnapshot() }
                        call.respondJson(snapshot)
                    }

                    put {
                        if (!call.authorize(token)) return@put
                        val body = call.parseJsonBody()
                        if (body == null) {
                            call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                            return@put
                        }
                        val snapshot = try {
                            withContext(Dispatchers.IO) { container.settings.update(body) }
                        } catch (error: IllegalArgumentException) {
                            call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", error.message ?: "设置不合法")
                            return@put
                        } catch (error: Exception) {
                            Log.e(TAG, "Save model settings failed", error)
                            call.respondError(HttpStatusCode.InternalServerError, "SETTINGS_SAVE_FAILED", "保存模型设置失败，请重试")
                            return@put
                        }
                        call.respondJson(snapshot)
                    }

                    post("/test") {
                        if (!call.authorize(token)) return@post
                        val body = call.parseJsonBody()
                        if (body == null) {
                            call.respondError(HttpStatusCode.BadRequest, "INVALID_JSON", "请求体不是合法 JSON")
                            return@post
                        }
                        val purpose = body.str("purpose")
                        val saved = withContext(Dispatchers.IO) { container.settings.getPurpose(purpose) }
                        if (saved == null) {
                            call.respondError(HttpStatusCode.UnprocessableEntity, "VALIDATION_ERROR", "未知的模型用途：$purpose")
                            return@post
                        }
                        val provider = body.strOrNull("provider")?.trim()?.takeIf { it.isNotBlank() } ?: saved.provider
                        val protocol = body.strOrNull("protocol")?.trim()?.takeIf { it.isNotBlank() } ?: saved.protocol
                        val baseUrl = body.strOrNull("base_url")?.trim()?.takeIf { it.isNotBlank() } ?: saved.baseUrl
                        val model = body.strOrNull("model")?.trim()?.takeIf { it.isNotBlank() } ?: saved.model
                        val typedKey = body.str("api_key")
                        val target = PurposeConfig(
                            purpose = purpose,
                            provider = provider,
                            protocol = protocol,
                            baseUrl = baseUrl.trimEnd('/'),
                            apiKey = typedKey.ifBlank { saved.apiKey },
                            model = model,
                            authHeader = if (provider == "xiaomimimo" || provider == "mimo") "api-key" else "bearer",
                        )
                        val result = container.probeClient.probe(target)
                        call.respondJson(buildJsonObject {
                            put("purpose", purpose)
                            put("ok", result.ok)
                            put("message", result.message)
                            put("latency_ms", result.latencyMs)
                            put("supported", result.supported)
                        })
                    }
                }

                get("/recordings/{recordingId}/file") {
                    if (!call.authorize(token)) return@get
                    val recordingId = call.parameters["recordingId"].orEmpty()
                    val file = withContext(Dispatchers.IO) { container.audioStudio.recordingTempFile(recordingId) }
                    if (file == null) {
                        call.respondError(HttpStatusCode.NotFound, "RECORDING_NOT_FOUND", "录音文件不存在或已过期")
                        return@get
                    }
                    call.response.header(HttpHeaders.CacheControl, "no-store")
                    call.response.header(HttpHeaders.ContentType, "audio/wav")
                    call.respondFile(file)
                }
            }

            // --- P4: compatibility self-check result & built-in BGM ---
            get("/mobile/p4check") {
                if (!call.authorize(token)) return@get
                val payload = withContext(Dispatchers.IO) {
                    val file = File(container.paths.dataDir, "p4check_result.json")
                    if (!file.isFile) {
                        buildJsonObject {
                            put("available", false)
                            put("result", JsonNull)
                        }
                    } else {
                        val parsed = runCatching { json.parseToJsonElement(file.readText(Charsets.UTF_8)) as? JsonObject }.getOrNull()
                        buildJsonObject {
                            put("available", parsed != null)
                            put("result", parsed ?: JsonNull)
                        }
                    }
                }
                call.respondJson(payload)
            }

            get("/mobile/bgm/file") {
                if (!call.authorize(token)) return@get
                val file = withContext(Dispatchers.IO) { container.renderAssets.builtinBgmFile() }
                call.respondMediaFile(file, ContentType.parse("audio/ogg"))
            }

            route("/analysis") {
                get("/runs/{runId}") {
                    if (!call.authorize(token)) return@get
                    val runId = call.parameters["runId"].orEmpty()
                    val run = withContext(Dispatchers.IO) { container.analysisRepository.getRun(runId) }
                    if (run == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_NOT_FOUND", "分析任务 " + runId + " 不存在")
                        return@get
                    }
                    call.respondJson(container.analysisManager.runReadJson(run))
                }

                get("/runs/{runId}/detail") {
                    if (!call.authorize(token)) return@get
                    val runId = call.parameters["runId"].orEmpty()
                    val run = withContext(Dispatchers.IO) { container.analysisRepository.getRun(runId) }
                    if (run == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_NOT_FOUND", "分析任务 " + runId + " 不存在")
                        return@get
                    }
                    val payloadText = withContext(Dispatchers.IO) { container.analysisRepository.getDocumentPayload(runId, "detail") }
                    if (payloadText == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_DETAIL_MISSING", "分析详情尚未生成")
                        return@get
                    }
                    val element = runCatching { json.parseToJsonElement(payloadText) }.getOrNull()
                    if (element == null) {
                        call.respondError(HttpStatusCode.InternalServerError, "ANALYSIS_DETAIL_CORRUPT", "分析详情无法解析")
                        return@get
                    }
                    call.respondJson(AnalysisJson.stripFilesystemPaths(element))
                }

                get("/runs/{runId}/overall") {
                    if (!call.authorize(token)) return@get
                    val runId = call.parameters["runId"].orEmpty()
                    val run = withContext(Dispatchers.IO) { container.analysisRepository.getRun(runId) }
                    if (run == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_NOT_FOUND", "分析任务 " + runId + " 不存在")
                        return@get
                    }
                    val payloadText = withContext(Dispatchers.IO) { container.analysisRepository.getDocumentPayload(runId, "overall") }
                    if (payloadText == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_INDEX_MISSING", "分析索引尚未生成")
                        return@get
                    }
                    val element = runCatching { json.parseToJsonElement(payloadText) }.getOrNull()
                    if (element == null) {
                        call.respondError(HttpStatusCode.InternalServerError, "ANALYSIS_INDEX_CORRUPT", "分析索引无法解析")
                        return@get
                    }
                    call.respondJson(element)
                }

                post("/runs/{runId}/reindex") {
                    if (!call.authorize(token)) return@post
                    val runId = call.parameters["runId"].orEmpty()
                    val run = withContext(Dispatchers.IO) { container.analysisRepository.getRun(runId) }
                    if (run == null) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_NOT_FOUND", "分析任务 " + runId + " 不存在")
                        return@post
                    }
                    try {
                        val updated = withContext(Dispatchers.IO) { container.analysisManager.reindex(runId) }
                        call.respondJson(container.analysisManager.runReadJson(updated), HttpStatusCode.Accepted)
                    } catch (error: AnalysisConflictException) {
                        call.respondError(HttpStatusCode.Conflict, "ANALYSIS_CONFLICT", error.message ?: "无法重建索引")
                    } catch (error: AnalysisNotFoundException) {
                        call.respondError(HttpStatusCode.NotFound, "ANALYSIS_NOT_FOUND", error.message ?: "分析任务不存在")
                    } catch (error: Exception) {
                        Log.e(TAG, "Reindex failed", error)
                        call.respondError(HttpStatusCode.InternalServerError, "ANALYSIS_REINDEX_FAILED", "重建索引失败，请重试")
                    }
                }
            }
        }

        get("/") {
            serveStatic(call, container, token, "")
        }
        get("/{path...}") {
            serveStatic(call, container, token, call.request.path().trimStart('/'))
        }
    }
}

private fun isClientDisconnect(cause: Throwable): Boolean {
    var current: Throwable? = cause
    var depth = 0
    while (current != null && depth < 8) {
        val typeName = current.javaClass.name
        val message = current.message.orEmpty()
        if (current is kotlinx.coroutines.CancellationException ||
            typeName.contains("ClosedByteChannelException") ||
            typeName.contains("ClosedWriteChannelException") ||
            message.contains("Broken pipe", ignoreCase = true) ||
            message.contains("Connection reset", ignoreCase = true)
        ) {
            return true
        }
        current = current.cause
        depth += 1
    }
    return false
}

private sealed interface UploadOutcome {
    data class Success(val media: MediaRecord) : UploadOutcome
    data class Failure(val status: HttpStatusCode, val code: String, val message: String) : UploadOutcome
}

private sealed interface CoverUploadOutcome {
    data class Success(val bytes: ByteArray) : CoverUploadOutcome
    data class Failure(val status: HttpStatusCode, val code: String, val message: String) : CoverUploadOutcome
}

private sealed interface CoverSaveOutcome {
    data class Success(val coverId: String) : CoverSaveOutcome
    data class Failure(val status: HttpStatusCode, val code: String, val message: String) : CoverSaveOutcome
}

private suspend fun receiveCoverUpload(call: ApplicationCall): CoverUploadOutcome {
    val multipart = try {
        call.receiveMultipart(formFieldLimit = CoverGenerator.MAX_UPLOAD_BYTES + 4L * 1024L * 1024L)
    } catch (error: Exception) {
        Log.w(TAG, "receiveMultipart (cover) failed: " + (error.message ?: error.javaClass.simpleName))
        return CoverUploadOutcome.Failure(HttpStatusCode.BadRequest, "INVALID_UPLOAD", "上传请求格式不正确")
    }
    try {
        while (true) {
            val part = multipart.readPart() ?: break
            try {
                if (part is PartData.FileItem) {
                    val bytes = part.provider().toInputStream().use { input ->
                        val buffer = ByteArray(64 * 1024)
                        val out = java.io.ByteArrayOutputStream()
                        var total = 0L
                        while (true) {
                            val read = input.read(buffer)
                            if (read < 0) break
                            if (read == 0) continue
                            total += read
                            if (total > CoverGenerator.MAX_UPLOAD_BYTES) {
                                return CoverUploadOutcome.Failure(
                                    HttpStatusCode.PayloadTooLarge,
                                    "COVER_TOO_LARGE",
                                    "封面图片不能超过 32 MB",
                                )
                            }
                            out.write(buffer, 0, read)
                        }
                        out.toByteArray()
                    }
                    return CoverUploadOutcome.Success(bytes)
                }
            } finally {
                part.dispose()
            }
        }
    } catch (error: Exception) {
        Log.w(TAG, "Cover upload failed: " + (error.message ?: error.javaClass.simpleName))
        return CoverUploadOutcome.Failure(HttpStatusCode.BadRequest, "INVALID_UPLOAD", "上传请求格式不正确")
    }
    return CoverUploadOutcome.Failure(HttpStatusCode.BadRequest, "NO_FILE", "未收到封面图片")
}

private fun saveNormalizedCover(container: AppContainer, projectId: String, rawBytes: ByteArray): CoverSaveOutcome {
    val normalized = try {
        CoverGenerator.normalizeSource(rawBytes)
    } catch (error: CoverImageException) {
        return CoverSaveOutcome.Failure(HttpStatusCode.UnprocessableEntity, "COVER_INVALID", error.message ?: "封面图片无效")
    } catch (error: Exception) {
        return CoverSaveOutcome.Failure(HttpStatusCode.UnprocessableEntity, "COVER_INVALID", "无法识别封面图片，请使用 JPG、PNG 或 WebP")
    }
    val coverId = EditingIds.random("cvr_")
    val destination = container.paths.resolveProjectFile(projectId, "covers/$coverId.jpg")
        ?: return CoverSaveOutcome.Failure(HttpStatusCode.InternalServerError, "COVER_SAVE_FAILED", "无法保存封面图片")
    return try {
        CoverGenerator.writeCover(destination, normalized)
        CoverSaveOutcome.Success(coverId)
    } catch (error: Exception) {
        Log.e(TAG, "Save cover failed", error)
        CoverSaveOutcome.Failure(HttpStatusCode.InternalServerError, "COVER_SAVE_FAILED", "保存封面图片失败")
    }
}

private class UploadTooLargeException : Exception()

private suspend fun receiveUpload(call: ApplicationCall, container: AppContainer, project: ProjectRecord): UploadOutcome {
    val multipart = try {
        call.receiveMultipart(formFieldLimit = MAX_UPLOAD_BYTES + 4L * 1024L * 1024L)
    } catch (error: Exception) {
        Log.w(TAG, "receiveMultipart failed: " + (error.message ?: error.javaClass.simpleName))
        return UploadOutcome.Failure(HttpStatusCode.BadRequest, "INVALID_UPLOAD", "上传请求格式不正确")
    }
    try {
        while (true) {
            val part = multipart.readPart() ?: break
            try {
                if (part is PartData.FileItem) {
                    return saveUploadedPart(container, project, part)
                }
            } finally {
                part.dispose()
            }
        }
    } catch (error: UploadTooLargeException) {
        return UploadOutcome.Failure(HttpStatusCode.PayloadTooLarge, "UPLOAD_TOO_LARGE", "素材超过 1 GB 上限，请压缩或裁剪后再导入")
    } catch (error: Exception) {
        val raw = error.message.orEmpty()
        if (raw.contains("limit", ignoreCase = true) || raw.contains("too large", ignoreCase = true)) {
            return UploadOutcome.Failure(HttpStatusCode.PayloadTooLarge, "UPLOAD_TOO_LARGE", "素材超过 1 GB 上限，请压缩或裁剪后再导入")
        }
        Log.e(TAG, "Upload failed", error)
        return UploadOutcome.Failure(HttpStatusCode.InternalServerError, "UPLOAD_FAILED", "上传失败，请重试")
    }
    return UploadOutcome.Failure(HttpStatusCode.BadRequest, "NO_FILE", "未收到上传文件")
}

private fun saveUploadedPart(container: AppContainer, project: ProjectRecord, part: PartData.FileItem): UploadOutcome {
    val rawName = part.originalFileName?.takeIf { it.isNotBlank() } ?: "upload.bin"
    val safeName = TextSafety.sanitizeFileName(rawName)
    val suffix = safeName.substringAfterLast('.', "").lowercase()
    val mediaType = when (suffix) {
        in VIDEO_EXTENSIONS -> "video"
        in IMAGE_EXTENSIONS -> "image"
        else -> return UploadOutcome.Failure(
            HttpStatusCode.UnsupportedMediaType,
            "UNSUPPORTED_MEDIA_TYPE",
            "当前版本仅支持导入视频/图片（mp4、mov、mkv、webm、m4v、3gp、jpg、png、webp、gif、heic）",
        )
    }
    val projectDir = container.paths.ensureProjectStructure(project.id)
    val sourceDir = File(projectDir, "source").apply { mkdirs() }
    val stem = safeName.substringBeforeLast('.', "media").take(60).ifBlank { "media" }
    val unique = UUID.randomUUID().toString().replace("-", "").take(6)
    val destName = stem + "_" + unique + "." + suffix
    val destination = File(sourceDir, destName)
    val partFile = File(sourceDir, "." + UUID.randomUUID().toString().replace("-", "") + ".part")
    val digest = MessageDigest.getInstance("SHA-256")
    var total = 0L
    var header = ByteArray(0)
    try {
        part.provider().toInputStream().use { input ->
            FileOutputStream(partFile).use { output ->
                val buffer = ByteArray(256 * 1024)
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    if (read == 0) continue
                    if (total + read > MAX_UPLOAD_BYTES) throw UploadTooLargeException()
                    if (total < 64L) {
                        val need = min(64 - total.toInt(), read)
                        header += buffer.copyOfRange(0, need)
                    }
                    output.write(buffer, 0, read)
                    digest.update(buffer, 0, read)
                    total += read
                }
                output.flush()
                output.fd.sync()
            }
        }
        if (total <= 0L) {
            return UploadOutcome.Failure(HttpStatusCode.UnsupportedMediaType, "EMPTY_FILE", "文件为空，无法作为素材")
        }
        if (!looksLike(suffix, header)) {
            return UploadOutcome.Failure(HttpStatusCode.UnsupportedMediaType, "MEDIA_TYPE_MISMATCH", "文件内容与扩展名不匹配")
        }
        if (destination.exists()) destination.delete()
        if (!partFile.renameTo(destination)) {
            partFile.copyTo(destination, overwrite = true)
        }
        val sha256 = digest.digest().joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
        val media = try {
            container.projects.addUploadedMedia(
                project = project,
                fileName = safeName,
                relativePath = "source/$destName",
                fileType = mediaType,
                fileSize = total,
                sha256 = sha256,
            )
        } catch (error: Exception) {
            destination.delete()
            throw error
        }
        return UploadOutcome.Success(media)
    } catch (error: UploadTooLargeException) {
        throw error
    } catch (error: Exception) {
        Log.e(TAG, "Save upload failed", error)
        return UploadOutcome.Failure(HttpStatusCode.InternalServerError, "UPLOAD_FAILED", "保存素材失败，请重试")
    } finally {
        if (partFile.exists()) partFile.delete()
    }
}

private fun looksLike(suffix: String, header: ByteArray): Boolean {
    fun ascii(offset: Int, text: String): Boolean {
        if (header.size < offset + text.length) return false
        for (index in text.indices) {
            if (header[offset + index].toInt().toChar() != text[index]) return false
        }
        return true
    }
    return when (suffix) {
        "jpg", "jpeg" -> header.size >= 3 && header[0] == 0xFF.toByte() && header[1] == 0xD8.toByte() && header[2] == 0xFF.toByte()
        "png" -> header.size >= 8 &&
            header[0] == 0x89.toByte() && header[1] == 0x50.toByte() && header[2] == 0x4E.toByte() && header[3] == 0x47.toByte() &&
            header[4] == 0x0D.toByte() && header[5] == 0x0A.toByte() && header[6] == 0x1A.toByte() && header[7] == 0x0A.toByte()
        "gif" -> ascii(0, "GIF8")
        "webp" -> ascii(0, "RIFF") && ascii(8, "WEBP")
        "heic", "heif" -> header.size >= 12 && ascii(4, "ftyp")
        "mp4", "mov", "m4v", "3gp" -> header.size >= 8 && ascii(4, "ftyp")
        "mkv", "webm" -> header.size >= 4 &&
            header[0] == 0x1A.toByte() && header[1] == 0x45.toByte() && header[2] == 0xDF.toByte() && header[3] == 0xA3.toByte()
        "avi" -> ascii(0, "RIFF") && ascii(8, "AVI ")
        else -> false
    }
}

private fun mediaMimeType(media: MediaRecord): ContentType {
    val suffix = media.fileName.substringAfterLast('.', "").lowercase()
    val type = when (suffix) {
        "mp4", "m4v" -> "video/mp4"
        "mov" -> "video/quicktime"
        "webm" -> "video/webm"
        "mkv" -> "video/x-matroska"
        "avi" -> "video/x-msvideo"
        "3gp" -> "video/3gpp"
        "jpg", "jpeg" -> "image/jpeg"
        "png" -> "image/png"
        "webp" -> "image/webp"
        "gif" -> "image/gif"
        "heic", "heif" -> "image/heic"
        else -> if (media.fileType == "image") "image/jpeg" else "video/mp4"
    }
    return ContentType.parse(type)
}

private suspend fun ApplicationCall.respondMediaFile(file: File, contentType: ContentType) {
    val total = file.length()
    response.header(HttpHeaders.AcceptRanges, "bytes")
    response.header(HttpHeaders.CacheControl, "private, max-age=3600")
    val rangeHeader = request.headers[HttpHeaders.Range]?.trim()
    if (rangeHeader.isNullOrEmpty()) {
        response.header(HttpHeaders.ContentLength, total.toString())
        respondOutputStream(contentType, HttpStatusCode.OK) {
            FileInputStream(file).use { input -> input.copyTo(this, 128 * 1024) }
        }
        return
    }
    val match = Regex("^bytes=(\\d*)-(\\d*)$").find(rangeHeader)
    if (match == null) {
        response.header(HttpHeaders.ContentRange, "bytes */" + total)
        respond(HttpStatusCode.RequestedRangeNotSatisfiable)
        return
    }
    val startRaw = match.groupValues[1]
    val endRaw = match.groupValues[2]
    if (startRaw.isEmpty() && endRaw.isEmpty()) {
        response.header(HttpHeaders.ContentRange, "bytes */" + total)
        respond(HttpStatusCode.RequestedRangeNotSatisfiable)
        return
    }
    val (start, end) = if (startRaw.isEmpty()) {
        val suffixLength = endRaw.toLongOrNull() ?: 0L
        if (suffixLength <= 0L) {
            response.header(HttpHeaders.ContentRange, "bytes */" + total)
            respond(HttpStatusCode.RequestedRangeNotSatisfiable)
            return
        }
        max(0L, total - suffixLength) to (total - 1)
    } else {
        val startValue = startRaw.toLongOrNull() ?: -1L
        val endValue = if (endRaw.isEmpty()) total - 1 else (endRaw.toLongOrNull() ?: -1L)
        startValue to min(endValue, total - 1)
    }
    if (start !in 0 until total || end < start) {
        response.header(HttpHeaders.ContentRange, "bytes */" + total)
        respond(HttpStatusCode.RequestedRangeNotSatisfiable)
        return
    }
    val length = end - start + 1
    response.header(HttpHeaders.ContentLength, length.toString())
    response.header(HttpHeaders.ContentRange, "bytes " + start + "-" + end + "/" + total)
    respondOutputStream(contentType, HttpStatusCode.PartialContent) {
        RandomAccessFile(file, "r").use { raf ->
            raf.seek(start)
            val buffer = ByteArray(128 * 1024)
            var remaining = length
            while (remaining > 0L) {
                val wanted = min(buffer.size.toLong(), remaining).toInt()
                val read = raf.read(buffer, 0, wanted)
                if (read <= 0) break
                write(buffer, 0, read)
                remaining -= read
            }
        }
    }
}

private suspend fun serveStatic(call: ApplicationCall, container: AppContainer, token: String, rawRelative: String) {
    if (!call.authorize(token)) return
    val relative = rawRelative.trimStart('/')
    if (relative == "api" || relative.startsWith("api/")) {
        call.respondError(HttpStatusCode.NotFound, "NOT_FOUND", "接口不存在")
        return
    }
    if (relative.contains("..") || relative.contains('\\')) {
        call.respondError(HttpStatusCode.BadRequest, "INVALID_PATH", "路径不合法")
        return
    }
    val target = relative.ifBlank { "index.html" }
    val bytes = readWebAsset(container, target)
    if (bytes != null) {
        call.response.header(HttpHeaders.CacheControl, cacheControlFor(target))
        call.respondBytes(bytes, contentTypeForStatic(target), HttpStatusCode.OK)
        return
    }
    val lastSegment = target.substringAfterLast('/')
    if (!lastSegment.contains('.')) {
        val fallback = readWebAsset(container, "index.html")
        if (fallback != null) {
            call.response.header(HttpHeaders.CacheControl, "no-cache")
            call.respondBytes(fallback, ContentType.parse("text/html; charset=utf-8"), HttpStatusCode.OK)
            return
        }
    }
    call.respondText("Not found", ContentType.Text.Plain, HttpStatusCode.NotFound)
}

private fun readWebAsset(container: AppContainer, target: String): ByteArray? {
    return try {
        container.appContext.assets.open("web/$target").use { it.readBytes() }
    } catch (_: FileNotFoundException) {
        null
    } catch (error: Exception) {
        Log.w(TAG, "Read asset failed: $target", error)
        null
    }
}

private fun cacheControlFor(target: String): String =
    if (target.startsWith("assets/")) "public, max-age=31536000, immutable" else "no-cache"

private fun contentTypeForStatic(target: String): ContentType = when (target.substringAfterLast('.', "").lowercase()) {
    "html" -> ContentType.parse("text/html; charset=utf-8")
    "js", "mjs" -> ContentType.parse("text/javascript; charset=utf-8")
    "css" -> ContentType.parse("text/css; charset=utf-8")
    "json" -> ContentType.Application.Json
    "svg" -> ContentType.parse("image/svg+xml")
    "png" -> ContentType.parse("image/png")
    "jpg", "jpeg" -> ContentType.parse("image/jpeg")
    "webp" -> ContentType.parse("image/webp")
    "gif" -> ContentType.parse("image/gif")
    "ico" -> ContentType.parse("image/x-icon")
    "woff2" -> ContentType.parse("font/woff2")
    "woff" -> ContentType.parse("font/woff")
    "ttf" -> ContentType.parse("font/ttf")
    "wasm" -> ContentType.parse("application/wasm")
    "map" -> ContentType.Application.Json
    else -> ContentType.Application.OctetStream
}

private fun waveformJson(idKey: String, idValue: String, points: Int, result: WaveformResult?): JsonObject = buildJsonObject {
    put(idKey, idValue)
    put("points", points)
    if (result == null) {
        put("duration_ms", JsonNull)
        put("sample_rate", JsonNull)
        put("peaks", JsonArray(emptyList()))
        put("cached", false)
        put("warnings", buildJsonArray { add(JsonPrimitive("无法生成波形：无音轨或解码失败")) })
    } else {
        put("duration_ms", result.durationMs)
        put("sample_rate", result.sampleRate)
        put("peaks", JsonArray(result.peaks.map { JsonPrimitive(it) }))
        put("cached", result.cached)
        put("warnings", JsonArray(emptyList()))
    }
}

private fun directProxyJson(mediaId: String): JsonObject = buildJsonObject {
    put("media_id", mediaId)
    put("required", false)
    put("status", "direct")
    put("error", JsonNull)
    put("revision", JsonNull)
    put("progress", JsonNull)
}

private fun projectJson(view: ProjectView, brief: JsonObject? = null): JsonObject = buildJsonObject {
    put("id", view.project.id)
    put("name", view.project.name)
    put("status", view.project.status)
    put("orientation", view.project.orientation)
    put("agent_mode", view.project.agentMode?.let { JsonPrimitive(it) } ?: JsonNull)
    put("created_at", view.project.createdAt)
    put("updated_at", view.project.updatedAt)
    put("media_files", buildJsonArray { view.media.forEach { add(mediaJson(it)) } })
    put("analysis", brief ?: JsonNull)
}

private fun renderJobJson(job: RenderJob): JsonObject = buildJsonObject {
    put("render_id", job.id)
    put("project_id", job.projectId)
    put("status", job.status)
    put("progress", job.progress)
    put("message", job.message)
    put("options", buildJsonObject {
        put("bgm", job.bgmEnabled)
        put("subtitles", job.subtitlesEnabled)
    })
    put("draft_id", job.draftId?.let { JsonPrimitive(it) } ?: JsonNull)
    put("output_path", job.outputPath?.let { JsonPrimitive(it) } ?: JsonNull)
    if (job.status == "succeeded" && job.outputPath != null) {
        put("file_url", JsonPrimitive("/api/projects/" + job.projectId + "/renders/" + job.id + "/file"))
    } else {
        put("file_url", JsonNull)
    }
    put("quality", job.quality)
    put("video_bitrate_kbps", job.videoBitrateKbps?.let { JsonPrimitive(it) } ?: JsonNull)
    put("fps", job.fps?.let { JsonPrimitive(it) } ?: JsonNull)
    put("start_ms", job.startMs)
    put("end_ms", job.endMs?.let { JsonPrimitive(it) } ?: JsonNull)
    put("timeline_duration_ms", job.timelineDurationMs?.let { JsonPrimitive(it) } ?: JsonNull)
    put("cover_mode", job.coverMode?.let { JsonPrimitive(it) } ?: JsonNull)
    put("cover_path", job.coverPath?.let { JsonPrimitive(it) } ?: JsonNull)
    if (job.coverPath != null) {
        put("cover_url", JsonPrimitive("/api/projects/" + job.projectId + "/renders/" + job.id + "/cover"))
    } else {
        put("cover_url", JsonNull)
    }
    val estimateDurationMs: Long = job.durationMs
        ?: ((job.endMs ?: job.timelineDurationMs ?: 0) - job.startMs).coerceAtLeast(0).toLong()
    val estimateBitrate = job.videoBitrateKbps ?: 0
    put(
        "estimated_size_bytes",
        if (estimateBitrate > 0 && estimateDurationMs > 0) {
            JsonPrimitive(ExportOptions.estimateSizeBytes(estimateDurationMs.toInt(), estimateBitrate))
        } else {
            JsonNull
        },
    )
    put("file_size_bytes", job.fileSizeBytes?.let { JsonPrimitive(it) } ?: JsonNull)
    put("duration_ms", job.durationMs?.let { JsonPrimitive(it) } ?: JsonNull)
    put("width", job.width?.let { JsonPrimitive(it) } ?: JsonNull)
    put("height", job.height?.let { JsonPrimitive(it) } ?: JsonNull)
    put("video_mime_type", job.videoMimeType?.let { JsonPrimitive(it) } ?: JsonNull)
    put("audio_mime_type", job.audioMimeType?.let { JsonPrimitive(it) } ?: JsonNull)
    put("video_encoder", job.videoEncoder?.let { JsonPrimitive(it) } ?: JsonNull)
    put("audio_encoder", job.audioEncoder?.let { JsonPrimitive(it) } ?: JsonNull)
    put("error", job.error?.let { JsonPrimitive(it) } ?: JsonNull)
    put("error_code", job.errorCode?.let { JsonPrimitive(it) } ?: JsonNull)
    put("warnings", JsonArray(job.warnings.map { JsonPrimitive(it) }))
    put("created_at", job.createdAt)
    put("started_at", job.startedAt?.let { JsonPrimitive(it) } ?: JsonNull)
    put("finished_at", job.finishedAt?.let { JsonPrimitive(it) } ?: JsonNull)
}

private fun mediaJson(media: MediaRecord): JsonObject = buildJsonObject {
    put("id", media.id)
    put("file_name", media.fileName)
    put("file_type", media.fileType)
    put("file_size", media.fileSize)
    put("created_at", media.createdAt)
}


private suspend fun ApplicationCall.respondLibraryFailure(error: LibraryException) {
    val status = when (error.httpStatus) {
        404 -> HttpStatusCode.NotFound
        413 -> HttpStatusCode.PayloadTooLarge
        502 -> HttpStatusCode.BadGateway
        503 -> HttpStatusCode.ServiceUnavailable
        else -> HttpStatusCode.UnprocessableEntity
    }
    respondError(status, error.code, error.message ?: "素材库操作失败")
}

private data class FontUpload(val fileName: String, val bytes: ByteArray, val fields: Map<String, String>)

private sealed interface FontUploadOutcome {
    data class Success(val upload: FontUpload) : FontUploadOutcome
    data class Failure(val status: HttpStatusCode, val code: String, val message: String) : FontUploadOutcome
}

private class FontUploadTooLarge : Exception()

private suspend fun receiveFontUpload(call: ApplicationCall): FontUploadOutcome {
    val maxBytes = 20L * 1024L * 1024L
    val multipart = try {
        call.receiveMultipart(formFieldLimit = maxBytes + 2L * 1024L * 1024L)
    } catch (error: Exception) {
        Log.w(TAG, "receiveMultipart (font) failed: " + (error.message ?: error.javaClass.simpleName))
        return FontUploadOutcome.Failure(HttpStatusCode.BadRequest, "INVALID_UPLOAD", "上传请求格式不正确")
    }
    val fields = LinkedHashMap<String, String>()
    var fileName: String? = null
    var bytes: ByteArray? = null
    try {
        while (true) {
            val part = multipart.readPart() ?: break
            try {
                when (part) {
                    is PartData.FormItem -> fields[part.name.orEmpty()] = part.value
                    is PartData.FileItem -> {
                        if (bytes == null) {
                            fileName = part.originalFileName?.takeIf { it.isNotBlank() } ?: "font.ttf"
                            val out = java.io.ByteArrayOutputStream()
                            val buffer = ByteArray(64 * 1024)
                            var total = 0L
                            part.provider().toInputStream().use { input ->
                                while (true) {
                                    val read = input.read(buffer)
                                    if (read < 0) break
                                    if (read == 0) continue
                                    total += read
                                    if (total > maxBytes) throw FontUploadTooLarge()
                                    out.write(buffer, 0, read)
                                }
                            }
                            bytes = out.toByteArray()
                        }
                    }
                    else -> Unit
                }
            } finally {
                part.dispose()
            }
        }
    } catch (_: FontUploadTooLarge) {
        return FontUploadOutcome.Failure(HttpStatusCode.PayloadTooLarge, "FONT_TOO_LARGE", "字体文件不能超过 20 MB")
    } catch (error: Exception) {
        val raw = error.message.orEmpty()
        if (raw.contains("limit", ignoreCase = true) || raw.contains("too large", ignoreCase = true)) {
            return FontUploadOutcome.Failure(HttpStatusCode.PayloadTooLarge, "FONT_TOO_LARGE", "字体文件不能超过 20 MB")
        }
        Log.w(TAG, "Font upload failed: " + (error.message ?: error.javaClass.simpleName))
        return FontUploadOutcome.Failure(HttpStatusCode.BadRequest, "INVALID_UPLOAD", "上传请求格式不正确")
    }
    val data = bytes ?: return FontUploadOutcome.Failure(HttpStatusCode.BadRequest, "NO_FILE", "未收到字体文件")
    if (data.isEmpty()) return FontUploadOutcome.Failure(HttpStatusCode.UnprocessableEntity, "FONT_EMPTY", "字体文件为空")
    return FontUploadOutcome.Success(FontUpload(fileName = fileName ?: "font.ttf", bytes = data, fields = fields))
}

private suspend fun ApplicationCall.respondEditingFailure(error: Exception) {
    when (error) {
        is WorkbenchNotFoundException -> respondError(HttpStatusCode.NotFound, "PROJECT_NOT_FOUND", error.message ?: "项目不存在")
        is WorkbenchLockedException -> respondError(
            HttpStatusCode.Conflict,
            "EDITING_LOCKED_AGENT_RUNNING",
            error.message ?: "AI 任务运行中，手动编辑已锁定",
        )
        is EditingException -> {
            val status = when (error.code) {
                "EDITING_VERSION_NOT_FOUND", "EDITING_CHECKPOINT_NOT_FOUND", "EDITING_DRAFT_NOT_FOUND" -> HttpStatusCode.NotFound
                "EDITING_INDEX_CONFLICT", "EDITING_LOCKED_AGENT_RUNNING" -> HttpStatusCode.Conflict
                else -> HttpStatusCode.UnprocessableEntity
            }
            respondError(status, error.code, error.message ?: "操作失败")
        }
        else -> {
            Log.e("LocalServer", "Version operation failed", error)
            respondError(HttpStatusCode.InternalServerError, "EDITING_VERSION_FAILED", "版本操作失败，请重试")
        }
    }
}

private suspend fun ApplicationCall.respondJson(element: JsonElement, status: HttpStatusCode = HttpStatusCode.OK) {
    respondText(element.toString(), ContentType.Application.Json, status)
}

private suspend fun ApplicationCall.respondError(status: HttpStatusCode, code: String, message: String) {
    respondJson(
        buildJsonObject {
            put("detail", buildJsonObject {
                put("code", code)
                put("message", message)
            })
        },
        status,
    )
}

private suspend fun ApplicationCall.parseJsonBody(): JsonObject? {
    val text = try {
        receiveText()
    } catch (_: Exception) {
        return null
    }
    if (text.isBlank() || text.length > 2 * 1024 * 1024) return null
    return try {
        json.parseToJsonElement(text) as? JsonObject
    } catch (_: Exception) {
        null
    }
}

private fun constantTimeEquals(a: String, b: String): Boolean =
    MessageDigest.isEqual(a.toByteArray(Charsets.UTF_8), b.toByteArray(Charsets.UTF_8))

private suspend fun ApplicationCall.authorize(token: String): Boolean {
    val supplied = request.cookies[COOKIE_NAME]
    if (supplied != null && constantTimeEquals(supplied, token)) return true
    respondError(HttpStatusCode.Unauthorized, "LOCAL_SESSION_EXPIRED", "本地会话已失效，请重新打开应用")
    return false
}
