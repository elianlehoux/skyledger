"""Write the data files of the public site (site/data) from the local skyledger data.

    uv run python scripts/build_site.py            # needs `skyledger update` (or --prebuilt)
    uv run python scripts/build_site.py --out site/data

Every figure comes from the source that reports the airport's or country's own traffic
(Brazil from ANAC Brasil, a European airport from Eurostat, ...), so a flight between two
covered countries is never counted twice. Passengers are ``passengers``, or
``passengers_paid`` where a source publishes only paying passengers (Colombia, and Chile
before 2020).
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

import skyledger as sky
from skyledger.checks import freshness
from skyledger.network import one_stop
from skyledger.query import Database
from skyledger.sources import EU_COVERED_ISO, REGISTRY

ROOT = Path(__file__).resolve().parents[1]
FIRST_YEAR = 2010  # monthly series start
MIN_PASSENGERS = 20_000  # an airport gets a page from this many passengers in 12 months
TOP_ROUTES, TOP_AIRLINES, TOP_AIRPORTS = 30, 10, 10  # routes: the list shows 12, the map 30
TOP_CONNECTIONS, TOP_HUBS = 40, 4  # places one stop away, and the hubs shown for each
NAMES = {
    "BR": "Brazil", "AR": "Argentina", "CL": "Chile", "CO": "Colombia",
    "US": "United States", "EU": "Europe",
}  # fmt: skip
PAX = "coalesce(passengers, passengers_paid)"


def month_key(year: int, month: int) -> int:
    return year * 12 + month - 1


def label(key: int) -> str:
    return f"{key // 12}-{key % 12 + 1:02d}"


_db: list[Database] = []  # the connection build() works on


def con() -> duckdb.DuckDBPyConnection:
    return _db[0].con


def q(sql: str) -> pl.DataFrame:
    return pl.DataFrame(con().sql(sql))


def register(name: str, frame: pl.DataFrame) -> None:
    """Load a small frame as a temp table (through Parquet: pyarrow is not a dependency)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{name}.parquet"
        frame.write_parquet(path)
        con().execute(
            f"CREATE OR REPLACE TEMP TABLE {name} AS SELECT * FROM read_parquet(?)", [str(path)]
        )


def coverage() -> dict[str, dict[str, str]]:
    frames = []
    for table in ("route_monthly", "flights", "movements"):
        frames.append(
            q(f"""
                SELECT source_dataset, min(year::INT * 12 + month - 1) AS first,
                       max(year::INT * 12 + month - 1) AS last
                FROM {table} GROUP BY 1
            """)
        )
    cov = pl.concat(frames).group_by("source_dataset").agg(pl.min("first"), pl.max("last"))
    return {
        r["source_dataset"]: {"first": label(r["first"]), "last": label(r["last"])}
        for r in cov.to_dicts()
    }


def sources(today: date) -> list[dict[str, Any]]:
    cov = coverage()
    fresh = freshness({d: c["last"] for d, c in cov.items()}, today)
    out = []
    for country, cls in REGISTRY.items():
        for info in cls.datasets:
            if info.id not in cov:
                continue
            out.append({
                "country": country, "country_name": NAMES.get(country, country),
                "publisher": cls.name, "dataset": info.id, "title": info.title,
                "license": info.license, "attribution": info.attribution,
                "landing_page": info.landing_page, **cov[info.id],
                "months_behind": fresh[info.id]["months_behind"],
                "usual_lag": info.lag_months, "stale": fresh[info.id]["stale"],
            })  # fmt: skip
    return out


def airport_sources() -> pl.DataFrame:
    """Each airport with an ICAO code in a covered country, and the source to read it from."""
    airports = q(
        "SELECT icao, iata, name, city, country, latitude, longitude FROM airports "
        "WHERE icao IS NOT NULL"
    )
    eu = list(EU_COVERED_ISO)
    own = [c for c in REGISTRY if c != "EU"]
    return airports.with_columns(
        pl.when(pl.col("country").is_in(own))
        .then(pl.col("country"))
        .when(pl.col("country").is_in(eu))
        .then(pl.lit("EU"))
        .alias("source")
    ).filter(pl.col("source").is_not_null())


def ends(airports: pl.DataFrame) -> None:
    """A table with one row per airport end of each route_monthly row of the airport's source."""
    register("site_airports", airports.select("icao", "source"))
    con().execute(f"""
        CREATE OR REPLACE TEMP TABLE site_ends AS
        WITH r AS (
            SELECT source_country, year::INT * 12 + month - 1 AS k, origin_icao, destination_icao,
                   coalesce(airline_icao, airline_source) AS airline, airline_name,
                   {PAX} AS pax, flights
            FROM route_monthly
            WHERE year >= {FIRST_YEAR}
        )
        SELECT a.icao AS airport, r.destination_icao AS other,
               r.* EXCLUDE (origin_icao, destination_icao)
        FROM r JOIN site_airports a ON a.icao = r.origin_icao AND a.source = r.source_country
        UNION ALL
        SELECT a.icao AS airport, r.origin_icao AS other,
               r.* EXCLUDE (origin_icao, destination_icao)
        FROM r JOIN site_airports a ON a.icao = r.destination_icao AND a.source = r.source_country
    """)


