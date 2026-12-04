---
pretty_name: skyledger — official air traffic statistics
license: other
license_name: per-source open licences
license_link: https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md
language: [en]
tags: [aviation, airlines, airports, air-traffic, open-data, official-statistics]
size_categories: [10M<n<100M]
configs:
  - config_name: route_monthly
    data_files: "tables/route_monthly/**/*.parquet"
    default: true
  - config_name: flights
    data_files: "tables/flights/**/*.parquet"
  - config_name: movements
    data_files: "tables/movements/**/*.parquet"
  - config_name: airports
    data_files: "reference/airports.parquet"
  - config_name: airlines
    data_files: "reference/airlines.parquet"
---

# skyledger: official air traffic statistics

Monthly passengers, flights, seats and cargo per airline and airport pair, and individual
flights and movements, from the statistics published by the aviation authorities of the
United States (BTS), Brazil (ANAC), Argentina (ANAC), Chile (JAC), Colombia (Aerocivil)
and 35 European countries (Eurostat), in one schema.

This is a mirror of the daily `data-*` releases of
[skyledger](https://github.com/elianlehoux/skyledger), rebuilt from the official files
every day. Explore it in the browser at
[elianlehoux.github.io/skyledger](https://elianlehoux.github.io/skyledger/).

- **Schema**: [docs/schema.md](https://github.com/elianlehoux/skyledger/blob/main/docs/schema.md).
  Tables are Parquet, partitioned by `source_country`, `year` and `month`.
- **Honest data**: a figure a source does not publish is `null`, never estimated.
- **Double counting**: a flight between two covered countries appears in both countries'
  data; filter on `source_country` before adding up.

## Licences

Each row keeps its source (`source_country`, `source_dataset`). The data is published
under the licences of the sources: CC-BY (ANAC Brasil), CC-BY 4.0 (ANAC Argentina), CC0
(JAC Chile), CC BY-SA 4.0 (Aerocivil Colombia), CC BY 4.0 (Eurostat) and public domain
(U.S. BTS). Attribution and what skyledger changes:
[DATA_LICENSE.md](https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md).
skyledger is not affiliated with any aviation authority.
