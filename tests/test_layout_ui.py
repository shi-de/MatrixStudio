from copy import deepcopy
import json
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QFileDialog
from test_ui import app, empty_window, window, settle
from fontstudio.core.engine import build_project
from fontstudio.project.storage import load_project
from fontstudio.ui.glyph_adjust import GlyphAdjustDialog


def test_fine_slider_steps(window):
    window.rfields['smoothing'].setValue(0.05)
    assert window.effects_sliders['smoothing'].value()==1
    window.effects_sliders['smoothing'].setValue(3)
    assert window.rfields['smoothing'].value()==pytest.approx(0.15)
    window.rfields['weight'].setValue(7)
    assert window.effects_sliders['weight'].value()==7
    window.reset_effects()
    assert window.rfields['weight'].value()==0


def test_dialog_transaction_inherit_and_actual_preview(window):
    original=deepcopy(window.project)
    d=GlyphAdjustDialog(window.project,0,window.active_glyph(),window)
    try:
        assert d.valid
        d.fields['pixel_size'].setValue(12)
        d.fields['smoothing'].setValue(0.05)
        d.refresh_preview()
        assert d.valid and d.setting_values()=={'pixel_size':12,'smoothing':0.05}
        assert window.project==original
        d.reset_to_resource()
        assert d.setting_values()=={}
        d.fields['offset_x'].setValue(1)
        d.accept()
        assert d.values=={'offset_x':1}
        assert window.project==original
    finally: d.deleteLater()


def test_apply_one_glyph_preserves_other_manual_edits(window,app,monkeypatch):
    first=window.active_glyph().key
    window.glyphs.setCurrentRow(1)
    second=window.active_glyph().key
    window.transform('invert')
    hand=deepcopy(window.active_glyph().pixels)
    signature=window.active_resource().overrides[second]['signature']
    window.glyphs.setCurrentRow(0)
    def apply(d):
        d.fields['pixel_size'].setValue(12)
        d.accept()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(GlyphAdjustDialog,'exec',apply)
    window.adjust_current_glyph()
    settle(app,window)
    assert not window.result.errors
    assert window.active_resource().glyph_settings[first]=={'pixel_size':12}
    assert window.active_resource().overrides[second]['signature']==signature
    assert next(g for g in window.active_built().glyphs if g.key==second).pixels==hand
    assert '独立调节' in window.editor_title.text()


def test_current_manual_edit_requires_confirmation(window,app,monkeypatch):
    window.transform('invert')
    original=deepcopy(window.project)
    def apply(d):
        d.fields['weight'].setValue(10)
        d.accept()
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(GlyphAdjustDialog,'exec',apply)
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k: QMessageBox.StandardButton.No)
    window.adjust_current_glyph()
    assert window.project==original
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k: QMessageBox.StandardButton.Yes)
    window.adjust_current_glyph()
    settle(app,window)
    assert not window.active_resource().overrides
    assert not window.result.errors


def test_layout_add_coordinates_duplicate_undo_save(window,app,tmp_path):
    before=deepcopy(window.active_glyph().pixels)
    window.add_layout_glyph()
    assert window.project.screen_layout_enabled and window.preview_target.currentIndex()==2
    assert window.canvas_tabs.currentIndex()==2 and window.layout_controls.isVisible()
    assert len(window.project.screen_items)==1
    window.layout_x.setValue(18)
    window.layout_y.setValue(9)
    assert window.project.screen_items[0]['x']==18
    assert window.screen.pixels==window.layout_canvas.pixels
    window.duplicate_layout_node()
    assert len(window.project.screen_items)==2 and window.project.screen_items[1]['x']==19
    window.delete_layout_node()
    assert len(window.project.screen_items)==1
    window.undo_layout()
    assert len(window.project.screen_items)==2
    window.redo_layout()
    assert len(window.project.screen_items)==1
    assert window.active_glyph().pixels==before
    window.project_path=tmp_path/'layout.fontproj'
    assert window.save()
    expected=deepcopy(window.project.screen_items)
    window.open_project(str(window.project_path))
    settle(app,window)
    assert window.project.screen_items==expected and window.preview_target.currentIndex()==2
    assert window.layout_canvas.pixels==window.screen.pixels
    assert not window._layout_undo


