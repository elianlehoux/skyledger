"""European Union — Eurostat air passenger routes.

Dataset ``eu_eurostat_routes``: the tables ``avia_par_<cc>``, "Air passenger transport
routes between partner airports and main airports in <country>", one per reporting
country (EU members, EFTA, candidates and, until 2019, the United Kingdom). Each table is
downloaded whole as a gzipped TSV from Eurostat's SDMX API; the list of tables and their
update dates come from Eurostat's table of contents. -> ``route_monthly``.

A row of a table is one airport pair (reporting airport, partner airport; ICAO codes) and
one measure, with one column per period. skyledger reads the monthly columns of:

* ``CAF_PAS_DEP`` / ``_ARR`` — commercial passenger flights -> ``flights``
* ``ST_PAS_DEP`` / ``_ARR`` — passenger seats available -> ``seats``
* ``PAS_BRD_DEP`` / ``_ARR`` — passengers on board -> ``passengers``

A flight between two reporting countries is declared by both. Like Eurostat's own totals,
skyledger keeps the **departure** declaration; an arrival declaration is used only when
the departure airport's country did not report that year. Eurostat publishes no airlines,
cargo, or scheduled/charter split, so those stay null (service ``other``).
"""

from __future__ import annotations

import gzip
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import ClassVar, NamedTuple

import polars as pl

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import ROUTE_MONTHLY, UTC_DATETIME, Market, Service
from skyledger.sources.base import (
    DatasetInfo,
    Normalized,
    Resource,
    Source,
    SourceFormatError,
)

TOC_URL = "https://ec.europa.eu/eurostat/api/dissemination/catalogue/toc/txt?lang=en"
DATA_URL = (
    "https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/{code}"
    "?format=TSV&compressed=true"
)
LANDING_PAGE = "https://ec.europa.eu/eurostat/databrowser/explore/all/transp?subtheme=avia.avia_par"
METADATA = "https://ec.europa.eu/eurostat/cache/metadata/en/avia_pa_esms.htm"

KEY_COLUMN = "freq,unit,tra_meas,airp_pr\\TIME_PERIOD"
MEASURES = {"CAF_PAS": "flights", "ST_PAS": "seats", "PAS_BRD": "passengers"}
_TABLE = re.compile(r"^avia_par_([a-z]{2})$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_VALUE = re.compile(
    r"^(\d+)(?: [a-z]+)?$"
)  # "1234", "1234 b" (flagged); ":" or ": c" (confidential) is missing
_PAIR = re.compile(r"^([A-Z]{2})_([A-Z0-9]{4})_([A-Z]{2})_([A-Z0-9]{4})$")

log = logging.getLogger(__name__)

# Years each country reported its routes, from Eurostat's table of contents (2026-12-04).
# Used to decide whether an arrival is also declared at its departure airport.
REPORTING: dict[str, tuple[int, int]] = {
    "AT": (1993, 2024), "BA": (2021, 2023), "BE": (1993, 2024), "BG": (2007, 2024),
    "CH": (1993, 2024), "CY": (2001, 2024), "DE": (1993, 2024),
    "DK": (1993, 2024), "EE": (2004, 2024), "EL": (1993, 2024), "ES": (1993, 2024),
    "FI": (1997, 2024), "FR": (1993, 2024), "HR": (2008, 2024), "HU": (2002, 2024),
    "IE": (1993, 2024), "IS": (2003, 2024), "IT": (1993, 2024), "LT": (2003, 2024),
    "LU": (1993, 2024), "LV": (2004, 2024), "ME": (2016, 2024), "MK": (2015, 2024),
    "MT": (2001, 2024), "NL": (1993, 2024), "NO": (1999, 2024), "PL": (2004, 2024),
    "PT": (1993, 2024), "RO": (2001, 2024), "RS": (2016, 2024), "SE": (1993, 2024),
    "SI": (2004, 2024), "SK": (2001, 2024), "TR": (2012, 2024), "UK": (1993, 2019),
}  # fmt: skip
# The same countries as ISO 3166 codes (Eurostat writes EL for Greece and UK for the UK).
COVERED_ISO = frozenset({"EL": "GR", "UK": "GB"}.get(cc, cc) for cc in REPORTING)


class TocEntry(NamedTuple):
    updated: str  # "last update of data", e.g. "22.10.2025"
    first_year: int
    last_year: int


