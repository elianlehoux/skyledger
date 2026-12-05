from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any

import anyio
import polars as pl
import pytest
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer

from skyledger.config import Settings
from skyledger.mcp_server import build_server
from skyledger.pipeline import coverage
from skyledger.query import Database

TOOLS = {"list_sources", "route_traffic", "airline_summary", "airport_traffic",
         "new_routes", "connections", "run_sql"}  # fmt: skip


def call(server: MCPServer, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    async def go() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, args or {})

    result = anyio.run(go)
    if result.is_error:
        raise RuntimeError(result.content[0].text)
    assert result.structured_content is not None
    body: dict[str, Any] = result.structured_content
    return body


@pytest.fixture(scope="module")
def server(built: Settings) -> MCPServer:
    return build_server(built, sql_timeout=0.5, sql_max_rows=50)


@pytest.fixture(scope="module")
def db(built: Settings) -> Any:
    with Database(built) as database:
        yield database


def assert_envelope(body: dict[str, Any]) -> None:
    assert {"data", "rows", "truncated", "period", "sources", "notes"} <= set(body)
    for source in body["sources"]:
        assert source["license"] and source["attribution"] and source["url"].startswith("https")


def test_tools_are_listed_read_only(server: MCPServer) -> None:
    async def go() -> list[Any]:
        async with Client(server) as client:
            return (await client.list_tools()).tools

    tools = anyio.run(go)
    assert {t.name for t in tools} == TOOLS
    for tool in tools:
        assert tool.description and tool.annotations and tool.annotations.read_only_hint
    run_sql = next(t for t in tools if t.name == "run_sql")
    assert "route_monthly(year, month" in (run_sql.description or "")


def test_list_sources(server: MCPServer, built: Settings) -> None:
    body = call(server, "list_sources")
    loaded = {s["dataset"]: s["loaded"] for s in body["sources"] if "country" in s}
    for row in coverage(built).iter_rows(named=True):
        assert loaded[row["dataset"]] == {"from": row["first_period"], "to": row["last_period"]}
    assert body["tables"]["route_monthly"]["rows"] > 0
    assert "passengers" in body["tables"]["route_monthly"]["columns"]
    assert body["notes"] == []


def test_route_traffic_totals(server: MCPServer, db: Database) -> None:
    body = call(server, "route_traffic", {"origin": "AEP", "country": "AR", "limit": 1000})
    assert_envelope(body)
    raw = db.routes(origin="AEP", country="AR")
    assert sum(r["flights"] for r in body["data"]) == raw["flights"].sum()
    assert sum(r["passengers"] for r in body["data"]) == raw["passengers"].sum()
    assert all(r["seats"] is None for r in body["data"])  # Argentina publishes no seats
    assert [s["dataset"] for s in body["sources"]] == ["ar_anac_movements"]
    keys = (raw["year"].cast(pl.Int32) * 100 + raw["month"]).to_list()
    first, last = min(keys), max(keys)
    assert body["period"] == {
        "from": f"{first // 100}-{first % 100:02d}",
        "to": f"{last // 100}-{last % 100:02d}",
    }
    pax = [r["passengers"] for r in body["data"]]
    assert pax == sorted(pax, reverse=True)


def test_route_traffic_both_directions_monthly_and_limit(server: MCPServer) -> None:
    one = call(server, "route_traffic", {"origin": "GRU", "destination": "EZE", "country": "BR"})
    both = call(server, "route_traffic", {"origin": "GRU", "destination": "EZE", "country": "BR",
                                          "both_directions": True})  # fmt: skip
    assert {(r["origin"], r["destination"]) for r in both["data"]} == {
        ("SBGR", "SAEZ"), ("SAEZ", "SBGR")
    } and one["rows"] < both["rows"]  # fmt: skip
    monthly = call(server, "route_traffic", {"origin": "GRU", "destination": "EZE",
                                             "country": "BR", "monthly": True})  # fmt: skip
    assert all(r["months"] == 1 for r in monthly["data"])
    cut = call(server, "route_traffic", {"limit": 2})
    assert cut["rows"] == 2 and cut["truncated"] and "showing 2 of" in cut["notes"][0]
    with pytest.raises(RuntimeError, match="needs origin and destination"):
        call(server, "route_traffic", {"origin": "GRU", "both_directions": True})


def test_airline_summary(server: MCPServer, db: Database) -> None:
    body = call(server, "airline_summary", {"airline": "Aerolíneas Argentinas", "top_routes": 3})
    assert_envelope(body)
    assert {a["airline_icao"] for a in body["airlines_matched"]} == {"ARG"}
    raw = db.routes(airline="ARG")
    assert sum(r["passengers"] for r in body["data"]) == raw["passengers"].sum()
    assert sum(r["flights"] or 0 for r in body["monthly"]) == raw["flights"].sum()
    pairs = raw.select("source_country", "origin_source", "destination_source").n_unique()
    assert len(body["top_routes"]) == min(3, pairs)
    assert {r["market"] for r in body["data"]} <= {"domestic", "international"}


