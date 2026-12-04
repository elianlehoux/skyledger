# Data releases

The prebuilt dataset that `aerolatam update --prebuilt` installs is published as GitHub
releases named `data-YYYY.MM.DD`, by the **Update data** workflow
(`.github/workflows/update-data.yml`, logic in `.github/scripts/update-data.sh`).

## What a run does

Every day at 06:17 UTC, or by hand from the Actions tab (**Run workflow**):

1. Installs the newest `data-*` release, so only new or changed source files are fetched.
   The first run finds none and builds everything from the sources.
2. Runs `aerolatam update`. A source that fails keeps its last good data; the other sources
   still update.
3. Runs `aerolatam check` on the whole folder. If it reports an error, nothing is published.
4. Runs `aerolatam pack`, which compares the table files with the release it started from.
   Only when a file changed does it create a release with:
   - one `<table>.tar` per table and `reference.tar` (Parquet files);
   - `SHA256SUMS` and `manifest.json`;
   - notes listing coverage, licenses, attribution, what changed and any check warnings.
   A second release on the same day gets a suffix (`data-2026.12.04.2`).
5. If a source or the check failed, it opens an issue labelled `data-update`, or comments
   on the open one, and the run fails. The reports are kept as the run's `update-reports`
   artifact.

## Settings

| Where | Name | Meaning |
|---|---|---|
| repository variable | `AEROLATAM_MIN_YEAR` | ignore source files before this year (unset: all years) |
| Run workflow input | `min_year` | the same, for one manual run |

The workflow needs only the default `GITHUB_TOKEN` (write access to contents and issues).

## Running it locally

The script runs anywhere with `aerolatam`, `jq` and an authenticated `gh` on the `PATH`:

```bash
AEROLATAM_DATA_DIR=/tmp/aerolatam MIN_YEAR=2026 uv run bash .github/scripts/update-data.sh
```

Set `SKIP_PREBUILT=1` to start from the local folder instead of the newest release. Be
aware that it publishes to the repository `gh` points at.
