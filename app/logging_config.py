import copy
import logging
import re
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from urllib.parse import quote, quote_plus

from app.config import Settings

REDACTED = "[REDACTED]"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# "%26", "%3F" and "%3D" cover a URL that is itself encoded inside another one.
_SENSITIVE_PARAM = re.compile(
    r"""((?:(?<![\w-])|(?<=%26)|(?<=%3F))
        (?:t|token|access_token|refresh_token|id_token|api_?key|key|secret|client_secret|password)
        (?:=|%3D))
        [^&\s"'<>\#]+""",
    re.IGNORECASE | re.VERBOSE,
)


class RedactionFilter(logging.Filter):
    """Attach to handlers, not loggers: logger filters are skipped for propagated records."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        forms = {form for s in secrets if s for form in (s, quote(s, safe=""), quote_plus(s))}
        ordered = sorted(forms, key=len, reverse=True)
        self._secrets = re.compile("|".join(map(re.escape, ordered))) if ordered else None

    def redact(self, text: str) -> str:
        if self._secrets:
            text = self._secrets.sub(REDACTED, text)
        return _SENSITIVE_PARAM.sub(lambda m: m.group(1) + REDACTED, text)

    def filter(self, record: logging.LogRecord) -> logging.LogRecord:
        # Copied so that handlers we do not own still see the original record.
        clean = copy.copy(record)
        try:
            message = record.getMessage()
        except Exception:
            # Left alone, logging would dump the raw args to stderr.
            message = f"{record.msg} (log arguments did not match the format string)"
        clean.msg = self.redact(message)
        clean.args = ()
        if record.exc_info:
            clean.exc_text = self.redact(logging.Formatter().formatException(record.exc_info))
            clean.exc_info = None
        elif record.exc_text:
            clean.exc_text = self.redact(record.exc_text)
        if record.stack_info:
            clean.stack_info = self.redact(record.stack_info)
        return clean


_installed: list[logging.Handler] = []


def configure_logging(settings: Settings) -> None:
    """Send all logging, uvicorn's included, to redacted console and file handlers."""
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(
            log_dir / "app.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        ),
    ]
    redaction = RedactionFilter(settings.secret_values())
    formatter = logging.Formatter(LOG_FORMAT)

    root = logging.getLogger()
    while _installed:
        old = _installed.pop()
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.addFilter(redaction)
        handler.setFormatter(formatter)
        root.addHandler(handler)
        _installed.append(handler)
    root.setLevel(settings.log_level)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
