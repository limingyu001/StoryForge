package com.storyforge.lite.editing

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.w3c.dom.Document
import org.w3c.dom.Element
import org.w3c.dom.Node
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import javax.xml.parsers.DocumentBuilderFactory
import javax.xml.transform.OutputKeys
import javax.xml.transform.TransformerFactory
import javax.xml.transform.dom.DOMSource
import javax.xml.transform.stream.StreamResult
import kotlin.math.max
import kotlin.math.roundToInt

class ArtTextException(message: String) : Exception(message)

/** Extracted editable slots and font dependencies for one art-text SVG template (PC extract_art_text). */
data class ArtTextSlot(
    val id: String,
    val label: String,
    val original: String,
    val fontFamily: String,
    val fontSize: Double,
    val occurrences: Int,
)

data class ArtTextCanvas(val width: Int, val height: Int)

data class ArtTextMeta(
    val canvas: ArtTextCanvas,
    val slots: List<ArtTextSlot>,
    val families: List<String>,
)

/** One Canvas draw command in SVG document order, in template canvas pixels. */
sealed class ArtTextOp {
    data class Rect(
        val x: Float,
        val y: Float,
        val width: Float,
        val height: Float,
        val rx: Float,
        val fill: Int?,
        val opacity: Float,
    ) : ArtTextOp()

    data class Circle(
        val cx: Float,
        val cy: Float,
        val r: Float,
        val fill: Int?,
        val opacity: Float,
    ) : ArtTextOp()

    data class Ellipse(
        val cx: Float,
        val cy: Float,
        val rx: Float,
        val ry: Float,
        val fill: Int?,
        val opacity: Float,
    ) : ArtTextOp()

    data class Line(
        val x1: Float,
        val y1: Float,
        val x2: Float,
        val y2: Float,
        val stroke: Int?,
        val strokeWidth: Float,
        val opacity: Float,
    ) : ArtTextOp()

    data class Text(
        val x: Float,
        val y: Float,
        val text: String,
        val fontFamily: String,
        val fontSize: Float,
        val fontWeight: Int,
        val fill: Int,
        val opacity: Float,
        val textAnchor: String,
        val letterSpacing: Float,
    ) : ArtTextOp()
}

data class ArtTextScene(
    val canvas: ArtTextCanvas,
    val ops: List<ArtTextOp>,
)

/**
 * Lightweight SVG subset support for P18 offline/online art-text templates:
 * extract slots/canvas/families (parity with PC rendering/art_text.py), replace slot text,
 * rewrite font families, and build Canvas draw commands for preview/export.
 * Supported elements: svg, g, rect, circle, ellipse, line, text. Unsupported elements are ignored.
 */
object ArtTextSupport {
    val GENERIC_FAMILIES = setOf(
        "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "inherit", "initial", "unset", "emoji",
    )
    private val WHITESPACE = Regex("\\s+")

    private val NAMED_COLORS = mapOf(
        "white" to 0xFFFFFF, "black" to 0x000000, "red" to 0xFF0000, "green" to 0x008000,
        "blue" to 0x0000FF, "yellow" to 0xFFFF00, "orange" to 0xFFA500, "purple" to 0x800080,
        "gray" to 0x808080, "grey" to 0x808080, "pink" to 0xFFC0CB, "cyan" to 0x00FFFF,
        "magenta" to 0xFF00FF, "gold" to 0xFFD700, "silver" to 0xC0C0C0, "navy" to 0x000080,
    )

    private fun localName(node: Node): String =
        node.localName ?: node.nodeName.substringAfterLast(':').substringAfterLast('}')

    private fun parseDocument(payload: ByteArray): Document {
        try {
            val factory = DocumentBuilderFactory.newInstance()
            factory.isNamespaceAware = true
            factory.isExpandEntityReferences = false
            runCatching { factory.setFeature("http://apache.org/xml/features/disallow-doctype-decl", true) }
            runCatching { factory.setFeature("http://xml.org/sax/features/external-general-entities", false) }
            runCatching { factory.setFeature("http://xml.org/sax/features/external-parameter-entities", false) }
            val builder = factory.newDocumentBuilder()
            return builder.parse(ByteArrayInputStream(payload))
        } catch (error: Exception) {
            throw ArtTextException("艺术字模板不是有效 SVG：${error.message ?: "解析失败"}")
        }
    }

