package com.storyforge.lite.space

enum class SpaceWorkKind {
    START_ANALYSIS,
    START_AUTO_CUT,
    EXPORT,
    SWITCH_NEXT,
    SWITCH_PREV,
    SWITCH_BY_NAME,
    OPEN_PROJECT_EDIT,
    CREATE_PROJECT,
    OPEN_PROJECT,
    LIST_PROJECTS,
    DELETE_PROJECT,
    RENAME_PROJECT,
    PROJECT_PROCESSING_COUNT,
    OPEN_SETTINGS,
    EXIT_SPACE,
}

sealed class SpaceVoiceIntent {
    object Chat : SpaceVoiceIntent()

    data class Work(
        val kind: SpaceWorkKind,
        val description: String,
        val targetName: String? = null,
        val projectId: String? = null,
        val projectName: String? = null,
        val newName: String? = null,
    ) : SpaceVoiceIntent()

    data class Clarify(
        val question: String,
        val pendingWork: Work? = null,
        val needsProject: Boolean = false,
        val needsNewName: Boolean = false,
    ) : SpaceVoiceIntent()
}

object SpaceIntentRouter {
    private const val DESC_START_ANALYSIS = "开始分析当前打开的素材"
    private const val DESC_START_AUTO_CUT = "开始自动剪辑当前项目"
    private const val DESC_EXPORT = "导出当前项目的成片"
    private const val DESC_OPEN_PROJECT_EDIT = "打开当前项目的编辑页"
    private const val DESC_SWITCH_PREV = "切换到上一个素材"
    private const val DESC_SWITCH_NEXT = "切换到下一个素材"
    private const val DESC_CREATE_PROJECT = "新建项目"
    private const val DESC_OPEN_PROJECT = "打开项目"
    private const val DESC_LIST_PROJECTS = "查看全部项目列表和各自状态"
    private const val DESC_DELETE_PROJECT = "删除项目（不可恢复）"
    private const val DESC_RENAME_PROJECT = "重命名项目"
    private const val DESC_PROCESSING = "查看正在处理的项目数量"
    private const val DESC_OPEN_SETTINGS = "打开设置页"
    private const val DESC_EXIT = "退出空间"

    private val NEGATIONS = listOf("不要", "别", "不用", "取消", "算了", "暂停", "停止")
    private val PENDING_CANCELS = setOf(
        "算了", "取消", "取消吧", "取消操作", "不用了", "不用", "不要了", "不要", "不是", "不对", "算了不要了",
    )

    private val PHRASES: Map<SpaceWorkKind, List<String>> = linkedMapOf(
        SpaceWorkKind.START_ANALYSIS to listOf(
            "开始分析",
            "重新分析",
            "分析一下",
            "帮我分析",
            "分析这个素材",
            "分析这个视频",
            "分析这个图片",
            "分析该素材",
            "分析该视频",
            "分析该图片",
            "分析这个",
            "分析素材",
            "分析视频",
            "分析图片",
        ),
        SpaceWorkKind.START_AUTO_CUT to listOf(
            "开始自动剪辑",
            "自动剪辑",
            "开始剪辑",
            "自动剪",
            "帮我剪一个",
            "帮我剪个",
            "帮我剪一下",
            "剪个",
            "剪一下",
        ),
        SpaceWorkKind.EXPORT to listOf(
            "导出成片",
            "渲染成片",
            "渲染一下",
            "导出",
        ),
        SpaceWorkKind.OPEN_PROJECT_EDIT to listOf(
            "打开剪辑工作台",
            "打开项目编辑",
            "进入项目编辑",
            "打开编辑页",
            "打开编辑",
            "进入编辑",
            "去编辑",
            "打开项目",
        ),
        SpaceWorkKind.SWITCH_PREV to listOf(
            "切换到上一个素材",
            "切换到上一个视频",
            "切换到上一个",
            "切换到上一张",
            "切换到前一个素材",
            "切到上一个",
            "切到上一张",
            "上一个素材",
            "上一个视频",
            "前一个素材",
            "上一张",
        ),
        SpaceWorkKind.SWITCH_NEXT to listOf(
            "切换到下一个素材",
            "切换到下一个视频",
            "切换到下一个",
            "切换到下一张",
            "切换到后一个素材",
            "切到下一个",
            "切到下一张",
            "下一个素材",
            "下一个视频",
            "后一个素材",
            "下一张",
        ),
    )

    private val NAME_PREFIXES = listOf("打开素材", "切换到", "换成", "切到")

    private val PREV_TARGETS = setOf(
        "上一个",
        "上一张",
        "上一个素材",
        "上一个视频",
        "前一个",
        "前一个素材",
    )

    private val NEXT_TARGETS = setOf(
        "下一个",
        "下一张",
        "下一个素材",
        "下一个视频",
        "后一个",
        "后一个素材",
    )

