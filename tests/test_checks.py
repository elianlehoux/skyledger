from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
import pytest

from skyledger import cli
from skyledger.checks import CheckReport, _check_route_figures, check_data, freshness, usual_lags
from skyledger.config import Settings
from skyledger.http import sha256_file
from skyledger.storage import Manifest
from tests.conftest import NOW

TODAY = NOW.date()


@pytest.fixture
def folder(built: Settings, tmp_path: Path) -> Settings:
    """A copy of the built folder that a test may break."""
    shutil.copytree(built.data_dir, tmp_path / "data")
    return Settings(data_dir=tmp_path / "data")


def messages(report: CheckReport, level: str) -> list[str]:
    return [f"{f.check}: {f.message}" for f in report.findings if f.level == level]


def a_file(settings: Settings, table: str) -> tuple[str, Path]:
    manifest = Manifest.load(settings.manifest_path)
    rel = next(r for s in manifest.resources.values() for r in s.files if f"/{table}/" in r)
    return rel, settings.data_dir / rel


def test_built_folder_passes(built: Settings) -> None:
    report = check_data(built, today=TODAY)
    assert report.ok, messages(report, "error")
    assert set(report.rows) == {"route_monthly", "flights", "movements"}
    assert report.periods["br_anac_vra"] == {"from": "2010-12", "to": "2026-10"}
    # the fixtures hold a few sample months, so the gaps are reported
    assert any(m.startswith("periods: br_anac_vra: 188 month(s) missing") for m in
               messages(report, "warning"))  # fmt: skip


def test_empty_folder(tmp_path: Path) -> None:
    report = check_data(Settings(data_dir=tmp_path), today=TODAY)
    assert messages(report, "error") == [f"manifest: no data loaded in {tmp_path}"]


def test_missing_and_edited_files(folder: Settings) -> None:
    gone, path = a_file(folder, "flights")
    path.unlink()
    edited, path = a_file(folder, "movements")
    frame = pl.read_parquet(path)
    frame.head(frame.height - 1).write_parquet(path)
    errors = messages(check_data(folder, today=TODAY), "error")
    assert any(e.endswith(f"{gone} is missing") for e in errors)
    assert any(e.endswith(f"{edited} changed since it was written") for e in errors)


def test_stray_file(folder: Settings) -> None:
    _, path = a_file(folder, "route_monthly")
    shutil.copy(path, path.with_name("leftover.parquet"))
    errors = messages(check_data(folder, today=TODAY), "error")
    assert any("1 file(s) not in the manifest" in e for e in errors)
    assert any(e.startswith("primary_key: route_monthly:") for e in errors)  # its rows count twice


def test_row_count_and_schema_mismatch(folder: Settings) -> None:
    manifest = Manifest.load(folder.manifest_path)
    state = manifest.resources["br_anac_stats/2026"]
    state.rows["route_monthly"] += 1
    rel, path = a_file(folder, "flights")
    pl.read_parquet(path).drop("status").write_parquet(path)
    owner = next(s for s in manifest.resources.values() if rel in s.files)
    owner.files[rel] = sha256_file(path)  # rewritten "legitimately" but with a column gone
    manifest.save(folder.manifest_path)
    errors = messages(check_data(folder, today=TODAY), "error")
    assert any("br_anac_stats/2026: the manifest says" in e for e in errors)
    assert any(e.startswith(f"schema: {rel}: columns differ from flights") for e in errors)


def test_keys_repeated_between_files(folder: Settings) -> None:
    rel, path = a_file(folder, "movements")
    copy = path.with_name("ar_anac_movements__copy.parquet")
    shutil.copy(path, copy)
    manifest = Manifest.load(folder.manifest_path)
    owner = next(s for s in manifest.resources.values() if rel in s.files)
    twin = owner.model_copy(deep=True, update={"key": "ar_anac_movements/copy"})
    twin.files = {copy.relative_to(folder.data_dir).as_posix(): owner.files[rel]}
    twin.rows = {"movements": pl.read_parquet(copy).height}
    manifest.resources[twin.key] = twin
    manifest.save(folder.manifest_path)
    errors = messages(check_data(folder, today=TODAY), "error")
    assert any(e.startswith("primary_key: movements:") for e in errors)


