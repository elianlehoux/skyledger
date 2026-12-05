<div align="center">

# ✈️ skyledger

**Official airline traffic data from the Americas and Europe, in one schema, ready for
Python, SQL and AI assistants.**

[![CI](https://github.com/elianlehoux/skyledger/actions/workflows/ci.yml/badge.svg)](https://github.com/elianlehoux/skyledger/actions/workflows/ci.yml)
[![Data](https://github.com/elianlehoux/skyledger/actions/workflows/update-data.yml/badge.svg)](https://github.com/elianlehoux/skyledger/releases)
[![Data freshness](https://img.shields.io/endpoint?url=https%3A%2F%2Felianlehoux.github.io%2Fskyledger%2Fdata%2Ffreshness.json)](https://elianlehoux.github.io/skyledger/#sources)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](https://github.com/elianlehoux/skyledger/blob/main/pyproject.toml)
[![Code: Apache-2.0](https://img.shields.io/badge/code-Apache--2.0-blue)](https://github.com/elianlehoux/skyledger/blob/main/LICENSE)
[![Data: open licences](https://img.shields.io/badge/data-CC0%20·%20CC--BY%20·%20CC--BY--SA-green)](https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md)

🇺🇸 United States · 🇧🇷 Brazil · 🇦🇷 Argentina · 🇨🇱 Chile · 🇨🇴 Colombia · 🇪🇺 35 European countries

**[Explore the data in your browser →](https://elianlehoux.github.io/skyledger/)**

*[En español más abajo](#en-español)*

</div>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/elianlehoux/skyledger/main/docs/img/recovery-dark.svg">
  <img alt="Monthly air passengers in Brazil, Argentina, Chile, Colombia, the United States and Europe since 2020, indexed to the 2023 average" src="https://raw.githubusercontent.com/elianlehoux/skyledger/main/docs/img/recovery-light.svg">
</picture>

Every country's aviation authority publishes its traffic statistics, each in its own
format, language and codes. skyledger downloads them, checks them and turns them into the
same tables, so a question like *"which airline carries the most passengers between
Santiago and Lima?"* is one line of code, or one question to Claude.

- **One schema for every country**: monthly routes, individual flights and airport
  movements, with airports and airlines resolved to ICAO/IATA codes ([schema](https://github.com/elianlehoux/skyledger/blob/main/docs/schema.md)).
- **Honest data**: a figure the source does not publish is `null`, never estimated or
  turned into 0. Every row says which country and dataset it came from.
- **Local and fast**: Parquet files queried with DuckDB and Polars. An update fetches only
  the files that changed.
- **For AI assistants**: an MCP server whose answers cite the source, licence and period
  of every figure ([docs/mcp.md](https://github.com/elianlehoux/skyledger/blob/main/docs/mcp.md)).
- **Updated every day**: a GitHub workflow rebuilds the tables, validates them and
  publishes them as `data-YYYY.MM.DD` releases ([docs/data-releases.md](https://github.com/elianlehoux/skyledger/blob/main/docs/data-releases.md)).

## Ask Claude

Connect skyledger to Claude Code (it downloads the newest dataset the first time you run
`update`):

```bash
uvx --from git+https://github.com/elianlehoux/skyledger skyledger update --prebuilt
claude mcp add skyledger --scope user -- uvx --from git+https://github.com/elianlehoux/skyledger skyledger mcp
```

Then just ask:

> *How many passengers flew Aeroparque–Bariloche in 2026, by airline?*
> *Which new international routes opened in Brazil since June?*
> *Compare Sky and JetSMART in Chile in 2025.*
> *What were the busiest airports in Colombia in September?*
> *How many seats were flown between Madrid and Buenos Aires in 2024?*
> *Which airlines fly Miami–Buenos Aires, and how full are their planes?*
> *Where can I fly from Ezeiza with one stop, and through which hubs?*

Seven read-only tools (`list_sources`, `route_traffic`, `airline_summary`,
`airport_traffic`, `new_routes`, `connections`, `run_sql`). Claude Desktop setup: [docs/mcp.md](https://github.com/elianlehoux/skyledger/blob/main/docs/mcp.md).

## Python quickstart

```python
import skyledger as sky

sky.update(mode="prebuilt")      # newest prebuilt release; sky.update() builds from the sources
sky.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
sky.airport_traffic("GRU", start="2026-08", end="2026-10")
sky.new_routes(since="2026-06", country="BR")
sky.connections("EZE")           # places one stop away from Ezeiza, and the hubs on the way
```

`connections` reads monthly statistics, not timetables: a place is one stop away when
both legs carried passengers regularly over the same 12 months (at least 3,000 passengers
in 4 of them, charters left out, no detour over 1.4 times the straight distance), not
because the flights meet on a given day. A hub outside the covered countries (Lima,
Panama) shows only its legs to and from covered countries.

Install from GitHub with `uv add git+https://github.com/elianlehoux/skyledger` (or
`pip install git+https://…`); Python 3.12 or later. Data goes to
`~/.local/share/skyledger` (`SKYLEDGER_DATA_DIR` or `sky.configure(data_dir=...)` to
change it). The first query after an update merges `route_monthly`'s many small files into
`compact/route_monthly.parquet` (a few seconds, once); queries then take milliseconds.

Top domestic airlines in Argentina in 2026, with SQL (DuckDB dialect):

```python
sky.query("""
    SELECT airline_name, sum(passengers) AS passengers
    FROM route_monthly
    WHERE source_country = 'AR' AND year = 2026 AND market = 'domestic'
    GROUP BY 1 ORDER BY 2 DESC LIMIT 3
""")
```

```
┌───────────────────────┬────────────┐
│ airline_name          ┆ passengers │
╞═══════════════════════╪════════════╡
│ Aerolíneas Argentinas ┆ 8591654    │
│ JetSMART Argentina    ┆ 3543803    │
│ Flybondi              ┆ 1234170    │
└───────────────────────┴────────────┘
```

Monthly traffic on one route (airlines by name, ICAO or IATA; airports by ICAO or IATA):

```python
sky.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR",
          service="scheduled", start="2026-01", end="2026-03")
```

```
┌──────┬───────┬─────────┬────────────┬───────┐
│ year ┆ month ┆ flights ┆ passengers ┆ seats │
╞══════╪═══════╪═════════╪════════════╪═══════╡
│ 2026 ┆ 1     ┆ 228     ┆ 29341      ┆ null  │   ← Argentina publishes no seats
│ 2026 ┆ 2     ┆ 203     ┆ 27585      ┆ null  │
│ 2026 ┆ 3     ┆ 247     ┆ 32347      ┆ null  │
└──────┴───────┴─────────┴────────────┴───────┘
```

The same from the command line:

```bash
skyledger update --min-year 2025       # or: skyledger update --prebuilt
skyledger sources                      # datasets, licences and months loaded
skyledger query "SELECT count(*) FROM flights WHERE status = 'cancelled'" --format csv
skyledger check                        # validate the whole data folder
```

Results are Polars DataFrames (`.to_pandas()` works with pandas and pyarrow installed).
Tables: `route_monthly`, `flights`, `movements`, `airports`, `airlines`, `code_aliases`.

## Sources

| Country | Dataset | What it holds | From | Licence |
|---|---|---|---|---|
| 🇧🇷 Brazil | `br_anac_stats` — ANAC Dados Estatísticos | monthly flights, seats, passengers, cargo and mail per airline and airport pair | 2000 | CC-BY |
| 🇧🇷 Brazil | `br_anac_vra` — ANAC Voo Regular Ativo | every scheduled flight: scheduled and actual times, status | 2000 | CC-BY |
| 🇦🇷 Argentina | `ar_anac_movements` — ANAC Aterrizajes y despegues | every landing and take-off with passengers; aggregated into monthly routes | 2019 | CC-BY-4.0 |
| 🇨🇱 Chile | `cl_jac_traffic` — JAC Tráfico Aéreo | monthly passengers, cargo and mail per airline and flight stage | 1984 | CC0 |
| 🇨🇴 Colombia | `co_aerocivil_traffic` — Aerocivil Tráfico por Equipo | monthly flights, seats and paying passengers per airline and airport pair | 2020 | CC BY-SA 4.0 |
| 🇪🇺 Europe | `eu_eurostat_routes` — Eurostat air passenger routes (`avia_par_*`) | monthly passengers, flights and seats between each main airport of 35 European countries and its partner airports | 1993 | CC BY 4.0 |
| 🇺🇸 United States | `us_bts_t100` — BTS T-100 Segment (All Carriers) | monthly flights, seats, passengers, freight and mail per airline and airport pair, for every flight touching the US | 1990 | Public domain |
| — | OurAirports | airport codes, names and coordinates | — | Public domain |
| 🇦🇷 Argentina | ANAC aerodromes and heliports | ANAC's local airport codes (`AER` = Aeroparque) | — | Other (Open) |

What each country does **not** publish stays empty:

| | flights | seats | passengers | paying passengers | cargo |
|---|:-:|:-:|:-:|:-:|:-:|
| Brazil | ✅ | ✅ | ✅ | ✅ | ✅ |
| Argentina | ✅ | — | ✅ | — | — |
| Chile | — | — | ✅ ¹ | ✅ | ✅ |
| Colombia | ✅ | ✅ | — | ✅ | — |
| Europe ² | ✅ | ✅ | ✅ | — | — |
| United States | ✅ | ✅ | ✅ | — | ✅ |

¹ From 2020. Before that Chile often leaves free passengers blank, so only paying
passengers are known.
² No airlines either, and only airports with over 150,000 passengers a year report. Monthly
figures run to 2024 (Eurostat publishes about a year late); the UK until 2019.

A flight between two covered countries appears in both countries' data; rows carry
`source_country` so they are not added together by mistake. Quirks of each source:
[docs/sources.md](https://github.com/elianlehoux/skyledger/blob/main/docs/sources.md). Licences and attribution: [DATA_LICENSE.md](https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md).

## Roadmap

Researched and ranked in [docs/expansion.md](https://github.com/elianlehoux/skyledger/blob/main/docs/expansion.md):

- **Mexico** (AFAC): researched, but its terms forbid redistribution, so it is left out.
- Peru, Ecuador, Uruguay and Central America: to research.
- Later: ADS-B data for flight tracks and the weeks not yet published.

## Contributing

New countries are welcome — a country is one Python module, small real fixtures and the
contract tests every connector must pass. [CONTRIBUTING.md](https://github.com/elianlehoux/skyledger/blob/main/CONTRIBUTING.md) explains it
step by step.

```bash
uv sync
uv run pytest
uv run ruff check src tests && uv run mypy src tests
```

## License

Code: [Apache License 2.0](https://github.com/elianlehoux/skyledger/blob/main/LICENSE). Data: the licences of the sources, see
[DATA_LICENSE.md](https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md). skyledger is an independent project, not affiliated
with any aviation authority.

---

## En español

**skyledger** junta los datos abiertos oficiales de tráfico aéreo de cada país en un mismo
esquema, listos para Python, SQL y asistentes de IA. Hoy cubre **Brasil**, **Argentina**,
**Chile**, **Colombia**, **Estados Unidos** (BTS) y **35 países de Europa** (Eurostat), y está pensado para sumar
cualquier país que publique sus datos.

- **Un mismo esquema** para todos los países: rutas mensuales, vuelos y movimientos, con
  aeropuertos y aerolíneas en códigos OACI/IATA.
- **Datos honestos**: lo que una fuente no publica queda `null`, nunca se estima ni se
  pone en 0. Cada fila dice de qué país y dataset viene.
- **Local y rápido**: archivos Parquet consultados con DuckDB y Polars; cada actualización
  baja solo lo que cambió.
- **Para asistentes de IA**: un servidor MCP que responde citando fuente, licencia y
  período de cada cifra.
- **Actualizado a diario**: un workflow de GitHub reconstruye las tablas, las valida y las
  publica como releases `data-AAAA.MM.DD`.

Mirá los datos de cualquier aeropuerto en el navegador (sus rutas, y a dónde llegás con
una escala), en español
([elianlehoux.github.io/skyledger](https://elianlehoux.github.io/skyledger/?lang=es)) o en
portugués ([versão em português](https://elianlehoux.github.io/skyledger/?lang=pt)).

### Preguntale a Claude

```bash
uvx --from git+https://github.com/elianlehoux/skyledger skyledger update --prebuilt
claude mcp add skyledger --scope user -- uvx --from git+https://github.com/elianlehoux/skyledger skyledger mcp
```

Y después: *"¿Cuántos pasajeros volaron Aeroparque–Bariloche en 2026, por aerolínea?"*,
*"¿Qué rutas internacionales nuevas abrió Brasil desde junio?"*, *"Compará Sky y JetSMART
en Chile en 2025"*.

### Desde Python

```python
import skyledger as sky

sky.update(mode="prebuilt")
sky.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
sky.airport_traffic("SCEL", by="airline")
```

### Fuentes y licencias

ANAC Brasil (CC-BY), ANAC Argentina (CC-BY 4.0), JAC Chile (CC0), Aerocivil Colombia
(CC BY-SA 4.0), Eurostat (CC BY 4.0), BTS de Estados Unidos (dominio público), OurAirports (dominio público) y el catálogo de aeródromos de ANAC
Argentina. Cada país publica cosas distintas (ver la tabla de arriba): Argentina no
publica asientos ni carga, Chile no publica vuelos ni asientos, Colombia publica solo
pasajeros pagos y Eurostat no publica aerolíneas. Detalle en [docs/sources.md](https://github.com/elianlehoux/skyledger/blob/main/docs/sources.md) y cómo citarlas en
[DATA_LICENSE.md](https://github.com/elianlehoux/skyledger/blob/main/DATA_LICENSE.md).

### Contribuir y hoja de ruta

Para sumar un país, seguí [CONTRIBUTING.md](https://github.com/elianlehoux/skyledger/blob/main/CONTRIBUTING.md). Próximos candidatos,
investigados en [docs/expansion.md](https://github.com/elianlehoux/skyledger/blob/main/docs/expansion.md): Perú, Ecuador, Uruguay y
Centroamérica. México (AFAC) quedó afuera porque sus términos prohíben redistribuir.

El código tiene licencia Apache 2.0; los datos conservan la licencia de cada fuente.