    private val EXIT_PHRASES = listOf("退出空间", "离开空间", "关闭空间", "结束空间", "退出")
    private val SETTINGS_PHRASES = listOf(
        "打开设置页", "进入设置页", "打开设置", "进入设置", "去设置", "设置页面", "设置页", "设置界面",
    )
    private val PROCESSING_PHRASES = listOf(
        "查看正在处理几个项目",
        "查看正在处理多少项目",
        "查看项目处理进度",
        "查看处理进度",
        "正在处理几个项目",
        "正在处理多少项目",
        "有多少个项目正在处理",
        "多少项目正在处理",
        "有几个项目正在处理",
        "几个项目正在处理",
        "有几个项目在处理",
        "几个项目在处理",
        "哪些项目在处理",
        "有项目在处理吗",
        "有项目在处理",
        "处理中的项目",
        "正在处理的项目",
        "项目处理进度",
        "处理进度",
    )
    private val LIST_PHRASES = listOf(
        "查看全部项目列表和各自状态",
        "查看全部项目列表",
        "查看项目列表",
        "全部项目列表",
        "项目列表",
        "列出所有项目",
        "列出项目",
        "有哪些项目",
        "哪些项目",
        "所有项目",
        "全部项目",
        "查看所有项目",
        "查看全部项目",
        "查看项目状态",
        "看看所有项目",
        "看看有哪些项目",
    )
    private val DELETE_ACTIONS = listOf("删除", "删掉", "删了", "移除", "去掉")
    private val DELETE_PREFIXES = listOf("删除项目", "删掉项目", "删了项目", "移除项目", "去掉项目")
    private val RENAME_VERBS = listOf(
        "重命名为", "重命名成", "重命名", "改名字为", "改名为", "改名成", "改名",
        "改进为", "更名", "命名为", "命名成", "改成", "改为", "改叫",
    )
    private val OPEN_PROJECT_PREFIXES = listOf("打开项目", "切换到项目", "切到项目", "进入项目")
    private val CURRENT_REF_WORDS = setOf(
        "这个", "那个", "当前", "它", "此", "该", "这个项目", "当前项目", "该项目",
    )
    private val LEADING_CONNECTORS = listOf(
        "名字叫做", "名字叫", "名字是", "名称为", "叫做", "名为", "叫", "是", "为",
    )
    private val TRAILING_PARTICLES = listOf("吧", "啊", "呀", "呢", "了", "呗", "哦", "嘛")
    private val CREATE_CONJUNCTIONS = listOf("然后", "接着", "再", "并")

    fun isReadOnly(kind: SpaceWorkKind): Boolean =
        kind == SpaceWorkKind.LIST_PROJECTS || kind == SpaceWorkKind.PROJECT_PROCESSING_COUNT

    fun requiresConfirm(kind: SpaceWorkKind): Boolean = !isReadOnly(kind)

    fun isPendingCancel(text: String): Boolean = normalize(text) in PENDING_CANCELS

    fun describeWithProject(
        kind: SpaceWorkKind,
        projectName: String? = null,
        targetName: String? = null,
        newName: String? = null,
    ): String {
        val p = projectName?.trim().orEmpty()
        return when (kind) {
            SpaceWorkKind.START_ANALYSIS ->
                if (p.isNotEmpty()) "分析项目「" + p + "」的素材" else DESC_START_ANALYSIS
            SpaceWorkKind.START_AUTO_CUT ->
                if (p.isNotEmpty()) "开始自动剪辑项目「" + p + "」" else DESC_START_AUTO_CUT
            SpaceWorkKind.EXPORT ->
                if (p.isNotEmpty()) "导出项目「" + p + "」的成片" else DESC_EXPORT
            SpaceWorkKind.OPEN_PROJECT_EDIT ->
                if (p.isNotEmpty()) "打开项目「" + p + "」的编辑页" else DESC_OPEN_PROJECT_EDIT
            SpaceWorkKind.SWITCH_PREV ->
                if (p.isNotEmpty()) "切换到项目「" + p + "」的上一个素材" else DESC_SWITCH_PREV
            SpaceWorkKind.SWITCH_NEXT ->
                if (p.isNotEmpty()) "切换到项目「" + p + "」的下一个素材" else DESC_SWITCH_NEXT
            SpaceWorkKind.SWITCH_BY_NAME -> {
                val target = targetName.orEmpty()
                if (p.isNotEmpty()) "切换到项目「" + p + "」的素材「" + target + "」"
                else "切换到素材「" + target + "」"
            }
            SpaceWorkKind.OPEN_PROJECT -> "打开项目「" + p + "」"
            SpaceWorkKind.DELETE_PROJECT -> "删除项目「" + p + "」及全部素材与文件（不可恢复）"
            SpaceWorkKind.RENAME_PROJECT -> "将项目「" + p + "」重命名为「" + newName.orEmpty() + "」"
            SpaceWorkKind.CREATE_PROJECT -> "新建项目「" + (newName ?: p) + "」"
            SpaceWorkKind.LIST_PROJECTS -> DESC_LIST_PROJECTS
            SpaceWorkKind.PROJECT_PROCESSING_COUNT -> DESC_PROCESSING
            SpaceWorkKind.OPEN_SETTINGS -> DESC_OPEN_SETTINGS
            SpaceWorkKind.EXIT_SPACE -> DESC_EXIT
        }
    }

    /** 供 Clarify 回答续接时规范化新项目名/新名称（保留名称内部空格）。 */
    fun cleanProjectNameInput(text: String): String {
        var s = text.trim().replace(Regex("\\s+"), " ")
        s = s.trim { it.isWhitespace() || !it.isLetterOrDigit() }
        for (connector in LEADING_CONNECTORS) {
            if (s.startsWith(connector) && s.length > connector.length) {
                s = s.removePrefix(connector).trim { it.isWhitespace() || !it.isLetterOrDigit() }
                break
            }
        }
        return s
    }

