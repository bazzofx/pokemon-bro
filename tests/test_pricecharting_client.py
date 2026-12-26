"""Client tests against mock responses. They do not prove live integration."""

import time
from collections.abc import Callable
from decimal import Decimal

import httpx
import pytest

from app.domain.pricecharting_url import parse_pricecharting_url
from app.integrations.pricecharting import (
    AmbiguousProduct,
    NotAPokemonCard,
    PriceChartingApiError,
    PriceChartingClient,
    PriceChartingUnavailable,
    ProductNotFound,
    TokenNotConfigured,
)
from app.integrations.pricecharting_mock import MOCK_TOKEN, mock_transport

SITE = "https://www.pricecharting.com/game"
CARD = {
    "status": "success",
    "id": "1",
    "product-name": "Pikachu #58",
    "console-name": "Pokemon Base Set",
    "loose-price": 1732,
}


def mock_client() -> PriceChartingClient:
    return PriceChartingClient(
        MOCK_TOKEN, transport=mock_transport(), min_interval_seconds=0
    )


def client_with(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: float
) -> PriceChartingClient:
    options = {"min_interval_seconds": 0, **kwargs}
    return PriceChartingClient(
        "secret-token", transport=httpx.MockTransport(handler), **options
    )


async def test_slug_url_resolves_to_single_exact_match():
    async with mock_client() as client:
        card = await client.resolve(
            parse_pricecharting_url(f"{SITE}/pokemon-base-set/charizard-4")
        )
    assert card.product_id == "900001"
    assert card.set_name == "Pokemon Base Set"
    assert card.collector_number == "4"
    assert card.ungraded_estimate == Decimal("123.45")
    assert card.estimate_currency == "USD"


@pytest.mark.parametrize(
    ("slug", "product_id"),
    [("togetic-11", "900003"), ("togetic-reverse-holo-11", "900002")],
)
async def test_variants_are_not_confused(slug, product_id):
    async with mock_client() as client:
        card = await client.resolve(
            parse_pricecharting_url(f"{SITE}/pokemon-dragon-frontiers/{slug}")
        )
    assert card.product_id == product_id


async def test_near_match_asks_instead_of_guessing():
    ref = parse_pricecharting_url(f"{SITE}/pokemon-dragon-frontiers/togetic-holo-11")
    async with mock_client() as client:
        with pytest.raises(AmbiguousProduct) as caught:
            await client.resolve(ref)
    assert {c.product_id for c in caught.value.candidates} == {"900002", "900003"}


async def test_cards_differing_only_by_symbol_are_not_an_exact_match():
    def handler(request):
        row = {
            "id": "1",
            "product-name": "Nidoran \u2640 #55",
            "console-name": "Pokemon Base Set",
        }
        return httpx.Response(200, json={"status": "success", "products": [row]})

    async with client_with(handler) as client:
        with pytest.raises(AmbiguousProduct):
            await client.resolve(
                parse_pricecharting_url(f"{SITE}/pokemon-base-set/nidoran-55")
            )


async def test_id_url_skips_search():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        return httpx.Response(200, json=CARD)

    async with client_with(handler) as client:
        card = await client.resolve(parse_pricecharting_url(f"{SITE}/1"))
    assert card.name == "Pikachu #58"
    assert paths == ["/api/product"]


async def test_missing_product():
    async with mock_client() as client:
        with pytest.raises(ProductNotFound):
            await client.resolve(parse_pricecharting_url(f"{SITE}/123"))
        with pytest.raises(ProductNotFound):
            await client.resolve(
                parse_pricecharting_url(f"{SITE}/pokemon-base-set/missingno-999")
            )


async def test_non_pokemon_product_is_rejected():
    async with mock_client() as client:
        with pytest.raises(NotAPokemonCard):
            await client.resolve(parse_pricecharting_url(f"{SITE}/900004"))


async def test_missing_token_makes_no_request():
    def handler(request):
        raise AssertionError("no request expected")

    client = PriceChartingClient(None, transport=httpx.MockTransport(handler))
    async with client:
        with pytest.raises(TokenNotConfigured):
            await client.get_product("1")


@pytest.mark.parametrize("price", [None, "", 0])
async def test_missing_estimate_is_none_not_zero(price):
    def handler(request):
        return httpx.Response(200, json={**CARD, "loose-price": price})

    async with client_with(handler) as client:
        assert (await client.get_product("1")).ungraded_estimate is None


@pytest.mark.parametrize(
    "change",
    [
        {"loose-price": -5},
        {"loose-price": 17.32},
        {"loose-price": False},
        {"loose-price": True},
        {"product-name": ""},
        {"id": "2"},
        {"status": "error", "error-message": "nope"},
    ],
)
async def test_malformed_product_is_an_error(change):
    def handler(request):
        return httpx.Response(200, json={**CARD, **change})

    async with client_with(handler) as client:
        with pytest.raises(PriceChartingApiError):
            await client.get_product("1")


async def test_non_json_reply_is_an_error():
    async with client_with(lambda r: httpx.Response(200, text="<html>")) as client:
        with pytest.raises(PriceChartingApiError):
            await client.get_product("1")


async def test_server_error_is_retried_once():
    replies = [httpx.Response(503), httpx.Response(200, json=CARD)]
    async with client_with(lambda r: replies.pop(0)) as client:
        assert (await client.get_product("1")).product_id == "1"
    assert replies == []


async def test_repeated_timeouts_become_a_clear_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async with client_with(handler) as client:
        with pytest.raises(PriceChartingUnavailable, match="too long"):
            await client.get_product("1")


async def test_rate_limit_reply_is_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"status": "error", "error-message": "slow"})

    async with client_with(handler) as client:
        with pytest.raises(PriceChartingApiError, match="429"):
            await client.get_product("1")
    assert len(calls) == 1


async def test_token_is_removed_from_error_messages():
    def handler(request):
        body = {"status": "error", "error-message": "bad token secret-token"}
        return httpx.Response(401, json=body)

    async with client_with(handler) as client:
        with pytest.raises(PriceChartingApiError) as caught:
            await client.get_product("1")
    assert "secret-token" not in str(caught.value)


async def test_calls_are_spaced_out():
    async with client_with(
        lambda r: httpx.Response(200, json=CARD), min_interval_seconds=0.2
    ) as client:
        started = time.monotonic()
        await client.get_product("1")
        await client.get_product("1")
    # Windows' clock only ticks every 16 ms.
    assert time.monotonic() - started >= 0.16
