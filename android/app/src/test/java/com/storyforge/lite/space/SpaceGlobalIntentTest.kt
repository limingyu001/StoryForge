package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * P23 空间语音全局操控纯逻辑单测：新建 / 打开 / 删除 / 重命名项目，
 * 项目列表与处理数量只读查询，设置与退出，带项目名的内部指令，否定词与取消词。
 * 仅使用 Kotlin/JUnit4，不依赖 Android。
 */
class SpaceGlobalIntentTest {
    private val lakeside = SpaceProjectRef("p-lake", "湖边")
    private val travel = SpaceProjectRef("p-travel", "旅行")
    private val travelA = SpaceProjectRef("p-travel-a", "旅行A")
    private val travelB = SpaceProjectRef("p-travel-b", "旅行B")

    private fun ctx(
        projects: List<SpaceProjectRef> = emptyList(),
        openedProjectId: String? = null,
    ) = SpaceRouterContext(projects = projects, openedProjectId = openedProjectId)

    private fun classify(text: String, context: SpaceRouterContext = SpaceRouterContext()) =
        SpaceIntentRouter.classify(text, context)

    private fun classifyWork(
        text: String,
        context: SpaceRouterContext = SpaceRouterContext(),
    ): SpaceVoiceIntent.Work {
        val intent = classify(text, context)
        assertTrue("expected Work for '$text' but was $intent", intent is SpaceVoiceIntent.Work)
        return intent as SpaceVoiceIntent.Work
    }

    private fun classifyClarify(
        text: String,
        context: SpaceRouterContext = SpaceRouterContext(),
    ): SpaceVoiceIntent.Clarify {
        val intent = classify(text, context)
        assertTrue("expected Clarify for '$text' but was $intent", intent is SpaceVoiceIntent.Clarify)
        return intent as SpaceVoiceIntent.Clarify
    }

    @Test
    fun createProjectWithNameExtractsNewName() {
        val context = ctx(listOf(lakeside))
        val cases = listOf(
            "新建项目旅行" to "旅行",
            "新建一个叫海边的项目" to "海边",
            "创建项目名为测试" to "测试",
            "帮我创建一个项目叫夜景" to "夜景",
        )
        for ((text, name) in cases) {
            val work = classifyWork(text, context)
            assertEquals("kind for '$text'", SpaceWorkKind.CREATE_PROJECT, work.kind)
            assertEquals("newName for '$text'", name, work.newName)
            assertEquals("description for '$text'", "新建项目「" + name + "」", work.description)
        }
    }

    @Test
    fun createProjectWithoutNameAsksForNewName() {
        val clarify = classifyClarify("新建项目", ctx(listOf(lakeside, travel)))
        assertTrue("needsNewName", clarify.needsNewName)
        assertFalse("needsProject", clarify.needsProject)
        assertNotNull("pendingWork", clarify.pendingWork)
        assertEquals(SpaceWorkKind.CREATE_PROJECT, clarify.pendingWork?.kind)
    }

    @Test
    fun openProjectByNameBindsProject() {
        val context = ctx(listOf(lakeside, travel))
        for (text in listOf("打开项目湖边", "切换到项目湖边", "切换到湖边")) {
            val work = classifyWork(text, context)
            assertEquals("kind for '$text'", SpaceWorkKind.OPEN_PROJECT, work.kind)
            assertEquals("projectId for '$text'", lakeside.id, work.projectId)
            assertEquals("projectName for '$text'", "湖边", work.projectName)
            assertEquals("description for '$text'", "打开项目「湖边」", work.description)
        }
    }

    @Test
    fun openProjectWithoutNameKeepsP22EditBehavior() {
        val legacy = classifyWork("打开项目")
        assertEquals(SpaceWorkKind.OPEN_PROJECT_EDIT, legacy.kind)
        assertEquals("打开当前项目的编辑页", legacy.description)
        assertNull(legacy.projectId)

        val withCurrent = classifyWork(
            "打开项目",
            ctx(listOf(lakeside, travel), openedProjectId = lakeside.id),
        )
        assertEquals(SpaceWorkKind.OPEN_PROJECT_EDIT, withCurrent.kind)
        assertEquals("打开当前项目的编辑页", withCurrent.description)
        assertEquals(lakeside.id, withCurrent.projectId)
        assertEquals("湖边", withCurrent.projectName)
    }

