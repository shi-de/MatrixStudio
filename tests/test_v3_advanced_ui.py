"""Stage 05 real Qt events: pixel authority, inheritance, trials and history."""
import os
import math
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox, QScrollArea
from PySide6.QtTest import QTest
from fontstudio.core.engine import default_font
from fontstudio.v3 import DocumentSession, Element, FontSource, Rect
from fontstudio.v3.model import digest, effective_parameters
from fontstudio.v3.text import generate_text
from fontstudio.ui.v3_workbench import MemoryWorkbench


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    path = default_font()
    if not path:
        pytest.skip("Real FreeType font required")
    session = DocumentSession()
    element = Element.text_element("ABBA ", "ABBA", FontSource(path, digest(Path(path).read_bytes())))
    session.create(element, Rect(0, 0, 80, 16))
    session.place(element.id, Rect(0, 20, 32, 32))
    w = MemoryWorkbench(session, config_dir=tmp_path / "settings")
    w.resize(1024, 700)
    w.show()
    app.processEvents()
    w.edit_advanced()
    app.processEvents()
    yield w
    w.advanced.cancel()
    w.cancel_draft()
    w.session.mark_saved(w.session.document)
    w.close()
    app.processEvents()


def click(widget, app):
    ancestor = widget.parentWidget()
    while ancestor is not None:
        if isinstance(ancestor, QScrollArea):
            ancestor.ensureWidgetVisible(widget)
        ancestor = ancestor.parentWidget()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=QPoint(8, widget.height() // 2) if isinstance(widget, QCheckBox) else widget.rect().center())
    app.processEvents()


def answer(app, text):
    seen = []
    def accept():
        box = app.activeModalWidget()
        assert isinstance(box, QMessageBox)
        button = next(b for b in box.buttons() if b.text() == text)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        seen.append(text)
    QTimer.singleShot(0, accept)
    return seen


def point(canvas, x, y):
    _, _, scale, left, top = canvas.geometry_values()
    return QPoint(math.floor(left + (x + .5) * scale), math.floor(top + (y + .5) * scale))


def pixels(canvas):
    return tuple(tuple(row) for row in canvas.pixels)

def test_advanced_window_reopen_and_close_respects_draft_decisions(window, app):
    a = window.advanced
    dialog = window.advanced_window
    assert dialog.isVisible() and dialog.isAncestorOf(a)
    original = window.session.document
    a.scope.setCurrentIndex(1)
    a.controls["spacing"].spin.setValue(3)
    assert a.changed and window.session.document == original
    seen = answer(app, "继续编辑")
    dialog.close()
    assert seen and dialog.isVisible() and a.changed
    seen = answer(app, "放弃")
    dialog.close()
    assert seen and not dialog.isVisible() and not a.active
    assert window.session.document == original
    window.edit_advanced()
    assert dialog.isVisible() and a.active
    a.scope.setCurrentIndex(1)
    a.controls["spacing"].spin.setValue(4)
    seen = answer(app, "应用")
    dialog.close()
    assert seen and not dialog.isVisible() and not a.active
    assert window.session.document != original
    assert window.session.document.elements[next(iter(original.elements))].text_parameters.spacing == 4


def test_real_parameter_inheritance_slider_trial_and_apply(window, app):
    a = window.advanced
    eid = a.edit.original.id
    original = window.session.document
    assert "影响 2 次放置" in a.scope_note.text()
    control = a.controls["smoothing"]
    assert control.inherit.isChecked() and not control.spin.isEnabled()
    click(control.inherit, app)
    control.slider.setValue(7)
    assert control.spin.value() == .35
    control.spin.setValue(.55)
    assert control.slider.value() == 11
    assert effective_parameters(a.edit.candidate, "A").smoothing == .55
    assert not a.canvas.allowed and a.pixel_draft is None
    assert window.session.document == original
    QTest.qWait(130)
    assert "试算" in a.note.text() and a.canvas.allowed and a.pixel_draft is not None
    assert a.original.pixels and a.canvas.pixels
    click(a.apply_button, app)
    updated = window.session.document.elements[eid]
    assert effective_parameters(updated, "A").smoothing == .55
    assert effective_parameters(updated, "B").smoothing == 0
    assert not window.advanced_window.isVisible() and not a.active
    window.edit_advanced()
    assert a.canvas.allowed
    click(a.restore, app)
    assert "A" not in a.edit.candidate.glyph_settings
    click(a.apply_button, app)
    assert "A" not in window.session.document.elements[eid].glyph_settings
    assert not window.advanced_window.isVisible() and not a.active
    window.edit_advanced()
    a.scope.setCurrentIndex(1)
    a.controls["spacing"].spin.setValue(32767)
    assert a.controls["spacing"].slider.value() == 32767
    a.controls["offset_x"].spin.setValue(-32768)
    assert a.controls["offset_x"].slider.value() == -32768
    a.cancel()
    assert window.session.document.elements[eid].text_parameters.spacing == 0


def test_drag_stroke_erase_escape_local_and_document_history(window, app):
    a = window.advanced
    canvas = a.canvas
    eid = a.edit.original.id
    before = window.session.document
    revision = window.session.revision
    initial = pixels(canvas)
    click(a.transforms["clear"], app)
    assert not any(any(row) for row in canvas.pixels)
    a.pixel_history(False)
    assert pixels(canvas) == initial
    # A complete drag is exactly one local command, interpolating crossed cells.
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=point(canvas, 0, 0))
    QTest.mouseMove(canvas, point(canvas, 5, 0))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=point(canvas, 5, 0))
    assert all(canvas.pixels[0][x] == 1 for x in range(6))
    drawn = pixels(canvas)
    QTest.keyClick(canvas, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert pixels(canvas) == initial and window.session.revision == revision
    QTest.keyClick(canvas, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert pixels(canvas) == drawn
    QTest.mousePress(canvas, Qt.MouseButton.RightButton, pos=point(canvas, 1, 0))
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    QTest.mouseRelease(canvas, Qt.MouseButton.RightButton, pos=point(canvas, 1, 0))
    assert pixels(canvas) == drawn
    QTest.mouseClick(canvas, Qt.MouseButton.RightButton, pos=point(canvas, 1, 0))
    assert canvas.pixels[0][1] == 0
    committed_pixels = pixels(canvas)
    assert window.session.document == before
    click(a.apply_button, app)
    current = window.session.document.elements[eid]
    assert current.glyph_overrides["A"].pixels == committed_pixels
    result = generate_text(current)
    assert result.glyphs["A"].pixels == current.glyph_overrides["A"].pixels
    assert "B" not in current.glyph_overrides
    assert window.session.revision == revision + 1
    a.cancel()
    window.undo_document()
    assert window.session.document == before
    window.redo_document()
    assert window.session.document.elements[eid].glyph_overrides == current.glyph_overrides


@pytest.mark.parametrize("operation", ["invert", "mirror_x", "mirror_y", "rotate", "left", "right", "up", "down", "clear"])
def test_each_pixel_transform_and_local_undo(window, app, operation):
    a = window.advanced
    height, width = len(a.canvas.pixels), len(a.canvas.pixels[0])
    matrix = [[0] * width for _ in range(height)]
    matrix[2][3] = matrix[4][7] = 1
    a.canvas.set_pixels(matrix, 14)
    a.pixels_changed(matrix)
    before = pixels(a.canvas)
    click(a.transforms[operation], app)
    if operation == "invert":
        expected = tuple(tuple(1-b for b in row) for row in before)
    elif operation == "clear":
        expected = tuple(tuple(0 for _ in row) for row in before)
    elif operation == "mirror_x":
        expected = tuple(row[::-1] for row in before)
    elif operation == "mirror_y":
        expected = before[::-1]
    elif operation == "rotate":
        expected = tuple(row[::-1] for row in before[::-1])
    else:
        dx = {"left": -1, "right": 1}.get(operation, 0)
        dy = {"up": -1, "down": 1}.get(operation, 0)
        expected = tuple(tuple(before[y-dy][x-dx] if 0 <= y-dy < height and 0 <= x-dx < width else 0
                               for x in range(width)) for y in range(height))
    assert pixels(a.canvas) == expected
    click(a.undo, app)
    assert pixels(a.canvas) == before
    click(a.redo, app)
    assert pixels(a.canvas) == expected
    assert not window.session.document.elements[a.edit.original.id].glyph_overrides


def test_selection_transform_zoom_grid_baseline_and_position(window, app):
    a = window.advanced
    for index in range(a.zoom.count()):
        a.zoom.setCurrentIndex(index)
        app.processEvents()
        assert a.canvas.pixel_at(point(a.canvas, 0, 0)) == (0, 0)
        assert a.canvas.pixel_at(point(a.canvas, 15, 15)) == (15, 15)
    a.zoom.setCurrentIndex(0)
    click(a.grid, app)
    click(a.baseline, app)
    assert not a.canvas.grid and not a.canvas.show_baseline
    initial = pixels(a.canvas)
    a.mode.setCurrentIndex(2)
    QTest.mousePress(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 0, 0))
    QTest.mouseMove(a.canvas, point(a.canvas, 2, 2))
    QTest.mouseRelease(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 2, 2))
    assert a.canvas.selection == (0, 0, 2, 2)
    click(a.transforms["invert"], app)
    assert a.canvas.pixels[0][0] == 1-initial[0][0]
    assert a.canvas.pixels[4][4] == initial[4][4]
    a.pixel_history(False)
    a.mode.setCurrentIndex(3)
    QTest.mousePress(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 2, 2))
    QTest.mouseRelease(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 5, 4))
    assert effective_parameters(a.edit.candidate, "A").offset_x == 3
    assert effective_parameters(a.edit.candidate, "A").offset_y == 2
    assert a.pixel_draft is not None and a.canvas.allowed


