"""Actual Qt decisions for stage 08; file IO and parameter boundaries stay real."""
import io
import os
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PIL import Image
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QDialogButtonBox

from fontstudio.core.engine import default_font
from fontstudio.ui.v3_workbench import MemoryWorkbench
from fontstudio.ui.v3_project import ParameterDialog
from fontstudio.v3 import DocumentSession, Element, FontSource, ImageSource, ImageParameters, Rect
from fontstudio.v3.model import digest
from fontstudio.v3 import storage
from fontstudio.v3.presets import capture_preset


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    w = MemoryWorkbench(config_dir=tmp_path / "settings")
    w.resize(1024, 700)
    w.show()
    app.processEvents()
    yield w
    w.advanced.cancel()
    w.cancel_draft()
    w.session.mark_saved(w.session.document)
    w.close()
    app.processEvents()


def image_element():
    stream = io.BytesIO()
    image = Image.new("RGBA", (3, 2), (0, 0, 0, 0))
    image.putpixel((1, 0), (0, 0, 0, 255))
    image.save(stream, "PNG")
    return Element.image_element("图", ImageSource.from_bytes(stream.getvalue()),
                                 ImageParameters(base_width=3, base_height=2))


def dirty(window):
    element = image_element()
    window.session.create(element)
    window.refresh()
    return element


def answer(app, *labels):
    """Click actual modal buttons, sequentially, without mocking the decision."""
    remaining = list(labels)
    seen = []
    def tick():
        box = app.activeModalWidget()
        if not isinstance(box, QMessageBox):
            seen.append("missing modal")
            return
        label = remaining.pop(0)
        matches = [b for b in box.buttons() if b.text() == label]
        if not matches:
            seen.append("missing button " + label)
            box.reject()
            return
        if remaining:
            QTimer.singleShot(0, tick)
        QTest.mouseClick(matches[0], Qt.MouseButton.LeftButton)
        seen.append(label)
    QTimer.singleShot(0, tick)
    return seen


def test_blank_close_saves_preferences_without_project_or_prompt(window, app):
    assert not window.session.document.elements and not window.session.dirty
    assert window.close()
    prefs = storage.load_preferences(window.preferences_path)
    assert prefs["window_geometry"]
    assert "elements" not in prefs and "last_project" not in prefs
    assert window.project_path is None


@pytest.mark.parametrize("operation", ["new", "open", "close"])
def test_cancel_replacement_preserves_document_selection_history(window, app, tmp_path, operation):
    element = dirty(window)
    before, sid = window.session.document, window.session.session_id
    target = tmp_path / "other.fontproj"
    storage.save_project(DocumentSession().document, target)
    seen = answer(app, "取消")
    result = window.new_project() if operation == "new" else window.open_project(target) if operation == "open" else window.close()
    assert not result
    assert seen == ["取消"]
    assert window.session.document == before and window.session.session_id == sid
    assert window.session.selection == ("library", element.id)
    assert window.session.can_undo and window.session.dirty
    assert window.project_path is None


@pytest.mark.parametrize("operation", ["new", "open", "close"])
def test_save_failure_blocks_all_replacement_operations(window, app, tmp_path, monkeypatch, operation):
    dirty(window)
    before = window.session.document
    other = tmp_path / "other.fontproj"
    storage.save_project(DocumentSession().document, other)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "save.fontproj"), ""))
    def fail(*a, **k):
        raise OSError("disk unavailable")
    monkeypatch.setattr(storage, "save_project", fail)
    seen = answer(app, "保存项目")
    result = window.new_project() if operation == "new" else window.open_project(other) if operation == "open" else window.close()
    assert not result and seen == ["保存项目"]
    assert window.session.document == before and window.session.dirty
    assert "保存失败" in window.issue.text()
    assert window.project_path is None


def test_cancel_file_dialogs_and_invalid_open_preserve_draft(window, app, tmp_path, monkeypatch):
    dirty(window)
    window._image_element = image_element()
    before = window.session.document
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    assert not window.open_project()
    assert window._image_element is not None
    broken = tmp_path / "broken.fontproj"
    broken.write_text('{"version":2}', encoding="utf-8")
    assert not window.open_project(broken)
    assert window._image_element is not None and window.session.document == before
    window._image_element = None
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: ("", ""))
    assert not window.save_project() and window.session.document == before


def test_save_reopen_pixel_and_undo_saved_point(window, app, tmp_path):
    element = dirty(window)
    target = tmp_path / "project.fontproj"
    assert window.save_project(target)
    saved = window.session.document
    assert not window.session.dirty and "未保存" not in window.windowTitle()
    window.session.commit(lambda d: setattr(d.elements[element.id], "name", "changed"))
    window.refresh()
    assert window.session.dirty and "未保存" in window.windowTitle()
    window.undo_document()
    assert not window.session.dirty and window.session.document == saved
    assert window.new_project()
    assert not window.session.document.elements
    assert window.open_project(target)
    assert window.session.document == saved and not window.session.dirty
    assert not window._screen().instances
    assert window.session.can_undo is False


def test_save_marks_only_written_snapshot_when_editing_continues(window, tmp_path, monkeypatch):
    element = dirty(window)
    real_save = storage.save_project
    def save_and_edit(snapshot, path):
        real_save(snapshot, path)
        window.session.commit(lambda d: setattr(d.elements[element.id], "name", "later edit"))
    monkeypatch.setattr(storage, "save_project", save_and_edit)
    target = tmp_path / "saved.fontproj"
    assert window.save_project(target)
    assert window.session.dirty
    assert storage.load_project(target).elements[element.id].name == "图"
    assert window.session.document.elements[element.id].name == "later edit"
    window.undo_document()
    assert not window.session.dirty


@pytest.mark.parametrize("choice", ["继续编辑", "放弃", "应用"])
def test_image_creation_draft_explicit_decision_before_saving(window, app, tmp_path, choice):
    window._image_element = image_element()
    before = window.session.document
    seen = answer(app, choice)
    target = tmp_path / "draft.fontproj"
    result = window.save_project(target)
    assert seen == [choice]
    if choice == "继续编辑":
        assert not result and not target.exists()
        assert window._image_element is not None and window.session.document == before
    else:
        assert result and window._image_element is None
        loaded = storage.load_project(target)
        assert len(loaded.elements) == (1 if choice == "应用" else 0)


def test_discard_then_new_clears_cached_results_and_old_request(window, app):
    element = dirty(window)
    token = window.session.request(element.id)
    previous = window.session.session_id
    seen = answer(app, "放弃")
    assert window.new_project() and seen == ["放弃"]
    assert window.session.session_id != previous
    assert not window.session.publish(token, "late")
    assert not window.session.dirty and not window.session.document.elements


def test_saved_preset_does_not_save_project_or_apply_draft(window, app, tmp_path, monkeypatch):
    dirty(window)
    window._image_element = image_element()
    before = window.session.document
    monkeypatch.setattr(window, "_choose_category", lambda title: "image")
    path = tmp_path / "image-preset.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))
    assert window.save_parameter_preset()
    assert window.session.dirty and window.session.document == before
    assert window._image_element is not None and window.project_path is None
    data = storage.load_preset(path)
    assert "original_bytes" not in data["values"] and "crop" not in data["values"]


def test_default_preset_empty_start_explicit_open_and_no_automatic_temp_restore(window, app, tmp_path, monkeypatch):
    preset = storage.save_preset("font", "default", {"pixel_size": 23, "path": str(tmp_path / "missing.ttf"),
                               "accepted_sha256": "a" * 64, "font_index": 2}, tmp_path)
    before = window.session.document
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(preset), ""))
    assert window.set_default_preset()
    assert window.session.document == before
    assert window.new_project()
    assert not window.session.dirty and not window.session.document.elements
    assert window.session.document.creation_defaults["text"].pixel_size == 23
    window.new_text()
    assert window._new_source.path == str(tmp_path / "missing.ttf")
    assert window._new_source.font_index == 2
    window.cancel_draft()
    explicit = DocumentSession().document
    explicit.creation_defaults["text"] = replace(explicit.creation_defaults["text"], pixel_size=9)
    target = tmp_path / "explicit.fontproj"
    storage.save_project(explicit, target)
    assert window.open_project(target)
    assert window.session.document.creation_defaults["text"].pixel_size == 9
    window.session.commit(lambda d: d.creation_defaults.update(text=replace(d.creation_defaults["text"], pixel_size=35)))
    window.session.mark_saved(window.session.document)
    assert window.close()
    restarted = MemoryWorkbench(config_dir=window.config_dir)
    try:
        assert not restarted.session.document.elements and not restarted.session.dirty
        assert restarted.session.document.creation_defaults["text"].pixel_size == 23
        assert restarted.project_path is None
    finally:
        restarted.close()


@pytest.mark.parametrize("category", ["font", "image", "screen", "bytes", "output"])
def test_parameter_dialog_valid_values_and_reachable_actions(window, app, category):
    values = capture_preset(window.session.document, category)
    dialog = ParameterDialog(category, values, window)
    dialog.resize(490, 560)
    dialog.show()
    app.processEvents()
    assert dialog.values() == values
    buttons = dialog.findChild(QDialogButtonBox)
    assert buttons.isVisible()
    assert dialog.rect().contains(buttons.geometry())
    dialog.accept()
    assert dialog.result() == dialog.DialogCode.Accepted, dialog.error.text()


def test_screen_preset_cancel_and_keep_use_existing_resize_decisions(window, app):
    element = image_element()
    iid = window.session.create(element, Rect(100, 45, 20, 10))
    window.refresh()
    before = window.session.document
    seen = answer(app, "取消")
    assert not window._apply_parameter_values("screen", {"width": 32, "height": 16})
    assert seen == ["取消"] and window.session.document == before
    seen = answer(app, "保留位置并标记")
    assert window._apply_parameter_values("screen", {"width": 32, "height": 16})
    assert seen == ["保留位置并标记"]
    assert window._screen().instances[iid].rect == before.screens[before.active_screen_id].instances[iid].rect
    window.undo_document()
    assert window.session.document == before


def test_text_and_advanced_drafts_cancel_close_without_implicit_apply(window, app):
    font = default_font()
    if not font:
        pytest.skip("real font required")
    element = Element.text_element("AB", "text", FontSource(font, digest(Path(font).read_bytes())))
    window.session.create(element)
    window.session.mark_saved(window.session.document)
    window.session.select("library", element.id)
    window.refresh()
    window.edit_selected_text()
    window.draft_text.setPlainText("BA")
    before = window.session.document
    seen = answer(app, "继续编辑")
    assert not window.close() and seen == ["继续编辑"]
    assert window.session.draft.text == "BA" and window.session.document == before
    window.cancel_draft()
    window.edit_advanced()
    window.advanced.edit.candidate.text_parameters = replace(element.text_parameters, threshold=155)
    seen = answer(app, "继续编辑")
    assert not window.close() and seen == ["继续编辑"]
    assert window.session.document == before and window.advanced.active


def test_accepted_close_invalidates_pending_publication(window, app):
    element = dirty(window)
    token = window.session.request(element.id)
    before = window.session.document
    seen = answer(app, "放弃")
    assert window.close() and seen == ["放弃"]
    assert not window.session.publish(token, "late after close")
    assert window.session.document == before


def test_preset_category_mismatch_captures_matching_project_defaults(window, tmp_path, monkeypatch):
    dirty(window)  # Image library selection, while saving the font category.
    before = window.session.document
    monkeypatch.setattr(window, "_choose_category", lambda title: "font")
    target = tmp_path / "font.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert window.save_parameter_preset()
    assert storage.load_preset(target)["values"] == capture_preset(before, "font")
    assert window.session.document == before and window.session.dirty


def test_saved_project_caption_matches_path(window, tmp_path):
    dirty(window)
    assert window.save_project(tmp_path / "actual-name.fontproj")
    assert window.project_caption.text() == "actual-name.fontproj"


@pytest.mark.parametrize("existing_path", [True, False])
def test_open_target_reread_after_save_decision(window, app, tmp_path, monkeypatch, existing_path):
    element = dirty(window)
    target = tmp_path / "same-target.fontproj"
    if existing_path:
        assert window.save_project(target)
    else:
        storage.save_project(DocumentSession().document, target)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    window.session.commit(lambda d: setattr(d.elements[element.id], "name", "latest edit"))
    expected = window.session.document
    seen = answer(app, "保存项目")
    assert window.open_project(target) and seen == ["保存项目"]
    assert window.session.document == expected == storage.load_project(target)
    assert not window.session.dirty and window.project_path == target.resolve()


@pytest.mark.parametrize("choice", ["继续编辑", "放弃"])
def test_shared_text_edit_resolves_creation_draft(window, app, choice):
    element = Element.text_element("old text", "existing")
    window.session.create(element)
    window.new_text()
    window.draft_text.setPlainText("new unsaved text")
    window.session.select("library", element.id)
    window.refresh()
    before = window.session.document
    seen = answer(app, choice)
    window.edit_selected_text()
    assert seen == [choice] and window.session.document == before
    if choice == "继续编辑":
        assert window._creating and window._create_text == "new unsaved text"
        assert window.draft_text.toPlainText() == "new unsaved text"
        assert window.session.draft is None
    else:
        assert not window._creating
        assert window.session.draft.target_id == element.id
        assert window.draft_text.toPlainText() == "old text"


@pytest.mark.parametrize("category", ["text", "image"])
def test_huge_smoothing_open_keeps_current_document_and_draft(window, tmp_path, category):
    import json
    dirty(window)
    window.new_text()
    window.draft_text.setPlainText("keep this draft")
    before, session_id = window.session.document, window.session.session_id
    data = storage.document_to_data(DocumentSession().document)
    data["creation_defaults"][category]["smoothing"] = 10 ** 400
    target = tmp_path / "huge-number.fontproj"
    target.write_text(json.dumps(data), encoding="utf-8")
    assert not window.open_project(target)
    assert window.session.document == before and window.session.session_id == session_id
    assert window._creating and window._create_text == "keep this draft"
    assert "打开失败" in window.issue.text()

def test_recent_paths_only_no_autoload_and_remove_keeps_document(window, app, tmp_path):
    element = dirty(window)
    target = tmp_path / "local.fontproj"
    assert window.save_project(target)
    prefs = storage.load_preferences(window.preferences_path)
    assert prefs["recent_projects"] == [str(target.resolve())]
    assert "elements" not in prefs and "original_bytes" not in repr(prefs)
    fresh = MemoryWorkbench(config_dir=window.config_dir)
    try:
        fresh.show()
        app.processEvents()
        assert fresh._active_page == 0 and fresh.tabs.currentIndex() == 0 and fresh.project_path is None
        assert not fresh.session.document.elements
        fresh.show_recent_projects()
        page = fresh._recent_dialog.page
        assert page.search.isVisible()
        page.search.setText("no match")
        assert "没有匹配" in page.list.itemAt(0).widget().text()
        page.search.clear()
        fresh.remove_recent_project(str(target.resolve()))
        assert storage.load_preferences(fresh.preferences_path)["recent_projects"] == []
        assert target.exists()
    finally:
        fresh.close()
    assert element.id in window.session.document.elements
