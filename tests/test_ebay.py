"""eBay Sandbox sign-in and checks. eBay is mocked; the reply shapes follow its API specs."""

import json
import logging
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app import ebay_cli
from app.config import Settings
from app.integrations.ebay import TOKEN_FILE, EbayError, NotSignedIn, client_from

CODE = "v^1.1#i^1#code=="
VALUES = {
    "400010": "Near Mint or Better",
    "400015": "Lightly Played (Excellent)",
    "400016": "Moderately Played (Very Good)",
    "400017": "Heavily Played (Poor)",
}


class FakeEbay:
    def __init__(self):
        self.token_forms = []
        self.paths = []
        self.token_error = None
        self.values = dict(VALUES)
        self.replies = {}

    def __call__(self, request):
        assert request.url.host == "api.sandbox.ebay.com"
        path = request.url.path
        if path == "/identity/v1/oauth2/token":
            assert request.headers["Authorization"].startswith("Basic ")
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_forms.append(form)
            if self.token_error:
                return httpx.Response(400, json={"error": self.token_error})
            reply = {"access_token": f"for-{form['grant_type']}", "expires_in": 7200}
            if form["grant_type"] == "authorization_code":
                reply |= {"refresh_token": "refresh-me", "refresh_token_expires_in": 47304000}
            return httpx.Response(200, json=reply)

        assert request.method == "GET"
        self.paths.append(path)
        kind = "refresh_token" if "/sell/account/" in path else "client_credentials"
        assert request.headers["Authorization"] == f"Bearer for-{kind}"
        name = path.rsplit("/", 1)[-1]
        if name in self.replies:
            return self.replies[name]
        return httpx.Response(200, json=self.reply(name, request))

    def reply(self, name, request):
        if name == "get_item_condition_policies":
            assert request.url.params["filter"] == "categoryIds:{183454}"
            values = [
                {"conditionDescriptorValueId": k, "conditionDescriptorValueName": v}
                for k, v in self.values.items()
            ]
            descriptor = {"conditionDescriptorId": "40001", "conditionDescriptorValues": values}
            conditions = [
                {"conditionId": "2750"},
                {"conditionId": "4000", "conditionDescriptors": [descriptor]},
            ]
            return {"itemConditionPolicies": [{"categoryId": "183454", "itemConditions": conditions}]}
        return {
            "get_default_category_tree_id": {"categoryTreeId": "3"},
            "get_item_aspects_for_category": {
                "aspects": [
                    {"localizedAspectName": "Game", "aspectConstraint": {"aspectRequired": True}},
                    {
                        "localizedAspectName": "Set",
                        "aspectConstraint": {"aspectUsage": "RECOMMENDED"},
                    },
                ]
            },
            "privilege": {"sellerRegistrationCompleted": True},
            "get_opted_in_programs": {"programs": []},
            "payment_policy": {"paymentPolicies": [{}]},
            "fulfillment_policy": {"total": 0},
            "return_policy": {"returnPolicies": []},
        }[name]


@pytest.fixture
def ebay():
    return FakeEbay()


@pytest.fixture
def keys(tmp_path):
    return {
        "data_dir": tmp_path,
        "ebay_sandbox_client_id": "Me-App-SBX-123",
        "ebay_sandbox_client_secret": "SBX-hidden",
        "ebay_sandbox_runame": "Me-App-abc",
    }


@pytest.fixture
async def client(ebay, keys):
    settings = Settings(_env_file=None, **keys)
    async with client_from(settings, httpx.MockTransport(ebay)) as client:
        yield client


def landing(**query):
    return "https://example.com/done?" + str(httpx.QueryParams(query))


async def sign_in(client):
    await client.finish_sign_in(landing(code=CODE, state="s1", expires_in="299"), "s1")


async def test_sign_in_address(client):
    url = urlsplit(client.sign_in_url("s1"))
    query = parse_qs(url.query)
    assert url.netloc == "auth.sandbox.ebay.com"
    assert query["redirect_uri"] == ["Me-App-abc"]
    assert query["state"] == ["s1"]
    assert query["scope"][0].split() == [
        "https://api.ebay.com/oauth/api_scope/sell.inventory",
        "https://api.ebay.com/oauth/api_scope/sell.account",
    ]


async def test_sign_in_is_saved_and_reused(client, ebay, keys, tmp_path):
    await sign_in(client)
    # The code reached eBay exactly once encoded, whatever characters it holds.
    assert ebay.token_forms[0]["code"] == CODE
    assert client.signed_in_until() == pytest.approx(time.time() + 47304000, abs=60)
    # Access tokens stay in memory; no secret from .env is copied to the file.
    assert set(json.loads((tmp_path / TOKEN_FILE).read_text())) == {"refresh_token", "expires_at"}

    settings = Settings(_env_file=None, **keys)
    async with client_from(settings, httpx.MockTransport(ebay)) as restarted:
        for _ in range(2):
            await restarted.get("/sell/account/v1/privilege", as_user=True)
    assert [form["grant_type"] for form in ebay.token_forms] == [
        "authorization_code",
        "refresh_token",
    ]


