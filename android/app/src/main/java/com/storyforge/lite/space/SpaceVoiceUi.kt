package com.storyforge.lite.space

/** 光球状态：待机呼吸 / 聆听 / 思考 / 说话随音量起伏 / 确认卡 / 关闭 / 出错。 */
enum class SpaceOrbMode {
    OFF,
    IDLE,
    LISTENING,
    THINKING,
    SPEAKING,
    CONFIRM,
    ERROR,
}

/** 视野下方字幕的一行（AI 说的话与识别到的用户话都显示）。 */
data class SpaceSubtitleLine(
    val id: Long,
    val speaker: String,
    val text: String,
)

/** 空间语音 UI 快照：由主线程写入，GL 线程读取绘制。 */
data class SpaceVoiceUi(
    val enabled: Boolean = false,
    val toggleLabel: String = "语音不可用",
    val toggleWarning: Boolean = true,
    val orbMode: SpaceOrbMode = SpaceOrbMode.OFF,
    val amplitude: Float = 0f,
    val subtitleVersion: Long = 0L,
    val subtitleLines: List<SpaceSubtitleLine> = emptyList(),
)

/** 干活前确认卡：显示识别到的话与 AI 理解要做的事。 */
data class SpaceConfirmRequest(
    val id: String,
    val userText: String,
    val actionText: String,
)
