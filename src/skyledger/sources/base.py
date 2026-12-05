"""The :class:`Source` contract every country connector implements, plus parsing helpers.

A connector turns one published file (a :class:`Resource`) into canonical tables:

``discover_dataset(id) -> list[Resource]`` lists what one dataset publishes right now
(cheap: listings, HEAD). Datasets are discovered separately, so a redesigned listing page
for one does not stop the others from updating.
``download()`` fetches one resource into the raw cache.
``parse()`` reads it into a frame of raw string columns, checking the expected header.
``normalize()`` maps raw columns to the canonical tables of :mod:`skyledger.schema`.

Adding a country = one new module in this package that subclasses :class:`Source`
and registers it in :data:`skyledger.sources.REGISTRY`.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import polars as pl
from pydantic import BaseModel, ConfigDict, field_validator

from skyledger.http import Downloaded, HttpClient
from skyledger.reference import Reference


class SourceFormatError(ValueError):
    """The published file no longer looks like what the connector expects."""

    def __init__(self, resource: str, problems: Iterable[str]) -> None:
        self.resource = resource
        self.problems = list(problems)
        lines = "\n".join(f"  - {p}" for p in self.problems)
        super().__init__(f"{resource}: source format changed:\n{lines}")


_SAFE_NAME = re.compile(r"[\w.\- ]+")
_SAFE_KEY = re.compile(r"[a-z0-9_]+/[\w\-]+")


def safe_filename(name: str, default: str) -> str:
    """Last path segment of a (URL-decoded) name, or ``default`` if it is not a plain name.

    Names come from remote listings and APIs, so they must never reach outside the cache.
    """
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return base if _SAFE_NAME.fullmatch(base) and base.strip(". ") else default


class Resource(BaseModel):
    """One downloadable file, as seen at discovery time."""

    model_config = ConfigDict(frozen=True)

    key: str  # stable id, e.g. "br_anac_vra/2026-10"; used in manifest and file names
    dataset: str
    url: str
    filename: str
    year: int | None = None
    month: int | None = None
    last_modified: str | None = None
    etag: str | None = None
    size: int | None = None

    @field_validator("key")
    @classmethod
    def _plain_key(cls, value: str) -> str:
        if not _SAFE_KEY.fullmatch(value):
            raise ValueError(f"resource key must look like 'dataset/period': {value!r}")
        return value

    @field_validator("filename")
    @classmethod
    def _plain_filename(cls, value: str) -> str:
        if safe_filename(value, "") != value:
            raise ValueError(f"unsafe file name: {value!r}")
        return value

    @property
    def fingerprint(self) -> tuple[str, str | None, str | None, int | None]:
        """What must stay equal for a resource to be considered unchanged without download."""
        return (self.url, self.last_modified, self.etag, self.size)


@dataclass(frozen=True, slots=True)
class DatasetInfo:
    id: str
    title: str
    tables: tuple[str, ...]
    landing_page: str
    license: str
    attribution: str
    #: how many months behind the current month the newest published month usually is
    #: (2: in December, data up to October); ``skyledger check`` warns when a dataset
    #: falls further behind than this plus ``checks.FRESHNESS_GRACE``
    lag_months: int


@dataclass(slots=True)
class Normalized:
    """Canonical frames produced from one resource, plus counters for the manifest."""

    tables: dict[str, pl.DataFrame]
    stats: dict[str, int] = field(default_factory=dict)


class Source(ABC):
    """Base class for a country connector."""

    id: ClassVar[str]
    country: ClassVar[str]
    name: ClassVar[str]
    datasets: ClassVar[tuple[DatasetInfo, ...]]

    def __init__(self, http: HttpClient, *, min_year: int | None = None) -> None:
        self.http = http
        self.min_year = min_year

    @abstractmethod
    def discover_dataset(self, dataset: str) -> list[Resource]:
        """List the resources one dataset currently publishes (never an empty list:
        finding nothing means the listing changed, so raise :class:`SourceFormatError`)."""

    def discover(self) -> list[Resource]:
        """List the resources of every dataset; fails if any dataset fails."""
        return [r for d in self.datasets for r in self.discover_dataset(d.id)]

    def download(self, resource: Resource, cache_dir: Path) -> Downloaded:
        """Fetch ``resource`` into the raw cache (one file per resource key)."""
        dest = cache_dir / resource.key / resource.filename
        if not dest.resolve().is_relative_to((cache_dir / resource.key).resolve()):
            raise ValueError(f"{resource.key}: download path escapes the cache: {dest}")
        return self.http.download(resource.url, dest)

    @abstractmethod
    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        """Read a downloaded file into raw string columns; fail on unexpected format."""

    @abstractmethod
    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        """Map raw columns to canonical tables."""

    def _keep_year(self, year: int | None) -> bool:
        return self.min_year is None or year is None or year >= self.min_year


# ---------------------------------------------------------------------------
# Parsing helpers shared by connectors
# ---------------------------------------------------------------------------


def read_delimited(
    data: bytes,
    *,
    resource: str,
    encoding: str,
    expected: Sequence[str],
    optional: Sequence[str] = (),
    separator: str = ";",
    skip_lines: int = 0,
) -> pl.DataFrame:
    """Decode and read a delimited file as all-string columns, checking its header.

    ``expected`` columns must all be present; ``optional`` ones may be. Anything else is
    reported as a format change, with a hint when a missing column looks renamed.
    """
    head = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if not head:
        raise SourceFormatError(resource, ["the file is empty"])
    if head.startswith(b"<"):  # a CSV never starts with a tag
        raise SourceFormatError(
            resource, ["got an HTML page instead of a CSV (the site may be down or have moved it)"]
        )
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError as exc:
        raise SourceFormatError(resource, [f"not valid {encoding}: {exc}"]) from exc
    for _ in range(skip_lines):
        text = text.split("\n", 1)[1] if "\n" in text else ""
    try:
        df = pl.read_csv(
            text.encode("utf-8"),
            separator=separator,
            infer_schema=False,
        )
    except pl.exceptions.ComputeError as exc:
        reason = str(exc).strip().splitlines()[0]  # drop polars' tuning hints
        if "more fields" in reason:
            reason = "some rows have more fields than the header"
        raise SourceFormatError(resource, [f"unreadable CSV: {reason}"]) from exc
    df = df.rename({c: c.strip() for c in df.columns})
    check_header(df.columns, expected=expected, optional=optional, resource=resource)
    return df.with_columns(pl.col(pl.String).str.strip_chars())


def check_header(
    columns: Sequence[str], *, expected: Sequence[str], optional: Sequence[str], resource: str
) -> None:
    missing = [c for c in expected if c not in columns]
    unexpected = [c for c in columns if c not in expected and c not in optional]
    if expected and len(missing) == len(expected):
        shown = ", ".join(repr(c[:60]) for c in columns[:5])
        why = " (the column separator seems to have changed)" if len(columns) == 1 else ""
        raise SourceFormatError(
            resource, [f"none of the {len(expected)} expected columns{why}; header: {shown}"]
        )
    problems: list[str] = []
    for col in missing:
        hint = [u for u in unexpected if fold(col) in fold(u) or fold(u) in fold(col)]
        hint = hint or difflib.get_close_matches(col, unexpected, n=1, cutoff=0.6)
        problems.append(f"missing column {col!r}" + (f" (renamed to {hint[0]!r}?)" if hint else ""))
    if unexpected:
        problems.append(f"unexpected columns: {unexpected}")
    if problems:
        raise SourceFormatError(resource, problems)


def fold(value: str) -> str:
    """Upper-case, strip accents and collapse whitespace: 'Doméstico ' -> 'DOMESTICO'."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().upper()


