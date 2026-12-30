package com.storyforge.lite.space

/**
 * 送入空间渲染层的素材条目：完全从现有 projects / media_files 读取，不新增持久化字段。
 * [sourcePath] 为空字符串表示文件缺失（墙面显示占位卡）。
 */
data class SpaceMedia(
    val key: String,
    val projectId: String,
    val projectName: String,
    val mediaId: String,
    val fileName: String,
    val fileType: String,
    val relativePath: String,
    val sourcePath: String,
    val cacheKey: String,
    val width: Int,
    val height: Int,
    val createdAt: String,
) {
    val aspect: Float
        get() = if (width > 0 && height > 0) {
            WallLayout.sanitizeAspect(width.toFloat() / height.toFloat())
        } else {
            if (fileType == "video") 16f / 9f else 4f / 3f
        }
}
