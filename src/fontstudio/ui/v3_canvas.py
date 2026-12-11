"""Stage 07 canvas events and workbench commands, separate from shared editors."""
from __future__ import annotations

import json
import math
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QMimeData, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QDrag, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFormLayout, QHBoxLayout, QVBoxLayout, QInputDialog,
                               QLabel, QListWidget, QMenu, QMessageBox, QPushButton, QSpinBox,
                               QStyle, QToolButton, QWidget)

from fontstudio.v3.canvas import CanvasService, compose_screen
from fontstudio.v3.model import Rect
from fontstudio.v3.image import fit_image, generate_image

MIME = "application/x-fontstudio-v3-element"


def snap_value(value, step):
    """Round a canvas coordinate to a grid; zero keeps the nearest pixel."""
    snapped = math.floor(value + .5) if not step else math.floor(value / step + .5) * step
    return max(-32768, min(32767, snapped))


def outside(rect, screen):
    return rect.x < 0 or rect.y < 0 or rect.x + rect.width > screen.width or rect.y + rect.height > screen.height


class ElementLibrary(QListWidget):
    """Only a drag explicitly started by this library authorizes a drop."""

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.tokens = {}
        self.setDragEnabled(True)
        self.setAccessibleName("元素库")

    def make_mime(self, element_id):
        token = uuid4().hex
        payload = {"session": self.session.session_id, "revision": self.session.revision,
                   "element": element_id, "token": token}
        self.tokens.clear()
        self.tokens[token] = payload
        mime = QMimeData()
        mime.setData(MIME, json.dumps(payload).encode("utf-8"))
        return mime

    def payload(self, mime):
        try:
            data = json.loads(bytes(mime.data(MIME)))
            if (not isinstance(data, dict) or self.tokens.get(data.get("token")) != data or
                    data.get("session") != self.session.session_id or
                    data.get("revision") != self.session.revision or
                    data.get("element") not in self.session.document.elements):
                return None
            return data
        except (ValueError, TypeError, UnicodeError):
            return None

    def startDrag(self, actions):
        item = self.currentItem()
        if item is None:
            return
        drag = QDrag(self)
        drag.setMimeData(self.make_mime(item.data(Qt.ItemDataRole.UserRole)))
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.tokens.clear()


