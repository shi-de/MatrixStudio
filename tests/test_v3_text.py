"""Stage 04: real pixel parity plus independently calculated layout/transaction contracts."""
from copy import deepcopy
from dataclasses import asdict, replace
import io
from pathlib import Path

import freetype
import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.v3 import (DocumentSession, Element, FontSource, PixelOverride, Presentation,
                           Rect, TextParameters, override_signature)
from fontstudio.v3.text import (RENDERER_VERSION, TextService, generate_text, layout_text,
                                plan_placement, suggest_frame)


@pytest.fixture(scope="module")
def source():
    path = default_font()
    assert path, "Stage 04 pixel checks need an installed FreeType-readable font"
    return FontSource(path, file_hash(path))


def element(source, text="AB"):
    return Element.text_element(text, "文字", source)


def codes(result):
    return {d.code for d in result.diagnostics}


@pytest.mark.parametrize("params", [TextParameters(), TextParameters(offset_x=-2, spacing=-20),
                                       TextParameters(proportional=True, offset_y=-2, spacing=3)])
def test_real_glyphs_match_060_baseline(source, params):
    e = element(source, "AB 山j")
    e.text_parameters = params
    got = generate_text(e)
    old = Resource(font_path=source.path, font_hash=source.accepted_sha256, text=e.text, **asdict(params))
    baseline = build_project(Project(resources=[old]))
    assert not baseline.errors
    for glyph in baseline.resources[0].glyphs:
        actual = got.glyphs[glyph.key]
        assert actual.pixels == tuple(tuple(row) for row in glyph.pixels)
        assert actual.advance == glyph.advance
        assert (actual.width, actual.height) == (glyph.width, glyph.height)
    assert any(map(any, got.glyphs["A"].pixels))
    assert not any(map(any, got.glyphs[" "].pixels))
    assert got.glyphs[" "].advance == (got.glyphs[" "].natural_advance if params.proportional else params.width) + params.spacing
    assert ("clipped_glyph" in codes(got)) == any(i.code == "clipped_glyph" for i in baseline.issues)


def test_fixed_cell_hand_calculated_positions_and_raster_origin(source):
    e = element(source, "ABBA")
    result = layout_text(e, Rect(5, 7, 32, 16))
    assert [line.characters for line in result.lines] == [tuple("AB"), tuple("BA")]
    assert [(p.pen_x, p.x, p.y) for p in result.glyph_placements] == [(0, 5, 7), (16, 21, 7), (0, 5, 23), (16, 21, 23)]
    assert result.required_width == 32 and result.required_height == 32
    assert result.line_count == 2 and result.fitting_lines == 1
    assert "content_overflow" in codes(result)
    # Independently OR the actual glyph cells at hand-computed coordinates.
    glyphs = generate_text(e).glyphs
    expected = set()
    for char, x, y in [("A", 5, 7), ("B", 21, 7), ("B", 5, 23), ("A", 21, 23)]:
        for gy, row in enumerate(glyphs[char].pixels):
            expected.update((x + gx, y + gy) for gx, bit in enumerate(row) if bit)
    rx, ry = result.raster_origin
    actual = {(rx + x, ry + y) for y, row in enumerate(result.pixels) for x, bit in enumerate(row) if bit}
    assert expected == actual
    assert result.ink_bounds.x == min(x for x, y in expected)
    assert result.ink_bounds.y == min(y for x, y in expected)
    assert result.raster_origin != (5, 7)


def test_hard_breaks_spaces_and_initial_frames(source):
    e = element(source, " A\r\n\nB\n")
    r = layout_text(e, Rect(0, 0, 128, 64))
    assert [line.characters for line in r.lines] == [tuple(" A"), (), ("B",), ()]
    assert r.line_count == 4 and r.required_height == 64
    assert [p.character for p in r.glyph_placements] == [" ", "A", "B"]
    assert r.glyph_placements[1].x == 16
    assert suggest_frame(element(source, "A"), 128) == Rect(0, 0, 16, 16)
    assert suggest_frame(element(source, "A" * 10), 128) == Rect(0, 0, 128, 32)
    blank = layout_text(element(source, "  \n"), Rect(0, 0, 32, 32))
    assert blank.pixels == () and blank.required_width == 32 and blank.line_count == 2


