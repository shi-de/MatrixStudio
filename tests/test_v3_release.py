"""Anonymous V3 release discovery, durable state and shared UI, entirely offline."""
import io
import json
import os
import threading
import time
from dataclasses import asdict, replace
from email.utils import formatdate
from urllib.error import HTTPError, URLError
from urllib.request import Request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from fontstudio import __version__
from fontstudio.ui import about, v3_release as release
from fontstudio.ui import support
from fontstudio.ui.v3_update import archive_name, asset_url


class Store:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value

    def sync(self):
        pass


class Clock:
    def __init__(self):
        self.now = 1800000000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Response(io.BytesIO):
    def __init__(self, raw, url=release.API_URL, headers=None):
        super().__init__(raw)
        self.url = url
        self.headers = headers or {}

    def geturl(self):
        return self.url


def payload(tag="v1.0.3", **overrides):
    data = {"draft": False, "prerelease": False, "tag_name": tag,
            "html_url": release.REPOSITORY + "/releases/tag/" + tag,
            "body": "# 更新\n\n- **新功能**\n- 修复问题",
            "assets": [{"name": name, "browser_download_url": asset_url(tag, name)}
                       for name in (archive_name(tag), "SHA256SUMS.txt")]}
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False).encode()


def error(code, headers=None, url=release.API_URL):
    return HTTPError(url, code, "fixture", headers or {}, io.BytesIO(b"error"))


class Fetch:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append(request)
        assert timeout == release.TIMEOUT
        assert "Authorization" not in request.headers
        assert "Cookie" not in request.headers
        assert request.full_url == release.API_URL or request.full_url.startswith(release.REPOSITORY + "/releases/")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def service(fetch, store=None, clock=None, **kwargs):
    return release.ReleaseService(store if store is not None else Store(), opener=fetch,
                                  clock=clock or Clock(), current_version="1.0.2", **kwargs)


def website(tag="v1.0.3", *, links=None, badge=""):
    url = release.REPOSITORY + "/releases/tag/" + tag
    html = ('<span class="Label">' + badge + '</span><div class="markdown-body tmp-my-3">'
            '<h2>本次更新</h2><p>新增<strong>点阵编辑</strong></p><ul><li>修复显示</li></ul></div>')
    names = (archive_name(tag), "SHA256SUMS.txt")
    links = links if links is not None else [asset_url(tag, name) for name in names]
    assets = "".join('<a href="' + link.replace("https://github.com", "") + '">asset</a>' for link in links)
    return (Response(html.encode(), url), Response(assets.encode(),
            release.REPOSITORY + "/releases/expanded_assets/" + tag))


def test_success_newer_persists_version_time_and_throttles():
    store, clock = Store(), Clock()
    fetch = Fetch(Response(payload(), headers={"ETag": '"release-2"'}))
    checker = service(fetch, store, clock)
    state = checker.check()
    assert state.status == "newer" and state.newer and state.release.installable
    assert state.last_success == clock.now and state.etag == '"release-2"'
    assert checker.check().from_cache and checker.check(manual=True).version == "v1.0.3"
    restored = service(Fetch(), store, clock)
    assert restored.state.from_cache and restored.state.last_success == state.last_success
    assert restored.state.release == state.release
    assert restored.check().newer
    assert len(fetch.requests) == 1


def test_current_is_not_newer_and_recompares_cache_after_upgrade():
    store, clock = Store(), Clock()
    checker = service(Fetch(Response(payload("v1.0.1"))), store, clock)
    assert checker.check().status == "current"
    upgraded = release.ReleaseService(store, opener=Fetch(), clock=clock, current_version="1.0.2")
    assert not upgraded.state.newer


def test_v1_rebaseline_is_not_discovered_by_v3_version_comparison():
    checker = release.ReleaseService(Store(), opener=Fetch(Response(payload("v1.0.0"))),
                                     clock=Clock(), current_version="3.0.2")
    state = checker.check()
    assert state.status == "current" and not state.newer
    assert state.version == "v1.0.0"


def test_etag_304_refreshes_success_time_preserves_notes():
    clock = Clock()
    fetch = Fetch(Response(payload(), headers={"ETag": '"2"'}), error(304))
    checker = service(fetch, clock=clock)
    first = checker.check()
    clock.advance(release.MANUAL_INTERVAL)
    state = checker.check(manual=True)
    assert state.last_success == clock.now > first.last_success
    assert state.release == first.release and not state.from_cache and "304" in state.message
    assert state.latest_confirmed
    assert fetch.requests[-1].get_header("If-none-match") == '"2"'
    assert state.failures == 0


