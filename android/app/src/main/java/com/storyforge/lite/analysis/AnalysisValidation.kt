package com.storyforge.lite.analysis

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** Port of analysis_ingest.validate_documents (schema 2.0 detail + schema 1.0 index). */
object AnalysisValidation {
    fun validateDocuments(detail: JsonObject, index: JsonObject) {
        requireSchema(detail, "analysis_detail.json")
        requireSchema(index, "search_index.json")

        val scenes = detail["scenes"] as? JsonArray ?: throw RuntimeException("detail.scenes 必须是数组")
        val sceneIds = HashSet<String>()
        scenes.forEachIndexed { position, element ->
            val scene = element as? JsonObject ?: throw RuntimeException("detail.scenes[" + position + "] 必须是 JSON 对象")
            val sceneId = stringValue(scene["scene_id"])
            if (sceneId.isNullOrEmpty()) throw RuntimeException("detail.scenes[" + position + "] 缺少 scene_id")
            if (!sceneIds.add(sceneId)) throw RuntimeException("scene_id 重复：" + sceneId)
        }

        val dimensions = detail["dimensions"] as? JsonObject ?: throw RuntimeException("detail.dimensions 必须是 JSON 对象")
        val visual = dimensions["visual"] as? JsonObject ?: throw RuntimeException("detail.dimensions.visual 必须是 JSON 对象")
        val audio = dimensions["audio"] as? JsonObject ?: throw RuntimeException("detail.dimensions.audio 必须是 JSON 对象")
        val speech = dimensions["speech"] as? JsonObject ?: throw RuntimeException("detail.dimensions.speech 必须是 JSON 对象")
        (visual["segments"] as? JsonArray) ?: throw RuntimeException("detail.dimensions.visual.segments 必须是数组")
        val changes = (visual["changes"] as? JsonArray) ?: throw RuntimeException("detail.dimensions.visual.changes 必须是数组")
        val events = (audio["events"] as? JsonArray) ?: throw RuntimeException("detail.dimensions.audio.events 必须是数组")
        val utterances = (speech["utterances"] as? JsonArray) ?: throw RuntimeException("detail.dimensions.speech.utterances 必须是数组")

        val seenIds = HashSet<String>()
        for ((collection, key) in listOf(changes to "change_id", events to "event_id", utterances to "utterance_id")) {
            collection.forEachIndexed { position, element ->
                val item = element as? JsonObject ?: throw RuntimeException(key + "[" + position + "] 必须是 JSON 对象")
                val identifier = stringValue(item[key])
                if (identifier.isNullOrEmpty()) throw RuntimeException(key + " 缺少标识")
                if (!seenIds.add(identifier)) throw RuntimeException("分析 ID 重复：" + identifier)
            }
        }

        val moments = detail["key_moments"] as? JsonArray ?: throw RuntimeException("detail.key_moments 必须是数组")
        moments.forEachIndexed { position, element ->
            val moment = element as? JsonObject ?: throw RuntimeException("detail.key_moments[" + position + "] 必须是 JSON 对象")
            val momentId = stringValue(moment["moment_id"])
            if (momentId.isNullOrEmpty()) throw RuntimeException("key_moments[" + position + "] 缺少 moment_id")
            if (!seenIds.add(momentId)) throw RuntimeException("分析 ID 重复：" + momentId)
            val reference = stringValue(moment["detail_ref"])
            if (!reference.isNullOrEmpty() && AnalysisJson.resolvePointer(detail, reference) == null) {
                throw RuntimeException("key_moments[" + position + "].detail_ref 无法解析：" + reference)
            }
        }

        val indexScenes = index["scenes"] as? JsonArray ?: throw RuntimeException("index.scenes 必须是数组")
        indexScenes.forEachIndexed { position, element ->
            val scene = element as? JsonObject ?: throw RuntimeException("index.scenes[" + position + "] 必须是 JSON 对象")
            val reference = stringValue(scene["detail_ref"])
            if (!reference.isNullOrEmpty() && AnalysisJson.resolvePointer(detail, reference) == null) {
                throw RuntimeException("index.scenes[" + position + "].detail_ref 无法解析：" + reference)
            }
        }
    }

    private fun requireSchema(document: JsonObject, label: String) {
        val schema = stringValue(document["schema_version"])
        if (schema.isNullOrEmpty()) throw RuntimeException(label + " 缺少 schema_version")
    }

    private fun stringValue(element: kotlinx.serialization.json.JsonElement?): String? {
        val primitive = element as? JsonPrimitive ?: return null
        if (!primitive.isString) return null
        return primitive.content
    }
}
