"""Shared v3 pixel interaction and paint-style toolbars; legacy canvas stays unchanged."""
from copy import deepcopy

from PySide6.QtCore import Qt, Signal, QSize, QPointF
from PySide6.QtGui import QColor, QIcon, QIconEngine, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QPalette
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QGridLayout,
                               QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget)
from .canvas import PixelCanvas


TOOLS = (("画笔", "brush", "B"), ("橡皮", "eraser", "E"),
         ("选区", "select", "S"), ("平移", "pan", "H"),
         ("直线", "line", "L"), ("矩形", "rectangle", "R"),
         ("填充", "fill", "F"))
TRANSFORMS = (("反色", "invert"), ("水平镜像", "mirror_x"), ("垂直镜像", "mirror_y"),
              ("旋转 180°", "rotate"), ("左移", "left"), ("右移", "right"),
              ("上移", "up"), ("下移", "down"), ("清空", "clear"))


def _tool_pixmap(name, mode=QIcon.Mode.Normal):
    """Small code-native vector icons, no platform font or extra asset dependency."""
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    group = QPalette.ColorGroup.Disabled if mode == QIcon.Mode.Disabled else QPalette.ColorGroup.Active
    manager = getattr(QApplication.instance(), "_v3_theme_manager", None)
    ink = (QColor(manager.tokens["disabled_text" if mode == QIcon.Mode.Disabled else "text"]) if manager else
           QApplication.palette().color(group, QPalette.ColorRole.WindowText))
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(ink, 1.8, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "brush":
        p.drawPolygon(QPolygonF([QPointF(5, 15), QPointF(15, 5), QPointF(19, 9), QPointF(9, 19), QPointF(4, 20)]))
        p.drawLine(13, 7, 17, 11)
    elif name == "eraser":
        p.drawPolygon(QPolygonF([QPointF(4, 14), QPointF(13, 5), QPointF(20, 12), QPointF(12, 20), QPointF(10, 20)]))
        p.drawLine(8, 10, 15, 17)
        p.drawLine(10, 20, 21, 20)
    elif name == "select":
        p.setPen(QPen(ink, 1.8, Qt.PenStyle.DashLine))
        p.drawRect(4, 4, 16, 16)
    elif name == "rectangle":
        p.drawRect(4, 6, 16, 13)
    elif name == "line":
        p.drawLine(4, 20, 20, 4)
        p.drawRect(3, 18, 3, 3)
        p.drawRect(18, 3, 3, 3)
    elif name == "fill":
        p.drawPolygon(QPolygonF([QPointF(4, 12), QPointF(11, 5), QPointF(18, 12), QPointF(11, 19)]))
        p.drawLine(4, 12, 18, 12)
        p.drawLine(9, 3, 14, 8)
        p.setBrush(ink)
        p.drawEllipse(18, 16, 3, 5)
    elif name in ("pan", "position"):
        p.drawLine(12, 3, 12, 21)
        p.drawLine(3, 12, 21, 12)
        for x, y, dx, dy in ((12, 3, 3, 3), (12, 21, 3, -3), (3, 12, 3, 3), (21, 12, -3, 3)):
            if x == 12:
                p.drawLine(x, y, x-dx, y+dy); p.drawLine(x, y, x+dx, y+dy)
            else:
                p.drawLine(x, y, x+dx, y-dy); p.drawLine(x, y, x+dx, y+dy)
    elif name in ("undo", "redo"):
        if name == "redo":
            p.translate(24, 0); p.scale(-1, 1)
        p.drawArc(5, 7, 15, 13, -40*16, 240*16)
        p.drawPolyline(QPolygonF([QPointF(4, 4), QPointF(4, 11), QPointF(11, 11)]))
    elif name in ("left", "right", "up", "down"):
        p.translate(12, 12)
        p.rotate({"left": 180, "right": 0, "up": -90, "down": 90}[name])
        p.drawLine(-8, 0, 8, 0)
        p.drawLine(3, -5, 8, 0); p.drawLine(3, 5, 8, 0)
    elif name == "invert":
        p.setBrush(ink); p.drawPie(4, 4, 16, 16, 90*16, 180*16)
    elif name in ("mirror_x", "mirror_y"):
        if name == "mirror_y":
            p.translate(24, 0); p.rotate(90)
        p.setPen(QPen(ink, 1.4, Qt.PenStyle.DashLine))
        p.drawLine(12, 2, 12, 22)
        p.setPen(QPen(ink, 1.8))
        p.drawPolyline(QPolygonF([QPointF(8, 5), QPointF(3, 18), QPointF(8, 18), QPointF(8, 5)]))
        p.drawPolyline(QPolygonF([QPointF(16, 5), QPointF(21, 18), QPointF(16, 18), QPointF(16, 5)]))
    elif name == "rotate":
        p.drawArc(4, 4, 16, 16, 30*16, 290*16)
        p.drawPolyline(QPolygonF([QPointF(16, 3), QPointF(21, 7), QPointF(16, 9)]))
    elif name == "clear":
        p.drawRect(7, 7, 11, 14); p.drawLine(5, 6, 20, 6)
        p.drawLine(10, 3, 15, 3); p.drawLine(11, 10, 11, 18); p.drawLine(14, 10, 14, 18)
    p.end()
    return pixmap


class _ToolIcon(QIconEngine):
    def __init__(self, name):
        super().__init__()
        self.name = name

    def clone(self):
        return _ToolIcon(self.name)

    def paint(self, painter, rect, mode, state):
        painter.drawPixmap(rect, _tool_pixmap(self.name, mode))

    def pixmap(self, size, mode, state):
        return _tool_pixmap(self.name, mode).scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)


