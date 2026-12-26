"""Checks and storage for uploaded card photos."""

import hashlib
from pathlib import Path

# Telegram bots cannot download files over 20 MB; eBay's own limit is 12 MB.
MAX_PHOTO_BYTES = 12 * 1024 * 1024


class InvalidPhoto(ValueError):
    """The message is safe to show to the user."""


def save_photo(images_dir: Path, workflow_id: int, side: str, data: bytes) -> tuple[Path, str]:
    """Return the saved path and its SHA-256. The name never comes from the upload."""
    if len(data) > MAX_PHOTO_BYTES:
        raise InvalidPhoto("That photo is too large. The limit is 12 MB.")
    path = images_dir / str(workflow_id) / f"{side}{_extension(data)}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


def _extension(data: bytes) -> str:
    """Judge by content: file names and MIME types are set by the sender."""
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    raise InvalidPhoto("Please send a JPEG, PNG or WebP photo.")
