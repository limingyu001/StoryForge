package com.storyforge.lite.space

data class SpaceMediaSource(
    val id: String,
    val fileName: String,
    val fileType: String,
    val relativePath: String,
    val createdAt: String,
    val contentSha256: String? = null,
)

data class SpaceProjectSource(
    val id: String,
    val name: String,
    val media: List<SpaceMediaSource>,
    val updatedAt: String = "",
)

data class SpaceItem(
    val projectId: String,
    val projectName: String,
    val mediaId: String,
    val fileName: String,
    val fileType: String,
    val relativePath: String,
    val createdAt: String,
    val cacheKey: String,
)

/**
 * Pure rules for the headset space media wall.
 * Projects keep the story-wall order from ProjectRepository.listProjects(); media keeps upload order
 * within each project (created_at ASC, id ASC), and only user-uploaded image/video files are shown.
 */
object SpaceCatalog {
    const val PAGE_SIZE = 12

    data class WallPage(
        val pageIndex: Int,
        val pageCount: Int,
        val items: List<SpaceItem>,
        val totalItems: Int,
    )

    fun buildItems(projects: List<SpaceProjectSource>): List<SpaceItem> {
        val result = mutableListOf<SpaceItem>()
        for (project in projects) {
            val projectItems = project.media
                .mapNotNull { media -> toItem(project, media) }
                .sortedWith(compareBy<SpaceItem> { it.createdAt }.thenBy { it.mediaId })
            result += projectItems
        }
        return result
    }

    private fun toItem(project: SpaceProjectSource, media: SpaceMediaSource): SpaceItem? {
        if (media.id.isBlank() || media.relativePath.isBlank()) return null
        val type = normalizeType(media.fileType) ?: return null
        return SpaceItem(
            projectId = project.id,
            projectName = project.name,
            mediaId = media.id,
            fileName = media.fileName,
            fileType = type,
            relativePath = media.relativePath,
            createdAt = media.createdAt,
            cacheKey = media.contentSha256?.takeIf { it.isNotBlank() } ?: media.id,
        )
    }

    private fun normalizeType(raw: String): String? = when (val type = raw.trim().lowercase()) {
        "image", "video" -> type
        else -> null
    }

    fun pageCount(itemCount: Int): Int {
        if (itemCount <= 0) return 0
        return itemCount / PAGE_SIZE + if (itemCount % PAGE_SIZE == 0) 0 else 1
    }

    fun pages(items: List<SpaceItem>): List<List<SpaceItem>> {
        if (items.isEmpty()) return emptyList()
        val result = ArrayList<List<SpaceItem>>(pageCount(items.size))
        var start = 0
        while (start < items.size) {
            val end = minOf(start + PAGE_SIZE, items.size)
            result += items.subList(start, end).toList()
            start = end
        }
        return result
    }

    fun defaultPageIndex(pageCount: Int): Int = if (pageCount <= 0) 0 else pageCount - 1

    fun clampPageIndex(pageIndex: Int, pageCount: Int): Int {
        if (pageCount <= 0) return 0
        return pageIndex.coerceIn(0, pageCount - 1)
    }

    fun pageItems(items: List<SpaceItem>, pageIndex: Int): List<SpaceItem> {
        val count = pageCount(items.size)
        if (count == 0) return emptyList()
        val index = clampPageIndex(pageIndex, count)
        val start = index * PAGE_SIZE
        val end = minOf(start + PAGE_SIZE, items.size)
        return items.subList(start, end).toList()
    }

    fun wallPage(items: List<SpaceItem>, pageIndex: Int): WallPage {
        val count = pageCount(items.size)
        val index = clampPageIndex(pageIndex, count)
        return WallPage(
            pageIndex = index,
            pageCount = count,
            items = pageItems(items, index),
            totalItems = items.size,
        )
    }

    fun canFlipPrev(pageIndex: Int): Boolean = pageIndex > 0

    fun canFlipNext(pageIndex: Int, pageCount: Int): Boolean {
        if (pageCount <= 0) return false
        return pageIndex >= 0 && pageIndex < pageCount - 1
    }
}
