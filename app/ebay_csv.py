"""The CSV file for eBay's "Create new drafts" upload in Seller Hub Reports.

Drafts are used because photo links are optional and nothing goes on sale until the
user finishes each one on eBay. Field rules:
https://pages.ebay.com/sh/reports/help/uploadable-file-feeds
"""

import codecs
import csv
import html
import io
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from app.store import Listing

TEMPLATE_NAME = "ebay_draft_template.csv"
# Collectible Card Games > individual cards.
CATEGORY_ID = "183454"

# eBay's US template with the UK values. The UK file itself has not been seen, which is
# why a template the user downloaded from eBay takes priority over this one.
_BUILT_IN = [
    ["#INFO", "Version=0.0.2", "Template= eBay-draft-listings-template_GB"],
    [
        "Action(SiteID=UK|Country=GB|Currency=GBP|Version=1193|CC=UTF-8)",
        "Custom label (SKU)",
        "Category ID",
        "Title",
        "UPC",
        "Price",
        "Quantity",
        "Item photo URL",
        "Condition ID",
        "Description",
        "Format",
    ],
]


class CsvError(Exception):
    """The message is safe to show to the user."""


def build_drafts_csv(
    folder: Path,
    listings: Iterable[Listing],
    photo_links: Mapping[int, Sequence[str]] | None = None,
) -> bytes:
    """Return the upload file, using the eBay template in folder if there is one.

    photo_links holds each card's links by workflow ID.
    """
    bom, top_rows = _template(folder / TEMPLATE_NAME)
    header = top_rows[-1]
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    for row in top_rows:
        writer.writerow(row + [""] * (len(header) - len(row)))
    for listing in listings:
        values = _values(listing)
        values["item photo url"] = "|".join((photo_links or {}).get(listing.workflow_id, ()))
        writer.writerow([values.get(_key(name), "") for name in header])
    return bom + output.getvalue().encode("utf-8")


def _values(listing: Listing) -> dict[str, str]:
    if listing.price is None or listing.currency != "GBP":
        raise CsvError(f"{listing.sku} has no price in pounds.")
    # Condition ID stays empty: drafts only accept NEW or USED, and neither exists in
    # this category, where the choice is graded or ungraded plus a card condition.
    return {
        "action": "Draft",
        "custom label (sku)": listing.sku,
        "category id": CATEGORY_ID,
        "title": listing.title,
        "price": f"{listing.price:.2f}",
        "quantity": "1",
        "description": _as_html(listing.description),
        "format": "FixedPrice",
    }


def _as_html(text: str) -> str:
    """eBay needs line breaks as tags, and a real line break could split the row."""
    paragraphs = re.split(r"\n\s*\n", html.escape(text, quote=False).replace("\r\n", "\n").strip())
    return "".join(f"<p>{'<br>'.join(p.splitlines())}</p>" for p in paragraphs)


def _key(column: str) -> str:
    """Match "*Action(SiteID=...)" and "Action" alike."""
    name = column.strip().lstrip("*").lower()
    return "action" if name.startswith("action(") else name


def _template(path: Path) -> tuple[bytes, list[list[str]]]:
    """Return the byte order mark, if any, and the rows down to the column names."""
    if not path.exists():
        return b"", _BUILT_IN
    try:
        content = path.read_bytes()
        bom = codecs.BOM_UTF8 if content.startswith(codecs.BOM_UTF8) else b""
        rows = list(csv.reader(io.StringIO(content[len(bom) :].decode("utf-8"), newline="")))
    except (OSError, UnicodeDecodeError, csv.Error):
        raise CsvError(f"{TEMPLATE_NAME} could not be read. Download it from eBay again.") from None

    for number, row in enumerate(rows):
        action = row[0].strip() if row else ""
        if _key(action) != "action":
            continue
        if "SiteID=UK" not in action:
            raise CsvError(f"{TEMPLATE_NAME} is not for eBay UK. Download it from ebay.co.uk.")
        needed = {"action", "custom label (sku)", "category id", "title", "price", "description"}
        if missing := needed - {_key(name) for name in row}:
            raise CsvError(
                f"{TEMPLATE_NAME} has no column for {', '.join(sorted(missing))}. "
                'Download the "Create new drafts" template from eBay.'
            )
        return bom, rows[: number + 1]
    raise CsvError(f"{TEMPLATE_NAME} has no Action column. Download it from eBay again.")
