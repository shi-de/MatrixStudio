"""Desktop workspace layout and direct interaction helpers."""
from __future__ import annotations
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QAction, QFont, QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication, QWidget, QFrame, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QPushButton, QToolButton, QToolBar, QListWidget, QSplitter,
    QTabWidget, QPlainTextEdit, QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QCheckBox,
    QScrollArea, QGroupBox, QAbstractItemView, QSizePolicy, QCompleter, QButtonGroup, QSlider,
    QMessageBox,
)
from fontstudio.presets import PRESETS
from fontstudio.core.model import is_text_kind, screen_profile_for
from fontstudio.core.screen_layout import profile_overflow
from fontstudio.ui.canvas import PixelCanvas

from fontstudio.ui.theme import STYLE
from fontstudio.ui.screen_layout import ScreenLayoutMixin
from fontstudio.ui.layout_canvas import LayoutCanvas
from fontstudio.ui.glyph_list import GlyphList, ObjectList


class WorkspaceMixin(ScreenLayoutMixin):
    def button(self, text, callback, parent_layout=None):
        widget = QPushButton(text)
        widget.clicked.connect(lambda checked=False: callback())
        if parent_layout is not None:
            parent_layout.addWidget(widget)
        return widget

    @staticmethod
    def muted(text):
        label = QLabel(text)
        label.setObjectName('muted')
        label.setWordWrap(True)
        return label

    @staticmethod
    def panel():
        panel = QFrame()
        panel.setObjectName('panel')
        return panel

    def _make_toolbar(self):
        self.toolbar = QToolBar()
        self.toolbar.setMovable(False)
        self.addToolBar(self.toolbar)
        title = QLabel('字模工坊   /   FontStudio')
        title.setStyleSheet('font-size:15px; font-weight:700; padding-right:16px;')
        self.toolbar.addWidget(title)
        self.actions = []
        for text, shortcut, callback in [
            ('新建', 'Ctrl+N', self.new_project), ('打开', 'Ctrl+O', self.open_project),
            ('保存项目', 'Ctrl+S', self.save), ('生成 / 检查', 'F5', self.generate),
            ('导出', 'Ctrl+E', self.export_selected),
        ]:
            action = QAction(text, self)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            self.actions.append(action)
            if shortcut in ('F5', 'Ctrl+E'):
                self.addAction(action)
            else:
                self.toolbar.addAction(action)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)
        self.state_label = QLabel('准备生成')
        self.state_label.setObjectName('state')
        self.toolbar.addWidget(self.state_label)
        self.cancel_button = self.button('取消任务', self.cancel_job)
        self.cancel_button.setEnabled(False)
        self.cancel_action = self.toolbar.addWidget(self.cancel_button)
        self.cancel_action.setVisible(False)
        self.about_button = self.button('关于与更新', self.show_about)
        self.toolbar.addWidget(self.about_button)

    def _make_body(self):
        self.body = QWidget()
        self.body.setObjectName('workspaceBody')
        root = QVBoxLayout(self.body)
        root.setContentsMargins(12, 10, 12, 6)
        root.setSpacing(8)
        self.summary = self.muted('本地取模 · 修改参数后自动更新；F5 可立即生成')
        root.addWidget(self.summary)
        self.main_split = split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        shell = QHBoxLayout()
        shell.setSpacing(9)
        root.addLayout(shell, 1)
        self.nav_rail = QFrame()
        self.nav_rail.setObjectName('navRail')
        self.nav_rail.setFixedWidth(62)
        nav = QVBoxLayout(self.nav_rail)
        nav.setContentsMargins(7, 10, 7, 10)
        nav.setSpacing(9)
        logo = QLabel('模')
        logo.setObjectName('railLogo')
        logo.setFixedSize(46, 38)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(logo)
        logo.setToolTip('字模工坊 · 下面的按钮用于快速定位同屏功能区')
        nav.addSpacing(10)
        self.nav_buttons = {}
        self.nav_group = QButtonGroup(self)
        for key, text, tip in [('input', '输入', '定位到文字或图片输入'), ('effects', '调节', '定位到容差、平滑、去斑与笔画粗细'), ('edit', '编辑', '定位到像素编辑器'), ('arrays', '数组', '打开 C 数组面板并复制'), ('export', '导出', '定位到导出格式与文件导出')]:
            button = QToolButton()
            button.setText(text)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setFixedSize(46, 38)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, section=key: self.navigate_section(section))
            self.nav_group.addButton(button)
            self.nav_buttons[key] = button
            nav.addWidget(button)
        self.nav_buttons['input'].setChecked(True)
        nav.addStretch()
        self.nav_about = self.button('关于', self.show_about)
        self.nav_about.setToolTip('版本、更新、GitHub 和赞助入口')
        nav.addWidget(self.nav_about)
        caption = QLabel('离线')
        caption.setObjectName('railCaption')
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(caption)
        shell.addWidget(self.nav_rail)
        shell.addWidget(split, 1)

        # All resource and packing settings stay in one scroll area. Hiding the
        # less-frequent controls made image/font correction unnecessarily hard.
        left = self.panel()
        left.setMinimumWidth(274)
        left.setMaximumWidth(370)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(10, 10, 10, 10)
        label = QLabel('1  输入与设置')
        label.setObjectName('section')
        left_layout.addWidget(label)
        self.property_tabs = QTabWidget()
        self.property_tabs.setTabBarAutoHide(True)
        left_layout.addWidget(self.property_tabs, 1)
        self.property_scroll = QScrollArea()
        self.property_scroll.setWidgetResizable(True)
        properties = QWidget()
        self.property_layout = QVBoxLayout(properties)
        self.property_layout.setContentsMargins(1, 7, 8, 6)
        self.property_layout.setSpacing(5)
        self.rfields = {}
        self.project_name = QLineEdit(self.project.name)
        self.project_name.setPlaceholderText('项目名称')
        self.project_name.textEdited.connect(self.mark_changed)
        self.property_layout.addWidget(self.project_name)

        creator_group = QGroupBox('创建新对象 · 草稿参数独立')
        creator_form = QFormLayout(creator_group)
        self.creator_fields = {}
        self.creator_text = QPlainTextEdit()
        self.creator_text.setPlaceholderText('输入整段文字，例如：矿山安全')
        self.creator_text.setMinimumHeight(52)
        self.creator_text.setMaximumHeight(72)
        creator_form.addRow('文字内容', self.creator_text)
        font_row = QHBoxLayout()
        self.creator_font_path = QLineEdit(self.active_resource().font_path)
        self.creator_font_path.setPlaceholderText('字体文件')
        font_row.addWidget(self.creator_font_path, 1)
        self.button('选择字体…', self.choose_creator_font, font_row)
        creator_form.addRow('字体', font_row)
        size_row = QHBoxLayout()
        for key, value, limits in [('width', self.active_resource().width, (1, 512)),
                                   ('height', self.active_resource().height, (1, 512))]:
            spin = QSpinBox()
            spin.setRange(*limits)
            spin.setValue(value)
            self.creator_fields[key] = spin
            size_row.addWidget(spin)
            if key == 'width':
                size_row.addWidget(QLabel('×'))
        creator_form.addRow('点阵尺寸', size_row)
        for label_text, key, value, limits in [
                ('字号 px', 'pixel_size', self.active_resource().pixel_size, (1, 512)),
                ('黑白阈值', 'threshold', self.active_resource().threshold, (0, 255)),
                ('边缘粗细', 'weight', self.active_resource().weight, (-100, 100))]:
            spin = QSpinBox()
            spin.setRange(*limits)
            spin.setValue(value)
            self.creator_fields[key] = spin
            creator_form.addRow(label_text, spin)
        smoothing = QDoubleSpinBox()
        smoothing.setRange(0, 3)
        smoothing.setSingleStep(0.05)
        smoothing.setDecimals(2)
        smoothing.setValue(float(self.active_resource().smoothing))
        self.creator_fields['smoothing'] = smoothing
        creator_form.addRow('边缘平滑', smoothing)
        text_action = QHBoxLayout()
        self.button('添加文字对象', self.add_text_object, text_action)
        creator_form.addRow(text_action)
        self.creator_image_path = QLineEdit()
        self.creator_image_path.setPlaceholderText('尚未选择图片文件')
        image_file_row = QHBoxLayout()
        image_file_row.addWidget(self.creator_image_path, 1)
        self.button('选择图片…', self.choose_creator_image, image_file_row)
        creator_form.addRow('图片文件', image_file_row)
        fit = QComboBox()
        for text, data in [('等比留边', 'contain'), ('等比裁剪', 'cover'), ('拉伸填满', 'stretch')]:
            fit.addItem(text, data)
        self.creator_fields['fit'] = fit
        creator_form.addRow('缩放', fit)
        image_flags = QHBoxLayout()
        for text, key in [('抖动', 'dither'), ('平滑', 'smooth'), ('反色', 'invert')]:
            check = QCheckBox(text)
            self.creator_fields[key] = check
            image_flags.addWidget(check)
        creator_form.addRow(image_flags)
        image_action = QHBoxLayout()
        self.button('添加图片对象', self.add_image_object, image_action)
        creator_form.addRow(image_action)
        self.property_layout.addWidget(creator_group)

        object_library_title = QLabel('2  对象库')
        object_library_title.setObjectName('section')
        self.property_layout.addWidget(object_library_title)
        self.object_search = QLineEdit()
        self.object_search.setPlaceholderText('搜索对象名称、文字或文件名…')
        self.object_search.setClearButtonEnabled(True)
        self.object_search.textChanged.connect(self.filter_objects)
        self.property_layout.addWidget(self.object_search)
        self.object_kind_filter = QComboBox()
        self.object_kind_filter.addItem('全部对象', 'all')
        self.object_kind_filter.addItem('文字对象', 'text')
        self.object_kind_filter.addItem('图片对象', 'image')
        self.object_kind_filter.currentIndexChanged.connect(self.filter_objects)
        self.property_layout.addWidget(self.object_kind_filter)
        self.resources = ObjectList(self.active_resource)
        self.resources.setMinimumHeight(86)
        self.resources.setMaximumHeight(170)
        self.resources.currentRowChanged.connect(self.select_resource)
        self.resources.itemDoubleClicked.connect(self.edit_selected_resource)
        self.property_layout.addWidget(self.resources)
        object_buttons = QHBoxLayout()
        self.button('编辑对象', self.edit_selected_resource, object_buttons)
        self.button('加入布局', self.add_layout_glyph, object_buttons)
        self.button('复制对象', self.duplicate_resource, object_buttons)
        self.button('重命名', self.rename_resource, object_buttons)
        self.property_layout.addLayout(object_buttons)
        object_delete = self.button('删除对象…', self.delete_resource, self.property_layout)
        object_delete.setToolTip('有布局引用时显示引用数量；确认后同时删除这些实例。')
        inspector_title = QLabel('3  属性检查器 · 当前对象')
        inspector_title.setObjectName('section')
        self.property_layout.addWidget(inspector_title)
        _, form = self.group('点阵尺寸')
        dimensions = QHBoxLayout()
        dimensions.addWidget(self.make_field('width', (1, 512)))
        dimensions.addWidget(QLabel('×'))
        dimensions.addWidget(self.make_field('height', (1, 512)))
        dimensions.addWidget(QLabel('px'))
        form.addRow('宽 × 高', dimensions)
        self.size_preset = QComboBox()
        self.size_preset.addItem('自定义尺寸', None)
        for width, height in [(8, 16), (12, 12), (16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 64)]:
            self.size_preset.addItem(f'{width} × {height}', (width, height))
        self.size_preset.activated.connect(self.apply_size)
        form.addRow('常用尺寸', self.size_preset)

        self.font_group, form = self.group('文字与字体')
        form.addRow(self.muted('输入需要取模的文字；自动去重，保留空格字距'))
        self.rfields['text'] = self.make_field('text', 'multiline')
        self.rfields['text'].setPlaceholderText('输入需要取模的文字…')
        self.rfields['text'].setMinimumHeight(82)
        self.rfields['text'].setMaximumHeight(100)
        self.rfields['text'].textChanged.connect(self.input_text_changed)
        form.addRow(self.rfields['text'])
        text_tools = QHBoxLayout()
        self.font_import_button = self.button('导入文本…', self.import_text, text_tools)
        self.button('+ 数字', self.add_digits, text_tools)
        form.addRow(text_tools)
        self.add_field(form, '补充字符', 'extra_text', 'text').setPlaceholderText('可选，默认不添加')
        self.system_fonts = QComboBox()
        self.system_fonts.setEditable(True)
        self.system_fonts.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.system_fonts.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.system_fonts.setMinimumContentsLength(10)
        self.system_fonts.addItem('选择 / 搜索系统字体…', '')
        labels = {'msyh': '微软雅黑', 'msyhbd': '微软雅黑 粗体', 'msyhl': '微软雅黑 细体',
                  'simsun': '宋体', 'simhei': '黑体', 'simkai': '楷体', 'simfang': '仿宋',
                  'segoeui': 'Segoe UI', 'arial': 'Arial', 'consola': 'Consolas'}
        font_dir = Path('C:/Windows/Fonts')
        if font_dir.is_dir():
            paths = sorted(font_dir.iterdir(), key=lambda p: (p.stem.lower() not in labels, p.name.lower()))
            for path in paths:
                if path.suffix.lower() in ('.ttf', '.otf', '.ttc'):
                    self.system_fonts.addItem(labels.get(path.stem.lower(), path.stem), str(path))
                    self.system_fonts.setItemData(self.system_fonts.count()-1, path.name, Qt.ItemDataRole.ToolTipRole)
        self.system_fonts.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.system_fonts.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.system_fonts.activated.connect(self.system_font_selected)
        font_row = QHBoxLayout()
        font_row.addWidget(self.system_fonts, 1)
        self.button('文件…', self.choose_font, font_row)
        form.addRow('字体', font_row)
        self.font_source = self.muted('')
        form.addRow(self.font_source)
        self.add_field(form, '字号 px', 'pixel_size', (1, 512))
        self.add_field(form, '英文 / 数字按字宽排版', 'proportional', 'bool')
        self.rfields['proportional'].setToolTip('开启后按字体实际字距排列英文、数字；点阵单元尺寸保持不变。')

        self.image_group, form = self.group('图片转换')
        self.add_field(form, '图片', 'image_path', 'text')
        self.image_import_button = self.button('选择 PNG / BMP / JPEG…', self.choose_image)
        form.addRow(self.image_import_button)
        self.add_field(form, '缩放', 'fit', [('等比留边', 'contain'), ('等比裁剪', 'cover'), ('拉伸填满', 'stretch')])
        self.add_field(form, '抖动', 'dither', 'bool')
        self.add_field(form, '平滑缩放', 'smooth', 'bool')
        self.add_field(form, '图片反色', 'invert', 'bool')
        self.effects_group, form = self.group('资源统一调节 · 单字可独立覆盖')
        self.effects_sliders = {}
        for label, key, limits, tip in [
            ('黑白阈值', 'threshold', (0, 255), '文字：越低笔画越饱满；图片：越高保留的深色越多。默认128。'),
            ('背景容差', 'tolerance', (0, 255), '忽略与背景相差不超过此灰度值的浅色，0为关闭。提高后可消除浅灰底或浅色边缘；通常需高于阈值差才明显。'),
            ('边缘平滑', 'smoothing', (0, 3), '灰度平滑以0.05像素为步进。16像素小字建议0～0.30；值越大越容易丢失结构。'),
            ('去除杂点', 'despeckle', (0, 16), '移除面积不超过此值的八邻接独立色块，0关闭；可能移除句点等细节。'),
            ('边缘粗细微调', 'weight', (-100, 100), '温和调整非空白边缘的灰度，正数略加粗，负数略收细；建议每次1～5。'),
            ('整像素粗细', 'stroke', (-2, 2), '旧版粗调：一次增减整圈像素。16像素小字慎用，推荐使用上方边缘粗细微调。'),
        ]:
            row = QHBoxLayout()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 60) if key == 'smoothing' else slider.setRange(*limits)
            slider.setToolTip(tip)
            slider.setAccessibleName(label)
            if key == 'smoothing':
                spin = QDoubleSpinBox()
                spin.setRange(*limits)
                spin.setDecimals(2)
                spin.setSingleStep(0.05)
                spin.valueChanged.connect(self.mark_changed)
                self.rfields[key] = spin
            else:
                spin = self.make_field(key, limits)
            spin.setParent(self)
            spin.ensurePolished()
            spin.setFixedWidth(max(88, spin.fontMetrics().horizontalAdvance('-100' if key != 'smoothing' else '0.00') + 34))
            spin.setAccessibleName(label)
            spin.setToolTip(tip)
            if key == 'smoothing':
                spin.valueChanged.connect(lambda value, target=slider: target.setValue(round(value * 20)))
                slider.valueChanged.connect(lambda value, target=spin: target.setValue(value / 20))
            else:
                spin.valueChanged.connect(slider.setValue)
                slider.valueChanged.connect(spin.setValue)
            self.effects_sliders[key] = slider
            row.addWidget(slider, 1)
            row.addWidget(spin)
            form.addRow(label, row)
        form.addRow(self.muted('统一参数作用于当前资源。结构不完整的字请选中后用“仅调当前字”；小步变化不一定改变单色点阵。'))
        self.reset_effects_button = self.button('重置效果参数', self.reset_effects)
        form.addRow(self.reset_effects_button)
        self.glyph_adjust_input_button = self.button('仅调当前字…', self.adjust_current_glyph)
        form.addRow(self.glyph_adjust_input_button)
        self.property_scroll.setWidget(properties)
        # Continue appending the detailed settings to the same scroll container.
        self.property_tabs.addTab(self.property_scroll, '全部设置')
        basic_layout = self.property_layout
        self.font_details, form = self.group('字体与字形微调')
        self.add_field(form, '资源名称', 'name', 'text')
        self.add_field(form, '字体文件', 'font_path', 'text')
        self.add_field(form, '字体集合索引', 'font_index', (0, 100))
        self.add_field(form, '基线 y', 'baseline', (-512, 1024))
        self.add_field(form, '水平偏移', 'offset_x', (-512, 512))
        self.add_field(form, '垂直偏移', 'offset_y', (-512, 512))
        self.add_field(form, '字符间距', 'spacing', (-128, 128))
        self.add_field(form, 'Unicode 排序', 'sort', 'bool')
        self.image_details, form = self.group('图片微调')
        self.add_field(form, '透明底灰度', 'background', (0, 255))
        self.add_field(form, '旋转', 'rotation', [('0°', 0), ('90°', 90), ('180°', 180), ('270°', 270)])
        self.add_field(form, '水平镜像', 'mirror_x', 'bool')
        self.add_field(form, '垂直镜像', 'mirror_y', 'bool')
        self.crop = QLineEdit()
        self.crop.setPlaceholderText('留空，或依次填写：左,上,右,下')
        self.crop.textEdited.connect(self.mark_changed)
        form.addRow('源图裁剪', self.crop)
        self.layout_group, form = self.group('取模排列')
        self.lfields = {}
        for label, key, options in [
            ('扫描', 'mode', [('纵向8点分页', 'page'), ('逐行', 'row'), ('逐列', 'column')]),
            ('首点位序', 'bit_order', [('最低位 LSB', 'lsb'), ('最高位 MSB', 'msb')]),
            ('补位值', 'pad_bit', [('0', 0), ('1', 1)]),
        ]:
            widget = QComboBox()
            for text, data in options:
                widget.addItem(text, data)
            widget.currentIndexChanged.connect(self.mark_changed)
            self.lfields[key] = widget
            form.addRow(label, widget)
        for label, key in [('x 从右到左', 'reverse_x'), ('y 从下到上', 'reverse_y'), ('亮点存0（阳码）', 'active_low'), ('行/列按字节补齐', 'align')]:
            widget = QCheckBox()
            widget.toggled.connect(self.mark_changed)
            self.lfields[key] = widget
            form.addRow(label, widget)
        preset_row = QHBoxLayout()
        self.button('保存预设', self.save_layout_preset, preset_row)
        self.button('载入预设', self.open_layout_preset, preset_row)
        self.property_layout.addLayout(preset_row)
        self.button('清除当前资源手工修改…', self.clear_overrides, self.property_layout)
        basic_layout.addStretch()
        self.property_layout = basic_layout
        self.auto_preview = QCheckBox('自动预览（停止输入后更新）')
        self.auto_preview.setChecked(True)
        self.auto_preview.toggled.connect(self.auto_preview_toggled)
        left_layout.addWidget(self.auto_preview)
        self.generate_button = self.button('生成 / 检查   F5', self.generate, left_layout)
        self.generate_button.setObjectName('primary')
        split.addWidget(left)

        # The selected glyph and actual display are visible together.
        center = QWidget()
        center.setMinimumWidth(350)
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(7)
        glyph_card = self.panel()
        glyph_layout = QVBoxLayout(glyph_card)
        glyph_layout.setContentsMargins(10, 8, 10, 8)
        glyph_header = QHBoxLayout()
        self.glyph_count = QLabel('高级字形编辑 · 需双击对象或明确进入')
        self.glyph_count.setObjectName('section')
        glyph_header.addWidget(self.glyph_count)
        self.glyph_search = QLineEdit()
        self.glyph_search.setPlaceholderText('查找字符 / U+码点')
        self.glyph_search.setClearButtonEnabled(True)
        self.glyph_search.setMaximumWidth(185)
        self.glyph_search.textChanged.connect(self.filter_glyphs)
        glyph_header.addWidget(self.glyph_search, 1)
        glyph_layout.addLayout(glyph_header)
        self.glyphs = GlyphList(self.active_resource)
        self.glyphs.setViewMode(QListWidget.ViewMode.IconMode)
        self.glyphs.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.glyphs.setMovement(QListWidget.Movement.Static)
        self.glyphs.setIconSize(QSize(28, 28))
        self.glyphs.setGridSize(QSize(54, 57))
        self.glyphs.setMinimumHeight(70)
        self.glyphs.setMaximumHeight(130)
        self.glyphs.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.glyphs.currentRowChanged.connect(self.show_glyph)
        # Double click is explicit content editing and never creates a layout instance.
        self.glyphs.itemDoubleClicked.connect(self.edit_selected_object)
        glyph_layout.addWidget(self.glyphs)
        center_layout.addWidget(glyph_card)
        self.center_split = QSplitter(Qt.Orientation.Vertical)
        self.center_split.setChildrenCollapsible(False)
        center_layout.addWidget(self.center_split, 1)
        self.canvas_tabs = QTabWidget()
        edit_page = QWidget()
        edit_layout = QVBoxLayout(edit_page)
        edit_layout.setContentsMargins(8, 8, 8, 6)
        self.editor_title = QLabel('当前字形')
        self.editor_title.setObjectName('section')
        edit_layout.addWidget(self.editor_title)
        self.edit_controls = QWidget()
        tools = QHBoxLayout(self.edit_controls)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(4)
        self.undo_button = self.button('撤销', self.undo, tools)
        self.redo_button = self.button('恢复撤销', self.redo, tools)
        self.redo_button.setToolTip('恢复刚才被撤销的字形编辑（Ctrl+Y）。')
        self.button('恢复原始', self.reset_glyph, tools)
        self.glyph_adjust_button = self.button('仅调当前字…', self.adjust_current_glyph, tools)
        self.glyph_place_button = self.button('加入布局', self.add_layout_glyph, tools)
        tools.addStretch()
        self.select_mode = QCheckBox('选区')
        self.select_mode.toggled.connect(lambda value: setattr(self.canvas, 'selection_mode', value))
        tools.addWidget(self.select_mode)
        self.eraser = QCheckBox('橡皮')
        self.eraser.toggled.connect(lambda value: setattr(self.canvas, 'eraser', value))
        tools.addWidget(self.eraser)
        edit_layout.addWidget(self.edit_controls)
        self.canvas = PixelCanvas()
        self.canvas.edited.connect(self.edit_pixels)
        self.canvas.hovered.connect(self.locate_pixel)
        edit_layout.addWidget(self.canvas, 1)
        view_row = QHBoxLayout()
        self.grid_check = QCheckBox('网格')
        self.grid_check.setChecked(True)
        self.grid_check.toggled.connect(self.toggle_grid)
        view_row.addWidget(self.grid_check)
        self.baseline_check = QCheckBox('基线')
        self.baseline_check.setChecked(True)
        self.baseline_check.toggled.connect(self.toggle_baseline)
        view_row.addWidget(self.baseline_check)
        view_row.addStretch()
        self.canvas_zoom = QComboBox()
        for text, value in [('适应画布', None), ('4×', 4), ('8×', 8), ('16×', 16), ('24×', 24), ('32×', 32)]:
            self.canvas_zoom.addItem(text, value)
        self.canvas_zoom.currentIndexChanged.connect(self.change_canvas_zoom)
        view_row.addWidget(self.canvas_zoom)
        edit_layout.addLayout(view_row)
        self.transform_controls = QWidget()
        transform_layout = QVBoxLayout(self.transform_controls)
        transform_layout.setContentsMargins(0, 0, 0, 0)
        transform_layout.setSpacing(4)
        for operations in [[('反色', 'invert'), ('水平镜像', 'mirror_x'), ('垂直镜像', 'mirror_y'), ('旋转180°', 'rotate')],
                           [('←', 'left'), ('→', 'right'), ('↑', 'up'), ('↓', 'down'), ('清空', 'clear')]]:
            row = QHBoxLayout()
            row.setSpacing(4)
            for text, operation in operations:
                button = self.button(text, lambda op=operation: self.transform(op), row)
                button.setToolTip('只修改当前字形；有选区时只修改选中区域')
            transform_layout.addLayout(row)
        edit_layout.addWidget(self.transform_controls)
        self.position_label = self.muted('左键画点 · 右键擦除 · 修改仅作用于当前字形')
        edit_layout.addWidget(self.position_label)
        self.canvas_tabs.addTab(edit_page, '字形编辑')
        self.original = QLabel('选择图片资源后显示原图')
        self.original.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.original.setMinimumSize(100, 100)
        self.canvas_tabs.addTab(self.original, '源图片')
        self.center_split.addWidget(self.canvas_tabs)
        output_card = self.panel()
        output_layout = QVBoxLayout(output_card)
        output_layout.setContentsMargins(5, 5, 5, 5)
        output_header = QHBoxLayout()
        self.output_toggle = QToolButton()
        self.output_toggle.setText('收起数据面板')
        self.output_toggle.setCheckable(True)
        self.output_toggle.setChecked(True)
        self.output_toggle.toggled.connect(self.toggle_outputs)
        output_header.addWidget(self.output_toggle)
        output_header.addStretch()
        self.scan_button = self.button('扫描顺序', self.toggle_scan, output_header)
        from PySide6.QtWidgets import QMenu
        scan_menu = QMenu(self.scan_button)
        scan_menu.addAction('逐像素扫描定位', self.toggle_scan)
        scan_menu.addAction('动态扫描仿真…', self.show_scan_preview)
        self.scan_button.clicked.disconnect()
        self.scan_button.setMenu(scan_menu)
        self.scan_button.setToolTip('扫描定位，或打开带暂停、调速的动态写入仿真。')
        self.recovery_button = self.button('处理修改冲突…', self.recover_overrides, output_header)
        self.recovery_button.setToolTip('保留并确认手工像素，或只重新取模冲突字；其他字不变。')
        self.recovery_button.hide()
        self.copy_button = self.button('复制 C 数组', self.copy_code, output_header)
        self.copy_button.setObjectName('primary')
        output_layout.addLayout(output_header)
        self.output_tabs = QTabWidget()
        self.byte_list = QListWidget()
        self.byte_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.byte_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.byte_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.byte_list.currentRowChanged.connect(self.locate_byte)
        self.byte_list.setFont(QFont('Consolas', 10))
        self.output_tabs.addTab(self.byte_list, '字节')
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setObjectName('arrayCode')
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.code.setFont(QFont('Consolas', 10))
        self.output_tabs.addTab(self.code, 'C 数组')
        self.issues = QPlainTextEdit()
        self.issues.setReadOnly(True)
        self.output_tabs.addTab(self.issues, '检查结果')
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.output_tabs.addTab(self.log, '日志')
        self.output_tabs.setCurrentWidget(self.code)
        output_layout.addWidget(self.output_tabs)
        self.center_split.addWidget(output_card)
        self.center_split.setSizes([490, 150])
        self.center_split.setStretchFactor(0, 1)
        self.center_split.setStretchFactor(1, 0)
        split.addWidget(center)

        # Screen preview and export are always accessible without scrolling inputs.
        right = self.panel()
        right.setMinimumWidth(246)
        right.setMaximumWidth(330)
        right_shell = QVBoxLayout(right)
        right_shell.setContentsMargins(12, 8, 12, 4)
        right_shell.setSpacing(4)
        self.screen_settings_scroll = QScrollArea()
        self.screen_settings_scroll.setWidgetResizable(True)
        self.screen_settings_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.screen_settings_scroll.setFrameStyle(0)
        settings = QWidget()
        settings.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        right_layout = QVBoxLayout(settings)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.screen_settings_scroll.setWidget(settings)
        right_shell.addWidget(self.screen_settings_scroll, 1)
        title = QLabel('4  屏幕布局 / 预览')
        title.setObjectName('section')
        right_layout.addWidget(title)
        preview_row = QHBoxLayout()
        self.preview_target = QComboBox()
        self.preview_target.addItems(['整屏排版', '当前字形', 'OLED 自由布局'])
        self.preview_target.currentIndexChanged.connect(self.preview_mode_changed)
        preview_row.addWidget(self.preview_target, 1)
        self.screen_zoom = QComboBox()
        for text, value in [('适应面板', None), ('1×', 1), ('2×', 2), ('4×', 4)]:
            self.screen_zoom.addItem(text, value)
        self.screen_zoom.currentIndexChanged.connect(self.change_screen_zoom)
        preview_row.addWidget(self.screen_zoom)
        right_layout.addLayout(preview_row)
        self.screen = LayoutCanvas()
        self.screen.setMinimumSize(110, 90)
        self.screen.setMaximumHeight(185)
        right_layout.addWidget(self.screen)
        self.screen_info = self.muted('128×64 · 方形像素，等比显示')
        right_layout.addWidget(self.screen_info)
        process_row = QHBoxLayout()
        self.refresh_process_button = self.button('刷新过程…', self.show_refresh_preview, process_row)
        right_layout.addLayout(process_row)
        self.preview_follow = QCheckBox('排版跟随输入文字')
        self.preview_follow.toggled.connect(self.follow_preview_changed)
        right_layout.addWidget(self.preview_follow)
        self.preview_text = QPlainTextEdit(self.project.preview_text)
        self.preview_text.setPlaceholderText('输入屏幕上要显示的文字')
        self.preview_text.setMinimumHeight(56)
        self.preview_text.setMaximumHeight(70)
        self.preview_text.textChanged.connect(self.preview_changed)
        right_layout.addWidget(self.preview_text)
        screen_options = QHBoxLayout()
        self.preview_align = QComboBox()
        self.preview_align.addItems(['左对齐', '居中', '右对齐'])
        self.preview_align.currentIndexChanged.connect(self.update_screen)
        screen_options.addWidget(self.preview_align)
        self.screen_w, self.screen_h = QSpinBox(), QSpinBox()
        for widget in (self.screen_w, self.screen_h):
            widget.setRange(1, 512)
            widget.setMaximumWidth(80)
            widget.setToolTip('自定义单色像素尺寸；输入后点击“应用自定义”。')
        screen_options.addWidget(self.screen_w)
        screen_options.addWidget(QLabel('×'))
        screen_options.addWidget(self.screen_h)
        self.button('应用自定义', self.apply_custom_screen_size, screen_options)
        right_layout.addLayout(screen_options)
        self.screen_size_preset = QComboBox()
        for label, size in [('选择单色 OLED 配置', None), ('128×32（常见 0.91 英寸）', (128, 32)),
                            ('128×64（常见 0.96 / 1.3 英寸）', (128, 64))]:
            self.screen_size_preset.addItem(label, size)
        self.screen_size_preset.activated.connect(self.apply_screen_size)
        self.screen_size_preset.setToolTip('英寸仅作常见尺寸参考，不代表控制器；导出仍只生成数组。')
        right_layout.addWidget(self.screen_size_preset)
        self.make_layout_controls(right_layout)
        self.include_preview_button = self.button('把排版文字加入取模字符', self.include_preview_text, right_layout)
        self.include_preview_button.setToolTip('预览提示缺字时，将这些字加入左侧字符集并重新生成')
        self.notice = QLabel('自动预览已开启，修改左侧参数即可查看效果。')
        self.notice.setObjectName('notice')
        self.notice.setWordWrap(True)
        right_layout.addWidget(self.notice)
        right_layout.addStretch(1)
        export_title = QLabel('5  导出')
        export_title.setObjectName('section')
        right_shell.addWidget(export_title)
        self.preset_combo = QComboBox()
        for name in PRESETS:
            self.preset_combo.addItem(name)
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(10)
        self.preset_combo.activated.connect(self.apply_preset)
        self.preset_combo.setToolTip('选择取模排列。名称说明字节规则，不代表所有屏幕驱动通用。')
        right_shell.addWidget(self.preset_combo)
        self.export_target = QComboBox()
        self.export_target.addItems(['资源包（兼容格式）', 'u8g2 压缩字体（需本地 bdfconv）',
                                     '字体 / 图片 C 数组（独立）', '页面 C 数组（整页）',
                                     '页面 C 数组（分部件＋坐标）'])
        self.export_target.setToolTip('字体和图片输出独立数组；页面选项使用 OLED 自由布局，只生成静态数组和坐标注释。')
        self.export_target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.export_target.setMinimumContentsLength(10)
        self.export_target.setCurrentIndex(2)
        self.export_target.currentIndexChanged.connect(self.change_export_target)
        right_shell.addWidget(self.export_target)
        self.export_details_toggle = QToolButton()
        self.export_details_toggle.setText('索引与代码设置 ▸')
        self.export_details_toggle.setCheckable(True)
        self.export_details_toggle.toggled.connect(self.toggle_export_details)
        right_shell.addWidget(self.export_details_toggle)
        self.export_group = QWidget()
        form = QFormLayout(self.export_group)
        form.setContentsMargins(0, 0, 0, 0)
        self.symbol = QLineEdit()
        self.symbol.textEdited.connect(self.mark_changed)
        form.addRow('C 符号', self.symbol)
        self.encoding = QComboBox()
        for label, value in [('Unicode', 'unicode'), ('GB2312', 'gb2312'), ('GBK', 'gbk')]:
            self.encoding.addItem(label, value)
        self.encoding.currentIndexChanged.connect(self.mark_changed)
        form.addRow('索引', self.encoding)
        self.template = QComboBox()
        for label, value in [('标准 C', 'standard'), ('C51 code', 'c51'), ('C + 汇编', 'asm'), ('C + 自定义', 'custom')]:
            self.template.addItem(label, value)
        self.template.currentIndexChanged.connect(self.mark_changed)
        form.addRow('模板', self.template)
        self.custom_template = QPlainTextEdit()
        self.custom_template.setMaximumHeight(65)
        self.custom_template.setToolTip('占位符：{name}、{data}；字面大括号使用 {{ 和 }}')
        self.custom_template.textChanged.connect(self.mark_changed)
        form.addRow(self.custom_template)
        self.template.currentIndexChanged.connect(lambda: self.custom_template.setVisible(self.template.currentData() == 'custom'))
        right_shell.addWidget(self.export_group)
        self.export_group.hide()
        self.export_button = self.button('导出文件…   Ctrl+E', self.export_selected, right_shell)
        self.export_button.setObjectName('primary')
        self.export_info = self.muted('错误会阻止导出；警告需确认。')
        right_shell.addWidget(self.export_info)
        split.addWidget(right)
        split.setSizes([300, 660, 280])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        self.setCentralWidget(self.body)
        self.statusBar().showMessage('就绪 · 本地离线处理')
        for shortcut, callback in [('Ctrl+Z', self.undo), ('Ctrl+Y', self.redo), ('Ctrl+Shift+S', lambda: self.save(force_path=True))]:
            action = QAction(self)
            action.setShortcut(shortcut)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            self.addAction(action)

    def group(self, title):
        group = QGroupBox(title)
        form = QFormLayout(group)
        form.setSpacing(7)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.property_layout.addWidget(group)
        return group, form

    def make_field(self, key, kind):
        if kind == 'text':
            widget = QLineEdit()
            widget.textEdited.connect(self.mark_changed)
        elif kind == 'multiline':
            widget = QPlainTextEdit()
            widget.textChanged.connect(self.mark_changed)
        elif kind == 'bool':
            widget = QCheckBox()
            widget.toggled.connect(self.mark_changed)
        elif isinstance(kind, tuple):
            widget = QSpinBox()
            widget.setRange(*kind)
            widget.valueChanged.connect(self.mark_changed)
        else:
            widget = QComboBox()
            for text, data in kind:
                widget.addItem(text, data)
            widget.currentIndexChanged.connect(self.mark_changed)
        self.rfields[key] = widget
        return widget

    def add_field(self, form, label, key, kind):
        widget = self.make_field(key, kind)
        form.addRow(label, widget)
        return widget

    def apply_size(self, index):
        size = self.size_preset.itemData(index)
        if not size:
            return
        width, height = size
        self.loading = True
        self.rfields['width'].setValue(width)
        self.rfields['height'].setValue(height)
        if is_text_kind(self.active_resource().kind):
            self.rfields['pixel_size'].setValue(max(1, min(width, height)-2))
            self.rfields['baseline'].setValue(max(1, height-2))
        self.loading = False
        self.mark_changed()

    def add_digits(self):
        widget = self.rfields['extra_text']
        text = widget.text()
        widget.setText(text+''.join(char for char in '0123456789' if char not in text+self.rfields['text'].toPlainText()))
        self.mark_changed()

    def input_text_changed(self):
        if not self.loading and self.preview_follow.isChecked():
            self.set_follow_text()

    def set_follow_text(self):
        self._following_preview = True
        try:
            self.preview_text.setPlainText(self.rfields['text'].toPlainText())
        finally:
            self._following_preview = False

    def follow_preview_changed(self, enabled):
        if enabled and not self.loading:
            self.set_follow_text()

    def include_preview_text(self):
        text = self.rfields['text'].toPlainText()
        additions = ''.join(dict.fromkeys(c for c in self.preview_text.toPlainText() if c not in text and c not in '\r\n\t'))
        if additions:
            self.rfields['text'].setPlainText(text+additions)
        self.generate()

    def filter_glyphs(self, text=''):
        query = self.glyph_search.text().strip().lower()
        for index in range(self.glyphs.count()):
            item = self.glyphs.item(index)
            item.setHidden(bool(query) and query not in item.toolTip().lower())
        current = self.glyphs.currentItem()
        if current is None or current.isHidden():
            for index in range(self.glyphs.count()):
                if not self.glyphs.item(index).isHidden():
                    self.glyphs.setCurrentRow(index)
                    break
            else:
                self.glyphs.setCurrentRow(-1)
        visible = sum(not self.glyphs.item(i).isHidden() for i in range(self.glyphs.count()))
        self.glyph_count.setText(f'高级字形编辑 · {visible} / {self.glyphs.count()}' if query else f'高级字形编辑 · {self.glyphs.count()} 个字形')

    @staticmethod
    def glyph_icon(glyph):
        image = QImage(glyph.width or 1, glyph.height or 1, QImage.Format.Format_RGB32)
        image.fill(0xFFFFFFFF)
        for y, row in enumerate(glyph.pixels):
            for x, on in enumerate(row):
                if on:
                    image.setPixel(x, y, 0xFF514765)
        return QIcon(QPixmap.fromImage(image).scaled(28, 28, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))

    def toggle_grid(self, enabled):
        self.canvas.grid = enabled
        self.canvas.update()

    def toggle_baseline(self, enabled):
        self.canvas.show_baseline = enabled
        self.canvas.update()

    def change_canvas_zoom(self, *args):
        self.canvas.fit_to_view = self.canvas_zoom.currentData() is None
        if not self.canvas.fit_to_view:
            self.canvas.zoom = self.canvas_zoom.currentData()
        self.canvas.update()

    def change_screen_zoom(self, *args):
        self.screen.fit_to_view = self.screen_zoom.currentData() is None
        if not self.screen.fit_to_view:
            self.screen.zoom = self.screen_zoom.currentData()
        self.screen.update()
    def toggle_outputs(self, visible):
        self.output_tabs.setVisible(visible)
        self.output_toggle.setText('收起数据面板' if visible else '展开字节 / C 数组 / 检查')
        self.center_split.setSizes([520, 150] if visible else [660, 42])

    def reveal_output(self, widget):
        self.output_toggle.setChecked(True)
        self.output_tabs.setCurrentWidget(widget)

    def toggle_export_details(self, visible):
        self.export_group.setVisible(visible)
        self.export_details_toggle.setText('索引与代码设置 ▾' if visible else '索引与代码设置 ▸')
        self.custom_template.setVisible(self.template.currentData() == 'custom')

    def navigate_section(self, section):
        self.nav_buttons[section].setChecked(True)
        if section == 'input':
            self.property_tabs.setCurrentIndex(0)
            widget = self.rfields['text'] if is_text_kind(self.active_resource().kind) else self.rfields['image_path']
            self.property_scroll.ensureWidgetVisible(widget)
            widget.setFocus()
        elif section == 'effects':
            self.property_tabs.setCurrentIndex(0)
            self.property_scroll.ensureWidgetVisible(self.effects_group)
            self.effects_sliders['tolerance'].setFocus()
            self.statusBar().showMessage('效果作用于当前资源；停止拖动后更新。有手工修改时请按 F5 确认。')
        elif section == 'edit':
            self.canvas_tabs.setCurrentIndex(0)
            self.canvas.setFocus()
        elif section == 'arrays':
            self.reveal_output(self.code)
            self.code.setFocus()
        elif section == 'export':
            self.export_target.setFocus()
            self.statusBar().showMessage('选择导出格式后点击“导出文件”；默认逐字 C 数组。')

    def reset_effects(self):
        self.loading = True
        try:
            for key, value in [('threshold', 128), ('tolerance', 0), ('smoothing', 0), ('weight', 0), ('despeckle', 0), ('stroke', 0)]:
                self.rfields[key].setValue(value)
        finally:
            self.loading = False
        self.mark_changed()

    def show_about(self):
        from fontstudio.ui.about import AboutDialog
        dialog = AboutDialog(self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def apply_custom_screen_size(self):
        self.switch_screen_profile(self.screen_w.value(), self.screen_h.value())

    def apply_screen_size(self, index):
        size = self.screen_size_preset.itemData(index)
        if size:
            self.switch_screen_profile(*size)
        self.screen_size_preset.setCurrentIndex(0)

    def switch_screen_profile(self, width, height):
        if (width, height) == (self.project.screen_width, self.project.screen_height):
            return True
        overflow = profile_overflow(self.project, self.result, width, height) if self.result else []
        move_inside = False
        if overflow:
            names = '、'.join(dict.fromkeys(item['name'] for item in overflow[:8]))
            answer = QMessageBox.question(
                self, '切换屏幕配置',
                f'切换到 {width}×{height} 后有 {len(overflow)} 个布局实例越界：{names}。\n'
                '“是”保留坐标并标记越界；“否”明确移回屏内；“取消”不切换。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Cancel:
                return False
            move_inside = answer == QMessageBox.StandardButton.No
            if move_inside and any(item['width'] > width or item['height'] > height for item in overflow):
                self.error('至少一个对象大于目标屏幕，无法完整移回屏内；屏幕配置保持不变。')
                return False
        if move_inside:
            before = self._layout_snapshot()
            by_id = {item['instance_id']: item for item in overflow}
            for instance in self.project.screen_items:
                info = by_id.get(instance.id)
                if info:
                    instance.x = max(0, min(width - info['width'], instance.x))
                    instance.y = max(0, min(height - info['height'], instance.y))
            self._remember_layout(before)
        self.project.screen_width = width
        self.project.screen_height = height
        self.project.screen_profile = screen_profile_for(width, height)
        self.loading = True
        try:
            self.screen_w.setValue(width)
            self.screen_h.setValue(height)
        finally:
            self.loading = False
        self.mark_changed()
        return True

    def change_export_target(self, *args):
        if not self.result:
            return
        self.refresh_outputs()
        if self.stale:
            self.export_info.setText('当前显示旧结果；更新并检查后可导出。')

    def export_selected(self):
        if self.export_target.currentIndex() == 1:
            self.export_u8g2()
        else:
            mode = {3: 'page', 4: 'parts'}.get(self.export_target.currentIndex())
            self.export(per_glyph=self.export_target.currentIndex() == 2, array_mode=mode)

    def copy_code(self):
        if self.stale or not self.result or self.result.errors:
            self.error('请先生成没有错误的资源，再复制 C 数组。')
            return
        if self.code.toPlainText().startswith('导出已阻止：'):
            self.error(self.code.toPlainText())
            return
        if not self.code.toPlainText():
            self.statusBar().showMessage('还没有字模；输入文字或导入图片后生成。')
            return
        QApplication.clipboard().setText(self.code.toPlainText())
        self.reveal_output(self.code)
        self.statusBar().showMessage('C 数组已复制；可直接粘贴到 C 源文件，不依赖项目头文件。')

    def auto_preview_toggled(self, enabled):
        if enabled and self.stale:
            self.preview_timer.start()
        elif not enabled:
            self.preview_timer.stop()

    def auto_generate(self):
        if not self.auto_preview.isChecked() or not self.stale:
            return
        if self.job or any(slider.isSliderDown() for slider in self.effects_sliders.values()):
            self.preview_timer.start()
            return
        resource = self.active_resource()
        if resource and resource.overrides:
            candidate = deepcopy(resource)
            for key, widget in self.rfields.items():
                setattr(candidate, key, self.value(widget))
            if (any(candidate.signature(key) != resource.signature(key) for key in resource.overrides)
                    or candidate.font_path != resource.font_path
                    or candidate.image_path != resource.image_path
                    or self._reselected_sources):
                self.notice.setText('当前有手工修改。请按 F5，确认如何处理旧修改后再更新参数。')
                return
        self.generate()

    def update_font_display(self):
        path = self.rfields['font_path'].text()
        self.font_source.setText(Path(path).name if path else '尚未选择字体')
        self.font_source.setToolTip(path)
        index = next((i for i in range(1, self.system_fonts.count())
                      if str(self.system_fonts.itemData(i)).replace('\\', '/').lower() == path.replace('\\', '/').lower()), -1)
        self.system_fonts.setCurrentIndex(index)
        if index < 0:
            self.system_fonts.setEditText(Path(path).stem if path else '')