def test_negative_spacing_uses_span_not_final_pen(source):
    e = element(source, "AAA")
    e.text_parameters = replace(e.text_parameters, spacing=-24)
    r = layout_text(e, Rect(4, 0, 40, 16), Presentation(wrap="none"))
    # Pen 0,-8,-16, final -24; cell union [-16,16], pen trajectory [-24,0].
    assert r.lines[0].min_x == -24 and r.lines[0].max_x == 16
    assert r.required_width == 40 and r.content_origin == (24, 0)
    assert [p.pen_x for p in r.glyph_placements] == [0, -8, -16]
    assert [p.x for p in r.glyph_placements] == [28, 20, 12]
    assert "content_overflow" not in codes(r)
    narrow = layout_text(e, Rect(0, 0, 1, 16))
    assert narrow.line_count == 3 and len(narrow.glyph_placements) == 3
    assert "content_overflow" in codes(narrow)


def test_word_boundaries_long_words_and_modes(source):
    e = element(source, "A BCDE")
    smart = layout_text(e, Rect(0, 0, 64, 64))
    assert ["".join(line.characters) for line in smart.lines] == ["A ", "BCDE"]
    character = layout_text(e, Rect(0, 0, 64, 64), Presentation(wrap="character"))
    assert ["".join(line.characters) for line in character.lines] == ["A BC", "DE"]
    long = layout_text(element(source, "ABCDE"), Rect(0, 0, 32, 64))
    assert ["".join(line.characters) for line in long.lines] == ["AB", "CD", "E"]
    no_wrap = layout_text(e, Rect(0, 0, 1, 64), Presentation(wrap="none"))
    assert no_wrap.line_count == 1 and "content_overflow" in codes(no_wrap)


def test_punctuation_backtrack_and_extremely_narrow(source):
    r = layout_text(element(source, "山山，山"), Rect(0, 0, 32, 64))
    assert ["".join(line.characters) for line in r.lines] == ["山", "山，", "山"]
    r = layout_text(element(source, "山（山山"), Rect(0, 0, 32, 64))
    assert ["".join(line.characters) for line in r.lines] == ["山", "（山", "山"]
    r = layout_text(element(source, "山，"), Rect(0, 0, 1, 16))
    assert ["".join(line.characters) for line in r.lines] == ["山，"]
    assert {"punctuation_overflow", "content_overflow"} <= codes(r)


@pytest.mark.parametrize("text", ["e\u0301", "👩\u200d💻", "العربية", "क", "\t", "\ud800", "\r"])
def test_unsupported_clusters_and_shaping_are_blocked(source, text):
    with pytest.raises(ValueError, match="unsupported_text"):
        generate_text(element(source, text))


def test_non_bmp_reports_font_coverage_without_splitting(source):
    e = element(source, "\U00020000")
    face = freetype.Face(io.BytesIO(Path(source.path).read_bytes()))
    if face.get_char_index(0x20000):
        r = layout_text(e, Rect(0, 0, 16, 16))
        assert len(r.glyph_placements) == 1 and r.glyph_placements[0].character == e.text
    else:
        with pytest.raises(ValueError, match="missing_glyph.*20000"):
            generate_text(e)


def test_negative_bearing_preserved_and_not_applied_twice(source):
    face = freetype.Face(io.BytesIO(Path(source.path).read_bytes()))
    face.set_pixel_sizes(0, 14)
    found = None
    for char in "jfTJ()Á":
        face.load_char(char, freetype.FT_LOAD_RENDER)
        if face.glyph.bitmap_left < 0:
            found = char
            break
    assert found, "test font must have a negative bearing glyph"
    e = element(source, found)
    g = generate_text(e).glyphs[found]
    assert g.bitmap_left < 0 and g.bitmap_origin[0] == g.bitmap_left
    assert g.clipped and "clipped_glyph" in codes(generate_text(e))
    e.text_parameters = replace(e.text_parameters, offset_x=3)
    moved = generate_text(e).glyphs[found]
    assert moved.bitmap_origin[0] == moved.bitmap_left + 3
    r = layout_text(e, Rect(10, 20, 16, 16))
    assert r.glyph_placements[0].x == 10


