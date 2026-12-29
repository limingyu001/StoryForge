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
import com.storyforge.lite.editing.TrackStateSupport
import com.storyforge.lite.editing.TransformSupport
import com.storyforge.lite.editing.TransitionSupport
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
private data class ClipHandles(var leftMs: Int = 0, var rightMs: Int = 0)
private data class AudioTrackBuild(
    val builders: List<Pair<EditedMediaItemSequence.Builder, Int>>,
    val clipCount: Int,
)
private data class VideoTransitionWindow(
    val id: String,
    val fromItemId: String,
    val toItemId: String,
    val winStartMs: Int,
    val winEndMs: Int,
    val curve: String,
)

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
        placeMs: Double = 0.0,
        itemStartMs: Double = 0.0,
        transitionGains: List<AudioSupport.TransitionGain> = emptyList(),
        resetLocalOnFlush: Boolean = false,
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
            placeMs = placeMs,
            itemStartMs = itemStartMs,
            transitionGains = transitionGains,
            resetLocalOnFlush = resetLocalOnFlush,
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
        renderTransitions: Boolean = false,
        outputWidth: Int? = null,
        outputHeight: Int? = null,
    ): BuiltComposition {
        val target = targetSize(project)
        val width = outputWidth?.takeIf { it >= 16 } ?: target.first
        val height = outputHeight?.takeIf { it >= 16 } ?: target.second
        val warnings = ArrayList<String>()
        val assetList = (doc.objVal("assets")?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
        val assetById = assetList.associateBy { it.strVal("id") ?: "" }
        val sequenceObj = EditingDocuments.firstSequence(doc)
        val videoTrack = TrackStateSupport.visibleTracks(sequenceObj, "video").firstOrNull()
        if (videoTrack == null && TrackStateSupport.hasVideoTracks(sequenceObj)) {
            throw IllegalArgumentException("视频轨已隐藏，无法预览/导出")
        }
        val clips = (videoTrack?.arrVal("items") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("kind") == "clip" && it.boolVal("enabled") != false }
            .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
        if (clips.isEmpty()) {
            throw IllegalArgumentException("时间线为空，请先用 AI 生成或保留时间线后再预览/导出")
        }
        var warmLutLoaded = false
        val videoTrackId = videoTrack?.strVal("id") ?: ""
        val parsedTransitions =
            if (renderTransitions) TransitionSupport.parseList(sequenceObj) else emptyList()
        val videoTransitions = parsedTransitions.filter {
            it.type == TransitionSupport.CROSS_DISSOLVE.type && it.trackId == videoTrackId
        }
        val useVideoTransitions = renderTransitions && videoTransitions.isNotEmpty()
        fun assetDurationOf(asset: JsonObject?): Int? =
            asset?.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                ?: asset?.objVal("analysis")?.intVal("duration_ms")
        val clipById = clips.associateBy { it.strVal("id") ?: "" }
        val videoIncomingRight = HashMap<String, Int>()
        val videoOutgoingWindow = HashMap<String, VideoTransitionWindow>()
        val videoWindows = ArrayList<VideoTransitionWindow>()
        if (useVideoTransitions) {
            for (transition in videoTransitions) {
                val fromClip = clipById[transition.fromItemId] ?: continue
                val toClip = clipById[transition.toItemId] ?: continue
                val fromAsset = assetById[fromClip.objVal("source")?.strVal("asset_id") ?: ""]
                val toAsset = assetById[toClip.objVal("source")?.strVal("asset_id") ?: ""]
                val fromStart = max(0, fromClip.intVal("timeline_start_ms") ?: 0)
                val fromDuration = max(1, EditingDocuments.itemDurationMs(fromClip))
                val fromEnd = fromStart + fromDuration
                val toStart = max(0, toClip.intVal("timeline_start_ms") ?: 0)
                val toDuration = max(1, EditingDocuments.itemDurationMs(toClip))
                if (fromEnd != toStart) {
                    warnings.add("转场切点不连续，已跳过：${transition.id}")
                    continue
                }
                val (winStart, winEnd) = TransitionSupport.window(transition, toStart)
                val desiredLeft = minOf(max(0, toStart - winStart), toStart)
                val desiredRight = max(0, winEnd - toStart)
                val fromAssetType = fromAsset?.strVal("type") ?: "video"
                val toAssetType = toAsset?.strVal("type") ?: "video"
                val fromOutMs = fromClip.objVal("source")?.intVal("out_ms") ?: 0
                val fromAvailOut = if (fromAssetType == "image") {
                    desiredRight
                } else {
                    assetDurationOf(fromAsset)?.let { max(0, it - fromOutMs) } ?: desiredRight
                }
                val toInMs = toClip.objVal("source")?.intVal("in_ms") ?: 0
                val toAvailIn = if (toAssetType == "image") desiredLeft else minOf(toInMs, toStart)
                val effRight = minOf(desiredRight, fromAvailOut)
                val effLeft = minOf(desiredLeft, toAvailIn)
                if (effRight < desiredRight || effLeft < desiredLeft) {
                    warnings.add(
                        "转场素材余量不足，已按可用余量处理：${transition.fromItemId} → ${transition.toItemId}",
                    )
                }
                val overlapMs = effLeft + effRight
                if (overlapMs > 0) {
                    val win = VideoTransitionWindow(
                        id = transition.id,
                        fromItemId = transition.fromItemId,
                        toItemId = transition.toItemId,
                        winStartMs = toStart - effLeft,
                        winEndMs = toStart + effRight,
                        curve = transition.curve,
                    )
                    videoWindows.add(win)
                    videoOutgoingWindow[transition.fromItemId] = win
                    videoIncomingRight[transition.toItemId] = max(
                        videoIncomingRight[transition.toItemId] ?: 0,
                        effRight,
                    )
                } else {
                    warnings.add("转场窗口无可用素材余量，将保持硬切：${transition.id}")
                }
            }
        }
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
        fun buildV1Edited(
            clip: JsonObject,
            asset: JsonObject,
            file: File,
            assetType: String,
            sourceInMs: Int,
            sourceOutMs: Int,
            outputDurationMs: Int,
            removeAudio: Boolean,
            dissolve: CrossDissolveEffect?,
        ): EditedMediaItem {
            val source = clip.objVal("source")
            val inMs = max(0, source?.intVal("in_ms") ?: 0)
            val outMs = source?.intVal("out_ms") ?: inMs
            val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
            val filterEffects = ColorFilterPipeline.buildEffects(clip, warmLutProvider, warnings)
            val clipTransformSpec = TransformSupport.parse(clip.objVal("transform"))
            val clipVideoEffects = ArrayList<Effect>(filterEffects)
            if (!clipTransformSpec.isNeutral()) {
                clipVideoEffects.add(ClipTransformEffect(clipTransformSpec, formatWidth, formatHeight))
            }
            if (dissolve != null) clipVideoEffects.add(dissolve)
            if (assetType == "image") {
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setImageDurationMs(outputDurationMs.toLong())
                    .build()
                val builder = EditedMediaItem.Builder(item)
                    .setDurationUs(outputDurationMs.toLong() * 1000L)
                    .setRemoveAudio(true)
                    .setFrameRate(30)
                if (clipVideoEffects.isNotEmpty()) {
                    builder.setEffects(Effects(emptyList<AudioProcessor>(), clipVideoEffects))
                }
                return builder.build()
            }
            val item = MediaItem.Builder()
                .setUri(Uri.fromFile(file))
                .setClippingConfiguration(
                    MediaItem.ClippingConfiguration.Builder()
                        .setStartPositionMs(sourceInMs.toLong())
                        .setEndPositionMs(sourceOutMs.toLong())
                        .build(),
                )
                .build()
            // Media3 expects the source duration BEFORE clipping here; clipped duration is derived internally.
            val fullSourceMs = max(
                sourceOutMs,
                assetDurationOf(asset) ?: outMs,
            )
            val builder = EditedMediaItem.Builder(item)
                .setDurationUs(fullSourceMs.toLong() * 1000L)
            val sourceDurationForSpeed = max(1, sourceOutMs - sourceInMs)
            speedProviderFor(clip, speed, sourceDurationForSpeed)?.let { builder.setSpeed(it) }
            if (hasSpeedCurve(clip)) builder.setFrameRate(30)
            val (volume, muted) = EditingDocuments.audioState(clip)
            val effective = if (muted) 0.0 else volume
            val audioProcessors = ArrayList<AudioProcessor>()
            if (removeAudio || muted || effective <= 0.0001) {
                builder.setRemoveAudio(true)
            } else {
                audioProcessors.addAll(audioProcessorsFor(clip, outputDurationMs, effective, false, allowEnvelope = false))
            }
            if (audioProcessors.isNotEmpty() || clipVideoEffects.isNotEmpty()) {
                builder.setEffects(Effects(audioProcessors, clipVideoEffects))
            }
            return builder.build()
        }
        val seqBuilder = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_VIDEO, C.TRACK_TYPE_AUDIO))
        val transitionSecondaryBuilders = ArrayList<EditedMediaItemSequence>()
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
            val clipId = clip.strVal("id") ?: ""
            val startMs = max(0, clip.intVal("timeline_start_ms") ?: 0)
            val inMs = max(0, source.intVal("in_ms") ?: 0)
            val outMs = source.intVal("out_ms") ?: inMs
            val sourceDurationMs = max(1, outMs - inMs)
            val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
            val itemDurationMs = max(1, SpeedCurveSupport.durationMs(inMs, outMs, speed, clip["speed_curve"]))
            val outgoingWin = if (useVideoTransitions) videoOutgoingWindow[clipId] else null
            val inRight = if (useVideoTransitions) videoIncomingRight[clipId] ?: 0 else 0
            val outRight = if (outgoingWin != null) max(0, outgoingWin.winEndMs - (startMs + itemDurationMs)) else 0
            val primaryStart = startMs + inRight
            val primaryDuration = itemDurationMs + outRight - inRight
            if (primaryDuration <= 0) {
                warnings.add("转场窗口重叠，已跳过片段：${asset.strVal("name") ?: assetId}")
                continue
            }
            val primarySourceIn = inMs + inRight
            val primarySourceOut = outMs + outRight
            if (primaryStart > cursorMs) {
                seqBuilder.addGap((primaryStart - cursorMs).toLong() * 1000L)
                cursorMs = primaryStart
            } else if (primaryStart < cursorMs) {
                warnings.add("片段存在重叠，已顺延处理：${asset.strVal("name") ?: assetId}")
            }
            val dissolve = outgoingWin?.let { win ->
                CrossDissolveEffect(
                    startLocalMs = (win.winStartMs - primaryStart).toDouble(),
                    windowDurationMs = win.winEndMs - win.winStartMs,
                    curve = win.curve,
                    outgoing = true,
                )
            }
            val edited = buildV1Edited(
                clip = clip,
                asset = asset,
                file = file,
                assetType = assetType,
                sourceInMs = primarySourceIn,
                sourceOutMs = primarySourceOut,
                outputDurationMs = primaryDuration,
                // A linked av-group carries its audio on the audio-track twin clip; suppress the
                // video clip's embedded audio to avoid double playback (PC mixes audio tracks only).
                removeAudio = clip.strVal("linked_group_id") != null,
                dissolve = dissolve,
            )
            seqBuilder.addItem(edited)
            cursorMs = max(cursorMs, primaryStart) + primaryDuration
            clipCount += 1
        }
        if (clipCount == 0) {
            throw IllegalArgumentException("时间线没有可用的视频/图片片段（素材可能缺失或尚未同步）")
        }
        if (useVideoTransitions) {
            for (win in videoWindows) {
                val toClip = clipById[win.toItemId] ?: continue
                val toAssetId = toClip.objVal("source")?.strVal("asset_id") ?: continue
                val toAsset = assetById[toAssetId] ?: continue
                val relativePath = toAsset.objVal("source")?.strVal("relative_path")
                val toFile = relativePath?.let { paths.resolveProjectFile(project.id, it) }?.takeIf { it.isFile }
                if (toFile == null) continue
                val toAssetType = toAsset.strVal("type") ?: "video"
                if (toAssetType != "video" && toAssetType != "image") continue
                val toStart = max(0, toClip.intVal("timeline_start_ms") ?: 0)
                val toIn = max(0, toClip.objVal("source")?.intVal("in_ms") ?: 0)
                val effLeft = max(0, toStart - win.winStartMs)
                val effRight = max(0, win.winEndMs - toStart)
                val windowDuration = win.winEndMs - win.winStartMs
                if (windowDuration <= 0) continue
                val secondaryIn = max(0, toIn - effLeft)
                val secondaryOut = toIn + effRight
                if (secondaryOut <= secondaryIn) continue
                val secondaryEdited = buildV1Edited(
                    clip = toClip,
                    asset = toAsset,
                    file = toFile,
                    assetType = toAssetType,
                    sourceInMs = secondaryIn,
                    sourceOutMs = secondaryOut,
                    outputDurationMs = windowDuration,
                    removeAudio = true,
                    dissolve = null,
                )
                val secondaryBuilder = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_VIDEO))
                if (win.winStartMs > 0) secondaryBuilder.addGap(win.winStartMs.toLong() * 1000L)
                secondaryBuilder.addItem(secondaryEdited)
                transitionSecondaryBuilders.add(secondaryBuilder.build())
            }
        }
        val sequences = ArrayList<EditedMediaItemSequence>()
        var audioEndMs = 0
        var legacyBgmSequence: EditedMediaItemSequence? = null

        // Builds the audio-only sequences for one audible audio track: clip speed providers,
        // envelopes/fades/gain, P12 audio crossfades and per-clip warnings. The returned builders
        // are padded to the final composition length by the caller.
        fun buildAudioTrackSequences(audioTrack: JsonObject): AudioTrackBuild {
            val audioClips = (audioTrack.arrVal("items") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .filter { it.strVal("kind") == "clip" && it.boolVal("enabled") != false }
                .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
            if (audioClips.isEmpty()) return AudioTrackBuild(emptyList(), 0)
            val audioTrackId = audioTrack.strVal("id") ?: ""
            val audioClipById = audioClips.associateBy { it.strVal("id") ?: "" }
            val audioTransitions = parsedTransitions.filter {
                it.type == TransitionSupport.AUDIO_CROSSFADE.type && it.trackId == audioTrackId
            }
            val useAudioTransitions = renderTransitions && audioTransitions.isNotEmpty()
            val audioHandles = HashMap<String, ClipHandles>()
            val audioGainsByClip = HashMap<String, MutableList<AudioSupport.TransitionGain>>()
            if (useAudioTransitions) {
                for (transition in audioTransitions) {
                    val fromClip = audioClipById[transition.fromItemId] ?: continue
                    val toClip = audioClipById[transition.toItemId] ?: continue
                    val fromAsset = assetById[fromClip.objVal("source")?.strVal("asset_id") ?: ""]
                    val toAsset = assetById[toClip.objVal("source")?.strVal("asset_id") ?: ""]
                    val fromStart = max(0, fromClip.intVal("timeline_start_ms") ?: 0)
                    val fromDuration = max(1, EditingDocuments.itemDurationMs(fromClip))
                    val fromEnd = fromStart + fromDuration
                    val toStart = max(0, toClip.intVal("timeline_start_ms") ?: 0)
                    if (fromEnd != toStart) {
                        warnings.add("音频转场切点不连续，已跳过：${transition.id}")
                        continue
                    }
                    val (winStart, winEnd) = TransitionSupport.window(transition, toStart)
                    val desiredLeft = minOf(max(0, toStart - winStart), toStart)
                    val desiredRight = max(0, winEnd - toStart)
                    val fromOutMs = fromClip.objVal("source")?.intVal("out_ms") ?: 0
                    val fromAvailOut = assetDurationOf(fromAsset)?.let { max(0, it - fromOutMs) } ?: desiredRight
                    val toInMs = toClip.objVal("source")?.intVal("in_ms") ?: 0
                    val toAvailIn = minOf(toInMs, toStart)
                    val effRight = minOf(desiredRight, fromAvailOut)
                    val effLeft = minOf(desiredLeft, toAvailIn)
                    if (effRight < desiredRight || effLeft < desiredLeft) {
                        warnings.add(
                            "音频转场素材余量不足，已按可用余量处理：${transition.fromItemId} → ${transition.toItemId}",
                        )
                    }
                    val fromHandles = audioHandles.getOrPut(transition.fromItemId) { ClipHandles() }
                    fromHandles.rightMs = max(fromHandles.rightMs, effRight)
                    val toHandles = audioHandles.getOrPut(transition.toItemId) { ClipHandles() }
                    toHandles.leftMs = max(toHandles.leftMs, effLeft)
                    val overlapMs = effLeft + effRight
                    if (overlapMs > 0) {
                        val windowStart = (toStart - effLeft).toDouble()
                        val windowEnd = (toStart + effRight).toDouble()
                        audioGainsByClip.getOrPut(transition.fromItemId) { ArrayList() }.add(
                            AudioSupport.TransitionGain(windowStart, windowEnd, incoming = false, curve = transition.curve),
                        )
                        audioGainsByClip.getOrPut(transition.toItemId) { ArrayList() }.add(
                            AudioSupport.TransitionGain(windowStart, windowEnd, incoming = true, curve = transition.curve),
                        )
                    } else {
                        warnings.add("音频转场窗口无可用素材余量，将保持硬切：${transition.id}")
                    }
                }
            }
            var trackClipCount = 0
            val builtSequences = ArrayList<Pair<EditedMediaItemSequence.Builder, Int>>()
            val audioSeqBuilder = if (useAudioTransitions) null else EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_AUDIO))
            var audioCursorMs = 0
            for (clip in audioClips) {
                val source = clip.objVal("source") ?: continue
                val assetId = source.strVal("asset_id") ?: continue
                val asset = assetById[assetId]
                if (asset == null) {
                    warnings.add("跳过音频：素材 $assetId 不在工程中")
                    continue
                }
                val audioAssetType = asset.strVal("type") ?: ""
                if (audioAssetType != "audio" && audioAssetType != "video") {
                    warnings.add("跳过非音频素材：${asset.strVal("name") ?: assetId}")
                    continue
                }
                if (audioAssetType == "video" && asset.objVal("source")?.objVal("probe")?.boolVal("has_audio") == false) {
                    warnings.add("跳过无音轨视频的联动音频：${asset.strVal("name") ?: assetId}")
                    continue
                }
                val relativePath = asset.objVal("source")?.strVal("relative_path")
                val file: File? = relativePath?.let { paths.resolveProjectFile(project.id, it) }?.takeIf { it.isFile }
                if (file == null) {
                    warnings.add("跳过音频：素材文件缺失 ${asset.strVal("name") ?: assetId}")
                    continue
                }
                val clipId = clip.strVal("id") ?: ""
                val startMs = max(0, clip.intVal("timeline_start_ms") ?: 0)
                val inMs = max(0, source.intVal("in_ms") ?: 0)
                val outMs = source.intVal("out_ms") ?: inMs
                val sourceDurationMs = max(1, outMs - inMs)
                val speed = (clip.doubleVal("speed") ?: 1.0).takeIf { it > 0.0 } ?: 1.0
                val itemDurationMs = max(1, SpeedCurveSupport.durationMs(inMs, outMs, speed, clip["speed_curve"]))
                val handles = if (useAudioTransitions) audioHandles[clipId] else null
                val leftHandle = handles?.leftMs ?: 0
                val rightHandle = handles?.rightMs ?: 0
                val placedStart = startMs - leftHandle
                val extendedDurationMs = leftHandle + itemDurationMs + rightHandle
                val sourceInEff = max(0, inMs - leftHandle)
                val sourceOutEff = outMs + rightHandle
                val sourceDurationEff = max(1, sourceOutEff - sourceInEff)
                if (!useAudioTransitions) {
                    if (startMs > audioCursorMs) {
                        audioSeqBuilder!!.addGap((startMs - audioCursorMs).toLong() * 1000L)
                        audioCursorMs = startMs
                    } else if (startMs < audioCursorMs) {
                        warnings.add("音频片段存在重叠，已顺延处理：${asset.strVal("name") ?: assetId}")
                    }
                }
                val (volume, muted) = EditingDocuments.audioState(clip)
                val envPoints = AudioSupport.envelopePointsFromItem(clip)
                val effective = if (muted) 0.0 else volume
                if (muted || (envPoints == null && effective <= 0.0001)) {
                    if (!useAudioTransitions) {
                        audioSeqBuilder!!.addGap(itemDurationMs.toLong() * 1000L)
                        audioCursorMs = max(audioCursorMs, startMs) + itemDurationMs
                    }
                    trackClipCount += 1
                    continue
                }
                val item = MediaItem.Builder()
                    .setUri(Uri.fromFile(file))
                    .setClippingConfiguration(
                        MediaItem.ClippingConfiguration.Builder()
                            .setStartPositionMs(sourceInEff.toLong())
                            .setEndPositionMs(sourceOutEff.toLong())
                            .build(),
                    )
                    .build()
                val fullSourceMs = max(
                    sourceOutEff,
                    asset.objVal("source")?.objVal("probe")?.intVal("duration_ms")
                        ?: asset.objVal("analysis")?.intVal("duration_ms")
                        ?: outMs,
                )
                val builder = EditedMediaItem.Builder(item)
                    .setDurationUs(fullSourceMs.toLong() * 1000L)
                    .setRemoveVideo(true)
                speedProviderFor(clip, speed, if (useAudioTransitions) sourceDurationEff else sourceDurationMs)?.let { builder.setSpeed(it) }
                val processors = audioProcessorsFor(
                    clip = clip,
                    durationMs = itemDurationMs,
                    volume = effective,
                    muted = muted,
                    allowEnvelope = true,
                    placeMs = if (useAudioTransitions) placedStart.toDouble() else 0.0,
                    itemStartMs = if (useAudioTransitions) startMs.toDouble() else 0.0,
                    transitionGains = if (useAudioTransitions) audioGainsByClip[clipId] ?: emptyList() else emptyList(),
                    resetLocalOnFlush = useAudioTransitions,
                )
                if (processors.isNotEmpty()) {
                    builder.setEffects(Effects(processors, emptyList()))
                }
                if (useAudioTransitions) {
                    val seq = EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_AUDIO))
                    if (placedStart > 0) seq.addGap(placedStart.toLong() * 1000L)
                    seq.addItem(builder.build())
                    builtSequences.add(seq to (placedStart + extendedDurationMs))
                } else {
                    audioSeqBuilder!!.addItem(builder.build())
                    audioCursorMs = max(audioCursorMs, startMs) + itemDurationMs
                }
                trackClipCount += 1
            }
            if (trackClipCount > 0 && !useAudioTransitions) {
                builtSequences.add(audioSeqBuilder!! to audioCursorMs)
            }
            return AudioTrackBuild(builtSequences, trackClipCount)
        }

        // Each audible audio track (visible, not muted, solo-filtered) becomes its own audio-only
        // sequence (or several when P12 audio crossfades are rendered); hidden/muted tracks stay silent.
        val audioBuilders = ArrayList<Pair<EditedMediaItemSequence.Builder, Int>>()
        var audioClipCount = 0
        if (TrackStateSupport.hasAudioTracks(sequenceObj)) {
            for (audioTrack in TrackStateSupport.audibleAudioTracks(sequenceObj)) {
                val built = buildAudioTrackSequences(audioTrack)
                audioClipCount += built.clipCount
                audioBuilders.addAll(built.builders)
                for ((_, endMs) in built.builders) {
                    audioEndMs = max(audioEndMs, endMs)
                }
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
        // Secondary video sequences sit beneath the primary V1 sequence and only carry transition
        // overlap windows (leading gap + incoming clip); the primary fades out over them.
        sequences.addAll(transitionSecondaryBuilders)
        for ((builder, endMs) in audioBuilders) {
            if (totalEndMs > endMs) builder.addGap((totalEndMs - endMs).toLong() * 1000L)
            sequences.add(builder.build())
        }
        legacyBgmSequence?.let { sequences.add(it) }
        val overlayEntries = collectTextEntries(doc)
        val videoEffects = ArrayList<Effect>()
        videoEffects.add(Presentation.createForWidthAndHeight(width, height, Presentation.LAYOUT_SCALE_TO_FIT))
        val fontFiles = collectProjectFontFiles(doc, paths, project.id)
        val fontRefs = collectProjectFontRefs(doc, paths, project.id)
        val overlayImages = collectOverlayImageEntries(doc, assetById, paths, project.id, width, fontRefs, warnings)
        for (entry in overlayImages) {
            videoEffects.add(ImageOverlayEffect(entry, formatWidth, formatHeight))
        }
        var subtitleCount = 0
        if (subtitlesEnabled && overlayEntries.isNotEmpty()) {
            videoEffects.add(
                OverlayEffect(listOf(SubtitleBitmapOverlay(overlayEntries, width, height, formatWidth, formatHeight, fontFiles))),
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
    private fun collectProjectFontFiles(doc: JsonObject, paths: StoryForgePaths, projectId: String): Map<String, File> {
        val fonts = (doc["fonts"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val result = LinkedHashMap<String, File>()
        for (font in fonts) {
            val id = font.strVal("id") ?: continue
            val relative = font.strVal("relative_path") ?: continue
            val file = paths.resolveProjectFile(projectId, relative)?.takeIf { it.isFile } ?: continue
            result[id] = file
        }
        return result
    }

    private fun collectProjectFontRefs(doc: JsonObject, paths: StoryForgePaths, projectId: String): List<ProjectFontRef> {
        val fonts = (doc["fonts"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList()
        val result = ArrayList<ProjectFontRef>()
        for (font in fonts) {
            val relative = font.strVal("relative_path") ?: continue
            val file = paths.resolveProjectFile(projectId, relative)?.takeIf { it.isFile } ?: continue
            result.add(
                ProjectFontRef(
                    family = font.strVal("family") ?: "",
                    name = font.strVal("name") ?: "",
                    file = file,
                ),
            )
        }
        return result
    }

    private fun collectOverlayImageEntries(
        doc: JsonObject,
        assetById: Map<String, JsonObject>,
        paths: StoryForgePaths,
        projectId: String,
        outputWidth: Int,
        projectFonts: List<ProjectFontRef>,
        warnings: MutableList<String>,
    ): List<OverlayImageEntry> {
        val result = ArrayList<OverlayImageEntry>()
        val sequence = EditingDocuments.firstSequence(doc) ?: return result
        val tracks = (sequence.arrVal("tracks") ?: JsonArray(emptyList()))
            .mapNotNull { it as? JsonObject }
            .filter { it.strVal("type") == "overlay" && !TrackStateSupport.isHidden(it) }
            .sortedBy { it.intVal("index") ?: 0 }
        for (track in tracks) {
            val items = (track.arrVal("items") ?: JsonArray(emptyList()))
                .mapNotNull { it as? JsonObject }
                .filter { (it.strVal("kind") ?: "overlay") == "overlay" && it.boolVal("enabled") != false }
                .sortedBy { it.intVal("timeline_start_ms") ?: 0 }
            for (item in items) {
                val itemId = item.strVal("id") ?: ""
                val label = item.strVal("name") ?: itemId.ifBlank { "叠加" }
                val artText = item.objVal("art_text")
                if (artText != null) {
                    val templateId = artText.strVal("template_asset_id") ?: ""
                    val template = assetById[templateId]
                    if (template == null || template.strVal("type") != "art_text") {
                        warnings.add("跳过艺术字：模板不存在或类型不正确 $label")
                        continue
                    }
                    val relativePath = template.objVal("source")?.strVal("relative_path")
                    val file = relativePath?.let { paths.resolveProjectFile(projectId, it) }?.takeIf { it.isFile }
                    if (file == null) {
                        warnings.add("跳过艺术字：模板文件缺失 $label")
                        continue
                    }
                    val rendered = try {
                        ArtTextRenderer.render(
                            templateBytes = file.readBytes(),
                            slots = artText.objVal("slots"),
                            metaFonts = template.objVal("text"),
                            projectFonts = projectFonts,
                            targetWidth = outputWidth,
                        )
                    } catch (error: Exception) {
                        warnings.add("艺术字渲染失败（$label）：${error.message ?: "模板格式错误"}")
                        null
                    }
                    if (rendered == null) continue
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
                            assetId = templateId,
                            assetName = template.strVal("name") ?: templateId,
                            file = null,
                            startMs = start,
                            endMs = start + duration,
                            fit = "contain",
                            blendMode = blend,
                            transform = TransformSupport.parse(item.objVal("transform")),
                            preloaded = ImageOverlayBitmapRenderer.DecodedSource(rendered, rendered.width, rendered.height),
                        ),
                    )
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
            if (TrackStateSupport.isHidden(track)) continue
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
