"""Deliberate value editing and context-sized pixel sliders for V3 only."""
from PySide6.QtCore import QObject, QEvent, QPointF
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QAbstractSpinBox, QSlider, QComboBox, QAbstractScrollArea


class WheelGuard(QObject):
    """Ignore accidental value-changing wheel events inside one V3 workbench."""
    def eventFilter(self, target, event):
        if event.type() != QEvent.Type.Wheel or not isinstance(target, (QAbstractSpinBox, QSlider, QComboBox)):
            return False
        current = target
        scroll_area = None
        while current is not None:
            if scroll_area is None and isinstance(current, QAbstractScrollArea):
                scroll_area = current
            if current is self.parent():
                if scroll_area is not None:
                    viewport = scroll_area.viewport()
                    forwarded = QWheelEvent(QPointF(viewport.mapFromGlobal(event.globalPosition().toPoint())),
                                            event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                                            event.buttons(), event.modifiers(), event.phase(), event.inverted())
                    QApplication.sendEvent(viewport, forwarded)
                event.accept()
                return True
            current = current.parent()
        return False


def pixel_slider_bounds(field, width, height, pixel_size, value, hard_bounds):
    """Useful drag ranges, extended to include existing explicit values losslessly."""
    width, height, pixel_size = max(1, width), max(1, height), max(1, pixel_size)
    bounds = {
        'baseline': (0, height),
        'offset_x': (-width, width),
        'offset_y': (-height, height),
        'spacing': (-width, width),
        'pixel_size': (1, max(32, height * 2)),
        'width': (1, max(32, pixel_size * 2, width)),
        'height': (1, max(32, pixel_size * 2, height)),
        'despeckle': (0, min(16, max(1, min(width, height) // 2))),
    }.get(field, hard_bounds)
    return max(hard_bounds[0], min(bounds[0], value)), min(hard_bounds[1], max(bounds[1], value))


def control_layout_report(root):
    """Measure actual style subcontrols in logical pixels (also in frozen smoke).

    No scaling override: callers record the real platform/DPR separately.
    """
    from PySide6.QtWidgets import (QSpinBox, QDoubleSpinBox, QStyle, QWidget,
                                   QStyleOptionSpinBox, QStyleOptionComboBox)
    reports = []
    for control in root.findChildren(QWidget):
        if not isinstance(control, (QSpinBox, QDoubleSpinBox, QComboBox)):
            continue
        if not control.isVisible():
            continue
        style = control.style()
        if isinstance(control, QComboBox):
            option = QStyleOptionComboBox()
            control.initStyleOption(option)
            cc = QStyle.ComplexControl.CC_ComboBox
            names = (QStyle.SubControl.SC_ComboBoxArrow, QStyle.SubControl.SC_ComboBoxEditField)
        else:
            option = QStyleOptionSpinBox()
            control.initStyleOption(option)
            cc = QStyle.ComplexControl.CC_SpinBox
            names = (QStyle.SubControl.SC_SpinBoxUp, QStyle.SubControl.SC_SpinBoxDown,
                     QStyle.SubControl.SC_SpinBoxEditField)
        rects = [style.subControlRect(cc, option, name, control) for name in names]
        buttons, edit = rects[:-1], rects[-1]
        valid = (control.height() >= 34 and edit.width() >= 24 and
                 all(control.rect().contains(rect) and rect.width() >= 24 and rect.height() >= 16
                     and not edit.intersects(rect) for rect in buttons))
        valid = valid and all(0 <= rect.left() - edit.right() - 1 <= 10 for rect in buttons)
        if len(buttons) == 2:
            valid = valid and abs(buttons[1].top() - buttons[0].bottom() - 1) <= 1
        reports.append(dict(kind=type(control).__name__, name=control.accessibleName(),
                            size=[control.width(), control.height()],
                            rects=[[r.x(), r.y(), r.width(), r.height()] for r in rects], passed=bool(valid)))
    return reports
