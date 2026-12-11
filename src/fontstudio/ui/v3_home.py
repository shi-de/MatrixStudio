"""V3 recent projects, compact navigation and snapshot transitions."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Property, QEasingCurve, QEvent, QPropertyAnimation, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QScrollArea, QStyle, QToolButton, QVBoxLayout, QWidget)

from .v3_icons import icon

class HomePage(QScrollArea):
    """Recent project picker opened explicitly from the File menu, never at startup."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("recentProjects")
        self.setWidgetResizable(True)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.addWidget(QLabel("最近打开的项目"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索项目名称或路径")
        self.search.setAccessibleName("搜索最近项目")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        layout.addLayout(self.list)
        layout.addStretch(1)
        self.refresh()

    def refresh(self, *_):
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        paths = self.owner.preferences.get("recent_projects", [])
        query = self.search.text().strip().casefold()
        filtered = [path for path in paths if query in path.casefold()]
        if not filtered:
            message = "没有匹配的项目" if paths and query else "还没有最近项目。新建或打开项目后会显示在这里。"
            label = QLabel(message)
            label.setObjectName("homeHint")
            label.setWordWrap(True)
            self.list.addWidget(label)
        for path in filtered:
            card = QFrame(objectName="homeCard")
            row = QHBoxLayout(card)
            name = QLabel(Path(path).name)
            name.setToolTip(path)
            name.setMinimumWidth(90)
            row.addWidget(name, 1)
            open_button = QPushButton("打开")
            open_button.setAccessibleName(f"打开 {Path(path).name}")
            open_button.clicked.connect(lambda checked=False, p=path: self._open(p))
            row.addWidget(open_button)
            remove_button = QPushButton("移除记录")
            remove_button.setAccessibleName(f"移除 {Path(path).name} 的最近记录")
            remove_button.clicked.connect(lambda checked=False, p=path: self.owner.remove_recent_project(p))
            row.addWidget(remove_button)
            self.list.addWidget(card)

    def _open(self, path):
        if self.owner.open_project(path):
            self.parentWidget().close()

class RecentProjectsDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.setWindowTitle("最近项目 · MatrixStudio v3")
        self.resize(600, 380)
        layout = QVBoxLayout(self)
        self.page = HomePage(owner)
        layout.addWidget(self.page)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)


class TransitionLayer(QWidget):
    """Two independent painted snapshots; interrupted transitions discard both at once."""
    def __init__(self, parent):
        super().__init__(parent)
        self.old = self.new = None
        self.direction = 1
        self._progress = 0.0
        self.animation = QPropertyAnimation(self, b"progress", self)
        self.animation.setDuration(210)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self.hide)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def start(self, old, new, direction):
        self.animation.stop()
        self.old, self.new = old, new
        self.direction = direction
        self.setGeometry(self.parentWidget().rect())
        self._progress = 0.0
        self.show()
        self.raise_()
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.start()

    def get_progress(self):
        return self._progress

    def set_progress(self, progress):
        self._progress = progress
        self.update()

    progress = Property(float, get_progress, set_progress)

    def paintEvent(self, event):
        if self.old is None or self.new is None:
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.Window))
        shift = round(12 * self.direction)
        painter.setOpacity(1 - self._progress)
        painter.drawPixmap(0, round(-shift * self._progress), self.old)
        painter.setOpacity(self._progress)
        painter.drawPixmap(0, round(shift * (1 - self._progress)), self.new)
        painter.end()


class Sidebar(QWidget):
    TITLES = ("OLED 布局", "字节 / 导出", "动画预览")
    ICONS = ("layout", "export", "play")
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setObjectName("v3Sidebar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(7, 10, 7, 10)
        layout.setSpacing(5)
        self.brand = QLabel("MatrixStudio")
        self.brand.setObjectName("sidebarBrand")
        layout.addWidget(self.brand)
        self.buttons = []
        for index, title in enumerate(self.TITLES):
            button = QToolButton()
            button.setObjectName("navItem")
            button.setText(title)
            button.setAccessibleName(title)
            button.setToolTip(title)
            button.setIcon(icon(self.ICONS[index]))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: owner.navigate(i))
            layout.addWidget(button)
            self.buttons.append(button)
        layout.addStretch()
        from fontstudio import __version__
        self.update_button = QToolButton()
        self.update_button.setText(f"版本 {__version__}")
        self.update_button.setIcon(icon("export"))
        self.update_button.setToolTip("查看当前版本、检查更新与发布说明")
        self.update_button.clicked.connect(owner.show_about)
        layout.addWidget(self.update_button)
        self.theme_button = QToolButton()
        self.theme_button.setText("主题颜色")
        self.theme_button.setAccessibleName("主题颜色")
        self.theme_button.setToolTip("预览、应用或取消界面主题")
        self.theme_button.setIcon(icon("settings"))
        self.theme_button.clicked.connect(self._open_theme_settings)
        layout.addWidget(self.theme_button)
        self.settings = QToolButton()
        self.settings.setText("设置")
        self.settings.setAccessibleName("设置")
        self.settings.setIcon(icon("settings"))
        self.settings.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.settings.setMenu(owner.settings_menu)
        layout.addWidget(self.settings)
        self.about = QToolButton()
        self.about.setText("关于")
        self.about.setAccessibleName("关于 MatrixStudio")
        self.about.setIcon(icon("info"))
        self.about.clicked.connect(owner.show_about)
        layout.addWidget(self.about)
        self.collapse = QToolButton()
        self.collapse.setAccessibleName("展开侧边栏")
        self.collapse.clicked.connect(self.toggle)
        layout.addWidget(self.collapse)
        self.set_expanded(owner.preferences.get("sidebar_expanded", True), persist=False)
        self.select(0)

    def select(self, index):
        for i, button in enumerate(self.buttons):
            button.setChecked(i == index)
        self.refresh_theme()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self.refresh_theme()

    def refresh_theme(self):
        """Regenerate navigation glyphs after palette/selection changes."""
        if not hasattr(self, "collapse"):
            return
        palette = self.palette()
        for name, button in zip(self.ICONS, self.buttons):
            role = QPalette.ColorRole.Link if button.isChecked() else QPalette.ColorRole.WindowText
            button.setIcon(icon(name, color=palette.color(role).name()))
        foreground = palette.color(QPalette.ColorRole.WindowText).name()
        for name, button in (("settings", self.settings), ("settings", self.theme_button), ("info", self.about),
                             ("export", self.update_button),
                             ("collapse-left" if self.expanded else "collapse-right", self.collapse)):
            button.setIcon(icon(name, color=foreground))

    def _open_theme_settings(self):
        manager = getattr(self.owner, "theme_manager", None)
        if manager is not None:
            manager.show_settings(self.owner)

    def toggle(self):
        self.set_expanded(not self.expanded)

    def set_expanded(self, expanded, *, persist=True):
        self.expanded = bool(expanded)
        self.setFixedWidth(136 if self.expanded else 54)
        self.brand.setVisible(self.expanded)
        for button in (*self.buttons, self.theme_button, self.settings, self.about, self.update_button):
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if self.expanded else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.collapse.setText("收起" if self.expanded else "展开")
        self.refresh_theme()
        self.collapse.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if self.expanded else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.collapse.setToolTip(self.collapse.text())
        self.collapse.setAccessibleName(self.collapse.text())
        if persist:
            self.owner.save_local_preference("sidebar_expanded", self.expanded)
