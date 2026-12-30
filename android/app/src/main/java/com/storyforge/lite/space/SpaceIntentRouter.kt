package com.storyforge.lite.space

enum class SpaceWorkKind {
    START_ANALYSIS,
    START_AUTO_CUT,
    EXPORT,
    SWITCH_NEXT,
    SWITCH_PREV,
    SWITCH_BY_NAME,
    OPEN_PROJECT_EDIT,
}

sealed class SpaceVoiceIntent {
    object Chat : SpaceVoiceIntent()
    data class Work(
        val kind: SpaceWorkKind,
        val description: String,
        val targetName: String? = null,
    ) : SpaceVoiceIntent()
}

object SpaceIntentRouter {
    private const val DESC_START_ANALYSIS = "开始分析当前打开的素材"
    private const val DESC_START_AUTO_CUT = "开始自动剪辑当前项目"
    private const val DESC_EXPORT = "导出当前项目的成片"
    private const val DESC_OPEN_PROJECT_EDIT = "打开当前项目的编辑页"
    private const val DESC_SWITCH_PREV = "切换到上一个素材"
    private const val DESC_SWITCH_NEXT = "切换到下一个素材"

    private val NEGATIONS = listOf("不要", "别", "不用", "取消", "算了", "暂停", "停止")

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
            "打开项目",
            "打开编辑",
            "进入编辑",
            "去编辑",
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

    fun classify(text: String): SpaceVoiceIntent {
        val normalized = normalize(text)
        if (normalized.isEmpty()) return SpaceVoiceIntent.Chat
        if (NEGATIONS.any { normalized.contains(it) }) return SpaceVoiceIntent.Chat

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
                    } else {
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

        val best = matches.minWithOrNull(
            compareBy<Candidate> { it.index }.thenByDescending { it.length },
        ) ?: return SpaceVoiceIntent.Chat

        return when (best.kind) {
            SpaceWorkKind.START_ANALYSIS -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.START_ANALYSIS,
                description = DESC_START_ANALYSIS,
            )
            SpaceWorkKind.START_AUTO_CUT -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.START_AUTO_CUT,
                description = DESC_START_AUTO_CUT,
            )
            SpaceWorkKind.EXPORT -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.EXPORT,
                description = DESC_EXPORT,
            )
            SpaceWorkKind.OPEN_PROJECT_EDIT -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.OPEN_PROJECT_EDIT,
                description = DESC_OPEN_PROJECT_EDIT,
            )
            SpaceWorkKind.SWITCH_PREV -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.SWITCH_PREV,
                description = DESC_SWITCH_PREV,
            )
            SpaceWorkKind.SWITCH_NEXT -> SpaceVoiceIntent.Work(
                kind = SpaceWorkKind.SWITCH_NEXT,
                description = DESC_SWITCH_NEXT,
            )
            SpaceWorkKind.SWITCH_BY_NAME -> {
                val target = best.targetName ?: return SpaceVoiceIntent.Chat
                SpaceVoiceIntent.Work(
                    kind = SpaceWorkKind.SWITCH_BY_NAME,
                    description = "切换到素材「" + target + "」",
                    targetName = target,
                )
            }
        }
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

    private data class Candidate(
        val kind: SpaceWorkKind,
        val index: Int,
        val length: Int,
        val targetName: String? = null,
    )
}