def test_conflict_cancel_keep_and_delete_undo(window, app):
    a = window.advanced
    eid = a.edit.original.id
    click(a.transforms["invert"], app)
    click(a.apply_button, app)
    original = window.session.document
    assert not window.advanced_window.isVisible() and not a.active
    window.edit_advanced()
    control = a.controls["threshold"]
    click(control.inherit, app)
    control.spin.setValue(90)
    seen = answer(app, "取消")
    assert not a.apply()
    assert seen == ["取消"] and window.session.document == original
    seen = answer(app, "保留像素并确认")
    assert a.apply() and seen == ["保留像素并确认"]
    current = window.session.document.elements[eid]
    assert current.glyph_overrides["A"].pixels == original.elements[eid].glyph_overrides["A"].pixels
    assert current.glyph_overrides["A"].signature != original.elements[eid].glyph_overrides["A"].signature
    a.cancel()
    window.edit_selected_text()
    window.draft_text.setPlainText("BB")
    before = window.session.document
    seen = answer(app, "取消")
    assert not window.apply_draft() and seen == ["取消"]
    assert window.session.document == before
    seen = answer(app, "确认清理")
    assert window.apply_draft() and seen == ["确认清理"]
    assert not window.session.document.elements[eid].glyph_overrides
    window.undo_document()
    assert window.session.document == before


