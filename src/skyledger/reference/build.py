"""Build the reference tables from OurAirports, ANAC Argentina's aerodrome catalog and
the curated CSV files shipped in ``skyledger/reference/data``."""

from __future__ import annotations

import json
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import polars as pl

from skyledger.reference import Reference, fold_expr
from skyledger.schema import (
    AIRLINE_IATA,
    AIRLINE_ICAO,
    AIRPORT_IATA,
    AIRPORT_ICAO,
    AIRPORTS,
    CODE_ALIASES,
    EntityKind,
)

OURAIRPORTS_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
AR_AERODROMES_URL = (
    "https://ide.transporte.gob.ar/geoserver/idera/ows?service=WFS&version=1.0.0"
    "&request=GetFeature&typeName=idera:aerodromos_helipuertos&maxFeatures=5000"
    "&outputFormat=application%2Fjson"
)
# Same catalog as a 2022 CSV on the CKAN portal. Fallback for when the geoserver cannot be
# reached (it serves an incomplete TLS chain, which HttpClient completes when it can).
AR_AERODROMES_CSV_URL = (
    "https://datos.transporte.gob.ar/dataset/62b3fe5f-ffe6-4d8f-9d59-bfabe75d1ee8/resource/"
    "eb54e49e-9a5a-4614-91f4-526c650d0105/download/aeropuertos_detalle.csv"
)
AR_LATITUDES = (-56.0, -21.0)  # Argentina, used to tell latitude from longitude

OURAIRPORTS_COLUMNS = (
    "ident", "type", "name", "latitude_deg", "longitude_deg", "iso_country",
    "municipality", "icao_code", "iata_code", "gps_code", "local_code",
)  # fmt: skip


def _data_file(name: str) -> bytes:
    return files("skyledger.reference").joinpath("data", name).read_bytes()


def _code(expr: pl.Expr, pattern: str) -> pl.Expr:
    return pl.when(expr.str.contains(pattern)).then(expr)


def _coordinate(column: str, limit: float) -> pl.Expr:
    """Parse a coordinate; out-of-range values (the ANAC catalog has a few with a lost
    decimal point, e.g. '-34315') become null rather than being guessed."""
    value = pl.col(column).cast(pl.Float64, strict=False)
    return pl.when(value.abs() <= limit).then(value)


def ourairports_frame(path: Path) -> pl.DataFrame:
    df = pl.read_csv(path, infer_schema=False)
    missing = [c for c in OURAIRPORTS_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"OurAirports airports.csv is missing columns {missing}")
    return df


def airports_from_ourairports(oa: pl.DataFrame) -> pl.DataFrame:
    icao = pl.coalesce(
        _code(pl.col("icao_code"), AIRPORT_ICAO),
        _code(pl.col("gps_code"), r"^[A-Z]{4}$"),
    )
    return oa.select(
        pl.col("ident").alias("airport_id"),
        icao.alias("icao"),
        _code(pl.col("iata_code"), AIRPORT_IATA).alias("iata"),
        pl.col("name").fill_null(pl.col("ident")),
        pl.col("municipality").alias("city"),
        pl.col("iso_country").alias("country"),
        pl.col("latitude_deg").cast(pl.Float64).alias("latitude"),
        pl.col("longitude_deg").cast(pl.Float64).alias("longitude"),
        pl.col("type").alias("airport_type"),
        pl.lit("ourairports").alias("reference_source"),
    ).filter(pl.col("country").str.contains(r"^[A-Z]{2}$"))


def ar_aerodromes_frame(path: Path) -> pl.DataFrame:
    """ANAC aerodrome catalog, from the WFS GeoJSON or the CKAN CSV, with the GeoJSON's
    property names."""
    if path.suffix == ".csv":
        return _ar_aerodromes_csv(path)
    payload = json.loads(path.read_bytes())
    rows = [f.get("properties", {}) for f in payload.get("features", [])]
    if not rows or "trigrama_a" not in rows[0] or "codigo_oa" not in rows[0]:
        raise ValueError("ANAC aerodromes GeoJSON lacks 'trigrama_a'/'codigo_oa' properties")
    keep = ("denominaci", "trigrama_a", "codigo_oa", "codigo_iat", "lat", "lon", "tipo")
    return pl.DataFrame(
        [{k: (None if r.get(k) is None else str(r.get(k)).strip()) for k in keep} for r in rows],
        schema={k: pl.String for k in keep},
    )


