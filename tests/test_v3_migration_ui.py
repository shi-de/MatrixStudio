"""Migration confirmation and save-as lifecycle through actual Qt dialogs."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.v3.storage import load_project
from test_v3_migration import sample


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    widget = MemoryWorkbench(config_dir=tmp_path / "settings")
    widget.show()
    app.processEvents()
    yield widget
    widget.cancel_draft()
    widget.session.mark_saved(widget.session.document)
    widget.close()
    app.processEvents()


def choose(*labels):
    seen = []
    queue = list(labels)
    def tick():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        label = queue.pop(0)
        button = next(button for button in box.buttons() if button.text() == label)
        seen.append((box.windowTitle(), label, box.informativeText()))
        if queue:
            QTimer.singleShot(0, tick)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    QTimer.singleShot(0, tick)
    return seen


def test_cancel_and_accept_require_save_as_and_preserve_old(tmp_path, window, monkeypatch):
    path = sample(tmp_path)
    original = path.read_bytes()
    before, sid = window.session.document, window.session.session_id
    choose("取消")
    assert not window.open_project(path)
    assert window.session.document == before and window.session.session_id == sid
    seen = choose("接受迁移")
    assert window.open_project(path)
    assert seen and "extra_text" in seen[0][2]
    assert window.project_path is None and window.session.dirty
    assert window._legacy_source_path == path.resolve()
    assert not window.save_project(path=path)
    assert path.read_bytes() == original
    destination = tmp_path / "new.fontproj"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(destination), ""))
    assert window.save_project()
    assert window.project_path == destination.resolve() and not window.session.dirty
    assert path.read_bytes() == original
    assert load_project(destination).elements["text"].text == "AB"


def test_dirty_replacement_cancel_and_corrupt_input(tmp_path, window):
    path = sample(tmp_path)
    bad = tmp_path / "bad.fontproj"
    bad.write_text('{"version":2,"objects":[],"resources":[{"id":"X"}]}', encoding="utf-8")
    before = window.session.document
    assert not window.open_project(bad)
    assert window.session.document == before
    choose("接受迁移")
    assert window.open_project(path)
    migrated = window.session.document
    sid = window.session.session_id
    seen = choose("接受迁移", "取消")
    assert not window.open_project(path)
    assert [item[1] for item in seen] == ["接受迁移", "取消"]
    assert window.session.document == migrated and window.session.session_id == sid