def test_fixed_target_and_global_undo_decision(window, app):
    a = window.advanced
    eid = a.edit.original.id
    click(a.transforms["invert"], app)
    before = window.session.document
    revision = window.session.revision
    instance = next(iter(window._screen().instances))
    window._select("instance", instance)
    assert a.edit.original.id == eid and a.changed
    a.character.setCurrentIndex(1)
    assert a.character.currentData() == "A"
    seen = answer(app, "继续编辑")
    window.undo_document()
    assert seen == ["继续编辑"] and window.session.document == before
    seen = answer(app, "应用")
    window.undo_document()
    assert seen == ["应用"]
    assert window.session.document == before and window.session.revision == revision + 2
    assert not a.active


def test_pending_trial_cancel_no_late_retarget(window, app):
    a = window.advanced
    before = window.session.document
    a.scope.setCurrentIndex(1)
    a.controls["weight"].spin.setValue(50)
    assert a.timer.isActive() and not a.canvas.allowed
    a.cancel()
    QTest.qWait(150)
    assert not a.active and not a.canvas.allowed
    assert window.session.document == before

def test_parameter_local_history_does_not_touch_document(window, app):
    a = window.advanced
    before = window.session.document
    a.scope.setCurrentIndex(1)
    a.controls["weight"].spin.setValue(30)
    a.controls["weight"].spin.setValue(60)
    click(a.undo, app)
    assert a.edit.candidate.text_parameters.weight == 30
    click(a.undo, app)
    assert a.edit.candidate.text_parameters.weight == 0
    click(a.redo, app)
    assert a.edit.candidate.text_parameters.weight == 30
    click(a.reset_effects, app)
    assert a.edit.candidate.text_parameters.weight == 0
    assert window.session.document == before


