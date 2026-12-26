from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.models import Transaction

VALID = {
    "price": Decimal("12.50"),
    "currency": "GBP",
    "sale_date": date(2026, 12, 1),
    "condition": "Near Mint",
    "is_graded": False,
    "source": "manual",
    "retrieved_at": datetime(2026, 12, 2, tzinfo=UTC),
}


def test_valid_transaction_keeps_exact_price():
    transaction = Transaction(**VALID)
    assert str(transaction.price) == "12.50"
    assert transaction.title is None and transaction.url is None


def test_sale_today_is_accepted():
    Transaction(**VALID | {"sale_date": date.today()})


def test_is_immutable():
    with pytest.raises(ValidationError):
        Transaction(**VALID).price = Decimal("1")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("price", 12.5),
        ("price", Decimal("0")),
        ("price", Decimal("-1")),
        ("price", Decimal("NaN")),
        ("price", Decimal("sNaN")),
        ("price", Decimal("Infinity")),
        ("currency", "gbp"),
        ("currency", "GB"),
        ("currency", "GBP\n"),
        ("currency", "£"),
        ("sale_date", date.today() + timedelta(days=1)),
        ("sale_date", datetime(2026, 12, 1, 10, 30)),
        ("condition", "  "),
        ("is_graded", "no"),
        ("source", ""),
        ("retrieved_at", datetime(2026, 12, 2)),
    ],
)
def test_invalid_values_rejected(field, value):
    with pytest.raises(ValidationError) as exc:
        Transaction(**VALID | {field: value})
    assert exc.value.errors()[0]["loc"] == (field,)