def coord(value: float | None) -> float | None:
    """Two decimals (about 1 km) are plenty for a map."""
    return None if value is None else round(value, 2)


def last_months() -> dict[str, int]:
    rows = q(
        "SELECT source_country, max(year::INT * 12 + month - 1) AS k FROM route_monthly GROUP BY 1"
    )
    return dict(rows.iter_rows())


def route(r: dict[str, Any], lookup: dict[str, dict[str, Any]]) -> dict[str, Any]:
    a, b = lookup.get(r["a"], {}), lookup.get(r["b"], {})
    return {
        "a": r["a"], "b": r["b"], "pax": r["pax"], "a_iata": a.get("iata"),
        "b_iata": b.get("iata"), "a_city": a.get("city"), "b_city": b.get("city"),
    }  # fmt: skip


def connections(origins: list[str]) -> dict[str, list[dict[str, Any]]]:
    """The places one stop away from each airport, most travelled first, with their hubs."""
    places = _db[0].places()
    pairs = one_stop(_db[0].legs(), places, origins)
    where = {r["icao"]: (coord(r["latitude"]), coord(r["longitude"])) for r in places.to_dicts()}
    out: dict[str, list[dict[str, Any]]] = {}
    for (origin,), rows in pairs.group_by("origin", maintain_order=True):
        found: list[dict[str, Any]] = []
        for (_,), hubs in rows.group_by("destination", maintain_order=True):
            if len(found) == TOP_CONNECTIONS:
                break
            first = hubs.row(0, named=True)
            lat, lon = where.get(first["destination"], (None, None))
            found.append({
                "icao": first["destination"], "iata": first["destination_iata"],
                "city": first["destination_city"] or first["destination_name"],
                "country": first["destination_country"], "lat": lat, "lon": lon,
                "hubs": first["hubs"],
                # each hub: icao, iata, lat, lon, 1 when only its legs to covered countries
                # are known
                "via": [
                    [h["hub"], h["hub_iata"], *where.get(h["hub"], (None, None)),
                     0 if h["hub_complete"] else 1]
                    for h in hubs.head(TOP_HUBS).to_dicts()
                ],
            })  # fmt: skip
        out[origin] = found
    return out


def badge(listed: list[dict[str, Any]]) -> dict[str, Any]:
    """A shields.io endpoint badge: how many datasets are on their usual schedule."""
    late = [s["dataset"] for s in listed if s["stale"]]
    on_time = len(listed) - len(late)
    return {
        "schemaVersion": 1,
        "label": "data",
        "message": f"{on_time}/{len(listed)} sources on schedule",
        "color": "brightgreen" if not late else "orange",
    }


