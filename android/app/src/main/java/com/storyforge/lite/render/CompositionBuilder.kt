package com.storyforge.lite.render

import android.net.Uri
import androidx.media3.common.C
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.SpeedProvider
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.OverlayEffect
import androidx.media3.effect.Presentation
import androidx.media3.transformer.Composition
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import com.storyforge.lite.data.ProjectRecord
import com.storyforge.lite.data.StoryForgePaths
import com.storyforge.lite.editing.AudioSupport
import com.storyforge.lite.editing.EditingDocuments
import com.storyforge.lite.editing.OverlaySupport
import com.storyforge.lite.editing.SpeedCurveSupport
import com.storyforge.lite.editing.TextStyleSupport
import com.storyforge.lite.editing.TransformSupport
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
    val audioClipCount: Int = 0,
    val overlayCount: Int = 0,
)

/**
 * Projects an EditingDocument (1.7) into a Media3 Composition shared by CompositionPlayer preview
 * and Transformer export: V1 video/image clips (trim/speed/gain), A1 audio clips (trim/speed/gain,
 * including the bundled BGM asset), subtitle/overlay text, and the legacy P4 looped BGM switch.
 */
@OptIn(UnstableApi::class)
object CompositionBuilder {
    fun targetSize(project: ProjectRecord): Pair<Int, Int> = when (project.orientation) {
        "portrait" -> 720 to 1280
        "square" -> 720 to 720
        else -> 1280 to 720
    }

    private class ConstantSpeedProvider(private val speed: Float) : SpeedProvider {
        override fun getSpeed(timeUs: Long): Float = speed
        override fun getNextSpeedChangeTimeUs(timeUs: Long): Long = C.TIME_UNSET
    }

    /** Piecewise-constant SpeedProvider approximating a PC speed curve over source time. */
    private class CurveSpeedProvider(segments: List<SpeedCurveSupport.PlaybackSegment>) : SpeedProvider {
        private val startsUs = LongArray(segments.size) { segments[it].startUs }
        private val speeds = FloatArray(segments.size) { segments[it].speed.toFloat().coerceAtLeast(1e-4f) }

        override fun getSpeed(timeUs: Long): Float {
            if (startsUs.isEmpty()) return 1f
            val t = timeUs.coerceAtLeast(0L)
            var low = 0
            var high = startsUs.size - 1
            while (low < high) {
                val middle = (low + high + 1) / 2
                if (startsUs[middle] <= t) low = middle else high = middle - 1
            }
            return speeds[low]
        }

        override fun getNextSpeedChangeTimeUs(timeUs: Long): Long {
            if (startsUs.isEmpty()) return C.TIME_UNSET
            val t = timeUs.coerceAtLeast(0L)
            var low = 0
            var high = startsUs.size
            while (low < high) {
                val middle = (low + high) / 2
                if (startsUs[middle] <= t) low = middle + 1 else high = middle
            }
            return if (low < startsUs.size) startsUs[low] else C.TIME_UNSET
        }
    }

    private fun hasSpeedCurve(clip: JsonObject): Boolean = clip["speed_curve"] is JsonObject

    private fun speedProviderFor(clip: JsonObject, speed: Double, sourceDurationMs: Int): SpeedProvider? {
        if (hasSpeedCurve(clip)) {
            val segments = SpeedCurveSupport.playbackSegments(clip["speed_curve"], speed, sourceDurationMs)
            if (segments.isNotEmpty()) {
                val uniform = segments.all { abs(it.speed - segments.first().speed) < 1e-9 }
                if (uniform) {
                    val constant = segments.first().speed
                    return if (abs(constant - 1.0) > 1e-6) ConstantSpeedProvider(constant.toFloat()) else null
                }
                return CurveSpeedProvider(segments)
            }
            val effective = SpeedCurveSupport.effectiveSpeed(speed, clip["speed_curve"])
            return if (abs(effective - 1.0) > 1e-6) ConstantSpeedProvider(effective.toFloat()) else null
        }
        return if (abs(speed - 1.0) > 1e-6) ConstantSpeedProvider(speed.toFloat()) else null
    }

