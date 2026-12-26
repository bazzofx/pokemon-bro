"""Photo links. sftp is replaced; the web check runs against a fake server."""

import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.main import _photo_publisher
from app.photo_links import (
    BasePicPublisher,
    PhotoLinkError,
    PhotoPublisher,
    check_links,
    public_copy,
)


def photo(path, size=(3000, 2000), **options):
    path.parent.mkdir(exist_ok=True)
    Image.new("RGB", size, "red").save(path, **options)
    return path


def publisher(monkeypatch, reply=None, returncode=0):
    """A publisher whose sftp copies into a dict, which the fake web server serves."""
    server, commands = {}, []

    class Process:
        def __init__(self):
            self.returncode = returncode

        async def communicate(self):
            return b"", b"Permission denied"

    async def sftp(*command, cwd, **_):
        commands.append(command)
        for line in (Path(cwd) / "batch").read_text().splitlines():
            _, name, target = line.split()
            assert target == f"/cards/{name}"
            server[name] = (Path(cwd) / name).read_bytes()
        return Process()

    def web(request):
        return reply or httpx.Response(200, content=server[request.url.path.split("/")[-1]])

    monkeypatch.setattr("asyncio.create_subprocess_exec", sftp)
    made = PhotoPublisher(
        "me@host", Path("key"), "/cards/", "https://x.test/cards/", httpx.MockTransport(web)
    )
    return made, commands


def test_public_copy_is_upright_smaller_and_has_no_metadata(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # Rotated by 90 degrees.
    exif.get_ifd(0x8825)[1] = "N"  # GPS
    source = photo(tmp_path / "front.jpg", exif=exif, comment=b"secret")
    assert Image.open(source).getexif().get_ifd(0x8825)
    data = public_copy(source)
    copy = Image.open(io.BytesIO(data))
    assert copy.format == "JPEG" and copy.size == (1067, 1600)
    assert not copy.getexif() and "comment" not in copy.info


async def test_links_match_photos(tmp_path, monkeypatch):
    publish, commands = publisher(monkeypatch)
    front, back = photo(tmp_path / "front.png"), photo(tmp_path / "back.webp", (900, 1200))
    links = await publish([front, back])
    assert set(links) == {front, back} and links[front] != links[back]
    assert all(x.startswith("https://x.test/cards/") and x.endswith(".jpg") for x in links.values())
    assert commands[0][-1] == "me@host"
    assert await publish([front, back]) == links


@pytest.mark.parametrize(
    ("reply", "code", "message"),
    [
        (None, 1, "refused the upload"),
        (httpx.Response(404, content=b"no"), 0, "don't show a photo"),
        (httpx.Response(200, content=b"<html>"), 0, "don't show a photo"),
        (httpx.Response(200, content=b"\xff\xd8 cut off"), 0, "don't show a photo"),
    ],
)
async def test_unusable_links_are_refused(tmp_path, monkeypatch, reply, code, message):
    publish, _ = publisher(monkeypatch, reply, code)
    with pytest.raises(PhotoLinkError, match=message):
        await publish([photo(tmp_path / "front.jpg")])


async def test_bad_photos_are_refused_before_uploading(tmp_path, monkeypatch):
    publish, commands = publisher(monkeypatch)
    with pytest.raises(PhotoLinkError, match="too small"):
        await publish([photo(tmp_path / "front.jpg", (400, 300))])
    (tmp_path / "back.jpg").write_bytes(b"\xff\xd8\xffjunk")
    with pytest.raises(PhotoLinkError, match="not a readable"):
        await publish([tmp_path / "back.jpg"])
    assert commands == []


def picture(size):
    data = io.BytesIO()
    Image.new("RGB", size).save(data, "JPEG")
    return data.getvalue()


@pytest.mark.parametrize(
    ("link", "reply", "message"),
    [
        ("https://i.test/a.jpg", httpx.Response(200, content=picture((720, 1280))), None),
        ("https://i.test/a.jpg", httpx.Response(200, content=picture((300, 400))), "too small"),
        ("https://i.test/a", httpx.Response(200, text="<html>"), "not a photo"),
        ("https://i.test/a", httpx.Response(302, headers={"location": "/b"}), "not a photo"),
        ("https://i.test/a.jpg", httpx.Response(404, content=picture((720, 1280))), "not a photo"),
        ("http://i.test/a.jpg", httpx.Response(200), "https://"),
        ("https://i.test/a.jpg|https://i.test/b.jpg", httpx.Response(200), "one address"),
    ],
)
async def test_pasted_links_must_open_a_usable_photo(link, reply, message):
    web = httpx.MockTransport(lambda _: reply)
    if message is None:
        await check_links([link], web)
    else:
        with pytest.raises(PhotoLinkError, match=message):
            await check_links([link], web)


def basepic(tmp_path, key=None, reply=None):
    """A publisher and the requests that its fake BasePic received."""
    seen, stored = [], {}

    def web(request):
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=stored[str(request.url)])
        if reply:
            return reply
        body = request.read()
        link = f"https://basepic.com/id{len(stored)}/card.jpg"
        stored[link] = body[body.index(b"\xff\xd8") : body.rindex(b"\xff\xd9") + 2]
        answer = {"id": f"id{len(stored)}", "image_url": link, "delete_key": "remove-me"}
        return httpx.Response(201, json=answer)

    record = tmp_path / "uploads.jsonl"
    return BasePicPublisher(key, record, httpx.MockTransport(web)), seen, record


