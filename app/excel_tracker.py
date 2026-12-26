"""The Excel tracking workbook: a report copied from SQLite, which stays the source of truth.

Every save adds or updates all listings, so a workbook that was locked or missing
catches up the next time. Columns the user fills in by hand are never overwritten.
"""

import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.domain.models import Transaction
from app.pricing import Pricing

logger = logging.getLogger(__name__)

FILE_NAME = "Pokemon_eBay_Sales_Tracker.xlsx"
ON_QUEUE = "On queue"
CANCELLED = "Cancelled"

LISTING_COLUMNS = (
    "Internal SKU",
    "Card Name",
    "Set Name",
    "Card Number",
    "Rarity",
    "Language",
    "Condition",
    "PriceCharting URL",
    "PriceCharting Product ID",
    "Average Sales Price",
    "Median Sales Price",
    "Lowest Sales Price",
    "Highest Sales Price",
    "Number of Transactions",
    "Suggested Listing Price",
    "Actual Listing Price",
    "eBay Title",
    "eBay Description",
    "eBay Listing ID",
    "eBay Listing URL",
    "Date Created",
    "Date Published",
    "Listing Status",
    "Quantity",
    "Date Sold",
    "Sold Price",
    "eBay Fees",
    "Net Proceeds",
    "Notes",
)
SALES_COLUMNS = (
    "Internal SKU",
    "Sale Date",
    "Sale Price",
    "Currency",
    "Condition",
    "Source",
    "Retrieval Date",
)
_WIDE = {"Card Name": 28, "Set Name": 24, "eBay Title": 50, "eBay Description": 60, "Notes": 34}
_FORMATS = {"USD": '"$"#,##0.00', "GBP": '"£"#,##0.00'}


class TrackerError(Exception):
    """The message is safe to show to the user."""


@dataclass(frozen=True)
class TrackerRow:
    sku: str
    card_name: str
    set_name: str
    collector_number: str | None
    language: str | None
    condition: str
    source_url: str
    product_id: str
    pricing: Pricing | None
    sales: tuple[Transaction, ...]
    suggested_price: Decimal | None
    price: Decimal | None
    price_currency: str
    title: str
    description: str
    created: date
    status: str


def update_tracker(folder: Path, rows: Iterable[TrackerRow]) -> None:
    path = folder / FILE_NAME
    try:
        workbook = load_workbook(path) if path.exists() else _new_workbook()
        listings, sales = workbook["Listings"], workbook["Sales History"]
        columns = {cell.value: cell.column for cell in listings[1]}
        if missing := set(LISTING_COLUMNS) - set(columns):
            raise TrackerError(
                f"The tracking sheet has lost these columns: {', '.join(sorted(missing))}. "
                "It was not changed."
            )
    except TrackerError:
        raise
    except PermissionError:
        raise _locked() from None
    except Exception:
        # Replacing an unreadable workbook could destroy the user's own entries.
        logger.exception("Could not read %s", path)
        raise TrackerError("The Excel tracking sheet could not be read. It was not changed.") from None

    sku_column = columns["Internal SKU"]
    listing_rows = {listings.cell(r, sku_column).value: r for r in range(2, listings.max_row + 1)}
    sales_skus = {row[0] for row in sales.iter_rows(min_row=2, max_col=1, values_only=True)}
    for row in rows:
        target = listing_rows.get(row.sku) or _next_row(listings, sku_column)
        _write_listing(listings, target, columns, row)
        if row.sku not in sales_skus:
            _add_sales(sales, row)

    # Saved beside the original first, so a crash cannot leave a half-written workbook.
    temporary = path.with_suffix(".tmp")
    try:
        workbook.save(temporary)
        os.replace(temporary, path)
    except PermissionError:
        temporary.unlink(missing_ok=True)
        raise _locked() from None


def _locked() -> TrackerError:
    return TrackerError(
        "The Excel sheet is open in another program, so it wasn't updated. "
        "The card is saved, and will be added on the next update after you close Excel."
    )


def _next_row(sheet: Worksheet, key_column: int) -> int:
    row = sheet.max_row
    while row > 1 and sheet.cell(row, key_column).value is None:
        row -= 1
    return row + 1


def _put(sheet: Worksheet, row: int, column: int, value: object, number_format: str = "") -> None:
    cell = sheet.cell(row, column)
    cell.value = value
    if isinstance(value, str):
        # Text starting with "=" must never run as a formula.
        cell.data_type = "s"
    if number_format:
        cell.number_format = number_format


