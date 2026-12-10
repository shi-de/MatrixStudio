"""Stage 05 fixed-target parameter and pixel drafts; never publishes trial pixels."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QScrollArea, QSlider,
                               QSpinBox, QVBoxLayout, QWidget)

from fontstudio.v3.model import BOUNDS, GLYPH_FIELDS, FontSource, digest, effective_parameters
from fontstudio.v3.advanced import GlyphDraft, TextEdit
from .canvas import PixelCanvas
from .v3_pixel_tools import (PixelEditorCanvas, PixelToolPanel, EditorBody, configure_mode,
                             make_mode, view_controls, transform_panel, icon_button)
from .v3_controls import pixel_slider_bounds


LABELS = {"pixel_size": "字号", "width": "单元宽", "height": "单元高", "baseline": "基线",
          "offset_x": "水平偏移", "offset_y": "垂直偏移", "spacing": "字距",
          "threshold": "黑白阈值", "tolerance": "背景容差", "smoothing": "边缘平滑",
          "weight": "灰度粗细", "stroke": "整像素粗细", "despeckle": "去除杂点"}


def conflict_decisions(parent, conflicts):
    """Collect all choices before any commit; cancel discards no document data."""
    decisions = {}
    for conflict in conflicts:
        char = conflict.character
        box = QMessageBox(parent)
        box.setWindowTitle("手工覆盖 / 逐字设置冲突")
        box.setText(f"{char!r} / U+{ord(char):04X}：" + (
            "字符已移除，确认清理该字设置与手工像素？" if conflict.kind == "removed" else
            f"生成依赖已改变。原尺寸 {conflict.old_size}，新尺寸 {conflict.new_size}。"))
        choices = {}
        if conflict.kind == "removed":
            choices["remove"] = box.addButton("确认清理", QMessageBox.ButtonRole.DestructiveRole)
        else:
            if conflict.can_keep:
                choices["keep"] = box.addButton("保留像素并确认", QMessageBox.ButtonRole.AcceptRole)
            if conflict.can_merge:
                choices["merge"] = box.addButton("保留手工点并重算其他像素", QMessageBox.ButtonRole.AcceptRole)
            choices["regenerate"] = box.addButton("仅此字重新生成", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        decision = next((key for key, button in choices.items() if box.clickedButton() is button), None)
        if decision is None:
            return None
        decisions[char] = decision
    return decisions


class ParameterControl(QWidget):
    changed = Signal(object)

    def __init__(self, field, *, bounds=None):
        super().__init__()
        self.field = field
        self.factor = 20 if field == "smoothing" else 1
        low, high = bounds or ((0, 3) if field == "smoothing" else BOUNDS[field])
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        self.inherit = QCheckBox("继承")
        row.addWidget(self.inherit)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(low * self.factor), int(high * self.factor))
        row.addWidget(self.slider, 1)
        self.spin = QDoubleSpinBox() if field == "smoothing" else QSpinBox()
        self.spin.setRange(low, high)
        self.spin.setKeyboardTracking(False)
        if field == "smoothing":
            self.spin.setDecimals(2)
            self.spin.setSingleStep(0.05)
        self.spin.setMinimumWidth(88)
        row.addWidget(self.spin)
        title = LABELS.get(field, "背景灰度")
        self.spin.setAccessibleName(title)
        self.slider.setAccessibleName(f"{title}滑块")
        self.spin.valueChanged.connect(self._number)
        self.slider.valueChanged.connect(self._slide)
        self.inherit.toggled.connect(lambda _: self.changed.emit(None))

    def _number(self, value):
        self.slider.blockSignals(True)
        scaled = round(value * self.factor)
        if scaled < self.slider.minimum() or scaled > self.slider.maximum():
            self.slider.setRange(min(self.slider.minimum(), scaled), max(self.slider.maximum(), scaled))
        self.slider.setValue(scaled)
        self.slider.blockSignals(False)
        self.changed.emit(value)

    def _slide(self, value):
        self.spin.setValue(value / self.factor if self.factor != 1 else value)

    def load(self, value, per_glyph, inherited):
        for control in (self.spin, self.slider, self.inherit):
            control.blockSignals(True)
        self.spin.setValue(value)
        self.slider.setValue(round(value * self.factor))
        self.inherit.setChecked(inherited)
        self.inherit.setVisible(per_glyph and self.field in GLYPH_FIELDS)
        enabled = not per_glyph or (self.field in GLYPH_FIELDS and not inherited)
        self.spin.setEnabled(enabled)
        self.slider.setEnabled(enabled)
        for control in (self.spin, self.slider, self.inherit):
            control.blockSignals(False)


DraftCanvas = PixelEditorCanvas


class AdvancedEditor(QWidget):
    """Fixed-target parameter and pixel drafts committed as one document command."""
    committed = Signal()

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.edit = None
        self.pixel_draft = None
        self._loading = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(90)  # Coalesced trial only; formal generation always rechecks source.
        self.timer.timeout.connect(self.trial)
        layout = QVBoxLayout(self)
        self.scope_note = QLabel("选择文本元素后点击“专业效果 / 字形编辑”。")
        self.scope_note.setWordWrap(True)
        layout.addWidget(self.scope_note)
        selectors = QHBoxLayout()
        self.character = QComboBox()
        self.character.currentIndexChanged.connect(self._character_changed)
        selectors.addWidget(self.character)
        self.scope = QComboBox()
        self.scope.addItems(["当前字 · 逐字段继承", "元素默认参数"])
        self.scope.currentIndexChanged.connect(self.load_controls)
        selectors.addWidget(self.scope)
        self.restore = QPushButton("当前字恢复全部继承")
        self.restore.clicked.connect(self.restore_inheritance)
        selectors.addWidget(self.restore)
        layout.addLayout(selectors)
        params = QWidget()
        form = QFormLayout(params)
        self.controls = {}
        for field, title in LABELS.items():
            control = ParameterControl(field)
            control.changed.connect(lambda value, key=field: self.parameter_changed(key, value))
            self.controls[field] = control
            form.addRow(title, control)
        self.proportional = QCheckBox("比例字宽（元素默认）")
        self.proportional.toggled.connect(self._proportional_changed)
        form.addRow(self.proportional)
        self.font_button = QPushButton("更换 / 明确接受外链字体…")
        self.font_button.clicked.connect(self.choose_font)
        self.font_index = QSpinBox()
        self.font_index.setRange(0, 65535)
        self.font_index.setKeyboardTracking(False)
        self.font_index.valueChanged.connect(self._font_index_changed)
        form.addRow(self.font_button)
        form.addRow("字体集合索引", self.font_index)
        self.reset_effects = QPushButton("重置元素默认效果")
        self.reset_effects.clicked.connect(self.reset_default_effects)
        form.addRow(self.reset_effects)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.original = PixelCanvas(editable=False)
        self.original.setMinimumSize(100, 100)
        self.canvas = DraftCanvas()
        self.canvas.setMinimumSize(150, 150)
        self.canvas.edited.connect(self.pixels_changed)
        self.canvas.guard = self._validate_pixels
        self.canvas.positioned.connect(self.position_glyph)
        self.canvas.history.connect(self.pixel_history)
        self.mode = make_mode()
        self.mode.setParent(self)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.tool_panel = PixelToolPanel(self.mode, position=True)
        tools = QWidget()
        tools_box = QVBoxLayout(tools)
        tools_box.addWidget(self.tool_panel)
        tools_box.addWidget(QLabel("选区 / 整图操作"))
        transforms, self.transforms = transform_panel(self.transform)
        tools_box.addWidget(transforms)
        history = QHBoxLayout()
        self.undo = icon_button("撤销", "undo", lambda: self.pixel_history(False))
        self.redo = icon_button("重做", "redo", lambda: self.pixel_history(True))
        history.addWidget(self.undo)
        history.addWidget(self.redo)
        tools_box.addLayout(history)
        tools_box.addStretch()
        self.editor_body = EditorBody(params, tools)
        from .v3_pixel_tools import paint_selector
        self.paint_selector = paint_selector(self.canvas, self.mode)
        self.editor_body.preview_layout.addWidget(self.paint_selector)
        self.parameter_scroll = self.editor_body.parameter_scroll
        layout.addWidget(self.editor_body, 1)
        view_row, self.zoom, self.grid, self.baseline = view_controls(self.canvas, self.original, baseline=True)
        self.editor_body.preview_layout.addLayout(view_row)
        views = QHBoxLayout()
        for title, view in (("原始栅格（效果前）", self.original), ("处理后 / 像素草稿", self.canvas)):
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            column.addWidget(view, 1)
            views.addLayout(column, 1)
        self.editor_body.preview_layout.addLayout(views, 1)
        self.pixel_position = QLabel("像素坐标 — · 右键临时擦除 · Esc 取消笔画")
        self.canvas.hovered.connect(lambda x, y: self.pixel_position.setText(f"像素坐标 {x}, {y} · 右键临时擦除 · Esc 取消笔画"))
        self.editor_body.preview_layout.addWidget(self.pixel_position)
        actions = QHBoxLayout()
        self.regenerate = QPushButton("重新生成预览")
        self.regenerate.clicked.connect(self.regenerate_formal)
        self.apply_button = QPushButton("应用修改")
        self.apply_button.setObjectName("primary")
        self.apply_button.clicked.connect(self.apply)
        self.cancel_button = QPushButton("取消草稿")
        self.cancel_button.clicked.connect(self.cancel)
        actions.addWidget(self.regenerate)
        self.edit_candidate_pixels = QPushButton("编辑当前参数点阵")
        self.edit_candidate_pixels.clicked.connect(self.begin_candidate_pixels)
        actions.addWidget(self.edit_candidate_pixels)
        actions.addStretch()
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.apply_button)
        layout.addLayout(actions)
        self.note = QLabel("尚无目标；试算不能用于像素编辑、复制或导出。若出现 U+0067 等字形裁切诊断，请降低基线、增加单元高度或调整偏移后重新试算；不会静默裁切修复。")
        self.note.setToolTip("基线控制字形相对单元的垂直位置；增大单元高度或降低基线可为下伸笔画留出空间。诊断反映当前字体和参数的真实裁切。")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.cancel()

    @property
    def active(self):
        return self.edit is not None

    @property
    def changed(self):
        return bool(self.edit and (self.edit.candidate != self.edit.original or
                                  self.pending_pixels))

    @property
    def pending_pixels(self):
        return bool(self.pixel_draft and (self.pixel_draft.changed or
                    self.canvas._drawing and self.canvas.pixels != self.canvas._before))

    def _finish_native_stroke(self):
        if self.canvas._drawing:
            if self.pixel_draft is None:
                raise ValueError("no formal pixel draft")
            self.pixel_draft.set_pixels(self.canvas.pixels)
            self._pixel_edited = True
            self.canvas._drawing = False
            self.canvas._last_point = None

    def open(self, element_id, character=None):
        self.cancel()
        self.edit = TextEdit(self.session, element_id)
        self._parameter_values = [deepcopy(self.edit.candidate)]
        self._parameter_cursor = 0
        self._pixel_edited = False
        self.character.blockSignals(True)
        self.character.clear()
        for char in dict.fromkeys(self.edit.candidate.text.replace("\r\n", "\n").replace("\n", "")):
            self.character.addItem(f"{char!r} · U+{ord(char):04X} · ×{self.edit.candidate.text.count(char)}", char)
        if character is not None:
            self.character.setCurrentIndex(max(0, self.character.findData(character)))
        self.character.blockSignals(False)
        self.scope_note.setText(f"固定目标：{self.edit.candidate.name} · 影响 {self.session.reference_count(element_id)} 次放置；同字全部位置共享")
        self.load_controls()
        self.regenerate_formal()

    def _disable_pixels(self):
        self.canvas.cancel_stroke()
        self.canvas.allowed = False
        for button in self.transforms.values():
            button.setEnabled(False)
        self.undo.setEnabled(self.edit is not None)
        self.redo.setEnabled(self.edit is not None)

    def load_controls(self):
        if self.edit is None or not self.character.currentData():
            return
        self._loading = True
        char = self.character.currentData()
        per_glyph = self.scope.currentIndex() == 0
        params = effective_parameters(self.edit.candidate, char) if per_glyph else self.edit.candidate.text_parameters
        patch = self.edit.candidate.glyph_settings.get(char, {})
        size = params
        for field, control in self.controls.items():
            value = getattr(params, field)
            low, high = pixel_slider_bounds(field, size.width, size.height, size.pixel_size,
                                            value, (0, 3) if field == 'smoothing' else BOUNDS[field])
            control.slider.blockSignals(True)
            control.slider.setRange(round(low * control.factor), round(high * control.factor))
            control.slider.blockSignals(False)
            control.load(value, per_glyph, field not in patch)
        self.proportional.setChecked(self.edit.candidate.text_parameters.proportional)
        self.proportional.setEnabled(not per_glyph)
        self.font_index.setValue(self.edit.candidate.source.font_index)
        self._loading = False

    def parameter_changed(self, field, value):
        if self._loading or self.edit is None:
            return
        if self.canvas._drawing:
            self.load_controls()
            self.note.setText("请先完成当前笔画，再调节参数；笔画保持原样。")
            return
        control = self.controls[field]
        char = self.character.currentData()
        if self.scope.currentIndex() == 0:
            patch = self.edit.candidate.glyph_settings.setdefault(char, {})
            if control.inherit.isChecked():
                patch.pop(field, None)
            elif field in GLYPH_FIELDS:
                patch[field] = control.spin.value()
            if not patch:
                self.edit.candidate.glyph_settings.pop(char, None)
        else:
            self.edit.candidate.text_parameters = replace(self.edit.candidate.text_parameters, **{field: control.spin.value()})
        self.load_controls()
        self.schedule_trial()

    def restore_inheritance(self):
        if self.edit and not self.pending_pixels:
            self.edit.candidate.glyph_settings.pop(self.character.currentData(), None)
            self.load_controls()
            self.schedule_trial()

    def _proportional_changed(self, value):
        if self._loading or self.edit is None:
            return
        if self.pending_pixels:
            self.load_controls()
            return
        self.edit.candidate.text_parameters = replace(self.edit.candidate.text_parameters, proportional=value)
        self.schedule_trial()

    def _font_index_changed(self, value):
        if self._loading or self.edit is None:
            return
        if self.pending_pixels:
            self.load_controls()
            return
        self.edit.candidate.source = replace(self.edit.candidate.source, font_index=value)
        self.schedule_trial()

    def choose_font(self):
        if self.edit is None or self.pending_pixels:
            return
        file, _ = QFileDialog.getOpenFileName(self, "明确接受字体（应用前检查覆盖）", "", "字体 (*.ttf *.otf *.ttc)")
        if file:
            try:
                self.edit.candidate.source = FontSource(file, digest(Path(file).read_bytes()), self.font_index.value())
                self.schedule_trial()
            except OSError as exc:
                self.note.setText(str(exc))

    def schedule_trial(self, record=True):
        if self.pixel_draft is not None and self.pending_pixels:
            previous = deepcopy(self.pixel_draft._candidate)
            try:
                self._finish_native_stroke()
                self.pixel_draft.rebase(self.edit.candidate)
                self.canvas.set_pixels([list(row) for row in self.pixel_draft.pixels], self.pixel_draft.baseline)
                self.canvas.allowed = True
                self.note.setText("参数与点阵草稿已合成；手工点保留，其他像素重新生成。应用前文档保持不变。")
            except (ValueError, OSError) as exc:
                self.edit.candidate = previous
                self.load_controls()
                self.note.setText(f"参数未改变，手工像素保留：{exc}")
            return
        if record and self.edit and self.edit.candidate != self._parameter_values[self._parameter_cursor]:
            self._parameter_values = self._parameter_values[:self._parameter_cursor + 1] + [deepcopy(self.edit.candidate)]
            self._parameter_cursor += 1
        self._pixel_edited = False
        self.pixel_draft = None
        self._disable_pixels()
        self.note.setText("待更新 · 仅试算；禁止像素编辑、结果复制或导出。")
        if not self.timer.isActive():
            self.timer.start()

    def begin_candidate_pixels(self):
        if self.edit is None or self.pending_pixels:
            return
        self.timer.stop()
        try:
            self.edit.preview()  # Recheck real source and all glyph parameters.
            char = self.character.currentData()
            old = self.edit.original.glyph_overrides.get(char)
            if old is not None and old.base_pixels is None and self.edit.candidate != self.edit.original:
                self.note.setText("旧覆盖没有基准；先应用参数并明确处理覆盖冲突，再编辑像素。")
                return
            self.pixel_draft = GlyphDraft(self.session, self.edit.original.id, char, self.edit.candidate)
            self.pixel_draft.rebase(self.edit.candidate)
            self.canvas.set_pixels([list(row) for row in self.pixel_draft.pixels], self.pixel_draft.baseline)
            self.canvas.allowed = True
            for button in (*self.transforms.values(), self.undo, self.redo):
                button.setEnabled(True)
            self.note.setText("当前参数点阵 · 可选择画笔或橡皮；参数与像素一起应用，文档尚未改变。")
        except (ValueError, OSError, KeyError) as exc:
            self.note.setText(f"点阵不可编辑，草稿保留：{exc}")

    def trial(self):
        if self.edit is None:
            return
        self._disable_pixels()
        try:
            result = self.edit.preview()
            glyph = result.glyphs[self.character.currentData()]
            self.original.set_pixels([list(row) for row in glyph.raw_pixels], glyph.baseline)
            override = self.edit.original.glyph_overrides.get(self.character.currentData())
            if override is not None and override.base_pixels is not None and (override.width, override.height) == (glyph.width, glyph.height):
                from fontstudio.v3.model import rebase_override
                self.canvas.set_pixels([list(row) for row in rebase_override(glyph.pixels, override)], glyph.baseline)
            else:
                self.canvas.set_pixels([list(row) for row in glyph.pixels], glyph.baseline)
            self.note.setText(f"试算 · {glyph.width} × {glyph.height} · advance {glyph.advance}；应用前不是正式结果，改点/复制/导出禁用。")
            self._mode_changed()
        except (ValueError, OSError, KeyError) as exc:
            self.note.setText(f"试算失败 / 待更新：{exc}")

    def regenerate_formal(self):
        if self.edit is None:
            return
        if self.pending_pixels:
            self.note.setText("请先应用或取消点阵草稿；重新生成不会丢弃未应用笔画。")
            return
        if self.edit.candidate != self.edit.original:
            self.trial()
            return
        self.timer.stop()
        self._disable_pixels()
        try:
            char = self.character.currentData()
            self.pixel_draft = GlyphDraft(self.session, self.edit.original.id, char)
            glyph = self.pixel_draft
            self.original.set_pixels([list(row) for row in glyph.raw_pixels], glyph.baseline)
            self.canvas.set_pixels([list(row) for row in glyph.pixels], glyph.baseline)
            self.note.setText(f"正式字形 · {glyph.width} × {glyph.height} · advance {glyph.advance}；左键画点 / 右键擦除，Esc 取消笔画。")
            for button in (*self.transforms.values(), self.undo, self.redo):
                button.setEnabled(True)
            self.canvas.allowed = True
            self._mode_changed()
        except (ValueError, OSError, KeyError) as exc:
            self.pixel_draft = None
            self.note.setText(f"待更新 / 不可编辑：{exc}")

    def _character_changed(self):
        if self.edit is None:
            return
        # Never redirect a changed pixel draft to a newly selected character.
        if self.pending_pixels:
            previous = self.character.findData(self.pixel_draft.character)
            self.character.blockSignals(True)
            self.character.setCurrentIndex(previous)
            self.character.blockSignals(False)
            self.note.setText("请先应用或取消当前字的点阵草稿，再换字。")
            return
        self.load_controls()
        if self.edit.candidate == self.edit.original:
            self.regenerate_formal()
        else:
            self.schedule_trial()

    def _mode_changed(self):
        mode = self.mode.currentIndex()
        configure_mode(self.canvas, self.mode)
        # Positioning modifies parameter draft, and is allowed during trial too.
        self.canvas.allowed = bool(self.edit and (mode == 3 or self.pixel_draft is not None))

    def position_glyph(self, dx, dy):
        if not self.edit or self.pending_pixels:
            return
        char = self.character.currentData()
        params = effective_parameters(self.edit.candidate, char)
        patch = self.edit.candidate.glyph_settings.setdefault(char, {})
        for field, delta in (("offset_x", dx), ("offset_y", dy)):
            patch[field] = max(-32768, min(32767, getattr(params, field) + delta))
        self.load_controls()
        self.schedule_trial()

    def pixels_changed(self, pixels):
        if self.pixel_draft is None:
            return
        try:
            self.pixel_draft.set_pixels(pixels)
            self._pixel_edited = True
            self.note.setText("点阵草稿 · 尚未应用；同一字的全部重复位置将共享本次修改。")
        except (ValueError, OSError) as exc:
            self._disable_pixels()
            self.note.setText(str(exc))

    def _validate_pixels(self):
        if self.canvas.position_mode:
            return self.edit is not None
        try:
            if self.pixel_draft is None:
                return False
            self.pixel_draft.validate_current()
            return True
        except (ValueError, OSError) as exc:
            self._disable_pixels()
            self.note.setText(f"待更新 / 不可编辑：{exc}")
            return False

    def reset_default_effects(self):
        if self.edit is None or self.pending_pixels:
            return
        self.edit.candidate.text_parameters = replace(self.edit.candidate.text_parameters,
            threshold=128, tolerance=0, smoothing=0, weight=0, stroke=0, despeckle=0)
        self.load_controls()
        self.schedule_trial()

    def transform(self, operation):
        if self.pixel_draft is not None and self.canvas.allowed and self._validate_pixels():
            self._finish_native_stroke()
            self.canvas.transform(operation)

    def pixel_history(self, redo=False):
        if self.canvas._drawing:
            self.canvas.cancel_stroke()  # The unfinished stroke is the first undo step.
            return
        if self.pixel_draft is None or not self._pixel_edited and len(self._parameter_values) > 1:
            if self.edit:
                cursor = self._parameter_cursor + (1 if redo else -1)
                if 0 <= cursor < len(self._parameter_values):
                    self._parameter_cursor = cursor
                    self.edit.candidate = deepcopy(self._parameter_values[cursor])
                    self.load_controls()
                    if self.edit.candidate == self.edit.original:
                        self.regenerate_formal()
                    else:
                        self.schedule_trial(record=False)
            return
        if not self.canvas.allowed:
            return
        self.canvas.cancel_stroke()
        try:
            self.pixel_draft.redo() if redo else self.pixel_draft.undo()
            self.canvas.set_pixels([list(row) for row in self.pixel_draft.pixels], self.canvas.baseline)
        except (ValueError, OSError) as exc:
            self._disable_pixels()
            self.note.setText(str(exc))

    def _view_changed(self):
        for canvas in (self.canvas, self.original):
            canvas.fit_to_view = self.zoom.currentData() is None
            canvas.zoom = self.zoom.currentData() or 1
            canvas.grid = self.grid.isChecked()
            canvas.show_baseline = self.baseline.isChecked()
            canvas.update()

    def apply(self):
        if self.edit is None:
            return True
        self.timer.stop()
        try:
            self._finish_native_stroke()
            target = self.edit.original.id
            char = self.character.currentData()
            if self.pixel_draft and self.pixel_draft.changed and self.edit.candidate == self.edit.original:
                self.pixel_draft.apply()
            else:
                decisions = conflict_decisions(self, self.edit.conflicts())
                if decisions is None:
                    return False
                layer = ((char, self.pixel_draft.layer()) if self.pixel_draft and self.pixel_draft.changed else None)
                self.edit.apply(decisions, pixel_layer=layer)
            self.open(target, char)
            self.committed.emit()
            return True
        except (ValueError, OSError, KeyError) as exc:
            self._disable_pixels()
            self.note.setText(f"应用失败，保留草稿与原数据：{exc}")
            return False

    def resolve(self):
        if not self.active:
            return True
        if not self.changed:
            self.cancel()
            return True
        box = QMessageBox(self)
        box.setWindowTitle("高级草稿尚未应用")
        box.setText("应用共享修改、放弃草稿，或继续编辑？")
        apply = box.addButton("应用", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("放弃", QMessageBox.ButtonRole.DestructiveRole)
        keep = box.addButton("继续编辑", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is apply:
            if not self.apply():
                return False
            self.cancel()
            return True
        if box.clickedButton() is discard:
            self.cancel()
            return True
        return False

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Undo):
            self.pixel_history(False)
            event.accept()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.pixel_history(True)
            event.accept()
        else:
            super().keyPressEvent(event)

    def cancel(self):
        self.timer.stop()
        self._disable_pixels()
        if self.edit is not None:
            self.edit.cancel()
        if self.pixel_draft is not None:
            self.pixel_draft.cancel()
        self.edit = None
        self.undo.setEnabled(False)
        self.redo.setEnabled(False)
        self.pixel_draft = None
        self.original.set_pixels([])
        self.canvas.set_pixels([])
        self.original.empty_message = self.canvas.empty_message = "无高级草稿"
        self.note.setText("草稿已取消；已提交的参数与手工层保持不变。")

    def closeEvent(self, event):
        self.timer.stop()
        super().closeEvent(event)