def test_three_independent_overflow_diagnostics_and_explicit_clip(source):
    e = element(source, "AA")
    # Frame stays inside; content and real pixels extend beyond the screen bottom.
    r = layout_text(e, Rect(0, 56, 16, 8), screen_size=(128, 64))
    assert {"content_overflow", "ink_outside_screen"} <= codes(r)
    assert "frame_outside_screen" not in codes(r)
    # A blank off-screen cell has no actual bright pixels.
    blank = layout_text(element(source, " "), Rect(-8, 0, 16, 16), screen_size=(128, 64))
    assert "frame_outside_screen" in codes(blank) and "ink_outside_screen" not in codes(blank)
    clip = layout_text(e, Rect(0, 56, 16, 8), Presentation(overflow="clip"), (128, 64))
    assert "content_clipped" in codes(clip) and "content_overflow" in codes(clip)
    assert all(0 <= clip.raster_origin[0] + x < 16 and 56 <= clip.raster_origin[1] + y < 64
               for y, row in enumerate(clip.pixels) for x, bit in enumerate(row) if bit)
    assert len(clip.glyph_placements) == 2


def test_alignment_and_negative_line_spacing(source):
    e = element(source, "A\nA")
    r = layout_text(e, Rect(5, 7, 32, 32), Presentation(align="right", line_spacing=-20))
    assert r.required_height == 20
    assert [(p.x, p.y) for p in r.glyph_placements] == [(21, 11), (21, 7)]


def test_placement_candidates_visible_frames_manual_and_full_decision(source):
    session = DocumentSession()
    e = element(source)
    iid = session.create(e, Rect(0, 0, 16, 16))
    screen = session.document.screens[session.document.active_screen_id]
    assert plan_placement(screen, 16, 16).rect == Rect(17, 0, 16, 16)
    assert plan_placement(screen, 128, 16).rect == Rect(0, 17, 128, 16)
    screen.instances[iid].visible = False
    assert plan_placement(screen, 16, 16).rect == Rect(0, 0, 16, 16)
    screen.instances[iid].visible = True
    screen.instances[iid].rect = Rect(0, 0, 128, 64)
    full = plan_placement(screen, 16, 16)
    assert full.needs_decision and full.rect == Rect(0, 65, 16, 16)
    manual = plan_placement(screen, 16, 16, (-3, 0))
    assert not manual.needs_decision and manual.rect.x == -3
    assert {"overlap", "frame_outside_screen"} <= codes(manual)
    session.edit_rect(iid, Rect(0, 0, 128, 64))
    service = TextService(session)
    before, revision = session.document, session.revision
    new = element(source, "A")
    with pytest.raises(ValueError, match="no_space"):
        service.create(new)
    assert session.document == before and session.revision == revision
    outside = service.create(new, outside=True)
    assert session.document.screens[before.active_screen_id].instances[outside].rect.y == 65
    assert session.undo() and session.document == before


def test_create_library_real_generation_and_duplicate_submit(source):
    session = DocumentSession()
    service = TextService(session)
    e = element(source, "A ")
    service.create(e, library_only=True)
    result = service.render_element(e.id)
    assert session.current_result(e.id) == result
    assert not session.document.screens[session.document.active_screen_id].instances
    before, revision = session.document, session.revision
    with pytest.raises(ValueError, match="duplicate"):
        service.create(e, library_only=True)
    assert session.document == before and session.revision == revision
    assert session.undo() and not session.document.elements


