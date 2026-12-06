from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Protocol

logger = logging.getLogger(__name__)

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)


class SvgRenderError(Exception):
    """Raised when the SVG cannot be sanitized or rasterized."""


class ArtTextRasterizer(Protocol):
    def render(
        self,
        svg: str | bytes,
        *,
        fonts: list[Path],
        width: int,
        skip_system_fonts: bool = True,
    ) -> bytes: ...


def sanitize_svg(svg: str | bytes) -> bytes:
    """Remove executable / external content before handing SVG to resvg."""

    payload = svg.encode("utf-8") if isinstance(svg, str) else svg
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise SvgRenderError("SVG 解析失败") from exc

    parent_map = {child: parent for parent in root.iter() for child in parent}

    def local_name(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    for element in list(root.iter()):
        name = local_name(element.tag)
        if name in {"script", "foreignObject"}:
            parent = parent_map.get(element)
            if parent is not None:
                parent.remove(element)
            continue
        for attribute in list(element.attrib):
            key = local_name(attribute)
            if key.startswith("on"):
                element.attrib.pop(attribute, None)
                continue
            if key == "href":
                value = element.attrib.get(attribute, "").strip()
                if value and not value.startswith("data:"):
                    element.attrib.pop(attribute, None)
    return ET.tostring(root, encoding="utf-8", xml_declaration=False)


class ResvgRasterizer:
    """Rasterize SVG with the resvg CLI.

    resvg is a stateless subprocess, which fits the existing ffmpeg/ffprobe
    rendering pipeline and keeps the worker free of browser runtimes.
    """

    def __init__(self, *, binary: str = "resvg", timeout: float = 20.0):
        self.binary = binary
        self.timeout = timeout

    def resolved_binary(self) -> str:
        candidate = Path(self.binary)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(self.binary)
        if found is None:
            raise SvgRenderError(
                f"找不到 resvg 可执行文件：{self.binary}。"
                "请安装 resvg 或配置 RESVG_BIN。"
            )
        return found

    def render(
        self,
        svg: str | bytes,
        *,
        fonts: list[Path],
        width: int,
        skip_system_fonts: bool = True,
    ) -> bytes:
        sanitized = sanitize_svg(svg)
        if width <= 0:
            raise SvgRenderError("渲染宽度必须大于 0")

        font_paths = [Path(font) for font in fonts if Path(font).is_file()]
        with tempfile.TemporaryDirectory(prefix="sf-art-text-") as directory:
            root = Path(directory)
            source = root / "input.svg"
            output = root / "output.png"
            source.write_bytes(sanitized)

            command = [self.resolved_binary()]
            for font in font_paths:
                command.extend(["--use-font-file", str(font)])
            if font_paths and skip_system_fonts:
                # Fonts are project resources; relying on host fonts would make
                # export depend on the deployment machine. If the template is
                # missing a font, allow system fallback rather than tofu.
                command.append("--skip-system-fonts")
            command.extend(
                [
                    "--resources-dir",
                    str(root),
                    "-w",
                    str(width),
                    str(source),
                    str(output),
                ]
            )
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise SvgRenderError(f"resvg 调用失败：{exc}") from exc
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout or "").strip()
                raise SvgRenderError(
                    f"resvg 渲染失败（退出码 {completed.returncode}）：{detail[:500]}"
                )
            if not output.is_file():
                raise SvgRenderError("resvg 没有生成 PNG")
            return output.read_bytes()