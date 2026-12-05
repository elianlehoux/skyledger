from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from skyledger.config import Settings
from skyledger.query import Database, QueryError, period_key
from skyledger.schema import ROUTE_MONTHLY
from skyledger.storage import Storage
from tests.conftest import NOW


@pytest.fixture
def db(built: Settings) -> Iterator[Database]:
    with Database(built) as database:
        yield database


def route(**values: Any) -> dict[str, Any]:
    row: dict[str, Any] = dict.fromkeys(ROUTE_MONTHLY.column_names)
    row.update(
        source_country="BR", source_dataset="br_anac_stats", market="domestic",
        service="scheduled", service_raw="REGULAR", is_provisional=False, ingested_at=NOW,
        airline_source="GLO", airline_icao="GLO", airline_iata="G3", airline_name="Gol",
    )  # fmt: skip
    row.update(values)
    for end in ("origin", "destination"):
        row.setdefault(f"{end}_source", None)
        if row[f"{end}_source"] is None:
            row[f"{end}_source"] = row[f"{end}_icao"]
    return row


def synthetic(tmp_path: Path, rows: list[dict[str, Any]]) -> Database:
    settings = Settings(data_dir=tmp_path)
    df = pl.DataFrame(rows, schema=ROUTE_MONTHLY.polars_schema)
    Storage(tmp_path).write_resource("br_anac_stats/2026", {"route_monthly": df})
    return Database(settings)


# -- periods and filters ----------------------------------------------------


@pytest.mark.parametrize(
    ("value", "end", "expected"),
    [("2026", False, 202601), ("2026", True, 202612), ("2026-06", False, 202606),
     ("2026-6", True, 202606), (2025, True, 202512), (date(2026, 3, 9), False, 202603)],
)  # fmt: skip
def test_period_key(value: Any, end: bool, expected: int) -> None:
    assert period_key(value, end=end) == expected


@pytest.mark.parametrize("bad", ["26", "2026-13", "2026/06", "June"])
def test_period_key_rejects(bad: str) -> None:
    with pytest.raises(ValueError, match="period"):
        period_key(bad)


def test_airline_by_name_icao_or_iata(db: Database) -> None:
    by = {v: db.routes(airline=v) for v in ("Aerolíneas Argentinas", "aerolineas", "ARG", "ar")}
    assert set(by["ARG"]["airline_icao"]) == {"ARG"}
    heights = {v: df.height for v, df in by.items()}
    assert len(set(heights.values())) == 1 and heights["ARG"] > 0


def test_airline_name_matches_a_group(db: Database) -> None:
    latam = db.match_airlines("latam")
    assert {"TAM", "LAN"} <= set(latam["airline_icao"].drop_nulls())


def test_published_code_without_icao(db: Database) -> None:
    sarpa = db.routes(airline="1ED")
    assert sarpa.height > 0 and sarpa["airline_icao"].is_null().all()


def test_unknown_airline_suggests_names(db: Database) -> None:
    with pytest.raises(LookupError, match=r"did you mean \['Aerolíneas Argentinas'"):
        db.routes(airline="Aerolinas Argentina")


def test_airport_by_icao_or_iata(db: Database) -> None:
    icao = db.routes(origin="SABE")
    assert icao.height > 0
    assert icao.equals(db.routes(origin="aep"))
    either = db.routes(airport="AEP")
    assert either.height == icao.height + db.routes(destination="AEP").height
    with pytest.raises(ValueError, match="ICAO"):
        db.routes(origin="Aeroparque")


def test_other_filters(db: Database) -> None:
    br = db.routes(country="br", year=2026, market="international")
    assert set(br["source_country"]) == {"BR"} and set(br["year"]) == {2026}
    assert set(br["market"]) == {"international"}
    assert set(db.routes(start="2026-09", end="2026-09")["month"]) == {9}
    with pytest.raises(ValueError, match="market must be one of"):
        db.routes(market="Domestic")
    with pytest.raises(ValueError, match="unknown countries"):
        db.routes(country="UY")


# -- airport traffic --------------------------------------------------------


