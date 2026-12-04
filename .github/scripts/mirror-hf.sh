#!/usr/bin/env bash
# Mirror the data folder to a Hugging Face dataset, after a data release.
#
# Runs only when HF_TOKEN (a write token, repository secret) and HF_DATASET (e.g.
# elianlehoux/skyledger, repository variable) are both set; otherwise it says so and exits 0.
# Environment: SKYLEDGER_DATA_DIR, HF_TOKEN, HF_DATASET, TAG (the release just published).
set -euo pipefail

if [[ -z "${HF_TOKEN:-}" || -z "${HF_DATASET:-}" ]]; then
  echo "::notice::HF_TOKEN or HF_DATASET not set; skipping the Hugging Face mirror."
  exit 0
fi
if [[ ! "$HF_DATASET" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
  echo "HF_DATASET must look like owner/name, got: $HF_DATASET" >&2
  exit 2
fi

stage=$(mktemp -d)
cp -R "$SKYLEDGER_DATA_DIR/tables" "$stage/tables"
cp -R "$SKYLEDGER_DATA_DIR/reference" "$stage/reference"
cp docs/hf-dataset-card.md "$stage/README.md"
cp DATA_LICENSE.md "$stage/DATA_LICENSE.md"

# --delete: files of older releases that this one no longer has are removed
STAGE=$stage uv run --no-project --with "huggingface_hub==2.6.0" python - <<'PY'
import os
from huggingface_hub import create_repo, upload_folder

repo = os.environ["HF_DATASET"]
create_repo(repo, repo_type="dataset", exist_ok=True)
upload_folder(
    repo_id=repo, repo_type="dataset", folder_path=os.environ["STAGE"],
    delete_patterns="*", commit_message=f"Data release {os.environ.get('TAG', '')}",
)
PY
echo "::notice::Mirrored to https://huggingface.co/datasets/$HF_DATASET"
