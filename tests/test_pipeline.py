from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import timedelta

import httpx
import polars as pl
import pytest

from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.pipeline import Pipeline
from skyledger.reference.build import AR_AERODROMES_CSV_URL, AR_AERODROMES_URL, OURAIRPORTS_URL
from skyledger.sources.ar_anac import CKAN_API, PACKAGE_ID
from skyledger.storage import Manifest
from tests.conftest import GOVBR, NOW, FakeWeb

PACKAGE_URL = f"{CKAN_API}?id={PACKAGE_ID}"
STATS_2026 = f"{GOVBR}/2026.csv/@@download/file"


@pytest.fixture
def pipeline(settings: Settings, http: HttpClient) -> Iterator[Pipeline]:
    yield Pipeline(settings, http=http, now=NOW)


def file_shas(settings: Settings) -> dict[str, str]:
    return {
        k: v
        for s in Manifest.load(settings.manifest_path).resources.values()
        for k, v in s.files.items()
    }


def table(settings: Settings, name: str) -> pl.DataFrame:
    return pl.read_parquet(settings.tables_dir / name / "**" / "*.parquet", hive_partitioning=False)


def republish_ar_2026(web: FakeWeb, transform: bytes, modified: str) -> None:
    """Replace the AR 2026 file and bump its CKAN ``last_modified``."""
    package = json.loads(web.pages[PACKAGE_URL])
    for res in package["result"]["resources"]:
        if res["name"].endswith("2026"):
            web.pages[res["url"]] = transform
            res["last_modified"] = modified
    web.pages[PACKAGE_URL] = json.dumps(package).encode()


def ar_2026_url(web: FakeWeb) -> str:
    package = json.loads(web.pages[PACKAGE_URL])
    url: str = next(r["url"] for r in package["result"]["resources"] if r["name"].endswith("2026"))
    return url


def test_first_run_writes_every_resource(pipeline: Pipeline, settings: Settings) -> None:
    report = pipeline.update()
    assert report.ok and report.changed
    outcomes = {o.key: o.status for s in report.sources for o in s.outcomes}
    assert set(outcomes.values()) == {"updated"} and len(outcomes) == 15
    manifest = Manifest.load(settings.manifest_path)
    assert manifest.reference is not None
    state = manifest.resources["br_anac_vra/2026-10"]
    assert state.periods == ["2026-10"] and state.stats == {"duplicates_dropped": 3}
    assert "source_country=BR/year=2026/month=10/br_anac_vra__2026-10.parquet" in next(
        iter(state.files)
    )
    for rel, sha in file_shas(settings).items():
        assert (settings.data_dir / rel).exists() and len(sha) == 64
    routes = table(settings, "route_monthly")
    assert set(routes["source_country"]) == {"BR", "AR", "CL", "CO", "EU", "US"}
    assert not routes.select(
        "source_dataset", "year", "month", "airline_source", "origin_source",
        "destination_source", "market", "service_raw",
    ).is_duplicated().any()  # fmt: skip


def test_second_run_downloads_nothing(pipeline: Pipeline, web: FakeWeb, settings: Settings) -> None:
    pipeline.update()
    before = file_shas(settings)
    web.requests.clear()
    report = pipeline.update()
    assert report.ok and not report.changed
    assert web.downloads() == []
    assert file_shas(settings) == before


def test_forced_rerun_does_not_duplicate_rows(pipeline: Pipeline, settings: Settings) -> None:
    pipeline.update()
    counts = {t: table(settings, t).height for t in ("route_monthly", "flights", "movements")}
    report = pipeline.update(force=True)
    assert {o.status for s in report.sources for o in s.outcomes} == {"updated"}
    assert {t: table(settings, t).height for t in counts} == counts


