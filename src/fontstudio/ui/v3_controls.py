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
