from __future__ import annotations

from pathlib import Path
from typing import Any

import polars as pl
import pytest

from skyledger.network import one_stop
from skyledger.query import Database
from tests.test_query import route, synthetic


def monthly(
    origin: str, destination: str, months: range, pax: int, **values: Any
) -> list[dict[str, Any]]:
    return [
        route(year=2026, month=m, origin_icao=origin, destination_icao=destination,
              passengers=pax, flights=10, **values)
        for m in months
    ]  # fmt: skip


YEAR = range(1, 13)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    rows = [
        *monthly("SAEZ", "SBGR", YEAR, 20_000),  # Ezeiza to Guarulhos, every month
        *monthly("SBGR", "KMIA", YEAR, 15_000),  # ... and on to Miami
        *monthly("SBGR", "SAEZ", YEAR, 20_000),  # the way back is not a destination
        *monthly("SAEZ", "SCEL", YEAR, 9_000),  # Santiago: direct from Ezeiza
        *monthly("SBGR", "SCEL", YEAR, 9_000),  # ... so not listed through Guarulhos
        *monthly("SBGR", "SKBO", range(1, 3), 9_000),  # two months: not a regular leg
        *monthly("SBGR", "MPTO", YEAR, 9_000, service="non_scheduled"),  # charters
        *monthly("SBGR", "LEMD", YEAR, 200),  # too few passengers
    ]
    return synthetic(tmp_path, rows)


def test_places_one_stop_away(db: Database) -> None:
    found = db.connections("SAEZ")
    assert found["destination"].to_list() == ["KMIA"]
    row = found.row(0, named=True)
    assert row["hub"] == "SBGR"
    assert row["first_leg_passengers"] == 240_000
    assert row["second_leg_passengers"] == 180_000
    assert row["first_leg_months"] == 12
    assert row["hubs"] == 1


def test_thresholds_can_be_lowered(db: Database) -> None:
    found = db.connections("SAEZ", min_months=1, min_passengers=1)
    assert set(found["destination"]) == {"KMIA", "SKBO", "LEMD"}  # charters stay out


def test_a_period_replaces_the_latest_year(db: Database) -> None:
    found = db.connections("SAEZ", start="2026-01", end="2026-03", min_months=3)
    assert found["destination"].to_list() == ["KMIA"]
    assert found["first_leg_passengers"].item() == 60_000


def test_a_leg_two_sources_report_is_not_counted_twice(tmp_path: Path) -> None:
    rows = [
        *monthly("SAEZ", "SBGR", YEAR, 20_000),
        *monthly("SAEZ", "SBGR", YEAR, 21_000, source_country="AR", source_dataset="ar_anac"),
    ]
    legs = synthetic(tmp_path, rows).legs()
    assert legs.height == 1
    assert legs.row(0, named=True)["passengers"] == 252_000
    assert legs.row(0, named=True)["source_country"] == "AR"


def leg(origin: str, destination: str) -> dict[str, Any]:
    return {"origin": origin, "destination": destination, "passengers": 10_000, "months": 12,
            "source_country": "BR", "period_from": "2026-01", "period_to": "2026-12"}  # fmt: skip


PLACES = pl.DataFrame(
    [
        ("SAEZ", "EZE", "Buenos Aires", "AR", -34.82, -58.54),
        ("SABE", "AEP", "Buenos Aires", "AR", -34.56, -58.42),
        ("SBGR", "GRU", "São Paulo", "BR", -23.43, -46.47),
        ("KMIA", "MIA", "Miami", "US", 25.79, -80.29),
        ("LIRF", "FCO", "Rome", "IT", 41.80, 12.25),
        ("KORD", "ORD", "Chicago", "US", 41.98, -87.90),
        ("MPTO", "PTY", "Panama", "PA", 9.07, -79.38),
    ],
    schema=["icao", "iata", "city", "country", "latitude", "longitude"],
    orient="row",
).with_columns(name=pl.col("city"))


def test_detours_and_nearby_places_are_left_out() -> None:
    legs = pl.DataFrame(
        [leg("SAEZ", "KMIA"), leg("KMIA", "KORD"),  # a sensible path to Chicago
         leg("SAEZ", "LIRF"), leg("LIRF", "KORD"),  # through Rome: far too long
         leg("SAEZ", "SBGR"), leg("SBGR", "SABE")]  # back to Buenos Aires: not a trip
    )  # fmt: skip
    found = one_stop(legs, PLACES)
    assert found.select("destination", "hub").rows() == [("KORD", "KMIA")]


def test_hubs_outside_the_covered_countries_are_flagged() -> None:
    legs = pl.DataFrame(
        [leg("SAEZ", "KMIA"), leg("KMIA", "KORD"), leg("SAEZ", "MPTO"), leg("MPTO", "KORD")]
    )
    found = one_stop(legs, PLACES)
    assert dict(found.select("hub", "hub_complete").rows()) == {"KMIA": True, "MPTO": False}
    assert found["hubs"].to_list() == [2, 2]
