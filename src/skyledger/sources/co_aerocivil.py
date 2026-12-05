"""Colombia — Aerocivil (Unidad Administrativa Especial de Aeronáutica Civil).

Dataset ``co_aerocivil_traffic``: "Transporte Aéreo - Tráfico por Equipo (Colombia)", on
datos.gov.co (Socrata id ``djjf-g4q4``), from 2020, updated quarterly. Each row is one
airline's monthly traffic on one airport pair (IATA codes) with one aircraft type; rows
are added up over aircraft types. -> ``route_monthly``.

One CSV per year is fetched from the Socrata API (``$where=a_o='YYYY'``).

Aerocivil counts **paying passengers only** (``pasajeros_a_bordo``), so ``passengers``
(paying + free) stays null and the figure goes to ``passengers_paid``. Cargo and mail
are published as one figure (``carga_correo_a_bordo_kg``), so ``cargo_kg`` and
``mail_kg`` stay null. Small airfields have Aerocivil's own codes (e.g. ``9CU``); they are
not IATA codes and stay unresolved.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlencode

import httpx
import polars as pl

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import ROUTE_MONTHLY, UTC_DATETIME, Market, Service
from skyledger.sources.base import (
    DatasetInfo,
    Normalized,
    Resource,
    Source,
    SourceFormatError,
    map_labels,
    parse_count,
    read_delimited,
)

DATASET_ID = "djjf-g4q4"
RESOURCE = f"https://www.datos.gov.co/resource/{DATASET_ID}"
LANDING_PAGE = f"https://www.datos.gov.co/d/{DATASET_ID}"
ROW_LIMIT = 1_000_000  # far above a year's ~40 000 rows; reaching it means truncation

COLUMNS = (
    "a_o", "mes", "sigla_empresa", "nombre",
    "origen", "nombre_origen", "ciudad_origen", "departamento_origen", "pais_origen",
    "continente_origen",
    "destino", "nombre_destino", "ciudad_destino", "departamento_destino", "pais_destino",
    "continente_destino",
    "tipo_de_equipo", "tipo_vuelo", "tr_fico", "n_mero_de_vuelos", "horas_bloque",
    "sillas_ofrecidas", "pasajeros_a_bordo", "pasajeros_tr_nsito", "carga_ofrecida_kg",
    "carga_correo_a_bordo_kg", "carga_tr_nsito_kg",
)  # fmt: skip

# Labels as documented in the dataset's column descriptions.
TRAFICO = {  # N: Nacional, I: Internacional, E: Especial (abroad, not touching Colombia)
    "N": Market.DOMESTIC,
    "I": Market.INTERNATIONAL,
    "E": Market.INTERNATIONAL,
}
TIPO_VUELO = {  # R: Regular, N: No Regular, C: Charter, T: Taxi Aéreo, A: Adicional
    "R": Service.SCHEDULED,
    "N": Service.NON_SCHEDULED,
    "C": Service.NON_SCHEDULED,
    "T": Service.NON_SCHEDULED,
    "A": Service.OTHER,
}
KEY = (
    "year", "month", "airline_source", "origin_source", "destination_source",
    "market", "service", "service_raw",
)  # fmt: skip


def url(query: dict[str, str], fmt: str = "csv") -> str:
    """A Socrata API URL, written exactly as httpx sends it (so caches and tests match)."""
    return str(httpx.URL(f"{RESOURCE}.{fmt}?{urlencode(query)}"))


def years_url() -> str:
    return url({"$select": "a_o", "$group": "a_o", "$order": "a_o"}, fmt="json")


def year_url(year: int) -> str:
    return url({"$where": f"a_o='{year}'", "$order": ":id", "$limit": str(ROW_LIMIT)})


class ColombiaAerocivil(Source):
    id = "co_aerocivil"
    country = "CO"
    name = "Aeronáutica Civil de Colombia (Aerocivil)"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="co_aerocivil_traffic",
            title="Transporte Aéreo - Tráfico por Equipo (Colombia)",
            tables=("route_monthly",),
            landing_page=LANDING_PAGE,
            license="CC-BY-SA-4.0",
            attribution="Fuente: Unidad Administrativa Especial de Aeronáutica Civil "
            "(Aerocivil), Colombia — Tráfico por Equipo, datos.gov.co, licencia CC BY-SA 4.0.",
            lag_months=3,
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset != "co_aerocivil_traffic":
            raise ValueError(f"unknown dataset {dataset}")
        listing = years_url()
        try:
            payload = self.http.get_json(listing)
        except ValueError as exc:
            raise SourceFormatError(listing, [f"the API answer is not JSON: {exc}"]) from exc
        if not isinstance(payload, list):
            raise SourceFormatError(listing, [f"expected a list of years, got {payload!r:.200}"])
        years = sorted(
            int(row["a_o"])
            for row in payload
            if isinstance(row, dict) and str(row.get("a_o", "")).isdigit()
        )
        if not years:
            raise SourceFormatError(listing, ["no years listed (column 'a_o' renamed?)"])
        resources = []
        for year in (y for y in years if self._keep_year(y)):
            link = year_url(year)
            head = self.http.head(link)
            resources.append(
                Resource(
                    key=f"co_aerocivil_traffic/{year}",
                    dataset="co_aerocivil_traffic",
                    url=link,
                    filename=f"{year}.csv",
                    year=year,
                    etag=head.headers.get("etag"),
                    last_modified=head.headers.get("last-modified"),
                )
            )
        return resources

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        raw = read_delimited(
            path.read_bytes(),
            resource=resource.key,
            encoding="utf-8-sig",
            expected=COLUMNS,
            separator=",",
        )
        if raw.height >= ROW_LIMIT:
            raise SourceFormatError(resource.key, [f"{raw.height} rows: the API cut the year"])
        return raw

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        df = map_labels(raw, "tr_fico", TRAFICO, resource=key, alias="market")
        df = map_labels(df, "tipo_vuelo", TIPO_VUELO, resource=key, alias="service")
        cnt = {
            c: parse_count(c, resource=key, df=df)
            for c in ("a_o", "mes", "n_mero_de_vuelos", "sillas_ofrecidas", "pasajeros_a_bordo")
        }
        rows = pl.DataFrame(
            {
                "year": cnt["a_o"].cast(pl.Int16),
                "month": cnt["mes"].cast(pl.Int8),
                "airline_source": df["sigla_empresa"].fill_null(""),
                "__name": df["nombre"],
                "origin_source": df["origen"].fill_null(""),
                "destination_source": df["destino"].fill_null(""),
                "market": df["market"],
                "service": df["service"],
                "service_raw": df["tipo_vuelo"].fill_null(""),
                "flights": cnt["n_mero_de_vuelos"],
                "seats": cnt["sillas_ofrecidas"],
                "passengers_paid": cnt["pasajeros_a_bordo"],
            }
        )
        if resource.year is not None:
            wrong = rows.filter(pl.col("year") != resource.year).height
            if wrong:
                raise SourceFormatError(key, [f"{wrong} rows have a_o != {resource.year}"])

        def known_sum(column: str) -> pl.Expr:
            col = pl.col(column)
            return pl.when(col.is_not_null().any()).then(col.sum()).alias(column)

        out = rows.group_by(KEY, maintain_order=True).agg(
            pl.col("__name").first(),
            known_sum("flights"),
            known_sum("seats"),
            known_sum("passengers_paid"),
        )
        out = out.with_columns(
            pl.lit(None, pl.Int64).alias("passengers"),
            pl.lit(None, pl.Float64).alias("cargo_kg"),
            pl.lit(None, pl.Float64).alias("mail_kg"),
            pl.lit(None, pl.Float64).alias("distance_flown_km"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.lit(False).alias("is_provisional"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        )
        out = reference.resolve_airlines(
            out, country=self.country, codes=AirlineCodes.ICAO, name_column="__name"
        )
        for prefix in ("origin", "destination"):
            out = reference.resolve_airports(
                out, prefix, country=self.country, codes=AirportCodes.IATA
            )
        out = reference.add_distance(out).select(ROUTE_MONTHLY.column_names)
        return Normalized({"route_monthly": out})
