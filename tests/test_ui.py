from __future__ import annotations
from copy import deepcopy
import json
import os
from pathlib import Path
import time

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
import pytest
from fontstudio.core.engine import build_project, file_hash
from fontstudio.core.model import Resource
from fontstudio.core.packing import pack
from fontstudio.exporters.raw import render_bundle
from fontstudio.project.storage import load_project
from fontstudio.ui.window import MainWindow


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def settle(app, window):
    limit = time.monotonic()+30
    while time.monotonic() < limit:
        app.processEvents()
        QTest.qWait(10)
        if window.result is not None and window.job is None:
            return
    raise AssertionError('后台构建未完成')


@pytest.fixture
def empty_window(app, monkeypatch):
    messages = []
    monkeypatch.setattr(MainWindow, 'error', lambda self, message: messages.append(message))
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Yes)
    widget = MainWindow()
    widget.show()
    settle(app, widget)
    assert not messages, messages
    assert not widget.result.errors, widget.result.errors
    widget.test_messages = messages
    yield widget
    if widget.job:
        widget.cancel_job()
        settle(app, widget)
    widget.dirty = False
    widget.close()
    app.processEvents()


@pytest.fixture
def window(empty_window, app):
    widget = empty_window
    widget.rfields['text'].setPlainText('安全头盔 0123456789.-°C%')
    widget.generate()
    settle(app, widget)
    assert not widget.result.errors
    widget.dirty = False
    return widget


def test_default_font_build_and_pixel_byte_mapping(window):
    assert window.glyphs.count() >= 10
    glyph = window.active_glyph()
    window.locate_pixel(0, 0)
    assert '位' in window.position_label.text()
    window.locate_byte(0)
    assert window.canvas.highlight
    assert len(pack(glyph.pixels, window.project.layout)) == window.byte_list.count()
    window.toggle_scan()
    window.scan_step()
    assert len(window.canvas.highlight) == 1
    window.toggle_scan()


