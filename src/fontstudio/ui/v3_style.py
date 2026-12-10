from pathlib import Path


def style_sheet():
    assets = Path(__file__).with_name("assets")
    up = (assets / "spin-up.svg").resolve().as_posix()
    down = (assets / "spin-down.svg").resolve().as_posix()
    return STYLE.replace("__SPIN_UP__", up).replace("__SPIN_DOWN__", down)

"""Styles scoped to the independent V3 window and its child dialogs."""
STYLE = """
QToolButton, QPushButton {
    min-height: 30px; padding: 4px 10px; border-radius: 8px;
    background: #ffffff; color: #303442; border: 1px solid #c9c5d4;
}
QToolButton:hover, QPushButton:hover { background: #f0eef9; border-color: #8578b8; }
QToolButton:pressed, QPushButton:pressed { background: #ddd7f0; border-color: #685797; }
QToolButton:checked, QPushButton:checked {
    background: #e5dff6; border: 2px solid #7360a6; color: #443367; font-weight: 600;
}
QToolButton:focus, QPushButton:focus { border-color: #66518f; }
QPushButton#primary, QToolButton#primary {
    background: #65529a; color: white; border-color: #65529a; font-weight: 600;
}
QPushButton#primary:hover, QToolButton#primary:hover { background: #7864ae; border-color: #7864ae; }
QPushButton#primary:pressed, QToolButton#primary:pressed { background: #4d3b7a; border-color: #4d3b7a; }
QPushButton#danger, QToolButton#danger { color: #a3323a; background: #fff8f8; border-color: #ce949a; }
QPushButton#danger:hover, QToolButton#danger:hover { color: #922832; background: #fbe4e7; border-color: #b95260; }
QPushButton#danger:pressed, QToolButton#danger:pressed { background: #efc5cc; border-color: #9e3946; }
QPushButton:disabled, QToolButton:disabled,
QPushButton#primary:disabled, QToolButton#primary:disabled,
QPushButton#danger:disabled, QToolButton#danger:disabled {
    background: #edeef1; color: #8b909c; border-color: #d8dbe2; font-weight: 400;
}
QLabel#pageTitle { font-size: 19px; font-weight: 700; color: #30273e; }
QLabel#hint { color: #626574; }
QLabel#localStatus { background: #f4f1fa; color: #55466e; border-radius: 7px; padding: 7px; }
QGroupBox#configCard { background: #fff; border: 1px solid #dedbe7; border-radius: 10px; margin-top: 10px; padding: 12px 10px 10px; }
QGroupBox#configCard::title { color: #4f4267; left: 10px; padding: 0 5px; }
QWidget#propertySection { background: #fff; }
QToolButton#sectionToggle { text-align: left; background: #f4f2f8; color: #54496b; border: 1px solid #e0dce9; }
QToolButton#sectionToggle:checked { background: #eee9f7; border: 1px solid #d6cde7; }
QToolButton#sectionToggle:hover { background: #e8e1f4; border-color: #a99ac6; }
QToolButton#sectionToggle:pressed { background: #ddd3ef; }
QToolButton#draftReturn { background: #fff4dd; color: #815b1a; border: 1px solid #dfc589; }
QToolButton#draftReturn:hover { background: #ffebc4; border-color: #bf9a4d; }
QToolButton#draftReturn:pressed { background: #edd49b; }
QSpinBox, QDoubleSpinBox {
    min-height: 34px; padding: 3px 36px 3px 9px; border-radius: 8px;
    background: #fff; border: 1px solid #c9c5d4; selection-background-color: #ded7f0;
}
QSpinBox:hover, QDoubleSpinBox:hover { border-color: #9688bd; }
QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #65529a; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right; width: 30px; height: 17px;
    border-left: 1px solid #e0dce9; border-bottom: 1px solid #e0dce9;
    border-top-right-radius: 7px; background: #f8f6fc;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right; width: 30px; height: 17px;
    border-left: 1px solid #e0dce9; border-bottom-right-radius: 7px; background: #f8f6fc;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: #eae5f5; }
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed { background: #d9d0ed; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url(__SPIN_UP__); width: 10px; height: 6px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url(__SPIN_DOWN__); width: 10px; height: 6px;
}
QListWidget::item { padding: 7px 6px; border-radius: 6px; }
QListWidget::item:selected { background: #e7e2f2; color: #463b63; }
"""