@pytest.mark.parametrize("failure,status", [
    (URLError(OSError("network unreachable")), "offline"),
    (TimeoutError("timed out"), "timeout"),
    (URLError(TimeoutError("timed out")), "timeout"),
    (ValueError("bad JSON"), "service_error"),
    (error(401), "service_error"),
])
def test_failure_retains_success_and_recovers(failure, status):
    clock = Clock()
    fetch = Fetch(Response(payload()), failure, Response(payload("v1.0.3")))
    checker = service(fetch, clock=clock)
    first = checker.check()
    clock.advance(release.SUCCESS_INTERVAL)
    failed = checker.check()
    assert failed.status == status
    assert failed.release == first.release and failed.last_success == first.last_success
    assert failed.newer and failed.failures == 1
    count = len(fetch.requests)
    assert checker.check(manual=True).status == status and len(fetch.requests) == count
    clock.now = failed.next_check
    recovered = checker.check()
    assert recovered.status == "newer" and recovered.version == "v1.0.3"
    assert recovered.failures == 0 and recovered.last_success == clock.now


def test_no_cache_failure_never_claims_current():
    state = service(Fetch(URLError("offline"))).check()
    assert state.status == "offline" and not state.release and not state.last_success
    assert not state.newer


def test_exponential_backoff_persists_across_service_instances():
    store, clock = Store(), Clock()
    checker = service(Fetch(URLError("offline")), store, clock)
    first = checker.check()
    assert first.next_check - clock.now == release.FAILURE_INTERVAL
    fetch = Fetch(URLError("still offline"))
    restored = service(fetch, store, clock)
    restored.check(manual=True)
    assert not fetch.requests
    clock.now = first.next_check
    second = restored.check()
    assert second.failures == 2 and second.next_check - clock.now == release.FAILURE_INTERVAL * 2


def test_api_limit_uses_official_website_and_caches_api_reset():
    clock, store = Clock(), Store()
    reset = clock.now + 2 * release.SUCCESS_INTERVAL
    fetch = Fetch(error(403, {"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "0",
                              "X-RateLimit-Reset": str(reset)}), *website(), *website("v1.0.3"))
    checker = service(fetch, store, clock)
    state = checker.check()
    assert state.status == "newer" and state.source == "website"
    assert state.release.installable and "点阵编辑" in state.notes and "## 本次更新" in state.notes
    assert state.api_retry_at == reset
    assert checker.check().version == "v1.0.3" and len(fetch.requests) == 3
    restored = service(fetch, store, clock)
    clock.advance(release.SUCCESS_INTERVAL)
    state = restored.check()
    assert state.version == "v1.0.3" and len(fetch.requests) == 5
    assert all(req.full_url != release.API_URL for req in fetch.requests[3:])


