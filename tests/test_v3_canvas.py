"""Stage 07 domain transactions, hand-computed geometry, and real raster OR."""
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
import io

import pytest
from PIL import Image

from fontstudio.v3.canvas import CanvasService, compose_screen, screen_diagnostics
from fontstudio.v3.model import (Element, FontSource, ImageParameters, ImageSource,
                                 Instance, Presentation, ProjectDocument, Rect, Screen)
from fontstudio.v3.session import DocumentSession


def setup(rects, *, grouped=(), locked=(), hidden=(), size=(40, 30), z=None):
    doc = ProjectDocument()
    element = Element.text_element("AB", "shared")
    doc.elements[element.id] = element
    screen = doc.screens[doc.active_screen_id]
    screen.width, screen.height = size
    for index, rect in enumerate(rects):
        iid = chr(ord("a") + index)
        screen.instances[iid] = Instance(iid, element.id, rect, Presentation(),
                                         z_order=z[index] if z else 0,
                                         locked=iid in locked, visible=iid not in hidden)
    if grouped:
        screen.groups["group"] = tuple(grouped)
        for iid in grouped:
            screen.instances[iid].group_id = "group"
    session = DocumentSession(doc)
    return session, CanvasService(session)


def screen(session):
    doc = session.document
    return doc.screens[doc.active_screen_id]


def rects(session):
    return {iid: item.rect for iid, item in screen(session).instances.items()}


def assert_rejected(session, operation, message):
    before = session.document
    state = (session.revision, session.dirty, session.can_undo, session.can_redo, session.selection)
    with pytest.raises(ValueError, match=message):
        operation()
    assert session.document == before
    assert (session.revision, session.dirty, session.can_undo, session.can_redo, session.selection) == state


def test_expansion_active_screen_order_and_validation():
    session, service = setup([Rect(0, 0, 2, 2)] * 3, grouped=("a", "c"), z=(3, -1, 3))
    assert service.expanded(["c", "b"]) == ("b", "a", "c")
    assert service.expanded(iter(["a"])) == ("a", "c")
    for ids in ([], ["a", "a"], ["missing"], "a", None, [["a"]], [1]):
        assert_rejected(session, lambda: service.move(ids, 1, 0), "IDs|ID")
    other = Screen()
    other.instances["elsewhere"] = Instance("elsewhere", next(iter(session.document.elements)), Rect(0, 0, 1, 1), Presentation())
    session.commit(lambda doc: doc.screens.update({other.id: other}))
    assert_rejected(session, lambda: service.expanded(["elsewhere"]), "active screen")


def test_group_translation_absolute_union_edits_and_one_step_history():
    session, service = setup([Rect(-4, 3, 2, 2), Rect(5, 7, 3, 4), Rect(20, 0, 1, 1)], grouped=("a", "b"))
    original = session.document
    assert service.move(["b"], 2, -5)
    assert rects(session)["a"] == Rect(-2, -2, 2, 2)
    assert rects(session)["b"] == Rect(7, 2, 3, 4)
    assert session.revision == 1 and session.undo()
    assert session.document == original and not session.dirty
    assert session.redo()
    assert service.edit(["a"], "x", -10)
    assert (rects(session)["a"].x, rects(session)["b"].x) == (-10, -1)
    assert service.edit(["a", "c"], "y", 5)
    assert (rects(session)["a"].y, rects(session)["b"].y, rects(session)["c"].y) == (5, 9, 7)
    assert_rejected(session, lambda: service.edit(["a", "c"], "width", 8), "ungrouped")
    assert service.ungroup(["b"])
    assert service.edit(["a", "b"], "width", 8)
    assert rects(session)["a"].width == rects(session)["b"].width == 8


