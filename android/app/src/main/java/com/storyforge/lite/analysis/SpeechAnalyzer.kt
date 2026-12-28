package com.storyforge.lite.analysis

import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.util.Locale
import java.util.concurrent.Callable
import java.util.concurrent.ExecutionException
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

class SpeechAnalyzer(
    context: android.content.Context,
    paths: com.storyforge.lite.data.StoryForgePaths,
    private val cloud: CloudModelClient,
    private val runDir: File,
) {
    private val vadEngine = SileroVadEngine(context, paths)

    data class SpeechAnalysisOutput(val speech: SpeechResult, val audioWarnings: List<WarningInfo>)

    fun analyze(audioWav: File, durationMs: Int, onVadDone: () -> Unit = {}): SpeechAnalysisOutput {
        val vadRanges: List<TimeSpan>
        try {
            vadRanges = vadEngine.detect(audioWav)
        } catch (error: Exception) {
            val detail = (error.message ?: error.javaClass.simpleName).take(300)
            val warning = WarningInfo("vad_failed", "Silero VAD 执行失败", "speech", 1)
            val audioWarning = WarningInfo("vad_failed", detail, "speech", 1)
            return SpeechAnalysisOutput(
                SpeechResult(false, emptyList(), emptyList(), "", AnalysisConfig.SPEECH_LANGUAGE, "unavailable", listOf(warning)),
                listOf(audioWarning),
            )
        }
        onVadDone()
        if (vadRanges.isEmpty()) {
            return SpeechAnalysisOutput(SpeechResult(false, emptyList(), emptyList(), "", AnalysisConfig.SPEECH_LANGUAGE, "ok", emptyList()), emptyList())
        }
        val utterances = buildUtterances(audioWav, durationMs, vadRanges)
        if (utterances.isEmpty()) {
            val warning = WarningInfo("asr_no_utterances", "VAD 有语音但无法生成句段", "speech", 1)
            return SpeechAnalysisOutput(
                SpeechResult(true, vadRanges, emptyList(), "", AnalysisConfig.SPEECH_LANGUAGE, "partial", listOf(warning)),
                emptyList(),
            )
        }
        // Missing ASR configuration is a hard error (same as PC ensure_models_configured("asr")).
        cloud.requirePurpose("asr")

        var selected = utterances
        if (selected.size > AnalysisConfig.SPEECH_MAX_REQUESTS) {
            val keep = selected.sortedByDescending { it.span.endMs - it.span.startMs }
                .take(AnalysisConfig.SPEECH_MAX_REQUESTS)
                .map { it.utteranceId }
                .toSet()
            selected = selected.map { if (it.utteranceId in keep) it else it.copy(status = "skipped") }
        }

        val results = HashMap<String, Triple<String, String, String?>>()
        val pending = ArrayList<Utterance>()
        for (utterance in selected) {
            if (utterance.status == "skipped") {
                results[utterance.utteranceId] = Triple("", "skipped", "max_requests")
            } else {
                pending.add(utterance)
            }
        }
        if (pending.isNotEmpty()) {
            val pool = Executors.newFixedThreadPool(min(2, pending.size))
            try {
                val futures = pending.map { utterance ->
                    val future = pool.submit(Callable {
                        val clip = File(runDir, utterance.file ?: throw RuntimeException("句段音频缺失"))
                        cloud.transcribe(clip.readBytes(), AnalysisConfig.SPEECH_LANGUAGE)
                    })
                    future to utterance
                }
                for ((future, utterance) in futures) {
                    try {
                        val text = future.get().trim()
                        results[utterance.utteranceId] = if (text.isNotEmpty()) {
                            Triple(text, "ok", null)
                        } else {
                            Triple("", "empty", null)
                        }
                    } catch (error: ExecutionException) {
                        val cause = error.cause ?: error
                        if (cause is ModelNotConfiguredException) throw cause
                        results[utterance.utteranceId] = Triple("", "failed", (cause.message ?: cause.javaClass.simpleName).take(300))
                    } catch (error: ModelNotConfiguredException) {
                        throw error
                    }
                }
            } finally {
                pool.shutdown()
                runCatching { pool.awaitTermination(2, TimeUnit.SECONDS) }
            }
        }

        val final = selected.map { utterance ->
            val outcome = results[utterance.utteranceId] ?: Triple("", "failed", "missing_result")
            utterance.copy(text = outcome.first, status = outcome.second, error = outcome.third)
        }.sortedWith(compareBy({ it.span.startMs }, { it.utteranceId }))

        val ok = final.count { it.status == "ok" }
        val failed = final.count { it.status == "failed" }
        val empty = final.count { it.status == "empty" }
        val skipped = final.count { it.status == "skipped" }
        val warnings = ArrayList<WarningInfo>()
        if (failed > 0) warnings.add(WarningInfo("asr_partial", failed.toString() + " 个句段识别失败", "speech", failed))
        if (skipped > 0) warnings.add(WarningInfo("asr_skipped", skipped.toString() + " 个句段被跳过", "speech", skipped))
        if (empty > 0) warnings.add(WarningInfo("asr_empty", empty.toString() + " 个句段识别为空", "speech", empty))
        val status = when {
            ok == 0 && empty == 0 -> "unavailable"
            failed > 0 || skipped > 0 || empty > 0 -> "partial"
            else -> "ok"
        }
        val transcript = final.mapNotNull { it.text.trim().takeIf(String::isNotEmpty) }.joinToString("\n")
        return SpeechAnalysisOutput(
            SpeechResult(true, vadRanges, final, transcript, AnalysisConfig.SPEECH_LANGUAGE, status, warnings),
            emptyList(),
        )
    }

    private data class Piece(val span: TimeSpan, val sourceSpans: List<TimeSpan>, val sectionStart: Int, val sectionEnd: Int)

    private fun buildUtterances(audioWav: File, durationMs: Int, vadRanges: List<TimeSpan>): List<Utterance> {
        val boundaries = intArrayOf(0, durationMs)
        val pieces = ArrayList<Piece>()
        for (index in 0 until boundaries.size - 1) {
            val lower = boundaries[index]
            val sectionEnd = boundaries[index + 1]
            val ranges = clampRanges(vadRanges, lower, sectionEnd)
            for (group in groups(ranges, AnalysisConfig.SPEECH_MERGE_GAP_MS)) {
                for ((span, sourceSpans) in splitGroup(group, AnalysisConfig.SPEECH_MAX_UTTERANCE_MS)) {
                    if (span.endMs - span.startMs >= AnalysisConfig.SPEECH_MIN_UTTERANCE_MS) {
                        pieces.add(Piece(span, sourceSpans, lower, sectionEnd))
                    }
                }
            }
        }
        pieces.sortWith(compareBy({ it.span.startMs }, { it.span.endMs }))
        val utterances = ArrayList<Utterance>()
        for (index in pieces.indices) {
            val piece = pieces[index]
            val previousEnd = if (index > 0) pieces[index - 1].span.endMs else 0
            val nextStart = if (index + 1 < pieces.size) pieces[index + 1].span.startMs else durationMs
            var lower = max(piece.sectionStart, piece.span.startMs - AnalysisConfig.SPEECH_PADDING_MS)
            if (index > 0) lower = max(lower, (previousEnd + piece.span.startMs) / 2)
            var upperBound = min(piece.sectionEnd, piece.span.endMs + AnalysisConfig.SPEECH_PADDING_MS)
            if (index + 1 < pieces.size) upperBound = min(upperBound, (piece.span.endMs + nextStart) / 2)
            val asrSpan = TimeSpan(lower, max(lower, upperBound))
            val clipId = String.format(Locale.US, "uttr_%04d", index + 1)
            val relative = "clips/speech/" + clipId + ".wav"
            val target = File(runDir, relative)
            if (!WavClipper.writeClip(audioWav, asrSpan.startMs, asrSpan.endMs, target)) {
                throw RuntimeException("ASR utterance has no audio frames")
            }
            utterances.add(
                Utterance(
                    utteranceId = clipId,
                    span = piece.span,
                    text = "",
                    language = AnalysisConfig.SPEECH_LANGUAGE,
                    status = "pending",
                    sourceVadSpans = piece.sourceSpans,
                    paddingMs = AnalysisConfig.SPEECH_PADDING_MS,
                    file = relative,
                    asrSpan = asrSpan,
                    error = null,
                ),
            )
        }
        return utterances
    }

    private fun clampRanges(ranges: List<TimeSpan>, lower: Int, upper: Int): List<TimeSpan> {
        val result = ArrayList<TimeSpan>()
        for (span in ranges) {
            val start = max(lower, span.startMs)
            val end = min(upper, span.endMs)
            if (end > start) result.add(TimeSpan(start, end))
        }
        return result.sortedBy { it.startMs }
    }

    private fun groups(ranges: List<TimeSpan>, gapMs: Int): List<List<TimeSpan>> {
        val result = ArrayList<MutableList<TimeSpan>>()
        for (span in ranges) {
            if (result.isNotEmpty() && span.startMs - result.last().last().endMs <= gapMs) {
                result.last().add(span)
            } else {
                result.add(mutableListOf(span))
            }
        }
        return result
    }

    private fun splitGroup(spans: List<TimeSpan>, maxMs: Int): List<Pair<TimeSpan, List<TimeSpan>>> {
        val pieces = ArrayList<Pair<TimeSpan, List<TimeSpan>>>()
        var currentStart: Int? = null
        var currentEnd = 0
        var currentSpans: MutableList<TimeSpan> = ArrayList()
        fun flush() {
            if (currentStart != null) {
                pieces.add(TimeSpan(currentStart!!, currentEnd) to currentSpans)
                currentStart = null
                currentSpans = ArrayList()
            }
        }
        for (span in spans) {
            val duration = span.endMs - span.startMs
            if (duration > maxMs) {
                flush()
                val count = max(1, ceil(duration.toDouble() / maxMs).toInt())
                val step = max(1, ceil(duration.toDouble() / count).toInt())
                var start = span.startMs
                while (start < span.endMs) {
                    val end = min(span.endMs, start + step)
                    pieces.add(TimeSpan(start, end) to listOf(TimeSpan(start, end)))
                    start = end
                }
                continue
            }
            if (currentStart == null) {
                currentStart = span.startMs
                currentEnd = span.endMs
                currentSpans = mutableListOf(span)
            } else if (span.endMs - currentStart!! <= maxMs) {
                currentEnd = span.endMs
                currentSpans.add(span)
            } else {
                flush()
                currentStart = span.startMs
                currentEnd = span.endMs
                currentSpans = mutableListOf(span)
            }
        }
        flush()
        return pieces
    }
}

