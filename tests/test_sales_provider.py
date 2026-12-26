from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from app.domain.models import Transaction
from app.sales.provider import (
    ManualSalesParseError,
    ManualSalesProvider,
    SalesResult,
    SalesStatus,
    UnavailableSalesProvider,
    is_graded_condition,
    parse_manual_sales,
)


def sale(day: int, *, graded: bool = False) -> Transaction:
    return Transaction(
        price=Decimal("10.00"),
        currency="GBP",
        sale_date=date(2026, 11, day),
        condition="PSA 9" if graded else "Near Mint",
        is_graded=graded,
        source="manual",
        retrieved_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


async def test_unavailable_provider_explains_itself():
    result = await UnavailableSalesProvider("No API for this.").get_recent_ungraded_sales("1")
    assert result == SalesResult(SalesStatus.UNAVAILABLE, (), "No API for this.", "unavailable")


@pytest.mark.parametrize(
    ("status", "transactions", "reason"),
    [
        (SalesStatus.AVAILABLE, (), "x"),
        (SalesStatus.PARTIAL, (), "x"),
        (SalesStatus.UNAVAILABLE, (sale(1),), "x"),
        (SalesStatus.UNAVAILABLE, (), " "),
    ],
)
def test_contradictory_results_cannot_be_built(status, transactions, reason):
    with pytest.raises(ValueError):
        SalesResult(status, transactions, reason, "p")


async def test_manual_returns_newest_ungraded_up_to_limit():
    provider = ManualSalesProvider()
    provider.add_transactions("1", [sale(d) for d in (3, 12, 1, 7, 5, 11, 2, 9, 4, 8, 6, 10)])
    provider.add_transactions("1", [sale(20, graded=True)])
    result = await provider.get_recent_ungraded_sales("1")
    assert result.status is SalesStatus.AVAILABLE
    assert [t.sale_date.day for t in result.transactions] == list(range(12, 2, -1))


async def test_manual_partial_when_fewer_than_limit():
    provider = ManualSalesProvider()
    provider.add_transactions("1", [sale(1), sale(2), sale(3, graded=True)])
    result = await provider.get_recent_ungraded_sales("1")
    assert result.status is SalesStatus.PARTIAL
    assert len(result.transactions) == 2
    assert "2 of 10" in result.reason


async def test_manual_unavailable_when_none_or_only_graded():
    provider = ManualSalesProvider()
    provider.add_transactions("graded", [sale(1, graded=True)])
    for product_id in ("graded", "unknown"):
        result = await provider.get_recent_ungraded_sales(product_id)
        assert result.status is SalesStatus.UNAVAILABLE
        assert result.transactions == ()


async def test_manual_rejects_bad_arguments():
    provider = ManualSalesProvider()
    with pytest.raises(ValueError):
        await provider.get_recent_ungraded_sales("1", limit=0)
    with pytest.raises(ValueError):
        provider.add_transactions(" ", [sale(1)])


def test_parse_valid_lines():
    now = datetime(2026, 12, 20, tzinfo=UTC)
    text = "2026-12-01, 12.50, GBP, Near Mint\n\n2026-11-30,9,usd,PSA 10\r\n2026-11-29, 8.00, GBP, LP, small crease"
    first, second, third = parse_manual_sales(text, source="telegram", retrieved_at=now)
    assert first == Transaction(
        price=Decimal("12.50"),
        currency="GBP",
        sale_date=date(2026, 12, 1),
        condition="Near Mint",
        is_graded=False,
        source="telegram",
        retrieved_at=now,
    )
    assert (second.currency, second.is_graded) == ("USD", True)
    assert third.condition == "LP, small crease"


def test_parse_reports_every_bad_line_and_accepts_nothing():
    text = "\n".join(
        [
            "2026-12-01, 12.50, GBP, Near Mint",
            "01/12/2026, 12.50, GBP, Near Mint",
            "2026-02-30, 12.50, GBP, Near Mint",
            "2026-12-01, £12.50, GBP, Near Mint",
            "2026-12-01, 1,250.00, GBP, Near Mint",
            "2026-12-01, 1e3, GBP, Near Mint",
            "2026-12-01, 0, GBP, Near Mint",
            "2026-12-01, 12.50, pounds, Near Mint",
            "2026-12-01, 12.50, GBP",
            "9999-12-01, 12.50, GBP, Near Mint",
        ]
    )
    with pytest.raises(ManualSalesParseError) as exc:
        parse_manual_sales(text)
    assert [e.line_number for e in exc.value.errors] == list(range(2, 11))
    assert "Line 2: date must be YYYY-MM-DD" in str(exc.value)
    assert "sale date is in the future" in exc.value.errors[-1].message


def test_parse_empty_input_is_an_error():
    with pytest.raises(ManualSalesParseError, match="no sales"):
        parse_manual_sales(" \n ")


@pytest.mark.parametrize(
    "condition",
    ["PSA 10", "psa10", "BGS 9.5", "CGC-9", "ACE 10", "TAG 9", "Grade 9", "Graded", "Slabbed", "Gem Mint"],
)
def test_graded_conditions(condition):
    assert is_graded_condition(condition)


@pytest.mark.parametrize(
    "condition",
    ["Near Mint", "Ungraded", "Not graded", "Non-graded", "Ace Spec LP", "Tag Team NM", "Upgraded sleeve"],
)
def test_ungraded_conditions(condition):
    assert not is_graded_condition(condition)
