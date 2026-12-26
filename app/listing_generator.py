"""Write an eBay title and description with an AI model on OpenRouter.

The model only proposes text. check_title and check_description decide whether it is
used, because a wrong claim about a card is the seller's problem, not the model's.
Prices and sales data are deliberately not sent.
"""

import asyncio
import json
import logging
import re
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_TITLE = 80
# Free models share a rate limit with other users, which usually clears in seconds.
BUSY_WAITS = (5, 15)
# Keeps the Telegram preview within one message (4,096 characters).
MAX_DESCRIPTION = 3000

CONDITION_NAMES = (
    "Near Mint",
    "Lightly Played",
    "Moderately Played",
    "Heavily Played",
    "Damaged",
)

# Claims that nothing in the app can verify. Allowed only if the card's own name or
# set says so, such as "Charizard [1st Edition] #4".
_UNVERIFIED = {
    "grading": r"\b(?:PSA|BGS|CGC|SGC|ACE|TAG)\s*\d|\b(?:PSA|BGS|CGC|SGC)\b|(?<!not )(?<!not been )\bgraded\b|\bgrade[- ]?worthy\b|\bgem mint\b",
    "authenticity": r"\bauthentic\w*|\bgenuine\b|\bguarantee\w*|\bcertified\b",
    "edition or finish": r"\b(?:1st|first) edition\b|\bunlimited\b|\bshadowless\b|\bholo\w*|\breverse\b|\bfoil\b|\bpromo\b",
    "rarity": r"\brare\b|\brarity\b|\buncommon\b|\bcommon\b",
    "quality": r"\bflawless\b|\bpristine\b|\bperfect\b|\bexcellent\b|\bpack[- ]fresh\b|(?<!near )(?<!near-)\bmint condition\b|\bno (?:visible )?(?:flaws|damage|scratches|creases|whitening)\b",
    "defects not provided": r"\b(?:scratch|crease|whitening|dent|stain|bend|tear|scuff)\w*",
    "value": r"\binvestment\b|\bvaluable\b|\bbargain\b|[£$€]\s*\d",
    "postage or returns": r"\bpostage\b|\bshipping\b|\bdispatch\w*|\bdeliver\w*|\breturns?\b|\brefund\w*",
}

_SYSTEM = f"""You write eBay UK listings for single, ungraded Pokemon trading cards.
Use only the facts given in the user's message. Reply with JSON: {{"title", "description"}}.

Title:
- At most {MAX_TITLE} characters. No emoji, no all-capitals words except TCG.
- Include the card name, card number, set name, "Pokemon TCG" and the condition.
- Drop a leading "Pokemon" from the set name if it would repeat.

Description:
- British English, plain text, 60 to 120 words in short paragraphs. No headings or markdown.
- Identify the card, state the condition exactly as given, and say the card is ungraded.
- Say that the photos show the actual card and that buyers should check them.
- Do not mention anything you were not told: rarity, edition, holo or foil, grading potential,
  authenticity, specific flaws or their absence, value, price, postage or returns."""

_SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "description": {"type": "string"}},
    "required": ["title", "description"],
    "additionalProperties": False,
}


class ListingError(Exception):
    """The message is safe to show to the user."""


@dataclass(frozen=True)
class CardFacts:
    name: str
    set_name: str
    collector_number: str | None
    condition: str
    # Only when the set name states it, as for Japanese sets.
    language: str | None = None


@dataclass(frozen=True)
class ListingText:
    title: str
    description: str
    model: str


