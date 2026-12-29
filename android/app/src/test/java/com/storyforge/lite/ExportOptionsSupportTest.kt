package com.storyforge.lite

import com.storyforge.lite.render.CoverSpec
import com.storyforge.lite.render.ExportOptions
import com.storyforge.lite.render.RenderOptions
import com.storyforge.lite.render.RenderOptionsException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.fail
import org.junit.Test

class ExportOptionsSupportTest {
    private fun json(text: String): JsonObject = Json.parseToJsonElement(text) as JsonObject

    private fun expectRenderError(expectedMessage: String, block: () -> Unit) {
        try {
            block()
            fail("expected RenderOptionsException: $expectedMessage")
        } catch (error: RenderOptionsException) {
            assertEquals(expectedMessage, error.message)
        }
    }

    @Test
    fun defaultBitrateMatchesPcFormulaAndClamps() {
        assertEquals(3000, ExportOptions.defaultVideoBitrateKbps(1280, 720, 30))
        assertEquals(6000, ExportOptions.defaultVideoBitrateKbps(1920, 1080, 30))
        assertEquals(5500, ExportOptions.defaultVideoBitrateKbps(1280, 720, 60))
        assertEquals(2000, ExportOptions.defaultVideoBitrateKbps(16, 16, 1))
        assertEquals(2000, ExportOptions.defaultVideoBitrateKbps(0, 0, 0))
        assertEquals(40000, ExportOptions.defaultVideoBitrateKbps(8192, 8192, 120))
        assertEquals(40000, ExportOptions.defaultVideoBitrateKbps(4096, 4096, 60))
    }

    @Test
    fun estimateSizeMatchesPcFormula() {
        assertEquals(4109700L, ExportOptions.estimateSizeBytes(10000, 3000))
        assertEquals(410970L, ExportOptions.estimateSizeBytes(1000, 3000))
        assertEquals(3986100L, ExportOptions.estimateSizeBytes(5000, 6000))
        assertEquals(4027300L, ExportOptions.estimateSizeBytes(10000, 3000, 128))
        assertEquals(0L, ExportOptions.estimateSizeBytes(0, 3000))
    }

    @Test
    fun parseDefaultsAndTreatsNullAsAbsent() {
        assertEquals(RenderOptions(), ExportOptions.parse(json("{}")))
        val nulls = ExportOptions.parse(
            json(
                """{"quality":null,"width":null,"height":null,"fps":null,"video_bitrate_kbps":null,"start_ms":null,"end_ms":null,"cover":null,"unknown_field":{"x":1}}""",
            ),
        )
        assertEquals(RenderOptions(), nulls)
    }

    @Test
    fun parseAcceptsValidOptionsAndCovers() {
        val options = ExportOptions.parse(
            json(
                """{"quality":"high","width":1920,"height":1080,"fps":60,"video_bitrate_kbps":8000,"start_ms":1000,"end_ms":5000,"cover":{"mode":"frame","time_ms":2000,"extra":"ignored"},"future_field":[1,2,3]}""",
            ),
        )
        assertEquals("high", options.quality)
        assertEquals(1920, options.width)
        assertEquals(1080, options.height)
        assertEquals(60, options.fps)
        assertEquals(8000, options.videoBitrateKbps)
        assertEquals(1000, options.startMs)
        assertEquals(5000, options.endMs)
        assertEquals(CoverSpec("frame", timeMs = 2000), options.cover)

        val imageCover = ExportOptions.parse(
            json("""{"cover":{"mode":"image","cover_id":"cvr_0123456789ab"}}"""),
        )
        assertEquals("standard", imageCover.quality)
        assertNull(imageCover.width)
        assertEquals(CoverSpec("image", coverId = "cvr_0123456789ab"), imageCover.cover)

        val zeroFrame = ExportOptions.parse(json("""{"cover":{"mode":"frame","time_ms":0}}"""))
        assertEquals(CoverSpec("frame", timeMs = 0), zeroFrame.cover)

        val minimal = ExportOptions.parse(json("""{"width":16,"height":16,"fps":1,"video_bitrate_kbps":100,"start_ms":0,"end_ms":1}"""))
        assertEquals(16, minimal.width)
        assertEquals(16, minimal.height)
    }

    @Test
    fun parseRejectsInvalidQuality() {
        for (quality in listOf("draft", "ultra", "Standard", "")) {
            expectRenderError("不支持的导出画质") {
                ExportOptions.parse(json("""{"quality":"$quality"}"""))
            }
        }
        expectRenderError("不支持的导出画质") {
            ExportOptions.parse(json("""{"quality":1}"""))
        }
    }

