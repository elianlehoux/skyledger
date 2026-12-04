"""Canonical schema shared by every source connector.

Each table is declared once here, with its column types, units, allowed values and
primary key. Connectors must produce frames that pass :func:`validate`; the pipeline
refuses to write anything that does not.

Conventions
-----------
* Airport codes: ``*_icao`` is the 4-letter ICAO location indicator, ``*_iata`` the
  3-letter IATA code. Airline codes: ``airline_icao`` is the 3-letter ICAO designator,
  ``airline_iata`` the 2-character IATA designator.
* ``*_source`` columns keep the identifier exactly as the source published it (a code
  or, for some sources, a name). They are part of the primary keys so that rows stay
  stable even when a code cannot be mapped to ICAO/IATA yet.
  An empty string means the source left that field blank.
* Every timestamp is timezone-aware UTC (``Datetime("us", "UTC")``).
* A field the source does not provide is ``null``. Values are never invented.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import field
from enum import StrEnum

import polars as pl
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

UTC_DATETIME = pl.Datetime("us", "UTC")


class Market(StrEnum):
    """Whether a flight stays inside the reporting country."""

    DOMESTIC = "domestic"
    INTERNATIONAL = "international"


class Service(StrEnum):
    """Normalized kind of operation. The source's own label is kept in ``service_raw``."""

    SCHEDULED = "scheduled"
    NON_SCHEDULED = "non_scheduled"
    NON_REVENUE = "non_revenue"  # ferry / positioning flights (BR "IMPRODUTIVO")
    GENERAL_AVIATION = "general_aviation"  # private flights
    TRAINING = "training"  # flight school and training flights
    STATE = "state"  # government / official flights
    AERIAL_WORK = "aerial_work"
    OTHER = "other"


class FlightStatus(StrEnum):
    OPERATED = "operated"
    CANCELLED = "cancelled"
    NOT_REPORTED = "not_reported"  # VRA "NÃO INFORMADO"


class MovementType(StrEnum):
    TAKEOFF = "takeoff"
    LANDING = "landing"


class EntityKind(StrEnum):
    AIRPORT = "airport"
    AIRLINE = "airline"


def _values(enum: type[StrEnum]) -> tuple[str, ...]:
    return tuple(member.value for member in enum)


# Code formats, applied to non-null values only.
AIRPORT_ICAO = r"^[A-Z][A-Z0-9]{3}$"  # letter first: rejects numeric national codes
AIRPORT_IATA = r"^[A-Z0-9]{3}$"
AIRLINE_ICAO = r"^[A-Z]{3}$"
AIRLINE_IATA = r"^[A-Z0-9]{2}$"
COUNTRY_ISO2 = r"^[A-Z]{2}$"


@dataclass(frozen=True, config=ConfigDict(arbitrary_types_allowed=True))
class Column:
    """One column of a canonical table."""

    name: str
    dtype: pl.DataType
    description: str
    nullable: bool = True
    unit: str | None = None
    allowed: tuple[str, ...] | None = None
    pattern: str | None = None
    min_value: float | None = None
    max_value: float | None = None


@dataclass(frozen=True, config=ConfigDict(arbitrary_types_allowed=True))
class Table:
    """A canonical table: ordered columns plus its primary key."""

    name: str
    description: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    partition_by: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        names = [c.name for c in self.columns]
        if len(names) != len(set(names)):
            raise ValueError(f"{self.name}: duplicate column names")
        for key in (*self.primary_key, *self.partition_by):
            if key not in names:
                raise ValueError(f"{self.name}: key column {key!r} is not a column")
        for key in self.primary_key:
            if self.column(key).nullable:
                raise ValueError(f"{self.name}: primary key column {key!r} must be non-null")

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]

    def column(self, name: str) -> Column:
        for col in self.columns:
            if col.name == name:
                return col
        raise KeyError(f"{self.name} has no column {name!r}")

    @property
    def polars_schema(self) -> pl.Schema:
        return pl.Schema({c.name: c.dtype for c in self.columns})

    def empty(self) -> pl.DataFrame:
        return pl.DataFrame(schema=self.polars_schema)


