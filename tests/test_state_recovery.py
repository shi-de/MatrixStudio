"""Regressions for destructive state transitions found during 0.4 review."""
from copy import deepcopy
from pathlib import Path
import pytest
from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QMessageBox
from test_ui import app, empty_window, window, settle
from fontstudio.core.model import Resource
from fontstudio.core.engine import file_hash


def test_conflicted_glyph_rejects_pixel_transform_and_history(window, app, monkeypatch):
    window.transform('invert')
    key = window.active_glyph().key
    preserved = deepcopy(window.active_resource().overrides[key])
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.No)
    window.rfields['weight'].setValue(10)
    window.generate(); settle(app, window)
    assert not window.canvas.isEnabled() and not window.transform_controls.isEnabled()
    assert not window.can_edit_glyph()
    baseline = deepcopy(window.active_glyph().pixels)
    window.edit_pixels([[1-v for v in row] for row in baseline])
    window.transform('invert'); window.history_step('undo', 'redo')
    assert window.active_glyph().pixels == baseline
    assert window.active_resource().overrides[key] == preserved
    window.glyphs.setCurrentRow(1)
    assert window.can_edit_glyph() and window.canvas.isEnabled()
    window.glyphs.setCurrentRow(0)
    assert not window.canvas.isEnabled()
    assert window.resolve_overrides(True)
    settle(app, window)
    assert window.can_edit_glyph() and window.canvas.isEnabled()
    assert window.active_glyph().pixels == preserved['pixels']
    window.transform('mirror_x')
    assert not window.result.errors


@pytest.mark.parametrize('discard', [False, True])
def test_close_confirmation_suspends_pending_generation(window, app, monkeypatch, discard):
    window.rfields['weight'].setValue(9)
    assert window.preview_timer.isActive() and window.live_timer.isActive()
    def question(*args, **kwargs):
        assert not window.preview_timer.isActive() and not window.live_timer.isActive()
        QTest.qWait(650)
        assert window.job is None
        return QMessageBox.StandardButton.Discard if discard else QMessageBox.StandardButton.Cancel
    monkeypatch.setattr(QMessageBox, 'question', question)
    window.close()
    assert window.job is None
    if discard:
        assert not window.isVisible()
        assert not window.preview_timer.isActive() and not window.live_timer.isActive()
    else:
        assert window.isVisible() and window.preview_timer.isActive() and window.live_timer.isActive()
        window.generate(); settle(app, window)
        assert not window.stale and window.body.isEnabled()


@pytest.mark.parametrize('kind', ['font', 'image'])
@pytest.mark.parametrize('change', ['replace', 'delete'])
def test_native_export_rechecks_external_sources(window, app, tmp_path, monkeypatch, kind, change):
    if kind == 'font':
        source = tmp_path/'source.ttc'
        source.write_bytes(Path(window.active_resource().font_path).read_bytes())
        window.active_resource().font_path = str(source)
    else:
        source = tmp_path/'source.png'
        Image.new('L', (16,16), 0).save(source)
        window.project.resources = [Resource(id='icon', kind='image', image_path=str(source),
                                             image_hash=file_hash(source), width=16, height=16)]
    window.install_project(); settle(app, window)
    assert not window.result.errors
    if change == 'replace': source.write_bytes(b'changed outside FontStudio')
    else: source.unlink()
    output = tmp_path/'output'; output.mkdir()
    old = output/(window.project.symbol+'.bin'); old.write_bytes(b'previous valid export')
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **k: str(output))
    window.export(); settle(app, window)
    assert '源文件' in window.test_messages[-1]
    assert old.read_bytes() == b'previous valid export'
    assert sorted(p.name for p in output.iterdir()) == [old.name]
    assert window.body.isEnabled() and window.job is None


def test_u8g2_export_rechecks_source_before_converter(window, app, tmp_path, monkeypatch):
    from fontstudio.adapters import u8g2
    source = tmp_path/'source.ttc'
    source.write_bytes(Path(window.active_resource().font_path).read_bytes())
    window.active_resource().font_path = str(source)
    window.install_project(); settle(app, window)
    source.write_bytes(b'changed source')
    output = tmp_path/'font.c'; output.write_bytes(b'previous C')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(tmp_path/'bdfconv.exe'), ''))
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: (str(output), ''))
    monkeypatch.setattr(u8g2, 'export_u8g2', lambda *a, **k: pytest.fail('must validate before conversion'))
    window.export_u8g2(); settle(app, window)
    assert '源文件' in window.test_messages[-1]
    assert output.read_bytes() == b'previous C'
    assert window.body.isEnabled()
