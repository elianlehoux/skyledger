"""United States — BTS Air Carrier Statistics, T-100 Segment (All Carriers).

Dataset ``us_bts_t100``: every non-stop segment flown by U.S. and foreign carriers with at
least one end in the United States, per month, carrier, airport pair and service class,
with departures, seats, passengers, freight and mail. -> ``route_monthly``.

TranStats has no file listing: a year is downloaded by posting its download form
(``DL_SelectFields.aspx``) back with the fields wanted, as a browser does. The form page
also says which month is the latest published ("Latest Available Data: August 2026").

* ``CLASS`` follows BTS's lookup table ``L_SERVICE_CLASS``: ``A``, ``C``, ``E``, ``F``, ``G``
  and ``K`` are scheduled services, ``L``, ``N``, ``P``, ``Q``, ``R`` and ``V``
  non-scheduled ones, ``H`` non-revenue, ``Z`` "all service". ``service_raw`` keeps the
  letter.
* ``FREIGHT`` and ``MAIL`` are in pounds; skyledger converts them to kilograms.
* One row per aircraft type: rows of the same month, carrier, airport pair and class are
  added up.
"""

from __future__ import annotations

import hashlib
import html
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import polars as pl

from skyledger.http import Downloaded, DownloadError
from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import AIRLINE_IATA, ROUTE_MONTHLY, UTC_DATETIME, Market, Service
from skyledger.sources.base import (
    DatasetInfo,
    Normalized,
    Resource,
    Source,
    SourceFormatError,
    map_labels,
)

FORM_URL = (
    "https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45"
)
LANDING_PAGE = "https://www.transtats.bts.gov/Fields.asp?gnoyr_VQ=FMG"
POUND_KG = 0.45359237

FIELDS = (
    "YEAR", "MONTH", "UNIQUE_CARRIER", "UNIQUE_CARRIER_NAME", "ORIGIN", "ORIGIN_COUNTRY",
    "DEST", "DEST_COUNTRY", "CLASS", "DEPARTURES_PERFORMED", "SEATS", "PASSENGERS",
    "FREIGHT", "MAIL",
)  # fmt: skip
MEASURES = {
    "DEPARTURES_PERFORMED": "flights",
    "SEATS": "seats",
    "PASSENGERS": "passengers",
    "FREIGHT": "cargo_kg",
    "MAIL": "mail_kg",
}
# BTS lookup table L_SERVICE_CLASS (Download_Lookup.asp?Y11x72=Y_fReiVPR_PYNff)
SERVICE_CLASS = {
    "A": Service.SCHEDULED,  # scheduled first class passenger/cargo
    "C": Service.SCHEDULED,  # scheduled coach passenger/cargo
    "E": Service.SCHEDULED,  # scheduled mixed first class and coach
    "F": Service.SCHEDULED,  # scheduled passenger/cargo
    "G": Service.SCHEDULED,  # scheduled all cargo
    "K": Service.SCHEDULED,  # scheduled service (F+G)
    "H": Service.NON_REVENUE,  # humane reason, non-revenue
    "L": Service.NON_SCHEDULED,  # non-scheduled civilian passenger/cargo
    "N": Service.NON_SCHEDULED,  # non-scheduled military passenger/cargo
    "P": Service.NON_SCHEDULED,  # non-scheduled civilian all cargo
    "Q": Service.NON_SCHEDULED,  # non-scheduled services other than charter
    "R": Service.NON_SCHEDULED,  # non-scheduled military all cargo
    "V": Service.NON_SCHEDULED,  # non-scheduled service (L+N+P+R, or L+P+Q)
    "Z": Service.OTHER,  # all service (K+V)
}
_HIDDEN = re.compile(r'<input type="hidden" name="(__\w+)" id="\1" value="([^"]*)"')
_YEAR_SELECT = re.compile(r'<select name="cboYear".*?</select>', re.S)
_OPTION = re.compile(r'<option[^>]*value="(\d{4})"')
_LATEST = re.compile(r"Latest Available Data:\s*([A-Za-z]+)\s+(\d{4})")


