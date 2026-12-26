"""Client for the documented PriceCharting Prices API.

https://www.pricecharting.com/api-documentation

The API returns current estimates only. It has no sales history, so nothing here
returns transactions; those come from app.sales.provider.
"""

import asyncio
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from types import TracebackType
from typing import Any, Self
from urllib.parse import unquote

import httpx

from app.domain.pricecharting_url import PriceChartingRef

BASE_URL = "https://www.pricecharting.com"
# The documented limit is 1 call/second, and exceeding it can cost API access.
MIN_CALL_INTERVAL_SECONDS = 1.1
# Inferred: the API documents no currency field, but the matching CSV is in USD.
API_CURRENCY = "USD"

_COLLECTOR_NUMBER = re.compile(r"#\s*([A-Za-z0-9][A-Za-z0-9/\-]*)\s*$")


class PriceChartingError(Exception):
    """Base error. Messages are safe to show to the user."""


class TokenNotConfigured(PriceChartingError):
    pass


class ProductNotFound(PriceChartingError):
    pass


class NotAPokemonCard(PriceChartingError):
    pass


class PriceChartingUnavailable(PriceChartingError):
    """Network failure or server error; trying again later may work."""


class PriceChartingApiError(PriceChartingError):
    """The API refused the request or sent something unexpected."""


@dataclass(frozen=True)
class SearchCandidate:
    product_id: str
    name: str
    set_name: str


@dataclass(frozen=True)
class CardProduct:
    product_id: str
    name: str
    set_name: str
    collector_number: str | None
    genre: str | None
    release_date: date | None
    # PriceCharting's own estimate, NOT an average of actual sales.
    ungraded_estimate: Decimal | None
    estimate_currency: str
    retrieved_at: datetime


class AmbiguousProduct(PriceChartingError):
    """No single exact match, so the user has to choose."""

    def __init__(self, candidates: list[SearchCandidate]) -> None:
        super().__init__(
            "PriceCharting search did not give one exact match for this URL. "
            "Choose the right card."
        )
        self.candidates = candidates


def _slug_tokens(text: str) -> tuple[str, ...]:
    """Normalise a name or slug for comparison.

    Symbols outside ASCII (such as the male/female signs) stay as tokens, so that
    cards differing only by a symbol never compare as equal.
    """
    decomposed = unicodedata.normalize("NFKD", unquote(text)).casefold()
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    plain = plain.replace("'", "").replace("\u2019", "")
    return tuple(re.findall(r"[a-z0-9]+|[^\x00-\x7f]", plain))


def _is_pokemon(genre: str | None, set_name: str) -> bool:
    if genre and _slug_tokens(genre) == ("pokemon", "card"):
        return True
    return _slug_tokens(set_name)[:1] == ("pokemon",)


