package com.storyforge.lite.space

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

enum class SpaceAnalysisPhase {
    NOT_ANALYZED,
    QUEUED,
    RUNNING,
    INDEXING,
    READY,
    FAILED,
    INTERRUPTED,
    INDEX_FAILED,
}

data class SpaceAnalysisSummary(
    val title: String = "",
    val oneLine: String = "",
    val durationMs: Int? = null,
    val sceneCount: Int? = null,
)

data class SpaceAnalysisState(
    val phase: SpaceAnalysisPhase = SpaceAnalysisPhase.NOT_ANALYZED,
    val statusText: String = "未分析",
    val progress: Int = 0,
    val canStart: Boolean = true,
    val startLabel: String = "开始分析",
    val summary: SpaceAnalysisSummary = SpaceAnalysisSummary(),
    val error: String = "",
)

object SpaceAnalysisRules {
    fun phaseOf(engineStatus: String?, indexStatus: String?, error: String?): SpaceAnalysisPhase {
        val engine = engineStatus?.trim().orEmpty()
        if (engine.isEmpty()) return SpaceAnalysisPhase.NOT_ANALYZED
        if (error == "PROCESS_INTERRUPTED") return SpaceAnalysisPhase.INTERRUPTED
        val index = indexStatus?.trim().orEmpty()
        return when (engine) {
            "queued" -> SpaceAnalysisPhase.QUEUED
            "running" -> SpaceAnalysisPhase.RUNNING
            "failed" -> SpaceAnalysisPhase.FAILED
            "succeeded", "partial" -> when (index) {
                "ready" -> SpaceAnalysisPhase.READY
                "failed" -> SpaceAnalysisPhase.INDEX_FAILED
                else -> SpaceAnalysisPhase.INDEXING
            }
            else -> if (index == "failed") SpaceAnalysisPhase.INDEX_FAILED else SpaceAnalysisPhase.NOT_ANALYZED
        }
    }

    fun stateFor(
        engineStatus: String?,
        indexStatus: String?,
        error: String?,
        progress: Int,
        summary: SpaceAnalysisSummary = SpaceAnalysisSummary(),
    ): SpaceAnalysisState {
        val phase = phaseOf(engineStatus, indexStatus, error)
        val clamped = progress.coerceIn(0, 100)
        val engine = engineStatus?.trim().orEmpty()
        val statusText = when (phase) {
            SpaceAnalysisPhase.NOT_ANALYZED -> "未分析"
            SpaceAnalysisPhase.QUEUED -> "排队中"
            SpaceAnalysisPhase.RUNNING -> "分析中 ${clamped}%"
            SpaceAnalysisPhase.INDEXING -> "入库中 ${clamped}%"
            SpaceAnalysisPhase.READY -> if (engine == "partial") "部分完成" else "已完成"
            SpaceAnalysisPhase.FAILED -> if (error == "PROCESS_INTERRUPTED") "已中断" else "分析失败"
            SpaceAnalysisPhase.INTERRUPTED -> "已中断"
            SpaceAnalysisPhase.INDEX_FAILED -> "索引失败"
        }
        val canStart = phase == SpaceAnalysisPhase.NOT_ANALYZED ||
            phase == SpaceAnalysisPhase.FAILED ||
            phase == SpaceAnalysisPhase.INTERRUPTED ||
            phase == SpaceAnalysisPhase.INDEX_FAILED
        val startLabel = when (phase) {
            SpaceAnalysisPhase.INDEX_FAILED -> "重新整理"
            SpaceAnalysisPhase.FAILED, SpaceAnalysisPhase.INTERRUPTED -> "重新分析"
            else -> "开始分析"
        }
        return SpaceAnalysisState(
            phase = phase,
            statusText = statusText,
            progress = clamped,
            canStart = canStart,
            startLabel = startLabel,
            summary = summary,
            error = error.orEmpty(),
        )
    }
}

object SpaceAnalysisSummaryParser {
    private val json = Json {
        ignoreUnknownKeys = true
        isLenient = true
    }

