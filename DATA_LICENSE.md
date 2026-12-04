# Data licenses

The aerolatam **code** is licensed under the Apache License 2.0 (see `LICENSE`). That license
does **not** cover the data. The tables that `aerolatam update` builds, and the files in the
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
| `ref_ourairports` — airport codes and names | OurAirports | Public domain | ourairports.com |
| `ref_ar_aerodromos` — Argentine aerodromes and heliports | ANAC Argentina / Ministerio de Transporte | "Other (Open)" | datos.gob.ar |

The curated tables shipped in this repository (`src/aerolatam/reference/data/airlines.csv`
and `airline_aliases.csv`) were written by the aerolatam contributors, partly checked
against Wikidata (CC0). They are dedicated to the public domain under
[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

## Attribution

If you publish results or redistribute the data, credit the sources you used. Suggested
lines (also returned by `aerolatam sources`, in the release notes and in every MCP answer):

- Fonte: Agência Nacional de Aviação Civil (ANAC) — Dados Estatísticos do Transporte Aéreo,
  licença CC-BY.
- Fonte: Agência Nacional de Aviação Civil (ANAC) — Voo Regular Ativo (VRA), licença CC-BY.
- Fuente: Administración Nacional de Aviación Civil (ANAC) vía Secretaría de Transporte
  (datos.transporte.gob.ar), licencia CC-BY 4.0.
- Airport codes and names: OurAirports (public domain).
- Aeródromos y helipuertos de Argentina (ANAC), datos.transporte.gob.ar.

and add that the data was processed with aerolatam.

## What aerolatam changes

CC-BY asks that changes be indicated. The published tables are not the original files:

- columns are renamed and mapped to one schema (`docs/schema.md`), units are normalized
  (kilograms, kilometres) and categories are mapped to common codes;
- Brazilian VRA local times are converted to UTC;
- airports and airlines are resolved to ICAO/IATA codes with the reference tables above;
- a few conflicting duplicate VRA rows are dropped, by the rule in `docs/sources.md`;
- Argentine monthly routes (`route_monthly`) are aggregated from individual movements.

Figures a source does not publish are left empty (`null`), never estimated. The original
files can always be downloaded from the publishers.
