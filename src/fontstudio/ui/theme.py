"""Original Qt styling inspired by Filee's soft light surfaces and purple accent.

Reference: KnifeLemon/Filee, Styles/Soft.axaml and Views/MainWindow.axaml.
No Filee assets, components or application code are bundled.
"""
from pathlib import Path

STYLE = '''
QMainWindow, QWidget#workspaceBody { background: #f6f5f1; }
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 12px; color: #292735; }
QToolBar { background: #ffffff; padding: 8px 14px; spacing: 7px; border: 0; border-bottom: 1px solid #e6e3de; }
QToolBar QToolButton { background: #ffffff; color: #423e50; padding: 7px 12px; border: 1px solid #e6e3de; border-radius: 8px; }
QToolBar QToolButton:hover { background: #f0edf9; border-color: #b7afe5; }
QToolBar QToolButton:disabled { color: #aaa6af; background: #f6f5f2; }
QToolBar QLabel { color: #353043; }
QFrame#panel { background: #ffffff; border: 1px solid #e5e2dc; border-radius: 14px; }
QFrame#navRail { background: #ffffff; border: 1px solid #e5e2dc; border-radius: 14px; }
QFrame#navRail QToolButton { background: transparent; border: 0; border-radius: 10px; padding: 0; color: #7d7789; font-size: 12px; font-weight: 600; }
QFrame#navRail QToolButton:hover { background: #f3f0fa; color: #6255ac; }
QFrame#navRail QToolButton:checked { background: #eae5fa; color: #6655b7; }
QLabel#railLogo { background: #7f77dd; color: white; font-size: 18px; font-weight: 700; border-radius: 10px; }
QLabel#railCaption { color: #89838f; font-size: 10px; }
QPushButton, QToolButton { background: #ffffff; border: 1px solid #dedbe4; padding: 6px 9px; border-radius: 8px; }
QPushButton:hover, QToolButton:hover { border-color: #aca1db; background: #f6f3fd; }
QPushButton:pressed, QToolButton:pressed { background: #eae4f8; border-color: #7f77dd; }
QPushButton:disabled, QToolButton:disabled { color: #aaa5b0; background: #f5f3f0; border-color: #ece9e4; }
QPushButton#primary { background: #7f77dd; color: #ffffff; border: 0; padding: 10px 12px; font-weight: 600; }
QPushButton#primary:hover { background: #6e64c6; }
QPushButton#primary:pressed { background: #5f55ad; }
QPushButton#primary:disabled { background: #ddd8ee; color: #9187aa; }
QToolButton:checked { background: #eee8fa; color: #6555aa; border-color: #b2a4db; }
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit { background: #fcfbf9; border: 1px solid #e0dce5; border-radius: 7px; padding: 5px; selection-background-color: #e4dcf7; selection-color: #3d335d; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: #9a8bd6; background: #ffffff; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled, QPlainTextEdit:disabled { color: #aaa5b0; background: #f5f3f0; }
QSpinBox, QDoubleSpinBox { padding-right: 0px; min-height: 20px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 21px; border-left: 1px solid #e0dce5; border-bottom: 1px solid #e0dce5; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 21px; border-left: 1px solid #e0dce5; }
QSpinBox QLineEdit, QDoubleSpinBox QLineEdit { border: 0; border-radius: 0; padding: 0; background: transparent; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("__ASSETS__/spin-up.svg"); width: 10px; height: 6px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("__ASSETS__/spin-down.svg"); width: 10px; height: 6px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: #eee8fa; }
QComboBox QAbstractItemView { background: #ffffff; border: 1px solid #e0dce5; selection-background-color: #ede7fa; selection-color: #4e426f; padding: 4px; }
QListWidget { background: #fcfbf9; border: 1px solid #ebe7e1; border-radius: 9px; outline: 0; }
QListWidget::item { padding: 4px; border-radius: 7px; }
QListWidget::item:hover { background: #f3eff9; }
QListWidget::item:selected { color: #6655ac; background: #ece5f9; }
QGroupBox { font-weight: 600; border: 0; border-top: 1px solid #eeeae4; margin-top: 12px; padding: 14px 0 0; }
QGroupBox::title { subcontrol-origin: margin; left: 0; padding: 0 7px 0 0; color: #55505f; }
QTabWidget::pane { border: 0; background: #ffffff; border-radius: 10px; }
QTabBar::tab { color: #82798d; padding: 7px 11px; margin: 2px; background: transparent; border-radius: 7px; }
QTabBar::tab:hover { background: #f6f2fa; }
QTabBar::tab:selected { background: #eee8fa; color: #6555ad; font-weight: 600; }
QLabel#muted { color: #888190; font-size: 11px; }
QLabel#section { color: #393342; font-weight: 600; font-size: 14px; }
QLabel#notice { background: #f1edf9; color: #746292; border-radius: 9px; padding: 8px; font-size: 11px; }
QLabel#state { background: #f0ecf9; color: #7763ac; border-radius: 10px; padding: 5px 12px; }
QPlainTextEdit#arrayCode { background: #faf8fe; color: #5c4b7c; border: 0; border-radius: 10px; padding: 8px; }
QStatusBar { background: #f6f5f1; color: #82798b; border-top: 1px solid #e8e4de; }
QStatusBar::item { border: 0; }
QSplitter::handle { background: #f6f5f1; width: 9px; height: 7px; }
QScrollArea { border: 0; background: #ffffff; }
QScrollArea > QWidget > QWidget { background: #ffffff; }
QCheckBox { spacing: 5px; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #c9c0d7; border-radius: 4px; background: #ffffff; }
QCheckBox::indicator:checked { background: #7f77dd; border: 1px solid #7f77dd; image: none; }
QCheckBox::indicator:disabled { background: #eeeae4; border-color: #ded9e4; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #d6cedf; min-height: 28px; border-radius: 3px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSlider::groove:horizontal { height: 5px; background: #e9e4ef; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #a99bdf; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: #7f77dd; }
QToolTip { background: #ffffff; color: #534565; border: 1px solid #ded5eb; padding: 6px; }
'''.replace('__ASSETS__', (Path(__file__).resolve().parent / 'assets').as_posix())
