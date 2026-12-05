# Data releases

The prebuilt dataset that `skyledger update --prebuilt` installs is published as GitHub
releases named `data-YYYY.MM.DD`, by the **Update data** workflow
(`.github/workflows/update-data.yml`, logic in `.github/scripts/update-data.sh`).

## What a run does

Every day at 06:17 UTC, or by hand from the Actions tab (**Run workflow**):

1. Installs the newest `data-*` release, so only new or changed source files are fetched.
   The first run finds none and builds everything from the sources.
2. Runs `skyledger update`. A source that fails keeps its last good data; the other sources
   still update.
3. Runs `skyledger check` on the whole folder. If it reports an error, nothing is published.
4. Runs `skyledger pack`, which compares the table files with the release it started from.
   Only when a file changed does it create a release with:
   - one `<table>.tar` per table and `reference.tar` (Parquet files);
   - `SHA256SUMS` and `manifest.json`;
   - notes listing coverage, licenses, attribution, what changed and any check warnings.
   A second release on the same day gets a suffix (`data-2026.12.04.2`).
5. If a dataset's newest month is further behind than usual (its `lag_months` plus two
   months; `skyledger check` reports it as a `freshness` warning), it opens an issue
   labelled `data-stale`, and closes it once every source has caught up. This does not
   fail the run: the publisher may just be late. The site shows the same state in its
   sources table and in the `data` badge of the README (`site/data/freshness.json`).
6. If a source or the check failed, it opens an issue labelled `data-update`, or comments
   on the open one, and the run fails. The reports are kept as the run's `update-reports`
   artifact.

## Settings

| Where | Name | Meaning |
|---|---|---|
| repository variable | `SKYLEDGER_MIN_YEAR` | ignore source files before this year (unset: all years) |
| repository secret | `HF_TOKEN` | Hugging Face write token; with `HF_DATASET`, each release is mirrored there |
| repository variable | `HF_DATASET` | Hugging Face dataset to mirror to, e.g. `elianlehoux/skyledger` (card: `docs/hf-dataset-card.md`) |
| Run workflow input | `min_year` | the same, for one manual run |

The workflow needs only the default `GITHUB_TOKEN` (write access to contents and issues).

## Running it locally

The script runs anywhere with `skyledger`, `jq` and an authenticated `gh` on the `PATH`:

```bash
SKYLEDGER_DATA_DIR=/tmp/skyledger MIN_YEAR=2026 uv run bash .github/scripts/update-data.sh
```

Set `SKIP_PREBUILT=1` to start from the local folder instead of the newest release. Be
aware that it publishes to the repository `gh` points at.
