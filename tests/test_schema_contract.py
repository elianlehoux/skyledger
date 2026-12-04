from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from skyledger import schema
from skyledger.schema import (
    ROUTE_MONTHLY,
    TABLES,
    Column,
    SchemaContractError,
    Table,
    render_markdown,
    validate,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def route_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "year": 2026,
        "month": 10,
        "source_country": "BR",
        "source_dataset": "br_anac_stats",
        "airline_source": "JES",
        "airline_icao": "JES",
        "airline_iata": "WJ",
        "airline_name": "JetSMART Argentina",
        "origin_source": "SBGR",
        "origin_icao": "SBGR",
        "origin_iata": "GRU",
        "destination_source": "SAEZ",
        "destination_icao": "SAEZ",
        "destination_iata": "EZE",
        "market": "international",
        "service": "scheduled",
        "service_raw": "REGULAR",
        "flights": 30,
        "seats": 5580,
        "passengers": 5012,
        "passengers_paid": 4990,
        "cargo_kg": 1200.5,
        "mail_kg": 0.0,
        "distance_km": 1694.3,
        "distance_flown_km": 50829.0,
        "is_provisional": False,
        "ingested_at": NOW,
    }
    row.update(overrides)
    return row


def route_frame(*rows: dict[str, Any]) -> pl.DataFrame:
    return pl.DataFrame(list(rows), schema=ROUTE_MONTHLY.polars_schema)


def assert_violation(df: pl.DataFrame, fragment: str) -> None:
    with pytest.raises(SchemaContractError) as info:
        validate(df, ROUTE_MONTHLY)
    assert any(fragment in p for p in info.value.problems), info.value.problems


def test_valid_frame_passes_and_keeps_canonical_order() -> None:
    df = route_frame(route_row())
    shuffled = df.select(list(reversed(df.columns)))
    assert validate(shuffled, "route_monthly").columns == ROUTE_MONTHLY.column_names


def test_nulls_allowed_where_source_has_no_data() -> None:
    row = route_row(
        source_country="AR",
        airline_icao=None,
        airline_iata=None,
        airline_name=None,
        seats=None,
        cargo_kg=None,
        mail_kg=None,
        distance_flown_km=None,
        passengers_paid=None,
    )
    validate(route_frame(row), ROUTE_MONTHLY)


@pytest.mark.parametrize("table", list(TABLES.values()), ids=list(TABLES))
def test_every_table_accepts_its_empty_frame(table: Table) -> None:
    assert validate(table.empty(), table).is_empty()


def test_missing_and_renamed_columns_are_reported() -> None:
    df = route_frame(route_row()).rename({"passengers": "pax"})
    with pytest.raises(SchemaContractError) as info:
        validate(df, ROUTE_MONTHLY)
    message = str(info.value)
    assert "missing columns: ['passengers']" in message
    assert "unexpected columns: ['pax']" in message


def test_wrong_dtype_is_reported() -> None:
    df = route_frame(route_row()).with_columns(pl.col("flights").cast(pl.String))
    assert_violation(df, "flights: dtype String, expected Int64")


def test_naive_timestamp_is_rejected() -> None:
    df = route_frame(route_row()).with_columns(pl.col("ingested_at").dt.replace_time_zone(None))
    assert_violation(df, "ingested_at: dtype")


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"passengers": -1}, "passengers: 1 value(s) below 0"),
        ({"cargo_kg": -0.5}, "cargo_kg: 1 value(s) below 0"),
        ({"month": 13}, "month: 1 value(s) above 12"),
        ({"market": "cabotage"}, "market: values outside"),
        ({"service": "REGULAR"}, "service: values outside"),
        ({"origin_icao": "GRU"}, "origin_icao: values not matching"),
        ({"origin_icao": "2278"}, "origin_icao: values not matching"),
        ({"destination_iata": "saez"}, "destination_iata: values not matching"),
        ({"airline_icao": "JE"}, "airline_icao: values not matching"),
        ({"source_country": "BRA"}, "source_country: values not matching"),
        ({"airline_source": None}, "airline_source: 1 null value(s)"),
        ({"service_raw": None}, "service_raw: 1 null value(s)"),
    ],
)
def test_value_rules(overrides: dict[str, Any], fragment: str) -> None:
    assert_violation(route_frame(route_row(**overrides)), fragment)


def test_duplicate_primary_key_is_rejected() -> None:
    df = route_frame(route_row(), route_row(passengers=1))
    assert_violation(df, "primary key")


def test_same_route_with_different_service_label_is_not_a_duplicate() -> None:
    df = route_frame(
        route_row(),
        route_row(service="non_scheduled", service_raw="NÃO REGULAR"),
    )
    validate(df, ROUTE_MONTHLY)


def test_all_problems_are_reported_at_once() -> None:
    df = route_frame(route_row(passengers=-3, market="x", origin_icao="bad"))
    with pytest.raises(SchemaContractError) as info:
        validate(df, ROUTE_MONTHLY)
    assert len(info.value.problems) == 3


def test_table_rejects_nullable_primary_key() -> None:
    with pytest.raises(ValueError, match="must be non-null"):
        Table("t", "d", (Column("k", pl.String(), "key"),), primary_key=("k",))


def test_table_rejects_unknown_key_column() -> None:
    with pytest.raises(ValueError, match="is not a column"):
        Table("t", "d", (Column("k", pl.String(), "key", nullable=False),), primary_key=("x",))


def test_column_dtype_must_be_a_polars_type() -> None:
    with pytest.raises(ValueError):
        Column("k", "string", "key")  # type: ignore[arg-type]


def test_partitioned_tables_partition_by_country_year_month() -> None:
    for name in ("route_monthly", "flights", "movements"):
        assert TABLES[name].partition_by == ("source_country", "year", "month")


def test_all_timestamps_are_utc() -> None:
    for table in TABLES.values():
        for col in table.columns:
            if isinstance(col.dtype, pl.Datetime):
                assert col.dtype == schema.UTC_DATETIME, f"{table.name}.{col.name}"


def test_measures_document_their_unit() -> None:
    for table in TABLES.values():
        for col in table.columns:
            if col.dtype in (pl.Int64(), pl.Float64()):
                assert col.unit, f"{table.name}.{col.name} has no unit"


def test_docs_schema_md_is_in_sync() -> None:
    docs = Path(__file__).resolve().parents[1] / "docs" / "schema.md"
    assert docs.read_text(encoding="utf-8") == render_markdown(), (
        "docs/schema.md is stale: run `uv run python -m skyledger.schema > docs/schema.md`"
    )