def test_regenerate_preserves_unapplied_pixels(window, app):
    a = window.advanced
    click(a.transforms["invert"], app)
    drafted = pixels(a.canvas)
    click(a.regenerate, app)
    assert pixels(a.canvas) == drafted and a.pixel_draft.changed
    assert "先应用或取消" in a.note.text()


def test_pixel_stale_source_blocks_pointer_before_display_change(window, app, tmp_path):
    a = window.advanced
    eid = a.edit.original.id
    source = a.edit.original.source
    font = tmp_path / Path(source.path).name
    font.write_bytes(Path(source.path).read_bytes())
    a.cancel()
    window.session.commit(lambda doc: setattr(doc.elements[eid], "source", replace(source, path=str(font))))
    a.open(eid)
    initial = pixels(a.canvas)
    before = window.session.document
    font.write_bytes(font.read_bytes() + b"changed")
    QTest.mouseClick(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 0, 0))
    assert pixels(a.canvas) == initial and not a.canvas.allowed
    assert window.session.document == before
    assert "changed" in a.note.text()


def test_stale_a_does_not_block_valid_b_editor(window, app):
    from fontstudio.v3.model import PixelOverride, override_signature
    from fontstudio.v3.text import RENDERER_VERSION
    a = window.advanced
    eid = a.edit.original.id
    element = a.edit.original
    generated = generate_text(element)
    layer = PixelOverride(generated.glyphs["A"].pixels, 16, 16, override_signature(element, RENDERER_VERSION, "A"))
    a.cancel()
    def make_stale(doc):
        doc.elements[eid].glyph_overrides["A"] = layer
        doc.elements[eid].glyph_settings["A"] = {"weight": 20}
    window.session.commit(make_stale)
    a.open(eid)
    assert a.pixel_draft is None and not a.canvas.allowed
    a.character.setCurrentIndex(a.character.findData("B"))
    assert a.canvas.allowed and a.pixel_draft.character == "B"
    click(a.transforms["invert"], app)
    assert a.apply()
    current = window.session.document.elements[eid]
    assert current.glyph_overrides["A"] == layer
    assert "B" in current.glyph_overrides
    with pytest.raises(ValueError, match="stale_override"):
        generate_text(current)


def test_default_change_only_conflicts_effectively_affected_glyph(window, app):
    a = window.advanced
    eid = a.edit.original.id
    # Explicit B threshold stays independent of default changes.
    a.character.setCurrentIndex(a.character.findData("B"))
    click(a.controls["threshold"].inherit, app)
    a.controls["threshold"].spin.setValue(120)
    assert a.apply()
    click(a.transforms["invert"], app)
    assert a.apply()
    b = window.session.document.elements[eid].glyph_overrides["B"]
    a.character.setCurrentIndex(a.character.findData("A"))
    click(a.transforms["invert"], app)
    assert a.apply()
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    conflicts = a.edit.conflicts()
    assert [c.character for c in conflicts] == ["A"]
    seen = answer(app, "仅此字重新生成")
    assert a.apply() and seen == ["仅此字重新生成"]
    current = window.session.document.elements[eid]
    assert "A" not in current.glyph_overrides and current.glyph_overrides["B"] == b


