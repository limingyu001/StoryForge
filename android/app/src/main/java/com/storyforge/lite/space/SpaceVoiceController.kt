package com.storyforge.lite.space

import android.content.Context
import android.os.Handler
import android.util.Log
import com.storyforge.lite.AppContainer
import com.storyforge.lite.agent.AgentConflictException
import com.storyforge.lite.analysis.ModelNotConfiguredException
import com.storyforge.lite.data.MediaRecord
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.render.RenderConflictException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import java.util.concurrent.Executors

/**
 * P22 空间 AI 语音控制器（主线程状态机 + 单线程后台执行 ASR / 导演对话 / 干活动作 / TTS 合成）：
 * - 常听：Silero VAD 分段后只把单句 WAV 交给现有 MiMo ASR；视频播放/确认卡/处理中暂停拾音，
 *   AI 说话时低灵敏度打断模式可被用户开口打断；
 * - 闲聊直接发给现有导演 Agent（附当前项目/素材/分析摘要上下文），回答走现有 MiMo TTS + 字幕；
 * - 干活先弹确认卡（识别到的话 + 理解要做的事），确认后复用现有分析/自动剪辑/导出/切换素材/打开编辑；
 * - 无麦克风权限降级按钮并明说；缺模型 Key 明确提示去设置，不崩溃不假装。
 */
