"""All release checks use in-memory responses; no external requests."""
import io
import json
from http.client import IncompleteRead
from urllib.error import HTTPError, URLError

import pytest

from fontstudio import updates

REPO = "https://github.com/example/fontstudio"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Tests must inject a request; external calls are forbidden")
    monkeypatch.setattr(updates, "build_opener", forbidden)


class Response(io.BytesIO):
    def read(self, size=-1):
        assert size == updates.MAX_RESPONSE_BYTES + 1
        return super().read(size)


def payload(**changes):
    data = dict(tag_name="v0.2.0", draft=False, prerelease=False, body="更新说明")
    data.update(changes)
    return json.dumps(data).encode()


def check(raw=None, current="0.1.0"):
    def opener(request, *, timeout):
        assert request.full_url == "https://api.github.com/repos/example/fontstudio/releases/latest"
        assert request.get_method() == "GET"
        assert request.data is None
        assert timeout == updates.REQUEST_TIMEOUT
        return Response(payload() if raw is None else raw)
    return updates.check_for_updates(REPO, current, opener=opener)


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://github.com.evil/a/b", "https://api.github.com/a/b",
    "https://user@github.com/a/b", "https://github.com:443/a/b", "https://github.com/a",
    "https://github.com/a/b/issues", "https://github.com/a/b?x=1", "https://github.com/a/b#x",
    "https://github.com/a/..", "https://github.com/a/.git", "file:///a/b", "",
    "https://github.com/a/b%2fc", "https://github.com/a/b\\c",
])
def test_invalid_repository(url):
    with pytest.raises(ValueError):
        updates.normalize_repository(url)
    assert not updates.check_for_updates(url).newer


def test_normalization():
    assert updates.normalize_repository(" HTTPS://GitHub.com/Owner/fontstudio.git/ ") == "https://github.com/Owner/fontstudio"
    assert updates.normalize_sponsor_url("") == ""
    assert updates.normalize_sponsor_url(" https://example.org/support ") == "https://example.org/support"


@pytest.mark.parametrize("url", ["http://example.org", "javascript:alert(1)", "https://a@b.org", "https://", "https://x.org:bad", "https://x.org/a\nb"])
def test_bad_sponsor(url):
    with pytest.raises(ValueError):
        updates.normalize_sponsor_url(url)


@pytest.mark.parametrize("version, expected", [
    ("0.1.0", (0, 1, 0)), ("v1.10.3+build.2", (1, 10, 3)),
    ("1.0.0-rc.1", None), ("01.0.0", None), ("1.2", None),
    ("latest", None), ("1.0.0.0", None), ("1.0.0+", None),
])
def test_stable_version(version, expected):
    assert updates.stable_version(version) == expected


@pytest.mark.parametrize("tag, current, status", [
    ("v0.2.0", "0.1.0", "newer"), ("v0.10.0", "0.9.0", "newer"),
    ("v1.0.0", "0.99.99", "newer"), ("v0.1.0", "0.1.0", "current"),
    ("0.0.9", "0.1.0", "current"), ("0.1.0+different", "0.1.0+build", "current"),
    ("v1.0.0-rc.1", "0.1.0", "ignored"), ("release-2", "0.1.0", "ignored"),
])
def test_numerical_comparison(tag, current, status):
    assert check(payload(tag_name=tag), current).status == status


@pytest.mark.parametrize("changes", [dict(prerelease=True), dict(draft=True), dict(tag_name=None), dict(draft="false"), dict(prerelease=None)])
def test_ignores_unsafe_releases(changes):
    assert check(payload(**changes)).status == "ignored"


def test_notes_are_data_and_release_url_is_derived():
    result = check(payload(body='<img src="https://evil">', html_url="https://evil/download"))
    assert result.newer
    assert result.notes == '<img src="https://evil">'
    assert result.release_url == REPO + "/releases/tag/v0.2.0"
    assert check(payload(tag_name="v1.2.3+build.4")).release_url.endswith("v1.2.3%2Bbuild.4")


def test_response_limit():
    result = check(b" " * (updates.MAX_RESPONSE_BYTES + 100))
    assert result.status == "error"
    assert "大小限制" in result.message


@pytest.mark.parametrize("raw", [b"bad", b"\xff", b"[]", b"null", b"{"])
def test_invalid_response(raw):
    assert check(raw).status == "error"


@pytest.mark.parametrize("error, status", [
    (URLError("offline"), "error"), (TimeoutError(), "error"), (OSError("offline"), "error"),
    (IncompleteRead(b"partial", 10), "error"),
    (HTTPError("", 404, "not found", {}, None), "no_release"),
    (HTTPError("", 403, "limited", {}, None), "error"),
    (HTTPError("", 429, "limited", {}, None), "error"),
    (HTTPError("", 500, "server", {}, None), "error"),
    (HTTPError("", 302, "redirect", {}, None), "error"),
])
def test_errors_are_chinese(error, status):
    def opener(*args, **kwargs):
        raise error
    result = updates.check_for_updates(REPO, opener=opener)
    assert result.status == status
    assert any('\u4e00' <= c <= '\u9fff' for c in result.message)
    assert "offline" not in result.message


def test_no_redirects():
    assert updates._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil") is None


def test_unconfigured_and_invalid_current_do_not_request():
    def forbidden(*args, **kwargs):
        raise AssertionError("No request permitted")
    assert updates.check_for_updates("", opener=forbidden).status == "unconfigured"
    assert updates.check_for_updates(REPO, "unknown", opener=forbidden).status == "error"


def test_config_defaults_and_opt_in():
    class Settings:
        values = {}
        def value(self, name, default=None):
            return self.values.get(name, default)
    settings = Settings()
    assert updates.load_config(settings) == updates.UpdateConfig()
    settings.values = {updates.AUTOMATIC_KEY: True}
    assert not updates.load_config(settings).can_check_automatically
    settings.values[updates.REPOSITORY_KEY] = REPO
    assert updates.load_config(settings).can_check_automatically
    settings.values[updates.AUTOMATIC_KEY] = "false"
    assert not updates.load_config(settings).can_check_automatically
    settings.values[updates.REPOSITORY_KEY] = "https://evil/a/b"
    assert not updates.load_config(settings).repository
