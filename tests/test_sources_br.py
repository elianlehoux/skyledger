from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl
import pytest

from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.schema import validate
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.sources.br_anac import BrazilANAC, parse_listing
from tests.conftest import FIXTURES, NOW

BR = FIXTURES / "br_anac"
SP = ZoneInfo("America/Sao_Paulo")


def stats(year: int) -> Resource:
    return Resource(
        key=f"br_anac_stats/{year}", dataset="br_anac_stats", url="u", filename="f", year=year
    )


def vra(year: int, month: int) -> Resource:
    return Resource(
        key=f"br_anac_vra/{year}-{month:02d}",
        dataset="br_anac_vra",
        url="u",
        filename="f",
        year=year,
        month=month,
    )


def run(resource: Resource, path: Path, reference: Reference) -> dict[str, pl.DataFrame]:
    source = BrazilANAC(http=None)  # type: ignore[arg-type]  # parse/normalize need no HTTP
    raw = source.parse(resource, path)
    normalized = source.normalize(resource, raw, reference, NOW)
    out = {name: validate(df, name) for name, df in normalized.tables.items()}
    out["__stats"] = pl.DataFrame([normalized.stats]) if normalized.stats else pl.DataFrame()
    return out


# -- discovery -------------------------------------------------------------


def test_parse_listing_reads_nginx_autoindex() -> None:
    rows = parse_listing((BR / "vra_2026_10.html").read_text())
    assert rows[0] == ("VRA_202610.csv", "28-Nov-2026 04:14", 12337167)
    assert parse_listing((BR / "vra_2026_11.html").read_text()) == []


def test_discover_finds_yearly_stats_and_monthly_vra(http: HttpClient) -> None:
    resources = {r.key: r for r in BrazilANAC(http).discover()}
    assert sorted(resources) == [
        "br_anac_stats/2000",
        "br_anac_stats/2026",
        "br_anac_vra/2010-12",
        "br_anac_vra/2020-06",
        "br_anac_vra/2026-10",
    ]  # 2026-11 is an empty folder: skipped
    vra_oct = resources["br_anac_vra/2026-10"]
    assert vra_oct.url.endswith("2026/10%20-%20Outubro/VRA_202610.csv")
    assert (vra_oct.last_modified, vra_oct.size) == ("28-Nov-2026 04:14", 12337167)
    assert resources["br_anac_stats/2026"].etag is not None


def test_discover_respects_min_year(http: HttpClient) -> None:
    keys = [r.key for r in BrazilANAC(http, min_year=2020).discover()]
    assert keys == ["br_anac_stats/2026", "br_anac_vra/2020-06", "br_anac_vra/2026-10"]


# -- statistics ------------------------------------------------------------


def test_stats_2026_contract_and_values(reference: Reference) -> None:
    df = run(stats(2026), BR / "stats_2026.csv", reference)["route_monthly"]
    assert df.height == 26
    assert set(df["service"]) == {"scheduled", "non_scheduled", "non_revenue"}
    assert set(df["market"]) == {"domestic", "international"}
    gol = df.filter(pl.col("airline_source") == "GLO")
    assert set(gol["airline_iata"]) == {"G3"} and set(gol["airline_name"]) == {"Gol Linhas Aéreas"}
    # unknown airline code: kept as published, codes null, name from the source
    sarpa = df.filter(pl.col("airline_source") == "1ED")
    assert sarpa["airline_icao"].is_null().all()
    assert sarpa["airline_name"][0].startswith("SERVICIOS A")
    # passengers = paid + free, all values whole and non-negative
    assert (df["passengers"] >= df["passengers_paid"]).all()
    assert df.filter(pl.col("origin_icao") == "SBGR")["origin_iata"].unique().to_list() == ["GRU"]
    assert df["distance_km"].null_count() == 0


def test_stats_2000_keeps_blank_fields_as_published(reference: Reference) -> None:
    df = run(stats(2000), BR / "stats_2000.csv", reference)["route_monthly"]
    blank_origin = df.filter(pl.col("origin_source") == "")
    assert blank_origin.height == 3
    assert blank_origin["origin_icao"].is_null().all()
    assert blank_origin["distance_km"].is_null().all()
    assert blank_origin["flights"].is_null().all()  # DECOLAGENS not reported in 2000
    no_group = df.filter(pl.col("service_raw") == "")
    assert no_group.height == 1 and no_group["service"][0] == "other"
    assert no_group["passengers"][0] is None  # nothing reported: null, not 0
    ni = df.filter(pl.col("origin_source") == "N/I")
    assert ni["origin_icao"][0] is None


def test_stats_unknown_flight_group_is_a_format_change(
    tmp_path: Path, reference: Reference
) -> None:
    data = (BR / "stats_2026.csv").read_bytes().replace(b";REGULAR;", b";CHARTER;", 1)
    path = tmp_path / "s.csv"
    path.write_bytes(data)
    with pytest.raises(SourceFormatError, match=r"GRUPO DE VOO.*CHARTER"):
        run(stats(2026), path, reference)


def test_stats_year_mismatch_is_rejected(reference: Reference) -> None:
    with pytest.raises(SourceFormatError, match="ANO != 2025"):
        run(stats(2025), BR / "stats_2026.csv", reference)


def test_stats_renamed_column_is_reported(tmp_path: Path, reference: Reference) -> None:
    data = (BR / "stats_2026.csv").read_bytes().replace(b"ASSENTOS", b"ASSENTOS OFERECIDOS", 1)
    path = tmp_path / "s.csv"
    path.write_bytes(data)
    with pytest.raises(SourceFormatError) as info:
        run(stats(2026), path, reference)
    assert "missing column 'ASSENTOS' (renamed to 'ASSENTOS OFERECIDOS'?)" in str(info.value)


