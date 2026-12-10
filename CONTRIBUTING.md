# Contributing to skyledger

Thanks for helping. Bug reports, fixes for a source that changed its format, and new
countries are all welcome. Issues and pull requests can be written in English, Spanish or
Portuguese.

## Set up

```bash
uv sync                                   # Python 3.12, all dev tools
uv run pytest                             # ~200 tests, no network needed
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy src tests                     # strict
```

CI runs the same commands on every push and pull request. Keep commits small, each with a
descriptive message.

## Ground rules for data

These hold for every connector and are checked in review:

1. **Never invent a URL or a column name.** Every URL a connector uses and every column it
   reads must come from a file you actually downloaded. Record what you found in
   [docs/sources.md](docs/sources.md): URLs, license, columns, quirks.
2. **What a source does not publish is `null`.** Never fill it with 0, an average or a
   guess. Drop a row only for a documented reason (see the VRA duplicate rule).
3. **Fail loudly on a format change.** An unknown column, label or date format must raise
   `SourceFormatError` naming the file and the problem, not pass silently.
4. **Timestamps are UTC**, and the source's time zone is documented.
5. **No large raw data in the repository**: test fixtures are a few dozen real rows.

## Fixing a source that changed

The daily data workflow opens an issue labelled `data-update` when a source fails. If the
message says `source format changed`, the publisher changed something:

1. Download the new file and see what changed.
2. Update the connector in `src/skyledger/sources/` (an accepted column, label or format).
3. Add the new case to the fixtures, and to `tests/test_format_changes.py` if it is a new
   kind of breakage.
4. Note it under "Findings" in `docs/sources.md`.

A site that is down (`HTTP 503`, or no answer at all after the retries) opens no issue: the
run only warns, keeps the source's last good data and retries it the next day. If the site
stays down, the source falls behind and the `data-stale` issue reports it.

## Adding a country

Candidates already researched (Mexico, the EU through Eurostat, the US) are in
[docs/expansion.md](docs/expansion.md); others are welcome. A country is one module in
`src/skyledger/sources/`. Chile (`cl_jac.py`, a CKAN portal) and Colombia
(`co_aerocivil.py`, a Socrata API) are short examples to copy from; Brazil (`br_anac.py`)
and Argentina (`ar_anac.py`) show file listings, flight-level data and name-based airline
matching.

### 1. Research the source

Before writing code, find the official open data and answer, in `docs/sources.md`:

- Which files exist, where they are listed, how often they change, and how far back they go.
- The license, as stated by the publisher, and the attribution text it asks for.
- The columns and what each one means; the encoding, separator, date and number formats.
- How airports and airlines are identified (ICAO, IATA, a national code, a name?).
- Which canonical table each file fits: `route_monthly` (monthly totals per airline and
  airport pair), `flights` (one row per flight) or `movements` (one row per landing or
  take-off). See [docs/schema.md](docs/schema.md).

Open an issue with your findings if anything is unclear; it is cheaper to agree on the
mapping before the code.

### 2. Write the connector

Create `src/skyledger/sources/<cc>_<agency>.py`, for example `co_aerocivil.py`, with a
subclass of `Source` (`src/skyledger/sources/base.py`):

```python
class ColombiaAerocivil(Source):
    id = "co_aerocivil"
    country = "CO"                       # ISO 3166-1 alpha-2
    name = "..."                         # the agency's name
    datasets = (
        DatasetInfo(
            id="co_aerocivil_<dataset>",  # starts with the source id
            title="...",                 # the publisher's title
            tables=("route_monthly",),   # canonical tables this dataset fills
            landing_page="https://...",  # the publisher's page for the dataset
            license="...",               # exactly as the publisher states it
            attribution="Fuente: ...",   # the citation the publisher asks for
            lag_months=3,                # newest month's usual distance from today
        ),
    )

    def discover_dataset(self, dataset: str) -> list[Resource]:
        """List the files published now: one Resource per file (e.g. per year or month).
        Use listings, APIs or HEAD only; raise SourceFormatError if nothing is found."""

    def parse(self, resource: Resource, path: Path) -> pl.DataFrame:
        """Read the file as string columns with read_delimited(), which checks the header."""

    def normalize(self, resource, raw, reference, ingested_at) -> Normalized:
        """Map raw columns to the canonical tables."""
```

Helpers in `base.py` do most of the work: `read_delimited` and `check_header` (encoding,
header checks with "renamed to …?" hints), `map_labels` (source labels to canonical values,
failing on unknown ones), `parse_count` and `parse_decimal` (numbers with decimal commas),
`blank_to_null` and `stable_hash` (deterministic row ids). For codes,
`reference.resolve_airports(..., codes=AirportCodes.ICAO, IATA or ALIAS_THEN_ICAO)`,
`reference.resolve_airlines(..., codes=AirlineCodes.ICAO, IATA or NAME)` and
`reference.add_distance`.

Then register the class in `REGISTRY` in `src/skyledger/sources/__init__.py`.

National airport codes and airline names go into the curated tables in
`src/skyledger/reference/data/` (`airline_aliases.csv`, `airlines.csv`), never guessed:
add only mappings you can check.

### 3. Add fixtures

Put a few dozen **real** rows of each file type in `tests/fixtures/<source>/`, keeping the
original header, encoding and line endings, plus any listing page or API answer that
discovery reads. Serve them at their real URLs in `default_pages()` in `tests/conftest.py`.
Pick rows that cover the quirks: unknown codes, blank fields, each label value.

### 4. Tests

- `tests/test_contracts.py` runs every registered connector against the fixtures. Your
  output must pass the schema contract with the right country, dataset and year. It fails
  until the fixtures for every dataset are served.
- Add `tests/test_sources_<cc>.py` for the source's own rules: value checks against the
  fixtures, quirks, and format changes that must raise `SourceFormatError`.
- Add your files to `tests/test_format_changes.py` (a renamed column, an empty file, an HTML
  page instead of a CSV).
- If you changed `src/skyledger/schema.py`, regenerate the docs:
  `uv run python -m skyledger.schema > docs/schema.md`.

### 5. Try it on the real data

```bash
uv run skyledger -v --data-dir /tmp/skyledger update --countries CO --min-year 2025
uv run skyledger --data-dir /tmp/skyledger check
uv run skyledger --data-dir /tmp/skyledger query "SELECT year, month, sum(flights) FROM route_monthly WHERE source_country = 'CO' GROUP BY ALL ORDER BY ALL"
```

Compare a few totals with figures the agency publishes itself, and write the comparison
in the pull request.

### 6. Pull request checklist

- [ ] `docs/sources.md` documents the source: URLs, license, columns, quirks.
- [ ] The connector is registered, and `DatasetInfo` has license and attribution.
- [ ] Fixtures are small real samples; no large raw files.
- [ ] Contract, source and format-change tests pass; ruff and mypy are clean.
- [ ] `skyledger check` passes on a real update; totals were compared with the agency's.
- [ ] `DATA_LICENSE.md` and the sources table in `README.md` list the new dataset.

## License

By contributing you agree that your code is licensed under the Apache License 2.0, and
that curated reference data you add is dedicated to the public domain under CC0 1.0 (see
[DATA_LICENSE.md](DATA_LICENSE.md)).
