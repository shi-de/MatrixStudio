"""Behavioral V3 theme checks: reversible previews and presentation isolation."""
from copy import deepcopy
import io
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QLabel, QLineEdit, QMainWindow,
                               QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget)
from shiboken6 import isValid

from fontstudio.ui import v3_theme
from fontstudio.ui.v3_theme import (ACCENT_PRESETS, DEFAULT_THEME, contrast_ratio,
                                    install_theme, theme_tokens)
from fontstudio.v3 import output, storage


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def isolate_theme(app):
    old = getattr(app, "_v3_theme_manager", None)
    if old is not None:
        old.shutdown()
    original_sheet = app.styleSheet()
    original_palette = QPalette(app.palette())
    yield
    manager = getattr(app, "_v3_theme_manager", None)
    if manager is not None:
        manager.shutdown()
    app.setStyleSheet(original_sheet)
    assert app.palette() == original_palette
    app.processEvents()


def make_owner(path):
    owner = QMainWindow()
    owner.preferences_path = path
    owner.preferences = storage.load_preferences(path)
    owner.settings_menu = owner.menuBar().addMenu("设置")
    owner.animation_action = owner.settings_menu.addAction("页面切换动画")
    owner.animation_action.setCheckable(True)
    owner.animation_action.setChecked(owner.preferences.get("page_animations", True))
    owner.setCentralWidget(QWidget())
    owner.resize(700, 720)
    return owner


@pytest.fixture
def owner(app, tmp_path, isolate_theme):
    path = tmp_path / "v3" / "preferences.json"
    storage.save_preferences(path, {"page_animations": False, "sidebar_expanded": True,
                                    "update_source": "https://example.invalid/releases"})
    window = make_owner(path)
    install_theme(window)
    window.show()
    app.processEvents()
    yield window
    dialog = getattr(window, "_theme_dialog", None)
    if dialog is not None and isValid(dialog) and dialog.isVisible():
        dialog.reject()
    window.close()
    window.deleteLater()
    app.processEvents()


def settings(owner, app):
    owner.theme_manager.show_settings(owner)
    app.processEvents()
    dialog = owner._theme_dialog
    assert dialog.isVisible()
    return dialog


def set_appearance(dialog, value):
    dialog.appearance.setCurrentIndex(dialog.appearance.findData(value))


def test_install_is_idempotent_and_preserves_animation_settings(owner, app):
    manager = owner.theme_manager
    before = owner.preferences_path.read_bytes()
    assert install_theme(owner) is manager
    assert not any(action.objectName() == "v3ThemeSettings" for action in owner.settings_menu.actions())
    assert owner.theme_action is None
    assert owner.animation_action in owner.settings_menu.actions()
    assert not owner.animation_action.isChecked()
    assert manager.current == DEFAULT_THEME
    assert owner.preferences_path.read_bytes() == before
    assert "theme" not in owner.preferences
    assert owner.styleSheet()
    assert "fontstudio-v3-theme-begin" not in app.styleSheet()


@pytest.mark.parametrize("dismiss", ["cancel", "escape", "close"])
def test_live_preview_cancel_restores_entry_theme_without_writes(owner, app, dismiss):
    manager = owner.theme_manager
    # The entry appearance may itself differ from persisted preferences.
    entry = {"appearance": "light", "accent": "#123456"}
    manager.apply(entry)
    before_preferences = deepcopy(owner.preferences)
    before_file = owner.preferences_path.read_bytes()
    dialog = settings(owner, app)
    set_appearance(dialog, "dark")
    QTest.mouseClick(dialog.preset_buttons["green"], Qt.MouseButton.LeftButton)
    assert manager.current == {"appearance": "dark", "accent": ACCENT_PRESETS["green"]}
    assert owner.palette().color(QPalette.ColorRole.Window).name().upper() == manager.tokens["window"]
    assert owner.preferences == before_preferences
    assert owner.preferences_path.read_bytes() == before_file
    if dismiss == "cancel":
        QTest.mouseClick(dialog.buttons.button(QDialogButtonBox.StandardButton.Cancel), Qt.MouseButton.LeftButton)
    elif dismiss == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close()
    app.processEvents()
    assert not dialog.isVisible()
    assert manager.current == entry
    assert owner.preferences == before_preferences
    assert owner.preferences_path.read_bytes() == before_file


