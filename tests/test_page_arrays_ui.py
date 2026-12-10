from PySide6.QtWidgets import QFileDialog, QMessageBox, QPushButton
import pytest

from test_ui import app, empty_window, window, settle
from fontstudio.exporters.page_arrays import render_page_arrays


@pytest.mark.parametrize('index,mode', [(3, 'page'), (4, 'parts')])
@pytest.mark.parametrize('template', ['standard', 'c51'])
def test_page_preview_copy_and_background_export_match(window, app, tmp_path, monkeypatch, index, mode, template):
    window.add_layout_glyph()
    window.layout_x.setValue(12)
    window.layout_y.setValue(9)
    window.duplicate_layout_node()
    window.project.template = template
    window.export_target.setCurrentIndex(index)
    expected = render_page_arrays(window.project, window.result, mode)
    code = window.code.toPlainText()
    assert code == next(iter(expected.values())).decode('utf-8')
    assert '静态 C 数组' in window.summary.text()
    assert '仅导出一个 .c 文件' in window.export_info.text()
    assert '_animation_play' not in code and '_get_pixel' not in code
    if mode == 'parts':
        assert 'x=12, y=9' in code and 'x=13, y=10' in code
        assert '实例ID=' in code and '源对象ID=' in code
        assert f'{window.project.symbol}_part_1[' in code
    window.copy_code()
    assert app.clipboard().text() == code
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: str(tmp_path))
    window.export_selected()
    settle(app, window)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == expected
    assert not window.test_messages


@pytest.mark.parametrize('index', [3, 4])
@pytest.mark.parametrize('invalid', ['disabled', 'empty', 'missing'])
def test_invalid_page_blocks_copy_and_export(window, app, monkeypatch, index, invalid):
    window.add_layout_glyph()
    if invalid == 'disabled':
        window.preview_target.setCurrentIndex(0)
    elif invalid == 'empty':
        window.delete_layout_node()
    else:
        window.project.screen_items[0]['resource_id'] = 'removed'
    window.export_target.setCurrentIndex(index)
    assert window.code.toPlainText().startswith('导出已阻止：')
    app.clipboard().setText('keep existing clipboard')
    window.copy_code()
    assert app.clipboard().text() == 'keep existing clipboard'
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory',
                        lambda *a, **kw: pytest.fail('invalid layout opened directory chooser'))
    window.export_selected()
    assert ('引用缺失' if invalid == 'missing' else '自由布局') in window.test_messages[-1]
    assert window.job is None


@pytest.mark.parametrize('index,mode', [(3, 'page'), (4, 'parts')])
def test_page_overwrite_cancel_preserves_existing_array(window, tmp_path, monkeypatch, index, mode):
    window.add_layout_glyph()
    window.layout_visible.setChecked(False)
    window.export_target.setCurrentIndex(index)
    target = tmp_path / f'{window.project.symbol}_{mode}.c'
    target.write_bytes(b'original array')
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **kw: str(tmp_path))
    prompts = []
    def reject(parent, title, *args):
        prompts.append(title)
        return QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, 'question', reject)
    window.export_selected()
    assert prompts == ['覆盖已有资源']
    assert target.read_bytes() == b'original array'
    assert window.job is None


def test_oled_pixel_presets_and_removed_lcd_entry(window, app):
    window.auto_preview.setChecked(False)
    for index, expected in [(1, (128, 32)), (2, (128, 64))]:
        window.screen_size_preset.activated.emit(index)
        assert (window.screen_w.value(), window.screen_h.value()) == expected
        window.generate()
        settle(app, window)
        assert (window.project.screen_width, window.project.screen_height) == expected
        assert (len(window.screen.pixels[0]), len(window.screen.pixels)) == expected
        assert window.screen_size_preset.currentIndex() == 0
    assert not hasattr(window, 'lcd1602_button')
    assert not hasattr(window, 'show_lcd1602_preview')
    assert all('LCD1602' not in button.text() for button in window.findChildren(QPushButton))
