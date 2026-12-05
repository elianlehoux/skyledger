from __future__ import annotations

from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path

import pytest

import skyledger as sky
from skyledger import api
from skyledger.config import Settings
from skyledger.http import HttpClient
from skyledger.storage import Manifest


@pytest.fixture(autouse=True)
def reset() -> Iterator[None]:
    yield
    if api._default is not None:
        api._default.close()
    api._default = None


def test_module_functions_use_the_configured_folder(built: Settings) -> None:
    sky.configure(data_dir=built.data_dir)
    assert sky.routes(country="AR", airline="JetSMART").height > 0
    assert sky.airport_traffic("AEP", start="2026-01", end="2026").height > 0
    assert sky.new_routes(since="2026", country="BR").height > 0
    assert sky.connections("GRU", min_passengers=1, min_months=1).height > 0
    rows = sum(
        s.rows.get("flights", 0) for s in Manifest.load(built.manifest_path).resources.values()
    )
    assert sky.query("SELECT count(*) FROM flights").item() == rows > 0


def test_connect_is_independent(built: Settings, tmp_path: Path) -> None:
    sky.configure(data_dir=tmp_path)
    db = sky.connect(data_dir=built.data_dir)
    assert db.query("SELECT count(*) FROM route_monthly").item() > 0
    assert sky.query("SELECT count(*) FROM route_monthly").item() == 0


def test_update_builds_and_refreshes(
    tmp_path: Path, http: HttpClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api, "HttpClient", lambda _settings: nullcontext(http))
    sky.configure(data_dir=tmp_path)
    assert sky.routes().is_empty()  # opens the connection before data exists
    report = sky.update(countries=["AR"])
    assert report.ok  # type: ignore[union-attr]
    assert set(sky.routes()["source_country"]) == {"AR"}  # new files are visible


def test_update_argument_checks(tmp_path: Path) -> None:
    sky.configure(data_dir=tmp_path)
    with pytest.raises(ValueError, match="countries cannot be chosen"):
        sky.update(countries=["BR"], mode="prebuilt")
    with pytest.raises(ValueError, match="mode must be"):
        sky.update(mode="fast")  # type: ignore[arg-type]
