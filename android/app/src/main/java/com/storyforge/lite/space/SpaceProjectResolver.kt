package com.storyforge.lite.space

/** 项目引用（只含项目 id 与名称，供语音路由与显示使用）。 */
data class SpaceProjectRef(
    val id: String,
    val name: String,
)

/** 路由上下文：现有项目列表 + 当前打开素材所属项目（舞台态）。 */
data class SpaceRouterContext(
    val projects: List<SpaceProjectRef> = emptyList(),
    val openedProjectId: String? = null,
)

sealed class SpaceProjectResolution {
    data class Unique(val project: SpaceProjectRef) : SpaceProjectResolution()
    data class Ambiguous(
        val candidates: List<SpaceProjectRef>,
        val query: String = "",
    ) : SpaceProjectResolution()

    data class NotFound(val query: String) : SpaceProjectResolution()
    object NoProjects : SpaceProjectResolution()
}

sealed class SpaceMentionResult {
    object None : SpaceMentionResult()
    data class Unique(val project: SpaceProjectRef) : SpaceMentionResult()
    data class Ambiguous(
        val candidates: List<SpaceProjectRef>,
        val matchedName: String,
    ) : SpaceMentionResult()
}

/**
 * P23 项目目标解析（纯 Kotlin）：
 * - 明确说出项目名时按名称匹配，多个匹配 / 局部同名 -> Ambiguous，不猜；
 * - 没说项目名时用当前打开素材所属项目；没打开素材且项目唯一才直接使用，否则 Ambiguous；
 * - 找不到明确名称 -> NotFound，由控制器明说原因或让用户重说。
 */
object SpaceProjectResolver {
    private val CN_ORDINALS = mapOf(
        '一' to 1, '二' to 2, '三' to 3, '四' to 4, '五' to 5,
        '六' to 6, '七' to 7, '八' to 8, '九' to 9, '十' to 10,
    )

    fun normalizeName(text: String): String = SpaceIntentRouter.normalize(text)

    /** 在本句（已规范化）中查找出现过的完整项目名；最长优先，等长多个则歧义。 */
    fun matchMentioned(normalizedText: String, projects: List<SpaceProjectRef>): SpaceMentionResult {
        if (normalizedText.isEmpty() || projects.isEmpty()) return SpaceMentionResult.None
        val matched = ArrayList<Pair<SpaceProjectRef, Int>>()
        for (project in projects) {
            val name = normalizeName(project.name)
            if (name.isNotEmpty() && normalizedText.contains(name)) {
                matched += project to name.length
            }
        }
        if (matched.isEmpty()) return SpaceMentionResult.None
        val maxLen = matched.maxOf { it.second }
        val top = matched.filter { it.second == maxLen }.map { it.first }.distinctBy { it.id }
        if (top.size == 1) return SpaceMentionResult.Unique(top[0])
        val matchedName = normalizeName(top[0].name)
        return SpaceMentionResult.Ambiguous(top, matchedName)
    }

    /** 名称查询：完全相等优先，其次“查询包含项目名”，再次“项目名包含查询”；多个候选即歧义。 */
    fun resolveQuery(rawQuery: String, projects: List<SpaceProjectRef>): SpaceProjectResolution {
        if (projects.isEmpty()) return SpaceProjectResolution.NoProjects
        val query = cleanAnswerQuery(rawQuery)
        if (query.isEmpty()) return SpaceProjectResolution.NotFound("")
        val normalizedProjects = projects.map { it to normalizeName(it.name) }
        val exact = normalizedProjects.filter { it.second == query }.map { it.first }
        if (exact.size == 1) return SpaceProjectResolution.Unique(exact[0])
        if (exact.size > 1) return SpaceProjectResolution.Ambiguous(exact.distinctBy { it.id }, query)

        val contained = normalizedProjects.filter { it.second.isNotEmpty() && query.contains(it.second) }
        if (contained.isNotEmpty()) {
            val maxLen = contained.maxOf { it.second.length }
            val top = contained.filter { it.second.length == maxLen }.map { it.first }.distinctBy { it.id }
            if (top.size == 1) return SpaceProjectResolution.Unique(top[0])
            return SpaceProjectResolution.Ambiguous(top, query)
        }

        val partial = normalizedProjects.filter { it.second.contains(query) }.map { it.first }.distinctBy { it.id }
        if (partial.size == 1) return SpaceProjectResolution.Unique(partial[0])
        if (partial.size > 1) return SpaceProjectResolution.Ambiguous(partial, query)
        return SpaceProjectResolution.NotFound(query)
    }

    /** 未带项目名：当前打开素材所属项目 > 唯一项目 > 歧义。 */
    fun resolveCurrent(projects: List<SpaceProjectRef>, openedProjectId: String?): SpaceProjectResolution {
        if (projects.isEmpty()) return SpaceProjectResolution.NoProjects
        if (!openedProjectId.isNullOrBlank()) {
            val opened = projects.firstOrNull { it.id == openedProjectId }
            if (opened != null) return SpaceProjectResolution.Unique(opened)
        }
        if (projects.size == 1) return SpaceProjectResolution.Unique(projects[0])
        return SpaceProjectResolution.Ambiguous(projects)
    }