def test_airport_traffic(server: MCPServer, db: Database) -> None:
    body = call(server, "airport_traffic", {"airport": "SAEZ"})
    assert_envelope(body)
    assert body["data"] == db.airport_traffic("SAEZ").to_dicts()
    assert {s.get("country") for s in body["sources"]} == {"AR"}
    by_airline = call(server, "airport_traffic", {"airport": "GRU", "by": "airline"})
    assert {"airline", "airline_name"} <= set(by_airline["data"][0])


def test_new_routes(server: MCPServer, db: Database) -> None:
    body = call(server, "new_routes", {"since": "2026", "country": "BR"})
    assert_envelope(body)
    expected = db.new_routes(since="2026", country="BR")
    assert body["rows"] == min(expected.height, 100) > 0
    assert body["data"][0]["first_period"] >= "2026-01"
    assert "'new' means no traffic between" in body["notes"][0]


def test_connections(server: MCPServer, db: Database) -> None:
    loose = {"min_passengers": 1, "min_months": 1}
    body = call(server, "connections", {"airport": "GRU", **loose})
    assert_envelope(body)
    expected = db.connections("GRU", **loose)
    assert body["rows"] == min(expected["destination"].n_unique(), 50) > 0
    first = body["data"][0]
    assert first["destination"] == expected["destination"][0]
    assert first["hubs"] == len(expected.filter(destination=first["destination"]))
    assert {"hub", "first_leg_passengers", "second_leg_passengers"} <= set(first["via"][0])
    assert body["period"] is not None
    assert "not timetables" in body["notes"][0]


def test_run_sql(server: MCPServer) -> None:
    body = call(server, "run_sql", {"sql": "SELECT count(*) AS n FROM movements"})
    assert body["data"][0]["n"] > 0
    assert [s["dataset"] for s in body["sources"]] == ["ar_anac_movements"]
    ref = call(server, "run_sql", {"sql": "SELECT icao, name FROM airports LIMIT 1"})
    assert {s["dataset"] for s in ref["sources"]} == {"ref_ourairports", "ref_ar_aerodromos"}
    capped = call(server, "run_sql", {"sql": "SELECT * FROM range(500)", "max_rows": 900})
    assert capped["rows"] == 50 and capped["truncated"]  # server cap wins


@pytest.mark.parametrize(
    ("sql", "message"),
    [
        ("COPY (SELECT 1) TO 'x.csv'", "only SELECT"),
        ("SELECT 1; DROP VIEW flights", "exactly one statement"),
        ("SELECT * FROM read_csv('/etc/hosts')", "Permission"),
        ("SELECT count(*) FROM range(100000000) a, range(100000000) b WHERE a.range + b.range = 7",
         "cancelled after 0.5 s"),
    ],
)  # fmt: skip
def test_run_sql_refuses(server: MCPServer, sql: str, message: str) -> None:
    with pytest.raises(RuntimeError, match=message):
        call(server, "run_sql", {"sql": sql})
    assert call(server, "run_sql", {"sql": "SELECT 1 AS ok"})["data"] == [{"ok": 1}]


def test_errors_reach_the_assistant(server: MCPServer) -> None:
    with pytest.raises(RuntimeError, match=r"did you mean \['Aerolíneas Argentinas'"):
        call(server, "airline_summary", {"airline": "Aerolinas Argentina"})
    with pytest.raises(RuntimeError, match="ICAO"):
        call(server, "airport_traffic", {"airport": "Aeroparque"})
    with pytest.raises(RuntimeError, match="period must look like"):
        call(server, "route_traffic", {"start": "June"})


def test_empty_folder_then_data_arrives(built: Settings, tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    server = build_server(settings)
    empty = call(server, "route_traffic")
    assert empty["data"] == [] and empty["period"] is None
    assert "no data is loaded yet" in empty["notes"][-1]
    shutil.copytree(built.data_dir, settings.data_dir)  # as `skyledger update` would
    assert call(server, "route_traffic", {"limit": 1})["rows"] == 1


def test_stdio_entry_point(built: Settings) -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "skyledger.cli", "mcp", "--timeout", "5"],
        env={**os.environ, "SKYLEDGER_DATA_DIR": str(built.data_dir)},
    )

    async def go() -> tuple[set[str], dict[str, Any] | None]:
        async with Client(params) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool("run_sql", {"sql": "SELECT 41 + 1 AS answer"})
            return tools, result.structured_content

    tools, body = anyio.run(go)
    assert tools == TOOLS
    assert body is not None and body["data"] == [{"answer": 42}]
