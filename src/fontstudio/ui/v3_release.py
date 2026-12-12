"""Anonymous, repository-scoped V3 release discovery and shared application state.

No credentials, gh configuration, cookies or third-party mirrors are consulted.
ReleaseService is synchronous and injectable; ReleaseController owns its Qt worker.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from http.client import HTTPException
import json
from pathlib import Path
import socket
import threading
import time
import re
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PySide6.QtCore import QObject, QSettings, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication

from fontstudio import __version__
from fontstudio.updates import stable_version
from fontstudio.ui.v3_update import REPOSITORY, archive_name, asset_url

API_URL = "https://api.github.com/repos/shi-de/MatrixStudio/releases/latest"
LATEST_URL = REPOSITORY + "/releases/latest"
CACHE_KEY = "updates/v3_release_state_v1"
SUCCESS_INTERVAL = 6 * 60 * 60
MANUAL_INTERVAL = 60
FAILURE_INTERVAL = 30
MAX_BACKOFF = 60 * 60
MAX_RESPONSE = 2 * 1024 * 1024
TIMEOUT = 8
# Withdrawn artifacts from before the initial stable release, not a major-version ceiling.
RETIRED_VERSIONS = frozenset({(3, 0, 0), (3, 0, 1), (3, 0, 2)})


def _retired(tag):
    return stable_version(tag) in RETIRED_VERSIONS


def _official(url: str, *, api=False) -> bool:
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.username or parts.password
                or parts.port not in (None, 443) or parts.query or parts.fragment):
            return False
        if api:
            return url == API_URL
        return (parts.hostname == "github.com"
                and parts.path.startswith("/shi-de/MatrixStudio/releases/"))
    except ValueError:
        return False


def _tag_url(url: str) -> str:
    prefix = REPOSITORY + "/releases/tag/"
    if not _official(url) or not url.startswith(prefix):
        raise ValueError("发布页来源不是 MatrixStudio 官方仓库。")
    tag = unquote(url[len(prefix):])
    if stable_version(tag) is None or url != prefix + quote(tag, safe=""):
        raise ValueError("发布页标签无效或不是稳定版本。")
    if _retired(tag):
        raise ValueError("发布版本已退役。")
    return tag


class _OfficialRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # API redirects are never accepted; the website may redirect latest to tag.
        if not _official(req.full_url) or not _official(newurl):
            raise ValueError("更新查询跳转离开了官方仓库。")
        if newurl != LATEST_URL:
            _tag_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    release_url: str
    assets: tuple[str, ...] = ()

    @property
    def installable(self):
        return {archive_name(self.version), "SHA256SUMS.txt"}.issubset(self.assets)


@dataclass(frozen=True)
class ReleaseState:
    status: str = "idle"
    message: str = "尚未成功查询。联网后可检查官方正式版。"
    release: Release | None = None
    last_success: float = 0
    last_attempt: float = 0
    next_check: float = 0
    api_retry_at: float = 0
    failures: int = 0
    etag: str = ""
    source: str = ""
    from_cache: bool = False
    current_version: str = __version__

    @property
    def newer(self):
        latest = stable_version(self.release.version) if self.release else None
        current = stable_version(self.current_version)
        return bool(latest and current and not _retired(self.release.version) and latest > current)

    @property
    def latest_confirmed(self):
        """Only a successful check (including API 304) confirms Latest now."""
        return bool(self.release and self.status in {"current", "newer"} and not self.from_cache)

    @property
    def below_current(self):
        cached = stable_version(self.version)
        current = stable_version(self.current_version)
        return bool(cached and current and cached < current)

    def cached(self):
        message = ("未发起新查询，保留上次成功结果。" if self.release and self.status in {"current", "newer"}
                   else self.message)
        return replace(self, from_cache=bool(self.release), message=message)

    @property
    def version(self):
        return self.release.version if self.release else ""

    @property
    def notes(self):
        return self.release.notes if self.release else ""

    @property
    def release_url(self):
        return self.release.release_url if self.release else LATEST_URL


class _ReleaseHTML(HTMLParser):
    """Extract asset links and readable release body without loading any resources."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.text = []
        self.depth = 0
        self.skip = 0
        self.unstable = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "href" in attrs:
            self.links.append(attrs["href"])
        if self.depth:
            if tag not in {"br", "img", "hr", "input", "wbr", "source", "meta", "link"}:
                self.depth += 1
            if tag in {"script", "style"}:
                self.skip += 1
            if tag in {"p", "div", "li", "h1", "h2", "h3", "pre", "br"}:
                self.text.append("\n")
            if tag == "li":
                self.text.append("- ")
            if tag in {"h1", "h2", "h3"}:
                self.text.append("#" * int(tag[1]) + " ")
            if tag in {"strong", "b"}:
                self.text.append("**")
        elif "markdown-body" in attrs.get("class", "").split():
            self.depth = 1

    def handle_endtag(self, tag):
        if self.depth:
            if tag in {"strong", "b"}:
                self.text.append("**")
            self.depth -= 1
            if tag in {"script", "style"} and self.skip:
                self.skip -= 1
            if tag in {"p", "div", "li", "h1", "h2", "h3", "pre"}:
                self.text.append("\n")

    def handle_data(self, data):
        if not self.depth and data.strip().casefold() in {"pre-release", "prerelease", "draft"}:
            self.unstable = True
        if self.depth and not self.skip:
            self.text.append(data)


