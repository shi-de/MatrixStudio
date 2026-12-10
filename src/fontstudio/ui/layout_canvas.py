"""Read-only raster with draggable placement boxes; never edits glyph pixels."""
import math
import json
from .glyph_list import GLYPH_MIME, OBJECT_MIME
from PySide6.QtCore import Qt, Signal, QRectF, QPointF
from PySide6.QtGui import QPainter, QPen, QColor
from .canvas import PixelCanvas


def snap_coordinate(value, step=0):
    """Round a drag coordinate to a legal grid intersection (ties toward +∞)."""
    if step:
        value = math.floor((value + step / 2) / step) * step
        return max(math.ceil(-32768 / step) * step, min(32767 // step * step, value))
    return max(-32768, min(32767, value))


class LayoutCanvas(PixelCanvas):
    nodeSelected = Signal(str)
    nodeMoved = Signal(str, int, int)
    dragStarted = Signal()
    dragFinished = Signal()
    deleteRequested = Signal()
    undoRequested = Signal()
    redoRequested = Signal()
    glyphDropped = Signal(str, str, int, int)

    def __init__(self):
        super().__init__(editable=False)
        self.layout_enabled = False
        self.boxes = []
        self.selected_id = ''
        self._drag = None
        self.layout_grid = False
        self.snap_step = 0
        self.drop_source = None
        self.drop_enabled = False
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolTip('布局模式：左键选中并拖动；方向键移动1像素，Shift移动8像素；Delete删除。固定倍率可中键拖动视图。')

    def set_layout_aids(self, grid, step):
        self.layout_grid = bool(grid)
        self.snap_step = step if step in (2, 4, 8) else 0
        self.update()

    def set_layout(self, pixels, boxes, selected, enabled):
        self.set_pixels(pixels)
        self.boxes = boxes
        self.selected_id = selected
        self.layout_enabled = enabled
        if not enabled:
            self._drag = None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.layout_enabled:
            return
        width, height, zoom, left, top = self.geometry_values()
        painter = QPainter(self)
        painter.setClipRect(QRectF(left, top, width * zoom, height * zoom))
        spacing = self.snap_step or 8
        if self.layout_grid and zoom * spacing >= 8:
            painter.setPen(QPen(QColor(48, 74, 90, 110), 1))
            for x in range(0, width + 1, spacing):
                painter.drawLine(QPointF(left + x * zoom, top), QPointF(left + x * zoom, top + height * zoom))
            for y in range(0, height + 1, spacing):
                painter.drawLine(QPointF(left, top + y * zoom), QPointF(left + width * zoom, top + y * zoom))
        for identity, x, y, w, h in self.boxes:
            if identity == self.selected_id:
                painter.setPen(QPen(QColor('#dfbbff'), 2, Qt.PenStyle.DashLine))
                painter.drawRect(QRectF(left + x * zoom, top + y * zoom, w * zoom, h * zoom))

    def _screen_point(self, position):
        _, _, zoom, left, top = self.geometry_values()
        return math.floor((position.x() - left) / zoom), math.floor((position.y() - top) / zoom)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self.cancel_drag():
            event.accept()
            return
        if not self.layout_enabled or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus()
        if self.pixel_at(event.position()) is None:
            return
        x, y = self._screen_point(event.position())
        chosen = next((b for b in reversed(self.boxes) if b[1] <= x < b[1] + b[3] and b[2] <= y < b[2] + b[4]), None)
        already_selected = bool(chosen and chosen[0] == self.selected_id)
        self.nodeSelected.emit(chosen[0] if chosen else '')
        if already_selected:
            self._drag = (chosen[0], x, y, chosen[1], chosen[2], self.snap_step)
            self.dragStarted.emit()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return super().mouseMoveEvent(event)
        identity, sx, sy, ox, oy, step = self._drag
        x, y = self._screen_point(event.position())
        if (x, y) == (sx, sy):
            self.nodeMoved.emit(identity, ox, oy)
        else:
            self.nodeMoved.emit(identity, snap_coordinate(ox + x - sx, step), snap_coordinate(oy + y - sy, step))

    def mouseReleaseEvent(self, event):
        if self._drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self._drag = None
            self.dragFinished.emit()
        else:
            super().mouseReleaseEvent(event)

    def cancel_drag(self):
        """Restore the press-time position and leave the default select tool active."""
        if self._drag is None:
            return False
        identity, _, _, x, y, _ = self._drag
        self._drag = None
        self.nodeMoved.emit(identity, x, y)
        self.dragFinished.emit()
        return True

    def _accepts_glyph_drag(self, event):
        return (self.drop_enabled and event.source() is self.drop_source
                and (event.mimeData().hasFormat(OBJECT_MIME) or event.mimeData().hasFormat(GLYPH_MIME)))

    def dragEnterEvent(self, event):
        if self._accepts_glyph_drag(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self._accepts_glyph_drag(event) and self.pixel_at(event.position()) is not None:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        if not self._accepts_glyph_drag(event) or self.pixel_at(event.position()) is None:
            event.ignore()
            return
        try:
            if event.mimeData().hasFormat(OBJECT_MIME):
                payload = bytes(event.mimeData().data(OBJECT_MIME))
                if len(payload) > 256:
                    raise ValueError('oversize object payload')
                resource_id, key = payload.decode('utf-8'), ''
            else:
                payload = bytes(event.mimeData().data(GLYPH_MIME))
                if len(payload) > 4096:
                    raise ValueError('oversize glyph payload')
                resource_id, key = json.loads(payload)
            if (not isinstance(resource_id, str) or not resource_id
                    or not isinstance(key, str)):
                raise ValueError('invalid layout payload')
        except (ValueError, TypeError, UnicodeError):
            event.ignore()
            return
        x, y = self._screen_point(event.position())
        self.glyphDropped.emit(resource_id, key, snap_coordinate(x, self.snap_step),
                               snap_coordinate(y, self.snap_step))
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_drag()
            event.accept()
            return
        if not self.layout_enabled:
            return super().keyPressEvent(event)
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if ctrl and event.key() == Qt.Key.Key_Z:
            self.undoRequested.emit()
        elif ctrl and event.key() == Qt.Key.Key_Y:
            self.redoRequested.emit()
        elif event.key() == Qt.Key.Key_Delete:
            self.deleteRequested.emit()
        else:
            delta = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}.get(event.key())
            box = next((b for b in self.boxes if b[0] == self.selected_id), None)
            if delta is None or box is None:
                return super().keyPressEvent(event)
            step = 8 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.dragStarted.emit()
            self.nodeMoved.emit(box[0], max(-32768, min(32767, box[1] + delta[0] * step)), max(-32768, min(32767, box[2] + delta[1] * step)))
            self.dragFinished.emit()
        event.accept()
