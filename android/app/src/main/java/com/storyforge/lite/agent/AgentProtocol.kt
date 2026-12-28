package com.storyforge.lite.agent

import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

class AgentProtocolException(message: String) : Exception(message)

data class AgentDecision(
    val action: String,
    val tool: String? = null,
    val arguments: JsonObject = JsonObject(emptyMap()),
    val question: JsonObject? = null,
    val report: JsonObject? = null,
    val message: String = "",
    val reason: String = "",
    val raw: String = "",
)

/** Port of PC app.agent.protocol: strict decision JSON envelope shared by director and editor loops. */
object AgentProtocol {
    private val ACTIONS = setOf("tool", "emit", "ask", "report", "done")

    fun parse(content: String): AgentDecision {
        val payload = AnalysisJson.parseLooseObject(content)
            ?: throw AgentProtocolException("模型输出不是 JSON 对象")
        var action = (payload.strVal("action") ?: "").trim().lowercase()
        if (action.isEmpty()) {
            action = when {
                !payload.strVal("tool").isNullOrBlank() -> "tool"
                payload["question"] != null -> "ask"
                payload["report"] != null -> "report"
                !payload.strVal("message").isNullOrBlank() -> "done"
                else -> ""
            }
        }
        if (action == "tool_call" || action == "call_tool") action = "tool"
        if (action == "finish" || action == "complete") action = "done"
        if (action !in ACTIONS) {
            throw AgentProtocolException(
                "未知 action：${action.ifEmpty { "<empty>" }}；允许 tool / emit / ask / report / done",
            )
        }
        var arguments = payload["arguments"] as? JsonObject
            ?: payload["args"] as? JsonObject
            ?: payload["input"] as? JsonObject
        if (arguments == null) {
            val rawArgs = payload["arguments"] ?: payload["args"] ?: payload["input"]
            val text = (rawArgs as? JsonPrimitive)?.takeIf { it.isString }?.content
            if (!text.isNullOrBlank()) {
                arguments = runCatching { AnalysisJson.parseLooseObject(text) }.getOrNull()
            }
        }
        if (arguments == null) arguments = JsonObject(emptyMap())

        val tool = (payload.strVal("tool") ?: payload.strVal("name"))?.trim()?.takeIf { it.isNotEmpty() }
        if ((action == "tool" || action == "emit") && tool == null) {
            throw AgentProtocolException("tool/emit 决策缺少 tool 名称")
        }

        val question: JsonObject? = when (val q = payload["question"]) {
            is JsonObject -> q
            else -> if (action == "ask") {
                val text = (q as? JsonPrimitive)?.content ?: payload.strVal("message") ?: ""
                JsonObject(mapOf("text" to JsonPrimitive(text)))
            } else null
        }
        val report: JsonObject? = when (val rep = payload["report"]) {
            is JsonObject -> rep
            null -> if (action == "report") {
                JsonObject(mapOf("summary" to JsonPrimitive(payload.strVal("message") ?: "")))
            } else null
            is JsonPrimitive -> if (action == "report") JsonObject(mapOf("summary" to JsonPrimitive(rep.content))) else null
            else -> null
        }
        return AgentDecision(
            action = action,
            tool = tool,
            arguments = arguments,
            question = question,
            report = report,
            message = payload.strVal("message") ?: "",
            reason = payload.strVal("reason") ?: "",
            raw = content.trim(),
        )
    }

    fun repairMessage(error: String): String =
        "上一条输出无法解析，错误：$error。请只输出一个 JSON 对象，不要 Markdown、不要解释；格式必须是 " +
            "{\"action\":\"tool\",\"tool\":\"工具名\",\"arguments\":{...}} 或 " +
            "{\"action\":\"emit\",\"tool\":\"emit_storyboard\",\"arguments\":{...}} 或 " +
            "{\"action\":\"report\",\"report\":{...}} 或 {\"action\":\"done\",\"message\":\"...\"}。"
}