def tool_icon(name):
    return QIcon(_ToolIcon(name))


def icon_button(title, name, callback, *, checkable=False):
    button = QToolButton()
    button.setText(title)
    button.setAccessibleName(title)
    button.setToolTip(title)
    button.setIcon(tool_icon(name))
    button.setIconSize(QSize(22, 22))
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
    button.setCheckable(checkable)
    button.setMinimumSize(64, 58)
    button.clicked.connect(callback)
    return button


class PixelToolPanel(QWidget):
    """Same labelled icon palette and view options in both text and image editors."""
    def __init__(self, mode, *, position=False):
        super().__init__()
        self.mode = mode
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.buttons = {}
        self.group = QButtonGroup(self)
        grid = QGridLayout()
        grid.setSpacing(5)
        mapping = {"brush": 0, "eraser": 1, "select": 2, "position": 3,
                   "line": 4, "rectangle": 5, "fill": 6, "pan": 7}
        entries = list(TOOLS) + ([("字形定位", "position", "")] if position else [])
        for i, (title, tool, shortcut) in enumerate(entries):
            index = mapping[tool]
            button = icon_button(title, tool, lambda checked=False, value=index: mode.setCurrentIndex(value), checkable=True)
            button.setToolTip(f"{title}" + (f" ({shortcut})" if shortcut else " · 调整字形偏移参数"))
            self.group.addButton(button, index)
            self.buttons[tool] = button
            grid.addWidget(button, i // 4, i % 4)
        layout.addLayout(grid)
        mode.currentIndexChanged.connect(self._sync)
        self._sync(mode.currentIndex())
        self.hint = QLabel("画笔 · 拖动连笔；右键临时擦除")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        mode.currentIndexChanged.connect(self._hint)
        mode.hide()  # Kept as a compatibility state model.
        return

    def _sync(self, index):
        button = self.group.button(index)
        if button:
            button.setChecked(True)

    def _hint(self, index):
        self.hint.setText({0: "画笔 · 拖动连笔；右键临时擦除", 1: "橡皮 · 拖动擦除像素",
                           2: "选区 · 框选后可反色、镜像或移动；Esc 清除选区",
                           3: "字形定位 · 拖动改变偏移参数",
                           4: "直线 · 按下并拖动，松开完成",
                           5: "矩形 · 拖动绘制矩形边框",
                           6: "填充 · 填充连通区域；右键清除连通区域",
                           7: "平移 · 拖动查看画布；滚轮缩放"}.get(index, ""))


class PixelEditorCanvas(PixelCanvas):
    history = Signal(bool)
    positioned = Signal(int, int)
    zoomed = Signal(int)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.position_mode = False
        self.tool = "brush"
        self._position_start = None
        self._shape_start = None
        self.allowed = False
        self.guard = lambda: True

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() == Qt.MouseButton.MiddleButton or self.tool == "pan":
            if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
                return
            if self.fit_to_view:
                self.zoom = self.geometry_values()[2]
                self.fit_to_view = False
                self.zoomed.emit(self.zoom)
            self._pan_start = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if not self.allowed or not self.guard():
            return
        point = self.pixel_at(event.position())
        if point is None:
            return
        if self.position_mode:
            if event.button() == Qt.MouseButton.LeftButton:
                self._position_start = point
            return
        if self.tool in ("line", "rectangle", "fill"):
            if event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
                return
            self._before = deepcopy(self.pixels)
            self._paint_value = int(event.button() == Qt.MouseButton.LeftButton)
            if self.tool == "fill":
                self._fill(point)
                return
            self._shape_start = point
            self._drawing = True
            self._shape(point)
            return
        super().mousePressEvent(event)

    def _fill(self, point):
        old_value = self.pixels[point[1]][point[0]]
        if old_value == self._paint_value:
            return
        width, height = len(self.pixels[0]), len(self.pixels)
        x1, y1, x2, y2 = self.selection or (0, 0, width-1, height-1)
        pending = [point]
        while pending:
            x, y = pending.pop()
            if not (x1 <= x <= x2 and y1 <= y <= y2) or self.pixels[y][x] != old_value:
                continue
            self.pixels[y][x] = self._paint_value
            pending.extend(((x-1, y), (x+1, y), (x, y-1), (x, y+1)))
        self._raster = None
        if self.pixels != self._before:
            self.edited.emit(deepcopy(self.pixels))
        self.update()

    def _shape(self, point):
        self.pixels = deepcopy(self._before)
        start = self._shape_start
        self._last_point = start
        if self.tool == "line":
            self.paint_to(point)
        else:
            x1, x2 = sorted((start[0], point[0]))
            y1, y2 = sorted((start[1], point[1]))
            for x in range(x1, x2+1):
                self.pixels[y1][x] = self.pixels[y2][x] = self._paint_value
            for y in range(y1, y2+1):
                self.pixels[y][x1] = self.pixels[y][x2] = self._paint_value
            self._raster = None
            self.update()

    def mouseMoveEvent(self, event):
        if self._shape_start is not None:
            point = self.pixel_at(event.position())
            if point is not None:
                self._shape(point)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._shape_start is not None:
            point = self.pixel_at(event.position())
            if point is not None:
                self._shape(point)
            self._shape_start = None
            self._drawing = False
            self._last_point = None
            if self.pixels != self._before:
                self.edited.emit(deepcopy(self.pixels))
            return
        if self._position_start is not None:
            end = self.pixel_at(event.position())
            start, self._position_start = self._position_start, None
            if end is not None:
                self.positioned.emit(end[0]-start[0], end[1]-start[1])
            return
        if self.allowed or self._pan_start is not None:
            super().mouseReleaseEvent(event)

    def cancel_stroke(self):
        if self._drawing and self._before is not None:
            self.pixels = deepcopy(self._before)
            self._raster = None
        self._drawing = False
        self._start = self._shape_start = self._position_start = self._last_point = None
        self.update()
    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_stroke()
            self.selection = None
            self.update()
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Undo):
            self.history.emit(False); event.accept()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.history.emit(True); event.accept()
        elif event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (
                Qt.Key.Key_B, Qt.Key.Key_E, Qt.Key.Key_S, Qt.Key.Key_H,
                Qt.Key.Key_L, Qt.Key.Key_R, Qt.Key.Key_F):
            index = {Qt.Key.Key_B: 0, Qt.Key.Key_E: 1, Qt.Key.Key_S: 2, Qt.Key.Key_H: 7,
                     Qt.Key.Key_L: 4, Qt.Key.Key_R: 5, Qt.Key.Key_F: 6}[event.key()]
            self.mode_control.setCurrentIndex(index)
            event.accept()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        current = self.geometry_values()[2]
        if not event.angleDelta().y():
            return
        zoom = max(1, min(64, round(current * (1.25 if event.angleDelta().y() > 0 else .8))))
        if zoom == current:
            zoom = max(1, min(64, zoom + (1 if event.angleDelta().y() > 0 else -1)))
        self.zoom = zoom
        self.fit_to_view = False
        self.zoomed.emit(zoom)
        self.update()
        event.accept()