def test_layout_mouse_drag_and_keyboard(window,app):
    window.add_layout_glyph()
    app.processEvents()
    c=window.layout_canvas
    _,_,z,left,top=c.geometry_values()
    start=QPoint(round(left+3.5*z),round(top+3.5*z))
    end=QPoint(round(left+8.5*z),round(top+6.5*z))
    QTest.mousePress(c,Qt.MouseButton.LeftButton,pos=start)
    QTest.mouseMove(c,end)
    QTest.mouseRelease(c,Qt.MouseButton.LeftButton,pos=end)
    assert (window.project.screen_items[0]['x'],window.project.screen_items[0]['y'])==(5,3)
    QTest.keyClick(c,Qt.Key.Key_Right)
    window.canvas_tabs.setCurrentIndex(2)
    c.setFocus()
    QTest.keyClick(c,Qt.Key.Key_Down,Qt.KeyboardModifier.ShiftModifier)
    assert (window.project.screen_items[0]['x'],window.project.screen_items[0]['y'])==(6,11)
    QTest.keyClick(c,Qt.Key.Key_Z,Qt.KeyboardModifier.ControlModifier)
    assert window.project.screen_items[0]['y']==3
    QTest.keyClick(c,Qt.Key.Key_Delete)
    assert not window.project.screen_items
    window.undo_layout()
    assert len(window.project.screen_items)==1
    assert not window.test_messages


def test_layout_convert_matches_automatic_preview(window):
    window.preview_align.setCurrentIndex(1)
    expected=deepcopy(window.screen.pixels)
    window.convert_preview_layout()
    assert window.screen.pixels==expected
    assert window.project.screen_items
    window.preview_target.setCurrentIndex(0)
    assert not window.project.screen_layout_enabled and window.project.screen_items
    assert not window.layout_controls.isVisible()


def test_missing_layout_blocks_export_not_array_copy(window,monkeypatch):
    window.add_layout_glyph()
    window.project.screen_items[0]['resource_id']='removed'
    window.refresh_outputs()
    assert '缺失' in window.screen_info.text()
    assert 'const uint8_t' in window.code.toPlainText()
    window.copy_code()
    assert QApplication.clipboard().text()==window.code.toPlainText()
    window.export()
    assert '引用缺失' in window.test_messages[-1]
    window.export_u8g2()
    assert '不包含' in window.test_messages[-1]
    window.stale=True
    original=deepcopy(window.project.screen_items)
    window.move_layout_node(original[0]['id'],4,5)
    assert window.project.screen_items==original


def test_layout_export_ui_contains_table(window,app,tmp_path,monkeypatch):
    window.add_layout_glyph()
    window.layout_x.setValue(12)
    monkeypatch.setattr(QFileDialog,'getExistingDirectory',lambda *a,**k: str(tmp_path))
    window.export(per_glyph=True)
    settle(app,window)
    assert (tmp_path/(window.project.symbol+'_layout.h')).is_file()
    manifest=json.loads((tmp_path/(window.project.symbol+'.json')).read_bytes())
    assert manifest['screen_layout']['items'][0]['x']==12
    assert manifest['screen_layout']['items'][0]['array']
    assert not window.test_messages


def test_layout_conversion_rejects_out_of_range_without_changes(window):
    window.add_layout_glyph()
    original=deepcopy(window.project.screen_items)
    window.preview_text.setPlainText('\n'*1821 + window.active_glyph().key)
    window.convert_preview_layout()
    assert window.project.screen_items==original
    assert '坐标超出' in window.test_messages[-1]
    assert not build_project(window.project).errors


def test_dialog_preserves_large_saved_glyph_settings(window):
    key=window.active_glyph().key
    window.active_resource().glyph_settings[key]={'spacing':256,'offset_x':-700,'baseline':1200}
    original=deepcopy(window.project)
    d=GlyphAdjustDialog(window.project,0,window.active_glyph(),window)
    try:
        assert d.fields['spacing'].value()==256
        assert d.fields['offset_x'].value()==-700
        assert d.fields['baseline'].value()==1200
        assert d.setting_values()==original.resources[0].glyph_settings[key]
        assert window.project==original
    finally: d.deleteLater()


