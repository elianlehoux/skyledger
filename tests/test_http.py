from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from skyledger.config import Settings
from skyledger.http import DownloadError, HttpClient, sha256_file

URL = "https://example.org/data.csv"


def client(settings: Settings, responses: list[Callable[[], httpx.Response]]) -> HttpClient:
    calls = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(calls)()

    return HttpClient(settings, transport=httpx.MockTransport(handler), sleep=lambda _: None)


def ok() -> httpx.Response:
    return httpx.Response(200, content=b"a;b\n1;2\n")


def status(code: int, **headers: str) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(code, headers=headers)


def broken() -> httpx.Response:
    raise httpx.ConnectError("connection reset")


def test_retries_transient_errors(settings: Settings, tmp_path: Path) -> None:
    got = client(settings, [status(503), ok]).download(URL, tmp_path / "x.csv")
    assert got.path.read_bytes() == b"a;b\n1;2\n"
    assert got.sha256 == sha256_file(got.path) and got.size == 8
    assert client(settings, [broken, ok]).get_text(URL) == "a;b\n1;2\n"


def test_gives_up_after_the_configured_retries(settings: Settings, tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="HTTP 503") as down:
        client(settings, [status(503), status(503)]).download(URL, tmp_path / "x.csv")
    assert down.value.unreachable
    with pytest.raises(DownloadError, match="ConnectError") as silent:
        client(settings, [broken, broken]).get_text(URL)
    assert silent.value.unreachable
    assert not list(tmp_path.iterdir())  # no partial file left behind


def test_client_errors_are_not_retried(settings: Settings) -> None:
    with pytest.raises(DownloadError, match="HTTP 404") as missing:
        client(settings, [status(404)]).get_text(URL)
    assert not missing.value.unreachable  # a page that is gone is a change, not an outage


def test_anti_bot_challenge_is_named(settings: Settings) -> None:
    with pytest.raises(DownloadError, match="anti-bot challenge"):
        client(settings, [status(403, **{"cf-mitigated": "challenge"})]).get_text(URL)


def test_download_replaces_existing_file(settings: Settings, tmp_path: Path) -> None:
    dest = tmp_path / "x.csv"
    dest.write_bytes(b"old")
    client(settings, [ok]).download(URL, dest)
    assert dest.read_bytes() == b"a;b\n1;2\n"
