"""Stage 02 UI contracts only; no v3 rendering or persistence assertions."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QSpinBox
from PySide6.QtTest import QTest

from fontstudio.ui.v3_preview import PreviewWindow, SCENARIOS


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app):
    w = PreviewWindow()
    w.resize(1024, 700)
    w.show()
    app.processEvents()
    yield w
    w.close()
    app.processEvents()


def inspector_text(window):
    QApplication.processEvents()
    return " ".join(w.text() for w in window.right.findChildren(QLabel) if w.isVisible())


def test_blank_start_and_review_scenarios(window, app):
    assert window.scenario == "empty"
    assert window.library.count() == window.layers.count() == 0
    assert window.tabs.tabText(0) == "OLED 布局"
    for name in SCENARIOS:
        window.set_scenario(name)
        app.processEvents()
        assert window.scenario_picker.currentData() == name
        assert "演示数据" in inspector_text(window)
        assert window.issue.text()
    window.set_scenario("library")
    assert window.library.count() == 1 and window.layers.count() == 0
    assert "影响 0 次放置" in inspector_text(window)
    assert "无需画布" in window.target.currentText()
    window.target.setCurrentIndex(1)
    assert "需要有效画布放置" in window.target_note.text()


def test_draft_is_ui_only_and_commit_controls_disabled(window, app):
    window.set_scenario("create")
    assert window.tabs.currentIndex() == 1
    window.draft_text.setPlainText("矿山安全")
    assert window.library.count() == window.layers.count() == 0
    assert all(not action.isEnabled() for action in window.create_actions)
    window.set_scenario("draft")
    assert "矿山安全" == window.draft_text.toPlainText()
    assert not window.apply_action.isEnabled()
    assert "影响 2 次放置" in inspector_text(window)
    window.set_scenario("create_image")
    app.processEvents()
    assert window.image_source.isVisible()
    assert not window.draft_text.isVisible()
    assert "原图尚未选取" in inspector_text(window)
    window.set_scenario("empty")
    assert window.library.count() == window.layers.count() == 0


def test_instance_scope_image_and_export_guards(window, app):
    window.set_scenario("selected")
    app.processEvents()
    assert window.layers.count() == 1
    assert "仅当前放置" in inspector_text(window)
    assert "影响 1 次放置" in inspector_text(window)
    assert {s.value() for s in window.right.findChildren(QSpinBox)} >= {6, 7, 53, 18, 14, 128}
    window.set_scenario("shared")
    assert window.layers.count() == 2
    assert "影响 2 次放置" in inspector_text(window)
    window.set_scenario("overflow")
    assert "3 行" in inspector_text(window)
    window.set_scenario("image")
    app.processEvents()
    assert "基础点阵" in inspector_text(window)
    assert "字体" not in inspector_text(window)
    assert "字号" not in inspector_text(window)
    window.set_scenario("failed")
    assert "未写入任何文件" in window.issue.text()
    window.set_scenario("export")
    window.tabs.setCurrentIndex(3)
    assert all(not b.isEnabled() for b in window.tabs.currentWidget().findChildren(QPushButton))
    assert "尚无正式像素和字节" in " ".join(x.text() for x in window.tabs.currentWidget().findChildren(QLabel))


def test_small_window_geometry_and_panel_access(window, app):
    for scenario in ("empty", "create", "shared", "overflow", "image", "export", "failed"):
        window.set_scenario(scenario)
        app.processEvents()
        for widget in (window.library, window.layers, window.tabs.tabBar(), window.right,
                       window.diagnostics, window.scenario_picker, window.export_button):
            assert widget.isVisible(), (scenario, widget.objectName())
            start = widget.mapTo(window, QPoint(0, 0))
            end = widget.mapTo(window, QPoint(widget.width()-1, widget.height()-1))
            assert window.rect().contains(start) and window.rect().contains(end), (scenario, widget.objectName(), start, end)
        assert window.right.verticalScrollBar().isVisible() or window.right.widget().height() <= window.right.viewport().height()
    window.set_scenario("shared")
    QTest.mouseClick(window.export_button, Qt.MouseButton.LeftButton)
    assert window.scenario == "export"