def map_labels(
    df: pl.DataFrame,
    column: str,
    mapping: Mapping[str, str],
    *,
    resource: str,
    alias: str,
    null_as: str | None = None,
) -> pl.DataFrame:
    """Map a categorical source column through ``mapping`` (keys compared with :func:`fold`).

    A label not in the mapping is a format change: raise instead of guessing.
    """
    folded = {fold(k): v for k, v in mapping.items()}
    if null_as is not None:
        folded[""] = null_as
    raw_values = df.get_column(column).fill_null("").unique().to_list()
    lookup = {raw: folded.get(fold(raw)) for raw in raw_values}
    unknown = sorted(raw for raw, value in lookup.items() if value is None)
    if unknown:
        raise SourceFormatError(
            resource, [f"column {column!r} has unknown values {unknown}; known: {sorted(mapping)}"]
        )
    return df.with_columns(
        pl.col(column).fill_null("").replace_strict(lookup, return_dtype=pl.String).alias(alias)
    )


def parse_decimal(column: str, *, resource: str, df: pl.DataFrame) -> pl.Series:
    """Parse '1234,56' / '1234' / '' to Float64. Non-numeric text is a format error."""
    raw = df.get_column(column)
    cleaned = raw.str.replace(",", ".", literal=True)
    parsed = cleaned.cast(pl.Float64, strict=False)
    bad = raw.filter(raw.is_not_null() & (raw != "") & parsed.is_null())
    if len(bad):
        raise SourceFormatError(
            resource, [f"column {column!r} has non-numeric values: {bad.unique().to_list()[:5]}"]
        )
    return parsed.alias(column)


def parse_count(column: str, *, resource: str, df: pl.DataFrame) -> pl.Series:
    """Parse a count that may be written as '167,00'. Fractions are a format error."""
    values = parse_decimal(column, resource=resource, df=df)
    fractional = values.filter(values.is_not_null() & (values != values.round(0)))
    if len(fractional):
        raise SourceFormatError(
            resource, [f"column {column!r} should be whole numbers: {fractional.to_list()[:5]}"]
        )
    return values.round(0).cast(pl.Int64)


def blank_to_null(expr: pl.Expr, *nulls: str) -> pl.Expr:
    """Turn '' (and the given sentinel strings) into null."""
    sentinels = ["", *nulls]
    return pl.when(expr.is_in(sentinels)).then(None).otherwise(expr)


def stable_hash(*parts: pl.Expr) -> pl.Expr:
    """Deterministic hex id from string expressions (stable across runs and machines)."""
    joined = pl.concat_str([p.fill_null("\x00") for p in parts], separator="\x1f")
    return joined.map_elements(
        lambda s: hashlib.sha1(s.encode("utf-8")).hexdigest()[:20], return_dtype=pl.String
    )
