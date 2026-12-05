"""Chile — JAC (Junta de Aeronáutica Civil).

Dataset ``cl_jac_traffic``: "Tráfico Aéreo", two semicolon-separated UTF-8 CSV files on
datos.gob.cl (CKAN), documented at https://jac-mtt.github.io/jac-docs/:

* ``trafico.csv`` — "Tráfico Aéreo Mensual", January 2022 to the latest month, updated
  around the 20th of each month.
* ``trafico_historico.csv`` — "Tráfico Aéreo Mensual Histórico", 1984 onwards, updated
  once a year. It overlaps the monthly file from 2022, when JAC reprocessed the series,
  so only its years before 2022 are used.

Each row is one airline's traffic on one flight stage (``ORIG_1`` -> ``DEST_1``, IATA codes)
in a month. -> ``route_monthly``. JAC publishes paying (``PASAJEROS``) and free
(``PAX_LIB``) passengers, total cargo in tonnes and mail in kg; it publishes no flights,
seats or service type, so those stay null (service ``other``).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

import polars as pl

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import ROUTE_MONTHLY, UTC_DATETIME, Service
from skyledger.sources.base import (
    DatasetInfo,
    Normalized,
    Resource,
    Source,
    SourceFormatError,
    map_labels,
    parse_count,
    parse_decimal,
    read_delimited,
)

CKAN_API = "https://datos.gob.cl/api/3/action/package_show"
PACKAGE_ID = "trafico-aereo"
LANDING_PAGE = "https://datos.gob.cl/dataset/trafico-aereo"
DOCS = "https://jac-mtt.github.io/jac-docs/docs/series/trafico-aereo/"

# Files of the package, by the name in their download URL.
FILES = {"trafico.csv": "current", "trafico_historico.csv": "historic"}
CURRENT_FROM = 2022  # first year of the monthly file (JAC reprocessed the series from here)

COLUMNS = (
    "Año", "Mes", "Cod_Operador", "Operador", "Grupo",
    "ORIG_1", "DEST_1", "ORIG_1_N", "DEST_1_N", "ORIG_1_PAIS", "DEST_1_PAIS",
    "ORIG_2", "DEST_2", "ORIG_2_N", "DEST_2_N", "ORIG_2_PAIS", "DEST_2_PAIS",
    "OPER_2", "NAC", "PAX_LIB", "PASAJEROS", "CAR_LIB", "CARGA (Ton)", "CORREO", "Distancia",
)  # fmt: skip

NAC = {"NACIONAL": "domestic", "INTERNACIONAL": "international"}
KEY = ("year", "month", "airline_source", "origin_source", "destination_source", "market")


class ChileJAC(Source):
    id = "cl_jac"
    country = "CL"
    name = "Junta de Aeronáutica Civil (JAC) Chile"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="cl_jac_traffic",
            title="Tráfico Aéreo (mensual e histórico)",
            tables=("route_monthly",),
            landing_page=LANDING_PAGE,
            license="CC0-1.0",
            attribution="Fuente: Junta de Aeronáutica Civil (JAC), Chile — Tráfico Aéreo, "
            "datos.gob.cl, licencia CC0.",
            lag_months=2,
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset != "cl_jac_traffic":
            raise ValueError(f"unknown dataset {dataset}")
        try:
            payload = self.http.get_json(CKAN_API, params={"id": PACKAGE_ID})
        except ValueError as exc:
            raise SourceFormatError(CKAN_API, [f"the CKAN API answer is not JSON: {exc}"]) from exc
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict) or not isinstance(result.get("resources"), list):
            raise SourceFormatError(CKAN_API, ["no 'result' with a 'resources' list"])
        seen: set[str] = set()
        resources: list[Resource] = []
        for item in result["resources"]:
            url = item.get("url") or ""
            filename = urlparse(url).path.rsplit("/", 1)[-1]
            part = FILES.get(filename)
            if part is None or (item.get("format") or "").upper() != "CSV":
                continue
            seen.add(part)
            if part == "historic" and self.min_year is not None and self.min_year >= CURRENT_FROM:
                continue  # only years before CURRENT_FROM are read from it
            resources.append(Resource(
                key=f"cl_jac_traffic/{part}",
                dataset="cl_jac_traffic",
                url=url,
                filename=filename,
                last_modified=item.get("last_modified") or item.get("metadata_modified"),
                size=int(item["size"]) if item.get("size") else None,
            ))  # fmt: skip
        missing = sorted(set(FILES.values()) - seen)
        if missing:
            raise SourceFormatError(
                CKAN_API, [f"no CSV resource for {missing}; expected files {sorted(FILES)}"]
            )
        return resources

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        return read_delimited(
            path.read_bytes(), resource=resource.key, encoding="utf-8-sig", expected=COLUMNS
        )

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        df = map_labels(raw, "NAC", NAC, resource=key, alias="market")
        cnt = {
            c: parse_count(c, resource=key, df=df) for c in ("Año", "Mes", "PASAJEROS", "PAX_LIB")
        }
        num = {c: parse_decimal(c, resource=key, df=df) for c in ("CARGA (Ton)", "CORREO")}
        rows = pl.DataFrame(
            {
                "year": cnt["Año"].cast(pl.Int16),
                "month": cnt["Mes"].cast(pl.Int8),
                "airline_source": df["Cod_Operador"].fill_null(""),
                "__name": df["Operador"],
                "origin_source": df["ORIG_1"].fill_null(""),
                "destination_source": df["DEST_1"].fill_null(""),
                "market": df["market"],
                "passengers_paid": cnt["PASAJEROS"],
                "__free": cnt["PAX_LIB"],
                "cargo_kg": num["CARGA (Ton)"] * 1000,
                "mail_kg": num["CORREO"],
            }
        )
        first = rows.select(pl.col("year").min().cast(pl.Int64)).item()
        if resource.key.endswith("/current") and first != CURRENT_FROM:
            raise SourceFormatError(
                key,
                [f"the monthly file starts in {first}, not {CURRENT_FROM}: "
                 "revise which years come from the historical file"],
            )  # fmt: skip
        if resource.key.endswith("/historic"):
            rows = rows.filter(pl.col("year") < CURRENT_FROM)
        if self.min_year is not None:
            rows = rows.filter(pl.col("year") >= self.min_year)

        # JAC splits one stage over several rows (e.g. passengers and cargo apart, or under
        # two operator names with the same code): add them up, as published.
        def known_sum(column: str) -> pl.Expr:
            col = pl.col(column)
            return pl.when(col.is_not_null().any()).then(col.sum()).alias(column)

        out = rows.group_by(KEY, maintain_order=True).agg(
            pl.col("__name").first(),
            known_sum("passengers_paid"),
            # free passengers are blank in many rows before 2020: then the total is unknown
            pl.when(pl.col("__free").is_null().any())
            .then(None)
            .otherwise(pl.col("__free").sum())
            .alias("__free"),
            known_sum("cargo_kg"),
            known_sum("mail_kg"),
        )
        out = out.with_columns(
            (pl.col("passengers_paid") + pl.col("__free")).alias("passengers"),
            # A negative total is a correction entry (one in 2024-12): not a quantity carried.
            pl.when(pl.col("cargo_kg") >= 0).then(pl.col("cargo_kg").round(3)).alias("cargo_kg"),
            pl.when(pl.col("mail_kg") >= 0).then(pl.col("mail_kg")).alias("mail_kg"),
            pl.lit(Service.OTHER.value).alias("service"),
            pl.lit("").alias("service_raw"),
            pl.lit(None, pl.Int64).alias("flights"),
            pl.lit(None, pl.Int64).alias("seats"),
            pl.lit(None, pl.Float64).alias("distance_flown_km"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.lit(False).alias("is_provisional"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        )
        out = reference.resolve_airlines(
            out, country=self.country, codes=AirlineCodes.IATA, name_column="__name"
        )
        for prefix in ("origin", "destination"):
            out = reference.resolve_airports(
                out, prefix, country=self.country, codes=AirportCodes.IATA
            )
        out = reference.add_distance(out).select(ROUTE_MONTHLY.column_names)
        return Normalized({"route_monthly": out})
