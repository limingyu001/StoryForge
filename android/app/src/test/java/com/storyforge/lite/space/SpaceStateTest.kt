package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SpaceStateTest {
    private fun task(
        key: String,
        projectId: String = "p1",
        projectName: String = "项目 $projectId",
        stage: SpaceTaskStage = SpaceTaskStage.ANALYSIS,
        progress: Int = 0,
        detail: String = "",
    ): SpaceTaskItem = SpaceTaskItem(
        key = key,
        projectId = projectId,
        projectName = projectName,
        stage = stage,
        progress = progress,
        detail = detail,
    )

    // --- SpaceAnalysisRules.phaseOf / stateFor -----------------------------

    @Test
    fun blankEngineStatusIsNotAnalyzed() {
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, SpaceAnalysisRules.phaseOf(null, null, null))
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, SpaceAnalysisRules.phaseOf("", "ready", null))
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, SpaceAnalysisRules.phaseOf("   ", "failed", null))
        // 空引擎状态优先于 PROCESS_INTERRUPTED
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, SpaceAnalysisRules.phaseOf(null, null, "PROCESS_INTERRUPTED"))
    }

    @Test
    fun defaultStateMatchesContract() {
        val state = SpaceAnalysisState()
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, state.phase)
        assertEquals("未分析", state.statusText)
        assertEquals(0, state.progress)
        assertTrue(state.canStart)
        assertEquals("开始分析", state.startLabel)
        assertEquals(SpaceAnalysisSummary(), state.summary)
        assertEquals("", state.error)

        val notAnalyzed = SpaceAnalysisRules.stateFor(null, null, null, 0)
        assertEquals(state, notAnalyzed)
    }

    @Test
    fun queuedStateMatchesContract() {
        val state = SpaceAnalysisRules.stateFor("queued", "pending", null, 0)
        assertEquals(SpaceAnalysisPhase.QUEUED, state.phase)
        assertEquals("排队中", state.statusText)
        assertEquals(0, state.progress)
        assertFalse(state.canStart)
        assertEquals("开始分析", state.startLabel)
        assertEquals("", state.error)
    }

    @Test
    fun runningStateFormatsClampedProgress() {
        val running = SpaceAnalysisRules.stateFor("running", "pending", null, 42)
        assertEquals(SpaceAnalysisPhase.RUNNING, running.phase)
        assertEquals("分析中 42%", running.statusText)
        assertEquals(42, running.progress)
        assertFalse(running.canStart)
        assertEquals("开始分析", running.startLabel)

        val over = SpaceAnalysisRules.stateFor("running", null, null, 150)
        assertEquals("分析中 100%", over.statusText)
        assertEquals(100, over.progress)

        val negative = SpaceAnalysisRules.stateFor("running", null, null, -8)
        assertEquals("分析中 0%", negative.statusText)
        assertEquals(0, negative.progress)
    }

    @Test
    fun indexingStateCoversPendingIndexingAndMissingIndexStatus() {
        for (indexStatus in listOf("pending", "indexing", null, "", "unknown")) {
            val state = SpaceAnalysisRules.stateFor("succeeded", indexStatus, null, 88)
            assertEquals("indexStatus=$indexStatus", SpaceAnalysisPhase.INDEXING, state.phase)
            assertEquals("入库中 88%", state.statusText)
            assertEquals(88, state.progress)
            assertFalse(state.canStart)
            assertEquals("开始分析", state.startLabel)
        }
    }

    @Test
    fun readyStateHandlesSucceededAndPartial() {
        val succeeded = SpaceAnalysisRules.stateFor("succeeded", "ready", null, 100)
        assertEquals(SpaceAnalysisPhase.READY, succeeded.phase)
        assertEquals("已完成", succeeded.statusText)
        assertEquals(100, succeeded.progress)
        assertFalse(succeeded.canStart)
        assertEquals("开始分析", succeeded.startLabel)

        val partial = SpaceAnalysisRules.stateFor("partial", "ready", null, 100)
        assertEquals(SpaceAnalysisPhase.READY, partial.phase)
        assertEquals("部分完成", partial.statusText)
        assertEquals(100, partial.progress)
        assertFalse(partial.canStart)
        assertEquals("开始分析", partial.startLabel)
    }

    @Test
    fun failedStateHandlesPlainErrorAndProcessInterrupted() {
        val plain = SpaceAnalysisRules.stateFor("failed", "pending", "engine crashed", 30)
        assertEquals(SpaceAnalysisPhase.FAILED, plain.phase)
        assertEquals("分析失败", plain.statusText)
        assertEquals(30, plain.progress)
        assertTrue(plain.canStart)
        assertEquals("重新分析", plain.startLabel)
        assertEquals("engine crashed", plain.error)

        val noError = SpaceAnalysisRules.stateFor("failed", null, null, 30)
        assertEquals(SpaceAnalysisPhase.FAILED, noError.phase)
        assertEquals("分析失败", noError.statusText)
        assertEquals("", noError.error)

        val interrupted = SpaceAnalysisRules.stateFor("failed", null, "PROCESS_INTERRUPTED", 10)
        assertEquals(SpaceAnalysisPhase.INTERRUPTED, interrupted.phase)
        assertEquals("已中断", interrupted.statusText)
        assertEquals(10, interrupted.progress)
        assertTrue(interrupted.canStart)
        assertEquals("重新分析", interrupted.startLabel)
        assertEquals("PROCESS_INTERRUPTED", interrupted.error)
    }

    @Test
    fun interruptedErrorWinsOverEngineStatus() {
        for (engine in listOf("queued", "running", "succeeded", "partial")) {
            val state = SpaceAnalysisRules.stateFor(engine, "ready", "PROCESS_INTERRUPTED", 50)
            assertEquals("engine=$engine", SpaceAnalysisPhase.INTERRUPTED, state.phase)
            assertEquals("已中断", state.statusText)
            assertTrue(state.canStart)
            assertEquals("重新分析", state.startLabel)
        }
    }

    @Test
    fun indexFailedStateUsesRetryIndexLabel() {
        val succeeded = SpaceAnalysisRules.stateFor("succeeded", "failed", "index error", 100)
        assertEquals(SpaceAnalysisPhase.INDEX_FAILED, succeeded.phase)
        assertEquals("索引失败", succeeded.statusText)
        assertTrue(succeeded.canStart)
        assertEquals("重新整理", succeeded.startLabel)
        assertEquals("index error", succeeded.error)

        val partial = SpaceAnalysisRules.stateFor("partial", "failed", null, 100)
        assertEquals(SpaceAnalysisPhase.INDEX_FAILED, partial.phase)
        assertEquals("索引失败", partial.statusText)
        assertTrue(partial.canStart)
        assertEquals("重新整理", partial.startLabel)
    }

    @Test
    fun unknownEngineStatusFallsBack() {
        val indexFailed = SpaceAnalysisRules.stateFor("weird", "failed", null, 20)
        assertEquals(SpaceAnalysisPhase.INDEX_FAILED, indexFailed.phase)
        assertEquals("索引失败", indexFailed.statusText)
        assertTrue(indexFailed.canStart)
        assertEquals("重新整理", indexFailed.startLabel)

        val ready = SpaceAnalysisRules.stateFor("weird", "ready", null, 20)
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, ready.phase)
        assertEquals("未分析", ready.statusText)
        assertTrue(ready.canStart)
        assertEquals("开始分析", ready.startLabel)

        val none = SpaceAnalysisRules.stateFor("weird", null, "some error", 20)
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, none.phase)
        assertEquals("some error", none.error)
    }

    @Test
    fun canStartOnlyForRestartablePhases() {
        val restartable = setOf(
            SpaceAnalysisPhase.NOT_ANALYZED,
            SpaceAnalysisPhase.FAILED,
            SpaceAnalysisPhase.INTERRUPTED,
            SpaceAnalysisPhase.INDEX_FAILED,
        )
        for (phase in SpaceAnalysisPhase.values()) {
            val state = when (phase) {
                SpaceAnalysisPhase.NOT_ANALYZED -> SpaceAnalysisRules.stateFor(null, null, null, 0)
                SpaceAnalysisPhase.QUEUED -> SpaceAnalysisRules.stateFor("queued", null, null, 0)
                SpaceAnalysisPhase.RUNNING -> SpaceAnalysisRules.stateFor("running", null, null, 10)
                SpaceAnalysisPhase.INDEXING -> SpaceAnalysisRules.stateFor("succeeded", "indexing", null, 90)
                SpaceAnalysisPhase.READY -> SpaceAnalysisRules.stateFor("succeeded", "ready", null, 100)
                SpaceAnalysisPhase.FAILED -> SpaceAnalysisRules.stateFor("failed", null, "boom", 10)
                SpaceAnalysisPhase.INTERRUPTED -> SpaceAnalysisRules.stateFor("running", null, "PROCESS_INTERRUPTED", 10)
                SpaceAnalysisPhase.INDEX_FAILED -> SpaceAnalysisRules.stateFor("succeeded", "failed", null, 100)
            }
            assertEquals("phase=$phase", phase, state.phase)
            assertEquals("phase=$phase", phase in restartable, state.canStart)
        }
    }

    @Test
    fun stateForCarriesSummaryAndError() {
        val summary = SpaceAnalysisSummary(
            title = "海边日落",
            oneLine = "一段海边日落的记录",
            durationMs = 65432,
            sceneCount = 2,
        )
        val state = SpaceAnalysisRules.stateFor("succeeded", "ready", null, 100, summary)
        assertEquals(SpaceAnalysisPhase.READY, state.phase)
        assertEquals(summary, state.summary)
        assertEquals("", state.error)

        val errorState = SpaceAnalysisRules.stateFor("failed", null, "PROCESS_INTERRUPTED", 40, summary)
        assertEquals(summary, errorState.summary)
        assertEquals("PROCESS_INTERRUPTED", errorState.error)
    }

    // --- SpaceAnalysisSummaryParser.parseIndex ------------------------------

    @Test
    fun parseFullVideoIndex() {
        val raw = """
            {
              "schema_version": "1.0",
              "duration_ms": 65432,
              "overall": {
                "title": "海边日落",
                "one_line_summary": "一段海边日落的记录",
                "summary": "更长的摘要内容",
                "keywords": ["海", "日落"]
              },
              "scenes": [
                {"scene_id": "s1", "summary": "第一幕"},
                {"scene_id": "s2", "summary": "第二幕"}
              ],
              "stats": {"scene_count": 2, "utterance_count": 4}
            }
        """.trimIndent()
        val summary = SpaceAnalysisSummaryParser.parseIndex(raw)
        assertEquals("海边日落", summary.title)
        assertEquals("一段海边日落的记录", summary.oneLine)
        assertEquals(65432, summary.durationMs)
        assertEquals(2, summary.sceneCount)
    }

    @Test
    fun parseImageIndexFallsBackToSummary() {
        val raw = """
            {
              "media_type": "image",
              "duration_ms": null,
              "overall": {
                "title": "静物照片",
                "summary": "一张静物照片的摘要"
              },
              "scenes": [
                {"scene_id": "s1", "summary": "画面主体是花瓶"}
              ],
              "stats": {"scene_count": 1}
            }
        """.trimIndent()
        val summary = SpaceAnalysisSummaryParser.parseIndex(raw)
        assertEquals("静物照片", summary.title)
        assertEquals("一张静物照片的摘要", summary.oneLine)
        assertNull(summary.durationMs)
        assertEquals(1, summary.sceneCount)
    }

    @Test
    fun parseFallsBackToFirstSceneSummary() {
        val raw = """
            {
              "overall": {
                "title": "标题",
                "one_line_summary": "   ",
                "summary": ""
              },
              "scenes": [
                {"scene_id": "s1", "summary": "  第一幕摘要  "},
                {"scene_id": "s2", "summary": "第二幕摘要"}
              ],
              "stats": {"scene_count": 2}
            }
        """.trimIndent()
        val summary = SpaceAnalysisSummaryParser.parseIndex(raw)
        assertEquals("标题", summary.title)
        assertEquals("第一幕摘要", summary.oneLine)
        assertNull(summary.durationMs)
        assertEquals(2, summary.sceneCount)
    }

    @Test
    fun parseDefaultsForNullOrBlankOrInvalidJson() {
        val invalid = listOf(
            null,
            "",
            "   ",
            "{not json",
            "[]",
            "null",
            "\"text\"",
            "123",
        )
        for (raw in invalid) {
            assertEquals("raw=$raw", SpaceAnalysisSummary(), SpaceAnalysisSummaryParser.parseIndex(raw))
        }
    }

    @Test
    fun parseAllowsNumericStrings() {
        val raw = """
            {
              "overall": {"title": "数字字符串"},
              "duration_ms": "45000",
              "stats": {"scene_count": "3"}
            }
        """.trimIndent()
        val summary = SpaceAnalysisSummaryParser.parseIndex(raw)
        assertEquals("数字字符串", summary.title)
        assertEquals(45000, summary.durationMs)
        assertEquals(3, summary.sceneCount)

        val padded = """
            {
              "overall": {"title": "带空格"},
              "duration_ms": " 1200 ",
              "stats": {"scene_count": " 5 "}
            }
        """.trimIndent()
        val paddedSummary = SpaceAnalysisSummaryParser.parseIndex(padded)
        assertEquals(1200, paddedSummary.durationMs)
        assertEquals(5, paddedSummary.sceneCount)
    }

    @Test
    fun parseHandlesNullAndMissingOptionalFields() {
        val nulls = """
            {
              "overall": {"title": "只有标题", "one_line_summary": null, "summary": null},
              "duration_ms": null,
              "scenes": [],
              "stats": {"scene_count": null}
            }
        """.trimIndent()
        val nullSummary = SpaceAnalysisSummaryParser.parseIndex(nulls)
        assertEquals("只有标题", nullSummary.title)
        assertEquals("", nullSummary.oneLine)
        assertNull(nullSummary.durationMs)
        assertNull(nullSummary.sceneCount)

        val empty = SpaceAnalysisSummaryParser.parseIndex("{}")
        assertEquals(SpaceAnalysisSummary(), empty)
    }

    @Test
    fun parseIgnoresNonStringTitleAndUnknownFields() {
        val raw = """
            {
              "overall": {
                "title": 123,
                "one_line_summary": false,
                "unknown_nested": {"a": 1}
              },
              "duration_ms": true,
              "scenes": [
                {"summary": "  回退场景  ", "extra": "ignored"}
              ],
              "stats": {"scene_count": 1.5, "extra": "ignored"},
              "unknown_top": [1, 2, 3]
            }
        """.trimIndent()
        val summary = SpaceAnalysisSummaryParser.parseIndex(raw)
        assertEquals("", summary.title)
        assertEquals("回退场景", summary.oneLine)
        assertNull(summary.durationMs)
        assertNull(summary.sceneCount)
    }

    // --- SpaceTaskRules -----------------------------------------------------

    @Test
    fun clampProgressHandlesNullAndBounds() {
        assertEquals(0, SpaceTaskRules.clampProgress(null))
        assertEquals(0, SpaceTaskRules.clampProgress(-100))
        assertEquals(0, SpaceTaskRules.clampProgress(-1))
        assertEquals(0, SpaceTaskRules.clampProgress(0))
        assertEquals(37, SpaceTaskRules.clampProgress(37))
        assertEquals(100, SpaceTaskRules.clampProgress(100))
        assertEquals(100, SpaceTaskRules.clampProgress(101))
        assertEquals(100, SpaceTaskRules.clampProgress(9999))
    }

    @Test
    fun editingProgressFollowsStatusAndStage() {
        assertEquals(5, SpaceTaskRules.editingProgress("queued", null))
        assertEquals(5, SpaceTaskRules.editingProgress("queued", "editor"))
        assertEquals(5, SpaceTaskRules.editingProgress("queued", "director"))
        assertEquals(70, SpaceTaskRules.editingProgress("running", "editor"))
        assertEquals(30, SpaceTaskRules.editingProgress("running", "director"))
        assertEquals(30, SpaceTaskRules.editingProgress("running", null))
        assertEquals(30, SpaceTaskRules.editingProgress("running", ""))
        assertEquals(0, SpaceTaskRules.editingProgress("succeeded", "editor"))
        assertEquals(0, SpaceTaskRules.editingProgress("failed", "editor"))
        assertEquals(0, SpaceTaskRules.editingProgress(null, "editor"))
        assertEquals(0, SpaceTaskRules.editingProgress("", "editor"))
    }

    @Test
    fun editingDetailFollowsStatusAndStage() {
        assertEquals("排队中", SpaceTaskRules.editingDetail("queued", null))
        assertEquals("排队中", SpaceTaskRules.editingDetail("queued", "editor"))
        assertEquals("剪辑执行中", SpaceTaskRules.editingDetail("running", "editor"))
        assertEquals("导演思考中", SpaceTaskRules.editingDetail("running", "director"))
        assertEquals("导演思考中", SpaceTaskRules.editingDetail("running", null))
        assertEquals("导演思考中", SpaceTaskRules.editingDetail(null, null))
        assertEquals("剪辑执行中", SpaceTaskRules.editingDetail(null, "editor"))
    }

    @Test
    fun taskStageLabelsMatchContract() {
        assertEquals("分析中", SpaceTaskStage.ANALYSIS.label)
        assertEquals("剪辑中", SpaceTaskStage.EDITING.label)
        assertEquals("导出中", SpaceTaskStage.EXPORTING.label)
        assertEquals(3, SpaceTaskStage.values().size)
    }

    @Test
    fun taskRowRulesCapAtSix() {
        assertEquals(6, SpaceTaskRules.MAX_ROWS)

        val empty = emptyList<SpaceTaskItem>()
        assertTrue(SpaceTaskRules.visibleRows(empty).isEmpty())
        assertEquals(0, SpaceTaskRules.hiddenCount(empty))

        val six = (0 until 6).map { task("t$it", progress = it * 10) }
        assertEquals(six, SpaceTaskRules.visibleRows(six))
        assertEquals(0, SpaceTaskRules.hiddenCount(six))

        val eight = (0 until 8).map { task("t$it", projectId = "p${it % 3}") }
        val visible = SpaceTaskRules.visibleRows(eight)
        assertEquals(listOf("t0", "t1", "t2", "t3", "t4", "t5"), visible.map { it.key })
        assertEquals(2, SpaceTaskRules.hiddenCount(eight))

        val seven = (0 until 7).map { task("t$it") }
        assertEquals(6, SpaceTaskRules.visibleRows(seven).size)
        assertEquals(1, SpaceTaskRules.hiddenCount(seven))
    }

    // --- SpaceSnapshot ------------------------------------------------------

    @Test
    fun snapshotDefaultsAreEmpty() {
        val snapshot = SpaceSnapshot()
        assertTrue(snapshot.analysisByMediaKey.isEmpty())
        assertTrue(snapshot.tasks.isEmpty())
        assertTrue(snapshot.rendersByProject.isEmpty())
        assertTrue(snapshot.activeEditingProjects.isEmpty())
        assertEquals(0L, snapshot.generatedAtMs)
        assertEquals(0, snapshot.processingProjectCount)
        assertTrue(snapshot.visibleTasks.isEmpty())
        assertEquals(0, snapshot.hiddenTaskCount)
    }

    @Test
    fun snapshotCountsDistinctProcessingProjects() {
        val snapshot = SpaceSnapshot(
            tasks = listOf(
                task("a1", projectId = "p1"),
                task("a2", projectId = "p1"),
                task("b1", projectId = "p2"),
                task("c1", projectId = "p3"),
                task("b2", projectId = "p2"),
            ),
        )
        assertEquals(3, snapshot.processingProjectCount)
    }

    @Test
    fun snapshotVisibleTasksAndHiddenCount() {
        val tasks = (0 until 8).map { task("t$it", projectId = "p${it % 2}") }
        val snapshot = SpaceSnapshot(tasks = tasks)
        assertEquals(tasks.take(6), snapshot.visibleTasks)
        assertEquals(listOf("t0", "t1", "t2", "t3", "t4", "t5"), snapshot.visibleTasks.map { it.key })
        assertEquals(2, snapshot.hiddenTaskCount)

        val small = SpaceSnapshot(tasks = tasks.take(4))
        assertEquals(tasks.take(4), small.visibleTasks)
        assertEquals(0, small.hiddenTaskCount)
    }

    @Test
    fun snapshotAnalysisForDefaultsToNotAnalyzed() {
        val ready = SpaceAnalysisRules.stateFor("succeeded", "ready", null, 100)
        val failed = SpaceAnalysisRules.stateFor("failed", null, "boom", 20)
        val snapshot = SpaceSnapshot(
            analysisByMediaKey = mapOf(
                "m1" to ready,
                "m2" to failed,
            ),
        )

        assertEquals(ready, snapshot.analysisFor("m1"))
        assertEquals(failed, snapshot.analysisFor("m2"))

        val missing = snapshot.analysisFor("missing")
        assertEquals(SpaceAnalysisState(), missing)
        assertEquals(SpaceAnalysisPhase.NOT_ANALYZED, missing.phase)
        assertEquals("未分析", missing.statusText)
        assertTrue(missing.canStart)
        assertEquals("开始分析", missing.startLabel)
    }

    @Test
    fun snapshotRenderForReturnsMappingOrNull() {
        val info = SpaceRenderInfo(
            projectId = "p1",
            renderId = "r1",
            filePath = "/tmp/render.mp4",
            width = 1920,
            height = 1080,
        )
        val snapshot = SpaceSnapshot(
            rendersByProject = mapOf("p1" to info),
            activeEditingProjects = setOf("p1"),
            generatedAtMs = 123456789L,
        )

        assertEquals(info, snapshot.renderFor("p1"))
        assertNull(snapshot.renderFor("p2"))
        assertEquals(setOf("p1"), snapshot.activeEditingProjects)
        assertEquals(123456789L, snapshot.generatedAtMs)

        val defaultInfo = SpaceRenderInfo(projectId = "p2", renderId = "r2", filePath = "/tmp/r2.mp4")
        assertEquals(0, defaultInfo.width)
        assertEquals(0, defaultInfo.height)
    }
}
