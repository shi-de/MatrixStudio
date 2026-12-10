from copy import deepcopy
from pathlib import Path
import pytest
from PySide6.QtCore import Qt, QPoint, QPointF, QMimeData
from PySide6.QtGui import QDropEvent, QDragEnterEvent, QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QStyle, QStyleOptionSpinBox
from test_ui import app, empty_window, window, settle
from fontstudio.ui.glyph_list import OBJECT_MIME
from fontstudio.ui import theme


@pytest.mark.parametrize('size', [(1366,820),(1024,700)])
def test_effect_numbers_fit_and_arrow_buttons_work(window, app, size):
    window.resize(*size)
    window.auto_preview.setChecked(False)
    for key, value in [('threshold',255),('weight',-100),('smoothing',.05),('tolerance',255)]:
        spin = window.rfields[key]
        spin.setValue(value)
        window.property_scroll.ensureWidgetVisible(spin)
        app.processEvents()
        line = spin.lineEdit()
        width = line.width() - line.textMargins().left() - line.textMargins().right()
        assert width >= line.fontMetrics().horizontalAdvance(spin.text()) + 4, (key,width,spin.text())
        assert spin.value() == value and line.isVisible()
    spin = window.rfields['threshold']; spin.setValue(128)
    option = QStyleOptionSpinBox(); spin.initStyleOption(option)
    for control, expected in [(QStyle.SubControl.SC_SpinBoxUp,129),(QStyle.SubControl.SC_SpinBoxDown,128)]:
        rect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option, control, spin)
        assert rect.width() >= 18 and rect.height() >= 10
        QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=rect.center())
        assert spin.value() == expected
    for name in ['spin-up.svg','spin-down.svg']:
        assert not QIcon(str(Path(theme.__file__).parent/'assets'/name)).pixmap(10,6).isNull()


@pytest.mark.parametrize('size', [(1366,820),(1024,700)])
def test_screen_and_signed_coordinates_fit(window,app,size):
    window.resize(*size)
    window.add_layout_glyph()
    for spin,value in [(window.screen_w,512),(window.screen_h,128),
                       (window.layout_x,-32768),(window.layout_y,32767)]:
        spin.blockSignals(True); spin.setValue(value); spin.blockSignals(False)
        app.processEvents()
        assert spin.lineEdit().width() >= spin.fontMetrics().horizontalAdvance(spin.text())+4
        assert spin.isVisible()
    assert window.width()==size[0]


def test_complete_object_append_overflow_toggle_and_undo(window, app):
    window.switch_screen_profile(32, 64)
    window.generate()
    settle(app, window)
    for _ in range(3):
        window.add_layout_glyph()
    assert len(window.project.screen_items) == 3
    assert len({node.id for node in window.project.screen_items}) == 3
    assert {node.object_id for node in window.project.screen_items} == {window.active_resource().id}
    assert all(not node.glyph_key for node in window.project.screen_items)
    last = deepcopy(window.project.screen_items[-1])
    window.undo_layout()
    window.redo_layout()
    assert window.project.screen_items[-1] == last
    window.layout_x.setValue(4)
    window.layout_y.setValue(80)
    before = len(window.project.screen_items)
    window.add_layout_glyph()
    assert len(window.project.screen_items) == before + 1
    window.layout_auto_append.setChecked(False)
    window.add_layout_glyph()
    assert (window.project.screen_items[-1].x, window.project.screen_items[-1].y) == (0, 0)


def test_glyph_double_click_only_edits_and_explicit_add_is_one_undo(window, app):
    item = window.glyphs.item(0)
    window.glyphs.itemDoubleClicked.emit(item)
    assert not window.project.screen_items
    assert window.glyph_edit_target == (window.active_resource().id, item.data(Qt.ItemDataRole.UserRole))
    window.preview_target.setCurrentIndex(2)
    rect = window.glyphs.visualItemRect(item)
    QTest.mouseClick(window.glyphs.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QTest.mouseDClick(window.glyphs.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    app.processEvents()
    assert not window.project.screen_items
    window.add_layout_glyph()
    assert len(window.project.screen_items) == 1
    assert window.project.screen_items[0].object_id == window.active_resource().id
    assert not window.project.screen_items[0].glyph_key
    window.undo_layout()
    assert not window.project.screen_items
    window.redo_layout()
    assert len(window.project.screen_items) == 1


class LocalDrop(QDropEvent):
    def source(self): return self.local_source


class LocalEnter(QDragEnterEvent):
    def source(self): return self.local_source


@pytest.mark.parametrize('canvas_name', ['layout_canvas','screen'])
def test_drop_real_mime_scaled_coordinates_snap_and_undo(window, app, canvas_name):
    window.preview_target.setCurrentIndex(2)
    window.layout_snap.setCurrentIndex(2)
    canvas=getattr(window,canvas_name)
    canvas.fit_to_view=False; canvas.zoom=2
    app.processEvents()
    mime=window.resources.mimeData([window.resources.currentItem()])
    assert mime.hasFormat(OBJECT_MIME)
    _,_,zoom,left,top=canvas.geometry_values()
    point=QPointF(left+5.5*zoom,top+7.5*zoom)
    enter=LocalEnter(point.toPoint(),Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    enter.local_source=window.resources
    canvas.dragEnterEvent(enter); assert enter.isAccepted()
    event=LocalDrop(point,Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    event.local_source=window.resources
    original=deepcopy(window.active_resource())
    canvas.dropEvent(event)
    assert event.isAccepted()
    node=deepcopy(window.project.screen_items[-1])
    assert (node['x'],node['y'])==(4,8)
    assert window._layout_selected==node['id']
    assert window.active_resource()==original
    window.layout_x.setValue(11)
    window.undo_layout(); assert window.project.screen_items[-1]['x']==4
    window.undo_layout(); assert not window.project.screen_items
    window.redo_layout(); assert window.project.screen_items[-1]==node


@pytest.mark.parametrize('failure',['stale','source','outside','invalid','removed'])
def test_rejected_drop_preserves_layout(window, app, failure):
    window.add_layout_glyph()
    canvas=window.layout_canvas
    app.processEvents()
    mime=window.resources.mimeData([window.resources.currentItem()])
    _,_,zoom,left,top=canvas.geometry_values()
    point=QPointF(left+4*zoom,top+4*zoom)
    source=window.resources
    if failure=='stale': window.mark_changed()
    elif failure=='source': source=None
    elif failure=='outside': point=QPointF(-20,-20)
    elif failure=='invalid': mime.setData(OBJECT_MIME,b'')
    elif failure=='removed': mime.setData(OBJECT_MIME,b'removed')
    before=deepcopy(window.project.screen_items); history=deepcopy(window._layout_undo)
    event=LocalDrop(point,Qt.DropAction.CopyAction,mime,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier)
    event.local_source=source
    canvas.dropEvent(event)
    assert window.project.screen_items==before and window._layout_undo==history
    if failure!='removed': assert not event.isAccepted()


def test_generation_restores_drop_targets(window,app):
    window.generate(); settle(app,window)
    assert window.layout_canvas.drop_enabled and window.screen.drop_enabled
    window.preview_target.setCurrentIndex(1)
    assert not window.screen.drop_enabled
    window.mark_changed()
    assert not window.layout_canvas.drop_enabled
