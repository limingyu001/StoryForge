package com.storyforge.lite

import com.storyforge.lite.render.ColorFilterPipeline
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.io.File
import kotlin.math.roundToInt

class ColorFilterPipelineTest {
    private fun assertMatrix(expected: FloatArray, actual: FloatArray, delta: Double = 2e-5) {
        assertEquals(16, actual.size)
        for (i in expected.indices) {
            assertEquals("matrix[$i]", expected[i].toDouble(), actual[i].toDouble(), delta)
        }
    }

    private fun applyMedia3(matrix: FloatArray, r: Double, g: Double, b: Double): DoubleArray = doubleArrayOf(
        (matrix[0] * r + matrix[4] * g + matrix[8] * b + matrix[12]).coerceIn(0.0, 1.0),
        (matrix[1] * r + matrix[5] * g + matrix[9] * b + matrix[13]).coerceIn(0.0, 1.0),
        (matrix[2] * r + matrix[6] * g + matrix[10] * b + matrix[14]).coerceIn(0.0, 1.0),
    )

    private fun assertRgb(expected: DoubleArray, actual: DoubleArray, delta: Double = 2e-4) {
        assertEquals(3, actual.size)
        for (i in 0..2) assertEquals("rgb[$i]", expected[i], actual[i], delta)
    }

    private fun argb(r: Int, g: Int, b: Int): Int = (-0x1000000) or (r shl 16) or (g shl 8) or b

    private fun warmCubeFile(): File {
        val candidates = listOf(
            File("src/main/assets/filters/warm.cube"),
            File("app/src/main/assets/filters/warm.cube"),
        )
        var dir: File? = File(System.getProperty("user.dir") ?: ".").absoluteFile
        repeat(6) {
            val base = dir ?: return@repeat
            for (candidate in candidates) {
                val file = File(base, candidate.path)
                if (file.isFile) return file
            }
            dir = base.parentFile
        }
        throw AssertionError("warm.cube not found from " + System.getProperty("user.dir"))
    }

    @Test
    fun matrixFiltersMatchPcReferenceValues() {
        val colorCorrect = ColorFilterPipeline.matrixForFilter(
            "color_correct",
            mapOf("exposure" to 0.5, "contrast" to 1.2, "saturation" to 1.3, "temperature" to 20.0),
        )!!
        assertMatrix(
            floatArrayOf(
                2.1818523f, -0.10823825f, -0.10390872f, 0f,
                -0.37868521f, 1.84205276f, -0.34955558f, 0f,
                -0.03822857f, -0.03675824f, 2.08263832f, 0f,
                -0.14707821f, -0.14142136f, -0.1357645f, 1f,
            ),
            colorCorrect,
        )
        assertRgb(doubleArrayOf(0.180371, 0.724977, 1.0), applyMedia3(colorCorrect, 0.25, 0.5, 0.75))
        assertRgb(doubleArrayOf(1.0, 0.128964, 1.0), applyMedia3(colorCorrect, 0.6, 0.2, 0.9))
        assertRgb(doubleArrayOf(0.0, 0.0, 0.0), applyMedia3(colorCorrect, 0.0, 0.0, 0.0))

        val mono = ColorFilterPipeline.matrixForFilter("mono", mapOf("strength" to 0.5))!!
        assertMatrix(
            floatArrayOf(
                0.6063f, 0.1063f, 0.1063f, 0f,
                0.3576f, 0.8576f, 0.3576f, 0f,
                0.0361f, 0.0361f, 0.5361f, 0f,
                0f, 0f, 0f, 1f,
            ),
            mono,
        )
        assertRgb(doubleArrayOf(0.35745, 0.48245, 0.60745), applyMedia3(mono, 0.25, 0.5, 0.75))
        assertRgb(doubleArrayOf(0.46779, 0.26779, 0.61779), applyMedia3(mono, 0.6, 0.2, 0.9))

        val cool = ColorFilterPipeline.matrixForFilter("cool_tone", mapOf("strength" to 0.4))!!
        assertMatrix(
            floatArrayOf(
                0.968f, 0f, 0f, 0f,
                0f, 1.0f, 0.008f, 0f,
                0f, 0.004f, 1.032f, 0f,
                0f, 0f, 0.008f, 1f,
            ),
            cool,
        )
        assertRgb(doubleArrayOf(0.242, 0.503, 0.786), applyMedia3(cool, 0.25, 0.5, 0.75))
        assertRgb(doubleArrayOf(0.5808, 0.2036, 0.9384), applyMedia3(cool, 0.6, 0.2, 0.9))

        val warm = ColorFilterPipeline.matrixForFilter("warm_film", mapOf("strength" to 1.0))!!
        assertMatrix(
            floatArrayOf(
                1.06f, 0.01f, 0f, 0f,
                0.02f, 1.01f, 0.01f, 0f,
                0f, 0f, 0.92f, 0f,
                0.01f, 0f, 0f, 1f,
            ),
            warm,
        )
        assertRgb(doubleArrayOf(0.285, 0.5075, 0.695), applyMedia3(warm, 0.25, 0.5, 0.75))
        assertRgb(doubleArrayOf(0.65, 0.208, 0.83), applyMedia3(warm, 0.6, 0.2, 0.9))

        // strength 0 is identity; vivid/warm_lut are LUT-backed.
        assertMatrix(floatArrayOf(1f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 0f, 1f), ColorFilterPipeline.matrixForFilter("mono", mapOf("strength" to 0.0))!!)
        assertNull(ColorFilterPipeline.matrixForFilter("vivid", mapOf("strength" to 1.0)))
        assertNull(ColorFilterPipeline.matrixForFilter("warm_lut", mapOf("strength" to 1.0)))
    }

