"""Prebuilt dataset: pack the local tables as a GitHub release, and install one.

A ``data-YYYY.MM.DD`` release holds:

* ``manifest.json`` - the manifest of the run that built it;
* ``SHA256SUMS`` - ``<sha256>  <path>`` for every file inside the archives;
* ``<table>.tar`` per data table and ``reference.tar`` (Parquet is already compressed).

Installing downloads everything to the cache, extracts into a staging folder, checks every
checksum, and only then swaps the folders into place: a broken download never replaces
good local data.
"""

from __future__ import annotations

import logging
import os
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from skyledger.config import Settings
from skyledger.http import HttpClient, sha256_file
from skyledger.storage import Manifest

log = logging.getLogger("skyledger")

GITHUB_API = "https://api.github.com"
TAG_PREFIX = "data-"
SUMS = "SHA256SUMS"
MANIFEST = "manifest.json"


class ReleaseError(RuntimeError):
    """The prebuilt release is missing, incomplete or fails its checksums."""


@dataclass(frozen=True, slots=True)
class PrebuiltResult:
    tag: str
    status: Literal["installed", "unchanged"]
    files: int = 0


# -- packing (used by the update-data workflow) ------------------------------


def _archive_roots(settings: Settings) -> dict[str, Path]:
    """Archive name -> folder (relative paths inside are kept from ``data_dir``)."""
    roots = {}
    if settings.tables_dir.is_dir():
        for folder in sorted(p for p in settings.tables_dir.iterdir() if p.is_dir()):
            roots[f"{folder.name}.tar"] = folder
    if settings.reference_dir.is_dir():
        roots["reference.tar"] = settings.reference_dir
    return roots


def pack_release(settings: Settings, out_dir: Path) -> list[Path]:
    """Write the release assets for the local data into ``out_dir``.

    Fails if a table file does not match the checksum recorded in the manifest.
    """
    manifest = Manifest.load(settings.manifest_path)
    if not manifest.resources:
        raise ReleaseError(f"nothing to pack: no manifest at {settings.manifest_path}")
    data_dir = settings.data_dir
    expected = {
        rel: sha for state in manifest.resources.values() for rel, sha in state.files.items()
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    sums: list[str] = []
    assets: list[Path] = []
    for archive, root in _archive_roots(settings).items():
        files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix == ".parquet")
        path = out_dir / archive
        with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as tar:
            for file in files:
                rel = file.relative_to(data_dir).as_posix()
                sha = sha256_file(file)
                if rel in expected and expected[rel] != sha:
                    raise ReleaseError(f"{rel} does not match the manifest checksum")
                info = tar.gettarinfo(file, arcname=rel)
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with file.open("rb") as fh:
                    tar.addfile(info, fh)
                sums.append(f"{sha}  {rel}")
        assets.append(path)
    missing = sorted(set(expected) - {line.split("  ", 1)[1] for line in sums})
    if missing:
        raise ReleaseError(f"files in the manifest are missing on disk: {missing[:5]}")
    (out_dir / SUMS).write_text("\n".join(sums) + "\n", encoding="utf-8")
    shutil.copyfile(settings.manifest_path, out_dir / MANIFEST)
    return [*assets, out_dir / SUMS, out_dir / MANIFEST]


def previous_sums(settings: Settings) -> Path | None:
    """``SHA256SUMS`` of the prebuilt release the local data started from, if cached."""
    tag = Manifest.load(settings.manifest_path).release
    path = settings.raw_cache_dir / "prebuilt" / tag / SUMS if tag else None
    return path if path is not None and path.exists() else None


def same_files(sums: Path, other: Path) -> bool:
    """True when two ``SHA256SUMS`` list the same files with the same contents."""
    return _read_sums(sums) == _read_sums(other)


def release_notes(
    settings: Settings,
    *,
    update: dict[str, Any] | None = None,
    check: dict[str, Any] | None = None,
) -> str:
    """Markdown body for a ``data-*`` release: coverage, licenses and what changed."""
    from skyledger.pipeline import coverage  # avoids an import cycle at module load
    from skyledger.sources import REGISTRY

    spans = {row["dataset"]: row for row in coverage(settings).iter_rows(named=True)}
    lines = [
        "Prebuilt skyledger tables, built from the official open data listed below.",
        "",
        "Install with `skyledger update --prebuilt` (newest) or `--prebuilt --tag <tag>`.",
        "",
        "| Dataset | Country | Months | License | Source |",
        "|---|---|---|---|---|",
    ]
    attributions = []
    for source in REGISTRY.values():
        for ds in source.datasets:
            row = spans.get(ds.id)
            months = f"{row['first_period']} → {row['last_period']}" if row else "not included"
            lines.append(
                f"| `{ds.id}` | {source.country} | {months} | {ds.license} | {ds.landing_page} |"
            )
            if row:
                attributions.append(f"- {ds.attribution}")
    lines += ["", "Reference tables: OurAirports (public domain), ANAC Argentina aerodromes."]
    if check and check.get("rows"):
        rows = ", ".join(f"{n:,} {t}" for t, n in check["rows"].items())
        lines += ["", f"Rows: {rows}."]
    if update:
        updated = [key for s in update.get("sources", []) for key in s.get("updated", [])]
        failed = [err for s in update.get("sources", []) for err in s.get("errors", [])]
        if updated:
            shown = ", ".join(f"`{k}`" for k in updated[:30])
            more = f" and {len(updated) - 30} more" if len(updated) > 30 else ""
            lines += ["", f"Updated in this build: {shown}{more}."]
        if failed:
            lines += ["", "Not updated (the previous data is kept):"]
            lines += [f"- {err.splitlines()[0]}" for err in failed]
    if check and check.get("warnings"):
        lines += ["", "Data check warnings:"]
        lines += [f"- {w}" for w in check["warnings"]]
    lines += ["", "Attribution:", *attributions, ""]
    return "\n".join(lines)


