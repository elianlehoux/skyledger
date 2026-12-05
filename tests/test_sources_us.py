"""United States (BTS T-100): rules of the connector, checked against small real samples.

The fixtures are real rows of T-100 Segment (All Carriers), August 2026 and 2025, and the
download form trimmed to the elements skyledger reads.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import polars as pl
import pytest

from skyledger.http import DownloadError, HttpClient
from skyledger.reference import Reference
from skyledger.sources.base import Resource, SourceFormatError
from skyledger.sources.us_bts import FORM_URL, POUND_KG, Form, UnitedStatesBTS
from tests.conftest import FIXTURES, NOW, FakeWeb

FIX = FIXTURES / "us_bts"


def resource(year: int) -> Resource:
    return Resource(
        key=f"us_bts_t100/{year}",
        dataset="us_bts_t100",
        url=f"{FORM_URL}#cboYear={year}",
        filename=f"T_T100_SEGMENT_ALL_CARRIER_{year}.zip",
        year=year,
    )


def routes(
    http: HttpClient, reference: Reference, year: int, path: Path | None = None
) -> pl.DataFrame:
    source = UnitedStatesBTS(http)
    res = resource(year)
    raw = source.parse(res, path or FIX / res.filename)
    return source.normalize(res, raw, reference, NOW).tables["route_monthly"]


def zipped(csv: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("T_T100_SEGMENT_ALL_CARRIER.csv", csv)
    return buf.getvalue()


def test_form_gives_years_latest_month_and_hidden_fields() -> None:
    form = Form((FIX / "form.html").read_text())
    assert form.years == [2025, 2026] and form.latest == "August 2026"
    request = dict(form.request(2025))
    assert request["cboYear"] == "2025" and request["cboPeriod"] == "All"
    assert request["__VIEWSTATE"] and request["PASSENGERS"] == "on"


def test_discovery_gives_one_file_per_year(http: HttpClient) -> None:
    found = {r.key: r for r in UnitedStatesBTS(http).discover()}
    assert set(found) == {"us_bts_t100/2025", "us_bts_t100/2026"}
    assert found["us_bts_t100/2026"].last_modified == "through August 2026"


def test_download_posts_the_form(http: HttpClient, web: FakeWeb, tmp_path: Path) -> None:
    got = UnitedStatesBTS(http).download(resource(2026), tmp_path)
    assert got.path.read_bytes() == (FIX / "T_T100_SEGMENT_ALL_CARRIER_2026.zip").read_bytes()
    assert [m for m, _ in web.requests[-2:]] == ["GET", "POST"]


def test_download_refuses_a_page_instead_of_a_zip(
    http: HttpClient, web: FakeWeb, tmp_path: Path
) -> None:
    web.forms[f"{FORM_URL}#cboYear=2026"] = ("text/html", b"<html>error</html>")
    with pytest.raises(DownloadError, match="expected a zip file"):
        UnitedStatesBTS(http).download(resource(2026), tmp_path)


def test_rows_of_one_route_are_added_up_and_converted(
    http: HttpClient, reference: Reference
) -> None:
    out = routes(http, reference, 2026)
    # American, Miami -> Buenos Aires, August 2026: two aircraft types (13 + 62 flights)
    aa = out.filter((pl.col("airline_source") == "AA") & (pl.col("origin_source") == "MIA"))
    row = aa.row(0, named=True)
    assert aa.height == 1 and (row["flights"], row["seats"], row["passengers"]) == (
        75, 19898, 18394
    )  # fmt: skip
    assert row["cargo_kg"] == pytest.approx((195650 + 1182055) * POUND_KG)
    assert row["mail_kg"] == pytest.approx((5100 + 28318) * POUND_KG)
    assert (row["origin_icao"], row["destination_icao"]) == ("KMIA", "SAEZ")
    assert row["market"] == "international" and row["service"] == "scheduled"
    assert row["airline_name"] and row["passengers_paid"] is None


def test_service_classes(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, 2026)
    classes = dict(zip(out["service_raw"], out["service"], strict=True))
    assert classes == {
        "F": "scheduled", "G": "scheduled", "L": "non_scheduled", "P": "non_scheduled"
    }  # fmt: skip


def test_published_zeros_stay_zeros_and_territories_are_domestic(
    http: HttpClient, reference: Reference
) -> None:
    out = routes(http, reference, 2026)
    cape = out.filter((pl.col("airline_source") == "9K") & (pl.col("origin_source") == "ACK"))
    assert cape.select("flights", "passengers").rows() == [(0, 0)]
    assert cape["market"].to_list() == ["domestic"]
    # BTS carrier codes resolve through airline_aliases.csv
    assert cape.select("airline_icao", "airline_iata", "airline_name").rows() == [
        ("KAP", "9K", "Cape Air")
    ]
    # San Juan (US territory) -> Virgin Gorda (British Virgin Islands)
    vij = out.filter(pl.col("destination_source") == "VIJ")
    assert vij["market"].to_list() == ["international"]


def test_a_year_holds_its_own_months(http: HttpClient, reference: Reference) -> None:
    out = routes(http, reference, 2025)
    assert sorted(out["month"].to_list()) == [1, 12]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"<html>maintenance</html>", "not a zip file"),
        (zipped("YEAR,MONTH\n2026,8\n"), "missing column 'UNIQUE_CARRIER'"),
    ],
)
def test_unexpected_files_fail_loudly(
    tmp_path: Path, http: HttpClient, content: bytes, message: str
) -> None:
    path = tmp_path / "t.zip"
    path.write_bytes(content)
    with pytest.raises(SourceFormatError, match=message):
        UnitedStatesBTS(http).parse(resource(2026), path)


def test_unknown_class_and_wrong_year_fail(
    tmp_path: Path, http: HttpClient, reference: Reference
) -> None:
    header = (FIX / "T_T100_SEGMENT_ALL_CARRIER_2025.zip").read_bytes()
    with zipfile.ZipFile(io.BytesIO(header)) as z:
        text = z.read(z.namelist()[0]).decode()
    path = tmp_path / "t.zip"
    path.write_bytes(zipped(text.replace(",F\n", ",X\n", 1)))
    with pytest.raises(SourceFormatError, match="'X'"):
        routes(http, reference, 2025, path)
    with pytest.raises(SourceFormatError, match="rows of years"):
        routes(http, reference, 2026, FIX / "T_T100_SEGMENT_ALL_CARRIER_2025.zip")


def test_broken_form_is_a_format_change() -> None:
    with pytest.raises(SourceFormatError, match="no __VIEWSTATE"):
        Form(
            '<html><select name="cboYear"><option value="2026">2026</option></select>'
            "Latest Available Data: August 2026</html>"
        )


def test_rows_without_a_carrier_are_kept_with_an_empty_code(
    tmp_path: Path, http: HttpClient, reference: Reference
) -> None:
    # BTS publishes some flights (charter and cargo, mostly 1990s) with no carrier at all
    with zipfile.ZipFile(FIX / "T_T100_SEGMENT_ALL_CARRIER_2025.zip") as z:
        raw = pl.read_csv(z.read(z.namelist()[0]), infer_schema=False)
    blank = raw.head(1).with_columns(
        pl.lit(None, pl.String).alias(c) for c in ("UNIQUE_CARRIER", "UNIQUE_CARRIER_NAME")
    )
    buf = io.BytesIO()
    pl.concat([raw, blank]).write_csv(buf)
    path = tmp_path / "t.zip"
    path.write_bytes(zipped(buf.getvalue().decode()))
    out = routes(http, reference, 2025, path).filter(pl.col("airline_source") == "")
    assert len(out) == 1
    assert out.select("airline_icao", "airline_iata", "airline_name").rows() == [(None, None, None)]
