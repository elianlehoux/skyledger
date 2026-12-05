"""Query layer: DuckDB views over the local Parquet tables, plus the ready-made queries
behind the public API (:func:`skyledger.routes`, :func:`skyledger.airport_traffic`, …).

Filters are forgiving about how things are named:

* airline: an ICAO (``ARG``), IATA (``AR``) or published code (``1ED``) matches exactly;
  anything else matches airline names, ignoring accents and case (``"latam"`` returns every
  LATAM airline). Nothing matching is an error, with suggestions.
* airport: a 4-character ICAO (``SAEZ``) or 3-character IATA (``EZE``) code.
* periods: ``"2026"``, ``"2026-06"``, a :class:`datetime.date`, or an ``int`` year.

``sandboxed=True`` is for untrusted SQL (the MCP server): DuckDB may only read the data
folder, configuration is locked, and :meth:`Database.query` accepts one ``SELECT`` only.
"""

from __future__ import annotations

import contextlib
import difflib
import hashlib
import logging
import os
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

import duckdb
import polars as pl

from skyledger import network
from skyledger.config import Settings
from skyledger.reference import Reference, fold_expr
from skyledger.schema import AIRPORT_IATA, AIRPORT_ICAO, TABLES, Market, Service
from skyledger.sources import REGISTRY, source_for_country
from skyledger.sources.base import fold
from skyledger.storage import Manifest

DATA_TABLES = ("route_monthly", "flights", "movements")
#: Tables stored as thousands of small files (one per resource and partition): queries
#: read a merged copy instead, about a hundred times faster.
COMPACT_TABLES = ("route_monthly",)
log = logging.getLogger("skyledger")
AIRLINE_COLUMNS = ("source_country", "airline_source", "airline_icao", "airline_iata")

Period = str | int | date
TrafficBy = Literal["month", "market", "airline", "route"]
YM = "(year::INTEGER * 100 + month)"  # yyyymm; year is Int16 in storage


class QueryError(ValueError):
    """The SQL was rejected, failed or ran out of time."""


@dataclass(frozen=True, slots=True)
class QueryResult:
    frame: pl.DataFrame
    truncated: bool


def period_key(value: Period, *, end: bool = False) -> int:
    """``"2026-06"`` -> 202606; a bare year is its first (or, with ``end``, last) month."""
    if isinstance(value, date):
        return value.year * 100 + value.month
    text = str(value).strip()
    match = re.fullmatch(r"(\d{4})(?:-(\d{1,2}))?", text)
    if not match or not 1 <= int(match.group(2) or 1) <= 12:
        raise ValueError(f"period must look like '2026' or '2026-06', got {value!r}")
    month = int(match.group(2)) if match.group(2) else (12 if end else 1)
    return int(match.group(1)) * 100 + month


def _period_label(key: int) -> str:
    return f"{key // 100:04d}-{key % 100:02d}"


