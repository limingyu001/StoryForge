package com.storyforge.lite.analysis

import android.content.Context
import android.util.Log
import com.storyforge.lite.core.Ids
import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.AnalysisRunRecord
import com.storyforge.lite.data.ChunkInsertRow
import com.storyforge.lite.data.MediaRecord
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.settings.ModelSettingsStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.security.MessageDigest
import java.time.Duration
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneOffset
import kotlin.math.max

class AnalysisConflictException(message: String) : Exception(message)
class AnalysisNotFoundException(runId: String) : Exception("分析任务 " + runId + " 不存在")

/**
 * Process-scoped analysis scheduler. Runs one pipeline at a time (queue persists only in memory; a
 * process restart is reconciled by JobReconciler) and mirrors progress into the foreground service.
 */
class AnalysisManager(
    private val context: Context,
    private val paths: StoryForgePaths,
    private val projects: ProjectRepository,
    private val repository: AnalysisRepository,
    private val settings: ModelSettingsStore,
    private val cloud: CloudModelClient,
    private val embeddingService: EmbeddingService,
    private val retrievalService: RetrievalService,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Any()
    private val queue = ArrayDeque<String>()
    private var running: String? = null

    // --- public API -------------------------------------------------------

    fun listLatestRuns(projectId: String): List<AnalysisRunRecord> = repository.listLatestRuns(projectId)

    fun startAnalysis(project: ProjectRecord, media: MediaRecord, force: Boolean): AnalysisRunRecord {
        val isImage = media.fileType == "image"
        if (media.fileType == "audio") throw AnalysisConflictException("音频素材不支持内容分析")
        if (isImage) {
            if (media.fileName.lowercase().endsWith(".svg")) {
                throw AnalysisConflictException("SVG 图片暂不支持内容分析，请使用 PNG/JPG/WebP 等位图")
            }
        } else if (media.fileType != "video") {
            throw AnalysisConflictException("该素材类型不支持内容分析")
        }
        val signature = if (isImage) AnalysisConfig.imagePipelineSignature else AnalysisConfig.pipelineSignature
        val run: AnalysisRunRecord
        synchronized(lock) {
            if (repository.findInProgressRun(media.id) != null) {
                throw AnalysisConflictException("该素材已有分析任务进行中，请等待完成")
            }
            val active = repository.findActiveRun(media.id)
            if (active != null && !force) {
                throw AnalysisConflictException("该素材已有分析结果，如需更新请选择重新分析")
            }
            val runId = Ids.run()
            val workDir = "analysis/" + media.id + "/" + runId
            try {
                paths.ensureProjectStructure(project.id)
                prepareRunDirs(resolveRunDir(project.id, workDir))
            } catch (_: Exception) {
                throw AnalysisConflictException("无法创建分析目录")
            }
            run = repository.createRun(project.id, media.id, runId, workDir, signature, reuseAllowed = !force)
            enqueue(runId)
        }
        return run
    }

    fun startAll(project: ProjectRecord): JsonObject {
        val mediaList = projects.listMedia(project.id).filter { it.fileType == "video" || it.fileType == "image" }
        val latest = repository.listLatestRuns(project.id).associateBy { it.mediaId }
        data class BatchItem(val media: MediaRecord, val action: String, val message: String?)
        val items = ArrayList<BatchItem>()
        for (media in mediaList) {
            val run = latest[media.id]
            try {
                when {
                    run != null && (run.engineStatus == "queued" || run.engineStatus == "running" || run.indexStatus == "indexing") ->
                        items.add(BatchItem(media, "skipped", "已有分析任务进行中"))
                    run != null && (run.engineStatus == "succeeded" || run.engineStatus == "partial") && run.indexStatus == "ready" ->
                        items.add(BatchItem(media, "skipped", "已经分析完成"))
                    run != null && (run.engineStatus == "succeeded" || run.engineStatus == "partial") -> {
                        reindex(run.id)
                        items.add(BatchItem(media, "reindexed", "重新整理分析索引"))
                    }
                    else -> {
                        startAnalysis(project, media, force = run != null)
                        items.add(BatchItem(media, "started", if (run != null) "重新分析" else "加入分析队列"))
                    }
                }
            } catch (error: AnalysisConflictException) {
                items.add(BatchItem(media, "failed", error.message))
            } catch (error: AnalysisNotFoundException) {
                items.add(BatchItem(media, "failed", error.message))
            } catch (error: Exception) {
                Log.e(TAG, "Failed to queue analysis media=" + media.id, error)
                items.add(BatchItem(media, "failed", "无法启动分析"))
            }
        }
        return buildJsonObject {
            put("total", items.size)
            put("started", items.count { it.action == "started" })
            put("reindexed", items.count { it.action == "reindexed" })
            put("skipped", items.count { it.action == "skipped" })
            put("failed", items.count { it.action == "failed" })
            put("items", buildJsonArray {
                for (item in items) add(buildJsonObject {
                    put("media_id", item.media.id)
                    put("media_file_name", item.media.fileName)
                    put("action", item.action)
                    put("message", item.message?.let { JsonPrimitive(it) } ?: JsonNull)
                })
            })
        }
    }

    fun reindex(runId: String): AnalysisRunRecord {
        val run = repository.getRun(runId) ?: throw AnalysisNotFoundException(runId)
        if (run.engineStatus != "succeeded" && run.engineStatus != "partial") {
            throw AnalysisConflictException("分析尚未成功完成，无法重建索引")
        }
        if (run.indexStatus == "indexing") throw AnalysisConflictException("索引正在重建中")
        repository.startReindex(runId, run.progress)
        enqueue(runId)
        return repository.getRun(runId) ?: run
    }

    fun search(
        projectId: String,
        query: String,
        mediaId: String?,
        kinds: List<String>?,
        startMs: Int?,
        endMs: Int?,
        topK: Int,
    ): JsonObject = retrievalService.search(projectId, query, mediaId, kinds, startMs, endMs, topK)

    fun runReadJson(run: AnalysisRunRecord): JsonObject {
        val warnings: JsonElement = runCatching { AnalysisJson.parseLoose(run.warningsJson) as? JsonArray }.getOrNull()
            ?: JsonArray(emptyList())
        return buildJsonObject {
            put("run_id", run.id)
            put("media_id", run.mediaId)
            put("media_file_name", run.mediaFileName)
            put("engine_status", run.engineStatus)
            put("index_status", run.indexStatus)
            put("stage", run.stage?.let { JsonPrimitive(it) } ?: JsonNull)
            put("progress", run.progress)
            put("message", run.message?.let { JsonPrimitive(it) } ?: JsonNull)
            put("elapsed_seconds", elapsedSeconds(run))
            put("warnings", warnings)
            put("error", run.error?.let { JsonPrimitive(it) } ?: JsonNull)
            put("is_active", run.isActive)
            put("reused_from_run_id", run.reusedFromRunId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("detail_available", run.detailPath != null && run.indexStatus == "ready")
            put("index_available", run.indexPath != null && run.indexStatus == "ready")
            put("created_at", run.createdAt)
            put("started_at", run.startedAt?.let { JsonPrimitive(it) } ?: JsonNull)
            put("finished_at", run.finishedAt?.let { JsonPrimitive(it) } ?: JsonNull)
        }
    }

    // --- queue ------------------------------------------------------------

    private fun enqueue(runId: String) {
        var launch: String? = null
        synchronized(lock) {
            queue.addLast(runId)
            if (running == null) {
                running = queue.removeFirst()
                launch = running
            }
        }
        AnalysisForegroundService.start(context)
        AnalysisForegroundService.update(context, "素材分析中", "排队中", 0)
        launch?.let { launchRun(it) }
    }

    private fun launchRun(runId: String) {
        scope.launch {
            try {
                executeRun(runId)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                Log.e(TAG, "Analysis job crashed run=" + runId, error)
                runCatching { repository.markEngineFailed(runId, readableError(error)) }
            } finally {
                onRunFinished(runId)
            }
        }
    }

    private fun onRunFinished(runId: String) {
        var next: String? = null
        synchronized(lock) {
            if (running == runId) {
                running = null
                if (queue.isNotEmpty()) {
                    next = queue.removeFirst()
                    running = next
                }
            }
        }
        if (next != null) {
            launchRun(next!!)
        } else {
            AnalysisForegroundService.stop(context)
        }
    }

    private suspend fun executeRun(runId: String) {
        val run = repository.getRun(runId) ?: return
        when {
            run.engineStatus == "queued" -> executeEngineRun(runId)
            run.indexStatus == "indexing" -> executeReindex(runId)
        }
    }

    // --- engine run -------------------------------------------------------

    private suspend fun executeEngineRun(runId: String) {
        repository.markRunning(runId)
        progress(runId, "probe_media", 5, "媒体探测中")
        val run = repository.getRun(runId) ?: return
        val project = projects.getProject(run.projectId) ?: throw IllegalStateException("项目不存在")
        val media = projects.findMedia(project.id, run.mediaId) ?: throw IllegalStateException("素材不存在")
        val source = paths.resolveProjectFile(project.id, media.filePath)?.takeIf { it.isFile }
            ?: throw IllegalStateException("源素材文件不存在或无法访问")
        val runDir = resolveRunDir(project.id, run.workDir ?: throw IllegalStateException("分析目录无效"))
        prepareRunDirs(runDir)

        if (run.reuseAllowed && run.pipelineSignature != null && tryReuse(run, project, media, source, runDir)) {
            return
        }

        val visionModel = cloud.requirePurpose("vision").model
        val asrModel = settings.getPurpose("asr")?.model?.takeIf { it.isNotBlank() } ?: "mimo-v2.5-asr"
        val processingMode: String
        val result: AnalysisResult
        if (media.fileType == "image") {
            processingMode = "image_analysis"
            progress(runId, "image", 15, "图片内容识别中")
            val probe = MediaProbe.probeImage(source)
            result = VisualAnalyzer(cloud, runDir).analyzeImage(source, probe)
            progress(runId, "image", 60, "图片内容识别完成")
        } else {
            processingMode = "analysis"
            result = analyzeVideo(runId, media, source, runDir)
        }

        progress(runId, "write_results", 88, "写入分析结果")
        val changeRecords = buildChangeRecords(result.visual)
        val bundles = buildSceneBundles(result.visual, result.audio, result.speech, changeRecords)
        val (detail, index) = AnalysisDocuments.build(
            result = result,
            bundles = bundles,
            changeRecords = changeRecords,
            processingMode = processingMode,
            visionModel = visionModel,
            asrModel = asrModel,
            generatedAt = AnalysisConfig.nowUtcIso(),
        )
        val written = AnalysisDocuments.writeDocuments(runDir, detail, index)
        progress(runId, "write_results", 90, "写入分析结果")

        val meta = detail["meta"] as? JsonObject ?: JsonObject(emptyMap())
        val warnings = meta["warnings"] as? JsonArray ?: JsonArray(emptyList())
        val status = (meta["status"] as? JsonPrimitive)?.content ?: result.status
        val engineStatus = if (status == "partial") "partial" else "succeeded"
        val workDirPrefix = (run.workDir ?: "").trimEnd('/')
        val detailPath = workDirPrefix + "/" + AnalysisDocuments.DETAIL_FILE
        val indexPath = workDirPrefix + "/" + AnalysisDocuments.INDEX_FILE
        val durationMs = (meta["duration_ms"] as? JsonPrimitive)?.takeIf { !it.isString }?.intOrNull
        val hasAudio = (meta["has_audio"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull
        repository.setEngineResult(
            runId = runId,
            engineStatus = engineStatus,
            detailPath = detailPath,
            indexPath = indexPath,
            detailSha256 = written.detailSha256,
            indexSha256 = written.indexSha256,
            durationMs = durationMs,
            hasAudio = hasAudio,
            warningsJson = warnings.toString(),
        )
        ingest(
            runId = runId,
            projectId = project.id,
            media = media,
            runDir = runDir,
            detail = detail,
            index = index,
            detailPath = detailPath,
            indexPath = indexPath,
            detailSha = written.detailSha256,
            indexSha = written.indexSha256,
            baseWarningsJson = warnings.toString(),
            finalMessage = null,
            isReindex = false,
        )
    }

    private suspend fun analyzeVideo(runId: String, media: MediaRecord, source: File, runDir: File): AnalysisResult {
        val probe = MediaProbe.probeVideo(source)
        val duration = probe.durationMs ?: throw IllegalStateException("无法读取视频时长")
        if (duration <= 0) throw IllegalStateException("无法读取视频时长")
        progress(runId, "split_tracks", 10, "音画分离中")
        if (probe.hasAudio) cloud.requirePurpose("asr")

        var audioWav: File? = null
        var audioDecodeError: String? = null
        if (probe.hasAudio) {
            try {
                val decoded = AudioDecoder.decodeToWav(source, File(runDir, "media/audio.wav"))
                if (decoded != null && decoded.durationMs > 0) {
                    audioWav = decoded.wavFile
                } else {
                    audioDecodeError = "音频解码失败或音轨为空"
                }
            } catch (error: Exception) {
                audioDecodeError = readableError(error).take(300)
                Log.w(TAG, "Audio decode failed run=" + runId + ": " + audioDecodeError)
            }
        }

        val sampler = VideoSampler(source, duration, probe.width, probe.height, probe.rotationDegrees)
        val outputs: Pair<VisualAnalyzer.VideoVisualOutput, SpeechAnalyzer.SpeechAnalysisOutput?> = try {
            coroutineScope {
                progress(runId, "visual", 15, "画面与声音分析中")
                val visualDeferred = async(Dispatchers.IO) {
                    val stats = sampler.scanStats()
                    val segments = sampler.detectSegments(stats)
                    val signals = sampler.buildSignals(stats, segments)
                    val analyzer = VisualAnalyzer(cloud, runDir)
                    analyzer.analyzeVideo(sampler, segments, signals) { done, total ->
                        val percent = (20 + 15 * (done + 1) / max(1, total)).coerceAtMost(35)
                        progress(runId, "visual", percent, "画面分析中")
                    }
                }
                val wav = audioWav
                val audioDeferred = if (wav != null) {
                    async(Dispatchers.IO) {
                        val analyzer = SpeechAnalyzer(context, paths, cloud, runDir)
                        analyzer.analyze(wav, duration) { progress(runId, "audio", 45, "语音识别中") }
                    }
                } else null
                val visual = visualDeferred.await()
                progress(runId, "visual", 35, "画面分析完成")
                val speech = audioDeferred?.await()
                if (speech != null) progress(runId, "audio", 55, "声音与语言分析完成")
                visual to speech
            }
        } finally {
            sampler.close()
        }
        val visualOutput = outputs.first
        val speechOutput = outputs.second
        val visual = visualOutput.visual
        val changeRecords = buildChangeRecords(visual)

        val audio: AudioResult
        val speech: SpeechResult
        if (audioWav == null) {
            if (probe.hasAudio) {
                val warning = WarningInfo("audio_decode_failed", audioDecodeError ?: "音频解码失败", "audio", 1)
                audio = AudioResult(true, emptyList(), emptyList(), "unavailable", listOf(warning))
                speech = SpeechResult(false, emptyList(), emptyList(), "", AnalysisConfig.SPEECH_LANGUAGE, "unavailable", emptyList())
            } else {
                audio = AudioResult(false, emptyList(), emptyList(), "unavailable", emptyList())
                speech = SpeechResult(false, emptyList(), emptyList(), "", AnalysisConfig.SPEECH_LANGUAGE, "ok", emptyList())
            }
        } else {
            val output = speechOutput ?: throw IllegalStateException("语音分析未执行")
            val vadFailed = output.speech.status == "unavailable" && output.speech.warnings.any { it.code == "vad_failed" }
            audio = AudioResult(true, emptyList(), emptyList(), if (vadFailed) "partial" else "ok", output.audioWarnings)
            speech = output.speech
        }

        progress(runId, "aggregation", 62, "跨模态汇总中")
        val mediaInfo = MediaInfo(File(media.filePath).name, duration, probe.hasAudio, "video")
        val aggregation = Aggregator(cloud).aggregate(mediaInfo, visual, audio, speech, changeRecords)
        progress(runId, "aggregation", 85, "跨模态汇总完成")

        var status = "ok"
        if (aggregation.overall.source != "model") status = "partial"
        if (aggregation.status == "failed") status = "partial"
        if (audio.status == "partial" || (probe.hasAudio && audio.status != "ok")) status = "partial"
        if (probe.hasAudio && (speech.status == "partial" || speech.status == "unavailable")) status = "partial"
        if (aggregation.warnings.isNotEmpty()) status = "partial"
        val warnings = mergeWarnings(audio.warnings, speech.warnings, aggregation.warnings, visualOutput.warnings)
        return AnalysisResult(mediaInfo, visual, audio, speech, aggregation, status, warnings)
    }

    // --- reuse ------------------------------------------------------------

    private fun tryReuse(run: AnalysisRunRecord, project: ProjectRecord, media: MediaRecord, source: File, runDir: File): Boolean {
        val signature = run.pipelineSignature ?: return false
        val digest = media.contentSha256?.takeIf { it.length == 64 } ?: runCatching { sha256File(source) }.getOrNull() ?: return false
        val sourceRun = repository.findReusableRun(digest, media.fileType, signature, run.id) ?: return false

        var detailBytes: ByteArray? = null
        var indexBytes: ByteArray? = null
        val sourceProject = projects.getProject(sourceRun.projectId)
        if (sourceProject != null) {
            val sourceDir = runCatching { resolveRunDir(sourceProject.id, sourceRun.workDir ?: "") }.getOrNull()
            val detailFile = sourceDir?.let { File(it, AnalysisDocuments.DETAIL_FILE) }
            val indexFile = sourceDir?.let { File(it, AnalysisDocuments.INDEX_FILE) }
            if (detailFile?.isFile == true && indexFile?.isFile == true) {
                detailBytes = runCatching { detailFile.readBytes() }.getOrNull()
                indexBytes = runCatching { indexFile.readBytes() }.getOrNull()
            }
        }
        if (detailBytes == null || indexBytes == null) {
            detailBytes = repository.getDocumentPayload(sourceRun.id, "detail")?.toByteArray(Charsets.UTF_8)
            indexBytes = repository.getDocumentPayload(sourceRun.id, "overall")?.toByteArray(Charsets.UTF_8)
        }
        if (detailBytes == null || indexBytes == null) return false
        val detail = runCatching { AnalysisJson.parseLooseObject(String(detailBytes, Charsets.UTF_8)) }.getOrNull() ?: return false
        val index = runCatching { AnalysisJson.parseLooseObject(String(indexBytes, Charsets.UTF_8)) }.getOrNull() ?: return false
        try {
            AnalysisJson.writeAtomically(File(runDir, AnalysisDocuments.DETAIL_FILE), detailBytes)
            AnalysisJson.writeAtomically(File(runDir, AnalysisDocuments.INDEX_FILE), indexBytes)
        } catch (_: Exception) {
            return false
        }

        val workDirPrefix = (run.workDir ?: "").trimEnd('/')
        val detailPath = workDirPrefix + "/" + AnalysisDocuments.DETAIL_FILE
        val indexPath = workDirPrefix + "/" + AnalysisDocuments.INDEX_FILE
        val detailSha = AnalysisJson.sha256Hex(detailBytes)
        val indexSha = AnalysisJson.sha256Hex(indexBytes)
        val engineStatus = if (sourceRun.engineStatus == "partial") "partial" else "succeeded"
        repository.markReuse(run.id, sourceRun, detailPath, indexPath, detailSha, indexSha, engineStatus, sourceRun.warningsJson)
        // Reuse is handled even when ingest fails (index failure is recorded for retry); do not run the engine again.
        ingest(
            runId = run.id,
            projectId = project.id,
            media = media,
            runDir = runDir,
            detail = detail,
            index = index,
            detailPath = detailPath,
            indexPath = indexPath,
            detailSha = detailSha,
            indexSha = indexSha,
            baseWarningsJson = sourceRun.warningsJson,
            finalMessage = "已复用相同视频的分析结果",
            isReindex = false,
        )
        return true
    }

    // --- reindex ----------------------------------------------------------

    private suspend fun executeReindex(runId: String) {
        val run = repository.getRun(runId) ?: return
        val project = projects.getProject(run.projectId)
        val media = projects.findMedia(run.projectId, run.mediaId)
        if (project == null || media == null) {
            repository.markIndexFailed(runId, "素材记录不存在")
            return
        }
        var detail = repository.getDocumentPayload(runId, "detail")?.let { runCatching { AnalysisJson.parseLooseObject(it) }.getOrNull() }
        var index = repository.getDocumentPayload(runId, "overall")?.let { runCatching { AnalysisJson.parseLooseObject(it) }.getOrNull() }
        val runDir = runCatching { resolveRunDir(project.id, run.workDir ?: "") }.getOrNull()
        if (detail == null || index == null) {
            val detailFile = runDir?.let { File(it, AnalysisDocuments.DETAIL_FILE) }
            val indexFile = runDir?.let { File(it, AnalysisDocuments.INDEX_FILE) }
            if (detailFile?.isFile != true || indexFile?.isFile != true) {
                repository.markIndexFailed(runId, "数据库中缺少 overall/detail 文档，无法重建索引")
                return
            }
            detail = runCatching { AnalysisJson.parseLooseObject(detailFile.readText(Charsets.UTF_8)) }.getOrNull()
            index = runCatching { AnalysisJson.parseLooseObject(indexFile.readText(Charsets.UTF_8)) }.getOrNull()
            if (detail == null || index == null) {
                repository.markIndexFailed(runId, "无法读取分析产物")
                return
            }
        }
        if (runDir == null) {
            repository.markIndexFailed(runId, "分析目录无效")
            return
        }
        val workDirPrefix = (run.workDir ?: "").trimEnd('/')
        val detailPath = run.detailPath ?: (workDirPrefix + "/" + AnalysisDocuments.DETAIL_FILE)
        val indexPath = run.indexPath ?: (workDirPrefix + "/" + AnalysisDocuments.INDEX_FILE)
        val detailSha = run.detailSha256 ?: AnalysisJson.sha256Hex(detail.toString())
        val indexSha = run.indexSha256 ?: AnalysisJson.sha256Hex(index.toString())
        ingest(
            runId = runId,
            projectId = project.id,
            media = media,
            runDir = runDir,
            detail = detail,
            index = index,
            detailPath = detailPath,
            indexPath = indexPath,
            detailSha = detailSha,
            indexSha = indexSha,
            baseWarningsJson = run.warningsJson,
            finalMessage = "索引重建完成",
            isReindex = true,
        )
    }

    // --- ingest -----------------------------------------------------------

    private fun ingest(
        runId: String,
        projectId: String,
        media: MediaRecord,
        runDir: File,
        detail: JsonObject,
        index: JsonObject,
        detailPath: String,
        indexPath: String,
        detailSha: String,
        indexSha: String,
        baseWarningsJson: String,
        finalMessage: String?,
        isReindex: Boolean,
    ): Boolean {
        try {
            progress(runId, "ingest", 92, "校验分析结果", allowIndexing = true)
            AnalysisValidation.validateDocuments(detail, index)
            val built = ChunkBuilder.buildChunks(detail, index)
            if (built.chunks.isEmpty()) throw RuntimeException("分析结果没有可入库的语义块")
            for (chunk in built.chunks) {
                if (AnalysisJson.resolvePointer(detail, chunk.ref) == null) {
                    throw RuntimeException("chunk " + chunk.chunkKey + " 的 ref 无法解析：" + chunk.ref)
                }
            }
            progress(runId, "ingest", 95, "生成 " + built.chunks.size + " 个语义块", allowIndexing = true)
            val embedding = embeddingService.embedTexts(built.chunks.map { it.text }, "document")
            progress(runId, "embedding", 98, "向量化完成（" + built.chunks.size + " 块）", allowIndexing = true)

            val base = runCatching { AnalysisJson.parseLoose(baseWarningsJson) as? JsonArray }.getOrNull() ?: JsonArray(emptyList())
            val merged = ArrayList<JsonElement>()
            merged.addAll(base)
            fun addWarning(warning: WarningInfo) {
                val obj = warningJson(warning)
                if (obj !in merged) merged.add(obj)
            }
            built.warnings.forEach { addWarning(it) }
            if (embedding.apiCalls > 0) {
                addWarning(WarningInfo("embedding_batches", "本次调用 Embedding " + embedding.apiCalls + " 批", "embedding", embedding.apiCalls))
            }

            val rows = built.chunks.mapIndexed { indexInList, chunk ->
                ChunkInsertRow(
                    chunkKey = chunk.chunkKey,
                    kind = chunk.kind,
                    ref = chunk.ref,
                    entityId = chunk.entityId,
                    sceneId = chunk.sceneId,
                    startMs = chunk.startMs,
                    endMs = chunk.endMs,
                    text = chunk.text,
                    textSha256 = ChunkBuilder.textSha256(chunk.text),
                    metadataJson = chunk.metadata.toString(),
                    embeddingBytes = EmbeddingService.encode(embedding.vectors[indexInList]),
                    embeddingModel = embedding.model,
                    embeddingDim = embedding.dim,
                )
            }
            repository.saveDocumentsAndChunks(
                runId = runId,
                projectId = projectId,
                mediaId = media.id,
                indexPayload = index.toString(),
                indexSchemaVersion = AnalysisConfig.INDEX_SCHEMA,
                indexPath = indexPath,
                indexSha256 = indexSha,
                detailPayload = detail.toString(),
                detailSchemaVersion = AnalysisConfig.DETAIL_SCHEMA,
                detailPath = detailPath,
                detailSha256 = detailSha,
                chunks = rows,
            )
            progress(runId, "ingest", 99, "索引写入完成", allowIndexing = true)
            repository.finalizeRun(runId, JsonArray(merged).toString(), finalMessage ?: "分析完成")
            cleanupOldRuns(projectId, media.id, runId)
            Log.i(TAG, "Analysis ready run=" + runId + " chunks=" + rows.size + " reused=" + (finalMessage == "已复用相同视频的分析结果"))
            return true
        } catch (error: Exception) {
            Log.w(TAG, "Analysis indexing failed run=" + runId + ": " + readableError(error))
            val prefix = if (isReindex) "重建索引失败：" else "索引失败："
            repository.markIndexFailed(runId, prefix + readableError(error))
            return false
        }
    }

    private fun cleanupOldRuns(projectId: String, mediaId: String, keepRunId: String) {
        val runs = runCatching { repository.listRunsForMedia(mediaId) }.getOrDefault(emptyList())
        for (old in runs) {
            if (old.id == keepRunId || old.isActive) continue
            val workDir = old.workDir ?: continue
            val dir = runCatching { resolveRunDir(projectId, workDir) }.getOrNull() ?: continue
            for (sub in listOf("frames", "frames_model", "clips", "cache", "debug", "media")) {
                runCatching { File(dir, sub).deleteRecursively() }
            }
        }
    }

    // --- helpers ----------------------------------------------------------

    private fun progress(runId: String, stage: String, progress: Int, message: String, allowIndexing: Boolean = false) {
        repository.updateProgress(runId, stage, progress, message, allowIndexing)
        runCatching { AnalysisForegroundService.update(context, "素材分析中", message + " · " + progress + "%", progress) }
    }

    private fun resolveRunDir(projectId: String, workDir: String): File {
        return paths.resolveProjectFile(projectId, workDir) ?: throw IllegalStateException("分析目录无效")
    }

    private fun prepareRunDirs(runDir: File) {
        runDir.mkdirs()
        for (sub in listOf("frames", "frames_model", "clips", "clips/speech", "cache", "debug", "media")) {
            File(runDir, sub).mkdirs()
        }
    }

    private fun sha256File(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(128 * 1024)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().joinToString("") { (it.toInt() and 0xff).toString(16).padStart(2, '0') }
    }

    private fun elapsedSeconds(run: AnalysisRunRecord): Long {
        val start = parseTime(run.startedAt ?: run.createdAt) ?: return 0
        val end = parseTime(run.finishedAt) ?: Instant.now()
        return max(0L, Duration.between(start, end).seconds)
    }

    private fun parseTime(value: String?): Instant? {
        if (value.isNullOrBlank()) return null
        return runCatching { Instant.parse(value) }.getOrNull()
            ?: runCatching { OffsetDateTime.parse(value).toInstant() }.getOrNull()
            ?: runCatching { LocalDateTime.parse(value.replace(' ', 'T')).toInstant(ZoneOffset.UTC) }.getOrNull()
    }

    private fun warningJson(warning: WarningInfo): JsonObject = buildJsonObject {
        put("code", warning.code)
        if (warning.dimension != null) put("dimension", warning.dimension)
        put("message", warning.message)
        if (warning.count != null) put("count", warning.count)
    }

    private fun readableError(error: Throwable): String =
        (error.message?.takeIf { it.isNotBlank() } ?: error.javaClass.simpleName).take(500)

    companion object {
        private const val TAG = "StoryForgeAnalysis"
    }
}
