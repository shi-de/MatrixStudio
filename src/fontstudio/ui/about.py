"""Independent Chinese About dialog and explicitly opted-in startup checks."""
from __future__ import annotations

import weakref

from PySide6.QtCore import QObject, QSettings, QThread, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QFileDialog, QScrollArea, QWidget,
)
from shiboken6 import isValid

from fontstudio import __version__
from fontstudio.updates import (
    AUTOMATIC_KEY, REPOSITORY_KEY, SPONSOR_KEY, UpdateResult,
    check_for_updates, load_config, normalize_repository, normalize_sponsor_url,
)
from fontstudio.ui.theme import STYLE
from fontstudio.ui.support import AUTHOR_URL, SPONSOR_IMAGE_KEY, checked_image, SupportImageDialog


_STYLE = STYLE + """
QDialog#aboutDialog, QDialog#releaseDialog { background: #f6f5f1; }
QFrame#aboutCard { background: #ffffff; border: 1px solid #e5e2dc; border-radius: 16px; }
QLabel#aboutTitle { font-size: 25px; font-weight: 700; color: #6555ad; }
"""
_jobs: set = set()


def _label(text, parent=None):
    label = QLabel(text, parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class _UpdateThread(QThread):
    completed = Signal(object)

    def __init__(self, repository):
        # App ownership, not dialog ownership: closing/deleting a dialog is safe.
        super().__init__(QApplication.instance())
        self.repository = repository
        _jobs.add(self)
        self.finished.connect(self._dispose)
        QApplication.instance().aboutToQuit.connect(self._wait_on_exit)

    def run(self):
        try:
            result = check_for_updates(self.repository)
        except Exception:
            result = UpdateResult("error", "更新检查未能完成，请稍后重试。")
        self.completed.emit(result)

    @Slot()
    def _wait_on_exit(self):
        self.wait()

    @Slot()
    def _dispose(self):
        _jobs.discard(self)
        self.deleteLater()


class _ReleaseDialog(QDialog):
    def __init__(self, result, parent=None):
        super().__init__(parent)
        self.setObjectName("releaseDialog")
        self.setWindowTitle("发现新版本")
        self.setStyleSheet(_STYLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(560, 440)
        self.release_url = result.release_url
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.addWidget(_label(f"新版本 {result.version} · 当前版本 {__version__}"))
        notes = QPlainTextEdit()
        notes.setObjectName("releaseNotes")
        notes.setReadOnly(True)
        notes.setPlainText(result.notes)
        layout.addWidget(notes)
        layout.addWidget(_label(
            "本工具不会自动下载或安装更新。请先保存项目并退出程序，"
            "再从官方发布页取得完整版本，手动替换整个程序目录；请勿仅替换单个文件。"
        ))
        row = QHBoxLayout()
        later = QPushButton("稍后再说")
        later.clicked.connect(self.reject)
        open_page = QPushButton("打开官方发布页")
        open_page.setObjectName("primary")
        open_page.clicked.connect(self._open_release)
        row.addWidget(later)
        row.addWidget(open_page)
        layout.addLayout(row)

    @Slot()
    def _open_release(self):
        QDesktopServices.openUrl(QUrl(self.release_url))


def _show_release(result, parent):
    popup = _ReleaseDialog(result, parent)
    popup.open()
    return popup


V3_REPOSITORY = "https://github.com/shi-de/MatrixStudio"

class AboutDialog(QDialog):
    """AboutDialog(parent=None); configuration is local QSettings only."""

    def __init__(self, parent=None, *, preview_mode=False, release_mode=False):
        super().__init__(parent)
        self.preview_mode = preview_mode or release_mode
        self.release_mode = release_mode
        self.setObjectName("aboutDialog")
        self.setWindowTitle(f"关于 MatrixStudio · v{__version__}" if release_mode else "关于 MatrixStudio · v3 预览" if preview_mode else "关于字模工坊")
        self.setStyleSheet(_STYLE)
        if self.preview_mode:
            self._build_preview()
            return
        self.resize(620, 660)
        self.settings = QSettings("FontStudio", "FontStudio")
        self.config = load_config(self.settings)
        self._job = None
        self._popup = None
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)
        info = self._card(layout, "应用信息")
        title = _label("MatrixStudio｜点阵工作台" if preview_mode else "字模工坊 / FontStudio")
        title.setObjectName("aboutTitle")
        info.addWidget(title)
        info.addWidget(_label("v3 独立工作台 · 未发布预览版；0.6.0 是旧版发行号" if preview_mode else f"版本 {__version__} · 离线字体与位图资源工作台"))
        info.addWidget(_label("专注嵌入式资源创作，让每一个像素清晰可控。项目内容始终保留在本地。"))
        self.author_button = QPushButton('作者 GitHub 主页 · shi-de')
        self.author_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AUTHOR_URL)))
        info.addWidget(self.author_button)

        config = self._card(layout, "项目地址与支持")
        config.addWidget(_label('v3 项目仓库：github.com/shi-de/MatrixStudio。' if preview_mode else '作者主页为 github.com/shi-de；更新检查需要具体仓库地址，个人主页不能作为更新源。赞助图片和地址可选。'))
        form = QFormLayout()
        self.repository_edit = QLineEdit(V3_REPOSITORY if preview_mode else str(self.settings.value(REPOSITORY_KEY, "") or ""))
        self.repository_edit.setPlaceholderText("https://github.com/所有者/仓库")
        self.repository_edit.setReadOnly(preview_mode)
        self.sponsor_edit = QLineEdit(str(self.settings.value(SPONSOR_KEY, "") or ""))
        self.sponsor_edit.setPlaceholderText("未配置（可选 HTTPS 地址）")
        form.addRow("自己的仓库", self.repository_edit)
        form.addRow("赞助地址", self.sponsor_edit)
        config.addLayout(form)
        save = QPushButton("保存地址")
        save.setVisible(not preview_mode)
        save.clicked.connect(self._save_config)
        config.addWidget(save)
        row = QHBoxLayout()
        self.github_button = QPushButton("GitHub 仓库")
        self.star_button = QPushButton("为项目点星")
        self.issues_button = QPushButton("问题反馈")
        self.sponsor_button = QPushButton("支持与赞助")
        for button in (self.github_button, self.star_button, self.issues_button, self.sponsor_button):
            row.addWidget(button)
        self.github_button.clicked.connect(self._open_repository)
        self.star_button.clicked.connect(self._open_repository)
        self.issues_button.clicked.connect(self._open_issues)
        self.sponsor_button.clicked.connect(self._open_sponsor)
        config.addLayout(row)
        self.config_notice = _label("")
        config.addWidget(self.config_notice)
        image_row = QHBoxLayout()
        self.choose_support_button = QPushButton('导入赞助图片…')
        self.choose_support_button.clicked.connect(self._choose_support_image)
        self.clear_support_button = QPushButton('清除图片')
        self.clear_support_button.clicked.connect(self._clear_support_image)
        image_row.addWidget(self.choose_support_button)
        image_row.addWidget(self.clear_support_button)
        config.addLayout(image_row)
        self.support_image_notice = _label('')
        config.addWidget(self.support_image_notice)

        updates = self._card(layout, "版本更新")
        self.automatic_toggle = QCheckBox("启动时自动检查更新（v3 预览不启用）" if preview_mode else "启动时自动检查更新（默认关闭）")
        self.automatic_toggle.setChecked(self.config.automatic and not preview_mode)
        self.automatic_toggle.toggled.connect(self._set_automatic)
        updates.addWidget(self.automatic_toggle)
        updates.addWidget(_label(
            "仅在主动检查或开启自动检查后，向 GitHub 查询稳定版本信息；"
            "不上传项目、字体、图片或个人文件，不会自动安装。"
        ))
        self.check_button = QPushButton("立即检查更新")
        self.check_button.setObjectName("primary")
        self.check_button.clicked.connect(self._check_now)
        updates.addWidget(self.check_button)
        self.status_label = _label("仅查询已发布稳定版，不比较 v3 预览版。" if preview_mode else "尚未检查更新。")
        updates.addWidget(self.status_label)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        outer.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        self._refresh_controls()

    def _build_preview(self):
        """Compact v3 identity and project links, without legacy settings or updates."""
        self.resize(520, 360)
        self.setMaximumSize(620, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)
        info = self._card(layout, "应用信息")
        title = _label("MatrixStudio｜点阵工作台" if self.release_mode else "MatrixStudio｜v3 预览版")
        title.setObjectName("aboutTitle")
        info.addWidget(title)
        info.addWidget(_label(f"版本 {__version__} · 正式版" if self.release_mode else "未发布预览版 · 点阵资源工作台"))
        info.addWidget(_label("为单色 OLED 制作文字、图标和界面资源。新版本请从 GitHub Releases 下载。" if self.release_mode else "v3 预览版尚未提供更新检查，也不会自动检查发布版本。"))

        project = self._card(layout, "项目地址")
        address = _label(V3_REPOSITORY)
        address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        project.addWidget(address)
        row = QHBoxLayout()
        self.github_button = QPushButton("打开 GitHub 仓库")
        self.github_button.setAccessibleName("打开 MatrixStudio GitHub 仓库")
        self.github_button.clicked.connect(self._open_repository)
        self.issues_button = QPushButton("问题反馈")
        self.issues_button.setAccessibleName("打开 MatrixStudio 问题反馈")
        self.issues_button.clicked.connect(self._open_issues)
        row.addWidget(self.github_button)
        row.addWidget(self.issues_button)
        project.addLayout(row)

        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def _card(self, layout, heading):
        card = QFrame()
        card.setObjectName("aboutCard")
        body = QVBoxLayout(card)
        body.setContentsMargins(18, 15, 18, 15)
        title = _label(heading)
        title.setObjectName("section")
        body.addWidget(title)
        layout.addWidget(card)
        return body

    def _refresh_controls(self):
        configured = bool(self.config.repository or self.preview_mode)
        for button in (self.github_button, self.star_button, self.issues_button):
            button.setEnabled(configured)
            button.setToolTip("打开自己的 GitHub 项目网页" if configured else "尚未配置仓库，不会访问网络。")
        image = str(self.settings.value(SPONSOR_IMAGE_KEY, '') or '')
        self.sponsor_button.setEnabled(bool(self.config.sponsor_url or image))
        self.sponsor_button.setToolTip('显示本地赞助图片，或打开已配置的赞助网页' if image or self.config.sponsor_url else '尚未配置赞助图片或地址')
        self.clear_support_button.setEnabled(bool(image))
        self.support_image_notice.setText(('本地图片：' + image) if image else '赞助图片未配置；可导入支付宝小店等渠道的PNG/JPEG说明图片。')
        self.automatic_toggle.setEnabled(bool(self.config.repository) and not self.preview_mode)
        self.check_button.setEnabled(bool(self.config.repository) and self._job is None)
        self.config_notice.setText(
            ("仓库地址已配置。" if configured else "尚未配置有效仓库：检查、GitHub、点星与问题反馈均不可用。")
            + ('本地赞助图片已配置。' if image else ('赞助地址已配置。' if self.config.sponsor_url else '尚未配置赞助图片或地址：赞助按钮不可用。'))
        )

    @Slot()
    def _save_config(self):
        try:
            raw = self.repository_edit.text().strip()
            repository = normalize_repository(raw) if raw else ""
            sponsor = normalize_sponsor_url(self.sponsor_edit.text())
        except ValueError as exc:
            self.status_label.setText(str(exc))
            return
        self.settings.setValue(REPOSITORY_KEY, repository)
        self.settings.setValue(SPONSOR_KEY, sponsor)
        if not repository:
            self.automatic_toggle.setChecked(False)
        self.settings.sync()
        self.config = load_config(self.settings)
        self.repository_edit.setText(repository)
        self.sponsor_edit.setText(sponsor)
        self.status_label.setText("地址已保存；只有主动检查或已开启自动检查才会查询更新。")
        self._refresh_controls()

    @Slot(bool)
    def _set_automatic(self, checked):
        self.settings.setValue(AUTOMATIC_KEY, checked)
        self.settings.sync()
        self.config = load_config(self.settings)

    @Slot()
    def _open_repository(self):
        repository = V3_REPOSITORY if self.preview_mode else self.config.repository
        if repository:
            QDesktopServices.openUrl(QUrl(repository))

    @Slot()
    def _open_issues(self):
        repository = V3_REPOSITORY if self.preview_mode else self.config.repository
        if repository:
            QDesktopServices.openUrl(QUrl(repository + "/issues"))

    @Slot()
    def _open_sponsor(self):
        image = str(self.settings.value(SPONSOR_IMAGE_KEY, '') or '')
        if image:
            try:
                self._support_popup = SupportImageDialog(image, self)
                self._support_popup.open()
            except (OSError, ValueError) as exc:
                self.status_label.setText(f'赞助图片无法打开，请重新导入：{exc}')
        elif self.config.sponsor_url:
            QDesktopServices.openUrl(QUrl(self.config.sponsor_url))

    def _choose_support_image(self):
        path, _ = QFileDialog.getOpenFileName(self, '选择本地赞助说明图片', '', '图片 (*.png *.jpg *.jpeg)')
        if not path:
            return
        try:
            path = checked_image(path)
        except (OSError, ValueError) as exc:
            self.status_label.setText(f'图片无效：{exc}')
            return
        self.settings.setValue(SPONSOR_IMAGE_KEY, path)
        self.settings.sync()
        self._refresh_controls()

    def _clear_support_image(self):
        self.settings.remove(SPONSOR_IMAGE_KEY)
        self.settings.sync()
        self._refresh_controls()

    @Slot()
    def _check_now(self):
        if self._job is not None or not self.config.repository:
            return
        self.status_label.setText("正在检查稳定版本，请稍候；您可以安全关闭此窗口。")
        self._job = _UpdateThread(self.config.repository)
        self._job.completed.connect(self._checked)
        self._refresh_controls()
        self._job.start()

    @Slot(object)
    def _checked(self, result):
        self._job = None
        self.status_label.setText(("已发布稳定版查询结果（不代表 v3 更新状态）：" if self.preview_mode else "") + result.message)
        self._refresh_controls()
        if result.newer and self.isVisible() and not self.preview_mode:
            self._popup = _show_release(result, self)


