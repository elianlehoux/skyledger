"""European Union (Eurostat): rules of the connector, checked against small real samples.

The fixtures are rows of the real tables ``avia_par_lu`` (Luxembourg) and ``avia_par_uk``
(United Kingdom) for three routes: ELLX-EDDF (both countries report), ELLX-DTTJ (Tunisia
does not report) and ELLX-EGLC (the UK reported until 2019).
"""

from __future__ import annotations

import gzip
from pathlib import Path

import polars as pl
import pytest

from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.sources.eu_eurostat import DATA_URL, REPORTING, EurostatRoutes, parse_toc
from tests.conftest import FIXTURES, NOW

FIX = FIXTURES / "eu_eurostat"


def resource(cc: str) -> Resource:
    return Resource(
        key=f"eu_eurostat_routes/{cc}",
        dataset="eu_eurostat_routes",
        url=DATA_URL.format(code=f"avia_par_{cc}"),
        filename=f"avia_par_{cc}.tsv.gz",
    )


def routes(
    http: HttpClient, reference: Reference, cc: str, path: Path | None = None, **kw: int
) -> pl.DataFrame:
    source = EurostatRoutes(http, **kw)
    res = resource(cc)
    raw = source.parse(res, path or FIX / res.filename)
    return source.normalize(res, raw, reference, NOW).tables["route_monthly"]


def month(df: pl.DataFrame, year: int, m: int) -> dict[tuple[str, str], dict[str, object]]:
    rows = df.filter((pl.col("year") == year) & (pl.col("month") == m)).to_dicts()
    return {(r["origin_source"], r["destination_source"]): r for r in rows}


def test_toc_lists_the_route_tables_with_their_years() -> None:
    toc = parse_toc((FIX / "toc.txt").read_text())
    assert set(toc) == {"avia_par_lu", "avia_par_uk"}  # not avia_paoc_lu (another table)
    assert toc["avia_par_uk"].last_year == 2019
    assert toc["avia_par_lu"].updated == "22.10.2025"


def test_discovery_gives_one_file_per_country(http: HttpClient) -> None:
    found = {r.key: r for r in EurostatRoutes(http).discover()}
    assert set(found) == {"eu_eurostat_routes/lu", "eu_eurostat_routes/uk"}
    assert found["eu_eurostat_routes/lu"].url == DATA_URL.format(code="avia_par_lu")
    assert found["eu_eurostat_routes/uk"].last_modified == "17.07.2025"


def test_departures_are_kept_and_mirrored_arrivals_dropped(
    http: HttpClient, reference: Reference
) -> None:
    dec = month(routes(http, reference, "lu"), 2019, 12)
    # Luxembourg's own departures
    fra = dec[("LU_ELLX", "DE_EDDF")]
    assert (fra["passengers"], fra["flights"], fra["seats"]) == (7687, 129, 10877)
    assert fra["origin_icao"] == "ELLX" and fra["destination_iata"] == "FRA"
    # arrivals from Germany and (in 2019) the UK are their departures: Luxembourg's
    # declaration of them is dropped
    assert ("DE_EDDF", "LU_ELLX") not in dec and ("UK_EGLC", "LU_ELLX") not in dec
    # Tunisia does not report, so Luxembourg's arrival declaration is the only one
    djerba = dec[("TN_DTTJ", "LU_ELLX")]
    assert (djerba["passengers"], djerba["flights"], djerba["seats"]) == (624, 6, 894)


def test_arrivals_from_a_country_that_stopped_reporting_are_kept(
    http: HttpClient, reference: Reference
) -> None:
    # The UK's last year in Eurostat is 2019; from 2020 London City -> Luxembourg is known
    # only from Luxembourg's arrivals.
    jan = month(routes(http, reference, "lu"), 2020, 1)
    assert jan[("UK_EGLC", "LU_ELLX")]["passengers"] == 5354
    assert ("DE_EDDF", "LU_ELLX") not in jan
    uk = month(routes(http, reference, "uk"), 2019, 12)
    assert uk[("UK_EGLC", "LU_ELLX")]["passengers"] == 6009  # the UK's own departure, 2019
    assert ("LU_ELLX", "UK_EGLC") not in uk  # Luxembourg reports this departure itself


def test_only_monthly_columns_and_published_values(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, "lu")
    assert sorted(set(zip(out["year"], out["month"], strict=True))) == [
        (2019, 12), (2020, 1), (2024, 12)
    ]  # fmt: skip
    # Djerba had no flights in January 2020 (':'), so there is no row, not a row of zeros
    assert ("LU_ELLX", "TN_DTTJ") not in month(out, 2020, 1)


