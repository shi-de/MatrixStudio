"""Presentation-only composition for the independent v3 workbench."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QFormLayout, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget, QStyle)
from .v3_home import Sidebar, TransitionLayer
from .v3_icons import app_icon
from .v3_icons import icon


class Section(QWidget):
    def __init__(self, title, *, states=None, key=None, expanded=True):
        super().__init__()
        self.setObjectName("propertySection")
        self.states, self.key = states, key or title
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 3, 0, 3)
        box.setSpacing(4)
        self.toggle = QToolButton()
        self.toggle.setObjectName("sectionToggle")
        self.toggle.setText(title.replace(" · ", "\n") if len(title) > 16 else title)
        self.toggle.setToolTip(title)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(states.get(self.key, expanded) if states is not None else expanded)
        self.body = QWidget()
        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(4, 3, 4, 5)
        self.content.setSpacing(6)
        box.addWidget(self.toggle)
        box.addWidget(self.body)
        self.toggle.toggled.connect(self._toggle)
        self._toggle(self.toggle.isChecked())

    def _toggle(self, checked):
        self.body.setVisible(checked)
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        if self.states is not None:
            self.states[self.key] = checked


def _empty(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
        elif item.layout():
            _empty(item.layout())


def _add(layout, widget):
    layout.addWidget(widget)
    widget.show()


def persistent_controls(w):
    return (w.edit_button, w.place_button, w.advanced_button, w.image_pixels_button,
            w.image_processing_button)


def prepare_inspector(w):
    # Inspector contents are rebuilt on document changes; commands retain identity.
    for control in persistent_controls(w):
        control.hide()
        control.setParent(w._command_parking)


def install(w):
    w._section_states = {}
    w._command_parking = QWidget(w)
    w.setMinimumSize(850, 560)
    w.setWindowIcon(app_icon())
    root = w.centralWidget().layout()
    old_top = root.takeAt(0).layout()
    _empty(old_top)
    root.removeWidget(w.workbench_toolbar)
    w.workbench_toolbar.hide()
    # Reuse the existing toolbar layout rather than connecting commands again.
    top = w.workbench_toolbar.layout()
    _empty(top)
    create = QToolButton()
    create.setText("新建")
    create.setIcon(icon("new"))
    create.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    create.setMenu(w.create_menu)
    create.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    top.addWidget(create)
    w.create_tool = create
    for title, glyph in (("打开项目", "open"), ("保存项目", "save")):
        button = next(b for b in w.findChildren(QPushButton) if b.text() == title)
        button.setIcon(icon(glyph))
        _add(top, button)
    for button, glyph, tip in ((w.undo_button, "undo", "撤销 (Ctrl+Z)"),
                               (w.redo_button, "redo", "重做 (Ctrl+Y)")):
        button.setText("")
        button.setIcon(icon(glyph))
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setFixedSize(40, 38)
        _add(top, button)
    top.addStretch()
    w.workspace_caption = QLabel("OLED 布局")
    w.workspace_caption.setObjectName("scope")
    top.addWidget(w.workspace_caption)
    w.draft_indicator = QToolButton()
    w.draft_indicator.setText("草稿未提交")
    w.draft_indicator.setToolTip("返回当前草稿；切换工作区不会丢弃草稿")
    w.draft_indicator.clicked.connect(w.show_pending_editor)
    top.addWidget(w.draft_indicator)
    root.insertWidget(0, w.workbench_toolbar)
    w.workbench_toolbar.show()
    w.project_caption.setMaximumWidth(350)
    w.statusBar().addWidget(w.project_caption, 1)
    w.project_caption.show()
    w.settings_menu = w.parameters_menu
    w.animation_action = w.settings_menu.addAction("页面切换动画")
    w.animation_action.setCheckable(True)
    w.animation_action.setChecked(w.preferences.get("page_animations", True))
    w.animation_action.toggled.connect(w.set_page_animations)
    w.tabs.tabBar().hide()
    w.page_stack = QStackedWidget()
    root.removeWidget(w.vertical_split)
    w.page_stack.addWidget(w.vertical_split)
    w.navigation = Sidebar(w)
    w.page_shell = QWidget()
    shell = QHBoxLayout(w.page_shell)
    shell.setContentsMargins(0, 0, 0, 0)
    shell.setSpacing(6)
    shell.addWidget(w.navigation)
    shell.addWidget(w.page_stack, 1)
    root.insertWidget(1, w.page_shell, 1)
    w.transition = TransitionLayer(w.page_stack)
    w.tabs.currentChanged.connect(w._page_changed)
    w.center.setMinimumWidth(290)
    w.center.layout().setContentsMargins(0, 0, 0, 0)
    w.left.setMinimumWidth(180)
    w.right.setMinimumWidth(215)
    w.horizontal_split.setChildrenCollapsible(False)
    w.horizontal_split.setSizes(w.preferences.get("horizontal_splitter") or [240, 650, 300])
    w.vertical_split.setSizes(w.preferences.get("vertical_splitter") or [560, 90])
    w.horizontal_split.setStretchFactor(1, 1)
    w.horizontal_split.setStretchFactor(2, 0)
    w.centralWidget().layout().setContentsMargins(8, 6, 8, 4)
    w.centralWidget().layout().setSpacing(5)
    left = w.left.layout()
    _empty(left)
    _add(left, QLabel("资源与导航"))
    _add(left, w.search)
    w.search.setToolTip("按名称或内容搜索资源")
    w.library.setWordWrap(True)
    w.layers.setWordWrap(True)
    _add(left, w.filter_row)
    _add(left, w.library)
    left.setStretch(left.count() - 1, 3)
    resource = QToolButton()
    resource.setText("资源操作")
    resource.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    resource.setMenu(w.library_menu)
    _add(left, resource)
    _add(left, QLabel("当前页面 / 图层"))
    _add(left, w.layers)
    left.setStretch(left.count() - 1, 2)
    w.library.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    def library_menu(pos):
        item = w.library.itemAt(pos)
        if item:
            w._select("library", item.data(Qt.ItemDataRole.UserRole))
        w.library_menu.popup(w.library.viewport().mapToGlobal(pos))
    w.library.customContextMenuRequested.connect(library_menu)
    w.library.itemDoubleClicked.connect(lambda _: w.edit_selected_text() if w._selected_element().kind == "text" else w.edit_image_processing())
    w.layers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    w.layers.customContextMenuRequested.connect(lambda pos: w._show_canvas_context_menu(w.layers.viewport().mapToGlobal(pos)))
    editor = w.tabs.widget(1).widget()
    eb = editor.layout()
    eb.setContentsMargins(4, 4, 4, 4)
    _empty(eb)
    for widget in (w.edit_heading, w.edit_scope, w.image_source, w.draft_text):
        _add(eb, widget)
    w.draft_text.setMinimumHeight(85)
    w.draft_text.setMaximumHeight(120)
    w.font_section = Section("字体与字号")
    for widget in (w.font_controls, w.font_size_controls, w.font_note):
        _add(w.font_section.content, widget)
    eb.addWidget(w.font_section)
    w.creation_section = Section("排版与单元")
    for widget in (w.text_cell_controls, w.frame_controls, w.creation_wrap):
        _add(w.creation_section.content, widget)
    eb.addWidget(w.creation_section)
    w.source_section = Section("字体集合", expanded=False)
    # Separate collection identity from everyday typography controls.
    w.source_options.layout().removeWidget(w.creation_wrap)
    _add(w.source_section.content, w.source_options)
    eb.addWidget(w.source_section)
    w.image_section = Section("图片处理")
    for widget in (w.image_size_controls, w.image_draft_processing_button):
        _add(w.image_section.content, widget)
    eb.addWidget(w.image_section)
    _add(eb, w.draft_preview)
    _add(eb, w.preview_note)
    w.commit_row = QWidget()
    actions = QVBoxLayout(w.commit_row)
    actions.setContentsMargins(0, 0, 0, 0)
    primary = QHBoxLayout()
    secondary = QHBoxLayout()
    for control in (w.create_actions[0], w.image_create_place, w.apply_action):
        control.setObjectName("primary")
        _add(primary, control)
    for control in (w.create_actions[1], w.image_create_library, w.cancel_button):
        _add(secondary, control)
    actions.addLayout(primary)
    actions.addLayout(secondary)
    eb.addWidget(w.commit_row)
    eb.addStretch()
    w.new_text_button.setParent(w._command_parking)
    w.new_image_button.setParent(w._command_parking)
    w.new_text_button.hide()
    w.new_image_button.hide()
    w._draft_timer = QTimer(w)
    w._draft_timer.setInterval(200)
    w._draft_timer.timeout.connect(lambda: sync(w))
    w._draft_timer.start()
    w.setStyleSheet(w.styleSheet() + """
        QWidget#root { background: #f7f6f3; }
        QWidget#v3Sidebar { background: #ffffff; border-right: 1px solid #dfdfe6; }
        QLabel#sidebarBrand { font-size: 16px; font-weight: 700; color: #5953a0; padding: 8px 3px; }
        QToolButton#navItem { border: 0; background: transparent; text-align: left;
                              min-height: 35px; padding: 5px 7px; border-radius: 9px; }
        QToolButton#navItem:hover { background: #f0eefb; }
        QToolButton#navItem:checked { background: #e8e7f9; color: #4e4898; font-weight: 700; }
        QLabel#homeTitle { font-size: 23px; font-weight: 700; color: #272638; }
        QLabel#homeHint { color: #67677a; }
        QFrame#homeCard { background: #ffffff; border: 1px solid #dedee6; border-radius: 13px; }
        QFrame#surface { border-radius: 10px; }
    """)
    from .v3_style import style_sheet
    w.setStyleSheet(w.styleSheet() + style_sheet())
    w.cancel_button.setObjectName("danger")
    for control in w.filter_buttons.values():
        control.ensurePolished()
        control.setFixedHeight(control.sizeHint().height())
    w.cancel_button.setToolTip("明确放弃当前草稿；切换工作区不会执行此操作")
    w.apply_action.setText("应用共享文字到工程")
    w.draft_indicator.setObjectName("draftReturn")
    w.draft_indicator.setText("返回未应用草稿")
    w.edit_heading.setObjectName("pageTitle")
    w.preview_note.setObjectName("localStatus")
    w.font_note.setObjectName("localStatus")
    w.image_source.setWordWrap(True)
    w.undo_button.setAccessibleName("撤销工程修改")
    w.redo_button.setAccessibleName("重做工程修改")
    from .v3_animation_layout import install as install_animation
    install_animation(w.animation_preview)
    sync(w)


def sync(w):
    if not hasattr(w, "navigation"):
        return
    compact_editor = w.tabs.currentIndex() == 1 and w.width() < 1100
    if compact_editor != getattr(w, "_compact_inspector", False):
        if compact_editor:
            w._layout_split_sizes = w.horizontal_split.sizes()
        w.right.setVisible(not compact_editor)
        if not compact_editor:
            w.horizontal_split.setSizes(w._layout_split_sizes)
        w._compact_inspector = compact_editor
    draft = bool(w._creating or w._image_element is not None or w.session.draft)
    if not draft and w.tabs.currentIndex() == 1:
        w.tabs.setCurrentIndex(0)
    advanced = w.advanced.active
    settings_draft = w.animation_preview.has_pending_settings()
    w.draft_indicator.setVisible(draft or advanced or settings_draft)
    w.draft_indicator.setText("返回未应用草稿" if draft or advanced else "返回设置草稿")
    w.workspace_caption.setText(("OLED 布局 · 编辑草稿" if w.tabs.currentIndex() == 1 else
                                 "OLED 布局" if w.tabs.currentIndex() == 0 else
                                 "字节 / 导出" if w.tabs.currentIndex() == 2 else "动画预览"))
    text = w._image_element is None and (w._creating or w.session.draft is not None)
    w.font_section.setVisible(bool(text))
    w.creation_section.setVisible(bool(text and w._creating))
    w.source_section.setVisible(bool(text))
    w.image_section.setVisible(w._image_element is not None)
    w.draft_text.setVisible(w._image_element is None)
    w.cancel_button.setVisible(draft)


def _reparent_layout_widgets(layout, parent):
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget():
            item.widget().setParent(parent)
        elif item.layout():
            _reparent_layout_widgets(item.layout(), parent)


def finish_inspector(w, element):
    layout = w.inspector
    items = []
    while layout.count():
        items.append(layout.takeAt(0))
    section = None
    for item in items:
        widget = item.widget()
        if isinstance(widget, QLabel) and widget.objectName() == "scope":
            # The card header already names this scope; discard the duplicate label.
            title = widget.text()
            widget.deleteLater()
            section = Section(title, states=w._section_states,
                              key=title.split(" · ")[0])
            layout.addWidget(section)
            section.show()
        elif item.spacerItem():
            continue
        elif section and item.widget():
            widget = item.widget()
            widget.setParent(section.body)
            section.content.addWidget(widget)
            widget.show()
        elif section and item.layout():
            child_layout = item.layout()
            _reparent_layout_widgets(child_layout, section.body)
            child_layout.setParent(None)
            section.content.addLayout(child_layout)
        elif item.widget():
            widget = item.widget()
            layout.addWidget(widget)
        elif item.layout():
            layout.addLayout(item.layout())
    if element:
        section = Section("共享内容操作", states=w._section_states)
        layout.addWidget(section)
        section.show()
        if element.kind == "text":
            _add(section.content, w.edit_button)
            advanced = Section("高级编辑", states=w._section_states)
            layout.addWidget(advanced)
            advanced.show()
            _add(advanced.content, w.advanced_button)
        else:
            image = Section("图片处理", states=w._section_states)
            layout.addWidget(image)
            image.show()
            _add(image.content, w.image_processing_button)
            _add(image.content, w.image_pixels_button)
        _add(section.content, w.place_button)
    if w.session.selection and w.session.selection[0] == "instance":
        animation = Section("动画", states=w._section_states, expanded=False)
        button = QPushButton("编辑实例动画…")
        button.clicked.connect(lambda: w.navigate(2))
        animation.content.addWidget(button)
        layout.addWidget(animation)
        animation.show()
    layout.addStretch()
    sync(w)
