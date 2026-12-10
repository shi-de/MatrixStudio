"""Small per-placement animation editor; no generic timeline or hardware claims."""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QSpinBox,
                                QDialogButtonBox, QLabel)


class LayoutAnimationDialog(QDialog):
    EFFECTS = [('静态（不动）', 'static'), ('逐项显现', 'reveal'),
               ('闪烁', 'blink'), ('滑入', 'slide')]

    def __init__(self, animation, parent=None):
        super().__init__(parent)
        self.setWindowTitle('字形 / 图标动效')
        self.setMinimumWidth(340)
        root = QVBoxLayout(self)
        note = QLabel('仅在整屏动画预览及可选动画代码中生效；不改变字模点阵或真实硬件时序。')
        note.setWordWrap(True)
        root.addWidget(note)
        form = QFormLayout()
        self.effect = QComboBox()
        for label, value in self.EFFECTS:
            self.effect.addItem(label, value)
        self.effect.setCurrentIndex(max(0, self.effect.findData(animation.get('type', 'static'))))
        form.addRow('效果', self.effect)
        self.delay = QSpinBox()
        self.delay.setRange(0, 3_600_000)
        self.delay.setSuffix(' ms')
        self.delay.setValue(animation.get('delay_ms', 0))
        form.addRow('开始延迟', self.delay)
        self.duration = QSpinBox()
        self.duration.setRange(1, 65_535)
        self.duration.setSuffix(' ms')
        self.duration.setValue(animation.get('duration_ms', 1000))
        form.addRow('单次时长', self.duration)
        self.repeat = QSpinBox()
        self.repeat.setRange(1, 65_535)
        self.repeat.setValue(animation.get('repeat', 1))
        form.addRow('重复次数', self.repeat)
        self.dx = QSpinBox()
        self.dy = QSpinBox()
        for spin, value in ((self.dx, animation.get('dx', 8)), (self.dy, animation.get('dy', 0))):
            spin.setRange(-512, 512)
            spin.setSuffix(' px')
            spin.setValue(value)
        form.addRow('滑入偏移 X', self.dx)
        form.addRow('滑入偏移 Y', self.dy)
        root.addLayout(form)
        self.effect.currentIndexChanged.connect(self._update_enabled)
        self._update_enabled()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('应用')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _update_enabled(self, *args):
        effect = self.effect.currentData()
        active = effect != 'static'
        for widget in (self.delay, self.duration, self.repeat):
            widget.setEnabled(active)
        self.dx.setEnabled(effect == 'slide')
        self.dy.setEnabled(effect == 'slide')

    def values(self):
        return {'type': self.effect.currentData(), 'delay_ms': self.delay.value(),
                'duration_ms': self.duration.value(), 'repeat': self.repeat.value(),
                'dx': self.dx.value(), 'dy': self.dy.value()}