class SpaceVoiceController(
    private val context: Context,
    private val container: AppContainer,
    private val mainHandler: Handler,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onVoiceUi(ui: SpaceVoiceUi)
        fun onShowConfirm(request: SpaceConfirmRequest)
        fun onCancelConfirm()
        fun onToast(message: String)
        fun onOpenSettings()
        fun onRequestMicPermission()
        fun onDuckVideo(duck: Boolean)
        fun onOpenProjectEdit(projectId: String)
        /** 切换素材（next=true 下一个 / false 上一个 / null 按名称），可选限定项目，返回结果提示。 */
        fun switchMedia(next: Boolean?, targetName: String?, projectId: String?): String
        /** 打开/切换到指定项目的舞台（由 Activity 操作渲染层），返回结果提示。 */
        fun openProject(projectId: String, projectName: String): String
        /** 新建/删除/重命名成功后重新加载素材墙与刷新状态板。 */
        fun onReloadSpace()
        /** 退出空间。 */
        fun onExitSpace()
    }

    private val executor = Executors.newSingleThreadExecutor()
    private val tts = SpaceTtsPlayer(context)
    private val stateReader = SpaceStateReader()
    private val json = Json { ignoreUnknownKeys = true; isLenient = true }

    private var engine: SpaceVoiceEngine? = null
    private var released = false
    private var visible = false
    private var paused = true

    private var micGranted = false
    private var micCanAskAgain = true
    private var enabled = true
    private var asrConfigured = false
    private var ttsConfigured = false
    private var directorConfigured = false

    private var orbMode = SpaceOrbMode.OFF
    private var amplitude = 0f
    private val lines = ArrayList<SpaceSubtitleLine>()
    private var lineSeq = 0L
    private var subtitleVersion = 0L
    private var lastUi: SpaceVoiceUi? = null

    private var currentMedia: SpaceMedia? = null
    private var videoPlaying = false

    private var processing = false
    private var chatBusy = false
    private var synthBusy = false
    private var workBusy = false
    private var speaking = false
    private var bargeInListening = false
    private var appliedEngineMode: Mode? = null
    private var bargeInInterrupt = false
    private var speakingGeneration = 0
    private var sessionGeneration = 0

    private var activeWork: SpaceVoiceIntent.Work? = null
    private var activeConfirmRequest: SpaceConfirmRequest? = null
    private var confirmSeq = 0L
    private var pendingClarification: PendingCommand? = null

    private var promptedMicDenied = false
    private var promptedKeyMissing = false

    fun setCurrentMedia(media: SpaceMedia?) {
        currentMedia = media
    }

    /** 进入空间/回到前台：传入当前麦克风权限状态即开始工作。 */
    fun activate(micGranted: Boolean, canAskAgain: Boolean) {
        if (released) return
        visible = true
        paused = false
        this.micGranted = micGranted
        this.micCanAskAgain = canAskAgain
        refreshKeys()
        if (!micGranted) {
            if (!promptedMicDenied) {
                promptedMicDenied = true
                addLine("提示", "未授权麦克风，已降级为按钮操作；可点「语音不可用」牌重新授权或到系统设置开启。", 8000)
            }
        } else {
            promptedMicDenied = false
            if (!asrConfigured || !ttsConfigured) {
                if (!promptedKeyMissing) {
                    promptedKeyMissing = true
                    addLine("提示", missingVoiceKeyText(), 9000)
                }
            } else {
                promptedKeyMissing = false
            }
        }
        applyAudioPolicy()
    }

    fun updateMicPermission(granted: Boolean, canAskAgain: Boolean) {
        if (released) return
        micGranted = granted
        micCanAskAgain = canAskAgain
        refreshKeys()
        if (granted) {
            promptedMicDenied = false
            if (!asrConfigured || !ttsConfigured) {
                if (!promptedKeyMissing) {
                    promptedKeyMissing = true
                    addLine("提示", missingVoiceKeyText(), 9000)
                }
            } else {
                promptedKeyMissing = false
                if (visible && !paused) addLine("提示", "麦克风已授权，语音常听已开启。", 4500)
            }
        } else {
            promptedMicDenied = true
            addLine("提示", if (canAskAgain) "未授权麦克风，已降级为按钮操作。" else "麦克风权限被拒绝，已降级为按钮操作；可到系统设置开启。", 7000)
            stopSpeakingInternal()
        }
        applyAudioPolicy()
    }

    /** 切后台/暂停：停止拾音与播报，取消确认卡，保留用户语音开关偏好。 */
    fun deactivate() {
        if (released) return
        visible = false
        paused = true
        sessionGeneration++
        speakingGeneration++
        if (activeConfirmRequest != null) {
            activeConfirmRequest = null
            activeWork = null
            callbacks.onCancelConfirm()
        }
        pendingClarification = null
        stopSpeakingInternal()
        processing = false
        chatBusy = false
        synthBusy = false
        workBusy = false
        bargeInListening = false
        orbMode = SpaceOrbMode.IDLE
        applyAudioPolicy()
    }

    fun release() {
        if (released) return
        released = true
        visible = false
        paused = true
        sessionGeneration++
        speakingGeneration++
        if (activeConfirmRequest != null) {
            activeConfirmRequest = null
            activeWork = null
            callbacks.onCancelConfirm()
        }
        pendingClarification = null
        stopSpeakingInternal()
        tts.release()
        runCatching { engine?.stop() }
        engine = null
        executor.shutdownNow()
    }

    fun onVideoPlayingChanged(playing: Boolean) {
        if (released || videoPlaying == playing) return
        videoPlaying = playing
        Log.d(TAG, "videoPlaying=" + playing)
        applyAudioPolicy()
    }

    fun onVoiceToggleRequested() {
        if (released) return
        refreshKeys()
        if (!micGranted) {
            addLine("提示", "需要麦克风权限才能语音操作；当前可使用空间按钮牌。", 5000)
            callbacks.onRequestMicPermission()
            return
        }
        if (!asrConfigured || !ttsConfigured) {
            addLine("提示", missingVoiceKeyText(), 7000)
            callbacks.onOpenSettings()
            return
        }
        if (enabled) {
            enabled = false
            sessionGeneration++
            if (activeConfirmRequest != null) {
                activeConfirmRequest = null
                activeWork = null
                callbacks.onCancelConfirm()
            }
            pendingClarification = null
            stopSpeakingInternal()
            processing = false
            chatBusy = false
            synthBusy = false
            workBusy = false
            bargeInListening = false
            addLine("提示", "语音已关闭，点语音牌可重新开启。", 4500)
        } else {
            enabled = true
            addLine("提示", "语音常听已开启。", 4000)
        }
        applyAudioPolicy()
    }

    fun onConfirmResult(id: String, confirmed: Boolean) {
        if (released) return
        val request = activeConfirmRequest
        if (request == null || request.id != id) {
            Log.d(TAG, "confirm result ignored id=" + id + " confirmed=" + confirmed)
            return
        }
        val work = activeWork
        activeConfirmRequest = null
        activeWork = null
        if (!confirmed || work == null) {
            Log.d(TAG, "confirm cancelled by user id=" + id)
            addLine("提示", "已取消：" + (work?.description ?: request.actionText), 5000)
            resumeListening()
            return
        }
        Log.d(TAG, "confirm accepted id=" + id + " kind=" + work.kind)
        executeWork(work)
    }

    // --- ASR / 意图 -----------------------------------------------------------

    private fun handleUtterance(samples: FloatArray) {
        if (released || !enabled || !visible || paused) return
        if (processing || chatBusy || synthBusy || speaking || activeConfirmRequest != null) return
        processing = true
        orbMode = SpaceOrbMode.THINKING
        amplitude = 0f
        applyAudioPolicy()
        val gen = sessionGeneration
        val openedProjectId = currentMedia?.projectId
        Log.d(TAG, "utterance samples=" + samples.size + " durationMs=" + samples.size * 1000L / 16000L)
        executor.execute {
            val outcome = runCatching {
                if (!isPurposeConfigured("asr")) throw ModelNotConfiguredException("语音识别")
                val wav = SpaceVoiceWav.encodePcm16(samples, 16000)
                val params = container.settings.getParams("asr")
                val language = (params["language"] as? JsonPrimitive)?.contentOrNull?.trim().orEmpty().ifEmpty { "auto" }
                container.cloudModels.transcribe(wav, language, "audio/wav").trim()
            }
            val projects = if (outcome.isSuccess) {
                runCatching {
                    container.projects.listProjects().map { SpaceProjectRef(it.project.id, it.project.name) }
                }.getOrDefault(emptyList())
            } else {
                emptyList()
            }
            mainHandler.post {
                if (released || gen != sessionGeneration || paused || !visible) return@post
                outcome.fold(
                    { text ->
                        if (text.isEmpty()) {
                            processing = false
                            addLine("提示", "没听清，请再说一次。", 4000)
                            resumeListening()
                        } else {
                            Log.d(TAG, "asr ok chars=" + text.length)
                            addLine("你", text, 5500)
                            val pending = pendingClarification
                            if (pending != null) {
                                handlePendingAnswer(text, pending, projects, gen)
                            } else {
                                val intent = SpaceIntentRouter.classify(
                                    text,
                                    SpaceRouterContext(projects = projects, openedProjectId = openedProjectId),
                                )
                                when (intent) {
                                    is SpaceVoiceIntent.Work -> proceedWithWork(text, intent, gen)
                                    is SpaceVoiceIntent.Clarify -> {
                                        processing = false
                                        pendingClarification = intent.pendingWork?.let { work ->
                                            PendingCommand(
                                                userText = text,
                                                kind = work.kind,
                                                targetName = work.targetName,
                                                projectId = work.projectId,
                                                projectName = work.projectName,
                                                newName = work.newName,
                                                needsProject = intent.needsProject,
                                                needsNewName = intent.needsNewName,
                                            )
                                        }
                                        Log.d(TAG, "clarify pending=" + (pendingClarification != null) + " q=" + intent.question)
                                        askClarification(intent.question, gen)
                                    }
                                    SpaceVoiceIntent.Chat -> {
                                        processing = false
                                        pendingClarification = null
                                        startChat(text, gen)
                                    }
                                }
                            }
                        }
                    },
                    { error ->
                        processing = false
                        refreshKeys()
                        val message = when (error) {
                            is ModelNotConfiguredException -> missingVoiceKeyText()
                            else -> "语音识别失败：" + (error.message ?: error.javaClass.simpleName).take(160)
                        }
                        addLine("提示", message, 6500)
                        resumeListening()
                    },
                )
            }
        }
    }

    private fun proceedWithWork(userText: String, work: SpaceVoiceIntent.Work, gen: Int) {
        processing = false
        pendingClarification = null
        if (SpaceIntentRouter.isReadOnly(work.kind)) {
            startReadOnlyQuery(work, gen)
        } else {
            openConfirm(userText, work)
        }
    }

    private fun askClarification(question: String, gen: Int) {
        addLine("AI", question, 9000)
        refreshKeys()
        if (ttsConfigured) {
            speakAnswer(question, gen)
        } else {
            resumeListening()
        }
    }

    private fun handlePendingAnswer(
        text: String,
        pending: PendingCommand,
        projects: List<SpaceProjectRef>,
        gen: Int,
    ) {
        if (SpaceIntentRouter.isPendingCancel(text)) {
            pendingClarification = null
            processing = false
            addLine("提示", "已取消刚才的操作。", 4500)
            resumeListening()
            return
        }
        var current = pending
        if (current.needsProject) {
            when (val resolution = SpaceProjectResolver.resolveAnswer(text, projects)) {
                is SpaceProjectResolution.Unique -> {
                    current = current.copy(
                        projectId = resolution.project.id,
                        projectName = resolution.project.name,
                        needsProject = false,
                    )
                }
                is SpaceProjectResolution.Ambiguous -> {
                    pendingClarification = current
                    processing = false
                    askClarification(
                        SpaceProjectResolver.questionAmbiguous(resolution.query.ifBlank { text }, resolution.candidates),
                        gen,
                    )
                    return
                }
                is SpaceProjectResolution.NotFound -> {
                    pendingClarification = current
                    processing = false
                    askClarification(SpaceProjectResolver.questionNotFound(resolution.query, projects), gen)
                    return
                }
                SpaceProjectResolution.NoProjects -> {
                    pendingClarification = null
                    processing = false
                    askClarification(SpaceProjectResolver.questionNoProjects(), gen)
                    return
                }
            }
        }
        if (current.needsNewName) {
            val newName = SpaceIntentRouter.cleanProjectNameInput(text)
            if (newName.isEmpty()) {
                pendingClarification = current
                processing = false
                val question = if (current.kind == SpaceWorkKind.CREATE_PROJECT) {
                    SpaceProjectResolver.questionCreateName()
                } else {
                    SpaceProjectResolver.questionRenameNewName(current.projectName)
                }
                askClarification(question, gen)
                return
            }
            current = current.copy(newName = newName, needsNewName = false)
        }
        pendingClarification = null
        val description = SpaceIntentRouter.describeWithProject(
            current.kind, current.projectName, current.targetName, current.newName,
        )
        val work = SpaceVoiceIntent.Work(
            kind = current.kind,
            description = description,
            targetName = current.targetName,
            projectId = current.projectId,
            projectName = current.projectName,
            newName = current.newName,
        )
        Log.d(TAG, "pending resolved kind=" + work.kind + " project=" + current.projectName)
        proceedWithWork(current.userText, work, gen)
    }

    private fun openConfirm(userText: String, work: SpaceVoiceIntent.Work) {
        val id = "confirm_" + (++confirmSeq)
        val request = SpaceConfirmRequest(id, userText, work.description)
        activeConfirmRequest = request
        activeWork = work
        orbMode = SpaceOrbMode.CONFIRM
        amplitude = 0f
        applyAudioPolicy()
        Log.d(TAG, "confirm open id=" + id + " kind=" + work.kind)
        callbacks.onShowConfirm(request)
    }

    private fun startChat(text: String, gen: Int) {
        refreshKeys()
        if (!directorConfigured) {
            addLine("提示", "未配置「导演」模型：请到「设置 → 模型服务」填写 API Key 后重试。", 8000)
            resumeListening()
            return
        }
        chatBusy = true
        orbMode = SpaceOrbMode.THINKING
        applyAudioPolicy()
        Log.d(TAG, "chat send chars=" + text.length)
        executor.execute {
            val outcome = runCatching { runDirectorChat(text) }
            mainHandler.post {
                if (released || gen != sessionGeneration || paused || !visible) return@post
                chatBusy = false
                outcome.fold(
                    { answer ->
                        Log.d(TAG, "chat reply chars=" + answer.length)
                        addLine("AI", answer, 12000)
                        speakAnswer(answer, gen)
                    },
                    { error ->
                        refreshKeys()
                        val message = when (error) {
                            is ModelNotConfiguredException -> "未配置「导演」模型：请到「设置 → 模型服务」填写 API Key 后重试。"
                            else -> "AI 对话失败：" + (error.message ?: error.javaClass.simpleName).take(180)
                        }
                        addLine("提示", message, 7000)
                        resumeListening()
                    },
                )
            }
        }
    }

    private fun runDirectorChat(text: String): String {
        val project = currentProject()
        if (project == null) throw IllegalStateException("还没有项目，请先在故事墙创建项目并上传素材")
        val media = currentMedia
        val prompt = buildChatPrompt(text, project.name, project.id, media)
        val clientId = "space_voice_" + System.currentTimeMillis().toString(36) + "_" +
            (System.nanoTime() and 0xFFFFL).toString(16)
        val (turn, _) = container.agentManager.startTurn(project, null, prompt, clientId, null, null)
        val startedNs = System.nanoTime()
        while (true) {
            if (released || paused || !visible) throw IllegalStateException("已暂停")
            val job = container.agentManager.getTurn(project.id, turn.id)
            when (job.status) {
                "completed" -> {
                    val parsed = parseAnswer(job.resultJson)
                    if (parsed.isNotBlank()) return parsed
                    val sessionId = job.sessionId
                    if (sessionId != null) {
                        val last = container.agentManager.listMessages(sessionId, 20)
                            .lastOrNull { it.role == "assistant" && it.text.isNotBlank() }
                        if (last != null) return last.text.trim()
                    }
                    throw IllegalStateException("模型未返回回答")
                }
                "failed" -> {
                    if (job.errorCode == "MODEL_NOT_CONFIGURED") {
                        throw ModelNotConfiguredException("导演")
                    }
                    throw IllegalStateException(job.errorMessage?.takeIf { it.isNotBlank() } ?: "模型调用失败")
                }
                "cancelled" -> throw IllegalStateException("对话已取消")
            }
            if ((System.nanoTime() - startedNs) > 150_000_000_000L) {
                throw IllegalStateException("等待回答超时")
            }
            try {
                Thread.sleep(350L)
            } catch (_: InterruptedException) {
                throw IllegalStateException("已停止")
            }
        }
    }

    private fun parseAnswer(resultJson: String?): String {
        if (resultJson.isNullOrBlank()) return ""
        val root = runCatching { json.parseToJsonElement(resultJson) as? JsonObject }.getOrNull() ?: return ""
        return (root["message"] as? JsonPrimitive)?.contentOrNull?.trim().orEmpty()
    }

    private fun buildChatPrompt(text: String, projectName: String, projectId: String, media: SpaceMedia?): String {
        val sb = StringBuilder()
        sb.append("[空间上下文] 当前项目：").append(projectName).append("（").append(projectId).append("）")
        if (media != null) {
            sb.append("；当前打开的素材：").append(media.fileName)
            sb.append("（").append(media.fileType)
            if (media.width > 0 && media.height > 0) sb.append("，").append(media.width).append("×").append(media.height)
            sb.append("）")
            val summary = analysisSummary(media)
            if (summary.isNotBlank()) sb.append("；素材分析摘要：").append(summary.take(240))
        } else {
            sb.append("；当前未打开素材")
        }
        sb.append("\n[用户说] ").append(text)
        return sb.toString()
    }

    private fun analysisSummary(media: SpaceMedia): String {
        return runCatching {
            val latest = container.analysisRepository.listRunsForMedia(media.mediaId).firstOrNull() ?: return ""
            val raw = container.analysisRepository.getDocumentPayload(latest.id, "overall") ?: return ""
            SpaceAnalysisSummaryParser.parseIndex(raw).oneLine
        }.getOrDefault("")
    }

    // --- TTS / 打断 -----------------------------------------------------------

    private fun speakAnswer(text: String, gen: Int) {
        refreshKeys()
        if (!ttsConfigured) {
            addLine("提示", "未配置「语音合成」模型 Key，仅显示字幕；请到 设置 → 模型服务 填写。", 8000)
            resumeListening()
            return
        }
        synthBusy = true
        orbMode = SpaceOrbMode.THINKING
        applyAudioPolicy()
        val params = container.settings.getParams("tts")
        val maxChars = (((params["max_chars"] as? JsonPrimitive)?.takeIf { !it.isString })?.intOrNull ?: 2000).coerceIn(1, 2000)
        val voice = (params["voice"] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }
        val style = (params["style"] as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }
        val speakText = cleanForTts(text).take(maxChars)
        executor.execute {
            val outcome = runCatching {
                if (!isPurposeConfigured("tts")) throw ModelNotConfiguredException("语音合成")
                container.cloudModels.synthesizeTts(speakText, voice, style)
            }
            mainHandler.post {
                if (released || gen != sessionGeneration || paused || !visible) return@post
                synthBusy = false
                outcome.fold(
                    { bytes ->
                        Log.d(TAG, "tts ok bytes=" + bytes.size)
                        playTts(bytes, gen)
                    },
                    { error ->
                        refreshKeys()
                        val message = when (error) {
                            is ModelNotConfiguredException -> "未配置「语音合成」模型 Key，仅显示字幕；请到 设置 → 模型服务 填写。"
                            else -> "语音合成失败：" + (error.message ?: error.javaClass.simpleName).take(150) + "（仅字幕）"
                        }
                        addLine("提示", message, 7000)
                        resumeListening()
                    },
                )
            }
        }
    }

    private fun cleanForTts(text: String): String =
        text.replace(Regex("[`#*_]+|\\s+"), " ").trim()

    private fun playTts(wavBytes: ByteArray, gen: Int) {
        if (released || paused || !visible) return
        val ttsGen = ++speakingGeneration
        speaking = true
        bargeInInterrupt = false
        orbMode = SpaceOrbMode.SPEAKING
        amplitude = 0f
        callbacks.onDuckVideo(true)
        applyAudioPolicy()
        pushUi()
        val listener = object : SpaceTtsPlayer.Listener {
            override fun onTtsStarted() {
                Log.d(TAG, "tts play started bytes=" + wavBytes.size)
            }

            override fun onTtsAmplitude(level: Float) {
                mainHandler.post {
                    if (released || ttsGen != speakingGeneration || !speaking) return@post
                    amplitude = level.coerceIn(0f, 1f)
                    pushUi()
                }
            }

            override fun onTtsFinished(interrupted: Boolean) {
                mainHandler.post {
                    if (released || ttsGen != speakingGeneration) return@post
                    Log.d(TAG, "tts finished interrupted=" + interrupted + " bargeIn=" + bargeInInterrupt)
                    speaking = false
                    amplitude = 0f
                    callbacks.onDuckVideo(false)
                    if (interrupted && bargeInInterrupt) {
                        bargeInInterrupt = false
                        orbMode = SpaceOrbMode.LISTENING
                        applyAudioPolicy()
                        pushUi()
                    } else {
                        resumeListening()
                    }
                }
            }

            override fun onTtsError(message: String) {
                mainHandler.post {
                    if (released || ttsGen != speakingGeneration) return@post
                    Log.w(TAG, "tts error: " + message)
                    speaking = false
                    amplitude = 0f
                    callbacks.onDuckVideo(false)
                    addLine("提示", "语音播报失败：" + message.take(120) + "（字幕已显示）", 7000)
                    resumeListening()
                }
            }
        }
        val started = tts.play(wavBytes, listener)
        if (!started) {
            Log.w(TAG, "tts.play returned false")
        }
    }

    /** 用户开口打断 AI 说话：立即停播、视频恢复音量，并保持低灵敏度拾音以收完这一句。 */
    private fun interruptSpeakingByUser() {
        if (!speaking) return
        Log.d(TAG, "barge-in: user speech interrupts TTS")
        bargeInInterrupt = true
        bargeInListening = true
        speaking = false
        amplitude = 0f
        speakingGeneration++
        tts.stop()
        callbacks.onDuckVideo(false)
        addLine("提示", "已打断 AI 说话，请继续说。", 3500)
        orbMode = SpaceOrbMode.LISTENING
        applyAudioPolicy()
        pushUi()
    }

    private fun stopSpeakingInternal() {
        val wasSpeaking = speaking
        speaking = false
        bargeInInterrupt = false
        bargeInListening = false
        amplitude = 0f
        speakingGeneration++
        if (wasSpeaking) {
            tts.stop()
            callbacks.onDuckVideo(false)
        }
    }

    // --- 确认后执行干活动作 ----------------------------------------------------

    private fun executeWork(work: SpaceVoiceIntent.Work) {
        val gen = sessionGeneration
        orbMode = SpaceOrbMode.THINKING
        applyAudioPolicy()
        when (work.kind) {
            SpaceWorkKind.SWITCH_NEXT, SpaceWorkKind.SWITCH_PREV, SpaceWorkKind.SWITCH_BY_NAME -> {
                val next = when (work.kind) {
                    SpaceWorkKind.SWITCH_NEXT -> true
                    SpaceWorkKind.SWITCH_PREV -> false
                    else -> null
                }
                val message = callbacks.switchMedia(next, work.targetName, work.projectId)
                Log.d(TAG, "voice switch media: " + message)
                replyWorkResult(message, gen)
            }
            SpaceWorkKind.OPEN_PROJECT_EDIT -> {
                val project = work.projectId?.let { id ->
                    runCatching { container.projects.getProject(id) }.getOrNull()
                } ?: currentProject()
                if (project == null) {
                    replyWorkResult("还没有可打开的项目", gen)
                    return
                }
                Log.d(TAG, "voice open project edit project=" + project.id)
                callbacks.onOpenProjectEdit(project.id)
            }
            SpaceWorkKind.OPEN_PROJECT -> {
                val projectId = work.projectId
                val projectName = work.projectName
                if (projectId.isNullOrBlank() || projectName.isNullOrBlank()) {
                    replyWorkResult("没有指定要打开的项目", gen)
                    return
                }
                val message = callbacks.openProject(projectId, projectName)
                Log.d(TAG, "voice open project result: " + message)
                replyWorkResult(message, gen)
            }
            SpaceWorkKind.OPEN_SETTINGS -> {
                Log.d(TAG, "voice open settings")
                callbacks.onOpenSettings()
            }
            SpaceWorkKind.EXIT_SPACE -> {
                Log.d(TAG, "voice exit space")
                callbacks.onExitSpace()
            }
            SpaceWorkKind.LIST_PROJECTS, SpaceWorkKind.PROJECT_PROCESSING_COUNT -> {
                startReadOnlyQuery(work, gen)
            }
            SpaceWorkKind.CREATE_PROJECT, SpaceWorkKind.DELETE_PROJECT, SpaceWorkKind.RENAME_PROJECT -> {
                workBusy = true
                applyAudioPolicy()
                executor.execute {
                    val outcome = runCatching { runGlobalAction(work) }
                    mainHandler.post {
                        if (released || gen != sessionGeneration || paused || !visible) return@post
                        val result = outcome.getOrElse { error ->
                            GlobalOutcome(workErrorMessage(work.kind, error))
                        }
                        Log.d(TAG, "voice global result kind=" + work.kind + " msg=" + result.message)
                        if (result.reload) callbacks.onReloadSpace()
                        replyWorkResult(result.message, gen)
                    }
                }
            }
            else -> {
                workBusy = true
                applyAudioPolicy()
                executor.execute {
                    val message = runCatching { runWorkAction(work.kind, work) }
                        .fold({ it }, { error -> workErrorMessage(work.kind, error) })
                    mainHandler.post {
                        if (released || gen != sessionGeneration || paused || !visible) return@post
                        Log.d(TAG, "voice work result kind=" + work.kind + " msg=" + message)
                        replyWorkResult(message, gen)
                    }
                }
            }
        }
    }

    private fun startReadOnlyQuery(work: SpaceVoiceIntent.Work, gen: Int) {
        workBusy = true
        orbMode = SpaceOrbMode.THINKING
        applyAudioPolicy()
        executor.execute {
            val outcome = runCatching { runGlobalAction(work) }
            mainHandler.post {
                if (released || gen != sessionGeneration || paused || !visible) return@post
                val message = outcome.fold(
                    { it.message },
                    { workErrorMessage(work.kind, it) },
                )
                Log.d(TAG, "voice query result kind=" + work.kind + " msg=" + message)
                replyWorkResult(message, gen)
            }
        }
    }

    private fun replyWorkResult(message: String, gen: Int, toast: Boolean = true) {
        if (released || gen != sessionGeneration || paused || !visible) return
        workBusy = false
        Log.d(TAG, "voice work result msg=" + message)
        addLine("AI", message, 9000)
        if (toast) callbacks.onToast(message)
        refreshKeys()
        if (ttsConfigured) {
            speakAnswer(message, gen)
        } else {
            resumeListening()
        }
    }

    private fun workErrorMessage(kind: SpaceWorkKind, error: Throwable): String = when (error) {
        is AgentConflictException -> "当前还有 AI 任务在运行，请稍后再试"
        is RenderConflictException -> "已有导出任务在进行，请等待完成或取消"
        is ModelNotConfiguredException -> "未配置模型：请到 设置 → 模型服务 填写 API Key"
        else -> workFailurePrefix(kind) + (error.message ?: error.javaClass.simpleName).take(140)
    }

    private fun workFailurePrefix(kind: SpaceWorkKind): String = when (kind) {
        SpaceWorkKind.START_ANALYSIS -> "无法开始分析："
        SpaceWorkKind.START_AUTO_CUT -> "无法开始自动剪辑："
        SpaceWorkKind.EXPORT -> "无法开始导出："
        SpaceWorkKind.CREATE_PROJECT -> "新建项目失败："
        SpaceWorkKind.DELETE_PROJECT -> "删除项目失败："
        SpaceWorkKind.RENAME_PROJECT -> "重命名项目失败："
        SpaceWorkKind.LIST_PROJECTS -> "查看项目列表失败："
        SpaceWorkKind.PROJECT_PROCESSING_COUNT -> "查看处理进度失败："
        else -> ""
    }

    private fun validateProjectName(raw: String?): String {
        val name = SpaceIntentRouter.cleanProjectNameInput(raw.orEmpty()).replace(Regex("\\s+"), " ").trim()
        if (name.isBlank()) throw IllegalStateException("项目名称不能为空")
        if (name.length > 120) throw IllegalStateException("项目名称不能超过 120 个字符")
        return name
    }

    private fun runGlobalAction(work: SpaceVoiceIntent.Work): GlobalOutcome {
        return when (work.kind) {
            SpaceWorkKind.CREATE_PROJECT -> {
                val name = validateProjectName(work.newName)
                val view = container.projects.createProject(name, "landscape", null)
                GlobalOutcome("已新建项目「" + view.project.name + "」", reload = true)
            }
            SpaceWorkKind.DELETE_PROJECT -> {
                val projectId = work.projectId ?: throw IllegalStateException("未指定要删除的项目")
                val project = container.projects.getProject(projectId)
                    ?: throw IllegalStateException("项目不存在（可能已被删除）")
                if (!container.projects.deleteProject(projectId)) {
                    throw IllegalStateException("项目不存在（可能已被删除）")
                }
                GlobalOutcome("已删除项目「" + project.name + "」", reload = true)
            }
            SpaceWorkKind.RENAME_PROJECT -> {
                val projectId = work.projectId ?: throw IllegalStateException("未指定要重命名的项目")
                val project = container.projects.getProject(projectId)
                    ?: throw IllegalStateException("项目不存在（可能已被删除）")
                val newName = validateProjectName(work.newName)
                if (project.name == newName) {
                    GlobalOutcome("项目名称未变化：「" + newName + "」")
                } else {
                    val updated = container.projects.renameProject(projectId, newName)
                        ?: throw IllegalStateException("项目不存在（可能已被删除）")
                    GlobalOutcome("已将项目「" + project.name + "」重命名为「" + updated.name + "」", reload = true)
                }
            }
            SpaceWorkKind.LIST_PROJECTS -> {
                val views = container.projects.listProjects()
                val snapshot = stateReader.read(container, emptyList())
                val summaries = views.map { view ->
                    val count = view.media.count { it.fileType == "image" || it.fileType == "video" }
                    SpaceProjectSummary(
                        id = view.project.id,
                        name = view.project.name,
                        mediaCount = count,
                        statusText = SpaceProjectStatusText.statusTextFor(view.project.id, snapshot.tasks),
                    )
                }
                GlobalOutcome(SpaceProjectStatusText.formatProjectList(summaries))
            }
            SpaceWorkKind.PROJECT_PROCESSING_COUNT -> {
                val snapshot = stateReader.read(container, emptyList())
                GlobalOutcome(SpaceProjectStatusText.formatProcessing(snapshot.tasks))
            }
            else -> GlobalOutcome("")
        }
    }

    private fun runWorkAction(kind: SpaceWorkKind, work: SpaceVoiceIntent.Work): String {
        return when (kind) {
            SpaceWorkKind.START_ANALYSIS -> {
                val current = currentMedia
                val project: ProjectRecord
                val media: MediaRecord
                val targetProjectId = work.projectId
                if (targetProjectId != null) {
                    project = container.projects.getProject(targetProjectId) ?: error("项目不存在")
                    media = if (current != null && current.projectId == targetProjectId) {
                        container.projects.findMedia(targetProjectId, current.mediaId) ?: error("素材不存在")
                    } else {
                        container.projects.listMedia(targetProjectId)
                            .firstOrNull { it.fileType == "image" || it.fileType == "video" }
                            ?: throw IllegalStateException("项目「" + project.name + "」还没有可分析的素材")
                    }
                } else {
                    val item = current ?: throw IllegalStateException("请先打开一个素材")
                    project = container.projects.getProject(item.projectId) ?: error("项目不存在")
                    media = container.projects.findMedia(item.projectId, item.mediaId) ?: error("素材不存在")
                }
                val latest = container.analysisRepository.listRunsForMedia(media.id).firstOrNull()
                val phase = SpaceAnalysisRules.phaseOf(latest?.engineStatus, latest?.indexStatus, latest?.error)
                if (phase == SpaceAnalysisPhase.INDEX_FAILED && latest != null) {
                    container.analysisManager.reindex(latest.id)
                } else {
                    val force = latest != null && (latest.engineStatus == "failed" || latest.error == "PROCESS_INTERRUPTED")
                    container.analysisManager.startAnalysis(project, media, force)
                }
                val switched = targetProjectId != null && (current == null || current.projectId != targetProjectId)
                if (switched) "已开始分析项目「" + project.name + "」的素材 " + media.fileName else "已开始分析"
            }
            SpaceWorkKind.START_AUTO_CUT -> {
                val project = resolveProjectForWork(work)
                val clientId = "space_voice_cut_" + System.currentTimeMillis().toString(36) + "_" +
                    (System.nanoTime() and 0xFFFFL).toString(16)
                container.agentManager.startTurn(project, null, AUTO_CUT_PROMPT, clientId, null, null)
                if (work.projectName != null) "已开始自动剪辑项目「" + project.name + "」" else "已开始自动剪辑"
            }
            SpaceWorkKind.EXPORT -> {
                val project = resolveProjectForWork(work)
                val job = container.renderManager.startRender(project, bgmEnabled = true, subtitlesEnabled = true)
                if (work.projectName != null) {
                    "已开始导出项目「" + project.name + "」（任务 " + job.id.takeLast(6) + "）"
                } else {
                    "已开始导出（任务 " + job.id.takeLast(6) + "）"
                }
            }
            else -> ""
        }
    }

    private fun resolveProjectForWork(work: SpaceVoiceIntent.Work): ProjectRecord {
        val projectId = work.projectId
        if (projectId != null) {
            return container.projects.getProject(projectId) ?: error("项目不存在")
        }
        return currentProject() ?: throw IllegalStateException("还没有项目")
    }

    private fun currentProject() = runCatching {
        currentMedia?.projectId?.let { container.projects.getProject(it) }
            ?: container.projects.listProjects().firstOrNull()?.project
    }.getOrNull()

    // --- 引擎/音频策略/状态 ----------------------------------------------------

    private fun ensureEngine(): SpaceVoiceEngine? {
        engine?.let { return it }
        appliedEngineMode = null
        val created = SpaceVoiceEngine(
            context = context,
            paths = container.paths,
            onSpeechStart = {
                mainHandler.post {
                    if (released) return@post
                    if (speaking) interruptSpeakingByUser()
                    else Log.d(TAG, "speech start")
                }
            },
            onSpeechEnd = { Log.d(TAG, "speech end") },
            onUtterance = { samples ->
                engine?.setPaused(true)
                mainHandler.post {
                    bargeInListening = false
                    handleUtterance(samples)
                }
            },
            onError = { message ->
                mainHandler.post {
                    if (released) return@post
                    Log.e(TAG, "voice engine error: " + message)
                    runCatching { engine?.stop() }
                    engine = null
                    enabled = false
                    orbMode = SpaceOrbMode.ERROR
                    addLine("提示", "语音不可用：" + message.take(120) + "；可点语音牌重试。", 7000)
                    pushUi()
                }
            },
        )
        runCatching { created.start() }.onFailure { error ->
            Log.e(TAG, "engine start failed", error)
            addLine("提示", "无法启动语音拾音：" + (error.message ?: error.javaClass.simpleName), 6000)
            orbMode = SpaceOrbMode.ERROR
            return null
        }
        engine = created
        return created
    }

    private fun applyAudioPolicy() {
        if (released) return
        refreshKeys()
        val ready = visible && !paused && enabled && micGranted && asrConfigured && ttsConfigured
        if (!ready) {
            engine?.setPaused(true)
            orbMode = when {
                !micGranted || !asrConfigured || !ttsConfigured -> SpaceOrbMode.OFF
                !enabled -> SpaceOrbMode.OFF
                else -> SpaceOrbMode.IDLE
            }
            amplitude = 0f
            pushUi()
            return
        }
        val eng = ensureEngine() ?: run {
            pushUi()
            return
        }
        val blocked = processing || chatBusy || synthBusy || workBusy || activeConfirmRequest != null
        if (blocked) {
            eng.setPaused(true)
            bargeInListening = false
            orbMode = if (activeConfirmRequest != null) SpaceOrbMode.CONFIRM else SpaceOrbMode.THINKING
        } else if (speaking) {
            if (appliedEngineMode != Mode.BARGE_IN) {
                eng.setMode(Mode.BARGE_IN)
                appliedEngineMode = Mode.BARGE_IN
            }
            bargeInListening = false
            eng.setPaused(false)
            orbMode = SpaceOrbMode.SPEAKING
        } else if (bargeInListening) {
            eng.setPaused(false)
            orbMode = SpaceOrbMode.LISTENING
        } else if (videoPlaying) {
            eng.setPaused(true)
            orbMode = SpaceOrbMode.IDLE
        } else {
            if (appliedEngineMode != Mode.NORMAL) {
                eng.setMode(Mode.NORMAL)
                appliedEngineMode = Mode.NORMAL
            }
            eng.setPaused(false)
            orbMode = SpaceOrbMode.LISTENING
        }
        pushUi()
    }

    private fun resumeListening() {
        if (released) return
        processing = false
        chatBusy = false
        synthBusy = false
        workBusy = false
        bargeInListening = false
        if (activeConfirmRequest == null) activeWork = null
        val eng = engine
        if (eng != null && !speaking) {
            eng.setMode(Mode.NORMAL)
            appliedEngineMode = Mode.NORMAL
        }
        applyAudioPolicy()
    }

    private fun refreshKeys() {
        asrConfigured = isPurposeConfigured("asr")
        ttsConfigured = isPurposeConfigured("tts")
        directorConfigured = isPurposeConfigured("director")
    }

    private fun isPurposeConfigured(purpose: String): Boolean {
        val target = runCatching { container.settings.getPurpose(purpose) }.getOrNull() ?: return false
        return target.apiKey.isNotBlank() && target.model.isNotBlank() && target.baseUrl.isNotBlank() &&
            (target.baseUrl.startsWith("http://") || target.baseUrl.startsWith("https://"))
    }

    private fun missingVoiceKeyText(): String {
        val missing = ArrayList<String>(2)
        if (!asrConfigured) missing.add("语音识别（ASR）")
        if (!ttsConfigured) missing.add("语音合成（TTS）")
        if (missing.isEmpty()) missing.add("语音")
        return "未配置" + missing.joinToString("、") + "模型 Key，语音已停用；请到「设置 → 模型服务」填写。"
    }

    private fun pushUi() {
        if (released) return
        val keysOk = asrConfigured && ttsConfigured
        val label = when {
            !micGranted -> "语音不可用"
            !keysOk -> "未配置 Key"
            enabled -> "语音：开"
            else -> "语音：关"
        }
        val warning = !micGranted || !keysOk
        val ui = SpaceVoiceUi(
            enabled = enabled && micGranted && keysOk,
            toggleLabel = label,
            toggleWarning = warning,
            orbMode = orbMode,
            amplitude = amplitude.coerceIn(0f, 1f),
            subtitleVersion = subtitleVersion,
            subtitleLines = lines.toList(),
        )
        if (ui != lastUi) {
            lastUi = ui
            callbacks.onVoiceUi(ui)
        }
    }

    private fun addLine(speaker: String, text: String, durationMs: Long = 6500L) {
        if (released) return
        val clean = text.trim().replace(Regex("\\s+"), " ")
        if (clean.isEmpty()) return
        val id = ++lineSeq
        lines.add(SpaceSubtitleLine(id, speaker, clean))
        while (lines.size > 4) lines.removeAt(0)
        subtitleVersion++
        pushUi()
        mainHandler.postDelayed({
            if (released) return@postDelayed
            val removed = lines.removeAll { it.id == id }
            if (removed) {
                subtitleVersion++
                pushUi()
            }
        }, durationMs.coerceIn(1500L, 20000L))
    }

    private data class PendingCommand(
        val userText: String,
        val kind: SpaceWorkKind,
        val targetName: String? = null,
        val projectId: String? = null,
        val projectName: String? = null,
        val newName: String? = null,
        val needsProject: Boolean = false,
        val needsNewName: Boolean = false,
    )

    private data class GlobalOutcome(
        val message: String,
        val reload: Boolean = false,
    )

    companion object {
        private const val TAG = "SpaceVoice"
        private const val AUTO_CUT_PROMPT = "按分析结果剪一个 15 秒左右的成片，并加上字幕"
    }
}