def test_airport_traffic_uses_the_home_country_source(db: Database) -> None:
    home = db.airport_traffic("SAEZ")
    assert set(home["source_country"]) == {"AR"}
    routes = db.routes(country="AR", origin="SAEZ")
    assert home["departures"].sum() == routes["flights"].sum()
    brazil = db.airport_traffic("EZE", country="BR")  # Turkish Airlines GRU <-> EZE
    assert brazil.select("month", "departures", "arrivals").rows() == [(6, 0, 30), (9, 30, 0)]


def test_airport_traffic_by_airline_and_route(db: Database) -> None:
    by_airline = db.airport_traffic("GRU", by="airline")
    assert {"airline", "airline_name"} <= set(by_airline.columns)
    by_route = db.airport_traffic("GRU", by="route")
    assert by_route.filter(pl.col("origin") == "SBGR")["departures"].min() > 0  # type: ignore[operator]
    with pytest.raises(ValueError, match="by must be one of"):
        db.airport_traffic("GRU", by="week")  # type: ignore[arg-type]


def test_zero_versus_unknown(tmp_path: Path) -> None:
    db = synthetic(
        tmp_path,
        [route(year=2026, month=1, origin_icao="SBSP", destination_icao="SBRJ",
               flights=10, passengers=900, seats=None)],
    )  # fmt: skip
    (row,) = db.airport_traffic("SBSP").iter_rows(named=True)
    assert row["departures"] == 10 and row["arrivals"] == 0  # nothing arrived: 0
    assert row["seats_departing"] is None  # the source gave no seats: unknown


# -- new routes -------------------------------------------------------------


def test_new_routes(tmp_path: Path) -> None:
    old = {"origin_icao": "SBSP", "destination_icao": "SBRJ"}
    new = {"origin_icao": "SBSP", "destination_icao": "SBPA"}
    db = synthetic(
        tmp_path,
        [
            route(year=2026, month=1, flights=5, passengers=500, **old),
            route(year=2026, month=7, flights=5, passengers=500, **old),
            route(year=2026, month=7, flights=3, passengers=300, **new),
            route(year=2026, month=8, flights=4, passengers=400, **new),
            # same pair, another airline: new for that airline, not for the pair
            route(year=2026, month=8, flights=1, passengers=50, airline_source="AZU",
                  airline_icao="AZU", airline_iata="AD", airline_name="Azul", **old),
            # zero traffic does not count as operating
            route(year=2026, month=9, flights=0, passengers=0, origin_icao="SBSP",
                  destination_icao="SBCT"),
        ],
    )  # fmt: skip
    got = db.new_routes(since="2026-06")
    assert got.select("airline", "destination", "first_period", "flights").rows() == [
        ("GLO", "SBPA", "2026-07", 7),
        ("AZU", "SBRJ", "2026-08", 1),
    ]
    pairs = db.new_routes(since="2026-06", by_airline=False)
    assert pairs.select("destination", "airlines").rows() == [("SBPA", "GLO")]
    assert db.new_routes(since="2026-08", airline="Azul").height == 1
    with pytest.raises(ValueError, match="no data before 2026-01"):
        db.new_routes(since="2026-01")


def test_new_routes_on_fixture_history(db: Database) -> None:
    got = db.new_routes(since="2026", country="BR")
    assert got.height > 0 and (got["first_period"] >= "2026-01").all()
    with pytest.raises(ValueError, match="no data before 1999-12"):
        db.new_routes(since="1999-12", country="AR")


# -- SQL --------------------------------------------------------------------


def test_sql_returns_plain_types(db: Database) -> None:
    df = db.query("SELECT sum(passengers) AS pax, min(movement_time_utc) AS t FROM movements")
    assert df.schema["pax"] == pl.Int64
    assert df.schema["t"] == pl.Datetime("us", "UTC")
    assert db.query("SELECT count(*) AS n FROM airports WHERE icao = ?", ["SAEZ"]).item() == 1


def test_row_cap_and_timeout(db: Database) -> None:
    result = db.query_limited("SELECT * FROM range(10)", max_rows=3)
    assert result.frame.height == 3 and result.truncated
    assert not db.query_limited("SELECT 1", max_rows=3).truncated
    slow = "SELECT count(*) FROM range(100000000) a, range(100000000) b WHERE a.range + b.range = 7"
    with pytest.raises(QueryError, match="cancelled"):
        db.query_limited(slow, timeout=0.2)
    assert db.query("SELECT 1 AS x").item() == 1  # connection still usable


