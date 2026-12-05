# Data sources — Phase 0 research

Research date: **2026-12-03**. Everything below was verified by actually downloading
files (or byte ranges of them) from this environment, unless marked **UNVERIFIED**.

## Summary

| ID | Country | Dataset | Grain | Access | Format | Coverage | Update / lag | License | Status |
|---|---|---|---|---|---|---|---|---|---|
| `br_anac_stats` | BR | Dados Estatísticos do Transporte Aéreo | month × airline × O/D × nature × flight group | Direct HTTP (file listing) | CSV `;`, UTF‑8 BOM (full file) / Latin‑1 (per‑year files) | 2000‑01 → 2026‑10 | Monthly (~day 20); file regenerated daily; ~1–2 months lag | CC‑BY (dados.gov.br) | ✅ downloadable |
| `br_anac_vra` | BR | Voo Regular Ativo (VRA) | one row per scheduled/operated flight leg | Direct HTTP (file listing) | CSV `;` UTF‑8 BOM (+ JSON twin) | 2000‑01 → 2026‑10 | Monthly, ~day 28 of following month (~1 month lag); old months get re‑published | CC‑BY (dados.gov.br) | ✅ downloadable |
| `ar_anac_movements` | AR | Aterrizajes y despegues procesados por ANAC | one row per landing/take‑off movement | CKAN API (`datos.transporte.gob.ar`, mirrored on `datos.gob.ar`) | CSV `;` UTF‑8 | 2019‑01 → 2026‑10 | Monthly (yearly file replaced in place); last 2–3 months PROVISORIO | CC‑BY‑4.0 | ✅ downloadable |
| `ar_yvera_conectividad` | AR | Conectividad Aérea (Min. Turismo, from ANAC SIAC) | month × route × airline (aggregated) | CKAN (`datos.yvera.gob.ar`) | CSV | 2017 → ~2026‑07 | Irregular (last 2026‑08‑26) | CC‑BY‑4.0 | ⛔ **blocked**: Cloudflare bot challenge (HTTP 403) |
| `cl_jac_traffic` | CL | Tráfico Aéreo (mensual + histórico), JAC | month × airline × flight stage (IATA) × domestic/international | CKAN API (`datos.gob.cl`) | CSV `;` UTF‑8, two files | 1984‑01 → 2026‑10 | Monthly (~day 20); historical file yearly | CC0 | ✅ downloadable (verified 2026‑12‑04) |
| `co_aerocivil_traffic` | CO | Transporte Aéreo – Tráfico por Equipo, Aerocivil | month × airline (ICAO) × airport pair (IATA) × aircraft type × flight type | Socrata API (`datos.gov.co`, id `djjf-g4q4`) | CSV `,` UTF‑8, one query per year | 2020‑01 → 2026‑09 | Quarterly | CC BY‑SA 4.0 | ✅ downloadable (verified 2026‑12‑04) |
| `eu_eurostat_routes` | EU | Air passenger transport routes between partner airports and main airports (`avia_par_<cc>`), Eurostat | month × reporting airport × partner airport (ICAO) × departures/arrivals | Eurostat dissemination API (TOC + SDMX 2.1 bulk TSV) | TSV, gzip, one file per reporting country | 1993‑01 → 2024‑12 (UK until 2019‑12) | Yearly‑ish; ~1 year lag | CC BY 4.0 | ✅ downloadable (verified 2026‑12‑04) |
| `us_bts_t100` | US | Air Carrier Statistics, T-100 Segment (All Carriers), BTS | month × carrier × airport pair (IATA) × service class × aircraft type | TranStats download form (GET + POST back) | CSV in a zip, one per year | 1990‑01 → 2026‑08 | Monthly; ~3 months lag | Public domain (U.S. Government work) | ✅ downloadable (verified 2026‑12‑04) |
| `ref_ourairports` | — | OurAirports `airports.csv` | airport | Direct HTTP (GitHub Pages mirror) | CSV `,` UTF‑8 | global | Nightly | Public domain | ✅ |
| `ref_ar_aerodromos` | AR | Aeródromos y helipuertos (ANAC/MADHEL) | aerodrome | WFS GeoJSON (`ide.transporte.gob.ar`) | GeoJSON | 588 AR aerodromes | Irregular (2026‑10‑20) | "Other (Open)" | ✅ |
| `ref_wikidata_airlines` | — | Wikidata airlines (P230 ICAO, P229 IATA) | airline | SPARQL | CSV/JSON | ~3.6k airlines with ICAO | live | CC0 | ✅ (ambiguous codes, see below) |

---

## 1. Brazil — ANAC

ANAC hosts a plain nginx‑style directory listing at
`https://sistemas.anac.gov.br/dadosabertos/` — no auth, supports `HEAD`, `Range`,
`Last-Modified` and `ETag`. This is the path to scrape.

> `dados.gov.br` lists both datasets (licence **Creative Commons Attribution / `cc-by`**),
> but its API (`/api/3/action/*`, `/api/publico/*`) answers **HTTP 401** to anonymous
> scripted clients. We use dados.gov.br only as the licence of record, not for downloads.

### 1.1 `br_anac_stats` — Dados Estatísticos do Transporte Aéreo

**URLs**

