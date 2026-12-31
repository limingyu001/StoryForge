package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * P23 项目解析器与项目状态文案纯逻辑单测。
 * 仅使用 Kotlin/JUnit4，不依赖 Android。
 */
class SpaceProjectResolverTest {
    private val lakeside = SpaceProjectRef("p-lake", "湖边")
    private val travel = SpaceProjectRef("p-travel", "旅行")
    private val night = SpaceProjectRef("p-night", "夜景")
    private val travelA = SpaceProjectRef("p-travel-a", "旅行A")
    private val travelB = SpaceProjectRef("p-travel-b", "旅行B")

    private fun task(
        key: String,
        project: SpaceProjectRef,
        stage: SpaceTaskStage,
        progress: Int,
    ) = SpaceTaskItem(
        key = key,
        projectId = project.id,
        projectName = project.name,
        stage = stage,
        progress = progress,
    )

    private fun occurrences(text: String, needle: String): Int {
        var count = 0
        var from = 0
        while (true) {
            val idx = text.indexOf(needle, from)
            if (idx < 0) return count
            count++
            from = idx + needle.length
        }
    }

    @Test
    fun resolveQueryExactMatch() {
        val projects = listOf(lakeside, travel, night)
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveQuery("湖边", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(travel),
            SpaceProjectResolver.resolveQuery(" 旅行 ", projects),
        )
    }

    @Test
    fun resolveQueryDuplicateNamesAreAmbiguous() {
        val first = SpaceProjectRef("a", "旅行")
        val second = SpaceProjectRef("b", "旅行")
        val projects = listOf(first, lakeside, second)
        val res = SpaceProjectResolver.resolveQuery("旅行", projects)
        assertEquals(SpaceProjectResolution.Ambiguous(listOf(first, second), "旅行"), res)
    }