# -- VRA -------------------------------------------------------------------


def test_vra_converts_brasilia_time_to_utc(reference: Reference) -> None:
    out = run(vra(2026, 10), BR / "VRA_202610.csv", reference)
    df = out["flights"]
    row = df.filter(
        (pl.col("flight_number") == "1695")
        & (pl.col("scheduled_departure_utc") == datetime(2026, 10, 15, 23, 0, tzinfo=UTC))
    )
    assert row.height == 1  # 20:00 in Brasília (UTC-3)
    assert row["actual_arrival_utc"][0] == datetime(2026, 10, 16, 0, 18, tzinfo=UTC)
    assert row["origin_iata"][0] == "UDI" and row["market"][0] == "domestic"


def test_vra_old_format_and_brazilian_dst(reference: Reference) -> None:
    df = run(vra(2010, 12), BR / "VRA_201012.csv", reference)["flights"]
    first = df.filter(pl.col("flight_number") == "1514")
    expected = datetime(2010, 12, 1, 9, 40, tzinfo=SP).astimezone(UTC)
    assert expected.hour == 11  # DST was in force: UTC-2
    assert first["scheduled_departure_utc"][0] == expected
    assert first["status"][0] == "cancelled"
    assert first["actual_departure_utc"][0] is None


def test_vra_not_reported_status(reference: Reference) -> None:
    df = run(vra(2020, 6), BR / "VRA_20206.csv", reference)["flights"]
    assert df.filter(pl.col("airline_source") == "PLM")["status"].to_list() == [
        "not_reported",
        "not_reported",
    ]


def test_vra_export_artifact_means_status_not_published(
    tmp_path: Path, reference: Reference
) -> None:
    # VRA 2020-02/03: "Situação Voo" holds the name of ANAC's export component
    text = (
        (BR / "VRA_20206.csv")
        .read_bytes()
        .replace("NÃO INFORMADO".encode(), b"Microsoft.SqlServer.Dts.Pipeline.BlobColumn")
    )
    path = tmp_path / "VRA_20206.csv"
    path.write_bytes(text)
    out = run(vra(2020, 6), path, reference)
    plm = out["flights"].filter(pl.col("airline_source") == "PLM")
    assert plm["status"].to_list() == ["not_reported", "not_reported"]
    assert out["__stats"]["status_not_published"].item() >= 2


def test_vra_date_without_time_becomes_null(tmp_path: Path, reference: Reference) -> None:
    # VRA 2007-02 has a few times published as a bare date ("04/02/2007")
    text = (BR / "VRA_20206.csv").read_bytes().replace(b'"2020-06-01 20:55:00"', b'"01/06/2020"', 1)
    path = tmp_path / "VRA_20206.csv"
    path.write_bytes(text)
    out = run(vra(2020, 6), path, reference)
    first = out["flights"].filter(
        (pl.col("airline_source") == "PLM") & (pl.col("origin_source") == "TBPB")
    )
    assert first["scheduled_departure_utc"].to_list() == [None]
    assert first["scheduled_arrival_utc"].null_count() == 0
    assert out["__stats"]["times_without_hour"].item() == 1


def test_vra_other_unreadable_times_still_fail(tmp_path: Path, reference: Reference) -> None:
    text = (
        (BR / "VRA_20206.csv").read_bytes().replace(b'"2020-06-01 20:55:00"', b'"20:55 01-06"', 1)
    )
    path = tmp_path / "VRA_20206.csv"
    path.write_bytes(text)
    with pytest.raises(SourceFormatError, match="unparseable timestamps"):
        run(vra(2020, 6), path, reference)


def test_vra_conflicting_duplicates_are_resolved(reference: Reference) -> None:
    out = run(vra(2026, 10), BR / "VRA_202610.csv", reference)
    df = out["flights"]
    assert out["__stats"]["duplicates_dropped"][0] == 3
    assert df["flight_id"].is_unique().all()
    arg = df.filter(pl.col("flight_number") == "1140")
    assert arg.height == 1 and arg["status"][0] == "operated"
    lpe = df.filter(pl.col("flight_number") == "2418").sort("scheduled_departure_utc")
    # each scheduled departure keeps the actual departure closest to it
    delays = (lpe["actual_departure_utc"] - lpe["scheduled_departure_utc"]).dt.total_minutes()
    assert delays.to_list() == [-6, -5]


def test_vra_international_market_and_missing_schedule(reference: Reference) -> None:
    df = run(vra(2026, 10), BR / "VRA_202610.csv", reference)["flights"]
    tap = df.filter(pl.col("airline_source") == "TAP")
    assert set(tap["market"]) == {"international"}
    assert set(tap["airline_iata"]) == {"TP"}
    cca = df.filter(pl.col("airline_source") == "CCA")
    assert cca["scheduled_departure_utc"].is_null().all()
    assert cca["actual_departure_utc"].is_not_null().all()
    assert cca["flight_id"].n_unique() == 2


def test_vra_unparseable_timestamp_is_a_format_change(tmp_path: Path, reference: Reference) -> None:
    data = (BR / "VRA_202610.csv").read_bytes().replace(b"2026-10-15 20:00:00", b"15 Oct 2026", 1)
    path = tmp_path / "v.csv"
    path.write_bytes(data)
    with pytest.raises(SourceFormatError, match="unparseable timestamps"):
        run(vra(2026, 10), path, reference)


def test_vra_without_update_line_is_still_read(tmp_path: Path, reference: Reference) -> None:
    lines = (BR / "VRA_202610.csv").read_bytes().split(b"\r\n", 1)
    path = tmp_path / "v.csv"
    path.write_bytes(lines[1])
    assert run(vra(2026, 10), path, reference)["flights"].height == 13