def test_layout_shortcut_does_not_undo_glyph_pixels(window,app):
    window.transform('invert')
    pixels=deepcopy(window.active_glyph().pixels)
    window.add_layout_glyph()
    window.layout_canvas.setFocus()
    QTest.keyClick(window.layout_canvas,Qt.Key.Key_Right)
    assert window.project.screen_items[0]['x']==1
    QTest.keyClick(window.layout_canvas,Qt.Key.Key_Z,Qt.KeyboardModifier.ControlModifier)
    assert window.project.screen_items[0]['x']==0
    assert window.active_glyph().pixels==pixels
    QTest.keyClick(window.layout_canvas,Qt.Key.Key_Y,Qt.KeyboardModifier.ControlModifier)
    assert window.project.screen_items[0]['x']==1
    assert window.active_glyph().pixels==pixels


def test_animation_preview_displays_frame_and_stops_on_generation(window, app):
    from fontstudio.core.screen_layout import compose_layout
    window.add_layout_glyph()
    glyph_pixels = deepcopy(window.active_glyph().pixels)
    window.project.screen_items[0]['animation'] = {
        'type': 'blink', 'delay_ms': 10_000, 'duration_ms': 100, 'repeat': 1, 'dx': 8, 'dy': 0}
    static = compose_layout(window.project, window.result).pixels
    window._animation_preview_active = True
    window._animation_snapshot = (deepcopy(window.project), deepcopy(window.result))
    window._animation_preview_time_ms = 0
    window._request_animation_frame()
    deadline = __import__('time').monotonic() + 5
    while window._animation_frame_pending and __import__('time').monotonic() < deadline:
        app.processEvents()
        QTest.qWait(5)
    assert window._animation_frame is not None
    assert window._animation_frame.pixels != static
    assert window.screen.pixels == window.layout_canvas.pixels == window._animation_frame.pixels
    assert window.active_glyph().pixels == glyph_pixels
    window.generate()
    settle(app, window)
    assert not window._animation_preview_active and window._animation_frame is None
    assert not window._animation_preview_timer.isActive()
    assert window.screen.pixels == static