    /**
     * Builds the single P9 audio processor for a clip: static gain (volume fallback × audio_gain,
     * positive audio_gain clamped to 0 dB like PC) plus linear fades and a 2–64 point envelope.
     * Audio-track clips use audio_envelope as absolute gain when present; video embedded audio
     * only applies volume × audio_gain (PC rejects fades/envelopes on non-audio tracks).
     */
    private fun audioProcessorsFor(
        clip: JsonObject,
        durationMs: Int,
        volume: Double,
        muted: Boolean,
        allowEnvelope: Boolean,
    ): List<AudioProcessor> {
        val points = if (allowEnvelope) AudioSupport.envelopePointsFromItem(clip) else null
        val fadeIn = if (allowEnvelope) (clip.intVal("fade_in_ms") ?: 0).coerceAtLeast(0) else 0
        val fadeOut = if (allowEnvelope) (clip.intVal("fade_out_ms") ?: 0).coerceAtLeast(0) else 0
        val audioGain = AudioSupport.audioGainFactor(clip)
        val extension = AudioSupport.audioExtensionState(clip)
        val baseVolume = when {
            muted -> 0.0
            points != null -> if (extension != null && volume <= 0.0001) 0.0 else 1.0
            else -> volume.coerceIn(0.0, 1.0)
        }
        val staticGain = (baseVolume * audioGain).coerceIn(0.0, 1.0).toFloat()
        val processor = AudioEnvelopeProcessor(
            durationMs = durationMs,
            fadeInMs = fadeIn,
            fadeOutMs = fadeOut,
            points = points ?: emptyList(),
            staticGain = staticGain,
        )
        return if (processor.shouldProcess) listOf(processor) else emptyList()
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
        var warmLutLoaded = false
        var warmLut: ColorFilterPipeline.CubeLut? = null
        val warmLutProvider: () -> ColorFilterPipeline.CubeLut? = {
            if (!warmLutLoaded) {
                warmLutLoaded = true
                warmLut = assets.filterLutText(ColorFilterPipeline.WARM_LUT_ASSET)?.let { ColorFilterPipeline.parseCube(it) }
            }
            warmLut
        }
        val format = EditingDocuments.firstSequence(doc)?.objVal("format")
        val formatWidth = format?.intVal("width") ?: 1920
        val formatHeight = format?.intVal("height") ?: 1080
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
            val sourceDurationMs = max(1, outMs - inMs)
            val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
            val itemDurationMs = max(1, SpeedCurveSupport.durationMs(inMs, outMs, speed, clip["speed_curve"]))
            if (startMs > cursorMs) {
                seqBuilder.addGap((startMs - cursorMs).toLong() * 1000L)
                cursorMs = startMs
            } else if (startMs < cursorMs) {
                warnings.add("片段存在重叠，已顺延处理：${asset.strVal("name") ?: assetId}")
            }
            val filterEffects = ColorFilterPipeline.buildEffects(clip, warmLutProvider, warnings)
            val clipTransformSpec = TransformSupport.parse(clip.objVal("transform"))
            val clipVideoEffects = ArrayList<Effect>(filterEffects)
            if (!clipTransformSpec.isNeutral()) {
                clipVideoEffects.add(ClipTransformEffect(clipTransformSpec, formatWidth, formatHeight))
            }
            val edited = if (assetType == "image") {
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setImageDurationMs(itemDurationMs.toLong())
                    .build()
                val builder = EditedMediaItem.Builder(item)
                    .setDurationUs(itemDurationMs.toLong() * 1000L)
                    .setRemoveAudio(true)
                    .setFrameRate(30)
                if (clipVideoEffects.isNotEmpty()) {
                    builder.setEffects(Effects(emptyList<AudioProcessor>(), clipVideoEffects))
                }
                builder.build()
            } else {
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setClippingConfiguration(
                        MediaItem.ClippingConfiguration.Builder()
                            .setStartPositionMs(inMs.toLong())
                            .setEndPositionMs((inMs + sourceDurationMs).toLong())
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
                val builder = EditedMediaItem.Builder(item)
                    .setDurationUs(fullSourceMs.toLong() * 1000L)
                speedProviderFor(clip, speed, sourceDurationMs)?.let { builder.setSpeed(it) }
                if (hasSpeedCurve(clip)) builder.setFrameRate(30)
                val (volume, muted) = EditingDocuments.audioState(clip)
                val effective = if (muted) 0.0 else volume
                val audioProcessors = ArrayList<AudioProcessor>()
                if (muted || effective <= 0.0001) {
                    builder.setRemoveAudio(true)
                } else {
                    audioProcessors.addAll(audioProcessorsFor(clip, itemDurationMs, effective, false, allowEnvelope = false))
                }
                if (audioProcessors.isNotEmpty() || clipVideoEffects.isNotEmpty()) {
                    builder.setEffects(Effects(audioProcessors, clipVideoEffects))
                }
                builder.build()
            }
            seqBuilder.addItem(edited)
            cursorMs = max(cursorMs, startMs) + itemDurationMs
            clipCount += 1
        }
        if (clipCount == 0) {
            throw IllegalArgumentException("时间线没有可用的视频/图片片段（素材可能缺失或尚未同步）")
        }
        val sequences = ArrayList<EditedMediaItemSequence>()
        var audioSequence: EditedMediaItemSequence? = null
        var audioEndMs = 0
        var legacyBgmSequence: EditedMediaItemSequence? = null

        // A1 audio track clips (e.g. bundled BGM asset) become a single audio-only sequence.
        val audioTrack = EditingDocuments.firstSequence(doc)?.arrVal("tracks")
            ?.mapNotNull { it as? JsonObject }
            ?.firstOrNull { it.strVal("type") == "audio" }
        val audioClips = (audioTrack?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("kind") == "clip" && it.boolVal("enabled") != false }
            .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
        var audioClipCount = 0
        if (audioClips.isNotEmpty()) {
            val audioSeqBuilder = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_AUDIO))
            var audioCursorMs = 0
            for (clip in audioClips) {
                val source = clip.objVal("source") ?: continue
                val assetId = source.strVal("asset_id") ?: continue
                val asset = assetById[assetId]
                if (asset == null) {
                    warnings.add("跳过音频：素材 $assetId 不在工程中")
                    continue
                }
                if ((asset.strVal("type") ?: "") != "audio") {
                    warnings.add("跳过非音频素材：${asset.strVal("name") ?: assetId}")
                    continue
                }
                val relativePath = asset.objVal("source")?.strVal("relative_path")
                val file: File? = relativePath?.let { paths.resolveProjectFile(project.id, it) }?.takeIf { it.isFile }
                if (file == null) {
                    warnings.add("跳过音频：素材文件缺失 ${asset.strVal("name") ?: assetId}")
                    continue
                }
                val startMs = max(0, clip.intVal("timeline_start_ms") ?: 0)
                val inMs = max(0, source.intVal("in_ms") ?: 0)
                val outMs = source.intVal("out_ms") ?: inMs
                val sourceDurationMs = max(1, outMs - inMs)
                val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
                val itemDurationMs = max(1, SpeedCurveSupport.durationMs(inMs, outMs, speed, clip["speed_curve"]))
                if (startMs > audioCursorMs) {
                    audioSeqBuilder.addGap((startMs - audioCursorMs).toLong() * 1000L)
                    audioCursorMs = startMs
                } else if (startMs < audioCursorMs) {
                    warnings.add("音频片段存在重叠，已顺延处理：${asset.strVal("name") ?: assetId}")
                }
                val (volume, muted) = EditingDocuments.audioState(clip)
                val envPoints = AudioSupport.envelopePointsFromItem(clip)
                val effective = if (muted) 0.0 else volume
                if (muted || (envPoints == null && effective <= 0.0001)) {
                    audioSeqBuilder.addGap(itemDurationMs.toLong() * 1000L)
                    audioCursorMs = max(audioCursorMs, startMs) + itemDurationMs
                    audioClipCount += 1
                    continue
                }
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setClippingConfiguration(
                        MediaItem.ClippingConfiguration.Builder()
                            .setStartPositionMs(inMs.toLong())
                            .setEndPositionMs((inMs + sourceDurationMs).toLong())
                            .build(),
                    )
                    .build()
                val fullSourceMs = max(
                    outMs,
                    asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                        ?: asset.objVal("analysis")?.intVal("duration_ms")
                        ?: outMs,
                )
                val builder = EditedMediaItem.Builder(item)
                    .setDurationUs(fullSourceMs.toLong() * 1000L)
                    .setRemoveVideo(true)
                speedProviderFor(clip, speed, sourceDurationMs)?.let { builder.setSpeed(it) }
                val processors = audioProcessorsFor(clip, itemDurationMs, effective, muted, allowEnvelope = true)
                if (processors.isNotEmpty()) {
                    builder.setEffects(Effects(processors, emptyList()))
                }
                audioSeqBuilder.addItem(builder.build())
                audioCursorMs = max(audioCursorMs, startMs) + itemDurationMs
                audioClipCount += 1
            }
            if (audioClipCount > 0) {
                val total = max(cursorMs, audioCursorMs)
                if (total > audioCursorMs) audioSeqBuilder.addGap((total - audioCursorMs).toLong() * 1000L)
                audioSequence = audioSeqBuilder.build()
                audioEndMs = total
            }
            if (bgmEnabled) {
                warnings.add("音频轨已存在，已忽略旧版内置 BGM 开关")
            }
        } else if (bgmEnabled) {
            val bgmFile = assets.builtinBgmFile()
            val bgmItem = EditedMediaItem.Builder(MediaItem.fromUri(Uri.fromFile(bgmFile)))
                .setRemoveVideo(true)
                .setDurationUs(BGM_DURATION_US)
                .build()
            legacyBgmSequence = EditedMediaItemSequence.withAudioFrom(listOf(bgmItem))
                .buildUpon()
                .setIsLooping(true)
                .build()
        }
        // Keep both sequences equal in length so preview and export never freeze on a stale last frame.
        val totalEndMs = max(cursorMs, audioEndMs)
        if (totalEndMs > cursorMs) {
            seqBuilder.addGap((totalEndMs - cursorMs).toLong() * 1000L)
        }
        sequences.add(seqBuilder.build())
        audioSequence?.let { sequences.add(it) }
        legacyBgmSequence?.let { sequences.add(it) }
        val overlayEntries = collectTextEntries(doc)
        val videoEffects = ArrayList<Effect>()
        videoEffects.add(Presentation.createForWidthAndHeight(width, height, Presentation.LAYOUT_SCALE_TO_FIT))
        val overlayImages = collectOverlayImageEntries(doc, assetById, paths, project.id, warnings)
        for (entry in overlayImages) {
            videoEffects.add(ImageOverlayEffect(entry, formatWidth, formatHeight))
        }
        var subtitleCount = 0
        if (subtitlesEnabled && overlayEntries.isNotEmpty()) {
            videoEffects.add(
                OverlayEffect(listOf(SubtitleBitmapOverlay(overlayEntries, width, height, formatWidth, formatHeight))),
            )
            subtitleCount = overlayEntries.size
        }
        val composition = Composition.Builder(sequences)
            .setEffects(Effects(emptyList<AudioProcessor>(), videoEffects))
            .build()
        return BuiltComposition(composition, width, height, warnings, clipCount, subtitleCount, audioClipCount, overlayImages.size)
    }

    /**
     * Collects enabled static image stickers from visible overlay tracks in PC draw order
     * (track index, then timeline_start_ms). Unsupported art_text/video/GIF/corrupt images and
     * non-v1 blend modes are reported as warnings instead of failing preview/export.
     */
    private fun collectOverlayImageEntries(
        doc: JsonObject,
        assetById: Map<String, JsonObject>,
        paths: StoryForgePaths,
        projectId: String,
        warnings: MutableList<String>,
    ): List<OverlayImageEntry> {
        val result = ArrayList<OverlayImageEntry>()
        val sequence = EditingDocuments.firstSequence(doc) ?: return result
        val tracks = (sequence.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("type") == "overlay" && it.objVal("state")?.boolVal("hidden") != true }
            .sortedBy { it.intVal("index") ?: 0 }
        for (track in tracks) {
            val items = (track.arrVal("items") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .filter { (it.strVal("kind") ?: "overlay") == "overlay" && it.boolVal("enabled") != false }
                .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
            for (item in items) {
                val itemId = item.strVal("id") ?: ""
                val label = item.strVal("name") ?: itemId.ifBlank { "叠加" }
                val artText = item["art_text"]
                if (artText != null && artText !is kotlinx.serialization.json.JsonNull) {
                    warnings.add("暂不支持艺术字叠加，已跳过：$label")
                    continue
                }
                val assetId = item.strVal("asset_id")
                if (assetId.isNullOrBlank()) {
                    warnings.add("跳过叠加：缺少素材 $label")
                    continue
                }
                val asset = assetById[assetId]
                if (asset == null) {
                    warnings.add("跳过叠加：素材 $assetId 不在工程中")
                    continue
                }
                val assetType = asset.strVal("type") ?: ""
                if (assetType != "image") {
                    warnings.add("暂不支持非图片叠加（$assetType）：${asset.strVal("name") ?: assetId}")
                    continue
                }
                if (OverlaySupport.assetIsGif(asset)) {
                    warnings.add("暂不支持 GIF 贴纸：${asset.strVal("name") ?: assetId}")
                    continue
                }
                val relativePath = asset.objVal("source")?.strVal("relative_path")
                val file = relativePath?.let { paths.resolveProjectFile(projectId, it) }?.takeIf { it.isFile }
                if (file == null) {
                    warnings.add("跳过叠加：素材文件缺失 ${asset.strVal("name") ?: assetId}")
                    continue
                }
                if (ImageOverlayBitmapRenderer.isGifHeader(file)) {
                    warnings.add("暂不支持 GIF 贴纸：${asset.strVal("name") ?: assetId}")
                    continue
                }
                if (ImageOverlayBitmapRenderer.decodeBounds(file) == null) {
                    warnings.add("跳过叠加：图片无法解码 ${asset.strVal("name") ?: assetId}")
                    continue
                }
                val start = max(0, item.intVal("timeline_start_ms") ?: 0)
                val duration = max(1, EditingDocuments.itemDurationMs(item))
                var blend = OverlaySupport.blendOf(item)
                if (!OverlaySupport.isRenderableBlend(blend)) {
                    warnings.add("暂不支持混合模式 $blend（$label），已按 normal 处理")
                    blend = "normal"
                }
                result.add(
                    OverlayImageEntry(
                        id = itemId,
                        assetId = assetId,
                        assetName = asset.strVal("name") ?: assetId,
                        file = file,
                        startMs = start,
                        endMs = start + duration,
                        fit = OverlaySupport.fitOf(item),
                        blendMode = blend,
                        transform = TransformSupport.parse(item.objVal("transform")),
                    ),
                )
            }
        }
        return result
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
                val role = text.strVal("role") ?: "subtitle"
                val style = TextStyleSupport.normalizeStyle(TextStyleSupport.resolveEffectiveStyle(doc, text), role)
                val position = style.objVal("position")
                val xPct = position?.doubleVal("x_pct") ?: 50.0
                val defaultY = if (role == "title") 15.0 else if (role == "subtitle") 82.0 else 50.0
                val yPct = position?.doubleVal("y_pct") ?: defaultY
                val transform = item.objVal("transform")
                result.add(
                    OverlayTextEntry(
                        startMs = start,
                        endMs = start + duration,
                        content = content,
                        role = role,
                        style = style,
                        xPct = xPct,
                        yPct = yPct,
                        transformX = transform?.doubleVal("x"),
                        transformY = transform?.doubleVal("y"),
                        hasTransform = transform != null,
                        transform = TransformSupport.parse(transform),
                    ),
                )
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