@pytest.mark.parametrize("operation", [
    lambda s: s.move(["a"], 1, 0),
    lambda s: s.edit(["a"], "x", 3),
    lambda s: s.delete(["a"]),
    lambda s: s.group(["a", "c"]),
    lambda s: s.ungroup(["a"]),
    lambda s: s.layer(["a"], "front"),
    lambda s: s.align(["a", "c"], "left"),
    lambda s: s.distribute(["a", "c", "d"], "x"),
    lambda s: s.move_inside(["a"]),
])
def test_locked_expanded_member_rejects_entire_command(operation):
    session, service = setup([Rect(-1, 0, 2, 2), Rect(2, 2, 2, 2), Rect(10, 0, 1, 1), Rect(20, 0, 1, 1)],
                             grouped=("a", "b"), locked=("b",))
    session.select("instance", "c")
    assert_rejected(session, lambda: operation(service), "locked")


def test_validation_failure_after_candidate_mutation_keeps_redo_and_selection():
    session, service = setup([Rect(0, 0, 1, 1), Rect(32767, 0, 1, 1)])
    service.move(["a"], 2, 0)
    session.undo()
    session.select("instance", "b")
    assert_rejected(session, lambda: service.move(["a", "b"], 1, 0), "x must be")
    assert session.can_redo and session.redo()
    assert rects(session)["a"].x == 2
    revision = session.revision
    assert not service.move(["a"], 0, 0)
    assert session.revision == revision


def test_flags_can_hide_show_and_unlock_whole_locked_group():
    session, service = setup([Rect(0, 0, 1, 1)] * 2, grouped=("a", "b"), locked=("b",))
    assert service.flags(["a"], visible=False, locked=True)
    assert all(not i.visible and i.locked for i in screen(session).instances.values())
    assert service.flags(["b"], visible=True, locked=False)
    assert all(i.visible and not i.locked for i in screen(session).instances.values())
    assert_rejected(session, lambda: service.flags(["a"], locked=1), "booleans")


def test_group_no_nesting_ungroup_and_delete_keep_library_and_clear_selection():
    session, service = setup([Rect(0, 0, 1, 1)] * 3)
    assert_rejected(session, lambda: service.group(["a"]), "at least two")
    gid = service.group(["b", "a"])
    assert screen(session).groups[gid] == ("a", "b")
    assert_rejected(session, lambda: service.group(["a", "c"]), "nested")
    session.select("instance", "b")
    original = session.document
    assert service.delete(["a"])
    assert set(screen(session).instances) == {"c"} and not screen(session).groups
    assert session.document.elements == original.elements and session.selection is None
    assert session.undo() and session.document == original
    assert service.ungroup(["b"]) and not screen(session).groups
    assert all(i.group_id is None for i in screen(session).instances.values())


def test_delete_prunes_preexisting_singleton_group():
    session, service = setup([Rect(0, 0, 1, 1)] * 2, grouped=("b",))
    service.delete(["a"])
    assert screen(session).groups == {} and screen(session).instances["b"].group_id is None


@pytest.mark.parametrize("independent", [False, True])
def test_copy_new_group_ids_shared_references_and_independent_isolation(independent):
    session, service = setup([Rect(1, 2, 3, 4)] * 3, grouped=("a", "b"))
    def add_second_definition(doc):
        second = Element.text_element("C", "second")
        doc.elements[second.id] = second
        doc.screens[doc.active_screen_id].instances["c"].element_id = second.id
        doc.elements[doc.screens[doc.active_screen_id].instances["a"].element_id].glyph_settings = {"A": {"offset_x": 2}}
    session.commit(add_second_definition)
    before, revision = session.document, session.revision
    copied = service.duplicate(["c", "a"], independent)
    current = screen(session)
    assert len(copied) == 3 and len(set(copied)) == 3
    assert not set(copied) & set(before.screens[before.active_screen_id].instances)
    assert session.revision == revision + 1 and session.selection == ("instance", copied[0])
    new_gid = current.instances[copied[0]].group_id
    assert new_gid != "group" and current.groups[new_gid] == copied[:2]
    assert current.instances[copied[2]].group_id is None
    first_ref, second_ref, third_ref = [current.instances[i].element_id for i in copied]
    assert first_ref == second_ref and first_ref != third_ref
    assert len(session.document.elements) == len(before.elements) + (2 if independent else 0)
    source_ref = current.instances["a"].element_id
    assert (first_ref != source_ref) is independent
    if independent:
        session.commit(lambda doc: doc.elements[first_ref].glyph_settings["A"].update(offset_x=9))
        assert session.document.elements[source_ref].glyph_settings["A"]["offset_x"] == 2
        assert session.undo()
    assert session.undo() and session.document == before
    assert session.redo() and set(copied) <= set(screen(session).instances)