/** Copies PCM frames out of the 16 kHz mono WAV produced by AudioDecoder into utterance clips. */
object WavClipper {
    private const val RATE = 16000

    fun writeClip(sourceWav: File, startMs: Int, endMs: Int, target: File): Boolean {
        val dataStart = 44L
        val totalFrames = ((sourceWav.length() - dataStart).coerceAtLeast(0L)) / 2L
        val startFrame = (startMs.toLong() * RATE / 1000L).coerceAtLeast(0L).coerceAtMost(totalFrames)
        val endFrame = (endMs.toLong() * RATE / 1000L).coerceAtLeast(startFrame).coerceAtMost(totalFrames)
        if (endFrame <= startFrame) return false
        val byteCount = ((endFrame - startFrame) * 2L).toInt()
        target.parentFile?.mkdirs()
        RandomAccessFile(sourceWav, "r").use { raf ->
            raf.seek(dataStart + startFrame * 2L)
            val data = ByteArray(byteCount)
            raf.readFully(data)
            FileOutputStream(target).use { output ->
                output.write(header(byteCount))
                output.write(data)
            }
        }
        return true
    }

    private fun header(dataSize: Int): ByteArray {
        val out = java.io.ByteArrayOutputStream(44)
        fun intLe(value: Int) {
            out.write(value and 0xff)
            out.write((value ushr 8) and 0xff)
            out.write((value ushr 16) and 0xff)
            out.write((value ushr 24) and 0xff)
        }
        fun shortLe(value: Int) {
            out.write(value and 0xff)
            out.write((value ushr 8) and 0xff)
        }
        out.write("RIFF".toByteArray(Charsets.US_ASCII))
        intLe(36 + dataSize)
        out.write("WAVE".toByteArray(Charsets.US_ASCII))
        out.write("fmt ".toByteArray(Charsets.US_ASCII))
        intLe(16)
        shortLe(1)
        shortLe(1)
        intLe(RATE)
        intLe(RATE * 2)
        shortLe(2)
        shortLe(16)
        out.write("data".toByteArray(Charsets.US_ASCII))
        intLe(dataSize)
        return out.toByteArray()
    }
}