# ---------------------------------------------------------------------------
# Reusable column builders
# ---------------------------------------------------------------------------


def _year() -> Column:
    return Column(
        "year", pl.Int16(), "Calendar year of the period.", nullable=False, min_value=1900
    )


def _month() -> Column:
    return Column(
        "month",
        pl.Int8(),
        "Calendar month of the period (1-12).",
        nullable=False,
        min_value=1,
        max_value=12,
    )


def _source_country() -> Column:
    return Column(
        "source_country",
        pl.String(),
        "ISO 3166-1 alpha-2 code of the country whose authority published the data.",
        nullable=False,
        pattern=COUNTRY_ISO2,
    )


def _source_dataset() -> Column:
    return Column(
        "source_dataset",
        pl.String(),
        "Identifier of the source dataset (see docs/sources.md), e.g. 'br_anac_stats'.",
        nullable=False,
    )


def _ingested_at() -> Column:
    return Column(
        "ingested_at",
        UTC_DATETIME,
        "When skyledger parsed this row (UTC).",
        nullable=False,
    )


def _airline_columns() -> tuple[Column, ...]:
    return (
        Column(
            "airline_source",
            pl.String(),
            "Airline identifier exactly as published by the source (code or name). "
            "'0' or empty in some sources for general aviation.",
            nullable=False,
        ),
        Column("airline_icao", pl.String(), "Airline ICAO designator.", pattern=AIRLINE_ICAO),
        Column("airline_iata", pl.String(), "Airline IATA designator.", pattern=AIRLINE_IATA),
        Column(
            "airline_name",
            pl.String(),
            "Airline name from the skyledger reference table, else as published by the source.",
        ),
    )


def _airport_columns(
    prefix: str, label: str, *, source_nullable: bool = False
) -> tuple[Column, ...]:
    return (
        Column(
            f"{prefix}_source",
            pl.String(),
            f"{label} airport code exactly as published by the source (may be a "
            "national code, e.g. ANAC Argentina 'AER' for Aeroparque).",
            nullable=source_nullable,
        ),
        Column(f"{prefix}_icao", pl.String(), f"{label} airport ICAO code.", pattern=AIRPORT_ICAO),
        Column(f"{prefix}_iata", pl.String(), f"{label} airport IATA code.", pattern=AIRPORT_IATA),
    )


def _market(nullable: bool = False) -> Column:
    return Column(
        "market",
        pl.String(),
        "Domestic or international, relative to source_country.",
        nullable=nullable,
        allowed=_values(Market),
    )


def _service() -> tuple[Column, ...]:
    return (
        Column(
            "service",
            pl.String(),
            "Normalized type of operation.",
            nullable=False,
            allowed=_values(Service),
        ),
        Column(
            "service_raw",
            pl.String(),
            "Type of operation exactly as labelled by the source "
            "(e.g. 'NÃO REGULAR', 'Vuelo Escuela').",
            nullable=False,
        ),
    )


def _count(name: str, description: str, unit: str, *, nullable: bool = True) -> Column:
    return Column(name, pl.Int64(), description, nullable=nullable, unit=unit, min_value=0)


def _amount(name: str, description: str, unit: str) -> Column:
    return Column(name, pl.Float64(), description, unit=unit, min_value=0)


def _is_provisional() -> Column:
    return Column(
        "is_provisional",
        pl.Boolean(),
        "True when the source flags the figures as provisional and subject to revision.",
        nullable=False,
    )


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