    fun classify(text: String, context: SpaceRouterContext = SpaceRouterContext()): SpaceVoiceIntent {
        val normalized = normalize(text)
        if (normalized.isEmpty()) return SpaceVoiceIntent.Chat
        if (NEGATIONS.any { normalized.contains(it) }) return SpaceVoiceIntent.Chat

        val candidates = ArrayList<Candidate>()
        candidates += collectInternalCandidates(normalized)
        candidates += collectGlobalCandidates(normalized, context)

        val best = candidates.minWithOrNull(
            compareBy<Candidate> { it.index }.thenByDescending { it.length },
        ) ?: return SpaceVoiceIntent.Chat

        return finalize(best, normalized, context)
    }

    fun normalize(text: String): String {
        if (text.isEmpty()) return ""
        val out = StringBuilder(text.length)
        for (raw in text) {
            if (raw.isWhitespace()) continue
            out.append(normalizePunctuation(raw))
        }
        return out.toString().trim()
    }

    private fun normalizePunctuation(c: Char): Char {
        if (c in '\uFF01'..'\uFF5E') return (c.code - 0xFEE0).toChar()
        return when (c) {
            '。' -> '.'
            '、' -> ','
            '【' -> '['
            '】' -> ']'
            '《' -> '<'
            '》' -> '>'
            '「', '」', '『', '』', '“', '”' -> '"'
            '‘', '’' -> '\''
            '—', '–' -> '-'
            '…' -> '.'
            else -> c
        }
    }

    private fun trimTarget(raw: String): String =
        raw.trim { it.isWhitespace() || !it.isLetterOrDigit() }

    private fun stripLeadingConnectors(raw: String): String {
        var s = trimTarget(raw)
        var changed = true
        while (changed) {
            changed = false
            for (connector in LEADING_CONNECTORS) {
                if (s.startsWith(connector)) {
                    val next = trimTarget(s.removePrefix(connector))
                    if (next != s) {
                        s = next
                        changed = true
                        break
                    }
                }
            }
        }
        return s
    }

    private fun stripTrailingParticles(raw: String): String {
        var s = trimTarget(raw)
        var changed = true
        while (changed) {
            changed = false
            for (particle in TRAILING_PARTICLES) {
                if (s.endsWith(particle)) {
                    s = trimTarget(s.dropLast(particle.length))
                    changed = true
                    break
                }
            }
        }
        return s
    }

    private fun cleanNameToken(raw: String): String {
        var s = stripLeadingConnectors(raw)
        s = stripTrailingParticles(s)
        var changed = true
        while (changed) {
            changed = false
            if (s.endsWith("的")) {
                s = trimTarget(s.dropLast(1))
                changed = true
            }
        }
        return s
    }

    private fun earliestIndex(text: String, phrases: List<String>): Pair<Int, String>? {
        var bestIndex = Int.MAX_VALUE
        var bestPhrase: String? = null
        for (phrase in phrases) {
            val idx = text.indexOf(phrase)
            if (idx < 0) continue
            if (idx < bestIndex || (idx == bestIndex && (bestPhrase == null || phrase.length > bestPhrase.length))) {
                bestIndex = idx
                bestPhrase = phrase
            }
        }
        return bestPhrase?.let { bestIndex to it }
    }

    private fun cutAtClause(raw: String): String {
        var cut = raw.length
        val breakers = listOf("然后", "接着", ",", "!", "?", ";", ":", "吧", "吗")
        for (breaker in breakers) {
            val idx = raw.indexOf(breaker)
            if (idx > 0 && idx < cut) cut = idx
        }
        return raw.substring(0, cut)
    }

    private data class Candidate(
        val kind: SpaceWorkKind,
        val index: Int,
        val length: Int,
        val targetName: String? = null,
        val projectQuery: String? = null,
        val newName: String? = null,
        val global: Boolean = false,
    )

    // --- 内部（项目内）指令：保持 P22 短语与优先级 -------------------------------------

    private fun collectInternalCandidates(normalized: String): List<Candidate> {
        val matches = ArrayList<Candidate>()
        for ((kind, phrases) in PHRASES) {
            for (phrase in phrases) {
                val index = normalized.indexOf(phrase)
                if (index >= 0) {
                    matches += Candidate(kind = kind, index = index, length = phrase.length)
                }
            }
        }
        for (prefix in NAME_PREFIXES) {
            var from = 0
            while (true) {
                val index = normalized.indexOf(prefix, from)
                if (index < 0) break
                val target = trimTarget(normalized.substring(index + prefix.length))
                if (target.isNotEmpty()) {
                    val direction = when {
                        target in PREV_TARGETS -> SpaceWorkKind.SWITCH_PREV
                        target in NEXT_TARGETS -> SpaceWorkKind.SWITCH_NEXT
                        else -> null
                    }
                    if (direction != null) {
                        matches += Candidate(
                            kind = direction,
                            index = index,
                            length = prefix.length + target.length,
                        )
                    } else if (prefix == "打开素材" || !looksLikeProjectOpenSwitch(prefix, target)) {
                        matches += Candidate(
                            kind = SpaceWorkKind.SWITCH_BY_NAME,
                            index = index,
                            length = prefix.length,
                            targetName = target,
                        )
                    }
                }
                from = index + prefix.length
            }
        }
        return matches
    }

    private fun looksLikeProjectOpenSwitch(prefix: String, target: String): Boolean {
        if (prefix != "切换到" && prefix != "切到") return false
        return target.startsWith("项目") && target.length > 2
    }

    // --- 全局指令 ----------------------------------------------------------------------