def test_dimension_change_dialog_never_offers_keep(window, app):
    a = window.advanced
    click(a.transforms["invert"], app)
    assert a.apply()
    before = window.session.document
    a.scope.setCurrentIndex(1)
    a.controls["width"].spin.setValue(17)
    seen = []
    def cancel():
        box = app.activeModalWidget()
        seen.extend(b.text() for b in box.buttons())
        next(b for b in box.buttons() if b.text() == "取消").click()
    QTimer.singleShot(0, cancel)
    assert not a.apply()
    assert "保留像素并确认" not in seen
    assert window.session.document == before


@pytest.mark.parametrize("operation", ["rect", "fit", "place"])
@pytest.mark.parametrize("decision", ["应用", "放弃", "继续编辑"])
def test_layout_commands_resolve_pixel_draft(window, app, operation, decision):
    a = window.advanced
    eid = a.edit.original.id
    click(a.transforms["invert"], app)
    drafted = a.pixel_draft.pixels
    before = window.session.document
    revision = window.session.revision
    iid = window.session.selection[1]
    seen = answer(app, decision)
    if operation == "rect":
        field = window.rect_fields["width"]
        field.setFocus()
        field.selectAll()
        QTest.keyClicks(field, "24")
        QTest.keyClick(field, Qt.Key.Key_Return)
        app.processEvents()
    elif operation == "fit":
        click(window.fit_height_button, app)
    else:
        click(window.place_button, app)
    assert seen == [decision]
    if decision == "继续编辑":
        assert window.session.document == before and window.session.revision == revision
        assert a.pending_pixels and a.pixel_draft.pixels == drafted
        assert a.apply()
    else:
        assert not a.active
        expected = 2 if decision == "应用" else 1
        assert window.session.revision == revision + expected
        current = window.session.document
        if decision == "应用":
            assert current.elements[eid].glyph_overrides["A"].pixels == drafted
        else:
            assert not current.elements[eid].glyph_overrides
        if operation == "rect":
            assert current.screens[current.active_screen_id].instances[iid].rect.width == 24
        elif operation == "fit":
            assert current.screens[current.active_screen_id].instances[iid].rect.height == 48
        else:
            assert len(current.screens[current.active_screen_id].instances) == 3


def test_active_native_stroke_survives_character_regeneration_and_parameter_events(window, app):
    a = window.advanced
    before = window.session.document
    QTest.mousePress(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 0, 0))
    QTest.mouseMove(a.canvas, point(a.canvas, 4, 0))
    pending = pixels(a.canvas)
    assert a.canvas._drawing and a.changed and a.pending_pixels
    a.character.setCurrentIndex(1)
    assert a.character.currentData() == "A" and pixels(a.canvas) == pending
    a.regenerate_formal()
    assert a.canvas._drawing and pixels(a.canvas) == pending
    a.scope.setCurrentIndex(1)
    a.controls["weight"].spin.setValue(20)
    assert a.edit.candidate.text_parameters.weight == 0 and pixels(a.canvas) == pending
    assert window.session.document == before
    assert a.apply()
    eid = a.edit.original.id
    assert window.session.document.elements[eid].glyph_overrides["A"].pixels == pending
    assert not a.canvas._drawing


def test_active_stroke_global_history_can_continue_or_apply(window, app):
    a = window.advanced
    before = window.session.document
    QTest.mousePress(a.canvas, Qt.MouseButton.LeftButton, pos=point(a.canvas, 0, 0))
    assert a.changed
    seen = answer(app, "继续编辑")
    window.undo_document()
    assert seen == ["继续编辑"] and a.canvas._drawing and a.changed
    assert window.session.document == before
    seen = answer(app, "应用")
    window.undo_document()
    assert seen == ["应用"] and window.session.document == before
    assert not a.active