ROUTE_MONTHLY = Table(
    name="route_monthly",
    description=(
        "Monthly traffic per airline and airport pair (flight stage). One row per "
        "source, month, airline, origin, destination, market and source service label."
    ),
    columns=(
        _year(),
        _month(),
        _source_country(),
        _source_dataset(),
        *_airline_columns(),
        *_airport_columns("origin", "Origin"),
        *_airport_columns("destination", "Destination"),
        _market(),
        *_service(),
        _count(
            "flights",
            "Flights (take-offs) operated in the month; null when the source does not report it.",
            "flights",
        ),
        _count("seats", "Seats offered.", "seats"),
        _count("passengers", "Passengers carried, paying + non-paying.", "passengers"),
        _count("passengers_paid", "Paying passengers only.", "passengers"),
        _amount("cargo_kg", "Freight carried, paid + free, excluding mail.", "kg"),
        _amount("mail_kg", "Mail carried.", "kg"),
        _amount(
            "distance_km",
            "Great-circle distance between origin and destination, from the airports "
            "reference table.",
            "km",
        ),
        _amount(
            "distance_flown_km",
            "Total distance flown on the route in the month, as reported by the source.",
            "km",
        ),
        _is_provisional(),
        _ingested_at(),
    ),
    primary_key=(
        "source_dataset",
        "year",
        "month",
        "airline_source",
        "origin_source",
        "destination_source",
        "market",
        "service_raw",
    ),
    partition_by=("source_country", "year", "month"),
)

FLIGHTS = Table(
    name="flights",
    description=(
        "One row per scheduled or operated flight leg, for sources that publish flight-level "
        "records (e.g. ANAC Brasil VRA)."
    ),
    columns=(
        Column(
            "flight_id",
            pl.String(),
            "Deterministic hash of source_dataset, airline_source, flight_number, "
            "origin_source, destination_source and the scheduled (else actual) departure.",
            nullable=False,
        ),
        _year(),
        _month(),
        _source_country(),
        _source_dataset(),
        *_airline_columns(),
        Column(
            "flight_number",
            pl.String(),
            "Flight number without airline prefix, as published (leading zeros kept).",
            nullable=False,
        ),
        *_airport_columns("origin", "Origin"),
        *_airport_columns("destination", "Destination"),
        _market(nullable=True),
        Column("scheduled_departure_utc", UTC_DATETIME, "Scheduled departure time (UTC)."),
        Column("actual_departure_utc", UTC_DATETIME, "Actual departure time (UTC)."),
        Column("scheduled_arrival_utc", UTC_DATETIME, "Scheduled arrival time (UTC)."),
        Column("actual_arrival_utc", UTC_DATETIME, "Actual arrival time (UTC)."),
        Column(
            "status",
            pl.String(),
            "Whether the flight was operated, cancelled or not reported.",
            nullable=False,
            allowed=_values(FlightStatus),
        ),
        Column("line_type_raw", pl.String(), "Source line-type code (VRA 'Código Tipo Linha')."),
        Column(
            "authorization_code_raw",
            pl.String(),
            "Source authorization code (VRA 'Código Autorização (DI)').",
        ),
        Column(
            "justification_code_raw",
            pl.String(),
            "Source delay/cancellation reason code (VRA 'Código Justificativa').",
        ),
        _ingested_at(),
    ),
    primary_key=("flight_id",),
    partition_by=("source_country", "year", "month"),
)

MOVEMENTS = Table(
    name="movements",
    description=(
        "One row per landing or take-off recorded at an airport of the reporting country "
        "(e.g. ANAC Argentina). Domestic flights appear twice: once at each end."
    ),
    columns=(
        Column(
            "movement_id",
            pl.String(),
            "Deterministic hash of the raw source row plus its occurrence number within "
            "the source file (identical rows are kept: they can be distinct movements).",
            nullable=False,
        ),
        _year(),
        _month(),
        _source_country(),
        _source_dataset(),
        Column("movement_time_utc", UTC_DATETIME, "Time of the movement (UTC).", nullable=False),
        Column(
            "movement_type",
            pl.String(),
            "Take-off or landing.",
            nullable=False,
            allowed=_values(MovementType),
        ),
        *_airport_columns("airport", "Reporting"),
        *_airport_columns("other_airport", "Other-end", source_nullable=True),
        _market(),
        *_service(),
        *_airline_columns(),
        Column("aircraft_type", pl.String(), "Aircraft type as published (e.g. 'AIB-A320-232')."),
        Column("registration", pl.String(), "Aircraft registration, when published."),
        _count(
            "passengers",
            "Passengers on board for this movement. Per-airport figure: a domestic flight "
            "counts at both ends.",
            "passengers",
        ),
        _amount(
            "boarding_passes",
            "Source 'PAX' figure: boarding passes, i.e. passengers / 2 for domestic "
            "movements so that country totals are not double counted.",
            "passengers",
        ),
        _is_provisional(),
        _ingested_at(),
    ),
    primary_key=("movement_id",),
    partition_by=("source_country", "year", "month"),
)

