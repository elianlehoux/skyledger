"""The route network, and the places one stop away from an airport.

A leg is a direction between two airports (origin to destination) that carried
passengers regularly over a period: at least ``min_months`` months with traffic and
``min_passengers`` passengers. When two sources report the same leg (a flight between two
covered countries), the one reporting more passengers is kept, so nothing is counted twice.

A connection is two legs that meet at a hub, on a sensible path: going through the hub is
at most ``MAX_DETOUR`` times the straight distance, and the destination is not next to the
origin. These are monthly statistics, not timetables:
a connection means both legs were flown, not that the flights meet on the same day.
"""

from __future__ import annotations

import polars as pl

from skyledger.sources import REGISTRY
from skyledger.sources.eu_eurostat import COVERED_ISO as EU_COVERED_ISO

MIN_PASSENGERS = 3_000  # a leg carried at least this many passengers over the period
MIN_MONTHS = 4  # ... and had traffic in at least this many of its months
MAX_DETOUR = 1.4  # a hub may make the trip at most this much longer than a straight line
NEARBY_KM = 150  # places this close to the origin are not trips (Ezeiza to Aeroparque)

# Kinds of operation that do not sell seats to the public. Sources without the field
# (Chile) or with only a generic label (Eurostat: "other") are kept.
NOT_PUBLIC = ("non_scheduled", "non_revenue", "general_aviation", "training", "state",
              "aerial_work")  # fmt: skip

LEGS_SQL = """
WITH last AS (
    SELECT source_country, max(year::INTEGER * 12 + month - 1) AS last_k
    FROM route_monthly GROUP BY 1
),
per_source AS (
    SELECT r.source_country, r.origin_icao AS origin, r.destination_icao AS destination,
        sum(coalesce(r.passengers, r.passengers_paid))::BIGINT AS passengers,
        count(DISTINCT r.year::INTEGER * 12 + r.month - 1) FILTER (
            WHERE coalesce(r.passengers, r.passengers_paid, 0) > 0
        ) AS months,
        min(r.year::INTEGER * 12 + r.month - 1) AS first_k,
        max(r.year::INTEGER * 12 + r.month - 1) AS last_k
    FROM route_monthly r JOIN last l USING (source_country)
    WHERE {window}
        AND r.origin_icao IS NOT NULL AND r.destination_icao IS NOT NULL
        AND r.origin_icao <> r.destination_icao
        AND (r.service IS NULL OR NOT list_contains(?, r.service))
    GROUP BY ALL
)
SELECT origin, destination, passengers, months, source_country,
    printf('%04d-%02d', first_k // 12, first_k % 12 + 1) AS period_from,
    printf('%04d-%02d', last_k // 12, last_k % 12 + 1) AS period_to
FROM per_source
WHERE passengers >= ? AND months >= ?
QUALIFY row_number() OVER (
    PARTITION BY origin, destination ORDER BY passengers DESC, source_country
) = 1
ORDER BY origin, passengers DESC, destination
"""

# Each source's latest 12 months, so every country is read over a full year of its own.
COVERED = sorted({c for c in REGISTRY if c != "EU"} | set(EU_COVERED_ISO))

LATEST_YEAR = "r.year::INTEGER * 12 + r.month - 1 > l.last_k - 12"

CONNECTION_COLUMNS = {
    "origin": pl.String, "hub": pl.String, "hub_iata": pl.String, "hub_city": pl.String,
    "hub_country": pl.String, "hub_complete": pl.Boolean, "destination": pl.String,
    "destination_iata": pl.String, "destination_name": pl.String,
    "destination_city": pl.String, "destination_country": pl.String,
    "first_leg_passengers": pl.Int64, "first_leg_months": pl.Int64,
    "first_leg_source": pl.String, "second_leg_passengers": pl.Int64,
    "second_leg_months": pl.Int64, "second_leg_source": pl.String, "hubs": pl.UInt32,
    "period_from": pl.String, "period_to": pl.String,
}  # fmt: skip


