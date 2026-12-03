"""Public functions: ``import aerolatam as al``.

>>> al.update(countries=["BR", "AR"])                   # build from the official sources
>>> al.update(mode="prebuilt")                          # or download the prebuilt dataset
>>> al.routes(country="AR", year=2026, airline="Aerolíneas Argentinas")
>>> al.airport_traffic("SAEZ", start="2026-01", end="2026-06")
>>> al.new_routes(since="2026-06")
>>> al.query("SELECT airline_name, sum(passengers) FROM route_monthly GROUP BY 1")

The module-level functions share one :class:`~aerolatam.query.Database` built from
``AEROLATAM_*`` environment variables; :func:`connect` gives an independent one.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

import polars as pl

from aerolatam.config import Settings
from aerolatam.http import HttpClient
from aerolatam.pipeline import Pipeline, UpdateReport
from aerolatam.query import Database, Period, TrafficBy
from aerolatam.release import PrebuiltResult, download_prebuilt

_default: Database | None = None


def connect(**settings: Any) -> Database:
    """A :class:`Database` with its own settings, e.g. ``connect(data_dir="data")``."""
    return Database(Settings.load(**settings))


def _db() -> Database:
    global _default
    if _default is None:
        _default = Database(Settings.load())
    return _default


def configure(**settings: Any) -> None:
    """Change the settings used by the module-level functions, e.g. ``data_dir``."""
    global _default
    if _default is not None:
        _default.close()
    _default = Database(Settings.load(**settings))


def update(
    countries: Sequence[str] | None = None,
    *,
    mode: Literal["build", "prebuilt"] = "build",
    force: bool = False,
    tag: str | None = None,
    db: Database | None = None,
) -> UpdateReport | PrebuiltResult:
    """Bring the local tables up to date.

    ``mode="build"`` downloads changed files from the official sources and processes them
    (``countries`` limits which). ``mode="prebuilt"`` installs the newest prebuilt release
    from GitHub instead (``tag`` picks a specific one), replacing the local tables.
    """
    target = db or _db()
    with HttpClient(target.settings) as http:
        if mode == "prebuilt":
            if countries is not None:
                raise ValueError("countries cannot be chosen with mode='prebuilt'")
            result: UpdateReport | PrebuiltResult = download_prebuilt(
                target.settings, http, tag=tag, force=force
            )
        elif mode == "build":
            result = Pipeline(target.settings, http=http).update(countries, force=force)
        else:
            raise ValueError(f"mode must be 'build' or 'prebuilt', got {mode!r}")
    target.refresh()
    return result


def query(sql: str, params: Sequence[Any] | None = None) -> pl.DataFrame:
    """Run DuckDB SQL over the tables (``route_monthly``, ``flights``, ``movements``,
    ``airports``, ``airlines``, ``code_aliases``)."""
    return _db().query(sql, params)


def routes(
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
    """Monthly traffic per airline and airport pair. See :meth:`Database.routes`."""
    return _db().routes(
        country=country, year=year, month=month, start=start, end=end, airline=airline,
        origin=origin, destination=destination, airport=airport, market=market, service=service,
    )  # fmt: skip


def new_routes(
    since: Period,
    *,
    until: Period | None = None,
    country: str | Sequence[str] | None = None,
    airline: str | None = None,
    airport: str | None = None,
    service: str | None = "scheduled",
    by_airline: bool = True,
) -> pl.DataFrame:
    """Routes first operated in ``since`` or later. See :meth:`Database.new_routes`."""
    return _db().new_routes(
        since, until=until, country=country, airline=airline, airport=airport,
        service=service, by_airline=by_airline,
    )  # fmt: skip


def airport_traffic(
    airport: str,
    *,
    start: Period | None = None,
    end: Period | None = None,
    by: TrafficBy = "month",
    country: str | Sequence[str] | None = None,
    service: str | None = None,
) -> pl.DataFrame:
    """Monthly departures and arrivals at one airport. See :meth:`Database.airport_traffic`."""
    return _db().airport_traffic(
        airport, start=start, end=end, by=by, country=country, service=service
    )
