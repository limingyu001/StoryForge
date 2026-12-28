package com.storyforge.lite.render

import androidx.media3.common.Effect
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.RgbMatrix
import androidx.media3.effect.SingleColorLut
import com.storyforge.lite.editing.FilterCatalog
import com.storyforge.lite.editing.arrVal
import com.storyforge.lite.editing.boolVal
import com.storyforge.lite.editing.objVal
import com.storyforge.lite.editing.strVal
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * P6 color filter rendering, shared by CompositionPlayer preview and Transformer export.
 *
 * The pure math functions replicate PC rendering/filters.py:
 *  - color_correct / mono / cool_tone / warm_film: PC 4x5 color matrices with identity mixing,
 *    converted to Media3's 4x4 column-major [R,G,B,constant] x [R,G,B,A] matrix layout;
 *  - vivid: PC matrix + per-channel power curves baked into a 17^3 LUT (SingleColorLut);
 *  - warm_lut: PC warm.cube 17^3 LUT with strength mixing baked into a 17^3 LUT.
 */
@OptIn(UnstableApi::class)
object ColorFilterPipeline {
    const val LUT_SIZE = 17
    const val WARM_LUT_ASSET = "warm.cube"
    val SUPPORTED_COLOR_FILTERS: Set<String> = FilterCatalog.COLOR_FILTER_TYPES

    /** Flat 3D LUT data in PC order: index = r + size * (g + size * b), three floats per node. */
    data class CubeLut(val size: Int, val rgb: FloatArray)

    /** Time-invariant RgbMatrix for Media3's effect pipeline. */
    class StaticRgbMatrix(private val matrix: FloatArray) : RgbMatrix {
        override fun getMatrix(presentationTimeUs: Long, useHdr: Boolean): FloatArray = matrix
    }

    private val IDENTITY_20 = floatArrayOf(
        1f, 0f, 0f, 0f, 0f,
        0f, 1f, 0f, 0f, 0f,
        0f, 0f, 1f, 0f, 0f,
        0f, 0f, 0f, 1f, 0f,
    )
    private val MONO_BASE = floatArrayOf(
        0.2126f, 0.7152f, 0.0722f, 0f, 0f,
        0.2126f, 0.7152f, 0.0722f, 0f, 0f,
        0.2126f, 0.7152f, 0.0722f, 0f, 0f,
        0f, 0f, 0f, 1f, 0f,
    )
    private val COOL_TONE_BASE = floatArrayOf(
        0.92f, 0f, 0f, 0f, 0f,
        0f, 1.0f, 0.01f, 0f, 0f,
        0f, 0.02f, 1.08f, 0f, 0.02f,
        0f, 0f, 0f, 1f, 0f,
    )
    private val WARM_FILM_BASE = floatArrayOf(
        1.06f, 0.02f, 0f, 0f, 0.01f,
        0.01f, 1.01f, 0f, 0f, 0f,
        0f, 0.01f, 0.92f, 0f, 0f,
        0f, 0f, 0f, 1f, 0f,
    )

    /** Reads effect params (falling back to catalog defaults) into a plain name -> value map. */
    fun paramsFromEffect(effect: JsonObject): Map<String, Double> {
        val type = effect.strVal("type") ?: return emptyMap()
        val spec = FilterCatalog.spec(type) ?: return emptyMap()
        val values = LinkedHashMap<String, Double>()
        for (param in spec.params) values[param.name] = param.default
        effect.objVal("params")?.forEach { (name, element) ->
            if (name !in values) return@forEach
            val number = when (element) {
                is JsonObject -> (element["value"] as? JsonPrimitive)
                    ?.takeIf { !it.isString }?.content?.toDoubleOrNull()
                is JsonPrimitive -> if (!element.isString) element.content.toDoubleOrNull() else null
                else -> null
            }
            if (number != null && number.isFinite()) values[name] = number
        }
        return values
    }

