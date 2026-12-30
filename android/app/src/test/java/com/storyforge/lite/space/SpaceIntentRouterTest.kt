package com.storyforge.lite.space

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SpaceIntentRouterTest {
    private fun classifyWork(text: String): SpaceVoiceIntent.Work {
        val intent = SpaceIntentRouter.classify(text)
        assertTrue("expected Work for '$text' but was $intent", intent is SpaceVoiceIntent.Work)
        return intent as SpaceVoiceIntent.Work
    }

    private fun assertWork(
        text: String,
        kind: SpaceWorkKind,
        description: String,
        targetName: String? = null,
    ) {
        val work = classifyWork(text)
        assertEquals("kind for '$text'", kind, work.kind)
        assertEquals("description for '$text'", description, work.description)
        assertEquals("targetName for '$text'", targetName, work.targetName)
    }

    private fun assertChat(text: String) {
        assertEquals("expected Chat for '$text'", SpaceVoiceIntent.Chat, SpaceIntentRouter.classify(text))
    }

    @Test
    fun blankAndNonWorkTextIsChat() {
        assertChat("")
        assertChat("   ")
        assertChat("\u3000\t\n")
        assertChat("你好")
        assertChat("今天天气怎么样")
        assertChat("随便聊聊")
        assertChat("！！！")
        assertChat("，。！？")
    }

    @Test
    fun normalizeRemovesWhitespaceAndNormalizesFullWidthPunctuation() {
        assertEquals("", SpaceIntentRouter.normalize(""))
        assertEquals("", SpaceIntentRouter.normalize(" \t\n\u3000 "))
        assertEquals("开始分析!", SpaceIntentRouter.normalize(" 开始 分析！ "))
        assertEquals("切换到\"海边.mp4\".", SpaceIntentRouter.normalize(" 切换到 「海边.mp4」 。"))
        assertEquals("ABC123,测试?", SpaceIntentRouter.normalize("ＡＢＣ１２３，测试？"))
        assertEquals("切换,换成", SpaceIntentRouter.normalize("切换 、 换成"))
        assertEquals("开始分析", SpaceIntentRouter.normalize("　开始分析　"))
    }

    @Test
    fun analysisPhrases() {
        val desc = "开始分析当前打开的素材"
        assertWork("开始分析", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork(" 开始分析！！ ", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析一下", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("帮我分析", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("帮我分析一下这个视频", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析这个", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析这个素材", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析这个视频", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析这个图片", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析该素材", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析该视频", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析该图片", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析视频", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("分析图片", SpaceWorkKind.START_ANALYSIS, desc)
        assertWork("重新分析", SpaceWorkKind.START_ANALYSIS, desc)
    }

    @Test
    fun autoCutPhrases() {
        val desc = "开始自动剪辑当前项目"
        assertWork("自动剪辑", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("开始自动剪辑", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("开始剪辑", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("自动剪", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("帮我剪一个", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("帮我剪一个vlog", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("剪个视频", SpaceWorkKind.START_AUTO_CUT, desc)
        assertWork("剪一下", SpaceWorkKind.START_AUTO_CUT, desc)
    }

    @Test
    fun exportPhrases() {
        val desc = "导出当前项目的成片"
        assertWork("导出", SpaceWorkKind.EXPORT, desc)
        assertWork("导出成片", SpaceWorkKind.EXPORT, desc)
        assertWork("帮我导出成片", SpaceWorkKind.EXPORT, desc)
        assertWork("渲染成片", SpaceWorkKind.EXPORT, desc)
        assertWork("渲染一下", SpaceWorkKind.EXPORT, desc)
    }

    @Test
    fun openProjectEditPhrases() {
        val desc = "打开当前项目的编辑页"
        assertWork("打开项目", SpaceWorkKind.OPEN_PROJECT_EDIT, desc)
        assertWork("打开编辑", SpaceWorkKind.OPEN_PROJECT_EDIT, desc)
        assertWork("进入编辑", SpaceWorkKind.OPEN_PROJECT_EDIT, desc)
        assertWork("去编辑", SpaceWorkKind.OPEN_PROJECT_EDIT, desc)
        assertWork("打开剪辑工作台", SpaceWorkKind.OPEN_PROJECT_EDIT, desc)
    }

    @Test
    fun switchPreviousPhrases() {
        val desc = "切换到上一个素材"
        assertWork("上一个素材", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("上一张", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("上一个视频", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("前一个素材", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("切换到上一个", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("切换到上一个素材", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("切换到上一张", SpaceWorkKind.SWITCH_PREV, desc)
        assertWork("切到上一张", SpaceWorkKind.SWITCH_PREV, desc)
    }

    @Test
    fun switchNextPhrases() {
        val desc = "切换到下一个素材"
        assertWork("下一个素材", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("下一张", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("下一个视频", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("后一个素材", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("切换到下一个", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("切换到下一个素材", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("切换到下一张", SpaceWorkKind.SWITCH_NEXT, desc)
        assertWork("切到下一张", SpaceWorkKind.SWITCH_NEXT, desc)
    }

    @Test
    fun switchByNameExtractsTarget() {
        assertWork(
            "切换到海边.mp4",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「海边.mp4」",
            "海边.mp4",
        )
        assertWork(
            "换成第二张图",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「第二张图」",
            "第二张图",
        )
        assertWork(
            "切到第三段",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「第三段」",
            "第三段",
        )
        assertWork(
            "打开素材封面.png",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「封面.png」",
            "封面.png",
        )
        assertWork(
            "切换到 海边.mp4 ！",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「海边.mp4」",
            "海边.mp4",
        )
        assertWork(
            "切换到「海边.mp4」",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「海边.mp4」",
            "海边.mp4",
        )
        assertWork(
            "换成\"夜晚\"",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「夜晚」",
            "夜晚",
        )
        assertWork(
            "打开素材 封面.png。",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「封面.png」",
            "封面.png",
        )
        assertWork(
            "切换 到 海边.mp4",
            SpaceWorkKind.SWITCH_BY_NAME,
            "切换到素材「海边.mp4」",
            "海边.mp4",
        )
    }

    @Test
    fun earliestActionWins() {
        assertWork(
            "开始分析并自动剪辑",
            SpaceWorkKind.START_ANALYSIS,
            "开始分析当前打开的素材",
        )
        assertWork(
            "自动剪辑然后导出",
            SpaceWorkKind.START_AUTO_CUT,
            "开始自动剪辑当前项目",
        )
        assertWork(
            "先导出再开始分析",
            SpaceWorkKind.EXPORT,
            "导出当前项目的成片",
        )
        assertWork(
            "渲染一下再开始分析",
            SpaceWorkKind.EXPORT,
            "导出当前项目的成片",
        )
        assertWork(
            "打开项目，然后分析一下",
            SpaceWorkKind.OPEN_PROJECT_EDIT,
            "打开当前项目的编辑页",
        )
        // 同位置更长的明确短语优先于“切换到X”
        assertWork(
            "切换到下一个素材",
            SpaceWorkKind.SWITCH_NEXT,
            "切换到下一个素材",
        )
        assertWork(
            "切换到上一个素材",
            SpaceWorkKind.SWITCH_PREV,
            "切换到上一个素材",
        )
    }

    @Test
    fun negationReturnsChat() {
        assertChat("不要自动剪辑")
        assertChat("别导出")
        assertChat("不用分析了")
        assertChat("取消自动剪辑")
        assertChat("算了")
        assertChat("暂停一下")
        assertChat("停止导出")
        assertChat("先别开始分析")
        assertChat("不要导出，开始分析")
        assertChat("取消确认")
        assertChat("这个不用渲染一下")
        assertChat("暂停自动剪辑")
    }

    @Test
    fun nameSwitchWithoutTargetIsChat() {
        assertChat("切换到")
        assertChat("换成")
        assertChat("切到")
        assertChat("打开素材")
        assertChat("切换到！！")
        assertChat("换成 「」 ")
        assertChat("打开素材。")
    }

    @Test
    fun workIntentDefaultsAndEquality() {
        val work = SpaceVoiceIntent.Work(SpaceWorkKind.EXPORT, "导出当前项目的成片")
        assertNull(work.targetName)
        assertEquals(
            SpaceVoiceIntent.Work(SpaceWorkKind.EXPORT, "导出当前项目的成片"),
            SpaceIntentRouter.classify("导出"),
        )
        assertEquals(
            SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.SWITCH_BY_NAME,
                description = "切换到素材「海边.mp4」",
                targetName = "海边.mp4",
            ),
            SpaceIntentRouter.classify("切换到海边.mp4"),
        )
    }
}