def test_two_instances_width_fixed_height_shared_apply_and_ordered_history(source):
    session = DocumentSession()
    service = TextService(session)
    e = element(source, "ABBA")
    a = service.create(e, Rect(0, 0, 32, 16))
    b = session.place(e.id, Rect(70, 10, 64, 32))
    base = session.document
    assert service.edit_rect(a, Rect(0, 0, 16, 16))
    screen = session.document.screens[base.active_screen_id]
    assert screen.instances[b] == base.screens[base.active_screen_id].instances[b]
    assert service.layout(e, screen.instances[a].rect).line_count == 4
    assert service.layout(e, screen.instances[b].rect).line_count == 1
    assert service.generate(e).glyphs == service.generate(session.document.elements[e.id]).glyphs
    draft = session.begin_text_edit(e.id)
    draft.input("AB")
    snapshot = session.document
    session.select("instance", b)
    session.discard_draft()
    assert session.document == snapshot
    draft = session.begin_text_edit(e.id)
    draft.input("ABAABA")
    service.apply_draft()
    committed = session.document
    assert committed.screens == snapshot.screens
    updated = committed.elements[e.id]
    assert service.layout(updated, screen.instances[a].rect).line_count == 6
    assert service.layout(updated, screen.instances[b].rect).line_count == 2
    assert session.undo() and session.document.elements[e.id].text == "ABBA"
    assert session.undo() and session.document == base
    assert session.undo() and b not in session.document.screens[base.active_screen_id].instances
    assert session.undo() and not session.document.elements
    for _ in range(4):
        session.redo()
    assert session.document == committed
    service.fit_height(a)
    assert session.document.screens[base.active_screen_id].instances[a].rect == Rect(0, 0, 16, 96)
    assert session.undo() and session.document == committed


def test_failed_draft_font_and_override_keep_everything(source, tmp_path):
    font = tmp_path / "font.ttf"
    font.write_bytes(Path(source.path).read_bytes())
    source = replace(source, path=str(font))
    session = DocumentSession()
    e = element(source, "AB")
    # Known override is accepted and included in generated output, without exposing stage 05 tools.
    e.glyph_overrides["A"] = PixelOverride(tuple((1,) + (0,) * 15 for _ in range(16)), 16, 16,
                                           override_signature(e, RENDERER_VERSION, "A"))
    service = TextService(session)
    a = service.create(e)
    before = session.document
    draft = session.begin_text_edit(e.id)
    draft.input("B")
    with pytest.raises(ValueError, match="override_conflict"):
        service.apply_draft()
    assert session.document == before and session.draft is draft
    draft.input("BABA")
    service.apply_draft()
    assert session.document.elements[e.id].glyph_overrides == e.glyph_overrides
    assert service.generate(session.document.elements[e.id]).glyphs["A"].pixels == e.glyph_overrides["A"].pixels
    session.begin_text_edit(e.id).input("e\u0301")
    with pytest.raises(ValueError):
        service.apply_draft()
    assert session.document.elements[e.id].text == "BABA"
    session.discard_draft()
    session.begin_text_edit(e.id).input("ABBA")
    before, revision = session.document, session.revision
    font.write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        service.apply_draft()
    assert session.document == before and session.revision == revision and session.draft
    assert session.current_result(e.id) is None
    with pytest.raises(ValueError, match="changed"):
        service.edit_rect(a, Rect(0, 0, 1, 16))
    assert session.document == before


def test_real_result_rejects_late_requests_cancel_selection_revision_and_source(source, tmp_path):
    session = DocumentSession()
    e = element(source)
    service = TextService(session)
    iid = service.create(e)
    old = session.request(e.id)
    new = session.request(e.id)
    result = service.generate(e)
    assert not session.publish(old, result)
    assert session.publish(new, result)
    token = session.request(e.id)
    session.cancel(token)
    assert not session.publish(token, result, error="late failure")
    token = session.request(e.id)
    session.select("library", e.id)
    assert not session.publish(token, result)
    token = session.request(e.id)
    service.edit_rect(iid, Rect(0, 0, 1, 16))
    assert not session.publish(token, result)
    token = session.request(e.id)
    session.replace_document(DocumentSession().document)
    assert not session.publish(token, result)


def test_invalid_font_failure_never_creates_partial_document(tmp_path):
    path = tmp_path / "bad.ttf"
    path.write_bytes(b"not a font")
    session = DocumentSession()
    e = element(FontSource(str(path), file_hash(path)))
    with pytest.raises(ValueError, match="invalid_font"):
        TextService(session).create(e)
    assert not session.dirty and not session.can_undo and not session.document.elements