    private fun serialize(doc: Document): ByteArray {
        val transformer = TransformerFactory.newInstance().newTransformer()
        transformer.setOutputProperty(OutputKeys.OMIT_XML_DECLARATION, "yes")
        transformer.setOutputProperty(OutputKeys.ENCODING, "UTF-8")
        val output = ByteArrayOutputStream()
        transformer.transform(DOMSource(doc), StreamResult(output))
        return output.toByteArray()
    }

    private fun styleMap(element: Element): Map<String, String> {
        val raw = element.getAttribute("style") ?: return emptyMap()
        if (raw.isBlank()) return emptyMap()
        val result = LinkedHashMap<String, String>()
        for (part in raw.split(';')) {
            val idx = part.indexOf(':')
            if (idx <= 0) continue
            result[part.substring(0, idx).trim().lowercase()] = part.substring(idx + 1).trim()
        }
        return result
    }

    private fun attr(element: Element, name: String): String? {
        val direct = element.getAttribute(name)
        if (!direct.isNullOrBlank()) return direct
        return styleMap(element)[name]
    }

    private fun inheritedAttr(element: Element, parentMap: Map<Element, Element>, name: String): String? {
        var current: Element? = element
        while (current != null) {
            val value = attr(current, name)
            if (!value.isNullOrBlank()) return value
            current = parentMap[current]
        }
        return null
    }

    fun parseFamilies(value: String?): List<String> {
        if (value.isNullOrBlank()) return emptyList()
        val result = ArrayList<String>()
        for (raw in value.split(',')) {
            val family = raw.trim().trim('"', '\'').trim()
            if (family.isEmpty() || family.lowercase() in GENERIC_FAMILIES) continue
            if (family !in result) result.add(family)
        }
        return result
    }

    private fun parseNumber(value: String?, fallback: Float): Float {
        if (value.isNullOrBlank()) return fallback
        val match = Regex("-?\\d+(?:\\.\\d+)?").find(value) ?: return fallback
        return match.value.toFloatOrNull() ?: fallback
    }

    private fun parseFloatAttr(element: Element, name: String, fallback: Float = 0f): Float =
        parseNumber(element.getAttribute(name), fallback)

    private fun canvasOf(root: Element): ArtTextCanvas {
        var width = parseNumber(root.getAttribute("width").takeIf { it.isNotBlank() }, 1200f).roundToInt()
        var height = parseNumber(root.getAttribute("height").takeIf { it.isNotBlank() }, 400f).roundToInt()
        val viewBox = root.getAttribute("viewBox")
        if (!viewBox.isNullOrBlank()) {
            val parts = viewBox.trim().split(Regex("[\\s,]+"))
            if (parts.size == 4) {
                parts[2].toFloatOrNull()?.let { width = it.roundToInt() }
                parts[3].toFloatOrNull()?.let { height = it.roundToInt() }
            }
        }
        return ArtTextCanvas(max(1, width), max(1, height))
    }

    private fun parentMap(root: Element): Map<Element, Element> {
        val map = HashMap<Element, Element>()
        fun walk(node: Node) {
            var child = node.firstChild
            while (child != null) {
                if (child is Element) {
                    map[child] = node as? Element ?: root
                    walk(child)
                }
                child = child.nextSibling
            }
        }
        walk(root)
        return map
    }

    private data class TextRecord(val content: String, val fontFamily: String, val fontSize: Float)

