"""What happens when a publisher changes its pages or files.

Every case starts from a folder that holds good data, breaks one thing on the fake web
and runs an update. It must fail with a message that says what changed and where, never
with a raw Python error, keep every file already written, and still update the rest.
"""

from __future__ import annotations

import gzip
import json
import shutil
from collections.abc import Callable

import pytest

from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.pipeline import Pipeline, UpdateReport
from skyledger.sources.ar_anac import CKAN_API, PACKAGE_ID
from skyledger.sources.br_anac import STATS_PAGE, VRA_ROOT
from skyledger.sources.cl_jac import CKAN_API as CL_CKAN_API
from skyledger.sources.cl_jac import PACKAGE_ID as CL_PACKAGE_ID
from skyledger.sources.co_aerocivil import year_url, years_url
from skyledger.sources.eu_eurostat import DATA_URL as EU_DATA_URL
from skyledger.sources.eu_eurostat import TOC_URL as EU_TOC
from skyledger.storage import Manifest
from tests.conftest import GOVBR, NOW, FakeWeb, fixture_bytes

PACKAGE = f"{CKAN_API}?id={PACKAGE_ID}"
STATS_2026 = f"{GOVBR}/2026.csv/@@download/file"
VRA_2026_10 = f"{VRA_ROOT}2026/10%20-%20Outubro/VRA_202610.csv"
CL_PACKAGE = f"{CL_CKAN_API}?id={CL_PACKAGE_ID}"
CL_CURRENT = next(
    r["url"]
    for r in json.loads(fixture_bytes("cl_jac", "package_show.json"))["result"]["resources"]
    if r["url"].endswith("/trafico.csv")
)
CO_YEARS = years_url()
CO_2026 = year_url(2026)
EU_LU = EU_DATA_URL.format(code="avia_par_lu")
HTML_ERROR = b"<!DOCTYPE html><html><body><h1>Em manuten\xc3\xa7\xc3\xa3o</h1></body></html>"


def ar_2026(web: FakeWeb) -> str:
    package = json.loads(web.pages[PACKAGE])
    url: str = next(r["url"] for r in package["result"]["resources"] if r["name"].endswith("2026"))
    return url


def edit_package(web: FakeWeb, change: Callable[[dict[str, object]], None]) -> None:
    package = json.loads(web.pages[PACKAGE])
    change(package)
    web.pages[PACKAGE] = json.dumps(package).encode()


def republish(web: FakeWeb, url: str, body: bytes) -> None:
    web.pages[url] = body


def replace(url: str, old: bytes, new: bytes) -> Callable[[FakeWeb], None]:
    def go(web: FakeWeb) -> None:
        target = ar_2026(web) if url == "AR_2026" else url
        assert old in web.pages[target], old
        republish(web, target, web.pages[target].replace(old, new))

    return go


def regzip(url: str, old: bytes, new: bytes) -> Callable[[FakeWeb], None]:
    """Like :func:`replace`, inside a gzip file."""

    def go(web: FakeWeb) -> None:
        text = gzip.decompress(web.pages[url])
        assert old in text, old
        republish(web, url, gzip.compress(text.replace(old, new)))

    return go


def serve(url: str, body: bytes) -> Callable[[FakeWeb], None]:
    def go(web: FakeWeb) -> None:
        republish(web, ar_2026(web) if url == "AR_2026" else url, body)

    return go


def ckan(change: Callable[[dict[str, object]], None]) -> Callable[[FakeWeb], None]:
    return lambda web: edit_package(web, change)


def rename_resources(package: dict[str, object]) -> None:
    for item in package["result"]["resources"]:  # type: ignore[index]
        item["name"] = "Movimientos"


def drop_cl_historic(web: FakeWeb) -> None:
    package = json.loads(web.pages[CL_PACKAGE])
    package["result"]["resources"] = [
        r for r in package["result"]["resources"] if "historico" not in r["url"]
    ]
    web.pages[CL_PACKAGE] = json.dumps(package).encode()


def drop_result(package: dict[str, object]) -> None:
    del package["result"]


def ar_latin1(web: FakeWeb) -> None:
    url = ar_2026(web)
    republish(web, url, web.pages[url].decode("utf-8-sig").encode("latin-1"))