    private fun collectGlobalCandidates(normalized: String, context: SpaceRouterContext): List<Candidate> {
        val list = ArrayList<Candidate>()

        earliestIndex(normalized, EXIT_PHRASES)?.let { (idx, phrase) ->
            list += Candidate(SpaceWorkKind.EXIT_SPACE, idx, phrase.length, global = true)
        }
        earliestIndex(normalized, SETTINGS_PHRASES)?.let { (idx, phrase) ->
            list += Candidate(SpaceWorkKind.OPEN_SETTINGS, idx, phrase.length, global = true)
        }
        earliestIndex(normalized, PROCESSING_PHRASES)?.let { (idx, phrase) ->
            list += Candidate(SpaceWorkKind.PROJECT_PROCESSING_COUNT, idx, phrase.length, global = true)
        }
        earliestIndex(normalized, LIST_PHRASES)?.let { (idx, phrase) ->
            list += Candidate(SpaceWorkKind.LIST_PROJECTS, idx, phrase.length, global = true)
        }
        findCreateCandidate(normalized)?.let { list += it }
        findDeleteCandidate(normalized)?.let { list += it }
        findRenameCandidate(normalized, context)?.let { list += it }
        list += findOpenProjectCandidates(normalized, context)
        return list
    }

    private fun findCreateCandidate(normalized: String): Candidate? {
        val verbHit = earliestIndex(normalized, listOf("新建", "创建")) ?: return null
        val verbIdx = verbHit.first
        val projectIdx = normalized.indexOf("项目", verbIdx + 2)
        if (projectIdx < 0) return null
        val middle = cleanCreateSegment(normalized.substring(verbIdx + 2, projectIdx))
        var tailRaw = normalized.substring(projectIdx + 2)
        for (conj in CREATE_CONJUNCTIONS) {
            val cut = tailRaw.indexOf(conj)
            if (cut >= 0) tailRaw = tailRaw.substring(0, cut)
        }
        val tail = cleanNameToken(tailRaw)
        val name = middle.ifEmpty { tail }
        val length = (projectIdx + 2 - verbIdx) + normalized.substring(projectIdx + 2).length
        return Candidate(
            kind = SpaceWorkKind.CREATE_PROJECT,
            index = verbIdx,
            length = length.coerceAtLeast(projectIdx + 2 - verbIdx),
            newName = name.ifEmpty { null },
            global = true,
        )
    }

    private fun cleanCreateSegment(raw: String): String {
        var s = trimTarget(raw)
        var changed = true
        while (changed) {
            changed = false
            for (p in listOf("一个", "个", "新的", "新")) {
                if (s.startsWith(p)) {
                    s = trimTarget(s.removePrefix(p))
                    changed = true
                    break
                }
            }
            if (changed) continue
            val stripped = stripLeadingConnectors(s)
            if (stripped != s) {
                s = stripped
                changed = true
                continue
            }
            if (s.endsWith("的")) {
                s = trimTarget(s.dropLast(1))
                changed = true
            }
        }
        return s
    }

    private fun findDeleteCandidate(normalized: String): Candidate? {
        val baIdx = normalized.indexOf("把项目")
        if (baIdx >= 0) {
            val afterBa = baIdx + 3
            val act = earliestIndex(normalized.substring(afterBa), DELETE_ACTIONS)
            if (act != null) {
                val oldRaw = normalized.substring(afterBa, afterBa + act.first)
                val query = cleanDeleteTarget(oldRaw)
                val length = afterBa + act.first + act.second.length - baIdx
                return Candidate(
                    SpaceWorkKind.DELETE_PROJECT, baIdx, length,
                    projectQuery = query, global = true,
                )
            }
        }
        earliestIndex(normalized, DELETE_PREFIXES)?.let { (idx, phrase) ->
            val tail = normalized.substring(idx + phrase.length)
            val query = cleanDeleteTarget(tail)
            return Candidate(
                SpaceWorkKind.DELETE_PROJECT, idx, phrase.length + tail.length,
                projectQuery = query, global = true,
            )
        }
        val actHit = earliestIndex(normalized, DELETE_ACTIONS)
        if (actHit != null) {
            val (actIdx, actWord) = actHit
            val afterAct = actIdx + actWord.length
            val pIdx = normalized.indexOf("项目", afterAct)
            if (pIdx > afterAct) {
                val rawName = normalized.substring(afterAct, pIdx)
                val query = cleanDeleteTarget(rawName)
                return Candidate(
                    SpaceWorkKind.DELETE_PROJECT, actIdx, pIdx + 2 - actIdx,
                    projectQuery = query, global = true,
                )
            }
            val pBefore = normalized.lastIndexOf("项目", actIdx)
            if (pBefore >= 0 && pBefore + 2 <= actIdx) {
                val rawName = normalized.substring(pBefore + 2, actIdx)
                val query = cleanDeleteTarget(rawName)
                return Candidate(
                    SpaceWorkKind.DELETE_PROJECT, pBefore, actIdx + actWord.length - pBefore,
                    projectQuery = query, global = true,
                )
            }
        }
        return null
    }

    private fun cleanDeleteTarget(raw: String): String? {
        if (raw.isEmpty()) return null
        var s = cleanNameToken(raw)
        if (s.startsWith("项目")) s = trimTarget(s.removePrefix("项目"))
        if (s.endsWith("项目")) s = trimTarget(s.dropLast(2))
        s = cleanNameToken(s)
        if (s.isEmpty()) return null
        if (s in CURRENT_REF_WORDS) return null
        return s
    }