@pytest.mark.parametrize("code,headers,status,seconds", [
    (429, {"Retry-After": "120"}, "rate_limited", 120),
    (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1800000300"}, "rate_limited", 300),
    (403, {}, "denied", release.FAILURE_INTERVAL),
    (503, {"Retry-After": "180"}, "service_error", 180),
])
def test_limit_denial_service_retry_and_no_repeated_fallback(code, headers, status, seconds):
    clock, store = Clock(), Store()
    fetch = Fetch(error(code, headers), error(503, url=release.LATEST_URL))
    checker = service(fetch, store, clock)
    state = checker.check()
    assert state.status == status and state.next_check == clock.now + seconds
    assert not state.last_success
    restored = service(fetch, store, clock)
    assert restored.check(manual=True).status == status
    assert len(fetch.requests) == 2


def test_retry_after_http_date():
    clock = Clock()
    headers = {"Retry-After": formatdate(clock.now + 240, usegmt=True)}
    assert release._retry_at(headers, clock.now) == clock.now + 240


@pytest.mark.parametrize("url", [
    "https://evil.example/shi-de/MatrixStudio/releases/tag/v3.0.2",
    "https://github.com/other/MatrixStudio/releases/tag/v3.0.2",
    "http://github.com/shi-de/MatrixStudio/releases/tag/v3.0.2",
    "https://github.com/shi-de/MatrixStudio/releases/tag/v3.0.2-rc1",
    "https://github.com/shi-de/MatrixStudio/releases/tag/v3.0.2?redirect=evil",
])
def test_redirect_and_tag_sources_are_strict(url):
    with pytest.raises(ValueError):
        release._OfficialRedirect().redirect_request(Request(release.LATEST_URL), None, 302, "", {}, url)


def test_website_rejects_prerelease_flag_and_wrong_asset_tag():
    for responses in (website(badge="Pre-release"),
                      website(links=[asset_url("v3.0.1", name) for name in (archive_name("v3.0.1"), "SHA256SUMS.txt")])):
        checker = service(Fetch(error(503), *responses))
        assert checker.check().status == "service_error"
        assert checker.state.release is None


@pytest.mark.parametrize("overrides", [
    {"html_url": "https://github.com/evil/repo/releases/tag/v3.0.2"},
    {"draft": True}, {"prerelease": True}, {"assets": None},
    {"assets": [{"name": "SHA256SUMS.txt", "browser_download_url": "https://evil/file"}]},
])
def test_invalid_api_data_does_not_replace_success(overrides):
    clock = Clock()
    checker = service(Fetch(Response(payload()), Response(payload(**overrides))), clock=clock)
    first = checker.check()
    clock.advance(release.SUCCESS_INTERVAL)
    state = checker.check()
    assert state.status == "service_error" and state.release == first.release
    assert state.last_success == first.last_success


def test_missing_assets_can_show_notes_but_cannot_install():
    state = service(Fetch(Response(payload(assets=[])))).check()
    assert state.newer and state.release.notes and not state.release.installable


@pytest.mark.parametrize("cached", ["bad JSON", "[]", '{"release": {}}', '{"etag":"bad\\nheader"}'])
def test_invalid_cache_is_ignored(cached):
    store = Store()
    store.setValue(release.CACHE_KEY, cached)
    assert service(Fetch(), store).state.release is None


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def settle(app, condition):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        QTest.qWait(5)
    pytest.fail("release worker did not settle")


def test_controller_deduplicates_startup_and_multiple_manual_consumers(app):
    entered, unblock = threading.Event(), threading.Event()
    calls = []
    def slow(request, timeout):
        calls.append(request)
        entered.set()
        assert unblock.wait(2)
        return Response(payload())
    controller = release.ReleaseController(app, service=service(slow))
    results = []
    controller.changed.connect(results.append)
    job = controller.check()
    try:
        assert entered.wait(1)
        assert controller.check(manual=True) is job
        assert controller.check() is job
        assert controller.state.status == "checking"
    finally:
        unblock.set()
        assert job.wait(3000)
    settle(app, lambda: not controller.checking)
    assert len(calls) == 1 and controller.state.newer
    assert results[-1].status == "newer"
    controller.check()
    assert len(calls) == 1


def test_ui_cache_offline_markdown_and_small_window(app, monkeypatch):
    store, clock = Store(), Clock()
    checker = service(Fetch(Response(payload()), URLError("offline")), store, clock)
    state = checker.check()
    controller = release.ReleaseController(app, service=checker)
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: None)
    dialog = about.AboutDialog(release_mode=True, check_on_open=False)
    dialog.resize(800, 510)
    dialog.show()
    app.processEvents()
    assert not dialog.findChildren(QScrollArea)
    assert dialog.findChild(QLabel, "aboutTitle")
    assert not dialog.findChild(QLabel, "aboutLogo").pixmap().isNull()
    assert dialog.support_button.text() == "支持开发"
    opened = []
    monkeypatch.setattr(support, "show_support_choice", lambda parent: opened.append(parent))
    dialog.support_button.click()
    assert opened == [dialog]
    assert dialog.width() <= 850 and dialog.height() <= 560
    assert "v1.0.3" in dialog.latest_label.text()
    assert "新功能" in dialog.v3_notes.toPlainText() and "**" not in dialog.v3_notes.toPlainText()
    assert __version__ in dialog.v3_current_notes.toPlainText()
    assert dialog.v3_notes_tabs.currentIndex() == 0
    clock.advance(release.SUCCESS_INTERVAL)
    job = controller.check()
    assert job is not None and job.wait(3000)
    settle(app, lambda: not controller.checking)
    failed = controller.state
    assert "网络" in dialog.v3_status.text()
    assert "保留上次成功" in dialog.v3_success_time.text()
    assert "v1.0.3" in dialog.latest_label.text()
    assert failed.last_success == state.last_success
    assert not dialog.v3_update_button.isEnabled()
    assert dialog.v3_check_button.geometry().bottom() < dialog.height()
    dialog.close()


