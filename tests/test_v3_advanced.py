"""Stage 05 real FreeType parity, conflict atomicity and local/document history."""
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from fontstudio.core.engine import build_project, default_font, file_hash
from fontstudio.core.model import Project, Resource
from fontstudio.v3 import DocumentSession, Element, FontSource, PixelOverride, Rect, TextParameters
from fontstudio.v3.model import effective_parameters, override_signature
from fontstudio.v3.advanced import GlyphDraft, TextEdit
from fontstudio.v3.text import RENDERER_VERSION, TextService, generate_text, layout_text


@pytest.fixture(scope="module")
def source():
    path = default_font()
    assert path, "Stage 05 requires an installed FreeType-readable font"
    return FontSource(path, file_hash(path))


def make(source, text="ABBA", *, overrides=True, proportional=False):
    element = Element.text_element(text, "advanced", source)
    element.text_parameters = replace(element.text_parameters, proportional=proportional)
    if overrides:
        for char, glyph in generate_text(element).glyphs.items():
            pixels = tuple(tuple(int((x + y) % 3 == 0) for x in range(glyph.width))
                           for y in range(glyph.height))
            element.glyph_overrides[char] = PixelOverride(
                pixels, glyph.width, glyph.height,
                override_signature(element, RENDERER_VERSION, char))
    session = DocumentSession()
    session.create(element, Rect(3, 5, 32, 32))
    session.place(element.id, Rect(65, 7, 64, 16))
    session.mark_saved(session.document)
    return session, element


def toggle(pixels, x=0, y=0):
    result = [list(row) for row in pixels]
    result[y][x] = 1 - result[y][x]
    return result


EFFECTS = [
    {},
    *({"threshold": n} for n in (0, 1, 127, 255)),
    *({"tolerance": n} for n in (0, 32, 255)),
    *({"smoothing": n} for n in (0, 0.05, 1.25, 3)),
    *({"weight": n} for n in (-100, -25, 0, 40, 100)),
    *({"stroke": n} for n in (-2, -1, 0, 1, 2)),
    *({"despeckle": n} for n in (0, 1, 5, 16)),
    {"threshold": 0, "tolerance": 255, "smoothing": 3, "weight": 100, "stroke": 2, "despeckle": 16},
    {"threshold": 220, "tolerance": 15, "smoothing": 0.65, "weight": -40, "stroke": -1, "despeckle": 3},
    {"threshold": 90, "tolerance": 25, "smoothing": 0.4, "weight": 35, "stroke": 1, "despeckle": 2},
]


@pytest.mark.parametrize("effects", EFFECTS)
def test_all_effects_real_freetype_match_legacy_including_space(source, effects):
    element = Element.text_element("AB j", "effects", source)
    element.text_parameters = TextParameters(**effects)
    generated = generate_text(element)
    old = Resource(font_path=source.path, font_hash=source.accepted_sha256,
                   text=element.text, **asdict(element.text_parameters))
    baseline = build_project(Project(resources=[old]))
    assert not baseline.errors
    for glyph in baseline.resources[0].glyphs:
        actual = generated.glyphs[glyph.key]
        assert actual.pixels == tuple(tuple(row) for row in glyph.pixels)
        assert actual.advance == glyph.advance
        assert (actual.width, actual.height) == (glyph.width, glyph.height)
    assert not any(map(any, generated.glyphs[" "].pixels))
    # Raw coverage retains the chosen threshold, but excludes all effects.
    raw_element = deepcopy(element)
    raw_element.text_parameters = TextParameters(threshold=element.text_parameters.threshold)
    raw = generate_text(raw_element)
    for char, glyph in generated.glyphs.items():
        assert glyph.raw_pixels == raw.glyphs[char].pixels


def test_trial_ignores_overrides_and_never_publishes_or_changes_document(source):
    session, element = make(source)
    service = TextService(session)
    formal = service.render_element(element.id)
    before, revision = session.document, session.revision
    edit = TextEdit(session, element.id)
    edit.candidate.glyph_settings["A"] = {"weight": 55, "stroke": 1}
    trial = edit.preview()
    assert trial.glyphs["A"].pixels != element.glyph_overrides["A"].pixels
    assert trial == generate_text(edit.candidate, apply_overrides=False)
    with pytest.raises(ValueError, match="stale_override"):
        generate_text(edit.candidate)
    assert session.current_result(element.id) == formal
    assert session.document == before and session.revision == revision and not session.dirty
    assert edit.original == element
    edit.cancel()
    with pytest.raises(ValueError, match="closed_draft"):
        edit.apply({"A": "regenerate"})
    assert session.document == before


