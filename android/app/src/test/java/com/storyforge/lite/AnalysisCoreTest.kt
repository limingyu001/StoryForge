package com.storyforge.lite

import com.storyforge.lite.analysis.AggregationResult
import com.storyforge.lite.analysis.AnalysisConfig
import android.content.pm.ServiceInfo
import com.storyforge.lite.analysis.AnalysisDocuments
import com.storyforge.lite.analysis.AnalysisForegroundService
import com.storyforge.lite.analysis.AnalysisJson
import com.storyforge.lite.analysis.AnalysisResult
import com.storyforge.lite.analysis.AnalysisValidation
import com.storyforge.lite.analysis.AudioResult
import com.storyforge.lite.analysis.ChunkBuilder
import com.storyforge.lite.analysis.EmbeddingService
import com.storyforge.lite.analysis.EntityRef
import com.storyforge.lite.analysis.FrameRecord
import com.storyforge.lite.analysis.KeyMoment
import com.storyforge.lite.analysis.MediaInfo
import com.storyforge.lite.analysis.OverallAnalysis
import com.storyforge.lite.analysis.OverallEvidence
import com.storyforge.lite.analysis.SceneAnalysis
import com.storyforge.lite.analysis.SceneBundle
import com.storyforge.lite.analysis.SpeechResult
import com.storyforge.lite.analysis.TimeSpan
import com.storyforge.lite.analysis.Utterance
import com.storyforge.lite.analysis.VadAlgorithms
import com.storyforge.lite.analysis.VisualChange
import com.storyforge.lite.analysis.VisualChangeRecord
import com.storyforge.lite.analysis.VisualResult
import com.storyforge.lite.analysis.VisualSegmentResult
import com.storyforge.lite.analysis.buildChangeRecords
import com.storyforge.lite.analysis.buildSceneBundles
import com.storyforge.lite.analysis.mergeWarnings
import com.storyforge.lite.analysis.EditingSuggestion
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import kotlin.math.abs

