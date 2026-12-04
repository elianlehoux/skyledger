"""HTTP access with timeouts, retries and streaming downloads."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from skyledger.config import Settings

RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class DownloadError(RuntimeError):
    """A request failed for good (after retries, or with a non-retryable status)."""

    def __init__(self, url: str, reason: str) -> None:
        self.url = url
        self.reason = reason
        super().__init__(f"{reason} — {url}")


@dataclass(frozen=True, slots=True)
class Downloaded:
    path: Path
    sha256: str
    size: int


class HttpClient:
    """Small wrapper over :class:`httpx.Client` used by every connector."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        self._client = httpx.Client(
            timeout=httpx.Timeout(settings.http_timeout, connect=30.0),
            headers={"User-Agent": settings.user_agent},
            follow_redirects=True,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _blocked_reason(self, response: httpx.Response) -> str:
        reason = f"HTTP {response.status_code}"
        if "cf-mitigated" in response.headers:
            reason += " (blocked by an anti-bot challenge)"
        return reason

    def _backoff(self, attempt: int) -> None:
        self._sleep(self._settings.http_backoff * 2 ** (attempt - 1))

    def request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
    ) -> httpx.Response:
        """Send a request, retrying transport errors and retryable statuses."""
        retries = self._settings.http_retries
        for attempt in range(1, retries + 1):
            try:
                response = self._client.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    content=content,
                )
            except httpx.TransportError as exc:
                if attempt == retries:
                    raise DownloadError(url, f"{type(exc).__name__}: {exc}") from exc
            else:
                if response.status_code < 400:
                    return response
                if response.status_code not in RETRY_STATUS or attempt == retries:
                    raise DownloadError(url, self._blocked_reason(response))
            self._backoff(attempt)
        raise AssertionError("unreachable")

    def head(self, url: str) -> httpx.Response:
        return self.request("HEAD", url)

    def post_form(
        self, url: str, data: list[tuple[str, str]], headers: dict[str, str] | None = None
    ) -> httpx.Response:
        """POST an HTML form (``application/x-www-form-urlencoded``), fields in order."""
        sent = {**(headers or {}), "content-type": "application/x-www-form-urlencoded"}
        return self.request("POST", url, headers=sent, content=urlencode(data).encode())

    def get_text(self, url: str, params: dict[str, Any] | None = None) -> str:
        return self.request("GET", url, params).text

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        return self.request("GET", url, params, headers).json()

    def download(self, url: str, dest: Path) -> Downloaded:
        """Stream ``url`` to ``dest`` atomically and return its checksum."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        retries = self._settings.http_retries
        for attempt in range(1, retries + 1):
            digest = hashlib.sha256()
            size = 0
            try:
                with self._client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        response.read()
                        if response.status_code not in RETRY_STATUS or attempt == retries:
                            raise DownloadError(url, self._blocked_reason(response))
                    else:
                        with tmp.open("wb") as fh:
                            for chunk in response.iter_bytes(1 << 20):
                                fh.write(chunk)
                                digest.update(chunk)
                                size += len(chunk)
                        tmp.replace(dest)
                        return Downloaded(dest, digest.hexdigest(), size)
            except httpx.TransportError as exc:
                if attempt == retries:
                    raise DownloadError(url, f"{type(exc).__name__}: {exc}") from exc
            self._backoff(attempt)
        raise AssertionError("unreachable")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
