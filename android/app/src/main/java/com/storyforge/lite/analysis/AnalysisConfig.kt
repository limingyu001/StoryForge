package com.storyforge.lite.analysis

import com.storyforge.lite.core.TimeUtil
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Frozen Android lightweight analysis parameters. The signature only changes when this file changes. */
object AnalysisConfig {
    const val PIPELINE_VERSION = "analysis-pipeline-android-1"
    const val IMAGE_PIPELINE_VERSION = "analysis-image-pipeline-android-1"
    const val DETAIL_SCHEMA = "2.0"
    const val INDEX_SCHEMA = "1.0"
    const val EMBEDDING_DIM = 1024
    const val EMBEDDING_BYTES = EMBEDDING_DIM * 4

    // Visual sampling / segmentation
    const val SCAN_INTERVAL_MS = 1000
    const val FRAME_INTERVAL_MS = 2000
    const val MAX_FRAMES_PER_SEGMENT = 16
    const val MAX_SEGMENT_MS = 30000
    const val TARGET_SEGMENT_MS = 20000
    const val MIN_SEGMENT_MS = 4000
    const val SPLIT_SNAP_WINDOW_MS = 3000
    const val DIFF_CUT_THRESHOLD = 12.0
    const val MOTION_THRESHOLD = 8.0
    const val CHANGE_MIN_SPAN_MS = 1000
    const val CHANGE_PEAK_MIN_GAP_MS = 1500
    const val CHANGE_BEFORE_OFFSET_MS = 1000
    const val CHANGE_AFTER_OFFSET_MS = 0
    const val SCENE_CUT_GUARD_MS = 500
    const val MAX_CHANGE_SIGNALS_PER_SEGMENT = 8
    const val MAX_CHANGE_FRAMES_PER_SEGMENT = 8
    const val FRAME_DEDUP_GAP_MS = 500
    const val MODEL_FRAME_MAX_WIDTH = 960
    const val MODEL_FRAME_JPEG_QUALITY = 77
    const val FRAME_EVIDENCE_JPEG_QUALITY = 88
    const val DESCRIBE_BATCH_SIZE = 4
    const val CHANGE_MIN_CONFIDENCE = 0.75
    const val CHANGE_MAX_FRAME_GAP_MS = 10000

    // Silero VAD (matches PC config.json)
    const val VAD_SAMPLE_RATE = 16000
    const val VAD_CHUNK_SAMPLES = 512
    const val VAD_CONTEXT_SAMPLES = 64
    const val VAD_CHUNK_MS = 32
    const val VAD_THRESHOLD = 0.5
    const val VAD_NEG_THRESHOLD = 0.35
    const val VAD_MIN_SPEECH_MS = 250
    const val VAD_MIN_SILENCE_MS = 300
    const val VAD_SPEECH_PAD_MS = 0

    // Speech / ASR
    const val SPEECH_MERGE_GAP_MS = 500
    const val SPEECH_MAX_UTTERANCE_MS = 30000
    const val SPEECH_MIN_UTTERANCE_MS = 300
    const val SPEECH_PADDING_MS = 200
    const val SPEECH_MAX_REQUESTS = 200
    const val SPEECH_LANGUAGE = "auto"
    const val ASR_MAX_BASE64_BYTES = 9_500_000

    // Aggregation
    const val AGG_SINGLE_MAX_MS = 180000
    const val AGG_SINGLE_MAX_CHARS = 12000
    const val AGG_CHUNK_MAX_MS = 180000
    const val AGG_CHUNK_MAX_CHARS = 8000
    const val AGG_MAX_SCENE_SUMMARY_CHARS = 120
    const val AGG_MAX_OVERALL_CHARS = 600
    const val AGG_MAX_KEY_MOMENTS = 8
    const val AGG_OUTPUT_LANGUAGE = "zh"

    // Index budget
    const val SEARCH_INDEX_MAX_BYTES = 8192
    const val INDEX_MAX_SCENES = 24

    // Embedding batching (DashScope native caps a batch at 10; OpenAI-compatible at 16 on phone)
    const val EMBEDDING_BATCH_NATIVE = 10
    const val EMBEDDING_BATCH_OPENAI = 16

    val pipelineSignature: String by lazy { signature(PIPELINE_VERSION) }
    val imagePipelineSignature: String by lazy { signature(IMAGE_PIPELINE_VERSION) }

    private fun signature(version: String): String {
        val canonical = buildJsonObject {
            put("aggregation", buildJsonObject {
                put("output_language", AGG_OUTPUT_LANGUAGE)
                put("single_max_ms", AGG_SINGLE_MAX_MS)
                put("single_max_chars", AGG_SINGLE_MAX_CHARS)
                put("chunk_max_ms", AGG_CHUNK_MAX_MS)
                put("chunk_max_chars", AGG_CHUNK_MAX_CHARS)
                put("max_scene_summary_chars", AGG_MAX_SCENE_SUMMARY_CHARS)
                put("max_overall_chars", AGG_MAX_OVERALL_CHARS)
                put("max_key_moments", AGG_MAX_KEY_MOMENTS)
            })
            put("output", buildJsonObject {
                put("search_index_max_bytes", SEARCH_INDEX_MAX_BYTES)
                put("index_max_scenes", INDEX_MAX_SCENES)
            })
            put("speech", buildJsonObject {
                put("language", SPEECH_LANGUAGE)
                put("merge_gap_ms", SPEECH_MERGE_GAP_MS)
                put("max_utterance_ms", SPEECH_MAX_UTTERANCE_MS)
                put("min_utterance_ms", SPEECH_MIN_UTTERANCE_MS)
                put("padding_ms", SPEECH_PADDING_MS)
            })
            put("vad", buildJsonObject {
                put("chunk_ms", VAD_CHUNK_MS)
                put("min_silence_ms", VAD_MIN_SILENCE_MS)
                put("min_speech_ms", VAD_MIN_SPEECH_MS)
                put("neg_threshold", VAD_NEG_THRESHOLD)
                put("speech_pad_ms", VAD_SPEECH_PAD_MS)
                put("threshold", VAD_THRESHOLD)
            })
            put("visual", buildJsonObject {
                put("change_max_frame_gap_ms", CHANGE_MAX_FRAME_GAP_MS)
                put("change_min_confidence", CHANGE_MIN_CONFIDENCE)
                put("change_min_span_ms", CHANGE_MIN_SPAN_MS)
                put("change_peak_min_gap_ms", CHANGE_PEAK_MIN_GAP_MS)
                put("describe_batch_size", DESCRIBE_BATCH_SIZE)
                put("frame_interval_ms", FRAME_INTERVAL_MS)
                put("max_frames_per_segment", MAX_FRAMES_PER_SEGMENT)
                put("max_segment_ms", MAX_SEGMENT_MS)
                put("min_segment_ms", MIN_SEGMENT_MS)
                put("model_frame_jpeg_quality", MODEL_FRAME_JPEG_QUALITY)
                put("model_frame_max_width", MODEL_FRAME_MAX_WIDTH)
                put("motion_threshold", MOTION_THRESHOLD)
                put("scan_interval_ms", SCAN_INTERVAL_MS)
                put("target_segment_ms", TARGET_SEGMENT_MS)
            })
        }.toString()
        return AnalysisJson.sha256Hex(version.toByteArray(Charsets.UTF_8) + byteArrayOf(0) + canonical.toByteArray(Charsets.UTF_8))
    }

    fun nowUtcIso(): String = TimeUtil.nowIso()
}