    private fun extractMetaFrom(root: Element): ArtTextMeta {
        val parents = parentMap(root)
        val records = ArrayList<TextRecord>()
        fun walk(node: Node) {
            if (node is Element) {
                val tag = localName(node).lowercase()
                if (node !== root && tag in setOf("defs", "title", "style", "mask", "clippath", "filter", "lineargradient", "radialgradient")) return
                if (tag == "text") {
                    val content = (node.textContent ?: "").trim()
                    if (content.isNotEmpty()) {
                        val family = inheritedAttr(node, parents, "font-family") ?: ""
                        val size = parseNumber(inheritedAttr(node, parents, "font-size"), 16f).let { if (it <= 0f) 16f else it }
                        records.add(TextRecord(content, family, size))
                    }
                }
            }
            var child = node.firstChild
            while (child != null) {
                walk(child)
                child = child.nextSibling
            }
        }
        walk(root)
        val groups = LinkedHashMap<String, ArrayList<TextRecord>>()
        for (record in records) {
            val key = WHITESPACE.replace(record.content, " ").trim()
            groups.getOrPut(key) { ArrayList() }.add(record)
        }
        val ordered = groups.entries.sortedByDescending { entry -> entry.value.maxOf { it.fontSize } }
        val slots = ArrayList<ArtTextSlot>()
        val families = ArrayList<String>()
        ordered.forEachIndexed { index, entry ->
            val number = index + 1
            val label = when (number) {
                1 -> "主标题"
                2 -> "副标题"
                else -> "文本 $number"
            }
            val first = entry.value.first()
            for (family in parseFamilies(first.fontFamily)) {
                if (family !in families) families.add(family)
            }
            slots.add(
                ArtTextSlot(
                    id = "text_$number",
                    label = label,
                    original = entry.key,
                    fontFamily = first.fontFamily,
                    fontSize = (first.fontSize * 100.0).roundToInt() / 100.0,
                    occurrences = entry.value.size,
                ),
            )
        }
        return ArtTextMeta(canvasOf(root), slots, families)
    }

    fun extractMeta(svg: ByteArray): ArtTextMeta {
        val doc = parseDocument(svg)
        val root = doc.documentElement ?: throw ArtTextException("艺术字模板缺少根元素")
        if (localName(root).lowercase() != "svg") throw ArtTextException("艺术字模板根元素必须是 svg")
        return extractMetaFrom(root)
    }

    fun metaToJson(meta: ArtTextMeta): JsonObject = buildJsonObject {
        put("template", true)
        put("canvas", buildJsonObject {
            put("width", meta.canvas.width)
            put("height", meta.canvas.height)
        })
        put("slots", JsonArray(meta.slots.map { slot ->
            buildJsonObject {
                put("id", slot.id)
                put("label", slot.label)
                put("original", slot.original)
                put("font_family", slot.fontFamily)
                put("font_size", slot.fontSize)
                put("occurrences", slot.occurrences)
            }
        }))
        put("families", JsonArray(meta.families.map { JsonPrimitive(it) }))
    }

    /** PC apply_art_text_slots: replaces every <text> node whose normalized content matches a key. */
    fun applySlots(svg: ByteArray, replacements: Map<String, String>): ByteArray {
        val doc = parseDocument(svg)
        val root = doc.documentElement ?: return svg
        val normalized = replacements.mapKeys { (key, _) -> WHITESPACE.replace(key, " ").trim() }
        fun walk(node: Node) {
            if (node is Element && localName(node) == "text") {
                val content = WHITESPACE.replace((node.textContent ?: "").trim(), " ").trim()
                val replacement = normalized[content]
                if (replacement != null) {
                    while (node.firstChild != null) node.removeChild(node.firstChild)
                    node.textContent = replacement
                }
            }
            var child = node.firstChild
            while (child != null) {
                walk(child)
                child = child.nextSibling
            }
        }
        walk(root)
        return serialize(doc)
    }

