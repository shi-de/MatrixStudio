"""Independent Chinese About dialog and explicitly opted-in startup checks."""
from __future__ import annotations

import weakref
import json

from PySide6.QtCore import QObject, QSettings, QThread, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QFileDialog, QScrollArea, QWidget,
    QTextBrowser, QTabWidget,
)
from shiboken6 import isValid

from fontstudio import __version__
from fontstudio.updates import (
    AUTOMATIC_KEY, REPOSITORY_KEY, SPONSOR_KEY, UpdateResult,
    check_for_updates, load_config, normalize_repository, normalize_sponsor_url,
)
from fontstudio.ui.theme import STYLE
from fontstudio.ui import v3_update, v3_release
from datetime import datetime
import shutil
from pathlib import Path
from urllib.error import URLError, HTTPError
from zipfile import BadZipFile
from PySide6.QtWidgets import QMessageBox
V3_AUTOMATIC_KEY = "updates/v3_automatic"
V3_NOTES_SEEN_KEY = "updates/v3_notes_seen"


def _v3_auto_enabled():
    return str(QSettings("MatrixStudio", "MatrixStudio").value(V3_AUTOMATIC_KEY, True)).lower() in ("true", "1")


class _V3Task(QThread):
    completed = Signal(object)
    progress = Signal(int, int)
    phase = Signal(str)
    def __init__(self, version=None, install=None):
        super().__init__(QApplication.instance())
        self.version = version
        self.install = install
        self.current_phase = 'starting'
        _jobs.add(self)
        self.finished.connect(self._dispose)
        QApplication.instance().aboutToQuit.connect(self._wait_on_exit)

    def _set_phase(self, phase):
        self.current_phase = phase
        self.phase.emit(phase)

    def run(self):
        try:
            result = v3_update.stage_release(
                self.version, self.install, progress=self.progress.emit,
                cancelled=self.isInterruptionRequested, phase=self._set_phase)
        except Exception as exc:
            result = v3_update.UpdateFailure(type(exc).__name__, str(exc), self.current_phase)
        self.completed.emit(result)

    @Slot()
    def _wait_on_exit(self):
        self.requestInterruption()
        self.wait()

    @Slot()
    def _dispose(self):
        _jobs.discard(self)
        self.deleteLater()


class _V3Startup(QObject):
    """Startup and manual About share the application-owned release controller."""
    def __init__(self, parent):
        super().__init__(QApplication.instance())
        self._window = weakref.ref(parent)
        self._popup = None
        QTimer.singleShot(1500, self._start)

    def _start(self):
        parent = self._window()
        if parent is None or not isValid(parent):
            self.deleteLater()
            return
        settings = QSettings("MatrixStudio", "MatrixStudio")
        install = v3_update.installed_directory()
        marker = install / "update-release-notes.txt" if install else None
        if str(settings.value(V3_NOTES_SEEN_KEY, "")) != __version__ or (marker and marker.is_file()):
            self._popup = AboutDialog(parent, release_mode=True, check_on_open=False)
            self._popup.open()
        if _v3_auto_enabled():
            v3_release.release_controller().check()
        # Parent ownership keeps the modeless notes dialog alive until it closes.
        self.deleteLater()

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