def test_mouse_edit_undo_project_reopen_export(window, app, tmp_path):
    glyph = window.active_glyph()
    initial = deepcopy(glyph.pixels)
    width, height, zoom, left, top = window.canvas.geometry_values()
    button = Qt.MouseButton.RightButton if initial[0][0] else Qt.MouseButton.LeftButton
    QTest.mouseClick(window.canvas, button, pos=QPoint(left+zoom//2, top+zoom//2))
    changed = deepcopy(window.active_glyph().pixels)
    assert changed[0][0] != initial[0][0]
    assert window.active_resource().overrides
    window.undo()
    assert window.active_glyph().pixels == initial
    window.redo()
    assert window.active_glyph().pixels == changed
    before = render_bundle(window.project, window.result)
    window.project_path = tmp_path/'项目.fontproj'
    assert window.save()
    loaded = load_project(window.project_path)
    after_result = build_project(loaded)
    assert not after_result.errors
    assert after_result.resources[0].glyphs[0].pixels == changed
    assert render_bundle(loaded, after_result) == before
    window.open_project(str(window.project_path))
    settle(app, window)
    assert window.active_glyph().pixels == changed


def test_changed_parameters_block_export_and_discard_overlay(window, app):
    window.transform('invert')
    window.rfields['pixel_size'].setValue(13)
    assert window.stale
    assert not window.canvas.isEnabled()
    window.export()
    assert '先生成' in window.test_messages[-1]
    window.generate()
    settle(app, window)
    assert not window.active_resource().overrides
    assert not window.stale


def test_image_import_save_and_transform(window, app, tmp_path):
    from PIL import Image
    source = tmp_path/'icon.png'
    image = Image.new('RGBA', (13, 17), (255,255,255,0))
    image.putpixel((0, 0), (0,0,0,255))
    image.save(source)
    resource = Resource(id='icon', name='图标', kind='image', image_path=str(source), image_hash=file_hash(source), width=13, height=17)
    window.project.resources.append(resource)
    window.current_resource_index = 1
    window.refresh_resources()
    window.load_fields()
    window.mark_changed()
    window.generate()
    settle(app, window)
    assert window.active_glyph().pixels[0][0] == 1
    window.canvas.selection = (0, 0, 2, 2)
    window.transform('mirror_x')
    assert window.active_glyph().pixels[0][2] == 1
    window.undo()
    assert window.active_glyph().pixels[0][0] == 1
    assert not window.test_messages


def test_export_dialog_runs_background_job(window, app, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: str(tmp_path))
    window.export()
    settle(app, window)
    assert (tmp_path/(window.project.symbol+'.bin')).exists()
    assert (tmp_path/(window.project.symbol+'.c')).exists()
    assert not window.test_messages


def test_resource_switch_preserves_edits(window, app):
    window.transform('invert')
    edited = deepcopy(window.active_glyph().pixels)
    window.add_resource('font')
    window.generate()
    settle(app, window)
    window.resources.setCurrentRow(0)
    assert window.active_glyph().pixels == edited


def test_layout_preview_reports_missing_characters(window):
    window.preview_text.setPlainText('安全Ω')
    assert '缺字' in window.screen_info.text()
    assert not window.stale


def test_cancel_background_job_preserves_ui(window, app):
    def work(cancel):
        while not cancel():
            time.sleep(0.005)
        raise InterruptedError()
    window.run_job(work, lambda data: pytest.fail('取消任务不应成功'), 'test cancellation')
    window.cancel_job()
    settle(app, window)
    assert window.body.isEnabled()
    assert '已取消' in window.test_messages[-1]


def test_reselect_same_source_refreshes_identity(window, app, monkeypatch):
    resource = window.active_resource()
    actual = file_hash(resource.font_path)
    resource.font_hash = '0'*64
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **kw: (resource.font_path, ''))
    window.choose_font()
    assert window.sync_fields()
    assert window.active_resource().font_hash == actual
    assert not window._reselected_sources
    window._reselected_sources.add('image_path')
    window.install_project()
    settle(app, window)
    assert not window._reselected_sources


def test_desktop_open_rejects_values_without_silent_clamp(window, tmp_path):
    from fontstudio.project.storage import save_project
    original = window.project
    project = deepcopy(original)
    project.resources[0].width = 513
    path = tmp_path/'oversized.fontproj'
    save_project(project, path)
    window.open_project(str(path))
    assert window.project is original
    assert '超出桌面编辑范围' in window.test_messages[-1]


def wait_preview(app, window):
    limit = time.monotonic()+8
    while time.monotonic() < limit:
        app.processEvents()
        QTest.qWait(20)
        if not window.stale and window.job is None and not window.preview_timer.isActive():
            return
    raise AssertionError('自动预览没有完成')


def test_typing_and_font_size_update_without_generate_click(window, app):
    before = deepcopy(window.active_glyph().pixels)
    window.rfields['pixel_size'].setValue(12)
    assert window.stale
    wait_preview(app, window)
    assert window.active_glyph().pixels != before
    window.rfields['text'].setPlainText('矿山ABC')
    wait_preview(app, window)
    assert window.preview_text.toPlainText() == '矿山ABC'
    assert window.project.preview_text == '矿山ABC'
    assert {'矿', '山', 'A', 'B', 'C'} <= {g.key for g in window.active_built().glyphs}
    assert not window.test_messages


def test_preview_target_and_exact_square_pixel_zoom(window):
    window.preview_target.setCurrentIndex(1)
    assert window.screen.pixels == window.active_glyph().pixels
    window.glyphs.setCurrentRow(1)
    assert window.screen.pixels == window.active_glyph().pixels
    for scale in (1, 2, 4):
        window.screen_zoom.setCurrentIndex(window.screen_zoom.findData(scale))
        width, height, zoom, left, top = window.screen.geometry_values()
        assert zoom == scale
        assert (width*zoom)/(height*zoom) == width/height
    window.screen_zoom.setCurrentIndex(0)
    width, height, zoom, left, top = window.screen.geometry_values()
    assert width*zoom <= window.screen.width()
    assert height*zoom <= window.screen.height()


def test_alignment_moves_actual_framebuffer(window):
    window.preview_text.setPlainText('安')
    starts = []
    for index in (0, 1, 2):
        window.preview_align.setCurrentIndex(index)
        starts.append(min(x for row in window.screen.pixels for x, pixel in enumerate(row) if pixel))
    assert starts[0] < starts[1] < starts[2]
    assert not window.stale


def test_transform_button_updates_editor_screen_code_and_thumbnail(window):
    from PySide6.QtWidgets import QPushButton
    window.preview_target.setCurrentIndex(1)
    original = deepcopy(window.active_glyph().pixels)
    code = window.code.toPlainText()
    icon_key = window.glyphs.currentItem().icon().cacheKey()
    invert = next(button for button in window.findChildren(QPushButton) if button.text() == '反色')
    QTest.mouseClick(invert, Qt.MouseButton.LeftButton)
    expected = [[1-pixel for pixel in row] for row in original]
    assert window.active_glyph().pixels == expected
    assert window.screen.pixels == expected
    assert window.canvas.pixels == expected
    assert window.code.toPlainText() != code
    assert window.glyphs.currentItem().icon().cacheKey() != icon_key
    window.undo()
    assert window.screen.pixels == original


def test_symmetric_transform_explains_unchanged_result(window):
    window.edit_pixels([[0]*16 for _ in range(16)])
    window.transform('mirror_x')
    assert '像素没有变化' in window.statusBar().currentMessage()
    assert not window.test_messages


def test_search_uses_codepoints_and_clears_editor_for_no_match(window):
    assert not window.glyphs.item(0).icon().isNull()
    window.glyph_search.setText('U+5B89')
    assert window.active_glyph().key == '安'
    assert sum(not window.glyphs.item(i).isHidden() for i in range(window.glyphs.count())) == 1
    window.glyph_search.setText('not-in-character-set')
    assert window.active_glyph() is None
    assert not window.canvas.isEnabled()
    assert not window.transform_controls.isEnabled()
    window.glyph_search.clear()
    assert window.active_glyph() is not None


def test_common_size_updates_cell_font_baseline_and_keeps_selection(window, app):
    window.glyphs.setCurrentRow(1)
    key = window.active_glyph().key
    index = 4  # 24×24 in the common-size menu
    window.size_preset.setCurrentIndex(index)
    window.apply_size(index)
    wait_preview(app, window)
    resource = window.active_resource()
    assert window.active_glyph().key == key
    assert (resource.width, resource.height, resource.pixel_size, resource.baseline) == (24, 24, 22, 22)


def test_auto_preview_never_discards_manual_pixels_or_opens_prompt(window, app, monkeypatch):
    prompts = []
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: prompts.append(a) or QMessageBox.StandardButton.Yes)
    window.transform('invert')
    pixels = deepcopy(window.active_glyph().pixels)
    window.rfields['pixel_size'].setValue(13)
    QTest.qWait(800)
    app.processEvents()
    assert not prompts
    assert window.stale and window.job is None
    assert window.active_glyph().pixels == pixels
    assert window.active_resource().overrides
    assert '手工修改' in window.notice.text()
    window.generate()
    settle(app, window)
    assert len(prompts) == 1
    assert not window.stale