- Full history, one file (preferred):
  `https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/Dados%20Estat%C3%ADsticos%20do%20Transporte%20A%C3%A9reo/Dados_Estatisticos.csv`
  — 362 MB, `Last-Modified: Thu, 03 Dec 2026 04:14:05 GMT` (regenerated daily even when
  the content does not change → must compare by content checksum, not by date).
  Same folder has JSON split by decade (`Dados_Estatisticos_2021_a_2030.json`, 222 MB…).
- Per year (smaller, good for incremental updates):
  `https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos/2026.csv/@@download/file`
  (8.3 MB, weak ETag). 2000–2022 live under inconsistent paths
  (`.../arquivos/base-de-dados-divididas-por-ano/resumo_anual_YYYY.csv/@@download/file` and
  `.../dados-estatisticos/resumo_anual_YYYY.csv/@@download/file`) → discover by parsing
  the hrefs on `https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos`.
- Landing page: <https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos>

**Format quirks**

| | Full file `Dados_Estatisticos.csv` | Per‑year `YYYY.csv` |
|---|---|---|
| Encoding | UTF‑8 with BOM | **ISO‑8859‑1** |
| Line 1 | `Atualizado em: 2026-12-03` (skip) | header |
| Header style | `"EMPRESA_SIGLA"` (snake, quoted) | `EMPRESA (SIGLA)` (spaces/parentheses, accents) |
| Quoting | all fields quoted | none |
| Separator / EOL | `;` / CRLF | `;` / CRLF |
| Decimals | comma (`409,08`) | comma |
| Missing | `""` | empty |

**Columns** (38; full‑file names; per‑year names are the same words with spaces/parentheses)

| Column | Meaning | Unit / values |
|---|---|---|
| `EMPRESA_SIGLA` | Airline code — **ICAO 3‑letter in almost all rows**; seen `1ED` (non‑ICAO) | text |
| `EMPRESA_NOME` | Airline legal name, upper case (`JETSMART AIRLINES S.A - ARGENTINA`) | text |
| `EMPRESA_NACIONALIDADE` | `BRASILEIRA` / `ESTRANGEIRA` | enum |
| `ANO`, `MES` | Year, month (1–12) | int |
| `AEROPORTO_DE_ORIGEM_SIGLA` / `_DESTINO_SIGLA` | Airport **ICAO** code (`SBGR`, `KJFK`); origin sometimes empty in 2000 rows | text |
| `…_NOME`, `…_UF`, `…_REGIAO`, `…_PAIS`, `…_CONTINENTE` | Airport name / BR state / BR region / country (PT) / continent (PT) | text |
| `NATUREZA` | `DOMÉSTICA` / `INTERNACIONAL` | enum |
| `GRUPO_DE_VOO` | `REGULAR` / `NÃO REGULAR` / `IMPRODUTIVO` (non‑revenue: ferry, positioning) | enum |
| `PASSAGEIROS_PAGOS`, `PASSAGEIROS_GRATIS` | Paying / free passengers | pax |
| `CARGA_PAGA_KG`, `CARGA_GRATIS_KG`, `CORREIO_KG`, `BAGAGEM_KG` | Cargo paid / free, mail, baggage | kg |
| `ASK`, `RPK`, `ATK`, `RTK` | Available seat‑km, revenue pax‑km, available tonne‑km, revenue tonne‑km | km‑based |
| `COMBUSTIVEL_LITROS` | Fuel | litres |
| `DISTANCIA_VOADA_KM` | Total distance flown in the month on that row (**sum over flights, not route distance**) | km |
| `DECOLAGENS` | Take‑offs (= flights) | count |
| `CARGA_PAGA_KM`, `CARGA_GRATIS_KM`, `CORREIO_KM` | Cargo/mail × km | kg·km |
| `ASSENTOS` | Seats offered | seats |
| `PAYLOAD` | Payload capacity offered | kg |
| `HORAS_VOADAS` | Block/flight hours (decimal comma) | hours |

2026 profile: 32,409 rows Jan–Oct; 115 airline codes; 18,982 domestic / 13,427 international;
REGULAR 20,605 / NÃO REGULAR 7,955 / IMPRODUTIVO 3,849.

**Notes for the schema**

- Grain matches `route_monthly` almost 1:1. Rows are **segment‑level (O/D of the flight
  stage)**, keyed by airline × origin × destination × month × NATUREZA × GRUPO_DE_VOO.
- No IATA codes anywhere → IATA comes from reference tables.
- Route distance = `DISTANCIA_VOADA_KM / DECOLAGENS` (when DECOLAGENS > 0), or great‑circle
  from airport coordinates. To decide.
- ANAC warns raw data can differ from its official reports, and some months have known
  outliers flagged on the landing page.
- Same airline brand can appear with two codes (JetSMART: `JAT` Chile, `JES` Argentina).

**Citation**: "Fonte: Agência Nacional de Aviação Civil (ANAC) — Dados Estatísticos do
Transporte Aéreo, https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/dados-estatisticos,
licença CC‑BY."

### 1.2 `br_anac_vra` — Voo Regular Ativo

**URL pattern** (discover by listing, do **not** construct names):
`https://sistemas.anac.gov.br/dadosabertos/Voos%20e%20opera%C3%A7%C3%B5es%20a%C3%A9reas/Voo%20Regular%20Ativo%20(VRA)/{YYYY}/{MM - MêsPT}/VRA_*.csv`

