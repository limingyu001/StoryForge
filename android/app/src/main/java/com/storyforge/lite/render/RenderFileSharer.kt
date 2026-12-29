package com.storyforge.lite.render

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.provider.MediaStore
import androidx.core.content.FileProvider
import java.io.File

/** P14 native share / save-to-gallery for finished render MP4 files. */
object RenderFileSharer {
    fun shareUri(context: Context, file: File): android.net.Uri =
        FileProvider.getUriForFile(context, context.packageName + ".fileprovider", file)

    fun buildShareIntent(context: Context, file: File): Intent {
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "video/mp4"
            putExtra(Intent.EXTRA_STREAM, shareUri(context, file))
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return Intent.createChooser(intent, "分享导出成片")
    }

    fun share(context: Context, file: File): String {
        return try {
            context.startActivity(buildShareIntent(context, file))
            "ok"
        } catch (e: Exception) {
            "无法打开系统分享面板：" + (e.message ?: "未知错误")
        }
    }

    fun saveToGallery(context: Context, file: File, displayName: String): String {
        val resolver = context.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.Video.Media.DISPLAY_NAME, displayName)
            put(MediaStore.Video.Media.MIME_TYPE, "video/mp4")
            put(MediaStore.Video.Media.RELATIVE_PATH, "Movies/StoryForge")
            put(MediaStore.Video.Media.IS_PENDING, 1)
        }
        val collection = MediaStore.Video.Media.EXTERNAL_CONTENT_URI
        val uri = try {
            resolver.insert(collection, values)
        } catch (e: Exception) {
            null
        } ?: return "无法写入系统相册"
        return try {
            val output = resolver.openOutputStream(uri) ?: throw IllegalStateException("无法打开相册输出流")
            output.use { out ->
                file.inputStream().use { input -> input.copyTo(out) }
            }
            val done = ContentValues().apply { put(MediaStore.Video.Media.IS_PENDING, 0) }
            resolver.update(uri, done, null, null)
            "ok"
        } catch (e: Exception) {
            runCatching { resolver.delete(uri, null, null) }
            "保存到相册失败：" + (e.message ?: "未知错误")
        }
    }
}