def _parse_api(raw: bytes) -> Release:
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("draft") is not False or data.get("prerelease") is not False:
        raise ValueError("官方查询未返回稳定发布。")
    tag = data.get("tag_name", "")
    if not isinstance(tag, str) or stable_version(tag) is None:
        raise ValueError("发布标签不是稳定版本。")
    url = REPOSITORY + "/releases/tag/" + quote(tag, safe="")
    if data.get("html_url") != url:
        raise ValueError("发布来源与官方仓库标签不匹配。")
    _tag_url(url)  # Also rejects withdrawn releases returned by stale upstream responses.
    assets = []
    items = data.get("assets", [])
    if not isinstance(items, list):
        raise ValueError("发布资产列表无效。")
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if isinstance(name, str) and name in {archive_name(tag), "SHA256SUMS.txt"}:
            if item.get("browser_download_url") != asset_url(tag, name):
                raise ValueError("安装包来源与官方发布标签不匹配。")
            assets.append(name)
    notes = data.get("body")
    return Release(tag, notes if isinstance(notes, str) and notes else "此版本未提供发布说明。", url, tuple(assets))


def _retry_at(headers, now):
    retry = 0.0
    raw = headers.get("Retry-After", "")
    try:
        retry = now + max(0, float(raw))
    except (ValueError, TypeError):
        try:
            date = parsedate_to_datetime(raw)
            retry = date.replace(tzinfo=date.tzinfo or timezone.utc).timestamp()
        except (ValueError, TypeError, OverflowError):
            pass
    try:
        retry = max(retry, float(headers.get("X-RateLimit-Reset", 0)))
    except (ValueError, TypeError):
        pass
    return max(now + FAILURE_INTERVAL, retry)

def _rate_limited(exc):
    headers = exc.headers or {}
    return exc.code == 429 or (exc.code == 403 and (
        headers.get("X-RateLimit-Remaining") == "0" or bool(headers.get("Retry-After"))
        or (bool(headers.get("X-RateLimit-Reset")) and headers.get("X-RateLimit-Remaining", "0") == "0")))



