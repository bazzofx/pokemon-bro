import io
import logging

import httpx
import pytest

from app import logging_config
from app.config import Settings
from app.logging_config import REDACTED, RedactionFilter, configure_logging
from tests.conftest import TOKEN


@pytest.fixture
def read_log(settings):
    configure_logging(settings)
    # pytest replaces its captured stderr between fixture setup and the test body.
    console = io.StringIO()
    logging_config._installed[0].setStream(console)

    def read() -> str:
        content = (settings.data_dir / "logs" / "app.log").read_text("utf-8")
        assert console.getvalue() == content  # console and file are redacted alike
        return content

    return read


def assert_no_token(content: str) -> None:
    # The prefix survives URL encoding, so this covers raw and encoded forms.
    assert TOKEN.startswith("s3cret")
    assert "s3cret" not in content


async def test_real_httpx_request_log_is_redacted(read_log):
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get("https://www.pricecharting.com/api/product", params={"t": TOKEN, "id": "6910"})
    content = read_log()
    assert "HTTP Request: GET https://www.pricecharting.com/api/product" in content
    assert f"t={REDACTED}&id=6910" in content
    assert_no_token(content)


def test_unconfigured_token_in_url_args_is_redacted(read_log):
    # Not one of our secrets, so only the parameter pattern can catch it.
    url = httpx.URL("https://example.com/api?id=1&t=othervalue&q=pikachu")
    logging.getLogger("httpx").info('HTTP Request: %s %s "%s %d %s"', "GET", url, "HTTP/1.1", 200, "OK")
    content = read_log()
    assert "othervalue" not in content
    assert f'?id=1&t={REDACTED}&q=pikachu "HTTP/1.1 200 OK"' in content


def test_exception_traceback_and_cause_are_redacted(read_log):
    try:
        try:
            raise ValueError(f"bad token {TOKEN}")
        except ValueError as cause:
            raise RuntimeError("failed https://x.test/?token=" + "othervalue") from cause
    except RuntimeError:
        logging.getLogger("test").exception("lookup failed")
    content = read_log()
    assert "Traceback" in content and "ValueError: bad token" in content
    assert f"?token={REDACTED}" in content
    assert_no_token(content)


def test_stack_info_and_mapping_args_are_redacted(read_log):
    logging.getLogger("test").warning("params %(params)s", {"params": {"t": TOKEN}}, stack_info=True)
    content = read_log()
    assert "Stack (most recent call last)" in content
    assert_no_token(content)


def test_malformed_log_call_neither_raises_nor_leaks(read_log):
    record = logging.LogRecord("test", logging.INFO, "p", 1, "one %s two %s", (TOKEN,), None)
    # Not logged normally: pytest's own handler re-raises on malformed calls.
    for handler in logging_config._installed:
        handler.handle(record)
    content = read_log()
    assert "did not match" in content
    assert_no_token(content)


def test_uvicorn_loggers_go_through_redaction(settings, capsys):
    access = logging.getLogger("uvicorn.access")
    access.addHandler(logging.StreamHandler())
    access.propagate = False
    configure_logging(settings)
    access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", "/health?token=abc", "1.1", 200)
    err = capsys.readouterr().err
    assert f"/health?token={REDACTED}" in err
    assert "abc" not in err


def test_original_record_is_not_modified():
    record = logging.LogRecord("n", logging.INFO, "p", 1, "token=%s", ("abc",), None)
    assert RedactionFilter().filter(record).getMessage() == f"token={REDACTED}"
    assert record.args == ("abc",)


@pytest.mark.parametrize(
    "text",
    [
        "https://x.test/?t=abc",
        "https://x.test/?a=1&API_KEY=abc#frag",
        "t=abc&id=1",
        "next=https%3A%2F%2Fx.test%2F%3Ft%3Dabc",
        "a%26token%3Dabc",
    ],
)
def test_token_like_parameters(text):
    redacted = RedactionFilter().redact(text)
    assert "abc" not in redacted and REDACTED in redacted


@pytest.mark.parametrize("text", ["https://x.test/?set=abc&start=abc", "count=3", "monkey=abc"])
def test_ordinary_parameters_are_kept(text):
    assert RedactionFilter().redact(text) == text


def test_reconfiguring_does_not_duplicate_lines(settings):
    configure_logging(settings)
    configure_logging(settings)
    logging.getLogger("test").info("only once")
    assert (settings.data_dir / "logs" / "app.log").read_text("utf-8").count("only once") == 1


def test_log_level_is_applied(tmp_path):
    configure_logging(Settings(_env_file=None, data_dir=tmp_path, log_level="WARNING"))
    logging.getLogger("test").info("quiet")
    assert (tmp_path / "logs" / "app.log").read_text("utf-8") == ""