# (id, breakage, source that fails, resource or step named, fragment of the message)
CASES: list[tuple[str, Callable[[FakeWeb], None], str, str, str]] = [
    # discovery: the pages that list the files
    ("stats page redesigned", serve(STATS_PAGE, b"<html><a href='/x'>Novo portal</a></html>"),
     "br_anac", "br_anac_stats", "no yearly CSV links"),
    ("vra listing empty", serve(VRA_ROOT, b"<html><pre></pre></html>"),
     "br_anac", "br_anac_vra", "no year folders"),
    ("ckan reports an error", serve(PACKAGE, b'{"success": false, "error": "Not found"}'),
     "ar_anac", "ar_anac", "CKAN error"),
    ("ckan answers html", serve(PACKAGE, HTML_ERROR), "ar_anac", "ar_anac", "not JSON"),
    ("ckan payload reshaped", ckan(drop_result), "ar_anac", "ar_anac", "no 'result'"),
    ("ckan resources renamed", ckan(rename_resources),
     "ar_anac", "ar_anac", "no yearly CSV resources"),
    # files: what a download contains
    ("stats column renamed", replace(STATS_2026, b"ASSENTOS", b"LUGARES"),
     "br_anac", "br_anac_stats/2026", "missing column 'ASSENTOS'"),
    ("stats new flight group", replace(STATS_2026, b";REGULAR;", b";CHARTER;"),
     "br_anac", "br_anac_stats/2026", "CHARTER"),
    ("stats empty file", serve(STATS_2026, b""), "br_anac", "br_anac_stats/2026", "the file is empty"),
    ("stats html instead of csv", serve(STATS_2026, HTML_ERROR),
     "br_anac", "br_anac_stats/2026", "HTML page instead of a CSV"),
    ("stats comma separated", replace(STATS_2026, b";", b","),
     "br_anac", "br_anac_stats/2026", "separator seems to have changed"),
    ("vra column renamed", replace(VRA_2026_10, b'"Partida Real"', b'"Partida Efetiva"'),
     "br_anac", "br_anac_vra/2026-10", "renamed to 'Partida Efetiva'"),
    ("vra new date format", replace(VRA_2026_10, b'"2026-10-25 00:44:00"', b'"10/25/2026 12:44 AM"'),
     "br_anac", "br_anac_vra/2026-10", "Partida Real"),
    ("vra new status", replace(VRA_2026_10, b'"REALIZADO"', b'"DESVIADO"'),
     "br_anac", "br_anac_vra/2026-10", "DESVIADO"),
    ("vra html instead of csv", serve(VRA_2026_10, HTML_ERROR),
     "br_anac", "br_anac_vra/2026-10", "HTML page instead of a CSV"),
    ("ar column dropped", replace("AR_2026", b";Calidad dato", b";Calidad"),
     "ar_anac", "ar_anac_movements/2026", "renamed to 'Calidad'"),
    ("ar new movement type", replace("AR_2026", b";Despegue;", b";Toque y despegue;"),
     "ar_anac", "ar_anac_movements/2026", "Toque y despegue"),
    ("ar latin-1 encoding", ar_latin1, "ar_anac", "ar_anac_movements/2026", "not valid utf-8"),
    ("ar rows longer than header", replace("AR_2026", b";Calidad dato", b""),
     "ar_anac", "ar_anac_movements/2026", "more fields than the header"),
    ("ar empty file", serve("AR_2026", b""), "ar_anac", "ar_anac_movements/2026", "the file is empty"),
    # Chile
    ("cl file removed from ckan", drop_cl_historic, "cl_jac", "cl_jac_traffic", "['historic']"),
    ("cl ckan answers html", serve(CL_PACKAGE, HTML_ERROR), "cl_jac", "cl_jac_traffic", "not JSON"),
    ("cl column renamed", replace(CL_CURRENT, b";PASAJEROS;", b";PAX_PAGO;"),
     "cl_jac", "cl_jac_traffic/current", "missing column 'PASAJEROS'"),
    ("cl new traffic type", replace(CL_CURRENT, b";NACIONAL;", b";CABOTAJE;"),
     "cl_jac", "cl_jac_traffic/current", "CABOTAJE"),
    ("cl html instead of csv", serve(CL_CURRENT, HTML_ERROR),
     "cl_jac", "cl_jac_traffic/current", "HTML page instead of a CSV"),
    # Colombia
    ("co years api reshaped", serve(CO_YEARS, b'{"error": true}'),
     "co_aerocivil", "co_aerocivil_traffic", "expected a list of years"),
    ("co years column renamed", serve(CO_YEARS, b'[{"anio": "2026"}]'),
     "co_aerocivil", "co_aerocivil_traffic", "no years listed"),
    ("co column renamed", replace(CO_2026, b'"sillas_ofrecidas"', b'"sillas"'),
     "co_aerocivil", "co_aerocivil_traffic/2026", "missing column 'sillas_ofrecidas'"),
    ("co new flight type", replace(CO_2026, b'"C","N"', b'"X","N"'),
     "co_aerocivil", "co_aerocivil_traffic/2026", "'X'"),
    ("co html instead of csv", serve(CO_2026, HTML_ERROR),
     "co_aerocivil", "co_aerocivil_traffic/2026", "HTML page instead of a CSV"),
    # Europe (Eurostat)
    ("eu catalogue without route tables", serve(EU_TOC, b'"title"\t"code"\t"type"\n'),
     "eu_eurostat", "eu_eurostat_routes", "no avia_par_* tables"),
    ("eu html instead of gzip", serve(EU_LU, HTML_ERROR),
     "eu_eurostat", "eu_eurostat_routes/lu", "not a gzip file"),
    ("eu dimensions reordered", regzip(EU_LU, b"freq,unit,tra_meas,airp_pr", b"freq,tra_meas,unit,airp_pr"),
     "eu_eurostat", "eu_eurostat_routes/lu", "first column is"),
    ("eu airport pair reshaped", regzip(EU_LU, b"LU_ELLX_DE_EDDF", b"LU_ELLX_DE-EDDF"),
     "eu_eurostat", "eu_eurostat_routes/lu", "airport pairs"),
    ("eu new value notation", regzip(EU_LU, b"\t7687 ", b"\t7.687 "),
     "eu_eurostat", "eu_eurostat_routes/lu", "unreadable values"),
]  # fmt: skip