    @Test
    fun vividMatchesPcReferenceAndCubeUsesRoundedArgbNodes() {
        assertRgb(doubleArrayOf(0.25, 0.5, 0.75), ColorFilterPipeline.vividSample(0.25, 0.5, 0.75, 0.0), 1e-9)
        assertRgb(doubleArrayOf(0.269085, 0.520337, 0.76316), ColorFilterPipeline.vividSample(0.25, 0.5, 0.75, 0.6), 5e-4)
        assertRgb(doubleArrayOf(0.625333, 0.212846, 0.919797), ColorFilterPipeline.vividSample(0.6, 0.2, 0.9, 0.6), 5e-4)
        assertRgb(doubleArrayOf(0.0, 0.0, 0.0), ColorFilterPipeline.vividSample(0.0, 0.0, 0.0, 1.0))
        assertRgb(doubleArrayOf(1.0, 1.0, 1.0), ColorFilterPipeline.vividSample(1.0, 1.0, 1.0, 1.0))

        val cube = ColorFilterPipeline.vividCube(0.6)
        assertEquals(17, cube.size)
        assertEquals(17, cube[0].size)
        assertEquals(17, cube[0][0].size)
        val out = ColorFilterPipeline.vividSample(0.25, 0.5, 0.75, 0.6)
        val expected = argb(
            (out[0] * 255.0).roundToInt(),
            (out[1] * 255.0).roundToInt(),
            (out[2] * 255.0).roundToInt(),
        )
        assertEquals(expected, cube[4][8][12])
        assertEquals(0xFF shl 24, cube[0][0][0] and (-0x1000000))
    }

    @Test
    fun warmLutParsesBundledCubeAndMatchesPcReference() {
        val file = warmCubeFile()
        val lut = ColorFilterPipeline.parseCube(file.readText(Charsets.UTF_8))
        assertNotNull(lut)
        lut!!
        assertEquals(17, lut.size)
        assertEquals(17 * 17 * 17 * 3, lut.rgb.size)

        fun node(r: Int, g: Int, b: Int): DoubleArray {
            val base = (r + 17 * (g + 17 * b)) * 3
            return doubleArrayOf(lut.rgb[base].toDouble(), lut.rgb[base + 1].toDouble(), lut.rgb[base + 2].toDouble())
        }
        assertRgb(doubleArrayOf(0.015, 0.005, 0.0), node(0, 0, 0), 1e-6)
        assertRgb(doubleArrayOf(0.0825, 0.005, 0.0), node(1, 0, 0), 1e-6)
        assertRgb(doubleArrayOf(0.01625, 0.06875, 0.0), node(0, 1, 0), 1e-6)
        assertRgb(doubleArrayOf(0.015, 0.005, 0.05125), node(0, 0, 1), 1e-6)
        assertRgb(doubleArrayOf(1.0, 1.0, 0.905), node(16, 16, 16), 1e-6)

        assertRgb(doubleArrayOf(0.0075, 0.0025, 0.0), ColorFilterPipeline.warmLutSample(0.0, 0.0, 0.0, lut, 0.5))
        assertRgb(doubleArrayOf(0.2725, 0.5075, 0.7125), ColorFilterPipeline.warmLutSample(0.25, 0.5, 0.75, lut, 0.5))
        assertRgb(doubleArrayOf(1.0, 1.0, 0.9525), ColorFilterPipeline.warmLutSample(1.0, 1.0, 1.0, lut, 0.5))
        assertRgb(doubleArrayOf(0.6335, 0.2045, 0.8535), ColorFilterPipeline.warmLutSample(0.6, 0.2, 0.9, lut, 0.5))
        assertRgb(doubleArrayOf(0.25, 0.5, 0.75), ColorFilterPipeline.warmLutSample(0.25, 0.5, 0.75, lut, 0.0))

        val cube = ColorFilterPipeline.warmLutCube(lut, 0.5)
        assertEquals(17, cube.size)
        assertEquals(argb(2, 1, 0), cube[0][0][0])
        val out = ColorFilterPipeline.warmLutSample(0.25, 0.5, 0.75, lut, 0.5)
        val expected = argb(
            (out[0] * 255.0).roundToInt(),
            (out[1] * 255.0).roundToInt(),
            (out[2] * 255.0).roundToInt(),
        )
        assertEquals(expected, cube[4][8][12])
        val white = ColorFilterPipeline.warmLutSample(1.0, 1.0, 1.0, lut, 0.5)
        assertEquals(
            argb((white[0] * 255.0).roundToInt(), (white[1] * 255.0).roundToInt(), (white[2] * 255.0).roundToInt()),
            cube[16][16][16],
        )
    }

