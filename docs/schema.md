# Canonical schema

<!-- Generated from src/skyledger/schema.py by `uv run python -m skyledger.schema > docs/schema.md`. Do not edit by hand. -->

* Airport codes: ``*_icao`` is the 4-letter ICAO location indicator, ``*_iata`` the
  3-letter IATA code. Airline codes: ``airline_icao`` is the 3-letter ICAO designator,
  ``airline_iata`` the 2-character IATA designator.
* ``*_source`` columns keep the identifier exactly as the source published it (a code
  or, for some sources, a name). They are part of the primary keys so that rows stay
  stable even when a code cannot be mapped to ICAO/IATA yet.
  An empty string means the source left that field blank.
* Every timestamp is timezone-aware UTC (``Datetime("us", "UTC")``).
* A field the source does not provide is ``null``. Values are never invented.

## `route_monthly`

Monthly traffic per airline and airport pair (flight stage). One row per source, month, airline, origin, destination, market and source service label.

Primary key: `source_dataset`, `year`, `month`, `airline_source`, `origin_source`, `destination_source`, `market`, `service_raw`.
Parquet partitions: `source_country` / `year` / `month`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `year` | Int16 | no |  | ≥ 1900 | Calendar year of the period. |
| `month` | Int8 | no |  | ≥ 1; ≤ 12 | Calendar month of the period (1-12). |
| `source_country` | String | no |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 code of the country whose authority published the data. |
| `source_dataset` | String | no |  |  | Identifier of the source dataset (see docs/sources.md), e.g. 'br_anac_stats'. |
| `airline_source` | String | no |  |  | Airline identifier exactly as published by the source (code or name). '0' or empty in some sources for general aviation. |
| `airline_icao` | String | yes |  | `^[A-Z]{3}$` | Airline ICAO designator. |
| `airline_iata` | String | yes |  | `^[A-Z0-9]{2}$` | Airline IATA designator. |
| `airline_name` | String | yes |  |  | Airline name from the skyledger reference table, else as published by the source. |
| `origin_source` | String | no |  |  | Origin airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `origin_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Origin airport ICAO code. |
| `origin_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Origin airport IATA code. |
| `destination_source` | String | no |  |  | Destination airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `destination_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Destination airport ICAO code. |
| `destination_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Destination airport IATA code. |
| `market` | String | no |  | one of `domestic`, `international` | Domestic or international, relative to source_country. |
| `service` | String | no |  | one of `scheduled`, `non_scheduled`, `non_revenue`, `general_aviation`, `training`, `state`, `aerial_work`, `other` | Normalized type of operation. |
| `service_raw` | String | no |  |  | Type of operation exactly as labelled by the source (e.g. 'NÃO REGULAR', 'Vuelo Escuela'). |
| `flights` | Int64 | yes | flights | ≥ 0 | Flights (take-offs) operated in the month; null when the source does not report it. |
| `seats` | Int64 | yes | seats | ≥ 0 | Seats offered. |
| `passengers` | Int64 | yes | passengers | ≥ 0 | Passengers carried, paying + non-paying. |
| `passengers_paid` | Int64 | yes | passengers | ≥ 0 | Paying passengers only. |
| `cargo_kg` | Float64 | yes | kg | ≥ 0 | Freight carried, paid + free, excluding mail. |
| `mail_kg` | Float64 | yes | kg | ≥ 0 | Mail carried. |
| `distance_km` | Float64 | yes | km | ≥ 0 | Great-circle distance between origin and destination, from the airports reference table. |
| `distance_flown_km` | Float64 | yes | km | ≥ 0 | Total distance flown on the route in the month, as reported by the source. |
| `is_provisional` | Boolean | no |  |  | True when the source flags the figures as provisional and subject to revision. |
| `ingested_at` | Datetime(time_unit='us', time_zone='UTC') | no |  |  | When skyledger parsed this row (UTC). |

## `flights`

One row per scheduled or operated flight leg, for sources that publish flight-level records (e.g. ANAC Brasil VRA).

