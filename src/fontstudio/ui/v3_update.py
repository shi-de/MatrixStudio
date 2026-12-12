"""Verified V3 release staging and post-exit Windows directory replacement."""
from __future__ import annotations

import hashlib
import http.client
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import ssl
import stat
import subprocess
import sys
import time
import uuid
import zipfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fontstudio.updates import stable_version

REPOSITORY = "https://github.com/shi-de/MatrixStudio"
MAX_ARCHIVE = 1024 * 1024 * 1024
MAX_UNPACKED = 2 * 1024 * 1024 * 1024
MAX_FILES = 20000
MAX_SUMS = 256 * 1024

FETCH_ATTEMPTS = 3
FETCH_BACKOFF = (0.5, 1.5)


@dataclass(frozen=True)
class UpdateFailure:
    error_type: str
    message: str
    phase: str


def _transient_fetch_error(exc):
    if isinstance(exc, HTTPError):
        return exc.code in {408, 425, 429, 500, 502, 503, 504}
    if isinstance(exc, URLError):
        return _transient_fetch_error(exc.reason) if isinstance(exc.reason, BaseException) else False
    if isinstance(exc, http.client.HTTPException):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, ssl.SSLError))


def failure_details(failure):
    if isinstance(failure, UpdateFailure):
        phase = failure.phase
        error_type, message = failure.error_type, failure.message
    elif isinstance(failure, BaseException):
        phase, error_type, message = 'unknown', type(failure).__name__, str(failure)
    else:
        return '无法取得更新错误详情。'
    labels = {'downloading': '下载', 'verifying': '校验', 'extracting': '解压',
              'starting': '启动准备', 'unknown': '未知阶段'}
    message = re.sub(r"https?://\S+", "[下载地址已隐藏]", str(message))
    message = re.sub(r"[?&](?:sig|jwt|token|se|ske|skt|skoid|sktid)=[^ ]+", "[参数已隐藏]", message, flags=re.IGNORECASE)
    message = ' '.join(message.split())
    if len(message) > 240:
        message = message[:237] + '…'
    return f"阶段：{labels.get(phase, phase)}；错误：{error_type}：{message or '未提供详情'}"


class _ReleaseRedirect(HTTPRedirectHandler):
    def __init__(self):
        self.count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if (parts.scheme != "https" or parts.username or parts.password
                or parts.hostname not in {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
                or parts.port not in (None, 443) or self.count >= 5):
            raise ValueError("下载跳转地址不安全。")
        self.count += 1
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def asset_url(tag: str, filename: str) -> str:
    if stable_version(tag) is None or not re.fullmatch(r"[A-Za-z0-9_.-]+", filename):
        raise ValueError("发布版本或文件名无效。")
    return f"{REPOSITORY}/releases/download/{quote(tag, safe='')}/{filename}"


def archive_name(tag: str) -> str:
    if stable_version(tag) is None:
        raise ValueError("发布版本无效。")
    version = tag.removeprefix("v").removeprefix("V")
    return f"MatrixStudio-{version}-win64.zip"


def _fetch(url: str, target: Path, limit: int, opener=None, progress=None, cancelled=None, phase=None) -> None:
    started = time.monotonic()
    fetch = opener or build_opener(_ReleaseRedirect()).open
    request = Request(url, headers={"User-Agent": "MatrixStudio-Updater/3", "Accept": "application/octet-stream"})
    for attempt in range(FETCH_ATTEMPTS):
        try:
            with fetch(request, timeout=8) as response, target.open("wb") as output:
                total = int(response.headers.get("Content-Length", 0))
                size = 0
                while True:
                    if cancelled and cancelled():
                        raise InterruptedError("更新下载已取消。")
                    if time.monotonic() - started > 600:
                        raise TimeoutError("更新下载超时，请重试。")
                    block = response.read(1024 * 1024)
                    if not block:
                        break
                    size += len(block)
                    if size > limit:
                        raise ValueError("下载文件超过大小限制。")
                    output.write(block)
                    if progress:
                        progress(size, total)
            if total and size != total:
                raise http.client.IncompleteRead(b"", total - size)
            if size == 0:
                raise ValueError("下载文件为空。")
            return
        except Exception as exc:
            target.unlink(missing_ok=True)
            if (attempt + 1 >= FETCH_ATTEMPTS or not _transient_fetch_error(exc)
                    or isinstance(exc, (InterruptedError, TimeoutError)) and time.monotonic() - started > 600):
                raise
            if phase:
                phase("retrying")
            time.sleep(FETCH_BACKOFF[attempt])
            if phase:
                phase("downloading")


def _expected_sum(text: str, name: str) -> str:
    for line in text.splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", line)
        if match and match.group(2) == name:
            return match.group(1).lower()
    raise ValueError("SHA256SUMS.txt 中没有对应安装包的校验值。")


def _hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _extract(archive_path: Path, destination: Path, cancelled=None) -> None:
    seen = set()
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES or sum(m.file_size for m in members) > MAX_UNPACKED:
            raise ValueError("安装包解压后超过安全大小限制。")
        for member in members:
            if cancelled and cancelled():
                raise InterruptedError("更新解压已取消。")
            name = member.filename
            parts = name.rstrip("/").split("/")
            mode = (member.external_attr >> 16) & 0xffff
            forbidden = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
            if (not parts or parts[0] != "MatrixStudio" or len(parts) < 2
                    or any(part in ("", ".", "..") or part.rstrip(" .") != part
                           or part.split(".")[0].upper() in forbidden for part in parts)
                    or "\\" in name or ":" in name or "\x00" in name or name.startswith("/")
                    or (mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR))):
                raise ValueError("安装包包含不安全的路径或链接。")
            key = tuple(part.casefold() for part in parts)
            if key in seen:
                raise ValueError("安装包包含重复路径。")
            seen.add(key)
            path = destination.joinpath(*parts[1:])
            if member.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, path.open("xb") as target:
                    while block := source.read(1024 * 1024):
                        target.write(block)
    if not (destination / "MatrixStudio.exe").is_file() or not (destination / "_internal").is_dir():
        raise ValueError("安装包缺少 MatrixStudio.exe 或 _internal。")


