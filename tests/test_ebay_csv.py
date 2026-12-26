"""The eBay drafts file, read back the way eBay would read it."""

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.ebay_csv import TEMPLATE_NAME, CsvError, build_drafts_csv
from app.store import Listing

UK = "Action(SiteID=UK|Country=GB|Currency=GBP|Version=1193|CC=UTF-8)"


def listing(**changes):
    values = {
        "workflow_id": 1,
        "sku": "PKM-20261226-1",
        "title": 'Pokémon "Squirtle" 68/82, Team Rocket',
        "description": "Squirtle & friends.\nNear Mint.\n\nSee photos.",
        "suggested_price": None,
        "price": Decimal("4.5"),
        "currency": "GBP",
        "revision": 1,
        "editing": None,
        "created_at": datetime.now(UTC),
        "exported": False,
    }
    return Listing(**(values | changes))


def read(content, encoding="utf-8"):
    return list(csv.reader(io.StringIO(content.decode(encoding), newline="")))


def test_built_in_file(tmp_path):
    content = build_drafts_csv(tmp_path, [listing(), listing(sku="PKM-2")])
    rows = read(content)
    assert rows[0][0] == "#INFO" and rows[1][0] == UK
    assert {len(row) for row in rows} == {11}
    row = dict(zip(rows[1], rows[2], strict=True))
    assert row == {
        UK: "Draft",
        "Custom label (SKU)": "PKM-20261226-1",
        "Category ID": "183454",
        "Title": 'Pokémon "Squirtle" 68/82, Team Rocket',
        "UPC": "",
        "Price": "4.50",
        "Quantity": "1",
        "Item photo URL": "",
        "Condition ID": "",
        "Description": "<p>Squirtle &amp; friends.<br>Near Mint.</p><p>See photos.</p>",
        "Format": "FixedPrice",
    }
    assert rows[3][1] == "PKM-2"
    # One line per row: eBay rejects files with stray line breaks.
    assert content.count(b"\r\n") == content.count(b"\n") == 4


def test_downloaded_template_is_followed_exactly(tmp_path):
    top = f"#INFO,keep me,,,,,\r\n*{UK},Custom label (SKU),*Category ID,Format,Title,Price,Description,New\r\n"
    sample = "Draft,old,1,,Example row,1,x,\r\n"
    (tmp_path / TEMPLATE_NAME).write_bytes(b"\xef\xbb\xbf" + (top + sample).encode())
    content = build_drafts_csv(tmp_path, [listing()])
    assert content.startswith(b"\xef\xbb\xbf#INFO,keep me")
    rows = read(content, "utf-8-sig")
    assert len(rows) == 3
    assert rows[2][:4] == ["Draft", "PKM-20261226-1", "183454", "FixedPrice"]
    assert rows[2][5] == "4.50" and rows[2][7] == ""


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (UK.replace("UK", "US") + ",Title", "not for eBay UK"),
        (UK + ",Title", "no column for category id"),
        ("hello,world", "no Action column"),
        ("", "no Action column"),
        (b"PK\x03\x04\xff\xfe", "could not be read"),
    ],
)
def test_unusable_template_is_refused(tmp_path, template, message):
    data = template if isinstance(template, bytes) else template.encode()
    (tmp_path / TEMPLATE_NAME).write_bytes(data)
    with pytest.raises(CsvError, match=message):
        build_drafts_csv(tmp_path, [listing()])


def test_listing_without_a_price_is_refused(tmp_path):
    with pytest.raises(CsvError, match="no price"):
        build_drafts_csv(tmp_path, [listing(price=None)])