Primary key: `flight_id`.
Parquet partitions: `source_country` / `year` / `month`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `flight_id` | String | no |  |  | Deterministic hash of source_dataset, airline_source, flight_number, origin_source, destination_source and the scheduled (else actual) departure. |
| `year` | Int16 | no |  | ≥ 1900 | Calendar year of the period. |
| `month` | Int8 | no |  | ≥ 1; ≤ 12 | Calendar month of the period (1-12). |
| `source_country` | String | no |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 code of the country whose authority published the data. |
| `source_dataset` | String | no |  |  | Identifier of the source dataset (see docs/sources.md), e.g. 'br_anac_stats'. |
| `airline_source` | String | no |  |  | Airline identifier exactly as published by the source (code or name). '0' or empty in some sources for general aviation. |
| `airline_icao` | String | yes |  | `^[A-Z]{3}$` | Airline ICAO designator. |
| `airline_iata` | String | yes |  | `^[A-Z0-9]{2}$` | Airline IATA designator. |
| `airline_name` | String | yes |  |  | Airline name from the skyledger reference table, else as published by the source. |
| `flight_number` | String | no |  |  | Flight number without airline prefix, as published (leading zeros kept). |
| `origin_source` | String | no |  |  | Origin airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `origin_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Origin airport ICAO code. |
| `origin_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Origin airport IATA code. |
| `destination_source` | String | no |  |  | Destination airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `destination_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Destination airport ICAO code. |
| `destination_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Destination airport IATA code. |
| `market` | String | yes |  | one of `domestic`, `international` | Domestic or international, relative to source_country. |
| `scheduled_departure_utc` | Datetime(time_unit='us', time_zone='UTC') | yes |  |  | Scheduled departure time (UTC). |
| `actual_departure_utc` | Datetime(time_unit='us', time_zone='UTC') | yes |  |  | Actual departure time (UTC). |
| `scheduled_arrival_utc` | Datetime(time_unit='us', time_zone='UTC') | yes |  |  | Scheduled arrival time (UTC). |
| `actual_arrival_utc` | Datetime(time_unit='us', time_zone='UTC') | yes |  |  | Actual arrival time (UTC). |
| `status` | String | no |  | one of `operated`, `cancelled`, `not_reported` | Whether the flight was operated, cancelled or not reported. |
| `line_type_raw` | String | yes |  |  | Source line-type code (VRA 'Código Tipo Linha'). |
| `authorization_code_raw` | String | yes |  |  | Source authorization code (VRA 'Código Autorização (DI)'). |
| `justification_code_raw` | String | yes |  |  | Source delay/cancellation reason code (VRA 'Código Justificativa'). |
| `ingested_at` | Datetime(time_unit='us', time_zone='UTC') | no |  |  | When skyledger parsed this row (UTC). |

## `movements`

One row per landing or take-off recorded at an airport of the reporting country (e.g. ANAC Argentina). Domestic flights appear twice: once at each end.

