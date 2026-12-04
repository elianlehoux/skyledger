"""The Markdown docs link only to files that exist."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
DOCS = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "DATA_LICENSE.md",
        *sorted((ROOT / "docs").glob("*.md"))]  # fmt: skip
LINK = re.compile(r"\]\(([^)\s]+)\)")


@pytest.mark.parametrize("doc", DOCS, ids=[d.name for d in DOCS])
def test_relative_links_resolve(doc: Path) -> None:
    for target in LINK.findall(doc.read_text(encoding="utf-8")):
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        assert (doc.parent / target.split("#")[0]).exists(), f"{doc.name}: {target}"


def test_readme_lists_every_dataset() -> None:
    from skyledger.sources import REGISTRY

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    licenses = (ROOT / "DATA_LICENSE.md").read_text(encoding="utf-8")
    for source in REGISTRY.values():
        for dataset in source.datasets:
            assert f"`{dataset.id}`" in readme, dataset.id
            assert f"`{dataset.id}`" in licenses, dataset.id
