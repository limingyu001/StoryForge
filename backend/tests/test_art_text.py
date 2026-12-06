from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.rendering.art_text import (
    apply_art_text_fonts,
    apply_art_text_slots,
    extract_art_text,
)
from app.rendering.svg_raster import ResvgRasterizer, sanitize_svg

SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="400" viewBox="0 0 1200 400">
  <defs>
    <filter id="neon"><feGaussianBlur stdDeviation="6" result="b"/></filter>
  </defs>
  <text x="600" y="240" text-anchor="middle" font-family="Anton, sans-serif" font-size="104">OPEN LATE</text>
  <text x="600" y="240" text-anchor="middle" font-family="Anton, sans-serif" font-size="104" fill="none" stroke="#f0f">OPEN LATE</text>
  <text x="600" y="300" text-anchor="middle" font-family="Inter, sans-serif" font-size="18">NIGHT MARKET</text>
</svg>"""


def test_extract_art_text_groups_duplicate_layers() -> None:
    meta = extract_art_text(SVG)

    assert meta["canvas"] == {"width": 1200, "height": 400}
    assert len(meta["slots"]) == 2
    headline, subline = meta["slots"]
    assert headline["label"] == "主标题"
    assert headline["original"] == "OPEN LATE"
    assert headline["occurrences"] == 2
    assert headline["font_family"] == "Anton, sans-serif"
    assert subline["label"] == "副标题"
    assert subline["original"] == "NIGHT MARKET"
    assert meta["families"] == ["Anton", "Inter"]


def test_apply_art_text_slots_replaces_every_duplicate() -> None:
    output = apply_art_text_slots(
        SVG,
        {
            "OPEN LATE": "NEW HEADLINE",
            "NIGHT MARKET": "NEW SUBLINE",
        },
    )

    assert output.count(b"NEW HEADLINE") == 2
    assert b"OPEN LATE" not in output
    assert b"NEW SUBLINE" in output
    assert b"NIGHT MARKET" not in output


def test_apply_art_text_slots_drops_invalid_xml_characters() -> None:
    output = apply_art_text_slots(
        SVG, {"OPEN LATE": "A\x00B\ud800C"}
    )

    assert b"ABC" in output
    assert b"\x00" not in output


def test_apply_art_text_fonts_rewrites_to_internal_family() -> None:
    output = apply_art_text_fonts(
        SVG,
        {
            "Anton": "Source Han Sans SC",
            "Inter": "Noto Sans SC",
        },
    )

    assert b"Source Han Sans SC" in output
    assert b"Noto Sans SC" in output
    assert b"Anton" not in output
    assert b"Inter" not in output
    assert b"sans-serif" in output


def test_sanitize_svg_removes_scripts_handlers_and_external_refs() -> None:
    dirty = b"""<svg xmlns="http://www.w3.org/2000/svg">
      <script>alert(1)</script>
      <image href="https://evil.example/x.png"/>
      <foreignObject><div>html</div></foreignObject>
      <text onclick="alert(1)">hi</text>
    </svg>"""

    clean = sanitize_svg(dirty)

    assert b"script" not in clean
    assert b"foreignObject" not in clean
    assert b"https://evil.example" not in clean
    assert b"onclick" not in clean


def test_resvg_rasterizer_builds_font_command(
    tmp_path: Path, monkeypatch
) -> None:
    captured: dict[str, list[str]] = {}

    def fake_run(command, **kwargs):
        captured["command"] = list(command)
        Path(command[-1]).write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    font = tmp_path / "LongCang.ttf"
    font.write_bytes(b"fake-font")
    rasterizer = ResvgRasterizer(binary="resvg", timeout=5)
    monkeypatch.setattr(rasterizer, "resolved_binary", lambda: "resvg")
    monkeypatch.setattr(
        "app.rendering.svg_raster.subprocess.run", fake_run
    )

    png = rasterizer.render(SVG, fonts=[font], width=1200)

    assert png.startswith(b"\x89PNG")
    command = captured["command"]
    assert command[0] == "resvg"
    assert "--use-font-file" in command
    assert str(font) in command
    assert "--skip-system-fonts" in command
    assert command[command.index("-w") + 1] == "1200"