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

### European Union — Eurostat (done, 2026‑12‑04)

Added as `eu_eurostat_routes` (`source_country` `EU`): monthly passengers, flights and seats
per airport pair from the 35 `avia_par_<cc>` tables. See `docs/sources.md`, section 2d.

### Mexico — AFAC: blocked by licence (checked 2026‑12‑04)

- The city-pair file (`sase-<month>-<year>-<date>.xlsx`, sheets `REG NAC`, `REG INT`,
  `FLET NAC`, `FLET INT`: flights, passengers and cargo in kg per month) is published only
  on gob.mx and only for the current year.
- gob.mx's terms (<https://www.gob.mx/terminos>) allow downloading for personal,
  non-commercial use only and forbid redistribution. No open-licence copy was found on
  datos.gob.mx (where "Libre Uso MX" would apply). skyledger publishes its tables, so
  Mexico is not added. If AFAC publishes the data on datos.gob.mx, it can be added quickly:
  the 56 Mexican city names map one-to-one to airports (checked against OurAirports, e.g.
  `SANTA LUCÍA` → MMSM, `DEL BAJIO` → MMLO); foreign cities would stay unresolved.

### United States — BTS T‑100 (download verified 2026‑12‑04, not built yet)

- T-100 Segment (All Carriers) can be downloaded without a browser: GET
  `https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45`,
  then POST the same form back with its hidden `__VIEWSTATE`, `__EVENTVALIDATION` and
  `__VIEWSTATEGENERATOR`, `cboGeography=All`, `cboYear`, `cboPeriod` (1–12 or `All`),
  `btnDownload=Download` and one `on` per wanted field. The answer is a zip with
  `T_T100_SEGMENT_ALL_CARRIER.csv` (August 2026: 48,649 rows, 0.6 MB zipped).
- Fields used: `UNIQUE_CARRIER` (IATA-like), `UNIQUE_CARRIER_NAME`, `ORIGIN`/`DEST` (IATA),
  `ORIGIN_COUNTRY`/`DEST_COUNTRY`, `YEAR`, `MONTH`, `CLASS` (F, G, L, P),
  `DEPARTURES_PERFORMED`, `SEATS`, `PASSENGERS`, `FREIGHT`, `MAIL`. One row per aircraft
  type, so rows must be added up. The page states "Latest Available Data: August 2026",
  usable as the change marker. Public domain (US government work).
- Still to do: a `download` override in the source (the pipeline only GETs URLs), check
  the units of `FREIGHT`/`MAIL` and the meaning of each `CLASS` letter in BTS's own field
  documentation before mapping them, and fixtures.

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
