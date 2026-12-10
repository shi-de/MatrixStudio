"""Fixed 0.6.0 pixel references and full v3 effective effect parity."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import freetype
import PIL
import pytest
from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.v3 import Element, FontSource
from fontstudio.v3.text import generate_text


@pytest.fixture(scope="module")
def source():
    font = default_font()
    if not font:
        pytest.skip("Installed real font required")
    return FontSource(font, file_hash(font))


def test_fixed_professional_effect_pixels(source):
    reference = json.loads((Path(__file__).parent / "fixtures/v3-effects-msyh-14.json").read_text(encoding="utf-8"))
    if source.accepted_sha256 != reference["font_sha256"] or list(freetype.version()) != reference["freetype_version"] or PIL.__version__ != reference["pillow_version"]:
        pytest.skip("Fixed reference requires exact font / FreeType / Pillow identity")
    for case in reference["cases"]:
        element = Element.text_element("AB ", "专业效果", source)
        element.text_parameters = replace(element.text_parameters, **reference["base_parameters"], **case["parameters"])
        result = generate_text(element)
        for char, rows in case["rows"].items():
            assert result.glyphs[char].pixels == tuple(tuple(map(int, row)) for row in rows)
        for char in case["blank_glyphs"]:
            assert result.glyphs[char].pixels == ((0,) * 16,) * 16
        assert all(g.advance == reference["advance"] for g in result.glyphs.values())


@pytest.mark.parametrize("patch", [
    {"threshold": 0}, {"threshold": 255}, {"tolerance": 255},
    {"smoothing": .05}, {"smoothing": .35}, {"smoothing": 3},
    {"weight": -100}, {"weight": 100}, {"stroke": -2}, {"stroke": 2},
    {"despeckle": 16},
    {"threshold": 100, "tolerance": 12, "smoothing": .35, "weight": 25, "stroke": 1, "despeckle": 2},
    {"pixel_size": 11, "baseline": 12, "offset_x": -1, "offset_y": 2, "spacing": -2, "weight": 30},
])
def test_v3_effective_glyphs_match_legacy_pixels(source, patch):
    element = Element.text_element("ABBA ", "专业效果", source)
    element.glyph_settings["A"] = patch
    result = generate_text(element)
    old = Resource(font_path=source.path, font_hash=source.accepted_sha256,
                   text=element.text, glyph_settings={"A": patch}, **asdict(element.text_parameters))
    legacy = build_project(Project(resources=[old]))
    assert not legacy.errors
    for glyph in legacy.resources[0].glyphs:
        actual = result.glyphs[glyph.key]
        assert actual.pixels == tuple(tuple(row) for row in glyph.pixels)
        assert actual.advance == glyph.advance
    assert not any(map(any, result.glyphs[" "].pixels))