    @Test
    fun ambiguousProjectNameAsksToClarify() {
        val context = ctx(listOf(travelA, travelB))

        val open = classifyClarify("打开项目旅行", context)
        assertTrue("open needsProject", open.needsProject)
        assertNotNull("open pendingWork", open.pendingWork)
        assertEquals(SpaceWorkKind.OPEN_PROJECT, open.pendingWork?.kind)
        assertTrue("question: ${open.question}", open.question.contains("旅行A"))
        assertTrue("question: ${open.question}", open.question.contains("旅行B"))

        val delete = classifyClarify("删除项目旅行", context)
        assertTrue("delete needsProject", delete.needsProject)
        assertEquals(SpaceWorkKind.DELETE_PROJECT, delete.pendingWork?.kind)

        val rename = classifyClarify("重命名项目旅行为新名", context)
        assertTrue("rename needsProject", rename.needsProject)
        assertEquals(SpaceWorkKind.RENAME_PROJECT, rename.pendingWork?.kind)

        val export = classifyClarify("导出项目旅行", context)
        assertTrue("export needsProject", export.needsProject)
        assertEquals(SpaceWorkKind.EXPORT, export.pendingWork?.kind)
        assertTrue("question: ${export.question}", export.question.contains("旅行A"))
        assertTrue("question: ${export.question}", export.question.contains("旅行B"))
    }

    @Test
    fun deleteProjectByNameRequiresConfirmDescription() {
        val work = classifyWork("删除项目湖边", ctx(listOf(lakeside, travel)))
        assertEquals(SpaceWorkKind.DELETE_PROJECT, work.kind)
        assertEquals(lakeside.id, work.projectId)
        assertEquals("湖边", work.projectName)
        assertTrue("description: ${work.description}", work.description.contains("湖边"))
        assertTrue("description: ${work.description}", work.description.contains("不可恢复"))
    }

    @Test
    fun deleteProjectNotFoundAsksAgain() {
        val clarify = classifyClarify("删除项目不存在", ctx(listOf(lakeside, travel)))
        assertTrue("needsProject", clarify.needsProject)
        assertEquals(SpaceWorkKind.DELETE_PROJECT, clarify.pendingWork?.kind)
        assertTrue("question: ${clarify.question}", clarify.question.contains("没有找到项目"))
        assertTrue("question: ${clarify.question}", clarify.question.contains("湖边"))
    }

    @Test
    fun deleteProjectWithoutNameUsesOpenedThenSingleThenClarify() {
        val opened = classifyWork(
            "删除项目",
            ctx(listOf(lakeside, travel), openedProjectId = lakeside.id),
        )
        assertEquals(SpaceWorkKind.DELETE_PROJECT, opened.kind)
        assertEquals(lakeside.id, opened.projectId)
        assertEquals("湖边", opened.projectName)

        val ambiguous = classifyClarify("删除项目", ctx(listOf(lakeside, travel)))
        assertTrue("needsProject", ambiguous.needsProject)
        assertEquals(SpaceWorkKind.DELETE_PROJECT, ambiguous.pendingWork?.kind)
        assertTrue("question: ${ambiguous.question}", ambiguous.question.contains("湖边"))
        assertTrue("question: ${ambiguous.question}", ambiguous.question.contains("旅行"))

        val single = classifyWork("删除项目", ctx(listOf(lakeside)))
        assertEquals(SpaceWorkKind.DELETE_PROJECT, single.kind)
        assertEquals(lakeside.id, single.projectId)
        assertEquals("湖边", single.projectName)

        val empty = classifyClarify("删除项目", ctx(emptyList()))
        assertTrue("question: ${empty.question}", empty.question.contains("还没有项目"))
    }

    @Test
    fun renameProjectWithExplicitOldAndNewName() {
        val work = classifyWork("把项目湖边重命名为旅行照", ctx(listOf(lakeside, travel)))
        assertEquals(SpaceWorkKind.RENAME_PROJECT, work.kind)
        assertEquals(lakeside.id, work.projectId)
        assertEquals("湖边", work.projectName)
        assertEquals("旅行照", work.newName)
        assertTrue("description: ${work.description}", work.description.contains("湖边"))
        assertTrue("description: ${work.description}", work.description.contains("旅行照"))
    }