    @Test
    fun resolveQueryAcceptsQueryContainingProjectName() {
        val projects = listOf(lakeside, travel, night)
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveQuery("项目湖边", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveQuery("湖边吧", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveQuery("我要打开湖边那个", projects),
        )
    }

    @Test
    fun resolveQueryMatchesWhenProjectNameContainsQuery() {
        val beach = SpaceProjectRef("p-beach", "海边大片")
        val projects = listOf(beach, lakeside)
        assertEquals(
            SpaceProjectResolution.Unique(beach),
            SpaceProjectResolver.resolveQuery("海边", projects),
        )

        val beachDaily = SpaceProjectRef("p-beach-daily", "海边日常")
        val ambiguous = SpaceProjectResolver.resolveQuery("海边", listOf(beach, beachDaily, lakeside))
        assertEquals(
            SpaceProjectResolution.Ambiguous(listOf(beach, beachDaily), "海边"),
            ambiguous,
        )
    }

    @Test
    fun resolveQueryNotFound() {
        val projects = listOf(lakeside, travel)
        assertEquals(
            SpaceProjectResolution.NotFound("不存在"),
            SpaceProjectResolver.resolveQuery("不存在", projects),
        )
        assertEquals(
            SpaceProjectResolution.NotFound(""),
            SpaceProjectResolver.resolveQuery("   ", projects),
        )
    }

    @Test
    fun resolveQueryWithEmptyProjectsIsNoProjects() {
        assertEquals(
            SpaceProjectResolution.NoProjects,
            SpaceProjectResolver.resolveQuery("湖边", emptyList()),
        )
        assertEquals(
            SpaceProjectResolution.NoProjects,
            SpaceProjectResolver.resolveQuery("", emptyList()),
        )
    }

    @Test
    fun matchMentionedPrefersLongestProjectName() {
        val travelShort = SpaceProjectRef("p-travel-1", "旅行")
        val travelLong = SpaceProjectRef("p-travel-2", "旅行2")
        val projects = listOf(travelShort, travelLong)
        assertEquals(
            SpaceMentionResult.Unique(travelLong),
            SpaceProjectResolver.matchMentioned("导出旅行2", projects),
        )
        assertEquals(
            SpaceMentionResult.Unique(travelShort),
            SpaceProjectResolver.matchMentioned("导出旅行", projects),
        )
    }

    @Test
    fun matchMentionedDuplicateNamesAreAmbiguous() {
        val first = SpaceProjectRef("a", "旅行")
        val second = SpaceProjectRef("b", "旅行")
        val res = SpaceProjectResolver.matchMentioned("导出旅行", listOf(first, lakeside, second))
        assertEquals(SpaceMentionResult.Ambiguous(listOf(first, second), "旅行"), res)
    }

    @Test
    fun matchMentionedNoneWhenNoProjectNamed() {
        val projects = listOf(lakeside, travel)
        assertEquals(
            SpaceMentionResult.None,
            SpaceProjectResolver.matchMentioned("导出项目", projects),
        )
        assertEquals(
            SpaceMentionResult.None,
            SpaceProjectResolver.matchMentioned("", projects),
        )
        assertEquals(
            SpaceMentionResult.None,
            SpaceProjectResolver.matchMentioned("打开湖边", emptyList()),
        )
    }

    @Test
    fun resolveCurrentPrefersOpenedProject() {
        val projects = listOf(lakeside, travel, night)
        assertEquals(
            SpaceProjectResolution.Unique(travel),
            SpaceProjectResolver.resolveCurrent(projects, travel.id),
        )
    }

    @Test
    fun resolveCurrentWithoutOpenedUsesSingleProject() {
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveCurrent(listOf(lakeside), null),
        )
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveCurrent(listOf(lakeside), "missing-id"),
        )
    }

    @Test
    fun resolveCurrentWithoutOpenedAndMultipleProjectsIsAmbiguous() {
        val projects = listOf(lakeside, travel)
        assertEquals(
            SpaceProjectResolution.Ambiguous(projects),
            SpaceProjectResolver.resolveCurrent(projects, null),
        )
        assertEquals(
            SpaceProjectResolution.Ambiguous(projects),
            SpaceProjectResolver.resolveCurrent(projects, "missing-id"),
        )
    }

    @Test
    fun resolveCurrentWithEmptyProjectsIsNoProjects() {
        assertEquals(
            SpaceProjectResolution.NoProjects,
            SpaceProjectResolver.resolveCurrent(emptyList(), null),
        )
        assertEquals(
            SpaceProjectResolution.NoProjects,
            SpaceProjectResolver.resolveCurrent(emptyList(), lakeside.id),
        )
    }

    @Test
    fun resolveAnswerByNameOrdinalAndQuery() {
        val projects = listOf(travelA, travelB, lakeside)
        assertEquals(
            SpaceProjectResolution.Unique(travelA),
            SpaceProjectResolver.resolveAnswer("旅行A", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(travelB),
            SpaceProjectResolver.resolveAnswer("第2个", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(travelB),
            SpaceProjectResolver.resolveAnswer("第二个", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(travelA),
            SpaceProjectResolver.resolveAnswer("第1个", projects),
        )
        assertEquals(
            SpaceProjectResolution.Unique(lakeside),
            SpaceProjectResolver.resolveAnswer("是湖边", projects),
        )
    }

    @Test
    fun resolveAnswerReturnsNotFoundForUnknownName() {
        val projects = listOf(travelA, travelB, lakeside)
        assertEquals(
            SpaceProjectResolution.NotFound("火星"),
            SpaceProjectResolver.resolveAnswer("火星", projects),
        )
        assertEquals(
            SpaceProjectResolution.NotFound("第9个"),
            SpaceProjectResolver.resolveAnswer("第9个", projects),
        )
    }

    @Test
    fun resolveAnswerWithEmptyProjectsIsNoProjects() {
        assertEquals(
            SpaceProjectResolution.NoProjects,
            SpaceProjectResolver.resolveAnswer("湖边", emptyList()),
        )
    }

    @Test
    fun statusTextForIdleAndRunningTasks() {
        val analysis = task("k1", lakeside, SpaceTaskStage.ANALYSIS, 15)
        val export = task("k2", lakeside, SpaceTaskStage.EXPORTING, 40)
        val edit = task("k3", travel, SpaceTaskStage.EDITING, 60)
        val all = listOf(analysis, export, edit)

        assertEquals("空闲", SpaceProjectStatusText.statusTextFor(lakeside.id, emptyList()))
        assertEquals("空闲", SpaceProjectStatusText.statusTextFor("unknown", all))
        assertEquals("分析中 15%", SpaceProjectStatusText.statusTextFor(lakeside.id, listOf(analysis)))
        assertEquals("导出中 40%", SpaceProjectStatusText.statusTextFor(lakeside.id, listOf(export)))
        assertEquals("剪辑中 60%", SpaceProjectStatusText.statusTextFor(travel.id, all))
        assertEquals(
            "分析中 15%、导出中 40%",
            SpaceProjectStatusText.statusTextFor(lakeside.id, listOf(analysis, export)),
        )
    }

    @Test
    fun formatProjectListIncludesNameMediaCountAndStatus() {
        assertEquals("还没有项目。", SpaceProjectStatusText.formatProjectList(emptyList()))

        val text = SpaceProjectStatusText.formatProjectList(
            listOf(
                SpaceProjectSummary(lakeside.id, "湖边", 3, "空闲"),
                SpaceProjectSummary(travel.id, "旅行", 5, "分析中 15%"),
            ),
        )
        assertTrue("should mention project count: $text", text.contains("2 个项目"))
        assertTrue("should mention 湖边: $text", text.contains("湖边"))
        assertTrue("should mention 3 个素材: $text", text.contains("3 个素材"))
        assertTrue("should mention 空闲: $text", text.contains("空闲"))
        assertTrue("should mention 旅行: $text", text.contains("旅行"))
        assertTrue("should mention 5 个素材: $text", text.contains("5 个素材"))
        assertTrue("should mention 分析中 15%: $text", text.contains("分析中 15%"))
    }

    @Test
    fun formatProcessingReportsEmptyAndDeduplicatedProjects() {
        assertEquals(
            "当前没有正在处理的项目。",
            SpaceProjectStatusText.formatProcessing(emptyList()),
        )

        val lakeAnalysis = task("k1", lakeside, SpaceTaskStage.ANALYSIS, 15)
        val lakeExport = task("k2", lakeside, SpaceTaskStage.EXPORTING, 40)
        val travelEdit = task("k3", travel, SpaceTaskStage.EDITING, 60)
        val text = SpaceProjectStatusText.formatProcessing(listOf(lakeAnalysis, lakeExport, travelEdit))

        assertTrue("should count 2 projects: $text", text.contains("当前正在处理 2 个项目"))
        assertTrue("should mention 湖边: $text", text.contains("湖边"))
        assertTrue("should mention 分析中 15%: $text", text.contains("分析中 15%"))
        assertTrue("should mention 导出中 40%: $text", text.contains("导出中 40%"))
        assertTrue("should mention 旅行: $text", text.contains("旅行"))
        assertTrue("should mention 剪辑中 60%: $text", text.contains("剪辑中 60%"))
        assertFalse("should not count 3 projects: $text", text.contains("3 个项目"))
        assertEquals("湖边 should only be grouped once: $text", 1, occurrences(text, "湖边"))

        val single = SpaceProjectStatusText.formatProcessing(listOf(lakeAnalysis, lakeExport))
        assertTrue("should count 1 project: $single", single.contains("当前正在处理 1 个项目"))
        assertTrue("single should mention 湖边: $single", single.contains("湖边"))
        assertEquals("湖边 should only be grouped once: $single", 1, occurrences(single, "湖边"))
    }
}
