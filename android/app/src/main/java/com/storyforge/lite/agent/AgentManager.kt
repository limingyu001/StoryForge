package com.storyforge.lite.agent

import android.content.Context
import android.util.Log
import com.storyforge.lite.analysis.AnalysisForegroundService
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.analysis.CloudModelClient
import com.storyforge.lite.analysis.ModelCallException
import com.storyforge.lite.analysis.ModelNotConfiguredException
import com.storyforge.lite.core.TimeUtil
import com.storyforge.lite.data.AnalysisRepository
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.ProjectRepository
import com.storyforge.lite.editing.ChangeLog
import com.storyforge.lite.editing.EditingDocumentStore
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.EditingException
import com.storyforge.lite.editing.EditingIds
import com.storyforge.lite.editing.UtteranceSpan
import com.storyforge.lite.editing.WorkingTimeline
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import com.storyforge.lite.settings.ModelSettingsStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.roundToInt

class AgentNotFoundException(message: String) : Exception(message)
class AgentConflictException(message: String) : Exception(message)
class AgentValidationException(message: String) : Exception(message)
private class TurnCancelledException : Exception("cancelled")

/**
 * Simplified director/editor agent loop for Android Lite:
 *   user message -> director loop (read tools + emit_storyboard / emit_shots_list / emit_instruction / ask_user)
 *   -> editor first_cut or instruction loop editing a draft EditingDocument (or deterministic shots-list layout)
 *   -> draft kept in editing/drafts and surfaced to the user for keep/discard.
 * Turns are serialized by a single worker coroutine and run under the existing foreground service.
 */
