package com.storyforge.lite.render

import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.editing.EditingIds
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.io.File

/** One export job (720p). Persisted as projects/<id>/renders/jobs/<render_id>.json. */
data class RenderJob(
    val id: String,
    val projectId: String,
    val status: String,
    val progress: Int,
    val message: String,
    val bgmEnabled: Boolean,
    val subtitlesEnabled: Boolean,
    val outputPath: String?,
    val fileSizeBytes: Long?,
    val durationMs: Long?,
    val width: Int?,
    val height: Int?,
    val videoMimeType: String?,
    val audioMimeType: String?,
    val videoEncoder: String?,
    val audioEncoder: String?,
    val error: String?,
    val errorCode: String?,
    val warnings: List<String>,
    val createdAt: String,
    val startedAt: String?,
    val finishedAt: String?,
    val draftId: String? = null,
    val quality: String = "standard",
    val videoBitrateKbps: Int? = null,
    val fps: Int? = null,
    val startMs: Int = 0,
    val endMs: Int? = null,
    val timelineDurationMs: Int? = null,
    val coverMode: String? = null,
    val coverTimeMs: Int? = null,
    val coverId: String? = null,
    val coverPath: String? = null,
)

class RenderJobStore(private val paths: StoryForgePaths) {
    private val json = Json {
        prettyPrint = true
        prettyPrintIndent = "  "
    }

    fun newJobId(): String = EditingIds.random("rnd_")

    private fun jobsDir(projectId: String): File = File(File(paths.projectDir(projectId), "renders"), "jobs")

    private fun jobFile(projectId: String, renderId: String): File? {
        if (!Regex("^rnd_[a-f0-9]{12}$").matches(renderId)) return null
        return File(jobsDir(projectId), "$renderId.json")
    }

    fun toJson(job: RenderJob): JsonObject = buildJsonObject {
        put("render_id", job.id)
        put("project_id", job.projectId)
        put("status", job.status)
        put("progress", job.progress)
        put("message", job.message)
        put("options", buildJsonObject {
            put("bgm", job.bgmEnabled)
            put("subtitles", job.subtitlesEnabled)
        })
        put("output_path", job.outputPath?.let { JsonPrimitive(it) } ?: JsonNull)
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
        put("draft_id", job.draftId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("quality", job.quality)
        put("video_bitrate_kbps", job.videoBitrateKbps?.let { JsonPrimitive(it) } ?: JsonNull)
        put("fps", job.fps?.let { JsonPrimitive(it) } ?: JsonNull)
        put("start_ms", job.startMs)
        put("end_ms", job.endMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("timeline_duration_ms", job.timelineDurationMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("cover_mode", job.coverMode?.let { JsonPrimitive(it) } ?: JsonNull)
        put("cover_time_ms", job.coverTimeMs?.let { JsonPrimitive(it) } ?: JsonNull)
        put("cover_id", job.coverId?.let { JsonPrimitive(it) } ?: JsonNull)
        put("cover_path", job.coverPath?.let { JsonPrimitive(it) } ?: JsonNull)
    }

    private fun fromJson(obj: JsonObject): RenderJob? {
        val id = obj.strVal("render_id") ?: return null
        val projectId = obj.strVal("project_id") ?: return null
        val options = obj["options"] as? JsonObject
        val warnings = (obj["warnings"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()
        return RenderJob(
            id = id,
            projectId = projectId,
            status = obj.strVal("status") ?: "queued",
            progress = obj.intVal("progress") ?: 0,
            message = obj.strVal("message") ?: "",
            bgmEnabled = options?.boolVal("bgm") ?: true,
            subtitlesEnabled = options?.boolVal("subtitles") ?: true,
            outputPath = obj.strVal("output_path"),
            fileSizeBytes = (obj["file_size_bytes"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toLongOrNull(),
            durationMs = (obj["duration_ms"] as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toLongOrNull(),
            width = obj.intVal("width"),
            height = obj.intVal("height"),
            videoMimeType = obj.strVal("video_mime_type"),
            audioMimeType = obj.strVal("audio_mime_type"),
            videoEncoder = obj.strVal("video_encoder"),
            audioEncoder = obj.strVal("audio_encoder"),
            error = obj.strVal("error"),
            errorCode = obj.strVal("error_code"),
            warnings = warnings,
            createdAt = obj.strVal("created_at") ?: "",
            startedAt = obj.strVal("started_at"),
            finishedAt = obj.strVal("finished_at"),
            draftId = obj.strVal("draft_id"),
            quality = obj.strVal("quality") ?: "standard",
            videoBitrateKbps = obj.intVal("video_bitrate_kbps"),
            fps = obj.intVal("fps"),
            startMs = obj.intVal("start_ms") ?: 0,
            endMs = obj.intVal("end_ms"),
            timelineDurationMs = obj.intVal("timeline_duration_ms"),
            coverMode = obj.strVal("cover_mode"),
            coverTimeMs = obj.intVal("cover_time_ms"),
            coverId = obj.strVal("cover_id"),
            coverPath = obj.strVal("cover_path"),
        )
    }

    fun save(job: RenderJob) = synchronized(this) {
        val file = jobFile(job.projectId, job.id) ?: return
        file.parentFile?.mkdirs()
        val text = json.encodeToString(JsonObject.serializer(), toJson(job))
        AnalysisJson.writeAtomically(file, text.toByteArray(Charsets.UTF_8))
    }

    fun get(projectId: String, renderId: String): RenderJob? = synchronized(this) {
        val file = jobFile(projectId, renderId) ?: return null
        if (!file.isFile) return null
        runCatching {
            val obj = json.parseToJsonElement(file.readText(Charsets.UTF_8)) as? JsonObject ?: return null
            fromJson(obj)
        }.getOrNull()
    }

    fun delete(projectId: String, renderId: String): Boolean = synchronized(this) {
        val file = jobFile(projectId, renderId) ?: return false
        if (!file.isFile) return false
        file.delete()
    }

    fun list(projectId: String): List<RenderJob> = synchronized(this) {
        val dir = jobsDir(projectId)
        val files = dir.listFiles { file -> file.isFile && file.name.endsWith(".json") } ?: return emptyList()
        files.mapNotNull { file ->
            runCatching {
                val obj = json.parseToJsonElement(file.readText(Charsets.UTF_8)) as? JsonObject ?: return@runCatching null
                fromJson(obj)
            }.getOrNull()
        }.sortedByDescending { it.createdAt }
    }

    /** Marks jobs left queued/running by a dead process as interrupted and removes their partial outputs. */
    fun reconcileInterrupted(projectId: String): Int = synchronized(this) {
        var count = 0
        val now = TimeUtil.nowIso()
        for (job in list(projectId)) {
            if (job.status == "queued" || job.status == "running") {
                job.outputPath?.let { rel ->
                    paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }?.let { runCatching { it.delete() } }
                }
                save(job.copy(status = "failed", message = "应用进程曾被终止，导出任务已标记为中断", error = "应用进程曾被终止，导出任务已标记为中断", errorCode = "PROCESS_INTERRUPTED", finishedAt = now))
                count += 1
            }
        }
        return count
    }
}
