from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest
from pydantic import ValidationError

from aerolatam.schema import AIRLINES
from aerolatam.sources.base import Resource, safe_filename
from aerolatam.storage import Manifest, ResourceState, Storage, resource_slug


def test_manifest_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    assert Manifest.load(path).resources == {}
    manifest = Manifest(updated_at=datetime(2026, 12, 3, tzinfo=UTC))
    manifest.resources["a/1"] = ResourceState(
        key="a/1", source="a", dataset="a", url="u", sha256="0" * 64,
        processed_at=datetime(2026, 12, 3, tzinfo=UTC), files={"tables/x.parquet": "1" * 64},
    )  # fmt: skip
    manifest.save(path)
    assert Manifest.load(path) == manifest
    assert not list(tmp_path.glob("*.tmp"))


def test_slug_is_filesystem_safe() -> None:
    assert resource_slug("br_anac_vra/2026-10") == "br_anac_vra__2026-10"


def test_unpartitioned_table_and_stale_cleanup(tmp_path: Path) -> None:
    storage = Storage(tmp_path)
    df = AIRLINES.empty().vstack(
        pl.DataFrame(
            {"airline_id": ["ARG"], "icao": ["ARG"], "iata": ["AR"], "name": ["Aerolíneas"],
             "country": ["AR"], "reference_source": ["curated"]},
            schema=AIRLINES.polars_schema,
        )
    )  # fmt: skip
    files = storage.write_resource("k/1", {"airlines": df})
    assert list(files) == ["tables/airlines/k__1.parquet"]
    state = ResourceState(
        key="k/1", source="k", dataset="k", url="u", sha256="0" * 64,
        processed_at=datetime(2026, 12, 3, tzinfo=UTC), files=files,
    )  # fmt: skip
    assert storage.write_resource("k/1", {"airlines": df.clear()}, state) == {}
    assert not (tmp_path / "tables" / "airlines").exists()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("VRA_202610.csv", "VRA_202610.csv"),
        ("/dataset/x/download/informe 2026.csv", "informe 2026.csv"),
        ("../../etc/passwd", "passwd"),
        ("..\\..\\evil.csv", "evil.csv"),
        ("..", "fallback.csv"),
        ("", "fallback.csv"),
        ("a;rm -rf.csv", "fallback.csv"),
    ],
)
def test_safe_filename(raw: str, expected: str) -> None:
    assert safe_filename(raw, "fallback.csv") == expected


@pytest.mark.parametrize(
    ("key", "filename"), [("x/1", "../x.csv"), ("x/1", ".."), ("../x/1", "a.csv"), ("x", "a.csv")]
)
def test_resource_rejects_paths_outside_the_cache(key: str, filename: str) -> None:
    with pytest.raises(ValidationError):
        Resource(key=key, dataset="x", url="u", filename=filename)