def test_apply_persists_custom_rgb_and_restart_restores_it(owner, app):
    dialog = settings(owner, app)
    set_appearance(dialog, "dark")
    dialog.color.setText("#a1b2c3")
    assert owner.theme_manager.current["accent"] == "#A1B2C3"
    QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    expected = {"appearance": "dark", "accent": "#A1B2C3"}
    assert dialog.result() == QDialog.DialogCode.Accepted
    saved = storage.load_preferences(owner.preferences_path)
    assert saved["theme"] == expected
    assert saved["page_animations"] is False
    assert saved["sidebar_expanded"] is True
    assert saved["update_source"] == "https://example.invalid/releases"
    owner.theme_manager.shutdown()
    restarted = make_owner(owner.preferences_path)
    try:
        manager = install_theme(restarted)
        restarted.show()
        app.processEvents()
        assert manager.current == expected
        assert manager.tokens["dark"] is True
        assert restarted.palette().color(QPalette.ColorRole.Highlight) == QColor("#A1B2C3")
        assert not restarted.animation_action.isChecked()
    finally:
        restarted.close()
        restarted.deleteLater()


@pytest.mark.parametrize("color", ["", "red", "#abc", "#12345678", "#GG1234",
                                   " #123456", "#123456\n", "123456", None, True, 123456])
def test_invalid_rgb_cannot_replace_valid_preferences(owner, color):
    before = owner.preferences_path.read_bytes()
    with pytest.raises(ValueError):
        storage.save_preferences(owner.preferences_path,
                                 {**owner.preferences, "theme": {"appearance": "light", "accent": color}})
    assert owner.preferences_path.read_bytes() == before


@pytest.mark.parametrize("theme", [None, {}, {"appearance": "dark", "accent": "#123456", "extra": 1},
                                   {"appearance": "sepia", "accent": "#123456"},
                                   {"appearance": [], "accent": "#123456"}])
def test_invalid_theme_shape_is_rejected(theme):
    with pytest.raises(ValueError):
        storage.validate_preferences({"theme": theme})


def test_invalid_edit_keeps_last_valid_preview_and_blocks_apply(owner, app):
    dialog = settings(owner, app)
    dialog.color.setText("#abcdef")
    last_valid = dict(owner.theme_manager.current)
    before = owner.preferences_path.read_bytes()
    dialog.color.setText("#12")
    assert not dialog.apply_button.isEnabled()
    assert dialog.color.property("invalid") is True
    assert dialog.error.text()
    assert owner.theme_manager.current == last_valid
    dialog.accept()  # Programmatic acceptance must validate too.
    assert dialog.isVisible()
    assert owner.preferences_path.read_bytes() == before
    dialog.color.setText("#13579b")
    assert dialog.apply_button.isEnabled()
    assert dialog.color.property("invalid") is False
    assert owner.theme_manager.current["accent"] == "#13579B"
    dialog.reject()


def test_save_failure_keeps_dialog_reversible(owner, app, monkeypatch):
    dialog = settings(owner, app)
    entry = dict(owner.theme_manager.current)
    before = owner.preferences_path.read_bytes()
    preferences = deepcopy(owner.preferences)
    dialog.color.setText("#226688")

    def fail(*_):
        raise OSError("simulated preference write failure")

    monkeypatch.setattr(v3_theme, "save_preferences", fail)
    QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
    assert dialog.isVisible()
    assert "simulated preference write failure" in dialog.error.text()
    assert owner.preferences == preferences
    assert owner.preferences_path.read_bytes() == before
    dialog.reject()
    assert owner.theme_manager.current == entry


@pytest.mark.parametrize("accept_picker", [False, True])
def test_color_picker_accept_and_cancel_preserve_preview(owner, app, accept_picker):
    dialog = settings(owner, app)
    entry = dialog.color.text()
    seen = []

    def answer():
        picker = app.activeModalWidget()
        seen.append(isinstance(picker, QColorDialog))
        if not isinstance(picker, QColorDialog):
            return
        seen.append(picker.testOption(QColorDialog.ColorDialogOption.DontUseNativeDialog))
        picker.setCurrentColor(QColor("#12AB34"))
        seen.append(owner.theme_manager.current["accent"])
        seen.append(picker.property("v3Theme"))
        picker.accept() if accept_picker else picker.reject()

    QTimer.singleShot(0, answer)
    QTest.mouseClick(dialog.choose_color, Qt.MouseButton.LeftButton)
    assert seen == [True, True, entry, True]
    assert dialog.color.text() == ("#12AB34" if accept_picker else entry)
    assert owner.theme_manager.current["accent"] == ("#12AB34" if accept_picker else entry)
    assert "theme" not in owner.preferences
    dialog.reject()


def emit_system_change(manager, dark):
    signal = manager._scheme_signal
    if signal is not None:
        signal.emit(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    else:
        manager._system_changed()


def test_system_changes_follow_only_system_mode_and_cancel_uses_current_system(owner, app, monkeypatch):
    manager = owner.theme_manager
    system = {"dark": False}
    monkeypatch.setattr(manager, "system_is_dark", lambda: system["dark"])
    manager.apply({"appearance": "system", "accent": "#2563EB"})
    before = owner.preferences_path.read_bytes()
    assert manager.tokens["dark"] is False
    system["dark"] = True
    emit_system_change(manager, True)
    assert manager.tokens["dark"] is True
    dialog = settings(owner, app)
    set_appearance(dialog, "light")
    assert manager.tokens["dark"] is False
    emit_system_change(manager, True)
    assert manager.tokens["dark"] is False
    dialog.reject()
    assert manager.current["appearance"] == "system"
    assert manager.tokens["dark"] is True
    system["dark"] = False
    emit_system_change(manager, False)
    assert manager.tokens["dark"] is False
    manager.apply({"appearance": "dark", "accent": "#2563EB"})
    emit_system_change(manager, False)
    assert manager.tokens["dark"] is True
    assert owner.preferences_path.read_bytes() == before


@pytest.mark.parametrize("appearance", ["light", "dark"])
@pytest.mark.parametrize("accent", [*ACCENT_PRESETS.values(), "#FFFFFF", "#000000", "#FFFF00", "#777777"])
def test_custom_and_preset_colors_remain_readable(appearance, accent):
    tokens = theme_tokens(appearance, accent)
    for background in ("surface", "raised", "tint", "pressed"):
        assert contrast_ratio(tokens["accent_text"], tokens[background]) >= 4.5
    for background in ("accent", "accent_hover", "accent_pressed"):
        assert contrast_ratio(tokens["on_accent"], tokens[background]) >= 4.5
    assert contrast_ratio(tokens["text"], tokens["surface"]) >= 7
    assert contrast_ratio(tokens["disabled_text"], tokens["disabled"]) >= 4.5
    assert contrast_ratio(tokens["muted"], tokens["surface"]) >= 4.5


def test_new_child_dialog_menu_and_combo_popup_follow_theme_without_affecting_other_windows(owner, app):
    unrelated = QDialog()
    unrelated.setLayout(QVBoxLayout())
    unrelated.layout().addWidget(QLabel("Other UI"))
    unrelated.show()
    app.processEvents()
    other_palette = QPalette(unrelated.palette())
    child = QDialog(owner)
    layout = QVBoxLayout(child)
    field = QLineEdit("Readable form")
    combo = QComboBox()
    combo.addItems(["first", "second"])
    scroll = QScrollArea()
    scroll.setWidget(QLabel("Scrollable content"))
    disabled = QPushButton("Disabled", objectName="primary")
    disabled.setEnabled(False)
    for control in (field, combo, scroll, disabled):
        layout.addWidget(control)
    menu = QMenu(child)
    menu.addAction("Available")
    menu.addAction("Disabled").setEnabled(False)
    child.show()
    try:
        for appearance, accent in (("dark", "#FFFFFF"), ("light", "#16835D")):
            manager = owner.theme_manager
            manager.apply({"appearance": appearance, "accent": accent})
            app.processEvents()
            assert child.property("v3Theme") is True
            assert child.palette().color(QPalette.ColorRole.WindowText).name().upper() == manager.tokens["text"]
            assert field.palette().color(QPalette.ColorRole.Text).name().upper() == manager.tokens["text"]
            assert disabled.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText).name().upper() == manager.tokens["disabled_text"]
            menu.popup(child.mapToGlobal(QPoint(10, 10)))
            app.processEvents()
            assert menu.property("v3Theme") is True
            assert menu.palette().color(QPalette.ColorRole.Text).name().upper() == manager.tokens["text"]
            menu.hide()
            combo.showPopup()
            app.processEvents()
            popup = combo.view().window()
            assert popup.property("v3Theme") is True
            assert combo.view().palette().color(QPalette.ColorRole.Text).name().upper() == manager.tokens["text"]
            combo.hidePopup()
            assert unrelated.property("v3Theme") is None
            assert unrelated.palette() == other_palette
    finally:
        child.close()
        unrelated.close()
        child.deleteLater()
        unrelated.deleteLater()


