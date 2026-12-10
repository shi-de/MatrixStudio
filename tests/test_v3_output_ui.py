"""Qt events verify formal bytes, clipboard/file identity and stale/cancel guards."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from copy import deepcopy
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QProgressDialog, QPushButton, QScrollArea

from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.v3.session import DocumentSession
from fontstudio.v3.model import Rect
from fontstudio.v3.canvas import compose_screen
from fontstudio.v3.output import render_files
from test_v3_output import image_document


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    session = DocumentSession()
    element = next(iter(image_document().elements.values()))
    session.create(element)
    w = MemoryWorkbench(session, config_dir=tmp_path/'settings')
    w.resize(1024,700)
    w.show()
    w.tabs.setCurrentIndex(2)
    app.processEvents()
    yield w
    w.advanced.cancel()
    w.cancel_draft()
    w.session.mark_saved(w.session.document)
    w.close()
    app.processEvents()


def click(widget, app):
    parent = widget.parentWidget()
    while parent:
        if isinstance(parent, QScrollArea):
            parent.ensureWidgetVisible(widget)
        parent = parent.parentWidget()
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    app.processEvents()


def test_independent_unsaved_no_instances_preview_copy_files_same_snapshot(window, app, tmp_path, monkeypatch):
    p = window.output_panel
    before = window.session.document
    click(p.check_button, app)
    assert p.snapshot is not None, p.note.text()
    assert p.snapshot.records[0].data == b'\x01\x02\x01'
    assert p.pixels.inspector.pixels == ((1,0,1),(0,1,0))
    assert p.file_picker.currentText().endswith('.c')
    assert any(name.endswith('.h') for name in p.files)
    assert {p.file_picker.itemText(i) for i in range(p.file_picker.count())} >= {
        name for name in p.files if name.endswith(('.c', '.h'))}
    name = p.file_picker.currentText()
    expected = p.files[name]
    assert p.code.toPlainText().encode('utf-8') == expected
    click(p.copy, app)
    assert QApplication.clipboard().text().encode('utf-8') == expected
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **k: str(tmp_path/'out'))
    click(p.export, app)
    assert (tmp_path/'out'/name).read_bytes() == expected
    for header in (filename for filename in p.files if filename.endswith('.h')):
        assert (tmp_path/'out'/header).read_bytes() == p.files[header]
    assert window.session.document == before and window.session.dirty and window.project_path is None


@pytest.mark.parametrize('target', ['page','parts','bundle'])
def test_canvas_preview_and_export_use_same_formal_rasters(window, app, target):
    window.session.place('picture', Rect(1,2,7,5))
    window.refresh()
    p = window.output_panel
    p.target.setCurrentIndex(p.target.findData(target))
    click(p.check_button, app)
    assert p.snapshot is not None, p.note.text()
    screen = window._screen()
    assert p.snapshot.screen_pixels == compose_screen(screen, window.canvas.layouts, window.canvas.image_layouts)
    assert p.files == render_files(p.snapshot)
    before = window.session.document
    window.tabs.setCurrentIndex(0)
    window.tabs.setCurrentIndex(2)
    app.processEvents()
    assert p.snapshot is not None and window.session.document == before


def test_dynamic_scan_pause_step_restore_and_parameter_invalidation(window, app):
    p = window.output_panel
    click(p.check_button, app)
    original = p.pixels.inspector.pixels
    p.mode.setCurrentIndex(1)
    p.rate.setValue(1000)
    click(p.play, app)
    assert p.timer.isActive() and not any(map(any, p.pixels.inspector.pixels))
    click(p.play, app)
    assert not p.timer.isActive()
    click(p.single, app)
    assert p.pixels.inspector.position == 1
    click(p.stop, app)
    assert p.pixels.inspector.pixels == original
    click(p.play, app)
    window.session.commit(lambda doc: doc.export_settings.update({'bytes': {'reverse_y':True}}))
    window.refresh()
    assert not p.timer.isActive() and p.snapshot is None and not p.copy.isEnabled()
    assert p.pixels.inspector.pixels == original
    click(p.check_button, app)
    assert p.snapshot.records[0].data == b'\x02\x01\x02'


def test_cancel_directory_and_check_keep_old_file_and_clipboard(window, app, tmp_path, monkeypatch):
    p = window.output_panel
    click(p.check_button, app)
    old = tmp_path/'assets.c'
    old.write_bytes(b'OLD')
    QApplication.clipboard().setText('OLD CLIPBOARD')
    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', lambda *a, **k: '')
    click(p.export, app)
    assert old.read_bytes() == b'OLD'
    click(p.cancel, app)
    click(p.copy, app)
    assert QApplication.clipboard().text() == 'OLD CLIPBOARD' and p.snapshot is None


def test_document_change_before_copy_rejects_old_result(window, app):
    p = window.output_panel
    click(p.check_button, app)
    QApplication.clipboard().setText('OLD')
    window.session.commit(lambda doc: setattr(doc, 'name', 'changed without UI refresh'))
    click(p.copy, app)
    assert QApplication.clipboard().text() == 'OLD' and p.snapshot is None


def test_empty_page_and_u8g2_image_reject_explicitly(window, app):
    p = window.output_panel
    p.target.setCurrentIndex(p.target.findData('page'))
    click(p.check_button, app)
    assert p.snapshot is None and 'visible' in p.note.text()
    p.target.setCurrentIndex(p.target.findData('u8g2'))
    click(p.check_button, app)
    assert p.snapshot is None and not p.export.isEnabled()


def test_warning_cancel_preserves_clipboard_and_output(window, app, tmp_path, monkeypatch):
    window.session.place('picture', Rect(-1,-1,3,2))
    window.refresh()
    p = window.output_panel
    p.target.setCurrentIndex(p.target.findData('page'))
    click(p.check_button, app)
    assert p.snapshot.warnings
    QApplication.clipboard().setText('OLD')
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.No)
    click(p.copy, app)
    assert QApplication.clipboard().text() == 'OLD'
    assert not p.accepted


def test_close_stops_scan_restores_full_pixels(window, app):
    p = window.output_panel
    click(p.check_button, app)
    p.mode.setCurrentIndex(1)
    click(p.play, app)
    window.session.mark_saved(window.session.document)
    window.close()
    assert not p.timer.isActive() and p.pixels.inspector.pixels == ((1,0,1),(0,1,0))


def test_real_u8g2_preview_clipboard_file_and_converter_change(window, app, tmp_path, monkeypatch, converter):
    import shutil
    from fontstudio.core.engine import default_font, file_hash
    from fontstudio.v3.model import Element, FontSource
    _, _, executable = converter
    local_converter = tmp_path/'explicit-bdfconv.exe'
    shutil.copyfile(executable, local_converter)
    font = default_font()
    text = Element.text_element('A ', 'font', FontSource(font, file_hash(font)))
    window.session.create(text)
    window.refresh()
    p = window.output_panel
    p.target.setCurrentIndex(p.target.findData('u8g2'))
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(local_converter), ''))
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    click(p.check_button, app)
    assert p.snapshot is not None, p.note.text()
    expected = next(iter(p.files.values()))
    assert b'U8G2_FONT_SECTION' in expected
    assert p.code.toPlainText().encode('utf-8') == expected
    click(p.copy, app)
    assert QApplication.clipboard().text().encode('utf-8') == expected
    destination = tmp_path/'font.c'
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *a, **k: (str(destination), ''))
    click(p.export, app)
    assert destination.read_bytes() == expected
    local_converter.write_bytes(b'changed')
    QApplication.clipboard().setText('OLD')
    click(p.copy, app)
    assert QApplication.clipboard().text() == 'OLD' and p.snapshot is None


from test_adapters import converter


@pytest.mark.parametrize('action', ['cancel', 'close'])
def test_cancel_during_converter_checks_stops_publication(window, app, tmp_path, monkeypatch, action):
    from fontstudio.core.engine import default_font, file_hash
    from fontstudio.v3.model import Element, FontSource
    from fontstudio.adapters import u8g2
    font = default_font()
    window.session.create(Element.text_element('A', 'font', FontSource(font, file_hash(font))))
    window.refresh()
    panel = window.output_panel
    panel.target.setCurrentIndex(panel.target.findData('u8g2'))
    executable = tmp_path/'explicit-converter.exe'
    executable.write_bytes(b'converter double')
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, **k: (str(executable), ''))
    clicked = []
    def convert(glyphs, output, symbol, converter, cancel=None):
        def cancel_progress():
            dialog = panel.findChild(QProgressDialog)
            assert dialog is not None and dialog.isVisible()
            if action == 'close':
                window.session.mark_saved(window.session.document)
                window.close()
            else:
                QTest.mouseClick(dialog.findChild(QPushButton), Qt.MouseButton.LeftButton)
            clicked.append(True)
        QTimer.singleShot(0, cancel_progress)
        if cancel():
            raise InterruptedError('u8g2 export cancelled')
        pytest.fail('progress cancellation was ignored')
    monkeypatch.setattr(u8g2, 'export_u8g2', convert)
    old = tmp_path/'font.c'
    old.write_bytes(b'OLD')
    QApplication.clipboard().setText('OLD CLIPBOARD')
    before = window.session.document
    click(panel.check_button, app)
    assert clicked == [True]
    assert panel.snapshot is None and not panel.export.isEnabled() and not panel.copy.isEnabled()
    assert old.read_bytes() == b'OLD' and QApplication.clipboard().text() == 'OLD CLIPBOARD'
    assert window.session.document == before