def configure_mode(canvas, mode):
    canvas.cancel_stroke()
    index = mode.currentIndex()
    canvas.eraser = index == 1
    canvas.selection_mode = index == 2
    canvas.position_mode = index == 3
    canvas.tool = {0: "brush", 1: "eraser", 2: "select", 3: "position", 4: "line",
                   5: "rectangle", 6: "fill", 7: "pan"}.get(index, "brush")
    canvas.mode_control = mode
    canvas.setCursor(Qt.CursorShape.OpenHandCursor if index == 7 else Qt.CursorShape.CrossCursor)


def make_mode():
    mode = QComboBox()
    mode.addItems(["画笔", "橡皮", "选区", "字形定位", "直线", "矩形", "填充", "平移"])
    return mode


def paint_selector(canvas, mode):
    """Always visible draw/erase icons, also while the parameter pane is active."""
    bar = QWidget()
    row = QHBoxLayout(bar)
    row.setContentsMargins(0, 0, 0, 0)
    group = QButtonGroup(bar)
    for title, name, index in (("画笔", "brush", 0), ("橡皮", "eraser", 1)):
        button = icon_button(title, name, lambda checked=False, i=index: mode.setCurrentIndex(i), checkable=True)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setMinimumSize(64, 30)
        group.addButton(button, index)
        row.addWidget(button)
    row.addStretch()
    mode.currentIndexChanged.connect(lambda index: group.button(index).setChecked(True) if group.button(index) else None)
    group.button(0).setChecked(True)
    return bar


