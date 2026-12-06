from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

GENERIC_FAMILIES = {
    "serif",
    "sans-serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "inherit",
    "initial",
    "unset",
    "emoji",
}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _style_map(element: ET.Element) -> dict[str, str]:
    raw = element.get("style") or ""
    result: dict[str, str] = {}
    for part in raw.split(";"):
        if ":" not in part:
            continue
        key, value = part.split(":", 1)
        result[key.strip().lower()] = value.strip()
    return result


def _attribute(
    element: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    name: str,
) -> str | None:
    current: ET.Element | None = element
    while current is not None:
        value = current.get(name)
        if value:
            return value
        style = _style_map(current)
        if style.get(name):
            return style[name]
        current = parent_map.get(current)
    return None


def _number(value: str | None, fallback: float) -> float:
    if not value:
        return fallback
    match = re.search(r"-?\d+(?:\.\d+)?", value)
    if not match:
        return fallback
    try:
        return float(match.group(0))
    except ValueError:
        return fallback


def parse_font_families(value: str | None) -> list[str]:
    if not value:
        return []
    result: list[str] = []
    for raw in value.split(","):
        family = raw.strip().strip("\"'").strip()
        if not family or family.casefold() in GENERIC_FAMILIES:
            continue
        if family not in result:
            result.append(family)
    return result


@dataclass(frozen=True)
class _TextNode:
    element: ET.Element
    content: str
    font_family: str | None
    font_size: float


def _canvas(root: ET.Element) -> dict[str, int]:
    width = int(round(_number(root.get("width"), 1200)))
    height = int(round(_number(root.get("height"), 400)))
    view_box = root.get("viewBox")
    if view_box:
        parts = re.split(r"[\s,]+", view_box.strip())
        if len(parts) == 4:
            try:
                width = int(round(float(parts[2])))
                height = int(round(float(parts[3])))
            except ValueError:
                pass
    return {"width": max(1, width), "height": max(1, height)}


def extract_art_text(svg: str | bytes) -> dict[str, Any]:
    """Extract editable text slots and font family dependencies from an SVG."""

    payload = svg.encode("utf-8") if isinstance(svg, str) else svg
    root = ET.fromstring(payload)
    parent_map = {child: parent for parent in root.iter() for child in parent}

    nodes: list[_TextNode] = []
    for element in root.iter():
        if _local(element.tag) != "text":
            continue
        content = "".join(element.itertext()).strip()
        if not content:
            continue
        nodes.append(
            _TextNode(
                element=element,
                content=content,
                font_family=_attribute(element, parent_map, "font-family"),
                font_size=_number(
                    _attribute(element, parent_map, "font-size"), 16
                ),
            )
        )

    groups: dict[str, list[_TextNode]] = {}
    for node in nodes:
        key = re.sub(r"\s+", " ", node.content).strip()
        groups.setdefault(key, []).append(node)

    ordered = sorted(
        groups.items(),
        key=lambda item: max(node.font_size for node in item[1]),
        reverse=True,
    )
    slots: list[dict[str, Any]] = []
    families: list[str] = []
    for index, (content, members) in enumerate(ordered, start=1):
        if index == 1:
            label = "主标题"
        elif index == 2:
            label = "副标题"
        else:
            label = f"文本 {index}"
        font_family = members[0].font_family
        for family in parse_font_families(font_family):
            if family not in families:
                families.append(family)
        slots.append(
            {
                "id": f"text_{index}",
                "label": label,
                "original": content,
                "font_family": font_family or "",
                "font_size": round(members[0].font_size, 2),
                "occurrences": len(members),
            }
        )

    return {
        "template": True,
        "canvas": _canvas(root),
        "slots": slots,
        "families": families,
    }


def _rewrite_family_list(
    raw: str, mapping: dict[str, str]
) -> str:
    parts: list[str] = []
    for part in raw.split(","):
        name = part.strip().strip("\"'").strip()
        actual = mapping.get(name.casefold())
        if actual:
            parts.append(f'"{actual}"' if " " in actual else actual)
        elif name:
            parts.append(part.strip())
    return ", ".join(parts)


def apply_art_text_fonts(
    svg: str | bytes, family_map: dict[str, str]
) -> bytes:
    """Rewrite SVG font-family names to the imported font's internal family.

    The asset library may name a font differently from the family embedded in
    the font file. resvg matches by the embedded family, so this keeps the
    template's requested family and the project font aligned.
    """

    mapping = {
        key.strip().casefold(): value
        for key, value in family_map.items()
        if key and value
    }
    payload = svg.encode("utf-8") if isinstance(svg, str) else svg
    if not mapping:
        return payload
    root = ET.fromstring(payload)
    for element in root.iter():
        raw = element.get("font-family")
        if raw:
            element.set("font-family", _rewrite_family_list(raw, mapping))
        style = element.get("style")
        if style and "font-family" in style:
            pieces: list[str] = []
            for piece in style.split(";"):
                if ":" not in piece:
                    pieces.append(piece)
                    continue
                key, value = piece.split(":", 1)
                if key.strip().lower() == "font-family":
                    pieces.append(
                        f"{key}:{_rewrite_family_list(value, mapping)}"
                    )
                else:
                    pieces.append(piece)
            element.set("style", ";".join(pieces))
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


def _xml_text(value: str) -> str:
    """Drop characters that are not legal in XML 1.0."""

    return "".join(
        character
        for character in value
        if character in "\t\n\r"
        or 0x20 <= ord(character) <= 0xD7FF
        or 0xE000 <= ord(character) <= 0xFFFD
        or 0x10000 <= ord(character) <= 0x10FFFF
    )


def apply_art_text_slots(
    svg: str | bytes,
    replacements: dict[str, str],
) -> bytes:
    """Replace every <text> node whose content matches a replacement key.

    Keys are the original text strings from :func:`extract_art_text`; this
    replaces duplicated effect layers together.
    """

    payload = svg.encode("utf-8") if isinstance(svg, str) else svg
    root = ET.fromstring(payload)
    normalized = {
        re.sub(r"\s+", " ", key).strip(): _xml_text(value)
        for key, value in replacements.items()
    }
    for element in root.iter():
        if _local(element.tag) != "text":
            continue
        content = re.sub(
            r"\s+", " ", "".join(element.itertext()).strip()
        ).strip()
        if content not in normalized:
            continue
        for child in list(element):
            element.remove(child)
        element.text = normalized[content]
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)