    @Test
    fun parseRejectsInvalidResolution() {
        expectRenderError("导出分辨率需要同时提供宽和高") {
            ExportOptions.parse(json("""{"width":1280}"""))
        }
        expectRenderError("导出分辨率需要同时提供宽和高") {
            ExportOptions.parse(json("""{"height":720}"""))
        }
        expectRenderError("导出分辨率需要同时提供宽和高") {
            ExportOptions.parse(json("""{"width":null,"height":720}"""))
        }
        for (bad in listOf(
            """{"width":8,"height":720}""",
            """{"width":1280,"height":9000}""",
            """{"width":8194,"height":720}""",
            """{"width":"1280","height":720}""",
            """{"width":"wide","height":720}""",
        )) {
            expectRenderError("导出分辨率需要在 16-8192 像素之间") {
                ExportOptions.parse(json(bad))
            }
        }
        expectRenderError("导出宽高必须是偶数") {
            ExportOptions.parse(json("""{"width":1281,"height":720}"""))
        }
        expectRenderError("导出宽高必须是偶数") {
            ExportOptions.parse(json("""{"width":1280,"height":721}"""))
        }
    }

    @Test
    fun parseRejectsInvalidFpsBitrateAndRange() {
        for (bad in listOf("""{"fps":0}""", """{"fps":121}""", """{"fps":"30"}""")) {
            expectRenderError("导出帧率需要在 1-120 fps 之间") {
                ExportOptions.parse(json(bad))
            }
        }
        for (bad in listOf(
            """{"video_bitrate_kbps":99}""",
            """{"video_bitrate_kbps":100001}""",
            """{"video_bitrate_kbps":"3000"}""",
        )) {
            expectRenderError("导出码率需要在 100-100000 kbps 之间") {
                ExportOptions.parse(json(bad))
            }
        }
        for (bad in listOf("""{"start_ms":-1}""", """{"start_ms":"abc"}""")) {
            expectRenderError("导出开始时间不能小于 0") {
                ExportOptions.parse(json(bad))
            }
        }
        for (bad in listOf("""{"end_ms":0}""", """{"end_ms":-5}""")) {
            expectRenderError("导出结束时间必须大于 0") {
                ExportOptions.parse(json(bad))
            }
        }
        for (bad in listOf(
            """{"start_ms":5000,"end_ms":5000}""",
            """{"start_ms":5000,"end_ms":4000}""",
        )) {
            expectRenderError("导出区间的结束时间必须大于开始时间") {
                ExportOptions.parse(json(bad))
            }
        }
    }

    @Test
    fun parseRejectsInvalidCover() {
        expectRenderError("封面截帧时间不能小于 0") {
            ExportOptions.parse(json("""{"cover":{"mode":"frame","time_ms":-1}}"""))
        }
        expectRenderError("封面截帧时间不能小于 0") {
            ExportOptions.parse(json("""{"cover":{"mode":"frame"}}"""))
        }
        for (bad in listOf(
            """{"cover":{"mode":"image","cover_id":"cvr_bad"}}""",
            """{"cover":{"mode":"image","cover_id":"cvr_ABCDEF012345"}}""",
            """{"cover":{"mode":"image","cover_id":"ast_0123456789ab"}}""",
            """{"cover":{"mode":"image"}}""",
        )) {
            expectRenderError("封面图片编号无效") {
                ExportOptions.parse(json(bad))
            }
        }
        for (bad in listOf(
            """{"cover":{"mode":"video","time_ms":0}}""",
            """{"cover":{"time_ms":100}}""",
            """{"cover":"frame"}""",
            """{"cover":[]}""",
        )) {
            expectRenderError("不支持的封面类型") {
                ExportOptions.parse(json(bad))
            }
        }
    }

    @Test
    fun resolveUsesDefaultsAndQualityMultiplier() {
        val standard = ExportOptions.resolve(RenderOptions(), 1280, 720, 30, 10000)
        assertEquals(1280, standard.width)
        assertEquals(720, standard.height)
        assertEquals(30, standard.fps)
        assertEquals(3000, standard.videoBitrateKbps)
        assertEquals("standard", standard.quality)
        assertEquals(0, standard.startMs)
        assertEquals(10000, standard.endMs)
        assertEquals(10000, standard.timelineDurationMs)
        assertNull(standard.cover)

        val high = ExportOptions.resolve(RenderOptions(quality = "high"), 1280, 720, 30, 10000)
        assertEquals(3750, high.videoBitrateKbps)
        assertEquals("high", high.quality)

        val high1080 = ExportOptions.resolve(RenderOptions(quality = "high"), 1920, 1080, 30, 10000)
        assertEquals(7500, high1080.videoBitrateKbps)

        val explicit = ExportOptions.resolve(
            RenderOptions(quality = "high", videoBitrateKbps = 5000),
            1280, 720, 30, 10000,
        )
        assertEquals(5000, explicit.videoBitrateKbps)

        val fps60 = ExportOptions.resolve(RenderOptions(fps = 60), 1280, 720, 30, 10000)
        assertEquals(60, fps60.fps)
        assertEquals(5500, fps60.videoBitrateKbps)
    }

