"""Independent v3 mixed canvas workbench; legacy entry stays separate."""
from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen
from PySide6.QtCore import QStandardPaths
from fontstudio.v3.storage import load_preferences
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QCompleter, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QLabel, QInputDialog, QLineEdit, QListWidgetItem, QMessageBox, QDialog, QVBoxLayout,
                               QPushButton, QPlainTextEdit, QScrollArea, QToolButton, QWidget, QGroupBox)

from fontstudio.core.engine import default_font
from fontstudio.v3 import DocumentSession, Element, FontSource, ImageParameters, Rect, check_source
from fontstudio.v3.model import digest
from fontstudio.v3.text import TextRenderBatch, TextService
from fontstudio.v3.image import ImageEdit, ImagePixelDraft, fit_image, generate_image, import_image, import_base_size
from .v3_image import ImagePixelDialog, ImageProcessingDialog, ImageDraftProcessingDialog
from .v3_preview import PreviewWindow
from .v3_advanced import AdvancedEditor, conflict_decisions
from fontstudio.v3.advanced import TextEdit
from .v3_canvas import CanvasWorkbenchMixin, MemoryCanvas, outside
from .v3_project import ProjectWorkbenchMixin
from .v3_output import OutputPanel
from .v3_icons import app_icon
from . import v3_layout


class ConfirmedInteger(QLineEdit):
    """Keep an input buffer until Enter/focus loss; Escape restores the last value."""

    committed = Signal(int)

    def __init__(self, value, minimum, maximum, parent=None):
        super().__init__(str(value), parent)
        self.value = value
        self.minimum, self.maximum = minimum, maximum
        self.returnPressed.connect(self.confirm)
        self.editingFinished.connect(self.confirm)

    def confirm(self):
        try:
            value = int(self.text())
            if not self.minimum <= value <= self.maximum:
                raise ValueError
        except ValueError:
            self.setText("" if self.value is None else str(self.value))
            return
        if value != self.value:
            self.value = value  # Enter followed by focus loss cannot submit twice.
            self.committed.emit(value)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.setText("" if self.value is None else str(self.value))
            event.accept()
            return
        super().keyPressEvent(event)


class RasterPreview(QWidget):

    """Read-only, nearest-neighbour display of service pixels, with no sample data."""

    def __init__(self):
        super().__init__()
        self.pixels = ()
        self.setMinimumHeight(60)
        self.setMaximumHeight(130)

    def set_pixels(self, pixels):
        self.pixels = pixels
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#18232b"))
        height = len(self.pixels)
        width = max((len(row) for row in self.pixels), default=0)
        if width and height:
            scale = min(6.0, (self.width() - 12) / width, (self.height() - 12) / height)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#c9f4df"))
            for y, row in enumerate(self.pixels):
                for x, bit in enumerate(row):
                    if bit:
                        p.drawRect(QRectF(6 + x * scale, 6 + y * scale, scale, scale))
        p.end()

class AdvancedEditorDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner

    def closeEvent(self, event):
        if not self.owner.advanced.resolve():
            event.ignore()
            return
        event.accept()