    private fun findRenameCandidate(normalized: String, context: SpaceRouterContext): Candidate? {
        val verbHit = earliestIndex(normalized, RENAME_VERBS) ?: return null
        val verbIdx = verbHit.first
        val verb = verbHit.second
        val beforeVerb = normalized.substring(0, verbIdx)
        val afterVerb = normalized.substring(verbIdx + verb.length)
        val isCompound = verb.endsWith("为") || verb.endsWith("成") || verb.endsWith("叫")

        var newRaw: String
        var oldSegment: String
        if (isCompound) {
            oldSegment = beforeVerb
            newRaw = afterVerb
        } else {
            val sep = earliestIndex(afterVerb, listOf("为", "成", "叫"))
            if (sep != null) {
                oldSegment = beforeVerb + afterVerb.substring(0, sep.first)
                newRaw = afterVerb.substring(sep.first + sep.second.length)
            } else if (afterVerb.startsWith("项目")) {
                oldSegment = beforeVerb + afterVerb
                newRaw = ""
            } else {
                oldSegment = beforeVerb
                newRaw = afterVerb
            }
        }
        val hasProjectWord = normalized.contains("项目")
        val hasLeadingBa = beforeVerb.startsWith("把") || beforeVerb.startsWith("将") ||
            normalized.startsWith("把") || normalized.startsWith("将")
        val mentionedBefore = SpaceProjectResolver.matchMentioned(
            SpaceIntentRouter.normalize(oldSegment), context.projects,
        ) !is SpaceMentionResult.None
        if (!hasProjectWord && !hasLeadingBa && !mentionedBefore) return null

        val oldQuery = cleanOldProject(oldSegment)
        for (conj in CREATE_CONJUNCTIONS) {
            val cut = newRaw.indexOf(conj)
            if (cut > 0) newRaw = newRaw.substring(0, cut)
        }
        val newName = cleanNameToken(newRaw).ifEmpty { null }
        val index = if (hasLeadingBa) 0 else verbIdx
        val length = (verbIdx + verb.length + newRaw.length - index).coerceAtLeast(verb.length)
        return Candidate(
            kind = SpaceWorkKind.RENAME_PROJECT,
            index = index,
            length = length,
            projectQuery = oldQuery,
            newName = newName,
            global = true,
        )
    }

    private fun cleanOldProject(raw: String): String? {
        var s = raw
        for (prefix in listOf("把", "将")) {
            if (s.startsWith(prefix)) s = s.removePrefix(prefix)
        }
        val lastProject = s.lastIndexOf("项目")
        if (lastProject >= 0) s = s.substring(lastProject + 2)
        s = cleanNameToken(s)
        if (s.isEmpty()) return null
        if (s in CURRENT_REF_WORDS) return null
        return s
    }

    private fun findOpenProjectCandidates(normalized: String, context: SpaceRouterContext): List<Candidate> {
        val result = ArrayList<Candidate>()
        earliestIndex(normalized, OPEN_PROJECT_PREFIXES)?.let { (idx, prefix) ->
            val tail = normalized.substring(idx + prefix.length)
            val skip = tail.contains("编辑") ||
                tail.contains("剪辑工作台") ||
                tail.startsWith("列表") ||
                tail.startsWith("全部") ||
                tail.startsWith("所有") ||
                (prefix == "打开项目" && (tail.isEmpty() || startsWithClauseBreaker(tail)))
            if (!skip) {
                val target = cleanOpenTarget(tail)
                if (prefix == "打开项目") {
                    if (target.isNotEmpty()) {
                        result += Candidate(
                            SpaceWorkKind.OPEN_PROJECT, idx, prefix.length + tail.length,
                            projectQuery = target, global = true,
                        )
                    }
                } else {
                    result += Candidate(
                        SpaceWorkKind.OPEN_PROJECT, idx, prefix.length + tail.length,
                        projectQuery = target.ifEmpty { null }, global = true,
                    )
                }
            }
        }
        for (prefix in listOf("切换到", "切到")) {
            var from = 0
            while (true) {
                val idx = normalized.indexOf(prefix, from)
                if (idx < 0) break
                val target = cleanNameToken(cutAtClause(normalized.substring(idx + prefix.length)))
                if (target.isNotEmpty() && target !in PREV_TARGETS && target !in NEXT_TARGETS &&
                    context.projects.isNotEmpty()
                ) {
                    val query = if (target.startsWith("项目") && target.length > 2) {
                        cleanNameToken(target.removePrefix("项目"))
                    } else {
                        target
                    }
                    val normalizedQuery = SpaceProjectResolver.normalizeName(query)
                    val exact = context.projects.filter {
                        SpaceProjectResolver.normalizeName(it.name) == normalizedQuery
                    }
                    if (normalizedQuery.isNotEmpty() && exact.isNotEmpty()) {
                        result += Candidate(
                            SpaceWorkKind.OPEN_PROJECT, idx, prefix.length + target.length,
                            projectQuery = query, global = true,
                        )
                    }
                }
                from = idx + prefix.length
            }
        }
        return result
    }

    private fun startsWithClauseBreaker(tail: String): Boolean {
        if (tail.isEmpty()) return true
        if (tail.first() in ",.!?;:") return true
        return tail.startsWith("然后") || tail.startsWith("接着") || tail.startsWith("并")
    }