def test_notes_marker_must_match_current_version(tmp_path):
    marker = tmp_path / "update-release-notes.txt"
    for text in ("# MatrixStudio v3.0.2\nwrong notes", "unversioned old notes",
                 json.dumps({"version": "v3.0.2", "notes": "wrong notes"})):
        marker.write_text(text, encoding="utf-8")
        assert release.update_release_notes(tmp_path) is None
    marker.write_text(json.dumps({"version": __version__, "notes": "# 正确说明"}), encoding="utf-8")
    assert release.update_release_notes(tmp_path) == "# 正确说明"
    marker.write_text(f"# MatrixStudio v{__version__}\nmatching legacy notes", encoding="utf-8")
    assert "matching legacy" in release.update_release_notes(tmp_path)
    (tmp_path / "RELEASE_NOTES.md").write_text("# MatrixStudio v3.0.2\nwrong notes", encoding="utf-8")
    assert "wrong notes" not in release.current_release_notes(tmp_path)


def test_first_launch_notes_once_with_automatic_disabled(app, monkeypatch):
    store = Store()
    store.setValue(about.V3_AUTOMATIC_KEY, False)
    controller = release.ReleaseController(app, service=service(Fetch()))
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: None)
    owner = QWidget()
    startup = about.check_updates_on_startup(owner, release_mode=True)
    assert startup is not None
    startup._start()
    assert store.value(about.V3_NOTES_SEEN_KEY) == __version__
    assert startup._popup.v3_notes_tabs.currentIndex() == 0
    assert not controller.checking
    assert about.check_updates_on_startup(owner, release_mode=True) is None
    startup._popup.close()
    owner.close()


@pytest.mark.parametrize("tag", ["v3.0.0", "v3.0.1", "v3.0.2", "3.0.2", "V3.0.1", "v3.0.2+old"])
def test_retired_cache_is_erased_without_resetting_other_settings(tag):
    store, clock = Store(), Clock()
    record = release.Release(tag, "old notes", release.REPOSITORY + "/releases/tag/" + tag,
                             (archive_name(tag), "SHA256SUMS.txt"))
    cached = release.ReleaseState("newer", "old message", record, clock.now, clock.now,
                                  clock.now + 99999, clock.now + 99999, 5, '"old-etag"')
    store.setValue(release.CACHE_KEY, json.dumps(asdict(cached)))
    store.setValue("theme", "user-theme")
    store.setValue(about.V3_AUTOMATIC_KEY, True)
    fetch = Fetch(URLError("offline"))
    checker = service(fetch, store, clock)
    assert checker.state.release is None and not checker.state.newer
    assert checker.state.etag == "" and checker.state.next_check == 0
    assert checker.state.last_success == 0 and checker.state.api_retry_at == 0
    assert store.value(release.CACHE_KEY) == ""
    state = checker.check()
    assert state.status == "offline" and not state.release and not state.newer
    assert len(fetch.requests) == 1 and not fetch.requests[0].get_header("If-none-match")
    assert store.value("theme") == "user-theme" and store.value(about.V3_AUTOMATIC_KEY) is True
    restored = service(Fetch(), store, clock)
    assert restored.state.release is None and not restored.state.newer


@pytest.mark.parametrize("tag", ["v3.0.0", "v3.0.1", "v3.0.2", "3.0.2", "V3.0.1", "v3.0.2+old"])
def test_retired_api_result_never_becomes_an_update(tag):
    from urllib.parse import quote
    raw = payload(tag.split("+")[0], tag_name=tag,
                  html_url=release.REPOSITORY + "/releases/tag/" + quote(tag, safe=""), assets=[])
    checker = service(Fetch(Response(raw)))
    state = checker.check()
    assert state.status == "service_error" and not state.release and not state.newer
    assert not release.ReleaseState(release=release.Release(tag, "", "")).newer


@pytest.mark.parametrize("tag", ["v3.0.0", "v3.0.1", "v3.0.2"])
def test_retired_website_fallback_is_not_accepted(tag):
    fetch = Fetch(error(503), *website(tag))
    state = service(fetch).check()
    assert state.status == "service_error" and not state.release and not state.newer
    assert len(fetch.requests) == 2  # Rejected before requesting retired assets.


@pytest.mark.parametrize("tag", ["v1.0.3", "v2.0.0", "v3.0.3", "v4.0.0"])
def test_retirement_is_not_a_major_version_ceiling(tag):
    state = service(Fetch(Response(payload(tag)))).check()
    assert state.newer and state.version == tag and state.release.installable


