"""V3 presentation preferences, palette, live preview and system appearance.

Call ``install_theme(owner)`` immediately after ``v3_layout.install(owner)``.
The owner supplies preferences, preferences_path and settings_menu. One token
sheet is applied to registered V3 window roots and new child windows, avoiding
application-wide style re-polishing while Qt dialogs are being destroyed.
Project state, renderers and export settings are never touched.
"""
from __future__ import annotations

from copy import deepcopy
import re
import weakref

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QProgressBar, QPushButton, QScrollArea, QSlider, QSpinBox, QToolButton,
    QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from fontstudio.v3.storage import (THEME_DEFAULTS, THEME_PRESETS, save_preferences,
                                    validate_theme)
from .v3_style import style_sheet

DEFAULT_THEME = THEME_DEFAULTS
ACCENT_PRESETS = THEME_PRESETS
_BEGIN = "/* fontstudio-v3-theme-begin */"
_END = "/* fontstudio-v3-theme-end */"


def _mix(first, second, fraction):
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x * (1 - fraction) + y * fraction)
                    for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name().upper()


def _luminance(color):
    channels = QColor(color).getRgbF()[:3]
    return sum(weight * (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4)
               for c, weight in zip(channels, (.2126, .7152, .0722)))


def contrast_ratio(first, second):
    a, b = sorted((_luminance(first), _luminance(second)))
    return (b + .05) / (a + .05)


def _readable(color, backgrounds, *, dark):
    """Keep custom hues while ensuring small accent text is legible on surfaces."""
    target = "#FFFFFF" if dark else "#000000"
    for step in range(101):
        candidate = _mix(color, target, step / 100)
        if all(contrast_ratio(candidate, bg) >= 4.5 for bg in backgrounds):
            return candidate
    return target


def theme_tokens(appearance="system", accent="#65529A", *, system_dark=False):
    values = validate_theme({"appearance": appearance, "accent": accent})
    dark = appearance == "dark" or (appearance == "system" and system_dark)
    if dark:
        result = dict(window="#181B23", surface="#222631", raised="#2B303D",
                      text="#F0F2F7", muted="#B8BFCD", border="#606A7E",
                      disabled="#2B303A", disabled_text="#A1AABD", scroll="#8390A8",
                      danger="#FFAFB8", danger_surface="#3C252E", danger_hover="#512F3C",
                      warning="#F7D58B", warning_surface="#39301F")
    else:
        result = dict(window="#F4F5F9", surface="#FFFFFF", raised="#ECEFF5",
                      text="#262C38", muted="#586175", border="#8992A4",
                      disabled="#E7EAF0", disabled_text="#5C6678", scroll="#78859C",
                      danger="#9F2437", danger_surface="#FFF1F3", danger_hover="#FADCE2",
                      warning="#745009", warning_surface="#FFF1CF")
    result["dark"] = dark
    result["accent"] = values["accent"]
    result["on_accent"] = ("#FFFFFF" if contrast_ratio(accent, "#FFFFFF") >=
                            contrast_ratio(accent, "#000000") else "#000000")
    # Move hover/pressed fills away from their foreground, preserving contrast.
    away = "#000000" if result["on_accent"] == "#FFFFFF" else "#FFFFFF"
    result["accent_hover"] = _mix(accent, away, .13)
    result["accent_pressed"] = _mix(accent, away, .25)
    result["tint"] = _mix(result["surface"], accent, .16 if dark else .10)
    result["pressed"] = _mix(result["surface"], accent, .24 if dark else .18)
    result["accent_text"] = _readable(accent, [result[name] for name in
                                               ("surface", "raised", "tint", "pressed")], dark=dark)
    return result


def palette_for(tokens):
    palette = QPalette()
    roles = {
        "Window": "window", "WindowText": "text", "Base": "surface",
        "AlternateBase": "raised", "Text": "text", "Button": "surface",
        "ButtonText": "text", "BrightText": "on_accent", "Highlight": "accent",
        "HighlightedText": "on_accent", "Link": "accent_text", "LinkVisited": "accent_text",
        "ToolTipBase": "raised", "ToolTipText": "text", "Light": "raised",
        "Midlight": "border", "Mid": "border", "Dark": "border", "Shadow": "window",
        "PlaceholderText": "muted",
    }
    if hasattr(QPalette.ColorRole, "Accent"):
        roles["Accent"] = "accent"
    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
        for role, token in roles.items():
            palette.setColor(group, getattr(QPalette.ColorRole, role), QColor(tokens[token]))
    for role in ("WindowText", "Text", "ButtonText", "PlaceholderText", "HighlightedText"):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role),
                         QColor(tokens["disabled_text"]))
    for role in ("Base", "Button", "Highlight"):
        palette.setColor(QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role),
                         QColor(tokens["disabled"]))
    return palette


