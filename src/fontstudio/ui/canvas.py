"""Square-pixel canvas with exact scaling, selection and direct editing."""
from __future__ import annotations
from copy import deepcopy
from PySide6.QtCore import Qt, Signal, QRectF, QSize, QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QImage
from PySide6.QtWidgets import QWidget


class PixelCanvas(QWidget):
    edited = Signal(object)
    hovered = Signal(int, int)
    selectionChanged = Signal(object)

    def __init__(self, editable=True):
        super().__init__()
        self.pixels = [[0] * 16 for _ in range(16)]
        self.editable = editable
        self.zoom = 18 if editable else 2
        self.fit_to_view = True
        self.grid = editable
        self.show_baseline = True
        self.eraser = False
        self.selection_mode = False
        self.selection = None
        self.highlight = set()
        self.baseline = None
        self.pan = QPointF()
        self._pan_start = None
        self._start = None
        self._drawing = False
        self._last_point = None
        self._before = None
        self._paint_value = 1
        self._raster = None
        self.empty_message = ''
        self.setMouseTracking(True)
        self.setMinimumSize(180, 150) if editable else self.setMinimumSize(110, 60)
        self.setToolTip('左键绘制，右键擦除；固定倍率下可中键拖动。' if editable else '等比显示，像素保持正方形；固定倍率下可中键拖动。')

    def sizeHint(self):
        return QSize(420, 320) if self.editable else QSize(280, 155)

    def set_pixels(self, pixels, baseline=None):
        self.pixels = deepcopy(pixels) if pixels else [[0]]
        self.baseline = baseline
        self.empty_message = ''
        self.highlight = set()
        self.selection = None
        self._raster = None
        self.updateGeometry()
        self.update()

    def geometry_values(self):
        height, width = len(self.pixels), len(self.pixels[0])
        available = max(0.01, min((self.width()-20)/width, (self.height()-20)/height))
        if self.fit_to_view:
            # Whole-number enlargement keeps every source pixel the same size.
            # Downscale only when a display cannot fit even at 1x.
            zoom = max(1, int(available)) if self.editable or available >= 1 else available
            pan = QPointF()
        else:
            zoom, pan = self.zoom, self.pan
        return width, height, zoom, (self.width()-width*zoom)/2+pan.x(), (self.height()-height*zoom)/2+pan.y()

    def raster(self):
        if self._raster is None:
            height, width = len(self.pixels), len(self.pixels[0])
            data = bytes(int(pixel) for row in self.pixels for pixel in row)
            self._raster = QImage(data, width, height, width, QImage.Format.Format_Indexed8).copy()
            self._raster.setColorTable([QColor('#ffffff' if self.editable else '#081722').rgba(),
                                        QColor('#514765' if self.editable else '#a4f1d9').rgba()])
        return self._raster

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#f7f5fb' if self.editable else '#122636'))
        if self.empty_message:
            painter.setPen(QColor('#9a90ac'))
            painter.drawText(self.rect().adjusted(15, 10, -15, -10), Qt.AlignmentFlag.AlignCenter, self.empty_message)
            return
        width, height, zoom, left, top = self.geometry_values()
        rect = QRectF(left, top, width*zoom, height*zoom)
        painter.fillRect(rect.adjusted(-3, -3, 3, 3), QColor('#ded6e9' if self.editable else '#355064'))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(rect, self.raster())
        for x, y in self.highlight:
            painter.fillRect(QRectF(left+x*zoom, top+y*zoom, zoom, zoom), QColor(240, 160, 50, 150))
        if self.grid and zoom >= 5:
            painter.setPen(QPen(QColor('#e9e3ee'), 1))
            for x in range(width+1):
                painter.drawLine(QPointF(left+x*zoom, top), QPointF(left+x*zoom, top+height*zoom))
            for y in range(height+1):
                painter.drawLine(QPointF(left, top+y*zoom), QPointF(left+width*zoom, top+y*zoom))
        if self.show_baseline and self.baseline is not None and 0 <= self.baseline <= height:
            painter.setPen(QPen(QColor('#df9b43'), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(left, top+self.baseline*zoom), QPointF(left+width*zoom, top+self.baseline*zoom))
        if self.selection:
            x1, y1, x2, y2 = self.selection
            painter.setPen(QPen(QColor('#8f7aca'), 2, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(left+x1*zoom, top+y1*zoom, (x2-x1+1)*zoom, (y2-y1+1)*zoom))

    def pixel_at(self, position):
        width, height, zoom, left, top = self.geometry_values()
        x, y = int((position.x()-left)//zoom), int((position.y()-top)//zoom)
        return (x, y) if 0 <= x < width and 0 <= y < height else None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton and not self.fit_to_view:
            self._pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            return
        point = self.pixel_at(event.position())
        if point is None:
            return
        self.hovered.emit(*point)
        if not self.editable:
            return
        if self.selection_mode:
            self._start = point
            self.selection = (*point, *point)
        else:
            self._drawing = True
            self._before = deepcopy(self.pixels)
            self._paint_value = 0 if self.eraser or event.button() == Qt.MouseButton.RightButton else 1
            self.pixels[point[1]][point[0]] = self._paint_value
            self._last_point = point
            self._raster = None
        self.update()

    def paint_to(self, point):
        # Fill every crossed cell when fast mouse moves skip native events.
        x0, y0 = self._last_point or point
        x1, y1 = point
        dx, dy = abs(x1-x0), -abs(y1-y0)
        sx, sy = 1 if x0 < x1 else -1, 1 if y0 < y1 else -1
        error = dx+dy
        while True:
            self.pixels[y0][x0] = self._paint_value
            if (x0, y0) == (x1, y1):
                break
            twice = 2*error
            if twice >= dy:
                error += dy
                x0 += sx
            if twice <= dx:
                error += dx
                y0 += sy
        self._last_point = point
        self._raster = None
        self.update()

    def mouseMoveEvent(self, event):
        if self._pan_start is not None:
            self.pan += event.position()-self._pan_start
            self._pan_start = event.position()
            self.update()
            return
        point = self.pixel_at(event.position())
        if point is not None:
            self.hovered.emit(*point)
            if self._drawing:
                self.paint_to(point)
            elif self._start is not None:
                x, y = self._start
                self.selection = (min(x, point[0]), min(y, point[1]), max(x, point[0]), max(y, point[1]))
                self.update()

    def mouseReleaseEvent(self, event):
        if self._pan_start is not None:
            self._pan_start = None
            self.unsetCursor()
        if self._drawing:
            point = self.pixel_at(event.position())
            if point is not None:
                self.paint_to(point)
            self._drawing = False
            if self.pixels != self._before:
                self.edited.emit(deepcopy(self.pixels))
        if self._start is not None:
            self._start = None
            self.selectionChanged.emit(self.selection)

    def transform(self, operation):
        old = deepcopy(self.pixels)
        height, width = len(old), len(old[0])
        x1, y1, x2, y2 = self.selection or (0, 0, width-1, height-1)
        patch = [row[x1:x2+1] for row in old[y1:y2+1]]
        if operation == 'invert':
            patch = [[1-p for p in row] for row in patch]
        elif operation == 'clear':
            patch = [[0 for p in row] for row in patch]
        elif operation == 'mirror_x':
            patch = [row[::-1] for row in patch]
        elif operation == 'mirror_y':
            patch = patch[::-1]
        elif operation == 'rotate':
            patch = [row[::-1] for row in patch[::-1]]
        elif operation in ('left', 'right', 'up', 'down'):
            dx = {'left': -1, 'right': 1}.get(operation, 0)
            dy = {'up': -1, 'down': 1}.get(operation, 0)
            ph, pw = len(patch), len(patch[0])
            patch = [[patch[y-dy][x-dx] if 0 <= y-dy < ph and 0 <= x-dx < pw else 0
                      for x in range(pw)] for y in range(ph)]
        for y, row in enumerate(patch, y1):
            self.pixels[y][x1:x2+1] = row
        self._raster = None
        if self.pixels != old:
            self.edited.emit(deepcopy(self.pixels))
        self.update()