from fontstudio import __version__
class MemoryWorkbench(ProjectWorkbenchMixin, CanvasWorkbenchMixin, PreviewWindow):
    def __init__(self, session: DocumentSession | None = None, *, config_dir=None):
        super().__init__()
        self.setWindowTitle(f"MatrixStudio v{__version__} · 点阵工作台")
        self.project_path = None
        config_root = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
        self.config_dir = Path(config_dir) if config_dir is not None else Path(config_root or (Path.home() / ".fontstudio")) / "v3"
        self.preferences_path = self.config_dir / "preferences.json"
        try:
            self.preferences = load_preferences(self.preferences_path)
        except (ValueError, OSError) as exc:
            self.preferences = {}
            self._preference_error = str(exc)
        else:
            self._preference_error = ""
        self.session = session or DocumentSession()
        if session is None:
            self._load_startup_defaults()
        self.text_service = TextService(self.session)
        if self.preferences.get("window_geometry"):
            from PySide6.QtCore import QByteArray
            self.restoreGeometry(QByteArray.fromBase64(self.preferences["window_geometry"].encode("ascii")))
        canvas_scroll = next(area for area in self.center.findChildren(QScrollArea)
                             if area.widget() is self.canvas)
        canvas_scroll.takeWidget().deleteLater()
        self.canvas = MemoryCanvas(self.session)
        canvas_scroll.setWidget(self.canvas)
        self.scenario_picker.hide()
        self.scenario_picker.parentWidget().hide()
        self._draft_loading = False
        self._refreshing = False
        self._creating = False
        self._placing_id = None
        self._new_source = None
        self._edit_source = None
        self._image_element = None
        self._create_text = ""
        self._frame_manual = False
        self._submitting = False
        self.draft_text.clear()
        self._bind_controls()
        self.setup_canvas_tools()
        self.setup_project_tools()
        old_output = self.tabs.widget(2)
        self.tabs.removeTab(2)
        old_output.deleteLater()
        self.output_panel = OutputPanel(self)
        output_scroll = QScrollArea()
        output_scroll.setWidgetResizable(True)
        output_scroll.setWidget(self.output_panel)
        self.tabs.addTab(output_scroll, "字节 / 导出")
        from .v3_animation_preview import AnimationPreview
        self.animation_preview = AnimationPreview(self)
        animation_scroll = QScrollArea()
        animation_scroll.setWidgetResizable(True)
        animation_scroll.setWidget(self.animation_preview)
        self.tabs.addTab(animation_scroll, "动画预览")
        if self.preferences.get("horizontal_splitter"):
            self.horizontal_split.setSizes(self.preferences["horizontal_splitter"])
        if self.preferences.get("vertical_splitter"):
            self.vertical_split.setSizes(self.preferences["vertical_splitter"])
        self.menuBar().addAction("关于 MatrixStudio…", self.show_about)
        self._active_page = 0
        self._navigation_lock = False
        v3_layout.install(self)
        from .v3_theme import install_theme
        install_theme(self)
        from .v3_release import release_controller
        self.release_controller = release_controller()
        self.release_controller.changed.connect(self._release_state_changed)
        self._release_state_changed(self.release_controller.state)
        self._recent_dialog = None
        from .v3_controls import WheelGuard
        self._wheel_guard = WheelGuard(self)
        QApplication.instance().installEventFilter(self._wheel_guard)
        self.refresh()

    def save_local_preference(self, key, value):
        from fontstudio.v3.storage import save_preferences
        values = {**self.preferences, key: value}
        try:
            save_preferences(self.preferences_path, values)
            self.preferences = values
        except (ValueError, OSError) as exc:
            self.log.setText(f"本机偏好未保存：{exc}")

    def remove_recent_project(self, path):
        paths = [item for item in self.preferences.get("recent_projects", []) if item != path]
        self.save_local_preference("recent_projects", paths)
        if self._recent_dialog is not None:
            self._recent_dialog.page.refresh()

    def record_recent_project(self, path):
        path = str(Path(path).resolve())
        paths = [path, *(item for item in self.preferences.get("recent_projects", []) if item != path)]
        self.save_local_preference("recent_projects", paths[:12])
        if self._recent_dialog is not None:
            self._recent_dialog.page.refresh()

    def set_page_animations(self, enabled):
        self.save_local_preference("page_animations", enabled)
        if not enabled and hasattr(self, "transition"):
            self.transition.animation.stop()
            self.transition.hide()

    def resizeEvent(self, event):
        if hasattr(self, "transition"):
            self.transition.animation.stop()
            self.transition.hide()
        super().resizeEvent(event)

    def _page_changed(self, index):
        if self._navigation_lock:
            return
        self.transition.animation.stop()
        self.transition.hide()
        self._active_page = {2: 1, 3: 2}.get(index, 0)
        self.navigation.select(self._active_page)
        v3_layout.sync(self)

    def show_pending_editor(self):
        if self.advanced.active:
            self._show_advanced_window()
        elif self._creating or self._image_element is not None or self.session.draft:
            self.tabs.setCurrentIndex(1)
        elif self.animation_preview.has_pending_settings():
            self.navigate(2)

    def show_recent_projects(self):
        from .v3_home import RecentProjectsDialog
        if self._recent_dialog is None:
            self._recent_dialog = RecentProjectsDialog(self)
        self._recent_dialog.page.refresh()
        self._recent_dialog.show()
    def navigate(self, index):
        if index not in (0, 1, 2):
            raise ValueError("unknown navigation page")
        target = (0, 2, 3)[index]
        old_index = self._active_page
        if target == self.tabs.currentIndex():
            return
        self.transition.animation.stop()
        self.transition.hide()
        animated = self.animation_action.isChecked() and self.page_stack.isVisible() and self.page_stack.width() > 0
        before = self.page_stack.grab() if animated else None
        self._navigation_lock = True
        try:
            self.tabs.setCurrentIndex(target)
            self._active_page = index
            self.navigation.select(index)
        finally:
            self._navigation_lock = False
        v3_layout.sync(self)
        if animated:
            self.page_stack.layout().activate()
            self.transition.start(before, self.page_stack.grab(), 1 if index > old_index else -1)

    def _release_state_changed(self, state):
        from .v3_icons import icon
        button = self.navigation.update_button
        if state.newer:
            button.setText("更新到 " + state.version.lstrip("vV"))
            button.setAccessibleName("发现新版本 " + state.version + "，查看更新")
            button.setToolTip("发现新正式版；点击查看更新内容并下载更新")
            button.setObjectName("primary")
            button.setIcon(icon("info"))
        else:
            button.setText(f"版本 {__version__}")
            button.setAccessibleName("版本与更新")
            button.setToolTip(state.message + " 点击查看版本与更新。")
            button.setObjectName("")
            button.setIcon(icon("export"))
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()

    def show_about(self):
        from shiboken6 import isValid
        existing = getattr(self, "_about_dialog", None)
        if existing is not None and isValid(existing) and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        from .about import AboutDialog
        dialog = AboutDialog(self, release_mode=True)
        dialog.open()
        self._about_dialog = dialog

    def _bind_controls(self):
        self.create_menu = next(tool.menu() for tool in self.findChildren(QToolButton)
                                if tool.text() == "＋ 新建元素")
        self.create_menu.clear()
        self.create_menu.addAction("文本元素", self.new_text)
        self.create_menu.addAction("图片元素", self.choose_image)
        self.library.itemClicked.disconnect()
        self.layers.itemClicked.disconnect()
        self.library.itemClicked.connect(lambda item: self._select("library", item.data(Qt.ItemDataRole.UserRole)))
        self.layers.itemClicked.connect(lambda item: self._select("instance", item.data(Qt.ItemDataRole.UserRole)))
        self.draft_text.textChanged.connect(self._text_changed)
        self.cancel_button = next(w for w in self.tabs.widget(1).findChildren(QPushButton)
                                  if w.text() == "取消草稿")
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(self.cancel_draft)
        for action in self.create_actions:
            action.setEnabled(True)
            action.setToolTip("使用真实字体生成，确认后写入内存文档")
        self.create_actions[0].clicked.connect(self.create_and_place)
        self.create_actions[1].clicked.connect(self.create_library_text)
        self.apply_action.setEnabled(True)
        self.apply_action.setToolTip("验证字体与各实例排版后，应用共享文字")
        self.apply_action.clicked.connect(self._apply_draft_and_return)
        self.draft_text.setPlaceholderText("输入完整文字")
        self.system_fonts = QComboBox()
        self.system_fonts.setEditable(True)
        self.system_fonts.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.system_fonts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.system_fonts.setMinimumContentsLength(14)
        self.system_fonts.addItem("选择 / 搜索系统字体…", "")
        names = {"msyh": "微软雅黑", "msyhbd": "微软雅黑 粗体", "msyhl": "微软雅黑 细体",
                 "simsun": "宋体", "simhei": "黑体", "simkai": "楷体", "simfang": "仿宋",
                 "segoeui": "Segoe UI", "arial": "Arial", "consola": "Consolas"}
        font_dir = Path("C:/Windows/Fonts")
        if font_dir.is_dir():
            for path in sorted(font_dir.iterdir(), key=lambda p: (p.stem.lower() not in names, p.name.lower())):
                if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
                    self.system_fonts.addItem(f"{names.get(path.stem.lower(), path.stem)} · {path.name}", str(path))
        self.system_fonts.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.system_fonts.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.system_fonts.activated.connect(self._system_font_selected)
        editor = self.tabs.widget(1).layout()
        self.font_controls = QWidget()
        font_row = QHBoxLayout(self.font_controls)
        font_row.setContentsMargins(0, 0, 0, 0)
        font_row.addWidget(QLabel("字体"))
        font_row.addWidget(self.system_fonts, 1)
        self.new_source_button = QPushButton("文件…")
        self.new_source_button.clicked.connect(self.choose_font)
        font_row.addWidget(self.new_source_button)
        editor.insertWidget(3, self.font_controls)
        self.font_size = ConfirmedInteger(14, 1, 4096)
        self.font_size_controls = QWidget()
        self.font_size.setToolTip("像素字号；单元宽高和基线仍由文本参数独立控制")
        self.font_size.committed.connect(lambda _: self._update_preview())
        size_row = QHBoxLayout(self.font_size_controls)
        size_row.setContentsMargins(0, 0, 0, 0)
        size_row.addWidget(QLabel("字号 px"))
        size_row.addWidget(self.font_size)
        size_row.addStretch()
        editor.insertWidget(4, self.font_size_controls)
        self.font_note = QLabel("未选择字体")
        self.font_note.setWordWrap(True)
        editor.insertWidget(5, self.font_note)
        self.source_options = QWidget()
        source_row = QHBoxLayout(self.source_options)
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.addWidget(QLabel("字体集合索引"))
        self.font_index = ConfirmedInteger(0, 0, 65535)
        self.font_index.committed.connect(self._font_index_changed)
        source_row.addWidget(self.font_index)
        self.creation_wrap = QComboBox()
        for title, mode in (("智能换行", "smart"), ("按字符换行", "character"), ("不自动换行", "none")):
            self.creation_wrap.addItem(title, mode)
        self.creation_wrap.currentIndexChanged.connect(lambda: self._update_preview())
        source_row.addWidget(self.creation_wrap)
        editor.insertWidget(5, self.source_options)
        self.frame_controls = QWidget()
        row = QHBoxLayout(self.frame_controls)
        row.setContentsMargins(0, 0, 0, 0)
        self.frame_width = ConfirmedInteger(1, 1, 4096)
        self.frame_height = ConfirmedInteger(1, 1, 4096)
        for name, control in (("初框宽", self.frame_width), ("高", self.frame_height)):
            row.addWidget(QLabel(name))
            control.setMaximumWidth(100)
            row.addWidget(control)
            control.committed.connect(self._frame_changed)
        self.draft_preview = RasterPreview()
        self.image_size_controls = QWidget()
        image_size_row = QHBoxLayout(self.image_size_controls)
        image_size_row.setContentsMargins(0, 0, 0, 0)
        image_size_row.addWidget(QLabel("基础点阵尺寸"))
        self.image_base_width = ConfirmedInteger(1, 1, 4096)
        self.image_base_height = ConfirmedInteger(1, 1, 4096)
        image_size_row.addWidget(self.image_base_width)
        image_size_row.addWidget(QLabel("×"))
        image_size_row.addWidget(self.image_base_height)
        self.image_keep_ratio = QCheckBox("保持比例")
        self.image_keep_ratio.setChecked(True)
        image_size_row.addWidget(self.image_keep_ratio)
        self.image_base_width.committed.connect(lambda value: self._image_size_changed("width", value))
        self.image_base_height.committed.connect(lambda value: self._image_size_changed("height", value))
        editor.insertWidget(editor.count() - 1, self.image_size_controls)
        self.image_size_controls.hide()
        editor.insertWidget(editor.count() - 1, self.draft_preview)
        self.preview_note = QLabel("草稿预览 · 尚无文字")
        self.preview_note.setWordWrap(True)
        self.text_cell_controls = QWidget()
        cell_row = QGridLayout(self.text_cell_controls)
        cell_row.setContentsMargins(0, 0, 0, 0)
        cell_controls = (("宽", ConfirmedInteger(16, 1, 4096)),
                         ("高", ConfirmedInteger(16, 1, 4096)),
                         ("基线", ConfirmedInteger(14, -32768, 32767)))
        self.text_cell_width, self.text_cell_height, self.text_baseline = (control for _, control in cell_controls)
        for index, (label, control) in enumerate(cell_controls):
            control.setMaximumWidth(100)
            cell_row.addWidget(QLabel(label), index, 0)
            cell_row.addWidget(control, index, 1)
            control.committed.connect(self._text_parameters_changed)
        editor.insertWidget(editor.count() - 1, self.text_cell_controls)
        editor.insertWidget(editor.count() - 1, self.preview_note)
        self.new_image_button = QPushButton("导入图片…")
        self.new_image_button.clicked.connect(self.choose_image)
        self.image_create_place = QPushButton("创建并放置")
        self.image_create_place.clicked.connect(lambda: self.commit_image(library_only=False))
        self.image_create_library = QPushButton("仅存入元素库")
        self.image_create_library.clicked.connect(lambda: self.commit_image(library_only=True))
        self.image_draft_processing_button = QPushButton("处理参数…")
        self.image_draft_processing_button.clicked.connect(self.edit_image_draft_processing)
        self.image_pixels_button = QPushButton("编辑图片…")
        self.image_pixels_button.setToolTip("参数调节与像素工具在同一草稿窗口；应用后影响全部引用。")
        self.image_pixels_button.clicked.connect(self.edit_image_processing)
        self.new_text_button = QPushButton("新建文本…")
        self.new_text_button.clicked.connect(self.new_text)
        self.edit_button = QPushButton("编辑共享文字…")
        self.edit_button.clicked.connect(self.edit_selected_text)
        self.place_button = QPushButton("再次放置")
        self.place_button.clicked.connect(self.place_selected)
        self.undo_button = QPushButton("撤销")
        self.undo_button.clicked.connect(self.undo_document)
        self.redo_button = QPushButton("重做")
        self.redo_button.clicked.connect(self.redo_document)
        self._build_workbench_toolbar()
        self.left.setMinimumWidth(136)
        for control in (self.new_text_button, self.new_image_button, self.image_create_place,
                        self.image_create_library, self.image_draft_processing_button,
                        self.image_pixels_button, self.edit_button,
                        self.place_button, self.undo_button, self.redo_button):
            control.hide()
        self.new_image_button.setVisible(False)
        self.new_text_button.setVisible(False)
        self.left.layout().setSpacing(5)
        self.search.setPlaceholderText("搜索名称或内容…")
        self.search.setMinimumHeight(30)
        self.filter_row = QWidget()
        filter_layout = QHBoxLayout(self.filter_row)
        filter_layout.setContentsMargins(0, 0, 0, 0)
        for button in self.filter_buttons.values():
            button.setMinimumHeight(32)
            filter_layout.addWidget(button)
        self.left.layout().addWidget(self.filter_row)
        self.layers.setMinimumHeight(90)
        self.tabs.currentChanged.connect(self._workspace_changed)
        self.export_button.hide()
        self.export_button.clicked.disconnect()
        self.export_button.clicked.connect(lambda: self.navigate(1))
        self.log.setText("真实字体同步生成；草稿预览不写入文档。")
        self.task.setText("无后台任务。")
        old_pixels = self.tabs.widget(2)
        self.tabs.removeTab(2)
        old_pixels.deleteLater()
        self.advanced = AdvancedEditor(self.session)
        self.advanced.committed.connect(self.refresh)
        self.advanced_window = AdvancedEditorDialog(self)
        self.advanced_window.setWindowTitle("MatrixStudio · 专业 / 点阵编辑")
        self.advanced_window.setWindowModality(Qt.WindowModality.NonModal)
        from .v3_pixel_tools import fit_editor_window
        fit_editor_window(self.advanced_window)
        self.advanced_window_layout = QVBoxLayout(self.advanced_window)
        self.advanced_window_layout.addWidget(self.advanced)
        self.advanced.apply_button.clicked.disconnect()
        self.advanced.apply_button.clicked.connect(self._apply_advanced_and_close)
        self.advanced.cancel_button.clicked.disconnect()
        self.advanced.cancel_button.clicked.connect(self._cancel_advanced_and_close)
        self.advanced_button = QPushButton("专业效果 / 字形编辑…")
        self.advanced_button.clicked.connect(self.edit_advanced)
        self.advanced_button.hide()
        for text in self.tabs.widget(1).findChildren(QLabel):
            if "输入仅停留" in text.text():
                text.setText("草稿仅预览；创建或应用后写入内存文档。")
        for text in self.tabs.widget(2).findChildren(QLabel):
            if "示例数据" in text.text() or "尚无正式像素" in text.text():
                text.setText("字节检查与文件导出待阶段 09。")
        edit_page = self.tabs.widget(1)
        self.tabs.removeTab(1)
        edit_scroll = QScrollArea()
        edit_scroll.setWidgetResizable(True)
        edit_scroll.setWidget(edit_page)
        self.tabs.insertTab(1, edit_scroll, "元素编辑")

    def _build_workbench_toolbar(self):
        toolbar = QWidget()
        toolbar.setObjectName("workbenchToolbar")
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        for control in (self.new_text_button, self.undo_button, self.redo_button):
            row.addWidget(control)
        row.addSpacing(8)
        project_buttons = [button for button in self.findChildren(QPushButton)
                           if button.text() in ("打开项目", "保存项目")]
        for control in project_buttons:
            row.addWidget(control)
        row.addStretch(1)
        self.centralWidget().layout().insertWidget(1, toolbar)
        self.workbench_toolbar = toolbar

    def _text_parameters_changed(self, _value):
        self._update_preview()

    def _workspace_changed(self, index):
        self.session.workspace = ("canvas", "element", "bytes", "animation")[index]
        if hasattr(self, "animation_preview"):
            if index != 3:
                self.animation_preview.stop()
            else:
                self.animation_preview.sync_controls()
        if hasattr(self, "output_panel") and index != 2:
            self.output_panel.stop_scan()

    def _screen(self):
        doc = self.session.document
        return doc.screens[doc.active_screen_id]

    def _selected_element(self):
        selection = self.session.selection
        if selection and selection[0] == "instance" and len(self.canvas.selected_ids) > 1:
            return None
        if selection is None:
            return None
        doc = self.session.document
        element_id = selection[1] if selection[0] == "library" else self._screen().instances[selection[1]].element_id
        return doc.elements[element_id]

    def _select(self, scope, target):
        # Canvas clicks need not move keyboard focus. Confirm the old target's
        # numeric buffer before refresh hides and destroys its inspector.
        focused = QApplication.focusWidget()
        if focused in getattr(self, "rect_fields", {}).values():
            focused.confirm()
        if scope != "instance" or self.session.selection != (scope, target):
            self.canvas.selected_ids = ()
            self.canvas._primary = None
        self.session.select(scope, target)
        self.refresh()

    def _set_editor(self, text):
        self._draft_loading = True
        self.draft_text.setPlainText(text)
        self._draft_loading = False

    def _text_changed(self):
        if self._draft_loading:
            return
        if self.session.draft:
            self.session.draft.input(self.draft_text.toPlainText())
        elif self._creating:
            self._create_text = self.draft_text.toPlainText()
        self._update_preview()

    def _creation_element(self):
        if self._placing_id:
            return self.session.document.elements[self._placing_id]
        if not self._create_text:
            raise ValueError("先输入文字；空文字不创建元素。")
        if self._new_source is None:
            raise ValueError("先选择字体文件。")
        status = check_source(self._new_source)
        if status.state != "valid":
            raise ValueError(f"字体来源 {status.state}：{status.detail}；请重新选择。")
        element = Element.text_element(self._create_text, self._create_text[:16], self._new_source)
        element.text_parameters = replace(self.session.document.creation_defaults["text"],
                                          pixel_size=self.font_size.value,
                                          width=self.text_cell_width.value,
                                          height=self.text_cell_height.value,
                                          baseline=self.text_baseline.value)
        element.default_presentation = replace(element.default_presentation, wrap=self.creation_wrap.currentData())
        return element

    def _set_frame(self, rect):
        for control, value in ((self.frame_width, rect.width), (self.frame_height, rect.height)):
            control.value = value
            control.setText(str(value))

    def _frame(self):
        return Rect(0, 0, self.frame_width.value, self.frame_height.value)

    def _frame_changed(self, value):
        self._frame_manual = True
        self._update_preview()

    def _image_size_changed(self, axis, value):
        element = self._image_element
        if element is None:
            return
        params = element.image_parameters
        width, height = params.base_width, params.base_height
        if axis == "width":
            width = value
            if self.image_keep_ratio.isChecked():
                height = max(1, round(width * params.base_height / params.base_width))
        else:
            height = value
            if self.image_keep_ratio.isChecked():
                width = max(1, round(height * params.base_width / params.base_height))
        try:
            candidate = replace(params, base_width=width, base_height=height)
            from fontstudio.v3.model import validate_image_parameters
            validate_image_parameters(candidate)
            element.image_parameters = candidate
            self.image_base_width.value = width
            self.image_base_width.setText(str(width))
            self.image_base_height.value = height
            self.image_base_height.setText(str(height))
            self._update_preview()
        except ValueError as exc:
            self.image_base_width.value = params.base_width
            self.image_base_width.setText(str(params.base_width))
            self.image_base_height.value = params.base_height
            self.image_base_height.setText(str(params.base_height))
            self.issue.setText(f"图片基础尺寸无效，草稿保持不变：{exc}")

    def _update_preview(self):
        if hasattr(self, "output_panel") and (self._creating or self.session.draft or self._image_element):
            self.output_panel.invalidate()
        self.draft_preview.set_pixels(())
        self.canvas.preview_layouts = {}
        self.draft_layouts = {}
        self.canvas.update()
        font_source = self._edit_source if self.session.draft else self._new_source
        if self._creating or self.session.draft:
            if font_source is None:
                self.font_note.setText("未选择字体；点击“文件…”选择字体来源。")
            else:
                source_status = check_source(font_source)
                label = font_source.display_name or Path(font_source.path).name
                self.font_note.setText(("来源已验证 · " if source_status.state == "valid" else
                                        f"来源不可用（{source_status.state}）：{source_status.detail}；点击“文件…”重新选择。\n")
                                       + label)
        if self._image_element is not None:
            try:
                raster = generate_image(self._image_element)
                self.draft_preview.set_pixels(raster.pixels)
                self.preview_note.setText(f"图片草稿 · 源图 {raster.source_size[0]} × {raster.source_size[1]} · 基础点阵 {raster.width} × {raster.height}")
            except (ValueError, OSError) as exc:
                self.preview_note.setText(f"图片预览失败：{exc}")
            return
        draft = self.session.draft
        if not draft and (not self._creating or not self._create_text):
            self.preview_note.setText("草稿预览 · 尚无文字")
            return
        try:
            screen = self._screen()
            if draft:
                element = deepcopy(draft.original)
                element.text = draft.text
                element.source = self._edit_source or draft.original.source
                element.text_parameters = replace(element.text_parameters, pixel_size=self.font_size.value)
                generated = self.text_service.generate(element)
                instances = [i for i in screen.instances.values() if i.element_id == draft.target_id]
                for instance in instances:
                    self.draft_layouts[instance.id] = self.text_service.layout(
                        element, instance.rect, instance.presentation, (screen.width, screen.height),
                        generated=generated)
                self.canvas.preview_layouts = dict(self.draft_layouts)
                selection = self.session.selection
                selected_id = selection[1] if selection and selection[0] == "instance" else None
                result = self.draft_layouts.get(selected_id)
                if result is None:
                    result = next(iter(self.draft_layouts.values()), None)
                if result is None:
                    rect = self.text_service.suggest_frame(element, screen.width)
                    result = self.text_service.layout(element, rect, generated=generated)
            else:
                element = self._creation_element()
                if not self._frame_manual:
                    self._set_frame(self.text_service.suggest_frame(element, screen.width))
                result = self.text_service.layout(element, self._frame(), screen_size=(screen.width, screen.height))
            errors = [d.message for d in result.diagnostics if d.severity == "error"]
            if not errors:
                self.draft_preview.set_pixels(result.pixels)
            all_results = list(self.draft_layouts.values()) or [result]
            detail = "；".join(dict.fromkeys(d.message for layout in all_results for d in layout.diagnostics))
            self.preview_note.setText(f"草稿预览 · {result.line_count} 行 · 所需高度 {result.required_height} px"
                                      + (f"；{detail}" if detail else ""))
            self.issue.setText(detail or "草稿仅预览，尚未提交。")
            self.canvas.update()
        except (ValueError, OSError, InterruptedError) as exc:
            self.canvas.preview_layouts = {}
            self.draft_layouts = {}
            self.draft_preview.set_pixels(())
            self.preview_note.setText(f"草稿预览不可用：{exc}")
            self.issue.setText(str(exc))

    def _font_index_changed(self, value):
        if self.session.draft is not None and self._edit_source is not None:
            self._edit_source = replace(self._edit_source, font_index=value)
        elif self._new_source is not None:
            self._new_source = replace(self._new_source, font_index=value)
        self._update_preview()
    def choose_image(self):
        if not self._resolve_draft():
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入图片", "", "图片 (*.png *.bmp *.jpg *.jpeg *.tif *.tiff *.webp);;所有文件 (*)")
        if not path:
            return
        try:
            screen = self.session.document.screens[self.session.document.active_screen_id]
            source, params = import_image(path, self.session.document.creation_defaults["image"],
                                          oled_size=(screen.width, screen.height))
            names = {element.name for element in self.session.document.elements.values()}
            number = 1
            while f"图片{number}" in names:
                number += 1
            self._image_element = Element.image_element(f"图片{number}", source, params)
            self._image_element.image_parameters = params
            self.image_base_width.value = params.base_width
            self.image_base_width.setText(str(params.base_width))
            self.image_base_height.value = params.base_height
            self.image_base_height.setText(str(params.base_height))
            self.image_keep_ratio.setChecked(True)
            self._image_element.default_presentation = replace(self._image_element.default_presentation, fit="contain")
            raster = generate_image(self._image_element)
            self.draft_preview.set_pixels(raster.pixels)
            self.preview_note.setText(f"图片草稿 · 源图 {raster.source_size[0]} × {raster.source_size[1]} · 基础点阵 {raster.width} × {raster.height}")
            self.image_source.setText(f"原始副本已载入：{path} · SHA-256 {source.accepted_sha256[:12]}…")
            self.tabs.setCurrentIndex(1)
            self.refresh()
        except (ValueError, OSError) as exc:
            self._image_element = None
            self.issue.setText(f"图片导入失败：{exc}")

    def commit_image(self, *, library_only):
        element = self._image_element
        if element is None:
            return
        try:
            raster = generate_image(element)
            rect = Rect(0, 0, raster.width, raster.height)
            outside = False
            if not library_only:
                plan = self.text_service.placement(rect.width, rect.height)
                rect = plan.rect
                if plan.needs_decision:
                    box = QMessageBox(self)
                    box.setWindowTitle("屏内没有可用空间")
                    box.setText("图片无法在屏内避让已有框。请选择屏外、仅存入库或取消；也可取消后调整图片基础尺寸。")
                    outside_button = box.addButton("放到屏外并标记", QMessageBox.ButtonRole.AcceptRole)
                    library_button = box.addButton("仅存入元素库", QMessageBox.ButtonRole.ActionRole)
                    cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                    box.setDefaultButton(cancel_button)
                    box.exec()
                    if box.clickedButton() is cancel_button:
                        return
                    if box.clickedButton() is library_button:
                        library_only = True
                    else:
                        outside = True
            if library_only:
                check_source(element.source)
                if check_source(element.source).state != "valid":
                    raise ValueError("图片内嵌来源校验失败")
                self.session.create(element)
            else:
                generated = generate_image(element)
                fit_image(generated, rect, element.default_presentation.fit)
                self.session.create(element, rect)
            self._image_element = None
            self.tabs.setCurrentIndex(0)
            self.refresh()
        except (ValueError, OSError) as exc:
            self.issue.setText(f"图片未提交：{exc}")

    def edit_image_pixels(self):
        self.edit_image_processing(pixel_mode=True)

    def _sync_font_selection(self, source):
        path = source.path if source else ""
        index = next((i for i in range(1, self.system_fonts.count())
                      if str(self.system_fonts.itemData(i)).replace("\\", "/").lower() == path.replace("\\", "/").lower()), -1)
        if index >= 0:
            self.system_fonts.setCurrentIndex(index)
        elif path:
            self.system_fonts.setCurrentIndex(0)
            self.system_fonts.setEditText(Path(path).name)
        else:
            self.system_fonts.setCurrentIndex(0)

    def _set_font_source(self, path, display_name=None):
        previous = self._edit_source if self.session.draft is not None else self._new_source
        font_index = previous.font_index if previous is not None else self.font_index.value
        try:
            candidate = FontSource(path, digest(Path(path).read_bytes()), font_index,
                                   (display_name if display_name is not None else (previous.display_name if previous else "")).strip())
        except OSError as exc:
            self.issue.setText(f"字体读取失败：{exc}")
            return
        self.font_index.value = font_index
        self.font_index.setText(str(font_index))
        if self.session.draft is not None:
            self._edit_source = candidate
        else:
            self._new_source = candidate
        self._sync_font_selection(candidate)
        self.font_note.setText(candidate.display_name or Path(path).name)
        self._update_preview()

    def _system_font_selected(self, index):
        path = self.system_fonts.itemData(index)
        if path and (self._creating and not self._placing_id or self.session.draft is not None):
            self._set_font_source(path)

    def choose_font(self):
        file, _ = QFileDialog.getOpenFileName(self, "导入或重新选择字体文件", "", "字体 (*.ttf *.otf *.ttc);;所有文件 (*)")
        if file:
            previous = self._edit_source if self.session.draft is not None else self._new_source
            default_name = previous.display_name if previous and previous.display_name else Path(file).stem
            name, accepted = QInputDialog.getText(self, "命名字体来源", "在工程中显示的字体名称：",
                                                   text=default_name)
            if accepted and name.strip():
                self._set_font_source(file, name.strip())
    def _resolve_draft(self):
        if hasattr(self, "advanced") and not self.advanced.resolve():
            return False
        if self._image_element is not None:
            box = QMessageBox(self)
            box.setWindowTitle("图片草稿尚未提交")
            box.setText("请选择创建并放置、放弃图片草稿，或继续编辑。")
            apply = box.addButton("应用", QMessageBox.ButtonRole.AcceptRole)
            discard = box.addButton("放弃", QMessageBox.ButtonRole.DestructiveRole)
            keep = box.addButton("继续编辑", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(keep)
            box.exec()
            if box.clickedButton() is apply:
                self.commit_image(library_only=False)
                return self._image_element is None
            if box.clickedButton() is discard:
                self.cancel_draft()
                return True
            return False
        draft = self.session.draft
        creating = draft is None and self._creating and bool(self._create_text)
        if draft is None and not creating:
            return True
        if (draft is not None and not draft.changed
                and (self._edit_source or draft.original.source) == draft.original.source
                and self.font_size.value == draft.original.text_parameters.pixel_size):
            self.session.discard_draft()
            return True
        box = QMessageBox(self)
        box.setWindowTitle("放置草稿尚未提交" if creating else "共享文字草稿尚未应用")
        box.setText("应用将创建并放置；放弃将取消本次草稿。" if creating else
                    f"当前草稿影响 {self.session.reference_count(draft.target_id)} 次放置。")
        apply = box.addButton("应用", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("放弃", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("继续编辑", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is apply:
            if creating:
                self.create_and_place()
                return not self._creating
            return self.apply_draft()
        if box.clickedButton() is discard:
            self.cancel_draft()
            return True
        return False

    def new_text(self):
        if not self._resolve_draft():
            return
        self.session.select(None)
        self._creating = True
        self._placing_id = None
        self._create_text = ""
        self._frame_manual = False
        self._new_source = None
        self._edit_source = None
        size = self.session.document.creation_defaults["text"].pixel_size
        defaults = self.session.document.creation_defaults["text"]
        for control, value in ((self.text_cell_width, defaults.width),
                               (self.text_cell_height, defaults.height),
                               (self.text_baseline, defaults.baseline)):
            control.value = value
            control.setText(str(value))
        self.font_size.value = size
        self.font_size.setText(str(size))
        self.font_index.value = 0
        self.font_index.setText("0")
        self.creation_wrap.blockSignals(True)
        self.creation_wrap.setCurrentIndex(0)
        self.creation_wrap.blockSignals(False)
        configured = self.session.document.export_settings.get("creation_font")
        if configured is not None:
            self._new_source = FontSource(**configured)
            self.font_index.value = self._new_source.font_index
            self.font_index.setText(str(self.font_index.value))
        else:
            font = default_font()
            if font:
                try:
                    self._new_source = FontSource(font, digest(Path(font).read_bytes()))
                except OSError:
                    pass
        self._sync_font_selection(self._new_source)
        self._set_editor("")
        self.tabs.setCurrentIndex(1)
        self.refresh()
        self.draft_text.setFocus()

    def _space_decision(self):
        box = QMessageBox(self)
        box.setWindowTitle("屏内没有可用空间")
        box.setText("当前框无法在屏内避让已有放置。请选择后再提交。")
        choices = {}
        for key, text, role in (("outside", "放到屏外并标记", QMessageBox.ButtonRole.AcceptRole),
                                ("adjust", "调整文字框", QMessageBox.ButtonRole.ActionRole),
                                ("library", "仅存入元素库", QMessageBox.ButtonRole.ActionRole),
                                ("cancel", "取消", QMessageBox.ButtonRole.RejectRole)):
            choices[key] = box.addButton(text, role)
        box.setDefaultButton(choices["cancel"])
        box.exec()
        return next((key for key, button in choices.items() if button is box.clickedButton()), "cancel")

    def create_and_place(self):
        self._create(False)

    def create_library_text(self):
        self._create(True)

    def _create(self, library_only):
        if not self._creating or self._submitting:
            return
        self._submitting = True
        try:
            self.frame_width.confirm()
            self.font_index.confirm()
            self.frame_height.confirm()
            element = self._creation_element()
            rect = self._frame()
            outside = False
            if not library_only:
                plan = self.text_service.placement(rect.width, rect.height)
                if plan.needs_decision:
                    decision = self._space_decision()
                    if decision == "adjust":
                        self.tabs.setCurrentIndex(1)
                        self.frame_width.setFocus()
                        self.frame_width.selectAll()
                        return
                    if decision == "cancel":
                        return
                    library_only = decision == "library"
                    outside = decision == "outside"
            if self._placing_id:
                if not library_only:
                    self.text_service.place(element.id, rect, outside=outside)
            else:
                self.text_service.create(element, rect, library_only=library_only, outside=outside)
            self._placing_id = None
            self._creating = False
            self._create_text = ""
            self._set_editor("")
            self.tabs.setCurrentIndex(0)
            self.refresh()
        except (ValueError, OSError, InterruptedError) as exc:
            self.issue.setText(str(exc))
        finally:
            self._submitting = False

    def place_selected(self):
        if not self.advanced.resolve():
            return
        element = self._selected_element()
        if element is None or element.kind not in ("text", "image"):
            return
        try:
            if element.kind == "image":
                raster = generate_image(element)
                rect = Rect(0, 0, raster.width, raster.height)
                plan = self.text_service.placement(rect.width, rect.height)
                rect = plan.rect
                if plan.needs_decision:
                    box = QMessageBox(self)
                    box.setWindowTitle("屏内没有可用空间")
                    box.setText("请选择将图片放到屏外并标记，或取消放置。")
                    outside_button = box.addButton("放到屏外并标记", QMessageBox.ButtonRole.AcceptRole)
                    cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                    box.setDefaultButton(cancel_button)
                    box.exec()
                    if box.clickedButton() is not outside_button:
                        return
                fit_image(raster, rect, element.default_presentation.fit)
                self.session.place(element.id, rect)
            else:
                screen = self._screen()
                self.text_service.render_element(element.id)
                frame = self.text_service.suggest_frame(element, screen.width)
                plan = self.text_service.placement(frame.width, frame.height)
                if plan.needs_decision:
                    decision = self._space_decision()
                    if decision == "adjust":
                        if not self._resolve_draft():
                            return
                        self._placing_id = element.id
                        self._creating = True
                        self._create_text = element.text
                        self._frame_manual = True
                        self._set_frame(frame)
                        self._set_editor(element.text)
                        self.tabs.setCurrentIndex(1)
                        self.refresh()
                        self.frame_width.setFocus()
                        self.frame_width.selectAll()
                        return
                    if decision != "outside":
                        return
                self.text_service.place(element.id, frame, outside=plan.needs_decision)
            self.tabs.setCurrentIndex(0)
            self.refresh()
        except (ValueError, OSError, InterruptedError) as exc:
            self.issue.setText(str(exc))

    def edit_image_draft_processing(self):
        if self._image_element is None:
            return
        dialog = ImageDraftProcessingDialog(self._image_element, self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self._image_element = dialog.result_element()
            params = self._image_element.image_parameters
            self.image_base_width.value = params.base_width
            self.image_base_width.setText(str(params.base_width))
            self.image_base_height.value = params.base_height
            self.image_base_height.setText(str(params.base_height))
            self._update_preview()

    def edit_image_processing(self, *, pixel_mode=False):
        element = self._selected_element()
        if element is None or element.kind != "image":
            return
        try:
            dialog = ImageProcessingDialog(self.session, element.id, self)
            dialog.commit_on_accept = True
            dialog.editor_body.sidebar.setCurrentIndex(1 if pixel_mode else 0)
            if dialog.exec() == dialog.DialogCode.Accepted:
                self.refresh()
        except (ValueError, OSError) as exc:
            self.issue.setText(f"图片编辑未应用：{exc}")

    def edit_advanced(self):
        element = self._selected_element()
        if element is None or element.kind != "text" or not self._resolve_draft():
            return
        try:
            self.advanced.open(element.id)
            self.advanced_window.show()
            self.advanced_window.raise_()
            self.advanced_window.activateWindow()
        except (ValueError, OSError) as exc:
            self.issue.setText(str(exc))

    def _show_advanced_window(self):
        if self.advanced.active:
            self.advanced_window.show()
            self.advanced_window.raise_()
    def edit_selected_text(self):
        element = self._selected_element()
        if element is None or element.kind != "text":
            return
        if not self.advanced.resolve():
            return
        if (self._creating or self._image_element is not None or
                self.session.draft and self.session.draft.target_id != element.id):
            if not self._resolve_draft():
                return
        try:
            draft = self.session.begin_text_edit(element.id)
        except ValueError as exc:
            self.issue.setText(str(exc))
            return
        self._creating = False
        self._placing_id = None
        self._edit_source = draft.original.source
        self._sync_font_selection(self._edit_source)
        self.font_index.value = self._edit_source.font_index
        self.font_index.setText(str(self.font_index.value))
        self.font_size.value = draft.original.text_parameters.pixel_size
        self.font_size.setText(str(self.font_size.value))
        self._set_editor(draft.text)
        self.tabs.setCurrentIndex(1)
        self.refresh()
        self.draft_text.setFocus()

    def apply_draft(self):
        if self.session.draft is None:
            return True
        try:
            self.font_index.confirm()
            self.font_size.confirm()
            draft = self.session.draft
            if (draft.session_id != self.session.session_id or
                    self.session.document.elements.get(draft.target_id) != draft.original):
                raise ValueError("stale_draft: shared element changed since draft began")
            edit = TextEdit(self.session, draft.target_id)
            edit.candidate = deepcopy(draft.original)
            edit.candidate.text = draft.text
            edit.candidate.source = self._edit_source or draft.original.source
            edit.candidate.text_parameters = replace(edit.candidate.text_parameters, pixel_size=self.font_size.value)
            decisions = conflict_decisions(self, edit.conflicts())
            if decisions is None:
                return False
            edit.apply(decisions)
            self.session.discard_draft()
            self._edit_source = None
        except (ValueError, OSError, InterruptedError) as exc:
            self.issue.setText(str(exc))
            return False
        self._set_editor("")
        self.refresh()
        return True

    def cancel_draft(self):
        self.session.discard_draft()
        self._creating = False
        self._placing_id = None
        self._edit_source = None
        self._create_text = ""
        self._image_element = None
        self._set_editor("")
        self.tabs.setCurrentIndex(0)
        self.refresh()
    def _apply_draft_and_return(self):
        if self.apply_draft():
            self.tabs.setCurrentIndex(0)

    def _apply_advanced_and_close(self):
        if self.advanced.apply():
            self.advanced_window.close()

    def _cancel_advanced_and_close(self):
        self.advanced.cancel()
        self.advanced_window.close()

    def _set_image_fit(self, instance_id, fit):
        try:
            def change(doc):
                screen = doc.screens[doc.active_screen_id]
                instance = screen.instances[instance_id]
                if instance.locked:
                    raise ValueError("instance is locked")
                instance.presentation = replace(instance.presentation, fit=fit)
            self.session.commit(change)
            self.refresh()
        except (ValueError, OSError) as exc:
            self.issue.setText(str(exc))

    def undo_document(self):
        if self._resolve_draft():
            self.canvas.cancel_gesture()
            self.session.undo()
            self.refresh()

    def redo_document(self):
        if self._resolve_draft():
            self.canvas.cancel_gesture()
            self.session.redo()
            self.refresh()

    def keyPressEvent(self, event):
        # Text widgets consume their own shortcuts before events reach this window.
        if (event.matches(QKeySequence.StandardKey.Undo) or event.matches(QKeySequence.StandardKey.Redo)) and isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit)):
            event.accept()  # Exhausted local input history must not undo the document.
            return
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo_document()
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.redo_document()
            event.accept()
        else:
            super().keyPressEvent(event)

    def _edit_rect(self, instance_id, field, value):
        if self._refreshing:
            return
        if not self.advanced.resolve():
            self.refresh()
            return
        instance = self._screen().instances.get(instance_id)
        if instance is None:
            return
        values = {name: getattr(instance.rect, name) for name in ("x", "y", "width", "height")}
        values[field] = value
        try:
            if self.session.document.elements[instance.element_id].kind == "image":
                element = self.session.document.elements[instance.element_id]
                fit_image(generate_image(element), Rect(**values), instance.presentation.fit)
                self.session.edit_rect(instance_id, Rect(**values))
            else:
                self.text_service.edit_rect(instance_id, Rect(**values))
        except (ValueError, OSError, InterruptedError) as exc:
            self.refresh()
            self.issue.setText(str(exc))
            return
        self.refresh()

    def fit_height(self):
        if not self.advanced.resolve():
            return
        selection = self.session.selection
        if selection and selection[0] == "instance":
            try:
                self.text_service.fit_height(selection[1])
            except (ValueError, OSError, InterruptedError) as exc:
                self.issue.setText(str(exc))
                return
            self.refresh()


    def filter_library(self):
        if not hasattr(self, "session"):
            return super().filter_library()
        doc = self.session.document
        kind = next((name for name, control in self.filter_buttons.items() if control.isChecked()), "全部")
        query = self.search.text().strip().lower()
        for index in range(self.library.count()):
            item = self.library.item(index)
            element = doc.elements[item.data(Qt.ItemDataRole.UserRole)]
            item.setHidden((kind != "全部" and ("文本" if element.kind == "text" else "图片") != kind)
                           or query not in item.text().lower())

    def _render_committed(self, doc, screen):
        self.canvas.layouts = {}
        self.canvas.image_layouts = {}
        diagnostics = []
        generated = {}
        # Paint this document snapshot directly; formal request/publish remains
        # in TextService for exports and asynchronous consumers.
        text_batch = TextRenderBatch()
        for element in doc.elements.values():
            try:
                if element.kind == "text":
                    result = text_batch.generate(element)
                    diagnostics.extend(d.message for d in result.diagnostics)
                    if not any(d.severity == "error" for d in result.diagnostics):
                        generated[element.id] = result
                else:
                    generated[element.id] = generate_image(element)
            except (ValueError, OSError, InterruptedError) as exc:
                diagnostics.append(str(exc))
        for instance in screen.instances.values():
            if outside(instance.rect, screen):
                diagnostics.append(f"{doc.elements[instance.element_id].name}：框超屏 ({instance.rect.x}, {instance.rect.y})")
            result = generated.get(instance.element_id)
            if result is None:
                continue
            try:
                if doc.elements[instance.element_id].kind == "image":
                    self.canvas.image_layouts[instance.id] = fit_image(result, instance.rect, instance.presentation.fit)
                    fitted = self.canvas.image_layouts[instance.id]
                    if any(bit and (not 0 <= fitted.origin[0] + x < screen.width or not 0 <= fitted.origin[1] + y < screen.height)
                           for y, row in enumerate(fitted.pixels) for x, bit in enumerate(row)):
                        diagnostics.append(f"{doc.elements[instance.element_id].name}：实际亮点超屏")
                else:
                    result = self.text_service.layout(doc.elements[instance.element_id], instance.rect,
                                                      instance.presentation, (screen.width, screen.height),
                                                      generated=result)
                    diagnostics.extend(d.message for d in result.diagnostics)
                    if not any(d.severity == "error" for d in result.diagnostics):
                        self.canvas.layouts[instance.id] = result
            except (ValueError, OSError, InterruptedError) as exc:
                diagnostics.append(str(exc))
        self.issue.setText("；".join(dict.fromkeys(diagnostics)) or
                           ("内存文档 · 未保存" if self.session.dirty else "空白临时工程"))
        self.canvas.update()

    def refresh(self):
        self._refreshing = True
        if hasattr(self, "output_panel"):
            self.output_panel.invalidate()
        doc = self.session.document
        screen = doc.screens[doc.active_screen_id]
        self.canvas.sync_selection()
        if hasattr(self, "animation_preview"):
            self.animation_preview.sync_controls()
        selection = self.session.selection
        self.library.blockSignals(True)
        self.layers.blockSignals(True)
        self.library.clear()
        self.layers.clear()
        for element in doc.elements.values():
            item = QListWidgetItem(f"{element.name} · {'文本' if element.kind == 'text' else '图片'} · {self.session.reference_count(element.id)} 次放置")
            item.setData(Qt.ItemDataRole.UserRole, element.id)
            item.setToolTip(item.text())
            self.library.addItem(item)
            if selection == ("library", element.id):
                self.library.setCurrentItem(item)
        for index, inst in enumerate(sorted(screen.instances.values(), key=lambda i: i.z_order, reverse=True), 1):
            marks = (" · 组" if inst.group_id else "") + (" · 锁定" if inst.locked else "") + (" · 隐藏" if not inst.visible else "")
            marks += " · 超屏" if outside(inst.rect, screen) else ""
            item = QListWidgetItem(f"{doc.elements[inst.element_id].name} · {index}{marks}")
            item.setData(Qt.ItemDataRole.UserRole, inst.id)
            item.setToolTip(item.text())
            self.layers.addItem(item)
            if inst.id in self.canvas.selected_ids:
                item.setSelected(True)
        self.library.blockSignals(False)
        self.layers.blockSignals(False)
        self.filter_library()
        v3_layout.prepare_inspector(self)
        self.clear_inspector()
        self.rect_fields = {}
        self.add_inspector("检查器", "heading")
        element = self._selected_element()
        if element is None:
            self.add_inspector("空白临时工程" if not doc.elements else "未选中元素")
        else:
            if selection[0] == "instance":
                instance = screen.instances[selection[1]]
                self.add_inspector("实例属性 · 仅当前放置", "scope")
                form = QFormLayout()
                for field, title in (("x", "X"), ("y", "Y"), ("width", "宽"), ("height", "高")):
                    control = ConfirmedInteger(getattr(instance.rect, field),
                                               -32768 if field in ("x", "y") else 1,
                                               32767 if field in ("x", "y") else 4096)
                    control.setObjectName(f"rect_{field}")
                    control.setEnabled(not instance.locked)
                    control.committed.connect(lambda value, iid=instance.id, key=field: self._edit_rect(iid, key, value))
                    self.rect_fields[field] = control
                    form.addRow(title, control)
                self.inspector.addLayout(form)
                self.fit_height_button = QPushButton("适应内容高度")
                self.fit_height_button.setEnabled(not instance.locked and element.kind == "text")
                self.fit_height_button.clicked.connect(self.fit_height)
                self.inspector.addWidget(self.fit_height_button)
                if element.kind == "image":
                    fit_control = QComboBox()
                    for title, mode in (("保持比例完整显示", "contain"), ("填满并裁剪", "cover"), ("拉伸", "stretch")):
                        fit_control.addItem(title, mode)
                    fit_control.setCurrentIndex(max(0, fit_control.findData(instance.presentation.fit)))
                    fit_control.currentIndexChanged.connect(lambda _, iid=instance.id, combo=fit_control: self._set_image_fit(iid, combo.currentData()))
                    form.addRow("图片实例适配", fit_control)
                    fit_control.setEnabled(not instance.locked)
                else:
                    self.text_presentation_inspector(instance, form)
            self.add_inspector(f"共享内容 · 影响 {self.session.reference_count(element.id)} 次放置", "scope")
            self.add_inspector(f"{'文本' if element.kind == 'text' else '图片'}元素 · {element.name}")
            if element.kind == "text":
                self.add_inspector(f"内容：{element.text}")
                self.add_inspector(f"字体：{element.source.path or '未指定'}")
                self.split_text_button = QPushButton("拆分为单字元素" if selection[0] == "instance" else "拆字：先选画布文字实例")
                self.split_text_button.setToolTip("仅拆分当前放置；原共享文字保留在元素库。请先在 OLED 布局中选中一个未锁定、未分组的文本实例。")
                self.split_text_button.clicked.connect(lambda: self.canvas_action("split_text"))
                self.inspector.addWidget(self.split_text_button)
        self.canvas_inspector(ConfirmedInteger)
        self.inspector.addStretch()
        self.undo_button.setEnabled(self.session.can_undo)
        self.redo_button.setEnabled(self.session.can_redo)
        self.edit_button.setEnabled(element is not None and element.kind == "text")
        self.place_button.setEnabled(element is not None and element.kind in ("text", "image"))
        self.advanced_button.setEnabled(element is not None and element.kind == "text")
        self.image_pixels_button.setVisible(element is not None and element.kind == "image")
        self.image_pixels_button.setEnabled(element is not None and element.kind == "image")
        self.image_draft_processing_button.setVisible(self._image_element is not None)
        self.image_draft_processing_button.setEnabled(self._image_element is not None)
        self.image_create_place.setVisible(self._image_element is not None)
        self.image_size_controls.setVisible(self._image_element is not None)
        self.image_create_library.setVisible(self._image_element is not None)
        self.image_source.setVisible(self._image_element is not None)
        for action in self.create_actions:
            action.setVisible(self._creating)
        self.apply_action.setVisible(self.session.draft is not None)
        editing_font = self._creating and not self._placing_id or self.session.draft is not None
        self.text_cell_controls.setVisible(bool(editing_font and self._creating))
        self.font_controls.setVisible(editing_font)
        self.font_size_controls.setVisible(editing_font)
        self.font_note.setVisible(self._creating or self.session.draft is not None)
        self.source_options.setVisible(editing_font)
        self.creation_wrap.setVisible(self._creating)
        source = (self._edit_source if self.session.draft is not None else
                  doc.elements[self._placing_id].source if self._placing_id else self._new_source)
        self.font_note.setText(Path(source.path).name if source and source.path else "未选择字体；请选择字体文件")
        self.font_note.setToolTip(source.path if source else "")
        self.frame_controls.setVisible(self._creating)
        self.draft_text.setReadOnly(bool(self._placing_id) or not (self._creating or self.session.draft))
        self.create_actions[0].setText("放置到画布" if self._placing_id else "创建并放置")
        self.create_actions[1].setText("保留在元素库" if self._placing_id else "仅存入元素库")
        draft = self.session.draft
        self.edit_scope.setText(f"共享文字草稿 · {draft.original.name} · 影响 {self.session.reference_count(draft.target_id)} 次放置"
                                if draft else "放置库内文本 · 仅新增当前实例" if self._placing_id else "新建文本 · 完整文字 / 字体 / 初始框")
        self.edit_heading.setText("编辑共享文字" if draft else "放置库内文本" if self._placing_id else "新建文本")
        if self._image_element is not None:
            self.edit_heading.setText("导入图片")
            self.edit_scope.setText("图片草稿 · 原图保留原始分辨率 · 基础点阵可独立调整")
        self.draft_text.setVisible(self._image_element is None)
        self.image_source.setVisible(self._image_element is not None)
        if not self.output.text() or "待阶段 09" in self.output.text():
            self.output.setText("选择元素或页面目标，在字节 / 导出中检查正式结果。")
        self._render_committed(doc, screen)
        self._update_preview()
        self._refreshing = False
        self._update_project_title()

        v3_layout.finish_inspector(self, element)
    def showEvent(self, event):
        super().showEvent(event)
        if hasattr(self, "_wheel_guard"):
            QApplication.instance().installEventFilter(self._wheel_guard)
        if hasattr(self, "_draft_timer"):
            self._draft_timer.start()

    def closeEvent(self, event):
        if not getattr(self, "_update_exit_authorized", False) and not self._allow_project_replacement():
            event.ignore()
            return
        self.canvas.cancel_gesture()
        if hasattr(self, "animation_preview"):
            self.animation_preview.stop()
        self.output_panel.invalidate()
        self.advanced.cancel()
        self._save_window_preferences()
        self.session.cancel_pending_results()
        self._draft_timer.stop()
        QApplication.instance().removeEventFilter(self._wheel_guard)
        super().closeEvent(event)


def fit_window_to_screen(window, available, width, height):
    """Fit the native frame in the usable desktop, leaving document pixels unchanged."""
    window.setMinimumSize(850, 520)
    if available.width() < 850 or available.height() < 560:
        raise ValueError("可用桌面不足以显示 v3 工作台（需至少 850×560 逻辑像素）")
    window.resize(min(width, available.width()), min(height, available.height() - 40))
    window.show()
    QApplication.processEvents()
    frame = window.frameGeometry()
    window.resize(min(window.width(), available.width() - max(0, frame.width() - window.width())),
                  min(window.height(), available.height() - max(0, frame.height() - window.height())))
    window.move(available.x() + max(0, (available.width() - window.frameGeometry().width()) // 2),
                available.y() + max(0, (available.height() - window.frameGeometry().height()) // 2))
    QApplication.processEvents()
    if not available.contains(window.frameGeometry()):
        raise ValueError("当前屏幕/窗口装饰使 v3 工作台无法完整显示")

def main(argv=None):
    parser = argparse.ArgumentParser(description="MatrixStudio v3 pixel matrix workbench")
    parser.add_argument("--size", default=None)
    parser.add_argument("--project", help="显式打开 v3 项目或预览迁移 v1/v2 项目")
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("MatrixStudio")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("MatrixStudio")
    app.setWindowIcon(app_icon())
    if args.size:
        try:
            width, height = (int(value) for value in args.size.lower().split("x"))
            if width < 1 or height < 1:
                raise ValueError
        except ValueError:
            parser.error("--size 须为正整数宽x高，例如 1024x700")
    else:
        width, height = 1024, 700
    window = MemoryWorkbench()
    if args.project and not window.open_project(args.project):
        return 2
    if args.size is None and window.preferences.get("window_geometry"):
        width, height = window.width(), window.height()
    fit_window_to_screen(window, app.primaryScreen().availableGeometry(), width, height)
    from .about import check_updates_on_startup
    window._update_controller = check_updates_on_startup(window, release_mode=True)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