@pytest.mark.parametrize("mode,expected", [
    ("left", ((-5, 2), (-5, 8))), ("right", ((13, 2), (10, 8))),
    ("top", ((-5, 2), (10, 2))), ("bottom", ((-5, 8), (10, 8))),
    ("hcenter", ((4, 2), (3, 8))), ("vcenter", ((-5, 5), (10, 5))),
])
def test_alignment_selection_union_hand_computed(mode, expected):
    session, service = setup([Rect(-5, 2, 2, 3), Rect(10, 8, 5, 3)])
    service.align(["b", "a"], mode)
    assert tuple((r.x, r.y) for r in rects(session).values()) == expected


def test_align_group_as_one_unit_and_signed_center_rounding():
    session, service = setup([Rect(-4, 1, 2, 2), Rect(1, 3, 1, 2), Rect(9, 7, 3, 2)], grouped=("a", "b"), size=(21, 15))
    service.align(["a", "c"], "right")
    assert (rects(session)["a"].x, rects(session)["b"].x, rects(session)["c"].x) == (6, 11, 9)
    assert_rejected(session, lambda: service.align(["a"], "top"), "two units")
    service.align(["a"], "hcenter", True)
    assert (rects(session)["a"].x, rects(session)["b"].x) == (8, 13)  # (21-6)/2 = 7.5
    session, service = setup([Rect(-5, 0, 1, 1), Rect(0, 0, 2, 1)])
    service.align(["a", "b"], "hcenter")
    assert (rects(session)["a"].x, rects(session)["b"].x) == (-2, -3)  # -2 and -2.5


@pytest.mark.parametrize("axis", ["x", "y"])
def test_distribution_equal_edge_gaps_and_negative_rounding(axis):
    # Span [-10, 11), sizes 2,4,3 => gaps 6. Middle starts at -2.
    base = [Rect(-10, 0, 2, 2), Rect(-9, 0, 4, 2), Rect(8, 0, 3, 2)]
    if axis == "y":
        base = [Rect(r.y, r.x, r.height, r.width) for r in base]
    session, service = setup(base)
    service.distribute(["c", "a", "b"], axis)
    assert [getattr(r, axis) for r in rects(session).values()] == [-10, -2, 8]
    # Span [-5, 2), total sizes 6 => half-pixel gap; -2.5 rounds to -3.
    session, service = setup([Rect(-5, 0, 2, 2), Rect(-4, 0, 2, 2), Rect(0, 0, 2, 2)])
    service.distribute(["a", "b", "c"], "x")
    assert [r.x for r in rects(session).values()] == [-5, -3, 0]


def test_distribution_preserves_group_shape_and_counts_units():
    session, service = setup([Rect(0, 0, 2, 2), Rect(4, 2, 2, 2), Rect(7, 7, 2, 2), Rect(20, 0, 2, 2)], grouped=("a", "b"))
    assert_rejected(session, lambda: service.distribute(["a", "c"], "x"), "three units")
    service.distribute(["a", "c", "d"], "x")
    assert [r.x for r in rects(session).values()] == [0, 4, 12, 20]
    assert [r.y for r in rects(session).values()] == [0, 2, 7, 0]


