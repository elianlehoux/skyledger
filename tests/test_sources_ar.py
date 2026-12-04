from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import polars as pl
import pytest

from skyledger.http import HttpClient
from skyledger.reference import Reference
from skyledger.schema import validate
from skyledger.sources.ar_anac import COLUMNS, ArgentinaANAC
from skyledger.sources.base import Resource, SourceFormatError
from tests.conftest import FIXTURES, NOW

AR = FIXTURES / "ar_anac"


def resource(year: int) -> Resource:
    return Resource(
        key=f"ar_anac_movements/{year}",
        dataset="ar_anac_movements",
        url="u",
        filename="f",
        year=year,
    )


def run(year: int, path: Path, reference: Reference) -> tuple[pl.DataFrame, pl.DataFrame]:
    source = ArgentinaANAC(http=None)  # type: ignore[arg-type]
    r = resource(year)
    normalized = source.normalize(r, source.parse(r, path), reference, NOW)
    return (
        validate(normalized.tables["movements"], "movements"),
        validate(normalized.tables["route_monthly"], "route_monthly"),
    )


def write_csv(tmp_path: Path, rows: list[str]) -> Path:
    path = tmp_path / "m.csv"
    path.write_text("\r\n".join([";".join(COLUMNS), *rows]) + "\r\n", encoding="utf-8")
    return path


def test_discover_reads_ckan_package(http: HttpClient) -> None:
    resources = ArgentinaANAC(http).discover()
    assert [r.key for r in resources] == ["ar_anac_movements/2019", "ar_anac_movements/2026"]
    r2026 = resources[1]
    assert r2026.filename == "202610-informe-ministerio-vf-actualiz.csv"
    assert r2026.last_modified is not None and r2026.year == 2026


def test_movements_2026(reference: Reference) -> None:
    movements, _ = run(2026, AR / "ar_2026.csv", reference)
    assert movements.height == 19
    first = movements.row(0, named=True)
    assert first["movement_time_utc"] == datetime(2026, 1, 1, 0, 1, tzinfo=UTC)
    assert (first["airport_source"], first["airport_icao"], first["airport_iata"]) == (
        "AER",
        "SABE",
        "AEP",
    )
    assert (first["other_airport_icao"], first["other_airport_iata"]) == ("SARE", "RES")
    assert (first["airline_icao"], first["airline_iata"]) == ("JES", "WJ")
    assert first["registration"] == "LV-IVO" and first["movement_type"] == "takeoff"


def test_identical_rows_are_kept_with_distinct_ids(reference: Reference) -> None:
    movements, _ = run(2026, AR / "ar_2026.csv", reference)
    twins = movements.filter(pl.col("registration") == "PRXBS")
    assert twins.height == 2
    assert twins["movement_id"].n_unique() == 2
    again, _ = run(2026, AR / "ar_2026.csv", reference)
    assert sorted(again["movement_id"]) == sorted(movements["movement_id"])  # stable ids


def test_general_aviation_and_unknown_codes(reference: Reference) -> None:
    movements, _ = run(2026, AR / "ar_2026.csv", reference)
    ga = movements.filter(pl.col("service") == "general_aviation")
    assert set(ga["airline_source"]) == {"0"}
    assert ga["airline_name"].is_null().all() and ga["airline_icao"].is_null().all()
    numeric = movements.filter(pl.col("other_airport_source") == "2463")
    assert numeric["other_airport_icao"].is_null().all()
    school = movements.filter(pl.col("service_raw") == "Vuelo Escuela")
    assert school["service"].to_list() == ["training"]


def test_provisional_flag(reference: Reference) -> None:
    movements, routes = run(2026, AR / "ar_2026.csv", reference)
    assert movements.filter(pl.col("is_provisional")).height == 3
    sept = routes.filter(pl.col("month") == 9)
    assert sept.is_empty()  # September rows are all domestic landings: not counted


def test_route_derivation_counts_each_flight_once(tmp_path: Path, reference: Reference) -> None:
    path = write_csv(
        tmp_path,
        [
            # one domestic flight AER -> COR, recorded at both ends
            "05/03/2026;12:00;Regular;Doméstico;Despegue;AER;CBA;AEROLINEAS ARGENTINAS SA;0;140;70;DEFINITIVO",
            "05/03/2026;13:20;Regular;Doméstico;Aterrizaje;CBA;AER;AEROLINEAS ARGENTINAS SA;0;140;70;DEFINITIVO",
            # inbound and outbound international flights: one Argentine movement each
            "05/03/2026;09:00;Regular;Internacional;Aterrizaje;EZE;LEMD;IBERIA - LINEAS AÉREAS DE ESPAÑA;0;280;280;DEFINITIVO",
            "06/03/2026;23:00;Regular;Internacional;Despegue;EZE;LEMD;IBERIA - LINEAS AÉREAS DE ESPAÑA;0;300;300;DEFINITIVO",
        ],
    )
    _, routes = run(2026, path, reference)
    got = {
        (r["origin_iata"], r["destination_iata"]): (r["flights"], r["passengers"])
        for r in routes.iter_rows(named=True)
    }
    assert got == {("AEP", "COR"): (1, 140), ("MAD", "EZE"): (1, 280), ("EZE", "MAD"): (1, 300)}
    assert routes["seats"].is_null().all() and routes["cargo_kg"].is_null().all()
    assert set(routes["airline_iata"]) == {"AR", "IB"}
    assert routes.filter(pl.col("destination_iata") == "COR")["distance_km"][0] == pytest.approx(
        650, abs=30
    )


def test_old_2019_format(reference: Reference) -> None:
    movements, routes = run(2019, AR / "ar_2019.csv", reference)
    first = movements.row(0, named=True)
    assert first["market"] == "domestic" and first["movement_type"] == "landing"
    assert first["passengers"] == 44 and first["boarding_passes"] == 22.0
    assert movements["registration"].is_null().all()  # column did not exist in 2019
    austral = movements.filter(pl.col("airline_source").str.starts_with("AUSTRAL"))
    assert set(austral["airline_icao"]) == {"AUT"}
    assert not routes.is_empty()


def test_missing_column_is_a_format_change(tmp_path: Path, reference: Reference) -> None:
    data = (AR / "ar_2026.csv").read_text(encoding="utf-8").replace("Calidad dato", "Estado", 1)
    path = tmp_path / "m.csv"
    path.write_text(data, encoding="utf-8")
    with pytest.raises(SourceFormatError) as info:
        run(2026, path, reference)
    message = str(info.value)
    assert (
        "missing column 'Calidad dato'" in message and "unexpected columns: ['Estado']" in message
    )


def test_fractional_passengers_are_a_format_change(tmp_path: Path, reference: Reference) -> None:
    path = write_csv(
        tmp_path,
        ["05/03/2026;12:00;Regular;Doméstico;Despegue;AER;CBA;X;0;140,5;70;DEFINITIVO"],
    )
    with pytest.raises(SourceFormatError, match="whole numbers"):
        run(2026, path, reference)


def test_new_flight_class_is_a_format_change(tmp_path: Path, reference: Reference) -> None:
    path = write_csv(
        tmp_path, ["05/03/2026;12:00;Vuelo Sanitario;Doméstico;Despegue;AER;CBA;X;0;1;1;DEFINITIVO"]
    )
    with pytest.raises(SourceFormatError, match="Vuelo Sanitario"):
        run(2026, path, reference)
