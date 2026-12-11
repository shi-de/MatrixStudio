"""Stage 08 project lifecycle and parameter-only preferences for the v3 workbench."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QPlainTextEdit,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from fontstudio import __version__
from fontstudio.v3.model import BOUNDS, FontSource, check_source, digest
from fontstudio.v3 import storage
from fontstudio.v3.presets import apply_preset, capture_preset, startup_document

CATEGORIES = {"font": "字体 / 生成", "image": "图片处理", "screen": "屏幕",
              "bytes": "字节排列", "output": "输出模板"}
TITLES = {"path": "外链字体", "accepted_sha256": "已接受 SHA-256", "font_index": "字体集合索引",
          "pixel_size": "字号", "width": "宽", "height": "高", "baseline": "基线",
          "offset_x": "水平偏移", "offset_y": "垂直偏移", "spacing": "字距", "proportional": "比例字形",
          "threshold": "阈值", "tolerance": "背景容差", "smoothing": "平滑", "weight": "灰度粗细",
          "stroke": "整像素粗细", "despeckle": "去斑", "base_width": "基础宽（0 = 原图自然尺寸）",
          "base_height": "基础高（0 = 原图自然尺寸）", "rotation": "旋转", "mirror_x": "水平镜像",
          "mirror_y": "垂直镜像", "dither": "抖动", "smooth": "平滑缩放", "background": "透明底灰度",
          "invert": "反色", "mode": "扫描方式", "order": "扫描方式", "scan": "扫描方式", "bit_order": "位序",
          "reverse_x": "反向 X", "reverse_y": "反向 Y", "active_low": "低电平有效",
          "pad_bit": "补位值", "align": "逐行 / 列对齐", "encoding": "字符编码", "template": "代码模板",
          "symbol": "C 符号前缀", "custom_template": "自定义模板"}


class ParameterDialog(QDialog):
    """Edit category defaults, with no work content or pixel layer in this dialog."""

    def __init__(self, category, values, parent=None):
        super().__init__(parent)
        self.category = category
        self.setWindowTitle(f"项目新建参数 · {CATEGORIES[category]}")
        self.resize(490, 560)
        layout = QVBoxLayout(self)
        note = QLabel("修改项目默认参数；已有元素、逐字设置和手工像素保持各自参数。")
        note.setWordWrap(True)
        layout.addWidget(note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        form = QFormLayout(page)
        self.controls = {}
        choices = {"mode": ["row", "column", "page"], "order": ["row", "column", "page"], "scan": ["row", "column", "page"],
                   "bit_order": ["lsb", "msb"], "encoding": ["unicode", "gb2312", "gbk"],
                   "template": ["standard", "c51", "asm", "custom"]}
        for key, value in values.items():
            if key in choices:
                control = QComboBox()
                control.addItems(choices[key])
                control.setCurrentText(value)
            elif type(value) is bool:
                control = QCheckBox()
                control.setChecked(value)
            elif key == "smoothing":
                control = QDoubleSpinBox()
                control.setRange(0, 3)
                control.setSingleStep(.05)
                control.setValue(value)
            elif type(value) is int or key in ("base_width", "base_height"):
                control = QSpinBox()
                bounds = BOUNDS.get(key, (0, 65535))
                if key in ("base_width", "base_height"):
                    bounds = (0, 4096)
                elif category == "screen":
                    bounds = (1, 16384)
                elif key == "rotation":
                    bounds = (-360, 360)
                elif key in ("pad_bit",):
                    bounds = (0, 1)
                elif key == "background":
                    bounds = (0, 255)
                control.setRange(*bounds)
                control.setValue(value or 0)
            elif key == "custom_template":
                control = QPlainTextEdit(value or "")
                control.setMaximumHeight(120)
            else:
                control = QLineEdit(value or "")
            control.setObjectName(f"parameter_{key}")
            if key == "accepted_sha256":
                control.setReadOnly(True)
            self.controls[key] = control
            form.addRow(TITLES.get(key, key), control)
        if category == "font":
            choose = QPushButton("选择字体并接受身份…")
            choose.clicked.connect(self.choose_font)
            form.addRow(choose)
            self.controls["path"].setReadOnly(True)
        scroll.setWidget(page)
        layout.addWidget(scroll)
        self.error = QLabel("")
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox()
        buttons.addButton("应用参数", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("取消", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def choose_font(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择外链字体", "", "字体 (*.ttf *.otf *.ttc);;所有文件 (*)")
        if path:
            try:
                identity = digest(Path(path).read_bytes())
                self.controls["path"].setText(path)
                self.controls["accepted_sha256"].setText(identity)
            except OSError as exc:
                self.error.setText(str(exc))

    def values(self):
        result = {}
        for key, control in self.controls.items():
            if isinstance(control, QCheckBox):
                value = control.isChecked()
            elif isinstance(control, QComboBox):
                value = control.currentText()
            elif isinstance(control, (QSpinBox, QDoubleSpinBox)):
                value = control.value()
            elif isinstance(control, QPlainTextEdit):
                value = control.toPlainText()
            else:
                value = control.text()
            if key in ("base_width", "base_height") and value == 0:
                value = None
            result[key] = value
        return result

    def accept(self):
        try:
            # The same validator is used by loaded presets and actual application.
            from fontstudio.v3.model import ProjectDocument
            apply_preset(ProjectDocument(), {"category": self.category, "values": self.values()})
        except (ValueError, TypeError) as exc:
            self.error.setText(str(exc))
            return
        super().accept()


class ProjectWorkbenchMixin:
    def _load_startup_defaults(self):
        document, diagnostics = startup_document(self.preferences)
        self.session.replace_document(document)
        if diagnostics:
            self._preference_error = "；".join(filter(None, [self._preference_error, *diagnostics]))

    def setup_project_tools(self):
        self._legacy_source_path = None
        self._protected_open_path = None
        self.project_caption = next((label for label in self.findChildren(QLabel)
                                     if label.text() == "临时工程  /  未命名"), None)
        menu = self.menuBar().addMenu("文件")
        for title, handler, shortcut in (("新建空白工程", self.new_project, "Ctrl+N"),
                                         ("打开项目…", self.open_project, "Ctrl+O"),
                                         ("保存项目", self.save_project, "Ctrl+S"),
                                         ("项目另存为…", lambda: self.save_project(save_as=True), "Ctrl+Shift+S")):
            action = QAction(title, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(lambda checked=False, callback=handler: callback())
            menu.addAction(action)
        menu.addSeparator()
        menu.addAction("最近项目…", self.show_recent_projects)
        menu.addSeparator()
        menu.addAction("退出", self.close)
        for button in self.findChildren(QPushButton):
            if button.text() in ("打开项目", "保存项目"):
                button.setEnabled(True)
                button.setToolTip("打开 v3 项目" if button.text() == "打开项目" else "保存完整项目，包括手工像素与图片原始副本")
                button.clicked.connect(lambda checked=False, b=button: self.open_project() if b.text() == "打开项目" else self.save_project())
        parameters = self.menuBar().addMenu("参数 / 预设")
        self.parameters_menu = parameters
        parameters.addAction("编辑项目新建参数…", self.edit_project_parameters)
        parameters.addAction("保存分类参数预设…", self.save_parameter_preset)
        parameters.addAction("应用参数预设…", self.load_parameter_preset)
        parameters.addSeparator()
        parameters.addAction("指定启动默认预设…", self.set_default_preset)
        parameters.addAction("启动恢复软件基线", self.clear_default_presets)

    def _update_project_title(self):
        self.setWindowTitle(f"MatrixStudio v{__version__} · {self.project_path.name if self.project_path else '临时工程'}"
                            + (" · 未保存 *" if self.session.dirty else ""))
        if self.project_caption is not None:
            self.project_caption.setText((self.project_path.name if self.project_path else "临时工程 / 未命名")
                                         + (" · 未保存" if self.session.dirty else ""))
        if self._preference_error:
            self.issue.setText(self._preference_error + "；" + self.issue.text())

    def _save_window_preferences(self):
        values = dict(self.preferences)
        values.update(window_geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"),
                      horizontal_splitter=self.horizontal_split.sizes(),
                      vertical_splitter=self.vertical_split.sizes())
        try:
            storage.save_preferences(self.preferences_path, values)
            self.preferences = values
        except (ValueError, OSError) as exc:
            self.log.setText(f"本机偏好未保存：{exc}")

    def _allow_project_replacement(self):
        if not self._resolve_draft():
            return False
        if not self.session.dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("工程尚未保存")
        box.setText("保存完整项目后继续，或明确放弃本次未保存修改。")
        save = box.addButton("保存项目", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("放弃", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is save:
            return self.save_project(resolve_drafts=False) and not self.session.dirty
        return box.clickedButton() is discard

    def save_project(self, path=None, *, save_as=False, resolve_drafts=True):
        if resolve_drafts and not self._resolve_draft():
            return False
        target = Path(path) if path else None if save_as else self.project_path
        if target is None:
            name, _ = QFileDialog.getSaveFileName(self, "保存 v3 项目", str(self.project_path or "未命名.fontproj"),
                                                 "MatrixStudio v3 项目 (*.fontproj);;所有文件 (*)")
            if not name:
                return False
            target = Path(name)
        snapshot, session_id = self.session.document, self.session.session_id
        if target.resolve() in (self._legacy_source_path, self._protected_open_path):
            self.issue.setText("旧项目原文件不可覆盖；请另选 v3 项目路径。")
            return False
        try:
            storage.save_project(snapshot, target)
            if self.session.session_id != session_id:
                raise ValueError("保存完成时工程会话已更换；当前工程保存状态保持原样")
            self.session.mark_saved(snapshot)
        except (ValueError, OSError) as exc:
            self.issue.setText(f"项目保存失败，当前内容和原文件保留：{exc}")
            return False
        self.project_path = target.resolve()
        self.refresh()
        self.record_recent_project(self.project_path)
        self.output.setText(f"项目已保存：{self.project_path}")
        return True

    def _replace_project(self, document, path=None, *, migrated=False):
        self.canvas.cancel_gesture()
        self.advanced.cancel()
        self.session.replace_document(document, mark_saved=not migrated)
        self.project_path = Path(path).resolve() if path else None
        self._legacy_source_path = None
        self._creating = False
        self._placing_id = None
        self._create_text = ""
        self._image_element = None
        self._new_source = None
        self._set_editor("")
        self.canvas.selected_ids = ()
        self.canvas._primary = None
        self.tabs.setCurrentIndex(0)
        self.refresh()

    def new_project(self):
        document, diagnostics = startup_document(self.preferences)
        if not self._allow_project_replacement():
            return False
        self._preference_error = "；".join(diagnostics)
        self._replace_project(document)
        return True

    def open_project(self, path=None):
        if path is None:
            name, _ = QFileDialog.getOpenFileName(self, "打开项目 / 迁移旧项目", "", "MatrixStudio 项目 (*.fontproj);;所有文件 (*)")
            if not name:
                return False
            path = name
        try:
            candidate = storage.load_project(path)
            migration = None
        except (ValueError, OSError, TypeError, KeyError) as original_error:
            from fontstudio.v3.migration import _raw, preview_migration
            try:
                _raw(path)
            except (ValueError, OSError, TypeError, KeyError):
                self.issue.setText(f"项目打开失败，保留当前工程：{original_error}")
                return False
            try:
                migration = preview_migration(path)
            except (ValueError, OSError, TypeError, KeyError) as exc:
                self.issue.setText(f"旧项目迁移失败，保留当前工程：{exc}")
                return False
            box = QMessageBox(self)
            box.setWindowTitle("旧项目迁移预览")
            box.setText("映射与损失摘要；接受后只进入内存，首次保存必须另存 v3。")
            box.setInformativeText("\n".join((*migration.summary, *migration.warnings)))
            box.setDetailedText("\n".join(migration.verified) or "没有可验证的来源；不能声称像素无损。")
            accept = box.addButton("接受迁移", QMessageBox.ButtonRole.AcceptRole)
            cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is not accept:
                return False
        self._protected_open_path = Path(path).resolve() if migration is not None else None
        try:
            allowed = self._allow_project_replacement()
        finally:
            self._protected_open_path = None
        if not allowed:
            return False
        try:
            if migration is None:
                candidate = storage.load_project(path)
            else:
                migration.verify_source()
                fresh = preview_migration(path)
                if (fresh.source_sha256 != migration.source_sha256
                        or fresh.document.elements != migration.document.elements
                        or fresh.warnings != migration.warnings or fresh.verified != migration.verified):
                    raise ValueError("旧项目或来源在确认期间变化；请重新预览迁移")
                candidate = fresh.document
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.issue.setText(f"项目打开失败，保留当前工程：{exc}")
            return False
        self._preference_error = ""
        self._replace_project(candidate, None if migration else path, migrated=migration is not None)
        if migration is not None:
            self._legacy_source_path = Path(path).resolve()
            self.output.setText("迁移进入内存；旧文件未改。首次保存请另存 v3。")
        if migration is None:
            self.record_recent_project(path)
        return True

    def apply_screen_preset(self, values):
        from fontstudio.v3.model import ProjectDocument
        probe = ProjectDocument()
        screen = self._screen()
        dimensions = {"width": screen.width, "height": screen.height, **values}
        apply_preset(probe, {"category": "screen", "values": dimensions})
        self.resize_screen(dimensions["width"], dimensions["height"])
        current = self._screen()
        return (current.width, current.height) == (dimensions["width"], dimensions["height"])

    def _choose_category(self, title):
        choice, ok = QInputDialog.getItem(self, title, "参数类别", list(CATEGORIES.values()), 0, False)
        return next((key for key, text in CATEGORIES.items() if text == choice), None) if ok else None

    def _apply_parameter_values(self, category, values):
        if category == "screen":
            # Reuse stage 07's full overflow/locked/group decision before committing.
            return self.apply_screen_preset(values)
        preset = {"category": category, "values": values}
        self.session.commit(lambda doc: apply_preset(doc, preset))
        self.refresh()
        return True

    def edit_project_parameters(self):
        category = self._choose_category("编辑项目新建参数")
        if category is None or not self._resolve_draft():
            return False
        values = capture_preset(self.session.document, category)
        dialog = ParameterDialog(category, values, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        try:
            return self._apply_parameter_values(category, dialog.values())
        except (ValueError, OSError) as exc:
            self.issue.setText(f"参数未应用：{exc}")
            return False

    def save_parameter_preset(self):
        category = self._choose_category("保存分类参数预设")
        if category is None:
            return False
        # This captures committed parameters only. Drafts remain unapplied.
        element = self._selected_element()
        if element is not None and element.kind != {"font": "text", "image": "image"}.get(category):
            element = None
        values = capture_preset(self.session.document, category, element)
        name, _ = QFileDialog.getSaveFileName(self, "保存分类参数预设", str(self.config_dir / "presets" / f"{category}.json"),
                                             "参数预设 (*.json)")
        if not name:
            return False
        try:
            path = Path(name)
            storage.save_preset(category, path.stem, values, path.parent, path=path)
            self.output.setText(f"参数预设已保存：{path}；项目保存状态保持原样。")
            return True
        except (ValueError, OSError) as exc:
            self.issue.setText(f"预设未保存：{exc}")
            return False

    def load_parameter_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "应用分类参数预设", "", "参数预设 (*.json)")
        if not path:
            return False
        try:
            preset = storage.load_preset(path)
            if not self._resolve_draft():
                return False
            result = self._apply_parameter_values(preset["category"], preset["values"])
            if preset["category"] == "font":
                source = self.session.document.export_settings.get("creation_font", {})
                status = check_source(FontSource(**source))
                if status.state != "valid":
                    self.issue.setText(f"字体预设依赖 {status.state}：{status.detail}；保留指定字体，请明确重新选择。")
            return result
        except (ValueError, OSError) as exc:
            self.issue.setText(f"预设未应用：{exc}")
            return False

    def set_default_preset(self):
        path, _ = QFileDialog.getOpenFileName(self, "指定启动默认参数预设", "", "参数预设 (*.json)")
        if not path:
            return False
        try:
            preset = storage.load_preset(path)
            values = dict(self.preferences)
            defaults = dict(values.get("default_presets", {}))
            defaults[preset["category"]] = str(Path(path).resolve())
            values["default_presets"] = defaults
            storage.save_preferences(self.preferences_path, values)
            self.preferences = values
            self.output.setText("启动默认预设已指定；新建工程时使用，当前项目参数保持原样。")
            return True
        except (ValueError, OSError) as exc:
            self.issue.setText(f"默认预设未设置：{exc}")
            return False

    def clear_default_presets(self):
        values = dict(self.preferences)
        values["default_presets"] = {}
        try:
            storage.save_preferences(self.preferences_path, values)
            self.preferences = values
            self.output.setText("以后新建工程使用软件基线；当前工程保持原样。")
            return True
        except (ValueError, OSError) as exc:
            self.issue.setText(f"本机偏好未保存：{exc}")
            return False
