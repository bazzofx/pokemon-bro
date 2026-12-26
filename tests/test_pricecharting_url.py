import pytest

from app.domain.pricecharting_url import (
    InvalidPriceChartingUrl,
    PriceChartingRef,
    parse_pricecharting_url,
)

CANONICAL = "https://www.pricecharting.com/game/pokemon-base-set/charizard-4"
BASE = "https://www.pricecharting.com"


@pytest.mark.parametrize(
    "raw",
    [
        CANONICAL,
        CANONICAL + "/",
        f"  {CANONICAL}\n",
        CANONICAL + "?q=charizard&t=abc#completed-auctions",
        "http://pricecharting.com/game/pokemon-base-set/charizard-4",
        "HTTPS://WWW.PriceCharting.com/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com:443/game/pokemon-base-set/charizard-4",
        f"{BASE}/game/pokemon%2Dbase-set/charizard%2D4",
    ],
)
def test_accepted_forms_share_one_canonical_url(raw):
    assert parse_pricecharting_url(raw) == PriceChartingRef(
        url=CANONICAL, set_slug="pokemon-base-set", card_slug="charizard-4", product_id=None
    )


@pytest.mark.parametrize(
    ("raw", "product_id"),
    [
        (f"{BASE}/game/6910", "6910"),
        (f"{BASE}/game/6910/", "6910"),
        ("http://pricecharting.com/game/6910?t=abc#x", "6910"),
        (f"{BASE}/game/7", "7"),
        (f"{BASE}/game/123456789012", "123456789012"),
    ],
)
def test_id_links(raw, product_id):
    ref = parse_pricecharting_url(raw)
    assert ref == PriceChartingRef(
        url=f"{BASE}/game/{product_id}", set_slug=None, card_slug=None, product_id=product_id
    )
    assert parse_pricecharting_url(ref.url) == ref


@pytest.mark.parametrize(
    ("path", "set_slug", "card_slug", "canonical_path"),
    [
        (
            "/game/pokemon-scarlet-%26-violet-151/farfetch%27d-83",
            "pokemon-scarlet-&-violet-151",
            "farfetch'd-83",
            "/game/pokemon-scarlet-&-violet-151/farfetch'd-83",
        ),
        ("/game/pokemon-xy/flabébé-1", "pokemon-xy", "flabébé-1", "/game/pokemon-xy/flab%C3%A9b%C3%A9-1"),
        ("/game/pokemon-promo/a%3Fb%23c", "pokemon-promo", "a?b#c", "/game/pokemon-promo/a%3Fb%23c"),
    ],
)
def test_encoded_slugs_are_decoded_and_canonical_is_stable(path, set_slug, card_slug, canonical_path):
    ref = parse_pricecharting_url(BASE + path)
    assert (ref.set_slug, ref.card_slug, ref.url) == (set_slug, card_slug, BASE + canonical_path)
    assert parse_pricecharting_url(ref.url) == ref


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "charizard",
        "www.pricecharting.com/game/pokemon-base-set/charizard-4",
        "ftp://www.pricecharting.com/game/pokemon-base-set/charizard-4",
        "javascript:alert(1)",
        # hosts
        "https://pricecharting.com.evil.test/game/pokemon-base-set/charizard-4",
        "https://evil.test/game/6910",
        "https://evilpricecharting.com/game/pokemon-base-set/charizard-4",
        "https://api.pricecharting.com/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com./game/pokemon-base-set/charizard-4",
        "https://www.pricech\u0430rting.com/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com@evil.test/game/pokemon-base-set/charizard-4",
        "https://user:pw@www.pricecharting.com/game/pokemon-base-set/charizard-4",
        "https://evil.test#@www.pricecharting.com/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com:8443/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com:80/game/pokemon-base-set/charizard-4",
        "https://www.pricecharting.com:x/game/pokemon-base-set/charizard-4",
        "https://[www.pricecharting.com/game/pokemon-base-set/charizard-4",
        # characters
        "https://www.pricecharting.com\\@evil.test/game/pokemon-base-set/charizard-4",
        f"{BASE}/game/pokemon-base-set\\charizard-4",
        f"{BASE}/game/pokemon-base\n-set/charizard-4",
        f"{BASE}/game/pokemon-base-set/chari\x00zard",
        f"{BASE}/game/pokemon-base-set/chari\u200bzard",
        f"{CANONICAL} please",
        f"{BASE}/game/pokemon-base-set/chari%00zard",
        f"{BASE}/game/pokemon-base-set/chari%0Azard",
        f"{BASE}/game/pokemon-base-set/chari%2Fzard",
        f"{BASE}/game/pokemon-base-set/chari%5Czard",
        f"{BASE}/game/pokemon-base-set/chari%252Fzard",
        f"{BASE}/game/pokemon-base-set/chari%zzard",
        f"{BASE}/game/pokemon-base-set/chari%FFzard",
        # paths
        BASE,
        f"{BASE}/game",
        f"{BASE}/game/",
        f"{BASE}/game/pokemon-base-set",
        f"{BASE}/game/pokemon-base-set/",
        f"{BASE}/game//charizard-4",
        f"{BASE}/game/pokemon-base-set/charizard-4/extra",
        f"{BASE}/game/pokemon-base-set/charizard-4//",
        f"{BASE}/console/pokemon-base-set",
        f"{BASE}/api/pokemon-base-set/charizard-4",
        f"{BASE}/game/pokemon-base-set/..",
        f"{BASE}/game/pokemon-base-set/%2e%2e",
        f"{BASE}/game/pokemon-base-set/../../api/product",
        # IDs
        f"{BASE}/game/1234567890123",
        f"{BASE}/game/6910a",
        f"{BASE}/game/-6910",
        f"{BASE}/game/%36910",
        f"{BASE}/game/\u0666\u0669",
        f"{BASE}/game/6910//",
        f"{BASE}/game/6910/charizard-4",
        f"{BASE}/6910",
        # not Pokemon
        f"{BASE}/game/magic-alpha/black-lotus",
        f"{BASE}/game/not-pokemon/charizard-4",
        f"{BASE}/game/pokemon-base-set/{'a' * 2048}",
    ],
)
def test_rejected(raw):
    with pytest.raises(InvalidPriceChartingUrl) as exc:
        parse_pricecharting_url(raw)
    assert str(exc.value)
