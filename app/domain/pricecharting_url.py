import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

MAX_URL_LENGTH = 2048
_HOSTS = ("pricecharting.com", "www.pricecharting.com")
_DEFAULT_PORTS = {"http": "80", "https": "443"}
_BASE = "https://www.pricecharting.com/game"
_EXAMPLE = f"{_BASE}/pokemon-base-set/charizard-4"


class InvalidPriceChartingUrl(ValueError):
    """The message is safe to show to the user."""


@dataclass(frozen=True)
class PriceChartingRef:
    """Either both slugs or product_id is set, never both.

    An ID link does not reveal the set, so it has not been checked to be Pokemon.
    """

    url: str
    set_slug: str | None = None
    card_slug: str | None = None
    product_id: str | None = None


def parse_pricecharting_url(raw: str) -> PriceChartingRef:
    """Accept /game/<set>/<card> and /game/<product id> links."""
    if len(raw) > MAX_URL_LENGTH:
        raise InvalidPriceChartingUrl("That link is too long to be a PriceCharting card link.")
    text = raw.strip(" \t\r\n")
    if not text:
        raise InvalidPriceChartingUrl(f"Please send a PriceCharting card link, such as {_EXAMPLE}")
    # Checked before urlsplit, which silently removes tabs and newlines.
    if "\\" in text or not text.isprintable() or any(c.isspace() for c in text):
        raise InvalidPriceChartingUrl(
            "That link contains characters that are not allowed. Send only the link, with no other text."
        )

    try:
        parts = urlsplit(text)
    except ValueError:
        raise InvalidPriceChartingUrl("That does not look like a valid link.") from None

    port = _DEFAULT_PORTS.get(parts.scheme)
    if port is None:
        raise InvalidPriceChartingUrl("The link must start with https:// or http://.")
    # Comparing the whole netloc also rules out userinfo, other ports and lookalike hosts.
    if parts.netloc.lower() not in {h for host in _HOSTS for h in (host, f"{host}:{port}")}:
        raise InvalidPriceChartingUrl("The link must be on www.pricecharting.com.")

    match parts.path.removesuffix("/").split("/"):
        case ["", "game", product_id] if re.fullmatch(r"[0-9]{1,12}", product_id):
            return PriceChartingRef(url=f"{_BASE}/{product_id}", product_id=product_id)
        case ["", "game", raw_set, raw_card]:
            set_slug, card_slug = _decode_slug(raw_set), _decode_slug(raw_card)
        case _:
            raise InvalidPriceChartingUrl(f"The link must be a card page, such as {_EXAMPLE}")
    if not set_slug.lower().startswith("pokemon"):
        raise InvalidPriceChartingUrl("Only Pokemon cards are supported.")

    return PriceChartingRef(
        url=f"{_BASE}/{_encode_slug(set_slug)}/{_encode_slug(card_slug)}",
        set_slug=set_slug,
        card_slug=card_slug,
    )


def _decode_slug(segment: str) -> str:
    try:
        slug = unquote(segment, errors="strict")
    except UnicodeDecodeError:
        slug = ""
    # A "%" left after decoding means a malformed or double-encoded sequence.
    if not slug.strip() or slug in (".", "..") or not slug.isprintable() or set(slug) & set("/\\%"):
        raise InvalidPriceChartingUrl("The card or set name in that link is not valid.")
    return slug


def _encode_slug(slug: str) -> str:
    return quote(slug, safe="!$&'()*+,;=:@")
