"""Stage 07 real Qt events: transactions, selection, drag/drop and screen decisions."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QMimeData, QTimer, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QMessageBox, QPushButton

from fontstudio.core.engine import default_font
from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.ui.v3_canvas import MIME
from fontstudio.v3.model import Element, FontSource, Rect, digest
from fontstudio.v3.image import import_image


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    w = MemoryWorkbench(config_dir=tmp_path / "settings")
    w.resize(1024, 700)
    image = Image.new("RGBA", (4, 3), (0, 0, 0, 0))
    image.putpixel((0, 0), (0, 0, 0, 255))
    image.putpixel((3, 2), (0, 0, 0, 255))
    path = tmp_path / "source.png"
    image.save(path)
    source, parameters = import_image(path)
    element = Element.image_element("图片", source, parameters)
    first = w.session.create(element, Rect(10, 8, 12, 9))
    second = w.session.place(element.id, Rect(40, 8, 12, 9))
    w.refresh()
    w.show()
    w.navigate(1)
    app.processEvents()
    app.processEvents()
    w.canvas.repaint()
    w.test_ids = first, second
    yield w
    w.advanced.cancel()
    w.cancel_draft()
    w.session.mark_saved(w.session.document)
    w.close()
    app.processEvents()


def at(w, x, y):
    w.canvas.repaint()
    return QPoint(round(w.canvas._board.x() + x * w.canvas._scale),
                  round(w.canvas._board.y() + y * w.canvas._scale))


def screen(w):
    return w._screen()


def select(w, iid):
    w._select("instance", iid)


def drag(w, start, end, cancel=None):
    QTest.mousePress(w.canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(w.canvas, end)
    if cancel == "escape":
        QTest.keyClick(w.canvas, Qt.Key.Key_Escape)
    elif cancel == "right":
        QTest.mouseClick(w.canvas, Qt.MouseButton.RightButton, pos=end)
    QTest.mouseRelease(w.canvas, Qt.MouseButton.LeftButton, pos=end)


def answer(app, text, inspect=None):
    seen = []
    def click():
        box = app.activeModalWidget()
        assert isinstance(box, QMessageBox)
        if inspect:
            seen.append(inspect(box))
        button = next(b for b in box.buttons() if b.text() == text)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        seen.append(text)
    QTimer.singleShot(0, click)
    return seen


def drop_events(w, mime, point, release=True):
    enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(w.canvas, enter)
    move = QDragMoveEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(w.canvas, move)
    if not release:
        return enter, move
    drop = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(w.canvas, drop)
    return enter, move, drop


def test_first_click_drag_only_selects_then_move_is_one_command(window):
    w = window
    a, b = w.test_ids
    w._select("library", screen(w).instances[a].element_id)
    before = w.session.document
    start, end = at(w, 12, 10), at(w, 20, 18)
    drag(w, start, end)
    assert w.session.document == before
    assert w.canvas.selected_ids == (a,)
    revision = w.session.revision
    drag(w, start, end)
    assert screen(w).instances[a].rect.x == 18
    assert screen(w).instances[a].rect.y == 16
    assert w.session.revision == revision + 1
    w.undo_document()
    assert w.session.document == before


@pytest.mark.parametrize("cancel", ["escape", "right"])
def test_drag_cancel_keeps_document_and_history(window, cancel):
    w = window
    a, _ = w.test_ids
    select(w, a)
    before, revision = w.session.document, w.session.revision
    drag(w, at(w, 12, 10), at(w, 23, 21), cancel)
    assert w.session.document == before and w.session.revision == revision


def test_snap_affects_drag_not_keyboard_or_numbers(window, app):
    w = window
    a, _ = w.test_ids
    select(w, a)
    w.snap_control.setCurrentIndex(3)
    drag(w, at(w, 12, 10), at(w, 21, 19))
    assert screen(w).instances[a].rect.x == 18
    QTest.keyClick(w.canvas, Qt.Key.Key_Right)
    assert screen(w).instances[a].rect.x == 19
    QTest.keyClick(w.canvas, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
    assert screen(w).instances[a].rect.y == 24
    control = w.rect_fields["x"]
    control.setFocus()
    control.selectAll()
    QTest.keyClicks(control, "-3")
    QTest.keyClick(control, Qt.Key.Key_Return)
    app.processEvents()
    assert screen(w).instances[a].rect.x == -3
    assert "框超屏" in w.issue.text()


def test_ctrl_select_marquee_mixed_zero_and_atomic_lock(window):
    w = window
    a, b = w.test_ids
    select(w, a)
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier, at(w, 42, 10))
    assert set(w.canvas.selected_ids) == {a, b}
    assert w.rect_fields["x"].placeholderText() == "混合值"
    control = w.rect_fields["x"]
    control.setText("0")
    QTest.keyClick(control, Qt.Key.Key_Return)
    assert screen(w).instances[a].rect.x == 0
    assert screen(w).instances[b].rect.x == 30
    w.canvas_action("lock")
    before = w.session.document
    QTest.keyClick(w.canvas, Qt.Key.Key_Right)
    assert w.session.document == before
    w.canvas_action("unlock")
    w.canvas.choose(())
    drag(w, at(w, -2, 6), at(w, 50, 19))
    assert set(w.canvas.selected_ids) == {a, b}
    assert sum(item.isSelected() for item in (w.layers.item(i) for i in range(w.layers.count()))) == 2


def test_group_copy_delete_and_cross_type_history(window):
    w = window
    a, b = w.test_ids
    font = default_font()
    if not font:
        pytest.skip("real installed font required")
    text = Element.text_element("AB", "文字", FontSource(font, digest(Path(font).read_bytes())))
    c = w.text_service.create(text, Rect(0, 0, 32, 16), manual=(70, 8))
    w.refresh()
    w.canvas.choose((a, c))
    w.canvas_action("group")
    group = screen(w).instances[a].group_id
    assert screen(w).groups[group] == (a, c)
    before = w.session.document
    QTest.keyClick(w.canvas, Qt.Key.Key_Down)
    assert screen(w).instances[a].rect.y == 9 and screen(w).instances[c].rect.y == 9
    w.undo_document()
    assert w.session.document == before
    select(w, a)
    assert set(w.canvas.selected_ids) == {a, c}
    w.canvas_action("copy")
    copies = w.canvas.selected_ids
    assert len(copies) == 2 and set(copies).isdisjoint({a, c})
    assert len(w.session.document.elements) == 2
    assert screen(w).instances[copies[0]].group_id != group
    before_delete = w.session.document
    QTest.keyClick(w.canvas, Qt.Key.Key_Delete)
    assert len(screen(w).instances) == 3 and len(w.session.document.elements) == 2
    w.undo_document()
    assert w.session.document == before_delete
    assert w.canvas.layouts[c].pixels and w.canvas.image_layouts[a].pixels


def test_drop_hover_no_write_single_release_and_escape(window):
    w = window
    a, _ = w.test_ids
    eid = screen(w).instances[a].element_id
    mime = w.library.make_mime(eid)
    before, revision = w.session.document, w.session.revision
    enter, move = drop_events(w, mime, at(w, 64, 30), release=False)
    assert enter.isAccepted() and move.isAccepted()
    assert w.session.document == before
    QTest.keyClick(w.canvas, Qt.Key.Key_Escape)
    drop_events(w, mime, at(w, 64, 30))
    assert w.session.document == before
    mime = w.library.make_mime(eid)
    drop_events(w, mime, at(w, 64, 30))
    assert len(screen(w).instances) == 3 and w.session.revision == revision + 1
    placed = screen(w).instances[w.session.selection[1]]
    assert placed.rect == Rect(64, 30, 4, 3)
    drop_events(w, mime, at(w, 65, 31))
    assert len(screen(w).instances) == 3
    w.undo_document()
    assert w.session.document == before


@pytest.mark.parametrize("payload", [b"{}", b"[]", b"invalid", b'{"token":[]}'])
def test_drop_rejects_untrusted_payload(window, payload):
    mime = QMimeData()
    mime.setData(MIME, payload)
    before = window.session.document
    events = drop_events(window, mime, at(window, 60, 25))
    assert not events[0].isAccepted()
    assert window.session.document == before


def test_drop_stale_missing_source_and_invalid_position(window):
    w = window
    eid = next(iter(w.session.document.elements))
    mime = w.library.make_mime(eid)
    w.session.commit(lambda doc: setattr(doc, "name", "changed"))
    before = w.session.document
    assert not drop_events(w, mime, at(w, 60, 25))[0].isAccepted()
    mime = w.library.make_mime(eid)
    assert not drop_events(w, mime, QPoint(-10, -10))[0].isAccepted()
    assert w.session.document == before


def test_screen_decisions_keep_move_cancel_and_oversize(window, app):
    w = window
    before = w.session.document
    seen = answer(app, "取消", lambda box: "2 次放置" in box.text())
    w.resize_screen(32, 16)
    assert seen == [True, "取消"] and w.session.document == before
    answer(app, "保留位置并标记")
    w.resize_screen(32, 16)
    assert screen(w).width == 32 and screen(w).instances[w.test_ids[1]].rect.x == 40
    w.undo_document()
    assert w.session.document == before
    answer(app, "明确移回屏内")
    w.resize_screen(32, 16)
    assert all(0 <= i.rect.x <= 32 - i.rect.width and 0 <= i.rect.y <= 16 - i.rect.height for i in screen(w).instances.values())
    w.undo_document()
    assert w.session.document == before
    seen = answer(app, "保留位置并标记", lambda box: not next(b for b in box.buttons() if b.text() == "明确移回屏内").isEnabled())
    w.resize_screen(8, 8)
    assert seen == [True, "保留位置并标记"] and screen(w).width == 8


def test_library_copy_cascade_cancel_undo_and_no_instance_generation(window, app):
    w = window
    eid = next(iter(w.session.document.elements))
    w._select("library", eid)
    w.copy_library()
    copied = w.session.selection[1]
    assert copied != eid and w.session.reference_count(copied) == 0
    assert w.session.document.elements[copied].source == w.session.document.elements[eid].source
    assert generate_image_for(w, copied).pixels
    w._select("library", eid)
    before = w.session.document
    seen = answer(app, "取消", lambda box: "2 次放置" in box.text())
    w.delete_library()
    assert seen == [True, "取消"] and w.session.document == before
    answer(app, "确认删除")
    w.delete_library()
    assert eid not in w.session.document.elements and not screen(w).instances
    w.undo_document()
    assert w.session.document == before


def generate_image_for(w, eid):
    from fontstudio.v3.image import generate_image
    return generate_image(w.session.document.elements[eid])


def test_zoom_coordinates_and_layer_visibility(window, app):
    w = window
    a, b = w.test_ids
    w.canvas_service.move([b], -30, 0)
    w.refresh()
    w.zoom_control.setCurrentIndex(1)
    app.processEvents()
    w.canvas.repaint()
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=at(w, 12, 10))
    assert w.canvas.selected_ids == (b,)
    w.canvas_action("back")
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=at(w, 12, 10))
    assert w.canvas.selected_ids == (a,)
    pixels = w.canvas.composition()
    w.canvas_action("hide")
    assert w.canvas.composition() == pixels
    w.canvas_action("show")
    assert w.canvas.composition() == pixels


def test_image_numeric_frame_changes_only_current_placement(window):
    w = window
    a, b = w.test_ids
    select(w, a)
    eid = screen(w).instances[a].element_id
    original = w.session.document.elements[eid]
    for field, value in (("width", "17"), ("height", "5"), ("y", "-2")):
        control = w.rect_fields[field]
        control.setText(value)
        QTest.keyClick(control, Qt.Key.Key_Return)
    assert screen(w).instances[a].rect == Rect(10, -2, 17, 5)
    assert screen(w).instances[b].rect == Rect(40, 8, 12, 9)
    assert w.session.document.elements[eid] == original
    assert w.canvas.image_layouts[a].rect == Rect(10, -2, 17, 5)


def test_unreleased_drag_and_stale_gesture_do_not_commit(window):
    w = window
    a, _ = w.test_ids
    select(w, a)
    start, end = at(w, 12, 10), at(w, 24, 20)
    before = w.session.document
    QTest.mousePress(w.canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(w.canvas, end)
    assert w.session.document == before
    w.session.commit(lambda doc: setattr(doc, "name", "外部命令"))
    changed = w.session.document
    QTest.mouseRelease(w.canvas, Qt.MouseButton.LeftButton, pos=end)
    assert w.session.document == changed


def test_image_batch_failed_fit_preserves_frames_pixels_and_history(window):
    w = window
    a, b = w.test_ids
    w.session.edit_rect(b, Rect(40, 8, 12, 2048))
    w.refresh()
    w.canvas.choose((a, b))
    before, revision = w.session.document, w.session.revision
    pixels = dict(w.canvas.image_layouts)
    control = w.rect_fields["width"]
    control.setText("4096")
    QTest.keyClick(control, Qt.Key.Key_Return)
    assert w.session.document == before and w.session.revision == revision
    assert w.canvas.image_layouts == pixels
    assert "processing budget" in w.issue.text()


@pytest.mark.parametrize("index,step", [(0, 0), (1, 2), (2, 4), (3, 8)])
def test_all_snap_levels_drag_drop_and_exact_keyboard(window, index, step):
    from fontstudio.ui.v3_canvas import snap_value
    w = window
    assert [w.snap_control.itemData(i) for i in range(4)] == [0, 2, 4, 8]
    assert snap_value(-3.1, step) == (round(-3.1) if step == 0 else (-(4 if step in (2, 4) else 0)))
    a, _ = w.test_ids
    select(w, a)
    w.snap_control.setCurrentIndex(index)
    assert w.canvas.snap == step
    start, end = at(w, 12, 10), at(w, 21, 19)
    dx = w.canvas.point(end).x() - w.canvas.point(start).x()
    dy = w.canvas.point(end).y() - w.canvas.point(start).y()
    drag(w, start, end)
    expected_delta = snap_value(dx, step)
    assert screen(w).instances[a].rect.x == 10 + expected_delta
    assert screen(w).instances[a].rect.y == 8 + snap_value(dy, step)
    QTest.keyClick(w.canvas, Qt.Key.Key_Right)
    assert screen(w).instances[a].rect.x == 11 + expected_delta
    control = w.rect_fields["x"]
    control.setText("-3")
    QTest.keyClick(control, Qt.Key.Key_Return)
    assert screen(w).instances[a].rect.x == -3
    eid = screen(w).instances[a].element_id
    mime = w.library.make_mime(eid)
    drop_events(w, mime, at(w, 63, 29))
    placed = screen(w).instances[w.session.selection[1]]
    drop_point = w.canvas.point(at(w, 63, 29))
    assert placed.rect.x == snap_value(drop_point.x(), step)
    assert placed.rect.y == snap_value(drop_point.y(), step)


def test_split_menu_state_and_canvas_command(window):
    from fontstudio.v3.canvas import compose_screen
    from fontstudio.v3.text import layout_text, generate_text
    w = window
    a, b = w.test_ids
    select(w, a)
    w._update_split_text_action()
    assert not w.split_text_action.isEnabled() and "文本" in w.split_text_action.toolTip()
    font = default_font()
    if not font:
        pytest.skip("real installed font required")
    element = Element.text_element("AB", "文字", FontSource(font, digest(Path(font).read_bytes())))
    iid = w.text_service.create(element, Rect(0, 0, 35, 18), manual=(70, 8))
    w.refresh()
    select(w, iid)
    w._update_split_text_action()
    assert w.split_text_action.isEnabled()
    before = w.canvas.composition()
    revision = w.session.revision
    w.split_text_action.trigger()
    assert w.session.revision == revision + 1 and w.canvas.composition() == before
    assert len(w.canvas.selected_ids) == 2
    w.undo_document()
    assert w.canvas.composition() == before and screen(w).instances[iid].element_id == element.id
    select(w, iid)
    w.canvas_action("lock")
    w._update_split_text_action()
    assert not w.split_text_action.isEnabled() and "锁定" in w.split_text_action.toolTip()
    w.canvas_action("unlock")
    w.canvas.choose((a, iid))
    w._update_split_text_action()
    assert not w.split_text_action.isEnabled()


def test_split_inspector_guides_library_selection_and_splits_canvas_instance(window):
    w = window
    font = default_font()
    if not font:
        pytest.skip("real installed font required")
    element = Element.text_element("AB", "待拆文字", FontSource(font, digest(Path(font).read_bytes())))
    instance_id = w.text_service.create(element, Rect(0, 0, 32, 16), manual=(70, 8))
    w.tabs.setCurrentIndex(0)
    w._select("library", element.id)
    QApplication.processEvents()
    revision = w.session.revision
    assert w.split_text_button.isVisible()
    QTest.mouseClick(w.split_text_button, Qt.MouseButton.LeftButton)
    assert w.session.revision == revision
    assert "画布" in w.issue.text() and "实例" in w.issue.text()
    w._select("instance", instance_id)
    QApplication.processEvents()
    assert w.split_text_button.isVisible()
    QTest.mouseClick(w.split_text_button, Qt.MouseButton.LeftButton)
    assert w.session.revision == revision + 1
    assert len(w.canvas.selected_ids) == 2
    assert w.session.document.elements[element.id].text == "AB"


def test_canvas_wheel_pan_reset_preserves_hit_coordinates_and_history(window, app):
    from PySide6.QtGui import QWheelEvent

    w = window
    a, _ = w.test_ids
    before, revision = w.session.document, w.session.revision
    center = at(w, 12, 10)
    logical = w.canvas.point(QPointF(center))
    event = QWheelEvent(QPointF(center), w.canvas.mapToGlobal(center), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.ScrollUpdate, False)
    QApplication.sendEvent(w.canvas, event)
    app.processEvents()
    assert w.canvas.zoom > 1
    assert abs(w.canvas.point(QPointF(center)).x() - logical.x()) < 0.01
    assert abs(w.canvas.point(QPointF(center)).y() - logical.y()) < 0.01
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=at(w, 12, 10))
    assert w.canvas.selected_ids == (a,)
    start = QPoint(180, 130)
    end = start + QPoint(43, 27)
    w.canvas.repaint()
    old_board = QPointF(w.canvas._board.topLeft())
    QTest.mousePress(w.canvas, Qt.MouseButton.MiddleButton, pos=start)
    QTest.mouseMove(w.canvas, end)
    QTest.mouseRelease(w.canvas, Qt.MouseButton.MiddleButton, pos=end)
    w.canvas.repaint()
    assert abs(w.canvas._board.x() - old_board.x() - 43) < .01
    assert abs(w.canvas._board.y() - old_board.y() - 27) < .01
    QTest.mouseClick(w.reset_view_button, Qt.MouseButton.LeftButton)
    w.canvas.repaint()
    assert w.canvas.zoom == 1 and w.canvas.pan == QPointF(0, 0)
    assert w.session.document == before and w.session.revision == revision


def test_canvas_context_menu_targets_right_clicked_instance_and_offers_reset(window, app):
    w = window
    a, b = w.test_ids
    before, revision = w.session.document, w.session.revision
    w.canvas.choose(())
    QTest.mouseClick(w.canvas, Qt.MouseButton.RightButton, pos=at(w, 42, 10))
    app.processEvents()
    menu = w._context_menu
    assert menu.isVisible()
    assert w.canvas.selected_ids == (b,)
    assert any(action.text() == "复位视图" for action in menu.actions())
    copy_action = next(action for action in menu.actions() if action.text() == "创建独立副本")
    menu.hide()
    copy_action.trigger()
    assert len(screen(w).instances) == 3 and w.session.revision == revision + 1
    w.undo_document()
    assert w.session.document == before
    QTest.mouseClick(w.canvas, Qt.MouseButton.RightButton, pos=QPoint(5, 50))
    app.processEvents()
    assert any(action.text() == "复位视图" for action in w._context_menu.actions())
    w._context_menu.hide()


def test_right_click_text_splits_atomically_and_space_pan_keeps_document(window, app):
    w = window
    font = default_font()
    if not font:
        pytest.skip("real installed font required")
    element = Element.text_element("AB", "右键拆字", FontSource(font, digest(Path(font).read_bytes())))
    iid = w.text_service.create(element, Rect(0, 0, 32, 16), manual=(70, 8))
    w.refresh()
    before, revision, bitmap = w.session.document, w.session.revision, w.canvas.composition()
    QTest.keyPress(w.canvas, Qt.Key.Key_Space)
    first = QPoint(160, 120)
    second = first + QPoint(17, 23)
    QTest.mousePress(w.canvas, Qt.MouseButton.LeftButton, pos=first)
    QTest.mouseMove(w.canvas, second)
    QTest.mouseRelease(w.canvas, Qt.MouseButton.LeftButton, pos=second)
    QTest.keyRelease(w.canvas, Qt.Key.Key_Space)
    assert w.canvas.pan == QPointF(17, 23)
    assert w.session.document == before and w.session.revision == revision
    QTest.mouseClick(w.canvas, Qt.MouseButton.RightButton, pos=at(w, 72, 10))
    app.processEvents()
    menu = w._context_menu
    action = next(action for action in menu.actions() if action.text() == "拆分为单字元素")
    assert action.isEnabled()
    menu.hide()
    action.trigger()
    assert w.session.revision == revision + 1 and w.canvas.composition() == bitmap
    assert len(w.canvas.selected_ids) == 2
    w.undo_document()
    assert w.session.document == before and w.canvas.composition() == bitmap


def canvas_menu_actions(w):
    menu = QMenu(w.canvas)
    w._populate_canvas_menu(menu)
    actions = {}

    def collect(current):
        for action in current.actions():
            if not action.isSeparator():
                actions[action.text()] = action
                if action.menu() is not None:
                    collect(action.menu())

    collect(menu)
    return menu, actions


def test_canvas_view_tools_are_one_compact_row(window):
    w = window
    row = w.canvas_view_tools
    assert w.tabs.widget(0).layout().itemAt(0).layout() is row
    assert w.canvas_tools is row
    widgets = [row.itemAt(i).widget() for i in range(row.count()) if row.itemAt(i).widget() is not None]
    assert len(widgets) == 4
    assert widgets[0] is w.snap_control
    assert widgets[1] is w.grid_control
    assert [w.grid_control.itemData(i) for i in range(5)] == [0, 1, 2, 4, 8]
    assert widgets[2] is w.zoom_label
    assert widgets[3] is w.reset_view_button
    assert w.zoom_label.text() == "100%"
    assert not w.reset_view_button.icon().isNull()
    assert w.reset_view_button.toolTip()
    assert w.canvas.minimumWidth() == 220 and w.canvas.minimumHeight() == 180
    assert w.canvas_menu_button.isHidden() and w.library_menu_button.isHidden()
    assert w.library_menu_button.menu() is w.library_menu
    assert [action.text() for action in w.library_menu.actions()] == ["复制为独立元素", "重命名", "删除库元素…"]
    before, revision = w.session.document, w.session.revision
    w.grid_control.setCurrentIndex(2)
    assert w.canvas.grid and w.canvas.grid_spacing == 2
    w.grid_control.setCurrentIndex(0)
    assert not w.canvas.grid
    w.canvas.grid = True  # Legacy boolean users still request the one-pixel grid.
    w.canvas.grid_spacing = 1
    w.canvas.set_view_zoom(2)
    assert w.zoom_label.text() == "200%"
    QTest.mouseClick(w.reset_view_button, Qt.MouseButton.LeftButton)
    assert w.zoom_label.text() == "100%"
    assert w.session.document == before and w.session.revision == revision
    assert not any(label.isVisible() and (label.text() == "OLED 布局" or "滚轮缩放" in label.text())
                   for label in w.tabs.widget(0).findChildren(QLabel))
    select(w, w.test_ids[0])
    assert any(button.text() == "OLED 尺寸…" for button in w.findChildren(QPushButton))
    assert not any(label.text().startswith("画布操作菜单：") for label in w.findChildren(QLabel))


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("locked", ["none", "first", "all"])
def test_canvas_menu_filters_selection_count_and_locks(window, count, locked):
    w = window
    a, b = w.test_ids
    third = w.session.place(screen(w).instances[a].element_id, Rect(70, 8, 12, 9))
    ids = (a, b, third)[:count]
    if locked != "none":
        w.canvas_service.flags(list(ids if locked == "all" else ids[:1]), locked=True)
    w.refresh()
    w.canvas.choose(ids)
    before, revision = w.session.document, w.session.revision
    menu, actions = canvas_menu_actions(w)
    assert {"复制（共享）", "创建独立副本", "隐藏", "复位视图"} <= actions.keys()
    editable = locked == "none"
    assert ("删除所选实例" in actions) == editable
    assert ("分组" in actions) == (editable and count >= 2)
    assert ("层级" in actions) == (editable and count < 3)
    assert ("对齐与分布" in actions) == editable
    assert ("对齐到选择范围" in actions) == (editable and count >= 2)
    assert ("对齐到屏幕" in actions) == editable
    assert ("水平分布" in actions) == (editable and count >= 3)
    assert ("垂直分布" in actions) == (editable and count >= 3)
    assert ("图片处理" in actions) == (editable and count == 1)
    assert ("像素编辑" in actions) == (editable and count == 1)
    assert ("解锁" in actions) == (locked != "none")
    assert ("锁定" in actions) == (locked == "none" or locked == "first" and count > 1)
    assert "显示" not in actions and "拆分为单字元素" not in actions
    assert w.session.document == before and w.session.revision == revision
    menu.deleteLater()


def test_canvas_menu_counts_groups_as_alignment_units(window):
    w = window
    a, b = w.test_ids
    third = w.session.place(screen(w).instances[a].element_id, Rect(70, 8, 12, 9))
    w.canvas_service.group([a, b])
    w.refresh()
    w.canvas.choose((a,))
    menu, actions = canvas_menu_actions(w)
    assert "解组" in actions and "分组" not in actions
    assert "对齐到屏幕" in actions and "对齐到选择范围" not in actions
    assert "水平分布" not in actions
    menu.deleteLater()
    w.canvas.choose((a, third))
    menu, actions = canvas_menu_actions(w)
    assert "对齐到选择范围" in actions
    assert "水平分布" not in actions and "垂直分布" not in actions
    menu.deleteLater()
    w.canvas_service.flags([b], locked=True)
    w.refresh()
    menu, actions = canvas_menu_actions(w)
    assert "解组" not in actions and "对齐与分布" not in actions
    assert "删除所选实例" not in actions and "解锁" in actions
    menu.deleteLater()


def test_canvas_menu_inside_requires_unlocked_fitting_selection(window):
    w = window
    a, _ = w.test_ids
    w.session.edit_rect(a, Rect(-2, 8, 12, 9))
    w.refresh()
    select(w, a)
    menu, actions = canvas_menu_actions(w)
    assert "移回屏内" in actions
    menu.deleteLater()
    w.session.edit_rect(a, Rect(-2, 8, screen(w).width + 1, 9))
    w.refresh()
    menu, actions = canvas_menu_actions(w)
    assert "移回屏内" not in actions
    menu.deleteLater()


@pytest.mark.parametrize("kind", ["text", "image"])
def test_canvas_menu_type_edit_entries_use_existing_handlers(window, monkeypatch, kind):
    w = window
    calls = []
    handlers = {"编辑文字": "edit_selected_text", "高级编辑": "edit_advanced",
                "图片处理": "edit_image_processing", "像素编辑": "edit_image_pixels"}
    for title, method in handlers.items():
        monkeypatch.setattr(w, method, lambda checked=False, name=method: calls.append(name))
    iid = w.test_ids[0]
    if kind == "text":
        font = default_font()
        if not font:
            pytest.skip("real installed font required")
        element = Element.text_element("AB", "菜单文字", FontSource(font, digest(Path(font).read_bytes())))
        iid = w.text_service.create(element, Rect(0, 0, 32, 16), manual=(70, 8))
        w.refresh()
    select(w, iid)
    before, revision = w.session.document, w.session.revision
    menu, actions = canvas_menu_actions(w)
    expected = ("编辑文字", "高级编辑") if kind == "text" else ("图片处理", "像素编辑")
    for title in expected:
        actions[title].trigger()
    assert calls == [handlers[title] for title in expected]
    assert not any(title in actions for title in handlers if title not in expected)
    assert w.session.document == before and w.session.revision == revision
    menu.deleteLater()
    w.canvas_action("lock")
    menu, actions = canvas_menu_actions(w)
    assert not any(title in actions for title in handlers)
    if kind == "text":
        split = actions["拆分为单字元素"]
        assert split is w.split_text_action
        assert not split.isEnabled() and "锁定" in split.toolTip()
        assert menu.toolTipsVisible()
    menu.deleteLater()


def test_canvas_compatibility_menu_rebuild_preserves_split_action(window):
    w = window
    split = w.split_text_action
    select(w, w.test_ids[0])
    w.canvas_menu.aboutToShow.emit()
    assert any(action.text() == "复制画布元素（共享）" for action in w.canvas_menu.actions())
    w.canvas.choose(())
    w.canvas_menu.aboutToShow.emit()
    assert [action.text() for action in w.canvas_menu.actions() if not action.isSeparator()] == ["复位视图"]
    assert w.split_text_action is split and not split.isEnabled()
    assert "文本" in split.toolTip()
