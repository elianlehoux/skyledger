"""Reference tables (airports, airlines, code aliases) and code resolution.

Connectors never guess codes: they hand the source's own identifier to
:class:`Reference`, which resolves it through the alias table and the airport/airline
tables. Anything that cannot be resolved stays ``null``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import polars as pl

from skyledger.schema import (
    AIRLINE_IATA,
    AIRLINE_ICAO,
    AIRLINES,
    AIRPORT_ICAO,
    AIRPORTS,
    CODE_ALIASES,
    EntityKind,
    validate,
)

EARTH_RADIUS_KM = 6371.0088

# Preference when several airports share an ICAO code (e.g. a closed and an open one).
_TYPE_RANK = {
    "large_airport": 0,
    "medium_airport": 1,
    "small_airport": 2,
    "seaplane_base": 3,
    "heliport": 4,
    "balloonport": 5,
    "closed": 9,
}


class AirportCodes(StrEnum):
    """How a source writes airport identifiers."""

    ICAO = "icao"  # the source publishes ICAO codes
    IATA = "iata"  # the source publishes IATA codes (city codes such as 'NYC' stay null)
    ALIAS_THEN_ICAO = "alias_then_icao"  # national codes, ICAO for foreign airports


class AirlineCodes(StrEnum):
    ICAO = "icao"  # the source publishes ICAO designators
    IATA = "iata"  # the source publishes IATA designators (resolved only when unambiguous)
    NAME = "name"  # the source publishes names only


def fold_expr(expr: pl.Expr) -> pl.Expr:
    """Vectorized counterpart of :func:`skyledger.sources.base.fold` for alias lookups."""
    return (
        expr.str.normalize("NFKD")
        .str.replace_all(r"\p{Mn}", "")
        .str.replace_all(r"\s+", " ")
        .str.strip_chars()
        .str.to_uppercase()
    )


@dataclass(frozen=True, slots=True)
class Reference:
    airports: pl.DataFrame
    airlines: pl.DataFrame
    aliases: pl.DataFrame

    FILES = ("airports", "airlines", "code_aliases")

    # -- persistence -------------------------------------------------------

    def save(self, folder: Path) -> list[Path]:
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        for name, df in zip(self.FILES, (self.airports, self.airlines, self.aliases), strict=True):
            path = folder / f"{name}.parquet"
            tmp = path.with_suffix(".parquet.tmp")
            df.write_parquet(tmp)
            tmp.replace(path)
            paths.append(path)
        return paths

    @classmethod
    def load(cls, folder: Path) -> Reference:
        frames = [pl.read_parquet(folder / f"{name}.parquet") for name in cls.FILES]
        return cls.of(*frames)

    @classmethod
    def of(cls, airports: pl.DataFrame, airlines: pl.DataFrame, aliases: pl.DataFrame) -> Reference:
        return cls(
            validate(airports, AIRPORTS),
            validate(airlines, AIRLINES),
            validate(aliases, CODE_ALIASES),
        )

    @classmethod
    def exists(cls, folder: Path) -> bool:
        return all((folder / f"{name}.parquet").exists() for name in cls.FILES)

    # -- lookups -----------------------------------------------------------

    def _airports_by_icao(self) -> pl.DataFrame:
        rank = pl.col("airport_type").replace_strict(_TYPE_RANK, default=8, return_dtype=pl.Int8)
        return (
            self.airports.filter(pl.col("icao").is_not_null())
            .sort(rank, "airport_id")
            .unique("icao", keep="first", maintain_order=True)
        )

    def _airports_by_iata(self) -> pl.DataFrame:
        """IATA -> ICAO for open airports. A code shared by several airports of the same
        rank is ambiguous and left out, so it resolves to null rather than a guess."""
        rank = pl.col("airport_type").replace_strict(_TYPE_RANK, default=8, return_dtype=pl.Int8)
        open_airports = self.airports.filter(
            pl.col("iata").is_not_null() & pl.col("icao").is_not_null()
            & (pl.col("airport_type") != "closed")
        ).with_columns(rank.alias("__rank"))  # fmt: skip
        best = open_airports.filter(pl.col("__rank") == pl.col("__rank").min().over("iata"))
        return best.filter(pl.len().over("iata") == 1).select("iata", "icao")

    def _aliases(self, country: str, entity: EntityKind) -> pl.DataFrame:
        return self.aliases.filter(
            (pl.col("source_country") == country) & (pl.col("entity") == entity.value)
        ).select("alias", "canonical_id")

    def resolve_airports(
        self, df: pl.DataFrame, prefix: str, *, country: str, codes: AirportCodes
    ) -> pl.DataFrame:
        """Fill ``{prefix}_icao`` and ``{prefix}_iata`` from ``{prefix}_source``."""
        source = pl.col(f"{prefix}_source")
        icao_col, iata_col = f"{prefix}_icao", f"{prefix}_iata"
        by_icao = self._airports_by_icao().select(
            pl.col("icao").alias(icao_col), pl.col("iata").alias(iata_col)
        )
        published_icao = pl.when(source.str.contains(AIRPORT_ICAO)).then(source)
        if codes is AirportCodes.ICAO:
            out = df.with_columns(published_icao.alias(icao_col))
        elif codes is AirportCodes.IATA:
            by_iata = self._airports_by_iata().select(
                pl.col("iata").alias("__iata"), pl.col("icao").alias(icao_col)
            )
            out = (
                df.drop(icao_col, strict=False)
                .with_columns(source.alias("__iata"))
                .join(by_iata, on="__iata", how="left")
                .drop("__iata")
            )
        else:
            via_alias = (
                self._aliases(country, EntityKind.AIRPORT)
                .join(
                    self.airports.select("airport_id", "icao"),
                    left_on="canonical_id",
                    right_on="airport_id",
                    how="left",
                )
                .select(
                    pl.col("alias").alias("__alias"),
                    pl.col("icao").alias("__alias_icao"),
                    pl.lit(True).alias("__has_alias"),
                )
            )
            out = (
                df.with_columns(fold_expr(source).alias("__alias"))
                .join(via_alias, on="__alias", how="left")
                .with_columns(
                    pl.when(pl.col("__has_alias").fill_null(False))
                    .then(pl.col("__alias_icao"))
                    .otherwise(published_icao)
                    .alias(icao_col)
                )
                .drop("__alias", "__alias_icao", "__has_alias")
            )
        if iata_col in out.columns:
            out = out.drop(iata_col)
        return out.join(by_icao, on=icao_col, how="left")

    def resolve_airlines(
        self,
        df: pl.DataFrame,
        *,
        country: str,
        codes: AirlineCodes,
        name_column: str | None = None,
    ) -> pl.DataFrame:
        """Fill ``airline_icao``, ``airline_iata`` and ``airline_name`` from ``airline_source``."""
        source = pl.col("airline_source")
        airlines = self.airlines.select(
            pl.col("airline_id").alias("__airline_id"),
            pl.col("icao").alias("airline_icao"),
            pl.col("iata").alias("airline_iata"),
            pl.col("name").alias("__ref_name"),
        )
        drop = [c for c in ("airline_icao", "airline_iata", "airline_name") if c in df.columns]
        df = df.drop(drop)
        if codes is AirlineCodes.ICAO:
            published = pl.when(source.str.contains(AIRLINE_ICAO)).then(source)
            out = df.with_columns(published.alias("airline_icao")).join(
                airlines.drop("__airline_id"), on="airline_icao", how="left"
            )
        elif codes is AirlineCodes.IATA:
            iata = airlines.filter(pl.col("airline_iata").is_not_null())
            unique = iata.filter(pl.len().over("airline_iata") == 1).select(
                pl.col("airline_iata").alias("__iata"), "airline_icao", "__ref_name"
            )
            out = (
                df.with_columns(source.alias("__iata"))
                .join(unique, on="__iata", how="left")
                .with_columns(
                    pl.when(source.str.contains(AIRLINE_IATA)).then(source).alias("airline_iata")
                )
                .drop("__iata")
            )
        else:
            names = self._aliases(country, EntityKind.AIRLINE).rename(
                {"alias": "__alias", "canonical_id": "__airline_id"}
            )
            out = (
                df.with_columns(fold_expr(source).alias("__alias"))
                .join(names, on="__alias", how="left")
                .join(airlines, on="__airline_id", how="left")
                .drop("__alias", "__airline_id")
            )
        fallback = pl.col(name_column) if name_column else pl.lit(None, pl.String)
        return out.with_columns(
            pl.coalesce(pl.col("__ref_name"), fallback).alias("airline_name")
        ).drop("__ref_name")

    def airport_countries(self) -> pl.DataFrame:
        return self._airports_by_icao().select("icao", "country")

    def add_distance(self, df: pl.DataFrame) -> pl.DataFrame:
        """Great-circle ``distance_km`` between ``origin_icao`` and ``destination_icao``."""
        coords = self._airports_by_icao().select("icao", "latitude", "longitude")
        o = coords.rename({"icao": "origin_icao", "latitude": "__lat1", "longitude": "__lon1"})
        d = coords.rename({"icao": "destination_icao", "latitude": "__lat2", "longitude": "__lon2"})
        lat1, lat2 = pl.col("__lat1").radians(), pl.col("__lat2").radians()
        dlat = lat2 - lat1
        dlon = (pl.col("__lon2") - pl.col("__lon1")).radians()
        a = (dlat / 2).sin() ** 2 + lat1.cos() * lat2.cos() * (dlon / 2).sin() ** 2
        distance = 2 * EARTH_RADIUS_KM * a.sqrt().arcsin()
        return (
            df.join(o, on="origin_icao", how="left")
            .join(d, on="destination_icao", how="left")
            .with_columns(distance.round(1).alias("distance_km"))
            .drop("__lat1", "__lon1", "__lat2", "__lon2")
        )