class _Where:
    """Accumulates SQL conditions with ``?`` parameters."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.params: list[Any] = []

    def add(self, sql: str, *params: Any) -> None:
        self.parts.append(sql)
        self.params.extend(params)

    @property
    def sql(self) -> str:
        return " AND ".join(self.parts) if self.parts else "TRUE"


class Database:
    """Read access to the tables under ``settings.data_dir``."""

    def __init__(self, settings: Settings | None = None, *, sandboxed: bool = False) -> None:
        self.settings = settings or Settings.load()
        self.sandboxed = sandboxed
        self._con: duckdb.DuckDBPyConnection | None = None
        self._airlines: pl.DataFrame | None = None

    # -- connection --------------------------------------------------------

    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            self._con = self._connect()
        return self._con

    def refresh(self) -> None:
        """Pick up tables written since the connection was opened."""
        if self._con is not None:
            self._con.close()
        self._con = None
        self._airlines = None

    def close(self) -> None:
        self.refresh()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect()
        con.execute("SET TimeZone = 'UTC'")  # timestamps stay UTC, whatever the machine's zone
        tables_dir = self.settings.tables_dir.resolve()
        reference_dir = self.settings.reference_dir.resolve()
        compact_dir = self.settings.compact_dir.resolve()
        manifest = Manifest.load(self.settings.manifest_path)
        for name in DATA_TABLES:
            folder = tables_dir / name
            if any(folder.rglob("*.parquet")):
                glob = (folder / "**" / "*.parquet").as_posix().replace("'", "''")
                source = f"read_parquet('{glob}', hive_partitioning = false, union_by_name = true)"
                if name in COMPACT_TABLES:
                    merged = _compacted(con, name, source, manifest, compact_dir)
                    if merged is not None:
                        source = (
                            f"read_parquet('{merged.as_posix().replace(chr(39), chr(39) * 2)}')"
                        )
                con.execute(f"CREATE VIEW {name} AS SELECT * FROM {source}")
            else:
                con.execute(_empty_view(name))
        for name in Reference.FILES:
            path = reference_dir / f"{name}.parquet"
            if path.exists():
                quoted = path.as_posix().replace("'", "''")
                con.execute(f"CREATE VIEW {name} AS SELECT * FROM read_parquet('{quoted}')")
            else:
                con.execute(_empty_view(name))
        if self.sandboxed:
            allowed = [f"{d.as_posix()}/" for d in (tables_dir, reference_dir, compact_dir)]
            con.execute("SET allowed_directories = ?", [allowed])
            con.execute("SET enable_external_access = false")
            con.execute("SET lock_configuration = true")
        return con

    # -- raw SQL -----------------------------------------------------------

    def query(self, sql: str, params: Sequence[Any] | None = None) -> pl.DataFrame:
        """Run SQL against the tables and return a polars DataFrame."""
        return self.query_limited(sql, params).frame

    def query_limited(
        self,
        sql: str,
        params: Sequence[Any] | None = None,
        *,
        max_rows: int | None = None,
        timeout: float | None = None,
    ) -> QueryResult:
        """Run SQL with an optional row cap and time limit (seconds)."""
        if self.sandboxed:
            sql = _single_select(sql)
        con = self.con
        timer = threading.Timer(timeout, con.interrupt) if timeout else None
        try:
            if timer:
                timer.start()
            relation = con.sql(sql, params=list(params) if params else None)
            if relation is None:  # a statement with no result set
                return QueryResult(pl.DataFrame(), truncated=False)
            if max_rows is not None:
                relation = relation.limit(max_rows + 1)
            frame = _whole_decimals_to_int(pl.DataFrame(relation))  # Arrow C stream
        except duckdb.InterruptException as exc:
            raise QueryError(f"query cancelled after {timeout:g} s") from exc
        except duckdb.Error as exc:
            raise QueryError(str(exc)) from exc
        finally:
            if timer:
                timer.cancel()
        if max_rows is not None and frame.height > max_rows:
            return QueryResult(frame.head(max_rows), truncated=True)
        return QueryResult(frame, truncated=False)

    def _frame(self, sql: str, where: _Where) -> pl.DataFrame:
        return self.query(sql.replace("{where}", where.sql), where.params)

    # -- filters -----------------------------------------------------------

    def airline_index(self) -> pl.DataFrame:
        """Distinct airlines present in the data (codes and names as resolved)."""
        if self._airlines is None:
            selects = " UNION ".join(
                f"SELECT DISTINCT {', '.join(AIRLINE_COLUMNS)}, airline_name FROM {t}"
                for t in DATA_TABLES
            )
            self._airlines = self.query(selects).unique(list(AIRLINE_COLUMNS), keep="first")
        return self._airlines

    def match_airlines(self, value: str) -> pl.DataFrame:
        """Airlines meant by ``value``: exact code first, else name contains (folded)."""
        wanted = fold(value)
        if not wanted:
            raise ValueError("airline filter is empty")
        index = self.airline_index()
        source = fold_expr(pl.col("airline_source"))
        by_code = index.filter(
            (pl.col("airline_icao") == wanted)
            | (pl.col("airline_iata") == wanted)
            | (source == wanted)
        )
        if not by_code.is_empty():
            return by_code
        by_name = index.filter(
            fold_expr(pl.col("airline_name").fill_null("")).str.contains(wanted, literal=True)
            | source.str.contains(wanted, literal=True)
        )
        if by_name.is_empty():
            names = index["airline_name"].drop_nulls().unique().to_list()
            close = difflib.get_close_matches(value, names, n=5, cutoff=0.5)
            hint = f"; did you mean {close}?" if close else ""
            raise LookupError(f"no airline matches {value!r}{hint}")
        return by_name

    def _airline(self, where: _Where, value: str | None) -> None:
        if value is None:
            return
        keys = self.match_airlines(value).select(
            pl.concat_str("source_country", "airline_source", separator="|")
        )
        where.add(
            "list_contains(?, source_country || '|' || airline_source)", keys.to_series().to_list()
        )

    @staticmethod
    def _airport_column(value: str, prefix: str) -> tuple[str, str]:
        code = value.strip().upper()
        if re.fullmatch(AIRPORT_ICAO, code):
            return f"{prefix}_icao", code
        if re.fullmatch(AIRPORT_IATA, code):
            return f"{prefix}_iata", code
        raise ValueError(f"airport must be an ICAO (SAEZ) or IATA (EZE) code, got {value!r}")

    def _airport(self, where: _Where, value: str | None, *prefixes: str) -> None:
        if value is None:
            return
        tests = [self._airport_column(value, p) for p in prefixes]
        where.add("(" + " OR ".join(f"{col} = ?" for col, _ in tests) + ")", *(c for _, c in tests))

    @staticmethod
    def _country(where: _Where, value: str | Sequence[str] | None) -> None:
        if value is None:
            return
        countries = [value] if isinstance(value, str) else list(value)
        codes = [c.upper() for c in countries]
        unknown = [c for c in codes if c not in REGISTRY]
        if unknown:
            raise ValueError(f"unknown countries {unknown}; available: {sorted(REGISTRY)}")
        where.add("list_contains(?, source_country)", codes)

    @staticmethod
    def _period(
        where: _Where,
        *,
        year: int | None = None,
        month: int | None = None,
        start: Period | None = None,
        end: Period | None = None,
    ) -> None:
        if year is not None:
            where.add("year = ?", year)
        if month is not None:
            where.add("month = ?", month)
        if start is not None:
            where.add(f"{YM} >= ?", period_key(start))
        if end is not None:
            where.add(f"{YM} <= ?", period_key(end, end=True))

    @staticmethod
    def _choice(where: _Where, column: str, value: str | None, allowed: type[Any]) -> None:
        if value is None:
            return
        options = [m.value for m in allowed]
        if value not in options:
            raise ValueError(f"{column} must be one of {options}, got {value!r}")
        where.add(f"{column} = ?", value)

    def airport_country(self, airport: str) -> str | None:
        column, code = self._airport_column(airport, "x")
        column = column.removeprefix("x_")
        found = self.query(
            f"SELECT country FROM airports WHERE {column} = ? ORDER BY airport_id LIMIT 1", [code]
        )
        return None if found.is_empty() else str(found.item())

    # -- ready-made queries -------------------------------------------------

    def routes(
        self,
        *,
        country: str | Sequence[str] | None = None,
        year: int | None = None,
        month: int | None = None,
        start: Period | None = None,
        end: Period | None = None,
        airline: str | None = None,
        origin: str | None = None,
        destination: str | None = None,
        airport: str | None = None,
        market: str | None = None,
        service: str | None = None,
    ) -> pl.DataFrame:
        """Monthly traffic per airline and airport pair (``route_monthly`` rows)."""
        where = _Where()
        self._country(where, country)
        self._period(where, year=year, month=month, start=start, end=end)
        self._airline(where, airline)
        self._airport(where, origin, "origin")
        self._airport(where, destination, "destination")
        self._airport(where, airport, "origin", "destination")
        self._choice(where, "market", market, Market)
        self._choice(where, "service", service, Service)
        return self._frame(
            "SELECT * FROM route_monthly WHERE {where} ORDER BY source_country, year, month, "
            "airline_source, origin_source, destination_source, market, service_raw",
            where,
        )

    def new_routes(
        self,
        since: Period,
        *,
        until: Period | None = None,
        country: str | Sequence[str] | None = None,
        airline: str | None = None,
        airport: str | None = None,
        service: str | None = Service.SCHEDULED.value,
        by_airline: bool = True,
    ) -> pl.DataFrame:
        """Routes first operated in ``since`` or later.

        "New" is relative to the history loaded locally: a route counts if it has traffic
        (flights or passengers) from ``since`` on and none before. Countries whose loaded
        data starts at or after ``since`` are left out, because nothing can be new there.
        With ``by_airline=False`` a route is an airport pair, whoever flies it.
        """
        since_key = period_key(since)
        where = _Where()
        self._country(where, country)
        self._airline(where, airline)
        self._airport(where, airport, "origin", "destination")
        self._choice(where, "service", service, Service)
        if until is not None:
            where.add(f"{YM} <= ?", period_key(until, end=True))
        history = self.query(
            f"SELECT source_country, min({YM}) AS first FROM route_monthly GROUP BY 1"
        )
        if country is not None:  # only the requested countries can supply a history
            wanted = [c.upper() for c in ([country] if isinstance(country, str) else country)]
            history = history.filter(pl.col("source_country").is_in(wanted))
        usable = history.filter(pl.col("first") < since_key)["source_country"].to_list()
        if not usable:
            loaded = {r[0]: _period_label(r[1]) for r in history.iter_rows()}
            raise ValueError(
                f"no data before {_period_label(since_key)} to compare with "
                f"(loaded data starts: {loaded or 'nothing loaded'}); "
                "run skyledger.update() with an earlier min_year"
            )
        where.add("list_contains(?, source_country)", usable)
        airline_key = (
            "airline, any_value(airline_name) AS airline_name, "
            if by_airline
            else "string_agg(DISTINCT airline, ', ') AS airlines, "
        )
        group = "source_country, airline, origin, destination" if by_airline else (
            "source_country, origin, destination"
        )  # fmt: skip
        sql = f"""
            WITH base AS (
                SELECT *, {YM} AS ym,
                    coalesce(airline_icao, airline_source) AS airline,
                    coalesce(origin_icao, origin_source) AS origin,
                    coalesce(destination_icao, destination_source) AS destination
                FROM route_monthly
                WHERE {{where}} AND origin_source <> '' AND destination_source <> ''
                    AND (coalesce(flights, 0) > 0 OR coalesce(passengers, 0) > 0)
            ),
            firsts AS (SELECT {group}, min(ym) AS first_ym FROM base GROUP BY {group})
            SELECT source_country,
                {airline_key}
                origin, any_value(origin_iata) AS origin_iata,
                destination, any_value(destination_iata) AS destination_iata,
                printf('%04d-%02d', any_value(first_ym) // 100, any_value(first_ym) % 100)
                    AS first_period,
                count(DISTINCT ym) AS months_operated,
                sum(flights)::BIGINT AS flights, sum(passengers)::BIGINT AS passengers,
                any_value(distance_km) AS distance_km
            FROM base JOIN firsts USING ({group})
            WHERE first_ym >= {since_key}
            GROUP BY {group}
            ORDER BY first_period, passengers DESC NULLS LAST, {group}
        """
        return self._frame(sql, where)

    def airport_traffic(
        self,
        airport: str,
        *,
        start: Period | None = None,
        end: Period | None = None,
        by: TrafficBy = "month",
        country: str | Sequence[str] | None = None,
        service: str | None = None,
    ) -> pl.DataFrame:
        """Monthly departures and arrivals at one airport.

        For an airport in a covered country only the source reporting that country is used by
        default (BR, AR, CL, CO, or EU for European airports): flights between two covered
        countries appear in both sources.
        """
        groups = {
            "month": [],
            "market": ["market"],
            "airline": ["coalesce(airline_icao, airline_source) AS airline"],
            "route": ["coalesce(origin_icao, origin_source) AS origin",
                      "coalesce(destination_icao, destination_source) AS destination"],
        }  # fmt: skip
        if by not in groups:
            raise ValueError(f"by must be one of {sorted(groups)}, got {by!r}")
        if country is None:
            country = source_for_country(self.airport_country(airport))
        out_col, code = self._airport_column(airport, "origin")
        in_col = out_col.replace("origin", "destination")
        where = _Where()
        self._airport(where, airport, "origin", "destination")
        self._country(where, country)
        self._period(where, start=start, end=end)
        self._choice(where, "service", service, Service)
        extra = groups[by]
        names = [e.split(" AS ")[-1] for e in extra]
        select = ", ".join(["year", "month", *extra])
        group_by = ", ".join(["year", "month", *names])
        name_col = ", any_value(airline_name) AS airline_name" if by == "airline" else ""
        out, inn = f"{out_col} = '{code}'", f"{in_col} = '{code}'"  # code is validated
        measures = ",\n".join(
            _directional_sum(column, side, alias, cast)
            for column, side, alias, cast in (
                ("flights", out, "departures", "BIGINT"),
                ("flights", inn, "arrivals", "BIGINT"),
                ("passengers", out, "passengers_departing", "BIGINT"),
                ("passengers", inn, "passengers_arriving", "BIGINT"),
                ("seats", out, "seats_departing", "BIGINT"),
                ("cargo_kg", out, "cargo_kg_departing", "DOUBLE"),
                ("cargo_kg", inn, "cargo_kg_arriving", "DOUBLE"),
            )
        )
        sql = f"""
            SELECT {select}{name_col},
                {measures},
                string_agg(DISTINCT source_country, ',') AS source_country
            FROM route_monthly WHERE {{where}}
            GROUP BY {group_by}
            ORDER BY {group_by}
        """
        return self._frame(sql, where)

    def legs(
        self,
        *,
        start: Period | None = None,
        end: Period | None = None,
        min_passengers: int = network.MIN_PASSENGERS,
        min_months: int = network.MIN_MONTHS,
    ) -> pl.DataFrame:
        """Every leg (origin to destination) flown regularly, one row per direction.

        Without ``start`` and ``end`` each source is read over its own latest 12 months.
        A leg needs ``min_months`` months with passengers and ``min_passengers`` in all;
        charter, state, training and other flights not sold to the public are left out.
        When two sources report the same leg, the one with more passengers is kept
        (``source_country`` says which).
        """
        conditions: list[str] = []
        params: list[Any] = []
        ym = "(r.year::INTEGER * 100 + r.month)"
        if start is not None:
            conditions.append(f"{ym} >= ?")
            params.append(period_key(start))
        if end is not None:
            conditions.append(f"{ym} <= ?")
            params.append(period_key(end, end=True))
        window = " AND ".join(conditions) or network.LATEST_YEAR
        params += [list(network.NOT_PUBLIC), min_passengers, min_months]
        return self.query(network.LEGS_SQL.format(window=window), params)

    def places(self) -> pl.DataFrame:
        """One row per ICAO code: iata, name, city, country, latitude and longitude."""
        columns = ("iata", "name", "city", "country", "latitude", "longitude")
        picks = ", ".join(f"arg_min({c}, airport_id) AS {c}" for c in columns)
        return self.query(
            f"SELECT icao, {picks} FROM airports WHERE icao IS NOT NULL GROUP BY icao"
        )

    def connections(
        self,
        airport: str,
        *,
        start: Period | None = None,
        end: Period | None = None,
        min_passengers: int = network.MIN_PASSENGERS,
        min_months: int = network.MIN_MONTHS,
    ) -> pl.DataFrame:
        """Places one stop away from ``airport``, and the hubs that lead there.

        One row per hub and destination, most travelled destinations first. Places reached
        without a stop are left out (see :meth:`legs` for what counts as a leg). These are
        monthly statistics, not timetables: both legs were flown, which does not mean the
        flights meet. ``hub_complete`` is false for a hub outside the covered countries,
        whose legs are known only to and from covered countries.
        """
        icao = self.airport_icao(airport)
        legs = self.legs(start=start, end=end, min_passengers=min_passengers, min_months=min_months)
        return network.one_stop(legs, self.places(), [icao])

    def airport_icao(self, airport: str) -> str:
        """The ICAO code of an airport given by ICAO or IATA."""
        column, code = self._airport_column(airport, "x")
        if column == "x_icao":
            return code
        found = self.query(
            "SELECT icao FROM airports WHERE iata = ? AND icao IS NOT NULL "
            "ORDER BY airport_id LIMIT 1",
            [code],
        )
        if found.is_empty():
            raise ValueError(f"no airport with IATA code {code}")
        return str(found.item())


_DUCKDB_TYPES: dict[type[pl.DataType], str] = {
    pl.String: "VARCHAR", pl.Boolean: "BOOLEAN", pl.Int8: "TINYINT", pl.Int16: "SMALLINT",
    pl.Int32: "INTEGER", pl.Int64: "BIGINT", pl.Float64: "DOUBLE", pl.Datetime: "TIMESTAMPTZ",
}  # fmt: skip


def _table_stamp(manifest: Manifest, table: str) -> str:
    """Identifies the files of ``table`` listed in the manifest, by path and checksum."""
    prefix = f"tables/{table}/"
    files = sorted(
        f"{rel}={sha}"
        for state in manifest.resources.values()
        for rel, sha in state.files.items()
        if rel.startswith(prefix)
    )
    return hashlib.sha256("\n".join(files).encode()).hexdigest()


def _compacted(
    con: duckdb.DuckDBPyConnection,
    table: str,
    source: str,
    manifest: Manifest,
    folder: Path,
) -> Path | None:
    """The merged copy of ``table``, (re)built when its files changed; None when it cannot
    be written (the caller then reads the files themselves)."""
    if not manifest.resources:
        return None
    stamp = _table_stamp(manifest, table)
    path = folder / f"{table}.parquet"
    stamp_path = folder / f"{table}.stamp"
    try:
        if path.exists() and stamp_path.read_text(encoding="utf-8").strip() == stamp:
            return path
    except OSError:
        pass
    tmp = folder / f".{table}.{os.getpid()}.{threading.get_ident()}.parquet"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        quoted = tmp.as_posix().replace("'", "''")
        con.execute(
            f"COPY (SELECT * FROM {source} ORDER BY source_country, year, month) "
            f"TO '{quoted}' (FORMAT parquet, COMPRESSION zstd)"
        )
        tmp.replace(path)
        stamp_path.write_text(stamp + "\n", encoding="utf-8")
    except (OSError, duckdb.Error) as exc:
        log.info("reading %s from its files: could not write a merged copy (%s)", table, exc)
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        return None
    log.info("merged the %s files into %s", table, path)
    return path


def _empty_view(name: str) -> str:
    """A view with the table's columns and no rows, for tables not downloaded yet."""
    columns = ", ".join(
        f"CAST(NULL AS {_DUCKDB_TYPES[type(c.dtype)]}) AS {c.name}" for c in TABLES[name].columns
    )
    return f"CREATE VIEW {name} AS SELECT {columns} WHERE false"


def _whole_decimals_to_int(frame: pl.DataFrame) -> pl.DataFrame:
    """DuckDB sums integers into 128-bit decimals; give them back as Int64 (strict: an
    overflow raises instead of turning into null)."""
    whole = [n for n, t in frame.schema.items() if isinstance(t, pl.Decimal) and t.scale == 0]
    return frame.with_columns(pl.col(whole).cast(pl.Int64)) if whole else frame


def _directional_sum(column: str, side: str, alias: str, cast: str) -> str:
    """Sum over one direction: 0 when no row goes that way, null when rows exist but the
    source left the measure empty (e.g. no seats in Argentina's data)."""
    return (
        f"CASE WHEN count(*) FILTER ({side}) = 0 THEN 0 "
        f"ELSE sum({column}) FILTER ({side}) END::{cast} AS {alias}"
    )


def _single_select(sql: str) -> str:
    try:
        statements = duckdb.extract_statements(sql)
    except duckdb.Error as exc:
        raise QueryError(str(exc)) from exc
    if len(statements) != 1:
        raise QueryError(f"exactly one statement allowed, got {len(statements)}")
    statement = statements[0]
    if statement.type != duckdb.StatementType.SELECT:
        raise QueryError(f"only SELECT queries are allowed, got {statement.type.name}")
    return statement.query
