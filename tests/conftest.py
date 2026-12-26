import logging

import pytest

from app import logging_config
from app.config import Settings

TOKEN = "s3cret+token/value=="


@pytest.fixture
def settings(tmp_path):
    return Settings(_env_file=None, data_dir=tmp_path, pricecharting_api_token=TOKEN)


@pytest.fixture(autouse=True)
def restore_logging():
    root = logging.getLogger()
    level = root.level
    yield
    while logging_config._installed:
        handler = logging_config._installed.pop()
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)