    /** Returns the PC 4x5 matrix (20 floats, row-major + offset) for matrix-only filters. */
    fun pcMatrixForFilter(type: String, params: Map<String, Double>): FloatArray? {
        val base: FloatArray
        val mix: Double
        when (type) {
            "color_correct" -> {
                base = colorCorrectBase(params)
                mix = 1.0
            }
            "mono" -> {
                base = MONO_BASE
                mix = (params["strength"] ?: 1.0).coerceIn(0.0, 1.0)
            }
            "cool_tone" -> {
                base = COOL_TONE_BASE
                mix = (params["strength"] ?: 1.0).coerceIn(0.0, 1.0)
            }
            "warm_film" -> {
                base = WARM_FILM_BASE
                mix = (params["strength"] ?: 1.0).coerceIn(0.0, 1.0)
            }
            else -> return null
        }
        return mixPcMatrix(base, mix)
    }

    /** Returns the Media3 4x4 column-major matrix for matrix-only filters. */
    fun matrixForFilter(type: String, params: Map<String, Double>): FloatArray? {
        val pc = pcMatrixForFilter(type, params) ?: return null
        return pcToMedia3Matrix(pc)
    }

    private fun colorCorrectBase(params: Map<String, Double>): FloatArray {
        val exposure = params["exposure"] ?: 0.0
        val contrast = params["contrast"] ?: 1.0
        val saturation = params["saturation"] ?: 1.0
        val temperature = params["temperature"] ?: 0.0
        val e = 2.0.pow(exposure)
        val warm = 1.0 + temperature / 500.0
        val cool = 1.0 - temperature / 500.0
        val lr = 0.2126
        val lg = 0.7152
        val lb = 0.0722
        val invSat = 1.0 - saturation
        val a = e * contrast
        val offset = e * 0.5 * (1.0 - contrast)
        return floatArrayOf(
            (a * warm * (lr * invSat + saturation)).toFloat(),
            (a * warm * (lg * invSat)).toFloat(),
            (a * warm * (lb * invSat)).toFloat(),
            0f,
            (offset * warm).toFloat(),
            (a * (lr * invSat)).toFloat(),
            (a * (lg * invSat + saturation)).toFloat(),
            (a * (lb * invSat)).toFloat(),
            0f,
            offset.toFloat(),
            (a * cool * (lr * invSat)).toFloat(),
            (a * cool * (lg * invSat)).toFloat(),
            (a * cool * (lb * invSat + saturation)).toFloat(),
            0f,
            (offset * cool).toFloat(),
            0f, 0f, 0f, 1f, 0f,
        )
    }

    private fun mixPcMatrix(base: FloatArray, mix: Double): FloatArray {
        val m = mix.coerceIn(0.0, 1.0).toFloat()
        val oneMinus = 1f - m
        val mixed = FloatArray(20) { IDENTITY_20[it] * oneMinus + base[it] * m }
        // Color filters keep source alpha and letterbox transparency intact (same as PC).
        mixed[3] = 0f
        mixed[8] = 0f
        mixed[13] = 0f
        mixed[15] = 0f
        mixed[16] = 0f
        mixed[17] = 0f
        mixed[18] = 1f
        mixed[19] = 0f
        return mixed
    }

    /**
     * PC 4x5 row-major [r,g,b,a,offset] x 3 rows + alpha row -> Media3 column-major 4x4
     * (inputs R,G,B,1; outputs R,G,B,A). Layout matches androidx.media3.effect.Contrast.
     */
    fun pcToMedia3Matrix(pc: FloatArray): FloatArray = floatArrayOf(
        pc[0], pc[5], pc[10], 0f,
        pc[1], pc[6], pc[11], 0f,
        pc[2], pc[7], pc[12], 0f,
        pc[4], pc[9], pc[14], 1f,
    )

    /** PC vivid operation: diagonal 1.04 matrix mixed by strength, then r^0.94/g^0.96/b^1.04 curves. */
    fun vividSample(r: Double, g: Double, b: Double, strength: Double): DoubleArray {
        val s = strength.coerceIn(0.0, 1.0)
        val scale = 1.0 + 0.04 * s
        val cr = (r.coerceIn(0.0, 1.0) * scale).coerceIn(0.0, 1.0)
        val cg = (g.coerceIn(0.0, 1.0) * scale).coerceIn(0.0, 1.0)
        val cb = (b.coerceIn(0.0, 1.0) * scale).coerceIn(0.0, 1.0)
        return doubleArrayOf(
            vividCurve(cr, 0.94, s),
            vividCurve(cg, 0.96, s),
            vividCurve(cb, 1.04, s),
        )
    }

