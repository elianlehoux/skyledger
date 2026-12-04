# skyledger

Open SDK, dataset and MCP server for civil aviation statistics, built from the official open
data of each country's aviation authority. It starts in Latin America, with **Brazil** and
**Argentina** (ANAC in both), and is designed to take any country that publishes its data.
*[En español más abajo](#en-español).*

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
import skyledger as sky

sky.update(mode="prebuilt")  # newest prebuilt release; sky.update() builds from the official sources
sky.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
sky.airport_traffic("GRU", start="2026-08", end="2026-10")
```

Install with `uv add skyledger` or `pip install skyledger` once it is on PyPI. Until then,
from a clone: `uv sync`, then `uv run python` or `uv run skyledger`. Python 3.12 or later.

The data goes to `~/.local/share/skyledger` (change it with `SKYLEDGER_DATA_DIR` or
`sky.configure(data_dir=...)`). Building from the sources downloads every year; to start
smaller, `sky.configure(min_year=2025)` before `sky.update()`, or on the command line
`skyledger update --min-year 2025`.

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

Monthly traffic on a route. Airlines can be given by name, ICAO or IATA code; airports by
ICAO or IATA:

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

Routes first flown from June 2026 on, and an airport's monthly traffic:

```python
sky.new_routes(since="2026-06", country="BR")   # e.g. JetSMART Chile, Santiago–Guarulhos
sky.airport_traffic("SAEZ", by="airline")      # by month, market, airline or route
```

The same from the command line:

```bash
skyledger update --min-year 2025       # or: skyledger update --prebuilt
skyledger sources                      # datasets, licenses and months loaded
skyledger query "SELECT count(*) FROM flights WHERE status = 'cancelled'" --format csv
skyledger check                        # validate the whole data folder
```

Results are Polars DataFrames (`.to_pandas()` works if pandas and pyarrow are installed). The tables are
`route_monthly`, `flights`, `movements`, `airports`, `airlines` and `code_aliases`.

## Use it from Claude and other AI assistants

`skyledger mcp` serves the tables over the [Model Context Protocol](https://modelcontextprotocol.io)
with six read-only tools: `list_sources`, `route_traffic`, `airline_summary`,
`airport_traffic`, `new_routes` and `run_sql` (one `SELECT`, with a row cap and a time
limit). In Claude Code:

```bash
claude mcp add skyledger -- uvx skyledger mcp
```

`uvx` needs the package on PyPI; from a clone use `uv --directory /path/to/skyledger run
skyledger mcp` instead. Claude Desktop setup and every option: [docs/mcp.md](docs/mcp.md).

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
- Then other regions: the schema and the connector contract are not tied to Latin America.
- Later: ADS-B data, to add flight tracks and fill gaps between official reports.

The Argentine Tourism ministry's *Conectividad Aérea* dataset would add seats to Argentina,
but its server blocks automated downloads today ([docs/sources.md](docs/sources.md)).

## License

Code: [Apache License 2.0](LICENSE). Data: the licenses of the sources, see
[DATA_LICENSE.md](DATA_LICENSE.md). skyledger is an independent project, not affiliated
with any aviation authority.

---

## En español

**skyledger** es un SDK abierto, un dataset y un servidor MCP con los datos abiertos
oficiales de aviación civil de cada país. Empieza por América Latina, con **Brasil** y
**Argentina** (ANAC en ambos), y está pensado para sumar cualquier país que publique sus datos.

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
import skyledger as sky

sky.update(mode="prebuilt")  # último release armado; sky.update() lo construye desde las fuentes
sky.routes(airline="Aerolíneas Argentinas", origin="AEP", destination="COR", year=2026)
sky.airport_traffic("GRU", start="2026-08", end="2026-10")
```

Los datos se guardan en `~/.local/share/skyledger` (se cambia con `SKYLEDGER_DATA_DIR`).
Para empezar con menos años: `skyledger update --min-year 2025`.

### Fuentes y licencias

ANAC Brasil (Dados Estatísticos y VRA, licencia CC-BY), ANAC Argentina (aterrizajes y
despegues, CC-BY-4.0), OurAirports (dominio público) y el catálogo de aeródromos de ANAC
Argentina. Argentina no publica asientos, carga ni códigos de aerolínea: esos campos
quedan `null`. Detalle de cada fuente en [docs/sources.md](docs/sources.md) y cómo citarlas
en [DATA_LICENSE.md](DATA_LICENSE.md).

### Con Claude

```bash
claude mcp add skyledger -- uvx skyledger mcp
```

Configuración para Claude Desktop en [docs/mcp.md](docs/mcp.md).

### Contribuir y hoja de ruta

Para sumar un país, seguí [CONTRIBUTING.md](CONTRIBUTING.md). Próximos: **Colombia**
(Aerocivil), **Chile** (JAC), **México** (AFAC), después otras regiones y, más adelante,
datos ADS-B.

El código tiene licencia Apache 2.0; los datos conservan la licencia de cada fuente.
