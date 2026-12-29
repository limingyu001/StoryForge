package com.storyforge.lite.render

import android.content.Context
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import androidx.media3.common.MimeTypes
import androidx.media3.transformer.Composition
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.AudioEncoderSettings
import androidx.media3.transformer.DefaultEncoderFactory
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import androidx.media3.transformer.VideoEncoderSettings
import com.storyforge.lite.analysis.AnalysisForegroundService
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.editing.EditingDocumentStore
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.ExportRangeSupport
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import kotlinx.serialization.json.JsonObject
import java.io.File
import java.util.Locale
import kotlin.math.max
import kotlin.math.min

class RenderConflictException(message: String) : Exception(message)

/**
 * Serial 720p export manager: builds a Media3 Composition from the committed EditingDocument, runs
 * Transformer on a dedicated looper thread, mirrors progress into the foreground service and persists
 * job state under renders/jobs/ so process death is reconciled on the next start.
 */
class RenderManager(
    private val context: Context,
    private val paths: StoryForgePaths,
    private val projects: ProjectRepository,
    private val editingDocuments: EditingDocumentStore,
    private val store: RenderJobStore,
    private val assets: RenderAssets,
) {
    private val lock = Any()
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    @Volatile private var started = false
    @Volatile private var activeJobId: String? = null
    @Volatile private var activeProjectId: String? = null
    @Volatile private var activeTransformer: Transformer? = null
    @Volatile private var cancelRequested = false

    private val progressRunnable = object : Runnable {
        override fun run() {
            val jobId = activeJobId ?: return
            val projectId = activeProjectId ?: return
            val transformer = activeTransformer ?: return
            val job = store.get(projectId, jobId) ?: return
            if (job.status != "running" || cancelRequested) return
            val holder = ProgressHolder()
            val state = transformer.getProgress(holder)
            if (state == Transformer.PROGRESS_STATE_AVAILABLE) {
                val progress = holder.progress.coerceIn(0, 99)
                if (progress != job.progress) {
                    store.save(job.copy(progress = progress, message = "导出中 $progress%"))
                    AnalysisForegroundService.updateHolder(context, HOLDER, "视频导出中", "导出中 · $progress%", progress)
                }
            }
            if (activeJobId == jobId && !cancelRequested) handler?.postDelayed(this, 600)
        }
    }

    private fun ensureStarted() {
        synchronized(lock) {
            if (started) return
            val worker = HandlerThread("sf-render").apply { start() }
            thread = worker
            handler = Handler(worker.looper)
            started = true
            var reconciled = 0
            runCatching {
                for (view in projects.listProjects()) {
                    reconciled += store.reconcileInterrupted(view.project.id)
                }
            }.onFailure { Log.w(TAG, "Render reconcile failed", it) }
            if (reconciled > 0) Log.i(TAG, "Render jobs reconciled interrupted=$reconciled")
        }
    }

    fun listRenders(projectId: String): List<RenderJob> {
        ensureStarted()
        return store.list(projectId)
    }

    fun getRender(projectId: String, renderId: String): RenderJob? {
        ensureStarted()
        return store.get(projectId, renderId)
    }

    fun startRender(
        project: ProjectRecord,
        bgmEnabled: Boolean,
        subtitlesEnabled: Boolean,
        draftId: String? = null,
        options: RenderOptions = RenderOptions(),
    ): RenderJob {
        ensureStarted()
        synchronized(lock) {
            if (activeJobId != null) throw RenderConflictException("已有导出任务在进行，请等待完成或取消")
            val normalizedDraftId = draftId?.trim()?.takeIf { it.isNotEmpty() }
            val docSnapshot = if (normalizedDraftId != null) {
                editingDocuments.loadDraft(project.id, normalizedDraftId)
            } else {
                editingDocuments.loadSynced(project.id)
            } ?: throw IllegalArgumentException(if (normalizedDraftId != null) "草稿不存在或已失效" else "项目缺少时间线文件")
            val issues = EditingDocuments.validate(docSnapshot)
            if (issues.isNotEmpty()) throw IllegalArgumentException(issues.joinToString("；").take(400))
            val timelineDurationMs = EditingDocuments.sequenceDurationMs(docSnapshot)
            val (targetWidth, targetHeight) = CompositionBuilder.targetSize(project)
            val formatFps = EditingDocuments.firstSequence(docSnapshot)
                ?.objVal("format")?.intVal("fps")?.takeIf { it in 1..120 } ?: 30
            val resolved = ExportOptions.resolve(
                options = options,
                targetWidth = targetWidth,
                targetHeight = targetHeight,
                defaultFps = formatFps,
                timelineDurationMs = timelineDurationMs,
            )
            val cover = resolved.cover
            if (cover?.mode == "image") {
                val coverId = cover.coverId ?: ""
                val coverFile = paths.resolveProjectFile(project.id, "covers/$coverId.jpg")
                if (coverFile == null || !coverFile.isFile) {
                    throw RenderOptionsException("封面图片不存在，请重新上传")
                }
            }
            val docForBuild = if (resolved.startMs == 0 && resolved.endMs >= timelineDurationMs) {
                docSnapshot
            } else {
                try {
                    ExportRangeSupport.sliceDocument(docSnapshot, resolved.startMs, resolved.endMs)
                } catch (e: IllegalArgumentException) {
                    throw RenderOptionsException(e.message ?: "导出区间无效")
                }
            }
            val now = TimeUtil.nowIso()
            val job = RenderJob(
                id = store.newJobId(),
                projectId = project.id,
                status = "queued",
                progress = 0,
                message = "排队中",
                bgmEnabled = bgmEnabled,
                subtitlesEnabled = subtitlesEnabled,
                outputPath = null,
                fileSizeBytes = null,
                durationMs = null,
                width = resolved.width,
                height = resolved.height,
                videoMimeType = null,
                audioMimeType = null,
                videoEncoder = null,
                audioEncoder = null,
                error = null,
                errorCode = null,
                warnings = emptyList(),
                createdAt = now,
                startedAt = null,
                finishedAt = null,
                draftId = normalizedDraftId,
                quality = resolved.quality,
                videoBitrateKbps = resolved.videoBitrateKbps,
                fps = resolved.fps,
                startMs = resolved.startMs,
                endMs = resolved.endMs,
                timelineDurationMs = timelineDurationMs,
                coverMode = cover?.mode,
                coverTimeMs = cover?.timeMs,
                coverId = cover?.coverId,
                coverPath = null,
            )
            store.save(job)
            activeJobId = job.id
            activeProjectId = project.id
            cancelRequested = false
            handler?.post { executeRender(project.id, job.id, bgmEnabled, subtitlesEnabled, docForBuild, resolved) }
            return job
        }
    }

    /** Removes a finished job plus its output video and generated cover. Active jobs are rejected. */
    fun deleteRender(projectId: String, renderId: String): Boolean {
        ensureStarted()
        synchronized(lock) {
            val job = store.get(projectId, renderId) ?: return false
            if (job.status == "queued" || job.status == "running" || activeJobId == renderId) {
                throw RenderConflictException("导出进行中，无法删除")
            }
            job.outputPath?.let { rel ->
                paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }?.let { runCatching { it.delete() } }
            }
            job.coverPath?.let { rel ->
                paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }?.let { runCatching { it.delete() } }
            }
            return store.delete(projectId, renderId)
        }
    }

    /** Resolves the finished MP4 for native share/save actions. */
    fun renderFilePath(projectId: String, renderId: String): File? {
        ensureStarted()
        val job = store.get(projectId, renderId) ?: return null
        if (job.status != "succeeded") return null
        return job.outputPath?.let { paths.resolveProjectFile(projectId, it) }?.takeIf { it.isFile }
    }

    fun cancelRender(projectId: String, renderId: String): RenderJob? {
        ensureStarted()
        val job = store.get(projectId, renderId) ?: return null
        if (job.status != "queued" && job.status != "running") return job
        synchronized(lock) {
            if (activeJobId == renderId) {
                cancelRequested = true
                handler?.post {
                    val transformer = activeTransformer
                    if (transformer != null) {
                        runCatching { transformer.cancel() }
                        finishCancelled(projectId, renderId)
                    } else {
                        finishCancelled(projectId, renderId)
                    }
                }
            } else {
                store.save(
                    job.copy(
                        status = "cancelled",
                        message = "已取消导出",
                        error = "已取消导出",
                        errorCode = "CANCELLED",
                        finishedAt = TimeUtil.nowIso(),
                    ),
                )
            }
        }
        return store.get(projectId, renderId) ?: job
    }

    private fun executeRender(
        projectId: String,
        jobId: String,
        bgmEnabled: Boolean,
        subtitlesEnabled: Boolean,
        docSnapshot: JsonObject,
        resolved: ResolvedRenderOptions,
    ) {
        val base = store.get(projectId, jobId)
        if (base == null) {
            cleanupActive(jobId)
            return
        }
        if (cancelRequested) {
            finishCancelled(projectId, jobId)
            return
        }
        val outputRelative = "renders/export_${jobId}.mp4"
        var job = base.copy(
            status = "running",
            progress = 0,
            message = "准备导出…",
            outputPath = outputRelative,
            startedAt = TimeUtil.nowIso(),
        )
        store.save(job)
        val project = projects.getProject(projectId)
        if (project == null) {
            failLocal(projectId, job, "PROJECT_NOT_FOUND", "项目不存在")
            return
        }
        val doc = docSnapshot
        val outputFile = paths.resolveProjectFile(projectId, outputRelative)
        if (outputFile == null) {
            failLocal(projectId, job, "RENDER_OUTPUT_INVALID", "无法解析导出路径")
            return
        }
        outputFile.parentFile?.mkdirs()
        if (outputFile.exists() && !outputFile.delete()) {
            failLocal(projectId, job, "RENDER_OUTPUT_INVALID", "无法覆盖已有导出文件")
            return
        }
        val built = try {
            CompositionBuilder.buildProjectComposition(
                paths = paths,
                assets = assets,
                project = project,
                doc = doc,
                bgmEnabled = bgmEnabled,
                subtitlesEnabled = subtitlesEnabled,
                renderTransitions = true,
                outputWidth = resolved.width,
                outputHeight = resolved.height,
            )
        } catch (e: Exception) {
            failLocal(projectId, job, "RENDER_TIMELINE_INVALID", e.message ?: "时间线无法生成合成")
            return
        }
        job = job.copy(width = built.width, height = built.height, warnings = built.warnings, message = "导出中…", progress = 1)
        store.save(job)
        AnalysisForegroundService.updateHolder(context, HOLDER, "视频导出中", "导出中 · 1%", 1)
        val encoderFactory = try {
            DefaultEncoderFactory.Builder(context)
                .setRequestedVideoEncoderSettings(
                    VideoEncoderSettings.Builder()
                        .setBitrate(resolved.videoBitrateKbps * 1000)
                        .build(),
                )
                .setRequestedAudioEncoderSettings(
                    AudioEncoderSettings.Builder()
                        .setBitrate(ExportOptions.AUDIO_BITRATE_KBPS * 1000)
                        .build(),
                )
                .build()
        } catch (e: Exception) {
            failLocal(projectId, job, "RENDER_ENGINE_INIT_FAILED", e.message ?: "编码器配置失败")
            return
        }
        val transformer = try {
            Transformer.Builder(context)
                .setVideoMimeType(MimeTypes.VIDEO_H264)
                .setAudioMimeType(MimeTypes.AUDIO_AAC)
                .setEncoderFactory(encoderFactory)
                .addListener(object : Transformer.Listener {
                    override fun onCompleted(composition: Composition, exportResult: ExportResult) {
                        if (cancelRequested) finishCancelled(projectId, jobId) else finishSuccess(projectId, jobId, exportResult)
                    }

                    override fun onError(composition: Composition, exportResult: ExportResult, exportException: ExportException) {
                        if (cancelRequested) finishCancelled(projectId, jobId) else finishFailure(projectId, jobId, exportException)
                    }
                })
                .build()
        } catch (e: Exception) {
            failLocal(projectId, job, "RENDER_ENGINE_INIT_FAILED", e.message ?: "导出引擎初始化失败")
            return
        }
        activeTransformer = transformer
        // Only start the foreground service once the composition and encoder are ready: a fast
        // validation failure (e.g. hidden video track) must not start then immediately stop it.
        AnalysisForegroundService.acquire(context, HOLDER, "视频导出中", "准备导出…", 0)
        try {
            transformer.start(built.composition, outputFile.absolutePath)
        } catch (e: Exception) {
            failLocal(projectId, job, "RENDER_START_FAILED", e.message ?: "启动导出失败")
            return
        }
        handler?.postDelayed(progressRunnable, 600)
        Log.i(TAG, "Render started job=$jobId project=$projectId size=${built.width}x${built.height} fps=${resolved.fps} bitrate=${resolved.videoBitrateKbps} range=${resolved.startMs}-${resolved.endMs} quality=${resolved.quality} clips=${built.clipCount} subtitles=${built.subtitleCount} bgm=$bgmEnabled cover=${resolved.cover?.mode}")
    }

    private fun cleanupActive(jobId: String) {
        if (activeJobId == jobId) {
            activeJobId = null
            activeProjectId = null
            activeTransformer = null
            cancelRequested = false
            handler?.removeCallbacks(progressRunnable)
            AnalysisForegroundService.release(context, HOLDER)
        }
    }

    private fun finishSuccess(projectId: String, jobId: String, result: ExportResult) {
        val job = store.get(projectId, jobId)
        if (job == null) {
            cleanupActive(jobId)
            return
        }
        val outputFile = job.outputPath?.let { paths.resolveProjectFile(projectId, it) }
        var warnings = job.warnings
        val coverWidth = result.width.takeIf { it > 0 } ?: job.width ?: 1280
        val coverHeight = result.height.takeIf { it > 0 } ?: job.height ?: 720
        var coverPath: String? = job.coverPath
        if (job.coverMode != null && outputFile != null && outputFile.isFile) {
            val coverRel = "covers/${jobId}_cover.jpg"
            try {
                val coverBytes = when (job.coverMode) {
                    "image" -> {
                        val source = jobsCoverSource(projectId, job)
                        CoverGenerator.fitCover(source, coverWidth, coverHeight)
                    }
                    else -> {
                        val rate = result.durationMs.takeIf { it > 0 } ?: (job.endMs?.minus(job.startMs) ?: 0).toLong()
                        val maxAbs = (job.endMs ?: Int.MAX_VALUE) - 1
                        val clampedAbs = if (job.endMs != null) {
                            max(job.startMs, min(job.coverTimeMs ?: 0, maxAbs.coerceAtLeast(job.startMs)))
                        } else {
                            max(0, job.coverTimeMs ?: 0)
                        }
                        var offsetMs = max(0, clampedAbs - job.startMs).toLong()
                        if (rate > 0) offsetMs = min(offsetMs, max(0, rate - 1))
                        CoverGenerator.generateFrameCover(outputFile, offsetMs, coverWidth, coverHeight)
                    }
                }
                val target = paths.resolveProjectFile(projectId, coverRel)
                if (target == null) throw CoverImageException("无法解析封面路径")
                CoverGenerator.writeCover(target, coverBytes)
                coverPath = coverRel
            } catch (e: Exception) {
                val message = "封面生成失败：" + (e.message ?: "未知错误")
                warnings = warnings + message
                Log.w(TAG, "Cover generation failed job=$jobId: $message")
            }
        }
        val updated = job.copy(
            status = "succeeded",
            progress = 100,
            message = "导出完成",
            fileSizeBytes = result.fileSizeBytes.takeIf { it > 0 } ?: outputFile?.length(),
            durationMs = result.durationMs.takeIf { it > 0 } ?: job.durationMs,
            width = result.width.takeIf { it > 0 } ?: job.width,
            height = result.height.takeIf { it > 0 } ?: job.height,
            videoMimeType = result.videoMimeType,
            audioMimeType = result.audioMimeType,
            videoEncoder = result.videoEncoderName,
            audioEncoder = result.audioEncoderName,
            error = null,
            errorCode = null,
            warnings = warnings,
            coverPath = coverPath,
            finishedAt = TimeUtil.nowIso(),
        )
        store.save(updated)
        Log.i(TAG, "Render succeeded job=$jobId size=${updated.fileSizeBytes} ${updated.width}x${updated.height} duration=${updated.durationMs} bitrate=${job.videoBitrateKbps} cover=${updated.coverPath} v=${updated.videoEncoder} a=${updated.audioEncoder}")
        cleanupActive(jobId)
    }

    private fun jobsCoverSource(projectId: String, job: RenderJob): ByteArray {
        val coverId = job.coverId ?: throw CoverImageException("缺少封面图片编号")
        val file = paths.resolveProjectFile(projectId, "covers/$coverId.jpg")
            ?: throw CoverImageException("封面图片不存在，请重新上传")
        if (!file.isFile) throw CoverImageException("封面图片不存在，请重新上传")
        return CoverGenerator.normalizeFile(file)
    }

    private fun finishFailure(projectId: String, jobId: String, exception: ExportException) {
        val job = store.get(projectId, jobId)
        if (job == null) {
            cleanupActive(jobId)
            return
        }
        val code = "RENDER_" + exception.errorCodeName.uppercase(Locale.US)
        val message = readableError(exception)
        deletePartial(projectId, job)
        store.save(job.copy(status = "failed", message = message, error = message, errorCode = code, finishedAt = TimeUtil.nowIso()))
        Log.e(TAG, "Render failed job=$jobId code=$code message=$message")
        cleanupActive(jobId)
    }

    private fun finishCancelled(projectId: String, jobId: String) {
        val job = store.get(projectId, jobId)
        if (job == null) {
            cleanupActive(jobId)
            return
        }
        deletePartial(projectId, job)
        store.save(
            job.copy(
                status = "cancelled",
                message = "已取消导出",
                error = "已取消导出",
                errorCode = "CANCELLED",
                finishedAt = TimeUtil.nowIso(),
            ),
        )
        Log.i(TAG, "Render cancelled job=$jobId")
        cleanupActive(jobId)
    }

    private fun failLocal(projectId: String, job: RenderJob, code: String, message: String) {
        deletePartial(projectId, job)
        store.save(job.copy(status = "failed", message = message, error = message, errorCode = code, finishedAt = TimeUtil.nowIso()))
        Log.e(TAG, "Render failed job=${job.id} code=$code message=$message")
        cleanupActive(job.id)
    }

    private fun deletePartial(projectId: String, job: RenderJob) {
        job.outputPath?.let { rel ->
            paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }?.let { file -> runCatching { file.delete() } }
        }
        job.coverPath?.let { rel ->
            paths.resolveProjectFile(projectId, rel)?.takeIf { it.isFile }?.let { file -> runCatching { file.delete() } }
        }
    }

    private fun readableError(exception: ExportException): String {
        val name = exception.errorCodeName
        val mapped = when (name) {
            "ERROR_CODE_DECODER_INIT_FAILED" -> "视频解码器初始化失败（设备可能不支持该素材编码）"
            "ERROR_CODE_DECODING_FORMAT_UNSUPPORTED", "ERROR_CODE_DECODING_FAILED" -> "素材编码格式无法解码"
            "ERROR_CODE_ENCODER_INIT_FAILED" -> "视频编码器初始化失败"
            "ERROR_CODE_ENCODING_FORMAT_UNSUPPORTED", "ERROR_CODE_ENCODING_FAILED" -> "视频编码失败"
            "ERROR_CODE_VIDEO_FRAME_PROCESSING_FAILED" -> "视频特效处理失败"
            "ERROR_CODE_AUDIO_PROCESSING_FAILED" -> "音频处理失败"
            "ERROR_CODE_MUXING_FAILED", "ERROR_CODE_MUXING_TIMEOUT", "ERROR_CODE_MUXING_APPEND" -> "封装输出文件失败"
            "ERROR_CODE_IO_FILE_NOT_FOUND", "ERROR_CODE_IO_NO_PERMISSION" -> "素材或输出文件无法访问"
            else -> "导出失败：" + (exception.message ?: name)
        }
        return mapped.take(400)
    }

    companion object {
        private const val TAG = "StoryForgeRender"
        private const val HOLDER = "render"
    }
}
