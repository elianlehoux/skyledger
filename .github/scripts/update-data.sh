#!/usr/bin/env bash
# Daily data build, run by .github/workflows/update-data.yml.
#
# 1. Start from the newest data-* release, so only new or changed source files are fetched.
# 2. Update every source. A failing source keeps its last good data; the others go on.
# 3. Check the whole folder, then publish a data-YYYY.MM.DD release if any file changed.
# 4. If a source has fallen behind its usual publication lag, open an issue (closed again
#    once it catches up); this does not fail the run.
# 5. If a source or the check failed, open (or comment on) an issue and exit non-zero.
#    A source whose site did not answer is only a warning: it keeps its last good data,
#    the next run retries it, and step 4 reports it if it stays down.
#
# Environment: SKYLEDGER_DATA_DIR, GH_TOKEN, GITHUB_REPOSITORY, GITHUB_SERVER_URL and
# GITHUB_RUN_ID (set by Actions); MIN_YEAR (optional, digits only); SKIP_PREBUILT=1 to
# start from the local folder (for local testing); WORK (scratch folder, default ./build).
set -euo pipefail

WORK=${WORK:-build}
LABEL=data-update
mkdir -p "$WORK"
rm -rf "$WORK/release"

log() { echo "::group::$*"; }
endlog() { echo "::endgroup::"; }

min_year_args=()
if [[ -n "${MIN_YEAR:-}" ]]; then
  if [[ ! "$MIN_YEAR" =~ ^[0-9]{4}$ ]]; then
    echo "MIN_YEAR must be a year such as 2020, got: $MIN_YEAR" >&2
    exit 2
  fi
  min_year_args=(--min-year "$MIN_YEAR")
fi

if [[ "${SKIP_PREBUILT:-}" != 1 ]]; then
  log "Install the previous release"
  if ! skyledger update --prebuilt; then
    echo "::notice::No previous data release could be installed; building from the sources."
  fi
  endlog
fi

log "Update from the official sources"
update_ok=true
skyledger update ${min_year_args[@]+"${min_year_args[@]}"} --report "$WORK/update.json" || update_ok=false
endlog

log "Check the data folder"
check_ok=true
skyledger check --json "$WORK/check.json" || check_ok=false
endlog

published=""
if [[ "$check_ok" == true ]]; then
  log "Pack and publish"
  skyledger pack "$WORK/release" --update-report "$WORK/update.json" \
    --check-report "$WORK/check.json" > "$WORK/pack.json"
  cat "$WORK/pack.json"
  if [[ "$(jq -r .changed "$WORK/pack.json")" == true ]]; then
    base="data-$(date -u +%Y.%m.%d)"
    tag=$base
    n=2
    while gh release view "$tag" > /dev/null 2>&1; do  # a second run on the same day
      tag="$base.$n"
      n=$((n + 1))
    done
    gh release create "$tag" \
      "$WORK"/release/*.tar "$WORK/release/SHA256SUMS" "$WORK/release/manifest.json" \
      --title "Data $(date -u +%Y-%m-%d)" --notes-file "$WORK/release/RELEASE_NOTES.md"
    published=$tag
    echo "::notice::Published $tag"
    TAG=$tag bash .github/scripts/mirror-hf.sh || echo "::warning::The Hugging Face mirror failed."
  else
    echo "::notice::No table file changed; nothing to publish."
  fi
  endlog
else
  echo "::error::The data check failed; nothing was published."
fi

log "Report sources later than usual"
STALE_LABEL=data-stale
if [[ -f "$WORK/check.json" ]]; then
  stale=$(jq -r '.warnings[] | select(startswith("WARNING freshness: ")) | sub("^WARNING freshness: "; "- ")' "$WORK/check.json")
  stale_issue=$(gh issue list --label "$STALE_LABEL" --state open --limit 1 --json number --jq '.[0].number' 2>/dev/null || true)
  if [[ -n "$stale" && -z "$stale_issue" ]]; then
    {
      echo "These sources have not published a new month for longer than usual:"
      echo
      echo "$stale"
      echo
      echo "Check the publisher's page (linked in docs/sources.md): the data may have moved,"
      echo "or the publisher may simply be late. This issue closes itself once they catch up."
    } > "$WORK/stale.md"
    gh label create "$STALE_LABEL" --color fbca04 --description "A source is later than usual" \
      --force > /dev/null
    gh issue create --title "A data source is later than usual" --label "$STALE_LABEL" \
      --body-file "$WORK/stale.md"
    echo "::warning::Some sources are later than usual; opened an issue"
  elif [[ -z "$stale" && -n "$stale_issue" ]]; then
    gh issue close "$stale_issue" --comment "Every source is back on its usual schedule."
  elif [[ -n "$stale" ]]; then
    echo "::warning::Some sources are later than usual (issue #$stale_issue)"
  fi
fi
endlog

if [[ "$update_ok" == true && "$check_ok" == true ]]; then
  exit 0
fi

if [[ "$check_ok" == true && -f "$WORK/update.json" ]] \
  && [[ "$(jq -r .only_unreachable "$WORK/update.json")" == true ]]; then
  jq -r '.sources[].unreachable[]' "$WORK/update.json" | while IFS= read -r line; do
    echo "::warning::A site did not answer; its last data is kept and the next run retries it: $line"
  done
  exit 0
fi

log "Report the failure"
run_url="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID:-}"
{
  echo "The daily data update of $(date -u +%Y-%m-%d) failed: [workflow run]($run_url)."
  echo
  if [[ -n "$published" ]]; then
    echo "The other sources were still published in \`$published\`."
  else
    echo "No release was published by this run."
  fi
  if [[ -f "$WORK/update.json" ]] && [[ "$(jq '[.sources[].errors[]] | length' "$WORK/update.json")" != 0 ]]; then
    echo
    echo "Sources that failed (their previous data is kept):"
    echo
    echo '```'
    jq -r '.sources[].errors[]' "$WORK/update.json"
    echo '```'
  fi
  if [[ -f "$WORK/check.json" ]] && [[ "$(jq '.errors | length' "$WORK/check.json")" != 0 ]]; then
    echo
    echo "\`skyledger check\` errors:"
    echo
    echo '```'
    jq -r '.errors[]' "$WORK/check.json"
    echo '```'
  fi
  echo
  echo "A format change is fixed in the source's connector (see CONTRIBUTING.md); a site"
  echo "that is down needs nothing: the next run retries it."
} > "$WORK/issue.md"
cat "$WORK/issue.md"

gh label create "$LABEL" --color d73a4a --description "Daily data update failures" --force \
  > /dev/null
open_issue=$(gh issue list --label "$LABEL" --state open --limit 1 --json number --jq '.[0].number')
if [[ -n "$open_issue" ]]; then
  gh issue comment "$open_issue" --body-file "$WORK/issue.md"
  echo "::error::Data update failed; commented on issue #$open_issue"
else
  gh issue create --title "Daily data update failed" --label "$LABEL" --body-file "$WORK/issue.md"
  echo "::error::Data update failed; opened an issue"
fi
endlog
exit 1
