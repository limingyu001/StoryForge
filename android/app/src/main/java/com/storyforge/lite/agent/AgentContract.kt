package com.storyforge.lite.agent

import android.content.Context
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

/** Reads the PC-exported agent-contract.json snapshot bundled at assets/contracts/. */
class AgentContract(context: Context) {
    private val appContext = context.applicationContext
    private val json = Json { ignoreUnknownKeys = true }

    val root: JsonObject by lazy {
        appContext.assets.open("contracts/agent-contract.json").bufferedReader(Charsets.UTF_8).use { reader ->
            json.parseToJsonElement(reader.readText()) as JsonObject
        }
    }

    val promptVersion: String get() = root.strVal("prompt_version") ?: "unknown"
    val maxSteps: Int get() = root.intVal("prompt_snapshot_max_steps") ?: 10

    fun directorPrompt(): String = root.objVal("prompts")?.strVal("director") ?: ""

    fun editorPrompt(stage: String): String {
        val editor = root.objVal("prompts")?.objVal("editor")
        return editor?.strVal(stage) ?: editor?.strVal("first_cut") ?: ""
    }

    fun decisionText(): String = root.objVal("protocol")?.strVal("decision_text") ?: ""

    fun directorTools(): List<JsonObject> =
        root.objVal("tools")?.arrVal("director")?.mapNotNull { it as? JsonObject } ?: emptyList()

    fun editorTools(stage: String): List<JsonObject> {
        val editor = root.objVal("tools")?.objVal("editor")
        val list = editor?.arrVal(stage) ?: editor?.arrVal("first_cut") ?: return emptyList()
        return list.mapNotNull { it as? JsonObject }
    }
}
