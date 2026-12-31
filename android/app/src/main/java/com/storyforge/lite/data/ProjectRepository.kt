package com.storyforge.lite.data

import android.content.ContentValues
import android.database.Cursor
import com.storyforge.lite.core.Ids
import com.storyforge.lite.core.TimeUtil

data class ProjectRecord(
    val id: String,
    val name: String,
    val status: String,
    val orientation: String,
    val agentMode: String?,
    val createdAt: String,
    val updatedAt: String,
)

data class MediaRecord(
    val id: String,
    val projectId: String,
    val fileName: String,
    val filePath: String,
    val fileType: String,
    val fileSize: Long,
    val contentSha256: String?,
    val createdAt: String,
)

data class ProjectView(val project: ProjectRecord, val media: List<MediaRecord>)

class ProjectRepository(
    private val paths: StoryForgePaths,
    private val database: AppDatabase,
) {
    @Synchronized
    fun listProjects(): List<ProjectView> {
        val db = database.readableDatabase
        val projects = mutableListOf<ProjectRecord>()
        db.rawQuery(
            "SELECT id, name, status, orientation, agent_mode, created_at, updated_at " +
                "FROM projects ORDER BY updated_at DESC, created_at DESC",
            null,
        ).use { cursor ->
            while (cursor.moveToNext()) projects += cursor.toProject()
        }
        return projects.map { ProjectView(it, listMedia(it.id)) }
    }

    fun getProjectView(projectId: String): ProjectView? {
        val project = getProject(projectId) ?: return null
        return ProjectView(project, listMedia(projectId))
    }

    fun getProject(projectId: String): ProjectRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, name, status, orientation, agent_mode, created_at, updated_at " +
                "FROM projects WHERE id = ?",
            arrayOf(projectId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toProject() else null
        }
    }

    fun listMedia(projectId: String): List<MediaRecord> {
        val result = mutableListOf<MediaRecord>()
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, file_name, file_path, file_type, file_size, content_sha256, created_at " +
                "FROM media_files WHERE project_id = ? ORDER BY created_at ASC, id ASC",
            arrayOf(projectId),
        ).use { cursor ->
            while (cursor.moveToNext()) result += cursor.toMedia()
        }
        return result
    }

    fun findMedia(projectId: String, mediaId: String): MediaRecord? {
        database.readableDatabase.rawQuery(
            "SELECT id, project_id, file_name, file_path, file_type, file_size, content_sha256, created_at " +
                "FROM media_files WHERE project_id = ? AND id = ?",
            arrayOf(projectId, mediaId),
        ).use { cursor ->
            return if (cursor.moveToFirst()) cursor.toMedia() else null
        }
    }

    fun countProjects(): Int {
        database.readableDatabase.rawQuery("SELECT COUNT(*) FROM projects", null).use { cursor ->
            return if (cursor.moveToFirst()) cursor.getInt(0) else 0
        }
    }

    @Synchronized
    fun createProject(name: String, orientation: String, agentMode: String?): ProjectView {
        val id = Ids.project()
        val now = TimeUtil.nowIso()
        paths.ensureProjectStructure(id)
        val values = ContentValues().apply {
            put("id", id)
            put("name", name)
            put("status", "created")
            put("orientation", orientation)
            if (agentMode != null) put("agent_mode", agentMode) else putNull("agent_mode")
            put("created_at", now)
            put("updated_at", now)
        }
        try {
            database.writableDatabase.insertOrThrow("projects", null, values)
        } catch (error: Exception) {
            paths.removeProjectDirectory(id)
            throw error
        }
        return ProjectView(ProjectRecord(id, name, "created", orientation, agentMode, now, now), emptyList())
    }

    /** 仅更新现有 projects 表的名称与 updated_at（不改 schema）；项目不存在返回 null。 */
    @Synchronized
    fun renameProject(projectId: String, name: String): ProjectRecord? {
        val existing = getProject(projectId) ?: return null
        val now = TimeUtil.nowIso()
        val updated = database.writableDatabase.update(
            "projects",
            ContentValues().apply {
                put("name", name)
                put("updated_at", now)
            },
            "id = ?",
            arrayOf(projectId),
        )
        if (updated <= 0) return null
        return existing.copy(name = name, updatedAt = now)
    }

    @Synchronized
    fun deleteProject(projectId: String): Boolean {
        val db = database.writableDatabase
        val exists = getProject(projectId) != null
        if (!exists) return false
        db.beginTransaction()
        try {
            db.execSQL(
                "DELETE FROM director_events WHERE job_id IN (SELECT id FROM director_jobs WHERE project_id = ?)",
                arrayOf(projectId),
            )
            db.delete("director_artifacts", "project_id = ?", arrayOf(projectId))
            db.execSQL(
                "DELETE FROM director_messages WHERE session_id IN (SELECT id FROM director_sessions WHERE project_id = ?)",
                arrayOf(projectId),
            )
            db.delete("director_jobs", "project_id = ?", arrayOf(projectId))
            db.delete("director_sessions", "project_id = ?", arrayOf(projectId))
            db.delete("analysis_chunks", "project_id = ?", arrayOf(projectId))
            db.execSQL(
                "DELETE FROM analysis_documents WHERE run_id IN (SELECT id FROM analysis_runs WHERE project_id = ?)",
                arrayOf(projectId),
            )
            db.delete("analysis_runs", "project_id = ?", arrayOf(projectId))
            db.delete("media_files", "project_id = ?", arrayOf(projectId))
            db.delete("projects", "id = ?", arrayOf(projectId))
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        paths.removeProjectDirectory(projectId)
        return true
    }

    @Synchronized
    fun deleteMedia(projectId: String, mediaId: String): Boolean {
        val media = findMedia(projectId, mediaId) ?: return false
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            db.delete("media_files", "project_id = ? AND id = ?", arrayOf(projectId, mediaId))
            db.update(
                "projects",
                ContentValues().apply { put("updated_at", TimeUtil.nowIso()) },
                "id = ?",
                arrayOf(projectId),
            )
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        paths.resolveProjectFile(projectId, media.filePath)?.delete()
        return true
    }

    @Synchronized
    fun addUploadedMedia(
        project: ProjectRecord,
        fileName: String,
        relativePath: String,
        fileType: String,
        fileSize: Long,
        sha256: String,
    ): MediaRecord {
        val now = TimeUtil.nowIso()
        val media = MediaRecord(
            id = Ids.media(),
            projectId = project.id,
            fileName = fileName,
            filePath = relativePath,
            fileType = fileType,
            fileSize = fileSize,
            contentSha256 = sha256,
            createdAt = now,
        )
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            db.insertOrThrow(
                "media_files",
                null,
                ContentValues().apply {
                    put("id", media.id)
                    put("project_id", project.id)
                    put("file_name", media.fileName)
                    put("file_path", media.filePath)
                    put("file_type", media.fileType)
                    put("file_size", media.fileSize)
                    put("content_sha256", media.contentSha256)
                    put("created_at", media.createdAt)
                },
            )
            db.update(
                "projects",
                ContentValues().apply {
                    put("status", "uploaded")
                    put("updated_at", now)
                },
                "id = ?",
                arrayOf(project.id),
            )
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return media
    }

    /**
     * Inserts a generated media row (recording / TTS audio). Unlike [addUploadedMedia] this never
     * overwrites the project status; only projects.updated_at is touched.
     */
    @Synchronized
    fun addGeneratedMedia(
        project: ProjectRecord,
        fileName: String,
        relativePath: String,
        fileType: String,
        fileSize: Long,
        sha256: String,
    ): MediaRecord {
        val now = TimeUtil.nowIso()
        val media = MediaRecord(
            id = Ids.media(),
            projectId = project.id,
            fileName = fileName,
            filePath = relativePath,
            fileType = fileType,
            fileSize = fileSize,
            contentSha256 = sha256,
            createdAt = now,
        )
        val db = database.writableDatabase
        db.beginTransaction()
        try {
            db.insertOrThrow(
                "media_files",
                null,
                ContentValues().apply {
                    put("id", media.id)
                    put("project_id", project.id)
                    put("file_name", media.fileName)
                    put("file_path", media.filePath)
                    put("file_type", media.fileType)
                    put("file_size", media.fileSize)
                    put("content_sha256", media.contentSha256)
                    put("created_at", media.createdAt)
                },
            )
            db.update(
                "projects",
                ContentValues().apply { put("updated_at", now) },
                "id = ?",
                arrayOf(project.id),
            )
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return media
    }

    private fun Cursor.toProject(): ProjectRecord = ProjectRecord(
        id = getString(0),
        name = getString(1),
        status = getString(2),
        orientation = getString(3),
        agentMode = if (isNull(4)) null else getString(4),
        createdAt = getString(5),
        updatedAt = getString(6),
    )

    private fun Cursor.toMedia(): MediaRecord = MediaRecord(
        id = getString(0),
        projectId = getString(1),
        fileName = getString(2),
        filePath = getString(3),
        fileType = getString(4),
        fileSize = getLong(5),
        contentSha256 = if (isNull(6)) null else getString(6),
        createdAt = getString(7),
    )
}