class AnalysisCoreTest {
    @Test
    fun foregroundServiceTypeUsesPlatformKnownTypesPerSdk() {
        // Regression: MediaProcessing (0x2000) must be passed on API 35+, dataSync before that.
        // The service calls Service.startForeground(id, notification, type) directly because
        // androidx.core 1.15 ServiceCompat masks the type with 0x40000FFF on API 34+, turning
        // MediaProcessing into NONE and crashing with InvalidForegroundServiceTypeException.
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC, AnalysisForegroundService.foregroundServiceTypeForSdk(29))
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC, AnalysisForegroundService.foregroundServiceTypeForSdk(34))
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING, AnalysisForegroundService.foregroundServiceTypeForSdk(35))
        assertEquals(ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING, AnalysisForegroundService.foregroundServiceTypeForSdk(36))
    }

    @Test
    fun vadAlgorithmMatchesPcStateMachine() {
        val high = List(10) { 0.8f }
        val low = List(15) { 0.1f }
        val probs = high + low
        val ranges = VadAlgorithms.rangesFromProbabilities(probs, upper = 10_000)
        assertEquals(1, ranges.size)
        assertEquals(0, ranges[0].startMs)
        assertEquals(320, ranges[0].endMs)

        val padded = VadAlgorithms.rangesFromProbabilities(high + low, padMs = 200, upper = 10_000)
        assertEquals(0, padded[0].startMs)
        assertEquals(520, padded[0].endMs)

        // A 160 ms dip (5 chunks, below neg threshold) must not split speech or end the range early.
        val withShortDip = List(10) { 0.8f } + List(5) { 0.1f } + List(10) { 0.8f }
        val merged = VadAlgorithms.rangesFromProbabilities(withShortDip, upper = 10_000)
        assertEquals(1, merged.size)
        assertEquals(0, merged[0].startMs)
        assertEquals(25 * 32, merged[0].endMs)

        // 5 chunks above threshold are shorter than min_speech_ms (250 ms) and must be dropped.
        val tooShort = List(5) { 0.8f } + List(15) { 0.1f }
        assertTrue(VadAlgorithms.rangesFromProbabilities(tooShort, upper = 10_000).isEmpty())

        // No speech at all.
        assertTrue(VadAlgorithms.rangesFromProbabilities(List(30) { 0.05f }, upper = 10_000).isEmpty())
    }

    @Test
    fun jsonLooseParsingAndPointers() {
        val fenced = AnalysisJson.parseLooseObject("```json\n{\"summary\":\"ok\",\"changes\":[]}\n```")
        assertNotNull(fenced)
        assertEquals("ok", fenced!!["summary"]?.let { (it as JsonPrimitive).content })

        val prose = AnalysisJson.parseLooseArray("结果如下：[{\"frame_id\":\"f1\",\"description\":\"画面\"}] 完毕")
        assertNotNull(prose)
        assertEquals(1, prose!!.size)

        val root = AnalysisJson.parseLooseObject("{\"a\":[{\"b\":2}],\"x\":{\"y\":\"z\"}}")!!
        assertEquals("2", AnalysisJson.resolvePointer(root, "/a/0/b")?.toString())
        assertEquals("z", (AnalysisJson.resolvePointer(root, "/x/y") as JsonPrimitive).content)
        assertNull(AnalysisJson.resolvePointer(root, "/a/5/b"))

        val stripped = AnalysisJson.stripFilesystemPaths(root.cloneWithExtraFile()) as JsonObject
        assertFalse(stripped.toString().contains("work_dir"))
        assertFalse(stripped.toString().contains("\"file\""))
    }

    private fun JsonObject.cloneWithExtraFile(): JsonObject = JsonObject(
        toMutableMap().apply {
            put("work_dir", JsonPrimitive("/secret/path"))
            put("frames", buildJsonArray {
                add(buildJsonObject {
                    put("file", JsonPrimitive("frames/a.jpg"))
                    put("description", JsonPrimitive("画面"))
                })
            })
        },
    )

    @Test
    fun embeddingBlobIsLittleEndian1024Float32() {
        val vector = FloatArray(AnalysisConfig.EMBEDDING_DIM) { index -> if (index == 0) 1f else 0f }
        val blob = EmbeddingService.encode(vector)
        assertEquals(4096, blob.size)
        assertEquals(0, blob[0].toInt())
        assertEquals(0, blob[1].toInt())
        assertEquals(0x80, blob[2].toInt() and 0xff)
        assertEquals(0x3f, blob[3].toInt() and 0xff)
        assertEquals(0, blob[4].toInt())
        val decoded = EmbeddingService.decode(blob)
        assertNotNull(decoded)
        assertEquals(1f, decoded!![0], 0f)
        assertNull(EmbeddingService.decode(ByteArray(1024)))
        assertTrue(AnalysisConfig.pipelineSignature.length == 64)
        assertTrue(AnalysisConfig.pipelineSignature != AnalysisConfig.imagePipelineSignature)
        assertEquals(AnalysisConfig.pipelineSignature, AnalysisConfig.pipelineSignature)
    }

    @Test
    fun chunkBuilderAndDocumentsFollowPcContract() {
        val fixture = fixture()
        val detail = AnalysisDocuments.build(
            result = fixture,
            bundles = buildSceneBundles(fixture.visual, fixture.audio, fixture.speech, buildChangeRecords(fixture.visual)),
            changeRecords = buildChangeRecords(fixture.visual),
            processingMode = "analysis",
            visionModel = "qwen-test",
            asrModel = "mimo-test",
            generatedAt = "2026-01-01T00:00:00Z",
        )
        val (detailDoc, indexDoc) = detail
        assertEquals("2.0", (detailDoc["schema_version"] as JsonPrimitive).content)
        assertEquals("1.0", (indexDoc["schema_version"] as JsonPrimitive).content)
        assertEquals(2, (detailDoc["scenes"] as JsonArray).size)
        AnalysisValidation.validateDocuments(detailDoc, indexDoc)

        val detailMeta = detailDoc["meta"] as JsonObject
        assertEquals("clip.mp4", (detailMeta["source_video"] as JsonPrimitive).content)
        assertEquals("silero-vad-onnx", ((detailMeta["models"] as JsonObject)["vad"] as JsonPrimitive).content)
        assertTrue(AnalysisJson.measureCompactBytes(indexDoc) <= AnalysisConfig.SEARCH_INDEX_MAX_BYTES - 1)

        val built = ChunkBuilder.buildChunks(detailDoc, indexDoc)
        assertTrue(built.chunks.isNotEmpty())
        val kinds = built.chunks.map { it.kind }.toSet()
        assertTrue(kinds.containsAll(listOf("overall", "scene", "utterance", "moment", "frame", "change")))
        assertEquals(built.chunks.size, built.chunks.map { it.chunkKey }.toSet().size)
        for (chunk in built.chunks) {
            assertNotNull("unresolved ref " + chunk.ref, AnalysisJson.resolvePointer(detailDoc, chunk.ref))
            assertEquals(AnalysisJson.sha256Hex(chunk.text), ChunkBuilder.textSha256(chunk.text))
            assertTrue(chunk.chunkKey.isNotBlank())
        }
        val overall = built.chunks.first { it.kind == "overall" }
        assertTrue(overall.text.contains("整体分析"))
        assertTrue(overall.text.contains("标题：海边的一天"))
        val sceneChunk = built.chunks.first { it.kind == "scene" }
        assertTrue(sceneChunk.text.contains("场景 scene_0001"))
        assertTrue(sceneChunk.text.contains("对白："))
        val utteranceChunk = built.chunks.first { it.kind == "utterance" }
        assertTrue(utteranceChunk.text.contains("今天天气真好"))
        val frameChunk = built.chunks.first { it.kind == "frame" }
        assertTrue(frameChunk.text.contains("海边日落"))
        val momentChunk = built.chunks.first { it.kind == "moment" }
        assertTrue(momentChunk.text.contains("关键瞬间：人物入镜"))

        // JSON round-trip keeps refs resolvable (the DB stores compact JSON).
        val reparsedDetail = AnalysisJson.parseLooseObject(detailDoc.toString())!!
        val reparsedIndex = AnalysisJson.parseLooseObject(indexDoc.toString())!!
        AnalysisValidation.validateDocuments(reparsedDetail, reparsedIndex)
        assertTrue(ChunkBuilder.buildChunks(reparsedDetail, reparsedIndex).chunks.size == built.chunks.size)
    }

    @Test
    fun indexFitsBudgetWithDeterministicTrimming() {
        val base = fixture()
        val visualSegments = (1..70).map { index ->
            val start = index * 10_000
            val end = start + 10_000
            VisualSegmentResult(
                segmentId = String.format("scene_%04d", index),
                span = TimeSpan(start, end),
                frames = listOf(
                    FrameRecord(
                        frameId = String.format("f%08d", start),
                        timestampMs = start,
                        file = "frames/s_$index.jpg",
                        description = "这是一个非常长的画面描述，用来触发索引预算裁剪：" + "细节".repeat(20),
                        reason = "anchor",
                    ),
                ),
                summary = "场景摘要".repeat(40),
                status = "ok",
            )
        }
        val durations = 70 * 10_000
        val visual = VisualResult(visualSegments)
        val changeRecords = buildChangeRecords(visual)
        val speechUtterances = (1..90).map { index ->
            Utterance(
                utteranceId = String.format("uttr_%04d", index),
                span = TimeSpan(index * 1000, index * 1000 + 800),
                text = "第 " + index + " 句台词内容比较长一些用于撑大索引", 
                language = "auto",
                status = "ok",
            )
        }
        val speech = SpeechResult(true, speechUtterances.map { it.span }, speechUtterances, "对白", "auto", "ok")
        val sceneSummaries = visualSegments.mapIndexed { index, segment ->
            SceneAnalysis(segment.segmentId, "ok", segment.summary, listOf("标签一", "标签二", "标签三"), "发展", listOf("跨模态说明"), index == 0)
        }
        val keyMoments = (1..8).map { index ->
            KeyMoment(
                momentId = String.format("moment_%04d", index),
                span = TimeSpan(index * 10_000, index * 10_000 + 4000),
                title = "关键瞬间" + index,
                description = "描述".repeat(20),
                reason = "visual_change",
                sceneId = String.format("scene_%04d", index),
                modalities = listOf("visual", "speech"),
            )
        }
        val overall = OverallAnalysis(
            source = "model",
            title = "长视频测试",
            oneLineSummary = "一句话",
            summary = "总结".repeat(300),
            contentType = "vlog",
            tone = listOf("t1", "t2", "t3", "t4", "t5", "t6"),
            narrativeStructure = emptyList(),
            mainSubjects = (1..10).map { EntityRef("角色$it", "", listOf("scene_0001", "scene_0002", "scene_0003", "scene_0004", "scene_0005", "scene_0006")) },
            locations = (1..10).map { EntityRef("地点$it", "", listOf("scene_0001")) },
            keywords = (1..20).map { "关键词$it" },
            crossModalInsights = (1..5).map { "洞察$it" },
            evidence = OverallEvidence(sceneIds = visualSegments.map { it.segmentId }, changeIds = changeRecords.map { it.changeId }, utteranceIds = speechUtterances.map { it.utteranceId }),
            editingSuggestions = emptyList(),
        )
        val facets = buildJsonObject {
            listOf("people", "places", "objects", "actions", "emotions", "topics").forEach { key ->
                put(key, buildJsonArray {
                    (1..12).forEach { index ->
                        add(buildJsonObject {
                            put("name", key + index)
                            put("scene_ids", buildJsonArray {
                                visualSegments.take(10).forEach { segment -> add(JsonPrimitive(segment.segmentId)) }
                            })
                        })
                    }
                })
            }
        }
        val aggregation = AggregationResult(overall, sceneSummaries, keyMoments, facets)
        val result = AnalysisResult(
            media = MediaInfo("long.mp4", durations, true, "video"),
            visual = visual,
            audio = AudioResult(true),
            speech = speech,
            aggregation = aggregation,
            status = "ok",
            warnings = emptyList(),
        )
        val (detail, index) = AnalysisDocuments.build(
            result = result,
            bundles = buildSceneBundles(visual, result.audio, speech, changeRecords),
            changeRecords = changeRecords,
            processingMode = "analysis",
            visionModel = "qwen-test",
            asrModel = "mimo-test",
            generatedAt = "2026-01-01T00:00:00Z",
        )
        assertTrue(AnalysisJson.measureCompactBytes(index) <= AnalysisConfig.SEARCH_INDEX_MAX_BYTES - 1)
        val truncated = index["truncated"] as JsonObject
        assertNotNull(truncated)
        assertTrue(truncated.values.any { (it as JsonPrimitive).content == "true" })

        val tempDir = Files.createTempDirectory("sf-analysis-test").toFile()
        try {
            val written = AnalysisDocuments.writeDocuments(tempDir, detail, index)
            assertTrue(written.indexBytes.size <= AnalysisConfig.SEARCH_INDEX_MAX_BYTES)
            assertTrue(File(tempDir, AnalysisDocuments.DETAIL_FILE).isFile)
            assertTrue(File(tempDir, AnalysisDocuments.INDEX_FILE).isFile)
            assertEquals(written.indexSha256, AnalysisJson.sha256Hex(written.indexBytes))
            assertTrue(written.detailBytes.isNotEmpty())
        } finally {
            tempDir.deleteRecursively()
        }
        assertTrue(AnalysisJson.measureCompactBytes(detail) > 0)
    }

    private fun fixture(): AnalysisResult {
        val visual = VisualResult(
            segments = listOf(
                VisualSegmentResult(
                    segmentId = "scene_0001",
                    span = TimeSpan(0, 20_000),
                    frames = listOf(
                        FrameRecord("f00000000", 0, "frames/scene_0001_00000000.jpg", "海边日落，远处有礁石", "anchor"),
                        FrameRecord("f00017000", 17_000, "frames/scene_0001_00017000.jpg", "一个人走进画面", "change", "signal_0001"),
                        FrameRecord("f00019000", 19_000, "frames/scene_0001_00019000.jpg", "人物站在海边", "change", "signal_0001"),
                    ),
                    summary = "海边日落的远景，人物在镜头末段入镜。",
                    changes = listOf(
                        VisualChange(TimeSpan(17_000, 19_000), "人物入镜", listOf("f00017000", "f00019000"), 0.9),
                    ),
                    status = "ok",
                ),
                VisualSegmentResult(
                    segmentId = "scene_0002",
                    span = TimeSpan(20_000, 60_000),
                    frames = listOf(
                        FrameRecord("f00020000", 20_000, "frames/scene_0002_00020000.jpg", "厨房里正在做饭", "anchor"),
                        FrameRecord("f00040000", 40_000, "frames/scene_0002_00040000.jpg", "餐桌上摆好了饭菜", "representative"),
                    ),
                    summary = "厨房做饭与餐桌的日常片段。",
                    status = "ok",
                ),
            ),
            excludedRanges = emptyList(),
            changeSignals = emptyList(),
            status = "ok",
        )
        val changeRecords = buildChangeRecords(visual)
        val speech = SpeechResult(
            hasSpeech = true,
            vadRanges = listOf(TimeSpan(1000, 3000), TimeSpan(21_000, 23_000)),
            utterances = listOf(
                Utterance("uttr_0001", TimeSpan(1000, 3000), "今天天气真好", "auto", "ok", listOf(TimeSpan(1000, 3000)), 200, "clips/speech/uttr_0001.wav", TimeSpan(800, 3200)),
                Utterance("uttr_0002", TimeSpan(21_000, 23_000), "我们去海边吧", "auto", "ok", listOf(TimeSpan(21_000, 23_000)), 200, "clips/speech/uttr_0002.wav", TimeSpan(20_800, 23_200)),
            ),
            transcript = "今天天气真好\n我们去海边吧",
            languageRequested = "auto",
            status = "ok",
        )
        val overall = OverallAnalysis(
            source = "model",
            title = "海边的一天",
            oneLineSummary = "从海边日落到厨房晚餐的日常记录",
            summary = "镜头从海边日落开始，人物入镜看海，随后回到厨房做饭，最后在餐桌前准备开饭。",
            contentType = "vlog",
            tone = listOf("温暖", "平静"),
            narrativeStructure = listOf(
                buildJsonObject {
                    put("name", "开场")
                    put("span", buildJsonObject { put("start_ms", 0); put("end_ms", 20_000) })
                    put("description", "海边日落与人物入镜")
                },
            ),
            mainSubjects = listOf(EntityRef("主角", "出镜人物", listOf("scene_0001", "scene_0002"))),
            locations = listOf(EntityRef("海边", "", listOf("scene_0001")), EntityRef("厨房", "", listOf("scene_0002"))),
            keywords = listOf("海边", "日落", "做饭"),
            crossModalInsights = listOf("台词提到海边，与开场的海边日落画面呼应"),
            evidence = OverallEvidence(
                sceneIds = listOf("scene_0001", "scene_0002"),
                changeIds = listOf("change_0001"),
                audioEventIds = emptyList(),
                utteranceIds = listOf("uttr_0001", "uttr_0002"),
            ),
            editingSuggestions = listOf(EditingSuggestion(TimeSpan(17_000, 19_000), "保留人物入镜作为开场钩子", "视觉变化明显")),
        )
        val aggregation = AggregationResult(
            overall = overall,
            sceneSummaries = listOf(
                SceneAnalysis("scene_0001", "ok", "海边日落，人物末段入镜", listOf("海边", "日落"), "开场", listOf("台词与画面呼应"), true),
                SceneAnalysis("scene_0002", "ok", "厨房做饭的日常", listOf("厨房", "做饭"), "发展", emptyList(), false),
            ),
            keyMoments = listOf(
                KeyMoment("moment_0001", TimeSpan(17_000, 19_000), "人物入镜", "人物从右侧走进画面并站在海边", "visual_change", "scene_0001", listOf("visual", "speech")),
            ),
            facets = buildJsonObject {
                put("people", buildJsonArray { add(buildJsonObject { put("name", "主角"); put("scene_ids", buildJsonArray { add(JsonPrimitive("scene_0001")); add(JsonPrimitive("scene_0002")) }) }) })
                listOf("places", "objects", "actions", "emotions", "topics").forEach { put(it, JsonArray(emptyList())) }
            },
            warnings = emptyList(),
            status = "ok",
        )
        return AnalysisResult(
            media = MediaInfo("clip.mp4", 60_000, true, "video"),
            visual = visual,
            audio = AudioResult(hasAudio = true, events = emptyList(), clips = emptyList(), status = "ok"),
            speech = speech,
            aggregation = aggregation,
            status = "ok",
            warnings = emptyList(),
        )
    }
}
