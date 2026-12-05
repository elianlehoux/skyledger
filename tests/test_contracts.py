"""Contracts other code and users rely on.

The source tests run every registered connector, so a new country passes them only once
it ships fixtures in ``tests/fixtures/<source>/`` and serves them in ``default_pages()``.
The output tests pin the public column names and MCP parameters: renaming one breaks
notebooks and prompts, so it should be a deliberate, visible change here.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import anyio
import polars as pl
import pytest
from mcp import Client

from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.mcp_server import build_server
from skyledger.network import CONNECTION_COLUMNS
from skyledger.query import Database
from skyledger.reference import Reference
from skyledger.schema import TABLES, validate
from skyledger.sources import REGISTRY, Source
from tests.conftest import NOW

SOURCES = list(REGISTRY.values())
SOURCE_IDS = [s.id for s in SOURCES]


@pytest.mark.parametrize("source", SOURCES, ids=SOURCE_IDS)
def test_source_declares_its_metadata(source: type[Source]) -> None:
    assert re.fullmatch(r"[a-z]{2}_[a-z0-9_]+", source.id)
    assert source.id.startswith(source.country.lower() + "_")
    assert REGISTRY[source.country] is source
    assert source.name and source.datasets
    for dataset in source.datasets:
        assert dataset.id.startswith(source.id + "_")
        assert dataset.title and dataset.license and dataset.attribution
        assert dataset.landing_page.startswith("https://")
        assert dataset.tables and set(dataset.tables) <= set(TABLES)


def test_dataset_ids_are_unique() -> None:
    ids = [d.id for s in SOURCES for d in s.datasets]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("source_cls", SOURCES, ids=SOURCE_IDS)
def test_source_output_meets_the_schema(
    source_cls: type[Source], http: HttpClient, reference: Reference, tmp_path: Path
) -> None:
    source = source_cls(http)
    datasets = {d.id: d for d in source.datasets}
    resources = source.discover()
    assert resources, "the fixture web serves nothing for this source"
    assert {r.dataset for r in resources} == set(datasets), "every dataset needs a fixture"
    assert len({r.key for r in resources}) == len(resources)
    for resource in resources:
        assert resource.key.startswith(resource.dataset + "/")
        assert resource.url.startswith("https://")
        got = source.download(resource, tmp_path)
        normalized = source.normalize(resource, source.parse(resource, got.path), reference, NOW)
        assert set(normalized.tables) == set(datasets[resource.dataset].tables), resource.key
        for name, frame in normalized.tables.items():
            frame = validate(frame, TABLES[name])
            assert frame.height > 0, f"{resource.key}: empty {name}"
            assert set(frame["source_country"]) == {source.country}
            assert set(frame["source_dataset"]) == {resource.dataset}
            assert set(frame["ingested_at"]) == {NOW}
            if resource.year is not None:
                assert set(frame["year"]) == {resource.year}, resource.key


@pytest.fixture(scope="module")
def db(built: Settings) -> Any:
    with Database(built) as database:
        yield database


def columns(frame: pl.DataFrame) -> dict[str, str]:
    return {name: str(dtype) for name, dtype in frame.schema.items()}


def test_routes_returns_the_route_monthly_table(db: Database) -> None:
    frame = db.routes()
    assert frame.height > 0
    assert frame.columns == TABLES["route_monthly"].column_names
    expected = TABLES["route_monthly"].polars_schema
    for name, dtype in frame.schema.items():
        assert dtype == expected[name], name


AIRPORT_TRAFFIC = {
    "year": "Int16", "month": "Int8",
    "departures": "Int64", "arrivals": "Int64",
    "passengers_departing": "Int64", "passengers_arriving": "Int64",
    "seats_departing": "Int64",
    "cargo_kg_departing": "Float64", "cargo_kg_arriving": "Float64",
    "source_country": "String",
}  # fmt: skip


@pytest.mark.parametrize(
    ("by", "extra"),
    [
        ("month", {}),
        ("market", {"market": "String"}),
        ("airline", {"airline": "String", "airline_name": "String"}),
        ("route", {"origin": "String", "destination": "String"}),
    ],
)
def test_airport_traffic_columns(db: Database, by: str, extra: dict[str, str]) -> None:
    frame = db.airport_traffic("GRU", by=by)  # type: ignore[arg-type]
    assert frame.height > 0
    assert columns(frame) == {"year": "Int16", "month": "Int8", **extra, **AIRPORT_TRAFFIC}


def test_new_routes_columns(db: Database) -> None:
    frame = db.new_routes(since="2026", country="BR")
    assert columns(frame) == {
        "source_country": "String",
        "airline": "String", "airline_name": "String",
        "origin": "String", "origin_iata": "String",
        "destination": "String", "destination_iata": "String",
        "first_period": "String", "months_operated": "Int64",
        "flights": "Int64", "passengers": "Int64", "distance_km": "Float64",
    }  # fmt: skip


def test_connections_columns(db: Database) -> None:
    frame = db.connections("GRU", min_passengers=1, min_months=1)
    assert frame.height > 0
    assert columns(frame) == {name: str(t) for name, t in CONNECTION_COLUMNS.items()}


MCP_PARAMETERS = {
    "list_sources": [],
    "route_traffic": ["origin", "destination", "both_directions", "airline", "country",
                      "start", "end", "market", "service", "monthly", "limit"],
    "airline_summary": ["airline", "country", "start", "end", "top_routes"],
    "airport_traffic": ["airport", "start", "end", "by", "country", "service", "limit"],
    "new_routes": ["since", "until", "country", "airline", "airport", "service",
                   "by_airline", "limit"],
    "connections": ["airport", "start", "end", "min_passengers", "min_months", "limit"],
    "run_sql": ["sql", "max_rows"],
}  # fmt: skip


def test_mcp_tool_parameters(built: Settings) -> None:
    async def go() -> dict[str, tuple[list[str], list[str]]]:
        async with Client(build_server(built)) as client:
            return {
                t.name: (list(t.input_schema.get("properties", {})),
                         t.input_schema.get("required", []))
                for t in (await client.list_tools()).tools
            }  # fmt: skip

    tools = anyio.run(go)
    assert {name: params for name, (params, _) in tools.items()} == MCP_PARAMETERS
    required = {name: req for name, (_, req) in tools.items() if req}
    assert required == {
        "airline_summary": ["airline"],
        "airport_traffic": ["airport"],
        "new_routes": ["since"],
        "connections": ["airport"],
        "run_sql": ["sql"],
    }