class _StartupCheck(QObject):
    def __init__(self, parent):
        super().__init__(QApplication.instance())
        self._window = weakref.ref(parent)
        self._job = None
        self._popup = None
        self._cancelled = False
        parent.destroyed.connect(self._cancel)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._start)
        self.timer.start(1500)

    @Slot()
    def _cancel(self):
        self._cancelled = True
        self.timer.stop()
        if self._job is None:
            self.deleteLater()

    @Slot()
    def _start(self):
        parent = self._window()
        config = load_config()  # Recheck opt-in: it may have changed during the delay.
        if self._cancelled or parent is None or not isValid(parent) or not config.can_check_automatically:
            self.deleteLater()
            return
        self._job = _UpdateThread(config.repository)
        self._job.completed.connect(self._checked)
        self._job.start()

    @Slot(object)
    def _checked(self, result):
        self._job = None
        parent = self._window()
        if (not self._cancelled and parent is not None and isValid(parent)
                and load_config().can_check_automatically and result.newer):
            self._popup = _show_release(result, parent)
        # Errors and no-update outcomes are intentionally silent at startup.
        self.deleteLater()


def check_updates_on_startup(parent):
    """Return a delayed controller, or None when unconfigured/not opted in.

    Call once after creating the main window. The parent is weakly held and its
    destruction cancels the callback. Requests and dialogs never block startup.
    """
    if parent is None or not isValid(parent) or not load_config().can_check_automatically:
        return None
    return _StartupCheck(parent)
