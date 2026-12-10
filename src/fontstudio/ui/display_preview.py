"""Dialog for software-only OLED refresh preview."""

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QListWidget, QSpinBox, QVBoxLayout,
)

from fontstudio.core.display_preview import (
    normalize_oled_config, oled_refresh_steps,
)


class OledRefreshDialog(QDialog):
    def __init__(self, pixels, values=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('OLED 刷新过程预览')
        self.resize(560, 480)
        self.pixels = pixels
        self.config_values = dict(values or {})
        root = QVBoxLayout(self)
        description = QLabel('最终画面预览与刷新过程预览分开；以下仅为软件渲染步骤，不模拟 MCU、总线时序或实屏效果。')
        description.setWordWrap(True)
        root.addWidget(description)
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem('全缓冲提交', 'full')
        self.mode.addItem('分页逐页绘制 / 提交', 'page')
        self.api = QComboBox()
        self.api.addItem('u8g2 API', 'u8g2')
        self.api.addItem('U8x8 API', 'u8x8')
        self.controller = QComboBox()
        self.controller.addItem('未指定控制器', '')
        self.controller.addItem('SSD1306（源码依据）', 'ssd1306')
        self.area_toggle = QCheckBox('启用 tile 区域更新示意')
        self.tile = []
        for label in ('tile X', 'tile Y', 'tile 宽', 'tile 高'):
            spin = QSpinBox()
            spin.setRange(0, 255)
            spin.setAccessibleName(label)
            if label in ('tile 宽', 'tile 高'):
                spin.setValue(1)
            self.tile.append(spin)
        form.addRow('缓冲模式', self.mode)
        form.addRow('API', self.api)
        form.addRow('控制器', self.controller)
        form.addRow(self.area_toggle)
        tile_row = QHBoxLayout()
        for spin in self.tile:
            tile_row.addWidget(spin)
        form.addRow('U8x8 区域（8×8 tile）', tile_row)
        root.addLayout(form)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)
        self.steps = QListWidget()
        root.addWidget(self.steps, 1)
        self.step_info = QLabel()
        root.addWidget(self.step_info)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        root.addWidget(self.button_box)
        self._load_values()
        for widget in (self.mode, self.api, self.controller):
            widget.currentIndexChanged.connect(self.refresh)
        for widget in self.tile:
            widget.valueChanged.connect(self.refresh)
        self.area_toggle.toggled.connect(self.refresh)
        self.refresh()

    def _load_values(self):
        config = normalize_oled_config(self.config_values)
        self.mode.setCurrentIndex(self.mode.findData(config.buffer_mode))
        self.api.setCurrentIndex(self.api.findData(config.api))
        self.controller.setCurrentIndex(self.controller.findData(config.controller))
        self.area_toggle.setChecked(config.tile_area is not None)
        if config.tile_area is not None:
            for spin, value in zip(self.tile, config.tile_area):
                spin.setValue(value)

    def _area_allowed(self):
        return (self.mode.currentData() == 'full' and self.api.currentData() == 'u8x8'
                and self.controller.currentData() == 'ssd1306')

    def config(self):
        area = tuple(spin.value() for spin in self.tile) if self._area_allowed() and self.area_toggle.isChecked() else None
        return {'buffer_mode': self.mode.currentData(), 'api': self.api.currentData(),
                'controller': self.controller.currentData(), 'tile_area': area}

    def accept(self):
        self.refresh()
        if self.button_box.button(QDialogButtonBox.StandardButton.Ok).isEnabled():
            super().accept()

    def refresh(self):
        area_allowed = self._area_allowed()
        self.area_toggle.setEnabled(area_allowed)
        for spin in self.tile:
            spin.setEnabled(area_allowed and self.area_toggle.isChecked())
        try:
            steps = oled_refresh_steps(self.pixels, self.config())
            self.steps.clear()
            for index, step in enumerate(steps, 1):
                region = step.get('region', step.get('tile_area', ''))
                self.steps.addItem(f'{index}. {step["kind"]} · {region}')
            self.notice.setText('U8x8 区域更新使用 8×8 tile 坐标，忽略旋转，不发送 e-paper refresh。' if steps and steps[0]['kind'] == 'draw_tile_area' else '步骤只表示软件绘制和提交边界；实际控制器命令需由目标驱动验证。')
            self.step_info.setText(f'{len(steps)} 个抽象步骤 · 最终像素来自当前屏幕画面')
            self.button_box.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        except ValueError as error:
            self.steps.clear()
            self.notice.setText(str(error))
            self.step_info.clear()
            self.button_box.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
