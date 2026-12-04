from __future__ import annotations

import io
import json
from contextlib import nullcontext
from pathlib import Path

import pytest

from skyledger import cli, pipeline
from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.release import pack_release
from skyledger.sources.ar_anac import CKAN_API, PACKAGE_ID
from tests.conftest import FakeWeb
from tests.test_release import publish, serve


@pytest.fixture(autouse=True)
def fake_http(monkeypatch: pytest.MonkeyPatch, http: HttpClient) -> None:
    monkeypatch.setattr(pipeline, "HttpClient", lambda _settings: http)
    monkeypatch.setattr(cli, "HttpClient", lambda _settings: nullcontext(http))


def test_update_and_sources(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    report = tmp_path / "report.json"
    data = ["--data-dir", str(tmp_path / "d")]
    assert cli.main([*data, "update", "--countries", "br", "--report", str(report)]) == 0
    assert "br_anac: 5 updated, 0 unchanged, 0 failed" in capsys.readouterr().out
    body = json.loads(report.read_text())
    assert body["ok"] and body["changed"] and body["sources"][0]["errors"] == []

    assert cli.main([*data, "sources"]) == 0
    out = capsys.readouterr().out
    assert "br_anac_vra" in out and "2010-12 → 2026-10" in out
    assert "ar_anac_movements" in out and "not downloaded" in out


def test_min_year_and_failure_exit_code(
    tmp_path: Path, web: FakeWeb, capsys: pytest.CaptureFixture[str]
) -> None:
    web.status[f"{CKAN_API}?id={PACKAGE_ID}"] = 500
    data = ["--data-dir", str(tmp_path / "d")]
    assert cli.main([*data, "update", "--min-year", "2020"]) == 1
    captured = capsys.readouterr()
    assert "br_anac: 3 updated" in captured.out
    assert "ERROR ar_anac_movements: discovery failed" in captured.err


def test_query_formats(built: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    data = ["--data-dir", str(built.data_dir)]
    sql = "SELECT airline_icao, count(*) AS n FROM route_monthly GROUP BY 1 ORDER BY n DESC, 1"
    assert cli.main([*data, "query", sql, "--format", "csv", "--max-rows", "2"]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines()[0] == "airline_icao,n"
    assert len(captured.out.splitlines()) == 3
    assert "first 2 rows" in captured.err
    assert cli.main([*data, "query", "SELECT 1 AS one", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"one": 1}]
    assert cli.main([*data, "query", "SELECT nope FROM flights"]) == 1
    assert "ERROR" in capsys.readouterr().err


def test_query_from_stdin(
    built: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("SELECT 41 + 1 AS answer"))
    assert cli.main(["--data-dir", str(built.data_dir), "query", "-"]) == 0
    assert "42" in capsys.readouterr().out


def test_update_prebuilt(
    built: Settings, tmp_path: Path, web: FakeWeb, capsys: pytest.CaptureFixture[str]
) -> None:
    assets = {p.name: p.read_bytes() for p in pack_release(built, tmp_path / "assets")}
    publish(web, [serve(web, "data-2026.12.03", assets, "2026-12-03T06:00:00Z")])
    data = ["--data-dir", str(tmp_path / "d")]
    assert cli.main([*data, "update", "--prebuilt"]) == 0
    assert "prebuilt data-2026.12.03: installed" in capsys.readouterr().out
    assert cli.main([*data, "update", "--prebuilt", "--tag", "data-2000.01.01"]) == 1
    assert "no release 'data-2000.01.01'" in capsys.readouterr().err
    assert cli.main([*data, "update", "--prebuilt", "--countries", "AR"]) == 2