    private fun cleanOpenTarget(raw: String): String {
        var s = cutAtClause(raw)
        s = trimTarget(s)
        if (s.startsWith("项目") && s.length > 2) s = trimTarget(s.removePrefix("项目"))
        return cleanNameToken(s)
    }

    // --- 最终判定 -----------------------------------------------------------------------

    private fun finalize(best: Candidate, normalized: String, context: SpaceRouterContext): SpaceVoiceIntent {
        if (best.global) {
            return when (best.kind) {
                SpaceWorkKind.CREATE_PROJECT -> finalizeCreate(best, context)
                SpaceWorkKind.OPEN_PROJECT -> finalizeOpenProject(best, context)
                SpaceWorkKind.DELETE_PROJECT -> finalizeDeleteProject(best, context)
                SpaceWorkKind.RENAME_PROJECT -> finalizeRenameProject(best, context)
                SpaceWorkKind.LIST_PROJECTS -> SpaceVoiceIntent.Work(SpaceWorkKind.LIST_PROJECTS, DESC_LIST_PROJECTS)
                SpaceWorkKind.PROJECT_PROCESSING_COUNT ->
                    SpaceVoiceIntent.Work(SpaceWorkKind.PROJECT_PROCESSING_COUNT, DESC_PROCESSING)
                SpaceWorkKind.OPEN_SETTINGS -> SpaceVoiceIntent.Work(SpaceWorkKind.OPEN_SETTINGS, DESC_OPEN_SETTINGS)
                SpaceWorkKind.EXIT_SPACE -> SpaceVoiceIntent.Work(SpaceWorkKind.EXIT_SPACE, DESC_EXIT)
                else -> SpaceVoiceIntent.Chat
            }
        }
        return finalizeInternal(best, normalized, context)
    }

    private fun finalizeCreate(best: Candidate, context: SpaceRouterContext): SpaceVoiceIntent {
        val name = best.newName
        if (name.isNullOrBlank()) {
            val draft = SpaceVoiceIntent.Work(SpaceWorkKind.CREATE_PROJECT, DESC_CREATE_PROJECT)
            return SpaceVoiceIntent.Clarify(
                question = SpaceProjectResolver.questionCreateName(),
                pendingWork = draft,
                needsNewName = true,
            )
        }
        return SpaceVoiceIntent.Work(
            kind = SpaceWorkKind.CREATE_PROJECT,
            description = describeWithProject(SpaceWorkKind.CREATE_PROJECT, newName = name),
            newName = name,
        )
    }

    private fun finalizeOpenProject(best: Candidate, context: SpaceRouterContext): SpaceVoiceIntent {
        val projects = context.projects
        if (projects.isEmpty()) {
            return SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        }
        val query = best.projectQuery
        if (query.isNullOrBlank()) {
            val draft = SpaceVoiceIntent.Work(SpaceWorkKind.OPEN_PROJECT, DESC_OPEN_PROJECT)
            return SpaceVoiceIntent.Clarify(
                question = SpaceProjectResolver.questionChooseProject(projects, "打开"),
                pendingWork = draft,
                needsProject = true,
            )
        }
        return when (val res = SpaceProjectResolver.resolveQuery(query, projects)) {
            is SpaceProjectResolution.Unique -> {
                val p = res.project
                SpaceVoiceIntent.Work(
                    kind = SpaceWorkKind.OPEN_PROJECT,
                    description = describeWithProject(SpaceWorkKind.OPEN_PROJECT, p.name),
                    projectId = p.id,
                    projectName = p.name,
                )
            }
            is SpaceProjectResolution.Ambiguous -> clarifyAmbiguous(
                SpaceWorkKind.OPEN_PROJECT, res.query, res.candidates, "打开",
            )
            is SpaceProjectResolution.NotFound -> clarifyNotFound(SpaceWorkKind.OPEN_PROJECT, res.query, projects)
            SpaceProjectResolution.NoProjects -> SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        }
    }

    private fun finalizeDeleteProject(best: Candidate, context: SpaceRouterContext): SpaceVoiceIntent {
        val projects = context.projects
        if (projects.isEmpty()) return SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        val query = best.projectQuery
        val resolution = if (!query.isNullOrBlank()) {
            SpaceProjectResolver.resolveQuery(query, projects)
        } else {
            SpaceProjectResolver.resolveCurrent(projects, context.openedProjectId)
        }
        return when (resolution) {
            is SpaceProjectResolution.Unique -> bindWork(SpaceWorkKind.DELETE_PROJECT, resolution.project)
            is SpaceProjectResolution.Ambiguous -> if (!query.isNullOrBlank()) {
                clarifyAmbiguous(SpaceWorkKind.DELETE_PROJECT, resolution.query.ifEmpty { query.orEmpty() }, resolution.candidates, "删除")
            } else {
                clarifyChoose(SpaceWorkKind.DELETE_PROJECT, projects, "删除")
            }
            is SpaceProjectResolution.NotFound ->
                clarifyNotFound(SpaceWorkKind.DELETE_PROJECT, resolution.query, projects)
            SpaceProjectResolution.NoProjects -> SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        }
    }