    @Test
    fun resolveChecksAspectRatioWithHalfPercentTolerance() {
        val exact = ExportOptions.resolve(
            RenderOptions(width = 1280, height = 720),
            1920, 1080, 30, 10000,
        )
        assertEquals(1280, exact.width)
        assertEquals(720, exact.height)
        assertEquals(3000, exact.videoBitrateKbps)

        // 1920/1082 differs from 16:9 by ~0.18%, inside the 0.5% tolerance.
        val tolerated = ExportOptions.resolve(
            RenderOptions(width = 1920, height = 1082),
            1920, 1080, 30, 10000,
        )
        assertEquals(1920, tolerated.width)
        assertEquals(1082, tolerated.height)

        // 1920/1090 differs by ~0.92%, outside the tolerance.
        expectRenderError("导出宽高比需要与工程比例一致") {
            ExportOptions.resolve(RenderOptions(width = 1920, height = 1090), 1920, 1080, 30, 10000)
        }
        expectRenderError("导出宽高比需要与工程比例一致") {
            ExportOptions.resolve(RenderOptions(width = 1000, height = 1000), 1920, 1080, 30, 10000)
        }

        val portrait = ExportOptions.resolve(
            RenderOptions(width = 720, height = 1280),
            1080, 1920, 30, 10000,
        )
        assertEquals(720, portrait.width)
        assertEquals(1280, portrait.height)
        expectRenderError("导出宽高比需要与工程比例一致") {
            ExportOptions.resolve(RenderOptions(width = 720, height = 1270), 1080, 1920, 30, 10000)
        }
    }

    @Test
    fun resolveValidatesDirectlyConstructedOptions() {
        expectRenderError("时间线为空，无法导出") {
            ExportOptions.resolve(RenderOptions(), 1280, 720, 30, 0)
        }
        expectRenderError("时间线为空，无法导出") {
            ExportOptions.resolve(RenderOptions(), 1280, 720, 30, -10)
        }
        expectRenderError("不支持的导出画质") {
            ExportOptions.resolve(RenderOptions(quality = "draft"), 1280, 720, 30, 10000)
        }
        for (options in listOf(
            RenderOptions(width = 15, height = 720),
            RenderOptions(width = 1280, height = 9000),
        )) {
            expectRenderError("导出分辨率需要在 16-8192 像素之间") {
                ExportOptions.resolve(options, 1280, 720, 30, 10000)
            }
        }
        expectRenderError("导出宽高必须是偶数") {
            ExportOptions.resolve(RenderOptions(width = 1281, height = 720), 1280, 720, 30, 10000)
        }
        for (fps in listOf(0, 121)) {
            expectRenderError("导出帧率需要在 1-120 fps 之间") {
                ExportOptions.resolve(RenderOptions(fps = fps), 1280, 720, 30, 10000)
            }
        }
        for (bitrate in listOf(99, 100001)) {
            expectRenderError("导出码率需要在 100-100000 kbps 之间") {
                ExportOptions.resolve(RenderOptions(videoBitrateKbps = bitrate), 1280, 720, 30, 10000)
            }
        }
    }

    @Test
    fun resolveClampsRangeAndRejectsEmptyRange() {
        val inside = ExportOptions.resolve(
            RenderOptions(startMs = 2000, endMs = 8000),
            1280, 720, 30, 10000,
        )
        assertEquals(2000, inside.startMs)
        assertEquals(8000, inside.endMs)

        val leftClamped = ExportOptions.resolve(
            RenderOptions(startMs = -500, endMs = 4000),
            1280, 720, 30, 10000,
        )
        assertEquals(0, leftClamped.startMs)
        assertEquals(4000, leftClamped.endMs)

        val rightClamped = ExportOptions.resolve(
            RenderOptions(startMs = 2000, endMs = 20000),
            1280, 720, 30, 10000,
        )
        assertEquals(2000, rightClamped.startMs)
        assertEquals(10000, rightClamped.endMs)

        val openEnd = ExportOptions.resolve(RenderOptions(startMs = 3000), 1280, 720, 30, 10000)
        assertEquals(3000, openEnd.startMs)
        assertEquals(10000, openEnd.endMs)

        for (options in listOf(
            RenderOptions(startMs = 10000),
            RenderOptions(startMs = 12000),
            RenderOptions(endMs = 0),
            RenderOptions(startMs = 5000, endMs = 4000),
            RenderOptions(endMs = -100),
        )) {
            expectRenderError("导出区间为空或超出时间线") {
                ExportOptions.resolve(options, 1280, 720, 30, 10000)
            }
        }
    }

    @Test
    fun resolvePassesCoverThrough() {
        val frameCover = CoverSpec("frame", timeMs = 1500)
        val frameResolved = ExportOptions.resolve(
            RenderOptions(cover = frameCover),
            1280, 720, 30, 10000,
        )
        assertEquals(frameCover, frameResolved.cover)

        val imageCover = CoverSpec("image", coverId = "cvr_0123456789ab")
        val imageResolved = ExportOptions.resolve(
            RenderOptions(cover = imageCover),
            1920, 1080, 30, 5000,
        )
        assertEquals(imageCover, imageResolved.cover)
    }
}
