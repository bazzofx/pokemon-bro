"""Public links for card photos: upload to BasePic or your own server, then check each link."""

import asyncio
import hashlib
import io
import json
import logging
import tempfile
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

import httpx
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# eBay blocks listings below 500 px and recommends at least 1000.
MIN_SIDE, MAX_SIDE = 500, 1600
_UPLOAD_SECONDS = 180
BASEPIC = "https://basepic.com/"


class PhotoLinkError(Exception):
    """The message is safe to show to the user."""


class PhotoPublisher:
    def __init__(
        self,
        target: str,
        key: Path,
        folder: str,
        base_url: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._target = target
        self._folder = folder.rstrip("/")
        self._key = key
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def __call__(self, photos: Iterable[Path]) -> dict[Path, str]:
        """Return the public link of every photo, or raise if any one is not available."""
        names: dict[Path, str] = {}
        with tempfile.TemporaryDirectory() as folder:
            for photo in photos:
                data = await asyncio.to_thread(public_copy, photo)
                # Named by content: sending a photo again reuses its link, and nobody
                # can guess the link of a photo they have not seen.
                names[photo] = f"{hashlib.sha256(data).hexdigest()[:32]}.jpg"
                (Path(folder) / names[photo]).write_bytes(data)
            await self._copy(folder, sorted(set(names.values())))
        links = {photo: f"{self._base_url}/{name}" for photo, name in names.items()}
        async with httpx.AsyncClient(transport=self._transport, timeout=30) as client:
            await asyncio.gather(*(_check_photo(client, link) for link in links.values()))
        return links

    async def _copy(self, folder: str, names: list[str]) -> None:
        # Not scp: older versions need a shell, which an upload-only login doesn't have.
        # A batch file makes sftp stop at the first failed upload.
        (Path(folder) / "batch").write_text(
            "".join(f"put {name} {self._folder}/{name}\n" for name in names), newline="\n"
        )
        command = ["sftp", "-q", "-b", "batch", "-i", str(self._key), "-o", "BatchMode=yes"]
        command += ["-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=20", self._target]
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=folder,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            logger.exception("Could not run sftp")
            raise PhotoLinkError("The photos were not uploaded: sftp is not installed.") from None
        try:
            _, errors = await asyncio.wait_for(process.communicate(), _UPLOAD_SECONDS)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise PhotoLinkError("Uploading the photos took too long.") from None
        if process.returncode:
            logger.error("sftp failed: %s", errors.decode(errors="replace").strip())
            raise PhotoLinkError("The photo server refused the upload. The log has the details.")


class BasePicPublisher:
    """Uploads to basepic.com. See https://basepic.com/developers and its terms.

    Without an account key, BasePic deletes a photo after 15 days in most cases.
    """

    def __init__(
        self,
        key: str | None,
        record: Path,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._record = record
        self._transport = transport

    async def __call__(self, photos: Iterable[Path]) -> dict[Path, str]:
        """Return the public link of every photo, or raise if any one is not available."""
        # All are read first, so a bad photo stops the upload before it starts.
        copies = {photo: await asyncio.to_thread(public_copy, photo) for photo in photos}
        links: dict[Path, str] = {}
        async with httpx.AsyncClient(transport=self._transport, timeout=60) as client:
            for photo, data in copies.items():
                links[photo] = await self._upload(client, photo, data)
            await asyncio.gather(*(_check_photo(client, link) for link in links.values()))
        return links

    async def _upload(self, client: httpx.AsyncClient, photo: Path, data: bytes) -> str:
        try:
            # The key is sent only here, never when a link is checked.
            response = await client.post(
                f"{BASEPIC}api/v1/images",
                headers=self._headers,
                files={"image": ("card.jpg", data, "image/jpeg")},
            )
        except httpx.HTTPError as exc:
            logger.error("BasePic upload failed: %s", type(exc).__name__)
            raise PhotoLinkError("BasePic could not be reached.") from None
        if response.status_code == 401:
            raise PhotoLinkError("BasePic refused the key. Check BASEPIC_API_KEY in .env.")
        if response.status_code == 429:
            raise PhotoLinkError("BasePic's upload limit is reached. Try again in an hour.")
        try:
            answer = response.json() if response.status_code == 201 else {}
            link = answer["image_url"]
            usable = link.startswith(BASEPIC) and "|" not in link
        except (ValueError, KeyError, TypeError, AttributeError):
            usable = False
        if not usable:
            logger.error("BasePic answered an upload with HTTP %s", response.status_code)
            raise PhotoLinkError("BasePic did not accept a photo. The log has the details.")
        self._remember(photo, answer)
        return link

    def _remember(self, photo: Path, answer: dict) -> None:
        """Keep the delete key: without an account it is the only way to remove a photo."""
        line = {
            "uploaded": datetime.now().isoformat(timespec="seconds"),
            "photo": f"{photo.parent.name}/{photo.name}",
            **{name: answer.get(name) for name in ("id", "image_url", "expires_at", "delete_key")},
        }
        try:
            with self._record.open("a", encoding="utf-8") as file:
                file.write(json.dumps(line) + "\n")
        except OSError:
            logger.exception("Could not save the BasePic delete key")


async def _check_photo(client: httpx.AsyncClient, link: str) -> None:
    try:
        response = await client.get(link)
    except httpx.HTTPError:
        raise PhotoLinkError("The photos were uploaded, but their links don't open.") from None
    # The last two bytes show that the whole file arrived.
    complete = response.content[:2] == b"\xff\xd8" and response.content[-2:] == b"\xff\xd9"
    if response.status_code != 200 or not complete:
        logger.error("%s returned HTTP %s", link, response.status_code)
        raise PhotoLinkError("The photos were uploaded, but their links don't show a photo.")


async def check_links(
    links: Iterable[str], transport: httpx.AsyncBaseTransport | None = None
) -> None:
    """Raise unless every link the user pasted opens a photo that eBay can use."""
    async with httpx.AsyncClient(transport=transport, timeout=30) as client:
        for number, link in enumerate(links, start=1):
            if not link.startswith("https://") or "|" in link:
                raise PhotoLinkError(f"Link {number} must start with https:// and hold one address.")
            try:
                response = await client.get(link)
            except (httpx.HTTPError, httpx.InvalidURL):
                raise PhotoLinkError(f"Link {number} doesn't open.") from None
            try:
                response.raise_for_status()
                with Image.open(io.BytesIO(response.content)) as picture:
                    size = picture.size
            except Exception:
                logger.warning("Photo link %s returned HTTP %s", number, response.status_code)
                raise PhotoLinkError(
                    f"Link {number} opens a web page or an error, not a photo. Copy the"
                    " direct link, which usually ends in .jpg."
                ) from None
            if max(size) < MIN_SIDE:
                raise PhotoLinkError(
                    f"The photo at link {number} is too small for eBay, which needs {MIN_SIDE} pixels."
                )


def public_copy(photo: Path) -> bytes:
    """An upright JPEG without the original's metadata, which can hold a GPS position."""
    try:
        with Image.open(photo) as original:
            picture = ImageOps.exif_transpose(original)
            colours = picture.info.get("icc_profile")
            picture = picture.convert("RGB")
    except Exception:
        logger.exception("Could not read %s", photo)
        raise PhotoLinkError(f"{photo.parent.name}/{photo.name} is not a readable photo.") from None
    if max(picture.size) < MIN_SIDE:
        raise PhotoLinkError(
            f"{photo.parent.name}/{photo.name} is too small for eBay, which needs {MIN_SIDE} pixels."
        )
    picture.thumbnail((MAX_SIDE, MAX_SIDE))
    picture.info = {}
    output = io.BytesIO()
    picture.save(output, "JPEG", quality=90, icc_profile=colours)
    return output.getvalue()