AIRPORTS = Table(
    name="airports",
    description="Airport reference table. Base: OurAirports, completed with official catalogs.",
    columns=(
        Column(
            "airport_id",
            pl.String(),
            "Stable identifier: the OurAirports 'ident' (equals ICAO when one exists).",
            nullable=False,
        ),
        Column("icao", pl.String(), "ICAO location indicator.", pattern=AIRPORT_ICAO),
        Column("iata", pl.String(), "IATA code.", pattern=AIRPORT_IATA),
        Column("name", pl.String(), "Airport name.", nullable=False),
        Column("city", pl.String(), "Municipality served."),
        Column(
            "country",
            pl.String(),
            "ISO 3166-1 alpha-2 country.",
            nullable=False,
            pattern=COUNTRY_ISO2,
        ),
        Column(
            "latitude",
            pl.Float64(),
            "Latitude, WGS84.",
            unit="degrees",
            min_value=-90,
            max_value=90,
        ),
        Column(
            "longitude",
            pl.Float64(),
            "Longitude, WGS84.",
            unit="degrees",
            min_value=-180,
            max_value=180,
        ),
        Column("airport_type", pl.String(), "OurAirports type (large_airport, heliport, ...)."),
        Column("reference_source", pl.String(), "Where this row comes from.", nullable=False),
    ),
    primary_key=("airport_id",),
)

AIRLINES = Table(
    name="airlines",
    description="Airline reference table, curated by hand for the airlines in the sources.",
    columns=(
        Column(
            "airline_id",
            pl.String(),
            "Stable identifier: ICAO designator when one exists, else a slug.",
            nullable=False,
        ),
        Column("icao", pl.String(), "ICAO designator.", pattern=AIRLINE_ICAO),
        Column("iata", pl.String(), "IATA designator.", pattern=AIRLINE_IATA),
        Column("name", pl.String(), "Commercial name (e.g. 'JetSMART Argentina').", nullable=False),
        Column(
            "country",
            pl.String(),
            "ISO 3166-1 alpha-2 country of the operator.",
            pattern=COUNTRY_ISO2,
        ),
        Column("reference_source", pl.String(), "Where this row comes from.", nullable=False),
    ),
    primary_key=("airline_id",),
)

CODE_ALIASES = Table(
    name="code_aliases",
    description=(
        "Maps each identifier a source uses (code or name) to the canonical airport or "
        "airline. Lookups normalize the alias to upper case with collapsed spaces."
    ),
    columns=(
        _source_country(),
        Column(
            "entity",
            pl.String(),
            "What the alias refers to.",
            nullable=False,
            allowed=_values(EntityKind),
        ),
        Column("alias", pl.String(), "Normalized source identifier.", nullable=False),
        Column(
            "canonical_id",
            pl.String(),
            "airport_id or airline_id the alias resolves to.",
            nullable=False,
        ),
        Column("reference_source", pl.String(), "Where this mapping comes from.", nullable=False),
    ),
    primary_key=("source_country", "entity", "alias"),
)

TABLES: dict[str, Table] = {
    t.name: t for t in (ROUTE_MONTHLY, FLIGHTS, MOVEMENTS, AIRPORTS, AIRLINES, CODE_ALIASES)
}


# ---------------------------------------------------------------------------
# Contract validation
# ---------------------------------------------------------------------------


class SchemaContractError(ValueError):
    """Raised when a frame does not satisfy its table contract. Lists every problem."""

    def __init__(self, table: str, problems: Iterable[str]) -> None:
        self.table = table
        self.problems = list(problems)
        lines = "\n".join(f"  - {p}" for p in self.problems)
        super().__init__(f"{table}: {len(self.problems)} contract violation(s):\n{lines}")