def one_stop(
    legs: pl.DataFrame, places: pl.DataFrame, origins: list[str] | None = None
) -> pl.DataFrame:
    """Every destination one stop away from each origin, with the hubs that lead there.

    ``legs`` are rows of :data:`LEGS_SQL`; ``places`` has icao, iata, name, city, country,
    latitude and longitude for the airports; a pair whose coordinates are unknown is kept.
    Destinations an origin already reaches without a stop are left out. Rows are sorted by
    origin, then destination (most travelled first: the sum over its hubs of the smaller
    leg), then hub (busiest first).
    """
    first = legs.select(
        "origin",
        pl.col("destination").alias("hub"),
        pl.col("passengers").alias("first_leg_passengers"),
        pl.col("months").alias("first_leg_months"),
        pl.col("source_country").alias("first_leg_source"),
        pl.col("period_from").alias("first_from"),
        pl.col("period_to").alias("first_to"),
    )
    if origins is not None:
        first = first.filter(pl.col("origin").is_in(origins))
    second = legs.select(
        pl.col("origin").alias("hub"),
        "destination",
        pl.col("passengers").alias("second_leg_passengers"),
        pl.col("months").alias("second_leg_months"),
        pl.col("source_country").alias("second_leg_source"),
        pl.col("period_from").alias("second_from"),
        pl.col("period_to").alias("second_to"),
    )
    direct = first.select("origin", pl.col("hub").alias("destination"))
    coords = places.select("icao", "latitude", "longitude")
    pairs = (
        first.join(second, on="hub")
        .filter(pl.col("destination") != pl.col("origin"))
        .join(direct, on=["origin", "destination"], how="anti")
    )
    for end in ("origin", "hub", "destination"):
        pairs = pairs.join(
            coords.rename({"icao": end, "latitude": f"{end}_lat", "longitude": f"{end}_lon"}),
            on=end, how="left",
        )  # fmt: skip
    straight = _km("origin", "destination")
    path = _km("origin", "hub") + _km("hub", "destination")
    pairs = (
        pairs.filter(
            straight.is_null() | ((straight >= NEARBY_KM) & (path <= MAX_DETOUR * straight))
        )
        .with_columns(strength=pl.min_horizontal("first_leg_passengers", "second_leg_passengers"))
        .with_columns(
            score=pl.col("strength").sum().over("origin", "destination"),
            hubs=pl.len().over("origin", "destination"),
        )
    )
    hub_names = places.select(
        pl.col("icao").alias("hub"),
        pl.col("iata").alias("hub_iata"),
        pl.col("city").alias("hub_city"),
        pl.col("country").alias("hub_country"),
    )
    dest_names = places.select(
        pl.col("icao").alias("destination"),
        pl.col("iata").alias("destination_iata"),
        pl.col("name").alias("destination_name"),
        pl.col("city").alias("destination_city"),
        pl.col("country").alias("destination_country"),
    )
    out = (
        pairs.join(hub_names, on="hub", how="left")
        .join(dest_names, on="destination", how="left")
        .with_columns(
            # a hub whose own country is covered has every leg reported; any other hub
            # only shows its legs to and from covered countries
            hub_complete=pl.col("hub_country").is_in(COVERED).fill_null(False),
            period_from=pl.min_horizontal("first_from", "second_from"),
            period_to=pl.max_horizontal("first_to", "second_to"),
        )
        .sort(
            ["origin", "score", "destination", "strength", "hub"],
            descending=[False, True, False, True, False],
        )
    )
    return out.select(list(CONNECTION_COLUMNS)).cast(CONNECTION_COLUMNS)  # type: ignore[arg-type]


def _km(a: str, b: str) -> pl.Expr:
    """Great-circle distance in km between the ``{a}_lat/lon`` and ``{b}_lat/lon`` columns."""
    lat1, lat2 = pl.col(f"{a}_lat").radians(), pl.col(f"{b}_lat").radians()
    dlat = lat2 - lat1
    dlon = (pl.col(f"{b}_lon") - pl.col(f"{a}_lon")).radians()
    h = (dlat / 2).sin() ** 2 + lat1.cos() * lat2.cos() * (dlon / 2).sin() ** 2
    return 2 * 6371.0 * h.sqrt().arcsin()