def test_animation_dialog_apply_cancel_static_and_undo(window, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from fontstudio.ui.layout_animation_dialog import LayoutAnimationDialog
    window.add_layout_glyph()
    item = window.project.screen_items[0]
    original_pixels = deepcopy(window.active_glyph().pixels)

    def apply(dialog):
        dialog.effect.setCurrentIndex(dialog.effect.findData('slide'))
        dialog.delay.setValue(25)
        dialog.duration.setValue(400)
        dialog.dx.setValue(-6)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(LayoutAnimationDialog, 'exec', apply)
    window.edit_layout_animation()
    assert item['animation']['type'] == 'slide'
    assert item['animation']['delay_ms'] == 25 and item['animation']['dx'] == -6
    applied = deepcopy(item)
    monkeypatch.setattr(LayoutAnimationDialog, 'exec', lambda dialog: QDialog.DialogCode.Rejected)
    window.edit_layout_animation()
    assert item == applied
    window.undo_layout()
    assert 'animation' not in window.project.screen_items[0]
    window.redo_layout()
    assert window.project.screen_items[0]['animation'] == applied['animation']
    def set_static(dialog):
        dialog.effect.setCurrentIndex(dialog.effect.findData('static'))
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(LayoutAnimationDialog, 'exec', set_static)
    window.edit_layout_animation()
    assert 'animation' not in window.project.screen_items[0]
    assert window.active_glyph().pixels == original_pixels
    assert not window.test_messages


def _wait_animation_frame(window, app):
    import time
    deadline = time.monotonic() + 5
    while window._animation_frame_pending and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(5)
    app.processEvents()
    assert not window._animation_frame_pending


def test_animation_pause_resume_step_scrub_and_stale_callback(window, app):
    window.add_layout_glyph()
    window.project.screen_items[0]['animation'] = {
        'type': 'reveal', 'delay_ms': 0, 'duration_ms': 1000, 'repeat': 1, 'dx': 0, 'dy': 0}
    window.toggle_layout_animation()
    assert window._animation_preview_running
    window.toggle_layout_animation()
    assert not window._animation_preview_running
    window.step_layout_animation_preview()
    _wait_animation_frame(window, app)
    assert window._animation_preview_time_ms == 100
    window.layout_animation_slider.setValue(234)
    _wait_animation_frame(window, app)
    assert window._animation_preview_time_ms == 2340
    old_request = window._animation_frame_request
    old_frame = window._animation_frame
    window.stop_layout_animation_preview()
    window._animation_frame_ready(old_request, 9000, old_frame, '')
    assert not window._animation_preview_active
    assert window._animation_frame is None
    assert window._animation_preview_time_ms == 0


def test_animation_manifest_keeps_mixed_font_and_image_nodes(window, app, tmp_path):
    from PIL import Image
    from fontstudio.core.engine import file_hash
    from fontstudio.core.model import Resource
    from fontstudio.exporters.raw import render_bundle

    image_path = tmp_path / 'icon.png'
    Image.new('L', (8, 8), 0).save(image_path)
    image = Resource(id='animation-icon', name='图标', kind='image', image_path=str(image_path),
                     image_hash=file_hash(image_path), width=8, height=8)
    window.project.resources.append(image)
    window.generate()
    settle(app, window)
    font = window.active_resource()
    key = window.active_glyph().key
    window.project.screen_items = [
        window._new_layout_node(font.id, key, 0, 0),
        window._new_layout_node(image.id, image.id, 20, 0),
    ]
    window.project.screen_layout_enabled = True
    window.project.screen_items[0]['animation'] = {
        'type': 'reveal', 'delay_ms': 0, 'duration_ms': 500, 'repeat': 1, 'dx': 0, 'dy': 0}
    window.project.screen_items[1]['animation'] = {
        'type': 'blink', 'delay_ms': 50, 'duration_ms': 300, 'repeat': 2, 'dx': 0, 'dy': 0}
    files = render_bundle(window.project, window.result)
    manifest = json.loads(files[window.project.symbol + '.json'])
    items = manifest['screen_layout']['items']
    assert [item['resource_id'] for item in items] == [font.id, image.id]
    assert [item['animation']['type'] for item in items] == ['reveal', 'blink']
    assert all(item['glyph_index'] is not None for item in items)
    assert window.active_glyph().pixels == window.result.resources[window.current_resource_index].glyphs[0].pixels
def test_animation_failure_limit_and_lifecycle_stops(window, app, monkeypatch):
    from copy import deepcopy
    from fontstudio.core.model import Resource

    window.add_layout_glyph()
    window._animation_preview_active = True
    window._animation_snapshot = (deepcopy(window.project), deepcopy(window.result))
    window._animation_frame_pending = True
    window._animation_frame_request = 4
    window._animation_frame_ready(4, 100, None, 'ValueError: render failed')
    assert not window._animation_preview_active
    assert not window._animation_preview_timer.isActive()
    assert '动画帧渲染失败' in window.test_messages[-1]

    window.layout_animation_slider.setValue(6000)
    window.toggle_layout_animation()
    assert window._animation_preview_time_ms == 60_000
    assert not window._animation_preview_running
    assert not window._animation_preview_timer.isActive()
    window.stop_layout_animation_preview()

    window.toggle_layout_animation()
    window.preview_mode_changed(0)
    assert not window._animation_preview_active
    assert not window._animation_preview_timer.isActive()

    window.project.resources.append(Resource(id='second', name='Second'))
    window.refresh_resources()
    window.toggle_layout_animation()
    window.select_resource(1)
    assert not window._animation_preview_active
    assert not window._animation_preview_timer.isActive()

    window.toggle_layout_animation()
    window.install_project()
    assert not window._animation_preview_active
    assert not window._animation_preview_timer.isActive()
    settle(app, window)

    class Event:
        accepted = False
        ignored = False
        def accept(self): self.accepted = True
        def ignore(self): self.ignored = True

    window.toggle_layout_animation()
    monkeypatch.setattr(window, 'confirm_leave', lambda: True)
    event = Event()
    window.closeEvent(event)
    assert event.accepted and not event.ignored
    assert not window._animation_preview_active
    assert not window._animation_preview_timer.isActive()

def test_layout_canvas_tab_exit_and_reentry_resets_mode_lifecycle(window):
    window.add_layout_glyph()
    assert window.preview_target.currentIndex() == 2
    assert window.project.screen_layout_enabled
    window.canvas_tabs.setCurrentIndex(0)
    assert window.preview_target.currentIndex() == 0
    assert not window.project.screen_layout_enabled
    window.canvas_tabs.setCurrentIndex(2)
    assert window.preview_target.currentIndex() == 2
    assert window.project.screen_layout_enabled
    assert window.layout_controls.isVisible()
    assert not window.test_messages
