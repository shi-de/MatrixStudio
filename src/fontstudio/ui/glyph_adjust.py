"""Transactional per-character adjustment with throttled live raster feedback."""
from copy import deepcopy
from time import perf_counter
from dataclasses import replace
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
                               QSpinBox, QDoubleSpinBox, QPushButton, QScrollArea, QWidget, QSlider)
from fontstudio.core.engine import build_project
from fontstudio.core.font_preview import FontPreview
from .canvas import PixelCanvas
from .glyph_preview import GlyphPositionCanvas, ScanControls

FIELDS = [
    ('字号（像素）', 'pixel_size', 1, 4096),
    ('基线位置', 'baseline', -32768, 32767),
    ('水平偏移', 'offset_x', -32768, 32767),
    ('垂直偏移', 'offset_y', -32768, 32767),
    ('字符间距', 'spacing', -32768, 32767),
    ('黑白阈值', 'threshold', 0, 255),
    ('背景容差', 'tolerance', 0, 255),
    ('边缘平滑（像素）', 'smoothing', 0, 3),
    ('边缘粗细微调', 'weight', -100, 100),
    ('去除杂点（面积）', 'despeckle', 0, 16),
    ('整像素粗细（慎用）', 'stroke', -2, 2),
]


class GlyphAdjustDialog(QDialog):
    def __init__(self, project, resource_index, glyph, parent=None):
        super().__init__(parent)
        self.project = deepcopy(project)
        self.resource_index = resource_index
        self.resource = self.project.resources[resource_index]
        self.key, self.values, self.valid = glyph.key, None, False
        self.render_count = 0
        self.last_render_ms = 0
        self._drag_values = (0, 0)
        try:
            self.renderer = FontPreview(self.resource)
            self.renderer_error = ''
        except Exception as exc:
            self.renderer, self.renderer_error = None, str(exc)
        self.setWindowTitle(f'仅调节当前字：{"空格" if self.key == " " else self.key}')
        self.resize(780, 740)
        self.setMinimumSize(590, 540)
        layout = QVBoxLayout(self)
        label = QLabel('拖动滑块实时预览；在右侧点阵内拖动可移动字形。只影响当前字，其他字不变。')
        label.setWordWrap(True)
        layout.addWidget(label)
        row = QHBoxLayout()
        self.before, self.after = PixelCanvas(editable=False), GlyphPositionCanvas()
        for title, canvas in [('当前输出', self.before), ('调整后 · 可拖动定位', self.after)]:
            column = QVBoxLayout()
            column.addWidget(QLabel(title))
            canvas.setMinimumSize(160, 135)
            column.addWidget(canvas)
            row.addLayout(column)
        self.before.set_pixels(glyph.pixels)
        layout.addLayout(row, 1)
        self.scan = ScanControls(self.after, lambda: self.project.layout, self)
        layout.addWidget(self.scan)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.refresh_preview)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        form = QFormLayout(inner)
        self.fields, self.sliders = {}, {}
        current = self.resource.glyph_settings.get(self.key, {})
        for title, key, low, high in FIELDS:
            spin = QDoubleSpinBox() if key == 'smoothing' else QSpinBox()
            spin.setRange(low, high)
            spin.setMaximumWidth(128)
            if key == 'smoothing':
                spin.setDecimals(2)
                spin.setSingleStep(0.05)
            spin.setValue(current.get(key, getattr(self.resource, key)))
            self.fields[key] = spin
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setToolTip('拖动连续预览；右侧可精确输入完整范围。')
            self.sliders[key] = slider
            controls = QHBoxLayout()
            controls.addWidget(slider, 1)
            controls.addWidget(spin)
            form.addRow(title, controls)
            spin.valueChanged.connect(lambda value, k=key: self.field_changed(k))
            slider.valueChanged.connect(lambda value, k=key: self.fields[k].setValue(value/20 if k == 'smoothing' else value))
            self.sync_slider(key)
        self.after.offsetStarted.connect(self.begin_offset_drag)
        self.after.offsetDragged.connect(self.drag_offset)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 2)
        self.message = QLabel('')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        hint = QLabel('单色点阵的小步调节可能不立即改变像素。先调整字号/偏移保证完整；整像素粗细用于兼容，小字慎用。')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        inherit = QPushButton('恢复继承资源参数')
        inherit.clicked.connect(self.reset_to_resource)
        row.addWidget(inherit)
        row.addStretch()
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.apply_button = QPushButton('应用到这个字')
        self.apply_button.setObjectName('primary')
        self.apply_button.clicked.connect(self.accept)
        row.addWidget(self.apply_button)
        layout.addLayout(row)
        self.refresh_preview()

    def sync_slider(self, key):
        slider, spin = self.sliders[key], self.fields[key]
        value = spin.value()
        if key == 'smoothing': low, high, value = 0, 60, round(value*20)
        elif key == 'pixel_size': low, high = 1, max(64, int(value), self.resource.height*2)
        elif key in ('offset_x', 'offset_y', 'spacing', 'baseline'):
            reach = max(32, self.resource.width, self.resource.height)
            low, high = min(-reach, int(value)), max(reach*2, int(value))
        else: low, high = spin.minimum(), spin.maximum()
        slider.blockSignals(True)
        slider.setRange(int(low), int(high))
        slider.setValue(int(value))
        slider.blockSignals(False)

    def field_changed(self, key):
        self.sync_slider(key)
        self.scan.reset()
        # A throttle: a stream of changes never pushes the first deadline back.
        if not self.timer.isActive():
            self.timer.start()

    def begin_offset_drag(self):
        self.scan.reset()
        self._drag_values = self.fields['offset_x'].value(), self.fields['offset_y'].value()

    def drag_offset(self, dx, dy):
        for key, value in zip(('offset_x', 'offset_y'), (self._drag_values[0]+dx, self._drag_values[1]+dy)):
            self.fields[key].setValue(value)

    def setting_values(self):
        return {key: widget.value() for key, widget in self.fields.items()
                if widget.value() != getattr(self.resource, key)}

    def reset_to_resource(self):
        for key, widget in self.fields.items():
            widget.blockSignals(True)
            widget.setValue(getattr(self.resource, key))
            widget.blockSignals(False)
            self.sync_slider(key)
        self.refresh_preview()

    def trial_project(self):
        settings = self.setting_values()
        resource = replace(self.resource, text=self.key, extra_text='', overrides={},
                           glyph_settings={self.key: settings} if settings else {})
        return replace(self.project, resources=[resource])

    def refresh_preview(self):
        self.timer.stop()
        self.scan.reset()
        start = perf_counter()
        project = self.trial_project()
        result = self.renderer.render(project.resources[0], self.key, project.encoding) if self.renderer else None
        self.valid = bool(result and not result.errors and result.resources and result.resources[0].glyphs)
        self.apply_button.setEnabled(self.valid)
        self.render_count += 1
        self.last_render_ms = (perf_counter()-start)*1000
        if self.valid:
            glyph = result.resources[0].glyphs[0]
            self.after.set_pixels(glyph.pixels, glyph.baseline)
            from .language import diagnostic
            text = '\n'.join(diagnostic(issue) for issue in result.issues) or '预览通过'
            self.message.setText(f'{text} · 单字刷新 {self.last_render_ms:.1f} ms')
        else:
            self.message.setText(self.renderer_error or '无法生成预览，请检查源字体和参数。')

    def accept(self):
        self.refresh_preview()
        if self.valid:
            result = build_project(self.trial_project())
            if result.errors:
                from .language import diagnostic
                self.message.setText('\n'.join(diagnostic(issue) for issue in result.errors))
                self.valid = False
                self.apply_button.setEnabled(False)
                return
            self.values = self.setting_values()
            super().accept()

    def done(self, result):
        self.timer.stop()
        self.scan.reset()
        super().done(result)