def test_only_changed_resource_is_reprocessed(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    pipeline.update()
    web.pages[STATS_2026] = web.pages[STATS_2026].replace(b";REGULAR;", b";NAO REGULAR;", 1)
    web.requests.clear()
    report = pipeline.update()
    updated = [o.key for s in report.sources for o in s.outcomes if o.status == "updated"]
    assert updated == ["br_anac_stats/2026"]
    assert web.downloads() == [STATS_2026]


def test_same_content_republished_is_not_rewritten(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    pipeline.update()
    before = file_shas(settings)
    url = ar_2026_url(web)
    republish_ar_2026(web, web.pages[url], "2026-12-03T00:00:00")
    report = pipeline.update()
    assert not report.changed
    assert file_shas(settings) == before
    state = Manifest.load(settings.manifest_path).resources["ar_anac_movements/2026"]
    assert state.last_modified == "2026-12-03T00:00:00"  # metadata refreshed


def test_dropped_month_removes_its_partition(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    pipeline.update()
    september = settings.tables_dir / "movements/source_country=AR/year=2026/month=9"
    assert september.is_dir()
    url = ar_2026_url(web)
    lines = web.pages[url].split(b"\n")
    republish_ar_2026(
        web, b"\n".join(x for x in lines if b"/09/2026" not in x), "2026-12-03T00:00:00"
    )
    pipeline.update()
    assert not september.exists()
    assert table(settings, "movements").filter(pl.col("month") == 9).is_empty()


def test_failing_source_does_not_stop_the_others(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    web.status[PACKAGE_URL] = 500
    report = pipeline.update()
    assert not report.ok
    br, ar, *others = report.sources
    assert br.ok and len(br.outcomes) == 5
    assert ar.errors == [f"ar_anac_movements: discovery failed: HTTP 500 — {CKAN_API}"]
    assert ar.unreachable == ar.errors and report.only_unreachable  # the site is down
    assert all(s.ok for s in others)
    assert set(table(settings, "route_monthly")["source_country"]) == {"BR", "CL", "CO", "EU", "US"}


def test_format_change_fails_cleanly_and_keeps_last_good_data(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    pipeline.update()
    good = file_shas(settings)
    good_state = Manifest.load(settings.manifest_path).resources["br_anac_stats/2026"]
    web.pages[STATS_2026] = web.pages[STATS_2026].replace(b"ASSENTOS", b"LUGARES", 1)
    report = pipeline.update()
    assert not report.ok
    (error,) = report.sources[0].errors
    assert error.startswith("br_anac_stats/2026: source format changed")
    assert report.sources[0].unreachable == [] and not report.only_unreachable
    assert "missing column 'ASSENTOS'" in error
    assert file_shas(settings) == good  # nothing written, nothing deleted
    for rel, sha in good.items():
        assert (settings.data_dir / rel).exists(), sha
    assert Manifest.load(settings.manifest_path).resources["br_anac_stats/2026"] == good_state
    # the broken file is retried on the next run instead of being marked as done
    web.requests.clear()
    pipeline.update()
    assert STATS_2026 in web.downloads()


def test_format_change_on_first_run_writes_nothing(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    web.pages[STATS_2026] = web.pages[STATS_2026].replace(b";REGULAR;", b";CHARTER;", 1)
    report = pipeline.update(["BR"])
    assert not report.ok
    assert "br_anac_stats/2026" not in Manifest.load(settings.manifest_path).resources
    assert not list(settings.tables_dir.rglob("br_anac_stats__2026.parquet"))


def test_reference_is_reused_and_survives_an_outage(
    settings: Settings, http: HttpClient, web: FakeWeb
) -> None:
    Pipeline(settings, http=http, now=NOW).update(["BR"])
    web.requests.clear()
    Pipeline(settings, http=http, now=NOW + timedelta(days=1)).update(["BR"])
    assert OURAIRPORTS_URL not in [u for _, u in web.requests]  # still fresh
    web.status[OURAIRPORTS_URL] = 503
    report = Pipeline(settings, http=http, now=NOW + timedelta(days=40)).update(["BR"])
    assert report.ok  # stale reference kept when it cannot be refreshed


def test_aerodrome_catalog_falls_back_to_the_csv(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    web.status[AR_AERODROMES_URL] = 502  # e.g. the geoserver's broken TLS chain
    report = pipeline.update(["AR"])
    assert report.ok
    assert AR_AERODROMES_CSV_URL in web.downloads()
    movements = table(settings, "movements")
    assert movements.filter(pl.col("airport_source") == "AER")[
        "airport_icao"
    ].unique().to_list() == ["SABE"]


def test_first_run_without_reference_fails_loudly(settings: Settings, web: FakeWeb) -> None:
    web.status[OURAIRPORTS_URL] = 404
    client = HttpClient(settings, transport=httpx.MockTransport(web.handler), sleep=lambda _: None)
    with pytest.raises(Exception, match="HTTP 404"):
        Pipeline(settings, http=client, now=NOW).update()
    assert not settings.tables_dir.exists()


def test_unknown_country(pipeline: Pipeline) -> None:
    with pytest.raises(ValueError, match="unknown countries"):
        pipeline.update(["XX"])


def test_a_month_published_without_usable_rows_is_not_an_error(
    pipeline: Pipeline, web: FakeWeb, settings: Settings
) -> None:
    # VRA 2020-02/03: every time and status is ANAC's export artifact, so no flight can be
    # identified; the month loads empty and says why in the manifest.
    url = next(u for u in web.pages if u.endswith("VRA_20206.csv"))
    blob = b'"Microsoft.SqlServer.Dts.Pipeline.BlobColumn"'
    lines = web.pages[url].split(b"\n")
    broken = [lines[0], lines[1]]
    for line in lines[2:]:
        cells = line.split(b";")
        if len(cells) == 12:
            cells[6:11] = [blob] * 5
            broken.append(b";".join(cells))
    web.pages[url] = b"\n".join(broken) + b"\n"
    report = pipeline.update()
    assert report.ok, [s.errors for s in report.sources]
    state = Manifest.load(settings.manifest_path).resources["br_anac_vra/2020-06"]
    assert state.stats["rows_without_time_dropped"] > 0
    assert state.stats["status_not_published"] == state.stats["rows_without_time_dropped"]