def test_a_b_isolation_sparse_inheritance_keep_and_regenerate(source):
    session, element = make(source)
    before = session.document
    edit = TextEdit(session, element.id)
    edit.candidate.glyph_settings["A"] = {"pixel_size": 12, "weight": 70}
    assert effective_parameters(edit.candidate, "B") == element.text_parameters
    assert effective_parameters(edit.candidate, "A").baseline == element.text_parameters.baseline
    conflicts = edit.conflicts()
    assert len(conflicts) == 1
    assert (conflicts[0].character, conflicts[0].kind, conflicts[0].can_keep) == ("A", "changed", True)
    assert conflicts[0].old_size == conflicts[0].new_size == (16, 16)
    for decisions in (None, {}, {"A": "remove"}, {"B": "keep"}, {"A": "keep", "B": "keep"}):
        with pytest.raises(ValueError, match="override_conflict"):
            edit.apply(decisions)
        assert session.document == before
    assert edit.apply({"A": "keep"})
    updated = session.document.elements[element.id]
    assert updated.glyph_overrides["A"].pixels == element.glyph_overrides["A"].pixels
    assert updated.glyph_overrides["A"].signature != element.glyph_overrides["A"].signature
    assert updated.glyph_overrides["B"] == element.glyph_overrides["B"]
    assert session.document.screens == before.screens
    assert generate_text(updated).glyphs["B"] == generate_text(element).glyphs["B"]
    assert session.undo() and session.document == before
    assert session.redo()
    edit = TextEdit(session, element.id)
    edit.candidate.glyph_settings.pop("A")  # Restore inheritance, only A conflicts.
    assert [c.character for c in edit.conflicts()] == ["A"]
    assert edit.apply({"A": "regenerate"})
    updated = session.document.elements[element.id]
    assert "A" not in updated.glyph_settings and "A" not in updated.glyph_overrides
    assert updated.glyph_overrides["B"] == element.glyph_overrides["B"]


def test_order_repetition_and_frame_do_not_conflict(source):
    session, element = make(source)
    edit = TextEdit(session, element.id)
    edit.candidate.text = "BABAABBB"
    screen = session.document.screens[session.document.active_screen_id]
    iid = next(iter(screen.instances))
    session.edit_rect(iid, Rect(-1, 3, 16, 16))
    assert edit.conflicts() == []
    assert edit.apply()
    updated = session.document.elements[element.id]
    assert updated.glyph_overrides == element.glyph_overrides
    assert updated.glyph_settings == element.glyph_settings
    result = layout_text(updated, Rect(0, 0, 128, 16))
    assert [p.character for p in result.glyph_placements] == list("BABAABBB")
    assert generate_text(updated).glyphs == generate_text(element).glyphs


@pytest.mark.parametrize("proportional", [False, True])
def test_keep_checks_actual_raster_not_configured_cell(source, proportional):
    session, element = make(source, "iB", proportional=proportional)
    edit = TextEdit(session, element.id)
    if proportional:
        old = element.glyph_overrides["i"]
        assert old.width < element.text_parameters.width
        # Same configured dimensions, but a larger font changes the actual width.
        edit.candidate.glyph_settings["i"] = {"pixel_size": 48}
        assert edit.candidate.text_parameters.width == element.text_parameters.width
    else:
        edit.candidate.text_parameters = replace(element.text_parameters, width=17)
    conflicts = edit.conflicts()
    target = next(c for c in conflicts if c.character == "i")
    assert not target.can_keep and target.old_size != target.new_size
    before = session.document
    choices = {c.character: "regenerate" for c in conflicts}
    choices["i"] = "keep"
    with pytest.raises(ValueError, match="actual raster"):
        edit.apply(choices)
    assert session.document == before
    choices["i"] = "regenerate"
    assert edit.apply(choices)
    assert "i" not in session.document.elements[element.id].glyph_overrides
    if proportional:
        assert session.document.elements[element.id].glyph_overrides["B"] == element.glyph_overrides["B"]


