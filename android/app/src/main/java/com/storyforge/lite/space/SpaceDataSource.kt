package com.storyforge.lite.space

import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import com.storyforge.lite.AppContainer
import com.storyforge.lite.data.ProjectView
import java.io.File

/**
 * 把现有项目存储适配为空间素材列表：
 * - 项目顺序直接沿用 ProjectRepository.listProjects()（与故事墙/项目列表一致）；
 * - 项目内素材沿用 listMedia() 的上传顺序（created_at ASC, id ASC）；
 * - 只保留 media_files 中的 image / video，录音、TTS 与在线素材库导入不出现在这里；
 * - 封面/缩略图由 MediaTextureCache 复用 MediaCacheManager 现有缓存。
 */
object SpaceDataSource {
    fun load(container: AppContainer): List<SpaceMedia> {
        val projects: List<ProjectView> = runCatching { container.projects.listProjects() }.getOrDefault(emptyList())
        val sources = projects.map { view ->
            SpaceProjectSource(
                id = view.project.id,
                name = view.project.name,
                media = view.media.map { media ->
                    SpaceMediaSource(
                        id = media.id,
                        fileName = media.fileName,
                        fileType = media.fileType,
                        relativePath = media.filePath,
                        createdAt = media.createdAt,
                        contentSha256 = media.contentSha256,
                    )
                },
                updatedAt = view.project.updatedAt,
            )
        }
        val items = SpaceCatalog.buildItems(sources)
        return items.map { item ->
            val file = container.paths.resolveProjectFile(item.projectId, item.relativePath)
            val usable = file?.takeIf { it.isFile && it.length() > 0L }
            val dims = if (usable != null) probeDimensions(usable, item.fileType) else IntArray(2)
            SpaceMedia(
                key = item.projectId + ":" + item.mediaId,
                projectId = item.projectId,
                projectName = item.projectName,
                mediaId = item.mediaId,
                fileName = item.fileName,
                fileType = item.fileType,
                relativePath = item.relativePath,
                sourcePath = usable?.absolutePath ?: "",
                cacheKey = item.cacheKey,
                width = dims[0],
                height = dims[1],
                createdAt = item.createdAt,
            )
        }
    }

    private fun probeDimensions(file: File, fileType: String): IntArray {
        return if (fileType == "image") probeImage(file) else probeVideo(file)
    }

    private fun probeImage(file: File): IntArray {
        return try {
            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(file.absolutePath, opts)
            if (opts.outWidth > 0 && opts.outHeight > 0) intArrayOf(opts.outWidth, opts.outHeight) else IntArray(2)
        } catch (_: Exception) {
            IntArray(2)
        } catch (_: OutOfMemoryError) {
            IntArray(2)
        }
    }

    private fun probeVideo(file: File): IntArray {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(file.absolutePath)
            var w = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
            var h = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
            val rotation = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
            if (rotation == 90 || rotation == 270) {
                val t = w
                w = h
                h = t
            }
            if (w > 0 && h > 0) intArrayOf(w, h) else IntArray(2)
        } catch (_: Exception) {
            IntArray(2)
        } finally {
            runCatching { retriever.release() }
        }
    }
}