def installed_directory() -> Path | None:
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return None
    executable = Path(sys.executable).resolve()
    return executable.parent if executable.name.casefold() == "matrixstudio.exe" else None


def stage_release(tag: str, install: Path, *, opener=None, progress=None, cancelled=None, phase=None) -> Path:
    """Download and validate in a fresh sibling directory; never modify the installation."""
    install = install.resolve(strict=True)
    if not (install / "MatrixStudio.exe").is_file():
        raise ValueError("找不到当前安装目录中的 MatrixStudio.exe。")
    name = archive_name(tag)
    staging = install.parent / f".{install.name}-update-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        archive = staging / name
        sums = staging / "SHA256SUMS.txt"
        if phase:
            phase("downloading")
        _fetch(asset_url(tag, name), archive, MAX_ARCHIVE, opener, progress, cancelled, phase)
        _fetch(asset_url(tag, "SHA256SUMS.txt"), sums, MAX_SUMS, opener, cancelled=cancelled, phase=phase)
        if phase:
            phase("verifying")
        if _hash(archive) != _expected_sum(sums.read_text(encoding="utf-8-sig"), name):
            raise ValueError("SHA256 校验失败，当前安装未修改。")
        if cancelled and cancelled():
            raise InterruptedError("更新校验已取消。")
        if phase:
            phase("extracting")
        prepared = staging / "prepared"
        prepared.mkdir()
        _extract(archive, prepared, cancelled)
        archive.unlink()
        sums.unlink()
        return staging
    except BaseException:
        import shutil
        shutil.rmtree(staging)
        raise


# Script is generated locally after verification. Its only arguments are absolute local paths.
_REPLACE_SCRIPT = r'''param([string]$Install, [string]$Staged, [string]$Backup, [int]$ParentPid)
$ErrorActionPreference = 'Stop'
try {
    try { Wait-Process -Id $ParentPid -Timeout 120 -ErrorAction Stop } catch {
        if (Get-Process -Id $ParentPid -ErrorAction SilentlyContinue) { throw 'MatrixStudio did not exit in time' }
    }
    if (Test-Path -LiteralPath $Backup) { throw 'Rollback directory already exists' }
    if (-not (Test-Path -LiteralPath (Join-Path $Staged 'MatrixStudio.exe'))) { throw 'Staged app missing' }
    Move-Item -LiteralPath $Install -Destination $Backup -ErrorAction Stop
    try {
        Move-Item -LiteralPath $Staged -Destination $Install -ErrorAction Stop
        Start-Process -FilePath (Join-Path $Install 'MatrixStudio.exe') -WorkingDirectory $Install -ErrorAction Stop
    } catch {
        $replacementError = $_.Exception.Message
        if (Test-Path -LiteralPath $Install) { Move-Item -LiteralPath $Install -Destination $Staged -ErrorAction Stop }
        Move-Item -LiteralPath $Backup -Destination $Install -ErrorAction Stop
        try {
            Start-Process -FilePath (Join-Path $Install 'MatrixStudio.exe') -WorkingDirectory $Install -ErrorAction Stop
        } catch {
            $replacementError += ('; Rollback restart failed: ' + $_.Exception.Message)
        }
        throw $replacementError
    }
} catch {
    $message = $_.Exception.Message
    try { Set-Content -LiteralPath ($Staged + '.error.txt') -Value $message -Encoding UTF8 } catch {}
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(('更新失败，原程序与回滚目录已保留。' + [Environment]::NewLine + $message), 'MatrixStudio 更新') | Out-Null
    exit 1
}
'''


def schedule_replace(staging: Path, install: Path) -> Path:
    """Start an independent helper; caller must quit the GUI after successful return."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        raise RuntimeError("源码运行不能自动替换安装目录；请下载正式版安装包。")
    install = install.resolve(strict=True)
    staging = staging.resolve(strict=True)
    if staging.parent != install.parent or not (staging / "prepared" / "MatrixStudio.exe").is_file():
        raise ValueError("待安装文件不在当前安装目录旁。")
    backup = install.parent / f"{install.name}.rollback-{uuid.uuid4().hex}"
    script = staging / "replace.ps1"
    script.write_text(_REPLACE_SCRIPT, encoding="utf-8-sig")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                      str(script), str(install), str(staging / "prepared"), str(backup), str(os.getpid())],
                     cwd=str(staging), close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
    return backup
