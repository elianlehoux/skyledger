"""Shared fixtures: a fake web serving small real samples of every source at their real URLs."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from aerolatam.config import Settings
from aerolatam.http import HttpClient
from aerolatam.reference import Reference
from aerolatam.reference.build import (
    AR_AERODROMES_CSV_URL,
    AR_AERODROMES_URL,
    OURAIRPORTS_URL,
    build_reference,
)
from aerolatam.sources.ar_anac import CKAN_API, PACKAGE_ID
from aerolatam.sources.br_anac import STATS_PAGE, VRA_ROOT

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
GOVBR = "https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos"


def fixture_bytes(*parts: str) -> bytes:
    return FIXTURES.joinpath(*parts).read_bytes()


@dataclass
class FakeWeb:
    """URL -> body map served through :class:`httpx.MockTransport`."""

    pages: dict[str, bytes] = field(default_factory=dict)
    status: dict[str, int] = field(default_factory=dict)
    requests: list[tuple[str, str]] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append((request.method, url))
        if url in self.status:
            return httpx.Response(self.status[url], content=b"error")
        body = self.pages.get(url)
        if body is None:
            return httpx.Response(404, content=b"not found")
        headers = {
            "etag": '"' + hashlib.md5(body).hexdigest() + '"',
            "content-length": str(len(body)),
        }
        return httpx.Response(
            200, content=b"" if request.method == "HEAD" else body, headers=headers
        )

    def downloads(self) -> list[str]:
        """GET requests for data files (not listings, pages or APIs)."""
        return [u for m, u in self.requests if m == "GET" and u.endswith((".csv", "/file"))]


VRA_FILES = {
    ("2010", "12%20-%20Dezembro", "VRA_201012.csv"): ("vra_2010.html", "vra_2010_12.html"),
    ("2020", "06%20-%20Junho", "VRA_20206.csv"): ("vra_2020.html", "vra_2020_06.html"),
    ("2026", "10%20-%20Outubro", "VRA_202610.csv"): ("vra_2026.html", "vra_2026_10.html"),
}


def default_pages() -> dict[str, bytes]:
    pages = {
        STATS_PAGE: fixture_bytes("br_anac", "stats_page.html"),
        f"{GOVBR}/arquivos/base-de-dados-divididas-por-ano/resumo_anual_2000.csv/@@download/file": (
            fixture_bytes("br_anac", "stats_2000.csv")
        ),
        f"{GOVBR}/2026.csv/@@download/file": fixture_bytes("br_anac", "stats_2026.csv"),
        VRA_ROOT: fixture_bytes("br_anac", "vra_root.html"),
        f"{VRA_ROOT}2026/11%20-%20Novembro/": fixture_bytes("br_anac", "vra_2026_11.html"),
        OURAIRPORTS_URL: fixture_bytes("reference", "airports.csv"),
        AR_AERODROMES_URL: fixture_bytes("reference", "ar_aerodromos.geojson"),
        AR_AERODROMES_CSV_URL: fixture_bytes("reference", "ar_aeropuertos.csv"),
        f"{CKAN_API}?id={PACKAGE_ID}": fixture_bytes("ar_anac", "package_show.json"),
    }
    for (year, month, name), (year_page, month_page) in VRA_FILES.items():
        pages[f"{VRA_ROOT}{year}/"] = fixture_bytes("br_anac", year_page)
        pages[f"{VRA_ROOT}{year}/{month}/"] = fixture_bytes("br_anac", month_page)
        pages[f"{VRA_ROOT}{year}/{month}/{name}"] = fixture_bytes("br_anac", name)
    package = json.loads(fixture_bytes("ar_anac", "package_show.json"))
    for resource in package["result"]["resources"]:
        year = resource["name"][-4:]
        pages[resource["url"]] = fixture_bytes("ar_anac", f"ar_{year}.csv")
    return pages


@pytest.fixture
def web() -> FakeWeb:
    return FakeWeb(default_pages())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data", http_retries=2, http_backoff=0.01)


@pytest.fixture
def http(settings: Settings, web: FakeWeb) -> Iterator[HttpClient]:
    client = HttpClient(settings, transport=httpx.MockTransport(web.handler), sleep=lambda _: None)
    yield client
    client.close()


@pytest.fixture(scope="session")
def reference() -> Reference:
    return build_reference(
        FIXTURES / "reference" / "airports.csv", FIXTURES / "reference" / "ar_aerodromos.geojson"
    )


@pytest.fixture(scope="session")
def built(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """A data folder built once from every fixture source. Do not modify it."""
    settings = Settings(data_dir=tmp_path_factory.mktemp("built"), http_retries=1)
    web = FakeWeb(default_pages())
    with HttpClient(settings, transport=httpx.MockTransport(web.handler)) as http:
        from aerolatam.pipeline import Pipeline

        report = Pipeline(settings, http=http, now=NOW).update()
    assert report.ok, [s.errors for s in report.sources]
    return settings
