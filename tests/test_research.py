"""Page parsing, Obscura handling, pricing and storage."""

import sys
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domain.models import Transaction
from app.domain.pricecharting_url import parse_pricecharting_url
from app.integrations.pricecharting_page import (
    NOT_STATED,
    CardPageBlocked,
    CardPageError,
    CardPageUnavailable,
    ObscuraCardSource,
    card_from_link,
    condition_from_title,
    parse_card_page,
)
from app.pricing import MixedCurrencies, NoValidSales, calculate_pricing
from app.store import InvalidTransition, State, Store

REF = parse_pricecharting_url("https://www.pricecharting.com/game/pokemon-base-set/testmon-1")


def row(price="$1.50", day="2026-12-01", title="Testmon 1/10 NM [eBay]"):
    return f"""<tr id="ebay-1"><td class="date">{day}</td><td class="image">x</td>
      <td class="title"><a href="https://www.ebay.co.uk/itm/1?campid=9">{title[:-7]}</a>
      {title[-6:]}</td>
      <td class="numeric"><span class="js-price">{price}</span></td>
      <td class="numeric listed-price"> </td></tr>"""


def page(rows=None, set_name="Pokemon Base Set", section="completed-auctions-used", count=1):
    rows = row() if rows is None else rows
    return f"""<h1 id="product_name" title="42"> Testmon #1
      <a href="/console/x"> {set_name} <img src="x"></a></h1>
      <table><tr><td id="used_price"><span class="price js-price"> $3.77 </span>
      <span class="change">+<span class="js-price">$0.88</span></span></td></tr></table>
      <div class="tab {section} available">Ungraded</div>
      <select><option value="{section}">Ungraded ({count})</option></select>
      <div class="{section}"><table><thead><tr><th>Date</th></tr></thead>
      <tbody>{rows}</tbody></table></div>
      <div class="completed-auctions-graded"><table><tbody>
      {row(price="$900.00", title="Testmon PSA 9 [eBay]")}</tbody></table></div>
      <table><tr><td itemprop="model-number"> #1 </td></tr></table>"""


def sale(price, day=1, currency="USD", graded=False):
    return Transaction(
        price=Decimal(price),
        currency=currency,
        sale_date=date(2026, 12, day),
        condition="Not stated",
        is_graded=graded,
        source="eBay",
        retrieved_at=datetime.now(UTC),
    )


# --- page parsing ---


def test_page_is_read_without_graded_tabs():
    card = parse_card_page(page(row() + row(price="$1,234.00")))
    assert (card.product_id, card.name, card.set_name) == ("42", "Testmon #1", "Pokemon Base Set")
    assert card.collector_number == "1"
    assert card.ungraded_estimate == Decimal("3.77")
    assert [t.price for t in card.transactions] == [Decimal("1.50"), Decimal("1234.00")]
    first = card.transactions[0]
    assert (first.source, first.condition) == ("eBay", "Near Mint")
    assert first.url == "https://www.ebay.co.uk/itm/1"


@pytest.mark.parametrize(
    "html",
    [
        "<html><h1>Search results</h1></html>",
        page(set_name="Super Nintendo"),
        page(section="completed-auctions-renamed"),
        page(rows="", count=60),
        page(row(price="£1.50")),
        page(row(price="")),
        page(row(day="yesterday")),
        page(row(title="Testmon with no source at end")),
    ],
)
def test_unexpected_pages_give_an_error_not_a_price(html):
    with pytest.raises(CardPageError):
        parse_card_page(html)


def test_page_with_no_sales():
    assert parse_card_page(page("", count=0)).transactions == ()


@pytest.mark.parametrize(
    ("title", "condition"),
    [
        ("Squirtle 68/82 NM/M", "Near Mint"),
        ("Squirtle Lightly Played", "Lightly Played"),
        ("Squirtle Common EN 50HP", NOT_STATED),
        ("Squirtle Common 50 HP MP", "Moderately Played"),
        ("Squirtle Vintage HP", "Heavily Played"),
        ("Squirtle NM-LP", NOT_STATED),
        ("Squirtle", NOT_STATED),
    ],
)
def test_condition_from_title(title, condition):
    assert condition_from_title(title) == condition


# --- Obscura ---


async def test_card_pages_are_always_loaded_with_obscura(monkeypatch):
    commands = []

    class Process:
        returncode = 0

        async def communicate(self):
            return b"<title>Just a moment...</title><h1>www.pricecharting.com</h1>", b""

    async def run(*command, **_):
        commands.append(command)
        return Process()

    monkeypatch.setattr("asyncio.create_subprocess_exec", run)
    with pytest.raises(CardPageBlocked, match="blocking automatic lookups"):
        await ObscuraCardSource()(REF)
    # Once only: a blocked lookup is not repeated.
    assert commands == [
        ("obscura", "fetch", REF.url, "--dump", "html", "--quiet", "--timeout", "30")
    ]


