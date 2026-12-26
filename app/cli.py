"""Phase 1 demo: look up one card and show which sales data is really available.

    python -m app.cli <PriceCharting URL> [--sales sales.txt] [--mock]
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path

from app.config import Settings
from app.domain.models import Transaction
from app.domain.pricecharting_url import InvalidPriceChartingUrl, parse_pricecharting_url
from app.integrations.pricecharting import (
    AmbiguousProduct,
    CardProduct,
    PriceChartingClient,
    PriceChartingError,
)
from app.integrations.pricecharting_mock import MOCK_TOKEN, mock_transport
from app.logging_config import configure_logging
from app.sales.provider import (
    ManualSalesParseError,
    ManualSalesProvider,
    SalesHistoryProvider,
    SalesResult,
    UnavailableSalesProvider,
    parse_manual_sales,
)

MOCK_BANNER = "*** MOCK DATA: invented card and prices. PriceCharting was not contacted. ***"


async def research(url: str, sales: list[Transaction] | None, *, mock: bool) -> str:
    ref = parse_pricecharting_url(url)
    settings = Settings()
    if mock:
        client = PriceChartingClient(MOCK_TOKEN, transport=mock_transport())
    else:
        configure_logging(settings)
        token = settings.pricecharting_api_token
        client = PriceChartingClient(
            token.get_secret_value() if token else None,
            timeout_seconds=settings.pricecharting_timeout_seconds,
        )
    async with client:
        card = await client.resolve(ref)

    provider: SalesHistoryProvider = UnavailableSalesProvider()
    if sales is not None:
        provider = ManualSalesProvider()
        provider.add_transactions(card.product_id, sales)
    result = await provider.get_recent_ungraded_sales(card.product_id)
    return _report(card, result, mock=mock)


def _report(card: CardProduct, sales: SalesResult, *, mock: bool) -> str:
    if card.ungraded_estimate is None:
        estimate = "not available"
    else:
        estimate = f"{card.ungraded_estimate:.2f} {card.estimate_currency}"
    lines = [MOCK_BANNER] if mock else []
    lines += [
        f"Card:              {card.name}",
        f"Set:               {card.set_name}",
        f"Collector number:  {card.collector_number or 'not found'}",
        f"Product ID:        {card.product_id}",
        f"Ungraded estimate: {estimate} (PriceCharting's estimate, not an average of sales)",
        "",
        f"Recent ungraded sales: {sales.status.upper()} - {sales.reason}",
    ]
    lines += [
        f"  {t.sale_date}  {t.price:>10.2f} {t.currency}  {t.condition}  [{t.source}]"
        for t in sales.transactions
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Look up one card.")
    parser.add_argument("url", help="PriceCharting card link")
    parser.add_argument(
        "--sales",
        type=Path,
        metavar="FILE",
        help="your own sales records, one per line: YYYY-MM-DD, price, currency, condition",
    )
    parser.add_argument("--mock", action="store_true", help="use invented data, no network")
    args = parser.parse_args(argv)

    # Card names can hold characters that a Windows console code page lacks.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(errors="replace")

    try:
        sales = (
            parse_manual_sales(args.sales.read_text(encoding="utf-8-sig")) if args.sales else None
        )
        print(asyncio.run(research(args.url, sales, mock=args.mock)))
    except AmbiguousProduct as exc:
        print(exc, file=sys.stderr)
        for c in exc.candidates:
            print(
                f"  {c.name} | {c.set_name} | https://www.pricecharting.com/game/{c.product_id}",
                file=sys.stderr,
            )
        return 1
    except ManualSalesParseError as exc:
        print(f"The sales file has errors, so nothing was used:\n{exc}", file=sys.stderr)
        return 1
    except (InvalidPriceChartingUrl, PriceChartingError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Could not read the sales file: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
