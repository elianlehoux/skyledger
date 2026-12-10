"""Orchestration: discover -> download -> parse -> normalize -> validate -> write.

* Incremental: a resource is downloaded only when its listing metadata (URL, date, ETag,
  size) changed, and re-processed only when its content checksum changed or the reference
  tables were rebuilt.
* Idempotent: each resource replaces its own Parquet files (see :mod:`skyledger.storage`).
* Isolated failures: an error in one source or resource is recorded and the rest goes on;
  the report says what failed and why.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Literal

import polars as pl

from skyledger.config import Settings
from skyledger.http import DownloadError, HttpClient, sha256_file
from skyledger.reference import Reference
from skyledger.reference.build import (
    AR_AERODROMES_CSV_URL,
    AR_AERODROMES_URL,
    OURAIRPORTS_URL,
    build_reference,
)
from skyledger.schema import TABLES, validate
from skyledger.sources import REGISTRY, Source
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.storage import Manifest, ReferenceState, ResourceState, Storage

log = logging.getLogger("skyledger")

Status = Literal["updated", "unchanged", "failed"]

# Each input: candidate (url, filename) pairs, tried in order.
REFERENCE_INPUTS = {
    "ourairports": [(OURAIRPORTS_URL, "airports.csv")],
    "ar_aerodromos": [
        (AR_AERODROMES_URL, "ar_aerodromos.geojson"),
        (AR_AERODROMES_CSV_URL, "ar_aerodromos.csv"),
    ],
}
REFERENCE_MAX_AGE = timedelta(days=30)


@dataclass(slots=True)
class ResourceOutcome:
    key: str
    status: Status
    rows: dict[str, int] = field(default_factory=dict)
    error: str | None = None
    unreachable: bool = False  # the error is a site that did not answer


@dataclass(slots=True)
class SourceReport:
    source: str
    country: str
    outcomes: list[ResourceOutcome] = field(default_factory=list)
    discovery_errors: list[str] = field(default_factory=list)
    discovery_unreachable: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.discovery_errors and all(o.status != "failed" for o in self.outcomes)

    @property
    def errors(self) -> list[str]:
        failed = [o.error for o in self.outcomes if o.status == "failed" and o.error]
        return self.discovery_errors + failed

    @property
    def unreachable(self) -> list[str]:
        """The errors that are a site that did not answer (a subset of :attr:`errors`)."""
        failed = [
            o.error for o in self.outcomes if o.status == "failed" and o.error and o.unreachable
        ]
        return self.discovery_unreachable + failed


@dataclass(slots=True)
class UpdateReport:
    sources: list[SourceReport] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(s.ok for s in self.sources)

    @property
    def changed(self) -> bool:
        return any(o.status == "updated" for s in self.sources for o in s.outcomes)

    @property
    def only_unreachable(self) -> bool:
        """Something failed, and every failure is a site that did not answer."""
        return not self.ok and all(len(s.unreachable) == len(s.errors) for s in self.sources)


def _unreachable(exc: BaseException) -> bool:
    return isinstance(exc, DownloadError) and exc.unreachable


def _curated_digest() -> str:
    digest = hashlib.sha256()
    for name in ("airlines.csv", "airline_aliases.csv"):
        digest.update(files("skyledger.reference").joinpath("data", name).read_bytes())
    return digest.hexdigest()


class Pipeline:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        http: HttpClient | None = None,
        registry: dict[str, type[Source]] | None = None,
        now: datetime | None = None,
    ) -> None:
        self.settings = settings or Settings.load()
        self.http = http or HttpClient(self.settings)
        self.registry = registry or REGISTRY
        self.storage = Storage(self.settings.data_dir)
        self.now = now or datetime.now(UTC)

    # -- public ------------------------------------------------------------

    def update(
        self, countries: Iterable[str] | None = None, *, force: bool = False
    ) -> UpdateReport:
        selected = [c.upper() for c in (countries or self.registry)]
        unknown = [c for c in selected if c not in self.registry]
        if unknown:
            raise ValueError(f"unknown countries {unknown}; available: {sorted(self.registry)}")
        manifest = Manifest.load(self.settings.manifest_path)
        reference = self.ensure_reference(manifest, force=force)
        report = UpdateReport()
        for country in selected:
            source = self.registry[country](self.http, min_year=self.settings.min_year)
            report.sources.append(self._update_source(source, manifest, reference, force=force))
        manifest.save(self.settings.manifest_path)
        return report

    def ensure_reference(self, manifest: Manifest, *, force: bool = False) -> Reference:
        folder = self.settings.reference_dir
        state = manifest.reference
        curated = _curated_digest()
        fresh = (
            state is not None
            and state.inputs.get("curated") == curated
            and self.now - state.built_at < REFERENCE_MAX_AGE
        )
        if fresh and not force and Reference.exists(folder):
            return Reference.load(folder)
        try:
            paths: dict[str, Path] = {}
            shas = {"curated": curated}
            for name, candidates in REFERENCE_INPUTS.items():
                paths[name], shas[name] = self._download_first(candidates)
        except Exception:
            if Reference.exists(folder):
                log.warning("could not refresh reference data; keeping the existing tables")
                return Reference.load(folder)
            raise
        version = hashlib.sha256(
            "|".join(f"{k}={v}" for k, v in sorted(shas.items())).encode()
        ).hexdigest()[:16]
        if (
            state is not None
            and state.version == version
            and Reference.exists(folder)
            and not force
        ):
            manifest.reference = state.model_copy(update={"built_at": self.now})
            return Reference.load(folder)
        reference = build_reference(paths["ourairports"], paths["ar_aerodromos"])
        reference.save(folder)
        manifest.reference = ReferenceState(version=version, built_at=self.now, inputs=shas)
        manifest.save(self.settings.manifest_path)
        log.info("reference tables rebuilt (version %s)", version)
        return reference

    # -- internals ---------------------------------------------------------

    def _download_first(self, candidates: list[tuple[str, str]]) -> tuple[Path, str]:
        folder = self.settings.raw_cache_dir / "reference"
        for i, (url, filename) in enumerate(candidates):
            try:
                got = self.http.download(url, folder / filename)
            except Exception as exc:
                if i == len(candidates) - 1:
                    raise
                log.warning("%s; trying the next source", exc)
            else:
                return got.path, got.sha256
        raise AssertionError("no candidates")

    def _update_source(
        self, source: Source, manifest: Manifest, reference: Reference, *, force: bool
    ) -> SourceReport:
        report = SourceReport(source.id, source.country)
        resources: list[Resource] = []
        for dataset in source.datasets:
            try:
                resources += source.discover_dataset(dataset.id)
            except Exception as exc:
                if isinstance(exc, (SourceFormatError, DownloadError)):
                    log.error("%s: discovery failed: %s", dataset.id, exc)
                else:
                    log.exception("%s: discovery failed", dataset.id)
                message = f"{dataset.id}: discovery failed: {exc}"
                report.discovery_errors.append(message)
                if _unreachable(exc):
                    report.discovery_unreachable.append(message)
        log.info("%s: %d resources published", source.id, len(resources))
        for resource in resources:
            try:
                outcome = self._process(source, resource, manifest, reference, force=force)
            except Exception as exc:
                # SourceFormatError already names the resource; other errors name only a URL
                message = (
                    str(exc) if str(exc).startswith(resource.key) else f"{resource.key}: {exc}"
                )
                log.error("%s", message)
                outcome = ResourceOutcome(
                    resource.key, "failed", error=message, unreachable=_unreachable(exc)
                )
            report.outcomes.append(outcome)
        return report

    def _files_present(self, state: ResourceState) -> bool:
        return all((self.settings.data_dir / rel).exists() for rel in state.files)

    def _process(
        self,
        source: Source,
        resource: Resource,
        manifest: Manifest,
        reference: Reference,
        *,
        force: bool,
    ) -> ResourceOutcome:
        prev = manifest.resources.get(resource.key)
        ref_version = manifest.reference.version if manifest.reference else ""
        same_listing = (
            prev is not None
            and any(v is not None for v in (resource.last_modified, resource.etag, resource.size))
            and (prev.url, prev.last_modified, prev.etag, prev.size) == resource.fingerprint
            and self._files_present(prev)
        )
        same_reference = prev is not None and prev.reference_version == ref_version
        if same_listing and same_reference and not force:
            return ResourceOutcome(resource.key, "unchanged", rows=dict(prev.rows) if prev else {})

        cache = self.settings.raw_cache_dir
        cached = cache / resource.key / resource.filename
        if (
            same_listing
            and prev is not None
            and cached.exists()
            and sha256_file(cached) == prev.sha256
        ):
            path, sha = cached, prev.sha256
        else:
            got = source.download(resource, cache)
            path, sha = got.path, got.sha256
            if (
                prev is not None
                and not force
                and sha == prev.sha256
                and same_reference
                and self._files_present(prev)
            ):
                manifest.resources[resource.key] = prev.model_copy(
                    update={
                        "url": resource.url,
                        "last_modified": resource.last_modified,
                        "etag": resource.etag,
                        "size": resource.size,
                    }
                )
                return ResourceOutcome(resource.key, "unchanged", rows=dict(prev.rows))

        raw = source.parse(resource, path)
        normalized = source.normalize(resource, raw, reference, self.now)
        tables = {name: validate(df, TABLES[name]) for name, df in normalized.tables.items()}
        written = self.storage.write_resource(resource.key, tables, prev)
        periods = sorted(
            {
                f"{y:04d}-{m:02d}"
                for df in tables.values()
                for y, m in df.select("year", "month").unique().iter_rows()
            }
        )
        rows = {name: df.height for name, df in tables.items()}
        manifest.resources[resource.key] = ResourceState(
            key=resource.key,
            source=source.id,
            dataset=resource.dataset,
            url=resource.url,
            last_modified=resource.last_modified,
            etag=resource.etag,
            size=resource.size,
            sha256=sha,
            processed_at=self.now,
            rows=rows,
            stats=normalized.stats,
            reference_version=ref_version,
            files=written,
            periods=periods,
        )
        manifest.save(self.settings.manifest_path)
        log.info("%s: wrote %s", resource.key, rows)
        return ResourceOutcome(resource.key, "updated", rows=rows)


def coverage(settings: Settings) -> pl.DataFrame:
    """Per dataset: first/last period, number of resources and last processing time."""
    manifest = Manifest.load(settings.manifest_path)
    rows = [
        {
            "dataset": state.dataset,
            "first_period": min(state.periods) if state.periods else None,
            "last_period": max(state.periods) if state.periods else None,
            "processed_at": state.processed_at,
        }
        for state in manifest.resources.values()
    ]
    schema: dict[str, pl.DataType] = {
        "dataset": pl.String(),
        "first_period": pl.String(),
        "last_period": pl.String(),
        "processed_at": pl.Datetime("us", "UTC"),
    }
    df = pl.DataFrame(rows, schema=schema)
    return (
        df.group_by("dataset")
        .agg(
            pl.col("first_period").min(),
            pl.col("last_period").max(),
            pl.len().alias("resources"),
            pl.col("processed_at").max().alias("last_processed_at"),
        )
        .sort("dataset")
    )