@pytest.mark.parametrize("action,expected", [
    ("front", "acebd"), ("back", "bdace"), ("raise", "acbed"), ("lower", "badce"),
])
def test_layer_order_is_stable_and_integer_renormalized(action, expected):
    session, service = setup([Rect(0, 0, 1, 1)] * 5, z=(-3, -3, 7, 7, 40))
    before = session.document
    service.layer(["d", "b"], action)
    items = sorted(screen(session).instances.values(), key=lambda item: item.z_order)
    assert "".join(item.id for item in items) == expected
    assert [item.z_order for item in items] == list(range(5))
    assert session.undo() and session.document == before


def test_move_inside_group_union_and_oversize_atomicity():
    session, service = setup([Rect(-4, -3, 2, 2), Rect(1, 1, 2, 2), Rect(39, 28, 3, 3)], grouped=("a", "b"))
    before = session.document
    service.move_inside(["a", "c"])
    assert list(rects(session).values()) == [Rect(0, 0, 2, 2), Rect(5, 4, 2, 2), Rect(37, 27, 3, 3)]
    assert session.undo() and session.document == before
    session, service = setup([Rect(-1, 0, 2, 2), Rect(39, 0, 2, 2), Rect(-1, 0, 1, 1)], grouped=("a", "b"))
    assert_rejected(session, lambda: service.move_inside(["c", "a"]), "oversized")


def test_resize_analysis_hidden_group_expansion_and_atomic_move_undo():
    session, service = setup([Rect(-2, -1, 2, 2), Rect(3, 2, 2, 2), Rect(30, 20, 4, 4), Rect(0, 0, 1, 1)],
                             grouped=("a", "b"), hidden=("c",), locked=("d",))
    before, revision = session.document, session.revision
    analysis = service.analyze_resize(15, 10)
    assert analysis.affected == ("a", "b", "c") and analysis.oversized == ()
    assert (analysis.session_id, analysis.revision, analysis.screen_id, analysis.width, analysis.height) == (
        session.session_id, revision, before.active_screen_id, 15, 10)
    with pytest.raises(FrozenInstanceError):
        analysis.width = 3
    assert not service.resize(analysis, "cancel") and session.document == before and session.revision == revision
    assert service.resize(analysis, "move")
    assert list(rects(session).values()) == [Rect(0, 0, 2, 2), Rect(5, 3, 2, 2), Rect(11, 6, 4, 4), Rect(0, 0, 1, 1)]
    assert (screen(session).width, screen(session).height) == (15, 10)
    assert session.revision == revision + 1 and session.undo() and session.document == before
    assert session.redo() and screen(session).width == 15


def test_resize_oversized_group_and_keep_locked_coordinates():
    session, service = setup([Rect(0, 0, 2, 2), Rect(20, 0, 2, 2)], grouped=("a", "b"), hidden=("b",), locked=("b",))
    analysis = service.analyze_resize(10, 10)
    assert analysis.affected == analysis.oversized == ("a", "b")
    assert_rejected(session, lambda: service.resize(analysis, "move"), "oversized")
    before = rects(session)
    assert service.resize(analysis, "keep") and rects(session) == before
    assert screen(session).instances["b"].locked
    assert_rejected(session, lambda: service.resize(analysis, "keep"), "stale")


def test_resize_affected_locked_member_blocks_entire_group():
    session, service = setup([Rect(-2, 0, 2, 2), Rect(4, 0, 2, 2)], grouped=("a", "b"), locked=("b",))
    analysis = service.analyze_resize(10, 10)
    assert analysis.affected == ("a", "b") and not analysis.oversized
    assert_rejected(session, lambda: service.resize(analysis, "move"), "locked")
    assert service.resize(analysis, "keep")