    @Test
    fun parseCubeValidatesFormatAndMiniCubeOrdering() {
        val mini = """
            TITLE "mini"
            LUT_3D_SIZE 2
            DOMAIN_MIN 0.0 0.0 0.0
            DOMAIN_MAX 1.0 1.0 1.0
            0.0 0.0 0.0
            1.0 0.0 0.0
            0.0 1.0 0.0
            1.0 1.0 0.0
            0.0 0.0 1.0
            1.0 0.0 1.0
            0.0 1.0 1.0
            1.0 1.0 1.0
        """.trimIndent()
        val lut = ColorFilterPipeline.parseCube(mini)
        assertNotNull(lut)
        lut!!
        assertEquals(2, lut.size)
        // Red fastest: index = r + 2 * (g + 2 * b)
        assertEquals(1.0, lut.rgb[(1 + 2 * (0 + 2 * 0)) * 3].toDouble(), 1e-6)
        assertEquals(0.0, lut.rgb[(1 + 2 * (0 + 2 * 0)) * 3 + 1].toDouble(), 1e-6)
        assertEquals(1.0, lut.rgb[(0 + 2 * (0 + 2 * 1)) * 3 + 2].toDouble(), 1e-6)
        assertNull(ColorFilterPipeline.parseCube(mini.replace("LUT_3D_SIZE 2", "LUT_1D_SIZE 2")))
        assertNull(ColorFilterPipeline.parseCube(mini.lines().dropLast(1).joinToString("\n")))
        assertNull(ColorFilterPipeline.parseCube(mini.replace("DOMAIN_MAX 1.0 1.0 1.0", "DOMAIN_MAX 2.0 1.0 1.0")))
        assertNull(ColorFilterPipeline.parseCube(mini.replace("LUT_3D_SIZE 2", "LUT_3D_SIZE 1")))
    }

    @Test
    fun paramsFromEffectUsesCatalogDefaultsAndStaticValues() {
        val effect: JsonObject = buildJsonObject {
            put("id", "fx_000000000001")
            put("type", "color_correct")
            put("enabled", true)
            put("params", buildJsonObject {
                put("exposure", buildJsonObject { put("mode", "static"); put("value", 0.5) })
                put("temperature", buildJsonObject { put("mode", "static"); put("value", -25.0) })
            })
        }
        val params = ColorFilterPipeline.paramsFromEffect(effect)
        assertEquals(0.5, params["exposure"]!!, 0.0)
        assertEquals(1.0, params["contrast"]!!, 0.0)
        assertEquals(1.0, params["saturation"]!!, 0.0)
        assertEquals(-25.0, params["temperature"]!!, 0.0)

        val strengthEffect: JsonObject = buildJsonObject {
            put("id", "fx_000000000002")
            put("type", "vivid")
            put("enabled", true)
            put("params", buildJsonObject {
                put("strength", buildJsonObject { put("mode", "static"); put("value", 0.85) })
            })
        }
        assertEquals(0.85, ColorFilterPipeline.paramsFromEffect(strengthEffect)["strength"]!!, 0.0)
    }
}
