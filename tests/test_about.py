import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget
from shiboken6 import isValid

from fontstudio import __version__, updates
from fontstudio.ui import about

REPO = "https://github.com/example/fontstudio"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(monkeypatch, tmp_path, app):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about, "load_config", lambda settings=None: updates.load_config(store if settings is None else settings))
    def forbidden(*args, **kwargs):
        raise AssertionError("No external requests in UI tests")
    monkeypatch.setattr(updates, "build_opener", forbidden)
    yield store
    for job in list(about._jobs):
        assert job.wait(3000)
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def settle(app, condition):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("Background check did not settle")


def configure(settings, automatic=False):
    settings.setValue(updates.REPOSITORY_KEY, REPO)
    settings.setValue(updates.AUTOMATIC_KEY, automatic)


def test_empty_configuration_disables_controls(settings, app, monkeypatch):
    opened = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl", lambda url: opened.append(url))
    dialog = about.AboutDialog()
    assert dialog.config == updates.UpdateConfig()
    for control in (dialog.github_button, dialog.star_button, dialog.issues_button,
                    dialog.sponsor_button, dialog.check_button, dialog.automatic_toggle):
        assert not control.isEnabled()
    assert not dialog.automatic_toggle.isChecked()
    assert "尚未配置" in dialog.config_notice.text()
    assert __version__ in " ".join(label.text() for label in dialog.findChildren(about.QLabel))
    dialog._check_now()
    dialog._open_repository()
    dialog._open_issues()
    dialog._open_sponsor()
    assert dialog._job is None
    assert not opened
    dialog.close()


def test_config_save_validation_persistence_and_links(settings, app, monkeypatch):
    opened = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    dialog = about.AboutDialog()
    dialog.repository_edit.setText("https://evil/a/b")
    dialog._save_config()
    assert not dialog.check_button.isEnabled()
    assert "必须" in dialog.status_label.text()
    dialog.repository_edit.setText(REPO + ".git/")
    dialog.sponsor_edit.setText("https://example.org/support")
    dialog._save_config()
    assert settings.value(updates.REPOSITORY_KEY) == REPO
    assert dialog.check_button.isEnabled()
    dialog.automatic_toggle.setChecked(True)
    assert updates.load_config(settings).can_check_automatically
    dialog.github_button.click()
    dialog.star_button.click()
    dialog.issues_button.click()
    dialog.sponsor_button.click()
    assert opened == [REPO, REPO, REPO + "/issues", "https://example.org/support"]
    second = about.AboutDialog()
    assert second.automatic_toggle.isChecked()
    second.close()
    dialog.repository_edit.clear()
    dialog._save_config()
    assert not dialog.automatic_toggle.isChecked()
    assert not updates.load_config(settings).can_check_automatically
    dialog.close()



def test_preview_about_is_compact_and_has_only_v3_links(settings, app, monkeypatch):
    configure(settings, automatic=True)
    settings.setValue(updates.SPONSOR_KEY, "https://example.org/support")
    settings.setValue(about.SPONSOR_IMAGE_KEY, "/local/private/sponsor.png")
    opened = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(about, "check_for_updates", lambda *args: pytest.fail("v3 preview must not check legacy releases"))
    dialog = about.AboutDialog(preview_mode=True)
    dialog.show()
    app.processEvents()
    assert dialog.preview_mode and "v3 预览" in dialog.windowTitle()
    assert dialog.width() <= 620 and dialog.height() <= 560
    labels = " ".join(label.text() for label in dialog.findChildren(about.QLabel))
    assert "MatrixStudio" in labels and "v3 预览版" in labels
    assert about.V3_REPOSITORY in labels
    assert "尚未提供更新检查" in labels and "不会自动检查" in labels
    assert __version__ not in labels and "0.6.0" not in labels
    assert "自己的仓库" not in labels and "/local/private/sponsor.png" not in labels
    assert not dialog.findChildren(about.QLineEdit)
    assert not dialog.findChildren(about.QCheckBox)
    assert not dialog.findChildren(about.QScrollArea)
    buttons = dialog.findChildren(about.QPushButton)
    assert len(buttons) == 3
    assert all(button.isEnabled() and button.accessibleName() for button in (dialog.github_button, dialog.issues_button))
    assert all("赞助" not in button.text() and "更新" not in button.text() for button in buttons)
    dialog.github_button.click()
    dialog.issues_button.click()
    assert opened == [about.V3_REPOSITORY, about.V3_REPOSITORY + "/issues"]
    assert settings.value(updates.AUTOMATIC_KEY) is True
    assert settings.value(updates.REPOSITORY_KEY) == REPO
    assert settings.value(about.SPONSOR_IMAGE_KEY) == "/local/private/sponsor.png"
    dialog.close()