def _write_listing(
    sheet: Worksheet, row_number: int, columns: dict[object, int], row: TrackerRow
) -> None:
    status = sheet.cell(row_number, columns["Listing Status"]).value
    # The user sets Active and Sold: the app cannot see eBay, so it must not undo them.
    keep = status == "Sold" or (status == "Active" and row.status != CANCELLED)
    pricing = row.pricing
    sales_format = _FORMATS.get(pricing.currency, "0.00") if pricing else ""
    price_format = _FORMATS.get(row.price_currency, "0.00")
    values: dict[str, tuple[object, str]] = {
        "Internal SKU": (row.sku, ""),
        "Card Name": (row.card_name, ""),
        "Set Name": (row.set_name, ""),
        "Card Number": (row.collector_number, ""),
        "Language": (row.language, ""),
        "Condition": (row.condition, ""),
        "PriceCharting URL": (row.source_url, ""),
        "PriceCharting Product ID": (row.product_id, ""),
        "Average Sales Price": (pricing and pricing.average, sales_format),
        "Median Sales Price": (pricing and pricing.median, sales_format),
        "Lowest Sales Price": (pricing and pricing.minimum, sales_format),
        "Highest Sales Price": (pricing and pricing.maximum, sales_format),
        "Number of Transactions": (pricing.count if pricing else 0, ""),
        "Suggested Listing Price": (row.suggested_price, price_format),
        "Actual Listing Price": (row.price, price_format),
        "eBay Title": (row.title, ""),
        "eBay Description": (row.description, ""),
        "Date Created": (row.created, "yyyy-mm-dd"),
        "Quantity": (1, ""),
        "Listing Status": (status if keep else row.status, ""),
    }
    for name, (value, number_format) in values.items():
        # Rarity and a language that is not known are left for the user to fill in.
        if value is None and name == "Language":
            continue
        _put(sheet, row_number, columns[name], value, number_format)


def _add_sales(sheet: Worksheet, row: TrackerRow) -> None:
    for sale in row.sales:
        target = _next_row(sheet, 1)
        values = (
            (row.sku, ""),
            (sale.sale_date, "yyyy-mm-dd"),
            (sale.price, _FORMATS.get(sale.currency, "0.00")),
            (sale.currency, ""),
            (sale.condition, ""),
            (sale.source, ""),
            (sale.retrieved_at.date(), "yyyy-mm-dd"),
        )
        for column, (value, number_format) in enumerate(values, start=1):
            _put(sheet, target, column, value, number_format)


def _new_workbook() -> Workbook:
    workbook = Workbook()
    listings = workbook.active
    listings.title = "Listings"
    _header(listings, LISTING_COLUMNS)
    _header(workbook.create_sheet("Sales History"), SALES_COLUMNS)

    dashboard = workbook.create_sheet("Dashboard")
    status = _column_range("Listing Status")
    price, sold = _column_range("Actual Listing Price"), _column_range("Sold Price")
    figures = (
        ("Cards on queue", f'=COUNTIF({status},"{ON_QUEUE}")', "0"),
        ("Total cards listed", f'=COUNTIF({status},"Active")+COUNTIF({status},"Sold")', "0"),
        ("Total active listings", f'=COUNTIF({status},"Active")', "0"),
        ("Total sold cards", f'=COUNTIF({status},"Sold")', "0"),
        ("Total listing value", f'=SUMIFS({price},{status},"Active")', _FORMATS["GBP"]),
        ("Total sales value", f'=SUMIFS({sold},{status},"Sold")', _FORMATS["GBP"]),
        ("Average sale price", f'=IFERROR(AVERAGEIFS({sold},{status},"Sold"),0)', _FORMATS["GBP"]),
    )
    for row, (label, formula, number_format) in enumerate(figures, start=1):
        dashboard.cell(row, 1, label).font = Font(bold=True)
        dashboard.cell(row, 2, formula).number_format = number_format
    dashboard.column_dimensions["A"].width = 26
    dashboard.column_dimensions["B"].width = 14
    return workbook


def _column_range(name: str) -> str:
    letter = get_column_letter(LISTING_COLUMNS.index(name) + 1)
    return f"Listings!${letter}:${letter}"


def _header(sheet: Worksheet, names: tuple[str, ...]) -> None:
    for column, name in enumerate(names, start=1):
        cell = sheet.cell(1, column, name)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.column_dimensions[get_column_letter(column)].width = _WIDE.get(name, 16)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(names))}1"
