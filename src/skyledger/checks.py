"""Checks on a whole data folder, beyond what one file's schema contract can see.

Each resource is validated when it is written (:func:`skyledger.schema.validate`). These
checks look across files: the manifest against the disk, keys repeated between files,
months in the future or missing, and figures that look wrong. ``skyledger check`` runs
them; the data workflow runs it before publishing a release.

*Errors* mean the folder must not be published. *Warnings* are things a person should
look at, often quirks of the source that are documented in ``docs/sources.md``.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import polars as pl

from skyledger.config import Settings
from skyledger.http import sha256_file
from skyledger.reference import Reference
from skyledger.schema import TABLES
from skyledger.sources import REGISTRY
from skyledger.storage import Manifest

DATA_TABLES = ("route_monthly", "flights", "movements")
#: Keys repeated between files: above this share of a table's rows it is an error.
DUPLICATE_ERROR_SHARE = 0.001
#: Rows where passengers exceed seats: above this share of rows with seats it is a warning.
OVER_SEATS_WARNING_SHARE = 0.01
#: The newest month is flagged when its flights fall below this share of the recent median.
DROP_WARNING_RATIO = 0.5
#: Months a dataset may fall behind its usual publication lag before it is flagged stale.
FRESHNESS_GRACE = 2

Level = Literal["error", "warning"]


@dataclass(frozen=True, slots=True)
class Finding:
    level: Level
    check: str
    message: str

    def __str__(self) -> str:
        return f"{self.level.upper()} {self.check}: {self.message}"


@dataclass(slots=True)
class CheckReport:
    findings: list[Finding] = field(default_factory=list)
    rows: dict[str, int] = field(default_factory=dict)
    periods: dict[str, dict[str, str]] = field(default_factory=dict)
    freshness: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add(self, level: Level, check: str, message: str) -> None:
        self.findings.append(Finding(level, check, message))

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": [str(f) for f in self.errors],
            "warnings": [str(f) for f in self.warnings],
            "rows": self.rows,
            "periods": self.periods,
            "freshness": self.freshness,
        }


def _month_key(year: int, month: int) -> int:
    return year * 12 + month - 1


def _label(key: int) -> str:
    return f"{key // 12:04d}-{key % 12 + 1:02d}"


def _glob(folder: Path) -> str:
    return (folder / "**" / "*.parquet").as_posix().replace("'", "''")


def check_data(settings: Settings, *, today: date | None = None) -> CheckReport:
    """Run every check on ``settings.data_dir`` and return what was found."""
    report = CheckReport()
    today = today or datetime.now(UTC).date()
    manifest = Manifest.load(settings.manifest_path)
    if not manifest.resources:
        report.add("error", "manifest", f"no data loaded in {settings.data_dir}")
        return report
    _check_files(settings, manifest, report)
    _check_reference(settings, report)
    present = [t for t in DATA_TABLES if any((settings.tables_dir / t).rglob("*.parquet"))]
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    try:
        for table in present:
            con.execute(
                f"CREATE VIEW {table} AS SELECT * FROM read_parquet("
                f"'{_glob(settings.tables_dir / table)}', hive_partitioning = false)"
            )
            report.rows[table] = _scalar(con, f"SELECT count(*) FROM {table}")
            _check_keys(con, table, report)
        _check_periods(manifest, today, report)
        _check_freshness(today, report)
        if "route_monthly" in present:
            _check_route_figures(con, report)
    finally:
        con.close()
    return report


def _scalar(con: duckdb.DuckDBPyConnection, sql: str) -> int:
    value: int = con.execute(sql).fetchall()[0][0]
    return value


def _check_files(settings: Settings, manifest: Manifest, report: CheckReport) -> None:
    listed: set[str] = set()
    for state in manifest.resources.values():
        counted: dict[str, int] = defaultdict(int)
        broken = False
        for rel, sha in state.files.items():
            listed.add(rel)
            path = settings.data_dir / rel
            if not path.exists():
                report.add("error", "files", f"{state.key}: {rel} is missing")
                broken = True
                continue
            if sha256_file(path) != sha:
                report.add("error", "files", f"{state.key}: {rel} changed since it was written")
                broken = True
                continue
            table = Path(rel).parts[1]
            expected = TABLES[table].polars_schema
            schema = pl.read_parquet_schema(path)
            if dict(schema) != dict(expected):
                diff = sorted(set(schema.items()) ^ set(expected.items()), key=str)
                report.add("error", "schema", f"{rel}: columns differ from {table}: {diff[:4]}")
            counted[table] += pl.scan_parquet(path).select(pl.len()).collect().item()
        for table, rows in state.rows.items():
            if not broken and rows and counted.get(table, 0) != rows:
                report.add(
                    "error",
                    "rows",
                    f"{state.key}: the manifest says {rows} {table} rows, "
                    f"the files hold {counted.get(table, 0)}",
                )
    if settings.tables_dir.exists():
        strays = sorted(
            p.relative_to(settings.data_dir).as_posix()
            for p in settings.tables_dir.rglob("*")
            if p.is_file() and p.relative_to(settings.data_dir).as_posix() not in listed
        )
        if strays:
            report.add(
                "error",
                "files",
                f"{len(strays)} file(s) not in the manifest, e.g. {strays[0]} "
                "(left by an interrupted run?)",
            )


def _check_reference(settings: Settings, report: CheckReport) -> None:
    for name in Reference.FILES:
        path = settings.reference_dir / f"{name}.parquet"
        if not path.exists():
            report.add("error", "reference", f"{name}.parquet is missing")
        elif pl.scan_parquet(path).select(pl.len()).collect().item() == 0:
            report.add("error", "reference", f"{name}.parquet is empty")


def _check_keys(con: duckdb.DuckDBPyConnection, table: str, report: CheckReport) -> None:
    """Each file is unique on its own; a key may still repeat in another file."""
    key = ", ".join(TABLES[table].primary_key)
    repeated, extra = con.execute(
        f"SELECT count(*), coalesce(sum(n - 1), 0)::BIGINT FROM "
        f"(SELECT count(*) AS n FROM {table} GROUP BY {key} HAVING n > 1)"
    ).fetchall()[0]
    if not repeated:
        return
    total = report.rows[table]
    share = extra / total
    level: Level = "error" if share > DUPLICATE_ERROR_SHARE else "warning"
    report.add(
        level,
        "primary_key",
        f"{table}: {repeated} key(s) ({key}) appear in more than one file, "
        f"{extra} extra row(s) of {total:,} ({share:.4%})",
    )


def _check_periods(manifest: Manifest, today: date, report: CheckReport) -> None:
    current = _month_key(today.year, today.month)
    by_dataset: dict[str, set[int]] = defaultdict(set)
    for state in manifest.resources.values():
        for period in state.periods:
            year, month = period.split("-")
            by_dataset[state.dataset].add(_month_key(int(year), int(month)))
    for dataset, months in sorted(by_dataset.items()):
        first, last = min(months), max(months)
        report.periods[dataset] = {"from": _label(first), "to": _label(last)}
        if last > current:
            report.add("error", "periods", f"{dataset}: data for {_label(last)}, a future month")
        missing = sorted(set(range(first, last + 1)) - months)
        if missing:
            report.add(
                "warning",
                "periods",
                f"{dataset}: {len(missing)} month(s) missing between {_label(first)} and "
                f"{_label(last)}, first {_label(missing[0])}",
            )


def usual_lags() -> dict[str, int]:
    """Each dataset's usual publication lag in months, from its source's declaration."""
    return {d.id: d.lag_months for source in REGISTRY.values() for d in source.datasets}


def freshness(latest: dict[str, str], today: date) -> dict[str, dict[str, Any]]:
    """For each dataset's newest month ("YYYY-MM"): how far behind the current month it
    is, its usual lag, and whether it is stale (behind by more than lag + grace)."""
    current = _month_key(today.year, today.month)
    lags = usual_lags()
    out: dict[str, dict[str, Any]] = {}
    for dataset, label in sorted(latest.items()):
        if dataset not in lags:
            continue
        year, month = label.split("-")
        behind = current - _month_key(int(year), int(month))
        out[dataset] = {
            "latest": label,
            "months_behind": behind,
            "usual_lag": lags[dataset],
            "stale": behind > lags[dataset] + FRESHNESS_GRACE,
        }
    return out


def _check_freshness(today: date, report: CheckReport) -> None:
    report.freshness = freshness({d: p["to"] for d, p in report.periods.items()}, today)
    for dataset, f in report.freshness.items():
        if f["stale"]:
            report.add(
                "warning",
                "freshness",
                f"{dataset}: newest month is {f['latest']}, {f['months_behind']} months back; "
                f"it is usually {f['usual_lag']} (has the publisher stopped, or moved the file?)",
            )


def _check_route_figures(con: duckdb.DuckDBPyConnection, report: CheckReport) -> None:
    for country, with_seats, over in con.execute(
        "SELECT source_country, count(*) FILTER (WHERE seats > 0), "
        "count(*) FILTER (WHERE passengers > seats AND seats > 0) "
        "FROM route_monthly GROUP BY 1 ORDER BY 1"
    ).fetchall():
        if with_seats and over / with_seats > OVER_SEATS_WARNING_SHARE:
            report.add(
                "warning",
                "figures",
                f"route_monthly {country}: {over} of {with_seats:,} rows carry more "
                "passengers than seats",
            )
    monthly = pl.DataFrame(
        con.sql(
            "SELECT source_dataset, year * 12 + month - 1 AS key, sum(flights) AS flights "
            "FROM route_monthly GROUP BY ALL ORDER BY ALL"
        )
    )
    for (dataset,), part in monthly.group_by(["source_dataset"], maintain_order=True):
        flights = part["flights"].drop_nulls()
        if len(flights) < 4:
            continue
        latest = flights[-1]
        recent = flights[-13:-1].median()
        if isinstance(recent, int | float) and recent > 0 and latest < recent * DROP_WARNING_RATIO:
            month = _label(int(part["key"][-1]))
            report.add(
                "warning",
                "figures",
                f"{dataset}: {month} has {latest:,} flights, under half the recent median "
                f"({recent:,.0f}); the month may be incomplete",
            )
