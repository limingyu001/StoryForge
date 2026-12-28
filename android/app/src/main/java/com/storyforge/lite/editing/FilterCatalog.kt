package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * P6 filter catalog. The six color filters mirror the PC effect_library manifests
 * (params, ranges, defaults, labels); extra built-in PC effects are listed only so Android can
 * validate/preserve documents containing them. Unknown PC library effects are kept opaque.
 */
object FilterCatalog {
    data class ParamSpec(val name: String, val label: String, val min: Double, val max: Double, val default: Double)
    data class Spec(
        val type: String,
        val label: String,
        val description: String,
        val params: List<ParamSpec>,
        val p6: Boolean = false,
    ) {
        fun param(name: String): ParamSpec? = params.firstOrNull { it.name == name }
    }

    val EFFECT_ID_PATTERN = Regex("^fx_[a-f0-9]{12}$")
    val COLOR_FILTER_TYPES = setOf("color_correct", "mono", "cool_tone", "warm_film", "vivid", "warm_lut")

    private val COLOR_CORRECT = Spec(
        type = "color_correct",
        label = "基础调色",
        description = "曝光、对比度、饱和度与色温的组合调色滤镜。",
        params = listOf(
            ParamSpec("exposure", "曝光", -2.0, 2.0, 0.0),
            ParamSpec("contrast", "对比度", 0.0, 2.0, 1.0),
            ParamSpec("saturation", "饱和度", 0.0, 2.0, 1.0),
            ParamSpec("temperature", "色温", -100.0, 100.0, 0.0),
        ),
        p6 = true,
    )
    private val MONO = Spec(
        type = "mono",
        label = "黑白",
        description = "Rec.709 亮度权重转灰。",
        params = listOf(ParamSpec("strength", "强度", 0.0, 1.0, 1.0)),
        p6 = true,
    )
    private val COOL_TONE = Spec(
        type = "cool_tone",
        label = "冷色调",
        description = "压低红通道、提升蓝通道，适合夜景与冷调叙事。",
        params = listOf(ParamSpec("strength", "强度", 0.0, 1.0, 1.0)),
        p6 = true,
    )
    private val WARM_FILM = Spec(
        type = "warm_film",
        label = "暖调胶片",
        description = "轻微提亮红通道、压低蓝通道，适合日常与人物素材。",
        params = listOf(ParamSpec("strength", "强度", 0.0, 1.0, 1.0)),
        p6 = true,
    )
    private val VIVID = Spec(
        type = "vivid",
        label = "鲜明",
        description = "用通道曲线提升中间调对比与色彩存在感。",
        params = listOf(ParamSpec("strength", "强度", 0.0, 1.0, 1.0)),
        p6 = true,
    )
    private val WARM_LUT = Spec(
        type = "warm_lut",
        label = "暖调 LUT",
        description = "使用 3D LUT 的暖调胶片效果。",
        params = listOf(ParamSpec("strength", "强度", 0.0, 1.0, 1.0)),
        p6 = true,
    )

    /** Additional PC built-in effects that Android validates/preserves but P6 does not render yet. */
    private val SOFT_BLUR = Spec("soft_blur", "柔焦模糊", "高斯模糊。", listOf(ParamSpec("radius", "模糊半径", 0.0, 40.0, 8.0)))
    private val SHARPEN = Spec("sharpen", "锐化", "3x3 反锐化掩模。", listOf(ParamSpec("amount", "锐化强度", 0.0, 2.0, 0.6)))
    private val OPACITY = Spec("opacity", "不透明度", "调整画面透明度。", listOf(ParamSpec("opacity", "不透明度", 0.0, 1.0, 1.0)))
    private val AUDIO_GAIN = Spec("audio_gain", "音量", "调整音频增益。", listOf(ParamSpec("gain_db", "增益", -60.0, 12.0, 0.0)))

    val colorFilters: List<Spec> = listOf(COLOR_CORRECT, MONO, COOL_TONE, WARM_FILM, VIVID, WARM_LUT)
    private val allSpecs: List<Spec> = colorFilters + listOf(SOFT_BLUR, SHARPEN, OPACITY, AUDIO_GAIN)
    private val specByType: Map<String, Spec> = allSpecs.associateBy { it.type }

    fun spec(type: String): Spec? = specByType[type]
    fun colorFilter(type: String): Spec? = colorFilters.firstOrNull { it.type == type }
    fun defaults(type: String): Map<String, Double> = spec(type)?.params?.associate { it.name to it.default } ?: emptyMap()

    /** Mirrors PC `target_kind_for(track_type, item_kind)`. */
    fun targetKind(trackType: String, itemKind: String): String =
        if (itemKind == "text" || trackType == "subtitle") "text"
        else if (trackType == "audio") "audio"
        else "video"

    fun targetAllowed(type: String, target: String): Boolean = when (type) {
        "color_correct", "mono", "cool_tone", "warm_film", "vivid", "warm_lut", "soft_blur", "sharpen" -> target == "video"
        "opacity" -> target == "video" || target == "text"
        "audio_gain" -> target == "audio" || target == "video"
        else -> true
    }

    fun catalogJson(): JsonArray = buildJsonArray {
        for (spec in colorFilters) {
            add(buildJsonObject {
                put("type", spec.type)
                put("label", spec.label)
                put("description", spec.description)
                put("params", buildJsonArray {
                    for (param in spec.params) {
                        add(buildJsonObject {
                            put("name", param.name)
                            put("label", param.label)
                            put("min", param.min)
                            put("max", param.max)
                            put("default", param.default)
                        })
                    }
                })
            })
        }
    }

    fun validateEffect(effect: JsonObject, target: String, seenIds: MutableSet<String>): List<String> {
        val issues = ArrayList<String>()
        val id = effect.strVal("id") ?: ""
        if (!EFFECT_ID_PATTERN.matches(id)) issues.add("效果 id 非法：$id")
        if (id.isNotEmpty() && !seenIds.add(id)) issues.add("效果 id 重复：$id")
        val type = effect.strVal("type") ?: ""
        if (type.isBlank() || type.length > 40) issues.add("效果 type 非法：$id")
        effect["enabled"]?.let { if (effect.boolVal("enabled") == null) issues.add("效果 enabled 必须为布尔值：$id") }
        val paramsElement = effect["params"]
        val params: JsonObject? = when {
            paramsElement == null -> JsonObject(emptyMap())
            paramsElement is JsonObject -> paramsElement
            else -> {
                issues.add("效果 params 必须是对象：$id")
                null
            }
        }
        val spec = spec(type)
        if (spec == null) {
            // Effects from a PC effect library not bundled in the lite APK are preserved opaquely;
            // only enforce the basic static EffectParam shape.
            params?.forEach { (name, valueElement) ->
                val param = valueElement as? JsonObject
                if (param == null) {
                    issues.add("效果参数 $type.$name 必须为对象")
                } else {
                    val mode = param.strVal("mode") ?: "static"
                    if (mode != "static") issues.add("目前只支持静态效果参数（$type.$name）")
                }
            }
            return issues
        }
        if (!targetAllowed(type, target)) issues.add("效果 $type 不能用在 $target 上")
        params?.forEach { (name, valueElement) ->
            val def = spec.param(name)
            if (def == null) {
                issues.add("效果 $type 不支持参数 $name")
            } else {
                val param = valueElement as? JsonObject
                if (param == null) {
                    issues.add("效果参数 $type.$name 必须为对象")
                } else {
                    val mode = param.strVal("mode") ?: "static"
                    if (mode != "static") {
                        issues.add("目前只支持静态效果参数（$type.$name）")
                    } else {
                        val number = (param["value"] as? JsonPrimitive)
                            ?.takeIf { !it.isString }?.content?.toDoubleOrNull()
                        if (number == null || !number.isFinite()) {
                            issues.add("效果参数 $type.$name 必须是数字")
                        } else {
                            if (number < def.min) issues.add("效果参数 $type.$name 小于最小值 ${formatNumber(def.min)}")
                            if (number > def.max) issues.add("效果参数 $type.$name 大于最大值 ${formatNumber(def.max)}")
                        }
                    }
                }
            }
        }
        return issues
    }

    private fun formatNumber(value: Double): String =
        if (value == value.toLong().toDouble()) value.toLong().toString() else value.toString()
}