class _NotesBrowser(QTextBrowser):
    """Render Markdown without fetching images or navigating implicit resources."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.anchorClicked.connect(self._open_link)

    def loadResource(self, resource_type, name):
        return None

    def _open_link(self, url):
        # Notes may contain arbitrary Markdown. Only explicit official links open.
        text = url.toString()
        if text == V3_REPOSITORY or text.startswith(V3_REPOSITORY + "/"):
            QDesktopServices.openUrl(url)


class AboutDialog(QDialog):
    """AboutDialog(parent=None); configuration is local QSettings only."""

    def __init__(self, parent=None, *, preview_mode=False, release_mode=False, check_on_open=True):
        super().__init__(parent)
        self.preview_mode = preview_mode or release_mode
        self.release_mode = release_mode
        self._v3_check_on_open = check_on_open
        self.setObjectName("aboutDialog")
        self.setWindowTitle(f"关于 MatrixStudio · v{__version__}" if release_mode else "关于 MatrixStudio · v3 预览" if preview_mode else "关于字模工坊")
        if release_mode:
            from fontstudio.ui.v3_style import style_sheet
            self.setStyleSheet(style_sheet())
            self._build_release()
            return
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
        """Keep the unpublished preview separate from both V2 and V3 releases."""
        self.resize(520, 360)
        self.setMaximumSize(620, 560)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 22, 22, 22)
        outer.setSpacing(14)
        info = self._card(outer, "应用信息")
        title = _label("MatrixStudio｜v3 预览版")
        title.setObjectName("aboutTitle")
        info.addWidget(title)
        info.addWidget(_label("未发布预览版 · 点阵资源工作台"))
        info.addWidget(_label("v3 预览版尚未提供更新检查，也不会自动检查发布版本。"))
        project = self._card(outer, "项目地址")
        project.addWidget(_label(V3_REPOSITORY))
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
        outer.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)

    def _build_release(self):
        self.setObjectName("v3AboutDialog")
        self.resize(760, 530)
        self._v3_job = None
        self._v3_result = None
        self._v3_install = v3_update.installed_directory()
        self._release_controller = v3_release.release_controller()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(9)
        header = QHBoxLayout()
        from fontstudio.ui.v3_icons import app_icon
        icon = app_icon()
        self.setWindowIcon(icon)
        logo = QLabel()
        logo.setObjectName("aboutLogo")
        logo.setPixmap(icon.pixmap(42, 42))
        logo.setAccessibleName("MatrixStudio 应用图标")
        header.addWidget(logo)
        title = _label("MatrixStudio · 点阵工作台")
        title.setObjectName("aboutTitle")
        title.setProperty("role", "pageTitle")
        title_font = title.font()
        title_font.setPointSizeF(title_font.pointSizeF() * 1.3)
        title_font.setBold(True)
        title.setFont(title_font)
        header.addWidget(title, 1)
        self.github_button = QPushButton("项目仓库")
        self.github_button.clicked.connect(self._open_repository)
        self.issues_button = QPushButton("问题反馈")
        self.issues_button.clicked.connect(self._open_issues)
        self.support_button = QPushButton("支持开发")
        self.support_button.clicked.connect(self._v3_support)
        header.addWidget(self.github_button)
        header.addWidget(self.issues_button)
        header.addWidget(self.support_button)
        outer.addLayout(header)
        versions = QHBoxLayout()
        self.current_label = _label(f"当前版本  {__version__}")
        self.latest_label = _label("最新正式版  尚未成功查询")
        versions.addWidget(self.current_label)
        versions.addWidget(self.latest_label, 1)
        outer.addLayout(versions)
        self.v3_status = _label("")
        self.v3_status.setObjectName("localStatus")
        self.v3_status.setAccessibleName("更新查询状态")
        outer.addWidget(self.v3_status)
        self.v3_success_time = _label("最近成功查询：尚未成功查询")
        self.v3_success_time.setObjectName("hint")
        outer.addWidget(self.v3_success_time)
        self.v3_notes_tabs = QTabWidget()
        self.v3_current_notes = _NotesBrowser()
        self.v3_current_notes.setObjectName("currentReleaseNotes")
        self.v3_current_notes.setMarkdown(v3_release.current_release_notes(self._v3_install))
        self.v3_notes = _NotesBrowser()
        self.v3_notes.setObjectName("releaseNotes")
        self.v3_notes.setMarkdown("尚未成功查询最新正式版。当前版本说明可离线查看。")
        self.v3_notes_tabs.addTab(self.v3_current_notes, "当前版本说明 · 离线可看")
        self.v3_notes_tabs.addTab(self.v3_notes, "最新正式版说明")
        outer.addWidget(self.v3_notes_tabs, 1)
        self.v3_auto = QCheckBox("启动时自动检查正式版更新")
        self.v3_auto.setChecked(_v3_auto_enabled())
        self.v3_auto.toggled.connect(lambda checked: QSettings("MatrixStudio", "MatrixStudio").setValue(V3_AUTOMATIC_KEY, checked))
        outer.addWidget(self.v3_auto)
        self._v3_default_install_hint = ("更新会下载并校验完整包，保存工程后替换整个程序目录；原安装保留用于回滚。" if self._v3_install else "源码运行仅检查更新；请从官方发布页下载 Windows 完整包并校验 SHA-256，勿仅替换 EXE。")
        self.v3_install_hint = _label(self._v3_default_install_hint)
        self.v3_install_hint.setObjectName("hint")
        outer.addWidget(self.v3_install_hint)
        actions = QHBoxLayout()
        self.v3_check_button = QPushButton("检查更新")
        self.v3_check_button.clicked.connect(self._v3_check)
        self.v3_update_button = QPushButton("下载并更新")
        self.v3_update_button.setObjectName("primary")
        self.v3_update_button.setEnabled(False)
        self.v3_update_button.clicked.connect(self._v3_download)
        self.v3_release_button = QPushButton("官方发布页")
        self.v3_release_button.clicked.connect(self._v3_open_release)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        actions.addWidget(self.v3_check_button)
        actions.addWidget(self.v3_update_button)
        actions.addWidget(self.v3_release_button)
        actions.addStretch()
        actions.addWidget(close)
        outer.addLayout(actions)
        self._release_controller.changed.connect(self._v3_checked)
        self._v3_checked(self._release_controller.state)
        if self._v3_install:
            marker = self._v3_install / "update-release-notes.txt"
            if marker.is_file():
                try:
                    notes = v3_release.update_release_notes(self._v3_install)
                    if notes:
                        self.v3_current_notes.setMarkdown(notes)
                    marker.unlink()
                except OSError:
                    pass
        settings = QSettings("MatrixStudio", "MatrixStudio")
        first_view = str(settings.value(V3_NOTES_SEEN_KEY, "")) != __version__
        settings.setValue(V3_NOTES_SEEN_KEY, __version__)
        settings.sync()
        if not first_view and self._v3_result and self._v3_result.newer:
            self.v3_notes_tabs.setCurrentIndex(1)
        if self._v3_check_on_open:
            # Opening About reuses the normal interval; its button is a manual retry.
            self._release_controller.check()

    def _v3_support(self):
        from fontstudio.ui.support import show_support_choice
        show_support_choice(self)

    def _v3_open_release(self):
        url = self._v3_result.release_url if self._v3_result else v3_release.LATEST_URL
        QDesktopServices.openUrl(QUrl(url))

    def _v3_check(self):
        self._release_controller.check(manual=True)

    @Slot(object)
    def _v3_checked(self, result):
        if not isinstance(result, (v3_release.ReleaseState, UpdateResult)):
            return
        # UpdateResult acceptance keeps existing callers compatible; V3 queries use ReleaseState.
        if result.version:
            self._v3_result = result
            self.latest_label.setText("最新正式版  " + result.version)
            if isinstance(result, v3_release.ReleaseState):
                cached = not result.latest_confirmed
                self.latest_label.setText(("上次成功查询（缓存）  " if cached else "最新正式版  ") + result.version)
                self.v3_notes_tabs.setTabText(1, "上次查询说明（缓存）" if cached else "最新正式版说明")
            if getattr(self, "_v3_notes_markdown", None) != result.notes:
                self.v3_notes.setMarkdown(result.notes)
                self._v3_notes_markdown = result.notes
        if self._v3_job is None:
            message = result.message
            if isinstance(result, v3_release.ReleaseState) and result.release and not result.latest_confirmed:
                if result.status in {"current", "newer"}:
                    message = "未发起新查询，保留上次成功结果。"
                detail = ("当前版本高于缓存结果，暂时无法确认最新版本。" if result.below_current
                          else "此为上次成功查询的缓存，暂时无法确认最新版本。")
                message += " " + detail + " 缓存说明可离线查看。"
            self.v3_status.setText(message)
        checking = result.status == "checking"
        downloading = self._v3_job is not None
        self.v3_check_button.setEnabled(not checking and not downloading)
        available = bool(self._v3_result and self._v3_result.newer and self._v3_install)
        if isinstance(self._v3_result, v3_release.ReleaseState):
            available = available and self._v3_result.release.installable
        self.v3_update_button.setEnabled(available and not checking and not downloading)
        if isinstance(result, v3_release.ReleaseState):
            if result.last_success:
                when = datetime.fromtimestamp(result.last_success).strftime("%Y-%m-%d %H:%M")
                suffix = " · 保留上次成功结果（缓存）" if result.release and not result.latest_confirmed else ""
                self.v3_success_time.setText("最近成功查询：" + when + suffix)
            else:
                self.v3_success_time.setText("最近成功查询：尚未成功查询")
            self.v3_check_button.setToolTip("成功后自动检查间隔 6 小时；手动检查至少间隔 60 秒。失败会退避，限流遵守服务端重试时间。")
            if result.next_check > self._release_controller.service.clock() and result.status != "checking":
                retry = datetime.fromtimestamp(result.next_check).strftime("%m-%d %H:%M")
                self.v3_success_time.setText(self.v3_success_time.text() + " · 自动重查不早于 " + retry)
            if result.api_retry_at > self._release_controller.service.clock():
                retry = datetime.fromtimestamp(result.api_retry_at).strftime("%m-%d %H:%M")
                self.v3_success_time.setText(self.v3_success_time.text() + " · API 重试不早于 " + retry)
            if result.release and not result.release.installable:
                self.v3_install_hint.setText("此发布未提供匹配的完整包与 SHA256 文件，请查看官方发布页。")
            else:
                self.v3_install_hint.setText(self._v3_default_install_hint)

    def _v3_download(self):
        if self._v3_job or not self._v3_result or not self._v3_result.newer or not self._v3_install:
            return
        if isinstance(self._v3_result, v3_release.ReleaseState) and not self._v3_result.release.installable:
            return
        self._v3_download_result = self._v3_result
        self.v3_check_button.setEnabled(False)
        self.v3_update_button.setEnabled(False)
        self.v3_status.setText("正在下载、校验 SHA256 并准备更新，请稍候…")
        self._v3_job = _V3Task(self._v3_result.version, self._v3_install)
        self._v3_job.completed.connect(self._v3_prepared)
        self._v3_job.progress.connect(self._v3_progress)
        self._v3_job.phase.connect(self._v3_phase)
        self._v3_job.start()

    @Slot(int, int)
    def _v3_progress(self, received, total):
        detail = f"{received * 100 // total}%" if total else f"{received // 1024} KB"
        self.v3_status.setText(f"正在下载更新… {detail}")

    def _v3_phase(self, phase):
        self.v3_status.setText({
            "downloading": "正在下载更新…",
            "verifying": "正在校验 SHA256…",
            "extracting": "校验通过，正在安全解压…",
            "retrying": "网络暂时中断，正在自动重试下载…",
        }.get(phase, "正在准备更新…"))

    @Slot(object)
    def _v3_prepared(self, staging):
        self._v3_job = None
        self.v3_check_button.setEnabled(True)
        if not isinstance(staging, Path):
            detail = v3_update.failure_details(staging)
            self.v3_status.setText(f"更新准备失败；原安装未修改。{detail}。请检查网络或空间后重试；也可手动下载完整包。")
            self.v3_update_button.setEnabled(bool(self._v3_result and self._v3_result.newer))
            return
        answer = QMessageBox.question(self, "准备完成", "安装包已通过 SHA256 校验。保存当前项目后退出并安装更新？旧版本将保留在同级回滚目录。")
        if answer != QMessageBox.StandardButton.Yes:
            shutil.rmtree(staging)
            self.v3_update_button.setEnabled(True)
            self.v3_status.setText("已取消安装，原安装未修改。")
            return
        owner = self.parentWidget()
        if owner is None or not hasattr(owner, "_allow_project_replacement") or not owner._allow_project_replacement():
            shutil.rmtree(staging)
            self.v3_update_button.setEnabled(True)
            self.v3_status.setText("已取消退出，原安装未修改。")
            return
        owner._save_window_preferences()
        try:
            result = getattr(self, "_v3_download_result", self._v3_result)
            (staging / "prepared" / "update-release-notes.txt").write_text(
                json.dumps({"version": result.version, "notes": result.notes[:65536]}, ensure_ascii=False),
                encoding="utf-8")
            backup = v3_update.schedule_replace(staging, self._v3_install)
        except (OSError, ValueError, RuntimeError) as exc:
            shutil.rmtree(staging)
            self.v3_status.setText(f"无法启动安装程序，原安装未修改：{exc}")
            self.v3_update_button.setEnabled(True)
            return
        self.v3_status.setText(f"程序退出后将安装更新；旧版本保留于 {backup}。")
        owner._update_exit_authorized = True
        QApplication.instance().quit()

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


def check_updates_on_startup(parent, *, release_mode=False):
    """Schedule a delayed background stable-release query after window creation."""
    if parent is None or not isValid(parent):
        return None
    if release_mode:
        install = v3_update.installed_directory()
        seen = str(QSettings("MatrixStudio", "MatrixStudio").value(V3_NOTES_SEEN_KEY, "")) == __version__
        if seen and not _v3_auto_enabled() and not (install and (install / "update-release-notes.txt").is_file()):
            return None
        return _V3Startup(parent)
    if not load_config().can_check_automatically:
        return None
    return _StartupCheck(parent)