def test_preview_missing_text_can_be_added_and_rendered(window, app):
    window.preview_text.setPlainText('矿山')
    assert not window.preview_follow.isChecked()
    assert '缺字' in window.screen_info.text()
    assert window.include_preview_button.isVisible()
    window.include_preview_text()
    settle(app, window)
    assert {'矿', '山'} <= {g.key for g in window.active_built().glyphs}
    assert '缺字' not in window.screen_info.text()
    assert not window.include_preview_button.isVisible()


def test_copy_code_and_collapsible_output(window, app):
    window.output_toggle.setChecked(False)
    assert not window.output_tabs.isVisible()
    window.copy_code()
    assert window.output_tabs.isVisible()
    assert window.output_tabs.currentWidget() is window.code
    assert app.clipboard().text() == window.code.toPlainText()


def test_grid_baseline_and_editor_zoom_change_rendering(window, app):
    before = window.canvas.grab().toImage()
    window.grid_check.setChecked(False)
    window.baseline_check.setChecked(False)
    app.processEvents()
    after = window.canvas.grab().toImage()
    assert before != after
    assert not window.canvas.grid and not window.canvas.show_baseline
    window.canvas_zoom.setCurrentIndex(window.canvas_zoom.findData(8))
    assert window.canvas.geometry_values()[2] == 8


