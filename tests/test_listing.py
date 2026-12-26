"""AI listing checks and the Excel tracker. OpenRouter is mocked throughout."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import httpx
import pytest
from openpyxl import load_workbook

from app import excel_tracker
from app.domain.models import Transaction
from app.excel_tracker import FILE_NAME, LISTING_COLUMNS, TrackerError, TrackerRow, update_tracker
from app.listing_generator import CardFacts, ListingError, ListingGenerator, language_from_set
from app.pricing import calculate_pricing
from app.store import _SCHEMA, State, Store

FACTS = CardFacts("Squirtle #68", "Pokemon Team Rocket", "68", "Near Mint")
TITLE = "Squirtle 68/82 Team Rocket Pokemon TCG Near Mint"
DESCRIPTION = (
    "Squirtle, card number 68, from Pokemon Team Rocket. The card is ungraded and in "
    "Near Mint condition. The photos show the actual card, so please check them."
)


def answer(title=TITLE, description=DESCRIPTION):
    return json.dumps({"title": title, "description": description})


def generator(*replies, requests=None):
    queue = list(replies)

    def handler(request):
        if requests is not None:
            requests.append(json.loads(request.content))
        reply = queue.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    return ListingGenerator("key", "test/model", transport=httpx.MockTransport(handler))


async def test_good_reply_is_used():
    requests = []
    listing = await generator(answer(), requests=requests)(FACTS)
    assert (listing.title, listing.description) == (TITLE, DESCRIPTION)
    prompt = requests[0]["messages"][1]["content"]
    assert "Near Mint" in prompt and "$" not in prompt and "http" not in prompt


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "not json",
        answer(title="Squirtle 68 Pokemon " + "x" * 80),
        answer(title="Charizard 68 Pokemon TCG"),
        answer(title="Squirtle Pokemon TCG Team Rocket"),
        answer(title="Squirtle 168 Pokemon TCG"),
        answer(description=DESCRIPTION.replace("Near Mint", "great")),
        answer(description=DESCRIPTION + " Also Lightly Played."),
        answer(description=DESCRIPTION + " Could be PSA 10."),
        answer(description=DESCRIPTION + " Guaranteed authentic."),
        answer(description=DESCRIPTION + " A rare holo card."),
        answer(description=DESCRIPTION + " First edition."),
        answer(description=DESCRIPTION + " No scratches."),
        answer(description=DESCRIPTION + " Free postage."),
        answer(description="<b>" + DESCRIPTION + "</b>"),
    ],
)
async def test_bad_reply_is_sent_back_and_never_used(bad):
    requests = []
    listing = await generator(bad, answer(), requests=requests)(FACTS)
    assert listing.title == TITLE
    assert "Fix these problems" in requests[1]["messages"][-1]["content"]


async def test_gives_up_after_three_bad_replies():
    with pytest.raises(ListingError, match="accuracy checks"):
        await generator("x", "x", "x")(FACTS)


async def test_claims_in_the_cards_own_name_are_allowed():
    facts = CardFacts("Togetic [Reverse Holo] #11", "Pokemon Dragon Frontiers", "11", "Near Mint")
    title = "Togetic Reverse Holo 11 Dragon Frontiers Pokemon TCG"
    description = "Togetic Reverse Holo, card 11. This ungraded card is in Near Mint condition."
    assert (await generator(answer(title, description))(facts)).title == title


@pytest.mark.parametrize(
    ("status", "message"), [(401, "refused the key"), (402, "out of credit"), (500, "HTTP 500")]
)
async def test_service_errors_are_explained(status, message):
    with pytest.raises(ListingError, match=message):
        await generator(httpx.Response(status, json={"error": {"message": "x"}}))(FACTS)


async def test_busy_model_is_tried_again(monkeypatch):
    monkeypatch.setattr("app.listing_generator.BUSY_WAITS", (0, 0))
    busy = httpx.Response(429, json={})
    assert (await generator(busy, busy, answer())(FACTS)).title == TITLE
    with pytest.raises(ListingError, match="busy"):
        await generator(busy, busy, busy)(FACTS)


async def test_missing_key_is_explained():
    with pytest.raises(ListingError, match="OPENROUTER_API_KEY"):
        await ListingGenerator(None, "m")(FACTS)


def test_language_is_only_known_when_the_set_says_so():
    assert language_from_set("Pokemon Japanese Base Set") == "Japanese"
    assert language_from_set("Pokemon Team Rocket") is None


# --- Excel ---


def tracker_row(sku="PKM-1", **changes):
    sales = tuple(
        Transaction(
            price=Decimal(p),
            currency="USD",
            sale_date=date(2026, 12, 20),
            condition="Near Mint",
            is_graded=False,
            source="eBay",
            retrieved_at=datetime.now(UTC),
        )
        for p in ("2.00", "4.00")
    )
    values = {
        "sku": sku,
        "card_name": "Squirtle #68",
        "set_name": "Pokemon Team Rocket",
        "collector_number": "68",
        "language": None,
        "condition": "Near Mint",
        "source_url": "https://www.pricecharting.com/game/1",
        "product_id": "1",
        "pricing": calculate_pricing(sales),
        "sales": sales,
        "suggested_price": None,
        "price": Decimal("4.50"),
        "price_currency": "GBP",
        "title": TITLE,
        "description": DESCRIPTION,
        "created": date(2026, 12, 26),
        "status": "On queue",
    }
    return TrackerRow(**(values | changes))


def cell(sheet, name, row=2):
    return sheet.cell(row, LISTING_COLUMNS.index(name) + 1)


def test_workbook_is_created_with_the_listing_and_its_sales(tmp_path):
    update_tracker(tmp_path, [tracker_row()])
    book = load_workbook(tmp_path / FILE_NAME)
    assert book.sheetnames == ["Listings", "Sales History", "Dashboard"]
    listings = book["Listings"]
    assert cell(listings, "Listing Status").value == "On queue"
    assert cell(listings, "eBay Title").value == TITLE
    assert cell(listings, "Average Sales Price").value == 3
    assert "$" in cell(listings, "Average Sales Price").number_format
    assert "£" in cell(listings, "Actual Listing Price").number_format
    assert book["Sales History"].max_row == 3


def test_updates_change_one_row_and_keep_the_users_own_entries(tmp_path):
    update_tracker(tmp_path, [tracker_row(), tracker_row("PKM-2")])
    book = load_workbook(tmp_path / FILE_NAME)
    cell(book["Listings"], "Notes").value = "my note"
    cell(book["Listings"], "Rarity").value = "Common"
    cell(book["Listings"], "Language").value = "English"
    cell(book["Listings"], "Listing Status").value = "Sold"
    book.save(tmp_path / FILE_NAME)

    update_tracker(tmp_path, [tracker_row(title="New title"), tracker_row("PKM-2")])
    book = load_workbook(tmp_path / FILE_NAME)
    listings = book["Listings"]
    assert listings.max_row == 3 and book["Sales History"].max_row == 5
    kept = [cell(listings, n).value for n in ("Notes", "Rarity", "Language", "Listing Status")]
    assert kept == ["my note", "Common", "English", "Sold"]
    assert cell(listings, "eBay Title").value == "New title"


def test_text_never_becomes_a_formula(tmp_path):
    update_tracker(tmp_path, [tracker_row(title='=HYPERLINK("http://x")')])
    saved = cell(load_workbook(tmp_path / FILE_NAME)["Listings"], "eBay Title")
    assert saved.data_type == "s"


def test_unreadable_workbook_is_left_alone(tmp_path):
    (tmp_path / FILE_NAME).write_bytes(b"not a workbook")
    with pytest.raises(TrackerError, match="could not be read"):
        update_tracker(tmp_path, [tracker_row()])
    assert (tmp_path / FILE_NAME).read_bytes() == b"not a workbook"


def test_open_workbook_is_reported(tmp_path, monkeypatch):
    def locked(*_):
        raise PermissionError

    monkeypatch.setattr(excel_tracker.os, "replace", locked)
    with pytest.raises(TrackerError, match="open in another program"):
        update_tracker(tmp_path, [tracker_row()])
    assert list(tmp_path.iterdir()) == []


# --- database upgrade ---


def test_version_1_database_is_upgraded_with_its_cards(tmp_path):
    import sqlite3

    path = tmp_path / "app.db"
    old = sqlite3.connect(path)
    old.executescript(_SCHEMA + "PRAGMA user_version = 1;")
    old.execute(
        "INSERT INTO workflows (user_id, chat_id, source_url, state, condition, created_at,"
        " updated_at) VALUES (1, 1, 'u', 'AWAITING_PHOTOS', 'Near Mint', 'x', 'x')"
    )
    old.commit()
    old.close()

    store = Store(path)
    assert store.get(1).condition == "Near Mint"
    store.transition(1, State.CANCELLED)
    assert store.listings() == []
    store.close()
    Store(path).close()


@pytest.mark.parametrize(
    ("typed", "app", "kept"),
    [
        ("Active", "On queue", "Active"),
        ("Active", "Cancelled", "Cancelled"),
        ("Sold", "Cancelled", "Sold"),
        ("typo", "On queue", "On queue"),
    ],
)
def test_status_set_by_the_user(tmp_path, typed, app, kept):
    update_tracker(tmp_path, [tracker_row()])
    book = load_workbook(tmp_path / FILE_NAME)
    column = LISTING_COLUMNS.index("Listing Status") + 1
    book["Listings"].cell(2, column).value = typed
    book.save(tmp_path / FILE_NAME)
    update_tracker(tmp_path, [tracker_row(status=app)])
    assert load_workbook(tmp_path / FILE_NAME)["Listings"].cell(2, column).value == kept
