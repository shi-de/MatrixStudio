"""Position-only glyph dragging and packed-data scan animation."""
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtWidgets import QWidget, QHBoxLayout, QPushButton, QComboBox, QSpinBox, QLabel, QDialog, QVBoxLayout
from fontstudio.core.packing import pixel_map
from .canvas import PixelCanvas


class GlyphPositionCanvas(PixelCanvas):
    offsetDragged = Signal(int, int)
    offsetStarted = Signal()

    def __init__(self):
        super().__init__(editable=False)
        self.grid = True
        self._origin = None
        self.setToolTip('左键拖动字形位置；只改变当前字的水平/垂直偏移，不绘制像素。')

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.pixel_at(event.position()) is not None:
            self._origin = event.position()
            self.offsetStarted.emit()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._origin is None:
            return super().mouseMoveEvent(event)
        zoom = self.geometry_values()[2]
        self.offsetDragged.emit(round((event.position().x() - self._origin.x()) / zoom),
                                round((event.position().y() - self._origin.y()) / zoom))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            self.mouseMoveEvent(event)
            self._origin = None
        else:
            super().mouseReleaseEvent(event)


class ScanControls(QWidget):
    """Deterministic visual scan of immutable packed pixels, never edits glyphs."""
    def __init__(self, canvas, layout_getter, parent=None):
        super().__init__(parent)
        self.canvas, self.layout_getter = canvas, layout_getter
        self.original = None
        self.order = []
        self.mapping = {}
        self.index = 0
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self.step)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.play = QPushButton('开始扫描')
        self.play.clicked.connect(self.toggle)
        row.addWidget(self.play)
        self.mode = QComboBox()
        self.mode.addItems(['按字节定位', '按字节写入', '逐像素渐显'])
        self.mode.currentIndexChanged.connect(self.restart)
        row.addWidget(self.mode)
        self.speed = QSpinBox()
        self.speed.setRange(10, 500)
        self.speed.setValue(60)
        self._update_speed_suffix(self.mode.currentIndex())
        self.speed.valueChanged.connect(self.timer.setInterval)
        row.addWidget(self.speed)
        self.mode.currentIndexChanged.connect(self._update_speed_suffix)
        self.info = QLabel('按当前存储顺序演示；不模拟硬件时序')
        row.addWidget(self.info, 1)
        self.play.setToolTip('暂停后可继续；修改模式或关闭时恢复完整点阵。演示不模拟硬件总线时序。')

    def _update_speed_suffix(self, index):
        self.speed.setSuffix(' ms/像素' if index == 2 else ' ms/字节')

    def toggle(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText('继续扫描')
            return
        if self.original is None:
            self.original = [row[:] for row in self.canvas.pixels]
            if not self.original or not self.original[0]:
                return
            height, width = len(self.original), len(self.original[0])
            layout = self.layout_getter()
            self.mapping = pixel_map(width, height, layout)
            self.order = sorted(self.mapping, key=lambda point: (
                self.mapping[point][0],
                self.mapping[point][1] if layout.bit_order == 'lsb' else -self.mapping[point][1]))
            self.index = 0
        if not self.order:
            return
        self.play.setText('暂停扫描')
        self.timer.start()
        self.step()

    def step(self):
        if self.original is None or not self.order:
            return
        mode = self.mode.currentIndex()
        if self.index >= len(self.order):
            self.index = 0
        if mode == 2:
            point = self.order[self.index]
            visible = set(self.order[:self.index + 1])
            self.canvas.set_pixels([[value if (x, y) in visible else 0
                                     for x, value in enumerate(row)]
                                    for y, row in enumerate(self.original)])
            self.canvas.highlight = {point}
            self.info.setText(f'像素 {self.index + 1}/{len(self.order)} · 当前位置 {point}')
            self.index += 1
        else:
            byte = self.mapping[self.order[self.index]][0]
            end = self.index + 1
            while end < len(self.order) and self.mapping[self.order[end]][0] == byte:
                end += 1
            points = set(self.order[self.index:end])
            if mode == 1:
                visible = set(self.order[:end])
                self.canvas.set_pixels([[value if (x, y) in visible else 0
                                         for x, value in enumerate(row)]
                                        for y, row in enumerate(self.original)])
            else:
                self.canvas.set_pixels(self.original)
            self.canvas.highlight = points
            self.info.setText(f'字节 {byte} · {end}/{len(self.order)} 个有效像素')
            self.index = end
        self.canvas.update()

    def reset(self):
        self.timer.stop()
        if self.original is not None:
            self.canvas.set_pixels(self.original)
        self.original = None
        self.order = []
        self.mapping = {}
        self.index = 0
        self.play.setText('开始扫描')
        self.info.setText('按当前存储顺序演示；不模拟硬件时序')
        self.canvas.highlight = set()
        self.canvas.update()

    def restart(self, *args):
        running = self.timer.isActive()
        self.reset()
        if running:
            self.toggle()


class ScanDialog(QDialog):
    def __init__(self, pixels, packing, title='字模', parent=None):
        super().__init__(parent)
        from copy import deepcopy
        self.packing = deepcopy(packing)
        self.setWindowTitle(f'动态扫描仿真 · {title}')
        self.resize(660, 500)
        layout = QVBoxLayout(self)
        label = QLabel('按字节定位、按字节写入或逐像素渐显。仅用于解释存储顺序，不模拟 MCU/OLED 总线时序。')
        label.setWordWrap(True)
        layout.addWidget(label)
        self.canvas = PixelCanvas(editable=False)
        self.canvas.grid = True
        self.canvas.set_pixels(pixels)
        layout.addWidget(self.canvas, 1)
        self.controls = ScanControls(self.canvas, lambda: self.packing, self)
        layout.addWidget(self.controls)
        close = QPushButton('关闭')
        close.clicked.connect(self.reject)
        layout.addWidget(close)

    def done(self, result):
        self.controls.reset()
        super().done(result)
