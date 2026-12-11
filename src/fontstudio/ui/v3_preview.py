"""Stage 02 native Qt review shell. No project model, rasterizer or exporter is used."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)
SCENARIOS = {
    "empty": "空白工作台", "create": "创建文本草稿", "create_image": "导入图片草稿",
    "library": "仅存入库", "selected": "选中实例", "shared": "双实例共享",
    "overflow": "文字框溢出", "draft": "共享文字草稿", "glyph": "字形点阵编辑",
    "image": "图片点阵编辑", "export": "导出检查", "failed": "导出失败",
}
DEMO = "界面演示 · 固定示例数据 · 未连接取模/保存/导出服务"
STYLE = """
QMainWindow, QWidget#root { background: #f1f4f3; }
QWidget { font-family: "Microsoft YaHei UI", "Segoe UI"; font-size: 12px; color: #25312f; }
QFrame#surface, QScrollArea, QTabWidget::pane { background: #ffffff; border: 1px solid #d8e0dd; }
QFrame#surface { border-radius: 5px; }
QFrame#demo { background: #eaf3ef; border: 1px solid #cddfd6; border-radius: 4px; }
QLabel#demoText { color: #315b4a; font-weight: 600; }
QLabel#heading { font-size: 14px; font-weight: 600; color: #202c29; }
QLabel#muted { color: #65726e; }
QLabel#scope { color: #315e4c; font-weight: 600; }
QLabel#warning { color: #9a5a22; }
QToolButton, QPushButton { min-height: 26px; background: #ffffff; border: 1px solid #cbd5d1; border-radius: 4px; padding: 3px 8px; }
QToolButton:hover, QPushButton:hover { background: #f0f5f2; border-color: #76a28e; }
QToolButton:pressed, QPushButton:pressed { background: #dceae2; }
QToolButton:checked { background: #d9eee2; border: 2px solid #347657; color: #174d32; font-weight: 600; }
QToolButton:focus { border-color: #245b43; }
QPushButton:disabled, QToolButton:disabled { color: #9ba5a1; background: #f3f5f4; border-color: #e3e8e5; }
QPushButton#primary { background: #347657; color: #ffffff; border-color: #347657; font-weight: 600; }
QPushButton#primary:hover { background: #286549; }
QPushButton#danger { color: #a33936; border-color: #dbb1ae; }
QPushButton#danger:hover { background: #fbefee; border-color: #c56e69; }
QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox { min-height: 25px; background: #ffffff; border: 1px solid #cbd5d1; border-radius: 4px; padding: 2px 5px; selection-background-color: #d6e9dd; }
QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #438064; }
QListWidget { background: #ffffff; border: 0; outline: 0; }
QListWidget::item { padding: 6px 5px; border-radius: 3px; }
QListWidget::item:selected { color: #234a39; background: #e5f0e9; }
QTabBar::tab { padding: 7px 11px; color: #596762; background: #f8faf9; border: 0; }
QTabBar::tab:selected { color: #23563d; background: #ffffff; border-bottom: 2px solid #438064; font-weight: 600; }
QSplitter::handle { background: #e1e7e4; }
QScrollBar:vertical { width: 9px; background: transparent; }
QScrollBar::handle:vertical { background: #bccac3; border-radius: 3px; min-height: 24px; }
QGroupBox { margin-top: 8px; border: 1px solid #dce4e0; border-radius: 4px; padding: 8px 6px 5px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
QGroupBox::indicator { width: 12px; height: 12px; }
"""


def label(text: str, role: str = "muted") -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(role)
    widget.setWordWrap(True)
    return widget


def button(text: str, *, enabled: bool = False, tip: str = "阶段 02 仅展示界面，尚未连接服务") -> QPushButton:
    widget = QPushButton(text)
    widget.setEnabled(enabled)
    widget.setToolTip(tip)
    return widget


class DemoCanvas(QWidget):
    """Illustrative OLED framing only; never interpreted as raster data."""

    def __init__(self):
        super().__init__()
        self.scenario = "empty"
        self.setMinimumSize(390, 285)
        self.setAccessibleName("OLED 示意画布，非真实取模像素")

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.fillRect(self.rect(), QColor("#fbfbfc"))
        margin = 30
        scale = min((self.width() - 2 * margin) / 128, (self.height() - 80) / 64)
        screen = QRect(round((self.width() - 128 * scale) / 2), 53, round(128 * scale), round(64 * scale))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#18232b"))
        p.drawRect(screen)
        p.setPen(QColor("#7e8992"))
        p.drawText(16, 25, "OLED  /  128 × 64     示例布局")
        p.drawText(screen.left(), screen.bottom() + 24, "0, 0")
        p.drawText(screen.right() - 58, screen.bottom() + 24, "128, 64")
        if self.scenario in ("empty", "create", "create_image", "library", "export", "failed"):
            p.setPen(QColor("#b4c3c8"))
            p.drawText(screen, Qt.AlignmentFlag.AlignCenter, "空画布  ·  无放置")
        else:
            frames = [(6, 7, 53, 18)]
            if self.scenario in ("shared", "draft", "overflow", "glyph", "image"):
                frames.append((67, 31, 51, 22))
            for index, (x, y, w, h) in enumerate(frames):
                r = QRect(round(screen.left() + x * scale), round(screen.top() + y * scale), round(w * scale), round(h * scale))
                p.setPen(QPen(QColor("#a997e1" if index == 0 else "#81bea9"), 2))
                p.setBrush(QColor("#27343d"))
                p.drawRect(r)
                p.setPen(QColor("#e4dafa"))
                p.drawText(r.adjusted(5, 3, -3, -3), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, "示例放置 A" if index == 0 else "示例 B")
                if self.scenario == "overflow" and index == 0:
                    p.setPen(QPen(QColor("#e9aa66"), 2, Qt.PenStyle.DashLine))
                    p.drawRect(r.adjusted(0, 0, round(12 * scale), round(10 * scale)))
        p.setPen(QColor("#6d7780"))
        p.drawText(self.rect().adjusted(5, 0, -5, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                   "示意框与占位标注；不代表 FreeType 字形或可导出的像素")
        p.end()


class PixelDemo(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(280, 235)
        self.setAccessibleName("示意点阵网格，非生成字形")

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#ffffff"))
        step = max(10, min(20, (self.width() - 30) // 16, (self.height() - 35) // 10))
        left = (self.width() - 16 * step) // 2
        top = 12
        for y in range(10):
            for x in range(16):
                r = QRect(left + x * step, top + y * step, step, step)
                p.fillRect(r.adjusted(1, 1, -1, -1), QColor("#aaa2bf") if (x + y) % 7 == 0 else QColor("#f4f3f6"))
                p.setPen(QColor("#dddbe1"))
                p.drawRect(r)
        p.setPen(QColor("#686579"))
        p.drawText(self.rect().adjusted(0, 0, 0, -3), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                   "示意网格，不是字形/图片处理结果")
        p.end()


class PreviewWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MatrixStudio v3 · 工作台界面评审")
        self.resize(1280, 790)
        self.setMinimumSize(850, 590)
        self.setStyleSheet(STYLE)
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(7)
        top = QHBoxLayout()
        top.addWidget(label("MatrixStudio", "heading"))
        top.addWidget(label("临时工程  /  未命名"))
        top.addStretch()
        create = QToolButton()
        create.setText("＋ 新建元素")
        create.setToolTip("打开文本或图片创建草稿示意")
        menu = QMenu(create)
        menu.addAction("文本元素", lambda: self.set_scenario("create"))
        menu.addAction("图片元素", lambda: self.set_scenario("create_image"))
        create.setMenu(menu)
        create.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        top.addWidget(create)
        top.addWidget(button("打开项目"))
        top.addWidget(button("保存项目"))
        self.export_button = button("取模 / 导出", enabled=True, tip="打开导出目标及检查状态示意，不生成数组")
        self.export_button.clicked.connect(lambda: self.set_scenario("export"))
        top.addWidget(self.export_button)
        layout.addLayout(top)
        banner = QFrame(objectName="demo")
        banner_layout = QHBoxLayout(banner)
        banner_layout.setContentsMargins(10, 5, 10, 5)
        banner_layout.addWidget(label(DEMO, "demoText"))
        banner_layout.addStretch()
        banner_layout.addWidget(label("评审场景"))
        self.scenario_picker = QComboBox()
        for key, title in SCENARIOS.items():
            self.scenario_picker.addItem(title, key)
        self.scenario_picker.setMinimumWidth(135)
        self.scenario_picker.currentIndexChanged.connect(lambda: self.set_scenario(self.scenario_picker.currentData()))
        banner_layout.addWidget(self.scenario_picker)
        layout.addWidget(banner)

        self.vertical_split = QSplitter(Qt.Orientation.Vertical)
        self.horizontal_split = QSplitter(Qt.Orientation.Horizontal)
        self.left = self.make_left()
        self.center = self.make_center()
        self.right = self.make_right()
        for w in (self.left, self.center, self.right):
            self.horizontal_split.addWidget(w)
        self.horizontal_split.setSizes([235, 715, 305])
        self.horizontal_split.setStretchFactor(1, 1)
        self.vertical_split.addWidget(self.horizontal_split)
        self.diagnostics = self.make_diagnostics()
        self.vertical_split.addWidget(self.diagnostics)
        self.vertical_split.setSizes([605, 125])
        self.vertical_split.setStretchFactor(0, 1)
        layout.addWidget(self.vertical_split, 1)
        self.set_scenario("empty")

    def make_left(self):
        frame = QFrame(objectName="surface")
        frame.setMinimumWidth(175)
        box = QVBoxLayout(frame)
        box.setContentsMargins(10, 9, 10, 9)
        box.setSpacing(7)
        box.addWidget(label("元素库", "heading"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索元素")
        self.search.textChanged.connect(self.filter_library)
        box.addWidget(self.search)
        filters = QHBoxLayout()
        for text in ("全部", "文本", "图片"):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(text == "全部")
            b.clicked.connect(lambda checked, value=text: self.filter_kind(value))
            filters.addWidget(b)
            if not hasattr(self, "filter_buttons"):
                self.filter_buttons = {}
            self.filter_buttons[text] = b
        box.addLayout(filters)
        self.library = QListWidget()
        self.library.setAccessibleName("元素库")
        self.library.itemClicked.connect(lambda item: self.set_scenario("library" if self.scenario_picker.currentData() == "library" else "selected"))
        box.addWidget(self.library, 1)
        box.addWidget(label("画布层级", "heading"))
        self.layers = QListWidget()
        self.layers.setAccessibleName("画布层级")
        self.layers.itemClicked.connect(lambda item: self.set_scenario("selected" if item.data(Qt.ItemDataRole.UserRole) == "a" else "shared"))
        box.addWidget(self.layers, 1)
        return frame

    def make_center(self):
        frame = QFrame(objectName="surface")
        frame.setMinimumWidth(380)
        box = QVBoxLayout(frame)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(5)
        self.tabs = QTabWidget()
        self.canvas = DemoCanvas()
        canvas_page = QWidget()
        cbox = QVBoxLayout(canvas_page)
        tools = QHBoxLayout()
        tools.addWidget(label("OLED 布局", "heading"))
        tools.addStretch()
        tools.addWidget(label("128 × 64  ·  选择工具"))
        cbox.addLayout(tools)
        canvas_scroll = QScrollArea()
        canvas_scroll.setWidgetResizable(True)
        canvas_scroll.setWidget(self.canvas)
        cbox.addWidget(canvas_scroll, 1)
        cbox.addWidget(label("画布框与内容边界分开显示；屏外和溢出应有独立诊断。"))
        self.tabs.addTab(canvas_page, "OLED 布局")

        edit_page = QWidget()
        eb = QVBoxLayout(edit_page)
        self.edit_heading = label("元素编辑", "heading")
        eb.addWidget(self.edit_heading)
        self.edit_scope = label("共享文字草稿 · 影响 2 次放置", "scope")
        eb.addWidget(self.edit_scope)
        self.image_source = label("图片来源    尚未选择 · 未解码原图")
        eb.addWidget(self.image_source)
        self.draft_text = QPlainTextEdit()
        self.draft_text.setPlainText("安全头盔")
        self.draft_text.setMaximumHeight(125)
        eb.addWidget(self.draft_text)
        eb.addWidget(label("输入仅停留在本界面的草稿区；不会改动任何工程。"))
        actions = QHBoxLayout()
        cancel = button("取消草稿", enabled=True, tip="切回空白评审状态")
        cancel.clicked.connect(lambda: self.set_scenario("empty"))
        actions.addWidget(cancel)
        self.create_actions = [button("创建并放置"), button("仅存入元素库")]
        for action in self.create_actions:
            actions.addWidget(action)
        self.apply_action = button("应用共享修改")
        actions.addWidget(self.apply_action)
        actions.addStretch()
        eb.addLayout(actions)
        eb.addStretch()
        self.tabs.addTab(edit_page, "元素编辑")

        pixels = QWidget()
        pb = QVBoxLayout(pixels)
        pb.addWidget(label("点阵高级编辑 · 示意网格", "heading"))
        self.pixel_note = label("字形点阵 16 × 16 · 影响 2 次放置", "scope")
        pb.addWidget(self.pixel_note)
        pb.addWidget(PixelDemo(), 1)
        row = QHBoxLayout()
        row.addWidget(button("点亮"))
        row.addWidget(button("擦除"))
        row.addWidget(button("应用点阵"))
        row.addStretch()
        pb.addLayout(row)
        self.tabs.addTab(pixels, "点阵编辑")

        export_page = QWidget()
        xb = QVBoxLayout(export_page)
        xb.addWidget(label("取模与导出", "heading"))
        xb.addWidget(label("选择目标查看所需条件；示例数据不生成数组。"))
        self.target = QComboBox()
        self.target.addItems(["元素独立数组 · 无需画布放置", "OLED 整页数组 · 需要有效放置", "页面分部件 · 需要有效放置"])
        xb.addWidget(self.target)
        self.target_note = label("请选取一个元素。无需先保存项目，也无需创建画布实例。", "scope")
        self.target.currentIndexChanged.connect(self.update_target)
        xb.addWidget(self.target_note)
        xb.addWidget(label("字节检查  /  待正式生成", "heading"))
        xb.addWidget(label("尚无正式像素和字节。不能复制、预览数组或写入文件。", "warning"))
        xb.addWidget(button("复制数组"))
        xb.addWidget(button("导出文件"))
        xb.addStretch()
        self.tabs.addTab(export_page, "字节 / 导出")
        box.addWidget(self.tabs)
        return frame

    def make_right(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(225)
        scroll.setObjectName("inspectorScroll")
        content = QWidget()
        self.inspector = QVBoxLayout(content)
        self.inspector.setContentsMargins(12, 10, 12, 10)
        self.inspector.setSpacing(8)
        scroll.setWidget(content)
        return scroll

    def make_diagnostics(self):
        tabs = QTabWidget()
        tabs.setMinimumHeight(89)
        self.issue = label("")
        self.log = label("阶段 02 仅演示状态切换；没有后台生成任务。")
        self.output = label("未生成文件。")
        self.task = label("无任务。")
        for title, widget in (("诊断", self.issue), ("日志", self.log), ("输出文件", self.output), ("任务", self.task)):
            pane = QWidget()
            line = QVBoxLayout(pane)
            line.setContentsMargins(10, 5, 10, 5)
            line.addWidget(widget)
            line.addStretch()
            tabs.addTab(pane, title)
        return tabs

    def filter_kind(self, kind):
        for text, b in self.filter_buttons.items():
            b.setChecked(text == kind)
        self.filter_library()

    def filter_library(self):
        kind = next((name for name, b in self.filter_buttons.items() if b.isChecked()), "全部")
        for i in range(self.library.count()):
            item = self.library.item(i)
            item.setHidden((kind != "全部" and kind != item.data(Qt.ItemDataRole.UserRole))
                           or self.search.text().strip().lower() not in item.text().lower())

    def add_inspector(self, text, role="muted"):
        self.inspector.addWidget(label(text, role))

    def update_target(self):
        self.target_note.setText(("请选取一个元素。无需先保存项目，也无需创建画布实例。" if self.target.currentIndex() == 0
                                  else "需要有效画布放置；当前预览没有可导出的正式结果。"))

    def clear_inspector(self):
        def clear(layout):
            while layout.count():
                item = layout.takeAt(0)
                widget = item.widget()
                child_layout = item.layout()
                if widget is not None:
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
                elif child_layout is not None:
                    clear(child_layout)
                    child_layout.deleteLater()
        clear(self.inspector)

    def set_scenario(self, scenario):
        if scenario not in SCENARIOS:
            raise ValueError(scenario)
        self.scenario = scenario
        self.scenario_picker.blockSignals(True)
        self.scenario_picker.setCurrentIndex(list(SCENARIOS).index(scenario))
        self.scenario_picker.blockSignals(False)
        self.library.clear()
        self.layers.clear()
        if scenario not in ("empty", "create", "create_image"):
            entries = [("安全头盔 · 文本 · 0 次放置" if scenario == "library" else "安全头盔 · 文本 · 1 次放置" if scenario == "selected" else "安全头盔 · 文本 · 2 次放置", "文本")]
            if scenario == "image":
                entries = [("头盔图标 · 图片 · 2 次放置", "图片")]
            for text, kind in entries:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, kind)
                self.library.addItem(item)
            if scenario != "library":
                for ident, text in (("a", "安全头盔 · 1"), ("b", "安全头盔 · 2")):
                    if ident == "b" and scenario == "selected":
                        continue
                    item = QListWidgetItem(text if scenario != "image" else text.replace("安全头盔", "头盔图标"))
                    item.setData(Qt.ItemDataRole.UserRole, ident)
                    self.layers.addItem(item)
                self.layers.setCurrentRow(0)
            self.library.setCurrentRow(0)
        self.filter_library()
        self.canvas.scenario = scenario
        self.canvas.update()
        self.tabs.setCurrentIndex(3 if scenario in ("export", "failed", "library") else 2 if scenario in ("glyph", "image") else 1 if scenario in ("create", "create_image", "draft") else 0)
        creating = scenario in ("create", "create_image")
        self.edit_heading.setText("创建元素 · 草稿" if creating else "元素编辑 · 共享草稿")
        self.edit_scope.setText("图片原图 / 处理 / 初始目标区域" if scenario == "create_image" else "文本内容 / 字体 / 初始文字框" if creating else "共享文字草稿 · 影响 2 次放置")
        self.image_source.setVisible(scenario == "create_image")
        self.draft_text.setVisible(scenario != "create_image")
        for action in self.create_actions:
            action.setVisible(creating)
        self.apply_action.setVisible(not creating)
        if creating:
            self.draft_text.setPlainText("")
        elif scenario == "draft" and not self.draft_text.toPlainText():
            self.draft_text.setPlainText("安全头盔")
        self.pixel_note.setText("图片基础点阵 32 × 24 · 影响 2 次放置" if scenario == "image" else "字形点阵 16 × 16 · 影响 2 次放置")
        self.clear_inspector()
        self.add_inspector("检查器", "heading")
        self.add_inspector(SCENARIOS[scenario] + "  ·  演示数据", "scope")
        if scenario in ("empty", "create", "create_image"):
            self.add_inspector("屏幕属性", "heading")
            self.add_inspector("单色 OLED    128 × 64 px")
            self.add_inspector("空白临时工程 · 无元素、无放置")
            self.add_inspector("创建草稿不会写入工程。" if creating else "可直接新建文本或导入图片；无需先保存项目。")
            if creating:
                self.add_inspector("默认操作", "heading")
                if scenario == "create":
                    self.add_inspector("字号 14 px    字形单元 16 × 16")
                else:
                    self.add_inspector("原图尚未选取；基础尺寸由实际原图决定，不预填示例像素。")
                self.inspector.addWidget(button("创建并放置"))
                self.inspector.addWidget(button("仅存入元素库"))
                self.add_inspector("空间不足时先选择屏外、调框、仅入库或取消。", "warning")
        elif scenario == "library":
            self.add_inspector("共享内容  ·  影响 0 次放置", "scope")
            self.add_inspector("文本内容    安全头盔")
            self.add_inspector("独立逐字取模无需实例或项目文件；当前演示不能生成。")
        else:
            self.add_inspector("实例属性  ·  仅当前放置", "scope")
            coords = QGridLayout()
            for i, (name, value) in enumerate((("X", 6), ("Y", 7), ("宽", 53), ("高", 18))):
                coords.addWidget(label(name), i // 2, (i % 2) * 2)
                field = QSpinBox()
                field.setRange(-32768 if name in ("X", "Y") else 1, 32767)
                field.setValue(value)
                field.setReadOnly(True)
                field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
                field.setToolTip("示意数值；阶段 03 起连接实例事务")
                coords.addWidget(field, i // 2, (i % 2) * 2 + 1)
            self.inspector.addLayout(coords)
            if scenario == "overflow":
                self.add_inspector("内容需要 3 行 / 当前框可容纳 1 行；框宽调整不缩字且保持高度。", "warning")
                self.inspector.addWidget(button("适应内容高度"))
            self.add_inspector("共享内容  ·  影响 1 次放置" if scenario == "selected" else "共享内容  ·  影响 2 次放置", "scope")
            if scenario == "image":
                self.add_inspector("图片元素 · 原图 / 基础点阵 / 实例目标尺寸分离")
                self.add_inspector("实例适配    等比完整显示，居中透明")
            else:
                self.add_inspector("文本元素    安全头盔")
                self.add_inspector("字形单元 16 × 16", "muted")
                self.add_inspector("字号 / 阈值（示意只读）", "heading")
                settings = QGridLayout()
                for index, (name, value, maximum) in enumerate((("字号", 14, 4096), ("阈值", 128, 255))):
                    settings.addWidget(label(name), index, 0)
                    field = QSpinBox()
                    field.setRange(1 if index == 0 else 0, maximum)
                    field.setValue(value)
                    field.setReadOnly(True)
                    field.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
                    field.setToolTip("示意数值；正式参数链尚未接入")
                    settings.addWidget(field, index, 1)
                self.inspector.addLayout(settings)
                if scenario == "draft":
                    self.add_inspector("草稿绑定当前共享元素；未应用，其他放置不变。", "warning")
            self.inspector.addWidget(button("创建独立副本"))
        if scenario == "failed":
            self.add_inspector("导出检查失败 · 当前无正式取模结果，已有文件不受影响。", "warning")
        self.inspector.addStretch()
        issues = {
            "empty": "无元素；可从新建元素开始，或在元素库选取元素独立取模。",
            "create": "创建文本草稿示意；未提交任何元素或实例。",
            "create_image": "导入图片草稿示意；未选择或处理原图。",
            "library": "库元素无画布实例：独立取模可用（待接服务），整页输出需要有效放置。",
            "selected": "仅当前放置的坐标/文字框与共享文本分开检查。",
            "shared": "两个放置共享内容，文字框与坐标各自独立。",
            "overflow": "警告：内容超出文字框；框超屏和亮点超屏需分别检查。",
            "draft": "共享草稿未应用；普通选择切换不会转移草稿目标。",
            "glyph": "字形点阵草稿示意，未接真实 FreeType 字形。",
            "image": "图片基础点阵草稿示意，未加载原图或处理像素。",
            "export": "检查中止：尚无正式取模结果，不展示或复制示例数组。",
            "failed": "导出失败示意：无可用正式结果，未写入任何文件。",
        }
        self.issue.setText(issues[scenario])
        self.output.setText("未生成文件；演示状态不会写磁盘。")
        self.task.setText("无真实后台任务；阶段 02 只切换演示场景。")
        self.update_target()

def main(argv=None):
    parser = argparse.ArgumentParser(description="MatrixStudio v3 stage 02 UI review shell")
    parser.add_argument("--scenario", choices=SCENARIOS, default="empty")
    parser.add_argument("--capture", type=Path, help="Save Qt window grab and exit (review diagnostics only)")
    parser.add_argument("--size", default="1280x790", help="Logical window size, e.g. 1024x700")
    args = parser.parse_args(argv)
    try:
        width, height = (int(n) for n in args.size.lower().split("x"))
        if width < 850 or height < 590:
            raise ValueError
    except ValueError:
        parser.error("--size must be WIDTHxHEIGHT with width >=850 and height >=590")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("MatrixStudio v3 界面评审")
    window = PreviewWindow()
    window.resize(width, height)
    window.set_scenario(args.scenario)
    window.show()
    if args.capture:
        def capture():
            screen = window.screen()
            image = window.grab()
            args.capture.parent.mkdir(parents=True, exist_ok=True)
            ok = image.save(str(args.capture))
            print(json.dumps({"platform": app.platformName(), "scenario": args.scenario,
                              "logical_window": [window.width(), window.height()],
                              "physical_grab": [image.width(), image.height()],
                              "device_pixel_ratio": screen.devicePixelRatio(),
                              "logical_dpi": screen.logicalDotsPerInch(),
                              "physical_dpi": screen.physicalDotsPerInch(),
                              "image_saved": ok, "path": str(args.capture),
                              "controls": {name: {"visible": widget.isVisible(),
                                                   "in_window": window.rect().contains(widget.mapTo(window, QPoint(0, 0))) and window.rect().contains(widget.mapTo(window, QPoint(widget.width()-1, widget.height()-1)))}
                                           for name, widget in (("library", window.library), ("layers", window.layers),
                                                                ("canvas_tab", window.tabs.tabBar()), ("inspector", window.right),
                                                                ("diagnostics", window.diagnostics), ("export_entry", window.export_button),
                                                                ("scenario_picker", window.scenario_picker))}}, ensure_ascii=False))
            window.close()
            app.quit()
        QTimer.singleShot(350, capture)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