class ThemeManager(QObject):
    """One V3 application theme, with palettes restricted to registered V3 windows."""
    themeChanged = Signal(object)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.owners = weakref.WeakSet()
        self._roots = weakref.WeakKeyDictionary()
        self._updating = False
        self._dialog = None
        self._hints = app.styleHints()
        self._scheme_signal = getattr(self._hints, "colorSchemeChanged", None)
        self.current = dict(DEFAULT_THEME)
        self.tokens = theme_tokens(**self.current, system_dark=self.system_is_dark())
        self.palette = palette_for(self.tokens)
        app.installEventFilter(self)
        if self._scheme_signal is not None:
            self._scheme_signal.connect(self._system_changed)

    def system_is_dark(self):
        getter = getattr(self._hints, "colorScheme", None)
        scheme = getter() if getter is not None else Qt.ColorScheme.Unknown
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
        # Our manager never overrides QApplication.palette(), so this remains a
        # system/style fallback on platforms reporting Unknown.
        return self.app.palette().color(QPalette.ColorRole.Window).lightness() < 128

    def bind(self, owner):
        first = owner not in self.owners
        self.owners.add(owner)
        self._attach(owner)
        if first and self._dialog is None:
            self.apply(owner.preferences.get("theme", DEFAULT_THEME))
        else:
            owner.setPalette(self.palette)
        # Include dialogs/popups created before installation.
        for child in owner.findChildren(QWidget):
            if child.isWindow():
                self._attach(child)
        return self

    def _belongs(self, widget):
        current = widget
        while current is not None:
            if current in self.owners:
                return True
            current = current.parent()
        return False

    def _attach(self, root):
        if root not in self._roots:
            self._roots[root] = (QPalette(root.palette()), root.property("v3Theme"), root.styleSheet())
            root.setProperty("v3Theme", True)
            root.setAttribute(Qt.WidgetAttribute.WA_WindowPropagation, True)
        root.setPalette(self.palette)
        root.setStyleSheet(style_sheet(self.tokens))

    def apply(self, values):
        """Preview a validated theme without writing any preferences or document."""
        values = validate_theme(values)
        tokens = theme_tokens(**values, system_dark=self.system_is_dark())
        self.current, self.tokens = values, tokens
        self.palette = palette_for(tokens)
        self._updating = True
        try:
            sheet = style_sheet(tokens)
            for root in list(self._roots):
                if isValid(root):
                    root.setPalette(self.palette)
                    root.setStyleSheet(sheet)
            for owner in list(self.owners):
                if not isValid(owner):
                    continue
                # Snapshot transitions must not retain colors from the old theme.
                transition = getattr(owner, "transition", None)
                if transition is not None:
                    transition.animation.stop()
                    transition.old = transition.new = None
                    transition.hide()
                navigation = getattr(owner, "navigation", None)
                if navigation is not None and hasattr(navigation, "refresh_theme"):
                    navigation.refresh_theme()
                for button in getattr(owner, "filter_buttons", {}).values():
                    button.ensurePolished()
                    button.setFixedHeight(max(44, button.sizeHint().height() + 4))
        finally:
            self._updating = False
        self.themeChanged.emit(dict(values))

    @staticmethod
    def _without_theme(sheet):
        return re.sub(re.escape(_BEGIN) + r".*?" + re.escape(_END), "", sheet,
                      flags=re.DOTALL).rstrip()

    def _system_changed(self, *_):
        if self.current["appearance"] == "system":
            tokens = theme_tokens(**self.current, system_dark=self.system_is_dark())
            if tokens != self.tokens:
                self.apply(self.current)

    def eventFilter(self, obj, event):
        if self._updating:
            return False
        kind = event.type()
        if kind == QEvent.Type.ApplicationPaletteChange and (obj is self.app or obj in self.owners):
            self._system_changed()
        elif kind in (QEvent.Type.Polish, QEvent.Type.Show, QEvent.Type.ParentChange):
            if isinstance(obj, QWidget) and obj.isWindow() and self._belongs(obj):
                self._updating = True
                try:
                    fresh = obj not in self._roots
                    self._attach(obj)
                    if fresh and kind != QEvent.Type.Polish:
                        obj.style().unpolish(obj)
                        obj.style().polish(obj)
                        obj.update()
                finally:
                    self._updating = False
        return False

    def persist(self, owner, values):
        """Persist once, preserving unrelated local preferences and failure state."""
        values = validate_theme(values)
        preferences = {**owner.preferences, "theme": values}
        # Do not use save_local_preference: that method swallows write failures.
        save_preferences(owner.preferences_path, preferences)
        owner.preferences = preferences
        for other in list(self.owners):
            if isValid(other) and other is not owner and other.preferences_path == owner.preferences_path:
                other.preferences = {**other.preferences, "theme": dict(values)}
        self.apply(values)

    def show_settings(self, owner):
        if self._dialog is not None and isValid(self._dialog) and self._dialog.isVisible():
            self._dialog.raise_()
            self._dialog.activateWindow()
            return self._dialog
        previous = getattr(owner, "_theme_dialog", None)
        if previous is not None and isValid(previous):
            previous.deleteLater()
        dialog = ThemeDialog(owner, self)
        owner._theme_dialog = self._dialog = dialog
        dialog.finished.connect(self._dialog_finished)
        dialog.open()
        return dialog

    def _dialog_finished(self, *_):
        self._dialog = None

    def shutdown(self):
        """Release the application hook (also useful for isolated UI tests)."""
        if self._dialog is not None and isValid(self._dialog):
            self._dialog.reject()
        self.app.removeEventFilter(self)
        if self._scheme_signal is not None:
            self._scheme_signal.disconnect(self._system_changed)
        for root, (palette, prop, sheet) in list(self._roots.items()):
            if isValid(root):
                root.setProperty("v3Theme", prop)
                root.setPalette(palette)
                root.setStyleSheet(sheet)
        self._roots.clear()
        self.owners.clear()
        if getattr(self.app, "_v3_theme_manager", None) is self:
            del self.app._v3_theme_manager
        self.deleteLater()