def _ar_aerodromes_csv(path: Path) -> pl.DataFrame:
    df = pl.read_csv(path, separator=";", infer_schema=False)
    needed = ("local", "oaci", "iata", "denominacion", "latitud", "longitud", "tipo")
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise ValueError(f"ANAC aerodromes CSV is missing columns {missing}")
    # The 2022 file has latitude and longitude swapped; check rather than assume.
    median = df["latitud"].cast(pl.Float64, strict=False).median()
    swapped = isinstance(median, float) and not AR_LATITUDES[0] <= median <= AR_LATITUDES[1]
    lat, lon = ("longitud", "latitud") if swapped else ("latitud", "longitud")
    return df.select(
        pl.col("denominacion").alias("denominaci"),
        pl.col("local").alias("trigrama_a"),
        pl.col("oaci").alias("codigo_oa"),
        pl.col("iata").alias("codigo_iat"),
        pl.col(lat).alias("lat"),
        pl.col(lon).alias("lon"),
        "tipo",
    ).with_columns(pl.all().str.strip_chars())


def build_reference(ourairports_csv: Path, ar_aerodromes: Path | None = None) -> Reference:
    oa = ourairports_frame(ourairports_csv)
    airports = airports_from_ourairports(oa)
    aliases: list[pl.DataFrame] = []

    # Argentina: ANAC local trigrams (e.g. AER) -> airport. OurAirports keeps them in
    # local_code; the official ANAC catalog wins when both disagree.
    oa_ar = oa.filter((pl.col("iso_country") == "AR") & pl.col("local_code").is_not_null())
    aliases.append(
        oa_ar.select(
            pl.col("local_code").alias("alias"),
            pl.col("ident").alias("canonical_id"),
            pl.lit("ourairports").alias("reference_source"),
            pl.lit(1).alias("__priority"),
        )
    )
    if ar_aerodromes is not None:
        anac = ar_aerodromes_frame(ar_aerodromes).filter(
            pl.col("trigrama_a").is_not_null() & pl.col("codigo_oa").str.contains(AIRPORT_ICAO)
        )
        known = airports.filter(pl.col("icao").is_not_null()).select("icao", "airport_id")
        anac = anac.join(known, left_on="codigo_oa", right_on="icao", how="left")
        new_airports = (
            anac.filter(pl.col("airport_id").is_null())
            .select(
                pl.col("codigo_oa").alias("airport_id"),
                pl.col("codigo_oa").alias("icao"),
                _code(pl.col("codigo_iat"), AIRPORT_IATA).alias("iata"),
                pl.col("denominaci").fill_null(pl.col("codigo_oa")).alias("name"),
                pl.lit(None, pl.String).alias("city"),
                pl.lit("AR").alias("country"),
                _coordinate("lat", 90).alias("latitude"),
                _coordinate("lon", 180).alias("longitude"),
                pl.col("tipo").alias("airport_type"),
                pl.lit("ar_anac_aerodromos").alias("reference_source"),
            )
            .unique("airport_id", keep="first", maintain_order=True)
        )
        airports = pl.concat([airports, new_airports.select(AIRPORTS.column_names)])
        aliases.append(
            anac.select(
                pl.col("trigrama_a").alias("alias"),
                pl.coalesce("airport_id", "codigo_oa").alias("canonical_id"),
                pl.lit("ar_anac_aerodromos").alias("reference_source"),
                pl.lit(0).alias("__priority"),
            )
        )
    airport_aliases = (
        pl.concat(aliases)
        .with_columns(
            pl.lit("AR").alias("source_country"),
            pl.lit(EntityKind.AIRPORT.value).alias("entity"),
            fold_expr(pl.col("alias")).alias("alias"),
        )
        .sort("__priority", "alias")
        .unique(["source_country", "entity", "alias"], keep="first", maintain_order=True)
        .drop("__priority")
    )

    airlines = pl.read_csv(BytesIO(_data_file("airlines.csv")), infer_schema=False).with_columns(
        _code(pl.col("icao"), AIRLINE_ICAO).alias("icao"),
        _code(pl.col("iata"), AIRLINE_IATA).alias("iata"),
    )
    airline_aliases = pl.read_csv(
        BytesIO(_data_file("airline_aliases.csv")), infer_schema=False
    ).select(
        "source_country",
        pl.lit(EntityKind.AIRLINE.value).alias("entity"),
        fold_expr(pl.col("alias")).alias("alias"),
        "canonical_id",
        pl.lit("curated").alias("reference_source"),
    )
    unknown = airline_aliases.join(
        airlines, left_on="canonical_id", right_on="airline_id", how="anti"
    )
    if len(unknown):
        raise ValueError(
            f"airline_aliases.csv points to unknown airlines: {unknown['canonical_id'].to_list()}"
        )

    all_aliases = pl.concat([airport_aliases.select(CODE_ALIASES.column_names), airline_aliases])
    return Reference.of(
        airports.unique("airport_id", keep="first", maintain_order=True),
        airlines,
        all_aliases,
    )
