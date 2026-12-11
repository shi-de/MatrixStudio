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
from fontstudio.ui import v3_update
from fontstudio.updates import stable_version
import os
import shutil
from pathlib import Path
from urllib.error import URLError, HTTPError
from zipfile import BadZipFile
from PySide6.QtWidgets import QMessageBox
V3_AUTOMATIC_KEY = "updates/v3_automatic"


def _v3_auto_enabled():
    return str(QSettings("MatrixStudio", "MatrixStudio").value(V3_AUTOMATIC_KEY, True)).lower() in ("true", "1")


class _V3Task(QThread):
    completed = Signal(object)
    progress = Signal(int, int)

    def __init__(self, version=None, install=None):
        super().__init__(QApplication.instance())
        self.version = version
        self.install = install
        _jobs.add(self)
        self.finished.connect(self._dispose)
        QApplication.instance().aboutToQuit.connect(self._wait_on_exit)

    def run(self):
        try:
            result = (v3_update.stage_release(self.version, self.install, progress=self.progress.emit,
                                             cancelled=self.isInterruptionRequested) if self.version else
                      check_for_updates(V3_REPOSITORY, __version__))
        except (OSError, ValueError, BadZipFile, URLError, HTTPError) as exc:
            result = exc
        except Exception as exc:
            result = exc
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
    def __init__(self, parent):
        super().__init__(QApplication.instance())
        self._window = weakref.ref(parent)
        self._job = None
        self._popup = None
        parent.destroyed.connect(self._cancel)
        QTimer.singleShot(1500, self._start)

    @Slot()
    def _cancel(self):
        self._window = lambda: None
        if self._job is None:
            self.deleteLater()

    def _start(self):
        parent = self._window()
        if parent is None or not isValid(parent):
            self.deleteLater()
            return
        install = v3_update.installed_directory()
        if install and (install / "update-release-notes.txt").is_file():
            self._popup = AboutDialog(parent, release_mode=True, check_on_open=False)
            self._popup.open()
        if not _v3_auto_enabled():
            self.deleteLater()
            return
        self._job = _V3Task()
        self._job.completed.connect(self._checked)
        self._job.start()

    @Slot(object)
    def _checked(self, result):
        self._job = None
        parent = self._window()
        if (parent is not None and isValid(parent) and _v3_auto_enabled()
                and isinstance(result, UpdateResult) and result.newer):
            if hasattr(parent, "navigation"):
                parent.navigation.update_button.setText("更新到 " + result.version.lstrip("vV"))
                parent.navigation.update_button.setToolTip("发现新正式版；点击查看更新内容并一键更新")
                parent.navigation.update_button.setObjectName("primary")
                parent.navigation.update_button.style().polish(parent.navigation.update_button)
            if self._popup is not None and isValid(self._popup):
                self._popup._v3_checked(result)
            else:
                self._popup = AboutDialog(parent, release_mode=True, check_on_open=False)
                self._popup.open()
                self._popup._v3_checked(result)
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

