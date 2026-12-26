from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_defaults():
    settings = Settings(_env_file=None)
    assert settings.data_dir == Path("./data")
    assert settings.log_level == "INFO"
    assert settings.pricecharting_api_token is None
    assert settings.secret_values() == []


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_token_is_none(monkeypatch, blank):
    monkeypatch.setenv("PRICECHARTING_API_TOKEN", blank)
    assert Settings(_env_file=None).pricecharting_api_token is None


def test_token_is_trimmed_and_hidden_from_repr(monkeypatch):
    monkeypatch.setenv("PRICECHARTING_API_TOKEN", " abc123 ")
    settings = Settings(_env_file=None)
    assert settings.secret_values() == ["abc123"]
    assert "abc123" not in repr(settings)


def test_reads_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("LOG_LEVEL=debug\nPRICECHARTING_TIMEOUT_SECONDS=3\nUNRELATED=x\n", "utf-8")
    settings = Settings(_env_file=env)
    assert settings.log_level == "DEBUG"
    assert settings.pricecharting_timeout_seconds == 3


@pytest.mark.parametrize(
    ("name", "value"), [("LOG_LEVEL", "LOUD"), ("PRICECHARTING_TIMEOUT_SECONDS", "0")]
)
def test_invalid_values_rejected(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