def test_theme_preview_apply_cancel_leave_real_pixels_exports_project_and_history_unchanged(app, tmp_path):
    from fontstudio.ui.v3_workbench import MemoryWorkbench
    from fontstudio.v3 import DocumentSession, Element, Rect
    from fontstudio.v3.model import ImageParameters, ImageSource

    image = Image.new("RGB", (3, 2))
    image.putdata([(0, 0, 0), (255, 255, 255), (0, 0, 0),
                   (255, 255, 255), (0, 0, 0), (255, 255, 255)])
    stream = io.BytesIO()
    image.save(stream, "PNG")
    element = Element.image_element("Theme invariant", ImageSource.from_bytes(stream.getvalue()),
                                    ImageParameters(base_width=3, base_height=2))
    session = DocumentSession()
    session.create(element, Rect(2, 1, 3, 2))
    session.mark_saved(session.document)
    window = MemoryWorkbench(session, config_dir=tmp_path / "v3")
    window.show()
    app.processEvents()
    project_path = tmp_path / "unchanged.fontproj"
    storage.save_project(session.document, project_path)
    original_project = project_path.read_bytes()
    document = storage.document_to_data(session.document)
    revision = session.revision
    targets = ("independent", "bundle", "page", "parts")
    snapshots = {target: output.render_snapshot(session.document, target) for target in targets}
    assert snapshots["independent"].records[0].pixels == ((1, 0, 1), (0, 1, 0))
    files = {target: output.render_files(snapshots[target]) for target in targets}

    def unchanged():
        assert storage.document_to_data(session.document) == document
        assert session.revision == revision and not session.dirty
        for target in targets:
            after = output.render_snapshot(session.document, target)
            assert after.screen_pixels == snapshots[target].screen_pixels
            assert [record.pixels for record in after.records] == [record.pixels for record in snapshots[target].records]
            assert [record.data for record in after.records] == [record.data for record in snapshots[target].records]
            assert output.render_files(after) == files[target]
        assert project_path.read_bytes() == original_project

    try:
        window.animation_action.setChecked(False)
        dialog = settings(window, app)
        set_appearance(dialog, "dark")
        dialog.color.setText("#FF8800")
        unchanged()
        QTest.mouseClick(dialog.apply_button, Qt.MouseButton.LeftButton)
        unchanged()
        assert window.preferences["page_animations"] is False
        assert storage.load_preferences(window.preferences_path)["theme"] == {"appearance": "dark", "accent": "#FF8800"}
        dialog = settings(window, app)
        set_appearance(dialog, "light")
        dialog.preset_buttons["pink"].click()
        unchanged()
        dialog.reject()
        unchanged()
        assert window.theme_manager.current == {"appearance": "dark", "accent": "#FF8800"}
        assert not window.animation_action.isChecked()
        rewritten = tmp_path / "rewritten.fontproj"
        storage.save_project(session.document, rewritten)
        assert rewritten.read_bytes() == original_project
    finally:
        window.advanced.cancel()
        window.cancel_draft()
        session.mark_saved(session.document)
        window.close()
        window.deleteLater()
        app.processEvents()


def test_theme_settings_fit_available_screen_and_keep_actions_outside_scroll(owner, app):
    dialog = settings(owner, app)
    available = owner.screen().availableGeometry()
    assert dialog.height() <= max(320, available.height() - 60)
    scroll = dialog.findChild(QScrollArea)
    dialog.resize(500, 380)
    app.processEvents()
    assert scroll.verticalScrollBar().maximum() > 0
    assert dialog.apply_button.isVisible()
    assert not scroll.isAncestorOf(dialog.buttons)
    assert dialog.rect().contains(dialog.apply_button.mapTo(dialog, dialog.apply_button.rect().center()))
    dialog.reject()
