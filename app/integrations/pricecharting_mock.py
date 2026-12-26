"""Offline stand-in for the PriceCharting API. Development and tests only.

Envelope and key names follow the public documentation. Every product and price is
invented, so passing against this proves nothing about the live service.
"""

import httpx

MOCK_TOKEN = "mock-token"

MOCK_PRODUCTS: list[dict[str, object]] = [
    {
        "id": "900001",
        "product-name": "Charizard #4",
        "console-name": "Pokemon Base Set",
        "genre": "Pokemon Card",
        "release-date": "1999-01-09",
        "loose-price": 12345,
        "graded-price": 99999,
    },
    {
        "id": "900002",
        "product-name": "Togetic [Reverse Holo] #11",
        "console-name": "Pokemon Dragon Frontiers",
        "genre": "Pokemon Card",
        "loose-price": 1050,
    },
    {
        "id": "900003",
        "product-name": "Togetic #11",
        "console-name": "Pokemon Dragon Frontiers",
        "genre": "Pokemon Card",
        "loose-price": 250,
    },
    {
        "id": "900004",
        "product-name": "Example Quest",
        "console-name": "Super Nintendo",
        "genre": "RPG",
        "loose-price": 5000,
    },
]


def mock_handler(request: httpx.Request) -> httpx.Response:
    params = request.url.params
    if params.get("t") != MOCK_TOKEN:
        return _error(403, "mock: bad token")

    if request.url.path == "/api/product":
        for product in MOCK_PRODUCTS:
            if product["id"] == params.get("id"):
                return httpx.Response(200, json={"status": "success", **product})
        return _error(404, "mock: no such product")

    if request.url.path == "/api/products":
        words = set(params.get("q", "").lower().split())
        matches = [
            {key: product[key] for key in ("id", "product-name", "console-name")}
            for product in MOCK_PRODUCTS
            if words & set(str(product["product-name"]).lower().split())
        ]
        return httpx.Response(200, json={"status": "success", "products": matches})

    return _error(404, "mock: unknown path")


def mock_transport() -> httpx.MockTransport:
    return httpx.MockTransport(mock_handler)


def _error(status: int, message: str) -> httpx.Response:
    return httpx.Response(status, json={"status": "error", "error-message": message})
