"""HTTP access with timeouts, retries and streaming downloads."""

from __future__ import annotations

import hashlib
import logging
import ssl
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import certifi
import httpx
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
from cryptography.x509.oid import AuthorityInformationAccessOID

from skyledger.config import Settings

RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
log = logging.getLogger("skyledger")


def default_ssl_context() -> ssl.SSLContext:
    """certifi's roots, and chains that must end at one of them (never at an intermediate
    added by :meth:`HttpClient._complete_chain`)."""
    context = ssl.create_default_context(cafile=certifi.where())
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    return context


MAX_CHAIN = 4  # intermediates fetched at most for one server


def _trusted_subjects(context: ssl.SSLContext) -> set[x509.Name]:
    subjects = set()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # a few old roots carry non-RFC 5280 serial numbers
        for der in context.get_ca_certs(binary_form=True):
            try:
                subjects.add(x509.load_der_x509_certificate(der).subject)
            except ValueError:
                continue
    return subjects


def _issuer_certificates(body: bytes) -> list[x509.Certificate]:
    """An AIA "CA Issuers" file: one DER or PEM certificate, or a PKCS #7 bundle."""
    if body.lstrip().startswith(b"-----BEGIN"):
        return x509.load_pem_x509_certificates(body)
    try:
        return [x509.load_der_x509_certificate(body)]
    except ValueError:
        return pkcs7.load_der_pkcs7_certificates(body)


class DownloadError(RuntimeError):
    """A request failed for good (after retries, or with a non-retryable status).

    ``unreachable`` is true when the site did not answer, or kept answering with a
    temporary error, until the retries ran out: the site is down, not changed."""

    def __init__(self, url: str, reason: str, *, unreachable: bool = False) -> None:
        self.url = url
        self.reason = reason
        self.unreachable = unreachable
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
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        self._ssl = ssl_context or default_ssl_context()
        self._chased: set[tuple[str, int]] = set()
        self._client = httpx.Client(
            timeout=httpx.Timeout(settings.http_timeout, connect=30.0),
            headers={"User-Agent": settings.user_agent},
            follow_redirects=True,
            transport=transport,
            verify=self._ssl,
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

    def _complete_chain(self, url: str, exc: httpx.TransportError) -> bool:
        """Some servers send their certificate without the intermediate that signed it.
        Browsers then fetch that intermediate from the address in the certificate (its
        Authority Information Access); do the same, once per server, and say whether a
        retry may now succeed. The chain is still verified up to a trusted root."""
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc):
            return False
        target = httpx.URL(url)
        server = (target.host, target.port or 443)
        if server in self._chased:
            return False
        self._chased.add(server)
        try:
            pem = ssl.get_server_certificate(server, timeout=30)
            cert = x509.load_pem_x509_certificate(pem.encode())
            trusted = _trusted_subjects(self._ssl)
            added = 0
            # follow the chain up to a certificate whose issuer is already trusted
            for _ in range(MAX_CHAIN):
                if cert.issuer in trusted or cert.issuer == cert.subject:
                    break
                fetched = self._fetch_issuers(cert)
                if not fetched:
                    break
                for issuer in fetched:
                    self._ssl.load_verify_locations(
                        cadata=issuer.public_bytes(Encoding.PEM).decode()
                    )
                    added += 1
                cert = fetched[0]
        except (OSError, ValueError, httpx.HTTPError) as err:
            log.warning("%s: could not fetch the missing intermediate certificate: %s", url, err)
            return False
        if added:
            log.info("%s: fetched %d missing intermediate certificate(s)", target.host, added)
        return added > 0

    def _fetch_issuers(self, cert: x509.Certificate) -> list[x509.Certificate]:
        try:
            access = cert.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
        except x509.ExtensionNotFound:
            return []
        for description in access:
            if description.access_method != AuthorityInformationAccessOID.CA_ISSUERS:
                continue
            response = self._client.get(str(description.access_location.value))
            if response.status_code < 400:
                # never a self-signed certificate: a root is trusted only from the local store
                return [
                    c
                    for c in _issuer_certificates(response.content)
                    if c.subject == cert.issuer and c.issuer != c.subject
                ]
        return []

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
                if self._complete_chain(url, exc):
                    continue
                if attempt == retries:
                    raise DownloadError(
                        url, f"{type(exc).__name__}: {exc}", unreachable=True
                    ) from exc
            else:
                if response.status_code < 400:
                    return response
                if response.status_code not in RETRY_STATUS or attempt == retries:
                    raise DownloadError(
                        url,
                        self._blocked_reason(response),
                        unreachable=response.status_code in RETRY_STATUS,
                    )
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
                            raise DownloadError(
                                url,
                                self._blocked_reason(response),
                                unreachable=response.status_code in RETRY_STATUS,
                            )
                    else:
                        with tmp.open("wb") as fh:
                            for chunk in response.iter_bytes(1 << 20):
                                fh.write(chunk)
                                digest.update(chunk)
                                size += len(chunk)
                        tmp.replace(dest)
                        return Downloaded(dest, digest.hexdigest(), size)
            except httpx.TransportError as exc:
                if self._complete_chain(url, exc):
                    continue
                if attempt == retries:
                    raise DownloadError(
                        url, f"{type(exc).__name__}: {exc}", unreachable=True
                    ) from exc
            self._backoff(attempt)
        raise AssertionError("unreachable")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
