"""Token based V3 widget styles; application rules are scoped to V3 roots."""
from __future__ import annotations

import re
from pathlib import Path


def style_sheet(tokens=None, *, scoped=False):
    """Render one token set. ``scoped=True`` is for QApplication.styleSheet()."""
    if tokens is None:
        from .v3_theme import theme_tokens
        tokens = theme_tokens("light", "#65529A")
    sheet = STYLE
    assets = Path(__file__).with_name("assets")
    for direction in ("up", "down"):
        sheet = sheet.replace("@arrow_" + direction + "@",
                              (assets / f"control-{direction}.svg").as_posix())
    for name, value in tokens.items():
        if isinstance(value, str):
            sheet = sheet.replace("@" + name + "@", value)
    if not scoped:
        return sheet

    def scope(match):
        selectors = []
        for selector in match[1].split(","):
            selector = selector.strip()
            # Include the root itself (a QDialog/QMenu/QMainWindow) and descendants.
            root = re.sub(r"^([\w-]+(?:#[\w-]+)?(?:\[[^\]]*\])?)",
                          r'\1[v3Theme="true"]', selector, count=1)
            selectors.extend((root, 'QWidget[v3Theme="true"] ' + selector))
        return ",\n".join(selectors) + " {" + match[2] + "}"

    return re.sub(r"([^{}]+)\{([^{}]*)\}", scope, sheet)


