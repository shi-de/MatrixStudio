"""Compact, vertically scrollable cards for the existing software simulator."""
from PySide6.QtWidgets import QFormLayout, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout


def install(panel):
    root = panel.layout()
    form = next(root.itemAt(i).layout() for i in range(root.count())
                if isinstance(root.itemAt(i).layout(), QFormLayout))
    # The first six rows belong to the instance; remaining rows configure refresh.
    refresh_form = QFormLayout()
    while form.rowCount() > 6:
        row = form.takeRow(6)
        field = row.fieldItem.widget() or row.fieldItem.layout()
        if row.labelItem:
            refresh_form.addRow(row.labelItem.widget(), field)
        else:
            refresh_form.addRow(field)
    time_row = next(root.itemAt(i).layout() for i in range(root.count())
                    if isinstance(root.itemAt(i).layout(), QHBoxLayout))
    root.itemAt(0).widget().hide()
    while root.count():
        root.takeAt(0)
    form.setParent(None)
    time_row.setParent(None)
    root.setContentsMargins(10, 8, 10, 10)
    root.setSpacing(10)
    heading = QLabel('动画与软件刷新')
    heading.setObjectName('pageTitle')
    root.addWidget(heading)
    explanation = QLabel('整屏、分页、tile 均为软件模拟；不模拟 MCU 总线、驱动、物理残影或硬件时序。')
    explanation.setWordWrap(True)
    explanation.setObjectName('hint')
    root.addWidget(explanation)

    def card(title):
        group = QGroupBox(title, objectName='configCard')
        layout = QVBoxLayout(group)
        layout.setSpacing(7)
        root.addWidget(group)
        return layout

    preview = card('预览效果 · 不写入工程')
    preview.addWidget(panel.canvas)
    preview.addWidget(panel.status)
    preview.addWidget(panel.timeline)
    playback = QHBoxLayout()
    for widget in (panel.play, panel.pause, panel.single_step):
        playback.addWidget(widget)
    preview.addLayout(playback)
    preview.addLayout(time_row)
    panel.play.setText('播放工程效果')
    panel.play.setToolTip('根据已经应用到工程的动画和刷新配置生成软件模拟')
    panel.pause.setCheckable(True)
    panel.pause.setEnabled(False)
    panel.single_step.setEnabled(False)
    panel.jump.setEnabled(False)
    panel.timeline.setEnabled(False)
    def update_playback():
        available = panel.snapshot is not None
        for widget in (panel.pause, panel.single_step, panel.jump, panel.timeline):
            widget.setEnabled(available)
        panel.pause.setChecked(available and not panel.timer.isActive())
        panel.pause.setText('继续播放' if available and not panel.timer.isActive() else '暂停播放')
    panel._playback_feedback = update_playback
    panel.timer.timeout.connect(update_playback)
    panel.owner._draft_timer.timeout.connect(update_playback)
    for button in (panel.play, panel.pause, panel.single_step, panel.jump,
                   panel.apply_effect, panel.apply_refresh, panel.preview_refresh):
        button.clicked.connect(update_playback)
    instance = card('实例动画 · 应用后可撤销')
    panel.target.setWordWrap(True)
    instance.addWidget(panel.target)
    instance.addLayout(form)
    from PySide6.QtWidgets import QPushButton
    from fontstudio.v3.animation import Animation
    panel.preview_effect = QPushButton('预览实例动画（不应用）')
    def preview_effect():
        try:
            selection = panel.owner.session.selection
            if not selection or selection[0] != 'instance':
                raise ValueError('请先在 OLED 选择一个实例')
            effect = Animation(panel.effect.currentData(), int(panel.delay.text().strip()),
                               panel.duration.value(), panel.repeat.value(), panel.dx.value(), panel.dy.value())
            panel.start()
            if panel.snapshot is None:
                return
            index = next(index for index, record in enumerate(panel.snapshot.records)
                         if record.instance_id == selection[1])
            panel.events = tuple((record, origin, effect if record == index else value)
                                 for record, origin, value in panel.events)
            panel._render()
            panel.status.setText('实例动画草稿预览 · 软件模拟 · 未应用到工程。')
            update_playback()
        except (ValueError, StopIteration) as exc:
            panel.status.setText(f'动画草稿无法预览：{exc}')
    panel.preview_effect.clicked.connect(preview_effect)
    instance.addWidget(panel.preview_effect)
    instance.addWidget(panel.apply_effect)
    panel.apply_effect.setText('应用实例动画到工程')
    refresh = card('软件刷新 · 先预览，再决定是否应用')
    refresh.addLayout(refresh_form)
    panel.refresh_note = QLabel()
    panel.refresh_note.setWordWrap(True)
    panel.refresh_note.setObjectName('localStatus')
    refresh.addWidget(panel.refresh_note)
    refresh.addWidget(panel.preview_refresh)
    refresh.addWidget(panel.apply_refresh)
    refresh.addWidget(panel.refresh_button)
    refresh.addWidget(panel.draft_note)
    root.addStretch()

    def has_pending_settings():
        animation = panel._loaded_animation
        refresh_config = panel._loaded_refresh
        return bool((animation is not None and panel._animation_form_signature() != (
            animation.type, str(animation.delay_ms), animation.duration_ms, animation.repeat,
            animation.dx, animation.dy)) or
            (refresh_config is not None and panel._refresh_form_signature() != (
                refresh_config.buffer_mode, refresh_config.api, refresh_config.controller,
                refresh_config.tile_area)))
    panel.has_pending_settings = has_pending_settings

    def describe_refresh():
        if not panel.use_tiles.isChecked():
            panel.refresh_note.setText('分页：按 8 像素高的页逐步呈现。' if panel.buffer_mode.currentData() == 'page'
                                       else '整屏：软件缓冲区绘制后一次呈现。')
        elif (panel.buffer_mode.currentData() != 'full' or panel.api.currentData() != 'u8x8'
              or panel.controller.currentData() != 'ssd1306'):
            panel.refresh_note.setText('组合不可用：tile 区域需要整屏缓冲、u8x8 和 SSD1306；请在上方调整。')
        else:
            panel.refresh_note.setText('Tile：仅呈现所选 8×8 单元区域；范围会在预览与应用时校验。')
        for field in panel.tile_fields:
            field.setEnabled(panel.use_tiles.isChecked())
    for control in (panel.buffer_mode, panel.api, panel.controller):
        control.currentIndexChanged.connect(describe_refresh)
    panel.use_tiles.toggled.connect(describe_refresh)
    describe_refresh()