def test_proportional_same_actual_size_can_keep_after_configured_width_change(source):
    session, element = make(source, "i", proportional=True)
    old = element.glyph_overrides["i"]
    assert old.width < element.text_parameters.width
    edit = TextEdit(session, element.id)
    edit.candidate.text_parameters = replace(element.text_parameters, width=32)
    conflict, = edit.conflicts()
    assert conflict.can_keep and conflict.old_size == conflict.new_size == (old.width, old.height)
    assert edit.apply({"i": "keep"})
    assert generate_text(session.document.elements[element.id]).glyphs["i"].pixels == old.pixels


def test_delete_settings_and_pixels_one_command_and_undo(source):
    session, element = make(source)
    session.commit(lambda d: d.elements[element.id].glyph_settings.update({"A": {"weight": 0}}))
    before, revision = session.document, session.revision
    draft = session.begin_text_edit(element.id)
    draft.input("BB")
    service = TextService(session)
    with pytest.raises(ValueError, match="override_conflict"):
        service.apply_draft()
    assert session.draft is draft and session.document == before
    with pytest.raises(ValueError, match="override_conflict"):
        service.apply_draft({"A": "regenerate"})
    assert session.draft is draft and session.document == before
    assert service.apply_draft({"A": "remove"})
    assert session.draft is None and session.revision == revision + 1
    after = session.document
    updated = after.elements[element.id]
    assert updated.text == "BB" and "A" not in updated.glyph_settings and "A" not in updated.glyph_overrides
    assert updated.glyph_overrides["B"] == element.glyph_overrides["B"]
    assert after.screens == before.screens
    assert session.undo() and session.document == before
    assert session.redo() and session.document == after


def test_settings_only_deletion_still_requires_remove(source):
    session, element = make(source, overrides=False)
    session.commit(lambda d: d.elements[element.id].glyph_settings.update({"A": {"offset_x": 1}}))
    edit = TextEdit(session, element.id)
    edit.candidate.text = "B"
    # Even manually popping the candidate patch must not bypass confirmation.
    edit.candidate.glyph_settings.pop("A")
    conflict, = edit.conflicts()
    assert conflict.character == "A" and conflict.kind == "removed" and not conflict.can_keep
    before = session.document
    with pytest.raises(ValueError, match="override_conflict"):
        edit.apply()
    assert session.document == before
    assert edit.apply({"A": "remove"})
    assert session.undo() and session.document == before


def test_invalid_candidate_direct_layer_mutation_and_stale_target_are_atomic(source):
    session, element = make(source)
    edit = TextEdit(session, element.id)
    before = session.document
    edit.candidate.text_parameters = replace(element.text_parameters, weight=101)
    with pytest.raises(ValueError):
        edit.apply()
    assert session.document == before
    edit.candidate = edit.original
    edit.candidate.glyph_overrides.clear()
    with pytest.raises(ValueError, match="GlyphDraft"):
        edit.apply()
    assert session.document == before
    edit.candidate = edit.original
    session.commit(lambda d: setattr(d.elements[element.id], "name", "changed elsewhere"))
    after = session.document
    with pytest.raises(ValueError, match="stale_draft"):
        edit.apply()
    assert session.document == after


def test_pixel_continuous_stroke_local_history_cancel_and_document_history(source):
    session, element = make(source)
    before, revision = session.document, session.revision
    draft = GlyphDraft(session, element.id, "A")
    initial = draft.pixels
    draft.begin_stroke()
    draft.paint(0, 0, 1 - initial[0][0])
    draft.paint(1, 0, 1 - initial[0][1])
    with pytest.raises(ValueError, match="active stroke"):
        draft.apply()
    assert draft.end_stroke() and draft.changed
    painted = draft.pixels
    assert session.document == before and session.revision == revision
    assert draft.undo() and draft.pixels == initial and not draft.changed
    assert not draft.undo()
    assert draft.redo() and draft.pixels == painted
    draft.begin_stroke()
    draft.paint(2, 0, 1 - painted[0][2])
    assert draft.cancel_stroke() and draft.pixels == painted
    assert draft.undo() and draft.pixels == initial
    assert draft.redo() and draft.pixels == painted
    assert draft.apply() and session.revision == revision + 1
    after = session.document
    updated = after.elements[element.id]
    assert updated.glyph_overrides["A"].pixels == painted
    assert updated.glyph_overrides["B"] == element.glyph_overrides["B"]
    assert after.screens == before.screens
    for instance in after.screens[after.active_screen_id].instances.values():
        result = layout_text(updated, instance.rect)
        assert sum(p.character == "A" for p in result.glyph_placements) == 2
    assert session.undo() and session.document == before
    assert session.redo() and session.document == after
    with pytest.raises(ValueError, match="closed_draft"):
        draft.undo()


