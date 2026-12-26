"""Bot tests: the real Telegram library talking to a fake Telegram server."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from telegram import Update
from telegram.ext import ApplicationBuilder
from telegram.request import BaseRequest

from app.config import Settings
from app.domain.models import Transaction
from app.excel_tracker import FILE_NAME, LISTING_COLUMNS
from app.integrations.pricecharting_page import CardPage, CardPageBlocked, CardPageUnavailable
from app.listing_generator import ListingError, ListingText
from app.photo_links import PhotoLinkError
from app.photos import MAX_PHOTO_BYTES
from app.store import State, Store
from app.telegram_bot import ListingBot, build_application

ME, STRANGER = 111, 222
LINK = "https://www.pricecharting.com/game/pokemon-team-rocket/squirtle-68"
JPEG = b"\xff\xd8\xff" + b"x" * 100


class FakeTelegram(BaseRequest):
    def __init__(self):
        self.calls = []
        self.file = JPEG
        self.files = []
        self.refuse_files = False

    read_timeout = 5

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **_):
        if "/file/" in url:
            return 200, self.file
        name = url.rsplit("/", 1)[1]
        params = request_data.parameters if request_data else {}
        self.calls.append((name, params))
        if name == "sendDocument":
            if self.refuse_files:
                return 400, json.dumps({"ok": False, "description": "no"}).encode()
            self.files.append(next(iter(request_data.multipart_data.values())))
        result = True
        if name == "getMe":
            result = {"id": 1, "is_bot": True, "first_name": "Bot", "username": "test_bot"}
        elif name == "getFile":
            result = {"file_id": "f", "file_unique_id": "u", "file_path": "photos/1.jpg"}
        elif name in ("sendMessage", "sendDocument", "editMessageText", "editMessageReplyMarkup"):
            result = {"message_id": 50, "date": 0, "chat": {"id": ME, "type": "private"}}
            result["text"] = params.get("text", "x")
        return 200, json.dumps({"ok": True, "result": result}).encode()

    @property
    def texts(self):
        return [p["text"] for name, p in self.calls if name in ("sendMessage", "editMessageText")]


def card_page(sales=10):
    now = datetime.now(UTC)
    return CardPage(
        product_id="643506",
        name="Squirtle #68",
        set_name="Pokemon Team Rocket",
        collector_number="68",
        ungraded_estimate=Decimal("3.77"),
        estimate_currency="USD",
        transactions=tuple(
            Transaction(
                price=Decimal(i + 1),
                currency="USD",
                sale_date=date.today() - timedelta(days=i),
                condition="Not stated",
                is_graded=False,
                source="eBay",
                retrieved_at=now,
            )
            for i in range(sales)
        ),
    )


class Harness:
    def __init__(self, tmp_path, **settings):
        self.settings = Settings(
            _env_file=None,
            data_dir=tmp_path,
            telegram_bot_token="123:TEST",
            telegram_allowed_user_ids=str(ME),
            **settings,
        )
        self.telegram = FakeTelegram()
        self.page = card_page()
        self.lookups = []
        self.listing = ListingText("Squirtle 68 Pokemon TCG", "A Squirtle card.", "m")
        self.facts = []
        self.linker = None
        self.next_id = 1
        self.open()

    def open(self):
        self.store = Store(self.settings.data_dir / "app.db")
        self.bot = ListingBot(self.settings, self.store, self.lookup, self.write, self.link)
        builder = ApplicationBuilder().request(self.telegram).get_updates_request(FakeTelegram())
        self.app = build_application(self.settings, self.bot, builder)

    async def restart(self):
        await self.app.shutdown()
        self.store.close()
        self.open()
        await self.app.initialize()
        await self.bot.close_interrupted(self.app)

    async def lookup(self, ref):
        self.lookups.append(ref.url)
        if isinstance(self.page, Exception):
            raise self.page
        return self.page

    async def write(self, facts):
        self.facts.append(facts)
        if isinstance(self.listing, Exception):
            raise self.listing
        return self.listing

    async def link(self, photos):
        if self.linker is None:
            raise PhotoLinkError("No server.")
        return self.linker(photos)

    async def to_preview(self):
        await self.message(text=LINK)
        await self.tap("condition:1:lp")
        await self.photo()
        await self.photo()

    def excel(self, column, row=2):
        sheet = load_workbook(self.settings.data_dir / FILE_NAME)["Listings"]
        return sheet.cell(row, LISTING_COLUMNS.index(column) + 1).value

    async def _send(self, kind, body):
        self.next_id += 1
        update = Update.de_json({"update_id": self.next_id, kind: body}, self.app.bot)
        await self.app.process_update(update)

    async def message(self, user=ME, chat_type="private", **content):
        text = content.get("text", "")
        if text.startswith("/"):
            length = len(text.split()[0])
            content["entities"] = [{"type": "bot_command", "offset": 0, "length": length}]
        await self._send(
            "message",
            {
                "message_id": self.next_id,
                "date": 0,
                "chat": {"id": user, "type": chat_type},
                "from": {"id": user, "is_bot": False, "first_name": "U"},
                **content,
            },
        )

    async def tap(self, data, user=ME):
        await self._send(
            "callback_query",
            {
                "id": "q",
                "chat_instance": "c",
                "data": data,
                "from": {"id": user, "is_bot": False, "first_name": "U"},
                "message": {
                    "message_id": 50,
                    "date": 1,
                    "text": "x",
                    "chat": {"id": user, "type": "private"},
                },
            },
        )

    async def photo(self, size=100):
        photo = {"file_id": "f", "file_unique_id": "u", "width": 9, "height": 9, "file_size": size}
        await self.message(photo=[photo])

    def state(self, workflow_id=1):
        return self.store.get(workflow_id).state


@pytest.fixture
async def h(tmp_path):
    harness = Harness(tmp_path)
    await harness.app.initialize()
    yield harness
    await harness.app.shutdown()
    harness.store.close()


async def test_full_flow_from_link_to_approval(h, tmp_path):
    await h.message(text=LINK)
    result = next(t for t in h.telegram.texts if "Average" in t)
    assert "Average: $5.50" in result and "Median: $5.50" in result
    assert "Competitive: $5.23" in result
    assert "$3.77 (not an average of sales)" in result
    assert h.state() is State.AWAITING_CONDITION

    await h.tap("condition:1:lp")
    assert h.store.get(1).condition == "Lightly Played"
    assert "photo of the front" in h.telegram.texts[-1]

    await h.photo()
    assert "photo of the back" in h.telegram.texts[-1]
    await h.photo()
    preview = h.telegram.texts[-1]
    assert "Squirtle 68 Pokemon TCG" in preview and "Price: not set" in preview
    assert h.facts[0].condition == "Lightly Played"
    assert h.excel("Listing Status") == "On queue"
    assert h.excel("Card Name") == "Squirtle #68"
    assert (tmp_path / "images/1/front.jpg").read_bytes() == JPEG
    assert (tmp_path / "images/1/back.jpg").exists()

    await h.tap("approve:1:1")
    assert "Set a price first" in h.telegram.texts[-1]
    await h.tap("edit:1:price")
    await h.message(text="cheap")
    assert "such as 4.50" in h.telegram.texts[-1]
    await h.message(text="£4.5")
    assert "Price: £4.50" in h.telegram.texts[-1]
    assert h.excel("Actual Listing Price") == 4.5
    await h.tap("approve:1:2")
    assert h.state() is State.APPROVED
    assert "not on eBay" in h.telegram.texts[-1]
    assert h.excel("Listing Status") == "On queue"

    # A card waiting to be published must not block the next one.
    await h.message(text=LINK)
    assert h.state(2) is State.AWAITING_CONDITION


async def test_strangers_are_ignored(h):
    h.telegram.calls.clear()
    await h.message(user=STRANGER, text="/start")
    await h.message(user=STRANGER, text=LINK)
    await h.tap("condition:1:nm", user=STRANGER)
    assert h.telegram.calls == [] and h.lookups == []


async def test_group_chats_are_ignored(h):
    h.telegram.calls.clear()
    await h.message(chat_type="group", text=LINK)
    assert h.telegram.calls == [] and h.lookups == []


async def test_nobody_is_allowed_by_default(tmp_path):
    assert Settings(_env_file=None, data_dir=tmp_path).telegram_allowed_user_ids == frozenset()


async def test_invalid_link_starts_nothing(h):
    await h.message(text="https://example.com/game/pokemon-a/b")
    assert "www.pricecharting.com" in h.telegram.texts[-1]
    assert h.lookups == [] and h.store.unfinished(ME) == []


async def test_failed_lookup_can_be_retried_once_per_button(h):
    h.page = CardPageUnavailable("PriceCharting took too long to load.")
    await h.message(text=LINK)
    assert h.state() is State.FAILED
    assert "too long" in h.telegram.texts[-1]
    h.page = card_page()
    await h.tap("retry:1")
    assert h.state(2) is State.AWAITING_CONDITION
    await h.tap("retry:1")
    assert "isn't finished" in h.telegram.texts[-1]
    assert len(h.lookups) == 2


async def test_blocked_lookup_asks_for_the_price(h):
    h.page = CardPageBlocked("blocked")
    await h.message(text=LINK)
    assert h.lookups == [LINK]
    question = h.telegram.texts[-1]
    assert "Squirtle #68, Pokemon Team Rocket" in question and "What price" in question
    assert LINK in question
    # The question survives a restart, and a new link does not count as an answer.
    await h.restart()
    await h.message(text=LINK)
    assert "isn't finished" in h.telegram.texts[-1]
    await h.message(text="/queue")
    assert "needs a price" in h.telegram.texts[-1]
    await h.message(text="/status")
    assert "What price" in h.telegram.texts[-1]
    for wrong in ("cheap", "0", "-3", "4.505"):
        await h.message(text=wrong)
        assert "such as 4.50" in h.telegram.texts[-1]
    assert h.state() is State.AWAITING_PRICE

    await h.message(text="£4.50")
    assert h.state() is State.AWAITING_CONDITION and "What condition" in h.telegram.texts[-1]
    await h.tap("condition:1:nm")
    await h.photo()
    await h.photo()
    assert "Price: £4.50" in h.telegram.texts[-1]
    assert h.facts[0].name == "Squirtle #68" and h.facts[0].collector_number == "68"
    assert h.excel("Actual Listing Price") == 4.5
    assert h.excel("Suggested Listing Price") is None
    assert not h.excel("PriceCharting Product ID")
    # No price to set first: the first preview can be approved.
    await h.tap("approve:1:1")
    assert h.state() is State.APPROVED
    await h.message(text="/csv")
    [(_, content, _)] = h.telegram.files
    assert ",4.50,1," in content.decode().splitlines()[-1]


async def test_blocked_card_can_be_cancelled(h):
    h.page = CardPageBlocked("blocked")
    await h.message(text=LINK)
    await h.message(text="/cancel")
    assert h.state() is State.CANCELLED


async def test_blocked_id_link_asks_for_the_full_address(h):
    h.page = CardPageBlocked("blocked")
    await h.message(text="https://www.pricecharting.com/game/643506")
    assert "full address" in h.telegram.texts[-1]
    assert h.state() is State.FAILED


async def test_unexpected_error_does_not_block_new_links(h):
    h.page = RuntimeError("internal detail")
    await h.message(text=LINK)
    assert h.state() is State.FAILED
    assert "internal detail" not in " ".join(h.telegram.texts)
    h.page = card_page()
    await h.message(text=LINK)
    assert h.state(2) is State.AWAITING_CONDITION


async def test_card_without_sales_still_continues(h):
    h.page = card_page(sales=0)
    await h.message(text=LINK)
    assert any("no ungraded sales" in t for t in h.telegram.texts)
    assert h.state() is State.AWAITING_CONDITION


async def test_second_link_is_refused_while_a_card_is_waiting(h):
    await h.message(text=LINK)
    await h.message(text=LINK)
    assert "isn't finished" in h.telegram.texts[-1]
    assert len(h.lookups) == 1


async def test_condition_can_only_be_chosen_once(h):
    await h.message(text=LINK)
    await h.tap("condition:1:nm")
    await h.tap("condition:1:dmg")
    assert h.store.get(1).condition == "Near Mint"
    assert "out of date" in h.telegram.texts[-1]


async def test_bad_photos_are_rejected(h):
    await h.message(text=LINK)
    await h.photo()
    assert "not waiting for a photo" in h.telegram.texts[-1]
    await h.tap("condition:1:nm")
    await h.photo(size=MAX_PHOTO_BYTES + 1)
    assert "too large" in h.telegram.texts[-1]
    h.telegram.file = b"%PDF-1.7"
    await h.photo()
    assert "JPEG" in h.telegram.texts[-1]
    assert h.store.get(1).photo_sides == frozenset()


async def test_restart_keeps_a_waiting_card(h):
    await h.message(text=LINK)
    await h.tap("condition:1:mp")
    await h.photo()
    await h.restart()
    await h.message(text="/status")
    assert "photo of the back" in h.telegram.texts[-1]


async def test_restart_during_lookup_offers_a_retry(h):
    h.store.create_workflow(ME, ME, LINK)
    h.store.transition(1, State.RESEARCHING)
    await h.restart()
    assert h.state() is State.FAILED
    assert "restarted" in h.telegram.texts[-1]
    await h.tap("retry:1")
    assert h.state(2) is State.AWAITING_CONDITION


async def test_queue_cancel_and_stats(h):
    await h.message(text=LINK)
    await h.message(text="/queue")
    assert "1. Squirtle #68, Pokemon Team Rocket - needs a condition" in h.telegram.texts[-1]
    await h.message(text="/cancel 99")
    assert "Nothing to cancel" in h.telegram.texts[-1]
    await h.message(text="/cancel")
    assert h.state() is State.CANCELLED
    await h.message(text="/stats")
    assert "Cancelled: 1" in h.telegram.texts[-1]


async def test_pounds_are_shown_when_a_rate_is_set(tmp_path):
    harness = Harness(tmp_path, usd_to_gbp_rate="0.5")
    await harness.app.initialize()
    await harness.message(text=LINK)
    await harness.app.shutdown()
    harness.store.close()
    assert any("Average: $5.50 (about £2.75)" in t for t in harness.telegram.texts)


async def test_title_and_description_can_be_edited(h):
    await h.to_preview()
    await h.tap("edit:1:title")
    await h.message(text="x" * 81)
    assert "limit is 80" in h.telegram.texts[-1]
    await h.message(text="My own title")
    await h.tap("edit:1:description")
    await h.message(text="My own words.")
    assert "My own title" in h.telegram.texts[-1] and "My own words." in h.telegram.texts[-1]
    assert h.excel("eBay Title") == "My own title"


async def test_status_abandons_an_edit(h):
    await h.to_preview()
    await h.tap("edit:1:title")
    await h.message(text="/status")
    await h.message(text="hello")
    assert h.store.listing(1).title == "Squirtle 68 Pokemon TCG"


async def test_an_old_preview_cannot_be_approved(h):
    await h.to_preview()
    await h.tap("edit:1:price")
    await h.message(text="4.50")
    await h.tap("approve:1:1")
    assert h.state() is State.AWAITING_APPROVAL
    assert any("changed since" in t for t in h.telegram.texts)


async def test_approval_and_edits_happen_once(h):
    await h.to_preview()
    await h.tap("edit:1:price")
    await h.message(text="4.50")
    await h.tap("approve:1:2")
    for data in ("approve:1:2", "edit:1:price", "stop:1:"):
        await h.tap(data)
        assert "out of date" in h.telegram.texts[-1]
    assert h.state() is State.APPROVED


async def test_failed_writing_keeps_the_card_and_can_be_retried(h):
    h.listing = ListingError("No OpenRouter key is set.")
    await h.to_preview()
    assert "No OpenRouter key" in h.telegram.texts[-1]
    assert h.state() is State.GENERATING_LISTING
    await h.restart()
    await h.message(text="/queue")
    assert "listing not written yet" in h.telegram.texts[-1]
    h.listing = ListingText("T", "D", "m")
    await h.tap("write:1")
    assert h.state() is State.AWAITING_APPROVAL


async def test_edit_survives_a_restart(h):
    await h.to_preview()
    await h.tap("edit:1:price")
    await h.restart()
    await h.message(text="7")
    assert h.store.listing(1).price == Decimal("7.00")


async def test_cancelled_listing_is_marked_in_excel(h):
    await h.to_preview()
    await h.tap("stop:1:")
    assert h.state() is State.CANCELLED
    assert h.excel("Listing Status") == "Cancelled"


async def test_unusable_workbook_does_not_stop_the_card(h, tmp_path):
    (tmp_path / FILE_NAME).write_bytes(b"broken")
    await h.to_preview()
    assert any("could not be read" in t for t in h.telegram.texts)
    assert h.state() is State.AWAITING_APPROVAL
    (tmp_path / FILE_NAME).unlink()
    assert await h.bot.save_tracker() is None
    assert h.excel("Listing Status") == "On queue"


async def test_suggested_price_uses_the_exchange_rate(tmp_path):
    harness = Harness(tmp_path, usd_to_gbp_rate="0.5")
    await harness.app.initialize()
    await harness.to_preview()
    await harness.app.shutdown()
    listing = harness.store.listing(1)
    harness.store.close()
    assert listing.price == listing.suggested_price == Decimal("2.62")


# --- eBay CSV ---


async def approve(h):
    await h.to_preview()
    await h.message(text="/status")
    await h.tap("edit:1:price")
    await h.message(text="4.50")
    await h.tap("approve:1:2")
    assert h.state() is State.APPROVED


async def test_csv_has_approved_cards_once(h):
    await h.message(text="/csv")
    assert "No approved cards" in h.telegram.texts[-1]
    await approve(h)
    await h.message(text="/csv")
    [(name, content, _)] = h.telegram.files
    row = content.decode().splitlines()[-1]
    assert row.startswith("Draft,PKM-") and ",183454,Squirtle 68 Pokemon TCG,,4.50,1," in row
    assert (h.settings.data_dir / "ebay_uploads" / name).read_bytes() == content
    [caption] = [p["caption"] for call, p in h.telegram.calls if call == "sendDocument"]
    assert f"data/ebay_uploads/{name}" in caption
    assert "Lightly played (Excellent)" in h.telegram.texts[-1]
    await h.message(text="/queue")
    assert "in an eBay file" in h.telegram.texts[-1]

    await h.message(text="/csv")
    assert "already in a file" in h.telegram.texts[-1] and len(h.telegram.files) == 1
    await h.message(text="/csv 1")
    assert len(h.telegram.files) == 2
    await h.message(text="/cancel 1")
    assert "delete PKM-" in h.telegram.texts[-1]
    await h.message(text="/csv 1")
    assert "Not an approved card" in h.telegram.texts[-1] and len(h.telegram.files) == 2


async def test_csv_that_was_not_delivered_can_be_made_again(h):
    await approve(h)
    h.telegram.refuse_files = True
    await h.message(text="/csv")
    h.telegram.refuse_files = False
    await h.message(text="/csv")
    assert len(h.telegram.files) == 1


async def test_csv_leaves_out_unapproved_cards_and_reports_a_bad_template(h):
    await h.to_preview()
    await h.message(text="/csv")
    assert "No approved cards" in h.telegram.texts[-1]
    await h.tap("edit:1:price")
    await h.message(text="4.50")
    await h.tap("approve:1:2")
    (h.settings.data_dir / "ebay_draft_template.csv").write_text("a,b")
    await h.message(text="/csv")
    assert "no Action column" in h.telegram.texts[-1] and h.telegram.files == []


async def test_csv_has_photo_links_front_first(h):
    await approve(h)
    h.linker = lambda photos: {p: f"https://x.test/{p.name}" for p in photos}
    await h.message(text="/csv")
    [(_, content, _)] = h.telegram.files
    assert ",https://x.test/front.jpg|https://x.test/back.jpg," in content.decode()
    assert "check its two photos" in h.telegram.texts[-2]
    assert "Photos:" not in h.telegram.texts[-1]


async def test_csv_is_still_made_when_the_photo_server_fails(h):
    await approve(h)
    await h.message(text="/csv")
    [(_, content, _)] = h.telegram.files
    assert "http" not in content.decode().splitlines()[-1]
    assert any("No server." in text and "no photos" in text for text in h.telegram.texts)
    assert "add its photos" in h.telegram.texts[-2] and "Photos:" in h.telegram.texts[-1]


FRONT, BACK = "https://i.test/front.jpg", "https://i.test/back.jpg"


async def test_csv_uses_pasted_photo_links(h, monkeypatch):
    checked = []

    async def check(links):
        checked.extend(links)

    monkeypatch.setattr("app.telegram_bot.check_links", check)
    await approve(h)
    await h.message(text=f"/csv 1 {FRONT} {BACK}")
    [(_, content, _)] = h.telegram.files
    assert f",{FRONT}|{BACK}," in content.decode()
    assert checked == [FRONT, BACK]
    assert "check its two photos" in h.telegram.texts[-2]


@pytest.mark.parametrize("args", [f"{FRONT} {BACK}", f"1 {FRONT}", f"1 2 {FRONT} {BACK}"])
async def test_csv_with_unclear_photo_links_makes_no_file(h, args):
    await approve(h)
    await h.message(text=f"/csv {args}")
    assert "one card number" in h.telegram.texts[-1] and h.telegram.files == []


async def test_csv_with_a_bad_photo_link_makes_no_file(h, monkeypatch):
    async def check(_):
        raise PhotoLinkError("Link 1 doesn't open.")

    monkeypatch.setattr("app.telegram_bot.check_links", check)
    await approve(h)
    await h.message(text=f"/csv 1 {FRONT} {BACK}")
    assert "No file was made" in h.telegram.texts[-1] and h.telegram.files == []
    await h.message(text="/queue")
    assert "in an eBay file" not in h.telegram.texts[-1]