    private fun finalizeRenameProject(best: Candidate, context: SpaceRouterContext): SpaceVoiceIntent {
        val projects = context.projects
        if (projects.isEmpty()) return SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        val query = best.projectQuery
        val newName = best.newName
        val resolution = if (!query.isNullOrBlank()) {
            SpaceProjectResolver.resolveQuery(query, projects)
        } else {
            SpaceProjectResolver.resolveCurrent(projects, context.openedProjectId)
        }
        return when (resolution) {
            is SpaceProjectResolution.Unique -> {
                val p = resolution.project
                if (newName.isNullOrBlank()) {
                    val draft = SpaceVoiceIntent.Work(
                        kind = SpaceWorkKind.RENAME_PROJECT,
                        description = DESC_RENAME_PROJECT,
                        projectId = p.id,
                        projectName = p.name,
                    )
                    SpaceVoiceIntent.Clarify(
                        question = SpaceProjectResolver.questionRenameNewName(p.name),
                        pendingWork = draft,
                        needsNewName = true,
                    )
                } else {
                    bindWork(SpaceWorkKind.RENAME_PROJECT, p, newName = newName)
                }
            }
            is SpaceProjectResolution.Ambiguous -> {
                val draft = SpaceVoiceIntent.Work(
                    kind = SpaceWorkKind.RENAME_PROJECT,
                    description = DESC_RENAME_PROJECT,
                    newName = newName,
                )
                val question = if (!query.isNullOrBlank()) {
                    SpaceProjectResolver.questionAmbiguous(resolution.query.ifEmpty { query.orEmpty() }, resolution.candidates)
                } else {
                    SpaceProjectResolver.questionChooseProject(projects, "重命名")
                }
                SpaceVoiceIntent.Clarify(
                    question = question,
                    pendingWork = draft,
                    needsProject = true,
                    needsNewName = newName.isNullOrBlank(),
                )
            }
            is SpaceProjectResolution.NotFound -> {
                val draft = SpaceVoiceIntent.Work(
                    kind = SpaceWorkKind.RENAME_PROJECT,
                    description = DESC_RENAME_PROJECT,
                    newName = newName,
                )
                SpaceVoiceIntent.Clarify(
                    question = SpaceProjectResolver.questionNotFound(resolution.query, projects),
                    pendingWork = draft,
                    needsProject = true,
                    needsNewName = newName.isNullOrBlank(),
                )
            }
            SpaceProjectResolution.NoProjects -> SpaceVoiceIntent.Clarify(question = SpaceProjectResolver.questionNoProjects())
        }
    }

    private fun finalizeInternal(best: Candidate, normalized: String, context: SpaceRouterContext): SpaceVoiceIntent {
        val kind = best.kind
        val projects = context.projects
        if (projects.isEmpty()) return legacyInternalWork(kind, best.targetName)

        val needsProject = kind == SpaceWorkKind.START_AUTO_CUT ||
            kind == SpaceWorkKind.EXPORT ||
            kind == SpaceWorkKind.OPEN_PROJECT_EDIT
        val supportsExplicitProject = needsProject ||
            kind == SpaceWorkKind.START_ANALYSIS ||
            kind == SpaceWorkKind.SWITCH_PREV ||
            kind == SpaceWorkKind.SWITCH_NEXT

        if (supportsExplicitProject) {
            val scanText = if (kind == SpaceWorkKind.SWITCH_BY_NAME && !best.targetName.isNullOrBlank()) {
                normalized.replace(best.targetName, "")
            } else {
                normalized
            }
            when (val mention = SpaceProjectResolver.matchMentioned(scanText, projects)) {
                is SpaceMentionResult.Unique -> return bindInternal(kind, mention.project, best.targetName)
                is SpaceMentionResult.Ambiguous -> return clarifyInternalAmbiguous(
                    kind, mention.matchedName, mention.candidates, best.targetName,
                )
                SpaceMentionResult.None -> Unit
            }
            if (kind != SpaceWorkKind.SWITCH_BY_NAME) {
                val query = extractProjectQuery(normalized)
                if (!query.isNullOrBlank()) {
                    when (val res = SpaceProjectResolver.resolveQuery(query, projects)) {
                        is SpaceProjectResolution.Unique -> return bindInternal(kind, res.project, best.targetName)
                        is SpaceProjectResolution.Ambiguous -> return clarifyInternalAmbiguous(
                            kind, res.query.ifEmpty { query }, res.candidates, best.targetName,
                        )
                        is SpaceProjectResolution.NotFound -> {
                            val draft = draftInternal(kind, best.targetName)
                            return SpaceVoiceIntent.Clarify(
                                question = SpaceProjectResolver.questionNotFound(res.query, projects),
                                pendingWork = draft,
                                needsProject = true,
                            )
                        }
                        SpaceProjectResolution.NoProjects -> Unit
                    }
                }
            }
        }

        if (needsProject) {
            return when (val current = SpaceProjectResolver.resolveCurrent(projects, context.openedProjectId)) {
                is SpaceProjectResolution.Unique -> SpaceVoiceIntent.Work(
                    kind = kind,
                    description = legacyDescription(kind, best.targetName),
                    targetName = best.targetName,
                    projectId = current.project.id,
                    projectName = current.project.name,
                )
                is SpaceProjectResolution.Ambiguous -> clarifyChoose(kind, projects, purposeFor(kind))
                is SpaceProjectResolution.NotFound -> legacyInternalWork(kind, best.targetName)
                SpaceProjectResolution.NoProjects -> legacyInternalWork(kind, best.targetName)
            }
        }
        return legacyInternalWork(kind, best.targetName)
    }

    private fun legacyInternalWork(kind: SpaceWorkKind, targetName: String?): SpaceVoiceIntent.Work =
        SpaceVoiceIntent.Work(
            kind = kind,
            description = legacyDescription(kind, targetName),
            targetName = targetName,
        )