def build(out: Path, db: Database | None = None, min_passengers: int = MIN_PASSENGERS) -> None:
    _db[:] = [db or sky.connect()]
    generated = datetime.now(UTC).replace(microsecond=0).isoformat()
    airports = airport_sources()
    ends(airports)
    last = last_months()
    last_df = pl.DataFrame({"source": list(last), "last": list(last.values())})
    names = airports.select("icao", "iata", "name", "city", "country", "latitude", "longitude")

    # monthly totals per airport, then the 12 months up to its source's latest month
    monthly = q("""
        SELECT airport, source_country AS source, k, sum(pax)::BIGINT AS pax,
               sum(flights)::BIGINT AS flights, count(pax) AS pax_rows
        FROM site_ends GROUP BY ALL
    """).join(last_df, on="source")
    recent = (
        monthly.filter(pl.col("k") > pl.col("last") - 12)
        .group_by("airport", "source", "last")
        .agg(pl.col("pax").sum().alias("pax12"))
    )
    keep = recent.filter(pl.col("pax12") >= min_passengers)
    index = keep.join(names, left_on="airport", right_on="icao").sort("pax12", descending=True)

    # top routes and airlines per airport over the same 12 months
    window = "e.k > l.last - 12"
    register("last_df", last_df)
    routes = q(f"""
        SELECT e.airport, e.other, sum(e.pax)::BIGINT AS pax, sum(e.flights)::BIGINT AS flights
        FROM site_ends e JOIN last_df l ON l.source = e.source_country
        WHERE {window} AND e.other IS NOT NULL GROUP BY ALL
    """)
    airlines = q(f"""
        SELECT e.airport, e.airline, any_value(e.airline_name) AS name,
               sum(e.pax)::BIGINT AS pax, sum(e.flights)::BIGINT AS flights
        FROM site_ends e JOIN last_df l ON l.source = e.source_country
        WHERE {window} AND e.airline IS NOT NULL AND e.airline <> '' GROUP BY ALL
    """)
    all_names = q(
        "SELECT icao, iata, name, city, country, latitude, longitude FROM airports "
        "WHERE icao IS NOT NULL"
    )

    connections_by = connections(index["airport"].to_list())

    if out.exists():
        shutil.rmtree(out)
    (out / "airports").mkdir(parents=True)

    kept = set(index["airport"])
    routes = routes.filter(pl.col("airport").is_in(kept)).join(
        all_names.rename({"icao": "other", "name": "other_name", "iata": "other_iata",
                          "city": "other_city", "country": "other_country",
                          "latitude": "other_lat", "longitude": "other_lon"}),
        on="other", how="left",
    )  # fmt: skip
    routes_by = {
        k[0]: g.sort("pax", descending=True, nulls_last=True).head(TOP_ROUTES)
        for k, g in routes.group_by("airport")
    }
    airlines_by = {
        k[0]: g.sort("pax", descending=True, nulls_last=True).head(TOP_AIRLINES)
        for k, g in airlines.filter(pl.col("airport").is_in(kept)).group_by("airport")
    }
    monthly_by = {
        k[0]: g.sort("k")
        for k, g in monthly.filter(pl.col("airport").is_in(kept)).group_by("airport")
    }

    for row in index.to_dicts():
        icao = row["airport"]
        m = monthly_by[icao]
        doc = {
            "icao": icao, "iata": row["iata"], "name": row["name"], "city": row["city"],
            "country": row["country"], "source": row["source"],
            "source_name": NAMES[row["source"]], "last": label(row["last"]),
            "pax12": row["pax12"],
            "first": label(m["k"].min()),
            "months": [[int(k), p, f] for k, p, f in m.select("k", "pax", "flights").iter_rows()],
            "routes": [
                {"icao": r["other"], "iata": r["other_iata"], "name": r["other_name"],
                 "city": r["other_city"], "country": r["other_country"],
                 "pax": r["pax"], "flights": r["flights"],
                 "lat": coord(r["other_lat"]), "lon": coord(r["other_lon"])}
                for r in routes_by.get(icao, pl.DataFrame()).to_dicts()
            ],
            "airlines": [
                {"code": r["airline"], "name": r["name"], "pax": r["pax"], "flights": r["flights"]}
                for r in airlines_by.get(icao, pl.DataFrame()).to_dicts()
            ],
            "connections": connections_by.get(icao, []),
        }  # fmt: skip
        (out / "airports" / f"{icao}.json").write_text(json.dumps(doc, separators=(",", ":")))

    search = [
        [
            r["airport"],
            r["iata"],
            r["name"],
            r["city"],
            r["country"],
            r["source"],
            r["pax12"],
            coord(r["latitude"]),
            coord(r["longitude"]),
        ]
        for r in index.to_dicts()
    ]
    (out / "airports.json").write_text(
        json.dumps(search, ensure_ascii=False, separators=(",", ":"))
    )

    # one panel per source country
    countries = []
    for source, k_last in sorted(last.items(), key=lambda kv: list(NAMES).index(kv[0])):
        series = q(f"""
            SELECT year::INT * 12 + month - 1 AS k, sum({PAX})::BIGINT AS pax
            FROM route_monthly WHERE source_country = '{source}' AND year >= {FIRST_YEAR}
            GROUP BY 1 ORDER BY 1
        """)
        s = dict(series.iter_rows())
        pax12 = sum(s.get(k, 0) or 0 for k in range(k_last - 11, k_last + 1))
        prev = [s.get(k) for k in range(k_last - 23, k_last - 11)]
        pax_prev = sum(p or 0 for p in prev) if all(p is not None for p in prev) else None
        top_routes = q(f"""
            SELECT least(origin_icao, destination_icao) AS a,
                   greatest(origin_icao, destination_icao) AS b,
                   sum({PAX})::BIGINT AS pax
            FROM route_monthly
            WHERE source_country = '{source}' AND year::INT * 12 + month - 1 > {k_last - 12}
              AND origin_icao IS NOT NULL AND destination_icao IS NOT NULL
            GROUP BY ALL ORDER BY pax DESC NULLS LAST LIMIT {TOP_ROUTES}
        """)
        lookup = {r["icao"]: r for r in all_names.to_dicts()}
        top_airports = index.filter(pl.col("source") == source).head(TOP_AIRPORTS)
        countries.append({
            "source": source, "name": NAMES[source], "last": label(k_last),
            "pax12": pax12, "pax_prev12": pax_prev,
            "months": [[k, p] for k, p in series.iter_rows()],
            "routes": [route(r, lookup) for r in top_routes.to_dicts()],
            "airports": [
                {"icao": r["airport"], "iata": r["iata"], "name": r["name"], "city": r["city"],
                 "pax": r["pax12"]}
                for r in top_airports.to_dicts()
            ],
        })  # fmt: skip

    listed = sources(datetime.now(UTC).date())
    summary = {
        "generated": generated,
        "airports": len(search),
        "sources": listed,
        "countries": countries,
    }
    (out / "freshness.json").write_text(json.dumps(badge(listed)))
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
    )
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"wrote {len(search)} airports, {len(countries)} countries, {size / 1e6:.1f} MB to {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "data")
    build(parser.parse_args().out)


if __name__ == "__main__":
    main()