def test_what_eurostat_does_not_publish_stays_null(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, "lu")
    assert set(out["source_country"]) == {"EU"} and set(out["service"]) == {"other"}
    assert set(out["airline_source"]) == {""} and out["airline_icao"].null_count() == out.height
    for column in ("passengers_paid", "cargo_kg", "mail_kg", "distance_flown_km"):
        assert out[column].null_count() == out.height, column
    assert set(out["market"]) == {"international"}


def test_min_year_drops_older_months(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, "lu", min_year=2024)
    assert set(out["year"]) == {2024}


def test_flagged_values_are_read_and_domestic_routes_marked(
    tmp_path: Path, http: HttpClient, reference: Reference
) -> None:
    text = (
        "freq,unit,tra_meas,airp_pr\\TIME_PERIOD\t2024-12 \t2024 \n"
        "M,PAS,PAS_BRD_DEP,LU_ELLX_LU_ELLX\t120 b\t: \n"
        "A,PAS,PAS_BRD_DEP,LU_ELLX_LU_ELLX\t: \t999 \n"
    )
    path = tmp_path / "avia_par_lu.tsv.gz"
    path.write_bytes(gzip.compress(text.encode()))
    out = routes(http, reference, "lu", path)
    assert out.select("passengers", "flights", "market").rows() == [(120, None, "domestic")]


def test_reporting_table_matches_the_real_catalogue() -> None:
    # REPORTING decides which arrivals are duplicates; it was copied from Eurostat's TOC.
    assert REPORTING["UK"] == (1993, 2019) and REPORTING["BA"] == (2021, 2023)
    assert len(REPORTING) == 35


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "the file is empty"),
        (b"freq,unit\tx\n", "not a gzip file"),
        (gzip.compress(b"geo\\TIME_PERIOD\t2024-12 \nLU\t1 \n"), "first column is"),
        (
            gzip.compress(b"freq,unit,tra_meas,airp_pr\\TIME_PERIOD\t2024 \nA,PAS,X,Y\t1 \n"),
            "no monthly columns",
        ),
    ],
)
def test_unexpected_files_fail_loudly(
    tmp_path: Path, http: HttpClient, content: bytes, message: str
) -> None:
    path = tmp_path / "avia_par_lu.tsv.gz"
    path.write_bytes(content)
    with pytest.raises(SourceFormatError, match=message):
        EurostatRoutes(http).parse(resource("lu"), path)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("M,PAS,PAS_BRD_DEP,LU_ELLX_EDDF\t1 \n", "airport pairs"),
        ("M,PAS,PAS_BRD_DEP,LU_ELLX_DE_EDDF\tn/a \n", "unreadable values"),
    ],
)
def test_unexpected_rows_fail_loudly(
    tmp_path: Path, http: HttpClient, reference: Reference, line: str, message: str
) -> None:
    path = tmp_path / "avia_par_lu.tsv.gz"
    path.write_bytes(
        gzip.compress(f"freq,unit,tra_meas,airp_pr\\TIME_PERIOD\t2024-12 \n{line}".encode())
    )
    with pytest.raises(SourceFormatError, match=message):
        routes(http, reference, "lu", path)


def test_european_airports_are_read_from_eurostat_by_default() -> None:
    from skyledger.sources import source_for_country

    assert source_for_country("LU") == "EU" and source_for_country("GR") == "EU"
    assert source_for_country("GB") == "EU" and source_for_country("AR") == "AR"
    assert source_for_country("TN") is None and source_for_country(None) is None


def test_basel_mulhouse_sectors_stay_apart(
    tmp_path: Path, http: HttpClient, reference: Reference
) -> None:
    # Real case, avia_par_pt 2018-11: Porto -> Basel-Mulhouse is published for its French
    # (FR_LFSB) and Swiss (CH_LFSB) sectors; the FR and CH tables publish them too, so the
    # country stays in the source code and both rows resolve to the same ICAO code.
    text = (
        "freq,unit,tra_meas,airp_pr\\TIME_PERIOD\t2018-11 \n"
        "M,PAS,PAS_BRD_DEP,PT_LPPR_FR_LFSB\t9284 \n"
        "M,PAS,PAS_BRD_DEP,PT_LPPR_CH_LFSB\t0 \n"
        "M,SEAT,ST_PAS_DEP,PT_LPPR_FR_LFSB\t10040 \n"
        "M,SEAT,ST_PAS_DEP,PT_LPPR_CH_LFSB\t4 \n"
    )
    path = tmp_path / "avia_par_pt.tsv.gz"
    path.write_bytes(gzip.compress(text.encode()))
    out = routes(http, reference, "lu", path).sort("destination_source")
    assert out.select(
        "origin_source", "destination_source", "destination_icao", "passengers", "seats"
    ).rows() == [
        ("PT_LPPR", "CH_LFSB", "LFSB", 0, 4),
        ("PT_LPPR", "FR_LFSB", "LFSB", 9284, 10040),
    ]
