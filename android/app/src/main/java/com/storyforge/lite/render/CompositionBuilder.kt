package com.storyforge.lite.render

import android.net.Uri
import androidx.media3.common.C
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.effect.OverlayEffect
import androidx.media3.effect.Presentation
import androidx.media3.transformer.Composition
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.doubleVal
import com.storyforge.lite.editing.intVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import java.io.File
import kotlin.math.abs
import kotlin.math.max

/** Built Media3 Composition plus metadata for preview/export. */
data class BuiltComposition(
    val composition: Composition,
    val width: Int,
    val height: Int,
    val warnings: List<String>,
    val clipCount: Int,
    val subtitleCount: Int,
)

/**
 * Projects an EditingDocument (V1 clips + subtitle/overlay text + optional built-in BGM) into a Media3
 * Composition. The same Composition feeds both CompositionPlayer (preview) and Transformer (export).
 */
object CompositionBuilder {
    fun targetSize(project: ProjectRecord): Pair<Int, Int> = when (project.orientation) {
        "portrait" -> 720 to 1280
        "square" -> 720 to 720
        else -> 1280 to 720
    }

    fun buildProjectComposition(
        paths: StoryForgePaths,
        assets: RenderAssets,
        project: ProjectRecord,
        doc: JsonObject,
        bgmEnabled: Boolean,
        subtitlesEnabled: Boolean,
    ): BuiltComposition {
        val (width, height) = targetSize(project)
        val warnings = ArrayList<String>()
        val assetList = (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
        val assetById = assetList.associateBy { it.strVal("id") ?: "" }
        val videoTrack = EditingDocuments.videoTrack(doc)
        val clips = (videoTrack?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("kind") == "clip" && it.boolVal("enabled") != false }
            .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
        if (clips.isEmpty()) {
            throw IllegalArgumentException("时间线为空，请先用 AI 生成或保留时间线后再预览/导出")
        }
        val seqBuilder = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_VIDEO, C.TRACK_TYPE_AUDIO))
        var cursorMs = 0
        var clipCount = 0
        for (clip in clips) {
            val source = clip.objVal("source") ?: continue
            val assetId = source.strVal("asset_id") ?: continue
            val asset = assetById[assetId]
            if (asset == null) {
                warnings.add("跳过片段：素材 $assetId 不在工程中")
                continue
            }
            val relativePath = asset.objVal("source")?.strVal("relative_path")
            val file: File? = relativePath?.let { paths.resolveProjectFile(project.id, it) }?.takeIf { it.isFile }
            if (file == null) {
                warnings.add("跳过片段：素材文件缺失 ${asset.strVal("name") ?: assetId}")
                continue
            }
            val assetType = asset.strVal("type") ?: "video"
            if (assetType != "video" && assetType != "image") {
                warnings.add("跳过不支持的素材类型 $assetType：${asset.strVal("name") ?: assetId}")
                continue
            }
            val startMs = max(0, clip.intVal("timeline_start_ms") ?: 0)
            val inMs = max(0, source.intVal("in_ms") ?: 0)
            val outMs = source.intVal("out_ms") ?: inMs
            val durationMs = max(1, outMs - inMs)
            val speed = clip.doubleVal("speed") ?: 1.0
            if (abs(speed - 1.0) > 1e-6) {
                warnings.add("暂不支持倍速导出，已按 1× 处理：${asset.strVal("name") ?: assetId}")
            }
            if (startMs > cursorMs) {
                seqBuilder.addGap((startMs - cursorMs).toLong() * 1000L)
                cursorMs = startMs
            } else if (startMs < cursorMs) {
                warnings.add("片段存在重叠，已顺延处理：${asset.strVal("name") ?: assetId}")
            }
            val edited = if (assetType == "image") {
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setImageDurationMs(durationMs.toLong())
                    .build()
                EditedMediaItem.Builder(item)
                    .setDurationUs(durationMs.toLong() * 1000L)
                    .setRemoveAudio(true)
                    .setFrameRate(30)
                    .build()
            } else {
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setClippingConfiguration(
                        MediaItem.ClippingConfiguration.Builder()
                            .setStartPositionMs(inMs.toLong())
                            .setEndPositionMs((inMs + durationMs).toLong())
                            .build(),
                    )
                    .build()
                // Media3 expects the source duration BEFORE clipping here; clipped duration is derived internally.
                val fullSourceMs = max(
                    outMs,
                    asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                        ?: asset.objVal("analysis")?.intVal("duration_ms")
                        ?: outMs,
                )
                EditedMediaItem.Builder(item)
                    .setDurationUs(fullSourceMs.toLong() * 1000L)
                    .build()
            }
            seqBuilder.addItem(edited)
            cursorMs = max(cursorMs, startMs) + durationMs
            clipCount += 1
        }
        if (clipCount == 0) {
            throw IllegalArgumentException("时间线没有可用的视频/图片片段（素材可能缺失或尚未同步）")
        }
        val sequences = ArrayList<EditedMediaItemSequence>()
        sequences.add(seqBuilder.build())
        if (bgmEnabled) {
            val bgmFile = assets.builtinBgmFile()
            val bgmItem = EditedMediaItem.Builder(MediaItem.fromUri(Uri.fromFile(bgmFile)))
                .setRemoveVideo(true)
                .setDurationUs(BGM_DURATION_US)
                .build()
            sequences.add(
                EditedMediaItemSequence.withAudioFrom(listOf(bgmItem))
                    .buildUpon()
                    .setIsLooping(true)
                    .build(),
            )
        }
        val overlayEntries = collectTextEntries(doc)
        val videoEffects = ArrayList<Effect>()
        videoEffects.add(Presentation.createForWidthAndHeight(width, height, Presentation.LAYOUT_SCALE_TO_FIT))
        var subtitleCount = 0
        if (subtitlesEnabled && overlayEntries.isNotEmpty()) {
            videoEffects.add(OverlayEffect(listOf(SubtitleBitmapOverlay(overlayEntries, width, height))))
            subtitleCount = overlayEntries.size
        }
        val composition = Composition.Builder(sequences)
            .setEffects(Effects(emptyList<AudioProcessor>(), videoEffects))
            .build()
        return BuiltComposition(composition, width, height, warnings, clipCount, subtitleCount)
    }

    private fun collectTextEntries(doc: JsonObject): List<OverlayTextEntry> {
        val result = ArrayList<OverlayTextEntry>()
        val sequence = EditingDocuments.firstSequence(doc) ?: return result
        val tracks = sequence.arrVal("tracks") ?: JsonArray(emptyList())
        for (trackElement in tracks) {
            val track = trackElement as? JsonObject ?: continue
            val trackType = track.strVal("type") ?: ""
            if (trackType != "subtitle" && trackType != "overlay") continue
            val items = track.arrVal("items") ?: continue
            for (itemElement in items) {
                val item = itemElement as? JsonObject ?: continue
                if (item.strVal("kind") != "text" || item.boolVal("enabled") == false) continue
                val text = item.objVal("text") ?: continue
                val content = (text.strVal("content") ?: "").trim()
                if (content.isEmpty()) continue
                val start = max(0, item.intVal("timeline_start_ms") ?: 0)
                val duration = max(1, item.intVal("duration_ms") ?: 1000)
                val style = text.objVal("style")
                val position = style?.objVal("position")
                val role = text.strVal("role") ?: "subtitle"
                val xPct = position?.doubleVal("x_pct") ?: 50.0
                val defaultY = if (role == "title") 15.0 else if (role == "subtitle") 82.0 else 50.0
                val yPct = position?.doubleVal("y_pct") ?: defaultY
                result.add(OverlayTextEntry(start, start + duration, content, role, style, xPct, yPct))
            }
        }
        result.sortBy { it.startMs }
        return result
    }

    /** Bundled self-check composition: two trimmed video clips + one image + looped BGM + subtitle overlay. */
    private const val CHECK_SOURCE_DURATION_MS = 3_000L
    /** Bundled builtin_bgm.ogg is 44.1kHz mono Vorbis, 12.0s. */
    private const val BGM_DURATION_US = 12_000_000L

    fun buildCompatComposition(assets: RenderAssets): BuiltComposition {
        val videoFile = assets.checkAsset("sample.mp4")
        val imageFile = assets.checkAsset("sample.png")
        val bgmFile = assets.builtinBgmFile()
        val width = 1280
        val height = 720
        val seqBuilder = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_VIDEO, C.TRACK_TYPE_AUDIO))
        fun videoClip(startMs: Long, endMs: Long): EditedMediaItem {
            val item = MediaItem.Builder()
                .setUri(Uri.fromFile(videoFile))
                .setClippingConfiguration(
                    MediaItem.ClippingConfiguration.Builder()
                        .setStartPositionMs(startMs)
                        .setEndPositionMs(endMs)
                        .build(),
                )
                .build()
            // Bundled sample.mp4 is 3s; durationUs must be the unclipped source duration.
            return EditedMediaItem.Builder(item)
                .setDurationUs(CHECK_SOURCE_DURATION_MS * 1000L)
                .build()
        }
        seqBuilder.addItem(videoClip(0, 1500))
        seqBuilder.addItem(videoClip(1000, 2500))
        val imageItem = MediaItem.Builder()
            .setUri(Uri.fromFile(imageFile))
            .setImageDurationMs(2000)
            .build()
        seqBuilder.addItem(
            EditedMediaItem.Builder(imageItem)
                .setDurationUs(2_000_000L)
                .setRemoveAudio(true)
                .setFrameRate(30)
                .build(),
        )
        val bgmItem = EditedMediaItem.Builder(MediaItem.fromUri(Uri.fromFile(bgmFile)))
            .setRemoveVideo(true)
            .setDurationUs(BGM_DURATION_US)
            .build()
        val bgmSequence = EditedMediaItemSequence.withAudioFrom(listOf(bgmItem))
            .buildUpon()
            .setIsLooping(true)
            .build()
        val entries = listOf(
            OverlayTextEntry(0, 5000, "P4 自检：裁切拼接 + 图片 + BGM + 字幕", "subtitle", null, 50.0, 82.0),
        )
        val videoEffects = listOf<Effect>(
            Presentation.createForWidthAndHeight(width, height, Presentation.LAYOUT_SCALE_TO_FIT),
            OverlayEffect(listOf(SubtitleBitmapOverlay(entries, width, height))),
        )
        val composition = Composition.Builder(listOf(seqBuilder.build(), bgmSequence))
            .setEffects(Effects(emptyList<AudioProcessor>(), videoEffects))
            .build()
        return BuiltComposition(composition, width, height, emptyList(), 3, entries.size)
    }
}