def test_fast_stroke_fills_crossed_pixels_and_eraser_works(window):
    window.edit_pixels([[0]*16 for _ in range(16)])
    width, height, zoom, left, top = window.canvas.geometry_values()
    start = QPoint(round(left+zoom/2), round(top+zoom/2))
    end = QPoint(round(left+15*zoom+zoom/2), round(top+zoom/2))
    QTest.mousePress(window.canvas, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseRelease(window.canvas, Qt.MouseButton.LeftButton, pos=end)
    assert window.active_glyph().pixels[0] == [1]*16
    window.eraser.setChecked(True)
    QTest.mouseClick(window.canvas, Qt.MouseButton.LeftButton, pos=start)
    assert window.active_glyph().pixels[0][0] == 0


def test_image_threshold_updates_automatically(window, app, tmp_path):
    from PIL import Image
    source = tmp_path/'gray.png'
    Image.new('L', (13, 17), 160).save(source)
    window.project.resources.append(Resource(id='gray', kind='image', image_path=str(source),
        image_hash=file_hash(source), width=13, height=17, threshold=128))
    window.current_resource_index = 1
    window.refresh_resources()
    window.load_fields()
    window.mark_changed()
    wait_preview(app, window)
    assert not any(pixel for row in window.active_glyph().pixels for pixel in row)
    window.rfields['threshold'].setValue(200)
    wait_preview(app, window)
    assert all(pixel for row in window.active_glyph().pixels for pixel in row)
    image = window.canvas.raster()
    assert (image.width(), image.height()) == (13, 17)
    assert all(image.pixelIndex(x, y) == 1 for y in range(17) for x in range(13))


@pytest.mark.parametrize('size', [(1366, 820), (1100, 720), (1024, 700)])
def test_generation_export_and_preview_remain_visible_at_laptop_sizes(window, app, size):
    from PySide6.QtCore import QRect
    window.resize(*size)
    app.processEvents()
    assert window.width() == size[0] and window.height() == size[1]
    viewport = QRect(0, 0, *size)
    for widget in (window.generate_button, window.export_button, window.screen, window.canvas):
        bounds = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
        assert viewport.contains(bounds), (widget, bounds, viewport)
    assert window.screen.width() >= 110 and window.screen.height() >= 90


def test_loaded_size_preset_and_custom_dimensions_match_fields(window):
    assert window.size_preset.currentData() == (16, 16)
    resource = window.active_resource()
    resource.width, resource.height = 24, 24
    window.load_fields()
    assert window.size_preset.currentData() == (24, 24)
    resource.width, resource.height = 13, 17
    window.load_fields()
    assert window.size_preset.currentData() is None


def test_custom_screen_dimensions_require_apply_then_redraw_without_generation(window):
    window.auto_preview.setChecked(False)
    window.screen_w.setValue(96)
    window.screen_h.setValue(32)
    assert (window.project.screen_width, window.project.screen_height) == (128, 64)
    window.apply_custom_screen_size()
    assert (len(window.screen.pixels[0]), len(window.screen.pixels)) == (96, 32)
    assert '96×32' in window.screen_info.text()
    assert '旧结果待更新' in window.screen_info.text()
    assert window.stale
    assert not window.preview_timer.isActive()


def test_current_glyph_disables_layout_only_controls(window):
    controls = (window.preview_align, window.preview_text, window.preview_follow, window.screen_w, window.screen_h)
    window.preview_target.setCurrentIndex(1)
    assert all(not control.isEnabled() for control in controls)
    window.preview_target.setCurrentIndex(0)
    assert all(control.isEnabled() for control in controls)


def test_fit_preview_uses_uniform_integer_enlargement(window):
    from fontstudio.ui.canvas import PixelCanvas
    canvas = PixelCanvas(editable=False)
    canvas.resize(347, 191)
    canvas.set_pixels([[0]*128 for _ in range(64)])
    assert canvas.geometry_values()[2] == 2
    canvas.resize(110, 90)
    width, height, zoom, left, top = canvas.geometry_values()
    assert 0 < zoom < 1
    assert width*zoom <= canvas.width() and height*zoom <= canvas.height()
    assert (width*zoom)/(height*zoom) == 2


def test_per_glyph_target_previews_copies_and_exports_independent_arrays(window, app, tmp_path, monkeypatch):
    window.export_target.setCurrentIndex(2)
    assert not window.stale
    assert '个独立数组' in window.export_info.text()
    code = window.code.toPlainText()
    assert 'fontstudio_assets_r0_u5B89[32]' in code
    assert '"安" U+5B89' in code
    assert 'fontstudio_assets_data[]' not in code
    window.copy_code()
    assert app.clipboard().text() == code
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: str(tmp_path))
    window.export_selected()
    settle(app, window)
    exported = (tmp_path/'fontstudio_assets.c').read_text(encoding='utf-8')
    assert exported.replace('#include "fontstudio_assets.h"', '#include <stdint.h>') == code
    manifest = json.loads((tmp_path/'fontstudio_assets.json').read_text(encoding='utf-8'))
    assert len(manifest['glyphs']) == window.glyphs.count()
    assert manifest['glyphs'][0]['array'] == 'fontstudio_assets_r0_u5B89'
    window.export_target.setCurrentIndex(0)
    assert window.code.toPlainText() == code
    assert not window.test_messages