def _required_text(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PriceChartingApiError(f"PriceCharting sent a product without '{key}'.")
    return value.strip()


def _pennies(data: dict[str, Any], key: str) -> Decimal | None:
    value = data.get(key)
    # How a missing price is sent is undocumented; 0 is never a real card price.
    if value is None or value == "" or (type(value) is int and value == 0):
        return None
    if type(value) is not int or value < 0:
        raise PriceChartingApiError(f"PriceCharting sent an unreadable '{key}'.")
    return Decimal(value).scaleb(-2)


def _parse_product(data: dict[str, Any]) -> CardProduct:
    name = _required_text(data, "product-name")
    set_name = _required_text(data, "console-name")
    genre = data.get("genre") if isinstance(data.get("genre"), str) else None
    if not _is_pokemon(genre, set_name):
        raise NotAPokemonCard(f"'{name}' ({set_name}) is not a Pokémon card.")

    try:
        release_date = date.fromisoformat(data["release-date"])
    except (KeyError, TypeError, ValueError):
        release_date = None

    number = _COLLECTOR_NUMBER.search(name)
    return CardProduct(
        product_id=_required_text(data, "id"),
        name=name,
        set_name=set_name,
        collector_number=number.group(1) if number else None,
        genre=genre,
        release_date=release_date,
        ungraded_estimate=_pennies(data, "loose-price"),
        estimate_currency=API_CURRENCY,
        retrieved_at=datetime.now(timezone.utc),
    )


class PriceChartingClient:
    """Use one shared instance per process: the rate limit is kept per instance."""

    def __init__(
        self,
        token: str | None,
        *,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        min_interval_seconds: float = MIN_CALL_INTERVAL_SECONDS,
        max_attempts: int = 2,
    ) -> None:
        self._token = token
        self._min_interval = min_interval_seconds
        self._max_attempts = max_attempts
        self._lock = asyncio.Lock()
        self._last_call: float | None = None
        # Redirects stay off so the token is never sent on to another host.
        self._http = httpx.AsyncClient(
            base_url=BASE_URL,
            timeout=timeout_seconds,
            transport=transport,
            follow_redirects=False,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get_product(self, product_id: str) -> CardProduct:
        data = await self._get("/api/product", {"id": product_id})
        product = _parse_product(data)
        if product.product_id != product_id:
            raise PriceChartingApiError(
                "PriceCharting returned a different product from the one requested."
            )
        return product

    async def search(self, query: str) -> list[SearchCandidate]:
        data = await self._get("/api/products", {"q": query})
        rows = data.get("products")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise PriceChartingApiError("PriceCharting sent an unreadable search result.")
        return [
            SearchCandidate(
                product_id=_required_text(row, "id"),
                name=_required_text(row, "product-name"),
                set_name=_required_text(row, "console-name"),
            )
            for row in rows
        ]

    async def resolve(self, ref: PriceChartingRef) -> CardProduct:
        """Turn a parsed URL into a product.

        The API has no slug lookup, so slug URLs go through search. Only a single
        exact match on both set and card is accepted: a near match could be another
        variant at a very different price.
        """
        if ref.product_id is not None:
            return await self.get_product(ref.product_id)
        if ref.set_slug is None or ref.card_slug is None:
            raise ValueError("The reference has neither a product ID nor slugs.")

        set_tokens = _slug_tokens(ref.set_slug)
        card_tokens = _slug_tokens(ref.card_slug)
        found = await self.search(" ".join(set_tokens + card_tokens))
        candidates = [c for c in found if _is_pokemon(None, c.set_name)]
        if not candidates:
            raise ProductNotFound(
                "PriceCharting search found no Pokémon card for this URL. "
                "Try a link in the form https://www.pricecharting.com/game/<product ID>."
            )

        exact = [
            c
            for c in candidates
            if _slug_tokens(c.set_name) == set_tokens and _slug_tokens(c.name) == card_tokens
        ]
        if len(exact) != 1:
            raise AmbiguousProduct(exact or candidates)
        return await self.get_product(exact[0].product_id)

    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        if not self._token:
            raise TokenNotConfigured(
                "No PriceCharting API token is set. Add PRICECHARTING_API_TOKEN to .env "
                "(needs a PriceCharting Legendary subscription)."
            )

        failure = "PriceCharting could not be reached."
        for _ in range(self._max_attempts):
            try:
                response = await self._send(path, {"t": self._token, **params})
            except httpx.TimeoutException:
                failure = "PriceCharting took too long to answer."
                continue
            except httpx.TransportError:
                failure = "PriceCharting could not be reached."
                continue
            if response.status_code >= 500:
                failure = f"PriceCharting had a server error (HTTP {response.status_code})."
                continue
            return self._decode(response)
        raise PriceChartingUnavailable(f"{failure} Try again later.")

    async def _send(self, path: str, params: dict[str, str]) -> httpx.Response:
        async with self._lock:
            if self._last_call is not None:
                wait = self._min_interval - (time.monotonic() - self._last_call)
                if wait > 0:
                    await asyncio.sleep(wait)
            try:
                return await self._http.get(path, params=params)
            finally:
                self._last_call = time.monotonic()

    def _decode(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None

        if response.status_code == 200 and isinstance(data, dict):
            if data.get("status") == "success":
                return data

        detail = data.get("error-message") if isinstance(data, dict) else None
        detail = str(detail) if detail else "no details given"
        if self._token:
            detail = detail.replace(self._token, "[REDACTED]")
        if response.status_code == 404:
            raise ProductNotFound(f"PriceCharting has no such product ({detail}).")
        # 429 lands here on purpose: retrying a rate limit risks the account.
        raise PriceChartingApiError(
            f"PriceCharting rejected the request (HTTP {response.status_code}): {detail}"
        )
