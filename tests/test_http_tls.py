"""Servers that send their certificate without the intermediate that signed it.

A local HTTPS server reproduces the case of Argentina's geoserver: it sends only its own
certificate, and the intermediate is published at the address the certificate names
(Authority Information Access), here a local HTTP server.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import ssl
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

from skyledger.config import Settings
from skyledger.http import DownloadError, HttpClient, default_ssl_context

NOW = dt.datetime.now(dt.UTC)
Key = ec.EllipticCurvePrivateKey


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cert(
    subject: str, key: Key, issuer: str, issuer_key: Key, *, ca: bool, aia: str | None = None
) -> x509.Certificate:
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(subject))
        .issuer_name(_name(issuer))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - dt.timedelta(days=1))
        .not_valid_after(NOW + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if ca:
        builder = builder.add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), True
        )
    else:
        builder = builder.add_extension(
            x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
    if aia:
        builder = builder.add_extension(
            x509.AuthorityInformationAccess(
                [
                    x509.AccessDescription(
                        AuthorityInformationAccessOID.CA_ISSUERS,
                        x509.UniformResourceIdentifier(aia),
                    )
                ]
            ),
            critical=False,
        )
    return builder.sign(issuer_key, hashes.SHA256())


def _pem(cert: x509.Certificate) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode()


@dataclass
class Site:
    url: str
    root: x509.Certificate
    fetched: list[str]


def _serve(server: HTTPServer) -> None:
    threading.Thread(target=server.serve_forever, daemon=True).start()


@pytest.fixture
def site(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Site]:
    """An HTTPS server whose chain lacks its intermediate; ``request.param`` says whether
    its certificate names where to fetch it."""
    with_aia: bool = getattr(request, "param", True)
    root_key, mid_key, leaf_key = (ec.generate_private_key(ec.SECP256R1()) for _ in range(3))
    root = _cert("Test Root", root_key, "Test Root", root_key, ca=True)
    mid = _cert("Test Intermediate", mid_key, "Test Root", root_key, ca=True)
    fetched: list[str] = []

    class Issuer(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            fetched.append(self.path)
            body = mid.public_bytes(serialization.Encoding.DER)
            self.send_response(200)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    class Hello(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("content-length", "5")
            self.end_headers()
            self.wfile.write(b"hello")

        def log_message(self, *args: object) -> None:
            pass

    issuer_server = HTTPServer(("127.0.0.1", 0), Issuer)
    aia = f"http://127.0.0.1:{issuer_server.server_port}/mid.der" if with_aia else None
    leaf = _cert("localhost", leaf_key, "Test Intermediate", mid_key, ca=False, aia=aia)
    (tmp_path / "leaf.pem").write_text(_pem(leaf))  # the leaf alone: an incomplete chain
    (tmp_path / "key.pem").write_bytes(
        leaf_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(tmp_path / "leaf.pem", tmp_path / "key.pem")
    https = HTTPServer(("127.0.0.1", 0), Hello)
    https.socket = tls.wrap_socket(https.socket, server_side=True)
    for server in (issuer_server, https):
        _serve(server)
    yield Site(f"https://localhost:{https.server_port}/", root, fetched)
    for server in (issuer_server, https):
        server.shutdown()
        server.server_close()


def trusting(root: x509.Certificate | None) -> ssl.SSLContext:
    context = default_ssl_context()
    if root is not None:
        context.load_verify_locations(cadata=_pem(root))
    return context


def client(settings: Settings, root: x509.Certificate | None) -> HttpClient:
    return HttpClient(settings, sleep=lambda _: None, ssl_context=trusting(root))


def test_missing_intermediate_is_fetched_once(settings: Settings, site: Site) -> None:
    http = client(settings, site.root)
    assert http.get_text(site.url) == "hello"
    assert http.get_text(site.url) == "hello"
    assert site.fetched == ["/mid.der"]


def test_fetched_intermediate_must_still_reach_a_trusted_root(
    settings: Settings, site: Site
) -> None:
    with pytest.raises(DownloadError, match="CERTIFICATE_VERIFY_FAILED"):
        client(settings, None).get_text(site.url)


@pytest.mark.parametrize("site", [False], indirect=True)
def test_without_an_address_the_error_stays(settings: Settings, site: Site) -> None:
    with pytest.raises(DownloadError, match="CERTIFICATE_VERIFY_FAILED"):
        client(settings, site.root).get_text(site.url)
    assert site.fetched == []
