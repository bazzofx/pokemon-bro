import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from pydantic import ValidationError

from app.domain.models import Transaction


class SalesStatus(StrEnum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class SalesResult:
    status: SalesStatus
    transactions: tuple[Transaction, ...]
    reason: str
    provider: str

    def __post_init__(self) -> None:
        if (self.status is SalesStatus.UNAVAILABLE) == bool(self.transactions):
            raise ValueError("transactions must be empty exactly when the status is UNAVAILABLE")
        if not self.reason.strip():
            raise ValueError("a reason is required")


class SalesHistoryProvider(Protocol):
    @property
    def name(self) -> str: ...

    async def get_recent_ungraded_sales(self, product_id: str, limit: int = 10) -> SalesResult: ...


class UnavailableSalesProvider:
    """Used while no authorised source of individual sales exists."""

    name = "unavailable"

    def __init__(
        self, reason: str = "No authorised source of individual sales history is configured."
    ) -> None:
        self._reason = reason

    async def get_recent_ungraded_sales(self, product_id: str, limit: int = 10) -> SalesResult:
        return SalesResult(SalesStatus.UNAVAILABLE, (), self._reason, self.name)


class ManualSalesProvider:
    """Sales typed in by the user. Held in memory, so lost on restart."""

    name = "manual"

    def __init__(self) -> None:
        self._sales: defaultdict[str, list[Transaction]] = defaultdict(list)

    def add_transactions(self, product_id: str, transactions: Iterable[Transaction]) -> None:
        if not product_id.strip():
            raise ValueError("product_id is required")
        self._sales[product_id].extend(transactions)

    async def get_recent_ungraded_sales(self, product_id: str, limit: int = 10) -> SalesResult:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        ungraded = [t for t in self._sales.get(product_id, ()) if not t.is_graded]
        ungraded.sort(key=lambda t: t.sale_date, reverse=True)
        found = tuple(ungraded[:limit])
        if not found:
            status, reason = SalesStatus.UNAVAILABLE, "No ungraded sales have been entered."
        elif len(found) < limit:
            status = SalesStatus.PARTIAL
            reason = f"Only {len(found)} of {limit} requested ungraded sales have been entered."
        else:
            status, reason = SalesStatus.AVAILABLE, f"{limit} manually entered ungraded sales."
        return SalesResult(status, found, reason, self.name)


@dataclass(frozen=True)
class LineError:
    line_number: int
    message: str


class ManualSalesParseError(ValueError):
    def __init__(self, errors: Iterable[LineError]) -> None:
        self.errors = tuple(errors)
        super().__init__("\n".join(f"Line {e.line_number}: {e.message}" for e in self.errors))


# Errs towards graded: wrongly excluding a sale costs one data point, while wrongly
# including a slab distorts the price. ACE, TAG and similar are also ordinary card
# words ("Tag Team"), so they count only when followed by a grade.
_GRADED = re.compile(
    r"""\b(?:PSA|BGS|BVG|BCCG|CGC|SGC|Beckett)(?![a-z])
      | \b(?:ACE|TAG|AGS|GMA|HGA|PCA|CCC|Grade)[\s:-]*\d
      | (?<!not\ )(?<!non-)(?<!non\ )\bgraded\b
      | \bslab
      | \bgem[\s-]*(?:mint|mt)\b""",
    re.IGNORECASE | re.VERBOSE,
)


def is_graded_condition(condition: str) -> bool:
    return _GRADED.search(condition) is not None


def parse_manual_sales(
    text: str, *, source: str = "manual", retrieved_at: datetime | None = None
) -> list[Transaction]:
    """Parse `YYYY-MM-DD, price, currency, condition` lines, skipping blank ones.

    All or nothing: any bad line raises ManualSalesParseError listing every bad line.
    """
    retrieved_at = retrieved_at or datetime.now(UTC)
    transactions: list[Transaction] = []
    errors: list[LineError] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            transactions.append(_parse_line(line, source, retrieved_at))
        except ValidationError as exc:
            messages = (f"{e['loc'][0]}: {e['msg']}" for e in exc.errors())
            errors.append(LineError(number, "; ".join(messages)))
        except ValueError as exc:
            errors.append(LineError(number, str(exc)))
    if not transactions and not errors:
        errors.append(LineError(1, "no sales were entered"))
    if errors:
        raise ManualSalesParseError(errors)
    return transactions


def _parse_line(line: str, source: str, retrieved_at: datetime) -> Transaction:
    fields = [field.strip() for field in line.split(",", 3)]
    if len(fields) != 4 or not all(fields):
        raise ValueError("expected: date, price, currency, condition")
    raw_date, raw_price, currency, condition = fields
    # The patterns are narrower than date.fromisoformat and Decimal, which also
    # accept forms such as 2026-W48-1, 1e3 and 1_000.
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw_date):
        raise ValueError("date must be YYYY-MM-DD")
    if not re.fullmatch(r"[0-9]+(\.[0-9]{1,2})?", raw_price):
        raise ValueError("price must be a plain number such as 12.50")
    if not re.fullmatch(r"[A-Za-z]{3}", currency):
        raise ValueError("currency must be a three-letter code such as GBP")
    try:
        sale_date = date.fromisoformat(raw_date)
    except ValueError:
        raise ValueError("date does not exist") from None
    return Transaction(
        price=Decimal(raw_price),
        currency=currency.upper(),
        sale_date=sale_date,
        condition=condition,
        is_graded=is_graded_condition(condition),
        source=source,
        retrieved_at=retrieved_at,
    )