class AgentManager(
    private val context: Context,
    private val projects: ProjectRepository,
    private val settings: ModelSettingsStore,
    private val cloud: CloudModelClient,
    private val repository: AgentRepository,
    private val docs: EditingDocumentStore,
    private val contract: AgentContract,
    private val analysisRepository: AnalysisRepository,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val queue = Channel<String>(Channel.UNLIMITED)
    private val pending = AtomicInteger(0)
    private val cancelFlags = ConcurrentHashMap.newKeySet<String>()
    private val workerLock = Any()

    @Volatile
    private var started = false

    private fun ensureStarted() {
        if (started) return
        synchronized(workerLock) {
            if (started) return
            scope.launch {
                for (turnId in queue) {
                    runCatching { executeTurn(turnId) }.onFailure { Log.e(TAG, "Agent worker crashed", it) }
                }
            }
            runCatching { cleanupOrphansOnStart() }.onFailure { Log.w(TAG, "cleanup orphan drafts failed", it) }
            started = true
        }
    }

    private fun cleanupOrphansOnStart() {
        for (view in projects.listProjects()) {
            val active = repository.listActiveDraftIds(view.project.id)
            docs.cleanupOrphanDrafts(view.project.id, active.firstOrNull())
        }
    }

    // --- sessions / messages ------------------------------------------------

    fun getOrCreateSession(projectId: String): AgentSessionRecord {
        ensureStarted()
        return repairSessionDraft(projectId, repository.getOrCreateSession(projectId))
    }

    fun getSession(projectId: String, sessionId: String): AgentSessionRecord {
        ensureStarted()
        val session = repository.getSession(projectId, sessionId) ?: throw AgentNotFoundException("会话不存在")
        return repairSessionDraft(projectId, session)
    }

    private fun repairSessionDraft(projectId: String, session: AgentSessionRecord): AgentSessionRecord {
        val draftId = session.activeDraftId ?: return session
        if (docs.loadDraft(projectId, draftId) == null) {
            repository.updateSession(session.id, setDraft = true, activeDraftId = null)
            return session.copy(activeDraftId = null)
        }
        return session
    }

    fun listMessages(sessionId: String, limit: Int = 200): List<AgentMessageRecord> {
        ensureStarted()
        return repository.listMessages(sessionId, limit)
    }

    // --- turns --------------------------------------------------------------

    fun startTurn(
        project: ProjectRecord,
        sessionId: String?,
        text: String,
        clientMessageId: String?,
        playheadMs: Int?,
        selection: JsonObject?,
    ): Pair<AgentTurnRecord, Boolean> {
        ensureStarted()
        val trimmed = text.trim()
        if (trimmed.isEmpty() || trimmed.length > 20000) throw AgentValidationException("消息长度需在 1–20000 字符之间")
        val session = if (sessionId.isNullOrBlank()) {
            repairSessionDraft(project.id, repository.getOrCreateSession(project.id))
        } else {
            val found = repository.getSession(project.id, sessionId) ?: throw AgentNotFoundException("会话不存在")
            repairSessionDraft(project.id, found)
        }
        val normalizedClientId = clientMessageId?.trim()?.takeIf { it.isNotEmpty() }
        if (normalizedClientId != null) {
            if (normalizedClientId.length > 64) throw AgentValidationException("client_message_id 过长")
            val hash = AnalysisJson.sha256Hex("msg|" + session.id + "|" + normalizedClientId + "|" + trimmed)
            repository.findJobByInputHash(session.id, hash)?.let { return it to true }
        }
        val active = repository.findActiveJob(session.id)
        if (active != null) {
            throw AgentConflictException("当前还有 AI 任务在运行，请等待完成或先取消")
        }
        val previousDraft = session.activeDraftId
        if (previousDraft != null) {
            markDraftArtifact(project.id, previousDraft, "superseded")
            docs.deleteDraft(project.id, previousDraft)
            repository.updateSession(session.id, setDraft = true, activeDraftId = null)
        }
        val input = buildJsonObject {
            put("text", trimmed)
            if (normalizedClientId != null) put("client_message_id", normalizedClientId)
            if (playheadMs != null) put("playhead_ms", max(0, playheadMs))
            if (selection != null) put("selection", selection)
        }
        val hash = if (normalizedClientId != null) {
            AnalysisJson.sha256Hex("msg|" + session.id + "|" + normalizedClientId + "|" + trimmed)
        } else {
            AnalysisJson.sha256Hex("msg|" + session.id + "|" + TimeUtil.nowIso() + "|" + EditingIds.random("n_") + "|" + trimmed)
        }
        val model = runCatching { settings.getPurpose("director")?.model ?: "" }.getOrDefault("")
        val turn = repository.createJob(project.id, session.id, hash, input, model, contract.promptVersion)
        repository.addMessage(session.id, "user", trimmed, structured = input, clientMessageId = normalizedClientId)
        repository.updateSession(session.id, currentTurnId = turn.id, setTurn = true)
        repository.appendEvent(turn.id, "turn.started", toState = "queued", payload = buildJsonObject { put("text", trimmed.take(400)) })
        pending.incrementAndGet()
        queue.trySend(turn.id)
        return turn to false
    }

    fun getTurn(projectId: String, turnId: String): AgentTurnRecord {
        ensureStarted()
        return repository.getJob(projectId, turnId) ?: throw AgentNotFoundException("AI 任务不存在")
    }

    fun listEvents(projectId: String, turnId: String, sinceSeq: Int, limit: Int): List<AgentEventRecord> {
        val job = getTurn(projectId, turnId)
        return repository.listEvents(job.id, sinceSeq, limit)
    }

    fun cancelTurn(projectId: String, turnId: String): AgentTurnRecord {
        ensureStarted()
        val job = repository.getJob(projectId, turnId) ?: throw AgentNotFoundException("AI 任务不存在")
        if (job.status == "queued" || job.status == "running") {
            cancelFlags.add(turnId)
            repository.requestCancel(turnId)
            repository.appendEvent(turnId, "turn.cancel_requested", fromState = job.status, toState = job.status)
        }
        return repository.getJob(projectId, turnId) ?: job
    }

    fun getArtifact(projectId: String, artifactId: String): AgentArtifactRecord {
        ensureStarted()
        return repository.getArtifact(projectId, artifactId) ?: throw AgentNotFoundException("产物不存在")
    }

    fun editingProjection(projectId: String, draftId: String?): Pair<JsonObject, Boolean>? {
        ensureStarted()
        return docs.projection(projectId, draftId)
    }

    // --- worker -------------------------------------------------------------

    private class TurnState {
        var artifactId: String? = null
        var draftId: String? = null
    }

    private sealed class DirectorOutcome {
        data class Answer(val message: String) : DirectorOutcome()
        data class Question(val question: JsonObject) : DirectorOutcome()
        data class Artifact(val artifact: AgentArtifactRecord, val tool: String, val normalized: JsonObject) : DirectorOutcome()
    }

    private data class EditorResult(val doc: JsonObject, val report: JsonObject, val warnings: List<String>)

    private fun executeTurn(turnId: String) {
        val job = repository.getJobById(turnId)
        if (job == null) {
            finishWorkerCount()
            return
        }
        if (job.status != "queued" && job.status != "running") {
            finishWorkerCount()
            return
        }
        if (repository.isCancelRequested(turnId) || cancelFlags.contains(turnId)) {
            repository.cancelJob(turnId)
            repository.appendEvent(turnId, "turn.cancelled", fromState = job.status, toState = "cancelled")
            clearSessionTurn(job)
            finishWorkerCount()
            return
        }
        repository.markJobRunning(turnId)
        AnalysisForegroundService.start(context)
        AnalysisForegroundService.update(context, "AI 剪辑中", "导演思考中…", 5)
        val state = TurnState()
        try {
            val project = projects.getProject(job.projectId) ?: throw AgentNotFoundException("项目不存在")
            val outcome = runDirector(project, job)
            when (outcome) {
                is DirectorOutcome.Answer -> finishAnswer(job, outcome.message, "answer")
                is DirectorOutcome.Question -> finishQuestion(job, outcome.question)
                is DirectorOutcome.Artifact -> {
                    state.artifactId = outcome.artifact.id
                    runAfterArtifact(project, job, outcome, state)
                }
            }
        } catch (_: TurnCancelledException) {
            cleanupFailedDraft(job, state.draftId)
            state.artifactId?.let { repository.updateArtifact(it, status = "discarded") }
            repository.cancelJob(job.id, repository.getJobById(job.id)?.stage)
            repository.appendEvent(job.id, "turn.cancelled", fromState = "running", toState = "cancelled")
            clearSessionTurn(job)
        } catch (e: ModelNotConfiguredException) {
            failTurn(job, state, "MODEL_NOT_CONFIGURED", e.message ?: "模型未配置")
        } catch (e: ModelCallException) {
            failTurn(job, state, "MODEL_CALL_FAILED", e.message ?: "模型调用失败")
        } catch (e: AgentProtocolException) {
            failTurn(job, state, "AGENT_PROTOCOL_ERROR", e.message ?: "模型输出无法解析")
        } catch (e: EditingException) {
            failTurn(job, state, e.code, e.message)
        } catch (e: AgentValidationException) {
            failTurn(job, state, "AGENT_VALIDATION_FAILED", e.message ?: "参数校验失败")
        } catch (e: CancellationException) {
            failTurn(job, state, "AGENT_CANCELLED", "任务已取消")
        } catch (e: Exception) {
            Log.e(TAG, "Agent turn failed turn=" + job.id, e)
            failTurn(job, state, "AGENT_FAILED", "AI 任务执行失败：" + (e.message ?: e.javaClass.simpleName).take(300))
        } finally {
            finishWorkerCount()
        }
    }

    private fun finishWorkerCount() {
        pending.decrementAndGet()
        if (pending.get() <= 0) AnalysisForegroundService.stop(context)
    }

    private fun failTurn(job: AgentTurnRecord, state: TurnState, code: String, message: String) {
        cleanupFailedDraft(job, state.draftId)
        state.artifactId?.let { artifactId ->
            repository.updateArtifact(
                artifactId,
                status = "failed",
                report = buildJsonObject {
                    put("error_code", code)
                    put("error_message", message.take(400))
                },
            )
        }
        val stage = repository.getJobById(job.id)?.stage ?: "director"
        repository.failJob(job.id, code, message, stage)
        repository.appendEvent(
            job.id,
            "turn.failed",
            fromState = "running",
            toState = "failed",
            payload = buildJsonObject {
                put("error_code", code)
                put("error_message", message.take(400))
            },
        )
        clearSessionTurn(job)
    }

    private fun clearSessionTurn(job: AgentTurnRecord) {
        val sessionId = job.sessionId ?: return
        repository.updateSession(sessionId, currentTurnId = null, setTurn = true)
    }

    private fun cleanupFailedDraft(job: AgentTurnRecord, draftId: String?) {
        if (draftId == null) return
        docs.deleteDraft(job.projectId, draftId)
        val sessionId = job.sessionId ?: return
        val session = repository.getSession(job.projectId, sessionId) ?: return
        if (session.activeDraftId == draftId) repository.updateSession(sessionId, setDraft = true, activeDraftId = null)
    }

    private fun markDraftArtifact(projectId: String, draftId: String, status: String) {
        val job = repository.findJobByDraftId(projectId, draftId) ?: return
        val artifactId = AgentRead.parseObject(job.resultJson).strVal("artifact_id") ?: return
        repository.updateArtifact(artifactId, status = status)
    }

    private fun finishAnswer(job: AgentTurnRecord, message: String, kind: String) {
        val text = message.ifBlank { "好的。" }
        val result = buildJsonObject {
            put("kind", kind)
            put("message", text)
        }
        repository.completeJob(job.id, "director", null, result)
        job.sessionId?.let { sessionId ->
            repository.addMessage(
                sessionId,
                "assistant",
                text,
                structured = buildJsonObject {
                    put("type", kind)
                    put("turn_id", job.id)
                },
            )
        }
        repository.appendEvent(
            job.id,
            "turn.completed",
            fromState = "running",
            toState = "completed",
            payload = buildJsonObject {
                put("kind", kind)
                put("message", text.take(200))
            },
        )
        clearSessionTurn(job)
    }

    private fun finishQuestion(job: AgentTurnRecord, question: JsonObject) {
        val text = question.strVal("text")?.trim()?.takeIf { it.isNotBlank() } ?: "需要补充信息才能继续。"
        val result = buildJsonObject {
            put("kind", "question")
            put("question", question)
        }
        repository.completeJob(job.id, "director", null, result)
        job.sessionId?.let { sessionId ->
            repository.addMessage(
                sessionId,
                "assistant",
                text,
                structured = buildJsonObject {
                    put("type", "question")
                    put("turn_id", job.id)
                    put("question", question)
                },
            )
        }
        repository.appendEvent(
            job.id,
            "turn.completed",
            fromState = "running",
            toState = "completed",
            payload = buildJsonObject {
                put("kind", "question")
                put("message", text.take(200))
            },
        )
        clearSessionTurn(job)
    }

    // --- director loop ------------------------------------------------------

    private fun runDirector(project: ProjectRecord, job: AgentTurnRecord): DirectorOutcome {
        val doc = docs.loadSynced(project.id) ?: throw AgentValidationException("无法读取编辑工程")
        val toolbox = AgentToolbox(projects, analysisRepository, project)
        val tools = contract.directorTools().filter { it.strVal("name") in DIRECTOR_TOOL_NAMES }
        val system = composeSystem(contract.directorPrompt(), tools, DIRECTOR_RUNTIME_NOTE)
        val conversation = ArrayList<JsonObject>()
        conversation.add(userContent(buildDirectorContext(job, doc, toolbox)))
        for (step in 1..contract.maxSteps) {
            ensureNotCancelled(job.id)
            val decision = requestDecision(job.id, "director", system, conversation)
            repository.appendEvent(
                job.id,
                "director.step",
                fromState = "running",
                toState = "running",
                payload = buildJsonObject {
                    put("step", step)
                    put("action", decision.action)
                    put("tool", decision.tool ?: "")
                    put("reason", decision.reason.take(160))
                },
            )
            when (decision.action) {
                "tool" -> {
                    val tool = decision.tool.orEmpty()
                    if (tool in EMIT_TOOLS) {
                        tryEmitDirectorArtifact(project, job, doc, tool, decision.arguments, conversation)?.let { return it }
                        continue
                    }
                    if (tool in DIRECTOR_TOOL_NAMES) {
                        val result = toolbox.executeReadTool(tool, decision.arguments, doc)
                        repository.appendEvent(
                            job.id,
                            "director.tool",
                            payload = buildJsonObject {
                                put("step", step)
                                put("tool", tool)
                                put("ok", result.boolVal("ok") ?: false)
                                put("preview", result.toString().take(300))
                            },
                        )
                        conversation.add(userContent("[工具结果] $tool\n" + result.toString().take(12000)))
                        continue
                    }
                    val error = errorJson("TOOL_NOT_AVAILABLE", "工具不可用：$tool。可用工具：" + DIRECTOR_TOOL_NAMES.joinToString(", "))
                    repository.appendEvent(job.id, "director.tool", payload = buildJsonObject { put("step", step); put("tool", tool); put("ok", false) })
                    conversation.add(userContent("[工具结果] 错误\n" + error.toString()))
                    continue
                }
                "emit" -> {
                    val tool = decision.tool.orEmpty()
                    if (tool !in EMIT_TOOLS) {
                        val error = errorJson("TOOL_NOT_AVAILABLE", "emit 仅支持 emit_storyboard / emit_shots_list / emit_instruction")
                        conversation.add(userContent("[工具结果] 错误\n" + error.toString()))
                        continue
                    }
                    tryEmitDirectorArtifact(project, job, doc, tool, decision.arguments, conversation)?.let { return it }
                    continue
                }
                "ask" -> {
                    val question = decision.question ?: buildJsonObject { put("text", decision.message.ifBlank { "需要补充信息" }) }
                    return DirectorOutcome.Question(question)
                }
                "done" -> return DirectorOutcome.Answer(decision.message.ifBlank { "好的。" })
                "report" -> {
                    val summary = decision.report?.strVal("summary") ?: decision.message
                    return DirectorOutcome.Answer(summary.ifBlank { "已完成。" })
                }
            }
        }
        throw AgentProtocolException("导演超过最大步数（${contract.maxSteps}）仍未给出结果")
    }

    private fun tryEmitDirectorArtifact(
        project: ProjectRecord,
        job: AgentTurnRecord,
        doc: JsonObject,
        tool: String,
        args: JsonObject,
        conversation: MutableList<JsonObject>,
    ): DirectorOutcome.Artifact? {
        return try {
            val normalized: JsonObject
            val kind: String
            val payload: JsonObject
            val summary: String
            when (tool) {
                "emit_storyboard" -> {
                    normalized = normalizeStoryboard(args)
                    kind = "storyboard"
                    payload = buildJsonObject {
                        put("kind", "storyboard")
                        put("storyboard", normalized)
                    }
                    val beatCount = (normalized.arrVal("beats") ?: JsonArray(emptyList())).size
                    val targetSeconds = (normalized.intVal("target_duration_ms") ?: 0) / 1000
                    summary = normalized.strVal("brief")?.takeIf { it.isNotBlank() }?.take(120)
                        ?: "已生成故事板：$beatCount 个段落，目标 $targetSeconds 秒"
                }
                "emit_shots_list" -> {
                    normalized = normalizeShotsList(args, doc)
                    kind = "shot_list"
                    payload = normalized
                    summary = normalized.strVal("human_summary") ?: "镜头表"
                }
                else -> {
                    normalized = normalizeInstruction(args)
                    kind = "instruction"
                    payload = normalized
                    summary = normalized.strVal("human_summary") ?: "局部修改"
                }
            }
            val artifact = repository.createArtifact(
                sessionId = job.sessionId ?: "",
                projectId = project.id,
                kind = kind,
                status = "draft",
                payload = payload,
                humanSummary = summary,
                baseEditingRevision = doc.objVal("meta")?.intVal("revision") ?: 1,
                baseSequenceRevision = EditingDocuments.firstSequence(doc)?.intVal("revision") ?: 1,
            )
            repository.appendEvent(
                job.id,
                "artifact.created",
                fromState = "running",
                toState = "running",
                payload = buildJsonObject {
                    put("artifact_id", artifact.id)
                    put("kind", kind)
                    put("human_summary", summary.take(200))
                },
            )
            DirectorOutcome.Artifact(artifact, tool, normalized)
        } catch (e: EditingException) {
            repository.appendEvent(
                job.id,
                "director.emit_invalid",
                payload = buildJsonObject {
                    put("tool", tool)
                    put("code", e.code)
                    put("message", e.message.take(200))
                },
            )
            conversation.add(userContent("[工具结果] 错误\n" + errorJson(e.code, e.message).toString()))
            null
        }
    }

    private fun buildDirectorContext(job: AgentTurnRecord, doc: JsonObject, toolbox: AgentToolbox): String {
        val input = AgentRead.parseObject(job.inputJson)
        val text = input.strVal("text") ?: ""
        val brief = toolbox.projectBrief(doc)
        val timeline = EditingDocuments.timelineSummary(doc)
        val history = job.sessionId?.let { sid -> repository.listMessages(sid, 12) } ?: emptyList()
        val historyText = history.dropLast(1).takeLast(6).joinToString("\n") { message -> message.role + ": " + message.text.take(300) }
        return buildString {
            append("[用户消息]\n").append(text).append("\n\n")
            if (historyText.isNotBlank()) append("[最近对话]\n").append(historyText).append("\n\n")
            input.intVal("playhead_ms")?.let { append("[播放头] ").append(it).append(" ms\n") }
            input.objVal("selection")?.let { append("[选中] ").append(it.toString()).append("\n") }
            append("[PROJECT_BRIEF]\n").append(brief.toString()).append("\n\n")
            append("[CURRENT_TIMELINE]\n").append(timeline.toString()).append("\n\n")
            append("[时间] ").append(TimeUtil.nowIso())
        }
    }

    // --- editor -------------------------------------------------------------

    private fun runAfterArtifact(project: ProjectRecord, job: AgentTurnRecord, outcome: DirectorOutcome.Artifact, state: TurnState) {
        val baseDoc = docs.loadSynced(project.id) ?: throw AgentValidationException("无法读取编辑工程")
        val draftId = docs.createDraft(project.id, baseDoc)
        state.draftId = draftId
        repository.updateJobProgress(job.id, "editor", draftId)
        val working = WorkingTimeline(project.id, docs.loadDraft(project.id, draftId) ?: baseDoc)
        val toolbox = AgentToolbox(projects, analysisRepository, project)
        val artifact = outcome.artifact
        val normalized = outcome.normalized
        val kind = artifact.kind
        val warnings = ArrayList<String>()
        var report: JsonObject = JsonObject(emptyMap())
        var stage = "first_cut"
        when (kind) {
            "storyboard" -> {
                working.adopt(WorkingTimeline(project.id, EditingDocuments.attachStoryboard(working.doc, normalized)))
                docs.saveDraft(project.id, draftId, working.doc)
                repository.appendEvent(
                    job.id,
                    "draft.storyboard_attached",
                    payload = buildJsonObject {
                        put("storyboard_id", normalized.strVal("id") ?: "")
                        put("beats", (normalized.arrVal("beats") ?: JsonArray(emptyList())).size)
                    },
                )
                stage = "first_cut"
                val result = runEditorLoop(project, job, draftId, working, stage, "STORYBOARD", normalized, toolbox)
                working.adopt(WorkingTimeline(project.id, result.doc))
                report = result.report
                warnings.addAll(result.warnings)
                warnings.addAll(maybeGenerateSubtitles(project, job, draftId, working, normalized.objVal("constraints"), toolbox))
            }
            "shot_list" -> {
                stage = "first_cut"
                val items = normalized.arrVal("items") ?: JsonArray(emptyList())
                val mode = normalized.strVal("mode") ?: "replace"
                repository.appendEvent(
                    job.id,
                    "editor.stage.started",
                    payload = buildJsonObject {
                        put("stage", stage)
                        put("deterministic", "apply_shots_list")
                    },
                )
                val applied = working.applyShotsList(items, mode)
                warnings.addAll(maybeGenerateSubtitles(project, job, draftId, working, normalized.objVal("constraints"), toolbox))
                docs.saveDraft(project.id, draftId, working.doc)
                val totalSeconds = String.format(Locale.US, "%.1f", (applied.intVal("total_duration_ms") ?: 0) / 1000.0)
                report = buildJsonObject {
                    put("summary", "已按镜头表铺片：" + (applied.intVal("count") ?: 0) + " 段，总时长 " + totalSeconds + " 秒")
                    put("deterministic", true)
                }
                repository.appendEvent(job.id, "editor.stage.report", payload = report)
            }
            else -> {
                stage = "instruction"
                val result = runEditorLoop(project, job, draftId, working, stage, "INSTRUCTION", normalized, toolbox)
                working.adopt(WorkingTimeline(project.id, result.doc))
                report = result.report
                warnings.addAll(result.warnings)
            }
        }
        val issues = working.validate()
        if (issues.isNotEmpty()) {
            throw EditingException("EDITING_VALIDATION_FAILED", "草稿校验失败：" + issues.take(3).joinToString("；"))
        }
        docs.saveDraft(project.id, draftId, working.doc)
        val timeline = EditingDocuments.timelineSummary(working.doc)
        val summary = buildDraftSummary(kind, timeline, report)
        repository.updateArtifact(
            artifact.id,
            status = "draft",
            report = buildJsonObject {
                put("stage", stage)
                put("summary", summary)
                put("editor_report", report)
                put("warnings", JsonArray(warnings.map { JsonPrimitive(it) }))
            },
        )
        val result = buildJsonObject {
            put("kind", "draft")
            put("draft_id", draftId)
            put("artifact_id", artifact.id)
            put("artifact_kind", kind)
            put("stage", stage)
            put("summary", summary)
            put("timeline", timeline)
            put("report", report)
            put("warnings", JsonArray(warnings.map { JsonPrimitive(it) }))
        }
        repository.completeJob(job.id, stage, draftId, result)
        job.sessionId?.let { sessionId ->
            repository.updateSession(sessionId, currentTurnId = null, setTurn = true, activeDraftId = draftId, setDraft = true)
            repository.addMessage(
                sessionId,
                "assistant",
                summary + " 请预览草稿后选择「保留到时间线」或「丢弃」。",
                structured = buildJsonObject {
                    put("type", "draft")
                    put("turn_id", job.id)
                    put("draft_id", draftId)
                    put("artifact_id", artifact.id)
                    put("artifact_kind", kind)
                },
                artifactIds = listOf(artifact.id),
            )
        }
        repository.appendEvent(
            job.id,
            "draft.ready",
            fromState = "running",
            toState = "running",
            payload = buildJsonObject {
                put("draft_id", draftId)
                put("summary", summary)
                put("video_clip_count", timeline.intVal("video_clip_count") ?: 0)
                put("subtitle_count", timeline.intVal("subtitle_count") ?: 0)
                put("duration_ms", timeline.intVal("duration_ms") ?: 0)
            },
        )
        repository.appendEvent(
            job.id,
            "turn.completed",
            fromState = "running",
            toState = "completed",
            payload = buildJsonObject {
                put("kind", "draft")
                put("draft_id", draftId)
                put("summary", summary.take(200))
            },
        )
    }

    private fun maybeGenerateSubtitles(
        project: ProjectRecord,
        job: AgentTurnRecord,
        draftId: String,
        working: WorkingTimeline,
        constraints: JsonObject?,
        toolbox: AgentToolbox,
    ): List<String> {
        val enabled = constraints?.objVal("subtitles")?.boolVal("enabled") == true
        if (!enabled) return emptyList()
        val utterances = utterancesForDoc(working.doc, toolbox)
        val result = working.generateSubtitles(utterances)
        docs.saveDraft(project.id, draftId, working.doc)
        repository.appendEvent(job.id, "subtitles.generated", payload = result)
        val created = result.intVal("created") ?: 0
        return if (created == 0) listOf("未生成字幕：素材没有可用的分析台词（需要先完成语音分析）") else emptyList()
    }

    private fun utterancesForDoc(doc: JsonObject, toolbox: AgentToolbox): Map<String, List<UtteranceSpan>> {
        val map = HashMap<String, List<UtteranceSpan>>()
        for (asset in toolbox.assetsOf(doc)) {
            val detail = toolbox.detail(asset) ?: continue
            val speech = (detail.objVal("dimensions") ?: detail).objVal("speech") ?: continue
            val utterances = speech.arrVal("utterances") ?: continue
            val spans = ArrayList<UtteranceSpan>()
            for (element in utterances) {
                val utterance = element as? JsonObject ?: continue
                val span = utterance.objVal("span") ?: continue
                val start = span.intVal("start_ms") ?: continue
                val end = span.intVal("end_ms") ?: continue
                val text = utterance.strVal("text") ?: continue
                val status = utterance.strVal("status")
                if (status != null && status != "ok") continue
                if (text.isBlank() || end <= start) continue
                spans.add(UtteranceSpan(start, end, text))
            }
            val assetId = asset.strVal("id") ?: continue
            map[assetId] = spans
        }
        return map
    }

    private fun runEditorLoop(
        project: ProjectRecord,
        job: AgentTurnRecord,
        draftId: String,
        working: WorkingTimeline,
        stage: String,
        label: String,
        stagePayload: JsonObject,
        toolbox: AgentToolbox,
    ): EditorResult {
        val tools = contract.editorTools(stage).filter { it.strVal("name") in EDITOR_TOOL_NAMES }
        val system = composeSystem(contract.editorPrompt(stage), tools, EDITOR_RUNTIME_NOTE)
        val conversation = ArrayList<JsonObject>()
        conversation.add(userContent(buildEditorContext(toolbox, working.doc, stage, label, stagePayload)))
        repository.appendEvent(job.id, "editor.stage.started", payload = buildJsonObject { put("stage", stage) })
        AnalysisForegroundService.update(context, "AI 剪辑中", if (stage == "instruction") "执行修改指令中…" else "粗剪铺片中…", 55)
        for (step in 1..contract.maxSteps) {
            ensureNotCancelled(job.id)
            val decision = requestDecision(job.id, "editor", system, conversation)
            repository.appendEvent(
                job.id,
                "editor.step",
                fromState = "running",
                toState = "running",
                payload = buildJsonObject {
                    put("step", step)
                    put("action", decision.action)
                    put("tool", decision.tool ?: "")
                    put("reason", decision.reason.take(160))
                },
            )
            when (decision.action) {
                "tool" -> {
                    val tool = decision.tool.orEmpty()
                    if (tool !in EDITOR_TOOL_NAMES) {
                        repository.appendEvent(job.id, "editor.tool", payload = buildJsonObject { put("step", step); put("tool", tool); put("ok", false) })
                        val error = errorJson("TOOL_NOT_AVAILABLE", "工具不可用：$tool。可用工具：" + EDITOR_TOOL_NAMES.joinToString(", "))
                        conversation.add(userContent("[工具结果] 错误\n" + error.toString()))
                        continue
                    }
                    val result: JsonObject = when (tool) {
                        "execute_operations" -> applyEditorOperations(project, job, draftId, working, decision.arguments)
                        "add_text" -> applyEditorText(project, job, draftId, working, decision.arguments)
                        "add_track" -> applyEditorTrack(project, job, draftId, working, decision.arguments)
                        "report_stage" -> {
                            val report = decision.arguments
                            repository.appendEvent(job.id, "editor.stage.report", payload = report)
                            return EditorResult(working.doc, report, warningsOf(report))
                        }
                        else -> toolbox.executeReadTool(tool, decision.arguments, working.doc)
                    }
                    repository.appendEvent(
                        job.id,
                        "editor.tool",
                        payload = buildJsonObject {
                            put("step", step)
                            put("tool", tool)
                            put("ok", result.boolVal("ok") ?: false)
                            put("preview", result.toString().take(300))
                        },
                    )
                    conversation.add(userContent("[工具结果] $tool\n" + result.toString().take(9000)))
                }
                "report" -> {
                    val report = decision.report ?: buildJsonObject { put("summary", decision.message.ifBlank { "剪辑完成" }) }
                    repository.appendEvent(job.id, "editor.stage.report", payload = report)
                    return EditorResult(working.doc, report, warningsOf(report))
                }
                "done" -> {
                    val report = buildJsonObject { put("summary", decision.message.ifBlank { "剪辑完成" }) }
                    repository.appendEvent(job.id, "editor.stage.report", payload = report)
                    return EditorResult(working.doc, report, emptyList())
                }
                "emit" -> {
                    val error = errorJson("TOOL_NOT_AVAILABLE", "剪辑阶段没有 emit 工具，请使用 execute_operations / add_text / add_track / report_stage")
                    conversation.add(userContent("[工具结果] 错误\n" + error.toString()))
                }
                else -> {
                    val error = errorJson("TOOL_NOT_AVAILABLE", "剪辑阶段不支持 action=${decision.action}")
                    conversation.add(userContent("[工具结果] 错误\n" + error.toString()))
                }
            }
        }
        val summary = EditingDocuments.timelineSummary(working.doc)
        val hasContent = (summary.intVal("video_clip_count") ?: 0) > 0 ||
            (summary.intVal("subtitle_count") ?: 0) > 0 ||
            (summary.intVal("audio_clip_count") ?: 0) > 0
        if (hasContent) {
            val report = buildJsonObject {
                put("summary", "达到最大步数，已保留当前草稿")
                put("warnings", JsonArray(listOf(JsonPrimitive("editor_max_steps"))))
            }
            repository.appendEvent(job.id, "editor.stage.report", payload = report)
            return EditorResult(working.doc, report, listOf("剪辑达到最大步数，已保留当前草稿"))
        }
        throw AgentProtocolException("剪辑超过最大步数（${contract.maxSteps}）且草稿为空")
    }

    private fun warningsOf(report: JsonObject): List<String> {
        val result = ArrayList<String>()
        for (key in listOf("warnings", "issues")) {
            val array = report.arrVal(key) ?: continue
            for (element in array) {
                val text = when (element) {
                    is JsonPrimitive -> element.content
                    is JsonObject -> element.strVal("message") ?: element.strVal("summary") ?: element.toString()
                    else -> element.toString()
                }
                if (text.isNotBlank() && result.size < 10) result.add(text.take(200))
            }
        }
        return result
    }

    private fun buildEditorContext(
        toolbox: AgentToolbox,
        doc: JsonObject,
        stage: String,
        label: String,
        payload: JsonObject,
    ): String {
        val brief = toolbox.projectBrief(doc)
        val timeline = EditingDocuments.timelineSummary(doc)
        return buildString {
            append("[STAGE] ").append(stage).append("\n")
            append("[项目简报]\n").append(brief.toString()).append("\n\n")
            append("[").append(label).append("]\n").append(payload.toString()).append("\n\n")
            append("[CURRENT_TIMELINE]\n").append(timeline.toString()).append("\n\n")
            if (stage == "first_cut") {
                append("[阶段目标] 把故事板每个 beat 落成 V1 片段：调用 execute_operations，operations 用 add_item（kind=clip，asset_id、source_in_ms、source_out_ms、beat_id；timeline_start_ms 可按顺序给出，省略则由程序接在末尾）；只能使用 analysis_status=ready 的视频素材，源区间不得超过素材时长；一次提交完整片段列表，随后调用 report_stage。\n")
                append("[字幕] 若故事板 constraints.subtitles.enabled=true，系统会在粗剪后按分析台词自动生成字幕，不需要你写字幕。\n")
            } else if (stage == "instruction") {
                append("[阶段目标] 把 INSTRUCTION 里的 operations 逐条用 execute_operations 修改草稿（operation 与 params 保持原样；delete_item 支持 mode=lift|ripple；update_item 可改 timeline_start_ms/source_in_ms/source_out_ms/duration_ms/content/speed/ripple）。完成后可 read_item 读回验证，然后 report_stage。\n")
            }
            append("[时间] ").append(TimeUtil.nowIso())
        }
    }

    private fun summaryOfItem(item: JsonObject): JsonObject = buildJsonObject {
        put("item_id", item.strVal("id") ?: "")
        put("kind", item.strVal("kind") ?: "clip")
        put("timeline_start_ms", item.intVal("timeline_start_ms") ?: 0)
        put("duration_ms", EditingDocuments.itemDurationMs(item))
        item.strVal("beat_id")?.let { put("beat_id", it) }
        if (item.strVal("kind") == "text") {
            put("content", item.objVal("text")?.strVal("content") ?: "")
        } else {
            val source = item.objVal("source")
            put("asset_id", source?.strVal("asset_id") ?: "")
            put("source_in_ms", source?.intVal("in_ms") ?: 0)
            put("source_out_ms", source?.intVal("out_ms") ?: 0)
        }
    }

    private fun operationParams(element: JsonObject): JsonObject {
        val map = LinkedHashMap<String, JsonElement>()
        element.objVal("params")?.let { map.putAll(it) }
        element.objVal("payload")?.let { map.putAll(it) }
        for ((key, value) in element) {
            if (key in setOf("operation", "op", "target", "params", "payload", "expected_outcome", "operation_id")) continue
            map[key] = value
        }
        return JsonObject(map)
    }

    private fun applyEditorOperations(
        project: ProjectRecord,
        job: AgentTurnRecord,
        draftId: String,
        working: WorkingTimeline,
        args: JsonObject,
    ): JsonObject {
        val operations = args.arrVal("operations")
            ?: return errorJson("EDITING_VALIDATION_FAILED", "execute_operations 需要 operations 数组")
        if (operations.isEmpty()) return errorJson("EDITING_VALIDATION_FAILED", "operations 不能为空")
        val draft = working.copy()
        val applied = ArrayList<JsonObject>()
        try {
            for ((index, element) in operations.withIndex()) {
                val obj = element as? JsonObject
                    ?: throw EditingException("EDITING_VALIDATION_FAILED", "第 ${index + 1} 条 operation 不是对象")
                val name = obj.strVal("operation") ?: obj.strVal("op")
                    ?: throw EditingException("EDITING_VALIDATION_FAILED", "第 ${index + 1} 条缺少 operation")
                val params = operationParams(obj)
                val target = obj.objVal("target")
                val targetItemIds = (target?.arrVal("item_ids") ?: obj.arrVal("item_ids"))
                    ?.mapNotNull { (it as? JsonPrimitive)?.content } ?: emptyList()
                when (name) {
                    "add_item" -> {
                        val kind = params.strVal("kind") ?: "clip"
                        when (kind) {
                            "text" -> applied.add(summaryOfItem(draft.addText(params)))
                            "clip" -> applied.add(
                                summaryOfItem(
                                    draft.addClip(
                                        assetId = params.strVal("asset_id") ?: "",
                                        sourceInMs = params.intVal("source_in_ms"),
                                        sourceOutMs = params.intVal("source_out_ms"),
                                        durationMs = params.intVal("duration_ms"),
                                        trackId = params.strVal("track_id"),
                                        timelineStartMs = params.intVal("timeline_start_ms"),
                                        speed = params.doubleVal("speed"),
                                        beatId = params.strVal("beat_id"),
                                        name = params.strVal("name"),
                                        speedCurve = params["speed_curve"],
                                    ),
                                ),
                            )
                            else -> throw EditingException("EDITING_VALIDATION_FAILED", "不支持的 add_item kind=$kind")
                        }
                    }
                    "add_text" -> {
                        val itemsArray = params.arrVal("items")
                        if (itemsArray != null && !itemsArray.isEmpty()) {
                            for (entry in itemsArray) {
                                val item = entry as? JsonObject ?: throw EditingException("EDITING_VALIDATION_FAILED", "add_text.items 含非对象项")
                                applied.add(summaryOfItem(draft.addText(item)))
                            }
                        } else {
                            applied.add(summaryOfItem(draft.addText(params)))
                        }
                    }
                    "update_item" -> {
                        val ids = targetItemIds.ifEmpty { listOfNotNull(params.strVal("item_id")) }
                        if (ids.isEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", "update_item 缺少 item_id")
                        val payload = if (params.containsKey("item_id")) JsonObject(params - "item_id") else params
                        for (id in ids) applied.add(summaryOfItem(draft.updateItem(id, payload)))
                    }
                    "delete_item" -> {
                        val ids = targetItemIds.ifEmpty { listOfNotNull(params.strVal("item_id")) }
                        if (ids.isEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", "delete_item 缺少 item_id")
                        val mode = params.strVal("mode") ?: "lift"
                        for (id in ids) applied.add(draft.deleteItem(id, mode))
                    }
                    "add_track" -> {
                        val type = params.strVal("type") ?: throw EditingException("EDITING_TRACK_TYPE_INVALID", "add_track 需要 type")
                        applied.add(draft.addTrack(type, params.strVal("name"), params.intVal("index")))
                    }
                    "move_item_to_track" -> {
                        val id = targetItemIds.firstOrNull() ?: params.strVal("item_id")
                            ?: throw EditingException("EDITING_VALIDATION_FAILED", "move_item_to_track 缺少 item_id")
                        val trackId = params.strVal("track_id")
                            ?: throw EditingException("EDITING_VALIDATION_FAILED", "move_item_to_track 缺少 track_id")
                        applied.add(summaryOfItem(draft.moveItemToTrack(id, trackId, params.intVal("timeline_start_ms"))))
                    }
                    else -> throw EditingException(
                        "EDITING_OPERATION_UNSUPPORTED",
                        "不支持的 operation：$name（Android 轻量版支持：${SUPPORTED_OPERATIONS.joinToString(", ")}）",
                    )
                }
            }
        } catch (e: EditingException) {
            repository.appendEvent(
                job.id,
                "editor.tool_error",
                payload = buildJsonObject {
                    put("tool", "execute_operations")
                    put("code", e.code)
                    put("message", e.message.take(200))
                },
            )
            return errorJson(e.code, e.message)
        }
        working.adopt(draft)
        docs.saveDraft(project.id, draftId, working.doc)
        val summary = EditingDocuments.timelineSummary(working.doc)
        repository.appendEvent(
            job.id,
            "draft.updated",
            payload = buildJsonObject {
                put("tool", "execute_operations")
                put("revision", summary.intVal("revision") ?: 1)
                put("operation_count", operations.size)
                put("item_count", (summary.arrVal("items") ?: JsonArray(emptyList())).size)
            },
        )
        return buildJsonObject {
            put("ok", true)
            put("applied", JsonArray(applied))
            put("sequence_revision", summary.intVal("revision") ?: 1)
            put("timeline_summary", summary)
        }
    }

    private fun applyEditorText(
        project: ProjectRecord,
        job: AgentTurnRecord,
        draftId: String,
        working: WorkingTimeline,
        args: JsonObject,
    ): JsonObject {
        val draft = working.copy()
        val applied = ArrayList<JsonObject>()
        try {
            val itemsArray = args.arrVal("items")
            if (itemsArray != null && !itemsArray.isEmpty()) {
                for ((index, element) in itemsArray.withIndex()) {
                    val item = element as? JsonObject ?: throw EditingException("EDITING_VALIDATION_FAILED", "items 第 ${index + 1} 项不是对象")
                    applied.add(summaryOfItem(draft.addText(item)))
                }
            } else {
                applied.add(summaryOfItem(draft.addText(args)))
            }
        } catch (e: EditingException) {
            repository.appendEvent(job.id, "editor.tool_error", payload = buildJsonObject { put("tool", "add_text"); put("code", e.code); put("message", e.message.take(200)) })
            return errorJson(e.code, e.message)
        }
        working.adopt(draft)
        docs.saveDraft(project.id, draftId, working.doc)
        val summary = EditingDocuments.timelineSummary(working.doc)
        repository.appendEvent(job.id, "draft.updated", payload = buildJsonObject { put("tool", "add_text"); put("revision", summary.intVal("revision") ?: 1) })
        return buildJsonObject {
            put("ok", true)
            put("created", JsonArray(applied))
            put("sequence_revision", summary.intVal("revision") ?: 1)
        }
    }

    private fun applyEditorTrack(
        project: ProjectRecord,
        job: AgentTurnRecord,
        draftId: String,
        working: WorkingTimeline,
        args: JsonObject,
    ): JsonObject {
        val draft = working.copy()
        val track: JsonObject
        try {
            val type = args.strVal("type") ?: throw EditingException("EDITING_TRACK_TYPE_INVALID", "add_track 需要 type（video/audio/subtitle/overlay）")
            track = draft.addTrack(type, args.strVal("name"), args.intVal("index"))
        } catch (e: EditingException) {
            repository.appendEvent(job.id, "editor.tool_error", payload = buildJsonObject { put("tool", "add_track"); put("code", e.code); put("message", e.message.take(200)) })
            return errorJson(e.code, e.message)
        }
        working.adopt(draft)
        docs.saveDraft(project.id, draftId, working.doc)
        val summary = EditingDocuments.timelineSummary(working.doc)
        repository.appendEvent(job.id, "draft.updated", payload = buildJsonObject { put("tool", "add_track"); put("revision", summary.intVal("revision") ?: 1) })
        return buildJsonObject {
            put("ok", true)
            put("track_id", track.strVal("id") ?: "")
            put("type", track.strVal("type") ?: "")
            put("name", track.strVal("name") ?: "")
            put("sequence_revision", summary.intVal("revision") ?: 1)
        }
    }

    // --- keep / discard draft -----------------------------------------------

    fun keepDraft(projectId: String, draftId: String): JsonObject {
        ensureStarted()
        val draft = docs.loadDraft(projectId, draftId) ?: throw AgentNotFoundException("草稿不存在或已失效")
        val issues = EditingDocuments.validate(draft)
        if (issues.isNotEmpty()) throw AgentValidationException("草稿未通过校验：" + issues.take(3).joinToString("；"))
        val kept = docs.keepDraft(projectId, draftId) ?: throw AgentValidationException("保留草稿失败")
        ChangeLog(docs.editingDir(projectId)).append(
            actor = "user",
            op = "keep_draft",
            summary = "保留草稿到正式时间线",
            scope = "formal",
            docRevision = kept.objVal("meta")?.intVal("revision") ?: 1,
            sequenceRevision = EditingDocuments.firstSequence(kept)?.intVal("revision"),
            draftId = draftId,
        )
        repository.clearSessionDraftRef(projectId, draftId)
        val job = repository.findJobByDraftId(projectId, draftId)
        val artifactId = AgentRead.parseObject(job?.resultJson).strVal("artifact_id")
        if (artifactId != null) repository.updateArtifact(artifactId, status = "applied", applied = true)
        job?.sessionId?.let { sessionId ->
            repository.updateSession(sessionId, setDraft = true, activeDraftId = null)
            repository.addMessage(
                sessionId,
                "assistant",
                "已保留草稿并写入时间线。",
                structured = buildJsonObject {
                    put("type", "draft_kept")
                    put("draft_id", draftId)
                },
                artifactIds = listOfNotNull(artifactId),
            )
        }
        val projection = docs.projection(projectId, null)?.first ?: throw AgentValidationException("无法读取时间线")
        return buildJsonObject {
            put("kept", true)
            put("draft_id", draftId)
            put("revision", kept.objVal("meta")?.intVal("revision") ?: 1)
            put("project", projection)
        }
    }

    fun discardDraft(projectId: String, draftId: String): JsonObject {
        ensureStarted()
        val deleted = docs.deleteDraft(projectId, draftId)
        if (deleted) {
            ChangeLog(docs.editingDir(projectId)).append(
                actor = "user",
                op = "discard_draft",
                summary = "丢弃草稿，恢复正式时间线",
                scope = "formal",
                docRevision = null,
                sequenceRevision = null,
                draftId = draftId,
            )
        }
        repository.clearSessionDraftRef(projectId, draftId)
        val job = repository.findJobByDraftId(projectId, draftId)
        if (!deleted && job == null) throw AgentNotFoundException("草稿不存在或已失效")
        val artifactId = AgentRead.parseObject(job?.resultJson).strVal("artifact_id")
        if (artifactId != null) repository.updateArtifact(artifactId, status = "discarded")
        job?.sessionId?.let { sessionId ->
            repository.updateSession(sessionId, setDraft = true, activeDraftId = null)
            repository.addMessage(
                sessionId,
                "assistant",
                "已丢弃本次 AI 草稿，时间线保持原样。",
                structured = buildJsonObject {
                    put("type", "draft_discarded")
                    put("draft_id", draftId)
                },
                artifactIds = listOfNotNull(artifactId),
            )
        }
        return buildJsonObject {
            put("discarded", true)
            put("draft_id", draftId)
        }
    }

    // --- chat plumbing ------------------------------------------------------

    private fun ensureNotCancelled(turnId: String) {
        if (cancelFlags.contains(turnId) || repository.isCancelRequested(turnId)) throw TurnCancelledException()
    }

    private fun userContent(text: String): JsonObject = buildJsonObject {
        put("role", "user")
        put("content", text)
    }

    private fun assistantContent(text: String): JsonObject = buildJsonObject {
        put("role", "assistant")
        put("content", text)
    }

    private fun errorJson(code: String, message: String): JsonObject = buildJsonObject {
        put("ok", false)
        put("error", buildJsonObject {
            put("code", code)
            put("message", message)
        })
    }

    private fun requestDecision(jobId: String, purpose: String, system: String, conversation: MutableList<JsonObject>): AgentDecision {
        var repairs = 0
        while (true) {
            ensureNotCancelled(jobId)
            val raw = agentChat(purpose, system, conversation)
            val decision = try {
                AgentProtocol.parse(raw)
            } catch (e: AgentProtocolException) {
                if (repairs >= 2) throw e
                repairs += 1
                repository.incrementRepairCount(jobId)
                conversation.add(assistantContent(raw))
                conversation.add(userContent(AgentProtocol.repairMessage(e.message ?: "JSON 解析失败")))
                continue
            }
            conversation.add(assistantContent(raw))
            return decision
        }
    }

    private fun agentChat(purpose: String, system: String, conversation: List<JsonObject>): String {
        val messages = buildJsonArray {
            add(buildJsonObject {
                put("role", "system")
                put("content", system)
            })
            conversation.forEach { add(it) }
        }
        val params = settings.getParams(purpose)
        val temperature = params.doubleVal("temperature") ?: if (purpose == "editor") 0.2 else 0.4
        val maxTokens = params.intVal("max_output_tokens") ?: 4096
        return cloud.chatMessages(purpose, messages, temperature = temperature, maxTokens = maxTokens)
    }

    private fun composeSystem(basePrompt: String, tools: List<JsonObject>, note: String): String {
        val catalog = JsonArray(tools.map { tool ->
            buildJsonObject {
                put("name", tool.strVal("name") ?: "")
                put("description", (tool.strVal("description") ?: "").take(1200))
                tool["parameters"]?.let { put("parameters", it) }
            }
        })
        return buildString {
            append(basePrompt.trim())
            append("\n\n")
            append(contract.decisionText())
            append("\n\n可用工具（JSON Schema；只允许调用以下工具）：\n")
            append(catalog.toString())
            append("\n\n")
            append(note)
        }
    }

    // --- artifact normalization --------------------------------------------

    private fun stringList(array: JsonArray?): List<String> =
        array?.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content } ?: emptyList()

    private fun normalizeStoryboard(args: JsonObject): JsonObject {
        val now = TimeUtil.nowIso()
        val beatsArray = args.arrVal("beats") ?: throw EditingException("EDITING_VALIDATION_FAILED", "故事板需要 beats 数组")
        if (beatsArray.isEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", "故事板 beats 不能为空")
        val beats = ArrayList<JsonObject>()
        var autoOrder = 0
        for ((index, element) in beatsArray.withIndex()) {
            val beat = element as? JsonObject ?: throw EditingException("EDITING_VALIDATION_FAILED", "第 ${index + 1} 个 beat 不是对象")
            autoOrder += 1
            val purpose = (beat.strVal("purpose") ?: "").trim()
            if (purpose.isEmpty()) throw EditingException("EDITING_VALIDATION_FAILED", "第 ${index + 1} 个 beat 缺少 purpose")
            val rangeArray = beat.arrVal("duration_range_ms")
            var low: Int
            var high: Int
            if (rangeArray != null && rangeArray.size >= 2) {
                low = (rangeArray[0] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
                high = (rangeArray[1] as? JsonPrimitive)?.content?.toIntOrNull() ?: 0
            } else {
                val target = beat.intVal("duration_target_ms") ?: 0
                if (target <= 0) throw EditingException("EDITING_VALIDATION_FAILED", "第 ${index + 1} 个 beat 缺少 duration_range_ms 或 duration_target_ms")
                val margin = max(1000, (target * 0.1).roundToInt())
                low = max(1000, target - margin)
                high = target + margin
            }
            low = max(500, low)
            if (high <= low) high = low + 1000
            val role = beat.strVal("narrative_role")?.takeIf { it in setOf("hook", "build", "turn", "payoff", "outro") }
            val beatId = beat.strVal("id")?.takeIf { it.isNotBlank() && it.length <= 64 } ?: EditingIds.beat()
            beats.add(buildJsonObject {
                put("id", beatId)
                put("order", beat.intVal("order") ?: autoOrder)
                put("purpose", purpose.take(120))
                put("duration_range_ms", buildJsonArray {
                    add(JsonPrimitive(low))
                    add(JsonPrimitive(high))
                })
                put("duration_target_ms", beat.intVal("duration_target_ms")?.takeIf { it > 0 } ?: ((low + high) / 2))
                role?.let { put("narrative_role", it) }
                beat.strVal("notes")?.let { put("notes", it.take(300)) }
                put("preferred_asset_ids", JsonArray(stringList(beat.arrVal("preferred_asset_ids")).map { JsonPrimitive(it) }))
                put("locked_asset_ids", JsonArray(stringList(beat.arrVal("locked_asset_ids")).map { JsonPrimitive(it) }))
                put("must_include", JsonArray(stringList(beat.arrVal("must_include")).map { JsonPrimitive(it) }))
                put("must_avoid", JsonArray(stringList(beat.arrVal("must_avoid")).map { JsonPrimitive(it) }))
            })
        }
        val beatMidSum = beats.sumOf { it.intVal("duration_target_ms") ?: 0 }
        val target = args.intVal("target_duration_ms")?.takeIf { it > 0 } ?: beatMidSum.takeIf { it > 0 } ?: 15000
        val explicitRange = args.arrVal("duration_range_ms")?.takeIf { it.size >= 2 }?.let { array ->
            val low = (array[0] as? JsonPrimitive)?.content?.toIntOrNull()
            val high = (array[1] as? JsonPrimitive)?.content?.toIntOrNull()
            if (low != null && high != null && high > low) low to high else null
        }
        val range = explicitRange ?: run {
            val margin = max(1000, (target * 0.1).roundToInt())
            max(1000, target - margin) to (target + margin)
        }
        val id = args.strVal("storyboard_id")?.takeIf { Regex("^sbd_[a-f0-9]{12}$").matches(it) } ?: EditingIds.storyboard()
        return buildJsonObject {
            put("id", id)
            put("name", (args.strVal("name")?.takeIf { it.isNotBlank() } ?: "导演故事板").take(120))
            put("revision", 1)
            put("mode", "beats")
            put("status", "draft")
            put("brief", (args.strVal("brief") ?: "").take(600))
            put("platform", (args.strVal("platform") ?: "").take(60))
            put("target_duration_ms", target)
            put("duration_range_ms", buildJsonArray {
                add(JsonPrimitive(range.first))
                add(JsonPrimitive(range.second))
            })
            put("constraints", args.objVal("constraints") ?: buildJsonObject { })
            put("beats", JsonArray(beats))
            put("created_at", now)
            put("updated_at", now)
        }
    }

    private fun normalizeShotsList(args: JsonObject, doc: JsonObject): JsonObject {
        val itemsArray = args.arrVal("items") ?: throw EditingException("EDITING_SHOTS_LIST_INVALID", "shotsList 需要 items 数组")
        if (itemsArray.isEmpty()) throw EditingException("EDITING_SHOTS_LIST_INVALID", "shotsList items 不能为空")
        val assets = (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .associateBy { it.strVal("id") ?: "" }
        val normalized = ArrayList<JsonObject>()
        var total = 0
        for ((index, element) in itemsArray.withIndex()) {
            val item = element as? JsonObject ?: throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段不是对象")
            val assetId = item.strVal("asset_id") ?: throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段缺少 asset_id")
            val asset = assets[assetId] ?: throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段素材不存在：$assetId")
            val inMs = item.intVal("source_in_ms") ?: 0
            val speed = item.doubleVal("speed") ?: 1.0
            if (speed < 0.25 || speed > 4.0) throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段 speed 超出 0.25–4.0")
            val outMs = item.intVal("source_out_ms") ?: run {
                val duration = item.intVal("duration_ms")
                    ?: throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段缺少 source_out_ms")
                inMs + ceil(duration * speed).toInt()
            }
            if (inMs < 0 || outMs <= inMs) throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段源区间非法")
            val assetType = asset.strVal("type") ?: "video"
            if (assetType == "audio") throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段是音频素材，镜头表只支持视频/图片素材")
            val known = asset.objVal("source")?.objVal("probe")?.intVal("duration_ms") ?: asset.objVal("analysis")?.intVal("duration_ms")
            if (assetType != "image" && known != null && outMs > known) {
                throw EditingException("EDITING_SHOTS_LIST_INVALID", "第 ${index + 1} 段源出点 $outMs ms 超过素材时长 $known ms")
            }
            val duration = ceil((outMs - inMs).toDouble() / speed).toInt()
            total += duration
            normalized.add(buildJsonObject {
                put("order", item.intVal("order") ?: (index + 1))
                put("key", item.strVal("key") ?: ("s" + (index + 1)))
                put("asset_id", assetId)
                put("source_in_ms", inMs)
                put("source_out_ms", outMs)
                put("speed", speed)
                put("duration_ms", duration)
                item.strVal("name")?.let { put("name", it.take(200)) }
                item.strVal("beat_id")?.let { put("beat_id", it) }
            })
        }
        val mode = if (args.strVal("mode") == "append") "append" else "replace"
        val target = args.intVal("target_duration_ms")?.takeIf { it > 0 } ?: total
        val summary = args.strVal("human_summary")?.takeIf { it.isNotBlank() }
            ?: ("镜头表：" + normalized.size + " 段，总时长 " + String.format(Locale.US, "%.1f", total / 1000.0) + " 秒")
        return buildJsonObject {
            put("kind", "shot_list")
            put("shot_list_id", EditingIds.shotList())
            put("name", (args.strVal("name") ?: "镜头表").take(120))
            put("mode", mode)
            put("target_duration_ms", target)
            put("items", JsonArray(normalized))
            put("notes", (args.strVal("notes") ?: "").take(400))
            put("human_summary", summary.take(200))
            args.objVal("constraints")?.let { put("constraints", it) }
            put("total_duration_ms", total)
        }
    }

    private fun normalizeInstruction(args: JsonObject): JsonObject {
        val operations = ArrayList<JsonObject>()
        fun appendOperation(element: JsonElement) {
            val obj = element as? JsonObject ?: throw EditingException("EDITING_VALIDATION_FAILED", "instruction operation 不是对象")
            val name = obj.strVal("operation") ?: obj.strVal("op")
                ?: throw EditingException("EDITING_VALIDATION_FAILED", "instruction 操作缺少 operation")
            if (name !in SUPPORTED_OPERATIONS) {
                throw EditingException(
                    "EDITING_OPERATION_UNSUPPORTED",
                    "不支持的 operation：$name（Android 轻量版支持：${SUPPORTED_OPERATIONS.joinToString(", ")}）",
                )
            }
            val params = operationParams(obj)
            operations.add(buildJsonObject {
                put("operation", name)
                obj.objVal("target")?.let { put("target", it) }
                put("params", params)
                obj.strVal("expected_outcome")?.let { put("expected_outcome", it.take(300)) }
            })
        }
        val operationsArray = args.arrVal("operations")
        if (operationsArray != null && !operationsArray.isEmpty()) {
            operationsArray.forEach { appendOperation(it) }
        } else if (args.strVal("operation") != null || args.strVal("op") != null) {
            appendOperation(args)
        } else {
            throw EditingException("EDITING_VALIDATION_FAILED", "instruction 需要 operation 或 operations")
        }
        val goal = (args.strVal("goal") ?: args.strVal("human_summary") ?: "局部修改").take(200)
        return buildJsonObject {
            put("kind", "instruction")
            put("goal", goal)
            put("human_summary", (args.strVal("human_summary") ?: goal).take(200))
            args.strVal("supersedes_artifact_id")?.let { put("supersedes_artifact_id", it) }
            args.objVal("constraints")?.let { put("constraints", it) }
            put("operations", JsonArray(operations))
        }
    }

    private fun buildDraftSummary(kind: String, timeline: JsonObject, report: JsonObject): String {
        val clips = timeline.intVal("video_clip_count") ?: 0
        val subtitles = timeline.intVal("subtitle_count") ?: 0
        val seconds = String.format(Locale.US, "%.1f", (timeline.intVal("duration_ms") ?: 0) / 1000.0)
        val reportSummary = report.strVal("summary")?.trim()?.takeIf { it.isNotBlank() }
        return when (kind) {
            "instruction" -> reportSummary ?: "已完成局部修改：$clips 个片段、$subtitles 条字幕，总时长 $seconds 秒"
            else -> {
                val base = "已完成粗剪草稿：$clips 个片段、$subtitles 条字幕，总时长 $seconds 秒"
                if (reportSummary != null) "$base（$reportSummary）" else base
            }
        }
    }

    private companion object {
        const val TAG = "StoryForgeAgent"
        val READ_TOOLS = setOf(
            "get_project_brief",
            "list_assets",
            "get_asset_cards",
            "probe_asset",
            "read_timeline_summary",
            "read_storyboard",
            "read_item",
        )
        val EMIT_TOOLS = setOf("emit_storyboard", "emit_shots_list", "emit_instruction")
        val DIRECTOR_TOOL_NAMES = READ_TOOLS + EMIT_TOOLS + setOf("ask_user")
        val EDITOR_TOOL_NAMES = READ_TOOLS + setOf("execute_operations", "add_text", "add_track", "report_stage")
        val SUPPORTED_OPERATIONS = setOf("add_item", "update_item", "delete_item", "add_track", "add_text", "move_item_to_track")
        const val DIRECTOR_RUNTIME_NOTE = "当前运行在 StoryForge Android 轻量版（导演）：只提供上述工具；素材信息用 get_project_brief / list_assets / get_asset_cards / probe_asset 读取；你只负责产出故事板、镜头表或局部修改指令（emit/ask/done），时间线由后续剪辑阶段以草稿产出。不要调用列表之外的工具，不要输出 Markdown 或代码块，每次只输出一个 JSON 决策对象。"
        const val EDITOR_RUNTIME_NOTE = "当前运行在 StoryForge Android 轻量版（剪辑）：只提供上述工具；execute_operations 仅支持 operation：add_item / update_item / delete_item / add_track / add_text / move_item_to_track（参数同 PC 同名操作：add_item 用 kind=clip、asset_id、source_in_ms、source_out_ms、timeline_start_ms、beat_id；delete_item 用 item_id 或 target.item_ids 与 mode=lift|ripple）；不支持的效果、转场、变速曲线、音效库、BGM 素材库请跳过；一次 execute_operations 传完整 operations 数组；完成后必须调用 report_stage。不要输出 Markdown 或代码块，每次只输出一个 JSON 决策对象。"
    }

}