@pytest.mark.parametrize("installed", [False, True])
def test_about_has_no_retired_version_prompt(app, monkeypatch, tmp_path, installed):
    store = Store()
    controller = release.ReleaseController(app, service=service(Fetch()))
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: tmp_path if installed else None)
    dialog = about.AboutDialog(release_mode=True, check_on_open=False)
    labels = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    for old in ("3.0.0", "3.0.1", "3.0.2"):
        assert old not in labels and old not in dialog.v3_current_notes.toPlainText()
    assert "完整包" in dialog.v3_install_hint.text()
    assert ("回滚" if installed else "源码运行") in dialog.v3_install_hint.text()
    assert not dialog.v3_update_button.isEnabled()
    dialog.close()


def test_user_facing_docs_do_not_advertise_retired_releases():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ("README.md", "RELEASE_NOTES.md", "CHANGELOG.md", "docs/v3-user-guide.md"):
        text = (root / name).read_text(encoding="utf-8")
        assert not any(tag in text for tag in ("3.0.0", "3.0.1", "3.0.2")), name
    migration = (root / "docs/legacy-migration.md").read_text(encoding="utf-8")
    assert "v3.0.2" in migration and "手动" in migration and "SHA256" in migration
    assert "不可仅替换 EXE" in (root / "RELEASE_NOTES.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("tag", ["v1.0.1", "v1.0.2", "v1.0.3"])
@pytest.mark.parametrize("limited", [False, True])
def test_about_failure_marks_cached_result_and_refreshes(app, monkeypatch, tmp_path, tag, limited):
    store, clock = Store(), Clock()
    failures = ([error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(clock.now + 300)}),
                 error(503, url=release.LATEST_URL)] if limited else [URLError("offline")])
    fetch = Fetch(Response(payload(tag)), *failures, Response(payload("v1.0.4")))
    checker = service(fetch, store, clock)
    first = checker.check()
    controller = release.ReleaseController(app, service=checker)
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: tmp_path)
    dialog = about.AboutDialog(release_mode=True, check_on_open=False)
    assert "最新正式版" in dialog.latest_label.text()
    clock.advance(release.MANUAL_INTERVAL)
    failed = checker.check(manual=True)
    dialog._v3_checked(failed)
    assert failed.status == ("rate_limited" if limited else "offline")
    assert failed.from_cache and not failed.latest_confirmed
    assert failed.release == first.release and failed.last_success == first.last_success
    assert "缓存" in dialog.latest_label.text() and tag in dialog.latest_label.text()
    assert "最新正式版" not in dialog.latest_label.text()
    assert "缓存" in dialog.v3_notes_tabs.tabText(1)
    assert "暂时无法确认最新版本" in dialog.v3_status.text()
    assert "离线" in dialog.v3_status.text()
    assert ("当前版本高于缓存结果" in dialog.v3_status.text()) == (tag == "v1.0.1")
    assert "保留上次成功结果（缓存）" in dialog.v3_success_time.text()
    assert about.datetime.fromtimestamp(first.last_success).strftime("%Y-%m-%d %H:%M") in dialog.v3_success_time.text()
    assert "自动重查不早于" in dialog.v3_success_time.text()
    assert ("API 重试不早于" in dialog.v3_success_time.text()) == limited
    assert dialog.v3_update_button.isEnabled() == (tag == "v1.0.3")
    assert "新功能" in dialog.v3_notes.toPlainText()
    restored = service(Fetch(), store, clock)
    assert restored.state.release == first.release and restored.state.last_success == first.last_success
    clock.now = failed.next_check
    refreshed = checker.check()
    dialog._v3_checked(refreshed)
    assert refreshed.latest_confirmed and not refreshed.from_cache and refreshed.failures == 0
    assert refreshed.last_success == clock.now
    assert dialog.latest_label.text() == "最新正式版  v1.0.4"
    assert dialog.v3_notes_tabs.tabText(1) == "最新正式版说明"
    assert "无法确认" not in dialog.v3_status.text() and "缓存" not in dialog.v3_success_time.text()
    dialog.close()


