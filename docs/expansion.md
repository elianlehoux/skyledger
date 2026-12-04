# Where skyledger can grow

Research of 2026‑12‑04: which official open data could be the next connectors, and how
hard each one is. "Verified" means the file or API was downloaded from this environment;
anything else is marked **not verified** and must be checked before writing code (see the
ground rules in [CONTRIBUTING.md](../CONTRIBUTING.md)).

## Done

| Country | Agency | Dataset | Since | Notes |
|---|---|---|---|---|
| Brazil | ANAC | `br_anac_stats`, `br_anac_vra` | 2000 | routes and individual flights |
| Argentina | ANAC | `ar_anac_movements` | 2019 | movements; routes derived |
| Chile | JAC | `cl_jac_traffic` | 1984 | no flights or seats published |
| Colombia | Aerocivil | `co_aerocivil_traffic` | 2020 | paying passengers only; flights and seats |

Details of each in [sources.md](sources.md).

## Next candidates

### Mexico — AFAC (verified, harder)

- Page: <https://www.gob.mx/afac/acciones-y-programas/estadisticas-280404>.
- Monthly Excel workbooks, e.g. the origin–destination file
  `https://www.gob.mx/cms/uploads/attachment/file/1112830/sase-septiembre-2026-27102026.xlsx`
  (sheets `REG NAC`, `REG INT`, `FLET NAC`, …) and the airport file
  `https://www.gob.mx/cms/uploads/attachment/file/1112825/producto-aeropuertos-2006-2026-sep-27102026.xlsx`.
- What it holds: flights, passengers and cargo per **city pair** (names such as
  `ACAPULCO` → `MEXICO`), one column per month, scheduled and charter, domestic and
  international. **No airline, no airport codes.**
- Work needed: discover the newest file from the page (the attachment id and the file
  name change every month), read Excel (a new dependency), and map city names to airports
  with a curated alias table. Mexico City has two airports (MEX, NLU), so a city pair is
  not always an airport pair: keep it at city level or leave the airport null.

### European Union — Eurostat (verified, new region)

- Tables `avia_par_<cc>` (one per reporting country, e.g. `avia_par_es` for Spain):
  "Air passenger transport routes between partner airports and main airports".
- Bulk download, verified:
  `https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/avia_par_es?format=TSV&compressed=true`
  (5.5 MB gzip for Spain). Dimensions: frequency (month/quarter/year), unit (passengers,
  flights, seats), measure, and the airport pair as ICAO codes (`ES_GCFV_AT_LOWW`).
- What it holds: monthly passengers, flights and seats per airport pair, for every EU/EEA
  country. **No airline.** Spain's file ended in 2024 when checked, so the lag can be a year.
- Fits `route_monthly` with `airline_*` null. Licence: Eurostat reuse policy (attribution).
  Would make skyledger useful outside Latin America at once.

### United States — BTS T‑100 (not verified)

- The Bureau of Transportation Statistics publishes T‑100 segment and market data
  (monthly, per carrier and airport pair, with seats, passengers, freight and mail) through
  TranStats (<https://www.transtats.bts.gov/>). Downloads there go through a form, so an
  automated path still has to be found and tested. Public domain (US government work).

### Not researched yet

Peru, Ecuador, Uruguay, Paraguay, Bolivia and Central America: no source checked so far.
Anyone who knows where these authorities publish their traffic data is welcome to open an
issue with the link.

## Ideas beyond more countries

- **Fill gaps where a country publishes less**: seats for Argentina (the *Conectividad
  Aérea* dataset, blocked by an anti‑bot check today), flights and seats for Chile.
- **Airport movements** for Colombia (`jh8x-n6h6`, operations per airport since 2017, with
  ICAO codes) would add a `movements`‑style view.
- **ADS‑B** (OpenSky and similar) for flight tracks and recent weeks not yet published by
  the authorities.