def test_set_pixels_shape_binary_no_alias_and_branch_history(source):
    session, element = make(source)
    draft = GlyphDraft(session, element.id, "A")
    initial = draft.pixels
    before = session.document
    invalid = [[], [[0]], [list(row[:-1]) for row in initial],
               [[2] * draft.width for _ in range(draft.height)],
               [[True] * draft.width for _ in range(draft.height)]]
    for matrix in invalid:
        with pytest.raises(ValueError):
            draft.set_pixels(matrix)
        assert draft.pixels == initial and not draft.can_undo
    matrix = toggle(initial)
    assert draft.set_pixels(matrix)
    completed = draft.pixels
    matrix[0][0] = initial[0][0]
    assert draft.pixels == completed
    assert not draft.set_pixels(completed)
    assert draft.undo() and draft.pixels == initial
    assert draft.set_pixels(toggle(initial, 1))
    assert not draft.redo() and draft.pixels != completed
    assert session.document == before
    draft.cancel()
    with pytest.raises(ValueError, match="closed_draft"):
        draft.apply()
    assert session.document == before


@pytest.mark.parametrize("action", ["target", "history", "replace", "delete", "frame"])
def test_old_pixel_history_never_overwrites_new_document(source, action):
    session, element = make(source)
    draft = GlyphDraft(session, element.id, "A")
    draft.set_pixels(toggle(draft.pixels))
    if action == "target":
        edit = TextEdit(session, element.id)
        edit.candidate.glyph_settings["A"] = {"weight": 15}
        edit.apply({"A": "keep"})
    elif action == "history":
        assert session.undo() and session.redo()  # Identical target, different history.
    elif action == "replace":
        session.replace_document(session.document)
    elif action == "delete":
        session.delete_element(element.id, expected_references=2)
    else:
        screen = session.document.screens[session.document.active_screen_id]
        session.edit_rect(next(iter(screen.instances)), Rect(1, 2, 16, 16))
    before, revision = session.document, session.revision
    for operation in (draft.undo, draft.redo, draft.apply, lambda: draft.set_pixels(draft.pixels)):
        with pytest.raises(ValueError, match="stale_draft"):
            operation()
        assert session.document == before and session.revision == revision


def test_pixel_scope_does_not_affect_independent_element(source):
    session, element = make(source)
    copy_id, _ = session.independent_copy(element.id)
    independent = session.document.elements[copy_id]
    draft = GlyphDraft(session, element.id, "A")
    draft.set_pixels(toggle(draft.pixels))
    assert draft.apply()
    assert session.document.elements[copy_id] == independent
    assert session.document.elements[element.id].glyph_overrides["B"] == element.glyph_overrides["B"]


@pytest.mark.parametrize("missing", [False, True])
def test_source_failure_preserves_drafts_document_and_formal_cache(source, tmp_path, missing):
    path = tmp_path / "font.ttf"
    path.write_bytes(Path(source.path).read_bytes())
    session, element = make(replace(source, path=str(path)))
    formal = TextService(session).render_element(element.id)
    assert session.current_result(element.id) == formal
    edit = TextEdit(session, element.id)
    edit.candidate.glyph_settings["A"] = {"weight": 2}
    pixels = GlyphDraft(session, element.id, "A")
    pixels.set_pixels(toggle(pixels.pixels))
    before, revision = session.document, session.revision
    if missing:
        path.unlink()
    else:
        path.write_bytes(b"changed external font")
    for operation in (lambda: edit.apply({"A": "keep"}), pixels.apply, pixels.undo):
        with pytest.raises(ValueError, match="missing|changed"):
            operation()
        assert session.document == before and session.revision == revision
    assert session.current_result(element.id) is None
    assert edit.changed and pixels.changed


