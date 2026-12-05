"""MCP server: the local skyledger tables as tools for an AI assistant.

Run it with ``skyledger mcp`` (stdio). Every tool answers with the same envelope::

    {"data": [...], "rows": n, "truncated": bool,
     "period": {"from": "2026-01", "to": "2026-06"},   # months behind the answer
     "sources": [{"dataset", "publisher", "license", "attribution", "url", "loaded"}],
     "notes": [...]}

Tools only read. ``run_sql`` goes through a sandboxed DuckDB connection (one SELECT, data
folder only, locked configuration) with a row cap and a time limit.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable, Sequence
from typing import Annotated, Any

import polars as pl
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from skyledger import __version__, network
from skyledger.config import Settings
from skyledger.pipeline import coverage
from skyledger.query import YM, Database, QueryError, TrafficBy, period_key
from skyledger.reference.build import AR_AERODROMES_URL, OURAIRPORTS_URL
from skyledger.schema import TABLES, Market, Service
from skyledger.sources import REGISTRY
from skyledger.storage import Manifest

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
DEFAULT_SQL_ROWS = 200
DEFAULT_TIMEOUT = 10.0

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)
MEASURES = ("flights", "seats", "passengers", "passengers_paid", "cargo_kg", "mail_kg")

REFERENCE_SOURCES: list[dict[str, Any]] = [
    {"dataset": "ref_ourairports", "publisher": "OurAirports", "license": "Public domain",
     "attribution": "Airport codes and names: OurAirports (public domain).",
     "url": OURAIRPORTS_URL},
    {"dataset": "ref_ar_aerodromos", "publisher": "ANAC Argentina / Ministerio de Transporte",
     "license": "Other (Open)",
     "attribution": "Aeródromos y helipuertos de Argentina (ANAC), datos.transporte.gob.ar.",
     "url": AR_AERODROMES_URL},
]  # fmt: skip

INSTRUCTIONS = """\
Official open civil-aviation statistics for Brazil (ANAC), Argentina (ANAC), Chile (JAC),
Colombia (Aerocivil), the United States (BTS T-100: every flight touching the US) and Europe
(Eurostat: EU members, EFTA, candidate countries and the UK until 2019, source_country
'EU'), unified into one schema and stored locally. Start with
list_sources to see which months are loaded.

- Airlines can be given by name ("Aerolíneas Argentinas", "latam"), ICAO (ARG), IATA (AR)
  or the code the source publishes. Airports by ICAO (SAEZ) or IATA (EZE).
- Periods are "YYYY" or "YYYY-MM"; a bare year means its first month as a start and its
  last month as an end.
- A null value means the source does not publish that figure; 0 means it was published as
  zero. Never present a null as zero. Argentina publishes no seats or cargo; Chile no
  flights, seats or service type; Colombia only paying passengers (use passengers_paid)
  and no cargo; Eurostat no airlines, cargo or service type, only main airports (over
  150,000 passengers a year), and its months arrive about a year late. The US publishes no
  paying passengers.
- A flight between two covered countries appears in both countries' data; results carry
  source_country so they are not added together by mistake.
- Every answer lists its sources (with license and attribution) and the months it covers;
  cite them when presenting figures.