@pytest.mark.parametrize(
    ("path", "name", "set_name", "number"),
    [
        ("pokemon-base-set/metapod-54", "Metapod #54", "Pokemon Base Set", "54"),
        ("pokemon-jungle/pikachu-1st-edition-60", "Pikachu 1st Edition #60", "Pokemon Jungle", "60"),
        ("pokemon-base-set/farfetch%27d-27", "Farfetch'd #27", "Pokemon Base Set", "27"),
        ("pokemon-x/charizard-vmax-tg05", "Charizard VMAX #TG05", "Pokemon X", "TG05"),
        ("pokemon-promo/porygon2", "Porygon2", "Pokemon Promo", None),
        ("pokemon-promo/ancient-mew", "Ancient Mew", "Pokemon Promo", None),
    ],
)
def test_card_is_named_from_its_link(path, name, set_name, number):
    ref = parse_pricecharting_url(f"https://www.pricecharting.com/game/{path}")
    card = card_from_link(ref)
    assert (card.name, card.set_name, card.collector_number) == (name, set_name, number)
    assert card.transactions == () and card.ungraded_estimate is None
    assert not card.product_id.isdigit()


def test_id_link_does_not_name_a_card():
    assert card_from_link(parse_pricecharting_url("https://www.pricecharting.com/game/123")) is None


async def test_missing_obscura_is_explained():
    with pytest.raises(CardPageError, match="not installed"):
        await ObscuraCardSource("no-such-program-here")(REF)


async def test_failed_load_is_an_error():
    # Python rejects these arguments, so it stands in for a failing Obscura.
    with pytest.raises(CardPageUnavailable):
        await ObscuraCardSource(sys.executable)._load(REF.url)


async def test_failed_load_is_tried_once_more(monkeypatch):
    source, results = ObscuraCardSource(), [CardPageUnavailable("slow"), page()]

    async def load(_):
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def no_wait(_):
        pass

    monkeypatch.setattr(source, "_load", load)
    monkeypatch.setattr("app.integrations.pricecharting_page.asyncio.sleep", no_wait)
    assert (await source(REF)).name == "Testmon #1"


# --- pricing ---


def test_known_ten_sales():
    prices = ["0.50", "3.99", "6.14", "5.90", "9.99", "4.99", "2.55", "3.79", "2.38", "2.41"]
    older = [sale("500", day=1)]
    pricing = calculate_pricing(
        older + [sale(p, day=20) for p in prices], today=date(2026, 12, 23)
    )
    assert pricing.count == 10
    assert pricing.average == pricing.market == Decimal("4.26")
    assert pricing.median == Decimal("3.89")
    assert pricing.competitive == Decimal("3.70")
    assert pricing.premium == Decimal("4.08")
    assert (pricing.minimum, pricing.maximum) == (Decimal("0.50"), Decimal("9.99"))
    assert pricing.days_since_newest == 3


def test_outliers_are_reported_but_still_counted():
    pricing = calculate_pricing([sale(p) for p in ("10", "10", "11", "11", "100")])
    assert pricing.outliers == (Decimal("100"),)
    assert pricing.average == Decimal("28.40")


def test_graded_sales_are_left_out():
    assert calculate_pricing([sale("5"), sale("900", graded=True)]).average == Decimal("5.00")


def test_single_sale_has_no_deviation():
    assert calculate_pricing([sale("5")]).standard_deviation is None


def test_unusable_sales():
    with pytest.raises(NoValidSales):
        calculate_pricing([sale("5", graded=True)])
    with pytest.raises(MixedCurrencies):
        calculate_pricing([sale("5"), sale("5", currency="GBP")])


# --- storage ---


def test_research_survives_reopening(tmp_path):
    path = tmp_path / "db" / "app.db"
    store = Store(path)
    store.create_workflow(1, 1, REF.url)
    store.transition(1, State.RESEARCHING)
    card = parse_card_page(page())
    store.save_research(1, card)
    store.close()

    store = Store(path)
    assert store.get(1).state is State.PRICING_COMPLETE
    assert store.transactions(1) == list(card.transactions)
    events = store._db.execute("SELECT to_state FROM workflow_events ORDER BY id").fetchall()
    assert [e[0] for e in events] == ["RECEIVED", "RESEARCHING", "PRICING_COMPLETE"]
    store.close()


def test_states_cannot_be_skipped():
    store = Store(":memory:")
    store.create_workflow(1, 1, REF.url)
    with pytest.raises(InvalidTransition):
        store.transition(1, State.PUBLISHED)
    store.transition(1, State.CANCELLED)
    with pytest.raises(InvalidTransition):
        store.transition(1, State.RESEARCHING)
    assert store.for_user(1, user_id=2) is None
    store.close()
