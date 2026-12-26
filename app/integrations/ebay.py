"""eBay's Sandbox: sign-in, tokens and read-only calls. Nothing here lists anything.

Only the Sandbox hosts are known here on purpose. eBay UK's business seller policy says
only business sellers may use APIs, so production waits until that is settled.
"""

import json
import logging
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

API = "https://api.sandbox.ebay.com"
AUTHORIZE = "https://auth.sandbox.ebay.com/oauth2/authorize"
MARKETPLACE = "EBAY_GB"
# Scope names use the production host in the Sandbox too.
_SCOPE = "https://api.ebay.com/oauth/api_scope"
USER_SCOPES = f"{_SCOPE}/sell.inventory {_SCOPE}/sell.account"
TOKEN_FILE = "ebay_sandbox_token.json"
# Renew early, so that a token cannot run out during a call.
_MARGIN_SECONDS = 60


class EbayError(Exception):
    """The message is safe to show to the user."""


class NotSignedIn(EbayError):
    pass


class EbayClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        runame: str,
        token_path: Path,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if "-PRD-" in client_id or client_secret.startswith("PRD-"):
            raise EbayError("These are production keys. Use the Sandbox keys from eBay.")
        self._auth = httpx.BasicAuth(client_id, client_secret)
        self._client_id = client_id
        self._runame = runame
        self._token_path = token_path
        self._http = httpx.AsyncClient(timeout=30, transport=transport)
        # Access tokens last two hours, so they are only kept in memory.
        self._access: dict[bool, tuple[str, float]] = {}

    async def __aenter__(self) -> "EbayClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    def sign_in_url(self, state: str) -> str:
        return f"{AUTHORIZE}?" + urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self._runame,
                "response_type": "code",
                "scope": USER_SCOPES,
                "state": state,
            }
        )

    async def finish_sign_in(self, address: str, state: str) -> None:
        """Take the address the browser ended on, and store the long-lived token."""
        # parse_qs decodes the code; httpx encodes it again, once, when it is sent.
        query = parse_qs(urlsplit(address.strip()).query)
        if "error" in query:
            raise EbayError("eBay says the sign-in was declined, so nothing was saved.")
        if "code" not in query:
            raise EbayError("That address has no sign-in code. Copy the whole address.")
        if query.get("state") != [state]:
            raise EbayError("That address is from a different sign-in. Start again.")
        data = await self._token(
            {
                "grant_type": "authorization_code",
                "code": query["code"][0],
                "redirect_uri": self._runame,
            }
        )
        try:
            saved = {
                "refresh_token": data["refresh_token"],
                "expires_at": time.time() + int(data["refresh_token_expires_in"]),
            }
        except (KeyError, TypeError, ValueError):
            raise EbayError("eBay's sign-in reply had no long-lived token.") from None
        self._save(saved)
        self._access.pop(True, None)

    def signed_in_until(self) -> float:
        return float(self._saved()["expires_at"])

    async def get(
        self, path: str, params: Mapping[str, str] | None = None, *, as_user: bool
    ) -> dict[str, Any]:
        token = await self._access_token(as_user)
        response = await self._send(
            "GET", f"{API}{path}", params=params, headers={"Authorization": f"Bearer {token}"}
        )
        if response.status_code == 204:
            return {}
        data = _json(response)
        if response.status_code != 200 or data is None:
            raise _failure(response, data)
        return data

    async def _access_token(self, as_user: bool) -> str:
        token, expires_at = self._access.get(as_user, ("", 0.0))
        if time.monotonic() < expires_at:
            return token
        if as_user:
            form = {
                "grant_type": "refresh_token",
                "refresh_token": self._saved()["refresh_token"],
                "scope": USER_SCOPES,
            }
        else:
            form = {"grant_type": "client_credentials", "scope": _SCOPE}
        data = await self._token(form)
        lifetime = int(data.get("expires_in", 0)) - _MARGIN_SECONDS
        self._access[as_user] = (data["access_token"], time.monotonic() + lifetime)
        return data["access_token"]

    async def _token(self, form: dict[str, str]) -> dict[str, Any]:
        response = await self._send(
            "POST", f"{API}/identity/v1/oauth2/token", data=form, auth=self._auth
        )
        data = _json(response) or {}
        if response.status_code == 200 and data.get("access_token"):
            return data
        error = data.get("error")
        # The reply can repeat tokens, so only eBay's error name is logged.
        logger.warning("eBay token request: HTTP %s, %s", response.status_code, error)
        if error == "invalid_client":
            raise EbayError(
                "eBay refused the keys. Check EBAY_SANDBOX_CLIENT_ID and"
                " EBAY_SANDBOX_CLIENT_SECRET in .env."
            )
        if error == "invalid_grant" and form["grant_type"] == "refresh_token":
            raise NotSignedIn("The eBay sign-in is no longer valid. Sign in again.")
        if error == "invalid_grant":
            raise EbayError(
                "eBay refused the sign-in code. Codes last only minutes and work once, and"
                " EBAY_SANDBOX_RUNAME must match. Start again."
            )
        raise EbayError(f"eBay refused the sign-in request (HTTP {response.status_code}, {error}).")

    async def _send(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            return await self._http.request(method, url, **options)
        except httpx.HTTPError as exc:
            logger.warning("eBay request failed: %s", type(exc).__name__)
            raise EbayError("eBay could not be reached.") from None

    def _saved(self) -> dict[str, Any]:
        try:
            saved = json.loads(self._token_path.read_text("utf-8"))
            valid = saved["refresh_token"] and float(saved["expires_at"]) > time.time()
        except FileNotFoundError:
            raise NotSignedIn("Not signed in to eBay yet.") from None
        except (OSError, ValueError, KeyError, TypeError):
            raise NotSignedIn("The saved eBay sign-in could not be read. Sign in again.") from None
        if not valid:
            raise NotSignedIn("The eBay sign-in has expired. Sign in again.")
        return saved

    def _save(self, saved: dict[str, Any]) -> None:
        self._token_path.parent.mkdir(parents=True, exist_ok=True)
        new = self._token_path.with_suffix(".new")
        new.unlink(missing_ok=True)
        # Created private to its owner; Windows relies on the folder's permissions instead.
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump(saved, file)
        new.replace(self._token_path)


def client_from(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> EbayClient:
    secret = settings.ebay_sandbox_client_secret
    values = {
        "EBAY_SANDBOX_CLIENT_ID": settings.ebay_sandbox_client_id,
        "EBAY_SANDBOX_CLIENT_SECRET": secret.get_secret_value() if secret else "",
        "EBAY_SANDBOX_RUNAME": settings.ebay_sandbox_runame,
    }
    if missing := [name for name, value in values.items() if not value]:
        raise EbayError(f"Not set in .env: {', '.join(missing)}.")
    return EbayClient(
        *values.values(), token_path=settings.data_dir / TOKEN_FILE, transport=transport
    )


def _json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _failure(response: httpx.Response, data: dict[str, Any] | None) -> EbayError:
    try:
        error = data["errors"][0]  # type: ignore[index]
        detail = f"{error['errorId']}: {error.get('longMessage') or error['message']}"
    except (KeyError, IndexError, TypeError):
        detail = "no details given"
    return EbayError(f"HTTP {response.status_code}, {detail}")
