"""Workspace integration for independent OLED glyph/image placements."""
from copy import deepcopy
import uuid
from PySide6.QtCore import Qt, QTimer, QElapsedTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QSpinBox,
                              QLabel, QMessageBox, QCheckBox, QLineEdit, QToolButton, QMenu, QSlider,
                              QScrollArea, QSizePolicy)
from PySide6.QtCore import QThreadPool
from fontstudio.core.model import LayoutInstance, item_animation, is_text_kind
from fontstudio.ui.animation_preview import AnimationFrameJob
from fontstudio.ui.layout_animation_dialog import LayoutAnimationDialog
from fontstudio.core.screen_layout import compose_layout, automatic_items, glyph_lookup, object_bitmap, instance_bitmap
from .layout_canvas import LayoutCanvas


class ScreenLayoutMixin:
    def make_layout_controls(self, parent_layout):
        self._layout_selected = ''
        self._layout_undo, self._layout_redo = [], []
        self._layout_drag_before = None
        self.layout_controls = QWidget()
        self.layout_controls.setMinimumWidth(0)
        self.layout_controls.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self.layout_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        row = QHBoxLayout()
        self.layout_nodes = QComboBox()
        self.layout_nodes.setMinimumContentsLength(6)
        self.layout_nodes.setPlaceholderText('选择布局元素…')
        self.layout_nodes.setToolTip('在画布或此处选择元素；缺失引用需重新取模或删除。')
        self.layout_nodes.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.layout_nodes.currentIndexChanged.connect(lambda: self.select_layout_node(self.layout_nodes.currentData() or ''))
        row.addWidget(self.layout_nodes, 1)
        self.layout_tools = QToolButton()
        self.layout_tools.setText('工具')
        self.layout_tools.setToolTip('选中元素后可按字形外框对齐屏幕或移入屏幕。')
        self.layout_tools.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.layout_tools_menu = QMenu(self.layout_tools)
        self.layout_tools_menu.setToolTipsVisible(True)
        self.layout_align_actions = []
        for label, operation in [('屏幕左对齐', 'left'), ('屏幕水平居中', 'hcenter'),
                                 ('屏幕右对齐', 'right'), ('屏幕顶部对齐', 'top'),
                                 ('屏幕垂直居中', 'vcenter'), ('屏幕底部对齐', 'bottom'),
                                 ('完全移入屏幕', 'inside')]:
            action = self.layout_tools_menu.addAction(label)
            action.setToolTip('先选择引用有效的元素；按字形完整外框计算，一次操作可撤销。')
            action.triggered.connect(lambda checked=False, op=operation: self.align_layout_node(op))
            self.layout_align_actions.append(action)
        self.layout_tools_menu.addSeparator()
        self.layout_distribute_actions = []
        for label, axis in [('全部实例水平分布', 'x'), ('全部实例垂直分布', 'y')]:
            action = self.layout_tools_menu.addAction(label)
            action.triggered.connect(lambda checked=False, value=axis: self.distribute_layout_nodes(value))
            self.layout_distribute_actions.append(action)
        self.layout_tools_menu.addSeparator()
        for label, operation in [('置于顶层', 'front'), ('上移一层', 'forward'),
                                 ('下移一层', 'backward'), ('置于底层', 'back')]:
            action = self.layout_tools_menu.addAction(label)
            action.triggered.connect(lambda checked=False, op=operation: self.change_layout_layer(op))
            self.layout_align_actions.append(action)
        self.layout_tools_menu.addSeparator()
        self.layout_auto_append = self.layout_tools_menu.addAction('新实例使用下一个可用位置')
        self.layout_auto_append.setCheckable(True)
        self.layout_auto_append.setChecked(True)
        self.layout_auto_append.setToolTip('开启后在最后一个实例右侧寻找位置，超出屏宽时换行；关闭后从(0,0)加入。拖放始终使用释放位置。')
        self.layout_convert_button = self.layout_tools_menu.addAction('将整屏排版转换为旧式字形实例…')
        self.layout_convert_button.setToolTip('兼容旧项目：把当前排版拆为单字实例并替换现有布局。新对象工作流通常不需要此操作。')
        self.layout_convert_button.triggered.connect(self.convert_preview_layout)
        self.layout_tools.setMenu(self.layout_tools_menu)
        row.addWidget(self.layout_tools)
        layout.addLayout(row)
        self.layout_selection_info = QLabel('未选择实例 · 可在画布点选')
        self.layout_selection_info.setObjectName('muted')
        self.layout_selection_info.setWordWrap(True)
        layout.addWidget(self.layout_selection_info)
        self.layout_x, self.layout_y = QSpinBox(), QSpinBox()
        for label, spin in [('X', self.layout_x), ('Y', self.layout_y)]:
            spin.setRange(-32768, 32767)
            spin.setMinimumWidth(120)
            spin.setToolTip('精确像素坐标；不受拖动吸附影响。请先选择元素。')
            spin.valueChanged.connect(self.layout_coordinates_changed)
            coordinate_row = QHBoxLayout()
            coordinate_row.addWidget(QLabel(label))
            coordinate_row.addWidget(spin)
            coordinate_row.addStretch(1)
            layout.addLayout(coordinate_row)
        self.layout_visible = QCheckBox('实例可见')
        self.layout_visible.toggled.connect(self.set_layout_visibility)
        layout.addWidget(self.layout_visible)
        row = QHBoxLayout()
        self.layout_grid = QCheckBox('网格')
        self.layout_grid.setToolTip('显示淡色参考网格；仅本次会话有效，缩放过小时隐藏。')
        self.layout_grid.toggled.connect(self.layout_aids_changed)
        row.addWidget(self.layout_grid)
        self.layout_snap = QComboBox()
        for text, step in [('吸附 Off', 0), ('吸附 2', 2), ('吸附 4', 4), ('吸附 8', 8)]:
            self.layout_snap.addItem(text, step)
        self.layout_snap.setToolTip('仅拖动时吸附到此像素步长；坐标输入和方向键保持精确。')
        self.layout_snap.currentIndexChanged.connect(self.layout_aids_changed)
        row.addWidget(self.layout_snap)
        self.layout_add_button = self.button('加入布局', self.add_layout_glyph, row)
        self.layout_add_button.setToolTip('将对象库当前完整对象创建为一个布局实例；不会进入跟随鼠标状态。')
        layout.addLayout(row)
        row = QHBoxLayout()
        self.layout_animation_settings = self.button('实例动效…', self.edit_layout_animation, row)
        self.layout_animation_settings.setToolTip('为选中的布局实例设置效果、延迟、时长和重复。')
        layout.addLayout(row)
        row = QHBoxLayout()
        self.layout_animation_play_button = self.button('播放', self.toggle_layout_animation, row)
        self.layout_animation_stop_button = self.button('停止', self.stop_layout_animation_preview, row)
        self.layout_animation_step_button = self.button('单步', self.step_layout_animation_preview, row)
        self.layout_animation_slider = QSlider(Qt.Orientation.Horizontal)
        self.layout_animation_slider.setRange(0, 6000)  # 10ms increments, one-minute preview window
        self.layout_animation_slider.setToolTip('预览时间轴：0–60秒，10毫秒刻度。')
        self.layout_animation_slider.valueChanged.connect(self.scrub_layout_animation)
        row.addWidget(self.layout_animation_slider, 1)
        self.layout_animation_time = QLabel('0 ms')
        self.layout_animation_time.setMinimumWidth(42)
        row.addWidget(self.layout_animation_time)
        layout.addLayout(row)
        self._animation_preview_timer = QTimer(self)
        self._animation_preview_timer.setInterval(40)
        self._animation_preview_timer.timeout.connect(self._tick_layout_animation)
        self._animation_elapsed = QElapsedTimer()
        self._animation_preview_start_ms = 0
        self._animation_preview_time_ms = 0
        self._animation_preview_running = False
        self._animation_preview_active = False
        self._animation_snapshot = None
        self._animation_frame = None
        self._animation_frame_request = 0
        self._animation_frame_pending = False
        self._animation_workers = {}
        self._animation_pool = QThreadPool.globalInstance()
        row = QHBoxLayout()
        self.layout_batch_text = QLineEdit()
        self.layout_batch_text.setPlaceholderText('兼容旧项目的批量单字实例')
        self.layout_batch_text.setToolTip('兼容入口：把当前文字对象拆成旧式单字实例。完整文字对象请使用“加入布局”。')
        self.layout_batch_text.returnPressed.connect(self.add_layout_text)
        self.layout_batch_text.textChanged.connect(self._update_layout_batch_button)
        row.addWidget(self.layout_batch_text, 1)
        self.layout_batch_button = self.button('兼容添加', self.add_layout_text, row)
        self.layout_batch_button.setToolTip('兼容旧项目的单字实例入口；新布局应加入完整文字对象。')
        self.layout_batch_text.hide()
        self.layout_batch_button.hide()
        row = QHBoxLayout()
        self.layout_duplicate_button = self.button('复制', self.duplicate_layout_node, row)
        self.layout_delete_button = self.button('删除', self.delete_layout_node, row)
        self.layout_undo_button = self.button('撤销', self.undo_layout, row)
        self.layout_redo_button = self.button('恢复撤销', self.redo_layout, row)
        layout.addLayout(row)
        for button in (self.layout_duplicate_button, self.layout_delete_button):
            button.setToolTip('请先在画布或列表选择元素。')
        self.layout_undo_button.setToolTip('撤销最近一次布局操作；没有布局历史时不可用。')
        self.layout_redo_button.setToolTip('恢复刚才被撤销的布局操作。')
        layout.activate()
        self.layout_controls.setMinimumHeight(self.layout_controls.sizeHint().height())
        self.layout_controls_scroll = QScrollArea()
        self.layout_controls_scroll.setWidgetResizable(True)
        self.layout_controls_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.layout_controls_scroll.setFrameStyle(0)
        self.layout_controls_scroll.setMinimumHeight(150)
        self.layout_controls_scroll.setMaximumHeight(190)
        self.layout_controls_scroll.setWidget(self.layout_controls)
        parent_layout.addWidget(self.layout_controls_scroll)
        self.layout_controls_scroll.hide()
        self.layout_canvas = LayoutCanvas()
        self.layout_canvas.setMinimumSize(180, 150)
        self.canvas_tabs.addTab(self.layout_canvas, 'OLED 布局')
        self.canvas_tabs.currentChanged.connect(self.layout_canvas_tab_changed)
        for canvas in (self.screen, self.layout_canvas):
            canvas.drop_source = self.resources
            canvas.glyphDropped.connect(self.drop_layout_glyph)
            canvas.nodeSelected.connect(self.select_layout_node)
            canvas.nodeMoved.connect(self.move_layout_node)
            canvas.dragStarted.connect(self.begin_layout_drag)
            canvas.dragFinished.connect(self.end_layout_drag)
            canvas.deleteRequested.connect(self.delete_layout_node)
            canvas.undoRequested.connect(self.undo_layout)
            canvas.redoRequested.connect(self.redo_layout)

    def layout_aids_changed(self, *args):
        for canvas in (self.screen, self.layout_canvas):
            canvas.set_layout_aids(self.layout_grid.isChecked(), self.layout_snap.currentData())

    def _update_layout_batch_button(self, *args):
        built = self.active_built()
        self.layout_batch_button.setEnabled(bool(self.layout_batch_text.text()) and bool(built)
                                            and is_text_kind(built.resource.kind))

    def add_layout_text(self):
        if not self._layout_ready():
            return
        built, text = self.active_built(), self.layout_batch_text.text()
        if not built or not is_text_kind(built.resource.kind):
            self.error('请选择当前文字对象，使用已生成的字形加入文字。')
            return
        if not text:
            self.error('请输入要加入布局的文字。')
            return
        available = {glyph.key for glyph in built.glyphs}
        missing = list(dict.fromkeys(char for line in text.splitlines() for char in line if char not in available))
        if missing:
            self.error('当前字体缺少字形：' + '、'.join(repr(char) for char in missing[:12])
                       + ('…' if len(missing) > 12 else '') + '。请先加入字符集并生成；本次未加入任何元素。')
            return
        placements = automatic_items(built, text, self.screen_w.value(), self.preview_align.currentIndex())
        if not placements:
            self.error('请输入至少一个已有字形；换行不会创建元素。')
            return
        if len(self.project.screen_items) + len(placements) > 4096:
            self.error('单屏最多支持4096个布局元素；本次未加入任何元素。')
            return
        if any(not -32768 <= value <= 32767 for _, x, y in placements for value in (x, y)):
            self.error('排版坐标超出支持范围（−32768至32767）；本次未加入任何元素。')
            return
        before = self._layout_snapshot()
        nodes = [self._new_layout_node(built.resource.id, key, x, y) for key, x, y in placements]
        self.project.screen_items.extend(nodes)
        self._layout_selected = nodes[-1]['id']
        self._remember_layout(before)
        self.project.screen_layout_enabled = True
        if self.preview_target.currentIndex() != 2:
            self.preview_target.setCurrentIndex(2)
        else:
            self.refresh_outputs()
        self.statusBar().showMessage(f'已加入 {len(nodes)} 个文字元素 · 可撤销', 4000)

    def edit_layout_animation(self):
        if not self._layout_ready():
            return
        item = self._selected_layout_node()
        if item is None:
            self.statusBar().showMessage('请先选择一个布局字形或图标。')
            return
        from dataclasses import asdict
        current = asdict(item_animation(item))
        dialog = LayoutAnimationDialog(current, self)
        if dialog.exec() != LayoutAnimationDialog.DialogCode.Accepted:
            return
        values = dialog.values()
        candidate = dict(item)
        if values['type'] == 'static':
            candidate.pop('animation', None)
        else:
            candidate['animation'] = values
        from fontstudio.validation.schema import validate_animation
        if 'animation' in candidate:
            try:
                validate_animation(candidate['animation'])
            except ValueError as error:
                self.error(str(error))
                return
        before = self._layout_snapshot()
        item.clear()
        item.update(candidate)
        self._remember_layout(before)
        self.refresh_outputs()
        self.statusBar().showMessage('已更新当前字形 / 图标动效 · 可撤销', 4000)

    def _prepare_animation_snapshot(self):
        if not self._layout_ready() or not self.project.screen_items:
            if not self.project.screen_items:
                self.statusBar().showMessage('请先向 OLED 布局添加字形或图标。')
            return False
        self._animation_snapshot = (deepcopy(self.project), deepcopy(self.result))
        return True

    def toggle_layout_animation(self):
        if self._animation_preview_running:
            self._animation_preview_timer.stop()
            self._animation_preview_running = False
            self.layout_animation_play_button.setText('继续')
            return
        if not self._animation_preview_active:
            if not self._prepare_animation_snapshot():
                return
            self._animation_preview_active = True
        elif self._animation_snapshot is None and not self._prepare_animation_snapshot():
            return
        self._animation_preview_start_ms = self.layout_animation_slider.value() * 10
        self._animation_elapsed.start()
        self._animation_preview_running = True
        self.layout_animation_play_button.setText('暂停')
        self._tick_layout_animation()
        if self._animation_preview_running:
            self._animation_preview_timer.start()

    def stop_layout_animation_preview(self):
        """Invalidate the current snapshot so late worker callbacks are ignored."""
        if not hasattr(self, '_animation_preview_timer'):
            return
        self._animation_preview_timer.stop()
        self._animation_preview_running = False
        self._animation_preview_active = False
        self._animation_snapshot = None
        self._animation_frame = None
        self._animation_frame_pending = False
        self._animation_frame_request += 1
        self.layout_animation_play_button.setText('播放')
        self.layout_animation_slider.blockSignals(True)
        self.layout_animation_slider.setValue(0)
        self.layout_animation_slider.blockSignals(False)
        self._animation_preview_time_ms = 0
        self.layout_animation_time.setText('0 ms')
        if hasattr(self, 'screen'):
            self.update_screen()

    def step_layout_animation_preview(self):
        if not self._animation_preview_active:
            if not self._prepare_animation_snapshot():
                return
            self._animation_preview_active = True
        self._animation_preview_timer.stop()
        self._animation_preview_running = False
        self.layout_animation_play_button.setText('播放')
        value = min(self.layout_animation_slider.maximum(), self.layout_animation_slider.value() + 10)
        self.layout_animation_slider.setValue(value)
        self.scrub_layout_animation(value)

    def scrub_layout_animation(self, value):
        if self._animation_preview_running:
            return
        if not self._animation_preview_active and not self._prepare_animation_snapshot():
            return
        self._animation_preview_active = True
        self._animation_preview_time_ms = value * 10
        self.layout_animation_time.setText(f'{self._animation_preview_time_ms} ms')
        if self._animation_frame_pending:
            self._animation_frame_request += 1
        self._request_animation_frame()

    def _tick_layout_animation(self):
        if not self._animation_preview_running:
            return
        self._animation_preview_time_ms = min(60_000, self._animation_preview_start_ms + self._animation_elapsed.elapsed())
        value = self._animation_preview_time_ms // 10
        self.layout_animation_slider.blockSignals(True)
        self.layout_animation_slider.setValue(value)
        self.layout_animation_slider.blockSignals(False)
        self.layout_animation_time.setText(f'{self._animation_preview_time_ms} ms')
        self._request_animation_frame()
        if self._animation_preview_time_ms >= 60_000:
            self._animation_preview_timer.stop()
            self._animation_preview_running = False
            self.layout_animation_play_button.setText('继续')

    def _request_animation_frame(self):
        if self._animation_frame_pending or not self._animation_snapshot:
            return
        self._animation_frame_request += 1
        request = self._animation_frame_request
        project, result = self._animation_snapshot
        worker = AnimationFrameJob(request, self._animation_preview_time_ms, project, result)
        worker.signals.rendered.connect(self._animation_frame_ready)
        self._animation_workers[request] = worker
        self._animation_frame_pending = True
        self._animation_pool.start(worker)

    def _animation_frame_ready(self, request, time_ms, frame, error):
        self._animation_workers.pop(request, None)
        if request != self._animation_frame_request:
            self._animation_frame_pending = False
            if self._animation_preview_active:
                self._request_animation_frame()
            return
        self._animation_frame_pending = False
        if error:
            self.stop_layout_animation_preview()
            self.error('动画帧渲染失败：' + error)
            return
        if self._animation_preview_active:
            self._animation_preview_time_ms = time_ms
            self._animation_frame = frame
            self.update_screen()


    def align_layout_node(self, operation):
        if not self._layout_ready():
            return
        item = self._selected_layout_node()
        if item is None:
            self.statusBar().showMessage('请先选择一个布局元素。', 4000)
            return
        composition = compose_layout(self.project, self.result, width=self.screen_w.value(), height=self.screen_h.value())
        box = next((box for box in composition.boxes if box[0] == item['id']), None)
        if box is None or not any(resource.id == item['resource_id'] for resource in self.project.resources):
            self.error('所选元素引用缺失，请重新取模或删除元素。')
            return
        _, x, y, w, h = box
        width, height = self.screen_w.value(), self.screen_h.value()
        if operation == 'inside':
            if w > width or h > height:
                self.statusBar().showMessage('字形外框大于屏幕，无法完全移入。', 4000)
                return
            x, y = max(0, min(width - w, x)), max(0, min(height - h, y))
        elif operation in ('left', 'hcenter', 'right'):
            x = {'left': 0, 'hcenter': (width - w) // 2, 'right': width - w}[operation]
        elif operation in ('top', 'vcenter', 'bottom'):
            y = {'top': 0, 'vcenter': (height - h) // 2, 'bottom': height - h}[operation]
        else:
            return
        if not all(-32768 <= value <= 32767 for value in (x, y)):
            self.error('对齐坐标超出支持范围，布局保持不变。')
            return
        before = self._layout_snapshot()
        item['x'], item['y'] = x, y
        self._remember_layout(before)
    def set_layout_visibility(self, visible):
        item = self._selected_layout_node()
        if self.loading or item is None or item.visible == visible or not self._layout_ready():
            return
        before = self._layout_snapshot()
        item.visible = visible
        self._remember_layout(before)
        self.refresh_outputs()

    def change_layout_layer(self, operation):
        item = self._selected_layout_node()
        if item is None or not self._layout_ready():
            return
        ordered = sorted(self.project.screen_items, key=lambda node: node.z_order)
        index = ordered.index(item)
        target = {'back': 0, 'backward': max(0, index - 1),
                  'forward': min(len(ordered) - 1, index + 1),
                  'front': len(ordered) - 1}.get(operation, index)
        if target == index:
            return
        before = self._layout_snapshot()
        ordered.pop(index)
        ordered.insert(target, item)
        for z_order, node in enumerate(ordered):
            node.z_order = z_order
        self._remember_layout(before)
        self.refresh_outputs()

    def distribute_layout_nodes(self, axis):
        if not self._layout_ready():
            return
        nodes = sorted(self.project.screen_items, key=lambda node: getattr(node, axis))
        if len(nodes) < 3:
            self.statusBar().showMessage('至少需要三个布局实例才能分布。', 4000)
            return
        before = self._layout_snapshot()
        start, end = getattr(nodes[0], axis), getattr(nodes[-1], axis)
        for index, node in enumerate(nodes[1:-1], 1):
            setattr(node, axis, round(start + (end - start) * index / (len(nodes) - 1)))
        self._remember_layout(before)
        self.refresh_outputs()

    def preview_mode_changed(self, index):
        if not hasattr(self, 'layout_controls'):
            return
        if index != 2 and getattr(self, '_animation_preview_active', False):
            self.stop_layout_animation_preview()
        if not self.loading and index != 1:
            enabled = index == 2
            if self.project.screen_layout_enabled != enabled:
                self.project.screen_layout_enabled = enabled
                self.dirty = True
                self.update_title()
        if index == 2:
            self.canvas_tabs.setCurrentIndex(2)
        if not self.loading and self.result and not self.stale:
            self.refresh_outputs()
        else:
            self.update_screen()

    def layout_canvas_tab_changed(self, index):
        """Keep the screen mode in sync when the layout tab is entered or left."""
        if getattr(self, '_syncing_layout_selection', False):
            return
        if index == 2:
            if self.preview_target.currentIndex() != 2:
                self.preview_target.setCurrentIndex(2)
        elif self.preview_target.currentIndex() == 2:
            self.preview_target.setCurrentIndex(0)

    def reset_layout_history(self):
        self._layout_selected = ''
        self._layout_undo.clear()
        self._layout_redo.clear()
        self._layout_drag_before = None

    def _layout_snapshot(self):
        return deepcopy(self.project.screen_items)

    def _remember_layout(self, before):
        if before != self.project.screen_items:
            self._layout_undo.append(before)
            del self._layout_undo[:-100]
            self._layout_redo.clear()
            self.dirty = True
            self.update_title()

    def _layout_ready(self):
        if self.job or self.stale or not self.result or self.result.errors:
            self.error('请先生成没有错误的字模，再编辑 OLED 布局。')
            return False
        return True


    def _selected_layout_node(self):
        return next((item for item in self.project.screen_items if item['id'] == self._layout_selected), None)

    def select_layout_node(self, identity):
        """Select a placement without changing object, glyph or workspace selection."""
        self._layout_selected = identity
        self.selected_layout_instance_id = identity
        self.update_screen()

    def begin_layout_drag(self):
        self._layout_drag_before = self._layout_snapshot()

    def end_layout_drag(self):
        if self._layout_drag_before is not None:
            self._remember_layout(self._layout_drag_before)
            self._layout_drag_before = None
            self.refresh_outputs()

    def move_layout_node(self, identity, x, y):
        if not self._layout_ready():
            return
        item = next((node for node in self.project.screen_items if node['id'] == identity), None)
        if item is not None:
            item['x'], item['y'] = max(-32768, min(32767, x)), max(-32768, min(32767, y))
            self._layout_selected = identity
            self.selected_layout_instance_id = identity
            self.update_screen()

    def layout_coordinates_changed(self):
        item = self._selected_layout_node()
        if self.loading or item is None or not self._layout_ready():
            return
        before = self._layout_snapshot()
        item['x'], item['y'] = self.layout_x.value(), self.layout_y.value()
        self._remember_layout(before)
        self.refresh_outputs()

    def _new_layout_node(self, resource_id, key='', x=0, y=0):
        return LayoutInstance(id='n' + uuid.uuid4().hex[:16], object_id=resource_id,
                              glyph_key=key, x=x, y=y, z_order=len(self.project.screen_items))

    def add_layout_glyph(self):
        """Compatibility name for the explicit Add object to layout command."""
        if not self._layout_ready():
            return
        resource = self.active_resource()
        if resource is None:
            self.error('请先在对象库选择要加入布局的文字或图片对象。')
            return
        self.insert_layout_object(resource.id)

    def quick_add_layout_glyph(self, item):
        self.edit_selected_object(item)

    def drop_layout_glyph(self, resource_id, key, x, y):
        self.insert_layout_object(resource_id, (x, y))

    def next_layout_position(self, glyph):
        previous = next((item for item in reversed(self.project.screen_items)
                         if instance_bitmap(self.result, item) is not None), None)
        if previous is None:
            return 0, 0
        last = instance_bitmap(self.result, previous)
        x = max(0, previous['x'] + max(1, last.width, last.advance))
        y = max(0, previous['y'])
        if x + glyph.width > self.screen_w.value():
            bottoms = []
            for item in self.project.screen_items:
                bitmap = instance_bitmap(self.result, item)
                if bitmap is not None and item['y'] <= y < item['y'] + bitmap.height:
                    bottoms.append(item['y'] + bitmap.height)
            x, y = 0, max(bottoms, default=y + last.height) + 2
        return x, y

    def insert_layout_object(self, object_id, position=None):
        built = next((entry for entry in self.result.resources if entry.resource.id == object_id), None) if self.result else None
        glyph = object_bitmap(built)
        return self._insert_layout_instance(object_id, '', glyph, position)

    def insert_layout_glyph(self, resource_id, key, position=None):
        """Import a legacy single-glyph instance without changing current selection."""
        glyph = glyph_lookup(self.result).get((resource_id, key)) if self.result else None
        return self._insert_layout_instance(resource_id, key, glyph, position)

    def _insert_layout_instance(self, object_id, glyph_key, glyph, position=None):
        if not self._layout_ready():
            return False
        if glyph is None or not any(resource.id == object_id for resource in self.project.resources):
            self.error('对象引用已失效，请重新生成后加入。')
            return False
        if len(self.project.screen_items) >= 4096:
            self.error('单屏最多支持4096个布局实例。')
            return False
        if position is None:
            position = self.next_layout_position(glyph) if self.layout_auto_append.isChecked() else (0, 0)
        x, y = position
        if any(not isinstance(value, int) or not -32768 <= value <= 32767 for value in (x, y)):
            self.error('加入坐标超出支持范围；现有布局保持不变。')
            return False
        before = self._layout_snapshot()
        item = self._new_layout_node(object_id, glyph_key, x, y)
        self.project.screen_items.append(item)
        self._layout_selected = item.id
        self.selected_layout_instance_id = item.id
        self.project.screen_layout_enabled = True
        self.tool_mode = 'select'
        self._remember_layout(before)
        switched_view = self.preview_target.currentIndex() != 2
        if switched_view:
            self.preview_target.setCurrentIndex(2)
        elif self.canvas_tabs.currentIndex() != 2:
            self.canvas_tabs.setCurrentIndex(2)
        else:
            self.refresh_outputs()
        resource = next(resource for resource in self.project.resources if resource.id == object_id)
        self.statusBar().showMessage(f'已加入对象“{resource.name}” · ({x}, {y}) · 可拖动、撤销', 4000)
        return True

    def convert_preview_layout(self):
        if not self._layout_ready():
            return
        built = self.active_built()
        if not built:
            return
        placements = automatic_items(built, self.preview_text.toPlainText(), self.screen_w.value(), self.preview_align.currentIndex())
        if len(placements) > 4096:
            self.error('排版超过4096个元素，请减少屏幕文字。')
            return
        if any(not -32768 <= value <= 32767 for _, x, y in placements for value in (x, y)):
            self.error('排版坐标超出支持范围（−32768至32767），请减少换行或字符。现有布局保持不变。')
            return
        if self.project.screen_items and QMessageBox.question(self, '替换现有布局', '将用当前资源的自动排版替换现有全部布局元素，继续？', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        before = self._layout_snapshot()
        self.project.screen_items = [self._new_layout_node(built.resource.id, key, x, y) for key, x, y in placements]
        self._layout_selected = self.project.screen_items[0]['id'] if self.project.screen_items else ''
        self._remember_layout(before)
        if self.preview_target.currentIndex() != 2:
            self.preview_target.setCurrentIndex(2)
        else:
            self.refresh_outputs()
    def duplicate_layout_node(self):
        source = self._selected_layout_node()
        if not self._layout_ready() or source is None:
            return
        if len(self.project.screen_items) >= 4096:
            self.error('单屏最多支持4096个布局实例。')
            return
        before = self._layout_snapshot()
        item = deepcopy(source)
        item.id = 'n' + uuid.uuid4().hex[:16]
        item.x = min(32767, source.x + 1)
        item.y = min(32767, source.y + 1)
        item.z_order = max((node.z_order for node in self.project.screen_items), default=-1) + 1
        self.project.screen_items.append(item)
        self._layout_selected = item.id
        self.selected_layout_instance_id = item.id
        self._remember_layout(before)
        self.refresh_outputs()

    def delete_layout_node(self):
        if not self._layout_ready() or self._selected_layout_node() is None:
            return
        before = self._layout_snapshot()
        self.project.screen_items = [item for item in self.project.screen_items if item['id'] != self._layout_selected]
        self._layout_selected = ''
        self.selected_layout_instance_id = ''
        self._remember_layout(before)
        self.refresh_outputs()

    def undo_layout(self):
        if self._layout_undo and self._layout_ready():
            self._layout_redo.append(self._layout_snapshot())
            self.project.screen_items = self._layout_undo.pop()
            self.dirty = True
            self.update_title()
            self.refresh_outputs()

    def redo_layout(self):
        if self._layout_redo and self._layout_ready():
            self._layout_undo.append(self._layout_snapshot())
            self.project.screen_items = self._layout_redo.pop()
            self.dirty = True
            self.update_title()
            self.refresh_outputs()

    def update_layout_scene(self, width, height):
        composition = compose_layout(self.project, self.result, width=width, height=height)
        display_pixels = (self._animation_frame.pixels
                          if self._animation_preview_active and self._animation_frame is not None
                          and len(self._animation_frame.pixels) == height
                          and (not self._animation_frame.pixels or len(self._animation_frame.pixels[0]) == width)
                          else composition.pixels)
        enabled = not self.stale and bool(self.result) and not self.result.errors
        layout_view = self.preview_target.currentIndex() == 2
        self.layout_canvas.drop_enabled = enabled and not self.job
        self.screen.drop_enabled = enabled and not self.job and self.preview_target.currentIndex() != 1
        self.layout_controls_scroll.setVisible(layout_view)
        self.layout_controls.setEnabled(enabled)
        self.layout_canvas.set_layout(display_pixels, composition.boxes, self._layout_selected, enabled)
        if layout_view:
            self.screen.set_layout(display_pixels, composition.boxes, self._layout_selected, enabled)
        resources = {r.id: r for r in self.project.resources}
        self.layout_nodes.blockSignals(True)
        self.layout_nodes.clear()
        for number, item in enumerate(sorted(self.project.screen_items, key=lambda node: node.z_order)):
            resource = resources.get(item.object_id)
            legacy = f' · 字形 {item.glyph_key}' if item.glyph_key else ''
            label = f'{number + 1}. {resource.name if resource else "已删除对象"}{legacy}'
            if not item.visible:
                label += '（隐藏）'
            if item.id in composition.missing:
                label += '（引用缺失）'
            self.layout_nodes.addItem(label, item.id)
        self.layout_nodes.setCurrentIndex(self.layout_nodes.findData(self._layout_selected))
        self.layout_nodes.blockSignals(False)
        item = self._selected_layout_node()
        bitmap = instance_bitmap(self.result, item) if item else None
        valid = bitmap is not None and item.object_id in resources
        if item:
            detail = f'{bitmap.width}×{bitmap.height} px' if valid else '引用缺失'
            self.layout_selection_info.setText(f'{detail} · ({item.x}, {item.y}) · 层级 {item.z_order}' + ('' if item.visible else ' · 已隐藏'))
            self.layout_selection_info.setToolTip(self.layout_nodes.currentText() + ' · ' + self.layout_selection_info.text())
        else:
            self.layout_selection_info.setText('未选择实例 · 从对象库拖入，或点击“加入布局”')
            self.layout_selection_info.setToolTip('单击实例只选择；拖动已选实例才移动；方向键微移，Shift 为 8 像素。')
        for action in self.layout_align_actions:
            action.setEnabled(valid)
        for action in self.layout_distribute_actions:
            action.setEnabled(len(self.project.screen_items) >= 3)
        self._update_layout_batch_button()
        self.layout_nodes.setPlaceholderText('选择布局实例…' if self.project.screen_items else '暂无实例 · 从对象库加入')
        self.layout_controls.setToolTip('左上角为原点；拖动或输入坐标。' if enabled else '请先生成没有错误的字模，再编辑布局。')
        for spin, key in ((self.layout_x, 'x'), (self.layout_y, 'y')):
            spin.blockSignals(True)
            spin.setValue(item[key] if item else 0)
            spin.setEnabled(item is not None)
            spin.blockSignals(False)
        self.layout_visible.blockSignals(True)
        self.layout_visible.setChecked(item.visible if item else False)
        self.layout_visible.setEnabled(item is not None)
        self.layout_visible.blockSignals(False)
        self.layout_duplicate_button.setEnabled(item is not None)
        self.layout_delete_button.setEnabled(item is not None)
        self.layout_undo_button.setEnabled(bool(self._layout_undo))
        self.layout_redo_button.setEnabled(bool(self._layout_redo))
        if layout_view:
            self.screen_info.setText(f'{width}×{height} · 自由布局 · {len(self.project.screen_items)} 个实例'
                                     + (' · 超出屏幕' if composition.clipped else '')
                                     + (f' · {len(composition.missing)} 个引用缺失' if composition.missing else '')
                                     + (' · 旧结果待更新' if self.stale else ''))
            self.include_preview_button.hide()
        return composition