    @Test
    fun renameProjectWithoutNewNameAsksForNewName() {
        val clarify = classifyClarify("重命名项目湖边", ctx(listOf(lakeside, travel)))
        assertTrue("needsNewName", clarify.needsNewName)
        assertFalse("needsProject", clarify.needsProject)
        assertNotNull("pendingWork", clarify.pendingWork)
        assertEquals(SpaceWorkKind.RENAME_PROJECT, clarify.pendingWork?.kind)
        assertEquals(lakeside.id, clarify.pendingWork?.projectId)
        assertEquals("湖边", clarify.pendingWork?.projectName)
        assertTrue("question: ${clarify.question}", clarify.question.contains("湖边"))
    }

    @Test
    fun renameProjectWithoutOldNameUsesCurrentOpenedProject() {
        val work = classifyWork(
            "重命名项目为新名字",
            ctx(listOf(lakeside, travel), openedProjectId = travel.id),
        )
        assertEquals(SpaceWorkKind.RENAME_PROJECT, work.kind)
        assertEquals(travel.id, work.projectId)
        assertEquals("旅行", work.projectName)
        assertEquals("新名字", work.newName)
        assertTrue("description: ${work.description}", work.description.contains("旅行"))
        assertTrue("description: ${work.description}", work.description.contains("新名字"))
    }

    @Test
    fun listProjectsIsReadOnlyAndNeedsNoConfirm() {
        val context = ctx(listOf(lakeside, travel))
        for (text in listOf("查看全部项目列表和各自状态", "有哪些项目")) {
            val work = classifyWork(text, context)
            assertEquals("kind for '$text'", SpaceWorkKind.LIST_PROJECTS, work.kind)
            assertEquals("description for '$text'", "查看全部项目列表和各自状态", work.description)
            assertNull("projectId for '$text'", work.projectId)
        }
        assertTrue(SpaceIntentRouter.isReadOnly(SpaceWorkKind.LIST_PROJECTS))
        assertFalse(SpaceIntentRouter.requiresConfirm(SpaceWorkKind.LIST_PROJECTS))
    }

    @Test
    fun processingCountIsReadOnly() {
        val context = ctx(listOf(lakeside, travel))
        for (text in listOf("查看正在处理几个项目", "有几个项目正在处理")) {
            val work = classifyWork(text, context)
            assertEquals("kind for '$text'", SpaceWorkKind.PROJECT_PROCESSING_COUNT, work.kind)
            assertEquals("description for '$text'", "查看正在处理的项目数量", work.description)
        }
        assertTrue(SpaceIntentRouter.isReadOnly(SpaceWorkKind.PROJECT_PROCESSING_COUNT))
        assertFalse(SpaceIntentRouter.requiresConfirm(SpaceWorkKind.PROJECT_PROCESSING_COUNT))
    }

    @Test
    fun settingsAndExitAreNotReadOnly() {
        val context = ctx(listOf(lakeside))
        val settings = classifyWork("打开设置", context)
        assertEquals(SpaceWorkKind.OPEN_SETTINGS, settings.kind)
        assertEquals("打开设置页", settings.description)
        assertFalse(SpaceIntentRouter.isReadOnly(SpaceWorkKind.OPEN_SETTINGS))
        assertTrue(SpaceIntentRouter.requiresConfirm(SpaceWorkKind.OPEN_SETTINGS))

        val exit = classifyWork("退出空间", context)
        assertEquals(SpaceWorkKind.EXIT_SPACE, exit.kind)
        assertEquals("退出空间", exit.description)
        assertFalse(SpaceIntentRouter.isReadOnly(SpaceWorkKind.EXIT_SPACE))
        assertTrue(SpaceIntentRouter.requiresConfirm(SpaceWorkKind.EXIT_SPACE))
    }