def test_switching_to_per_glyph_keeps_stale_export_blocked(window, app, tmp_path, monkeypatch):
    window.auto_preview.setChecked(False)
    window.rfields['width'].setValue(24)
    window.export_target.setCurrentIndex(2)
    assert window.stale and '旧结果' in window.export_info.text()
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: pytest.fail('stale export opened directory dialog'))
    window.export_selected()
    assert '先生成' in window.test_messages[-1]


def test_startup_has_no_prefilled_text_or_supplements(empty_window, app):
    widget = empty_window
    assert widget.rfields['text'].toPlainText() == ''
    assert widget.rfields['extra_text'].text() == ''
    assert widget.preview_text.toPlainText() == ''
    assert widget.project.preview_text == ''
    assert widget.glyphs.count() == 0
    assert widget.code.toPlainText() == ''
    assert widget.state_label.text() == '等待输入'
    assert widget.output_tabs.currentWidget() is widget.code
    assert widget.output_tabs.tabText(widget.output_tabs.indexOf(widget.code)) == 'C 数组'
    assert widget.export_target.currentIndex() == 2
    assert not widget.canvas.isEnabled()
    assert not widget.dirty and not widget.result.errors
    app.clipboard().setText('keep clipboard')
    widget.copy_code()
    assert app.clipboard().text() == 'keep clipboard'


def test_clear_input_returns_to_empty_and_new_project_stays_blank(window, app, monkeypatch):
    window.rfields['text'].clear()
    wait_preview(app, window)
    assert window.glyphs.count() == 0 and not window.result.errors
    assert window.code.toPlainText() == '' and window.preview_text.toPlainText() == ''
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Discard)
    window.new_project()
    settle(app, window)
    assert window.rfields['text'].toPlainText() == window.rfields['extra_text'].text() == ''
    assert window.preview_text.toPlainText() == ''
    window.add_resource('font')
    wait_preview(app, window)
    assert window.rfields['text'].toPlainText() == window.rfields['extra_text'].text() == ''


def test_array_preview_is_independent_of_export_target(window, app):
    expected = window.code.toPlainText()
    assert '#include "fontstudio_assets.h"' not in expected
    assert '#include <stdint.h>' in expected
    for index in (0, 1, 2):
        window.export_target.setCurrentIndex(index)
        assert window.code.toPlainText() == expected
        window.copy_code()
        assert app.clipboard().text() == expected