- Folder names: `01 - Janeiro` … `12 - Dezembro` (accent in `03 - Março`).
- File names are inconsistent: `VRA_202610.csv` (recent) vs `VRA_20156.csv`, `VRA_20041.csv`
  (old, month not zero‑padded).
- Future‑month folders exist but are empty (`2026/11`, `2026/12`).
- Each month ~6–13 MB CSV (JSON twin ~3× bigger). Old months get republished
  (e.g. 2024/08 modified 2026‑10‑02) → incremental updates must re‑check every month via
  listing date + size, and checksum.
- Landing page: <https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/historico-de-voos>.
  Code dictionaries: a gov.br page (since Apr‑2020, the page body didn't render for scripts)
  and IAC 1504 PDF (before Apr‑2020): <https://pergamum.anac.gov.br/pergamum/vinculos/IAC1504.pdf>.

**Format**: UTF‑8 BOM, line 1 `Atualizado em: YYYY-MM-DD` (skip), `;`, all quoted, CRLF.

**Columns** (12, same since 2000):

| Column | Meaning | Values seen |
|---|---|---|
| `ICAO Empresa Aérea` | Airline ICAO | `GLO`, `TAP`, `CCA`… |
| `Número Voo` | Flight number (string, keep leading zeros) | `1695`, `0005` |
| `Código Autorização (DI)` | Authorisation type code | `0`, `2`, `7`… **meaning UNVERIFIED** |
| `Código Tipo Linha` | Line type | 2026‑10: `N` 70,019 · `I` 13,993 · `G` 1,949 · `C` 1,169; older files also `E`, `R` |
| `ICAO Aeródromo Origem` / `Destino` | Airports ICAO | |
| `Partida Prevista`, `Partida Real`, `Chegada Prevista`, `Chegada Real` | Scheduled/actual times | **two formats**: `2026-10-15 20:00:00` (recent) and `01/06/2015 14:58` (old). Empty as `""` **or the literal string `null`** |
| `Situação Voo` | `REALIZADO` / `CANCELADO` | 2026‑10: 84,465 / 2,665 |
| `Código Justificativa` | Delay/cancel reason code | `N/A` in all of 2026‑10; `XS` etc. in older data |

Tipo Linha meaning (**UNVERIFIED, from memory of the pre‑2020 dictionary — to confirm**):
N = domestic mixed, C = domestic cargo, I = international mixed, G = international cargo,
R = regional, E = special, H = sub‑regional, L = postal, X = extra.

**⚠️ Timezone — not documented on the page.** Inference from the data (2026‑10, domestic
scheduled departures by hour): low at 00–01h and peaks at 08h and 17h. That pattern only
makes sense in **Brasília local time**, not UTC (in UTC the evening bank 21–22h local would
show up as a peak at 00–01h). Flights to/from abroad (TAP LPPT→SBSG 13:40→21:15 = 7h35)
are consistent with a single clock for both ends, not with each airport's local time.
**Working assumption: all four timestamps are in America/Sao_Paulo** (with Brazilian DST
up to 2019) and get converted to UTC. Needs your confirmation or an official source.

**Broken months (found 2026‑12‑04, full history run)**

- **2020‑02 and 2020‑03**: in 323,676 and 258,092 rows every time column and `Situação
  Voo` contain `Microsoft.SqlServer.Dts.Pipeline.BlobColumn`, the name of ANAC's export
  component instead of the value. Without any time a flight cannot be told apart from the
  others with the same number and route, so these rows are dropped
  (`rows_without_time_dropped` in the manifest) and the two months have no individual
  flights. Monthly route totals for those months still come from `br_anac_stats`.
- **2007‑02**: 42 times are a bare date (`04/02/2007`); they become null
  (`times_without_hour`), and the 49 rows left with no time at all are dropped.
- Elsewhere the artifact is read as a missing value and the status as `not_reported`.

**Citation**: "Fonte: ANAC — Voo Regular Ativo (VRA), https://www.gov.br/anac/pt-br/assuntos/dados-e-estatisticas/historico-de-voos, licença CC‑BY."

---

## 2. Argentina — ANAC

ANAC Argentina publishes no other machine‑readable traffic data of its own:
`argentina.gob.ar/anac/estadisticas` only shows safety‑reporting (PNSO) dashboards;
`datos.anac.gob.ar` is a default nginx page. Traffic data comes through the Transport and
Tourism CKAN portals.

### 2.1 `ar_anac_movements` — Aterrizajes y despegues procesados por ANAC

- CKAN dataset: `https://datos.transporte.gob.ar/api/3/action/package_show?id=21038a1a-c3c7-4494-b76a-3a2a8fbb83b5`
  (harvested to `datos.gob.ar` as `aterrizajes-y-despegues-procesados-por-la-administracion-nacional-de-aviacion-civil-anac`).
- One **resource per year**, 2019–2026. Resource IDs are stable, but **the download filename
  changes each month** (e.g. `.../download/202610-informe-ministerio-vf-actualiz.csv`) → always
  resolve URLs through `package_show`; use `last_modified` + HTTP `ETag`/`Last-Modified`.
- Old years are still re‑uploaded (2019 on 2026‑12‑02; 2020–2025 on 2026‑04‑06).
- Size: 2026 Jan–Oct = 52 MB, 463,994 rows.
- Licence: **CC‑BY‑4.0**. Publisher: Secretaría de Transporte (data by ANAC).

**Format**: UTF‑8 (no BOM), `;`, unquoted, CRLF. Numbers with decimal comma in some years
(`167,00`, `83,50`).

**Columns** (12; **2026 adds a 13th, `Matrícula`**, between `Aeronave` and `Pasajeros`):

| Column | Meaning (from CKAN data dictionary) |
|---|---|
| `Fecha UTC` | Date, `DD/MM/YYYY`, **UTC** |
| `Hora UTC` | Time `H:MM`, **UTC** (dictionary notes Argentina is UTC‑3) |
| `Clase de Vuelo (todos los vuelos)` | `Regular`, `No Regular`, `Vuelo Privado con Matrícula Nacional/Extranjera`, `Vuelo Escuela`, `Vuelo Oficial Nacional/Extranjero`, `Vuelo de Adiestramiento`, `Trabajo Aéreo` |
| `Clasificación Vuelo` | `Doméstico` / `Internacional` (2019: `Domestico`, no accent) |
| `Tipo de Movimiento` | `Despegue` / `Aterrizaje` (2019: upper case) |
| `Aeropuerto` | Argentine airport where the movement happened — **ANAC 3‑letter local code, NOT IATA** (`AER` = Aeroparque/SABE/AEP, `SIS` = Resistencia/SARE/RES, `DOZ` = Mendoza/SAME/MDZ) |
| `Origen / Destino` | Other end: ANAC local code for domestic, **ICAO** for foreign airports; ~7% of international rows hold **numeric codes** (`2278`, `3073`…) of unknown meaning |
| `Aerolinea Nombre` | Airline **name only** (no ICAO/IATA); `0` for general aviation (146k rows in 2026); ~1,000 distinct strings |
| `Aeronave` | Aircraft type (`AIB-A320-232`), often `0` |
| `Matrícula` (2026 only) | Registration |
| `Pasajeros` | Passengers on that movement. Domestic flights are recorded at both ends |
| `PAX` | Boarding passes: for domestic = `Pasajeros / 2` (can be `83,50`); use for country totals |
| `Calidad dato` | `DEFINITIVO` / `PROVISORIO` (last 2–3 months) |

2026 profile: Regular 290,909; Doméstico 354,004 / Internacional 109,990; top airports
AER, EZE, MOR, FDO, CBA, DOZ.

**Notes for the schema**

- **No flight number, no scheduled time, no seats, no cargo, no airline code.**
  So it fits neither `flights` nor `route_monthly` directly:
  - `route_monthly` can be built by aggregating departures (`Despegue`) for domestic
    (to avoid counting each flight twice), plus both directions for international, with
    `flights` = count of movements, `passengers` = `Pasajeros` of the departure row,
    `seats`/`cargo_kg`/`mail_kg`/`distance_km` = `null`.
  - A per‑movement table (`movements`) is the honest raw form. Fitting it into `flights`
    would mean pairing take‑offs with landings, which is heuristic.
- Airport mapping coverage (2026 movement codes → ICAO): OurAirports `local_code` 99.78%
  of rows, ANAC aerodrome WFS `trigrama_a` 99.76%, both together **99.84%**
  (unmapped: `RAT`, `HAL`, `MLE`, `HDH`… → curated seed table).
- Airlines must be resolved **by name** → curated alias table (`AEROLINEAS ARGENTINAS SA`
  → ARG/AR, `FB LÍNEAS AÉREAS - FLYBONDI` → FBZ/FO, `JETSMART AIRLINES S.A.` → JES/WJ…).

**Citation**: "Fuente: Administración Nacional de Aviación Civil (ANAC) vía Secretaría de
Transporte, datos.transporte.gob.ar, licencia CC‑BY 4.0."

### 2.2 `ar_yvera_conectividad` — Conectividad Aérea (blocked)

- CKAN dataset on `datos.gob.ar` (`conectividad-aerea`), resources on `datos.yvera.gob.ar`:
  `base_microdatos.csv` (aggregated frequencies), `vuelos_asientos_pasajeros.csv` (by day),
  `rutas_por_mes.csv`, `aerolineas_por_trimestre.csv`, `aeropuertos.csv`, plus a PDF data sheet.
- Content per description: flights, **seats**, passengers, routes and airlines from ANAC SIAC,
  2017 → present. **It would fill the gaps of 2.1 (seats, 2017–2018).**
- **Every download returns HTTP 403 with a Cloudflare "Just a moment…" JS challenge.**
  I did not try to bypass it. Options: you send me sample files to use as fixtures, or we
  leave this source for v2.

---

## 2b. Chile — Junta de Aeronáutica Civil (JAC)

Researched and verified on **2026‑12‑04** by downloading both files.

### 2b.1 `cl_jac_traffic` — Tráfico Aéreo

- CKAN package `trafico-aereo` on `datos.gob.cl`
  (`https://datos.gob.cl/api/3/action/package_show?id=trafico-aereo`), organization
  `junta_de_aeronautica_civil`. Licence **Creative Commons CCZero (`cc-zero`)**.
- JAC documents the files at <https://jac-mtt.github.io/jac-docs/docs/series/trafico-aereo/>
  (column meanings below come from there).
- Two CSV resources (plus a KPI file and an Excel copy we do not use):
  - `.../download/trafico.csv` — "Tráfico Aéreo Mensual", **2022‑01 → latest month**, ~4 MB,
    updated around day 20 for the previous month.
  - `.../download/trafico_historico.csv` — "Tráfico Aéreo Mensual Histórico", **1984‑01 →
    2025‑12**, ~40 MB, 251k rows, updated yearly. JAC reprocessed the series from January
    2022, so skyledger reads the historical file **only for years before 2022** and the
    monthly file from 2022 (it fails loudly if the monthly file stops starting in 2022).
- Format: UTF‑8 (no BOM), `;`, decimal point. Revisions are published every March.

| Column | Meaning (JAC docs) | skyledger |
|---|---|---|
| `Año`, `Mes` | period | `year`, `month` |
| `Cod_Operador`, `Operador`, `Grupo` | airline code (IATA for current airlines; numbers such as `31` in old years), name, group | `airline_source` (IATA resolution), name as fallback |
| `ORIG_1`, `DEST_1` (+ `_N`, `_PAIS`) | stage origin/destination, **IATA**, directional | `origin_source`, `destination_source` |
| `ORIG_2`, `DEST_2`, `OPER_2` | the same stage as a city pair (Chilean end first) with `LLEGAN`/`SALEN` | not used |
| `NAC` | `NACIONAL` / `INTERNACIONAL` | `market` |
| `PASAJEROS` | paying passengers | `passengers_paid`; `passengers` = `PASAJEROS + PAX_LIB` |
| `PAX_LIB` | free passengers | (in `passengers`) |
| `CARGA (Ton)` | total cargo, tonnes | `cargo_kg` (× 1000) |
| `CAR_LIB` | free cargo, kg | not used (part of the total) |
| `CORREO` | paying mail, kg | `mail_kg` |
| `Distancia` | straight‑line distance | not used (skyledger computes `distance_km`) |

**Not published**: flights, seats, flight type → `flights`, `seats` null; `service` =
`other`, `service_raw` = `""`.

**Quirks found**

- One stage is often split over several rows (passengers in one, cargo in another): rows
  with the same month, code, stage and market are **added up**.
- Under code `JA`, 546 cargo rows of the 2022+ file appear twice, under `JETSMART` and
  `JETSMART COLOMBIA` with identical figures (~3.6 kt of 2.08 Mt cargo). They are summed as
  published; this may double‑count that cargo.
- `PAX_LIB` (free passengers) is blank in ~57k rows before 2020 (none since). There the
  total is unknown, so `passengers` is null and only `passengers_paid` is filled; use
  `passengers_paid` for long Chilean series.
- One negative cargo value (`UC`, SCL→BOG, 2024‑12, −1.73 t), a correction entry: stored
  as null.
- Old years use numeric operator and airport codes (`505`, `610`) and city codes (`NYC`,
  `BUE`, `PAR`); they stay unresolved (null ICAO), with the source code kept.

**Citation**: "Fuente: Junta de Aeronáutica Civil (JAC), Chile — Tráfico Aéreo,
datos.gob.cl, licencia CC0."

---

## 2c. Colombia — Aerocivil

Researched and verified on **2026‑12‑04** by downloading 2020, 2025 and 2026.

### 2c.1 `co_aerocivil_traffic` — Transporte Aéreo – Tráfico por Equipo

- Socrata dataset `djjf-g4q4` on `datos.gov.co`
  (<https://www.datos.gov.co/d/djjf-g4q4>), publisher "Unidad Administrativa Especial de
  Aeronáutica Civil - AEROCIVIL". Licence **Creative Commons Attribution | Share Alike 4.0
  International**. Update frequency "Trimestral"; 2020‑01 → 2026‑09 at the time of writing,
  ~225k rows.
- Discovery: `GET https://www.datos.gov.co/resource/djjf-g4q4.json?$select=a_o&$group=a_o`
  lists the years. Each year is downloaded as
  `https://www.datos.gov.co/resource/djjf-g4q4.csv?$where=a_o='YYYY'&$order=:id&$limit=1000000`
  (HEAD gives `ETag` and `Last-Modified`).
- Format: UTF‑8, `,`, every field quoted.
- Sister datasets, not used: `gb6w-ynu4` (Tráfico Origen‑Destino: passengers and cargo, no
  flights or seats) and `jh8x-n6h6` (Operaciones aéreas acumuladas: operations per airport,
  ICAO codes, from 2017).

| Column | Meaning (dataset column descriptions) | skyledger |
|---|---|---|
| `a_o`, `mes` | period | `year`, `month` |
| `sigla_empresa`, `nombre` | airline **ICAO** designator ("Sigla OACI"), name | `airline_source` (ICAO), name as fallback |
| `origen`, `destino` (+ name, city, department, country, continent) | airports, **IATA** | `origin_source`, `destination_source` |
| `tipo_de_equipo` | aircraft type (ICAO Doc 8643) | summed over |
| `tipo_vuelo` | `R` Regular, `N` No Regular, `C` Charter, `T` Taxi Aéreo, `A` Adicional | `service`: scheduled / non_scheduled / non_scheduled / non_scheduled / other; `service_raw` = the letter |
| `tr_fico` | `N` Nacional, `I` Internacional, `E` Especial | `market`: domestic / international / international |
| `n_mero_de_vuelos` | flights | `flights` |
| `sillas_ofrecidas` | seats for sale | `seats` |
| `pasajeros_a_bordo` | **paying** passengers (free ones and infants excluded) | `passengers_paid`; `passengers` null |
| `pasajeros_tr_nsito`, `carga_tr_nsito_kg` | same‑flight‑number through traffic | not used |
| `carga_correo_a_bordo_kg` | cargo **and** mail together, kg | not used: `cargo_kg`, `mail_kg` null |
| `horas_bloque`, `carga_ofrecida_kg` | block hours, cargo capacity | not used |

**Quirks found**

- One row per aircraft type: rows with the same month, airline, airport pair, traffic and
  flight type are added up (86k rows → 66k routes over 2020/2025/2026).
- `E` (Especial) rows are flights of Colombian operators that do not touch Colombia
  (e.g. PTY→EIS, CCS→MAR); they are `international`.
- ~136 airport codes are Aerocivil's own codes for small airfields (`9CU`, `7GV`), not IATA:
  they stay unresolved. Some operator codes are not ICAO (`1AE`, `0EC`): `airline_icao`
  null, name kept.
- `pasajeros_a_bordo` is blank in 8 rows of 2020/2025/2026 → null.

**Citation**: "Fuente: Unidad Administrativa Especial de Aeronáutica Civil (Aerocivil),
Colombia — Tráfico por Equipo, datos.gov.co, licencia CC BY‑SA 4.0."

---

## 2d. Europe — Eurostat

Researched and verified on **2026‑12‑04** by downloading the tables of Luxembourg, Germany
and the United Kingdom.

### 2d.1 `eu_eurostat_routes` — Air passenger transport routes between partner airports and main airports

- One table per reporting country, `avia_par_<cc>`: 35 at the time of writing (EU members
  except Czechia, plus IS, NO, CH, UK, BA, ME, MK, RS, TR). They are listed in Eurostat's
  table of contents, `https://ec.europa.eu/eurostat/api/dissemination/catalogue/toc/txt?lang=en`
  (tab separated; columns `title`, `code`, `type`, `last update of data`, …, `data start`,
  `data end`). skyledger uses `last update of data` to skip tables that did not change.
- Each table is downloaded whole:
  `https://ec.europa.eu/eurostat/api/dissemination/sdmx/2.1/data/avia_par_<cc>?format=TSV&compressed=true`
  (Germany: 11 MB gzip, 75,844 rows × 401 period columns, read in under a second).
- Licence: Eurostat's copyright notice — **CC BY 4.0**, acknowledge the source and indicate
  changes (<https://ec.europa.eu/eurostat/help/copyright-notice>). Methodology:
  <https://ec.europa.eu/eurostat/cache/metadata/en/avia_pa_esms.htm>.

Format: the first column is `freq,unit,tra_meas,airp_pr\TIME_PERIOD`, the dimensions joined
by commas; every other column is one period, written `YYYY`, `YYYY-Qn` or `YYYY-MM` with a
trailing space. Values are `:` (not available), a number, or a number and a flag (`1234 b`,
break in series).

| Dimension | Values | skyledger |
|---|---|---|
| `freq` | `A` year, `Q` quarter, `M` month | only `M` |
| `unit` | `PAS`, `FLIGHT`, `SEAT` | implied by `tra_meas` |
| `tra_meas` | `PAS_BRD` passengers on board, `PAS_CRD` passengers carried, `CAF_PAS` commercial passenger flights, `ST_PAS` passenger seats; each also as `_DEP` (departures) and `_ARR` (arrivals) | `PAS_BRD_*` → `passengers`, `CAF_PAS_*` → `flights`, `ST_PAS_*` → `seats`; `PAS_CRD` and the totals without a suffix are not used |
| `airp_pr` | `<reporting country>_<ICAO>_<partner country>_<ICAO>`, e.g. `LU_ELLX_DE_EDDF` (Eurostat writes `EL` for Greece, `UK` for the UK) | `_DEP`: origin = reporting airport; `_ARR`: origin = partner airport; `*_source` keep the country prefix (`LU_ELLX`) |

**Each flight once.** A flight between two reporting countries is declared twice, as a
departure by one and an arrival by the other (Luxembourg → Frankfurt, December 2019:
7,687 passengers declared by Luxembourg; Germany declares the same flights). Eurostat's own
totals keep the departure declaration, and so does skyledger: an arrival is used only when
the partner country did not report that year (Tunisia always; the UK from 2020, its last
year in Eurostat being 2019). The years each country reported are copied from the table of
contents into `REPORTING` in `eu_eurostat.py`; an update logs a warning if they change.

**Quirks found**

- Only **main airports** report (over 150,000 passengers a year). Arrivals at a main
  airport from a small airport inside a reporting country are lost (that country's
  departure is not published, and the arrival is dropped as a duplicate).
- Domestic flights are declared at both ends too; the same rule keeps them once.
- Basel-Mulhouse (LFSB) is a binational airport published twice, as `FR_LFSB` and
  `CH_LFSB`: its French and Swiss sectors, different flights (Porto → Basel, 2018‑11:
  9,284 and 0 passengers). Both the French and the Swiss tables publish it. To keep the
  two apart, `origin_source` / `destination_source` keep Eurostat's country prefix
  (`FR_LFSB`, `DE_EDDF`) for every airport; `origin_icao` / `destination_icao` hold the
  plain code, so a query by airport adds both sectors up.
- Some values carry a flag after the missing mark (`: @C`, confidential): missing.
- No airline, cargo, mail or scheduled/charter split: `airline_*` null (`airline_source`
  `""`), `service` `other`, `cargo_kg`/`mail_kg` null. `market` is `domestic` when both
  airports are in the same country.
- Monthly data are complete up to 2024‑12 for most countries, i.e. about a year behind;
  some countries published only quarterly or yearly figures in early years, which are not
  used.
- `source_country` is `EU` for every row; the reporting country is the country of the
  departure airport (or of the arrival airport for kept arrivals).

**Citation**: "Source: Eurostat, air passenger transport routes (avia_par_*), licence CC BY
4.0."

## 2e. United States — BTS

### 2e.1 `us_bts_t100` — Air Carrier Statistics, T-100 Segment (All Carriers)

- Every non-stop segment flown by U.S. and foreign carriers with at least one end in the
  United States (including its territories), per month, carrier, airport pair, service
  class and aircraft type. Years 1990 to the latest month.
- TranStats has no file listing. A year is downloaded by fetching the download form
  (`https://www.transtats.bts.gov/DL_SelectFields.aspx?gnoyr_VQ=FMG&QO_fu146_anzr=Nv4%20Pn44vr45`)
  and posting it back with its hidden `__VIEWSTATE`, `__VIEWSTATEGENERATOR` and
  `__EVENTVALIDATION`, `cboGeography=All`, `cboYear`, `cboPeriod=All`,
  `btnDownload=Download` and one `on` per field. The answer is a zip with one CSV.
- The form says "Latest Available Data: August 2026"; skyledger uses it as the change
  marker of the latest two years and treats older years as settled (`--force` refetches
  them).
- Licence: public domain (work of the U.S. Government).

| Source column | skyledger | Notes |
|---|---|---|
| `UNIQUE_CARRIER`, `UNIQUE_CARRIER_NAME` | `airline_source`, resolved through `airline_aliases.csv` | BTS uses IATA codes and adds `(1)`, `(2)` to a code that was reused (`PA (1)` is the old Pan Am); the 209 carriers that make up 99.5 % of passengers and most cargo are mapped (checked against Wikidata, four against Wikipedia); `airline_name` falls back to BTS's name; a few rows published with no carrier at all (charter and cargo flights, mostly 1990s) keep `airline_source` `""` and null `airline_*` |
| `ORIGIN`, `DEST` | `origin_source`, `destination_source`, resolved by IATA | |
| `ORIGIN_COUNTRY`, `DEST_COUNTRY` | `market` | domestic when both are `US`; Puerto Rico and other territories are `US` |
| `CLASS` | `service`, `service_raw` | BTS lookup table `L_SERVICE_CLASS`: `A`, `C`, `E`, `F` (scheduled passenger/cargo), `G` (scheduled all cargo), `K` → scheduled; `L`, `N`, `P`, `Q` (non-scheduled other than charter, seen in 1990), `R`, `V` → non_scheduled; `H` (humane reason, non-revenue) → non_revenue; `Z` (all service) → other |
| `DEPARTURES_PERFORMED` | `flights` | |
| `SEATS`, `PASSENGERS` | `seats`, `passengers` | |
| `FREIGHT`, `MAIL` | `cargo_kg`, `mail_kg` | published in pounds; × 0.45359237 |

- One row per aircraft type: rows of the same month, carrier, airport pair and class are
  added up. Rows published as all zeros (a carrier that reported a route it did not fly)
  are kept as zeros.
- `passengers_paid` and `distance_flown_km` are not published (null).
- Checked on 1990, 2000, 2010, 2018 and 2025: 97–99 % of passengers resolve to an airline
  and over 99 % to ICAO airports.

**Citation**: "Source: U.S. Department of Transportation, Bureau of Transportation
Statistics, T-100 Segment (All Carriers)."

---

## 3. Reference data

### 3.1 OurAirports
- `https://davidmegginson.github.io/ourairports-data/airports.csv` (12.8 MB, rebuilt nightly).
- Columns: `id, ident, type, name, latitude_deg, longitude_deg, elevation_ft, continent,
  iso_country, iso_region, municipality, scheduled_service, icao_code, iata_code, gps_code,
  local_code, home_link, wikipedia_link, keywords`.
- `local_code` holds the ANAC Argentina trigram for AR airports (`SABE` → `AER`).
- Licence: public domain (attribution appreciated).

### 3.2 Argentina aerodromes (ANAC MADHEL via IDE Transporte)
- `https://ide.transporte.gob.ar/geoserver/idera/ows?service=WFS&version=1.0.0&request=GetFeature&typeName=idera:aerodromos_helipuertos&maxFeatures=5000&outputFormat=application%2Fjson`
- 588 features; fields: `denominaci`, `tipo`, `provincia`, `codigo_oa` (ICAO), `trigrama_a`
  (ANAC local code), `codigo_iat` (IATA, often null), `trafico`, `lat`, `lon`…
- Licence on datos.gob.ar: "Other (Open)".

### 3.3 Airlines
- No official ICAO/IATA airline register is published openly by either agency.
- **Wikidata** (CC0) via SPARQL: 3,631 entities with ICAO (P230), plus IATA (P229).
  Codes are re‑used over time (`JAT` = JetSMART *and* Jat Airways; `JES` = JetSMART Argentina
  *and* Jes Air), so it can only seed a **curated** table, not be joined blindly.
- Plan: `reference/airlines.csv` curated by hand for LatAm carriers (+ per‑source alias
  table), with Wikidata only as a helper to fill it.

---

## 4. Decisions (2026-12-03)

1. **VRA timezone**: timestamps are read as `America/Sao_Paulo` local time (Brazilian DST
   included up to 2019) and converted to UTC. Assumption inferred from the data, flagged in
   the connector docstring; revisit if ANAC documents otherwise.
2. **Argentina**: raw take-offs/landings go to a dedicated `movements` table. `route_monthly`
   is derived from it: domestic = take-off rows only (each flight counted once), international
   = take-offs (outbound) and landings (inbound). `seats`, `cargo_kg`, `mail_kg`,
   `passengers_paid`, `distance_flown_km` are `null`. Nothing goes into `flights`.
3. **Conectividad Aérea (Turismo)**: out of v1 (blocked by Cloudflare). Roadmap item.
4. **Brazil stats**: ingest the **per-year** files only (one format, small, incremental).
   The 362 MB full file is not used.
5. **Service type**: `market` (`domestic`/`international`) + `service`
   (`scheduled`, `non_scheduled`, `non_revenue`, `general_aviation`, `training`, `state`,
   `aerial_work`, `other`) + the source label in `service_raw`.
6. **Passengers**: `passengers` = paid + free; `passengers_paid` separately (null for AR).

Additional rules found while checking keys against real data:

- `br_anac_stats` key (airline, month, origin, destination, NATUREZA, GRUPO_DE_VOO) is unique
  in 2026 (32,409 rows, 0 duplicates).
- `br_anac_vra` has source-side duplicates: 21 keys in 2026-10 (airline, flight number,
  origin, destination, scheduled departure) appear twice with *different* content (times
  cross-joined between two days, or the same flight both `REALIZADO` and `CANCELADO`).
  Dedup rule: keep `REALIZADO` over `CANCELADO`, then the row whose actual departure is
  closest to the scheduled one; the number of dropped rows is recorded in the manifest.
- `br_anac_vra` also repeats a few flights in two consecutive monthly files, at the month
  boundary (3 flights in Jan–Oct 2026, e.g. GLO 9610 SBEG→SBGR departing 2026-08-01 01:05
  local, in both the July and August files). About 30 rows a month fall outside their
  file's month and are almost never repeated, so they are kept as published. `flight_id`
  is unique within a file; `skyledger check` reports the repeats as a warning, and as an
  error above 0.1% of rows.
- `ar_anac_movements` has 26 byte-identical rows in 2026. They are kept (two school flights
  can share minute, airport and an anonymous aircraft); `movement_id` = hash of the raw row +
  its occurrence number in the file.

## 5. Findings while building the connectors (Phase 2)

- **VRA timestamp formats**: besides `%Y-%m-%d %H:%M:%S` and the old `%d/%m/%Y %H:%M`,
  some recent files write `%Y-%m-%d %H:%M:%S.000000000`. All three are accepted; any other
  value fails the resource with "unparseable timestamps" (nothing is written).
- **VRA `Situação Voo`** has a third value, `NÃO INFORMADO` (e.g. 2020-06) → status
  `not_reported`.
- **ANAC Argentina aerodrome catalog**:
  - The WFS layer (`ide.transporte.gob.ar`) has 9 features whose coordinates lost their
    decimal point (e.g. `-34315`). Out-of-range coordinates become null; they are not guessed.
  - The geoserver sends an incomplete TLS chain: the leaf certificate without the Let's
    Encrypt `YR2` intermediate. Like a browser, skyledger's HTTP client then fetches the
    missing intermediates from the address the certificate names (Authority Information
    Access: `YR2`, then `Root YR`, cross-signed by ISRG Root X1) and retries, once per
    server. The chain must still end at a root of the local store; a self-signed
    certificate from the network is never trusted. TLS verification stays on.
  - Fallback, if that fails too: the same catalog as a CSV on datos.transporte.gob.ar ("Lista de Aeropuertos",
    `aeropuertos_detalle.csv`, CC-BY-4.0, last updated 2022-06, 693 aerodromes). That file
    publishes `latitud` and `longitud` swapped. The parser checks which column holds
    Argentine latitudes (-21 to -56) rather than assuming.
- **Live check (2026-12-03, `--min-year 2026`)**:
  - 12 resources in about 3 minutes; a second run takes about 3 s and downloads no data
    files.
  - 852,271 VRA flights; 464k AR movements; 2026 so far: 113.7M passengers in BR, 28.0M in AR.
  - Every AR movement's airport resolves to an ICAO code. 6.3% of the other ends stay null
    (numeric ANAC codes with no published mapping).
