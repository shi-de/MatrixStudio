"""Deterministic Qt animation preview over formal v3 snapshot parts."""
from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from fontstudio.v3.animation import Animation, RefreshConfig, frame_pixels, refresh_steps
from fontstudio.v3.output import render_snapshot, validate_snapshot

class AnimationPreview(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.snapshot = None
        self.events = ()
        self.time_ms = 0
        self.frame = ()
        self.display_frame = ()
        self.refresh_region = None
        self._refresh_target = ()
        self._refresh_queue = []
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(45)  # Deliberate visual pacing, not an OLED bus timing model.
        self.refresh_timer.timeout.connect(self._advance_refresh)
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.tick)
        self._refresh_preview_config = None
        self._loaded_target = None
        self._loaded_animation = None
        self._loaded_refresh = None
        root = QVBoxLayout(self)
        root.addWidget(QLabel('OLED 软件模拟：动画帧与整屏 / 分页 / tile 刷新可视化；不代表 MCU、驱动或总线时序。'))
        self.target = QLabel('未选中画布实例')
        root.addWidget(self.target)
        form = QFormLayout()
        root.addLayout(form)
        self.effect = QComboBox()
        for title, kind in (('静态', 'static'), ('渐显', 'reveal'), ('闪烁', 'blink'), ('滑入', 'slide')):
            self.effect.addItem(title, kind)
        form.addRow('实例动画', self.effect)
        self.delay = QLineEdit('0')
        self.delay.setPlaceholderText('0..4294967295')
        form.addRow('延迟 (ms)', self.delay)
        self.duration = self._number(1, 65535, 1000)
        self.repeat = self._number(1, 65535, 1)
        self.dx = self._number(-32768, 32767, 0)
        self.dy = self._number(-32768, 32767, 0)
        for title, control in (('时长 (ms)', self.duration), ('循环次数', self.repeat),
                               ('水平位移', self.dx), ('垂直位移', self.dy)):
            form.addRow(title, control)
        self.apply_effect = QPushButton('应用实例动画')
        self.apply_effect.setObjectName('primary')
        self.apply_effect.clicked.connect(self.apply_animation)
        root.addWidget(self.apply_effect)
        self.buffer_mode = QComboBox()
        self.buffer_mode.addItem('整屏', 'full')
        self.buffer_mode.addItem('分页', 'page')
        self.api = QComboBox()
        self.api.addItem('u8g2', 'u8g2')
        self.api.addItem('u8x8', 'u8x8')
        self.controller = QComboBox()
        self.controller.addItem('未指定', '')
        self.controller.addItem('SSD1306', 'ssd1306')
        form.addRow('缓冲方式', self.buffer_mode)
        form.addRow('接口', self.api)
        form.addRow('控制器', self.controller)
        self.use_tiles = QCheckBox('仅绘制指定 tile 区域')
        form.addRow(self.use_tiles)
        tile_row = QGridLayout()
        self.tile_fields = [self._number(0 if index < 2 else 1, 2048, 0 if index < 2 else 1)
                            for index in range(4)]
        for index, (label, control) in enumerate(zip(('X', 'Y', '宽', '高'), self.tile_fields)):
            tile_row.addWidget(QLabel(label), index // 2, (index % 2) * 2)
            tile_row.addWidget(control, index // 2, (index % 2) * 2 + 1)
        form.addRow('Tile (8×8)', tile_row)
        self.preview_refresh = QPushButton('预览刷新设置（软件模拟）')
        self.preview_refresh.clicked.connect(self.preview_refresh_config)
        root.addWidget(self.preview_refresh)
        self.apply_refresh = QPushButton('应用软件刷新设置到工程')
        self.apply_refresh.setObjectName('primary')
        self.apply_refresh.clicked.connect(self.apply_refresh_config)
        root.addWidget(self.apply_refresh)
        self.canvas = _Canvas(self)
        self.canvas.setMinimumHeight(240)
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        root.insertWidget(2, self.canvas)
        self.timeline = QSlider(Qt.Orientation.Horizontal)
        self.timeline.setRange(0, 10000)
        self.timeline.valueChanged.connect(self.seek)
        root.insertWidget(3, self.timeline)
        time_row = QHBoxLayout()
        self.time_input = QLineEdit('0')
        self.time_input.setPlaceholderText('毫秒 0..4294967295')
        self.jump = QPushButton('跳转时间')
        self.jump.clicked.connect(self.seek_time)
        time_row.addWidget(self.time_input)
        time_row.addWidget(self.jump)
        root.insertLayout(4, time_row)
        self.play = QPushButton('生成预览')
        self.play.clicked.connect(self.start)
        root.insertWidget(4, self.play)
        self.pause = QPushButton('暂停 / 继续')
        self.pause.clicked.connect(self.toggle_playback)
        root.insertWidget(5, self.pause)
        self.single_step = QPushButton('单步 +33ms')
        self.single_step.clicked.connect(self.step_once)
        root.insertWidget(6, self.single_step)
        self.refresh_button = QPushButton('查看软件刷新步骤')
        self.refresh_button.clicked.connect(self.show_refresh)
        root.addWidget(self.refresh_button)
        self.draft_note = QLabel('预览效果与应用到工程分开；只有点击“应用”才修改工程，可撤销。')
        self.draft_note.setWordWrap(True)
        self.draft_note.setObjectName('hint')
        root.addWidget(self.draft_note)
        draft_controls = (self.effect, self.delay, self.duration, self.repeat, self.dx, self.dy,
                          self.buffer_mode, self.api, self.controller, self.use_tiles, *self.tile_fields)
        for control in draft_controls:
            signal = control.textChanged if isinstance(control, QLineEdit) else (
                control.valueChanged if isinstance(control, QSpinBox) else
                control.currentIndexChanged if isinstance(control, QComboBox) else control.toggled)
            signal.connect(self._update_draft_feedback)
        self.status = QLabel('预览未生成。')
        self.status.setWordWrap(True)
        root.insertWidget(3, self.status)

    @staticmethod
    def _number(low, high, value):
        control = QSpinBox()
        control.setRange(low, high)
        control.setValue(value)
        return control

    def sync_controls(self):
        doc = self.owner.session.document
        screen = doc.screens[doc.active_screen_id]
        selected = self.owner.session.selection
        item = screen.instances.get(selected[1]) if selected and selected[0] == 'instance' else None
        multiple = len(self.owner.canvas.selected_ids) > 1
        editable = item is not None and not item.locked and not multiple
        self.target.setText(doc.elements[item.element_id].name if item else '未选中画布实例')
        self.apply_effect.setEnabled(editable)
        target_key = (screen.id, item.id if editable else None)
        animation_value = item.animation if editable else None
        if target_key != self._loaded_target or animation_value != self._loaded_animation:
            self._loaded_target = target_key
            self._loaded_animation = animation_value
            if animation_value is not None:
                self.effect.setCurrentIndex(self.effect.findData(animation_value.type))
                self.delay.setText(str(animation_value.delay_ms))
                for control, value in ((self.duration, animation_value.duration_ms),
                                       (self.repeat, animation_value.repeat),
                                       (self.dx, animation_value.dx), (self.dy, animation_value.dy)):
                    control.setValue(value)
        config = screen.refresh
        if (screen.id != getattr(self, '_loaded_refresh_screen', None)
                or config != self._loaded_refresh):
            self._loaded_refresh_screen = screen.id
            self._loaded_refresh = config
            self._refresh_preview_config = None
            self.buffer_mode.setCurrentIndex(self.buffer_mode.findData(config.buffer_mode))
            self.api.setCurrentIndex(self.api.findData(config.api))
            self.controller.setCurrentIndex(self.controller.findData(config.controller.lower()))
            self.use_tiles.setChecked(config.tile_area is not None)
            if config.tile_area is not None:
                for field, value in zip(self.tile_fields, config.tile_area):
                    field.setValue(value)
        self._update_draft_feedback()

    def _animation_form_signature(self):
        return (self.effect.currentData(), self.delay.text().strip(), self.duration.value(),
                self.repeat.value(), self.dx.value(), self.dy.value())

    def _refresh_form_signature(self):
        area = tuple(field.value() for field in self.tile_fields) if self.use_tiles.isChecked() else None
        return (self.buffer_mode.currentData(), self.api.currentData(),
                self.controller.currentData(), area)

    def _update_draft_feedback(self):
        if not hasattr(self, 'draft_note'):
            return
        refresh_changed = self._loaded_refresh is not None and self._refresh_form_signature() != (
            self._loaded_refresh.buffer_mode, self._loaded_refresh.api,
            self._loaded_refresh.controller, self._loaded_refresh.tile_area)
        animation_changed = self._loaded_animation is not None and self._animation_form_signature() != (
            self._loaded_animation.type, str(self._loaded_animation.delay_ms),
            self._loaded_animation.duration_ms, self._loaded_animation.repeat,
            self._loaded_animation.dx, self._loaded_animation.dy)
        self.draft_note.setText('设置有未应用草稿；切换工作区会保留。预览仅为软件模拟，不写入工程。'
                                if refresh_changed or animation_changed else
                                '预览效果与应用到工程分开；只有点击“应用”才修改工程，可撤销。')

    def apply_animation(self):
        selected = self.owner.session.selection
        doc = self.owner.session.document
        screen = doc.screens[doc.active_screen_id]
        item = screen.instances.get(selected[1]) if selected and selected[0] == 'instance' else None
        if item is None or item.locked or len(self.owner.canvas.selected_ids) > 1:
            self.status.setText('请先选择一个未锁定的画布实例。')
            return
        try:
            delay = int(self.delay.text().strip())
            value = Animation(self.effect.currentData(), delay, self.duration.value(), self.repeat.value(),
                              self.dx.value(), self.dy.value())
            self.owner.session.commit(lambda candidate: setattr(candidate.screens[doc.active_screen_id].instances[item.id],
                                                                  'animation', value))
            self.owner.refresh()
            self.start()
            self.status.setText('实例动画已应用到工程；可撤销。当前播放为软件模拟。')
        except (ValueError, KeyError) as exc:
            self.status.setText(f'动画设置拒绝：{exc}')

    def _form_refresh_config(self):
        return RefreshConfig(self.buffer_mode.currentData(), self.api.currentData(),
                             self.controller.currentData(), self._refresh_form_signature()[3])

    def preview_refresh_config(self):
        try:
            config = self._form_refresh_config()
            if self.snapshot is None:
                self.start()
            if self.snapshot is None or not self.frame:
                self.status.setText('当前文档无法生成有效快照；工程未修改。')
                return
            steps = refresh_steps(self.frame, config)
            self._refresh_preview_config = config
            self.display_frame = tuple(tuple(0 for _ in row) for row in self.frame)
            self._refresh_target = ()
            self._refresh_queue = []
            self.refresh_region = None
            self.refresh_timer.start()
            self.status.setText(f'设置草稿预览：{len(steps)} 个软件模拟步骤；未应用到工程。')
            self.canvas.update()
        except (ValueError, OSError) as exc:
            self.status.setText(f'设置草稿预览失败，工程未修改：{exc}')

    def apply_refresh_config(self):
        doc = self.owner.session.document
        area = tuple(field.value() for field in self.tile_fields) if self.use_tiles.isChecked() else None
        config = RefreshConfig(self.buffer_mode.currentData(), self.api.currentData(),
                               self.controller.currentData(), area)
        try:
            self.owner.session.commit(lambda candidate: setattr(candidate.screens[doc.active_screen_id],
                                                                  'refresh', config))
            had_preview = self.snapshot is not None
            self.owner.refresh()
            if had_preview:
                self.start()
                self.show_refresh()
            else:
                self.status.setText('软件刷新设置已应用；生成预览后可查看步骤。')
        except (ValueError, KeyError) as exc:
            self.status.setText(f'刷新设置拒绝：{exc}')

    def stop(self):
        self.timer.stop()
        self.refresh_timer.stop()
        self.snapshot = None
        self.events = ()
        self.frame = self.display_frame = ()
        self._refresh_target = ()
        self._refresh_queue = []
        self.refresh_region = None
        self.canvas.update()
    def start(self):
        self.timer.stop()
        self.refresh_timer.stop()
        self._refresh_preview_config = None
        try:
            document = self.owner.session.document
            self.snapshot = render_snapshot(document, 'bundle')
            screen = document.screens[document.active_screen_id]
            by_id = {record.instance_id: (i, record.origin) for i, record in enumerate(self.snapshot.records)
                     if record.instance_id}
            self.events = tuple((by_id[i.id][0], by_id[i.id][1], i.animation)
                                for i in screen.instances.values() if i.visible and i.id in by_id)
            self.time_ms = 0
            self.time_input.setText('0')
            end = max((min(0xFFFFFFFF, effect.delay_ms + effect.duration_ms * effect.repeat)
                       for _, _, effect in self.events if effect.type != 'static'), default=10000)
            self.timeline.blockSignals(True)
            self.timeline.setRange(0, min(0x7FFFFFFF, max(10000, end)))
            self.timeline.setValue(0)
            self.timeline.blockSignals(False)
            self._render()
            if self.snapshot is None:
                return
            self.display_frame = tuple(tuple(0 for _ in row) for row in self.frame)
            self._refresh_target = ()
            self._refresh_queue = []
            self.refresh_region = None
            self.refresh_timer.start()
            self.timer.start()
            self.status.setText(f'{len(self.events)} 个可见部件；软件动画及局部刷新模拟。')
        except (ValueError, OSError) as exc:
            self.stop()
            self.status.setText(f'预览不可用：{exc}')

    def _render(self):
        if self.snapshot is None:
            return
        try:
            validate_snapshot(self.snapshot, self.owner.session.document)
            self.frame = frame_pixels(self.snapshot, self.events, self.time_ms)
            self.canvas.update()
        except (ValueError, OSError):
            self.stop()
            self.status.setText('文档或来源变化；旧预览已停止，请重新生成。')

    def _advance_refresh(self):
        """Commit one abstract refresh step at a time to the simulated OLED buffer."""
        if self.snapshot is None or not self.frame:
            self.refresh_timer.stop()
            return
        try:
            validate_snapshot(self.snapshot, self.owner.session.document)
            if not self._refresh_queue:
                if self._refresh_target == self.frame:
                    self.refresh_region = None
                    self.canvas.update()
                    return
                config = (self._refresh_preview_config or
                          self.owner.session.document.screens[self.owner.session.document.active_screen_id].refresh)
                self._refresh_target = self.frame
                self._refresh_queue = list(refresh_steps(self._refresh_target, config))
            step = self._refresh_queue.pop(0)
            kind = step['kind']
            self.refresh_region = step['region'] if kind.startswith('draw') else None
            if kind.startswith('commit') or kind == 'draw_tile_area':
                x, y, width, height = step['region']
                buffer = [list(row) for row in self.display_frame]
                for yy in range(y, y + height):
                    buffer[yy][x:x + width] = self._refresh_target[yy][x:x + width]
                self.display_frame = tuple(tuple(row) for row in buffer)
            if not self._refresh_queue and kind != 'draw_tile_area':
                self.refresh_region = None
            self.canvas.update()
        except (ValueError, OSError, KeyError, IndexError):
            self.stop()
            self.status.setText('刷新模拟停止：文档或刷新设置变化，请重新生成。')

    def _show_seek_frame(self):
        self._refresh_queue = []
        self.refresh_region = None
        self.display_frame = self.frame
        self.canvas.update()

    def seek(self, value):
        if self.snapshot is None:
            return
        self.time_ms = value
        self.time_input.setText(str(value))
        self._render()
        self._show_seek_frame()

    def seek_time(self):
        if self.snapshot is None:
            self.status.setText('请先生成有效页面预览。')
            return
        try:
            value = int(self.time_input.text().strip())
            if not 0 <= value <= 0xFFFFFFFF:
                raise ValueError('时间须在 0..4294967295 ms')
        except ValueError as exc:
            self.status.setText(f'时间设置拒绝：{exc}')
            return
        self.timer.stop()
        self.time_ms = value
        self.timeline.blockSignals(True)
        self.timeline.setValue(min(value, self.timeline.maximum()))
        self.timeline.blockSignals(False)
        self._render()
        self.refresh_timer.stop()
        self._show_seek_frame()

    def tick(self):
        if self.snapshot is None or self.time_ms >= 0xFFFFFFFF:
            self.timer.stop()
            return
        self.time_ms = min(0xFFFFFFFF, self.time_ms + 33)
        self.time_input.setText(str(self.time_ms))
        self.timeline.blockSignals(True)
        self.timeline.setValue(min(self.time_ms, self.timeline.maximum()))
        self.timeline.blockSignals(False)
        self._render()
    def toggle_playback(self):
        if self.snapshot is None:
            return
        if self.timer.isActive():
            self.timer.stop()
            self.refresh_timer.stop()
        else:
            self.timer.start()
            self.refresh_timer.start()

    def step_once(self):
        if self.snapshot is None:
            return
        self.timer.stop()
        self.refresh_timer.stop()
        self.time_ms = min(0xFFFFFFFF, self.time_ms + 33)
        self.time_input.setText(str(self.time_ms))
        self.timeline.blockSignals(True)
        self.timeline.setValue(min(self.time_ms, self.timeline.maximum()))
        self.timeline.blockSignals(False)
        self._render()
        self._show_seek_frame()

    def show_refresh(self):
        try:
            self._render()
            if not self.frame:
                raise ValueError('请先生成有效页面预览')
            config = (self._refresh_preview_config or
                      self.owner.session.document.screens[self.owner.session.document.active_screen_id].refresh)
            steps = refresh_steps(self.frame, config)
            describe = lambda step: f"{step['kind']} {step.get('region', step.get('tile_area'))}"
            summary = (', '.join(map(describe, steps)) if len(steps) <= 4 else
                       f'{len(steps)} 步：{describe(steps[0])} ... {describe(steps[-1])}')
            self.status.setText('软件刷新步骤（不模拟 MCU/OLED 时序/驱动）：' + summary)
        except (ValueError, OSError) as exc:
            self.status.setText(f'刷新步骤拒绝：{exc}')


class _Canvas(QWidget):
    def __init__(self, preview):
        super().__init__()
        self.preview = preview

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#171c26'))
        pixels = self.preview.display_frame
        if not pixels:
            return
        h, w = len(pixels), len(pixels[0])
        scale = max(1, min(self.width() / w, self.height() / h))
        ox, oy = (self.width() - w * scale) / 2, (self.height() - h * scale) / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#dceee7'))
        for y, row in enumerate(pixels):
            for x, bit in enumerate(row):
                if bit:
                    painter.drawRect(QRectF(ox+x*scale, oy+y*scale, scale, scale))
        region = self.preview.refresh_region
        if region is not None:
            x, y, width, height = region
            painter.setPen(QColor('#8fd5ff'))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(ox + x * scale, oy + y * scale,
                                    width * scale, height * scale))
        painter.end()