def test_legacy_about_retains_editable_settings_and_update_controls(settings, app):
    configure(settings, automatic=True)
    dialog = about.AboutDialog(preview_mode=False)
    assert dialog.repository_edit.text() == REPO
    assert not dialog.repository_edit.isReadOnly()
    assert dialog.automatic_toggle.isChecked() and dialog.automatic_toggle.isEnabled()
    assert dialog.check_button.isEnabled()
    assert dialog.findChildren(about.QScrollArea)
    assert __version__ in " ".join(label.text() for label in dialog.findChildren(about.QLabel))
    dialog.close()


def test_manual_check_nonblocking_and_delete_safe(settings, app, monkeypatch):
    configure(settings)
    entered, release = threading.Event(), threading.Event()
    def slow(repository):
        assert repository == REPO
        entered.set()
        release.wait(2)
        return updates.UpdateResult("current", "当前已是最新稳定版本。")
    monkeypatch.setattr(about, "check_for_updates", slow)
    dialog = about.AboutDialog()
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.show()
    dialog.check_button.click()
    job = dialog._job
    try:
        assert entered.wait(1)
        assert not dialog.check_button.isEnabled()
        assert job.parent() is app
        dialog.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(dialog)
        assert job.isRunning()
    finally:
        release.set()
        assert job.wait(3000)
    settle(app, lambda: job not in about._jobs)


def test_release_popup_is_plain_text(settings, app, monkeypatch):
    configure(settings)
    result = updates.UpdateResult("newer", "发现新的稳定版本。", "v0.2.0", '<img src="https://evil">', REPO + "/releases/tag/v0.2.0")
    monkeypatch.setattr(about, "check_for_updates", lambda repository: result)
    opened = []
    monkeypatch.setattr(about.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    dialog = about.AboutDialog()
    dialog.show()
    dialog.check_button.click()
    settle(app, lambda: dialog._popup is not None)
    notes = dialog._popup.findChild(QPlainTextEdit, "releaseNotes")
    assert notes.toPlainText() == result.notes
    assert notes.isReadOnly()
    assert not opened  # No automatically opened browser or download.
    dialog._popup._open_release()
    assert opened == [result.release_url]
    dialog._popup.reject()
    dialog.close()


@pytest.mark.parametrize("repository, automatic", [("", False), ("", True), (REPO, False), ("https://evil/a/b", True)])
def test_startup_off_or_unconfigured_never_requests(settings, app, monkeypatch, repository, automatic):
    settings.setValue(updates.REPOSITORY_KEY, repository)
    settings.setValue(updates.AUTOMATIC_KEY, automatic)
    def forbidden(*args):
        raise AssertionError("Startup must remain offline")
    monkeypatch.setattr(about, "check_for_updates", forbidden)
    parent = QWidget()
    assert about.check_updates_on_startup(parent) is None
    parent.close()


def test_startup_deleted_parent_before_delay(settings, app, monkeypatch):
    configure(settings, True)
    calls = []
    monkeypatch.setattr(about, "check_for_updates", lambda repo: calls.append(repo))
    parent = QWidget()
    controller = about.check_updates_on_startup(parent)
    assert controller.timer.isActive()
    parent.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert not calls
    if isValid(controller):
        assert not controller.timer.isActive()


@pytest.mark.parametrize("status", ["error", "current", "no_release", "ignored", "newer"])
def test_startup_only_notifies_newer(settings, app, monkeypatch, status):
    configure(settings, True)
    calls, popups = [], []
    def check(repo):
        calls.append(repo)
        return updates.UpdateResult(status, "检查结果")
    monkeypatch.setattr(about, "check_for_updates", check)
    monkeypatch.setattr(about, "_show_release", lambda result, parent: popups.append(result.status))
    parent = QWidget()
    controller = about.check_updates_on_startup(parent)
    assert calls == []  # Delayed, never inline.
    controller.timer.stop()
    controller._start()
    settle(app, lambda: not about._jobs)
    assert calls == [REPO]
    assert popups == (["newer"] if status == "newer" else [])
    parent.close()


def test_startup_parent_destroyed_during_request(settings, app, monkeypatch):
    configure(settings, True)
    release, entered = threading.Event(), threading.Event()
    popups = []
    def check(repo):
        entered.set()
        release.wait(2)
        return updates.UpdateResult("newer", "发现新版本")
    monkeypatch.setattr(about, "check_for_updates", check)
    monkeypatch.setattr(about, "_show_release", lambda *args: popups.append(True))
    parent = QWidget()
    controller = about.check_updates_on_startup(parent)
    controller.timer.stop()
    controller._start()
    job = controller._job
    try:
        assert entered.wait(1)
        parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not isValid(parent)
    finally:
        release.set()
        assert job.wait(3000)
    settle(app, lambda: not about._jobs)
    assert not popups


def test_startup_rechecks_opt_in_after_delay(settings, app, monkeypatch):
    configure(settings, True)
    calls = []
    monkeypatch.setattr(about, "check_for_updates", lambda repo: calls.append(repo))
    parent = QWidget()
    controller = about.check_updates_on_startup(parent)
    settings.setValue(updates.AUTOMATIC_KEY, False)
    controller.timer.stop()
    controller._start()
    app.processEvents()
    assert not calls
    parent.close()
