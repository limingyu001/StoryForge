package com.storyforge.lite.data

import android.content.Context
import java.io.File

/**
 * Mirrors the PC project directory layout under app-private storage:
 *   <filesDir>/storyforge/storyforge.db
 *   <filesDir>/storyforge/projects/<project_id>/{source,assets,analysis,editing,renders,...}
 */
class StoryForgePaths(context: Context) {
    val dataDir: File = File(context.filesDir, "storyforge").apply { mkdirs() }
    val projectsDir: File = File(dataDir, "projects").apply { mkdirs() }
    val dbFile: File = File(dataDir, "storyforge.db")
    val modelSettingsFile: File = File(dataDir, "model_settings.enc")
    /** Temporary WAV takes written by the native recorder; the local server reads `<id>.wav` from here. */
    val recordingsTmpDir: File = File(File(dataDir, "tmp"), "recordings").apply { mkdirs() }

    fun projectDir(projectId: String): File = File(projectsDir, projectId)

    fun ensureProjectStructure(projectId: String): File {
        val projectDir = projectDir(projectId)
        projectDir.mkdirs()
        PROJECT_SUBDIRECTORIES.forEach { File(projectDir, it).mkdirs() }
        return projectDir
    }

    fun removeProjectDirectory(projectId: String): Boolean {
        val dir = projectDir(projectId)
        if (!dir.exists()) return true
        return runCatching { dir.deleteRecursively() }.getOrDefault(false)
    }

    /** Resolve a POSIX relative project path and guarantee it stays inside <projects>/<projectId>. */
    fun resolveProjectFile(projectId: String, relativePath: String): File? {
        if (relativePath.isBlank() || relativePath.startsWith("/") || relativePath.contains('\\')) return null
        val segments = relativePath.split('/')
        if (segments.any { it.isEmpty() || it == "." || it == ".." || it.contains(':') }) return null
        val projectRoot = projectDir(projectId).canonicalFile
        val candidate = File(projectRoot, relativePath).canonicalFile
        return if (candidate.path == projectRoot.path || candidate.path.startsWith(projectRoot.path + File.separator)) {
            candidate
        } else {
            null
        }
    }

    companion object {
        val PROJECT_SUBDIRECTORIES = listOf(
            "source",
            "proxies",
            "analysis",
            "assets",
            "assets/frames",
            "assets/audio",
            "assets/library",
            "assets/library/bgm",
            "assets/library/sfx",
            "assets/library/image",
            "assets/library/video",
            "assets/library/art_text",
            "assets/fonts",
            "editing",
            "renders",
            "covers",
            "logs",
        )
    }
}
