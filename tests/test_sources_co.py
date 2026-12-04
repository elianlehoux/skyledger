"""Colombia (Aerocivil): rules of the connector, checked against small real samples."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.sources.co_aerocivil import ColombiaAerocivil, year_url
from tests.conftest import FIXTURES, NOW


def resource(year: int) -> Resource:
    return Resource(
        key=f"co_aerocivil_traffic/{year}",
        dataset="co_aerocivil_traffic",
        url=year_url(year),
        filename=f"{year}.csv",
        year=year,
    )


def routes(
    http: HttpClient, reference: Reference, year: int, path: Path | None = None
) -> pl.DataFrame:
    source = ColombiaAerocivil(http)
    res = resource(year)
    raw = source.parse(res, path or FIXTURES / "co_aerocivil" / f"{year}.csv")
    return source.normalize(res, raw, reference, NOW).tables["route_monthly"]


def test_discovery_lists_one_file_per_year(http: HttpClient) -> None:
    found = ColombiaAerocivil(http).discover()
    assert [r.key for r in found] == ["co_aerocivil_traffic/2025", "co_aerocivil_traffic/2026"]
    assert all(r.etag for r in found)
    assert "%24where=a_o%3D%272025%27" in found[0].url
    assert [r.year for r in ColombiaAerocivil(http, min_year=2026).discover()] == [2026]


def test_aircraft_types_are_added_up(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, 2025).filter(
        (pl.col("airline_source") == "AVA") & (pl.col("origin_source") == "BOG")
        & (pl.col("destination_source") == "MDE")
    )  # fmt: skip
    assert out.height == 1  # A20N + A319 + A320
    row = out.row(0, named=True)
    assert (row["flights"], row["seats"]) == (98 + 48 + 551, 17639 + 6912 + 99121)
    assert row["passengers_paid"] == 12456 + 5954 + 74378
    assert row["passengers"] is None  # Aerocivil counts paying passengers only
    assert row["cargo_kg"] is None and row["mail_kg"] is None  # published as one figure
    assert row["airline_icao"] == "AVA" and row["airline_name"] == "Avianca"
    assert (row["origin_icao"], row["destination_icao"]) == ("SKBO", "SKRG")
    assert (row["market"], row["service"], row["service_raw"]) == ("domestic", "scheduled", "R")


def test_labels_follow_the_documented_codes(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, 2025)
    services = dict(out.select("service_raw", "service").unique().iter_rows())
    assert services == {
        "R": "scheduled", "C": "non_scheduled", "T": "non_scheduled", "A": "other",
    }  # fmt: skip
    # 'E' (Especial): Colombian operators flying abroad, e.g. Panamá -> Virgin Islands
    abroad = out.filter(pl.col("origin_source") == "PTY")
    assert set(abroad["market"]) == {"international"}


def test_aerocivil_local_codes_stay_unresolved(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, 2025).filter(pl.col("origin_source") == "9BE")
    assert out.height == 2 and out["origin_icao"].null_count() == 2
    assert out["airline_icao"].null_count() == 2  # '1AE' is not an ICAO designator
    assert set(out["airline_name"]) == {"AERO APOYO"}


def test_rows_of_another_year_are_a_format_change(
    http: HttpClient, reference: Reference, tmp_path: Path
) -> None:
    wrong = tmp_path / "2026.csv"
    wrong.write_bytes((FIXTURES / "co_aerocivil" / "2025.csv").read_bytes())
    with pytest.raises(SourceFormatError, match="a_o != 2026"):
        routes(http, reference, 2026, wrong)
