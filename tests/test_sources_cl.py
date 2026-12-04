"""Chile (JAC): rules of the connector, checked against small real samples."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.sources.cl_jac import ChileJAC
from tests.conftest import FIXTURES, NOW


def resource(part: str) -> Resource:
    filename = "trafico.csv" if part == "current" else "trafico_historico.csv"
    return Resource(
        key=f"cl_jac_traffic/{part}",
        dataset="cl_jac_traffic",
        url=f"https://datos.gob.cl/{filename}",
        filename=filename,
    )


def routes(
    http: HttpClient, reference: Reference, part: str, path: Path | None = None
) -> pl.DataFrame:
    source = ChileJAC(http)
    res = resource(part)
    raw = source.parse(res, path or FIXTURES / "cl_jac" / res.filename)
    return source.normalize(res, raw, reference, NOW).tables["route_monthly"]


def test_discovery_finds_both_files(http: HttpClient) -> None:
    found = {r.key: r for r in ChileJAC(http).discover()}
    assert set(found) == {"cl_jac_traffic/current", "cl_jac_traffic/historic"}
    assert all(r.year is None and r.last_modified for r in found.values())


def test_min_year_from_2022_skips_the_historical_file(http: HttpClient) -> None:
    keys = [r.key for r in ChileJAC(http, min_year=2024).discover()]
    assert keys == ["cl_jac_traffic/current"]


def test_rows_of_one_stage_are_added_up(http: HttpClient, reference: Reference) -> None:
    # JetSMART PUQ->SCL, January 2022: passengers in one row, cargo in two (published under
    # "JETSMART" and "JETSMART COLOMBIA" with the same code), summed as published.
    out = routes(http, reference, "current").filter(
        (pl.col("airline_source") == "JA") & (pl.col("origin_source") == "PUQ")
        & (pl.col("year") == 2022) & (pl.col("month") == 1)
    )  # fmt: skip
    assert out.height == 1
    row = out.row(0, named=True)
    assert row["passengers"] == 5332 and row["passengers_paid"] == 5332
    assert row["cargo_kg"] == pytest.approx(122_480.0)
    assert row["origin_icao"] == "SCCI" and row["destination_icao"] == "SCEL"
    assert row["market"] == "domestic" and row["airline_icao"] == "JAT"
    assert row["flights"] is None and row["seats"] is None  # JAC publishes neither
    assert row["service"] == "other" and row["service_raw"] == ""


def test_negative_cargo_is_a_correction_not_a_quantity(
    http: HttpClient, reference: Reference
) -> None:
    out = routes(http, reference, "current").filter(pl.col("airline_source") == "UC")
    assert out["cargo_kg"].to_list() == [None]


def test_historical_file_stops_where_the_monthly_one_starts(
    http: HttpClient, reference: Reference
) -> None:
    historic = routes(http, reference, "historic")
    assert historic["year"].max() == 2021 and historic["year"].min() == 1984
    # 1984: a numeric operator code and a city code ('NYC') are kept, not resolved
    old = historic.filter(pl.col("year") == 1984)
    assert set(old["airline_source"]) == {"31"} and set(old["airline_name"]) == {"FAST AIR"}
    assert old["airline_icao"].null_count() == old.height
    assert old.filter(pl.col("destination_source") == "NYC")["destination_icao"].to_list() == [None]


def test_monthly_file_must_start_in_2022(
    http: HttpClient, reference: Reference, tmp_path: Path
) -> None:
    lines = (FIXTURES / "cl_jac" / "trafico.csv").read_bytes().split(b"\n")
    later = tmp_path / "trafico.csv"
    later.write_bytes(b"\n".join(x for x in lines if not x.startswith(b"2022;")))
    with pytest.raises(SourceFormatError, match="starts in 2023, not 2022"):
        routes(http, reference, "current", later)


def test_fixture_package_lists_the_real_files() -> None:
    package = json.loads((FIXTURES / "cl_jac" / "package_show.json").read_text())
    names = {r["url"].rsplit("/", 1)[-1] for r in package["result"]["resources"]}
    assert {"trafico.csv", "trafico_historico.csv"} <= names


def test_blank_free_passengers_make_the_total_unknown(
    http: HttpClient, reference: Reference, tmp_path: Path
) -> None:
    body = (FIXTURES / "cl_jac" / "trafico.csv").read_bytes()
    assert b";NACIONAL;0;5332;" in body
    blank = tmp_path / "trafico.csv"
    blank.write_bytes(body.replace(b";NACIONAL;0;5332;", b";NACIONAL;;5332;"))
    out = routes(http, reference, "current", blank).filter(
        (pl.col("airline_source") == "JA") & (pl.col("origin_source") == "PUQ")
    )
    assert out["passengers"].to_list() == [None] and out["passengers_paid"].to_list() == [5332]
