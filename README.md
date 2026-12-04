# aerolatam

Open SDK, dataset and MCP server for Latin American civil aviation, built from the official
open data of each country's aviation authority. It starts with **Brazil** and **Argentina**
(ANAC in both). *[En español más abajo](#en-español).*

- **One schema** for every country: monthly routes, individual flights and airport
  movements, with airports and airlines resolved to ICAO/IATA codes ([docs/schema.md](docs/schema.md)).
- **Honest data**: a figure the source does not publish is `null`, never estimated or
  turned into 0. Every row says which country and dataset it came from.
- **Local and fast**: Parquet files queried with DuckDB and Polars. An update fetches only
  the source files that changed.
- **For AI assistants**: an MCP server that answers with the source, license and period
  of every figure ([docs/mcp.md](docs/mcp.md)).
- **Updated daily**: a GitHub workflow rebuilds the tables, checks them and publishes them
  as `data-YYYY.MM.DD` releases ([docs/data-releases.md](docs/data-releases.md)).

## Quickstart

```python
import aerolatam as al

al.update(mode="prebuilt")  # newest prebuilt release; al.update() builds from the official sources
al.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
al.airport_traffic("GRU", start="2026-08", end="2026-10")
```

Install with `uv add aerolatam` or `pip install aerolatam` once it is on PyPI. Until then,
from a clone: `uv sync`, then `uv run python` or `uv run aerolatam`. Python 3.12 or later.

The data goes to `~/.local/share/aerolatam` (change it with `AEROLATAM_DATA_DIR` or
`al.configure(data_dir=...)`). Building from the sources downloads every year; to start
smaller, `al.configure(min_year=2025)` before `al.update()`, or on the command line
`aerolatam update --min-year 2025`.

## Sources

| Country | Dataset | What it holds | From | License |
|---|---|---|---|---|
| Brazil | `br_anac_stats` — ANAC Dados Estatísticos do Transporte Aéreo | monthly flights, seats, passengers, cargo and mail per airline and airport pair | 2000 | CC-BY |
| Brazil | `br_anac_vra` — ANAC Voo Regular Ativo (VRA) | every scheduled flight: scheduled and actual times, status | 2000 | CC-BY |
| Argentina | `ar_anac_movements` — ANAC Aterrizajes y despegues | every landing and take-off with passengers; aggregated into monthly routes | 2019 | CC-BY-4.0 |
| — | OurAirports | airport codes, names and coordinates | — | Public domain |
| Argentina | ANAC aerodromes and heliports | ANAC's local airport codes (`AER` = Aeroparque) | — | Other (Open) |

Argentina publishes no seats, cargo or airline codes, so those fields are `null` for AR rows.
Flights between Brazil and Argentina appear in both countries' data; rows carry
`source_country` so they are not added together by mistake. The quirks of each source are
documented in [docs/sources.md](docs/sources.md); licenses and attribution in
[DATA_LICENSE.md](DATA_LICENSE.md).

## Examples

Top domestic airlines in Argentina in 2026, with SQL (DuckDB dialect):

```python
al.query("""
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

Monthly traffic on a route. Airlines can be given by name, ICAO or IATA code; airports by
ICAO or IATA:

```python
al.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR",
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

Routes first flown from June 2026 on, and an airport's monthly traffic:

```python
al.new_routes(since="2026-06", country="BR")   # e.g. JetSMART Chile, Santiago–Guarulhos
al.airport_traffic("SAEZ", by="airline")      # by month, market, airline or route
```

The same from the command line:

```bash
aerolatam update --min-year 2025       # or: aerolatam update --prebuilt
aerolatam sources                      # datasets, licenses and months loaded
aerolatam query "SELECT count(*) FROM flights WHERE status = 'cancelled'" --format csv
aerolatam check                        # validate the whole data folder
```

Results are Polars DataFrames (`.to_pandas()` works if pandas and pyarrow are installed). The tables are
`route_monthly`, `flights`, `movements`, `airports`, `airlines` and `code_aliases`.

## Use it from Claude and other AI assistants

`aerolatam mcp` serves the tables over the [Model Context Protocol](https://modelcontextprotocol.io)
with six read-only tools: `list_sources`, `route_traffic`, `airline_summary`,
`airport_traffic`, `new_routes` and `run_sql` (one `SELECT`, with a row cap and a time
limit). In Claude Code:

```bash
claude mcp add aerolatam -- uvx aerolatam mcp
```

`uvx` needs the package on PyPI; from a clone use `uv --directory /path/to/aerolatam run
aerolatam mcp` instead. Claude Desktop setup and every option: [docs/mcp.md](docs/mcp.md).

## Contributing

New countries are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to add one: a
connector module, small fixtures, and the contract tests every connector must pass.

```bash
uv sync
uv run pytest
uv run ruff check src tests && uv run mypy src tests
```

## Roadmap

- **Colombia** — Aerocivil
- **Chile** — Junta de Aeronáutica Civil (JAC)
- **Mexico** — Agencia Federal de Aviación Civil (AFAC)
- Later: ADS-B data, to add flight tracks and fill gaps between official reports.

The Argentine Tourism ministry's *Conectividad Aérea* dataset would add seats to Argentina,
but its server blocks automated downloads today ([docs/sources.md](docs/sources.md)).

## License

Code: [Apache License 2.0](LICENSE). Data: the licenses of the sources, see
[DATA_LICENSE.md](DATA_LICENSE.md). aerolatam is an independent project, not affiliated
with any aviation authority.

---

## En español

**aerolatam** es un SDK abierto, un dataset y un servidor MCP con los datos abiertos
oficiales de aviación civil de América Latina. Empieza con **Brasil** y **Argentina**
(ANAC en ambos).

- **Un mismo esquema** para todos los países: rutas mensuales, vuelos y movimientos, con
  aeropuertos y aerolíneas en códigos OACI/IATA.
- **Datos honestos**: lo que una fuente no publica queda `null`, nunca se estima ni se
  pone en 0. Cada fila dice de qué país y dataset viene.
- **Local y rápido**: archivos Parquet consultados con DuckDB y Polars; cada actualización
  baja solo los archivos que cambiaron.
- **Para asistentes de IA**: un servidor MCP que responde citando fuente, licencia y
  período de cada cifra.
- **Actualizado a diario**: un workflow de GitHub reconstruye las tablas, las valida y las
  publica como releases `data-AAAA.MM.DD`.

### Inicio rápido

```python
import aerolatam as al

al.update(mode="prebuilt")  # último release armado; al.update() lo construye desde las fuentes
al.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
al.airport_traffic("GRU", start="2026-08", end="2026-10")
```

Los datos se guardan en `~/.local/share/aerolatam` (se cambia con `AEROLATAM_DATA_DIR`).
Para empezar con menos años: `aerolatam update --min-year 2025`.

### Fuentes y licencias

ANAC Brasil (Dados Estatísticos y VRA, licencia CC-BY), ANAC Argentina (aterrizajes y
despegues, CC-BY-4.0), OurAirports (dominio público) y el catálogo de aeródromos de ANAC
Argentina. Argentina no publica asientos, carga ni códigos de aerolínea: esos campos
quedan `null`. Detalle de cada fuente en [docs/sources.md](docs/sources.md) y cómo citarlas
en [DATA_LICENSE.md](DATA_LICENSE.md).

### Con Claude

```bash
claude mcp add aerolatam -- uvx aerolatam mcp
```

Configuración para Claude Desktop en [docs/mcp.md](docs/mcp.md).

### Contribuir y hoja de ruta

Para sumar un país, seguí [CONTRIBUTING.md](CONTRIBUTING.md). Próximos: **Colombia**
(Aerocivil), **Chile** (JAC), **México** (AFAC) y, más adelante, datos ADS-B.

El código tiene licencia Apache 2.0; los datos conservan la licencia de cada fuente.