class ListingGenerator:
    def __init__(
        self,
        api_key: str | None,
        model: str,
        *,
        timeout_seconds: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._transport = transport

    async def __call__(self, facts: CardFacts) -> ListingText:
        if not self._api_key:
            raise ListingError(
                "No OpenRouter key is set. Add OPENROUTER_API_KEY to .env and restart the app."
            )
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _describe(facts)},
        ]
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
            for _ in range(3):
                reply = await self._ask(http, messages)
                text, problems = _read_reply(reply, facts)
                if text is not None and not problems:
                    return ListingText(text[0], text[1], self._model)
                logger.warning("AI listing rejected: %s", "; ".join(problems))
                messages = messages[:2] + [
                    {"role": "assistant", "content": reply or "(empty)"},
                    {
                        "role": "user",
                        "content": "Fix these problems and send the full JSON again:\n- "
                        + "\n- ".join(problems),
                    },
                ]
        raise ListingError("The AI's text did not pass the accuracy checks.")

    async def _ask(self, http: httpx.AsyncClient, messages: list[dict[str, str]]) -> str:
        response = await self._post(http, messages)
        for wait in BUSY_WAITS:
            if response.status_code != 429:
                break
            logger.warning("%s is busy; trying again in %s seconds", self._model, wait)
            await asyncio.sleep(wait)
            response = await self._post(http, messages)
        if response.status_code == 429:
            logger.warning("OpenRouter HTTP 429: %s", response.text[:500])
            raise ListingError("The AI model is busy or its limit is used up. Try again later.")
        if response.status_code in (401, 403):
            raise ListingError("OpenRouter refused the key. Check OPENROUTER_API_KEY in .env.")
        if response.status_code == 402:
            raise ListingError("Your OpenRouter account is out of credit.")
        try:
            data = response.json()
            choice = data["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            logger.warning("OpenRouter HTTP %s: %s", response.status_code, response.text[:500])
            raise ListingError(
                f"The AI service returned an error (HTTP {response.status_code})."
            ) from None
        if not content:
            logger.warning(
                "Empty AI reply from %s: %s", data.get("model"), choice.get("finish_reason")
            )
        return content or ""

    async def _post(
        self, http: httpx.AsyncClient, messages: list[dict[str, str]]
    ) -> httpx.Response:
        try:
            return await http.post(
                URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "messages": messages,
                    # Generous, because reasoning models spend this before answering.
                    "max_tokens": 4000,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": "listing", "strict": True, "schema": _SCHEMA},
                    },
                },
            )
        except httpx.HTTPError as exc:
            logger.warning("OpenRouter request failed: %s", type(exc).__name__)
            raise ListingError("The AI service could not be reached.") from None


def language_from_set(set_name: str) -> str | None:
    match = re.search(r"\b(Japanese|Chinese|Korean)\b", set_name, re.IGNORECASE)
    return match.group(1).title() if match else None


def check_title(title: str) -> str | None:
    """Rules that apply to any title, including the user's own."""
    if not title:
        return "The title is empty."
    if len(title) > MAX_TITLE:
        return f"The title has {len(title)} characters. eBay's limit is {MAX_TITLE}."
    if not title.isprintable():
        return "The title must be one line of plain text."
    return None


def check_description(description: str) -> str | None:
    if not description:
        return "The description is empty."
    if len(description) > MAX_DESCRIPTION:
        return f"The description has {len(description)} characters. The limit is {MAX_DESCRIPTION}."
    if re.search(r"<\s*/?\s*[a-z!]", description, re.IGNORECASE):
        return "The description must be plain text, without HTML."
    return None


def _describe(facts: CardFacts) -> str:
    lines = [f"Card name: {_plain_name(facts.name)}", f"Set: {facts.set_name}"]
    if facts.collector_number:
        lines.append(f"Card number: {facts.collector_number}")
    if facts.language:
        lines.append(f"Language: {facts.language}")
    lines += [f"Condition: {facts.condition}", "Grading: ungraded"]
    return "\n".join(lines)


def _plain_name(name: str) -> str:
    """'Togetic [Reverse Holo] #11' -> 'Togetic [Reverse Holo]'"""
    return re.sub(r"\s*#\S+\s*$", "", name)


def _read_reply(reply: str, facts: CardFacts) -> tuple[tuple[str, str] | None, list[str]]:
    try:
        data = json.loads(reply)
        title = " ".join(data["title"].split())
        description = data["description"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, ["The reply was not JSON with a title and a description."]
    return (title, description), _problems(title, description, facts)


def _problems(title: str, description: str, facts: CardFacts) -> list[str]:
    problems = [p for p in (check_title(title), check_description(description)) if p]

    # "Mr. Mime [Reverse Holo]" -> each word must appear, in any order.
    words = re.findall(r"\w+", _plain_name(facts.name).casefold())
    for label, text in (("title", title), ("description", description)):
        present = set(re.findall(r"\w+", text.casefold()))
        if not set(words) <= present:
            problems.append(f"The {label} must contain the full card name.")
        if facts.collector_number and not re.search(
            rf"(?<!\w){re.escape(facts.collector_number)}(?!\w)", text, re.IGNORECASE
        ):
            problems.append(f"The {label} must contain the card number {facts.collector_number}.")
    if not re.search(r"pok[eé]mon", title, re.IGNORECASE):
        problems.append("The title must contain 'Pokemon'.")
    if facts.condition.casefold() not in description.casefold():
        problems.append(f"The description must state the condition as '{facts.condition}'.")

    combined = f"{title}\n{description}"
    for condition in CONDITION_NAMES:
        if condition != facts.condition and re.search(rf"\b{condition}\b", combined, re.IGNORECASE):
            problems.append(f"The condition is not '{condition}'.")
    allowed = f"{facts.name} {facts.set_name} {facts.condition}".casefold()
    for kind, pattern in _UNVERIFIED.items():
        for match in re.finditer(pattern, combined, re.IGNORECASE):
            if match.group().casefold() not in allowed:
                problems.append(f"Remove '{match.group()}' (unverified claim: {kind}).")
                break
    return problems