    /** PC apply_art_text_fonts: rewrites font-family lists to the imported font's internal family. */
    fun applyFonts(svg: ByteArray, familyMap: Map<String, String>): ByteArray {
        if (familyMap.isEmpty()) return svg
        val mapping = familyMap.entries.associate { (key, value) -> key.trim().lowercase() to value }
        val doc = parseDocument(svg)
        val root = doc.documentElement ?: return svg
        fun rewrite(raw: String): String {
            val parts = ArrayList<String>()
            for (part in raw.split(',')) {
                val name = part.trim().trim('"', '\'').trim()
                val actual = mapping[name.lowercase()]
                if (actual != null) {
                    parts.add(if (actual.contains(' ')) "\"$actual\"" else actual)
                } else if (name.isNotEmpty()) {
                    parts.add(part.trim())
                }
            }
            return parts.joinToString(", ")
        }
        fun walk(node: Node) {
            if (node is Element) {
                val rawFamily = node.getAttribute("font-family")
                if (!rawFamily.isNullOrBlank()) node.setAttribute("font-family", rewrite(rawFamily))
                val style = node.getAttribute("style")
                if (!style.isNullOrBlank() && style.contains("font-family")) {
                    node.setAttribute(
                        "style",
                        style.split(';').joinToString(";") { piece ->
                            val idx = piece.indexOf(':')
                            if (idx > 0 && piece.substring(0, idx).trim().lowercase() == "font-family") {
                                piece.substring(0, idx) + ":" + rewrite(piece.substring(idx + 1))
                            } else piece
                        },
                    )
                }
            }
            var child = node.firstChild
            while (child != null) {
                walk(child)
                child = child.nextSibling
            }
        }
        walk(root)
        return serialize(doc)
    }

    /** Maps slot id values (overlay item art_text.slots) to original-text replacements for [applySlots]. */
    fun slotReplacements(meta: ArtTextMeta, slots: JsonObject?): Map<String, String> {
        if (slots == null) return emptyMap()
        val result = LinkedHashMap<String, String>()
        for (slot in meta.slots) {
            result[slot.original] = slotValue(slots, slot)
        }
        return result
    }

    fun slotValue(slots: JsonObject?, slot: ArtTextSlot): String {
        val raw = slots?.get(slot.id) ?: return slot.original
        return (raw as? JsonPrimitive)?.takeIf { it.isString }?.content ?: slot.original
    }

    private fun parseColor(raw: String?): Int? {
        val value = raw?.trim()?.lowercase() ?: return null
        if (value.isBlank() || value == "none" || value == "transparent") return null
        if (value.startsWith("#")) {
            val hex = value.substring(1)
            return when (hex.length) {
                3 -> {
                    val expanded = hex.map { "$it$it" }.joinToString("")
                    expanded.toIntOrNull(16)
                }
                6 -> hex.toIntOrNull(16)
                8 -> hex.substring(0, 6).toIntOrNull(16)
                else -> null
            }
        }
        if (value.startsWith("rgb(") && value.endsWith(")")) {
            val parts = value.substring(4, value.length - 1).split(',').map { it.trim().toIntOrNull() }
            if (parts.size == 3 && parts.all { it != null }) {
                val r = parts[0]!!.coerceIn(0, 255)
                val g = parts[1]!!.coerceIn(0, 255)
                val b = parts[2]!!.coerceIn(0, 255)
                return (r shl 16) or (g shl 8) or b
            }
        }
        return NAMED_COLORS[value]
    }

    private data class Inherited(
        val fontFamily: String = "",
        val fontSize: Float = 16f,
        val fontWeight: Int = 400,
        val fill: Int? = 0x000000,
        val textAnchor: String = "start",
        val letterSpacing: Float = 0f,
    )

    private data class Affine(val sx: Float = 1f, val sy: Float = 1f, val tx: Float = 0f, val ty: Float = 0f) {
        fun x(value: Float): Float = value * sx + tx
        fun y(value: Float): Float = value * sy + ty
        fun child(scaleX: Float, scaleY: Float, dx: Float, dy: Float): Affine =
            Affine(sx * scaleX, sy * scaleY, tx + sx * dx, ty + sy * dy)
    }