class ThemeDialog(QDialog):
    """A reversible live preview; Apply/OK commits, all rejection paths roll back."""
    def __init__(self, owner, manager):
        super().__init__(owner)
        self.owner, self.manager = owner, manager
        self._entry = deepcopy(manager.current)
        self._committed = False
        self.setWindowTitle("外观与主题 · MatrixStudio v3")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        available = owner.screen().availableGeometry()
        self.setMinimumSize(360, 320)
        self.resize(min(620, max(360, available.width() - 40)),
                    min(650, max(320, available.height() - 60)))
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        scroll.setWidget(body)
        content = QVBoxLayout(body)
        outer.addWidget(scroll)
        note = QLabel("更改会实时预览。应用后保存到本机，取消恢复打开设置前的外观。")
        note.setWordWrap(True)
        note.setObjectName("hint")
        content.addWidget(note)

        appearance_card = QGroupBox("外观", objectName="configCard")
        appearance_layout = QFormLayout(appearance_card)
        self.appearance = QComboBox()
        self.appearance.setAccessibleName("外观模式")
        for title, value in (("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")):
            self.appearance.addItem(title, value)
        self.appearance.setCurrentIndex(self.appearance.findData(self._entry["appearance"]))
        appearance_layout.addRow("模式", self.appearance)
        content.addWidget(appearance_card)

        color_card = QGroupBox("主题色", objectName="configCard")
        colors = QVBoxLayout(color_card)
        preset_row = QHBoxLayout()
        self.preset_buttons = {}
        for (key, color), title in zip(ACCENT_PRESETS.items(), ("紫", "蓝", "绿", "橙", "粉")):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setAccessibleName(f"{title}色主题 {color}")
            swatch = QPixmap(18, 18)
            swatch.fill(QColor(color))
            button.setIcon(QIcon(swatch))
            button.clicked.connect(lambda checked=False, c=color: self._select_preset(c))
            self.preset_buttons[key] = button
            preset_row.addWidget(button)
        colors.addLayout(preset_row)
        custom = QHBoxLayout()
        self.color = QLineEdit(self._entry["accent"])
        self.color.setPlaceholderText("#RRGGBB")
        self.color.setAccessibleName("自定义主题色 #RRGGBB")
        self.color.setMaxLength(32)
        self.choose_color = QPushButton("选择颜色…")
        self.choose_color.clicked.connect(self._choose_color)
        custom.addWidget(self.color, 1)
        custom.addWidget(self.choose_color)
        colors.addLayout(custom)
        self.error = QLabel()
        self.error.setObjectName("themeError")
        self.error.setWordWrap(True)
        colors.addWidget(self.error)
        content.addWidget(color_card)

        preview = QGroupBox("关键控件预览", objectName="configCard")
        examples = QVBoxLayout(preview)
        buttons = QHBoxLayout()
        buttons.addWidget(QPushButton("主要操作", objectName="primary"))
        buttons.addWidget(QPushButton("普通操作"))
        disabled = QPushButton("暂不可用", objectName="primary")
        disabled.setEnabled(False)
        buttons.addWidget(disabled)
        examples.addLayout(buttons)
        form = QFormLayout()
        field = QLineEdit("输入与选中文本")
        field.setAccessibleName("主题预览输入框")
        form.addRow("文本", field)
        combo = QComboBox()
        combo.addItems(["下拉选项", "菜单弹出预览", "选中状态"])
        form.addRow("下拉", combo)
        number = QSpinBox()
        number.setRange(0, 128)
        number.setValue(64)
        form.addRow("数值", number)
        examples.addLayout(form)
        check = QCheckBox("复选框与焦点预览")
        check.setChecked(True)
        examples.addWidget(check)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setValue(55)
        examples.addWidget(slider)
        progress = QProgressBar()
        progress.setValue(55)
        examples.addWidget(progress)
        menu_button = QToolButton()
        menu_button.setText("菜单预览")
        menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(menu_button)
        menu.addAction("可用菜单项")
        menu.addAction("禁用菜单项").setEnabled(False)
        menu.addSeparator()
        menu.addAction("勾选菜单项").setCheckable(True)
        menu.actions()[-1].setChecked(True)
        menu_button.setMenu(menu)
        examples.addWidget(menu_button)
        content.addWidget(preview)
        content.addStretch()

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply |
                                        QDialogButtonBox.StandardButton.Cancel)
        self.apply_button = self.buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.setText("应用")
        self.apply_button.setObjectName("primary")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.apply_button.clicked.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.appearance.currentIndexChanged.connect(self._preview)
        self.apply_button.setDefault(True)
        self.color.textChanged.connect(self._preview)
        self._preview()

    def values(self):
        return validate_theme({"appearance": self.appearance.currentData(), "accent": self.color.text()})

    def _preview(self, *_):
        try:
            values = self.values()
        except ValueError:
            self.error.setText("请输入完整的 #RRGGBB 颜色，例如 #65529A。")
            self.apply_button.setEnabled(False)
            self._invalid(True)
            return
        self.error.clear()
        self.apply_button.setEnabled(True)
        self._invalid(False)
        for key, button in self.preset_buttons.items():
            button.setChecked(ACCENT_PRESETS[key] == values["accent"])
        self.manager.apply(values)

    def _invalid(self, invalid):
        if self.color.property("invalid") != invalid:
            self.color.setProperty("invalid", invalid)
            self.color.style().unpolish(self.color)
            self.color.style().polish(self.color)

    def _select_preset(self, color):
        if self.color.text() == color:
            self._preview()
        else:
            self.color.setText(color)

    def _choose_color(self):
        dialog = QColorDialog(QColor(self.manager.current["accent"]), self)
        dialog.setWindowTitle("选择主题色")
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        # Re-polishing QColorDialog during its own color signal can destroy Qt
        # internals on Windows. Preview only after its event loop has returned.
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        selected = dialog.selectedColor()
        from shiboken6 import delete
        self.manager._roots.pop(dialog, None)
        delete(dialog)
        if accepted and selected.isValid():
            self.color.setText(selected.name().upper())

    def accept(self):
        try:
            values = self.values()
            self.manager.persist(self.owner, values)
        except (ValueError, OSError) as exc:
            self.error.setText(f"主题未保存：{exc}")
            return
        self._committed = True
        super().accept()

    def done(self, result):
        # Escape, the title-bar close button and reject() all pass through done().
        if not self._committed:
            self.manager.apply(self._entry)
        super().done(result)


def install_theme(owner):
    """Install after V3 layout composition; safe to call again on the same owner."""
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("install_theme requires QApplication")
    manager = getattr(app, "_v3_theme_manager", None)
    if manager is None or not isValid(manager):
        manager = ThemeManager(app)
        app._v3_theme_manager = manager
    owner.theme_manager = manager
    manager.bind(owner)
    action = getattr(owner, "theme_action", None)
    if action is None or not isValid(action):
        action = owner.settings_menu.addAction("外观与主题…")
        action.setObjectName("v3ThemeSettings")
        action.triggered.connect(lambda checked=False: manager.show_settings(owner))
        owner.theme_action = action
    return manager
