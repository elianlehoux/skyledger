"""The public site's data files (scripts/build_site.py), built from the fixture data."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

from skyledger.config import Settings
from skyledger.query import Database

ROOT = Path(__file__).resolve().parents[1]


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_site", ROOT / "scripts" / "build_site.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_site_data_is_written_for_every_country(built: Settings, tmp_path: Path) -> None:
    out = tmp_path / "data"
    with Database(built) as db:
        load_builder().build(out, db, min_passengers=1)
    summary = json.loads((out / "summary.json").read_text())
    countries = {c["source"] for c in summary["countries"]}
    assert countries == {"BR", "AR", "CL", "CO", "EU", "US"}
    assert {s["dataset"] for s in summary["sources"]} >= {"us_bts_t100", "eu_eurostat_routes"}
    assert all(isinstance(s["stale"], bool) and s["usual_lag"] > 0 for s in summary["sources"])
    badge = json.loads((out / "freshness.json").read_text())
    assert badge["schemaVersion"] == 1
    assert badge["message"].endswith(f"/{len(summary['sources'])} sources on schedule")
    index = json.loads((out / "airports.json").read_text())
    assert summary["airports"] == len(index) > 0
    for icao, *_rest in index:
        page = json.loads((out / "airports" / f"{icao}.json").read_text())
        assert page["icao"] == icao and page["months"]
        for stop in page["connections"]:
            assert stop["icao"] != icao and stop["via"]
            assert stop["icao"] not in {r["icao"] for r in page["routes"]}  # no direct ones
        # each airport is read from its own country's source only
        assert page["source"] in countries


def test_us_airport_counts_departures_and_arrivals(built: Settings, tmp_path: Path) -> None:
    out = tmp_path / "data"
    with Database(built) as db:
        load_builder().build(out, db, min_passengers=1)
    mia = json.loads((out / "airports" / "KMIA.json").read_text())
    assert mia["source"] == "US"
    eze = {r["iata"]: r for r in mia["routes"]}["EZE"]
    # fixture rows: AA MIA-EZE 18,394 passengers in August 2026, plus AR EZE-MIA
    assert eze["pax"] > 18_394