    /** 挂起问句后的下一句回答：出现已知项目名、序号（第 N 个）或名称查询。 */
    fun resolveAnswer(answer: String, projects: List<SpaceProjectRef>): SpaceProjectResolution {
        if (projects.isEmpty()) return SpaceProjectResolution.NoProjects
        val normalized = normalizeName(answer)
        if (normalized.isEmpty()) return SpaceProjectResolution.NotFound("")
        ordinalProject(normalized, projects)?.let { return SpaceProjectResolution.Unique(it) }
        return when (val mention = matchMentioned(normalized, projects)) {
            SpaceMentionResult.None -> resolveQuery(answer, projects)
            is SpaceMentionResult.Unique -> SpaceProjectResolution.Unique(mention.project)
            is SpaceMentionResult.Ambiguous -> SpaceProjectResolution.Ambiguous(mention.candidates, mention.matchedName)
        }
    }

    private fun ordinalProject(normalized: String, projects: List<SpaceProjectRef>): SpaceProjectRef? {
        var token = normalized
        if (token.startsWith("第")) token = token.substring(1)
        if (token.endsWith("项目")) token = token.dropLast(2)
        if (token.endsWith("个")) token = token.dropLast(1)
        if (token.isEmpty()) return null
        val index = token.toIntOrNull() ?: if (token.length == 1) CN_ORDINALS[token[0]] else null
        if (index == null || index <= 0) return null
        return projects.getOrNull(index - 1)
    }

    private fun cleanAnswerQuery(raw: String): String {
        var s = normalizeName(raw)
        val leading = listOf("项目")
        for (p in leading) if (s.startsWith(p) && s.length > p.length) s = s.removePrefix(p)
        val trailing = listOf("吧", "啊", "呀", "呢", "了", "呗")
        var changed = true
        while (changed) {
            changed = false
            for (p in trailing) {
                if (s.endsWith(p)) {
                    s = s.dropLast(p.length)
                    changed = true
                }
            }
        }
        return s
    }

    private fun projectNames(projects: List<SpaceProjectRef>): String {
        if (projects.isEmpty()) return "（无）"
        return projects.joinToString("、") { "「" + it.name + "」" }
    }

    fun namesForSpeech(projects: List<SpaceProjectRef>): String = projectNames(projects)

    fun questionChooseProject(projects: List<SpaceProjectRef>, purpose: String = "操作"): String =
        "要" + purpose + "哪个项目？目前有：" + projectNames(projects) + "。请说出完整项目名，或说「取消」。"

    fun questionAmbiguous(query: String, candidates: List<SpaceProjectRef>): String =
        "有多个项目匹配「" + query + "」：" + projectNames(candidates) + "。请说出完整项目名，或说「取消」。"

    fun questionNotFound(query: String, projects: List<SpaceProjectRef>): String =
        "没有找到项目「" + query + "」。目前有：" + projectNames(projects) + "。请说出完整项目名，或说「取消」。"

    fun questionNoProjects(): String = "还没有项目，请先说「新建项目 项目名」。"

    fun questionCreateName(): String = "要给新项目起什么名字？请说「新建项目 项目名」，或说「取消」。"

    fun questionRenameNewName(projectName: String?): String {
        val target = if (projectName.isNullOrBlank()) "项目" else "项目「" + projectName + "」"
        return "要把" + target + "重命名为什么名字？请说出新名字，或说「取消」。"
    }
}

data class SpaceProjectSummary(
    val id: String,
    val name: String,
    val mediaCount: Int,
    val statusText: String,
)

/** 项目列表 / 处理进度只读查询的纯文本整理（只描述现有任务，不伪造状态）。 */
object SpaceProjectStatusText {
    fun statusTextFor(projectId: String, tasks: List<SpaceTaskItem>): String {
        val mine = tasks.filter { it.projectId == projectId }
        if (mine.isEmpty()) return "空闲"
        return mine.joinToString("、") { it.stage.label + " " + it.progress + "%" }
    }

    fun formatProjectList(projects: List<SpaceProjectSummary>): String {
        if (projects.isEmpty()) return "还没有项目。"
        val body = projects.mapIndexed { index, project ->
            val number = index + 1
            number.toString() + "）" + project.name + "（" + project.mediaCount + " 个素材，" + project.statusText + "）"
        }.joinToString("；")
        return "共 " + projects.size + " 个项目：" + body + "。"
    }

    fun formatProcessing(tasks: List<SpaceTaskItem>): String {
        if (tasks.isEmpty()) return "当前没有正在处理的项目。"
        val grouped = LinkedHashMap<String, MutableList<SpaceTaskItem>>()
        for (task in tasks) {
            grouped.getOrPut(task.projectId) { ArrayList() }.add(task)
        }
        val parts = grouped.entries.map { (_, list) ->
            val name = list.firstOrNull()?.projectName.orEmpty()
            val stages = list.joinToString("、") { it.stage.label + " " + it.progress + "%" }
            name + "（" + stages + "）"
        }.joinToString("；")
        return "当前正在处理 " + grouped.size + " 个项目：" + parts + "。"
    }
}