    private fun vividCurve(x: Double, gamma: Double, strength: Double): Double {
        val curved = if (x <= 0.0) 0.0 else x.pow(gamma).coerceIn(0.0, 1.0)
        return (x * (1.0 - strength) + curved * strength).coerceIn(0.0, 1.0)
    }

    /** Parses a .cube 3D LUT (red fastest) the same way as PC effect_library/lut.py. */
    fun parseCube(text: String): CubeLut? {
        var size = -1
        val domainMin = doubleArrayOf(0.0, 0.0, 0.0)
        val domainMax = doubleArrayOf(1.0, 1.0, 1.0)
        val values = ArrayList<Float>()
        for (raw in text.lineSequence()) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("#")) continue
            val parts = line.split(Regex("\\s+"))
            when (parts[0].uppercase()) {
                "TITLE" -> continue
                "LUT_3D_SIZE" -> {
                    if (parts.size != 2) return null
                    size = parts[1].toIntOrNull() ?: return null
                    continue
                }
                "LUT_1D_SIZE" -> return null
                "DOMAIN_MIN" -> {
                    if (parts.size != 4) return null
                    for (i in 0..2) domainMin[i] = parts[i + 1].toDoubleOrNull() ?: return null
                    continue
                }
                "DOMAIN_MAX" -> {
                    if (parts.size != 4) return null
                    for (i in 0..2) domainMax[i] = parts[i + 1].toDoubleOrNull() ?: return null
                    continue
                }
                else -> {
                    if (parts.size < 3) return null
                    val r = parts[0].toDoubleOrNull() ?: return null
                    val g = parts[1].toDoubleOrNull() ?: return null
                    val b = parts[2].toDoubleOrNull() ?: return null
                    if (!r.isFinite() || !g.isFinite() || !b.isFinite()) return null
                    values.add(r.toFloat())
                    values.add(g.toFloat())
                    values.add(b.toFloat())
                }
            }
        }
        if (size < 2 || size > 129) return null
        if (values.size != size * size * size * 3) return null
        for (i in 0..2) {
            if (abs(domainMin[i]) > 1e-6 || abs(domainMax[i] - 1.0) > 1e-6) return null
        }
        return CubeLut(size, FloatArray(values.size) { values[it] })
    }

    /** Trilinear lookup matching PC apply_lut3d (input clipped to [0,1]). */
    fun sampleCube(lut: CubeLut, r: Double, g: Double, b: Double): DoubleArray {
        val n = lut.size
        val scale = (n - 1).toDouble()
        val sr = r.coerceIn(0.0, 1.0) * scale
        val sg = g.coerceIn(0.0, 1.0) * scale
        val sb = b.coerceIn(0.0, 1.0) * scale
        val r0 = floor(sr).toInt().coerceIn(0, n - 1)
        val g0 = floor(sg).toInt().coerceIn(0, n - 1)
        val b0 = floor(sb).toInt().coerceIn(0, n - 1)
        val fr = sr - r0
        val fg = sg - g0
        val fb = sb - b0
        val r1 = min(r0 + 1, n - 1)
        val g1 = min(g0 + 1, n - 1)
        val b1 = min(b0 + 1, n - 1)
        fun c(ri: Int, gi: Int, bi: Int): DoubleArray {
            val base = (ri + n * (gi + n * bi)) * 3
            return doubleArrayOf(lut.rgb[base].toDouble(), lut.rgb[base + 1].toDouble(), lut.rgb[base + 2].toDouble())
        }
        val c000 = c(r0, g0, b0)
        val c100 = c(r1, g0, b0)
        val c010 = c(r0, g1, b0)
        val c110 = c(r1, g1, b0)
        val c001 = c(r0, g0, b1)
        val c101 = c(r1, g0, b1)
        val c011 = c(r0, g1, b1)
        val c111 = c(r1, g1, b1)
        val out = DoubleArray(3)
        for (i in 0..2) {
            val lower0 = c000[i] * (1.0 - fr) + c100[i] * fr
            val upper0 = c010[i] * (1.0 - fr) + c110[i] * fr
            val z0 = lower0 * (1.0 - fg) + upper0 * fg
            val lower1 = c001[i] * (1.0 - fr) + c101[i] * fr
            val upper1 = c011[i] * (1.0 - fr) + c111[i] * fr
            val z1 = lower1 * (1.0 - fg) + upper1 * fg
            out[i] = z0 * (1.0 - fb) + z1 * fb
        }
        return out
    }

    /** PC warm_lut operation: mix(input, LUT(input), strength), each result clipped to [0,1]. */
    fun warmLutSample(r: Double, g: Double, b: Double, lut: CubeLut, strength: Double): DoubleArray {
        val s = strength.coerceIn(0.0, 1.0)
        val ir = r.coerceIn(0.0, 1.0)
        val ig = g.coerceIn(0.0, 1.0)
        val ib = b.coerceIn(0.0, 1.0)
        val filtered = sampleCube(lut, ir, ig, ib)
        return doubleArrayOf(
            (ir * (1.0 - s) + filtered[0] * s).coerceIn(0.0, 1.0),
            (ig * (1.0 - s) + filtered[1] * s).coerceIn(0.0, 1.0),
            (ib * (1.0 - s) + filtered[2] * s).coerceIn(0.0, 1.0),
        )
    }

    /** Bakes vivid strength into an N^3 ARGB cube ([r][g][b]) for Media3 SingleColorLut. */
    fun vividCube(strength: Double, size: Int = LUT_SIZE): Array<Array<IntArray>> = colorCube(size) { r, g, b ->
        vividSample(r, g, b, strength)
    }

    /** Bakes warm_lut strength into an N^3 ARGB cube ([r][g][b]) for Media3 SingleColorLut. */
    fun warmLutCube(lut: CubeLut, strength: Double, size: Int = LUT_SIZE): Array<Array<IntArray>> = colorCube(size) { r, g, b ->
        warmLutSample(r, g, b, lut, strength)
    }

    private fun colorCube(size: Int, sample: (Double, Double, Double) -> DoubleArray): Array<Array<IntArray>> {
        val n = max(2, min(65, size))
        val denom = (n - 1).toDouble()
        return Array(n) { ri ->
            val r = ri / denom
            Array(n) { gi ->
                val g = gi / denom
                IntArray(n) { bi ->
                    val out = sample(r, g, bi / denom)
                    argb(out[0], out[1], out[2])
                }
            }
        }
    }

    private fun channel(value: Double): Int = (value.coerceIn(0.0, 1.0) * 255.0).roundToInt().coerceIn(0, 255)

    private fun argb(r: Double, g: Double, b: Double): Int =
        (0xFF shl 24) or (channel(r) shl 16) or (channel(g) shl 8) or channel(b)

    /**
     * Builds the ordered Media3 video effects for one clip. Unsupported/disabled effects are
     * skipped (unsupported ones with a warning) while the document keeps them untouched.
     */
    fun buildEffects(
        clip: JsonObject,
        warmLutProvider: () -> CubeLut?,
        warnings: MutableList<String>,
    ): List<Effect> {
        val effects = clip.arrVal("effects") ?: return emptyList()
        val result = ArrayList<Effect>()
        var warmLutLoaded = false
        var warmLut: CubeLut? = null
        for (element in effects) {
            val effect = element as? JsonObject ?: continue
            if (effect.boolVal("enabled") == false) continue
            val type = effect.strVal("type") ?: continue
            if (type !in SUPPORTED_COLOR_FILTERS) {
                if (type != "opacity" && type != "audio_gain") {
                    warnings.add("暂不支持的滤镜已跳过：$type")
                }
                continue
            }
            val params = paramsFromEffect(effect)
            when (type) {
                "color_correct", "mono", "cool_tone", "warm_film" -> {
                    val matrix = matrixForFilter(type, params) ?: continue
                    result.add(StaticRgbMatrix(matrix))
                }
                "vivid" -> {
                    val strength = (params["strength"] ?: 1.0).coerceIn(0.0, 1.0)
                    result.add(SingleColorLut.createFromCube(vividCube(strength)))
                }
                "warm_lut" -> {
                    if (!warmLutLoaded) {
                        warmLut = warmLutProvider()
                        warmLutLoaded = true
                    }
                    val lut = warmLut
                    if (lut == null) {
                        warnings.add("暖调 LUT 资源缺失，已跳过 warm_lut")
                        continue
                    }
                    val strength = (params["strength"] ?: 1.0).coerceIn(0.0, 1.0)
                    result.add(SingleColorLut.createFromCube(warmLutCube(lut, strength)))
                }
            }
        }
        return result
    }
}
