"""Read a card and its sold listings from its PriceCharting page, using Obscura.

This reads the public page layout, which can change without notice. Anything that
does not look as expected raises CardPageError: no price is better than a wrong one.
"""

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag
from pydantic import ValidationError

from app.domain.models import Transaction
from app.domain.pricecharting_url import PriceChartingRef
from app.sales.provider import is_graded_condition

logger = logging.getLogger(__name__)

NOT_STATED = "Not stated"
_LAYOUT_CHANGED = "The PriceCharting page was not laid out as expected, so no prices were read."
_PRICE = re.compile(r"\$([0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)\.([0-9]{2})")
_SOURCE = re.compile(r"^(.*?)\s*\[([^\[\]]+)\]$", re.DOTALL)

_CONDITIONS = {
    "Near Mint": re.compile(r"\bnear[\s-]*mint\b|\bNM\b", re.IGNORECASE),
    "Lightly Played": re.compile(r"\blight(?:ly)?[\s-]*played\b|\bLP\b", re.IGNORECASE),
    "Moderately Played": re.compile(r"\bmoderate(?:ly)?[\s-]*played\b|\bMP\b", re.IGNORECASE),
    # "50HP" and "50 HP" are the Pokemon's hit points, not Heavily Played.
    "Heavily Played": re.compile(
        r"\bheav(?:y|ily)[\s-]*played\b|(?<!\d)(?<!\d\s)\bHP\b", re.IGNORECASE
    ),
    "Damaged": re.compile(r"\bdamaged\b|\bDMG\b", re.IGNORECASE),
}


class CardPageError(Exception):
    """The message is safe to show to the user."""


class CardPageUnavailable(CardPageError):
    """Loading failed in a way that may work on another try."""


class CardPageBlocked(CardPageError):
    """The site showed a bot check instead of the page."""


@dataclass(frozen=True)
class CardPage:
    product_id: str
    name: str
    set_name: str
    collector_number: str | None
    # PriceCharting's own estimate, NOT an average of actual sales.
    ungraded_estimate: Decimal | None
    estimate_currency: str
    # Newest first, as on the page.
    transactions: tuple[Transaction, ...]


class ObscuraCardSource:
    def __init__(self, executable: str = "obscura", timeout_seconds: int = 30) -> None:
        self._executable = executable
        self._timeout = timeout_seconds

    async def __call__(self, ref: PriceChartingRef) -> CardPage:
        try:
            html = await self._load(ref.url)
        except CardPageUnavailable:
            logger.warning("Loading %s failed; trying once more", ref.url)
            await asyncio.sleep(2)
            html = await self._load(ref.url)
        return await asyncio.to_thread(parse_card_page, html)

    async def _load(self, url: str) -> str:
        # No shell is involved, and the URL was rebuilt by parse_pricecharting_url.
        command = [self._executable, "fetch", url, "--dump", "html", "--quiet"]
        command += ["--timeout", str(self._timeout)]
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            logger.exception("Could not start Obscura")
            raise CardPageError("The page reader (Obscura) is not installed.") from None
        try:
            async with asyncio.timeout(self._timeout + 10):
                stdout, stderr = await process.communicate()
        except TimeoutError:
            raise CardPageUnavailable("PriceCharting took too long to load.") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode != 0 or not stdout.strip():
            detail = stderr.decode("utf-8", "replace").strip()[-500:]
            logger.warning("Obscura exited with %s: %s", process.returncode, detail)
            raise CardPageUnavailable("The PriceCharting page could not be loaded.")
        return stdout.decode("utf-8", "replace")


def card_from_link(ref: PriceChartingRef) -> CardPage | None:
    """The card as its link names it, without prices, or None for a link that is only an ID."""
    if ref.set_slug is None or ref.card_slug is None:
        return None
    words = ref.card_slug.split("-")
    number = words.pop().upper() if len(words) > 1 and re.search(r"\d", words[-1]) else None
    name = _words(words)
    return CardPage(
        # Never a number, so it cannot be mistaken for PriceCharting's own ID.
        product_id=f"{ref.set_slug}/{ref.card_slug}",
        name=f"{name} #{number}" if number else name,
        set_name=_words(ref.set_slug.split("-")),
        collector_number=number,
        ungraded_estimate=None,
        estimate_currency="USD",
        transactions=(),
    )


