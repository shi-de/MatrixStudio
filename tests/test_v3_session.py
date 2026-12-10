"""Stage 03 contract tests: memory transactions and stale-result boundaries."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256

import pytest

from fontstudio.v3 import (DocumentSession, Element, FontSource, ImageParameters,
                           ImageSource, PixelOverride, ProjectDocument, Rect,
                           check_source, effective_parameters, override_is_current,
                           override_signature, validate_document)


def font_element(tmp_path, text="AB"):
    path = tmp_path / "font.bin"
    path.write_bytes(b"font-v1")
    return Element.text_element(text, "共享文字", FontSource(str(path), sha256(path.read_bytes()).hexdigest()))


def two_placements(tmp_path):
    session = DocumentSession()
    element = font_element(tmp_path)
    a = session.create(element, Rect(1, 2, 24, 16))
    b = session.place(element.id, Rect(40, 2, 48, 32))
    return session, element, a, b


def test_empty_document_and_copy_isolation():
    session = DocumentSession()
    doc = session.document
    assert doc.schema_version == 3 and doc.active_screen_id in doc.screens
    assert not doc.elements and not doc.screens[doc.active_screen_id].instances
    assert session.selection is None and not session.dirty and not session.can_undo
    doc.elements["intruder"] = object()
    assert not session.document.elements


def test_shared_placements_independent_frames_and_history(tmp_path):
    session, element, a, b = two_placements(tmp_path)
    screen_id = session.document.active_screen_id
    assert session.reference_count(element.id) == 2
    assert session.document.screens[screen_id].instances[a].element_id == element.id
    assert session.edit_rect(a, Rect(1, 2, 16, 16))
    screen = session.document.screens[screen_id]
    assert screen.instances[b].rect == Rect(40, 2, 48, 32)
    assert screen.instances[a].rect == Rect(1, 2, 16, 16)
    assert session.document.elements[element.id].text == "AB"
    draft = session.begin_text_edit(element.id)
    draft.input("ABA")
    session.select("instance", b)
    assert session.draft.target_id == element.id and session.document.elements[element.id].text == "AB"
    session.apply_draft()
    assert session.document.elements[element.id].text == "ABA"
    assert session.document.screens[screen_id].instances[b].rect == Rect(40, 2, 48, 32)
    assert session.undo() and session.document.elements[element.id].text == "AB"
    assert session.undo() and session.document.screens[screen_id].instances[a].rect.width == 24
    assert session.undo() and b not in session.document.screens[screen_id].instances
    assert session.undo() and element.id not in session.document.elements
    for _ in range(4):
        assert session.redo()
    assert session.document.elements[element.id].text == "ABA"
    assert session.document.screens[screen_id].instances[a].rect.width == 16


def test_atomic_create_batch_and_id_reuse(tmp_path):
    session = DocumentSession()
    element = font_element(tmp_path)
    before = session.document
    with pytest.raises(KeyError):
        session.create(element, Rect(0, 0, 16, 16), "absent")
    assert session.document == before and not session.can_undo and not session.dirty
    a = session.create(element, Rect(0, 0, 16, 16))
    assert session.undo() and not session.document.elements
    with pytest.raises(ValueError, match="IDs cannot be reused"):
        session.create(element)
    assert session.redo() and a in session.document.screens[session.document.active_screen_id].instances
    b = session.place(element.id, Rect(30, 0, 16, 16))
    baseline = session.document
    with pytest.raises(KeyError):
        session.batch_move([a, "missing", b], 2, 3)
    assert session.document == baseline
    with pytest.raises(ValueError):
        session.batch_move([a, b], 32768, 0)
    assert session.document == baseline
    assert session.batch_move([a, b], 2, 3)
    assert session.document.screens[session.document.active_screen_id].instances[b].rect.x == 32
    assert session.undo() and session.document == baseline
    captured = []
    session.commit(lambda doc: (captured.append(doc), setattr(doc.elements[element.id], "name", "重命名")))
    captured[0].elements[element.id].name = "tampered"
    assert session.document.elements[element.id].name == "重命名"


def test_independent_copy_cascade_override_and_inheritance(tmp_path):
    session, element, a, b = two_placements(tmp_path)
    pixels = PixelOverride(((1, 0), (0, 1)), 2, 2, "a" * 64)
    session.commit(lambda doc: (doc.elements[element.id].glyph_settings.update({"A": {"pixel_size": 18}}),
                                doc.elements[element.id].glyph_overrides.update({"A": pixels})))
    original = session.document.elements[element.id]
    assert effective_parameters(original, "A").pixel_size == 18
    assert effective_parameters(original, "B").pixel_size == 14
    new_id, new_instance = session.independent_copy(element.id, a)
    copy = session.document.elements[new_id]
    assert copy.glyph_overrides == original.glyph_overrides and copy.glyph_settings == original.glyph_settings
    assert new_instance in session.document.screens[session.document.active_screen_id].instances
    session.commit(lambda doc: doc.elements[new_id].glyph_settings["A"].update(pixel_size=12))
    assert effective_parameters(session.document.elements[element.id], "A").pixel_size == 18
    assert session.reference_count(element.id) == 2
    before = session.document
    with pytest.raises(ValueError, match="confirm"):
        session.delete_element(element.id)
    assert session.document == before
    session.delete_element(element.id, expected_references=2)
    assert a not in session.document.screens[session.document.active_screen_id].instances
    assert b not in session.document.screens[session.document.active_screen_id].instances
    assert new_instance in session.document.screens[session.document.active_screen_id].instances
    assert session.undo() and session.document == before
    bad = deepcopy(before)
    bad.elements[element.id].glyph_overrides["A"] = replace(pixels, pixels=((1, 2), (0, 1)))
    with pytest.raises(ValueError, match="binary"):
        validate_document(bad)


def test_draft_history_focus_conflict_and_delete_confirmation(tmp_path):
    session, element, a, _ = two_placements(tmp_path)
    stamp = session.revision
    draft = session.begin_text_edit(element.id)
    draft.input("ABA")
    draft.input("ABBA")
    assert session.history_action(focus="input") == "input" and draft.text == "ABBA"
    assert session.history_action(focus="draft") == "draft" and draft.text == "ABA"
    assert session.history_action(focus="draft", redo=True) == "draft" and draft.text == "ABBA"
    assert session.history_action() == "blocked" and session.revision == stamp
    assert session.history_action(decision="continue") == "blocked"
    assert session.history_action(decision="apply") == "document"
    assert session.draft is None and session.document.elements[element.id].text == "AB"
    assert session.document.screens[session.document.active_screen_id].instances[a].rect.width == 24
    draft = session.begin_text_edit(element.id)
    draft.input("Z")
    with pytest.raises(ValueError, match="another element"):
        other = Element.text_element("C", "other")
        session.create(other)
        session.begin_text_edit(other.id)
    session.commit(lambda doc: doc.elements[element.id].glyph_settings.update({"A": {"pixel_size": 17}}))
    with pytest.raises(ValueError, match="changed since draft"):
        session.apply_draft(confirmed_removed={"A"})
    assert session.draft is draft
    session.discard_draft()
    draft = session.begin_text_edit(element.id)
    draft.input("Z")
    with pytest.raises(ValueError, match="confirm removal"):
        session.apply_draft()
    assert "A" in session.document.elements[element.id].glyph_settings
    session.apply_draft(confirmed_removed={"A"})
    assert "A" not in session.document.elements[element.id].glyph_settings
    assert session.undo() and "A" in session.document.elements[element.id].glyph_settings


def test_save_point_snapshot_and_cancelled_operations(tmp_path):
    session = DocumentSession()
    doc = session.document
    element = font_element(tmp_path)
    session.create(element)
    saved = session.document
    session.mark_saved(saved)  # stage 08 calls only after a successful write
    assert not session.dirty
    session.commit(lambda d: setattr(d.elements[element.id], "name", "changed"))
    session.mark_saved(saved)  # a slow save completed for an older snapshot
    assert session.dirty
    assert session.undo() and not session.dirty
    assert session.redo() and session.dirty
    revision = session.revision
    session.select("library", element.id)
    session.zoom = 4
    session.workspace = "bytes"
    draft = session.begin_text_edit(element.id)
    draft.input("temporary")
    session.discard_draft()
    assert session.revision == revision and session.dirty
    with pytest.raises(ValueError):
        session.replace_document(replace(doc, active_screen_id="not-found"))
    assert session.document.elements[element.id].name == "changed"


def test_source_identity_and_request_publication(tmp_path):
    font = font_element(tmp_path)
    session = DocumentSession()
    session.create(font)
    token = session.request(font.id)
    newer = session.request(font.id)
    assert not session.publish(token, {"pixels": "obsolete"})
    payload = {"status": "test-only"}
    assert session.publish(newer, payload)
    payload["status"] = "modified"
    assert session.current_result(font.id) == {"status": "test-only"}
    token = session.request(font.id)
    session.cancel(token)
    assert not session.publish(token, {"status": "late"})
    token = session.request(font.id)
    (tmp_path / "font.bin").write_bytes(b"font-v2")
    assert check_source(font.source).state == "changed"
    assert not session.publish(token, {"status": "bad"})
    assert session.current_result(font.id) is None
    token = session.request(font.id)
    assert not session.publish(token, error="old source")
    (tmp_path / "font.bin").unlink()
    assert check_source(font.source).state == "missing"
    session.replace_document(ProjectDocument())
    assert not session.publish(token, {"status": "cross-project"})
    assert session.document.elements == {} and not session.dirty
    image = ImageSource.from_bytes(b"img", str(tmp_path / "deleted.png"))
    assert check_source(image).state == "valid"  # external path is provenance only
    assert check_source(replace(image, original_bytes=b"bad")).state == "changed"
    imported = Element.image_element("图片", image, ImageParameters(base_width=3, base_height=1))
    session.create(imported)
    assert session.publish(session.request(imported.id), {"test": 1})
    assert session.current_result(imported.id) == {"test": 1}
    session.commit(lambda doc: setattr(doc.elements[imported.id], "image_override", PixelOverride(((1, 0, 0),), 3, 1, "b" * 64)))
    assert session.current_result(imported.id) is None


def test_override_signature_tracks_only_effective_grid_inputs(tmp_path):
    element = font_element(tmp_path)
    a = override_signature(element, "renderer-1", "A")
    assert len(a) == 64 and a == override_signature(deepcopy(element), "renderer-1", "A")
    element.glyph_overrides["A"] = PixelOverride(tuple((0,) * 16 for _ in range(16)), 16, 16, a)
    assert override_is_current(element, "renderer-1", "A")
    element.id, element.name, element.text = "new-id", "new name", "BABA"
    element.source = replace(element.source, path=str(tmp_path / "moved.ttf"))
    assert a == override_signature(element, "renderer-1", "A")
    assert not override_is_current(element, "renderer-1", "A")  # identity is stable, but source is missing
    element.source = replace(element.source, path=str(tmp_path / "font.bin"))
    assert override_is_current(element, "renderer-1", "A")
    element.glyph_settings["B"] = {"pixel_size": 22}
    assert override_is_current(element, "renderer-1", "A")
    element.glyph_settings["A"] = {"pixel_size": 22}
    assert not override_is_current(element, "renderer-1", "A")
    assert a != override_signature(element, "renderer-2", "A")
    assert a != override_signature(replace(element, source=replace(element.source, font_index=1)), "renderer-1", "A")
    with pytest.raises(ValueError, match="scalar"):
        override_signature(element, "renderer-1", "AB")
    source = ImageSource.from_bytes(b"original", "old.png")
    image = Element.image_element("image", source, ImageParameters(base_width=2, base_height=1))
    b = override_signature(image, "renderer-1")
    image.image_override = PixelOverride(((1, 0),), 2, 1, b)
    assert override_is_current(image, "renderer-1")
    image.source = replace(source, original_path="new.png")
    image.id, image.name = "another", "renamed"
    assert b == override_signature(image, "renderer-1")
    image.image_parameters = replace(image.image_parameters, invert=True)
    assert not override_is_current(image, "renderer-1")
    image.image_parameters = replace(image.image_parameters, base_width=3)
    assert not override_is_current(image, "renderer-1")
    with pytest.raises(ValueError, match="base dimensions"):
        override_signature(replace(image, image_parameters=ImageParameters()), "renderer-1")


def test_selection_invalidates_pending_results_without_document_history(tmp_path):
    session, element, a, b = two_placements(tmp_path)
    token = session.request(element.id)
    revision, snapshot = session.revision, session.document
    session.select("instance", a)
    assert not session.publish(token, {"late": 1})
    current = session.request(element.id)
    session.select("instance", a)
    assert session.publish(current, {"current": 1})
    assert session.current_result(element.id) == {"current": 1}
    session.select("instance", b)
    assert session.current_result(element.id) is None
    assert session.document == snapshot and session.revision == revision


def test_text_draft_rechecks_font_and_keeps_changes_local(tmp_path):
    element = font_element(tmp_path)
    session = DocumentSession()
    session.create(element)
    draft = session.begin_text_edit(element.id)
    draft.input("ABC")
    before, revision = session.document, session.revision
    (tmp_path / "font.bin").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        session.apply_draft()
    assert session.document == before and session.revision == revision and session.draft is draft
    (tmp_path / "font.bin").unlink()
    with pytest.raises(ValueError, match="missing"):
        session.apply_draft()
    assert session.document == before and session.draft is draft


def test_cross_collection_ids_are_rejected(tmp_path):
    session = DocumentSession()
    element = font_element(tmp_path)
    iid = session.create(element, Rect(0, 0, 16, 16))
    invalid = session.document
    invalid.id = element.id
    with pytest.raises(ValueError, match="unique across collections"):
        validate_document(invalid)
    invalid = session.document
    screen = invalid.screens[invalid.active_screen_id]
    screen.groups[element.id] = (iid,)
    screen.instances[iid].group_id = element.id
    with pytest.raises(ValueError, match="unique across collections"):
        validate_document(invalid)
