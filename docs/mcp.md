# MCP server

`skyledger mcp` serves the local tables to AI assistants over the
[Model Context Protocol](https://modelcontextprotocol.io) (stdio transport). The assistant
can then answer questions such as "how many passengers flew Aeroparque–Córdoba in 2026?"
from the official data, citing its sources.

## 1. Get the data

The server reads the folder that `skyledger update` fills (default
`~/.local/share/skyledger`, or `SKYLEDGER_DATA_DIR`). Download it once before connecting:

```bash
skyledger update --min-year 2024        # build from the official sources
skyledger update --prebuilt             # or install the prebuilt dataset from GitHub
```

A running server sees later updates without a restart.

## 2. Connect it

The commands below run skyledger with [uv](https://docs.astral.sh/uv/). `uvx skyledger`
works once the package is on PyPI; until then, use
`uvx --from git+https://github.com/elianlehoux/skyledger skyledger mcp`, or run it from a
clone with `uv --directory /path/to/skyledger run skyledger mcp`.

### Claude Code

```bash
claude mcp add skyledger -- uvx skyledger mcp
```

With a data folder other than the default, and for every project (`--scope user`):

```bash
claude mcp add skyledger --scope user -e SKYLEDGER_DATA_DIR=/data/skyledger -- uvx skyledger mcp
```

Check it with `claude mcp list`, or `/mcp` inside a session.

### Claude Desktop

Open **Settings → Developer → Edit Config**. This opens `claude_desktop_config.json`, in
`~/Library/Application Support/Claude/` on macOS or `%APPDATA%\Claude\` on Windows. Add:

```json
{
  "mcpServers": {
    "skyledger": {
      "command": "/absolute/path/to/uvx",
      "args": ["skyledger", "mcp"],
      "env": { "SKYLEDGER_DATA_DIR": "/Users/you/.local/share/skyledger" }
    }
  }
}
```

Claude Desktop does not read your shell's `PATH`, so give the full path printed by
`which uvx` (`where uvx` on Windows). Restart Claude Desktop; the tools show up under the
tools icon in the chat box.

### Options

| Option | Default | Meaning |
|---|---|---|
| `--timeout` | 10 | seconds before `run_sql` cancels a query |
| `--max-rows` | 1000 | most rows `run_sql` returns |
| `--data-dir` / `SKYLEDGER_DATA_DIR` | `~/.local/share/skyledger` | data folder (`--data-dir` goes before `mcp`) |

## 3. Tools

All tools only read. Airlines can be named ("Aerolíneas Argentinas", "latam") or given by
ICAO, IATA or source code; airports by ICAO or IATA; months as `YYYY` or `YYYY-MM`.

| Tool | What it answers |
|---|---|
| `list_sources` | sources, licenses, months loaded, tables and columns |
| `route_traffic` | flights, seats, passengers, cargo per airline and airport pair; totals or monthly; optionally both directions |
| `airline_summary` | an airline's totals by country and market, month by month, and its busiest routes |
| `airport_traffic` | an airport's monthly departures and arrivals, optionally by market, airline or route |
| `new_routes` | routes with traffic from a month on and none before, in the loaded history |
| `connections` | places one stop away from an airport, with the busiest hubs and the passengers on both legs (statistics, not timetables) |
| `run_sql` | one read-only DuckDB `SELECT` over the tables |

Every answer has the same shape:

```json
{
  "data": [{"...": "..."}],
  "rows": 12, "truncated": false,
  "period": {"from": "2026-01", "to": "2026-10"},
  "sources": [{"dataset": "ar_anac_movements", "publisher": "ANAC Argentina",
               "license": "CC-BY-4.0", "attribution": "Fuente: ...", "url": "https://...",
               "loaded": {"from": "2026-01", "to": "2026-10"}}],
  "notes": []
}
```

- `period` is the first and last month behind the answer. For `run_sql` it is the span of
  the tables the query uses, since the server cannot tell which months the SQL keeps.
- `null` means the source does not publish the figure (Argentina: seats and cargo; Chile:
  flights and seats; Colombia: passengers other than paying ones, and cargo). It is never
  turned into 0.
- A flight between two covered countries appears in both countries' data. Rows carry
  `source_country`, and `airport_traffic` reads only the airport's own country by default.

## 4. Safety of `run_sql`

Queries run on a separate DuckDB connection that:

- accepts exactly one `SELECT` statement (no `COPY`, `ATTACH`, `SET`, `INSTALL` …);
- can read only the data folder's `tables/`, `reference/` and `compact/` (the merged copy
  of `route_monthly`) (`allowed_directories`,
  `enable_external_access = false`), with its configuration locked;
- is interrupted after `--timeout` seconds and returns at most `--max-rows` rows.

The data folder holds only public open data, and the server never writes to it.