def test_future_month_and_missing_reference(folder: Settings) -> None:
    (folder.reference_dir / "airlines.parquet").unlink()
    errors = messages(check_data(folder, today=date(2026, 9, 30)), "error")
    assert "reference: airlines.parquet is missing" in errors
    assert "periods: br_anac_vra: data for 2026-10, a future month" in errors


def route_figures(rows: list[dict[str, Any]], tmp_path: Path) -> CheckReport:
    path = tmp_path / "routes.parquet"
    pl.DataFrame(rows).write_parquet(path)
    con = duckdb.connect()
    con.execute(f"CREATE VIEW route_monthly AS SELECT * FROM '{path.as_posix()}'")
    report = CheckReport()
    _check_route_figures(con, report)
    return report


def test_figure_warnings(tmp_path: Path) -> None:
    months = [
        {"source_country": "BR", "source_dataset": "br_x", "year": 2026, "month": m,
         "flights": 100 if m < 10 else 30, "seats": 100, "passengers": 120 if m == 1 else 90}
        for m in range(1, 11)
    ]  # fmt: skip
    warnings = messages(route_figures(months, tmp_path), "warning")
    assert warnings == [
        "figures: route_monthly BR: 1 of 10 rows carry more passengers than seats",
        "figures: br_x: 2026-10 has 30 flights, under half the recent median (100); "
        "the month may be incomplete",
    ]


def test_cli_check(built: Settings, folder: Settings, tmp_path: Path,
                   capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    out = tmp_path / "check.json"
    assert cli.main(["--data-dir", str(built.data_dir), "check", "--json", str(out)]) == 0
    assert "ok: 0 error(s)" in capsys.readouterr().out
    body = json.loads(out.read_text())
    assert body["ok"] and body["rows"]["flights"] > 0 and body["warnings"]
    assert cli.main(["--data-dir", str(built.data_dir), "check", "--strict"]) == 1
    a_file(folder, "flights")[1].unlink()
    assert cli.main(["--data-dir", str(folder.data_dir), "check"]) == 1
    captured = capsys.readouterr()
    assert "FAILED: 1 error(s)" in captured.out and "is missing" in captured.err


def test_every_dataset_declares_its_lag() -> None:
    lags = usual_lags()
    assert lags["br_anac_vra"] == 2 and lags["eu_eurostat_routes"] == 24
    assert all(0 < lag <= 36 for lag in lags.values())


def test_freshness_flags_a_dataset_well_past_its_usual_lag() -> None:
    got = freshness(
        {"br_anac_vra": "2026-10", "cl_jac_traffic": "2026-07", "eu_eurostat_routes": "2024-12",
         "retired_dataset": "2001-01"},
        date(2026, 12, 15),
    )  # fmt: skip
    assert got["br_anac_vra"] == {
        "latest": "2026-10", "months_behind": 2, "usual_lag": 2, "stale": False
    }  # fmt: skip
    assert got["cl_jac_traffic"]["months_behind"] == 5 and got["cl_jac_traffic"]["stale"]
    assert not got["eu_eurostat_routes"]["stale"]  # 24 months is usual for Eurostat
    assert "retired_dataset" not in got


def test_stale_datasets_are_warnings(built: Settings) -> None:
    report = check_data(built, today=date(2027, 6, 1))
    assert report.ok
    warnings = messages(report, "warning")
    assert any(m.startswith("freshness: br_anac_vra: newest month is 2026-10") for m in warnings)
    assert report.to_dict()["freshness"]["br_anac_vra"]["stale"]