    private fun parseTransform(raw: String?): Triple<Float, Float, Pair<Float, Float>>? {
        if (raw.isNullOrBlank()) return null
        var scaleX = 1f
        var scaleY = 1f
        var dx = 0f
        var dy = 0f
        val translate = Regex("translate\\(([^)]+)\\)").find(raw)
        if (translate != null) {
            val nums = translate.groupValues[1].trim().split(Regex("[\\s,]+")).mapNotNull { it.toFloatOrNull() }
            if (nums.isNotEmpty()) dx = nums[0]
            dy = nums.getOrElse(1) { 0f }
        }
        val scale = Regex("scale\\(([^)]+)\\)").find(raw)
        if (scale != null) {
            val nums = scale.groupValues[1].trim().split(Regex("[\\s,]+")).mapNotNull { it.toFloatOrNull() }
            if (nums.isNotEmpty()) {
                scaleX = nums[0]
                scaleY = nums.getOrElse(1) { nums[0] }
            }
        }
        return Triple(scaleX, scaleY, dx to dy)
    }

    private fun parseWeight(raw: String?): Int {
        val text = raw?.trim()?.lowercase().orEmpty()
        return when {
            text == "bold" || text == "bolder" -> 700
            text == "normal" || text == "lighter" -> 400
            else -> text.toFloatOrNull()?.roundToInt()?.coerceIn(100, 900) ?: 400
        }
    }

