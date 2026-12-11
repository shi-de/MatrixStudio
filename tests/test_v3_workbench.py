"""Offscreen Qt events exercise the real stage 04 text service and document history."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QRect, QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox, QPushButton, QScrollArea

from fontstudio.core.engine import default_font
from fontstudio.v3 import DocumentSession, Element, FontSource, Rect
from fontstudio.v3.model import PixelOverride, digest, override_signature
from fontstudio.v3.text import RENDERER_VERSION
import subprocess
import sys
from fontstudio.ui.v3_workbench import MemoryWorkbench, MemoryCanvas, fit_window_to_screen


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def font_source():
    font = default_font()
    if not font:
        pytest.skip("No real default font is installed")
    return FontSource(font, digest(Path(font).read_bytes()))


@pytest.fixture
def window(app, tmp_path):
    w = MemoryWorkbench(config_dir=tmp_path / "settings")
    w.resize(1024, 700)
    w.show()
    app.processEvents()
    yield w
    w.advanced.cancel()
    w.cancel_draft()
    w.session.mark_saved(w.session.document)
    w.close()
    app.processEvents()


def inspect(window, app):
    app.processEvents()
    return " ".join(item.text() for item in window.right.findChildren(QLabel) if item.isVisible())


def click(widget, app):
    ancestor = widget.parentWidget()
    while ancestor is not None:
        if isinstance(ancestor, QScrollArea):
            ancestor.ensureWidgetVisible(widget)
        ancestor = ancestor.parentWidget()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    app.processEvents()


def input_text(widget, text, app):
    widget.setFocus()
    QTest.keyClick(widget, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClicks(widget, text)
    app.processEvents()


def commit_number(widget, value, app):
    input_text(widget, str(value), app)
    QTest.keyClick(widget, Qt.Key.Key_Return)
    app.processEvents()


def select_item(list_widget, index, app):
    item = list_widget.item(index)
    list_widget.scrollToItem(item)
    QTest.mouseClick(list_widget.viewport(), Qt.MouseButton.LeftButton,
                     pos=list_widget.visualItemRect(item).center())
    app.processEvents()


def begin_creation(window, app, font_source, text="ABCD"):
    click(window.new_text_button, app)
    window._new_source = font_source
    input_text(window.draft_text, text, app)
    assert window.draft_preview.pixels


def create(window, app, font_source, text="ABCD", library_only=False):
    begin_creation(window, app, font_source, text)
    click(window.create_actions[1 if library_only else 0], app)
    assert not window._creating, window.issue.text()
    return next(reversed(window.session.document.elements))


def screen(window):
    doc = window.session.document
    return doc.screens[doc.active_screen_id]


def answer_dialog(app, text, check=None):
    """Click the actual modal button in its nested Qt event loop."""
    seen = []

    def answer():
        box = app.activeModalWidget()
        if not isinstance(box, QMessageBox):
            seen.append("missing dialog")
            return
        if check:
            seen.append(check())
        buttons = [button for button in box.buttons() if button.text() == text]
        if not buttons:
            seen.append("missing button")
            box.reject()
            return
        QTest.mouseClick(buttons[0], Qt.MouseButton.LeftButton)
        seen.append(text)

    QTimer.singleShot(0, answer)
    return seen


def test_empty_workbench_has_no_review_pixels(window, app):
    assert not window.scenario_picker.isVisible()
    assert window.library.count() == window.layers.count() == 0
    assert isinstance(window.canvas, MemoryCanvas)
    assert not window.canvas.layouts and not window.draft_preview.pixels
    assert not window.session.dirty
    assert window.draft_text.toPlainText() == ""
    assert "阶段 02" not in window.log.text()
    assert [b.accessibleName() for b in window.navigation.buttons] == ["OLED 布局", "字节 / 导出", "动画预览"]
    assert window.tabs.currentIndex() == 0
    assert "空白临时工程" in inspect(window, app)
    assert window.create_menu.actions()[0].text() == "文本元素"
    assert window.create_menu.actions()[1].text() == "图片元素"
    assert window.create_menu.actions()[1].isEnabled()
    window.tabs.setCurrentIndex(2)
    assert window.session.workspace == "bytes"
    assert window.output_panel.check_button.isEnabled()
    assert not window.output_panel.copy.isEnabled()
    assert not window.output_panel.export.isEnabled()


def test_sidebar_navigation_keeps_draft_selection_view_and_last_click(window, app, font_source):
    assert window._active_page == 0 and window.tabs.currentIndex() == 0
    window.new_text()
    window._new_source = font_source
    input_text(window.draft_text, "AB", app)
    before = window.session.document
    window.canvas.zoom = 7
    window.navigate(1)
    assert window.transition.direction == 1
    window.navigate(0)
    assert window.transition.direction == -1
    window.navigate(2)
    window.navigate(1)
    assert window._active_page == 1 and window.tabs.currentIndex() == 2
    assert window.navigation.buttons[1].isChecked()
    assert window.session.document == before and window._create_text == "AB"
    assert window.canvas.zoom == 7
    window.navigation.set_expanded(False)
    assert window.navigation.buttons[1].accessibleName() == "字节 / 导出"
    assert window.navigation.buttons[1].toolTip() == "字节 / 导出"
    window.show_pending_editor()
    assert window.tabs.currentIndex() == 1 and window._create_text == "AB"
    window.animation_action.setChecked(False)
    window.navigate(2)
    assert not window.transition.isVisible() and window._active_page == 2
    window.cancel_draft()


def test_preview_about_action_and_native_frame_fit(window, app):
    available = QRect(20, 30, 1080, 640)
    fit_window_to_screen(window, available, 1024, 700)
    assert available.contains(window.frameGeometry())
    assert window.width() >= 850 and window.height() >= 520
    assert window.tabs.count() == 4
    action = next(action for action in window.menuBar().actions() if action.text() == "关于 MatrixStudio…")
    action.trigger()
    app.processEvents()
    dialog = window._about_dialog
    assert dialog.isVisible() and dialog.release_mode
    assert not hasattr(dialog, "automatic_toggle")
    assert dialog.github_button.isVisible() and dialog.issues_button.isVisible()
    dialog.close()


def test_preview_frame_fit_rejects_too_small_desktop(window):
    with pytest.raises(ValueError, match="850×560"):
        fit_window_to_screen(window, QRect(0, 0, 849, 600), 1024, 700)


def test_default_gui_entry_opens_current_workbench(app, monkeypatch):
    import sys
    from fontstudio import __main__ as entry
    from fontstudio.ui import v3_workbench

    calls = []
    monkeypatch.setattr(v3_workbench, "main", lambda argv: calls.append(argv) or 0)
    monkeypatch.setattr(sys, "argv", ["fontstudio"])
    assert entry.main() == 0
    assert calls == [[]]
    monkeypatch.setattr(sys, "argv", ["fontstudio", "example.fontproj"])
    assert entry.main() == 0
    assert calls[-1] == ["--project", "example.fontproj"]


def test_create_library_edit_cancel_undo_and_filter(window, app, font_source):
    element_id = create(window, app, font_source, library_only=True)
    assert not screen(window).instances
    assert window.library.item(0).data(Qt.ItemDataRole.UserRole) == element_id
    assert "影响 0 次放置" in inspect(window, app)
    generated = window.text_service.render_element(element_id)
    assert generated is not None and any(any(row) for row in generated.glyphs["A"].pixels)
    window.create_library_text()  # Repeated submission does not create twice.
    assert len(window.session.document.elements) == 1
    select_item(window.library, 0, app)
    click(window.edit_button, app)
    input_text(window.draft_text, "ABCDX", app)
    assert window.session.document.elements[element_id].text == "ABCD"
    click(window.cancel_button, app)
    assert window.session.document.elements[element_id].text == "ABCD"
    click(window.edit_button, app)
    input_text(window.draft_text, "ABCDB", app)
    click(window.apply_action, app)
    assert window.session.document.elements[element_id].text == "ABCDB"
    click(window.undo_button, app)
    assert window.session.document.elements[element_id].text == "ABCD"
    click(window.redo_button, app)
    assert window.session.document.elements[element_id].text == "ABCDB"
    window.search.setText("missing")
    assert window.library.item(0).isHidden()
    window.search.clear()
    window.filter_kind("图片")
    assert window.library.item(0).isHidden()
    window.filter_kind("全部")
    assert not window.library.item(0).isHidden()


def test_real_qt_main_chain_width_shared_history(window, app, font_source):
    element_id = create(window, app, font_source)
    instance_id = window.session.selection[1]
    original_rect = screen(window).instances[instance_id].rect
    original_glyph = window.text_service.render_element(element_id).glyphs["A"]
    assert window.canvas.layouts[instance_id].pixels
    assert window.tabs.currentIndex() == 0
    revision = window.session.revision
    commit_number(window.rect_fields["width"], 16, app)
    narrow = screen(window).instances[instance_id].rect
    assert narrow.width == 16 and narrow.height == original_rect.height
    assert window.session.revision == revision + 1
    assert window.canvas.layouts[instance_id].line_count == 4
    assert window.text_service.render_element(element_id).glyphs["A"] == original_glyph
    click(window.edit_button, app)
    input_text(window.draft_text, "AB", app)
    assert window.session.document.elements[element_id].text == "ABCD"
    click(window.apply_action, app)
    assert window.session.document.elements[element_id].text == "AB"
    assert screen(window).instances[instance_id].rect == narrow
    click(window.undo_button, app)
    assert window.session.document.elements[element_id].text == "ABCD"
    assert screen(window).instances[instance_id].rect == narrow
    click(window.undo_button, app)
    assert screen(window).instances[instance_id].rect == original_rect
    click(window.undo_button, app)
    assert not window.session.document.elements and not screen(window).instances
    assert not window.canvas.layouts
    for _ in range(3):
        click(window.redo_button, app)
    assert window.session.document.elements[element_id].text == "AB"
    assert screen(window).instances[instance_id].rect == narrow


def test_two_instances_share_text_but_keep_frames(window, app, font_source):
    element_id = create(window, app, font_source)
    first_id = window.session.selection[1]
    select_item(window.library, 0, app)
    click(window.place_button, app)
    second_id = window.session.selection[1]
    assert first_id != second_id and len(screen(window).instances) == 2
    before_first = screen(window).instances[first_id].rect
    commit_number(window.rect_fields["width"], 16, app)
    before_second = screen(window).instances[second_id].rect
    assert screen(window).instances[first_id].rect == before_first
    assert window.canvas.layouts[first_id].line_count == 1
    assert window.canvas.layouts[second_id].line_count == 4
    click(window.edit_button, app)
    assert "影响 2 次放置" in window.edit_scope.text()
    input_text(window.draft_text, "AB", app)
    assert window.draft_layouts[first_id].line_count == 1
    assert window.draft_layouts[second_id].line_count == 2
    assert window.canvas.layouts[second_id].line_count == 4
    assert window.canvas.preview_layouts == window.draft_layouts
    select_item(window.layers, 0, app)
    assert window.session.draft.target_id == element_id
    assert window.draft_text.toPlainText() == "AB"
    assert window.session.document.elements[element_id].text == "ABCD"
    click(window.apply_action, app)
    assert screen(window).instances[first_id].rect == before_first
    assert screen(window).instances[second_id].rect == before_second
    assert window.canvas.layouts[first_id].line_count == 1
    assert window.canvas.layouts[second_id].line_count == 2


def test_rect_enter_focus_loss_escape_and_explicit_fit(window, app, font_source):
    create(window, app, font_source)
    instance_id = window.session.selection[1]
    revision = window.session.revision
    width = window.rect_fields["width"]
    input_text(width, "16", app)
    assert window.session.revision == revision
    QTest.keyClick(width, Qt.Key.Key_Escape)
    assert width.text() == str(screen(window).instances[instance_id].rect.width)
    assert window.session.revision == revision
    commit_number(width, 16, app)
    assert window.session.revision == revision + 1
    height = screen(window).instances[instance_id].rect.height
    x = window.rect_fields["x"]
    input_text(x, "-7", app)
    window.search.setFocus()  # A real focus-out commits once.
    app.processEvents()
    assert screen(window).instances[instance_id].rect.x == -7
    assert window.session.revision == revision + 2
    assert screen(window).instances[instance_id].rect.height == height
    click(window.fit_height_button, app)
    assert screen(window).instances[instance_id].rect.height == window.canvas.layouts[instance_id].required_height
    assert window.session.revision == revision + 3


@pytest.mark.parametrize("answer", ["取消", "调整文字框", "仅存入元素库", "放到屏外并标记"])
def test_full_screen_decision_has_no_early_writes(window, app, font_source, answer):
    create(window, app, font_source, text="A")
    instance_id = window.session.selection[1]
    window.text_service.edit_rect(instance_id, Rect(0, 0, 128, 64))
    window.refresh()
    begin_creation(window, app, font_source, text="B")
    before = window.session.document
    revision = window.session.revision
    seen = answer_dialog(app, answer, lambda: window.session.document == before)
    click(window.create_actions[0], app)
    assert seen == [True, answer]
    if answer in ("取消", "调整文字框"):
        assert window.session.document == before
        assert window.session.revision == revision
        assert window._creating
        assert window.draft_text.toPlainText() == "B"
    else:
        assert len(window.session.document.elements) == 2
        assert window.session.revision == revision + 1
        if answer == "仅存入元素库":
            assert len(screen(window).instances) == 1
        else:
            placed = screen(window).instances[window.session.selection[1]]
            assert placed.rect.y >= 64
            assert len(screen(window).instances) == 2
        click(window.undo_button, app)
        assert window.session.document == before


def test_creation_respects_user_frame_and_cancel_is_clean(window, app, font_source):
    begin_creation(window, app, font_source)
    commit_number(window.frame_width, 32, app)
    commit_number(window.frame_height, 19, app)
    click(window.create_actions[0], app)
    instance = screen(window).instances[window.session.selection[1]]
    assert (instance.rect.width, instance.rect.height) == (32, 19)
    assert window.canvas.layouts[instance.id].line_count == 2
    before = window.session.document
    begin_creation(window, app, font_source, "ZZ")
    click(window.cancel_button, app)
    assert window.session.document == before
    assert not window.draft_preview.pixels


def test_local_ctrl_z_does_not_undo_document(window, app, font_source):
    element_id = create(window, app, font_source)
    click(window.edit_button, app)
    revision = window.session.revision
    window.draft_text.moveCursor(window.draft_text.textCursor().MoveOperation.End)
    QTest.keyClicks(window.draft_text, "X")
    assert window.session.draft.text == "ABCDX"
    QTest.keyClick(window.draft_text, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    app.processEvents()
    assert window.session.draft.text == "ABCD"
    assert window.session.revision == revision
    assert window.session.document.elements[element_id].text == "ABCD"


@pytest.mark.parametrize("answer", ["继续编辑", "放弃", "应用"])
def test_global_undo_resolves_draft_with_real_dialog(window, app, font_source, answer):
    element_id = create(window, app, font_source)
    click(window.edit_button, app)
    input_text(window.draft_text, "AB", app)
    before = window.session.document
    seen = answer_dialog(app, answer, lambda: window.session.document == before)
    click(window.undo_button, app)
    assert seen == [True, answer]
    if answer == "继续编辑":
        assert window.session.document == before and window.session.draft.text == "AB"
    elif answer == "放弃":
        assert not window.session.document.elements and window.session.draft is None
    else:
        assert window.session.document.elements[element_id].text == "ABCD"
        assert window.session.draft is None and window.session.can_redo
        click(window.redo_button, app)
        assert window.session.document.elements[element_id].text == "AB"


def test_edit_another_target_keeps_draft_until_decision(window, app, font_source):
    first = create(window, app, font_source, "AB")
    second = create(window, app, font_source, "CD", library_only=True)
    select_item(window.library, 0, app)
    click(window.edit_button, app)
    input_text(window.draft_text, "AX", app)
    select_item(window.library, 1, app)
    assert window.session.draft.target_id == first
    assert window.draft_text.toPlainText() == "AX"
    seen = answer_dialog(app, "继续编辑")
    click(window.edit_button, app)
    assert seen == ["继续编辑"]
    assert window.session.draft.target_id == first
    seen = answer_dialog(app, "放弃")
    click(window.edit_button, app)
    assert seen == ["放弃"]
    assert window.session.draft.target_id == second
    assert window.draft_text.toPlainText() == "CD"
    assert window.session.document.elements[first].text == "AB"


def test_library_creation_rechecks_real_font_identity(window, app, font_source, tmp_path, monkeypatch):
    font = tmp_path / Path(font_source.path).name
    original = Path(font_source.path).read_bytes()
    font.write_bytes(original)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **kw: (str(font), ""))
    monkeypatch.setattr("PySide6.QtWidgets.QInputDialog.getText", lambda *a, **kw: ("测试字体", True))
    click(window.new_text_button, app)
    click(window.new_source_button, app)
    input_text(window.draft_text, "A", app)
    font.write_bytes(original + b"changed")
    click(window.create_actions[1], app)
    assert not window.session.document.elements and "changed" in window.issue.text()
    font.unlink()
    click(window.create_actions[1], app)
    assert not window.session.document.elements and "missing" in window.issue.text()
    assert window.draft_text.toPlainText() == "A"
    font.write_bytes(original)
    click(window.create_actions[1], app)
    assert len(window.session.document.elements) == 1


def test_instance_inspector_uses_document_not_demo(app, font_source, tmp_path):
    session = DocumentSession()
    element = Element.text_element("A", "A", font_source)
    session.create(element, Rect(12, 15, 22, 18))
    second = session.place(element.id, Rect(50, 21, 31, 22))
    window = MemoryWorkbench(session, config_dir=tmp_path / "settings")
    window.show()
    window.navigate(1)
    try:
        app.processEvents()
        select_item(window.layers, 1, app)
        assert window.session.selection == ("instance", second)
        assert "影响 2 次放置" in inspect(window, app)
        assert window.rect_fields["x"].text() == "50"
        assert window.rect_fields["y"].text() == "21"
        assert window.rect_fields["width"].text() == "31"
        assert "示例放置" not in inspect(window, app)
        assert len(window.canvas.layouts) == 2
    finally:
        window.session.mark_saved(window.session.document)
        window.close()

def test_inspector_sections_own_nested_fields_and_collapse_without_overlap(app, font_source, tmp_path):
    from fontstudio.ui.v3_layout import Section
    session = DocumentSession()
    element = Element.text_element("A", "A", font_source)
    session.create(element, Rect(12, 15, 22, 18))
    window = MemoryWorkbench(session, config_dir=tmp_path / "settings")
    window.show()
    window.navigate(1)
    try:
        app.processEvents()
        select_item(window.layers, 0, app)
        app.processEvents()
        x = window.rect_fields["x"]
        section = next(section for section in window.right.findChildren(Section)
                       if section.isAncestorOf(x))
        assert section.body.isAncestorOf(x)
        assert x.isVisible()
        section.toggle.setChecked(False)
        app.processEvents()
        assert not x.isVisible() and not section.body.isVisible()
        section.toggle.setChecked(True)
        app.processEvents()
        assert x.isVisible()
        assert x.mapTo(window.right, x.rect().topLeft()).y() >= section.body.mapTo(window.right, section.body.rect().topLeft()).y()
    finally:
        window.session.mark_saved(window.session.document)
        window.close()


def test_creation_wrap_modes_preserve_user_frame(window, app, font_source):
    begin_creation(window, app, font_source)
    commit_number(window.frame_width, 16, app)
    height = window.frame_height.value
    assert "4 行" in window.preview_note.text()
    window.creation_wrap.setCurrentIndex(1)
    assert "4 行" in window.preview_note.text()
    window.creation_wrap.setCurrentIndex(2)
    assert "1 行" in window.preview_note.text()
    assert window.frame_width.value == 16 and window.frame_height.value == height
    click(window.create_actions[0], app)
    instance = screen(window).instances[window.session.selection[1]]
    assert instance.presentation.wrap == "none"
    assert instance.rect.width == 16 and instance.rect.height == height


def test_invalid_collection_index_keeps_creation_uncommitted(window, app, font_source):
    begin_creation(window, app, font_source)
    commit_number(window.font_index, 65535, app)
    click(window.create_actions[0], app)
    assert not window.session.document.elements and not window.session.can_undo
    assert window._creating and window.draft_text.toPlainText() == "ABCD"


def test_override_conflict_blocks_apply_without_losing_pixels(window, app, font_source):
    element_id = create(window, app, font_source, "AB")
    element = window.session.document.elements[element_id]
    pixels = window.text_service.render_element(element_id).glyphs["A"].pixels
    override = PixelOverride(pixels, len(pixels[0]), len(pixels),
                             override_signature(element, RENDERER_VERSION, "A"))
    window.session.commit(lambda doc: doc.elements[element_id].glyph_overrides.update({"A": override}))
    window.refresh()
    click(window.edit_button, app)
    input_text(window.draft_text, "B", app)
    before = window.session.document
    revision = window.session.revision
    seen = answer_dialog(app, "取消")
    click(window.apply_action, app)
    assert seen == ["取消"]
    assert window.session.document == before and window.session.revision == revision
    assert window.session.draft.text == "B"
    assert window.session.document.elements[element_id].glyph_overrides["A"] == override
    click(window.cancel_button, app)
    assert window.session.document == before
    assert not window.canvas.preview_layouts


def test_canvas_mouse_selects_committed_instance(window, app, font_source):
    create(window, app, font_source)
    instance_id = window.session.selection[1]
    select_item(window.library, 0, app)
    window.canvas.repaint()
    point = window.canvas._board.topLeft()
    point.setX(point.x() + 2 * window.canvas._scale)
    point.setY(point.y() + 2 * window.canvas._scale)
    QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=point.toPoint())
    app.processEvents()
    assert window.session.selection == ("instance", instance_id)


def test_library_placement_adjusts_frame_without_copying_definition(window, app, font_source):
    element_id = create(window, app, font_source)
    instance_id = window.session.selection[1]
    window.text_service.edit_rect(instance_id, Rect(0, 0, 128, 64))
    window.refresh()
    seen = answer_dialog(app, "调整文字框")
    click(window.place_button, app)
    assert seen == ["调整文字框"]
    assert window._placing_id == element_id
    assert window.draft_text.isReadOnly()
    commit_number(window.frame_width, 16, app)
    before = window.session.document
    seen = answer_dialog(app, "放到屏外并标记", lambda: window.session.document == before)
    click(window.create_actions[0], app)
    assert seen == [True, "放到屏外并标记"]
    assert len(window.session.document.elements) == 1 and len(screen(window).instances) == 2
    instance = screen(window).instances[window.session.selection[1]]
    assert instance.rect.width == 16 and instance.rect.y >= 64
    assert instance.element_id == element_id


def test_pending_library_placement_resolves_before_undo(window, app, font_source):
    element_id = create(window, app, font_source, "A" * 40, library_only=True)
    seen = answer_dialog(app, "调整文字框")
    click(window.place_button, app)
    assert seen == ["调整文字框"] and window._placing_id == element_id
    before = window.session.document
    seen = answer_dialog(app, "继续编辑")
    click(window.undo_button, app)
    assert seen == ["继续编辑"]
    assert window.session.document == before and window._placing_id == element_id
    seen = answer_dialog(app, "放弃")
    click(window.undo_button, app)
    assert seen == ["放弃"]
    assert not window.session.document.elements and not window._creating
    assert window._placing_id is None and not window._refreshing
    click(window.redo_button, app)
    assert element_id in window.session.document.elements and not window._creating


def test_canvas_selection_commits_buffer_to_previous_instance(window, app, font_source):
    create(window, app, font_source)
    first = window.session.selection[1]
    click(window.place_button, app)
    second = window.session.selection[1]
    second_rect = screen(window).instances[second].rect
    window._select("instance", first)
    width = window.rect_fields["width"]
    revision = window.session.revision
    input_text(width, "16", app)
    assert window.session.revision == revision
    window.canvas.repaint()
    point = window.canvas._board.topLeft()
    point.setX(point.x() + (second_rect.x + 2) * window.canvas._scale)
    point.setY(point.y() + (second_rect.y + 2) * window.canvas._scale)
    QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=point.toPoint())
    app.processEvents()
    assert window.session.selection == ("instance", second)
    assert screen(window).instances[first].rect.width == 16
    assert screen(window).instances[second].rect == second_rect
    assert window.session.revision == revision + 1


def test_global_undo_can_apply_creation_draft_atomically(window, app, font_source):
    begin_creation(window, app, font_source, "AB")
    seen = answer_dialog(app, "应用")
    window.undo_document()
    app.processEvents()
    assert seen == ["应用"]
    assert not window.session.document.elements and not window._creating
    assert window.session.can_redo
    window.redo_document()
    assert len(window.session.document.elements) == len(screen(window).instances) == 1


def test_split_refresh_reads_shared_font_once_and_rechecks_source(window, app, font_source, tmp_path, monkeypatch):
    from dataclasses import replace
    from fontstudio.v3.canvas import CanvasService
    from fontstudio.v3.text import generate_text, layout_text, suggest_frame

    path = tmp_path / "shared-font.ttf"
    original_bytes = Path(font_source.path).read_bytes()
    path.write_bytes(original_bytes)
    element = Element.text_element("ABCD " * 8, "批量拆字", replace(font_source, path=str(path)))
    iid = window.session.create(element, suggest_frame(element, 128))
    ids = CanvasService(window.session).split_text_instance(iid)
    before, revision = window.session.document, window.session.revision
    current_screen = before.screens[before.active_screen_id]
    expected = {key: layout_text(before.elements[inst.element_id], inst.rect, inst.presentation,
                                 (current_screen.width, current_screen.height),
                                 generated=generate_text(before.elements[inst.element_id]))
                for key, inst in current_screen.instances.items()}
    reads = []
    real_read = Path.read_bytes

    def read_bytes(candidate):
        if candidate == path:
            reads.append(candidate)
        return real_read(candidate)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    window.refresh()
    assert reads == [path]
    assert window.canvas.layouts == expected
    reads.clear()
    window._select("instance", ids[-1])
    assert reads == [path]
    assert window.canvas.layouts == expected
    assert window.session.document == before and window.session.revision == revision

    path.write_bytes(b"changed font")
    window.refresh()
    assert not window.canvas.layouts and "changed:" in window.issue.text()
    path.write_bytes(original_bytes)
    window.refresh()
    assert window.canvas.layouts == expected
    path.unlink()
    window.refresh()
    assert not window.canvas.layouts and "missing:" in window.issue.text()
    assert window.session.document == before and window.session.revision == revision


def test_system_font_catalog_and_direct_size_creation(window, app, font_source):
    from fontstudio.v3.text import generate_text

    fonts = window.system_fonts
    assert fonts.isEditable()
    assert fonts.completer().filterMode() == Qt.MatchFlag.MatchContains
    if Path("C:/Windows/Fonts").is_dir():
        assert fonts.count() > 1
    index = next((i for i in range(1, fonts.count())
                  if str(fonts.itemData(i)).replace("\\", "/").lower() == font_source.path.replace("\\", "/").lower()), -1)
    if index < 0:
        fonts.addItem("测试字体", font_source.path)
        index = fonts.count() - 1
    click(window.new_text_button, app)
    fonts.setCurrentIndex(index)
    fonts.activated.emit(index)
    assert window.font_controls.isVisible() and window.font_size_controls.isVisible()
    assert window._new_source == font_source
    commit_number(window.font_size, 12, app)
    input_text(window.draft_text, "AB", app)
    assert window.draft_preview.pixels
    assert window.session.document.creation_defaults["text"].pixel_size == 14
    click(window.create_actions[0], app)
    created = window.session.document.elements[next(reversed(window.session.document.elements))]
    assert created.source == font_source and created.text_parameters.pixel_size == 12
    assert generate_text(created).glyphs["A"].pixels


def test_shared_text_font_and_size_draft_cancel_apply_and_changed_source(window, app, font_source, tmp_path):
    from fontstudio.v3.text import generate_text

    element_id = create(window, app, font_source, "AB")
    original = window.session.document.elements[element_id]
    font = tmp_path / "alternate.ttf"
    data = Path(font_source.path).read_bytes()
    font.write_bytes(data)
    window.system_fonts.addItem("临时测试字体", str(font))
    index = window.system_fonts.count() - 1
    click(window.edit_button, app)
    assert window.font_controls.isVisible() and window.font_size_controls.isVisible()
    window.system_fonts.setCurrentIndex(index)
    window.system_fonts.activated.emit(index)
    commit_number(window.font_size, 12, app)
    assert window.draft_preview.pixels and window.session.document.elements[element_id] == original
    click(window.cancel_button, app)
    assert window.session.document.elements[element_id] == original

    click(window.edit_button, app)
    window.system_fonts.setCurrentIndex(index)
    window.system_fonts.activated.emit(index)
    commit_number(window.font_size, 12, app)
    font.write_bytes(b"changed after selecting")
    revision = window.session.revision
    click(window.apply_action, app)
    assert window.session.revision == revision and window.session.document.elements[element_id] == original
    assert window.session.draft is not None and "changed" in window.issue.text()
    font.write_bytes(data)
    click(window.apply_action, app)
    changed = window.session.document.elements[element_id]
    assert changed.source == FontSource(str(font), digest(data))
    assert changed.text_parameters.pixel_size == 12 and generate_text(changed).glyphs["A"].pixels
    assert window.session.revision == revision + 1
    click(window.undo_button, app)
    assert window.session.document.elements[element_id] == original
    click(window.redo_button, app)
    assert window.session.document.elements[element_id] == changed


def test_font_draft_rejects_stale_shared_definition(window, app, font_source):
    element_id = create(window, app, font_source, "AB")
    click(window.edit_button, app)
    commit_number(window.font_size, 12, app)
    window.session.commit(lambda doc: setattr(doc.elements[element_id], "name", "外部修改"))
    current = window.session.document
    revision = window.session.revision
    click(window.apply_action, app)
    assert window.session.document == current and window.session.revision == revision
    assert window.session.draft is not None and "stale_draft" in window.issue.text()


def test_150_percent_scale_keeps_primary_workbench_controls_accessible(tmp_path):
    code = r'''
from pathlib import Path
from PySide6.QtWidgets import QApplication
from fontstudio.ui.v3_workbench import MemoryWorkbench

app = QApplication([])
w = MemoryWorkbench(config_dir=Path(r"%s"))
w.resize(850, 560)
w.show()
w.new_text()
app.processEvents()
scroll = w.tabs.widget(1)
assert w.create_tool.isVisible()
assert w.navigation.isVisible()
assert w.font_controls.isVisible()
assert w.text_cell_controls.isVisible()
assert w.commit_row.isVisible()
assert scroll.horizontalScrollBar().maximum() == 0
for widget in (w.create_tool, w.navigation, w.font_controls, w.text_cell_controls, w.commit_row):
    assert widget.width() > 0 and widget.height() > 0
w.cancel_draft()
w.session.mark_saved(w.session.document)
w.close()
''' % str(tmp_path / "scaled-settings").replace("\\", "\\\\")
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["QT_SCALE_FACTOR"] = "1.5"
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr


def test_theme_color_has_direct_sidebar_entry(window, monkeypatch):
    opened = []
    monkeypatch.setattr(window.theme_manager, "show_settings", lambda owner: opened.append(owner))
    button = window.navigation.theme_button
    assert button.text() == "主题颜色"
    assert button.accessibleName() == "主题颜色"
    assert button.isVisible()
    button.click()
    assert opened == [window]
    assert not any(action.objectName() == "v3ThemeSettings" for action in window.settings_menu.actions())