STYLE = """
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; font-size: 12px; color: @text@; }
QMainWindow, QDialog, QWidget#root { background: @window@; }
QLabel { background: transparent; }
QWidget:disabled { color: @disabled_text@; }
QFrame#surface, QFrame#homeCard, QFrame#themeCard, QWidget#propertySection,
QScrollArea, QTabWidget::pane { background: @surface@; border: 1px solid @border@; border-radius: 8px; }
QScrollArea > QWidget > QWidget { background: @surface@; }
QFrame#homeCard, QFrame#themeCard { padding: 6px; }
QFrame#demo, QLabel#localStatus { background: @tint@; color: @accent_text@; border-radius: 7px; padding: 7px; }
QLabel#heading { font-size: 14px; font-weight: 600; }
QLabel#pageTitle { font-size: 19px; font-weight: 700; }
QLabel#hint, QLabel#muted, QLabel#homeHint { color: @muted@; }
QLabel#scope, QLabel#demoText { color: @accent_text@; font-weight: 600; }
QLabel#warning, QLabel#themeError { color: @danger@; }
QWidget#v3Sidebar { background: @raised@; border: 1px solid @border@; border-radius: 9px; }
QLabel#sidebarBrand { font-size: 16px; font-weight: 700; color: @accent_text@; padding: 8px 3px; }
QToolButton, QPushButton {
    min-height: 36px; padding: 5px 10px; border-radius: 8px;
    background: @surface@; color: @text@; border: 1px solid @border@;
}
QToolButton:hover, QPushButton:hover { background: @tint@; border-color: @accent_text@; }
QToolButton:pressed, QPushButton:pressed { background: @pressed@; border-color: @accent_text@; }
QToolButton:checked, QPushButton:checked { background: @tint@; border: 2px solid @accent_text@; color: @accent_text@; font-weight: 600; }
QToolButton:focus, QPushButton:focus { border: 2px solid @accent_text@; }
QToolButton#navItem { text-align: left; padding: 7px 8px; }
QPushButton#primary, QToolButton#primary { background: @accent@; color: @on_accent@; border-color: @accent@; font-weight: 600; }
QPushButton#primary:hover, QToolButton#primary:hover { background: @accent_hover@; border-color: @accent_hover@; }
QPushButton#primary:pressed, QToolButton#primary:pressed { background: @accent_pressed@; border-color: @accent_pressed@; }
QPushButton#primary:focus, QToolButton#primary:focus { border: 2px solid @text@; }
QPushButton#danger, QToolButton#danger { color: @danger@; background: @danger_surface@; border-color: @danger@; }
QPushButton#danger:hover, QToolButton#danger:hover { background: @danger_hover@; }
QPushButton#danger:pressed, QToolButton#danger:pressed { background: @danger_hover@; border: 2px solid @danger@; }
QToolButton#sectionToggle { text-align: left; background: @raised@; }
QToolButton#sectionToggle:checked { background: @tint@; }
QToolButton#sectionToggle:hover { background: @pressed@; }
QToolButton#draftReturn { background: @warning_surface@; color: @warning@; border-color: @warning@; }
QToolButton#draftReturn:hover, QToolButton#draftReturn:pressed { background: @raised@; }
QComboBox, QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
    min-height: 24px; padding: 4px 8px; background: @surface@; color: @text@;
    border: 1px solid @border@; border-radius: 7px;
    selection-background-color: @accent@; selection-color: @on_accent@;
}
QComboBox:hover, QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover,
QSpinBox:hover, QDoubleSpinBox:hover { border-color: @accent_text@; }
QComboBox:focus, QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid @accent_text@; }
QLineEdit[invalid="true"] { border: 2px solid @danger@; }
QLineEdit:read-only, QTextEdit:read-only, QPlainTextEdit:read-only { background: @raised@; }
QSpinBox, QDoubleSpinBox { padding-right: 4px; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right; width: 28px;
    margin: 1px 1px 0 0; border-top-right-radius: 6px; background: @raised@;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right; width: 28px;
    margin: 0 1px 1px 0; border-bottom-right-radius: 6px; background: @raised@;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("@arrow_up@"); width: 10px; height: 6px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("@arrow_down@"); width: 10px; height: 6px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: @tint@; }
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed { background: @pressed@; }
QComboBox { padding-right: 4px; }
QComboBox::drop-down {
    width: 28px; subcontrol-origin: border; subcontrol-position: top right;
    margin: 1px; border: none; border-top-right-radius: 6px; border-bottom-right-radius: 6px; background: @raised@;
}
QComboBox::drop-down:hover { background: @tint@; }
QComboBox::down-arrow { image: url("@arrow_down@"); width: 10px; height: 6px; }
QComboBox QAbstractItemView {
    background: @surface@; color: @text@; border: 1px solid @border@;
    selection-background-color: @accent@; selection-color: @on_accent@; outline: 0;
}
QListWidget, QTreeView, QTableView, QAbstractItemView {
    background: @surface@; alternate-background-color: @raised@; color: @text@;
    border: 1px solid @border@; border-radius: 6px; outline: 0;
    selection-background-color: @accent@; selection-color: @on_accent@;
}
QListWidget::item, QTreeView::item { padding: 7px 6px; border-radius: 4px; }
QListWidget::item:hover, QTreeView::item:hover { background: @tint@; color: @text@; }
QListWidget::item:selected, QTreeView::item:selected { background: @accent@; color: @on_accent@; }
QListWidget::item:selected:!active, QTreeView::item:selected:!active { background: @tint@; color: @accent_text@; }
QHeaderView::section { background: @raised@; color: @text@; padding: 6px; border: 1px solid @border@; }
QGroupBox { background: @surface@; border: 1px solid @border@; border-radius: 10px; margin-top: 12px; padding: 12px 10px 10px; }
QGroupBox::title { color: @accent_text@; subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QCheckBox, QRadioButton { spacing: 8px; padding: 4px; border: 1px solid transparent; }
QCheckBox:hover, QRadioButton:hover { background: @tint@; border-radius: 5px; }
QCheckBox:focus, QRadioButton:focus { border: 1px solid @accent_text@; border-radius: 5px; }
QSlider::groove:horizontal { height: 6px; background: @border@; border-radius: 3px; }
QSlider::handle:horizontal { background: @accent_text@; width: 16px; margin: -5px 0; border-radius: 7px; }
QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus { border: 2px solid @text@; }
QProgressBar { background: @raised@; color: @text@; border: 1px solid @border@; border-radius: 5px; text-align: center; }
QProgressBar::chunk { background: @tint@; }
QTabBar::tab { padding: 7px 11px; background: @raised@; color: @muted@; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { background: @surface@; color: @accent_text@; border-bottom: 2px solid @accent_text@; }
QTabBar::tab:hover { background: @tint@; color: @text@; }
QMenuBar, QMenu, QStatusBar, QToolBar { background: @surface@; color: @text@; }
QMenuBar::item { padding: 5px 9px; background: transparent; }
QMenuBar::item:selected, QMenuBar::item:pressed { background: @tint@; color: @accent_text@; }
QMenu { border: 1px solid @border@; padding: 5px; }
QMenu::item { padding: 7px 26px 7px 22px; border-radius: 4px; }
QMenu::item:selected { background: @accent@; color: @on_accent@; }
QMenu::separator { height: 1px; background: @border@; margin: 5px 8px; }
QToolTip { background: @raised@; color: @text@; border: 1px solid @border@; padding: 6px; }
QSplitter::handle { background: @border@; }
QSplitter::handle:hover { background: @accent_text@; }
QScrollBar:vertical { width: 12px; background: @raised@; margin: 0; }
QScrollBar:horizontal { height: 12px; background: @raised@; margin: 0; }
QScrollBar::handle:vertical { background: @scroll@; min-height: 26px; border-radius: 5px; }
QScrollBar::handle:horizontal { background: @scroll@; min-width: 26px; border-radius: 5px; }
QScrollBar::handle:hover, QScrollBar::handle:pressed { background: @accent_text@; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QPushButton:disabled, QToolButton:disabled, QPushButton#primary:disabled, QToolButton#primary:disabled,
QPushButton#danger:disabled, QToolButton#danger:disabled, QToolButton#draftReturn:disabled,
QToolButton#sectionToggle:disabled, QComboBox:disabled, QLineEdit:disabled, QTextEdit:disabled,
QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QAbstractItemView:disabled {
    background: @disabled@; color: @disabled_text@; border: 1px solid @border@; font-weight: 400;
}
QMenu::item:disabled, QMenuBar::item:disabled, QTabBar::tab:disabled { color: @disabled_text@; background: @surface@; }
QScrollBar::handle:disabled, QSlider::handle:horizontal:disabled { background: @disabled_text@; }
"""