def test_text_pixel_toolbar_shares_image_tools_but_keeps_glyph_position(window):
    a = window.advanced
    panel = a.tool_panel
    assert {"brush", "eraser", "select", "pan", "line", "rectangle", "fill", "position"} == set(panel.buttons)
    assert all(not button.icon().isNull() and button.toolTip() for button in panel.buttons.values())
    assert a.editor_body.sidebar.tabText(0) == "参数调节"
    assert a.editor_body.sidebar.tabText(1) == "像素工具"
    from fontstudio.ui.v3_pixel_tools import TOOLS
    assert {name for _, name, _ in TOOLS} == {"brush", "eraser", "select", "pan", "line", "rectangle", "fill"}


def test_continuous_slider_trials_refresh_before_release(window, app):
    a = window.advanced
    a.scope.setCurrentIndex(1)
    saw_trial = False
    before = window.session.document
    for value in range(10, 60, 5):
        a.controls["weight"].slider.setValue(value)
        # Invalidation is synchronous. After qWait a coalesced trial may already
        # have finished, so its editable result must not be mistaken for stale pixels.
        assert a.pixel_draft is None and not a.canvas.allowed
        QTest.qWait(35)
        saw_trial = saw_trial or "试算 ·" in a.note.text()
    assert saw_trial
    deadline = time.monotonic() + 3
    while a.pixel_draft is None and time.monotonic() < deadline:
        QTest.qWait(10)
    assert a.pixel_draft is not None and a.canvas.allowed
    assert a.pixel_draft._candidate == a.edit.candidate
    assert window.session.document == before


def test_text_undo_cancels_only_current_unfinished_stroke(window):
    a = window.advanced
    before = pixels(a.canvas)
    first = [list(row) for row in before]
    first[0][0] = 1 - first[0][0]
    a.canvas.set_pixels(first, a.canvas.baseline)
    a.pixels_changed(first)
    assert a.pixel_draft.changed
    a.canvas._before = [list(row) for row in first]
    a.canvas.pixels[0][1] = 1 - first[0][1]
    a.canvas._drawing = True
    a.pixel_history(False)
    assert not a.canvas._drawing and pixels(a.canvas) == tuple(tuple(row) for row in first)
    assert a.pixel_draft.changed
    a.pixel_history(False)
    assert pixels(a.canvas) == before

def test_text_parameter_pixel_interleave_and_single_undo(window, app):
    a = window.advanced
    before, revision = window.session.document, window.session.revision
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    QTest.qWait(130)  # No extra activation click after a successful trial.
    assert a.canvas.allowed and a.pixel_draft is not None
    matrix = deepcopy(a.canvas.pixels)
    matrix[0][0] = 1 - matrix[0][0]
    bit = matrix[0][0]
    a.canvas.set_pixels(matrix); a.pixels_changed(matrix)
    a.controls["threshold"].spin.setValue(240)
    assert a.canvas.pixels[0][0] == bit and a.canvas.allowed
    a.controls["threshold"].spin.setValue(90)
    assert a.canvas.pixels[0][0] == bit
    assert window.session.document == before
    assert a.apply(), a.note.text()
    assert window.session.revision == revision + 1
    eid = a.edit.original.id
    assert window.session.document.elements[eid].text_parameters.threshold == 90
    assert generate_text(window.session.document.elements[eid]).glyphs["A"].pixels[0][0] == bit
    a.cancel(); window.undo_document()
    assert window.session.document == before


