from __future__ import annotations

import json
from pathlib import Path

import pytest

from aerolatam import cli, pipeline
from aerolatam.http import HttpClient
from aerolatam.sources.ar_anac import CKAN_API, PACKAGE_ID
from tests.conftest import FakeWeb


@pytest.fixture(autouse=True)
def fake_http(monkeypatch: pytest.MonkeyPatch, http: HttpClient) -> None:
    monkeypatch.setattr(pipeline, "HttpClient", lambda _settings: http)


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
    assert "ERROR ar_anac: discovery failed" in captured.err