def _words(words: list[str]) -> str:
    capitals = ("gx", "v", "vmax", "vstar")
    return " ".join(w.upper() if w in capitals else w[:1].upper() + w[1:] for w in words if w)


def condition_from_title(title: str) -> str:
    """Return a condition only when the title names exactly one."""
    found = [name for name, pattern in _CONDITIONS.items() if pattern.search(title)]
    return found[0] if len(found) == 1 else NOT_STATED


def parse_card_page(html: str) -> CardPage:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("h1#product_name")
    if heading is None:
        # Cloudflare's bot check. Trying again soon would not help, so this is not retried.
        if _text(soup.title) == "Just a moment...":
            logger.warning("PriceCharting answered with a bot check instead of the card page")
            raise CardPageBlocked(
                "PriceCharting is blocking automatic lookups right now. Your link may be fine. "
                "Please wait before trying again."
            )
        raise CardPageError("That link did not open a card page on PriceCharting.")

    set_link = heading.find("a")
    product_id = str(heading.get("title") or "")
    set_name = _text(set_link)
    name = " ".join("".join(heading.find_all(string=True, recursive=False)).split())
    if not name or not set_name or not re.fullmatch(r"[0-9]{1,12}", product_id):
        raise CardPageError(_LAYOUT_CHANGED)
    if not re.match(r"pok[eé]mon\b", set_name, re.IGNORECASE):
        raise CardPageError(f"{name} ({set_name}) is not a Pokémon card.")

    number = _text(soup.select_one('td[itemprop="model-number"]')).lstrip("#").strip()
    estimate = _text(soup.select_one("td#used_price .js-price"))
    return CardPage(
        product_id=product_id,
        name=name,
        set_name=set_name,
        collector_number=number if re.search(r"\d", number) else None,
        ungraded_estimate=_price(estimate) if _PRICE.fullmatch(estimate) else None,
        estimate_currency="USD",
        transactions=_parse_sales(soup),
    )


def _parse_sales(soup: BeautifulSoup) -> tuple[Transaction, ...]:
    # The site calls ungraded "used"; every other tab holds graded cards. The tab's
    # button has the same class as its content, so look for the one with a table.
    section = soup.select_one("div.completed-auctions-used:has(table)")
    rows = section.select("tbody tr") if section else []
    if not rows:
        # Only believe "no sales" if the page's own tab list agrees.
        option = _text(soup.select_one('option[value="completed-auctions-used"]'))
        if section is None and soup.select_one('div[class^="completed-auctions-"]:has(table)'):
            raise CardPageError(_LAYOUT_CHANGED)
        if re.search(r"[1-9]", option):
            raise CardPageError(_LAYOUT_CHANGED)
        return ()

    retrieved_at = datetime.now(UTC)
    sales = []
    for row in rows:
        labelled = _SOURCE.match(_text(row.select_one("td.title")))
        if labelled is None:
            raise CardPageError(_LAYOUT_CHANGED)
        title, source = labelled.groups()
        link = row.select_one("td.title a[href]")
        try:
            sales.append(
                Transaction(
                    price=_price(_text(row.select_one("td.numeric .js-price"))),
                    currency="USD",
                    sale_date=date.fromisoformat(_text(row.select_one("td.date"))),
                    condition=condition_from_title(title),
                    is_graded=is_graded_condition(title),
                    source=source,
                    retrieved_at=retrieved_at,
                    title=title,
                    url=_clean_url(str(link["href"])) if link else None,
                )
            )
        except (ValidationError, ValueError):
            logger.exception("Unreadable sale row")
            raise CardPageError(_LAYOUT_CHANGED) from None
    return tuple(sales)


def _text(tag: Tag | None) -> str:
    return " ".join(tag.get_text().split()) if tag else ""


def _price(text: str) -> Decimal:
    match = _PRICE.fullmatch(text)
    if match is None:
        raise ValueError("not a US dollar price")
    return Decimal(f"{match[1].replace(',', '')}.{match[2]}")


def _clean_url(url: str) -> str | None:
    """Drop the affiliate tracking from a listing link."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return None
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
