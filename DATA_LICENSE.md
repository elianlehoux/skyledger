# Data licenses

The skyledger **code** is licensed under the Apache License 2.0 (see `LICENSE`). That license
does **not** cover the data. The tables that `skyledger update` builds, and the files in the
`data-*` releases, are derived from official open data and keep the licenses of their
sources.

This page summarizes those licenses. It is not legal advice; the publishers' terms are what
counts.

## Sources

| Dataset | Publisher | License | Where the license is stated |
|---|---|---|---|
| `br_anac_stats` — Dados Estatísticos do Transporte Aéreo | Agência Nacional de Aviação Civil (ANAC), Brazil | Creative Commons Attribution (CC-BY) | dataset entry on dados.gov.br |
| `br_anac_vra` — Voo Regular Ativo (VRA) | ANAC, Brazil | Creative Commons Attribution (CC-BY) | dataset entry on dados.gov.br |
| `ar_anac_movements` — Aterrizajes y despegues procesados por ANAC | Administración Nacional de Aviación Civil (ANAC), Argentina, via the Secretaría de Transporte | CC-BY-4.0 | datos.transporte.gob.ar / datos.gob.ar |
| `cl_jac_traffic` — Tráfico Aéreo | Junta de Aeronáutica Civil (JAC), Chile | CC0 1.0 (Creative Commons CCZero) | dataset entry on datos.gob.cl |
| `co_aerocivil_traffic` — Tráfico por Equipo | Unidad Administrativa Especial de Aeronáutica Civil (Aerocivil), Colombia | CC BY-SA 4.0 | dataset entry on datos.gov.co |
| `eu_eurostat_routes` — Air passenger transport routes between partner airports and main airports (`avia_par_*`) | Eurostat, European Commission | CC BY 4.0 | ec.europa.eu/eurostat/help/copyright-notice |
| `us_bts_t100` — Air Carrier Statistics, T-100 Segment (All Carriers) | Bureau of Transportation Statistics (BTS), U.S. Department of Transportation | Public domain (U.S. Government work) | transtats.bts.gov |
| `ref_ourairports` — airport codes and names | OurAirports | Public domain | ourairports.com |
| `ref_ar_aerodromos` — Argentine aerodromes and heliports | ANAC Argentina / Ministerio de Transporte | "Other (Open)" | datos.gob.ar |

The curated tables shipped in this repository (`src/skyledger/reference/data/airlines.csv`
and `airline_aliases.csv`) were written by the skyledger contributors, partly checked
against Wikidata (CC0). They are dedicated to the public domain under
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

## Attribution

If you publish results or redistribute the data, credit the sources you used. Suggested
lines (also returned by `skyledger sources`, in the release notes and in every MCP answer):

- Fonte: Agência Nacional de Aviação Civil (ANAC) — Dados Estatísticos do Transporte Aéreo,
  licença CC-BY.
- Fonte: Agência Nacional de Aviação Civil (ANAC) — Voo Regular Ativo (VRA), licença CC-BY.
- Fuente: Administración Nacional de Aviación Civil (ANAC) vía Secretaría de Transporte
  (datos.transporte.gob.ar), licencia CC-BY 4.0.
- Fuente: Junta de Aeronáutica Civil (JAC), Chile — Tráfico Aéreo, datos.gob.cl, licencia
  CC0.
- Fuente: Unidad Administrativa Especial de Aeronáutica Civil (Aerocivil), Colombia —
  Tráfico por Equipo, datos.gov.co, licencia CC BY-SA 4.0.
- Source: Eurostat, air passenger transport routes (avia_par_*), licence CC BY 4.0.
- Source: U.S. Department of Transportation, Bureau of Transportation Statistics, T-100
  Segment (All Carriers).
- Airport codes and names: OurAirports (public domain).
- Aeródromos y helipuertos de Argentina (ANAC), datos.transporte.gob.ar.

and add that the data was processed with skyledger.

## What skyledger changes

CC-BY asks that changes be indicated. The published tables are not the original files:

- columns are renamed and mapped to one schema (`docs/schema.md`), units are normalized
  (kilograms, kilometres) and categories are mapped to common codes;
- Brazilian VRA local times are converted to UTC;
- airports and airlines are resolved to ICAO/IATA codes with the reference tables above;
- a few conflicting duplicate VRA rows are dropped, by the rule in `docs/sources.md`;
- Argentine monthly routes (`route_monthly`) are aggregated from individual movements.
- Chilean rows of one flight stage, and Colombian rows of one route flown with several
  aircraft types, are added up; a negative Chilean cargo correction is left empty.
- Eurostat rows keep one declaration per flight (the departure, or the arrival when the
  departure country does not report) and only monthly figures.
- U.S. T-100 rows of one route flown with several aircraft types are added up, and
  freight and mail are converted from pounds to kilograms.

**Share-alike.** The Colombian data is CC BY-SA 4.0: if you publish an adapted version of
the `co_aerocivil_traffic` rows (for example a cleaned table), it must carry the same
licence. Results such as charts or totals are usually fine with attribution; the licence
text decides.

Figures a source does not publish are left empty (`null`), never estimated. The original
files can always be downloaded from the publishers.
