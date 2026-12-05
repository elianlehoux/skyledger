"""Brazil — ANAC (Agência Nacional de Aviação Civil).

Datasets (see docs/sources.md):

* ``br_anac_stats`` — Dados Estatísticos do Transporte Aéreo, one Latin-1 CSV per year,
  linked from the gov.br statistics page. -> ``route_monthly``
* ``br_anac_vra`` — Voo Regular Ativo, one CSV per month in ANAC's open file server.
  -> ``flights``

VRA timestamps are not documented as UTC. Their hourly profile matches Brasília local
time, so they are read as ``America/Sao_Paulo`` and converted to UTC (decision recorded in
docs/sources.md, section 4).
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote, urljoin

import polars as pl

from skyledger.reference import AirlineCodes, AirportCodes, Reference
from skyledger.schema import FLIGHTS, ROUTE_MONTHLY, UTC_DATETIME, FlightStatus, Market, Service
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

STATS_PAGE = "https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos"
VRA_ROOT = (
    "https://sistemas.anac.gov.br/dadosabertos/"
    "Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/Voo%20Regular%20Ativo%20(VRA)/"
)
LOCAL_TZ = "America/Sao_Paulo"

STATS_COLUMNS = (
    "EMPRESA (SIGLA)", "EMPRESA (NOME)", "EMPRESA (NACIONALIDADE)", "ANO", "MÊS",
    "AEROPORTO DE ORIGEM (SIGLA)", "AEROPORTO DE ORIGEM (NOME)", "AEROPORTO DE ORIGEM (UF)",
    "AEROPORTO DE ORIGEM (REGIÃO)", "AEROPORTO DE ORIGEM (PAÍS)",
    "AEROPORTO DE ORIGEM (CONTINENTE)", "AEROPORTO DE DESTINO (SIGLA)",
    "AEROPORTO DE DESTINO (NOME)", "AEROPORTO DE DESTINO (UF)", "AEROPORTO DE DESTINO (REGIÃO)",
    "AEROPORTO DE DESTINO (PAÍS)", "AEROPORTO DE DESTINO (CONTINENTE)", "NATUREZA",
    "GRUPO DE VOO", "PASSAGEIROS PAGOS", "PASSAGEIROS GRÁTIS", "CARGA PAGA (KG)",
    "CARGA GRÁTIS (KG)", "CORREIO (KG)", "ASK", "RPK", "ATK", "RTK", "COMBUSTÍVEL (LITROS)",
    "DISTÂNCIA VOADA (KM)", "DECOLAGENS", "CARGA PAGA KM", "CARGA GRATIS KM", "CORREIO KM",
    "ASSENTOS", "PAYLOAD", "HORAS VOADAS", "BAGAGEM (KG)",
)  # fmt: skip

VRA_COLUMNS = (
    "ICAO Empresa Aérea", "Número Voo", "Código Autorização (DI)", "Código Tipo Linha",
    "ICAO Aeródromo Origem", "ICAO Aeródromo Destino", "Partida Prevista", "Partida Real",
    "Chegada Prevista", "Chegada Real", "Situação Voo", "Código Justificativa",
)  # fmt: skip

VRA_TIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S%.f",
    "%Y-%m-%d %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
)

NATUREZA = {"DOMÉSTICA": Market.DOMESTIC, "INTERNACIONAL": Market.INTERNATIONAL}
GRUPO_DE_VOO = {
    "REGULAR": Service.SCHEDULED,
    "NÃO REGULAR": Service.NON_SCHEDULED,
    "IMPRODUTIVO": Service.NON_REVENUE,
    "NÃO IDENTIFICADO": Service.OTHER,
}
SSIS_BLOB = "Microsoft.SqlServer.Dts.Pipeline.BlobColumn"
SITUACAO = {
    "REALIZADO": FlightStatus.OPERATED,
    "CANCELADO": FlightStatus.CANCELLED,
    "NÃO INFORMADO": FlightStatus.NOT_REPORTED,
    # VRA 2020-02 and 2020-03 carry the name of ANAC's export component instead of the
    # status (and of the times): the status was not published.
    SSIS_BLOB: FlightStatus.NOT_REPORTED,
}

_STATS_LINK = re.compile(r'href="([^"]*?/(?:resumo_anual_)?(\d{4})\.csv/@@download/file)"')
_LISTING_ROW = re.compile(
    r'<a href="([^"]+)">[^<]*</a>\s+(\d{2}-[A-Za-z]{3}-\d{4} \d{2}:\d{2})\s+(\d+|-)'
)


def parse_listing(html: str) -> list[tuple[str, str, int | None]]:
    """Parse an nginx autoindex page into ``(href, modified, size)`` rows."""
    return [
        (href, modified, None if size == "-" else int(size))
        for href, modified, size in _LISTING_ROW.findall(html)
    ]


class BrazilANAC(Source):
    id = "br_anac"
    country = "BR"
    name = "ANAC Brasil"
    datasets: ClassVar[tuple[DatasetInfo, ...]] = (
        DatasetInfo(
            id="br_anac_stats",
            title="Dados Estatísticos do Transporte Aéreo",
            tables=("route_monthly",),
            landing_page=STATS_PAGE,
            license="CC-BY",
            attribution="Fonte: Agência Nacional de Aviação Civil (ANAC) — Dados Estatísticos "
            "do Transporte Aéreo, licença CC-BY.",
            lag_months=2,
        ),
        DatasetInfo(
            id="br_anac_vra",
            title="Voo Regular Ativo (VRA)",
            tables=("flights",),
            landing_page="https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/historico-de-voos",
            license="CC-BY",
            attribution="Fonte: Agência Nacional de Aviação Civil (ANAC) — Voo Regular Ativo "
            "(VRA), licença CC-BY.",
            lag_months=2,
        ),
    )

    # -- discovery ---------------------------------------------------------

    def discover_dataset(self, dataset: str) -> list[Resource]:
        if dataset == "br_anac_stats":
            return self._discover_stats()
        if dataset == "br_anac_vra":
            return self._discover_vra()
        raise ValueError(f"unknown dataset {dataset}")

    def _discover_stats(self) -> list[Resource]:
        html = self.http.get_text(STATS_PAGE)
        links: dict[int, str] = {}
        for href, year in _STATS_LINK.findall(html):
            links.setdefault(int(year), urljoin(STATS_PAGE, href))
        if not links:
            raise SourceFormatError(STATS_PAGE, ["no yearly CSV links found on the page"])
        resources = []
        for year in sorted(y for y in links if self._keep_year(y)):
            head = self.http.head(links[year])
            length = head.headers.get("content-length")
            resources.append(
                Resource(
                    key=f"br_anac_stats/{year}",
                    dataset="br_anac_stats",
                    url=links[year],
                    filename=f"{year}.csv",
                    year=year,
                    etag=head.headers.get("etag"),
                    last_modified=head.headers.get("last-modified"),
                    size=int(length) if length else None,
                )
            )
        return resources

    def _discover_vra(self) -> list[Resource]:
        resources = []
        years = [
            (int(href.strip("/")), href)
            for href, _, _ in parse_listing(self.http.get_text(VRA_ROOT))
            if re.fullmatch(r"\d{4}/", href)
        ]
        if not years:
            raise SourceFormatError(VRA_ROOT, ["no year folders in the VRA listing"])
        for year, year_href in sorted(years):
            if not self._keep_year(year):
                continue
            year_url = urljoin(VRA_ROOT, year_href)
            for month_href, _, _ in parse_listing(self.http.get_text(year_url)):
                match = re.match(r"(\d{2})\s*-", unquote(month_href))
                if not match:
                    continue
                month = int(match.group(1))
                month_url = urljoin(year_url, month_href)
                csvs = [
                    row for row in parse_listing(self.http.get_text(month_url))
                    if row[0].lower().endswith(".csv") and row[0].upper().startswith("VRA")
                ]  # fmt: skip
                if len(csvs) > 1:
                    raise SourceFormatError(
                        month_url, [f"several CSV files: {[c[0] for c in csvs]}"]
                    )
                for href, modified, size in csvs:
                    resources.append(
                        Resource(
                            key=f"br_anac_vra/{year}-{month:02d}",
                            dataset="br_anac_vra",
                            url=urljoin(month_url, href),
                            filename=safe_filename(unquote(href), f"VRA_{year}{month:02d}.csv"),
                            year=year,
                            month=month,
                            last_modified=modified,
                            size=size,
                        )
                    )
        return resources

    # -- parsing -----------------------------------------------------------

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        data = path.read_bytes()
        if resource.dataset == "br_anac_stats":
            encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "latin-1"
            return read_delimited(
                data, resource=resource.key, encoding=encoding, expected=STATS_COLUMNS
            )
        if resource.dataset == "br_anac_vra":
            skip = 1 if data.lstrip(b"\xef\xbb\xbf").startswith(b"Atualizado") else 0
            return read_delimited(
                data,
                resource=resource.key,
                encoding="utf-8-sig",
                expected=VRA_COLUMNS,
                skip_lines=skip,
            )
        raise ValueError(f"unknown dataset {resource.dataset}")

    # -- normalization -----------------------------------------------------

    def normalize(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        if resource.dataset == "br_anac_stats":
            return self._normalize_stats(resource, raw, reference, ingested_at)
        return self._normalize_vra(resource, raw, reference, ingested_at)

    def _normalize_stats(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        df = map_labels(raw, "NATUREZA", NATUREZA, resource=key, alias="market")
        df = map_labels(
            df, "GRUPO DE VOO", GRUPO_DE_VOO, resource=key, alias="service", null_as=Service.OTHER
        )
        num = {
            c: parse_decimal(c, resource=key, df=df)
            for c in (
                "CARGA PAGA (KG)",
                "CARGA GRÁTIS (KG)",
                "CORREIO (KG)",
                "DISTÂNCIA VOADA (KM)",
            )
        }
        cnt = {
            c: parse_count(c, resource=key, df=df)
            for c in (
                "PASSAGEIROS PAGOS",
                "PASSAGEIROS GRÁTIS",
                "DECOLAGENS",
                "ASSENTOS",
                "ANO",
                "MÊS",
            )
        }

        def total(a: pl.Series, b: pl.Series) -> pl.Series:
            both_null = a.is_null() & b.is_null()
            return pl.select(
                pl.when(both_null).then(None).otherwise(a.fill_null(0) + b.fill_null(0))
            ).to_series()

        out = pl.DataFrame(
            {
                "year": cnt["ANO"].cast(pl.Int16),
                "month": cnt["MÊS"].cast(pl.Int8),
                "airline_source": df["EMPRESA (SIGLA)"].fill_null(""),
                "__name": df["EMPRESA (NOME)"],
                "origin_source": df["AEROPORTO DE ORIGEM (SIGLA)"].fill_null(""),
                "destination_source": df["AEROPORTO DE DESTINO (SIGLA)"].fill_null(""),
                "market": df["market"],
                "service": df["service"],
                "service_raw": df["GRUPO DE VOO"].fill_null(""),
                "flights": cnt["DECOLAGENS"],
                "seats": cnt["ASSENTOS"],
                "passengers": total(cnt["PASSAGEIROS PAGOS"], cnt["PASSAGEIROS GRÁTIS"]),
                "passengers_paid": cnt["PASSAGEIROS PAGOS"],
                "cargo_kg": total(num["CARGA PAGA (KG)"], num["CARGA GRÁTIS (KG)"]),
                "mail_kg": num["CORREIO (KG)"],
                "distance_flown_km": num["DISTÂNCIA VOADA (KM)"],
            }
        )
        if resource.year is not None:
            wrong = out.filter(pl.col("year") != resource.year).height
            if wrong:
                raise SourceFormatError(key, [f"{wrong} rows have ANO != {resource.year}"])
        out = out.with_columns(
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
                out, prefix, country=self.country, codes=AirportCodes.ICAO
            )
        out = reference.add_distance(out).select(ROUTE_MONTHLY.column_names)
        return Normalized({"route_monthly": out})

    def _normalize_vra(
        self, resource: Resource, raw: pl.DataFrame, reference: Reference, ingested_at: datetime
    ) -> Normalized:
        key = resource.key
        df = map_labels(raw, "Situação Voo", SITUACAO, resource=key, alias="status")
        times = {
            "scheduled_departure_utc": "Partida Prevista",
            "actual_departure_utc": "Partida Real",
            "scheduled_arrival_utc": "Chegada Prevista",
            "actual_arrival_utc": "Chegada Real",
        }
        parsed: dict[str, pl.Series] = {}
        dates_only = 0
        for name, column in times.items():
            parsed[name], missing_hour = _vra_time(df, column, key)
            dates_only += missing_hour
        status_missing = int((df.get_column("Situação Voo") == SSIS_BLOB).sum())
        out = df.select(
            pl.col("ICAO Empresa Aérea").fill_null("").alias("airline_source"),
            pl.col("Número Voo").fill_null("").alias("flight_number"),
            pl.col("ICAO Aeródromo Origem").fill_null("").alias("origin_source"),
            pl.col("ICAO Aeródromo Destino").fill_null("").alias("destination_source"),
            "status",
            blank_to_null(pl.col("Código Tipo Linha")).alias("line_type_raw"),
            blank_to_null(pl.col("Código Autorização (DI)")).alias("authorization_code_raw"),
            blank_to_null(pl.col("Código Justificativa")).alias("justification_code_raw"),
        ).with_columns(**parsed)
        # A row without any time cannot be told apart from the other flights with the same
        # number and route (all of VRA 2020-02 and 2020-03, see sources.md): drop it.
        undated = pl.all_horizontal(pl.col(name).is_null() for name in times)
        no_date = int(out.select(undated.sum()).item())
        out = out.filter(~undated)

        departure_ref = pl.coalesce("scheduled_departure_utc", "actual_departure_utc")
        out = out.with_columns(
            stable_hash(
                pl.lit(resource.dataset),
                pl.col("airline_source"),
                pl.col("flight_number"),
                pl.col("origin_source"),
                pl.col("destination_source"),
                departure_ref.dt.strftime("%Y-%m-%dT%H:%M"),
            ).alias("flight_id")
        )
        # The source contains a few conflicting rows for the same flight (see sources.md):
        # keep operated over not reported over cancelled, then the most punctual record.
        rank = pl.col("status").replace_strict(
            {"operated": 0, "not_reported": 1, "cancelled": 2}, return_dtype=pl.Int8
        )
        delay = (pl.col("actual_departure_utc") - pl.col("scheduled_departure_utc")).abs()
        before = out.height
        out = out.sort(rank, delay, nulls_last=True, maintain_order=True).unique(
            "flight_id", keep="first", maintain_order=True
        )
        dropped = before - out.height

        countries = reference.airport_countries()
        for prefix in ("origin", "destination"):
            out = reference.resolve_airports(
                out, prefix, country=self.country, codes=AirportCodes.ICAO
            )
            out = out.join(
                countries.rename({"icao": f"{prefix}_icao", "country": f"__{prefix}_country"}),
                on=f"{prefix}_icao",
                how="left",
            )
        o, d = pl.col("__origin_country"), pl.col("__destination_country")
        market = (
            pl.when((o == self.country) & (d == self.country))
            .then(pl.lit(Market.DOMESTIC.value))
            .when((o.is_not_null() & (o != self.country)) | (d.is_not_null() & (d != self.country)))
            .then(pl.lit(Market.INTERNATIONAL.value))
        )
        out = reference.resolve_airlines(out, country=self.country, codes=AirlineCodes.ICAO)
        out = out.with_columns(
            market.alias("market"),
            pl.lit(resource.year).cast(pl.Int16).alias("year"),
            pl.lit(resource.month).cast(pl.Int8).alias("month"),
            pl.lit(self.country).alias("source_country"),
            pl.lit(resource.dataset).alias("source_dataset"),
            pl.lit(ingested_at).cast(UTC_DATETIME).alias("ingested_at"),
        ).select(FLIGHTS.column_names)
        stats = {"duplicates_dropped": dropped}
        if dates_only:
            stats["times_without_hour"] = dates_only
        if no_date:
            stats["rows_without_time_dropped"] = no_date
        if status_missing:
            stats["status_not_published"] = status_missing
        return Normalized({"flights": out}, stats)


def _vra_time(df: pl.DataFrame, column: str, resource: str) -> tuple[pl.Series, int]:
    """Parse a VRA local timestamp (three historical formats) and convert it to UTC.

    A date without a time (a few rows of 2007-02) cannot be placed in the day: it becomes
    null, and how many there were is returned.
    """
    text = blank_to_null(pl.col(column), "null")
    text = pl.when(text == SSIS_BLOB).then(None).otherwise(text)
    date_only = text.str.contains(r"^\d{2}/\d{2}/\d{4}$").fill_null(False)
    missing_hour = int(df.select(date_only.sum()).item())
    raw = pl.when(date_only).then(None).otherwise(text)
    naive = pl.coalesce(
        [raw.str.strptime(pl.Datetime("us"), fmt, strict=False) for fmt in VRA_TIME_FORMATS]
    )
    result = df.select(raw.alias("raw"), naive.alias("naive"))
    bad = result.filter(pl.col("raw").is_not_null() & pl.col("naive").is_null())
    if bad.height:
        raise SourceFormatError(
            resource,
            [f"column {column!r} has unparseable timestamps: {bad['raw'].head(5).to_list()}"],
        )
    utc = (
        result.get_column("naive")
        .dt.replace_time_zone(LOCAL_TZ, ambiguous="earliest", non_existent="null")
        .dt.convert_time_zone("UTC")
        .cast(UTC_DATETIME)
    )
    return utc, missing_hour