def test_navigation_opens_array_panel_and_returns_to_input(window, app):
    window.output_toggle.setChecked(False)
    QTest.mouseClick(window.nav_buttons['arrays'], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert window.output_tabs.isVisible() and window.output_tabs.currentWidget() is window.code
    assert window.nav_buttons['arrays'].isChecked()
    assert not hasattr(window, 'mode')
    assert window.property_tabs.currentIndex() == 0
    QTest.mouseClick(window.nav_buttons['input'], Qt.MouseButton.LeftButton)
    app.processEvents()
    assert window.rfields['text'].hasFocus()
    QTest.mouseClick(window.nav_buttons['export'], Qt.MouseButton.LeftButton)
    assert window.export_target.hasFocus()


def test_copied_arrays_compile_without_generated_header(window, app, tmp_path):
    import subprocess
    window.export_target.setCurrentIndex(0)
    window.copy_code()
    snippet = app.clipboard().text()
    source = tmp_path/'copied.c'
    source.write_text(snippet + '\nint main(void) { return sizeof(fontstudio_assets_r0_u5B89) != 32; }\n', encoding='utf-8')
    executable = tmp_path/'copied.exe'
    compiled = subprocess.run(['gcc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-pedantic',
                               str(source), '-o', str(executable)], capture_output=True, text=True, timeout=30)
    assert compiled.returncode == 0, compiled.stderr
    assert subprocess.run([str(executable)], timeout=10).returncode == 0


def test_effects_slider_sync_reset_and_roundtrip(window, app, tmp_path):
    initial = deepcopy(window.active_glyph().pixels)
    window.effects_sliders['stroke'].setValue(1)
    assert window.rfields['stroke'].value() == 1
    assert window.stale
    window.generate()
    settle(app, window)
    assert sum(map(sum, window.active_glyph().pixels)) > sum(map(sum, initial))
    window.project_path = tmp_path/'效果.fontproj'
    assert window.save()
    assert load_project(window.project_path).resources[0].stroke == 1
    window.reset_effects_button.click()
    assert window.effects_sliders['stroke'].value() == 0
    assert window.rfields['threshold'].value() == 128
    window.generate()
    settle(app, window)
    assert window.active_glyph().pixels == initial


def test_effect_change_cancel_preserves_manual_pixels(window, app, monkeypatch):
    window.transform('invert')
    edited = deepcopy(window.active_glyph().pixels)
    overrides = deepcopy(window.active_resource().overrides)
    window.effects_sliders['smoothing'].setValue(1)
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **kw: QMessageBox.StandardButton.Cancel)
    window.generate()
    assert window.active_resource().overrides == overrides
    assert window.active_glyph().pixels == edited
    assert window.rfields['smoothing'].value() == 0
    assert window.effects_sliders['smoothing'].value() == 0


def test_standard_buttons_and_context_menu_are_chinese(empty_window):
    box = QMessageBox()
    box.setStandardButtons(QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
    assert {b.text().replace('&', '') for b in box.buttons()} == {'保存', '不保存', '取消'}
    menu = empty_window.rfields['text'].createStandardContextMenu()
    labels = [a.text().split('\t')[0].replace('&', '') for a in menu.actions() if not a.isSeparator()]
    assert '复制' in labels and '粘贴' in labels and '全选' in labels
    menu.deleteLater()


def test_chinese_diagnostics_and_array_comments(window):
    from fontstudio.core.model import Issue
    window.result.issues.append(Issue('warning', 'clipped_glyph', 'Nonblank glyph pixels fall outside.', 'font1', '安'))
    window.refresh_outputs()
    assert '[警告]' in window.issues.toPlainText()
    assert '裁切' in window.issues.toPlainText()
    assert 'Nonblank' not in window.issues.toPlainText()
    assert '每个字形独立一个数组' in window.code.toPlainText()
    assert 'Packing:' not in window.code.toPlainText()
    assert [b.text() for b in window.nav_buttons.values()] == ['输入', '调节', '编辑', '数组', '导出']


def test_effect_slider_drag_defers_auto_build(window, monkeypatch):
    calls = []
    window.effects_sliders['stroke'].setSliderDown(True)
    window.effects_sliders['stroke'].setValue(1)
    monkeypatch.setattr(window, 'generate', lambda: calls.append(True))
    window.auto_generate()
    assert not calls
    window.effects_sliders['stroke'].setSliderDown(False)
    window.auto_generate()
    assert calls == [True]


def test_effect_navigation_and_single_about_entry(empty_window, app, monkeypatch):
    from fontstudio.ui.about import AboutDialog
    calls = []
    monkeypatch.setattr(AboutDialog, 'exec', lambda self: calls.append(True))
    empty_window.about_button.click()
    assert calls == [True]
    empty_window.nav_buttons['effects'].click()
    app.processEvents()
    assert empty_window.property_tabs.currentIndex() == 0
    assert empty_window.effects_sliders['tolerance'].hasFocus()
    empty_window.nav_buttons['edit'].click()
    assert empty_window.canvas_tabs.currentIndex() == 0


def test_initial_input_panel_has_startup_space(empty_window, app):
    window = empty_window
    app.processEvents()
    assert window.main_split.sizes()[0] >= 290
    assert window.property_scroll.verticalScrollBar().value() == 0
    for control in (window.project_name, window.resources, window.rfields['text'], window.generate_button):
        assert control.isVisible()
    assert window.property_scroll.viewport().width() >= 260