    fun parseIndex(raw: String?): SpaceAnalysisSummary {
        if (raw.isNullOrBlank()) return SpaceAnalysisSummary()
        val root = runCatching { json.parseToJsonElement(raw) }.getOrNull() as? JsonObject
            ?: return SpaceAnalysisSummary()
        val overall = root["overall"] as? JsonObject
        val stats = root["stats"] as? JsonObject
        val scenes = root["scenes"] as? JsonArray

        val title = stringOf(overall?.get("title")).trim()
        val oneLine = sequenceOf(
            overall?.get("one_line_summary"),
            overall?.get("summary"),
            (scenes?.firstOrNull() as? JsonObject)?.get("summary"),
        )
            .map { stringOf(it).trim() }
            .firstOrNull { it.isNotEmpty() }
            .orEmpty()

        return SpaceAnalysisSummary(
            title = title,
            oneLine = oneLine,
            durationMs = intOf(root["duration_ms"]),
            sceneCount = intOf(stats?.get("scene_count")),
        )
    }

    private fun stringOf(element: JsonElement?): String {
        val primitive = element as? JsonPrimitive ?: return ""
        if (primitive is JsonNull || !primitive.isString) return ""
        return primitive.content
    }

    private fun intOf(element: JsonElement?): Int? {
        if (element == null || element is JsonNull) return null
        val primitive = element as? JsonPrimitive ?: return null
        return primitive.content.trim().toIntOrNull()
    }
}

enum class SpaceTaskStage(val label: String) {
    ANALYSIS("分析中"),
    EDITING("剪辑中"),
    EXPORTING("导出中"),
}

data class SpaceTaskItem(
    val key: String,
    val projectId: String,
    val projectName: String,
    val stage: SpaceTaskStage,
    val progress: Int,
    val detail: String = "",
)

data class SpaceRenderInfo(
    val projectId: String,
    val renderId: String,
    val filePath: String,
    val width: Int = 0,
    val height: Int = 0,
)

data class SpaceSnapshot(
    val analysisByMediaKey: Map<String, SpaceAnalysisState> = emptyMap(),
    val tasks: List<SpaceTaskItem> = emptyList(),
    val rendersByProject: Map<String, SpaceRenderInfo> = emptyMap(),
    val activeEditingProjects: Set<String> = emptySet(),
    val generatedAtMs: Long = 0L,
) {
    val processingProjectCount: Int
        get() = tasks.map { it.projectId }.distinct().size

    val visibleTasks: List<SpaceTaskItem>
        get() = SpaceTaskRules.visibleRows(tasks)

    val hiddenTaskCount: Int
        get() = SpaceTaskRules.hiddenCount(tasks)

    fun analysisFor(mediaKey: String): SpaceAnalysisState =
        analysisByMediaKey[mediaKey] ?: SpaceAnalysisState()

    fun renderFor(projectId: String): SpaceRenderInfo? = rendersByProject[projectId]
}

object SpaceTaskRules {
    const val MAX_ROWS = 6

    fun visibleRows(tasks: List<SpaceTaskItem>): List<SpaceTaskItem> = tasks.take(MAX_ROWS)

    fun hiddenCount(tasks: List<SpaceTaskItem>): Int = maxOf(0, tasks.size - MAX_ROWS)

    fun clampProgress(value: Int?): Int = (value ?: 0).coerceIn(0, 100)

    fun editingProgress(status: String?, stage: String?): Int {
        val normalizedStatus = status?.trim()
        val normalizedStage = stage?.trim()
        return when {
            normalizedStatus == "queued" -> 5
            normalizedStatus == "running" && normalizedStage == "editor" -> 70
            normalizedStatus == "running" -> 30
            else -> 0
        }
    }

    fun editingDetail(status: String?, stage: String?): String {
        val normalizedStatus = status?.trim()
        val normalizedStage = stage?.trim()
        return when {
            normalizedStatus == "queued" -> "排队中"
            normalizedStage == "editor" -> "剪辑执行中"
            else -> "导演思考中"
        }
    }
}