def _check_columns(df: pl.DataFrame, table: Table) -> list[str]:
    problems: list[str] = []
    expected = table.column_names
    missing = [c for c in expected if c not in df.columns]
    extra = [c for c in df.columns if c not in expected]
    if missing:
        problems.append(f"missing columns: {missing}")
    if extra:
        problems.append(f"unexpected columns: {extra}")
    for col in table.columns:
        if col.name in df.columns and df.schema[col.name] != col.dtype:
            problems.append(f"{col.name}: dtype {df.schema[col.name]}, expected {col.dtype}")
    return problems


def _check_values(df: pl.DataFrame, table: Table) -> list[str]:
    problems: list[str] = []
    for col in table.columns:
        series = df.get_column(col.name)
        if not col.nullable and (nulls := series.null_count()):
            problems.append(f"{col.name}: {nulls} null value(s) in a non-null column")
        values = series.drop_nulls()
        if values.is_empty():
            continue
        if col.allowed is not None:
            bad = values.filter(~values.is_in(list(col.allowed))).unique().sort()
            if len(bad):
                problems.append(
                    f"{col.name}: values outside {list(col.allowed)}: {bad.to_list()[:10]}"
                )
        if col.pattern is not None:
            bad = values.filter(~values.str.contains(col.pattern)).unique().sort()
            if len(bad):
                problems.append(
                    f"{col.name}: values not matching {col.pattern}: {bad.to_list()[:10]}"
                )
        if col.min_value is not None and (low := (values < col.min_value).sum()):
            problems.append(f"{col.name}: {low} value(s) below {col.min_value}")
        if col.max_value is not None and (high := (values > col.max_value).sum()):
            problems.append(f"{col.name}: {high} value(s) above {col.max_value}")
    duplicated = df.select(table.primary_key).is_duplicated().sum()
    if duplicated:
        problems.append(f"primary key {list(table.primary_key)}: {duplicated} duplicated row(s)")
    return problems


def validate(df: pl.DataFrame, table: Table | str) -> pl.DataFrame:
    """Check ``df`` against the table contract and return it with canonical column order.

    Raises :class:`SchemaContractError` listing every violation found. Nothing is coerced:
    connectors are responsible for producing the exact dtypes.
    """
    spec = TABLES[table] if isinstance(table, str) else table
    problems = _check_columns(df, spec)
    if problems:
        raise SchemaContractError(spec.name, problems)
    problems = _check_values(df, spec)
    if problems:
        raise SchemaContractError(spec.name, problems)
    return df.select(spec.column_names)


# ---------------------------------------------------------------------------
# Documentation
# ---------------------------------------------------------------------------


def _constraints(col: Column) -> str:
    parts: list[str] = []
    if col.allowed:
        parts.append("one of " + ", ".join(f"`{v}`" for v in col.allowed))
    if col.pattern:
        parts.append(f"`{col.pattern}`")
    if col.min_value is not None:
        parts.append(f"≥ {col.min_value:g}")
    if col.max_value is not None:
        parts.append(f"≤ {col.max_value:g}")
    return "; ".join(parts)


def render_markdown() -> str:
    """Render docs/schema.md from the table declarations (kept in sync by a test)."""
    out = [
        "# Canonical schema",
        "",
        "<!-- Generated from src/skyledger/schema.py by "
        "`uv run python -m skyledger.schema > docs/schema.md`. Do not edit by hand. -->",
        "",
        (__doc__ or "").split("Conventions\n-----------\n", 1)[-1].strip(),
        "",
    ]
    for t in TABLES.values():
        out += [f"## `{t.name}`", "", t.description, ""]
        out.append(f"Primary key: {', '.join(f'`{k}`' for k in t.primary_key)}.")
        if t.partition_by:
            out.append(f"Parquet partitions: {' / '.join(f'`{k}`' for k in t.partition_by)}.")
        out += [
            "",
            "| Column | Type | Null | Unit | Constraints | Description |",
            "|---|---|---|---|---|---|",
        ]
        for c in t.columns:
            out.append(
                f"| `{c.name}` | {c.dtype} | {'yes' if c.nullable else 'no'} | {c.unit or ''} "
                f"| {_constraints(c)} | {c.description} |"
            )
        out.append("")
    return "\n".join(out)


if __name__ == "__main__":
    print(render_markdown(), end="")
