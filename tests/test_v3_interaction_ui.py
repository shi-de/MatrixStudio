"""Regression coverage for V3 preview/apply boundaries and workspace returns."""
import io
import os
from copy import deepcopy

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PIL import Image
from PySide6.QtWidgets import QApplication
from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.v3.model import Element, ImageSource, ImageParameters, Rect, FontSource


@pytest.fixture
def workbench(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MemoryWorkbench(config_dir=tmp_path / 'settings')
    window.resize(850, 560)
    window.show()
    app.processEvents()
    stream = io.BytesIO()
    Image.new('RGB', (8, 8), 'white').save(stream, 'PNG')
    element = Element.image_element('preview', ImageSource.from_bytes(stream.getvalue()),
                                    ImageParameters(base_width=8, base_height=8))
    window.session.create(element, Rect(1, 1, 8, 8))
    window.refresh()
    yield window, app
    window.cancel_draft()
    window.session.mark_saved(window.session.document)
    window.close()
    app.processEvents()


def test_settings_draft_survives_workspace_sidebar_and_refresh(workbench):
    window, app = workbench
    window.navigate(2)
    panel = window.animation_preview
    selection = window.session.selection
    document = deepcopy(window.session.document)
    revision = window.session.revision
    window.canvas.zoom = 5
    panel.effect.setCurrentIndex(panel.effect.findData('slide'))
    panel.delay.setText('125')
    panel.dx.setValue(-7)
    panel.buffer_mode.setCurrentIndex(panel.buffer_mode.findData('page'))
    window.navigate(0)
    window.navigation.set_expanded(False)
    window.navigate(1)
    window.navigate(2)
    window.refresh()
    app.processEvents()
    assert panel.effect.currentData() == 'slide'
    assert panel.delay.text() == '125' and panel.dx.value() == -7
    assert panel.buffer_mode.currentData() == 'page'
    assert '未应用草稿' in panel.draft_note.text()
    assert window.session.document == document and window.session.revision == revision
    assert window.session.selection == selection and window.canvas.zoom == 5


def test_refresh_draft_preview_does_not_commit_and_apply_is_one_undo(workbench):
    window, app = workbench
    window.navigate(2)
    panel = window.animation_preview
    before = deepcopy(window.session.document)
    revision = window.session.revision
    panel.buffer_mode.setCurrentIndex(panel.buffer_mode.findData('page'))
    panel.preview_refresh.click()
    assert panel.snapshot is not None and panel._refresh_preview_config.buffer_mode == 'page'
    assert '未应用到工程' in panel.status.text()
    assert window.session.document == before and window.session.revision == revision
    panel._advance_refresh()
    assert panel.refresh_region[3] == 8
    panel.apply_refresh.click()
    assert window._screen().refresh.buffer_mode == 'page'
    assert window.session.undo()
    assert window.session.document == before


def test_source_and_invalid_refresh_reasons_visible_before_submission(workbench, tmp_path):
    window, app = workbench
    window.new_text()
    window._new_source = FontSource(str(tmp_path / 'missing.ttf'), '0' * 64)
    window.draft_text.setPlainText('A')
    assert '来源不可用' in window.font_note.text() and '重新选择' in window.font_note.text()
    window.cancel_draft()
    window.navigate(2)
    panel = window.animation_preview
    panel.use_tiles.setChecked(True)
    assert '组合不可用' in panel.refresh_note.text()
    assert 'u8x8' in panel.refresh_note.text() and 'SSD1306' in panel.refresh_note.text()
    assert panel.apply_refresh.objectName() == 'primary'
    assert window.cancel_button.objectName() == 'danger'


def test_animation_draft_preview_is_noncommitting_and_apply_is_undoable(workbench):
    window, app = workbench
    window.navigate(2)
    panel = window.animation_preview
    before = deepcopy(window.session.document)
    revision = window.session.revision
    panel.effect.setCurrentIndex(panel.effect.findData('slide'))
    panel.delay.setText('40')
    panel.dx.setValue(3)
    panel.preview_effect.click()
    assert any(effect.type == 'slide' for _, _, effect in panel.events)
    assert '未应用到工程' in panel.status.text()
    assert window.session.document == before and window.session.revision == revision
    panel.apply_effect.click()
    assert window._screen().instances[window.session.selection[1]].animation.type == 'slide'
    assert window.session.undo() and window.session.document == before

def test_v3_icons_spin_buttons_and_animation_canvas(workbench):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QStyle, QStyleOptionSpinBox
    from PySide6.QtTest import QTest
    window, app = workbench
    assert not window.windowIcon().isNull()
    assert [button.text() for button in window.navigation.buttons] == ["OLED 布局", "字节 / 导出", "动画预览"]
    assert all(not button.icon().isNull() for button in window.navigation.buttons)
    window.navigate(2)
    app.processEvents()
    spin = window.animation_preview.duration
    spin.setValue(10)
    spin.ensurePolished()
    option = QStyleOptionSpinBox()
    option.initFrom(spin)
    option.rect = spin.rect()
    rect = spin.style().subControlRect(QStyle.ComplexControl.CC_SpinBox, option,
                                       QStyle.SubControl.SC_SpinBoxUp, spin)
    before = spin.value()
    QTest.mouseClick(spin, Qt.MouseButton.LeftButton, pos=rect.center())
    app.processEvents()
    assert spin.value() == before + 1
    window.navigate(2)
    app.processEvents()
    assert window.animation_preview.canvas.minimumHeight() >= 220


def create_text(window):
    window.new_text()
    if window._new_source is None:
        pytest.skip('system font unavailable')
    window.draft_text.setPlainText('AB')
    window.create_and_place()
    assert not window._creating
    return window._selected_element().id


def test_text_actions_leave_no_empty_or_retired_page(workbench):
    window, app = workbench
    eid = create_text(window)
    selection = window.session.selection
    window.canvas.zoom = 3
    window.edit_selected_text()
    window.draft_text.setPlainText('BA')
    window.apply_action.click()
    app.processEvents()
    assert window.session.document.elements[eid].text == 'BA'
    assert window.tabs.currentIndex() == 0 and window.session.draft is None
    assert window.session.selection == selection and window.canvas.zoom == 3
    window.edit_selected_text()
    before = deepcopy(window.session.document)
    window.draft_text.setPlainText('discard')
    window.cancel_button.click()
    assert window.tabs.currentIndex() == 0 and window.session.document == before
    window.tabs.setCurrentIndex(1)
    assert window.tabs.currentIndex() == 0
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == [
        'OLED 布局', '元素编辑', '字节 / 导出', '动画预览']
    window.new_text()
    window.draft_text.setPlainText('C')
    window.create_actions[1].click()
    assert window.tabs.currentIndex() == 0 and not window._creating


def test_advanced_apply_cancel_and_failed_apply_window_lifecycle(workbench, monkeypatch):
    window, app = workbench
    eid = create_text(window)
    window.edit_advanced()
    before = deepcopy(window.session.document)
    window.advanced.controls['offset_x'].inherit.setChecked(False)
    window.advanced.controls['offset_x'].spin.setValue(1)
    window.advanced.cancel_button.click()
    assert not window.advanced_window.isVisible() and not window.advanced.active
    assert window.session.document == before
    window.edit_advanced()
    window.advanced.controls['offset_x'].inherit.setChecked(False)
    window.advanced.controls['offset_x'].spin.setValue(1)
    window.advanced.apply_button.click()
    assert not window.advanced_window.isVisible() and not window.advanced.active
    assert window.session.document.elements[eid].glyph_settings['A']['offset_x'] == 1
    window.edit_advanced()
    monkeypatch.setattr(window.advanced, 'apply', lambda: False)
    window.advanced.apply_button.click()
    assert window.advanced_window.isVisible() and window.advanced.active
    window.advanced.cancel_button.click()


def test_wheel_cannot_edit_values_but_spin_buttons_and_sliders_work(workbench):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    window, app = workbench
    create_text(window)
    window.edit_advanced()
    control = window.advanced.controls['offset_x']
    control.inherit.setChecked(False)
    for widget in (control.spin, control.slider, window.advanced.scope,
                   window.animation_preview.duration):
        old = widget.currentIndex() if hasattr(widget, 'currentIndex') else widget.value()
        widget.setFocus()
        event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))),
                            QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        app.sendEvent(widget, event)
        assert (widget.currentIndex() if hasattr(widget, 'currentIndex') else widget.value()) == old
    control.spin.stepUp()
    assert control.spin.value() == 1
    control.slider.setValue(3)
    assert control.spin.value() == 3
    scroll = window.advanced.parameter_scroll
    scroll.resize(scroll.width(), 160)
    app.processEvents()
    bar = scroll.verticalScrollBar()
    bar.setValue(bar.minimum())
    old = control.spin.value()
    event = QWheelEvent(QPointF(5, 5), QPointF(control.spin.mapToGlobal(QPoint(5, 5))),
                        QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    app.sendEvent(control.spin, event)
    assert control.spin.value() == old
    assert bar.value() > bar.minimum()
    window.advanced.cancel_button.click()


def test_pixel_slider_ranges_follow_cell_and_keep_existing_values(workbench):
    from dataclasses import replace
    window, app = workbench
    eid = create_text(window)
    window.edit_advanced()
    advanced = window.advanced
    assert (advanced.controls['baseline'].slider.minimum(), advanced.controls['baseline'].slider.maximum()) == (0, 16)
    assert advanced.controls['offset_x'].slider.maximum() == 16
    advanced.scope.setCurrentIndex(1)
    advanced.controls['height'].spin.setValue(24)
    assert advanced.controls['baseline'].slider.maximum() == 24
    advanced.controls['width'].spin.setValue(32)
    assert advanced.controls['offset_x'].slider.maximum() == 32
    assert advanced.controls['threshold'].slider.maximum() == 255
    advanced.controls['offset_x'].spin.setValue(-100)
    advanced.load_controls()
    assert advanced.controls['offset_x'].spin.value() == -100
    assert advanced.controls['offset_x'].slider.minimum() == -100
    window.advanced.cancel_button.click()


def test_image_numbering_and_split_short_names(workbench, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from fontstudio.v3.canvas import CanvasService
    from fontstudio.ui.v3_image import ImageDraftProcessingDialog
    window, app = workbench
    path = tmp_path / 'very-long-original-image-name.png'
    Image.new('RGB', (4, 4), 'white').save(path)
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *args: (str(path), ''))
    window.choose_image()
    assert window._image_element.name == '图片1'
    dialog = ImageDraftProcessingDialog(window._image_element, window)
    despeckle = dialog.parameter_controls['despeckle']
    assert despeckle.slider.maximum() == 2
    dialog.keep_ratio.setChecked(False)
    dialog.fields['base_width'].setValue(16)
    dialog.fields['base_height'].setValue(16)
    assert despeckle.slider.maximum() == 8
    despeckle.spin.setValue(16)
    assert despeckle.spin.value() == despeckle.slider.maximum() == 16
    dialog.reject()
    window.commit_image(library_only=True)
    window.choose_image()
    assert window._image_element.name == '图片2'
    window.cancel_draft()
    create_text(window)
    ids = CanvasService(window.session).split_text_instance(window.session.selection[1])
    screen = window._screen()
    assert [window.session.document.elements[screen.instances[iid].element_id].name for iid in ids] == ['单字1 · A', '单字2 · B']