class ReleaseService:
    def __init__(self, settings=None, *, opener=None, clock=time.time, current_version=__version__):
        self.settings = settings if settings is not None else QSettings("MatrixStudio", "MatrixStudio")
        self.clock = clock
        self.fetch = opener or build_opener(_OfficialRedirect()).open
        self.current_version = current_version
        self._lock = threading.Lock()
        self.state = self._load()

    def _load(self):
        try:
            raw = str(self.settings.value(CACHE_KEY, "") or "")
            if not raw or len(raw) > MAX_RESPONSE * 2:
                return ReleaseState(current_version=self.current_version)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("缓存格式无效")
            release = data.pop("release", None)
            if release is not None:
                if not isinstance(release, dict) or not release:
                    raise ValueError("缓存发布记录无效")
                if _retired(release.get("version", "")):
                    # Drop all associated ETags/timers so a deleted release cannot survive
                    # offline or obtain a 304 response on the next request.
                    self.settings.setValue(CACHE_KEY, "")
                    self.settings.sync()
                    return ReleaseState(current_version=self.current_version)
                tag = _tag_url(release["release_url"])
                if tag != release["version"]:
                    raise ValueError("缓存标签不匹配")
                names = tuple(release.get("assets", []))
                if not set(names).issubset({archive_name(tag), "SHA256SUMS.txt"}):
                    raise ValueError("缓存资产无效")
                release = Release(tag, str(release["notes"]), release["release_url"], names)
            data["current_version"] = self.current_version
            data["release"] = release
            data["from_cache"] = True
            state = ReleaseState(**data)
            if not isinstance(state.etag, str) or len(state.etag) > 1024 or "\r" in state.etag or "\n" in state.etag:
                raise ValueError("缓存 ETag 无效")
            if not isinstance(state.failures, int) or (state.last_success and not release):
                raise ValueError("缓存成功记录无效")
            for field in ("last_success", "last_attempt", "next_check", "api_retry_at", "failures"):
                value = getattr(state, field)
                if not isinstance(value, (int, float)) or not 0 <= value < float("inf"):
                    raise ValueError("缓存时间无效")
            if release and state.status in {"current", "newer"}:
                newer = stable_version(release.version) > stable_version(self.current_version) if stable_version(self.current_version) else False
                state = replace(state, status="newer" if newer else "current",
                                message="上次成功查询的缓存结果，暂时无法确认最新版本。")
            return state
        except (ValueError, TypeError, KeyError, OverflowError, AttributeError):
            return ReleaseState(current_version=self.current_version)

    def _save(self):
        self.settings.setValue(CACHE_KEY, json.dumps(asdict(self.state), ensure_ascii=False))
        self.settings.sync()
        return self.state

    def _read(self, url, *, etag="", html=False):
        if not (_official(url, api=True) or _official(url)):
            raise ValueError("非官方查询地址。")
        headers = {"User-Agent": f"MatrixStudio/{self.current_version} anonymous-release-check", "Accept": "text/html" if html else "application/vnd.github+json"}
        if etag:
            headers["If-None-Match"] = etag
        with self.fetch(Request(url, headers=headers), timeout=TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError("发布信息超过大小限制。")
            final = response.geturl() if hasattr(response, "geturl") else url
            if final != url and (url == API_URL or not _official(final)):
                raise ValueError("发布信息跳转来源无效。")
            return raw, response.headers, final

    def _website(self):
        raw, _, final = self._read(LATEST_URL, html=True)
        tag = _tag_url(final)
        page = _ReleaseHTML()
        page.feed(raw.decode("utf-8"))
        if page.unstable:
            raise ValueError("官方发布页标记为草稿或预发布。")
        expanded = REPOSITORY + "/releases/expanded_assets/" + quote(tag, safe="")
        raw, _, final_assets = self._read(expanded, html=True)
        if final_assets != expanded:
            raise ValueError("发布资产来源无效。")
        assets = _ReleaseHTML()
        assets.feed(raw.decode("utf-8"))
        names = []
        for name in (archive_name(tag), "SHA256SUMS.txt"):
            expected = asset_url(tag, name)
            if any(urljoin(REPOSITORY, link) == expected for link in assets.links):
                names.append(name)
        # The fallback must prove both the tag and the exact installation assets.
        if len(names) != 2:
            raise ValueError("官方发布页缺少对应版本安装包或 SHA256SUMS.txt。")
        notes = "".join(page.text).strip() or "此版本未提供发布说明；可打开官方发布页查看。"
        return Release(tag, notes, REPOSITORY + "/releases/tag/" + quote(tag, safe=""), tuple(names))

    def check(self, *, manual=False):
        if not self._lock.acquire(blocking=False):
            return replace(self.state, status="checking", message="正在查询官方发布信息…")
        try:
            return self._check(manual=manual)
        finally:
            self._lock.release()

    def _check(self, *, manual):
        now = self.clock()
        old = self.state
        due = old.next_check
        if manual and old.failures == 0:
            due = min(due, old.last_attempt + MANUAL_INTERVAL)
        if now < due:
            return old.cached()
        etag, api_retry = old.etag, old.api_retry_at
        source = "api"
        failure = None
        release = None
        unchanged = False
        if now >= api_retry:
            try:
                raw, headers, _ = self._read(API_URL, etag=etag)
                release = _parse_api(raw)
                etag = headers.get("ETag", "")
                if headers.get("X-RateLimit-Remaining") == "0":
                    api_retry = _retry_at(headers, now)
            except HTTPError as exc:
                if exc.code == 304 and old.release and etag and old.source == "api":
                    release, unchanged = old.release, True
                else:
                    failure = exc
                    if _rate_limited(exc) or (exc.headers or {}).get("Retry-After"):
                        api_retry = _retry_at(exc.headers or {}, now)
                exc.close()
            except (URLError, OSError, HTTPException, ValueError, UnicodeError, RecursionError, TypeError, AttributeError) as exc:
                failure = exc
        else:
            failure = HTTPError(API_URL, 429, "API cooldown", {}, None)
        # Website fallback is useful for public egress API limits and API outages.
        # Network failures do not trigger another connection with the same failure.
        if release is None and isinstance(failure, HTTPError) and failure.code in (403, 404, 429, 500, 502, 503, 504):
            try:
                release = self._website()
                source, etag = "website", ""
            except (HTTPError, URLError, OSError, HTTPException, ValueError, UnicodeError, RecursionError, TypeError, AttributeError) as exc:
                if isinstance(exc, HTTPError):
                    if _rate_limited(exc) or (exc.headers or {}).get("Retry-After"):
                        api_retry = max(api_retry, _retry_at(exc.headers or {}, now))
                    exc.close()
                # Preserve the rate-limit diagnosis when the fallback also fails.
                if failure.code not in (403, 429):
                    failure = exc
        # A stale API/proxy/website response must not downgrade a known good result.
        regressed = bool(release and old.release
                         and stable_version(release.version) < stable_version(old.version))
        if regressed:
            release = None
            failure = failure or ValueError("发布查询返回较旧版本。")
        if release is not None:
            newer = stable_version(release.version) > stable_version(self.current_version) if stable_version(self.current_version) else False
            message = "发现新的正式版本。" if newer else "当前已是最新正式版本。"
            if stable_version(self.current_version) and stable_version(release.version) < stable_version(self.current_version):
                message = "当前版本高于本次查询结果。"
            if source == "website":
                message += " 已通过官方发布页查询。"
            if unchanged:
                message += " 官方信息未变化（304）。"
            self.state = ReleaseState("newer" if newer else "current", message, release,
                                      now, now, now + SUCCESS_INTERVAL, api_retry, 0,
                                      etag, source, False, self.current_version)
        else:
            status, message = self._failure(failure)
            if regressed:
                message += " 返回版本低于上次成功结果，已忽略；暂时无法确认最新版本。"
            failures = old.failures + 1
            backoff = min(MAX_BACKOFF, FAILURE_INTERVAL * 2 ** min(failures - 1, 7))
            next_check = max(now + backoff, api_retry)
            self.state = replace(old, status=status, message=message, last_attempt=now,
                                 next_check=next_check, api_retry_at=api_retry,
                                 failures=failures, from_cache=bool(old.release))
        return self._save()

    @staticmethod
    def _failure(exc):
        reason = exc.reason if isinstance(exc, URLError) else exc
        if isinstance(exc, HTTPError):
            if _rate_limited(exc):
                return "rate_limited", "GitHub 公共匿名请求已限流；将在限制解除后重试。"
            if exc.code == 403:
                return "denied", "GitHub 拒绝了公开发布查询，请稍后重试或查看官方发布页。"
            return "service_error", "GitHub 发布服务暂时不可用，请稍后重试。"
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "timeout", "查询超时，请稍后重试。"
        if isinstance(exc, (URLError, OSError, HTTPException)):
            return "offline", "无法连接 GitHub，请检查网络连接。"
        return "service_error", "官方发布信息无效，已安全忽略。"


class _CheckTask(QThread):
    completed = Signal(object)

    def __init__(self, service, manual, parent):
        super().__init__(parent)
        self.service, self.manual = service, manual

    def run(self):
        try:
            state = self.service.check(manual=self.manual)
        except Exception:
            old = self.service.state
            state = replace(old, status="service_error", message="更新查询未能完成，请稍后重试。",
                            last_attempt=self.service.clock(), failures=old.failures + 1,
                            next_check=self.service.clock() + FAILURE_INTERVAL,
                            from_cache=bool(old.release))
            self.service.state = state
        self.completed.emit(state)


class ReleaseController(QObject):
    """One application-owned controller shared by startup, About and the sidebar.

    Connect changed(ReleaseState), read state, and call check(manual=True/False).
    Every consumer receives the same result, including cached failure diagnostics.
    """
    changed = Signal(object)
    completed = Signal(object)

    def __init__(self, parent=None, *, service=None):
        super().__init__(parent)
        self.service = service if service is not None else ReleaseService()
        self.state = self.service.state
        self._job = None
        app = QApplication.instance()
        if app:
            app.aboutToQuit.connect(self._wait)

    @property
    def checking(self):
        return self._job is not None

    def check(self, *, manual=False):
        if self._job is not None:
            return self._job
        now = self.service.clock()
        due = self.state.next_check
        if manual and self.state.failures == 0:
            due = min(due, self.state.last_attempt + MANUAL_INTERVAL)
        if now < due:
            self.state = self.state.cached()
            self.changed.emit(self.state)
            return None
        job = _CheckTask(self.service, manual, self)
        self._job = job
        self.state = replace(self.state, status="checking", message="正在查询官方发布信息…",
                             from_cache=bool(self.state.release))
        job.completed.connect(self._completed)
        job.finished.connect(self._finished)
        self.changed.emit(self.state)
        job.start()
        return job

    @Slot(object)
    def _completed(self, state):
        self.state = state
        self.changed.emit(state)
        self.completed.emit(state)

    @Slot()
    def _finished(self):
        job, self._job = self._job, None
        if job:
            job.deleteLater()

    @Slot()
    def _wait(self):
        if self._job:
            self._job.wait()


def release_controller() -> ReleaseController:
    app = QApplication.instance()
    if app is None:
        raise RuntimeError("ReleaseController requires QApplication")
    controller = getattr(app, "_matrixstudio_release_controller", None)
    if controller is None:
        controller = ReleaseController(app)
        app._matrixstudio_release_controller = controller
    return controller


def _notes_match(text: str) -> bool:
    heading = text.lstrip().split("\n", 1)[0]
    match = re.search(r"(?<![\w.])[vV]?(\d+\.\d+\.\d+)(?![\w.+-])", heading)
    return bool(match and stable_version(match.group(1)) == stable_version(__version__))


def current_release_notes(install: Path | None = None) -> str:
    """Read only the bundled current version's notes, without a connection."""
    root = install or Path(__file__).resolve().parents[3]
    try:
        with (root / "RELEASE_NOTES.md").open(encoding="utf-8-sig") as stream:
            text = stream.read(MAX_RESPONSE).split("\n---\n", 1)[0].strip()
        if _notes_match(text):
            return text
    except (OSError, UnicodeError):
        pass
    return f"# MatrixStudio {__version__}\n\n当前安装包未附带对应版本的发布说明。"


def update_release_notes(install: Path) -> str | None:
    """A previous update's marker must never masquerade as current release notes."""
    try:
        with (install / "update-release-notes.txt").open(encoding="utf-8-sig") as stream:
            text = stream.read(128 * 1024)
        if text.lstrip().startswith("{"):
            data = json.loads(text)
            if (isinstance(data, dict) and isinstance(data.get("version"), str)
                    and stable_version(data["version"]) == stable_version(__version__)
                    and isinstance(data.get("notes"), str)):
                return data["notes"][:65536]
            return None
        # Older installers stored plain Markdown. Accept only an explicit matching heading.
        return text[:65536] if _notes_match(text) else None
    except (OSError, ValueError, TypeError, UnicodeError):
        return None