def test_auto_edit_rebase_rejects_resize_and_keeps_history(window, app):
    a = window.advanced
    before = window.session.document
    assert a.canvas.allowed and a.pixel_draft is not None
    assert not hasattr(a, "edit_candidate_pixels")
    assert not hasattr(a, "paint_selector")
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    QTest.qWait(130)
    assert a.canvas.allowed
    original = pixels(a.canvas)
    matrix = deepcopy(a.canvas.pixels)
    matrix[0][0] = 1 - matrix[0][0]
    a.canvas.set_pixels(matrix); a.pixels_changed(matrix)
    drafted = pixels(a.canvas)
    a.controls["width"].spin.setValue(17)
    assert a.edit.candidate.text_parameters.width == 16
    assert pixels(a.canvas) == drafted and a.canvas.allowed
    assert "手工像素保留" in a.note.text()
    a.controls["threshold"].spin.setValue(240)
    QTest.qWait(150)  # No late timer may discard a stroke.
    assert a.canvas.pixels[0][0] == matrix[0][0]
    a.controls["threshold"].spin.setValue(90)
    a.pixel_history(False)
    assert pixels(a.canvas) == original
    a.pixel_history(True)
    assert pixels(a.canvas) == drafted
    a.cancel()
    assert window.session.document == before

def test_auto_trial_failure_keeps_candidate_and_disables_drawing(window, app, monkeypatch):
    a = window.advanced
    before = window.session.document
    preview = a.edit.preview
    monkeypatch.setattr(a.edit, "preview", lambda: (_ for _ in ()).throw(ValueError("generation unavailable")))
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    QTest.qWait(130)
    assert not a.canvas.allowed and a.pixel_draft is None
    assert "失败" in a.note.text()
    assert a.changed and window.session.document == before
    monkeypatch.setattr(a.edit, "preview", preview)
    a.controls["threshold"].spin.setValue(128)
    QTest.qWait(130)
    assert a.canvas.allowed and a.pixel_draft is not None


def test_legacy_override_not_silently_discarded_by_auto_trial(window, app):
    a = window.advanced
    eid = a.edit.original.id
    a.transform("invert"); assert a.apply()
    a.cancel()
    def legacy(doc):
        old = doc.elements[eid].glyph_overrides["A"]
        doc.elements[eid].glyph_overrides["A"] = replace(old, base_pixels=None)
    window.session.commit(legacy)
    before = window.session.document
    a.open(eid)
    expected = before.elements[eid].glyph_overrides["A"].pixels
    assert pixels(a.canvas) == expected and a.canvas.allowed
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    QTest.qWait(130)
    assert not a.canvas.allowed and a.pixel_draft is None
    assert "缺少基准" in a.note.text()
    a.cancel()
    assert window.session.document == before


def test_legacy_same_signature_restore_preserves_entire_manual_layer(window):
    a = window.advanced
    eid = a.edit.original.id
    a.transform("invert"); assert a.apply()
    a.cancel()
    def legacy(doc):
        old = doc.elements[eid].glyph_overrides["A"]
        doc.elements[eid].glyph_overrides["A"] = replace(old, base_pixels=None)
    window.session.commit(legacy)
    a.open(eid)
    matrix = deepcopy(a.canvas.pixels)
    matrix[0][0] = 1 - matrix[0][0]
    a.canvas.set_pixels(matrix); a.pixels_changed(matrix)
    a.restore_inheritance()
    assert a.canvas.pixels == matrix and a.canvas.allowed
    assert a.apply()
    assert window.session.document.elements[eid].glyph_overrides["A"].pixels == tuple(map(tuple, matrix))


def test_switch_character_after_pixel_undo_targets_new_character(window, app):
    a = window.advanced
    eid = a.edit.original.id
    a.scope.setCurrentIndex(1)
    a.controls["threshold"].spin.setValue(90)
    QTest.qWait(130)
    a.transform("invert"); a.pixel_history(False)
    assert not a.pending_pixels
    a.character.setCurrentIndex(a.character.findData("B"))
    QTest.qWait(130)
    assert a.pixel_draft.character == "B" and a.canvas.allowed
    a.transform("invert")
    expected = pixels(a.canvas)
    assert a.apply(), a.note.text()
    current = window.session.document.elements[eid]
    assert set(current.glyph_overrides) == {"B"}
    assert current.glyph_overrides["B"].pixels == expected