@pytest.fixture
def loaded(settings: Settings, http: HttpClient) -> dict[str, str]:
    """Run once on good data; return every written file with its checksum."""
    assert Pipeline(settings, http=http, now=NOW).update().ok
    return files(settings)


def rerun(settings: Settings, http: HttpClient, countries: list[str] | None = None) -> UpdateReport:
    """Download and re-read every file, as if each publisher had bumped its listing date."""
    shutil.rmtree(settings.raw_cache_dir)
    return Pipeline(settings, http=http, now=NOW).update(countries, force=True)


def files(settings: Settings) -> dict[str, str]:
    manifest = Manifest.load(settings.manifest_path)
    return {rel: sha for state in manifest.resources.values() for rel, sha in state.files.items()}


@pytest.mark.parametrize(
    ("breakage", "failing", "where", "fragment"),
    [case[1:] for case in CASES],
    ids=[case[0] for case in CASES],
)
def test_format_change_fails_cleanly(
    settings: Settings,
    http: HttpClient,
    web: FakeWeb,
    loaded: dict[str, str],
    breakage: Callable[[FakeWeb], None],
    failing: str,
    where: str,
    fragment: str,
) -> None:
    breakage(web)
    report = rerun(settings, http)
    assert not report.ok
    by_source = {s.source: s for s in report.sources}
    (error,) = by_source[failing].errors
    assert error.startswith(where), error
    assert fragment in error, error
    assert "Traceback" not in error and "Error:" not in error, error
    for other, sub in by_source.items():
        if other != failing:
            assert sub.ok, sub.errors
    # whatever was written before is still there and unchanged
    assert files(settings) == loaded
    for rel in loaded:
        assert (settings.data_dir / rel).exists(), rel


def test_one_broken_listing_does_not_hide_the_other_dataset(
    settings: Settings, http: HttpClient, web: FakeWeb, loaded: dict[str, str]
) -> None:
    web.pages[STATS_PAGE] = b"<html>novo portal</html>"
    web.pages[VRA_2026_10] = web.pages[VRA_2026_10].replace(b'"2418"', b'"2419"', 1)
    report = rerun(settings, http, ["BR"])
    (br,) = report.sources
    assert not br.ok
    assert [e.split(":")[0] for e in br.errors] == ["br_anac_stats"]
    # the VRA files were still checked, and the changed month was reprocessed
    assert {o.key: o.status for o in br.outcomes}["br_anac_vra/2026-10"] == "updated"
