package com.storyforge.lite.analysis

import kotlinx.serialization.json.JsonObject

/** All times are integer milliseconds in the original video timebase; spans are half-open [start, end). */
data class TimeSpan(val startMs: Int, val endMs: Int)

data class WarningInfo(
    val code: String,
    val message: String,
    val dimension: String? = null,
    val count: Int? = null,
)

data class MediaInfo(
    val sourceVideoName: String,
    val durationMs: Int?,
    val hasAudio: Boolean,
    val mediaType: String,
)

data class FrameRecord(
    val frameId: String,
    val timestampMs: Int,
    val file: String?,
    val description: String? = null,
    val reason: String = "representative",
    val changeSignalId: String? = null,
    val requestedMs: Int? = timestampMs,
    val extractedMs: Int? = timestampMs,
    val approximate: Boolean = false,
    val nearDuplicateOf: String? = null,
)

data class ChangeSignalRecord(
    val signalId: String,
    val segmentId: String,
    val source: String,
    val peakMs: Int,
    val span: TimeSpan,
    val strength: Double,
    val beforeMs: Int? = null,
    val afterMs: Int? = null,
    val selectedFrameIds: List<String> = emptyList(),
    val pairComplete: Boolean = true,
)

data class ExcludedRange(val span: TimeSpan, val reason: String, val reasons: List<String> = listOf(reason))

data class VisualChange(val span: TimeSpan, val description: String, val frameIds: List<String>, val confidence: Double?)

data class VisualSegmentResult(
    val segmentId: String,
    val span: TimeSpan,
    val frames: List<FrameRecord>,
    val summary: String,
    val changes: List<VisualChange> = emptyList(),
    val status: String = "ok",
    val changeSignals: List<ChangeSignalRecord> = emptyList(),
)

data class VisualResult(
    val segments: List<VisualSegmentResult>,
    val excludedRanges: List<ExcludedRange> = emptyList(),
    val changeSignals: List<ChangeSignalRecord> = emptyList(),
    val status: String = "ok",
)

data class VisualChangeRecord(
    val changeId: String,
    val sceneId: String,
    val span: TimeSpan,
    val description: String,
    val frameIds: List<String>,
    val confidence: Double?,
)

data class SoundLabel(val label: String, val score: Double)

data class SoundEvent(
    val eventId: String,
    val span: TimeSpan,
    val label: String,
    val score: Double,
    val windowCount: Int,
    val alternatives: List<SoundLabel> = emptyList(),
)

data class AudioClip(val clipId: String, val eventId: String, val trimSpan: TimeSpan, val file: String?)

data class AudioResult(
    val hasAudio: Boolean,
    val events: List<SoundEvent> = emptyList(),
    val clips: List<AudioClip> = emptyList(),
    val status: String = "ok",
    val warnings: List<WarningInfo> = emptyList(),
)

data class Utterance(
    val utteranceId: String,
    val span: TimeSpan,
    val text: String,
    val language: String,
    val status: String,
    val sourceVadSpans: List<TimeSpan> = emptyList(),
    val paddingMs: Int = 0,
    val file: String? = null,
    val asrSpan: TimeSpan? = null,
    val error: String? = null,
)

data class SpeechResult(
    val hasSpeech: Boolean,
    val vadRanges: List<TimeSpan> = emptyList(),
    val utterances: List<Utterance> = emptyList(),
    val transcript: String = "",
    val languageRequested: String = "auto",
    val status: String = "ok",
    val warnings: List<WarningInfo> = emptyList(),
)

data class EntityRef(val name: String, val description: String, val sceneIds: List<String>)

data class EditingSuggestion(val span: TimeSpan, val suggestion: String, val reason: String)

data class OverallEvidence(
    val sceneIds: List<String> = emptyList(),
    val changeIds: List<String> = emptyList(),
    val audioEventIds: List<String> = emptyList(),
    val utteranceIds: List<String> = emptyList(),
)

data class OverallAnalysis(
    val source: String,
    val title: String,
    val oneLineSummary: String,
    val summary: String,
    val contentType: String,
    val tone: List<String>,
    val narrativeStructure: List<JsonObject>,
    val mainSubjects: List<EntityRef>,
    val locations: List<EntityRef>,
    val keywords: List<String>,
    val crossModalInsights: List<String>,
    val evidence: OverallEvidence,
    val editingSuggestions: List<EditingSuggestion>,
)

data class SceneAnalysis(
    val sceneId: String,
    val status: String,
    val summary: String,
    val tags: List<String>,
    val narrativeRole: String,
    val crossModal: List<String>,
    val highlight: Boolean,
)

data class KeyMoment(
    val momentId: String,
    val span: TimeSpan,
    val title: String,
    val description: String,
    val reason: String,
    val sceneId: String?,
    val modalities: List<String>,
)

data class AggregationResult(
    val overall: OverallAnalysis,
    val sceneSummaries: List<SceneAnalysis>,
    val keyMoments: List<KeyMoment>,
    val facets: JsonObject,
    val warnings: List<WarningInfo> = emptyList(),
    val status: String = "ok",
)

data class SceneBundle(
    val sceneId: String,
    val status: String,
    val span: TimeSpan,
    val visualSummary: String,
    val changes: List<VisualChangeRecord>,
    val audioEvents: List<SoundEvent>,
    val utterances: List<Utterance>,
    val usableRanges: List<TimeSpan>,
)

data class AnalysisResult(
    val media: MediaInfo,
    val visual: VisualResult,
    val audio: AudioResult,
    val speech: SpeechResult,
    val aggregation: AggregationResult?,
    val status: String,
    val warnings: List<WarningInfo>,
)