    /** Builds Canvas draw commands for a template with optional slot overrides and font-family mapping. */
    fun buildScene(svg: ByteArray, slots: JsonObject?, familyOverrides: Map<String, String> = emptyMap()): ArtTextScene {
        val doc = parseDocument(svg)
        val root = doc.documentElement ?: throw ArtTextException("艺术字模板缺少根元素")
        val meta = extractMetaFrom(root)
        val replacements = LinkedHashMap<String, String>()
        for (slot in meta.slots) {
            replacements[WHITESPACE.replace(slot.original, " ").trim()] = slotValue(slots, slot)
        }
        val overrideMap = familyOverrides.entries.associate { (key, value) -> key.trim().lowercase() to value }
        val ops = ArrayList<ArtTextOp>()
        fun walk(node: Node, inherited: Inherited, opacity: Float, affine: Affine) {
            if (node !is Element) return
            val tag = localName(node).lowercase()
            if (node !== root && tag in setOf("defs", "title", "style", "mask", "clippath", "filter", "lineargradient", "radialgradient")) return
            val localOpacity = attr(node, "opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
            val nextOpacity = (opacity * localOpacity).coerceIn(0f, 1f)
            val transform = parseTransform(attr(node, "transform"))
            val nextAffine = if (transform != null) {
                affine.child(transform.first, transform.second, transform.third.first, transform.third.second)
            } else affine
            val nextInherited = Inherited(
                fontFamily = attr(node, "font-family") ?: inherited.fontFamily,
                fontSize = attr(node, "font-size")?.let { parseNumber(it, inherited.fontSize) } ?: inherited.fontSize,
                fontWeight = attr(node, "font-weight")?.let { parseWeight(it) } ?: inherited.fontWeight,
                fill = if (attr(node, "fill") != null) parseColor(attr(node, "fill")) else inherited.fill,
                textAnchor = attr(node, "text-anchor") ?: inherited.textAnchor,
                letterSpacing = attr(node, "letter-spacing")?.let { parseNumber(it, inherited.letterSpacing) } ?: inherited.letterSpacing,
            )
            val scale = max(0.01f, (kotlin.math.abs(nextAffine.sx) + kotlin.math.abs(nextAffine.sy)) / 2f)
            when (tag) {
                "rect" -> {
                    val fill = if (attr(node, "fill") != null) parseColor(attr(node, "fill")) else nextInherited.fill
                    val fillOpacity = attr(node, "fill-opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
                    val rxRaw = attr(node, "rx") ?: attr(node, "ry")
                    val rx = rxRaw?.let { parseNumber(it, 0f) } ?: 0f
                    ops.add(
                        ArtTextOp.Rect(
                            x = nextAffine.x(parseFloatAttr(node, "x")),
                            y = nextAffine.y(parseFloatAttr(node, "y")),
                            width = parseFloatAttr(node, "width") * nextAffine.sx,
                            height = parseFloatAttr(node, "height") * nextAffine.sy,
                            rx = rx * scale,
                            fill = fill,
                            opacity = (nextOpacity * fillOpacity).coerceIn(0f, 1f),
                        ),
                    )
                }
                "circle" -> {
                    val fill = if (attr(node, "fill") != null) parseColor(attr(node, "fill")) else nextInherited.fill
                    val fillOpacity = attr(node, "fill-opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
                    ops.add(
                        ArtTextOp.Circle(
                            cx = nextAffine.x(parseFloatAttr(node, "cx")),
                            cy = nextAffine.y(parseFloatAttr(node, "cy")),
                            r = parseFloatAttr(node, "r") * scale,
                            fill = fill,
                            opacity = (nextOpacity * fillOpacity).coerceIn(0f, 1f),
                        ),
                    )
                }
                "ellipse" -> {
                    val fill = if (attr(node, "fill") != null) parseColor(attr(node, "fill")) else nextInherited.fill
                    val fillOpacity = attr(node, "fill-opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
                    ops.add(
                        ArtTextOp.Ellipse(
                            cx = nextAffine.x(parseFloatAttr(node, "cx")),
                            cy = nextAffine.y(parseFloatAttr(node, "cy")),
                            rx = parseFloatAttr(node, "rx") * nextAffine.sx,
                            ry = parseFloatAttr(node, "ry") * nextAffine.sy,
                            fill = fill,
                            opacity = (nextOpacity * fillOpacity).coerceIn(0f, 1f),
                        ),
                    )
                }
                "line" -> {
                    val stroke = parseColor(attr(node, "stroke") ?: "black")
                    val strokeOpacity = attr(node, "stroke-opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
                    val strokeWidth = parseFloatAttr(node, "stroke-width", 1f).takeIf { it > 0f } ?: 1f
                    ops.add(
                        ArtTextOp.Line(
                            x1 = nextAffine.x(parseFloatAttr(node, "x1")),
                            y1 = nextAffine.y(parseFloatAttr(node, "y1")),
                            x2 = nextAffine.x(parseFloatAttr(node, "x2")),
                            y2 = nextAffine.y(parseFloatAttr(node, "y2")),
                            stroke = stroke,
                            strokeWidth = strokeWidth * scale,
                            opacity = (nextOpacity * strokeOpacity).coerceIn(0f, 1f),
                        ),
                    )
                }
                "text" -> {
                    val rawContent = node.textContent ?: ""
                    val normalized = WHITESPACE.replace(rawContent.trim(), " ").trim()
                    val content = replacements[normalized] ?: rawContent.trim()
                    if (content.isNotEmpty()) {
                        val fill = if (attr(node, "fill") != null) parseColor(attr(node, "fill")) else nextInherited.fill
                        val fillOpacity = attr(node, "fill-opacity")?.toFloatOrNull()?.coerceIn(0f, 1f) ?: 1f
                        val rewritten = nextInherited.fontFamily.split(',').joinToString(",") { piece ->
                            val cleaned = piece.trim().trim('"', '\'').trim()
                            overrideMap[cleaned.lowercase()] ?: piece.trim()
                        }
                        ops.add(
                            ArtTextOp.Text(
                                x = nextAffine.x(parseFloatAttr(node, "x")),
                                y = nextAffine.y(parseFloatAttr(node, "y")),
                                text = content,
                                fontFamily = rewritten,
                                fontSize = (nextInherited.fontSize * scale).coerceAtLeast(1f),
                                fontWeight = nextInherited.fontWeight,
                                fill = fill ?: 0x000000,
                                opacity = (nextOpacity * fillOpacity).coerceIn(0f, 1f),
                                textAnchor = nextInherited.textAnchor.lowercase(),
                                letterSpacing = nextInherited.letterSpacing * scale,
                            ),
                        )
                    }
                }
            }
            var child = node.firstChild
            while (child != null) {
                walk(child, nextInherited, nextOpacity, nextAffine)
                child = child.nextSibling
            }
        }
        walk(root, Inherited(), 1f, Affine())
        return ArtTextScene(meta.canvas, ops)
    }

    fun validateTemplate(svg: ByteArray): ArtTextMeta = extractMeta(svg)
}
