"""Native binary image-pixel editor and shared processing dialog."""
from __future__ import annotations
from dataclasses import replace
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QVBoxLayout, QWidget, QSlider, QDoubleSpinBox, QSpinBox)
from fontstudio.v3.image import ImageEdit
from .canvas import PixelCanvas
from .v3_pixel_tools import (PixelEditorCanvas, PixelToolPanel, EditorBody, configure_mode,
                             make_mode, view_controls, transform_panel, icon_button, fit_editor_window)


def _slider_row(control, low, high, *, factor=1, floating=False):
    """Pair a precise editor with a coarse slider without changing commit semantics."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    control.setMinimumWidth(max(88, control.sizeHint().width()))
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setRange(round(low * factor), round(high * factor))
    slider.setValue(round(float(control.text()) * factor) if isinstance(control, QLineEdit)
                    else round(control.value() * factor))
    slider.setToolTip("滑块用于快速调整；上方输入框支持精确输入。")
    if isinstance(control, QLineEdit):
        def from_slider(value):
            text = f"{value / factor:.2f}" if floating else str(value)
            control.setText(text)
        slider.valueChanged.connect(from_slider)
        def from_edit(text):
            try:
                value = round(float(text) * factor)
            except ValueError:
                return
            slider.blockSignals(True)
            slider.setValue(min(slider.maximum(), max(slider.minimum(), value)))
            slider.blockSignals(False)
        control.textChanged.connect(from_edit)
    else:
        def from_slider(value):
            control.blockSignals(True)
            control.setValue(value / factor if floating else value)
            control.blockSignals(False)
            control.valueChanged.emit(control.value())
        slider.valueChanged.connect(from_slider)
        def from_spin(value):
            slider.blockSignals(True)
            slider.setValue(round(value * factor))
            slider.blockSignals(False)
        control.valueChanged.connect(from_spin)
    layout.addWidget(slider, 1)
    layout.addWidget(control)
    return row, slider



def _sync_image_slider_ranges(controls, params):
    """Keep image pixel controls useful at the current raster size."""
    from .v3_controls import pixel_slider_bounds
    control = controls["despeckle"]
    low, high = pixel_slider_bounds("despeckle", params.base_width, params.base_height,
                                    1, control.spin.value(), (0, 16))
    control.slider.blockSignals(True)
    control.slider.setRange(low, high)
    control.slider.blockSignals(False)

class ImagePixelCanvas(PixelEditorCanvas):
    def __init__(self, draft, parent=None):
        super().__init__()
        self.setParent(parent)
        self.draft = draft
        self.set_pixels([list(row) for row in draft.pixels])
        self.allowed = True


class _ImagePixelsMixin:
    def _setup_pixels(self, draft, parameters=None):
        self.pixel_draft = draft
        self.canvas = ImagePixelCanvas(draft)
        self.canvas.guard = self._guard_pixels
        self.canvas.edited.connect(self._pixels_changed)
        self.canvas.history.connect(self.pixel_history)
        self.original = PixelCanvas(editable=False)
        from fontstudio.v3.image import generate_image
        self.original.set_pixels([list(row) for row in generate_image(draft._base, apply_override=False).pixels])
        self.mode = make_mode()
        self.mode.setParent(self)
        self.mode.currentIndexChanged.connect(lambda: configure_mode(self.canvas, self.mode))
        self.tool_panel = PixelToolPanel(self.mode)
        tools = QWidget()
        box = QVBoxLayout(tools)
        box.addWidget(self.tool_panel)
        box.addWidget(QLabel("选区 / 整图操作"))
        transforms, self.transforms = transform_panel(self.transform)
        box.addWidget(transforms)
        history = QHBoxLayout()
        self.undo = icon_button("撤销", "undo", lambda: self.pixel_history(False))
        self.redo = icon_button("重做", "redo", lambda: self.pixel_history(True))
        history.addWidget(self.undo)
        history.addWidget(self.redo)
        box.addLayout(history)
        box.addStretch()
        self.editor_body = EditorBody(parameters, tools)
        row, self.zoom, self.grid, self.baseline = view_controls(self.canvas, self.original)
        self.editor_body.preview_layout.addLayout(row)
        views = QHBoxLayout()
        for title, view in (("原始点阵", self.original), ("处理后 / 像素草稿", self.canvas)):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(view, 1)
            views.addLayout(column, 1)
        self.editor_body.preview_layout.addLayout(views, 1)
        self.pixel_note = QLabel("像素坐标 — · 右键临时擦除 · Esc 取消笔画")
        self.canvas.hovered.connect(lambda x, y: self.pixel_note.setText(f"像素坐标 {x}, {y} · 右键临时擦除 · Esc 取消笔画"))
        self.editor_body.preview_layout.addWidget(self.pixel_note)
        configure_mode(self.canvas, self.mode)
        self._sync_history()
        return self.editor_body

    def _guard_pixels(self):
        try:
            self.pixel_draft._check()
            return self.canvas.allowed
        except (ValueError, OSError) as exc:
            self.pixel_note.setText(f"草稿不可编辑：{exc}")
            self.canvas.allowed = False
            return False

    def _pixels_changed(self, pixels):
        try:
            self.pixel_draft.set_pixels(pixels)
            self._sync_history()
        except (ValueError, OSError) as exc:
            self.canvas.cancel_stroke()
            self.canvas.set_pixels([list(row) for row in self.pixel_draft.pixels])
            self.pixel_note.setText(f"像素未提交：{exc}")

    def _sync_history(self):
        self.undo.setEnabled(self.pixel_draft.can_undo)
        self.redo.setEnabled(self.pixel_draft.can_redo)

    def _finish_stroke(self):
        if self.canvas._drawing:
            self.pixel_draft.set_pixels(self.canvas.pixels)
            self.canvas._drawing = False
            self.canvas._shape_start = None
            self.canvas._last_point = None

    def pixel_history(self, redo=False):
        if self.canvas._drawing:
            self.canvas.cancel_stroke()
            return
        self.canvas.cancel_stroke()
        try:
            self.pixel_draft.redo() if redo else self.pixel_draft.undo()
            self.canvas.set_pixels([list(row) for row in self.pixel_draft.pixels])
            self._sync_history()
        except (ValueError, OSError) as exc:
            self.pixel_note.setText(f"草稿历史不可用：{exc}")

    def transform(self, operation):
        if self.canvas.allowed and self._guard_pixels():
            self._finish_stroke()
            self.canvas.transform(operation)


class ImagePixelDialog(_ImagePixelsMixin, QDialog):
    def __init__(self, draft, parent=None):
        super().__init__(parent)
        self.draft = draft
        self.setWindowTitle("图片编辑 · 像素工具")
        fit_editor_window(self)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"图片基础点阵 · {draft.width} × {draft.height} px · 应用前仅修改草稿"))
        layout.addWidget(self._setup_pixels(draft), 1)
        buttons = QHBoxLayout()
        self.apply_button, self.cancel_button = QPushButton("应用修改"), QPushButton("取消草稿")
        self.apply_button.setObjectName("primary")
        self.apply_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

    def accept(self):
        try:
            self._finish_stroke()
            self.draft._check()
            super().accept()
        except (ValueError, OSError) as exc:
            self.pixel_note.setText(f"应用失败，保留草稿：{exc}")

    def reject(self):
        self.canvas.cancel_stroke()
        self.draft.cancel()
        super().reject()


class ImageProcessingDialog(_ImagePixelsMixin, QDialog):
    def __init__(self, session, element_id, parent=None):
        super().__init__(parent)
        self.edit = ImageEdit(session, element_id)
        self.commit_on_accept = False
        self.decision = None
        self.setWindowTitle("图片编辑 · 参数 / 像素")
        fit_editor_window(self)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"固定目标：{self.edit.candidate.name} · 参数与手工像素修改应用后影响全部引用"))
        parameters = QWidget()
        form = QFormLayout(parameters)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        params = self.edit.candidate.image_parameters
        from .v3_advanced import ParameterControl, LABELS
        self.parameter_controls = {}
        self.extra = {}
        self.extra_sliders = {}
        limits = {"threshold": (0, 255), "tolerance": (0, 255), "smoothing": (0, 3), "weight": (-100, 100),
                  "stroke": (-2, 2), "despeckle": (0, 16), "background": (0, 255)}
        for name, bounds in limits.items():
            control = ParameterControl(name, bounds=bounds)
            control.load(getattr(params, name), False, False)
            self.parameter_controls[name] = control
            form.addRow(LABELS.get(name, "背景灰度"), control)
            if name == "threshold":
                self.threshold, self.threshold_slider = control.spin, control.slider
            else:
                self.extra[name], self.extra_sliders[name] = control.spin, control.slider
        self.rotation = QLineEdit(str(params.rotation))
        self.base_width = QLineEdit(str(params.base_width))
        self.base_height = QLineEdit(str(params.base_height))
        self.crop = QLineEdit(",".join(map(str, params.crop)) if params.crop else "")
        form.addRow("旋转角度 (-360–360)", self.rotation)
        form.addRow("基础点阵宽", self.base_width)
        form.addRow("基础点阵高", self.base_height)
        form.addRow("裁剪 x0,y0,x1,y1（空=全图）", self.crop)
        self.flags = {}
        for field, title in (("mirror_x", "来源水平镜像（生成前）"), ("mirror_y", "来源垂直镜像（生成前）"),
                             ("dither", "Floyd–Steinberg 抖动"), ("smooth", "平滑缩放/旋转"),
                             ("invert", "来源反色（透明像素仍透明）")):
            checkbox = QCheckBox(title)
            checkbox.setChecked(getattr(params, field))
            self.flags[field] = checkbox
            form.addRow(checkbox)
        self.restore_parameters = QPushButton("恢复打开时参数")
        self.restore_parameters.setToolTip("恢复本窗口打开时的全部图片参数，不是继承；同尺寸手工点保留，应用后才写入工程。")
        self.restore_parameters.clicked.connect(self._restore_parameters)
        form.addRow(self.restore_parameters)
        from fontstudio.v3.image import ImagePixelDraft
        layout.addWidget(self._setup_pixels(ImagePixelDraft(session, element_id), parameters), 1)
        self.preview_widget = self.canvas
        self.note = QLabel(f"原图 {self.edit.candidate.source.accepted_sha256[:12]}…；共有参数说明与草稿处理一致，取消不写入")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        for control in (self.rotation, self.base_width, self.base_height, self.crop):
            control.textChanged.connect(self._preview_candidate)
        for control in self.parameter_controls.values():
            control.changed.connect(self._preview_candidate)
        for control in self.flags.values():
            control.toggled.connect(self._preview_candidate)
        self._preview_candidate()
        reimport = QPushButton("明确重新导入图片来源…")
        reimport.clicked.connect(self._choose_source)
        form.addRow(reimport)
        buttons = QHBoxLayout()
        self.apply_button, self.cancel_button = QPushButton("应用修改"), QPushButton("取消草稿")
        self.apply_button.setObjectName("primary")
        self.apply_button.clicked.connect(self._accept_candidate)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

    def _restore_parameters(self):
        try:
            self._finish_stroke()
            params = self.edit.original.image_parameters
            controls = [*(control.spin for control in self.parameter_controls.values()),
                        self.rotation, self.base_width, self.base_height, self.crop, *self.flags.values()]
            blockers = [QSignalBlocker(control) for control in controls]
            for name, control in self.parameter_controls.items():
                control.load(getattr(params, name), False, False)
            for name in ("rotation", "base_width", "base_height"):
                getattr(self, name).setText(str(getattr(params, name)))
            self.crop.setText(",".join(map(str, params.crop)) if params.crop else "")
            for name, control in self.flags.items():
                control.setChecked(getattr(params, name))
            del blockers
            self._preview_candidate()
        except (ValueError, OSError) as exc:
            self.note.setText(f"恢复失败，手工草稿保留：{exc}")

    def _preview_candidate(self, *_):
        try:
            values = {name: control.value() for name, control in self.extra.items()}
            crop_value = tuple(int(part.strip()) for part in self.crop.text().split(",")) if self.crop.text().strip() else None
            if crop_value is not None and len(crop_value) != 4:
                raise ValueError("裁剪需填写四个整数坐标")
            params = replace(self.edit.candidate.image_parameters, threshold=self.threshold.value(),
                             rotation=int(self.rotation.text()), base_width=int(self.base_width.text()),
                             base_height=int(self.base_height.text()), crop=crop_value,
                             **values, **{name: control.isChecked() for name, control in self.flags.items()})
            self.edit.set_parameters(params)
            _sync_image_slider_ranges(self.parameter_controls, params)
            raster = self.edit.preview()
            original = self.edit.original.image_override
            changed_params = self.edit.candidate != self.edit.original
            if self.canvas._drawing:
                self._finish_stroke()
            resized = (raster.width, raster.height) != (self.pixel_draft.width, self.pixel_draft.height)
            legacy = changed_params and original is not None and original.base_pixels is None
            if resized or legacy:
                if self.pixel_draft.changed:
                    self.canvas.allowed = False
                    for button in self.transforms.values():
                        button.setEnabled(False)
                    self.note.setText("尺寸或旧覆盖基准改变；先应用或取消当前像素草稿，再调整参数。")
                    self._valid = False
                    return
                self.canvas.allowed = False
                self.preview_widget.set_pixels([list(row) for row in raster.pixels])
                self.note.setText("应用参数后可编辑新尺寸像素；已有覆盖将在应用时明确确认。")
            else:
                self.pixel_draft.rebase(self.edit.candidate)
                self.preview_widget.set_pixels([list(row) for row in self.pixel_draft.pixels])
                self.canvas.allowed = True
                self.note.setText(f"真实预览 {raster.width} × {raster.height} px；手工点保留，未编辑像素随参数重算。")
            for button in self.transforms.values():
                button.setEnabled(self.canvas.allowed)
            self._sync_history()
            self._valid = True
        except (ValueError, OSError) as exc:
            self.canvas.allowed = False
            for button in self.transforms.values():
                button.setEnabled(False)
            self.note.setText(f"参数无效：{exc}；文档保持不变")
            self._valid = False
    def _accept_candidate(self):
        self._preview_candidate()
        if not self._valid:
            return
        try:
            self._finish_stroke()
            if self.pixel_draft.changed:
                self.pixel_draft._check()
                self._finish_accept()
                return
            self.preview = self.edit.preview()
            conflict = self.edit.conflict()
            if conflict:
                box = QMessageBox(self)
                box.setWindowTitle("手工像素覆盖冲突")
                box.setText(f"原覆盖 {conflict.old_size[0]}×{conflict.old_size[1]}；新基础点阵 {conflict.new_size[0]}×{conflict.new_size[1]}。")
                keep = box.addButton("同尺寸保留并确认", QMessageBox.ButtonRole.AcceptRole)
                merge = (box.addButton("保留手工点并重算其他像素", QMessageBox.ButtonRole.AcceptRole)
                         if conflict.old_size == conflict.new_size and self.edit.original.image_override.base_pixels is not None else None)
                regenerate = box.addButton("重新生成并清除覆盖", QMessageBox.ButtonRole.DestructiveRole)
                cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
                box.setDefaultButton(cancel)
                box.exec()
                if box.clickedButton() is keep:
                    self.decision = "keep"
                elif box.clickedButton() is regenerate:
                    self.decision = "regenerate"
                elif merge is not None and box.clickedButton() is merge:
                    self.decision = "merge"
                else:
                    return
            self._finish_accept()
        except (ValueError, OSError) as exc:
            self.note.setText(f"参数或像素未应用，草稿仍在：{exc}")

    def _finish_accept(self):
        if self.commit_on_accept:
            self.apply_changes()  # Validate and commit before dismissing the window.
        self.accept()

    def apply_changes(self):
        if self.pixel_draft.changed:
            return self.pixel_draft.apply(self.edit.candidate)
        return self.edit.apply(self.decision)

    def reject(self):
        self.canvas.cancel_stroke()
        self.pixel_draft.cancel()
        self.edit.cancel()
        super().reject()
    def _choose_source(self):
        if self.pixel_draft.changed or self.canvas._drawing:
            self.note.setText("请先应用或取消像素草稿，再重新导入来源。")
            return
        from fontstudio.v3.image import import_image
        path, _ = QFileDialog.getOpenFileName(self, "重新导入图片来源", "", "图片 (*.png *.bmp *.jpg *.jpeg *.tif *.tiff *.webp);;所有文件 (*)")
        if not path:
            return
        try:
            source, params = import_image(path, self.edit.candidate.image_parameters)
            self.edit.set_source(source, params)
            self.canvas.allowed = False
            self._preview_candidate()
        except (ValueError, OSError) as exc:
            self.note.setText(f"重新导入失败，旧来源保持：{exc}")


class _RasterPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixels = ()
        self.setMinimumSize(240, 160)

    def set_pixels(self, pixels):
        self.pixels = pixels
        self.update()

    def paintEvent(self, event):
        if not self.pixels:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#f4f2f8"))
        h, w = len(self.pixels), len(self.pixels[0])
        scale = max(1, min((self.width() - 16) // w, (self.height() - 16) // h, 16))
        ox, oy = (self.width() - w * scale) // 2, (self.height() - h * scale) // 2
        for y, row in enumerate(self.pixels):
            for x, bit in enumerate(row):
                painter.fillRect(ox + x * scale, oy + y * scale, scale, scale,
                                 QColor("#18232b") if bit else QColor("#ffffff"))
        painter.end()


class ImageDraftProcessingDialog(QDialog):
    """Live candidate editor for an image not yet committed to the document."""
    def __init__(self, element, parent=None):
        from copy import deepcopy
        from PySide6.QtWidgets import QSpinBox
        from .v3_advanced import ParameterControl, LABELS
        from fontstudio.v3.model import validate_image_parameters
        from fontstudio.v3.image import generate_image
        super().__init__(parent)
        self.element = deepcopy(element)
        self.candidate = deepcopy(element)
        self.validate_image_parameters = validate_image_parameters
        self.generate_image = generate_image
        self.setWindowTitle("图片编辑 · 导入参数")
        fit_editor_window(self)
        layout = QVBoxLayout(self)
        parameters = QWidget()
        form = QFormLayout(parameters)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        params = self.candidate.image_parameters
        self.fields = {}
        self.sliders = {}
        self.parameter_controls = {}
        for field, label, low, high in (
                ("threshold", LABELS["threshold"], 0, 255),
                ("tolerance", LABELS["tolerance"], 0, 255),
                ("base_width", "基础点阵宽", 1, 4096),
                ("base_height", "基础点阵高", 1, 4096),
                ("rotation", "旋转角度", -360, 360),
                ("smoothing", LABELS["smoothing"], 0, 3),
                ("weight", LABELS["weight"], -100, 100),
                ("stroke", LABELS["stroke"], -2, 2),
                ("despeckle", LABELS["despeckle"], 0, 16),
                ("background", "背景灰度", 0, 255)):
            if field in {"base_width", "base_height", "rotation"}:
                control = QSpinBox()
                control.setRange(low, high)
                control.setValue(getattr(params, field))
                form.addRow(label, control)
            else:
                row = ParameterControl(field, bounds=(low, high))
                row.load(getattr(params, field), False, False)
                self.parameter_controls[field] = row
                self.sliders[field] = row.slider
                control = row.spin
                form.addRow(label, row)
            self.fields[field] = control
        self.keep_ratio = QCheckBox("保持基础点阵宽高比例")
        self.keep_ratio.setChecked(True)
        form.addRow(self.keep_ratio)
        self.crop = QLineEdit(",".join(map(str, params.crop)) if params.crop else "")
        form.addRow("裁剪 x0,y0,x1,y1（空=全图）", self.crop)
        self.flags = {}
        for field, label in (("mirror_x", "水平镜像"), ("mirror_y", "垂直镜像"),
                             ("dither", "Floyd–Steinberg 抖动"), ("smooth", "平滑缩放/旋转"),
                             ("invert", "反色（透明像素仍透明）")):
            check = QCheckBox(label)
            check.setChecked(getattr(params, field))
            self.flags[field] = check
            form.addRow(check)
        self.restore_parameters = QPushButton("恢复打开时参数")
        self.restore_parameters.setToolTip("恢复进入本窗口时的导入草稿参数；不更改原始图片，不是参数继承。")
        self.restore_parameters.clicked.connect(self._restore_parameters)
        form.addRow(self.restore_parameters)
        self.editor_body = EditorBody(parameters)
        layout.addWidget(self.editor_body, 1)
        self.preview = _RasterPreview()
        self.editor_body.preview_layout.addWidget(QLabel("处理后预览 · 应用后更新导入草稿"))
        self.editor_body.preview_layout.addWidget(self.preview, 1)
        self.note = QLabel("导入草稿参数即时预览；确认只更新候选，创建图片后才能正式编辑像素覆盖。")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.editor_body.sidebar.addTab(QLabel("请先应用参数并创建图片，\n然后从元素库打开正式像素编辑。"), "像素工具")
        buttons = QHBoxLayout()
        apply, cancel = QPushButton("应用到导入草稿"), QPushButton("取消")
        apply.clicked.connect(self._apply)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(apply)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        for control in (*self.fields.values(), self.crop, *self.flags.values()):
            signal = control.textChanged if isinstance(control, QLineEdit) else (
                control.valueChanged if hasattr(control, "valueChanged") else control.toggled)
            signal.connect(self._update_candidate)
        self.keep_ratio.toggled.connect(self._ratio_toggled)
        self._update_candidate()

    def _restore_parameters(self):
        params = self.element.image_parameters
        blockers = [QSignalBlocker(control) for control in
                    (*self.fields.values(), self.crop, *self.flags.values())]
        for name, control in self.fields.items():
            control.setValue(getattr(params, name))
        for name, control in self.parameter_controls.items():
            control.load(getattr(params, name), False, False)
        self.crop.setText(",".join(map(str, params.crop)) if params.crop else "")
        for name, control in self.flags.items():
            control.setChecked(getattr(params, name))
        del blockers
        self._update_candidate()

    def _ratio_toggled(self, checked):
        self._update_candidate()

    def _update_candidate(self, *_):
        from dataclasses import replace
        try:
            values = {name: control.value() for name, control in self.fields.items()}
            if self.keep_ratio.isChecked():
                old = self.candidate.image_parameters
                width_control, height_control = self.fields["base_width"], self.fields["base_height"]
                sender = self.sender()
                if sender is width_control:
                    values["base_height"] = max(1, round(values["base_width"] * old.base_height / old.base_width))
                    height_control.blockSignals(True); height_control.setValue(values["base_height"]); height_control.blockSignals(False)
                elif sender is height_control:
                    values["base_width"] = max(1, round(values["base_height"] * old.base_width / old.base_height))
                    width_control.blockSignals(True); width_control.setValue(values["base_width"]); width_control.blockSignals(False)
            crop_text = self.crop.text().strip()
            crop = tuple(int(part.strip()) for part in crop_text.split(",")) if crop_text else None
            if crop is not None and len(crop) != 4:
                raise ValueError("裁剪需填写四个整数坐标")
            values.update(crop=crop, **{name: control.isChecked() for name, control in self.flags.items()})
            params = replace(self.element.image_parameters, **values)
            self.validate_image_parameters(params)
            _sync_image_slider_ranges(self.parameter_controls, params)
            self.candidate = replace(self.element, image_parameters=params)
            raster = self.generate_image(self.candidate, apply_override=False)
            self.preview.set_pixels(raster.pixels)
            self.note.setText(f"实时预览 {raster.width} × {raster.height} px；候选有效，文档尚未改变。")
            self._valid = True
        except (ValueError, OSError, TypeError) as exc:
            self.note.setText(f"候选无效，草稿保持原参数：{exc}")
            self._valid = False

    def _apply(self):
        self._update_candidate()
        if self._valid:
            self.accept()

    def result_element(self):
        return self.candidate