async def test_basepic_links_match_photos_and_delete_keys_are_kept(tmp_path):
    publish, seen, record = basepic(tmp_path, key="bp_test")
    front, back = photo(tmp_path / "front.jpg"), photo(tmp_path / "back.png")
    links = await publish([front, back])
    assert links == {
        front: "https://basepic.com/id0/card.jpg",
        back: "https://basepic.com/id1/card.jpg",
    }
    assert str(seen[0].url) == "https://basepic.com/api/v1/images"
    assert b'name="image"' in seen[0].content
    # The account key goes with uploads only.
    assert [r.headers.get("authorization") for r in seen] == ["Bearer bp_test"] * 2 + [None] * 2
    lines = [json.loads(line) for line in record.read_text().splitlines()]
    assert [x["image_url"] for x in lines] == list(links.values())
    assert lines[0]["delete_key"] == "remove-me" and "bp_test" not in record.read_text()


async def test_basepic_works_without_a_key(tmp_path):
    publish, seen, _ = basepic(tmp_path)
    await publish([photo(tmp_path / "front.jpg")])
    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(401, json={"error": "x"}), "BASEPIC_API_KEY"),
        (httpx.Response(429, json={"error": "x"}), "limit"),
        (httpx.Response(500, text="oops"), "did not accept"),
        (httpx.Response(201, text="<html>"), "did not accept"),
        (httpx.Response(201, json=[]), "did not accept"),
        (httpx.Response(201, json={"image_url": None}), "did not accept"),
        (httpx.Response(201, json={"image_url": "https://other.test/a.jpg"}), "did not accept"),
    ],
)
async def test_basepic_refusals_are_explained(tmp_path, reply, message):
    publish, _, record = basepic(tmp_path, reply=reply)
    with pytest.raises(PhotoLinkError, match=message):
        await publish([photo(tmp_path / "front.jpg")])
    assert not record.exists()


async def test_basepic_gets_nothing_when_one_photo_is_bad(tmp_path):
    publish, seen, _ = basepic(tmp_path)
    with pytest.raises(PhotoLinkError, match="too small"):
        await publish([photo(tmp_path / "front.jpg"), photo(tmp_path / "back.jpg", (400, 300))])
    assert seen == []


@pytest.mark.parametrize(
    ("host", "expected"),
    [("BasePic", BasePicPublisher), ("server", PhotoPublisher), ("", PhotoPublisher)],
)
def test_photo_host_setting_chooses_the_uploader(tmp_path, host, expected):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        photo_host=host,
        photo_ssh_target="me@host",
        photo_ssh_key="key",
        photo_remote_folder="/cards",
        photo_base_url="https://x.test",
    )
    assert type(_photo_publisher(settings)) is expected