def parse_toc(text: str) -> dict[str, TocEntry]:
    """The route tables (``avia_par_xx``) listed in Eurostat's table of contents."""
    tables: dict[str, TocEntry] = {}
    for line in text.splitlines():
        fields = [f.strip().strip('"').strip() for f in line.split("\t")]
        if len(fields) >= 7 and _TABLE.match(fields[1]) and fields[2] == "dataset":
            start, end = fields[5][:4], fields[6][:4]
            if start.isdigit() and end.isdigit():
                tables[fields[1]] = TocEntry(fields[3], int(start), int(end))
    return tables


class EurostatRoutes(Source):
    id = "eu_eurostat"
    country = "EU"
    name = "Eurostat (European Commission)"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="eu_eurostat_routes",
            title="Air passenger transport routes between partner airports and main airports",
            tables=("route_monthly",),
            landing_page=LANDING_PAGE,
            license="CC-BY-4.0",
            attribution="Source: Eurostat, air passenger transport routes (avia_par_*), "
            "licence CC BY 4.0.",
            lag_months=24,
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset != "eu_eurostat_routes":
            raise ValueError(f"unknown dataset {dataset}")
        tables = parse_toc(self.http.get_text(TOC_URL))
        if not tables:
            raise SourceFormatError(TOC_URL, ["no avia_par_* tables in the table of contents"])
        coverage = {
            code.removeprefix("avia_par_").upper(): (e.first_year, e.last_year)
            for code, e in tables.items()
        }
        if coverage != REPORTING:
            # Arrivals are deduplicated with REPORTING; a new country or year changes that.
            log.warning(
                "Eurostat route coverage changed; update REPORTING in eu_eurostat.py: %s",
                sorted(set(coverage.items()) ^ set(REPORTING.items())),
            )
        return [
            Resource(
                key=f"eu_eurostat_routes/{code.removeprefix('avia_par_')}",
                dataset="eu_eurostat_routes",
                url=DATA_URL.format(code=code),
                filename=f"{code}.tsv.gz",
                last_modified=entry.updated,
            )
            for code, entry in sorted(tables.items())
        ]

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        data = path.read_bytes()
        if not data:
            raise SourceFormatError(resource.key, ["the file is empty"])
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError) as exc:
            raise SourceFormatError(resource.key, [f"not a gzip file: {exc}"]) from exc
        try:
            raw = pl.read_csv(data, separator="\t", infer_schema=False)
        except pl.exceptions.ComputeError as exc:
            reason = str(exc).strip().splitlines()[0]
            raise SourceFormatError(resource.key, [f"unreadable TSV: {reason}"]) from exc
        raw = raw.rename({c: c.strip() for c in raw.columns})
        if raw.columns[0] != KEY_COLUMN:
            raise SourceFormatError(
                resource.key, [f"first column is {raw.columns[0]!r}, expected {KEY_COLUMN!r}"]
            )
        months = [c for c in raw.columns[1:] if _MONTH.match(c)]
        if not months:
            raise SourceFormatError(resource.key, ["no monthly columns (YYYY-MM)"])
        keys = raw.get_column(KEY_COLUMN).str.split_exact(",", 3)
        return raw.select(months).with_columns(
            keys.struct.field("field_0").alias("freq"),
            keys.struct.field("field_2").alias("tra_meas"),
            keys.struct.field("field_3").alias("airp_pr"),
        )

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        wanted = [f"{m}_{d}" for m in MEASURES for d in ("DEP", "ARR")]
        rows = raw.filter((pl.col("freq") == "M") & pl.col("tra_meas").is_in(wanted))
        bad_pairs = rows.filter(~pl.col("airp_pr").str.contains(_PAIR.pattern))["airp_pr"]
        if len(bad_pairs):
            raise SourceFormatError(
                key,
                [f"airport pairs not like 'DE_EDDF_ES_LEMD': {bad_pairs.unique()[:5].to_list()}"],
            )
        months = [c for c in raw.columns if _MONTH.match(c)]
        long = rows.unpivot(
            index=["tra_meas", "airp_pr"], on=months, variable_name="period", value_name="raw"
        ).filter(
            pl.col("raw").is_not_null() & ~pl.col("raw").str.strip_chars().str.starts_with(":")
        )
        raw_value = pl.col("raw").str.strip_chars()
        long = long.with_columns(raw_value.str.extract(_VALUE.pattern, 1).alias("value"))
        bad = long.filter(pl.col("value").is_null())["raw"]
        if len(bad):
            raise SourceFormatError(key, [f"unreadable values: {bad.unique()[:5].to_list()}"])

        pair = pl.col("airp_pr").str.extract_groups(_PAIR.pattern)
        measure = pl.col("tra_meas").str.extract(r"^([A-Z_]+)_(?:DEP|ARR)$", 1)
        long = long.with_columns(
            pl.col("period").str.slice(0, 4).cast(pl.Int16).alias("year"),
            pl.col("period").str.slice(5, 2).cast(pl.Int8).alias("month"),
            pl.col("value").cast(pl.Int64),
            measure.replace_strict(MEASURES, return_dtype=pl.String).alias("measure"),
            pl.col("tra_meas").str.ends_with("_DEP").alias("departure"),
            pair.struct.field("1").alias("reporter_country"),
            pair.struct.field("2").alias("reporter"),
            pair.struct.field("3").alias("partner_country"),
            pair.struct.field("4").alias("partner"),
        )
        if self.min_year is not None:
            long = long.filter(pl.col("year") >= self.min_year)
        wide = long.pivot(
            on="measure",
            index=["year", "month", "departure", "reporter_country", "reporter",
                   "partner_country", "partner"],
            values="value",
            aggregate_function="sum",
        )  # fmt: skip
        for column in MEASURES.values():
            if column not in wide.columns:
                wide = wide.with_columns(pl.lit(None, pl.Int64).alias(column))

        # Keep departures; keep an arrival only if the departure country did not report.
        reported = pl.lit(False)
        for cc, (first, last) in REPORTING.items():
            reported = reported | (
                (pl.col("partner_country") == cc) & pl.col("year").is_between(first, last)
            )
        wide = wide.filter(pl.col("departure") | ~reported)
        dep = pl.col("departure")
        # Airports are kept as Eurostat writes them, country first ("FR_LFSB"): Basel-Mulhouse
        # is published twice, as its French (FR_LFSB) and Swiss (CH_LFSB) sectors, which are
        # different flights. origin_icao / destination_icao hold the plain ICAO code.
        reporter = pl.concat_str("reporter_country", pl.lit("_"), "reporter")
        partner = pl.concat_str("partner_country", pl.lit("_"), "partner")
        out = wide.select(
            "year",
            "month",
            pl.when(dep).then(reporter).otherwise(partner).alias("origin_source"),
            pl.when(dep).then(partner).otherwise(reporter).alias("destination_source"),
            pl.when(pl.col("reporter_country") == pl.col("partner_country"))
            .then(pl.lit(Market.DOMESTIC.value))
            .otherwise(pl.lit(Market.INTERNATIONAL.value))
            .alias("market"),
            *MEASURES.values(),
        )
        # One row per airport pair and month (guards against a pair published twice).
        known_sum = [
            pl.when(pl.col(c).is_null().all()).then(None).otherwise(pl.col(c).sum()).alias(c)
            for c in MEASURES.values()
        ]
        out = out.group_by(
            "year", "month", "origin_source", "destination_source", "market", maintain_order=True
        ).agg(known_sum)
        out = out.with_columns(
            pl.lit("").alias("airline_source"),
            pl.lit(Service.OTHER.value).alias("service"),
            pl.lit("").alias("service_raw"),
            pl.lit(None, pl.Int64).alias("passengers_paid"),
            pl.lit(None, pl.Float64).alias("cargo_kg"),
            pl.lit(None, pl.Float64).alias("mail_kg"),
            pl.lit(None, pl.Float64).alias("distance_flown_km"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.lit(False).alias("is_provisional"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        )
        out = reference.resolve_airlines(out, country=self.country, codes=AirlineCodes.ICAO)
        for prefix in ("origin", "destination"):
            published = f"{prefix}_source"
            out = (
                out.rename({published: "__published"})
                .with_columns(pl.col("__published").str.slice(3).alias(published))
                .pipe(
                    reference.resolve_airports,
                    prefix,
                    country=self.country,
                    codes=AirportCodes.ICAO,
                )
                .drop(published)
                .rename({"__published": published})
            )
        out = reference.add_distance(out).select(ROUTE_MONTHLY.column_names)
        return Normalized({"route_monthly": out.sort("year", "month", "origin_source")})