# -- installing --------------------------------------------------------------


def find_release(http: HttpClient, repo: str, tag: str | None = None) -> dict[str, Any]:
    """The newest published ``data-*`` release of ``repo`` (or the one named ``tag``)."""
    # A token (set in GitHub Actions) avoids the low anonymous rate limit of shared runners.
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    releases: list[dict[str, Any]] = http.get_json(
        f"{GITHUB_API}/repos/{repo}/releases", params={"per_page": 100}, headers=headers
    )
    candidates = [
        r
        for r in releases
        if not r.get("draft")
        and str(r.get("tag_name", "")).startswith(TAG_PREFIX)
        and (tag is None or r["tag_name"] == tag)
    ]
    if not candidates:
        wanted = f"release {tag!r}" if tag else f"'{TAG_PREFIX}*' release"
        raise ReleaseError(f"no {wanted} in github.com/{repo}")
    return max(candidates, key=lambda r: (r.get("published_at") or "", r["tag_name"]))


def _read_sums(path: Path) -> dict[str, str]:
    sums = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            sha, _, rel = line.partition("  ")
            sums[rel] = sha
    return sums


def _extract(archive: Path, staging: Path) -> list[str]:
    allowed = ("tables/", "reference/")
    with tarfile.open(archive) as tar:
        members = tar.getmembers()
        for m in members:
            if not m.name.startswith(allowed) or not (m.isfile() or m.isdir()):
                raise ReleaseError(f"{archive.name}: unexpected member {m.name!r}")
        tar.extractall(staging, members=members, filter="data")
    return [m.name for m in members if m.isfile()]


def download_prebuilt(
    settings: Settings, http: HttpClient, *, tag: str | None = None, force: bool = False
) -> PrebuiltResult:
    """Install the newest prebuilt release, replacing the local tables."""
    release = find_release(http, settings.release_repo, tag)
    name = release["tag_name"]
    local = Manifest.load(settings.manifest_path)
    if local.release == name and not force and settings.tables_dir.is_dir():
        return PrebuiltResult(name, "unchanged")

    assets = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    for required in (MANIFEST, SUMS):
        if required not in assets:
            raise ReleaseError(f"release {name} has no {required}")
    folder = settings.raw_cache_dir / "prebuilt" / name
    paths = {
        asset: http.download(url, folder / asset).path
        for asset, url in assets.items()
        if asset in (MANIFEST, SUMS) or asset.endswith(".tar")
    }
    sums = _read_sums(paths[SUMS])

    staging = settings.data_dir / f".staging-{name}"
    shutil.rmtree(staging, ignore_errors=True)
    try:
        extracted: list[str] = []
        for asset, path in paths.items():
            if asset.endswith(".tar"):
                extracted += _extract(path, staging)
        if sorted(extracted) != sorted(sums):
            raise ReleaseError(f"release {name}: archives do not match {SUMS}")
        for rel in extracted:
            if sha256_file(staging / rel) != sums[rel]:
                raise ReleaseError(f"release {name}: checksum mismatch for {rel}")
        manifest = Manifest.model_validate_json(paths[MANIFEST].read_text(encoding="utf-8"))
        manifest.release = name
        _swap_in(staging, settings.data_dir)
        manifest.save(settings.manifest_path)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    log.info("installed prebuilt release %s (%d files)", name, len(extracted))
    return PrebuiltResult(name, "installed", len(extracted))


def _swap_in(staging: Path, data_dir: Path) -> None:
    """Move each staged top folder (``tables/<table>``, ``reference``) over the live one."""
    tops = [p for p in (staging / "tables").iterdir()] if (staging / "tables").is_dir() else []
    if (staging / "reference").is_dir():
        tops.append(staging / "reference")
    for src in tops:
        dest = data_dir / src.relative_to(staging)
        old = dest.with_name(dest.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.rename(old)
        src.rename(dest)
        shutil.rmtree(old, ignore_errors=True)
