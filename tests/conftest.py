"""Shared fixtures: a fake web serving small real samples of every source at their real URLs."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.reference.build import (
    AR_AERODROMES_CSV_URL,
    AR_AERODROMES_URL,
    OURAIRPORTS_URL,
    build_reference,
)
from skyledger.sources.ar_anac import CKAN_API, PACKAGE_ID
from skyledger.sources.br_anac import STATS_PAGE, VRA_ROOT
from skyledger.sources.cl_jac import CKAN_API as CL_CKAN_API
from skyledger.sources.cl_jac import FILES as CL_FILES
from skyledger.sources.cl_jac import PACKAGE_ID as CL_PACKAGE_ID
from skyledger.sources.co_aerocivil import year_url, years_url
from skyledger.sources.eu_eurostat import DATA_URL as EU_DATA_URL
from skyledger.sources.eu_eurostat import TOC_URL as EU_TOC_URL
from skyledger.sources.us_bts import FORM_URL as US_FORM_URL

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
GOVBR = "https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos"


def fixture_bytes(*parts: str) -> bytes:
    return FIXTURES.joinpath(*parts).read_bytes()


@dataclass
class FakeWeb:
    """URL -> body map served through :class:`httpx.MockTransport`."""

    pages: dict[str, bytes] = field(default_factory=dict)
    # POST answers, keyed by URL and the value of one form field: "url#field=value"
    forms: dict[str, tuple[str, bytes]] = field(default_factory=dict)
    status: dict[str, int] = field(default_factory=dict)
    requests: list[tuple[str, str]] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append((request.method, url))
        if url in self.status:
            return httpx.Response(self.status[url], content=b"error")
        if request.method == "POST":
            sent = parse_qs(request.content.decode())
            for key, (content_type, answer) in self.forms.items():
                target, _, condition = key.partition("#")
                name, _, value = condition.partition("=")
                if target == url and sent.get(name) == [value]:
                    return httpx.Response(
                        200, content=answer, headers={"content-type": content_type}
                    )
            return httpx.Response(404, content=b"not found")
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
        return [
            u
            for m, u in self.requests
            if m == "GET" and (u.endswith((".csv", "/file")) or ".csv?" in u or "format=TSV" in u)
        ]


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
    pages[f"{CL_CKAN_API}?id={CL_PACKAGE_ID}"] = fixture_bytes("cl_jac", "package_show.json")
    for resource in json.loads(pages[f"{CL_CKAN_API}?id={CL_PACKAGE_ID}"])["result"]["resources"]:
        name = resource["url"].rsplit("/", 1)[-1]
        if name in CL_FILES:
            pages[resource["url"]] = fixture_bytes("cl_jac", name)
    pages[years_url()] = fixture_bytes("co_aerocivil", "years.json")
    for row in json.loads(pages[years_url()]):
        pages[year_url(int(row["a_o"]))] = fixture_bytes("co_aerocivil", f"{row['a_o']}.csv")
    pages[EU_TOC_URL] = fixture_bytes("eu_eurostat", "toc.txt")
    for code in ("avia_par_lu", "avia_par_uk"):
        pages[EU_DATA_URL.format(code=code)] = fixture_bytes("eu_eurostat", f"{code}.tsv.gz")
    pages[US_FORM_URL] = fixture_bytes("us_bts", "form.html")
    return pages


def default_forms() -> dict[str, tuple[str, bytes]]:
    return {
        f"{US_FORM_URL}#cboYear={year}": (
            "application/zip",
            fixture_bytes("us_bts", f"T_T100_SEGMENT_ALL_CARRIER_{year}.zip"),
        )
        for year in (2025, 2026)
    }


@pytest.fixture
def web() -> FakeWeb:
    return FakeWeb(default_pages(), forms=default_forms())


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
    web = FakeWeb(default_pages(), forms=default_forms())
    with HttpClient(settings, transport=httpx.MockTransport(web.handler)) as http:
        from skyledger.pipeline import Pipeline

        report = Pipeline(settings, http=http, now=NOW).update()
    assert report.ok, [s.errors for s in report.sources]
    return settings
