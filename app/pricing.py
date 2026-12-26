"""Price statistics and suggestions from actual sales."""

import statistics
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from app.domain.models import Transaction

_PENNY = Decimal("0.01")


class NoValidSales(ValueError):
    pass


class MixedCurrencies(ValueError):
    pass


@dataclass(frozen=True)
class Pricing:
    currency: str
    count: int
    average: Decimal
    median: Decimal
    minimum: Decimal
    maximum: Decimal
    # None for a single sale.
    standard_deviation: Decimal | None
    oldest_sale: date
    newest_sale: date
    days_since_newest: int
    # Reported, not removed: the averages include them.
    outliers: tuple[Decimal, ...]
    competitive: Decimal
    market: Decimal
    premium: Decimal


def to_pennies(value: Decimal) -> Decimal:
    return value.quantize(_PENNY, rounding=ROUND_HALF_UP)


def newest_ungraded(transactions: Iterable[Transaction], limit: int = 10) -> list[Transaction]:
    """The sales that prices are based on. Same-day sales keep the order they came in."""
    ungraded = [t for t in transactions if not t.is_graded]
    return sorted(ungraded, key=lambda t: t.sale_date, reverse=True)[:limit]


def calculate_pricing(
    transactions: Iterable[Transaction],
    *,
    limit: int = 10,
    competitive_multiplier: Decimal = Decimal("0.95"),
    premium_multiplier: Decimal = Decimal("1.05"),
    today: date | None = None,
) -> Pricing:
    ungraded = [t for t in transactions if not t.is_graded]
    if not ungraded:
        raise NoValidSales("There are no ungraded sales to price from.")
    currencies = {t.currency for t in ungraded}
    if len(currencies) > 1:
        raise MixedCurrencies(f"Sales are in different currencies: {', '.join(sorted(currencies))}.")

    used = newest_ungraded(ungraded, limit)
    prices = [t.price for t in used]
    average = statistics.mean(prices)
    median = statistics.median(prices)
    return Pricing(
        currency=currencies.pop(),
        count=len(used),
        average=to_pennies(average),
        median=to_pennies(median),
        minimum=min(prices),
        maximum=max(prices),
        standard_deviation=to_pennies(statistics.stdev(prices)) if len(prices) > 1 else None,
        oldest_sale=used[-1].sale_date,
        newest_sale=used[0].sale_date,
        days_since_newest=((today or date.today()) - used[0].sale_date).days,
        outliers=_outliers(prices),
        competitive=to_pennies(median * competitive_multiplier),
        market=to_pennies(average),
        premium=to_pennies(median * premium_multiplier),
    )


def _outliers(prices: list[Decimal]) -> tuple[Decimal, ...]:
    """Prices more than 1.5 interquartile ranges outside the middle half."""
    if len(prices) < 4:
        return ()
    low, _, high = statistics.quantiles(prices, n=4, method="inclusive")
    margin = (high - low) * Decimal("1.5")
    return tuple(p for p in prices if p < low - margin or p > high + margin)