Primary key: `movement_id`.
Parquet partitions: `source_country` / `year` / `month`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `movement_id` | String | no |  |  | Deterministic hash of the raw source row plus its occurrence number within the source file (identical rows are kept: they can be distinct movements). |
| `year` | Int16 | no |  | ≥ 1900 | Calendar year of the period. |
| `month` | Int8 | no |  | ≥ 1; ≤ 12 | Calendar month of the period (1-12). |
| `source_country` | String | no |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 code of the country whose authority published the data. |
| `source_dataset` | String | no |  |  | Identifier of the source dataset (see docs/sources.md), e.g. 'br_anac_stats'. |
| `movement_time_utc` | Datetime(time_unit='us', time_zone='UTC') | no |  |  | Time of the movement (UTC). |
| `movement_type` | String | no |  | one of `takeoff`, `landing` | Take-off or landing. |
| `airport_source` | String | no |  |  | Reporting airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `airport_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Reporting airport ICAO code. |
| `airport_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Reporting airport IATA code. |
| `other_airport_source` | String | yes |  |  | Other-end airport code exactly as published by the source (may be a national code, e.g. ANAC Argentina 'AER' for Aeroparque). |
| `other_airport_icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | Other-end airport ICAO code. |
| `other_airport_iata` | String | yes |  | `^[A-Z0-9]{3}$` | Other-end airport IATA code. |
| `market` | String | no |  | one of `domestic`, `international` | Domestic or international, relative to source_country. |
| `service` | String | no |  | one of `scheduled`, `non_scheduled`, `non_revenue`, `general_aviation`, `training`, `state`, `aerial_work`, `other` | Normalized type of operation. |
| `service_raw` | String | no |  |  | Type of operation exactly as labelled by the source (e.g. 'NÃO REGULAR', 'Vuelo Escuela'). |
| `airline_source` | String | no |  |  | Airline identifier exactly as published by the source (code or name). '0' or empty in some sources for general aviation. |
| `airline_icao` | String | yes |  | `^[A-Z]{3}$` | Airline ICAO designator. |
| `airline_iata` | String | yes |  | `^[A-Z0-9]{2}$` | Airline IATA designator. |
| `airline_name` | String | yes |  |  | Airline name from the skyledger reference table, else as published by the source. |
| `aircraft_type` | String | yes |  |  | Aircraft type as published (e.g. 'AIB-A320-232'). |
| `registration` | String | yes |  |  | Aircraft registration, when published. |
| `passengers` | Int64 | yes | passengers | ≥ 0 | Passengers on board for this movement. Per-airport figure: a domestic flight counts at both ends. |
| `boarding_passes` | Float64 | yes | passengers | ≥ 0 | Source 'PAX' figure: boarding passes, i.e. passengers / 2 for domestic movements so that country totals are not double counted. |
| `is_provisional` | Boolean | no |  |  | True when the source flags the figures as provisional and subject to revision. |
| `ingested_at` | Datetime(time_unit='us', time_zone='UTC') | no |  |  | When skyledger parsed this row (UTC). |

## `airports`

Airport reference table. Base: OurAirports, completed with official catalogs.

Primary key: `airport_id`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `airport_id` | String | no |  |  | Stable identifier: the OurAirports 'ident' (equals ICAO when one exists). |
| `icao` | String | yes |  | `^[A-Z][A-Z0-9]{3}$` | ICAO location indicator. |
| `iata` | String | yes |  | `^[A-Z0-9]{3}$` | IATA code. |
| `name` | String | no |  |  | Airport name. |
| `city` | String | yes |  |  | Municipality served. |
| `country` | String | no |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 country. |
| `latitude` | Float64 | yes | degrees | ≥ -90; ≤ 90 | Latitude, WGS84. |
| `longitude` | Float64 | yes | degrees | ≥ -180; ≤ 180 | Longitude, WGS84. |
| `airport_type` | String | yes |  |  | OurAirports type (large_airport, heliport, ...). |
| `reference_source` | String | no |  |  | Where this row comes from. |

## `airlines`

Airline reference table, curated by hand for the airlines in the sources.

Primary key: `airline_id`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `airline_id` | String | no |  |  | Stable identifier: ICAO designator when one exists, else a slug. |
| `icao` | String | yes |  | `^[A-Z]{3}$` | ICAO designator. |
| `iata` | String | yes |  | `^[A-Z0-9]{2}$` | IATA designator. |
| `name` | String | no |  |  | Commercial name (e.g. 'JetSMART Argentina'). |
| `country` | String | yes |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 country of the operator. |
| `reference_source` | String | no |  |  | Where this row comes from. |

## `code_aliases`

Maps each identifier a source uses (code or name) to the canonical airport or airline. Lookups normalize the alias to upper case with collapsed spaces.

Primary key: `source_country`, `entity`, `alias`.

| Column | Type | Null | Unit | Constraints | Description |
|---|---|---|---|---|---|
| `source_country` | String | no |  | `^[A-Z]{2}$` | ISO 3166-1 alpha-2 code of the country whose authority published the data. |
| `entity` | String | no |  | one of `airport`, `airline` | What the alias refers to. |
| `alias` | String | no |  |  | Normalized source identifier. |
| `canonical_id` | String | no |  |  | airport_id or airline_id the alias resolves to. |
| `reference_source` | String | no |  |  | Where this mapping comes from. |