@pytest.mark.parametrize(
    ("address", "message"),
    [
        (landing(error="access_denied", state="s1"), "declined"),
        (landing(state="s1"), "no sign-in code"),
        ("rubbish", "no sign-in code"),
        (landing(code=CODE, state="other"), "different sign-in"),
        (landing(code=CODE), "different sign-in"),
    ],
)
async def test_bad_landing_address_saves_nothing(client, ebay, tmp_path, address, message):
    with pytest.raises(EbayError, match=message):
        await client.finish_sign_in(address, "s1")
    assert ebay.token_forms == []
    assert not (tmp_path / TOKEN_FILE).exists()


async def test_revoked_sign_in_asks_to_sign_in_again(client, ebay):
    await sign_in(client)
    ebay.token_error = "invalid_grant"
    with pytest.raises(NotSignedIn, match="Sign in again"):
        await client.get("/sell/account/v1/privilege", as_user=True)


@pytest.mark.parametrize("content", ["{", "[]", '{"refresh_token": "x", "expires_at": 1}'])
async def test_unusable_saved_sign_in(client, tmp_path, content):
    (tmp_path / TOKEN_FILE).write_text(content)
    with pytest.raises(NotSignedIn):
        await client.get("/sell/account/v1/privilege", as_user=True)


async def test_wrong_keys_name_the_settings_and_leak_nothing(client, ebay, caplog):
    caplog.set_level(logging.DEBUG)
    ebay.token_error = "invalid_client"
    with pytest.raises(EbayError, match="EBAY_SANDBOX_CLIENT_ID") as error:
        await sign_in(client)
    assert "hidden" not in str(error.value) + caplog.text
    assert CODE not in caplog.text


async def test_production_keys_are_refused(keys):
    for change in (
        {"ebay_sandbox_client_id": "Me-App-PRD-123"},
        {"ebay_sandbox_client_secret": "PRD-1"},
    ):
        with pytest.raises(EbayError, match="production keys"):
            client_from(Settings(_env_file=None, **(keys | change)))


async def test_check_reports_every_part(client, capsys):
    await sign_in(client)
    assert await ebay_cli.check(client)
    out = capsys.readouterr().out
    assert "Near Mint: 400010, eBay calls it 'Near Mint or Better'" in out
    assert "Damaged: NO MATCH" in out
    assert "Required: Game" in out
    assert "Recommended: Set" in out
    assert "Programs: none" in out
    assert "Payment: 1" in out and "Postage: 0" in out


async def test_check_before_sign_in_still_shows_public_rules(client, ebay, capsys):
    assert not await ebay_cli.check(client)
    out = capsys.readouterr().out
    assert "Required: Game" in out
    assert out.count("NOT CHECKED: Not signed in to eBay yet.") == 2
    assert not any("/sell/account/" in path for path in ebay.paths)


async def test_check_shows_a_new_damaged_value_without_using_it(client, ebay, capsys):
    ebay.values["400018"] = "Damaged"
    await ebay_cli.check(client)
    out = capsys.readouterr().out
    assert "Damaged: NO MATCH" in out
    assert "Not used by the app: 400018, 'Damaged'" in out


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(204), "no card conditions"),
        (httpx.Response(502, text="<html>"), "HTTP 502"),
        (httpx.Response(200, json={"itemConditionPolicies": [{}]}), "not in the expected form"),
        (
            httpx.Response(400, json={"errors": [{"errorId": 62001, "message": "Bad filter"}]}),
            "62001: Bad filter",
        ),
    ],
)
async def test_failed_check_is_never_a_pass(client, ebay, capsys, reply, message):
    await sign_in(client)
    ebay.replies["get_item_condition_policies"] = reply
    assert not await ebay_cli.check(client)
    out = capsys.readouterr().out
    assert "NOT CHECKED" in out and message in out
    assert "Required: Game" in out


def test_missing_settings_are_named(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("CLIENT_ID", "CLIENT_SECRET", "RUNAME"):
        monkeypatch.delenv(f"EBAY_SANDBOX_{name}", raising=False)
    monkeypatch.setenv("EBAY_SANDBOX_CLIENT_ID", "Me-App-SBX-123")
    assert ebay_cli.main(["check"]) == 1
    error = capsys.readouterr().err
    assert "EBAY_SANDBOX_CLIENT_SECRET, EBAY_SANDBOX_RUNAME" in error
    assert "CLIENT_ID" not in error