class Form:
    """What skyledger reads from the download form page."""

    def __init__(self, page: str) -> None:
        self.hidden = [(name, html.unescape(value)) for name, value in _HIDDEN.findall(page)]
        select = _YEAR_SELECT.search(page)
        self.years = sorted({int(y) for y in _OPTION.findall(select.group(0))}) if select else []
        latest = _LATEST.search(page)
        self.latest = f"{latest.group(1)} {latest.group(2)}" if latest else None
        self.latest_year = int(latest.group(2)) if latest else None
        problems = []
        if not any(name == "__VIEWSTATE" for name, _ in self.hidden):
            problems.append("no __VIEWSTATE in the download form")
        if not self.years:
            problems.append("no years in the cboYear list")
        if self.latest is None:
            problems.append("no 'Latest Available Data' line")
        if problems:
            raise SourceFormatError(FORM_URL, problems)

    def request(self, year: int) -> list[tuple[str, str]]:
        data = [*self.hidden, ("__EVENTTARGET", ""), ("__EVENTARGUMENT", "")]
        data += [("cboGeography", "All"), ("cboYear", str(year)), ("cboPeriod", "All")]
        data += [(name, "on") for name in FIELDS]
        return [*data, ("btnDownload", "Download")]


class UnitedStatesBTS(Source):
    id = "us_bts"
    country = "US"
    name = "Bureau of Transportation Statistics (BTS), U.S. DOT"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="us_bts_t100",
            title="Air Carrier Statistics, T-100 Segment (All Carriers)",
            tables=("route_monthly",),
            landing_page=LANDING_PAGE,
            license="Public domain (U.S. Government work)",
            attribution="Source: U.S. Department of Transportation, Bureau of Transportation "
            "Statistics, T-100 Segment (All Carriers).",
            lag_months=4,
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset != "us_bts_t100":
            raise ValueError(f"unknown dataset {dataset}")
        form = Form(self.http.get_text(FORM_URL))
        assert form.latest_year is not None
        resources = []
        for year in form.years:
            if not self._keep_year(year) or year > form.latest_year:
                continue
            # BTS revises recent months; older years are settled and only refetched by --force.
            recent = year >= form.latest_year - 1
            resources.append(
                Resource(
                    key=f"us_bts_t100/{year}",
                    dataset=dataset,
                    url=f"{FORM_URL}#cboYear={year}",
                    filename=f"T_T100_SEGMENT_ALL_CARRIER_{year}.zip",
                    year=year,
                    last_modified=f"through {form.latest}" if recent else "settled",
                )
            )
        return resources

    def download(self, resource: Resource, cache_dir: Path) -> Downloaded:
        dest = cache_dir / resource.key / resource.filename
        if not dest.resolve().is_relative_to((cache_dir / resource.key).resolve()):
            raise ValueError(f"{resource.key}: download path escapes the cache: {dest}")
        assert resource.year is not None
        form = Form(self.http.get_text(FORM_URL))
        response = self.http.post_form(
            FORM_URL, form.request(resource.year), headers={"referer": FORM_URL}
        )
        body = response.content
        if not body.startswith(b"PK"):
            kind = response.headers.get("content-type", "?")
            raise DownloadError(resource.url, f"expected a zip file, got {kind}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(body)
        tmp.replace(dest)
        return Downloaded(dest, hashlib.sha256(body).hexdigest(), len(body))

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise SourceFormatError(resource.key, [f"not a zip file: {exc}"]) from exc
        with archive:
            members = [n for n in archive.namelist() if n.lower().endswith(".csv")]
            if len(members) != 1:
                raise SourceFormatError(
                    resource.key, [f"expected one CSV in the zip, found {archive.namelist()}"]
                )
            data = archive.read(members[0])
        raw = pl.read_csv(io.BytesIO(data), infer_schema=False)
        missing = [c for c in FIELDS if c not in raw.columns]
        if missing:
            raise SourceFormatError(resource.key, [f"missing column {c!r}" for c in missing])
        return raw.select(FIELDS)

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        years = raw.get_column("YEAR").unique().to_list()
        if years and years != [str(resource.year)]:
            raise SourceFormatError(key, [f"rows of years {years} in the file of {resource.year}"])
        df = map_labels(raw, "CLASS", SERVICE_CLASS, resource=key, alias="service")
        numbers = {}
        for column in MEASURES:
            value = pl.col(column).str.strip_chars().cast(pl.Float64, strict=False)
            bad = df.filter(pl.col(column).is_not_null() & value.is_null())[column]
            if len(bad):
                raise SourceFormatError(
                    key, [f"column {column!r} has non-numeric values {bad.unique()[:5].to_list()}"]
                )
            numbers[column] = value
        # a few rows (charter and cargo flights, mostly 1990s) carry no carrier at all; they
        # are kept with an empty code, like a source that publishes no airline
        df = df.with_columns(**numbers, UNIQUE_CARRIER=pl.col("UNIQUE_CARRIER").fill_null(""))
        group = ["MONTH", "UNIQUE_CARRIER", "ORIGIN", "DEST", "CLASS", "service"]
        out = df.group_by(group, maintain_order=True).agg(
            pl.col("UNIQUE_CARRIER_NAME").first(),
            pl.col("ORIGIN_COUNTRY").first(),
            pl.col("DEST_COUNTRY").first(),
            *(pl.col(c).sum() for c in MEASURES),
        )
        domestic = (pl.col("ORIGIN_COUNTRY") == "US") & (pl.col("DEST_COUNTRY") == "US")
        out = out.select(
            pl.lit(resource.year).cast(pl.Int16).alias("year"),
            pl.col("MONTH").cast(pl.Int8).alias("month"),
            pl.col("UNIQUE_CARRIER").alias("airline_source"),
            pl.col("UNIQUE_CARRIER_NAME").alias("__name"),
            pl.col("ORIGIN").alias("origin_source"),
            pl.col("DEST").alias("destination_source"),
            pl.when(domestic)
            .then(pl.lit(Market.DOMESTIC.value))
            .otherwise(pl.lit(Market.INTERNATIONAL.value))
            .alias("market"),
            "service",
            pl.col("CLASS").alias("service_raw"),
            pl.col("DEPARTURES_PERFORMED").round().cast(pl.Int64).alias("flights"),
            pl.col("SEATS").round().cast(pl.Int64).alias("seats"),
            pl.col("PASSENGERS").round().cast(pl.Int64).alias("passengers"),
            (pl.col("FREIGHT") * POUND_KG).alias("cargo_kg"),
            (pl.col("MAIL") * POUND_KG).alias("mail_kg"),
        ).with_columns(
            pl.lit(None, pl.Int64).alias("passengers_paid"),
            pl.lit(None, pl.Float64).alias("distance_flown_km"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.lit(False).alias("is_provisional"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        )
        # BTS codes are IATA codes, with "(1)", "(2)" for codes BTS saw reused; each one is
        # mapped in airline_aliases.csv. Unmapped two-letter codes still give airline_iata.
        source = pl.col("airline_source")
        out = reference.resolve_airlines(
            out, country=self.country, codes=AirlineCodes.NAME, name_column="__name"
        ).with_columns(
            pl.coalesce(
                "airline_iata", pl.when(source.str.contains(AIRLINE_IATA)).then(source)
            ).alias("airline_iata")
        )
        for prefix in ("origin", "destination"):
            out = reference.resolve_airports(
                out, prefix, country=self.country, codes=AirportCodes.IATA
            )
        out = reference.add_distance(out).select(ROUTE_MONTHLY.column_names)
        return Normalized({"route_monthly": out})