@pytest.mark.parametrize("kind", ["revision", "session", "screen", "tampered"])
def test_resize_rejects_stale_or_tampered_analysis(kind):
    session, service = setup([Rect(0, 0, 2, 2)])
    analysis = service.analyze_resize(8, 8)
    if kind == "revision":
        service.move(["a"], 1, 0)
    elif kind == "session":
        session.replace_document(session.document)
    elif kind == "screen":
        other = Screen()
        session.commit(lambda doc: doc.screens.update({other.id: other}))
        analysis = service.analyze_resize(8, 8)
        session.commit(lambda doc: setattr(doc, "active_screen_id", other.id))
        # Isolate active-screen checking even when revision is current.
        analysis = replace(analysis, revision=session.revision)
    else:
        analysis = replace(analysis, affected=("a",))
    assert_rejected(session, lambda: service.resize(analysis, "keep"), "stale|match")


@pytest.mark.parametrize("width,height", [(0, 1), (1, 0), (16385, 1), (1, 16385), (True, 1), (1.5, 2)])
def test_resize_size_bounds(width, height):
    session, service = setup([])
    assert_rejected(session, lambda: service.analyze_resize(width, height), "screen .*integer")


def test_diagnostics_include_hidden_negative_and_oversize_without_mutation():
    session, _ = setup([Rect(-1, 0, 2, 2), Rect(0, 0, 41, 2), Rect(0, 0, 1, 1)], hidden=("b",))
    current = screen(session)
    original = deepcopy(current)
    assert [(d.instance_id, d.code) for d in screen_diagnostics(current)] == [
        ("a", "frame_outside"), ("b", "frame_outside"), ("b", "oversized")]
    assert current == original and not session.dirty


def test_compose_real_text_and_image_transparent_or_real_origins_and_hidden():
    from fontstudio.core.engine import default_font, file_hash
    from fontstudio.v3.image import fit_image, generate_image
    from fontstudio.v3.text import generate_text, layout_text

    font = default_font()
    assert font, "Real text composition needs an installed FreeType-readable font"
    text = Element.text_element("A", "text", FontSource(font, file_hash(font)))
    # Offset forces actual ink to start away from the frame origin.
    text.text_parameters = replace(text.text_parameters, offset_x=3)
    frame = Rect(-2, -1, 16, 16)
    generated = generate_text(text)
    laid_out = layout_text(text, frame, Presentation(wrap="none"), (20, 20), generated=generated)
    assert laid_out.raster_origin != (frame.x, frame.y)
    pixels = Image.new("RGBA", (2, 2), (255, 255, 255, 255))
    pixels.putpixel((0, 0), (0, 0, 0, 255))
    pixels.putpixel((1, 1), (0, 0, 0, 0))
    data = io.BytesIO()
    pixels.save(data, format="PNG")
    image = Element.image_element("image", ImageSource.from_bytes(data.getvalue()), ImageParameters(base_width=2, base_height=2))
    fitted = fit_image(generate_image(image), Rect(0, 0, 20, 20), "stretch")
    current = Screen(width=20, height=20)
    current.instances = {
        "text": Instance("text", text.id, frame, Presentation(), z_order=-1),
        "image": Instance("image", image.id, fitted.rect, Presentation(), z_order=5),
        "hidden": Instance("hidden", image.id, fitted.rect, Presentation(), visible=False),
    }
    original = deepcopy(current)
    actual = compose_screen(current, {"text": laid_out}, {"image": fitted})
    glyph = generated.glyphs["A"]
    expected = {(x, y) for y in range(10) for x in range(10)}
    text_points = {(frame.x + x, frame.y + y) for y, row in enumerate(glyph.pixels)
                   for x, bit in enumerate(row) if bit and 0 <= frame.x + x < 20 and 0 <= frame.y + y < 20}
    expected |= text_points
    assert {(x, y) for y, row in enumerate(actual) for x, bit in enumerate(row) if bit} == expected
    assert current == original and isinstance(actual, tuple) and all(isinstance(row, tuple) for row in actual)
    # A later image's dark pixels must leave text ink intact; reversing layers has no effect.
    current.instances["text"].z_order = 10
    assert compose_screen(current, {"text": laid_out}, {"image": fitted}) == actual
    current.instances["image"].visible = False
    assert {(x, y) for y, row in enumerate(compose_screen(current, {"text": laid_out}, {}))
            for x, bit in enumerate(row) if bit} == text_points


