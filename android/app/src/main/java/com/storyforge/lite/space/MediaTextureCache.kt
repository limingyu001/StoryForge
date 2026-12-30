package com.storyforge.lite.space

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.opengl.GLES30
import com.storyforge.lite.media.MediaCacheManager
import java.io.File
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.Executors
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * 空间素材纹理管理（只在 GL 线程调用公开方法）：
 * - 墙面/轨道封面：视频与图片都复用现有 MediaCacheManager 缩略图缓存（240px），解码后上传 2D 纹理；
 *   文件缺失或解码失败时回退为「图片 / 视频」占位卡；
 * - 中央大屏图片：按需加载原图长边 2048 高清纹理；视频由 SpaceVideoPlayer 输出外部纹理；
 * - 后台单线程加载，GL 线程每帧至多上传 4 张，LRU 预算 64MiB。
 */
class MediaTextureCache(
    private val media: List<SpaceMedia>,
    private val mediaCache: MediaCacheManager,
) {
    private data class Entry(val textureId: Int, val bytes: Long)
    private data class Completed(val key: String, val bitmap: Bitmap?, val detail: Boolean, val session: Int)

    private val executor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "SpaceTexLoad").apply { isDaemon = true }
    }
    private val completed = ConcurrentLinkedQueue<Completed>()
    private val byKey: Map<String, SpaceMedia> = media.associateBy { it.key }

    private val coverEntries = LinkedHashMap<String, Entry>(16, 0.75f, true)
    private var coverBytes = 0L
    private val pendingCover = HashSet<String>()
    private val failedCover = HashSet<String>()

    private var detailKey: String? = null
    private var detailEntry: Entry? = null
    private var pendingDetailKey: String? = null
    private var detailFailedKey: String? = null

    private var placeholderImageTex = 0
    private var placeholderVideoTex = 0
    private var glReady = false
    private var session = 0

    fun onSurfaceCreated() {
        session++
        drainCompletedRecycleAll()
        coverEntries.clear()
        coverBytes = 0L
        pendingCover.clear()
        failedCover.clear()
        detailKey = null
        detailEntry = null
        pendingDetailKey = null
        detailFailedKey = null
        placeholderImageTex = createPlaceholderTexture(video = false)
        placeholderVideoTex = createPlaceholderTexture(video = true)
        glReady = true
    }

    private fun drainCompletedRecycleAll() {
        while (true) {
            val c = completed.poll() ?: break
            recycle(c.bitmap)
        }
    }

    private fun createPlaceholderTexture(video: Boolean): Int {
        val w = 512
        val h = 384
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        canvas.drawColor(Color.rgb(216, 199, 172))
        val frame = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 12f
            color = Color.rgb(139, 107, 74)
        }
        canvas.drawRect(22f, 22f, w - 22f, h - 22f, frame)
        if (video) {
            val cx = w / 2f
            val cy = h / 2f - 26f
            val tri = Path().apply {
                moveTo(cx - 44f, cy - 56f)
                lineTo(cx + 58f, cy)
                lineTo(cx - 44f, cy + 56f)
                close()
            }
            canvas.drawPath(tri, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.rgb(92, 66, 42) })
        }
        val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(92, 66, 42)
            textSize = 48f
            textAlign = Paint.Align.CENTER
            typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        }
        canvas.drawText(if (video) "视频" else "图片", w / 2f, h / 2f + 96f, text)
        val tex = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = false)
        bmp.recycle()
        return tex
    }

    fun requestCover(media: SpaceMedia) {
        if (!glReady) return
        val key = media.key
        if (coverEntries.containsKey(key) || pendingCover.contains(key) || failedCover.contains(key)) return
        pendingCover.add(key)
        val sess = session
        val src = media.sourcePath
        if (src.isBlank()) {
            pendingCover.remove(key)
            failedCover.add(key)
            return
        }
        executor.execute {
            val bmp = runCatching {
                val file = File(src)
                if (!file.isFile || file.length() <= 0L) {
                    null
                } else {
                    val thumb = mediaCache.thumbnail(file, media.cacheKey, media.fileType, THUMB_TIME_MS, THUMB_HEIGHT)
                    if (thumb != null && thumb.isFile && thumb.length() > 0L) {
                        decodeScaled(thumb, COVER_MAX_SIDE)
                    } else {
                        null
                    }
                }
            }.getOrNull()
            completed.add(Completed(key, bmp, false, sess))
        }
    }

    fun requestDetail(media: SpaceMedia?) {
        if (!glReady) return
        if (media == null) {
            releaseDetail()
            return
        }
        if (detailKey == media.key) return
        releaseDetail()
        detailKey = media.key
        pendingDetailKey = media.key
        if (media.fileType != "image" || media.sourcePath.isBlank()) {
            pendingDetailKey = null
            detailFailedKey = media.key
            return
        }
        val sess = session
        executor.execute {
            val bmp = runCatching {
                val file = File(media.sourcePath)
                if (file.isFile && file.length() > 0L) decodeScaled(file, DETAIL_MAX_SIDE) else null
            }.getOrNull()
            completed.add(Completed(media.key, bmp, true, sess))
        }
    }

    fun releaseDetail() {
        val e = detailEntry
        if (e != null) {
            GlUtil.deleteTexture(e.textureId)
            detailEntry = null
        }
        detailKey = null
        pendingDetailKey = null
        detailFailedKey = null
    }

    fun drainAndUpload(maxUploads: Int = 4) {
        if (!glReady) return
        var uploads = 0
        while (uploads < maxUploads) {
            val c = completed.poll() ?: break
            if (c.session != session) {
                recycle(c.bitmap)
                continue
            }
            val bmp = c.bitmap
            if (c.detail) {
                if (detailKey != c.key) {
                    recycle(bmp)
                    continue
                }
                pendingDetailKey = null
                if (bmp == null) {
                    detailFailedKey = c.key
                    continue
                }
                val texId = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
                val bytes = estimateBytes(bmp)
                recycle(bmp)
                detailEntry?.let { GlUtil.deleteTexture(it.textureId) }
                detailEntry = Entry(texId, bytes)
                uploads++
            } else {
                pendingCover.remove(c.key)
                if (byKey[c.key] == null) {
                    recycle(bmp)
                    continue
                }
                if (bmp == null) {
                    failedCover.add(c.key)
                    continue
                }
                if (coverEntries.containsKey(c.key)) {
                    recycle(bmp)
                    continue
                }
                val texId = GlUtil.createTextureFromBitmap(bmp, mipmaps = true, anisotropy = true)
                val bytes = estimateBytes(bmp)
                recycle(bmp)
                coverEntries[c.key] = Entry(texId, bytes)
                coverBytes += bytes
                uploads++
            }
        }
        trimBudget()
    }

    private fun trimBudget() {
        while (coverBytes > COVER_BUDGET_BYTES && coverEntries.size > 1) {
            val eldest = coverEntries.entries.iterator().next()
            coverBytes -= eldest.value.bytes
            GlUtil.deleteTexture(eldest.value.textureId)
            coverEntries.remove(eldest.key)
        }
    }

    fun coverTextureId(media: SpaceMedia): Int {
        coverEntries[media.key]?.let { return it.textureId }
        return if (media.fileType == "video") placeholderVideoTex else placeholderImageTex
    }

    fun coverTextureIdOrNull(key: String): Int = coverEntries[key]?.textureId ?: 0

    fun detailTextureId(): Int = detailEntry?.textureId ?: 0

    fun detailKey(): String? = detailKey

    fun placeholderTextureId(video: Boolean): Int = if (video) placeholderVideoTex else placeholderImageTex

    fun releaseGl() {
        glReady = false
        session++
        for (e in coverEntries.values) GlUtil.deleteTexture(e.textureId)
        coverEntries.clear()
        coverBytes = 0L
        pendingCover.clear()
        failedCover.clear()
        detailEntry?.let { GlUtil.deleteTexture(it.textureId) }
        detailEntry = null
        detailKey = null
        pendingDetailKey = null
        detailFailedKey = null
        if (placeholderImageTex != 0) {
            GlUtil.deleteTexture(placeholderImageTex)
            placeholderImageTex = 0
        }
        if (placeholderVideoTex != 0) {
            GlUtil.deleteTexture(placeholderVideoTex)
            placeholderVideoTex = 0
        }
        drainCompletedRecycleAll()
    }

    private fun estimateBytes(bmp: Bitmap): Long =
        bmp.width.toLong() * bmp.height.toLong() * 4L * 4L / 3L

    private fun recycle(bmp: Bitmap?) {
        if (bmp != null && !bmp.isRecycled) {
            runCatching { bmp.recycle() }
        }
    }

    companion object {
        const val THUMB_HEIGHT = 240
        const val THUMB_TIME_MS = 500L
        const val COVER_MAX_SIDE = 512
        const val DETAIL_MAX_SIDE = 2048
        const val COVER_BUDGET_BYTES = 64L * 1024L * 1024L

        /** 统一用 ImageDecoder，自动应用 EXIF 方向并限制解码尺寸。 */
        fun decodeScaled(file: File, maxLongSide: Int): Bitmap? {
            val source = ImageDecoder.createSource(file)
            return ImageDecoder.decodeBitmap(source) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                decoder.setOnPartialImageListener { false }
                val w = info.size.width
                val h = info.size.height
                if (w > 0 && h > 0) {
                    val scale = min(1f, maxLongSide.toFloat() / max(w, h).toFloat())
                    if (scale < 1f) {
                        decoder.setTargetSize(max(1, (w * scale).roundToInt()), max(1, (h * scale).roundToInt()))
                    }
                }
            }
        }
    }
}