    private fun legacyDescription(kind: SpaceWorkKind, targetName: String?): String = when (kind) {
        SpaceWorkKind.START_ANALYSIS -> DESC_START_ANALYSIS
        SpaceWorkKind.START_AUTO_CUT -> DESC_START_AUTO_CUT
        SpaceWorkKind.EXPORT -> DESC_EXPORT
        SpaceWorkKind.OPEN_PROJECT_EDIT -> DESC_OPEN_PROJECT_EDIT
        SpaceWorkKind.SWITCH_PREV -> DESC_SWITCH_PREV
        SpaceWorkKind.SWITCH_NEXT -> DESC_SWITCH_NEXT
        SpaceWorkKind.SWITCH_BY_NAME -> "切换到素材「" + targetName.orEmpty() + "」"
        else -> describeWithProject(kind)
    }

    private fun bindInternal(kind: SpaceWorkKind, project: SpaceProjectRef, targetName: String?): SpaceVoiceIntent.Work =
        SpaceVoiceIntent.Work(
            kind = kind,
            description = describeWithProject(kind, project.name, targetName),
            targetName = targetName,
            projectId = project.id,
            projectName = project.name,
        )

    private fun bindWork(
        kind: SpaceWorkKind,
        project: SpaceProjectRef,
        targetName: String? = null,
        newName: String? = null,
    ): SpaceVoiceIntent.Work = SpaceVoiceIntent.Work(
        kind = kind,
        description = describeWithProject(kind, project.name, targetName, newName),
        targetName = targetName,
        projectId = project.id,
        projectName = project.name,
        newName = newName,
    )

    private fun draftInternal(kind: SpaceWorkKind, targetName: String?): SpaceVoiceIntent.Work =
        SpaceVoiceIntent.Work(
            kind = kind,
            description = legacyDescription(kind, targetName),
            targetName = targetName,
        )

    private fun clarifyAmbiguous(
        kind: SpaceWorkKind,
        query: String,
        candidates: List<SpaceProjectRef>,
        purpose: String,
    ): SpaceVoiceIntent.Clarify = SpaceVoiceIntent.Clarify(
        question = SpaceProjectResolver.questionAmbiguous(query, candidates),
        pendingWork = SpaceVoiceIntent.Work(kind, describeWithProject(kind)),
        needsProject = true,
    )

    private fun clarifyNotFound(
        kind: SpaceWorkKind,
        query: String,
        projects: List<SpaceProjectRef>,
    ): SpaceVoiceIntent.Clarify = SpaceVoiceIntent.Clarify(
        question = SpaceProjectResolver.questionNotFound(query, projects),
        pendingWork = SpaceVoiceIntent.Work(kind, describeWithProject(kind)),
        needsProject = true,
    )

    private fun clarifyChoose(
        kind: SpaceWorkKind,
        projects: List<SpaceProjectRef>,
        purpose: String,
    ): SpaceVoiceIntent.Clarify = SpaceVoiceIntent.Clarify(
        question = SpaceProjectResolver.questionChooseProject(projects, purpose),
        pendingWork = draftInternalOrGlobal(kind),
        needsProject = true,
    )

    private fun draftInternalOrGlobal(kind: SpaceWorkKind): SpaceVoiceIntent.Work =
        SpaceVoiceIntent.Work(kind, describeWithProject(kind))

    private fun clarifyInternalAmbiguous(
        kind: SpaceWorkKind,
        query: String,
        candidates: List<SpaceProjectRef>,
        targetName: String?,
    ): SpaceVoiceIntent.Clarify = SpaceVoiceIntent.Clarify(
        question = SpaceProjectResolver.questionAmbiguous(query, candidates),
        pendingWork = SpaceVoiceIntent.Work(
            kind = kind,
            description = legacyDescription(kind, targetName),
            targetName = targetName,
        ),
        needsProject = true,
    )

    private fun extractProjectQuery(normalized: String): String? {
        var from = 0
        while (true) {
            val idx = normalized.indexOf("项目", from)
            if (idx < 0) return null
            var tail = normalized.substring(idx + 2)
            if (tail.isNotEmpty()) {
                val cutIdx = tail.indexOfFirst {
                    it == '的' || it == ',' || it == '.' || it == '!' || it == '?' || it == ';' || it == ':'
                }
                if (cutIdx >= 0) tail = tail.substring(0, cutIdx)
                for (suffix in listOf("剪辑工作台", "编辑页", "编辑")) {
                    val i = tail.indexOf(suffix)
                    if (i >= 0) tail = tail.substring(0, i)
                }
                var q = trimTarget(tail)
                if (q.startsWith("叫") || q.startsWith("名为")) q = cleanNameToken(q)
                q = cleanNameToken(q)
                if (q.isNotEmpty() && q != "列表" && q != "全部" && q != "所有" && q != "编辑") return q
            }
            from = idx + 2
        }
    }

    private fun purposeFor(kind: SpaceWorkKind): String = when (kind) {
        SpaceWorkKind.START_ANALYSIS -> "分析"
        SpaceWorkKind.START_AUTO_CUT -> "自动剪辑"
        SpaceWorkKind.EXPORT -> "导出"
        SpaceWorkKind.OPEN_PROJECT_EDIT -> "打开编辑"
        SpaceWorkKind.OPEN_PROJECT -> "打开"
        SpaceWorkKind.DELETE_PROJECT -> "删除"
        SpaceWorkKind.RENAME_PROJECT -> "重命名"
        else -> "操作"
    }
}
