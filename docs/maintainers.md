# Maintainer setup

Three one-time steps need an account owner; everything after them is automatic.

## Publish to PyPI

1. On pypi.org, open *Your projects → Publishing → Add a new pending publisher* and enter:
   project `skyledger`, owner `elianlehoux`, repository `skyledger`, workflow
   `publish.yml`, environment `pypi`.
2. Tag the version in `src/skyledger/__init__.py` and push the tag:

   ```bash
   git tag v0.1.0 && git push origin v0.1.0
   ```

   The **Publish to PyPI** workflow runs the tests, builds the package and publishes it
   with trusted publishing (no token is stored). A tag that does not match the version
   fails before anything is published.

After the first release, `pip install skyledger` and `uvx skyledger mcp` work, and the
`git+https://…` commands in the README can be shortened.

## Mirror the data to Hugging Face

1. Create a write token at huggingface.co/settings/tokens.
2. In the repository settings, add the secret `HF_TOKEN` (the token) and the variable
   `HF_DATASET` (for example `elianlehoux/skyledger`).

The next data release is uploaded there with the card in `docs/hf-dataset-card.md`; the
dataset is created if it does not exist. Without these two settings the step is skipped.

## Social preview

Upload `docs/img/social.png` (1200 × 630) in *Settings → General → Social preview*. It is
rendered from `scripts/social/card.html` by `scripts/social/render.sh`.
