package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonObject

/** Pure undo/redo stack helpers over document snapshots (persisted by EditingDocumentStore). */
object EditHistory {
    const val DEFAULT_LIMIT = 40

    data class Result(
        val undo: List<JsonObject>,
        val redo: List<JsonObject>,
        val restored: JsonObject,
    )

    fun push(undo: List<JsonObject>, current: JsonObject, limit: Int = DEFAULT_LIMIT): List<JsonObject> {
        val next = undo + current
        return if (next.size > limit) next.drop(next.size - limit) else next
    }

    fun undo(
        undo: List<JsonObject>,
        redo: List<JsonObject>,
        current: JsonObject,
        limit: Int = DEFAULT_LIMIT,
    ): Result? {
        if (undo.isEmpty()) return null
        val restored = undo.last()
        val newUndo = undo.dropLast(1)
        val nextRedo = redo + current
        val trimmedRedo = if (nextRedo.size > limit) nextRedo.drop(nextRedo.size - limit) else nextRedo
        return Result(newUndo, trimmedRedo, restored)
    }

    fun redo(
        undo: List<JsonObject>,
        redo: List<JsonObject>,
        current: JsonObject,
        limit: Int = DEFAULT_LIMIT,
    ): Result? {
        if (redo.isEmpty()) return null
        val restored = redo.last()
        val newRedo = redo.dropLast(1)
        val nextUndo = push(undo, current, limit)
        return Result(nextUndo, newRedo, restored)
    }
}