def test_sandbox(built: Settings, tmp_path: Path) -> None:
    outside = tmp_path / "secret.csv"
    outside.write_text("a\n1\n")
    target = (built.tables_dir / "x.parquet").as_posix()
    with Database(built, sandboxed=True) as db:
        assert db.query("SELECT count(*) FROM route_monthly").item() > 0
        for sql, message in [
            (f"COPY (SELECT 1) TO '{target}'", "only SELECT"),
            ("SELECT 1; SELECT 2", "exactly one statement"),
            (f"SELECT * FROM read_csv('{outside.as_posix()}')", "Permission"),
            ("SET enable_external_access = true", "only SELECT"),
            ("ATTACH ':memory:' AS m", "only SELECT"),
            ("SELECT * FROM", "Parser Error"),
        ]:
            with pytest.raises(QueryError, match=message):
                db.query(sql)
    assert not Path(target).exists()


def test_empty_data_folder(tmp_path: Path) -> None:
    with Database(Settings(data_dir=tmp_path)) as db:
        assert db.routes().is_empty()
        assert db.query("SELECT count(*) FROM flights").item() == 0
        assert db.airport_traffic("SAEZ").is_empty()
        empty = db.query("SELECT * FROM flights")
        assert empty.schema["scheduled_departure_utc"] == pl.Datetime("us", "UTC")


@pytest.fixture
def copied(built: Settings, tmp_path: Path) -> Settings:
    import shutil

    shutil.copytree(built.data_dir, tmp_path / "data")
    shutil.rmtree(tmp_path / "data" / "compact", ignore_errors=True)
    return Settings(data_dir=tmp_path / "data")


def raw_routes(settings: Settings) -> pl.DataFrame:
    glob = (settings.tables_dir / "route_monthly" / "**" / "*.parquet").as_posix()
    with Database(settings) as db:
        return db.query(
            f"SELECT * FROM read_parquet('{glob}', hive_partitioning = false, union_by_name = true)"
        )


def test_merged_route_monthly_holds_exactly_the_files_rows(copied: Settings) -> None:
    with Database(copied) as db:
        merged = db.query("SELECT * FROM route_monthly")
    assert (copied.compact_dir / "route_monthly.parquet").exists()
    key = list(ROUTE_MONTHLY.column_names)
    assert merged.sort(key, nulls_last=True).equals(
        raw_routes(copied).select(merged.columns).sort(key, nulls_last=True)
    )


def test_merged_copy_is_rebuilt_when_the_files_change(copied: Settings) -> None:
    with Database(copied) as db:
        before = db.query("SELECT count(*) FROM route_monthly").item()
    stamp = (copied.compact_dir / "route_monthly.stamp").read_text()
    # drop one resource's route_monthly file, as a re-processed resource would replace it
    from skyledger.storage import Manifest

    manifest = Manifest.load(copied.manifest_path)
    state = next(
        s for s in manifest.resources.values() if any("/route_monthly/" in r for r in s.files)
    )
    rel = next(r for r in state.files if "/route_monthly/" in r)
    (copied.data_dir / rel).unlink()
    del state.files[rel]
    manifest.save(copied.manifest_path)
    with Database(copied) as db:
        after = db.query("SELECT count(*) FROM route_monthly").item()
    assert after < before
    assert (copied.compact_dir / "route_monthly.stamp").read_text() != stamp
    assert after == raw_routes(copied).height


def test_unwritable_merged_copy_falls_back_to_the_files(copied: Settings) -> None:
    copied.compact_dir.parent.mkdir(parents=True, exist_ok=True)
    copied.compact_dir.write_text("not a folder")  # nothing can be written there
    with Database(copied) as db:
        assert db.query("SELECT count(*) FROM route_monthly").item() == raw_routes(copied).height


def test_sandboxed_reader_uses_the_merged_copy(copied: Settings) -> None:
    with Database(copied, sandboxed=True) as db:
        assert db.query("SELECT count(*) FROM route_monthly").item() > 0
    assert (copied.compact_dir / "route_monthly.parquet").exists()