def test_pinned_baseline_pixel_golden(source):
    import json
    fixture = json.loads((Path(__file__).parent / "fixtures" / "v3-text-msyh-14.json").read_text(encoding="utf-8"))
    if source.accepted_sha256 != fixture["font_sha256"] or list(freetype.version()) != fixture["freetype_version"]:
        pytest.skip("pinned pixel golden requires the recorded font identity and FreeType version; dynamic 0.6.0 parity is checked separately")
    e = element(source, "AB 山")
    e.text_parameters = TextParameters(**fixture["parameters"])
    result = generate_text(e)
    for char, expected in fixture["glyphs"].items():
        assert result.glyphs[char].pixels == tuple(tuple(map(int, row)) for row in expected["rows"])
        assert result.glyphs[char].advance == expected["advance"]


def test_source_change_between_computation_and_commit_is_rejected(source, tmp_path, monkeypatch):
    path = tmp_path / "font.ttf"
    original = Path(source.path).read_bytes()
    path.write_bytes(original)
    e = element(replace(source, path=str(path)))
    session = DocumentSession()
    service = TextService(session)
    real_generate = service.generate
    def generate_then_change(candidate):
        result = real_generate(candidate)
        path.write_bytes(b"changed after generation")
        return result
    monkeypatch.setattr(service, "generate", generate_then_change)
    with pytest.raises(ValueError, match="changed"):
        service.create(e, library_only=True)
    assert not session.document.elements and not session.can_undo


@pytest.mark.parametrize("align, expected_x", [("left", 10), ("center", 2), ("right", -6)])
def test_content_bounds_include_alignment_of_overwide_text(source, align, expected_x):
    result = layout_text(element(source, "AA"), Rect(10, 4, 16, 16), Presentation(wrap="none", align=align))
    assert result.content_bounds == Rect(expected_x, 4, 32, 16)
    assert result.glyph_placements[0].x == expected_x
    assert result.glyph_placements[1].x == expected_x + 16


def test_library_placement_revalidates_source_after_decision(source, tmp_path):
    path = tmp_path / "font.ttf"
    original = Path(source.path).read_bytes()
    path.write_bytes(original)
    session = DocumentSession()
    e = element(replace(source, path=str(path)))
    service = TextService(session)
    service.create(e, library_only=True)
    frame = service.suggest_frame(e, 128)
    before = session.document
    path.write_bytes(b"changed while making placement decision")
    with pytest.raises(ValueError, match="changed"):
        service.place(e.id, frame, outside=True)
    assert session.document == before
    path.write_bytes(original)
    iid = service.place(e.id, frame, manual=(-2, 1))
    assert session.document.screens[before.active_screen_id].instances[iid].rect == Rect(-2, 1, 32, 16)
    assert session.undo() and session.document == before


def test_lowercase_g_default_cell_clipping_is_real_and_parameter_resolvable(source):
    e = element(source, "g")
    default = generate_text(e)
    glyph = default.glyphs["g"]
    if glyph.clipped:
        assert "clipped_glyph" in codes(default)
        e.text_parameters = replace(e.text_parameters, baseline=12)
        resolved = generate_text(e)
        assert not resolved.glyphs["g"].clipped
        assert "clipped_glyph" not in codes(resolved)
    else:
        pytest.skip("current installed font/default raster does not reproduce U+0067 clipping")


def test_render_batch_shares_only_font_snapshot_and_preserves_parameters_and_overrides(source, monkeypatch):
    from fontstudio.v3.text import TextRenderBatch

    first = element(source, "AB")
    second = element(source, "A")
    second.glyph_settings["A"] = {"offset_x": -1, "spacing": 2}
    base = generate_text(second).glyphs["A"]
    pixels = tuple(tuple(1 - bit for bit in row) for row in base.pixels)
    second.glyph_overrides["A"] = PixelOverride(pixels, base.width, base.height,
                                               override_signature(second, RENDERER_VERSION, "A"))
    expected_first, expected_second = generate_text(first), generate_text(second)
    before = deepcopy(second)
    reads = []
    real_read = Path.read_bytes

    def read_bytes(path):
        reads.append(path)
        return real_read(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    batch = TextRenderBatch()
    assert batch.generate(first) == expected_first
    assert batch.generate(second) == expected_second
    assert batch.generate(second, apply_overrides=False).glyphs["A"] == base
    assert batch.generate(first) == expected_first
    assert reads == [Path(source.path)]
    assert second == before
    assert TextRenderBatch().generate(first) == expected_first
    assert reads == [Path(source.path), Path(source.path)]
