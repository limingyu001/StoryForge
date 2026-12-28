package com.storyforge.lite.data

import android.content.ContentValues
import android.database.sqlite.SQLiteDatabase
import com.storyforge.lite.core.TimeUtil

/**
 * Process-level recovery: tasks persisted as running/queued by a previous process can never still be alive.
 * Mark them failed with a readable message so a restart never leaves zombie "running" rows; interrupted
 * analysis runs also get index_status=failed and the affected project status is settled back to analyzed/uploaded.
 */
class JobReconciler(private val database: AppDatabase) {
    @Synchronized
    fun reconcileInterruptedRuns(): Int {
        val db = database.writableDatabase
        val now = TimeUtil.nowIso()
        var count = 0
        val affectedProjects = HashSet<String>()
        db.rawQuery(
            "SELECT DISTINCT project_id FROM analysis_runs WHERE engine_status IN ('queued', 'running')",
            null,
        ).use { cursor ->
            while (cursor.moveToNext()) affectedProjects.add(cursor.getString(0))
        }
        val analysis = ContentValues().apply {
            put("engine_status", "failed")
            put("index_status", "failed")
            put("stage", "failed")
            put("message", "应用进程曾被终止，分析任务已标记为中断")
            put("error", "PROCESS_INTERRUPTED")
            put("finished_at", now)
            put("updated_at", now)
        }
        count += db.update(
            "analysis_runs",
            analysis,
            "engine_status IN ('queued', 'running')",
            null,
        )
        val jobs = ContentValues().apply {
            put("status", "failed")
            put("error_code", "PROCESS_INTERRUPTED")
            put("error_message", "应用进程曾被终止，任务已标记为中断")
            put("finished_at", now)
            put("updated_at", now)
        }
        count += db.update(
            "director_jobs",
            jobs,
            "status IN ('queued', 'running')",
            null,
        )
        if (affectedProjects.isNotEmpty()) {
            db.beginTransaction()
            try {
                for (projectId in affectedProjects) {
                    val desired = desiredProjectStatus(db, projectId)
                    db.update(
                        "projects",
                        ContentValues().apply {
                            put("status", desired)
                            put("updated_at", now)
                        },
                        "id = ? AND status = 'analyzing'",
                        arrayOf(projectId),
                    )
                }
                db.setTransactionSuccessful()
            } finally {
                db.endTransaction()
            }
        }
        return count
    }

    private fun desiredProjectStatus(db: SQLiteDatabase, projectId: String): String {
        db.rawQuery(
            "SELECT COUNT(*) FROM analysis_runs WHERE project_id = ? AND engine_status IN ('queued', 'running')",
            arrayOf(projectId),
        ).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "analyzing"
        }
        db.rawQuery(
            "SELECT COUNT(*) FROM analysis_runs WHERE project_id = ? AND is_active = 1",
            arrayOf(projectId),
        ).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "analyzed"
        }
        db.rawQuery("SELECT COUNT(*) FROM media_files WHERE project_id = ?", arrayOf(projectId)).use { cursor ->
            if (cursor.moveToFirst() && cursor.getInt(0) > 0) return "uploaded"
        }
        return "created"
    }
}
