"""Argentina — ANAC (Administración Nacional de Aviación Civil).

Dataset ``ar_anac_movements``: "Aterrizajes y despegues procesados por ANAC", one CSV per
year on the Transport ministry's CKAN portal. Each row is one landing or take-off at an
Argentine airport, in UTC. -> ``movements`` (as published) and ``route_monthly`` (derived).

Deriving routes: a domestic flight is recorded twice (take-off and landing), so only
domestic take-offs are counted. International flights have one Argentine movement each:
take-offs are outbound, landings inbound. This source has no seats, cargo, mail or flight
numbers; those stay null.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote, urlparse

import polars as pl

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import MOVEMENTS, ROUTE_MONTHLY, UTC_DATETIME, Market, MovementType, Service
from skyledger.sources.base import (
    DatasetInfo,
    Normalized,
    Resource,
    Source,
    SourceFormatError,
    blank_to_null,
    map_labels,
    parse_count,
    parse_decimal,
    read_delimited,
    safe_filename,
    stable_hash,
)

CKAN_API = "https://datos.transporte.gob.ar/api/3/action/package_show"
PACKAGE_ID = "21038a1a-c3c7-4494-b76a-3a2a8fbb83b5"
LANDING_PAGE = (
    "https://datos.gob.ar/dataset/"
    "aterrizajes-y-despegues-procesados-por-la-administracion-nacional-de-aviacion-civil-anac"
)

COLUMNS = (
    "Fecha UTC", "Hora UTC", "Clase de Vuelo (todos los vuelos)", "Clasificación Vuelo",
    "Tipo de Movimiento", "Aeropuerto", "Origen / Destino", "Aerolinea Nombre", "Aeronave",
    "Pasajeros", "PAX", "Calidad dato",
)  # fmt: skip
OPTIONAL_COLUMNS = ("Matrícula",)  # added in the 2026 file

CLASE = {
    "Regular": Service.SCHEDULED,
    "No Regular": Service.NON_SCHEDULED,
    "Vuelo Privado con Matrícula Nacional": Service.GENERAL_AVIATION,
    "Vuelo Privado con Matrícula Extranjera": Service.GENERAL_AVIATION,
    "Vuelo Escuela": Service.TRAINING,
    "Vuelo de Adiestramiento": Service.TRAINING,
    "Vuelo Oficial Nacional": Service.STATE,
    "Vuelo Oficial Extranjero": Service.STATE,
    "Trabajo Aéreo": Service.AERIAL_WORK,
}
CLASIFICACION = {"Doméstico": Market.DOMESTIC, "Internacional": Market.INTERNATIONAL}
MOVIMIENTO = {"Despegue": MovementType.TAKEOFF, "Aterrizaje": MovementType.LANDING}
CALIDAD = {"DEFINITIVO": "false", "PROVISORIO": "true"}

_YEAR_IN_NAME = re.compile(r"(?:año|ano)\s+(\d{4})", re.IGNORECASE)


class ArgentinaANAC(Source):
    id = "ar_anac"
    country = "AR"
    name = "ANAC Argentina"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="ar_anac_movements",
            title="Aterrizajes y despegues procesados por ANAC",
            tables=("movements", "route_monthly"),
            landing_page=LANDING_PAGE,
            license="CC-BY-4.0",
            attribution="Fuente: Administración Nacional de Aviación Civil (ANAC) vía "
            "Secretaría de Transporte (datos.transporte.gob.ar), licencia CC-BY 4.0.",
            lag_months=2,
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset != "ar_anac_movements":
            raise ValueError(f"unknown dataset {dataset}")
        try:
            payload = self.http.get_json(CKAN_API, params={"id": PACKAGE_ID})
        except ValueError as exc:  # the portal answered, but not with JSON
            raise SourceFormatError(CKAN_API, [f"the CKAN API answer is not JSON: {exc}"]) from exc
        if not isinstance(payload, dict) or not payload.get("success"):
            error = payload.get("error") if isinstance(payload, dict) else payload
            raise SourceFormatError(CKAN_API, [f"CKAN error: {error}"])
        result = payload.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("resources"), list):
            raise SourceFormatError(CKAN_API, ["no 'result' with a 'resources' list"])
        resources = []
        for item in result["resources"]:
            match = _YEAR_IN_NAME.search(item.get("name") or "")
            if not match or (item.get("format") or "").upper() != "CSV":
                continue
            year = int(match.group(1))
            if not self._keep_year(year):
                continue
            url = item["url"]
            resources.append(
                Resource(
                    key=f"ar_anac_movements/{year}",
                    dataset="ar_anac_movements",
                    url=url,
                    filename=safe_filename(unquote(urlparse(url).path), f"{year}.csv"),
                    year=year,
                    last_modified=item.get("last_modified") or item.get("metadata_modified"),
                    size=int(item["size"]) if item.get("size") else None,
                )
            )
        if not resources:
            raise SourceFormatError(CKAN_API, ["no yearly CSV resources in the CKAN package"])
        return sorted(resources, key=lambda r: r.key)

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        return read_delimited(
            path.read_bytes(),
            resource=resource.key,
            encoding="utf-8-sig",
            expected=COLUMNS,
            optional=OPTIONAL_COLUMNS,
        )

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        df = map_labels(
            raw, "Clase de Vuelo (todos los vuelos)", CLASE, resource=key, alias="service"
        )
        df = map_labels(df, "Clasificación Vuelo", CLASIFICACION, resource=key, alias="market")
        df = map_labels(df, "Tipo de Movimiento", MOVIMIENTO, resource=key, alias="movement_type")
        df = map_labels(df, "Calidad dato", CALIDAD, resource=key, alias="__provisional")

        when = (pl.col("Fecha UTC") + " " + pl.col("Hora UTC")).str.strptime(
            pl.Datetime("us"), "%d/%m/%Y %H:%M", strict=False
        )
        df = df.with_columns(
            when.dt.replace_time_zone("UTC").cast(UTC_DATETIME).alias("movement_time_utc")
        )
        bad = df.filter(pl.col("movement_time_utc").is_null())
        if bad.height:
            sample = bad.select(pl.col("Fecha UTC") + " " + pl.col("Hora UTC")).to_series()
            raise SourceFormatError(key, [f"unparseable date/time: {sample.head(5).to_list()}"])

        # Identical raw rows are kept (they can be genuine distinct movements); the id
        # includes the occurrence number so it stays unique and stable between runs.
        row_text = pl.concat_str([pl.col(c).fill_null("") for c in raw.columns], separator="\x1f")
        occurrence = pl.int_range(pl.len()).over(row_text).cast(pl.String)
        registration = (
            blank_to_null(pl.col("Matrícula"), "0")
            if "Matrícula" in df.columns
            else pl.lit(None, pl.String)
        )
        airline = pl.col("Aerolinea Nombre").fill_null("")
        movements = df.with_columns(
            stable_hash(pl.lit(resource.dataset), row_text, occurrence).alias("movement_id"),
            pl.col("movement_time_utc").dt.year().cast(pl.Int16).alias("year"),
            pl.col("movement_time_utc").dt.month().cast(pl.Int8).alias("month"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.col("Aeropuerto").fill_null("").alias("airport_source"),
            blank_to_null(pl.col("Origen / Destino")).alias("other_airport_source"),
            pl.col("Clase de Vuelo (todos los vuelos)").alias("service_raw"),
            airline.alias("airline_source"),
            blank_to_null(airline, "0").alias("__name"),
            blank_to_null(pl.col("Aeronave"), "0").alias("aircraft_type"),
            registration.alias("registration"),
            parse_count("Pasajeros", resource=key, df=df).alias("passengers"),
            parse_decimal("PAX", resource=key, df=df).alias("boarding_passes"),
            (pl.col("__provisional") == "true").alias("is_provisional"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        )
        for prefix in ("airport", "other_airport"):
            movements = reference.resolve_airports(
                movements, prefix, country=self.country, codes=AirportCodes.ALIAS_THEN_ICAO
            )
        movements = reference.resolve_airlines(
            movements, country=self.country, codes=AirlineCodes.NAME, name_column="__name"
        ).select(MOVEMENTS.column_names)

        routes, without_other_end = derive_routes(movements, reference)
        return Normalized(
            {"movements": movements, "route_monthly": routes},
            {
                "rows_outside_resource_year": movements.filter(
                    pl.col("year") != resource.year
                ).height,
                "route_movements_without_other_end": without_other_end,
            },
        )


def derive_routes(movements: pl.DataFrame, reference: Reference) -> tuple[pl.DataFrame, int]:
    """Aggregate movements into ``route_monthly`` (see module docstring for the rules)."""
    takeoff = pl.col("movement_type") == MovementType.TAKEOFF.value
    counted = movements.filter(takeoff | (pl.col("market") == Market.INTERNATIONAL.value))

    def end(here: str, there: str, suffix: str) -> pl.Expr:
        return (
            pl.when(takeoff).then(pl.col(f"{here}_{suffix}")).otherwise(pl.col(f"{there}_{suffix}"))
        )

    ends = ("source", "icao", "iata")
    counted = counted.with_columns(
        *(end("airport", "other_airport", s).alias(f"origin_{s}") for s in ends),
        *(end("other_airport", "airport", s).alias(f"destination_{s}") for s in ends),
    )
    complete = counted.filter(
        pl.col("origin_source").is_not_null() & pl.col("destination_source").is_not_null()
    )
    keys = [
        "year", "month", "source_country", "source_dataset", "airline_source",
        "origin_source", "destination_source", "market", "service", "service_raw",
    ]  # fmt: skip
    routes = complete.group_by(keys, maintain_order=True).agg(
        pl.col("airline_icao", "airline_iata", "airline_name").first(),
        pl.col("origin_icao", "origin_iata", "destination_icao", "destination_iata").first(),
        pl.len().cast(pl.Int64).alias("flights"),
        pl.when(pl.col("passengers").is_not_null().any())
        .then(pl.col("passengers").sum())
        .alias("passengers"),
        pl.col("is_provisional").any(),
        pl.col("ingested_at").max(),
    )
    routes = routes.with_columns(
        pl.lit(None, pl.Int64).alias("seats"),
        pl.lit(None, pl.Int64).alias("passengers_paid"),
        pl.lit(None, pl.Float64).alias("cargo_kg"),
        pl.lit(None, pl.Float64).alias("mail_kg"),
        pl.lit(None, pl.Float64).alias("distance_flown_km"),
    )
    routes = reference.add_distance(routes).select(ROUTE_MONTHLY.column_names)
    return routes, counted.height - complete.height