def test_source_rechecked_after_generation_before_atomic_commit(source, tmp_path, monkeypatch):
    from fontstudio.v3 import advanced
    path = tmp_path / "font.ttf"
    path.write_bytes(Path(source.path).read_bytes())
    session, element = make(replace(source, path=str(path)))
    edit = TextEdit(session, element.id)
    edit.candidate.glyph_settings["A"] = {"weight": 10}
    before, revision = session.document, session.revision
    generate = advanced.generate_text

    def generate_then_change(candidate, **kwargs):
        result = generate(candidate, **kwargs)
        if kwargs.get("apply_overrides", True):
            path.write_bytes(b"changed after formal computation")
        return result

    monkeypatch.setattr(advanced, "generate_text", generate_then_change)
    with pytest.raises(ValueError, match="changed"):
        edit.apply({"A": "keep"})
    assert session.document == before and session.revision == revision and edit.changed


def test_unresolved_stale_override_cannot_open_pixel_draft(source):
    session, element = make(source)
    session.commit(lambda d: d.elements[element.id].glyph_settings.update({"A": {"weight": 5}}))
    before = session.document
    with pytest.raises(ValueError, match="stale_override"):
        GlyphDraft(session, element.id, "A")
    edit = TextEdit(session, element.id)
    assert [c.character for c in edit.conflicts()] == ["A"]
    with pytest.raises(ValueError, match="override_conflict"):
        edit.apply()
    assert session.document == before
    assert edit.apply({"A": "keep"})
    assert GlyphDraft(session, element.id, "A").pixels == element.glyph_overrides["A"].pixels


def test_unrelated_conflict_does_not_block_valid_glyph_pixels_or_history(source):
    session, element = make(source)
    session.commit(lambda d: d.elements[element.id].glyph_settings.update({"A": {"weight": 5}}))
    before, revision = session.document, session.revision
    stale_a = before.elements[element.id].glyph_overrides["A"]
    with pytest.raises(ValueError, match="stale_override"):
        GlyphDraft(session, element.id, "A")
    draft = GlyphDraft(session, element.id, "B")
    initial = draft.pixels
    assert draft.signature == override_signature(element, RENDERER_VERSION, "B")
    assert draft.set_pixels(toggle(initial))
    painted = draft.pixels
    assert draft.undo() and draft.pixels == initial
    assert draft.redo() and draft.pixels == painted
    assert draft.apply() and session.revision == revision + 1
    updated = session.document.elements[element.id]
    assert updated.glyph_overrides["B"].pixels == painted
    assert updated.glyph_overrides["A"] == stale_a
    with pytest.raises(ValueError, match="stale_override"):
        generate_text(updated)  # The shared formal result is still blocked.
    edit = TextEdit(session, element.id)
    assert [c.character for c in edit.conflicts()] == ["A"]
    assert session.undo() and session.document == before


def test_explicit_new_source_identity_checks_each_layer(source, tmp_path):
    session, element = make(source)
    path = tmp_path / "accepted-font.ttf"
    # FreeType ignores trailing padding, but the accepted dependency identity
    # really changes; no substitute/mocked rasterizer is used.
    path.write_bytes(Path(source.path).read_bytes() + b"\x00\x00\x00\x00")
    edit = TextEdit(session, element.id)
    edit.candidate.source = FontSource(str(path), file_hash(path), source.font_index)
    conflicts = edit.conflicts()
    assert {c.character for c in conflicts} == {"A", "B"}
    assert all(c.can_keep for c in conflicts)
    before = session.document
    with pytest.raises(ValueError, match="override_conflict"):
        edit.apply({"A": "keep"})
    assert session.document == before
    assert edit.apply({"A": "keep", "B": "regenerate"})
    updated = session.document.elements[element.id]
    assert updated.source.accepted_sha256 == file_hash(path)
    assert updated.glyph_overrides["A"].pixels == element.glyph_overrides["A"].pixels
    assert "B" not in updated.glyph_overrides
    assert generate_text(updated).glyphs["A"].pixels == element.glyph_overrides["A"].pixels
    assert session.undo() and session.document == before