class MemoryCanvas(QWidget):
    """Screen pixels plus editable frames; gestures never mutate the document."""

    selected = Signal(str)  # Compatibility for clients observing a single hit.
    selectionChanged = Signal(object)
    contextRequested = Signal(object)
    viewChanged = Signal(float)
    moved = Signal(object, int, int, int)
    command = Signal(str)
    dropped = Signal(str, int, int)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.layouts, self.image_layouts, self.preview_layouts = {}, {}, {}
        self.selected_ids = ()
        self._primary = None
        self._board = QRectF()
        self._scale = 1.0
        self.zoom = 1.0
        self.fit_all = False
        self.pan = QPointF(0, 0)
        self._view_gesture = None
        self._space_pan = False
        self.grid = False
        self.grid_spacing = 1
        self.snap = 0
        self.library = None
        self.before_move = lambda: True
        self._gesture = None
        self._hover = None
        self.setMinimumSize(220, 180)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

    def screen(self):
        doc = self.session.document
        return doc.screens[doc.active_screen_id]

    def sync_selection(self):
        selection = self.session.selection
        primary = selection[1] if selection and selection[0] == "instance" else None
        screen = self.screen()
        if primary is not None and primary not in screen.instances:
            self.session.select(None)
            primary = None
        if primary != self._primary or primary is None:
            self.selected_ids = (primary,) if primary in screen.instances else ()
        else:
            self.selected_ids = tuple(i for i in self.selected_ids if i in screen.instances)
        if self.selected_ids:
            self.selected_ids = CanvasService(self.session).expanded(list(self.selected_ids))
        self._primary = primary
        if self._gesture and self._gesture["revision"] != self.session.revision:
            self.cancel_gesture()

    def choose(self, ids):
        ids = CanvasService(self.session).expanded(list(ids)) if ids else ()
        self.selected_ids = tuple(ids)
        self._primary = ids[0] if ids else None
        self.selectionChanged.emit(self.selected_ids)
        if len(ids) == 1:
            self.selected.emit(ids[0])
        self.update()

    def geometry_for_screen(self):
        screen = self.screen()
        left, top, right, bottom = 0, 0, screen.width, screen.height
        if self.fit_all:
            for inst in screen.instances.values():
                if inst.visible:
                    r = inst.rect
                    left, top = min(left, r.x), min(top, r.y)
                    right, bottom = max(right, r.x + r.width), max(bottom, r.y + r.height)
        scale = max(0.002, min((self.width() - 64) / (right - left),
                               (self.height() - 90) / (bottom - top))) * self.zoom
        ox = (self.width() - (right - left) * scale) / 2 - left * scale + self.pan.x()
        oy = 48 - top * scale + self.pan.y()
        self._scale = scale
        self._board = QRectF(ox, oy, screen.width * scale, screen.height * scale)

    def reset_view(self):
        self.fit_all = False
        self.zoom = 1.0
        self.pan = QPointF(0, 0)
        self.geometry_for_screen()
        self.viewChanged.emit(self.zoom)
        self.update()

    def set_view_zoom(self, value, anchor=None):
        value = max(0.25, min(8.0, float(value)))
        self.geometry_for_screen()
        before = self.point(anchor) if anchor is not None else None
        self.zoom = value
        self.geometry_for_screen()
        if before is not None:
            after = self.point(anchor)
            self.pan += QPointF((after.x() - before.x()) * self._scale,
                                (after.y() - before.y()) * self._scale)
            self.geometry_for_screen()
        self.viewChanged.emit(self.zoom)
        self.update()

    def pan_by(self, delta):
        self.pan += delta
        self.geometry_for_screen()
        self.update()

    def point(self, position):
        return QPointF((position.x() - self._board.x()) / self._scale,
                       (position.y() - self._board.y()) / self._scale)

    def frame(self, rect, dx=0, dy=0):
        return QRectF(self._board.x() + (rect.x + dx) * self._scale,
                      self._board.y() + (rect.y + dy) * self._scale,
                      rect.width * self._scale, rect.height * self._scale)

    def composition(self):
        return compose_screen(self.screen(), self.layouts, self.image_layouts)

    def paintEvent(self, event):
        self.geometry_for_screen()
        screen = self.screen()
        p = QPainter(self)
        p.fillRect(self.rect(), self.palette().window())
        p.fillRect(self._board, QColor("#18232b"))
        p.setPen(self.palette().text().color())
        p.drawText(16, 24, f"OLED / {screen.width} × {screen.height} · 选择工具"
                   + (" · 共享草稿预览" if self.preview_layouts else ""))
        if self.grid:
            spacing = max(1, int(self.grid_spacing))
            # Do not render overly dense lines at low zoom; preserve the selected
            # pixel interval by increasing the interval only for display.
            display_step = spacing * max(1, math.ceil(6 / (spacing * self._scale)))
            p.setPen(QPen(QColor("#30414b"), 0))
            for x in range(0, screen.width + 1, display_step):
                px = self._board.x() + x * self._scale
                p.drawLine(QPointF(px, self._board.top()), QPointF(px, self._board.bottom()))
            for y in range(0, screen.height + 1, display_step):
                py = self._board.y() + y * self._scale
                p.drawLine(QPointF(self._board.left(), py), QPointF(self._board.right(), py))
        gesture = self._gesture
        delta = gesture.get("delta", (0, 0)) if gesture and gesture["kind"] == "move" else (0, 0)
        for inst in sorted(screen.instances.values(), key=lambda i: i.z_order):
            if not inst.visible:
                continue
            dx, dy = delta if inst.id in self.selected_ids else (0, 0)
            raster = self.image_layouts.get(inst.id)
            origin = raster.origin if raster is not None else None
            if raster is None:
                raster = self.preview_layouts.get(inst.id, self.layouts.get(inst.id))
                origin = raster.raster_origin if raster is not None else None
            if raster is not None:
                # Draw only lit pixels: upper dark/transparent pixels cannot erase lower light.
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#c9f4df"))
                ox, oy = origin
                for y, row in enumerate(raster.pixels):
                    for x, bit in enumerate(row):
                        if bit:
                            pixel = self.frame(Rect(ox + x, oy + y, 1, 1), dx, dy)
                            if pixel.intersects(QRectF(self.rect())):
                                p.drawRect(pixel)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for inst in sorted(screen.instances.values(), key=lambda i: i.z_order):
            if not inst.visible:
                continue
            dx, dy = delta if inst.id in self.selected_ids else (0, 0)
            color = "#aa98df" if inst.id in self.selected_ids else "#77bea9"
            if outside(inst.rect, screen):
                color = "#dc8a44"
            p.setPen(QPen(QColor(color), 2, Qt.PenStyle.DashLine if inst.locked else Qt.PenStyle.SolidLine))
            p.drawRect(self.frame(inst.rect, dx, dy))
        if gesture and gesture["kind"] == "marquee":
            p.setPen(QPen(QColor("#9780d2"), 1, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(gesture["start_view"], gesture["end_view"]).normalized())
        if self._hover:
            p.setPen(QPen(QColor("#aa98df"), 2, Qt.PenStyle.DashLine))
            p.drawEllipse(self._hover, 6, 6)
        p.end()

    def hit(self, point):
        for inst in reversed(sorted(self.screen().instances.values(), key=lambda i: i.z_order)):
            r = inst.rect
            if inst.visible and r.x <= point.x() < r.x + r.width and r.y <= point.y() < r.y + r.height:
                return inst.id
        return None

    def cancel_gesture(self):
        self._gesture = None
        self._view_gesture = None
        self._hover = None
        self.unsetCursor()
        if self.library:
            self.library.tokens.clear()
        self.update()

    def _start_pan(self, event):
        self._view_gesture = {"start_view": event.position(), "start_pan": QPointF(self.pan),
                              "button": event.button()}
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.setFocus()
        event.accept()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            factor = 1.15 ** (delta / 120)
            self.set_view_zoom(self.zoom * factor, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self._right_cancelled = self._gesture is not None
            if self._gesture:
                self.cancel_gesture()
            else:
                hit = self.hit(self.point(event.position()))
                if hit and hit not in self.selected_ids:
                    self.choose((hit,))
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton or (event.button() == Qt.MouseButton.LeftButton and self._space_pan):
            self.cancel_gesture()
            self._start_pan(event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        point = self.point(event.position())
        hit = self.hit(point)
        additive = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        previous = self.selected_ids
        if hit:
            group = CanvasService(self.session).expanded([hit])
            if additive:
                chosen = tuple(i for i in previous if i not in group) if hit in previous else previous + group
                self.choose(chosen)
            elif hit not in previous:
                self.choose(group)
            if hit in previous and not additive:
                self._gesture = {"kind": "move", "start": point, "delta": (0, 0),
                                 "revision": self.session.revision, "ready": False}
        else:
            if not additive:
                self.choose(())
            self._gesture = {"kind": "marquee", "start_view": event.position(),
                             "end_view": event.position(), "base": previous if additive else (),
                             "revision": self.session.revision}
        self.setFocus()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._view_gesture:
            g = self._view_gesture
            self.pan = g["start_pan"] + event.position() - g["start_view"]
            self.geometry_for_screen()
            self.update()
            event.accept()
            return
        g = self._gesture
        if not g:
            return
        if g["revision"] != self.session.revision:
            self.cancel_gesture()
            return
        if g["kind"] == "marquee":
            g["end_view"] = event.position()
        else:
            point = self.point(event.position())
            if not g["ready"] and (point - g["start"]).manhattanLength() * self._scale >= QApplication.startDragDistance():
                if not self.before_move():
                    self.cancel_gesture()
                    return
                g["ready"] = True
            if g["ready"]:
                # Snap one common displacement, preserving group/member offsets.
                step = self.snap
                dx, dy = point.x() - g["start"].x(), point.y() - g["start"].y()
                g["delta"] = (snap_value(dx, step), snap_value(dy, step))
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            if not getattr(self, "_right_cancelled", False):
                self.contextRequested.emit(self.mapToGlobal(event.position().toPoint()))
            self._right_cancelled = False
            event.accept()
            return
        if self._view_gesture and event.button() == self._view_gesture["button"]:
            self.mouseMoveEvent(event)
            self._view_gesture = None
            self.unsetCursor()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._gesture:
            return
        self.mouseMoveEvent(event)
        g = self._gesture
        self._gesture = None
        if not g or g["revision"] != self.session.revision:
            return
        if g["kind"] == "move":
            dx, dy = g["delta"]
            if g["ready"] and (dx or dy) and self.rect().contains(event.position().toPoint()):
                self.moved.emit(self.selected_ids, dx, dy, g["revision"])
        else:
            area = QRectF(g["start_view"], g["end_view"]).normalized()
            if area.width() + area.height() >= QApplication.startDragDistance():
                ids = tuple(i.id for i in self.screen().instances.values()
                            if i.visible and area.intersects(self.frame(i.rect)))
                self.choose(tuple(dict.fromkeys(g["base"] + ids)))
        self.update()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_pan = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_gesture()
            event.accept()
            return
        arrows = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                  Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if event.key() in arrows and self.selected_ids:
            self.cancel_gesture()
            dx, dy = arrows[event.key()]
            step = 8 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.moved.emit(self.selected_ids, dx * step, dy * step, self.session.revision)
            event.accept()
        elif event.key() == Qt.Key.Key_Delete:
            self.command.emit("delete")
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Copy):
            self.command.emit("copy")
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self._space_pan = False
            if not self._view_gesture:
                self.unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def valid_drop(self, event):
        return (self.library.payload(event.mimeData()) if self.library and
                self.rect().contains(event.position().toPoint()) else None)

    def dragEnterEvent(self, event):
        if self.valid_drop(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.valid_drop(event):
            self._hover = event.position()
            self.update()
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._hover = None
        self.update()
        event.accept()

    def dropEvent(self, event):
        payload = self.valid_drop(event)
        self._hover = None
        if not payload:
            event.ignore()
            return
        self.library.tokens.clear()  # One release, at most one placement, including failure.
        point = self.point(event.position())
        self.dropped.emit(payload["element"], snap_value(point.x(), self.snap),
                          snap_value(point.y(), self.snap))
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.update()


class CanvasWorkbenchMixin:
    def setup_canvas_tools(self):
        self.canvas_service = CanvasService(self.session)
        library = ElementLibrary(self.session)
        self.left.layout().replaceWidget(self.library, library)
        self.library.deleteLater()
        self.library = library
        library.itemClicked.connect(lambda item: self._select("library", item.data(Qt.ItemDataRole.UserRole)))
        self.canvas.library = library
        self.canvas.before_move = self._resolve_draft
        self.canvas.selectionChanged.connect(self._canvas_selection)
        self.canvas.moved.connect(self._canvas_move)
        self.canvas.command.connect(self.canvas_action)
        self.canvas.dropped.connect(self._drop_element)
        self.canvas.contextRequested.connect(self._show_canvas_context_menu)
        self.layers.itemClicked.disconnect()
        self.layers.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.layers.itemClicked.connect(self._layer_selection)
        self.canvas_menu_button = QToolButton(self)
        self.canvas_menu_button.setText("画布操作")
        self.canvas_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.canvas_menu = QMenu(self.canvas_menu_button)
        self.canvas_menu_button.setMenu(self.canvas_menu)
        self.canvas_menu_button.hide()
        self.split_text_action = QAction("拆分为单字元素", self)
        self.split_text_action.triggered.connect(lambda: self.canvas_action("split_text"))
        self.split_text_action.setEnabled(False)
        self.split_text_action.setToolTip("将单个未锁定、未分组的文本放置拆为独立字元素；保留原库定义")
        self.canvas_menu.addAction(self.split_text_action)
        self.canvas_menu.aboutToShow.connect(lambda: self._populate_canvas_menu(
            self.canvas_menu, "复制画布元素（共享）"))
        self.library_menu_button = QToolButton(self)
        self.library_menu_button.setText("元素库操作")
        self.library_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.library_menu = QMenu(self.library_menu_button)
        self.library_menu.addAction("复制为独立元素", self.copy_library)
        self.library_menu.addAction("重命名", self.rename_library)
        self.library_menu.addAction("删除库元素…", self.delete_library)
        self.library_menu_button.setMenu(self.library_menu)
        self.library_menu_button.hide()
        view_tools = QHBoxLayout()
        view_tools.setContentsMargins(0, 0, 0, 0)
        view_tools.setSpacing(6)
        self.grid_control = QComboBox()
        self.grid_control.setAccessibleName("网格间距")
        self.grid_control.setToolTip("网格线距；低缩放时自动减少绘制密度。")
        for title, step in (("网格 Off", 0), ("网格 1 px", 1), ("网格 2 px", 2),
                            ("网格 4 px", 4), ("网格 8 px", 8)):
            self.grid_control.addItem(title, step)
        view_tools.addWidget(self.grid_control)
        self.grid_control.currentIndexChanged.connect(self._set_canvas_grid)
        self.snap_control = QComboBox()
        self.snap_control.setToolTip("仅影响画布拖动和元素库投放；数值坐标与方向键保持精确。")
        for title, step in (("吸附 Off", 0), ("吸附 2 px", 2), ("吸附 4 px", 4), ("吸附 8 px", 8)):
            self.snap_control.addItem(title, step)
        view_tools.insertWidget(0, self.snap_control)
        self.snap_control.currentIndexChanged.connect(lambda: setattr(self.canvas, "snap", self.snap_control.currentData()))
        self.zoom_control = QComboBox(self)
        for title, factor in (("初始视图", 1.0), ("放大 2×", 2.0), ("放大 4×", 4.0), ("适应全部", 0.0)):
            self.zoom_control.addItem(title, factor)
        self.zoom_control.hide()
        self.zoom_control.currentIndexChanged.connect(self._canvas_zoom)
        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(self.zoom_label.fontMetrics().horizontalAdvance("1000%"))
        view_tools.addWidget(self.zoom_label)
        self.canvas.viewChanged.connect(lambda zoom: self.zoom_label.setText(f"{zoom * 100:.0f}%"))
        self.reset_view_button = QToolButton()
        self.reset_view_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self.reset_view_button.setAccessibleName("复位视图")
        self.reset_view_button.setToolTip("将 OLED 画布恢复到初始尺寸和位置；不改元素坐标")
        self.reset_view_button.clicked.connect(self._reset_canvas_view)
        view_tools.addWidget(self.reset_view_button)
        view_tools.addStretch()
        page_layout = self.tabs.widget(0).layout()
        heading = page_layout.takeAt(0).layout()
        while heading.count():
            item = heading.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        heading.deleteLater()
        for index in range(page_layout.count()):
            widget = page_layout.itemAt(index).widget()
            if isinstance(widget, QLabel):
                widget.hide()
        page_layout.insertLayout(0, view_tools)
        self.canvas_tools = view_tools
        self.canvas_view_tools = view_tools

    def _canvas_zoom(self):
        factor = self.zoom_control.currentData()
        self.canvas.fit_all = factor == 0
        self.canvas.set_view_zoom(factor or 1.0)

    def _set_canvas_grid(self, *_):
        spacing = self.grid_control.currentData()
        self.canvas.grid = spacing != 0
        if spacing:
            self.canvas.grid_spacing = spacing
        self.canvas.update()

    def _reset_canvas_view(self):
        self.zoom_control.blockSignals(True)
        self.zoom_control.setCurrentIndex(0)
        self.zoom_control.blockSignals(False)
        self.canvas.reset_view()

    def _show_canvas_context_menu(self, global_pos):
        previous = getattr(self, "_context_menu", None)
        if previous is not None:
            previous.close()
            previous.deleteLater()
        menu = QMenu(self.canvas)
        self._populate_canvas_menu(menu)
        self._context_menu = menu
        menu.popup(global_pos)

    def _populate_canvas_menu(self, menu, copy_title="复制（共享）"):
        menu.clear()
        menu.setToolTipsVisible(True)
        doc = self.session.document
        screen = self._screen()
        instances = [screen.instances[iid] for iid in self.canvas.selected_ids if iid in screen.instances]
        self._update_split_text_action()

        def command(title, name):
            return menu.addAction(title, lambda checked=False, c=name: self.canvas_action(c))

        if instances:
            editable = not any(i.locked for i in instances)
            units = {}
            for instance in instances:
                key = ("group", instance.group_id) if instance.group_id is not None else ("instance", instance.id)
                units.setdefault(key, []).append(instance.rect)
            menu.addSection("常用编辑")
            command(copy_title, "copy")
            command("创建独立副本", "independent")
            if editable:
                command("删除所选实例", "delete")
            if len(instances) == 1:
                kind = doc.elements[instances[0].element_id].kind
                if kind == "text":
                    menu.addSection("文本")
                    if editable:
                        menu.addAction("编辑文字", self.edit_selected_text)
                        menu.addAction("高级编辑", self.edit_advanced)
                    menu.addAction(self.split_text_action)
                elif kind == "image" and editable:
                    menu.addSection("图片")
                    menu.addAction("图片处理", self.edit_image_processing)
                    menu.addAction("像素编辑", self.edit_image_pixels)
            menu.addSection("编组与状态")
            if editable and len(instances) > 1 and all(i.group_id is None for i in instances):
                command("分组", "group")
            if editable and any(i.group_id is not None for i in instances):
                command("解组", "ungroup")
            for title, name, eligible in (("显示", "show", any(not i.visible for i in instances)),
                                          ("隐藏", "hide", any(i.visible for i in instances)),
                                          ("锁定", "lock", any(not i.locked for i in instances)),
                                          ("解锁", "unlock", any(i.locked for i in instances))):
                if eligible:
                    command(title, name)
            if editable:
                if len(instances) < len(screen.instances):
                    menu.addSeparator()
                    layers = menu.addMenu("层级")
                    for title, name in (("置顶", "front"), ("置底", "back"),
                                        ("上移一层", "raise"), ("下移一层", "lower")):
                        layers.addAction(title, lambda checked=False, c=name: self.canvas_action(c))
                menu.addSeparator()
                align = menu.addMenu("对齐与分布")
                if len(units) >= 3:
                    for title, name in (("水平分布", "distribute_x"), ("垂直分布", "distribute_y")):
                        align.addAction(title, lambda checked=False, c=name: self.canvas_action(c))
                    align.addSeparator()
                for prefix, to_screen in (("选择范围", False), ("屏幕", True)):
                    if not to_screen and len(units) < 2:
                        continue
                    submenu = align.addMenu(f"对齐到{prefix}")
                    for title, mode in (("左", "left"), ("右", "right"), ("上", "top"), ("下", "bottom"),
                                        ("水平居中", "hcenter"), ("垂直居中", "vcenter")):
                        submenu.addAction(title, lambda checked=False, m=mode, s=to_screen: self.canvas_align(m, s))
                fits = all(max(r.x + r.width for r in rects) - min(r.x for r in rects) <= screen.width and
                           max(r.y + r.height for r in rects) - min(r.y for r in rects) <= screen.height
                           for rects in units.values())
                if fits and any(outside(i.rect, screen) for i in instances):
                    command("移回屏内", "inside")
        menu.addSection("视图")
        menu.addAction("复位视图", self._reset_canvas_view)

    def _confirm_rect_buffer(self):
        focused = QApplication.focusWidget()
        if focused in getattr(self, "rect_fields", {}).values():
            focused.confirm()

    def _update_split_text_action(self):
        ids = self.canvas.selected_ids
        reason = "选择一个未锁定、未分组的文本放置后可拆分。"
        enabled = False
        if len(ids) == 1:
            instance = self._screen().instances.get(ids[0])
            if instance is None:
                reason = "所选放置已不存在。"
            elif instance.locked:
                reason = "锁定的放置不能拆分。"
            elif instance.group_id is not None:
                reason = "请先解组，再拆分文本。"
            elif self.session.document.elements[instance.element_id].kind != "text":
                reason = "仅支持拆分文本放置。"
            else:
                enabled = True
                reason = "按当前字体和排版将每个字符拆为单独元素；原库定义和其它放置保持不变。"
        self.split_text_action.setEnabled(enabled)
        self.split_text_action.setToolTip(reason)

    def _canvas_selection(self, ids):
        self._confirm_rect_buffer()
        self.canvas.selected_ids = tuple(ids)
        self.session.select("instance", ids[0]) if ids else self.session.select(None)
        self.canvas._primary = ids[0] if ids else None
        self.refresh()

    def _layer_selection(self, item):
        ids = [i.data(Qt.ItemDataRole.UserRole) for i in self.layers.selectedItems()]
        self.canvas.choose(ids)

    def _canvas_move(self, ids, dx, dy, revision):
        if revision != self.session.revision:
            self.canvas.cancel_gesture()
            return
        self.run_canvas(lambda: self.canvas_service.move(list(ids), dx, dy))

    def run_canvas(self, operation):
        self.canvas.cancel_gesture()
        self._confirm_rect_buffer()
        if not self._resolve_draft():
            return False
        try:
            operation()
        except (ValueError, KeyError, OSError, InterruptedError) as exc:
            self.refresh()
            self.issue.setText(str(exc))
            return False
        self.refresh()
        return True
    def canvas_action(self, command):
        ids = list(self.canvas.selected_ids)
        if not ids:
            if command == "split_text":
                self.issue.setText("请先在 OLED 布局的画布或画布层级中选中一个文本放置实例；元素库中的文字定义需先放置到画布。")
            return
        service = self.canvas_service
        def operation():
            if command in ("copy", "independent"):
                new_ids = service.duplicate(ids, independent=command == "independent")
                self.canvas.selected_ids = new_ids
                self.canvas._primary = new_ids[0]
            elif command == "delete":
                service.delete(ids)
            elif command in ("group", "ungroup"):
                getattr(service, command)(ids)
            elif command in ("show", "hide"):
                service.flags(ids, visible=command == "show")
            elif command in ("lock", "unlock"):
                service.flags(ids, locked=command == "lock")
            elif command in ("front", "back", "raise", "lower"):
                service.layer(ids, command)
            elif command == "inside":
                service.move_inside(ids)
            elif command.startswith("distribute_"):
                service.distribute(ids, command[-1])
            elif command == "split_text":
                if len(ids) != 1:
                    raise ValueError("请选择单个文本放置进行拆分")
                self.canvas.selected_ids = service.split_text_instance(ids[0])
                self.canvas._primary = ids[0]
        self.run_canvas(operation)

    def canvas_align(self, mode, to_screen=False):
        ids = list(self.canvas.selected_ids)
        if ids:
            self.run_canvas(lambda: self.canvas_service.align(ids, mode, to_screen=to_screen))

    def copy_library(self):
        element = self._selected_element()
        if element:
            self.run_canvas(lambda: self.session.independent_copy(element.id))

    def rename_library(self):
        element = self._selected_element()
        if element is None:
            return
        name, ok = QInputDialog.getText(self, "重命名元素", "名称", text=element.name)
        if ok and name.strip():
            self.run_canvas(lambda: self.session.commit(lambda doc: setattr(doc.elements[element.id], "name", name.strip())))

    def delete_library(self):
        element = self._selected_element()
        if element is None:
            return
        if not self._resolve_draft():
            return
        count = self.session.reference_count(element.id)
        if count:
            box = QMessageBox(self)
            box.setWindowTitle("删除库元素")
            box.setText(f"删除“{element.name}”将同时删除 {count} 次放置。是否继续？")
            confirm = box.addButton("确认删除", QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is not confirm:
                return
        self.run_canvas(lambda: self.session.delete_element(element.id, expected_references=count))

    def _drop_element(self, element_id, x, y):
        # Resolve editors before computing the final candidate; a single session.place commits.
        if not self._resolve_draft():
            return
        try:
            doc = self.session.document
            element = doc.elements[element_id]
            screen = doc.screens[doc.active_screen_id]
            if element.kind == "text":
                rect = self.text_service.suggest_frame(element, screen.width)
                self.text_service.place(element_id, rect, manual=(x, y))
            else:
                generated = generate_image(element)
                rect = Rect(x, y, generated.width, generated.height)
                fit_image(generated, rect, element.default_presentation.fit)
                self.session.place(element_id, rect)
            self.tabs.setCurrentIndex(0)
            self.refresh()
        except (ValueError, KeyError, OSError, InterruptedError) as exc:
            self.issue.setText(str(exc))

    def resize_screen(self, width, height):
        if not self._resolve_draft():
            return
        try:
            analysis = self.canvas_service.analyze_resize(width, height)
            decision = "keep"
            if analysis.affected:
                screen = self._screen()
                names = [self.session.document.elements[screen.instances[i].element_id].name for i in analysis.affected]
                box = QMessageBox(self)
                box.setWindowTitle("换屏幕尺寸")
                box.setText(f"{len(analysis.affected)} 次放置会超出 {width} × {height}：" + "、".join(names))
                keep = box.addButton("保留位置并标记", QMessageBox.ButtonRole.AcceptRole)
                move = box.addButton("明确移回屏内", QMessageBox.ButtonRole.ActionRole)
                blocked = bool(analysis.oversized) or any(screen.instances[i].locked for i in analysis.affected)
                move.setEnabled(not blocked)
                if blocked:
                    box.setInformativeText("存在超大或锁定实例，无法完整移回；可以保留位置或取消。")
                cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(cancel)
                box.exec()
                decision = "keep" if box.clickedButton() is keep else "move" if box.clickedButton() is move else "cancel"
            self.canvas_service.resize(analysis, decision)
            self.refresh()
        except (ValueError, KeyError) as exc:
            self.issue.setText(str(exc))

    def canvas_inspector(self, integer_control):
        """Called after clearing the inspector, before its trailing stretch."""
        screen = self._screen()
        ids = self.canvas.selected_ids
        if len(ids) > 1:
            self.add_inspector(f"已选择 {len(ids)} 次放置 · 公共属性", "scope")
            form = QFormLayout()
            for field, title in (("x", "X"), ("y", "Y"), ("width", "宽"), ("height", "高")):
                values = {getattr(screen.instances[i].rect, field) for i in ids}
                value = next(iter(values)) if len(values) == 1 else 0 if field in ("x", "y") else 1
                control = integer_control(value, -32768 if field in ("x", "y") else 1,
                                          32767 if field in ("x", "y") else 4096)
                if len(values) > 1:
                    control.clear()
                    control.value = None
                    control.setPlaceholderText("混合值")
                control.setEnabled(not any(screen.instances[i].locked for i in ids) and
                                   not (field in ("width", "height") and any(screen.instances[i].group_id for i in ids)))
                control.committed.connect(lambda value, key=field, targets=tuple(ids):
                                          self.run_canvas(lambda: self.canvas_service.edit(list(targets), key, value)))
                self.rect_fields[field] = control
                form.addRow(title, control)
            self.inspector.addLayout(form)
            for field, title in (("visible", "显示"), ("locked", "锁定")):
                values = {getattr(screen.instances[i], field) for i in ids}
                self.add_inspector(f"{title}：{'混合值' if len(values) > 1 else '是' if True in values else '否'}")
        button = QPushButton("OLED 尺寸…")
        button.setAccessibleName("设置 OLED 屏幕尺寸")
        button.setToolTip("调整 OLED 屏幕尺寸；超出屏幕的放置会进入安全确认。")
        button.clicked.connect(self._screen_size_dialog)
        self.inspector.addWidget(button)
        if len(ids) > 1:
            return
        if not ids:
            form = QFormLayout()
            width = integer_control(screen.width, 1, 16384)
            height = integer_control(screen.height, 1, 16384)
            form.addRow("屏幕宽", width)
            form.addRow("屏幕高", height)
            self.inspector.addLayout(form)
            self.screen_width_control, self.screen_height_control = width, height

    def _screen_size_dialog(self):
        screen = self._screen()
        dialog = QDialog(self)
        dialog.setWindowTitle("OLED 屏幕尺寸")
        form = QFormLayout(dialog)
        width, height = QSpinBox(dialog), QSpinBox(dialog)
        for control, value in ((width, screen.width), (height, screen.height)):
            control.setRange(1, 16384)
            control.setValue(value)
        form.addRow("宽（px）", width)
        form.addRow("高（px）", height)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.resize_screen(width.value(), height.value())


    def text_presentation_inspector(self, instance, form):
        for field, title, choices in (
                ("wrap", "换行", (("智能", "smart"), ("按字符", "character"), ("不自动", "none"))),
                ("align", "框内对齐", (("左", "left"), ("居中", "center"), ("右", "right"))),
                ("overflow", "超框", (("保留并标记", "mark"), ("明确裁剪", "clip")))):
            control = QComboBox()
            for label, value in choices:
                control.addItem(label, value)
            control.setCurrentIndex(control.findData(getattr(instance.presentation, field)))
            control.setEnabled(not instance.locked)
            control.currentIndexChanged.connect(lambda _, c=control, key=field, iid=instance.id:
                                                self._presentation(iid, key, c.currentData()))
            form.addRow(title, control)

    def _presentation(self, instance_id, field, value):
        def operation():
            def change(doc):
                screen = doc.screens[doc.active_screen_id]
                inst = screen.instances[instance_id]
                if inst.locked:
                    raise ValueError("实例已锁定")
                inst.presentation = replace(inst.presentation, **{field: value})
                self.text_service.layout(doc.elements[inst.element_id], inst.rect,
                                         inst.presentation, (screen.width, screen.height))
            self.session.commit(change)
        self.run_canvas(operation)
