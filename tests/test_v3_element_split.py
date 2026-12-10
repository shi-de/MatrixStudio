"""Per-character splitting preserves the screen bitmap and document transactions."""
from dataclasses import replace

import pytest
from fontstudio.core.engine import default_font, file_hash
from fontstudio.v3.canvas import CanvasService, compose_screen
from fontstudio.v3.model import Element, FontSource, Instance, Presentation, ProjectDocument, Rect
from fontstudio.v3.session import DocumentSession
from fontstudio.v3.text import generate_text, layout_text


def make_session(text="AB", width=95, *, proportional=False):
    font = default_font()
    if not font:
        pytest.skip("real installed font required")
    element = Element.text_element(text, "原共享定义", FontSource(font, file_hash(font)))
    element.text_parameters = replace(element.text_parameters, proportional=proportional)
    doc = ProjectDocument()
    doc.elements[element.id] = element
    screen = doc.screens[doc.active_screen_id]
    screen.width, screen.height = 128, 64
    screen.instances["first"] = Instance("first", element.id, Rect(3, 5, width, 48), Presentation(wrap="none"))
    screen.instances["other"] = Instance("other", element.id, Rect(4, 6, 95, 48), Presentation(wrap="none"), visible=False)
    return DocumentSession(doc), element


def pixels(session):
    doc = session.document
    screen = doc.screens[doc.active_screen_id]
    layouts = {iid: layout_text(doc.elements[inst.element_id], inst.rect, inst.presentation,
                                generated=generate_text(doc.elements[inst.element_id]))
               for iid, inst in screen.instances.items() if inst.visible}
    return compose_screen(screen, layouts, {})


def rejected(session, service, pattern):
    document, revision, undo, redo = session.document, session.revision, session.can_undo, session.can_redo
    with pytest.raises(ValueError, match=pattern):
        service.split_text_instance("first")
    assert session.document == document
    assert (session.revision, session.can_undo, session.can_redo) == (revision, undo, redo)


@pytest.mark.parametrize("text,proportional", [("AB\n C!", False), ("Mi W.\nAB", True), ("A A", False)])
def test_split_pixels_positions_shared_definition_and_history(text, proportional):
    session, original = make_session(text, proportional=proportional)
    before = session.document
    bitmap = pixels(session)
    screen = before.screens[before.active_screen_id]
    placement = layout_text(original, screen.instances["first"].rect, screen.instances["first"].presentation,
                            generated=generate_text(original))
    ids = CanvasService(session).split_text_instance("first")
    doc = session.document
    screen = doc.screens[doc.active_screen_id]
    assert len(ids) == len(placement.glyph_placements) == len(set(ids))
    assert [doc.elements[screen.instances[i].element_id].text for i in ids] == [
        p.character for p in placement.glyph_placements]
    assert len({screen.instances[i].element_id for i in ids}) == len(ids)
    assert doc.elements[original.id] == before.elements[original.id]
    assert screen.instances["other"] == before.screens[before.active_screen_id].instances["other"]
    assert pixels(session) == bitmap
    assert session.revision == 1 and session.undo() and session.document == before
    assert session.redo() and pixels(session) == bitmap


def test_split_rejections_are_atomic():
    session, original = make_session(width=1)
    service = CanvasService(session)
    rejected(session, service, "overflows")
    def change(callback):
        session.commit(lambda doc: callback(doc, doc.screens[doc.active_screen_id].instances["first"],
                                            doc.elements[original.id]))
    change(lambda doc, inst, element: setattr(inst, "rect", Rect(3, 5, 95, 48)))
    change(lambda doc, inst, element: setattr(inst, "locked", True))
    rejected(session, service, "locked")
    change(lambda doc, inst, element: setattr(inst, "locked", False))
    service.group(["first", "other"])
    rejected(session, service, "ungroup")
    service.ungroup(["first"])
    change(lambda doc, inst, element: setattr(element, "text", "A\u0301B"))
    rejected(session, service, "unsupported_text")
    change(lambda doc, inst, element: setattr(element, "text", ""))
    rejected(session, service, "empty text")
    change(lambda doc, inst, element: setattr(element, "text", "A"))
    rejected(session, service, "fewer than two")
    with pytest.raises(ValueError, match="exist"):
        service.split_text_instance("absent")


def test_split_reuses_validated_glyphs_with_settings_and_manual_pixels(monkeypatch):
    from pathlib import Path
    from fontstudio.v3.model import PixelOverride, override_signature
    from fontstudio.v3.text import RENDERER_VERSION

    session, original = make_session("ABA")
    doc = session.document
    element = doc.elements[original.id]
    element.glyph_settings["A"] = {"offset_x": -1, "spacing": 2}
    glyph = generate_text(element).glyphs["A"]
    manual = tuple(tuple(1 - bit for bit in row) for row in glyph.pixels)
    element.glyph_overrides["A"] = PixelOverride(manual, glyph.width, glyph.height,
                                                override_signature(element, RENDERER_VERSION, "A"))
    session = DocumentSession(doc)
    before = pixels(session)
    reads = []
    real_read = Path.read_bytes

    def read_bytes(path):
        reads.append(path)
        return real_read(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", read_bytes)
        ids = CanvasService(session).split_text_instance("first")
    assert reads == [Path(element.source.path)]
    assert pixels(session) == before
    split_doc = session.document
    screen = split_doc.screens[split_doc.active_screen_id]
    for iid in ids:
        split = split_doc.elements[screen.instances[iid].element_id]
        if split.text == "A":
            assert split.glyph_settings == {"A": element.glyph_settings["A"]}
            assert generate_text(split).glyphs["A"].pixels == manual
    assert session.revision == 1
    assert session.undo() and session.document == doc
    assert session.redo() and pixels(session) == before