@pytest.mark.parametrize("source", ["api", "website"])
def test_older_response_cannot_overwrite_newer_success(source):
    store, clock = Store(), Clock()
    answers = ([Response(payload("v1.0.1"))] if source == "api" else
               [error(429, {"Retry-After": "120"}), *website("v1.0.1")])
    checker = service(Fetch(Response(payload("v1.0.3"), headers={"ETag": '"good"'}), *answers), store, clock)
    first = checker.check()
    clock.advance(release.MANUAL_INTERVAL)
    failed = checker.check(manual=True)
    assert failed.version == "v1.0.3" and failed.release == first.release
    assert failed.last_success == first.last_success and failed.etag == first.etag
    assert not failed.latest_confirmed and failed.from_cache and failed.failures == 1
    assert "返回版本低于上次成功结果" in failed.message
    assert failed.status == ("service_error" if source == "api" else "rate_limited")
    if source == "website":
        assert failed.next_check == clock.now + 120
    restored = service(Fetch(), store, clock)
    assert restored.state.version == first.version and restored.state.last_success == first.last_success


def test_website_refresh_is_confirmed_and_keeps_api_retry_visible(app, monkeypatch):
    store, clock = Store(), Clock()
    checker = service(Fetch(Response(payload("v1.0.1")),
                            error(429, {"Retry-After": "120"}), *website("v1.0.2")), store, clock)
    checker.check()
    clock.advance(release.MANUAL_INTERVAL)
    state = checker.check(manual=True)
    assert state.latest_confirmed and state.source == "website" and state.etag == ""
    assert state.version == "v1.0.2" and state.last_success == clock.now
    assert state.api_retry_at == clock.now + 120
    controller = release.ReleaseController(app, service=checker)
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: None)
    dialog = about.AboutDialog(release_mode=True, check_on_open=False)
    assert dialog.latest_label.text() == "最新正式版  v1.0.2"
    assert "官方发布页" in dialog.v3_status.text()
    assert "API 重试不早于" in dialog.v3_success_time.text()
    assert "缓存" not in dialog.v3_notes_tabs.tabText(1)
    dialog.close()


def test_loaded_and_throttled_success_is_not_a_fresh_confirmation(app):
    store, clock = Store(), Clock()
    checker = service(Fetch(Response(payload())), store, clock)
    assert checker.check().latest_confirmed
    assert not checker.check().latest_confirmed
    loaded = service(Fetch(), store, clock)
    assert loaded.state.from_cache and not loaded.state.latest_confirmed
    controller = release.ReleaseController(app, service=checker)
    assert controller.check(manual=True) is None
    assert controller.state.from_cache and not controller.state.latest_confirmed


def test_unconditional_304_does_not_confirm_website_cache():
    clock = Clock()
    checker = service(Fetch(error(503), *website(), error(304)), clock=clock)
    first = checker.check()
    assert first.latest_confirmed and first.source == "website"
    clock.advance(release.MANUAL_INTERVAL)
    state = checker.check(manual=True)
    assert not state.latest_confirmed and state.last_success == first.last_success
    assert state.release == first.release and state.status == "service_error"


@pytest.mark.parametrize("installed", [False, True])
def test_about_throttled_current_and_missing_assets_recover(app, monkeypatch, tmp_path, installed):
    store, clock = Store(), Clock()
    checker = service(Fetch(Response(payload("v1.0.2")), Response(payload(assets=[])),
                            Response(payload())), store, clock)
    checker.check()
    controller = release.ReleaseController(app, service=checker)
    monkeypatch.setattr(release, "release_controller", lambda: controller)
    monkeypatch.setattr(about, "QSettings", lambda *args: store)
    monkeypatch.setattr(about.v3_update, "installed_directory", lambda: tmp_path if installed else None)
    dialog = about.AboutDialog(release_mode=True, check_on_open=False)
    assert "当前已是最新正式版本" in dialog.v3_status.text()
    assert controller.check(manual=True) is None
    assert "当前已是最新正式版本" not in dialog.v3_status.text()
    assert "未发起新查询" in dialog.v3_status.text() and "缓存" in dialog.latest_label.text()
    assert "当前已是最新正式版本" not in checker.check().message
    clock.advance(release.MANUAL_INTERVAL)
    missing = checker.check(manual=True)
    dialog._v3_checked(missing)
    assert "未提供匹配" in dialog.v3_install_hint.text()
    assert not dialog.v3_update_button.isEnabled()
    clock.advance(release.MANUAL_INTERVAL)
    refreshed = checker.check(manual=True)
    dialog._v3_checked(refreshed)
    assert refreshed.latest_confirmed and refreshed.release.installable
    assert "未提供匹配" not in dialog.v3_install_hint.text()
    assert ("回滚" if installed else "源码运行") in dialog.v3_install_hint.text()
    assert dialog.v3_update_button.isEnabled() == installed
    dialog.close()
