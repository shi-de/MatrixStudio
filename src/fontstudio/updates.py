"""Opt-in, read-only GitHub release checks. No project data is transmitted."""
from __future__ import annotations

from dataclasses import dataclass
from http.client import HTTPException
import json
import re
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fontstudio import __version__

MAX_RESPONSE_BYTES = 256 * 1024
REQUEST_TIMEOUT = 8
REPOSITORY_KEY = "updates/repository"
SPONSOR_KEY = "updates/sponsor_url"
AUTOMATIC_KEY = "updates/automatic"


def normalize_repository(value: str) -> str:
    """Accept only an HTTPS GitHub owner/repository URL, never an API URL."""
    value = value.strip()
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/([A-Za-z0-9_.-]{1,100})/?",
        value, re.IGNORECASE,
    )
    if not match:
        raise ValueError("仓库地址必须为 https://github.com/所有者/仓库，不可含查询参数或其他路径。")
    owner, repository = match.groups()
    if repository.endswith(".git"):
        repository = repository[:-4]
    if not repository or repository in {".", ".."}:
        raise ValueError("请填写有效的 GitHub 仓库名称。")
    return f"https://github.com/{owner}/{repository}"


def normalize_sponsor_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parts = urlsplit(value)
        valid = (parts.scheme == "https" and parts.hostname and not parts.username
                 and not parts.password and parts.port in (None, 443)
                 and not any(char.isspace() or ord(char) < 32 for char in value))
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("赞助地址必须是有效的 HTTPS 网页地址，且不可包含账户信息。")
    return value


def stable_version(value: str) -> tuple[int, int, int] | None:
    """Stable SemVer only; optional v prefix/build metadata, no prereleases."""
    match = re.fullmatch(
        r"[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", value,
    )
    if not match or any(len(part) > 12 for part in match.groups()):
        return None
    return tuple(int(part) for part in match.groups())


@dataclass(frozen=True)
class UpdateConfig:
    repository: str = ""
    sponsor_url: str = ""
    automatic: bool = False

    @property
    def can_check_automatically(self) -> bool:
        return bool(self.repository and self.automatic)


def load_config(settings=None) -> UpdateConfig:
    if settings is None:
        from PySide6.QtCore import QSettings
        settings = QSettings("FontStudio", "FontStudio")
    try:
        repository = normalize_repository(str(settings.value(REPOSITORY_KEY, "") or ""))
    except ValueError:
        repository = ""
    try:
        sponsor = normalize_sponsor_url(str(settings.value(SPONSOR_KEY, "") or ""))
    except ValueError:
        sponsor = ""
    automatic = str(settings.value(AUTOMATIC_KEY, False)).lower() in {"true", "1"}
    return UpdateConfig(repository, sponsor, automatic)


@dataclass(frozen=True)
class UpdateResult:
    status: str
    message: str
    version: str = ""
    notes: str = ""
    release_url: str = ""

    @property
    def newer(self) -> bool:
        return self.status == "newer"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not let even a server redirect expand the permitted request surface.
        return None


def check_for_updates(
    repository: str, current_version: str = __version__, *, opener: Callable | None = None,
) -> UpdateResult:
    """Fetch one bounded stable-release JSON document; injectable opener for offline tests.

    opener receives (urllib.request.Request, timeout=seconds) and returns a context
    manager with read(size). Only the GitHub releases/latest endpoint is requested.
    """
    if not repository or not repository.strip():
        return UpdateResult("unconfigured", "尚未配置自己的 GitHub 仓库，不会连接网络。")
    try:
        repository = normalize_repository(repository)
    except ValueError as exc:
        return UpdateResult("error", str(exc))
    current = stable_version(current_version)
    if current is None:
        return UpdateResult("error", "当前版本号无法识别，已跳过更新检查。")
    slug = repository.removeprefix("https://github.com/")
    request = Request(
        f"https://api.github.com/repos/{slug}/releases/latest",
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"FontStudio/{__version__}"},
        method="GET",
    )
    try:
        fetch = opener or build_opener(_NoRedirect()).open
        with fetch(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return UpdateResult("error", "更新信息超过安全大小限制，已停止读取。")
        data = json.loads(raw.decode("utf-8"))
    except HTTPError as exc:
        exc.close()
        if exc.code == 404:
            return UpdateResult("no_release", "尚无可用的公开稳定版本，或仓库不存在。")
        if exc.code in (403, 429):
            return UpdateResult("error", "GitHub 暂时限制了请求，请稍后再试。")
        return UpdateResult("error", "GitHub 未能提供更新信息，请稍后再试。")
    except (URLError, OSError, TimeoutError, HTTPException):
        return UpdateResult("error", "无法连接 GitHub 或请求超时，请检查网络后重试。")
    except (ValueError, UnicodeError, RecursionError):
        return UpdateResult("error", "更新信息格式无效，已安全忽略。")
    if not isinstance(data, dict):
        return UpdateResult("error", "更新信息格式无效，已安全忽略。")
    if data.get("draft") is not False or data.get("prerelease") is not False:
        return UpdateResult("ignored", "已忽略草稿或预发布版本。")
    tag = data.get("tag_name")
    version = stable_version(tag) if isinstance(tag, str) else None
    if version is None:
        return UpdateResult("ignored", "发布版本号无法识别，已安全忽略。")
    notes = data.get("body")
    release_url = f"{repository}/releases/tag/{quote(tag, safe='')}"
    if version <= current:
        return UpdateResult("current", "当前已是最新稳定版本。", tag,
                            notes if isinstance(notes, str) and notes else "此版本未提供更新说明。", release_url)
    return UpdateResult(
        "newer", "发现新的稳定版本。", tag,
        notes if isinstance(notes, str) and notes else "此版本未提供更新说明。",
        release_url,
    )
