from __future__ import annotations

import io
import re
import tarfile
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from aerolatam.config import Settings
from aerolatam.http import HttpClient
from aerolatam.query import Database
from aerolatam.release import GITHUB_API, ReleaseError, download_prebuilt, pack_release
from aerolatam.storage import Manifest
from tests.conftest import FakeWeb

REPO = "aerolatam/aerolatam"
RELEASES = f"{GITHUB_API}/repos/{REPO}/releases?per_page=100"
DOWNLOAD = f"https://github.com/{REPO}/releases/download"


def serve(web: FakeWeb, tag: str, assets: dict[str, bytes], published: str) -> dict[str, object]:
    for name, body in assets.items():
        web.pages[f"{DOWNLOAD}/{tag}/{name}"] = body
    return {
        "tag_name": tag,
        "draft": False,
        "published_at": published,
        "assets": [{"name": n, "browser_download_url": f"{DOWNLOAD}/{tag}/{n}"} for n in assets],
    }


def publish(web: FakeWeb, releases: list[dict[str, object]]) -> None:
    import json

    web.pages[RELEASES] = json.dumps(releases).encode()


@pytest.fixture(scope="module")
def packed(built: Settings, tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    out = tmp_path_factory.mktemp("release")
    return {p.name: p.read_bytes() for p in pack_release(built, out)}


@pytest.fixture
def target(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "user", http_retries=1)


@pytest.fixture
def client(target: Settings, web: FakeWeb) -> Iterator[HttpClient]:
    with HttpClient(target, transport=httpx.MockTransport(web.handler)) as http:
        yield http


def counts(settings: Settings) -> dict[str, int]:
    with Database(settings) as db:
        return {
            t: db.query(f"SELECT count(*) FROM {t}").item()
            for t in ("route_monthly", "flights", "movements", "airports")
        }


def test_pack_contents(packed: dict[str, bytes], built: Settings) -> None:
    assert set(packed) == {
        "route_monthly.tar", "flights.tar", "movements.tar", "reference.tar",
        "SHA256SUMS", "manifest.json",
    }  # fmt: skip
    with tarfile.open(fileobj=io.BytesIO(packed["reference.tar"])) as tar:
        assert sorted(tar.getnames()) == [
            "reference/airlines.parquet", "reference/airports.parquet",
            "reference/code_aliases.parquet",
        ]  # fmt: skip
    sums = packed["SHA256SUMS"].decode().splitlines()
    manifest = Manifest.load(built.manifest_path)
    files = {rel for s in manifest.resources.values() for rel in s.files}
    assert files <= {line.split("  ")[1] for line in sums}


def test_pack_refuses_files_that_changed_on_disk(built: Settings, tmp_path: Path) -> None:
    import shutil

    copy = Settings(data_dir=tmp_path / "copy")
    shutil.copytree(built.data_dir, copy.data_dir)
    victim = next(copy.tables_dir.rglob("*.parquet"))
    victim.write_bytes(victim.read_bytes() + b"x")
    with pytest.raises(ReleaseError, match="does not match the manifest"):
        pack_release(copy, tmp_path / "out")


def test_install_newest_release(
    packed: dict[str, bytes], built: Settings, target: Settings, client: HttpClient, web: FakeWeb
) -> None:
    publish(
        web,
        [
            serve(web, "data-2026.12.02", packed, "2026-12-02T06:00:00Z"),
            serve(web, "data-2026.12.03", packed, "2026-12-03T06:00:00Z"),
            {"tag_name": "v0.1.0", "draft": False, "published_at": "2026-12-04T00:00:00Z"},
        ],
    )
    result = download_prebuilt(target, client)
    assert (result.tag, result.status) == ("data-2026.12.03", "installed")
    assert counts(target) == counts(built)
    assert Manifest.load(target.manifest_path).release == "data-2026.12.03"
    assert not list(target.data_dir.glob(".staging-*"))
    web.requests.clear()
    assert download_prebuilt(target, client).status == "unchanged"
    assert [u for _, u in web.requests] == [RELEASES]  # nothing downloaded


def test_bad_checksum_keeps_the_local_data(
    packed: dict[str, bytes], target: Settings, client: HttpClient, web: FakeWeb
) -> None:
    publish(web, [serve(web, "data-2026.12.02", packed, "2026-12-02T06:00:00Z")])
    download_prebuilt(target, client)
    before = counts(target)
    broken = dict(packed)
    broken["SHA256SUMS"] = packed["SHA256SUMS"].replace(b"a", b"b", 1)
    publish(web, [serve(web, "data-2026.12.03", broken, "2026-12-03T06:00:00Z")])
    with pytest.raises(ReleaseError, match="checksum mismatch"):
        download_prebuilt(target, client)
    assert counts(target) == before
    assert Manifest.load(target.manifest_path).release == "data-2026.12.02"


def test_archive_cannot_write_outside_the_data_folder(
    packed: dict[str, bytes], target: Settings, client: HttpClient, web: FakeWeb
) -> None:
    evil = io.BytesIO()
    with tarfile.open(fileobj=evil, mode="w") as tar:
        info = tarfile.TarInfo("../outside.txt")
        info.size = 3
        tar.addfile(info, io.BytesIO(b"bad"))
    assets = {**packed, "flights.tar": evil.getvalue()}
    publish(web, [serve(web, "data-2026.12.03", assets, "2026-12-03T06:00:00Z")])
    with pytest.raises(ReleaseError, match=re.escape("unexpected member '../outside.txt'")):
        download_prebuilt(target, client)
    assert not (target.data_dir.parent / "outside.txt").exists()


def test_no_release(target: Settings, client: HttpClient, web: FakeWeb) -> None:
    publish(web, [{"tag_name": "v0.1.0", "draft": False}])
    with pytest.raises(ReleaseError, match=r"no 'data-\*' release"):
        download_prebuilt(target, client)
    with pytest.raises(ReleaseError, match=re.escape("no release 'data-1999.01.01'")):
        download_prebuilt(target, client, tag="data-1999.01.01")