def test_composition_budget_missing_layout_and_empty_screen():
    assert compose_screen(Screen(width=2, height=2), {}, {}) == ((0, 0), (0, 0))
    with pytest.raises(ValueError, match="area budget"):
        compose_screen(Screen(width=2049, height=2048), {}, {})
    session, _ = setup([Rect(0, 0, 1, 1)])
    with pytest.raises(ValueError, match="missing layout"):
        compose_screen(screen(session), {}, {})


def test_mixed_group_independent_copy_preserves_image_bytes_and_pixel_overrides():
    from fontstudio.v3.model import PixelOverride

    session, service = setup([Rect(0, 0, 2, 2), Rect(4, 0, 2, 2)])
    data = io.BytesIO()
    Image.new("RGB", (2, 2), "black").save(data, format="PNG")
    image = Element.image_element("image", ImageSource.from_bytes(data.getvalue()),
                                  ImageParameters(base_width=2, base_height=2))
    image.image_override = PixelOverride(((1, 0), (0, 1)), 2, 2, "0" * 64)
    def change(doc):
        doc.elements[image.id] = image
        doc.screens[doc.active_screen_id].instances["b"].element_id = image.id
    session.commit(change)
    service.group(["a", "b"])
    before = session.document
    copied = service.duplicate(["a"], True)
    copied_ref = screen(session).instances[copied[1]].element_id
    copied_image = session.document.elements[copied_ref]
    assert copied_image == replace(image, id=copied_ref, name="image 副本")
    assert copied_image.source.original_bytes == data.getvalue()
    assert copied_image.image_override == image.image_override
    assert session.undo() and session.document == before
    assert service.delete(["a"])
    assert not screen(session).instances and session.document.elements == before.elements
    assert session.undo() and session.document == before


def test_single_oversize_resize_and_stale_cancel_are_explicit():
    session, service = setup([Rect(-1, 0, 11, 2)])
    analysis = service.analyze_resize(10, 10)
    assert analysis.affected == analysis.oversized == ("a",)
    assert_rejected(session, lambda: service.resize(analysis, "move"), "oversized")
    assert service.resize(analysis, "keep")
    assert rects(session)["a"] == Rect(-1, 0, 11, 2)
    assert_rejected(session, lambda: service.resize(analysis, "cancel"), "stale")


def test_distribution_allows_negative_edge_gaps_without_resizing():
    session, service = setup([Rect(0, 0, 10, 2), Rect(1, 0, 10, 2), Rect(4, 0, 10, 2)])
    service.distribute(["a", "b", "c"], "x")
    # Span 14 minus total width 30 => gaps -8; starts 0,2,4.
    assert list(rects(session).values()) == [Rect(0, 0, 10, 2), Rect(2, 0, 10, 2), Rect(4, 0, 10, 2)]


@pytest.mark.parametrize("field,rect,value", [
    ("width", Rect(0, 0, 12, 2048), 4096),
    ("height", Rect(0, 0, 2048, 12), 4096),
])
def test_image_batch_size_preflight_rejects_whole_transaction(field, rect, value):
    data = io.BytesIO()
    Image.new("RGBA", (2, 2), (0, 0, 0, 255)).save(data, "PNG")
    element = Element.image_element("image", ImageSource.from_bytes(data.getvalue()), ImageParameters(2, 2))
    session = DocumentSession()
    a = session.create(element, Rect(0, 0, 2, 2))
    b = session.place(element.id, rect)
    service = CanvasService(session)
    session.select("instance", a)
    # The first candidate is renderable; the second must reject the whole batch.
    assert_rejected(session, lambda: service.edit([a, b], field, value), "processing budget")
    assert service.edit([a, b], field, 8)
    assert all(getattr(item.rect, field) == 8 for item in screen(session).instances.values())
