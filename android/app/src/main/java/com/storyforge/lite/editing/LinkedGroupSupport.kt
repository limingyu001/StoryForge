package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Pure helpers for EditingDocument 1.7 sequence.linked_groups[] (PC `LinkedGroup` model:
 * one `av` group with exactly one video clip and one audio clip from the same asset/source range).
 */
object LinkedGroupSupport {
    val ID_PATTERN = Regex("^lnk_[a-f0-9]{12}$")

    data class ItemInfo(
        val id: String,
        val kind: String,
        val trackId: String,
        val trackType: String,
        val assetId: String,
        val inMs: Int,
        val outMs: Int,
        val linkedGroupId: String?,
    )

    fun groupsOf(sequence: JsonObject): List<JsonObject> =
        (sequence.arrVal("linked_groups") ?: JsonArray(emptyList())).mapNotNull { it as? JsonObject }

    fun findGroup(sequence: JsonObject, groupId: String): JsonObject? =
        groupsOf(sequence).firstOrNull { it.strVal("id") == groupId }

    fun groupIdOf(item: JsonObject): String? =
        (item["linked_group_id"] as? JsonPrimitive)?.takeIf { it.isString }?.content

    fun validate(sequence: JsonObject, itemsById: Map<String, ItemInfo>): List<String> {
        val issues = ArrayList<String>()
        val element = sequence["linked_groups"]
        if (element == null || element is JsonNull) return issues
        if (element !is JsonArray) {
            issues.add("sequence.linked_groups 必须是数组")
            return issues
        }
        val seenGroupIds = HashSet<String>()
        val membership = HashMap<String, String>()
        for ((index, groupElement) in element.withIndex()) {
            val group = groupElement as? JsonObject
            if (group == null) {
                issues.add("sequence.linked_groups[$index] 含非对象项")
                continue
            }
            val groupId = group.strVal("id") ?: ""
            if (!ID_PATTERN.matches(groupId)) issues.add("联动组 id 非法：$groupId")
            if (!seenGroupIds.add(groupId)) issues.add("联动组 ID 重复：$groupId")
            val type = group.strVal("type") ?: "av"
            if (type != "av") issues.add("P1 只支持 av 联动组：$groupId")
            val itemIdsRaw = group.arrVal("item_ids")
            if (itemIdsRaw == null || itemIdsRaw.size != 2) {
                issues.add("联动组必须恰好包含两个片段：$groupId")
                continue
            }
            val itemIds = itemIdsRaw.mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content }
            if (itemIds.size != 2) {
                issues.add("联动组 item_ids 必须是两个字符串：$groupId")
                continue
            }
            if (itemIds[0] == itemIds[1]) {
                issues.add("联动组不能重复引用同一片段：$groupId")
            }
            if (group.strVal("created_at").isNullOrBlank()) issues.add("联动组缺少 created_at：$groupId")
            val members = ArrayList<ItemInfo>()
            var missing = false
            for (itemId in itemIds) {
                val prior = membership.put(itemId, groupId)
                if (prior != null && prior != groupId) issues.add("片段同时属于多个联动组：$itemId")
                val located = itemsById[itemId]
                if (located == null) {
                    issues.add("联动组引用的片段不存在：$itemId")
                    missing = true
                    continue
                }
                members.add(located)
            }
            if (missing || members.size != 2) continue
            if (members.any { it.kind != "clip" }) {
                issues.add("联动组只能包含 clip 片段：$groupId")
                continue
            }
            val video = members.filter { it.trackType == "video" }
            val audio = members.filter { it.trackType == "audio" }
            if (video.size != 1 || audio.size != 1) {
                issues.add("联动组必须包含一个视频片段和一个音频片段：$groupId")
                continue
            }
            val videoItem = video[0]
            val audioItem = audio[0]
            if (videoItem.assetId != audioItem.assetId) issues.add("联动组片段必须来自同一素材：$groupId")
            if (videoItem.inMs != audioItem.inMs || videoItem.outMs != audioItem.outMs) {
                issues.add("联动组片段必须使用同一素材区间：$groupId")
            }
            if (videoItem.linkedGroupId != groupId || audioItem.linkedGroupId != groupId) {
                issues.add("联动组与片段 linked_group_id 不一致：$groupId")
            }
        }
        for ((itemId, item) in itemsById) {
            if (item.linkedGroupId != null && itemId !in membership) {
                issues.add("片段引用的联动组不存在：$itemId")
            }
        }
        return issues
    }

    fun newGroup(groupId: String, videoItemId: String, audioItemId: String, nowIso: String): JsonObject =
        buildJsonObject {
            put("id", groupId)
            put("type", "av")
            put("item_ids", JsonArray(listOf(JsonPrimitive(videoItemId), JsonPrimitive(audioItemId))))
            put("created_at", nowIso)
        }
}
