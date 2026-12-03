"""Parquet storage partitioned by table / country / year / month, plus ``manifest.json``.

Layout under ``data_dir``::

    manifest.json
    reference/{airports,airlines,code_aliases}.parquet
    tables/<table>/source_country=BR/year=2026/month=10/<resource-key>.parquet

Each source resource owns its own files (the resource key is in the file name). Re-processing
a resource writes its new files, then deletes the ones it wrote last time that are no longer
produced. Running an update twice therefore never duplicates rows.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import polars as pl
from pydantic import BaseModel, Field

from aerolatam.http import sha256_file
from aerolatam.schema import TABLES

MANIFEST_VERSION = 1


class ResourceState(BaseModel):
    """What the manifest remembers about one processed source resource."""

    key: str
    source: str
    dataset: str
    url: str
    last_modified: str | None = None
    etag: str | None = None
    size: int | None = None
    sha256: str
    processed_at: datetime
    rows: dict[str, int] = Field(default_factory=dict)
    stats: dict[str, int] = Field(default_factory=dict)
    files: dict[str, str] = Field(
        default_factory=dict, description="Written Parquet files (relative path -> sha256)."
    )
    periods: list[str] = Field(default_factory=list, description="'YYYY-MM' covered.")
    reference_version: str = Field(
        default="", description="Reference tables version used to resolve codes."
    )


class ReferenceState(BaseModel):
    version: str
    built_at: datetime
    inputs: dict[str, str] = Field(description="Input name -> sha256.")


class Manifest(BaseModel):
    version: int = MANIFEST_VERSION
    updated_at: datetime | None = None
    reference: ReferenceState | None = None
    release: str | None = Field(
        default=None, description="Tag of the prebuilt release these tables came from, if any."
    )
    resources: dict[str, ResourceState] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> Manifest:
        if not path.exists():
            return cls()
        return cls.model_validate_json(path.read_text(encoding="utf-8"))

    def save(self, path: Path) -> None:
        self.updated_at = datetime.now(UTC)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.model_dump(mode="json"), indent=2, ensure_ascii=False, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        tmp.replace(path)

    def for_source(self, source_id: str) -> list[ResourceState]:
        return [r for r in self.resources.values() if r.source == source_id]


def resource_slug(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", key)


class Storage:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.tables_dir = data_dir / "tables"

    def table_dir(self, table: str) -> Path:
        return self.tables_dir / table

    def table_files(self, table: str) -> list[Path]:
        return sorted(self.table_dir(table).rglob("*.parquet"))

    def write_resource(
        self,
        resource_key: str,
        tables: dict[str, pl.DataFrame],
        previous: ResourceState | None = None,
    ) -> dict[str, str]:
        """Write the canonical frames of one resource; return ``{relative path: sha256}``."""
        slug = resource_slug(resource_key)
        written: dict[str, str] = {}
        for name, df in tables.items():
            spec = TABLES[name]
            if df.is_empty():
                continue
            parts = (
                df.partition_by(list(spec.partition_by), as_dict=True, maintain_order=True)
                if spec.partition_by
                else {(): df}
            )
            for values, part in parts.items():
                folder = self.table_dir(name)
                for col, value in zip(spec.partition_by, values, strict=True):
                    folder = folder / f"{col}={value}"
                path = folder / f"{slug}.parquet"
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                part.write_parquet(tmp, compression="zstd", statistics=True)
                tmp.replace(path)
                written[path.relative_to(self.data_dir).as_posix()] = sha256_file(path)
        if previous is not None:
            for rel in previous.files:
                if rel not in written:
                    stale = self.data_dir / rel
                    stale.unlink(missing_ok=True)
                    self._prune_empty(stale.parent)
        return written

    def _prune_empty(self, folder: Path) -> None:
        while folder != self.tables_dir and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent
