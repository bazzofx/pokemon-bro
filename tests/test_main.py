import pytest
from fastapi.testclient import TestClient
from telegram.error import InvalidToken
from telegram.ext import Application

from app import __version__
from app.config import Settings
from app.main import create_app


def test_health_reports_only_status_and_version(settings):
    with TestClient(create_app(settings)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_startup_creates_the_log_file(settings):
    with TestClient(create_app(settings)):
        pass
    assert "Application started" in (settings.data_dir / "logs" / "app.log").read_text("utf-8")


def test_rejected_bot_token_gives_a_short_clear_error(tmp_path, monkeypatch):
    async def reject(_):
        raise InvalidToken("The token `123:TEST` was rejected by the server.")

    monkeypatch.setattr(Application, "initialize", reject)
    settings = Settings(_env_file=None, data_dir=tmp_path, telegram_bot_token="123:TEST")
    with pytest.raises(RuntimeError, match="BotFather") as caught:
        with TestClient(create_app(settings)):
            pass
    assert "123:TEST" not in str(caught.value)