    @Test
    fun internalCommandsBindExplicitProjectName() {
        val context = ctx(listOf(lakeside, travel))

        val export = classifyWork("导出项目湖边", context)
        assertEquals(SpaceWorkKind.EXPORT, export.kind)
        assertEquals(lakeside.id, export.projectId)
        assertEquals("湖边", export.projectName)
        assertEquals("导出项目「湖边」的成片", export.description)

        val autoCut = classifyWork("开始自动剪辑湖边", context)
        assertEquals(SpaceWorkKind.START_AUTO_CUT, autoCut.kind)
        assertEquals(lakeside.id, autoCut.projectId)
        assertEquals("湖边", autoCut.projectName)

        val edit = classifyWork("打开项目湖边的编辑页", context)
        assertEquals(SpaceWorkKind.OPEN_PROJECT_EDIT, edit.kind)
        assertEquals(lakeside.id, edit.projectId)
        assertEquals("湖边", edit.projectName)
        assertEquals("打开项目「湖边」的编辑页", edit.description)
    }

    @Test
    fun internalCommandsWithoutProjectUseCurrentOrClarify() {
        val ambiguous = classifyClarify("导出项目", ctx(listOf(lakeside, travel)))
        assertTrue("needsProject", ambiguous.needsProject)
        assertEquals(SpaceWorkKind.EXPORT, ambiguous.pendingWork?.kind)
        assertTrue("question: ${ambiguous.question}", ambiguous.question.contains("湖边"))
        assertTrue("question: ${ambiguous.question}", ambiguous.question.contains("旅行"))

        val single = classifyWork("导出项目", ctx(listOf(lakeside)))
        assertEquals(SpaceWorkKind.EXPORT, single.kind)
        assertEquals(lakeside.id, single.projectId)
        assertEquals("湖边", single.projectName)

        val opened = classifyWork(
            "导出项目",
            ctx(listOf(lakeside, travel), openedProjectId = travel.id),
        )
        assertEquals(SpaceWorkKind.EXPORT, opened.kind)
        assertEquals(travel.id, opened.projectId)
        assertEquals("旅行", opened.projectName)
    }

    @Test
    fun negationsRemainChat() {
        val context = ctx(listOf(lakeside, travel))
        assertEquals(SpaceVoiceIntent.Chat, classify("不要删除项目湖边", context))
        assertEquals(SpaceVoiceIntent.Chat, classify("取消退出空间", context))
        assertEquals(SpaceVoiceIntent.Chat, classify("算了", context))
    }

    @Test
    fun pendingCancelOnlyMatchesStandaloneCancelPhrases() {
        assertTrue(SpaceIntentRouter.isPendingCancel("算了"))
        assertTrue(SpaceIntentRouter.isPendingCancel("取消"))
        assertTrue(SpaceIntentRouter.isPendingCancel(" 取消 "))
        assertTrue(SpaceIntentRouter.isPendingCancel("取消吧"))
        assertFalse(SpaceIntentRouter.isPendingCancel("取消退出空间"))
        assertFalse(SpaceIntentRouter.isPendingCancel("不要删除项目湖边"))
    }

    @Test
    fun describeWithProjectIncludesProjectName() {
        val deleteDesc = SpaceIntentRouter.describeWithProject(
            SpaceWorkKind.DELETE_PROJECT,
            projectName = "湖边",
        )
        assertTrue("delete description: $deleteDesc", deleteDesc.contains("湖边"))
        assertTrue("delete description: $deleteDesc", deleteDesc.contains("不可恢复"))

        val renameDesc = SpaceIntentRouter.describeWithProject(
            SpaceWorkKind.RENAME_PROJECT,
            projectName = "湖边",
            newName = "旅行照",
        )
        assertTrue("rename description: $renameDesc", renameDesc.contains("湖边"))
        assertTrue("rename description: $renameDesc", renameDesc.contains("旅行照"))

        val createDesc = SpaceIntentRouter.describeWithProject(
            SpaceWorkKind.CREATE_PROJECT,
            newName = "旅行",
        )
        assertTrue("create description: $createDesc", createDesc.contains("旅行"))

        val openDesc = SpaceIntentRouter.describeWithProject(
            SpaceWorkKind.OPEN_PROJECT,
            projectName = "湖边",
        )
        assertTrue("open description: $openDesc", openDesc.contains("湖边"))
    }
}
