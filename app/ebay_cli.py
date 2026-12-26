"""Connect to eBay's Sandbox and see what it allows. Lists nothing and changes nothing on eBay.

    python -m app.ebay_cli signin
    python -m app.ebay_cli check
"""

import argparse
import asyncio
import secrets
import sys
from collections.abc import Awaitable, Sequence
from datetime import datetime
from io import TextIOWrapper
from typing import Any

from app.config import Settings
from app.integrations.ebay import MARKETPLACE, EbayClient, EbayError, client_from
from app.listing_generator import CONDITION_NAMES

CATEGORY = "183454"  # Collectible card games: individual cards
UNGRADED = "4000"
CARD_CONDITION = "40001"
# From eBay's documentation, which gives no value for Damaged. The check compares these.
CONDITION_VALUES = {
    "Near Mint": "400010",
    "Lightly Played": "400015",
    "Moderately Played": "400016",
    "Heavily Played": "400017",
}
_POLICIES = {
    "Payment": ("payment_policy", "paymentPolicies"),
    "Postage": ("fulfillment_policy", "fulfillmentPolicies"),
    "Returns": ("return_policy", "returnPolicies"),
}


async def sign_in(client: EbayClient) -> None:
    state = secrets.token_urlsafe(16)
    print("1. Open this address and sign in with your Sandbox TEST user, not your real account:\n")
    print(client.sign_in_url(state))
    print("\n2. Agree. The page you land on may show an error or nothing useful; that is fine.")
    address = input("3. Paste that page's whole address here, within 5 minutes: ")
    await client.finish_sign_in(address, state)
    until = datetime.fromtimestamp(client.signed_in_until())
    print(f"\nSigned in to the Sandbox until {until:%d %B %Y}.")


async def check(client: EbayClient) -> bool:
    """Print every result, and return False if any part could not be checked."""
    print("eBay SANDBOX. A pass here does not prove that the live site works.\n")
    parts = {
        "Card conditions": _conditions(client),
        "Item specifics": _aspects(client),
        "Seller account": _account(client),
        "Business policies": _policies(client),
    }
    results = await asyncio.gather(*(_part(work) for work in parts.values()))
    for name, (_, lines) in zip(parts, results, strict=True):
        print("\n  ".join([name, *lines]))
    return all(ok for ok, _ in results)


async def _part(work: Awaitable[list[str]]) -> tuple[bool, list[str]]:
    try:
        return True, await work
    except EbayError as exc:
        return False, [f"NOT CHECKED: {exc}"]
    except (KeyError, IndexError, TypeError, AttributeError):
        return False, ["NOT CHECKED: eBay's reply was not in the expected form."]


async def _conditions(client: EbayClient) -> list[str]:
    data = await client.get(
        f"/sell/metadata/v1/marketplace/{MARKETPLACE}/get_item_condition_policies",
        {"filter": f"categoryIds:{{{CATEGORY}}}"},
        as_user=False,
    )
    allowed = _card_conditions(data)
    if not allowed:
        raise EbayError(f"eBay returned no card conditions for category {CATEGORY}.")
    lines = []
    for name in CONDITION_NAMES:
        value = CONDITION_VALUES.get(name)
        if value in allowed:
            lines.append(f"{name}: {value}, eBay calls it '{allowed[value]}'")
        else:
            lines.append(f"{name}: NO MATCH, so it cannot be published")
    known = set(CONDITION_VALUES.values())
    lines += [f"Not used by the app: {v}, '{n}'" for v, n in allowed.items() if v not in known]
    return lines


def _card_conditions(data: dict[str, Any]) -> dict[str, str]:
    return {
        value["conditionDescriptorValueId"]: value["conditionDescriptorValueName"]
        for policy in data.get("itemConditionPolicies", [])
        if policy["categoryId"] == CATEGORY
        for condition in policy["itemConditions"]
        if condition["conditionId"] == UNGRADED
        for descriptor in condition.get("conditionDescriptors", [])
        if descriptor["conditionDescriptorId"] == CARD_CONDITION
        for value in descriptor["conditionDescriptorValues"]
    }


async def _aspects(client: EbayClient) -> list[str]:
    taxonomy = "/commerce/taxonomy/v1"
    tree = await client.get(
        f"{taxonomy}/get_default_category_tree_id", {"marketplace_id": MARKETPLACE}, as_user=False
    )
    data = await client.get(
        f"{taxonomy}/category_tree/{tree['categoryTreeId']}/get_item_aspects_for_category",
        {"category_id": CATEGORY},
        as_user=False,
    )
    aspects = data.get("aspects")
    if not aspects:
        raise EbayError(f"eBay returned no item specifics for category {CATEGORY}.")
    groups: dict[str, list[str]] = {"Required": [], "Recommended": []}
    for aspect in aspects:
        rules = aspect["aspectConstraint"]
        if rules.get("aspectRequired"):
            groups["Required"].append(aspect["localizedAspectName"])
        elif rules.get("aspectUsage") == "RECOMMENDED":
            groups["Recommended"].append(aspect["localizedAspectName"])
    return [f"{name}: {', '.join(names) or 'none'}" for name, names in groups.items()]


async def _account(client: EbayClient) -> list[str]:
    privileges = await client.get("/sell/account/v1/privilege", as_user=True)
    data = await client.get("/sell/account/v1/program/get_opted_in_programs", as_user=True)
    programs = [program["programType"] for program in data.get("programs") or []]
    done = "yes" if privileges.get("sellerRegistrationCompleted") else "NO"
    return [f"Seller registration complete: {done}", f"Programs: {', '.join(programs) or 'none'}"]


async def _policies(client: EbayClient) -> list[str]:
    lines = []
    for name, (path, field) in _POLICIES.items():
        data = await client.get(
            f"/sell/account/v1/{path}", {"marketplace_id": MARKETPLACE}, as_user=True
        )
        lines.append(f"{name}: {len(data.get(field) or [])}")
    return lines


async def _run(command: str) -> bool:
    async with client_from(Settings()) as client:
        if command == "check":
            return await check(client)
        await sign_in(client)
        return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ebay_cli", description="eBay Sandbox.")
    parser.add_argument("command", choices=("signin", "check"))
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(errors="replace")
    try:
        return 0 if asyncio.run(_run(args.command)) else 1
    except EbayError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