def view_controls(canvas, original=None, *, baseline=False):
    row = QHBoxLayout()
    zoom = QComboBox()
    zoom.setAccessibleName("像素缩放")
    for title, value in (("适应", None), ("1×", 1), ("2×", 2), ("4×", 4),
                         ("8×", 8), ("16×", 16), ("24×", 24), ("32×", 32)):
        zoom.addItem(title, value)
    grid = QCheckBox("网格")
    grid.setChecked(True)
    base = QCheckBox("基线")
    base.setChecked(baseline)
    row.addWidget(QLabel("缩放")); row.addWidget(zoom, 1); row.addWidget(grid)
    if baseline:
        row.addWidget(base)
    def changed(*_):
        for view in (canvas, original):
            if view is not None:
                view.fit_to_view = zoom.currentData() is None
                view.zoom = zoom.currentData() or 1
                view.pan = QPointF()
                view.grid = grid.isChecked()
                view.show_baseline = base.isChecked()
                view.update()
    def zoomed(value):
        index = zoom.findData(value)
        zoom.blockSignals(True)
        if index < 0:
            zoom.addItem(f"{value}×", value)
            index = zoom.count()-1
        zoom.setCurrentIndex(index)
        zoom.blockSignals(False)
    zoom.currentIndexChanged.connect(changed)
    grid.toggled.connect(changed)
    base.toggled.connect(changed)
    canvas.zoomed.connect(zoomed)
    return row, zoom, grid, base


class EditorBody(QWidget):
    """Consistent left-side controls and right-side preview shell."""
    def __init__(self, parameters=None, tools=None):
        from PySide6.QtWidgets import QScrollArea, QSplitter, QTabWidget
        super().__init__()
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.sidebar = QTabWidget()
        self.sidebar.setMinimumWidth(290)
        self.sidebar.setMaximumWidth(480)
        self.parameter_scroll = None
        for title, widget in (("参数调节", parameters), ("像素工具", tools)):
            if widget is None:
                continue
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(widget)
            self.sidebar.addTab(scroll, title)
            if title == "参数调节":
                self.parameter_scroll = scroll
        self.preview = QWidget()
        self.preview.setMinimumWidth(250)
        self.preview_layout = QVBoxLayout(self.preview)
        self.preview_layout.setContentsMargins(8, 0, 0, 0)
        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(self.preview)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([350, 700])
        box.addWidget(self.splitter)


def fit_editor_window(window):
    from PySide6.QtWidgets import QApplication
    window.setMinimumSize(680, 440)
    screen = window.screen() or QApplication.primaryScreen()
    if screen:
        area = screen.availableGeometry()
        window.resize(min(1180, max(680, area.width()-60)),
                      min(800, max(440, area.height()-80)))


def transform_panel(callback):
    widget = QWidget()
    grid = QGridLayout(widget)
    grid.setContentsMargins(0, 0, 0, 0)
    buttons = {}
    for index, (title, operation) in enumerate(TRANSFORMS):
        button = icon_button(title, operation, lambda checked=False, op=operation: callback(op))
        grid.addWidget(button, index // 3, index % 3)
        buttons[operation] = button
    return widget, buttons