"""

Country = Annotated[
    str | None,
    Field(
        description="Source country: 'BR', 'AR', 'CL', 'CO', 'US' or 'EU' (Eurostat). "
        "Omit for every loaded country."
    ),
]
Start = Annotated[str | None, Field(description="First month, 'YYYY' or 'YYYY-MM'.")]
End = Annotated[str | None, Field(description="Last month, 'YYYY' or 'YYYY-MM'.")]
Airline = Annotated[
    str | None,
    Field(description="Airline name (accents and case ignored), ICAO, IATA or source code."),
]
Limit = Annotated[int, Field(ge=1, le=MAX_LIMIT, description="Maximum rows to return.")]
ServiceArg = Annotated[
    str | None,
    Field(description=f"Kind of service: one of {[s.value for s in Service]}."),
]
MarketArg = Annotated[
    str | None,
    Field(description=f"Market: one of {[m.value for m in Market]}."),
]


def _label(key: int) -> str:
    return f"{key // 100:04d}-{key % 100:02d}"


def _period_of(frame: pl.DataFrame) -> dict[str, str] | None:
    """First and last month present in a frame with year/month columns."""
    if frame.is_empty() or not {"year", "month"} <= set(frame.columns):
        return None
    keys = frame.select(pl.col("year").cast(pl.Int32) * 100 + pl.col("month").cast(pl.Int32))
    series = keys.to_series()
    return {"from": _label(int(series.min())), "to": _label(int(series.max()))}  # type: ignore[arg-type]


def _records(frame: pl.DataFrame) -> list[dict[str, Any]]:
    """JSON-safe rows (datetimes as ISO strings, decimals as numbers)."""
    rows: list[dict[str, Any]] = json.loads(frame.write_json())
    return rows


def _countries_in(frame: pl.DataFrame) -> set[str]:
    if "source_country" not in frame.columns or frame.is_empty():
        return set()
    values = frame["source_country"].drop_nulls().unique().to_list()
    return {c for value in values for c in str(value).split(",")}


def _known_sum(column: str) -> pl.Expr:
    """Sum that stays null when the source published no value at all."""
    col = pl.col(column)
    return pl.when(col.is_not_null().any()).then(col.sum()).otherwise(None).alias(column)


def build_server(
    settings: Settings | None = None,
    *,
    sql_timeout: float = DEFAULT_TIMEOUT,
    sql_max_rows: int = MAX_LIMIT,
) -> MCPServer:
    """Create the MCP server over the data folder in ``settings``."""
    settings = settings or Settings.load()
    lock = threading.Lock()  # one DuckDB connection, tools run in worker threads
    state: dict[str, Any] = {"stamp": None}
    db = Database(settings)
    sandbox = Database(settings, sandboxed=True)

    def fresh() -> None:
        """Reopen the views when `skyledger update` changed the data meanwhile."""
        path = settings.manifest_path
        stamp = path.stat().st_mtime_ns if path.exists() else None
        if stamp != state["stamp"]:
            db.refresh()
            sandbox.refresh()
            state["stamp"] = stamp

    def run(fn: Any, *args: Any, **kwargs: Any) -> Any:
        with lock:
            fresh()
            try:
                return fn(*args, **kwargs)
            except (ValueError, LookupError) as exc:  # QueryError is a ValueError
                raise ToolError(str(exc)) from exc

    def sources(
        tables: Iterable[str], countries: Iterable[str] | None = None
    ) -> list[dict[str, Any]]:
        used, wanted = set(tables), set(countries) if countries is not None else None
        loaded = {row["dataset"]: row for row in coverage(settings).iter_rows(named=True)}
        found: list[dict[str, Any]] = []
        for cls in REGISTRY.values():
            if wanted is not None and cls.country not in wanted:
                continue
            for ds in cls.datasets:
                if not used & set(ds.tables):
                    continue
                row = loaded.get(ds.id)
                found.append({
                    "dataset": ds.id, "country": cls.country, "publisher": cls.name,
                    "title": ds.title, "license": ds.license, "attribution": ds.attribution,
                    "url": ds.landing_page,
                    "loaded": {"from": row["first_period"], "to": row["last_period"]}
                    if row else None,
                })  # fmt: skip
        if used & {"airports", "airlines", "code_aliases"}:
            found.extend(REFERENCE_SOURCES)
        return found

    def envelope(
        frame: pl.DataFrame,
        *,
        limit: int,
        period: dict[str, str] | None,
        tables: Iterable[str],
        countries: Iterable[str] | None,
        notes: Sequence[str] = (),
        **extra: Any,
    ) -> dict[str, Any]:
        truncated = frame.height > limit
        notes = list(notes)
        if truncated:
            notes.append(f"showing {limit} of {frame.height} rows; narrow filters or raise limit")
        if frame.is_empty() and not Manifest.load(settings.manifest_path).resources:
            notes.append("no data is loaded yet: run `skyledger update` (or update --prebuilt)")
        return {
            **extra,
            "data": _records(frame.head(limit)),
            "rows": min(frame.height, limit),
            "truncated": truncated,
            "period": period,
            "sources": sources(tables, countries),
            "notes": notes,
        }

    server = MCPServer(
        "skyledger",
        title="skyledger — Latin American aviation open data",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/elianlehoux/skyledger",
    )

    @server.tool(annotations=READ_ONLY)
    def list_sources() -> dict[str, Any]:
        """List the data sources with their license, attribution, link and the months
        loaded locally, plus the tables and columns available to run_sql."""

        def body() -> dict[str, Any]:
            manifest = Manifest.load(settings.manifest_path)
            counts = {
                t: int(db.query(f"SELECT count(*) FROM {t}").item())
                for t in ("route_monthly", "flights", "movements", "airports", "airlines")
            }
            notes = [] if manifest.resources else [
                "no data is loaded yet: run `skyledger update` (or update --prebuilt)"
            ]  # fmt: skip
            return {
                "sources": sources(TABLES),
                "tables": {name: {"rows": counts.get(name), "columns": list(t.column_names)}
                           for name, t in TABLES.items()},
                "data_updated_at": manifest.updated_at.isoformat() if manifest.updated_at else None,
                "prebuilt_release": manifest.release,
                "notes": notes,
            }  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    @server.tool(annotations=READ_ONLY)
    def route_traffic(
        origin: Annotated[str | None, Field(description="Origin airport, ICAO or IATA.")] = None,
        destination: Annotated[
            str | None, Field(description="Destination airport, ICAO or IATA.")
        ] = None,
        both_directions: Annotated[
            bool, Field(description="With origin and destination: also count the way back.")
        ] = False,
        airline: Airline = None,
        country: Country = None,
        start: Start = None,
        end: End = None,
        market: MarketArg = None,
        service: ServiceArg = None,
        monthly: Annotated[bool, Field(description="One row per month instead of totals.")] = False,
        limit: Limit = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Flights, seats, passengers and cargo per route (airline + airport pair), summed
        over the period or month by month, busiest first."""

        def body() -> dict[str, Any]:
            filters: dict[str, Any] = {
                "country": country, "start": start, "end": end,
                "airline": airline, "market": market, "service": service,
            }  # fmt: skip
            frame = db.routes(origin=origin, destination=destination, **filters)
            if both_directions:
                if origin is None or destination is None:
                    raise ValueError("both_directions needs origin and destination")
                back = db.routes(origin=destination, destination=origin, **filters)
                frame = pl.concat([frame, back])
            keys = ["source_country", "airline", "origin", "destination", "market"]
            if monthly:
                keys = ["year", "month", *keys]
            grouped = (
                frame.with_columns(
                    pl.coalesce("airline_icao", "airline_source").alias("airline"),
                    pl.coalesce("origin_icao", "origin_source").alias("origin"),
                    pl.coalesce("destination_icao", "destination_source").alias("destination"),
                )
                .group_by(keys)
                .agg(
                    pl.col("airline_name").first(),
                    pl.col("origin_iata").first(),
                    pl.col("destination_iata").first(),
                    *(_known_sum(m) for m in MEASURES),
                    pl.col("distance_km").first(),
                    pl.struct("year", "month").n_unique().alias("months"),
                )
                .sort(
                    [*(["year", "month"] if monthly else []), "passengers", "flights", *keys],
                    descending=[*([False, False] if monthly else []), True, True,
                                *([False] * len(keys))],
                    nulls_last=True,
                )
            )  # fmt: skip
            return envelope(
                grouped, limit=limit, period=_period_of(frame), tables=["route_monthly"],
                countries=_countries_in(frame) or ([country.upper()] if country else None),
            )  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    @server.tool(annotations=READ_ONLY)
    def airline_summary(
        airline: Annotated[
            str, Field(description="Airline name (accents/case ignored), ICAO, IATA or code.")
        ],
        country: Country = None,
        start: Start = None,
        end: End = None,
        top_routes: Annotated[int, Field(ge=0, le=100, description="Busiest routes to list.")] = 10,
    ) -> dict[str, Any]:
        """Totals for an airline (or every airline whose name matches): flights, seats,
        passengers and cargo per source country and market, month by month, and its busiest
        routes. Lists which airlines the name matched."""

        def body() -> dict[str, Any]:
            matched = db.match_airlines(airline)
            frame = db.routes(airline=airline, country=country, start=start, end=end)
            sums = [*(_known_sum(m) for m in MEASURES)]
            by_market = (
                frame.group_by("source_country", "market")
                .agg(*sums, pl.struct("origin_source", "destination_source").n_unique()
                     .alias("routes"))
                .sort("source_country", "market")
            )  # fmt: skip
            monthly = (
                frame.group_by("source_country", "year", "month")
                .agg(*sums)
                .sort("source_country", "year", "month")
            )
            routes = (
                frame.with_columns(
                    pl.coalesce("origin_icao", "origin_source").alias("origin"),
                    pl.coalesce("destination_icao", "destination_source").alias("destination"),
                )
                .group_by("source_country", "origin", "destination")
                .agg(_known_sum("flights"), _known_sum("passengers"))
                .sort("passengers", "flights", descending=True, nulls_last=True)
                .head(top_routes)
            )
            airlines = matched.select(
                "source_country", "airline_source", "airline_icao", "airline_iata", "airline_name"
            ).sort("source_country", "airline_source")
            return envelope(
                by_market, limit=MAX_LIMIT, period=_period_of(frame),
                tables=["route_monthly"], countries=_countries_in(frame) or None,
                airlines_matched=_records(airlines),
                monthly=_records(monthly), top_routes=_records(routes),
            )  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    @server.tool(annotations=READ_ONLY)
    def airport_traffic(
        airport: Annotated[str, Field(description="Airport ICAO (SAEZ) or IATA (EZE) code.")],
        start: Start = None,
        end: End = None,
        by: Annotated[
            TrafficBy, Field(description="Break each month down by market, airline or route.")
        ] = "month",
        country: Annotated[
            str | None,
            Field(
                description="Source country to read. Default: the airport's own country "
                "when it is covered, 'EU' for European airports (avoids counting BR-AR "
                "flights twice)."
            ),
        ] = None,
        service: ServiceArg = None,
        limit: Limit = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Monthly departures, arrivals, passengers, seats and cargo at one airport."""

        def body() -> dict[str, Any]:
            frame = db.airport_traffic(
                airport, start=start, end=end, by=by, country=country, service=service
            )
            if by != "month":
                frame = frame.sort("year", "month", "departures", descending=[False, False, True])
            return envelope(
                frame, limit=limit, period=_period_of(frame), tables=["route_monthly"],
                countries=_countries_in(frame) or None,
            )  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    @server.tool(annotations=READ_ONLY)
    def new_routes(
        since: Annotated[str, Field(description="First month counted as new, 'YYYY-MM'.")],
        until: End = None,
        country: Country = None,
        airline: Airline = None,
        airport: Annotated[
            str | None, Field(description="Only routes touching this airport (ICAO or IATA).")
        ] = None,
        service: ServiceArg = Service.SCHEDULED.value,
        by_airline: Annotated[
            bool,
            Field(description="True: new for that airline. False: an airport pair nobody flew."),
        ] = True,
        limit: Limit = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Routes with traffic from `since` on and none before, in the history loaded
        locally. Countries without data before `since` are left out."""

        def body() -> dict[str, Any]:
            frame = db.new_routes(
                since, until=until, country=country, airline=airline, airport=airport,
                service=service, by_airline=by_airline,
            )  # fmt: skip
            countries = _countries_in(frame)
            span = db.query(
                f"SELECT source_country, min({YM}) AS a, max({YM}) AS b FROM route_monthly "
                "GROUP BY 1"
            )
            if countries:
                span = span.filter(pl.col("source_country").is_in(sorted(countries)))
            period = None if span.is_empty() else {
                "from": _label(int(span["a"].min())), "to": _label(int(span["b"].max())),  # type: ignore[arg-type]
            }  # fmt: skip
            notes = [
                f"'new' means no traffic between {period['from']} and the month before "
                f"{_label(period_key(since))} in the loaded data"
            ] if period else []  # fmt: skip
            return envelope(
                frame, limit=limit, period=period, tables=["route_monthly"],
                countries=countries or None, notes=notes,
            )  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    @server.tool(annotations=READ_ONLY)
    def connections(
        airport: Annotated[str, Field(description="Departure airport, ICAO (SAEZ) or IATA (EZE).")],
        start: Start = None,
        end: End = None,
        min_passengers: Annotated[
            int, Field(ge=1, description="Passengers a leg needs over the period.")
        ] = network.MIN_PASSENGERS,
        min_months: Annotated[
            int, Field(ge=1, description="Months with passengers a leg needs.")
        ] = network.MIN_MONTHS,
        limit: Limit = 50,
    ) -> dict[str, Any]:
        """Places one stop away from an airport: destinations reached by changing planes
        once, most travelled first, each with its busiest hubs (up to 5) and the passengers
        on both legs. Places with a direct flight are left out. Without start/end each
        source's latest 12 months are read."""

        def body() -> dict[str, Any]:
            pairs = db.connections(
                airport, start=start, end=end, min_passengers=min_passengers,
                min_months=min_months,
            )  # fmt: skip
            leg = ["hub", "hub_iata", "hub_city", "hub_country", "hub_complete",
                   "first_leg_passengers", "first_leg_source", "second_leg_passengers",
                   "second_leg_source"]  # fmt: skip
            frame = pairs.group_by("destination", maintain_order=True).agg(
                pl.first("destination_iata", "destination_name", "destination_city",
                         "destination_country", "hubs"),
                pl.struct(leg).head(5).alias("via"),
            )  # fmt: skip
            period = None if pairs.is_empty() else {
                "from": str(pairs["period_from"].min()), "to": str(pairs["period_to"].max()),
            }  # fmt: skip
            countries = set(pairs["first_leg_source"]) | set(pairs["second_leg_source"])
            notes = [
                "monthly statistics, not timetables: both legs were flown in the period, "
                "which does not mean the flights connect on a given day",
                "a hub with hub_complete false is outside the covered countries: only its "
                "legs to and from covered countries are known",
                f"a leg counts with at least {min_passengers} passengers and {min_months} "
                "months with traffic; charter, state and training flights are left out; "
                f"paths through a hub at most {network.MAX_DETOUR:g} times the straight "
                "distance",
            ]
            return envelope(
                frame, limit=limit, period=period, tables=["route_monthly", "airports"],
                countries=countries or None, notes=notes,
            )  # fmt: skip

        result: dict[str, Any] = run(body)
        return result

    table_help = "; ".join(f"{n}({', '.join(t.column_names)})" for n, t in TABLES.items())

    @server.tool(annotations=READ_ONLY, description=(
        "Run one read-only SELECT (DuckDB SQL) over the local tables. "
        f"At most {sql_max_rows} rows and {sql_timeout:g} s. Tables: {table_help}. "
        "year/month are integers; route_monthly holds monthly totals per airline and airport "
        "pair; flights are Brazil's scheduled flights (VRA); movements are Argentina's "
        "landings and take-offs. Null means not published by the source."
    ))  # fmt: skip
    def run_sql(
        sql: Annotated[str, Field(description="A single SELECT statement.")],
        max_rows: Annotated[int, Field(ge=1, description="Row cap for this query.")] = (
            DEFAULT_SQL_ROWS
        ),
    ) -> dict[str, Any]:
        def body() -> dict[str, Any]:
            cap = min(max_rows, sql_max_rows)
            try:
                result = sandbox.query_limited(sql, max_rows=cap, timeout=sql_timeout)
            except QueryError as exc:
                raise ToolError(f"query failed: {exc}") from exc
            used = [t for t in TABLES if re.search(rf"\b{t}\b", sql, re.IGNORECASE)]
            spans = [s["loaded"] for s in sources(used) if s.get("loaded")]
            period = {
                "from": min(s["from"] for s in spans), "to": max(s["to"] for s in spans)
            } if spans else None  # fmt: skip
            notes = ["period is the span of the loaded tables used; the query may cover less"]
            if result.truncated:
                notes.append(f"result cut at {cap} rows; aggregate or add LIMIT")
            return {
                "data": _records(result.frame),
                "rows": result.frame.height,
                "truncated": result.truncated,
                "period": period,
                "sources": sources(used),
                "notes": notes,
            }

        out: dict[str, Any] = run(body)
        return out

    return server
