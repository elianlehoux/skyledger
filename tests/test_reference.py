from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import polars as pl
import pytest

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.reference.build import ar_aerodromes_frame, build_reference
from tests.conftest import FIXTURES


def test_reference_tables_are_valid_and_round_trip(reference: Reference, tmp_path: Path) -> None:
    reference.save(tmp_path)
    assert Reference.exists(tmp_path)
    loaded = Reference.load(tmp_path)
    assert loaded.airports.equals(reference.airports)
    assert loaded.aliases.equals(reference.aliases)


def test_corrupted_coordinates_are_nulled(reference: Reference) -> None:
    lat = reference.airports["latitude"].drop_nulls()
    assert lat.min() >= -90 and lat.max() <= 90  # type: ignore[operator]


def test_ar_local_codes_resolve(reference: Reference) -> None:
    df = pl.DataFrame({"airport_source": ["AER", "EZE", "SAEZ", "2463", ""]})
    out = reference.resolve_airports(
        df, "airport", country="AR", codes=AirportCodes.ALIAS_THEN_ICAO
    )
    assert out["airport_icao"].to_list() == ["SABE", "SAEZ", "SAEZ", None, None]
    assert out["airport_iata"].to_list() == ["AEP", "EZE", "EZE", None, None]


def test_airline_names_resolve_with_accents_and_case(reference: Reference) -> None:
    df = pl.DataFrame(
        {"airline_source": ["AEROLINEAS ARGENTINAS SA", "Aerolíneas Argentinas SA", "NOBODY"]}
    ).with_columns(pl.col("airline_source").alias("__name"))
    out = reference.resolve_airlines(
        df, country="AR", codes=AirlineCodes.NAME, name_column="__name"
    )
    assert out["airline_icao"].to_list() == ["ARG", "ARG", None]
    assert out["airline_name"].to_list()[2] == "NOBODY"  # falls back to the published name


def test_br_icao_codes_resolve(reference: Reference) -> None:
    df = pl.DataFrame({"airline_source": ["GLO", "1ED", "IMPRODUTIVO"], "__name": [None] * 3})
    out = reference.resolve_airlines(
        df, country="BR", codes=AirlineCodes.ICAO, name_column="__name"
    )
    assert out["airline_iata"].to_list() == ["G3", None, None]


def test_great_circle_distance(reference: Reference) -> None:
    df = pl.DataFrame({"origin_icao": ["SAEZ", "SAEZ"], "destination_icao": ["SBGR", None]})
    assert reference.add_distance(df)["distance_km"].to_list() == [1722.8, None]


def test_alias_to_unknown_airline_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import skyledger.reference.build as build

    data = tmp_path / "data"
    data.mkdir()
    (data / "airlines.csv").write_text(
        (files("skyledger.reference") / "data" / "airlines.csv").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (data / "airline_aliases.csv").write_text(
        "source_country,alias,canonical_id\nAR,GHOST AIR,XXX\n", encoding="utf-8"
    )
    monkeypatch.setattr(build, "files", lambda _: tmp_path)
    with pytest.raises(ValueError, match="XXX"):
        build_reference(FIXTURES / "reference" / "airports.csv")


def test_csv_catalog_matches_the_geojson_one(reference: Reference) -> None:
    from_csv = build_reference(
        FIXTURES / "reference" / "airports.csv", FIXTURES / "reference" / "ar_aeropuertos.csv"
    )
    trigrams = ["AER", "EZE", "CBA", "POS", "SIS", "BAR", "SGE"]
    df = pl.DataFrame({"airport_source": trigrams})

    def resolve(ref: Reference) -> list[str | None]:
        out = ref.resolve_airports(df, "airport", country="AR", codes=AirportCodes.ALIAS_THEN_ICAO)
        return out["airport_icao"].to_list()

    assert resolve(from_csv) == resolve(reference)
    # the CSV publishes latitude and longitude swapped; both must land in Argentina
    frame = ar_aerodromes_frame(FIXTURES / "reference" / "ar_aeropuertos.csv")
    assert frame.height == 22
    assert frame["lat"].cast(pl.Float64).is_between(-56, -21).all()
    assert frame["lon"].cast(pl.Float64).is_between(-74, -53).all()