class AboutDialog(QDialog):
    """AboutDialog(parent=None); configuration is local QSettings only."""

    def __init__(self, parent=None, *, preview_mode=False, release_mode=False, check_on_open=True):
        super().__init__(parent)
        self.preview_mode = preview_mode or release_mode
        self.release_mode = release_mode
        self._v3_check_on_open = check_on_open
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
        outer = QVBoxLayout(self)
        if self.release_mode:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            inner = QWidget()
            scroll.setWidget(inner)
            outer.addWidget(scroll)
            layout = QVBoxLayout(inner)
        else:
            layout = outer
        layout.setContentsMargins(22, 22, 22, 22)
        layout.setSpacing(14)
        info = self._card(layout, "应用信息")
        title = _label("MatrixStudio｜点阵工作台" if self.release_mode else "MatrixStudio｜v3 预览版")
        title.setObjectName("aboutTitle")
        info.addWidget(title)
        info.addWidget(_label(f"版本 {__version__} · 正式版" if self.release_mode else "未发布预览版 · 点阵资源工作台"))
        info.addWidget(_label("为单色 OLED 制作文字、图标和界面资源，支持逐字调参、点阵编辑、自由布局与嵌入式数组导出。" if self.release_mode else "v3 预览版尚未提供更新检查，也不会自动检查发布版本。"))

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
        outer.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        if self.release_mode:
            self.resize(580, 550)
            self.setMaximumSize(900, 900)
            self._v3_job = None
            self._v3_result = None
            self._v3_install = v3_update.installed_directory()
            updates = self._card(layout, "正式版更新")
            updates.addWidget(_label(f"当前版本：{__version__}"))
            self.latest_label = _label("最新正式版：尚未检查")
            updates.addWidget(self.latest_label)
            self.v3_status = _label("联网后可查询 GitHub Releases 稳定版本。")
            updates.addWidget(self.v3_status)
            self.v3_notes = QPlainTextEdit()
            self.v3_notes.setObjectName("releaseNotes")
            self.v3_notes.setReadOnly(True)
            self.v3_notes.setPlaceholderText("发布说明将在检查后显示")
            self.v3_notes.setMinimumHeight(110)
            notes_root = self._v3_install or Path(__file__).resolve().parents[3]
            try:
                self.v3_notes.setPlainText((notes_root / "RELEASE_NOTES.md").read_text(encoding="utf-8").split("\n---\n", 1)[0])
            except OSError:
                pass
            updates.addWidget(self.v3_notes)
            self.v3_auto = QCheckBox("启动时自动检查正式版更新")
            self.v3_auto.setChecked(_v3_auto_enabled())
            self.v3_auto.toggled.connect(lambda checked: QSettings("MatrixStudio", "MatrixStudio").setValue(V3_AUTOMATIC_KEY, checked))
            updates.addWidget(self.v3_auto)
            actions = QHBoxLayout()
            self.v3_check_button = QPushButton("检查更新")
            self.v3_check_button.clicked.connect(self._v3_check)
            self.v3_update_button = QPushButton("一键更新")
            self.v3_update_button.setEnabled(False)
            self.v3_update_button.clicked.connect(self._v3_download)
            actions.addWidget(self.v3_check_button)
            actions.addWidget(self.v3_update_button)
            updates.addLayout(actions)
            if not self._v3_install:
                self.v3_status.setText("源码运行无法自动替换：请从 GitHub Releases 下载 Windows 安装包。")
            else:
                marker = self._v3_install / "update-release-notes.txt"
                if marker.is_file():
                    try:
                        self.v3_notes.setPlainText(marker.read_text(encoding="utf-8")[:65536])
                        self.v3_status.setText("更新完成；以下是新版本的发布说明。")
                        marker.unlink()
                    except OSError:
                        pass
            if self._v3_check_on_open:
                self._v3_check()

    def _v3_check(self):
        if self._v3_job:
            return
        self.v3_check_button.setEnabled(False)
        self.v3_update_button.setEnabled(False)
        self.v3_status.setText("正在查询 GitHub Releases 稳定版…")
        self._v3_job = _V3Task()
        self._v3_job.completed.connect(self._v3_checked)
        self._v3_job.start()

    @Slot(object)
    def _v3_checked(self, result):
        self._v3_job = None
        self.v3_check_button.setEnabled(True)
        if not isinstance(result, UpdateResult):
            self.v3_status.setText("网络检查失败，请联网后重试。")
            return
        self._v3_result = result
        self.latest_label.setText("最新正式版：" + (result.version or "暂无有效版本"))
        if result.version:
            self.v3_notes.setPlainText(result.notes)
        self.v3_status.setText(result.message)
        if result.newer:
            if self._v3_install:
                self.v3_update_button.setEnabled(True)
            else:
                self.v3_status.setText("发现新版本。源码运行请从 GitHub Releases 下载 " + v3_update.archive_name(result.version))

    def _v3_download(self):
        if self._v3_job or not self._v3_result or not self._v3_result.newer or not self._v3_install:
            return
        self.v3_check_button.setEnabled(False)
        self.v3_update_button.setEnabled(False)
        self.v3_status.setText("正在下载、校验 SHA256 并准备更新，请稍候…")
        self._v3_job = _V3Task(self._v3_result.version, self._v3_install)
        self._v3_job.completed.connect(self._v3_prepared)
        self._v3_job.progress.connect(self._v3_progress)
        self._v3_job.start()

    @Slot(int, int)
    def _v3_progress(self, received, total):
        detail = f"{received * 100 // total}%" if total else f"{received // 1024} KB"
        self.v3_status.setText(f"正在下载更新… {detail}")

    @Slot(object)
    def _v3_prepared(self, staging):
        self._v3_job = None
        self.v3_check_button.setEnabled(True)
        if not isinstance(staging, Path):
            self.v3_status.setText("更新准备失败；原安装未修改。请联网重试或从发布页手动下载。")
            self.v3_update_button.setEnabled(True)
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
            (staging / "prepared" / "update-release-notes.txt").write_text(
                self._v3_result.notes[:65536], encoding="utf-8")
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
        if not _v3_auto_enabled() and not (install and (install / "update-release-notes.txt").is_file()):
            return None
        return _V3Startup(parent)
    if not load_config().can_check_automatically:
        return None
    return _StartupCheck(parent)
