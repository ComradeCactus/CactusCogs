import asyncio
import base64
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from PIL import Image, ImageDraw, ImageFont, features
from thumbhash import rgba_to_thumb_hash

import weeedcog.media as media
import weeedcog.weeed as weeed
from weeedcog.media import ComicMedia, MediaUnavailable
from weeedcog.textwrapper import InlineText, text_width
from weeedcog.weeed import WeeedBot


FONT = Path(__file__).resolve().parents[1] / "weeedcog/data/font/ComicBD.ttf"


def image_bytes(color="red", format="PNG"):
    output = BytesIO()
    Image.new("RGB", (32, 32), color).save(output, format=format)
    return output.getvalue()


def attachment(url, content_type="image/png", spoiler=False, size=100):
    return SimpleNamespace(
        url=url, content_type=content_type, width=32, height=32, size=size,
        is_spoiler=lambda: spoiler,
    )


def message(content="", attachments=(), author_id=1, guild=None):
    return SimpleNamespace(
        content=content, attachments=attachments,
        author=SimpleNamespace(id=author_id), guild=guild,
    )


def test_loads_repeated_emoji_once_and_first_image_without_exposing_spoilers(monkeypatch):
    async def download(session, url, limit, budget):
        if "missing" in url:
            raise MediaUnavailable("missing")
        return image_bytes(format="GIF" if ".gif?" in url else "PNG")

    downloader = AsyncMock(side_effect=download)
    monkeypatch.setattr(media, "_download", downloader)
    messages = [
        message(
            "<:GES_Think:740643171557572731> <:GES_Think:740643171557572731> "
            "<a:dance:123>",
            [
                attachment("https://cdn.discordapp.com/file", content_type="text/plain"),
                attachment("https://cdn.discordapp.com/first"),
                attachment("https://cdn.discordapp.com/second"),
            ],
        ),
        message(attachments=[
            attachment("https://cdn.discordapp.com/secret", spoiler=True),
            attachment("https://cdn.discordapp.com/other"),
        ]),
        message(attachments=[attachment("https://cdn.discordapp.com/missing")]),
    ]

    result = asyncio.run(media.load_media(messages))

    assert set(result.emojis) == {"740643171557572731", "123"}
    assert set(result.images) == {0}
    assert result.images[0].size == (32, 32)
    assert result.spoilers == {1}
    assert result.unavailable_images == {2}
    assert result.unavailable == 1
    urls = [call.args[1] for call in downloader.await_args_list]
    assert len(urls) == 4
    assert "https://cdn.discordapp.com/first" in urls
    assert any(url.endswith("/123.gif?size=32") for url in urls)
    assert not any(url.endswith(("/second", "/secret", "/other")) for url in urls)


def test_unavailable_emoji_falls_back_to_name(monkeypatch):
    monkeypatch.setattr(media, "_download", AsyncMock(side_effect=MediaUnavailable("missing")))
    result = asyncio.run(media.load_media([message("hello <:GES_Think:123>")]))
    font = ImageFont.truetype(str(FONT), 15)
    layout = InlineText("hello <:GES_Think:123>", font, 300, result.emojis)

    assert result.unavailable == 1
    assert layout.wrapped == "hello :GES_Think:"


def test_image_count_and_size_limits_are_reported(monkeypatch):
    monkeypatch.setattr(media, "MAX_IMAGES", 1)
    downloader = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(media, "_download", downloader)
    messages = [
        message(attachments=[attachment("https://cdn.discordapp.com/first")]),
        message(attachments=[attachment("https://cdn.discordapp.com/second")]),
        message(attachments=[attachment("https://cdn.discordapp.com/large", size=media.MAX_IMAGE_BYTES + 1)]),
    ]

    result = asyncio.run(media.load_media(messages))

    assert set(result.images) == {0}
    assert result.unavailable_images == {1, 2}
    assert result.unavailable == 2
    downloader.assert_awaited_once()


def sticker(format_type=1, name="wave"):
    return discord.StickerItem(
        state=None, data={"id": "123", "name": name, "format_type": format_type},
    )


@pytest.mark.parametrize("format_type", [1, 2, 4])
def test_sticker_uses_first_frame_and_image_limits(monkeypatch, format_type):
    output = BytesIO()
    first = Image.new("RGB", (192, 96), "red")
    file_format = "GIF" if format_type == 4 else "PNG"
    first.save(
        output, format=file_format, save_all=True,
        append_images=[Image.new("RGB", first.size, "blue")],
    )
    downloader = AsyncMock(return_value=output.getvalue())
    monkeypatch.setattr(media, "_download", downloader)
    item = message()
    item.stickers = [sticker(format_type)]

    result = asyncio.run(media.load_media([item]))

    assert result.images[0].size == (96, 48)
    assert result.images[0].getpixel((0, 0))[:3] == (255, 0, 0)
    assert not result.unavailable_stickers and result.unavailable == 0
    assert downloader.await_args.args[1] == item.stickers[0].url
    assert downloader.await_args.args[2] == media.MAX_IMAGE_BYTES


def test_sticker_fallback_and_image_priority(monkeypatch):
    downloader = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(media, "_download", downloader)
    unsupported = message()
    unsupported.stickers = [sticker(3)]
    with_image = message(attachments=[attachment("https://cdn.discordapp.com/image")])
    with_image.stickers = [sticker()]
    with_spoiler = message(attachments=[attachment("https://cdn.discordapp.com/secret", spoiler=True)])
    with_spoiler.stickers = [sticker()]

    result = asyncio.run(media.load_media([unsupported, with_image, with_spoiler]))

    assert result.unavailable_stickers == {0: "wave"}
    assert result.unavailable == 1
    assert result.spoilers == {2}
    assert set(result.images) == {1}
    downloader.assert_awaited_once()


def test_sticker_uses_first_supported_format(monkeypatch):
    downloader = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(media, "_download", downloader)
    item = message()
    item.stickers = [sticker(3), sticker(1)]

    result = asyncio.run(media.load_media([item]))

    assert set(result.images) == {0} and result.unavailable == 0
    assert downloader.await_args.args[1] == item.stickers[1].url


def test_failed_sticker_is_reported(monkeypatch):
    monkeypatch.setattr(media, "_download", AsyncMock(side_effect=MediaUnavailable("missing")))
    item = message()
    item.stickers = [sticker()]

    result = asyncio.run(media.load_media([item]))

    assert result.unavailable_stickers == {0: "wave"}
    assert result.unavailable == 1
    assert not result.images and not result.unavailable_images


def test_sticker_shares_image_count_limit(monkeypatch):
    monkeypatch.setattr(media, "MAX_IMAGES", 1)
    downloader = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(media, "_download", downloader)
    first = message(attachments=[attachment("https://cdn.discordapp.com/image")])
    second = message()
    second.stickers = [sticker()]

    result = asyncio.run(media.load_media([first, second]))

    assert set(result.images) == {0}
    assert result.unavailable_stickers == {1: "wave"} and result.unavailable == 1
    downloader.assert_awaited_once()


def test_inline_emoji_is_measured_drawn_and_wrapped():
    font = ImageFont.truetype(str(FONT), 15)
    emoji = Image.new("RGBA", (16, 16), (255, 0, 254, 255))
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    width = text_width(draw, "hello", font) + 16
    text = "hello<:GES_Think:123> next"
    layout = InlineText(text, font, width, {"123": emoji})
    canvas = Image.new("RGBA", (200, 100), "black")

    layout.render(canvas, ImageDraw.Draw(canvas), (0, 0))

    assert layout.line_count == 2
    assert layout.lines[0][1] == width
    assert canvas.getpixel((text_width(draw, "hello", font), layout.line_height - 16)) == (
        255, 0, 254, 255
    )


def test_missing_emoji_is_named_when_other_emoji_is_available():
    font = ImageFont.truetype(str(FONT), 15)
    emoji = Image.new("RGBA", (16, 16), "red")
    layout = InlineText("<:present:123> <:missing_name:456>", font, 300, {"123": emoji})

    assert ":missing_name:" in layout.lines[0][0]
    assert all(not isinstance(part, str) or "456" not in part for part in layout.lines[0][0])


def test_consecutive_emoji_wrap_without_spaces():
    font = ImageFont.truetype(str(FONT), 15)
    emoji = Image.new("RGBA", (16, 16), "red")
    layout = InlineText("<:smile:123>" * 23, font, 300, {"123": emoji})

    assert layout.line_count == 2
    assert [width for _, width in layout.lines] == [288, 80]
    assert sum(len(parts) for parts, _ in layout.lines) == 23


def test_animated_media_uses_first_frame_and_rejects_large_images(monkeypatch):
    output = BytesIO()
    first = Image.new("RGB", (10, 10), "red")
    first.save(output, format="GIF", save_all=True, append_images=[Image.new("RGB", (10, 10), "blue")])
    assert media._decode_image(output.getvalue(), 64).getpixel((0, 0))[:3] == (255, 0, 0)
    monkeypatch.setattr(media, "MAX_PIXELS", 50)
    with pytest.raises(MediaUnavailable):
        media._decode_image(output.getvalue(), 64)


@pytest.mark.parametrize(
    "url",
    ["https://example.com/image.png", "http://cdn.discordapp.com/x",
     "https://cdn.discordapp.com@example.com/x", "https://cdn.discordapp.com:444/x"],
)
def test_media_download_rejects_untrusted_urls(url):
    session = SimpleNamespace(get=Mock())
    with pytest.raises(MediaUnavailable):
        asyncio.run(media._download(session, url, 100, [0]))
    session.get.assert_not_called()


def test_download_enforces_streaming_limit_and_disables_redirects():
    class Response:
        status = 200
        content_length = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield b"123456"
            yield b"789012"

    session = SimpleNamespace(get=Mock(return_value=Response()))
    with pytest.raises(MediaUnavailable):
        asyncio.run(media._download(session, "https://cdn.discordapp.com/x", 10, [0]))
    session.get.assert_called_once_with("https://cdn.discordapp.com/x", allow_redirects=False)


def test_load_media_streams_and_decodes_discord_assets(monkeypatch):
    class Response:
        status = 200
        content_length = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        @property
        def content(self):
            return self

        async def iter_chunked(self, size):
            yield image_bytes("blue")

    class Session:
        def __init__(self, **kwargs):
            self.get = Mock(return_value=Response())

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    session = Session()
    monkeypatch.setattr(media.aiohttp, "ClientSession", lambda **kwargs: session)
    item = message("<:test_emoji:123>", [attachment("https://cdn.discordapp.com/image")])

    result = asyncio.run(media.load_media([item]))

    assert result.unavailable == 0
    assert result.emojis["123"].size == (32, 32)
    assert result.images[0].getpixel((0, 0)) == (0, 0, 255, 255)
    assert session.get.call_count == 2
    assert all(call.kwargs["allow_redirects"] is False for call in session.get.call_args_list)


def test_custom_emoji_retains_image_sized_source(monkeypatch):
    output = BytesIO()
    Image.new("RGBA", (128, 128), "red").save(output, "PNG")
    downloader = AsyncMock(return_value=output.getvalue())
    monkeypatch.setattr(media, "_download", downloader)

    result = asyncio.run(media.load_media([
        message("inline <:test_emoji:123>"), message("<:test_emoji:123>"),
    ]))

    assert result.emojis["123"].size == (96, 96)
    downloader.assert_awaited_once()
    assert downloader.await_args.args[1].endswith("/123.png?size=128")


def video_attachment(id=123, spoiler=False):
    return SimpleNamespace(
        id=id, content_type="video/mp4", filename="video.mp4",
        url=f"https://cdn.discordapp.com/attachments/{id}/video.mp4",
        proxy_url=f"https://media.discordapp.net/attachments/{id}/video.mp4",
        is_spoiler=lambda: spoiler,
    )


def thumbhash_placeholder():
    return base64.b64encode(rgba_to_thumb_hash(1, 1, bytes([255, 0, 0, 255]))).decode()


def test_video_preview_uses_embed_thumbnail_before_raw_fetch(monkeypatch):
    item = message("caption", [video_attachment()])
    item.embeds = [SimpleNamespace(
        video=SimpleNamespace(url=item.attachments[0].url, proxy_url=None),
        thumbnail=SimpleNamespace(
            proxy_url="https://media.discordapp.net/thumbnail.png", placeholder=None,
        ),
    )]
    downloader = AsyncMock(return_value=image_bytes())
    monkeypatch.setattr(media, "_download", downloader)
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock()))
    result = ComicMedia()

    spoilers = asyncio.run(media.load_video_previews([(item, item)], result, bot))

    assert not spoilers and result.images[0].size == (32, 32)
    assert result.unavailable == 0
    bot.http.get_message.assert_not_awaited()


def test_video_placeholders_include_forwarded_snapshots_and_deduplicate_fetch():
    video = video_attachment()
    snapshot = message("", [video_attachment(456)])
    item = message("", [video])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    item.message_snapshots = [snapshot]
    placeholder = thumbhash_placeholder()
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{"id": "123", "placeholder": placeholder}],
        "message_snapshots": [{"message": {
            "attachments": [{"id": "456", "placeholder": placeholder}],
        }}],
    })))
    result = ComicMedia()

    asyncio.run(media.load_video_previews([(item, item), (item, snapshot)], result, bot))

    assert result.unavailable == 0
    assert [result.images[i].size for i in (0, 1)] == [(96, 96), (96, 96)]
    bot.http.get_message.assert_awaited_once_with(99, 42)


def test_video_failed_thumbnail_uses_raw_placeholder(monkeypatch):
    item = message("", [video_attachment()])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    item.embeds = [SimpleNamespace(
        video=SimpleNamespace(url=item.attachments[0].url, proxy_url=None),
        thumbnail=SimpleNamespace(
            proxy_url="https://media.discordapp.net/thumbnail.png", placeholder=None,
        ),
    )]
    monkeypatch.setattr(media, "_download", AsyncMock(side_effect=MediaUnavailable("missing")))
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{"id": "123", "placeholder": thumbhash_placeholder()}],
    })))
    result = ComicMedia()

    asyncio.run(media.load_video_previews([(item, item)], result, bot))

    assert result.images[0].size == (96, 96)
    assert result.unavailable == 0


def test_video_spoiler_and_invalid_placeholder_do_not_expose_video():
    hidden = message("", [video_attachment(spoiler=True)])
    item = message("", [video_attachment(456)])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{"id": "456", "placeholder": "not-base64!"}],
    })))
    result = ComicMedia()

    spoilers = asyncio.run(media.load_video_previews([(hidden, hidden), (item, item)], result, bot))

    assert spoilers == {0}
    assert not result.images and result.unavailable == 1
    bot.http.get_message.assert_awaited_once()


def test_untyped_video_is_not_downloaded_as_an_image(monkeypatch):
    video = video_attachment()
    video.content_type = None
    video.width, video.height = 1920, 1080
    downloader = AsyncMock()
    monkeypatch.setattr(media, "_download", downloader)

    result = asyncio.run(media.load_media([message("", [video])]))

    assert not result.images and result.unavailable == 0
    downloader.assert_not_awaited()


def test_video_preview_fetch_failure_is_reported():
    item = message("", [video_attachment()])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(side_effect=OSError("offline"))))
    result = ComicMedia()

    asyncio.run(media.load_video_previews([(item, item)], result, bot))

    assert not result.images and result.unavailable == 1


def test_video_raw_thumbnail_is_fetched_before_placeholder(monkeypatch):
    item = message("", [video_attachment()])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{
            "id": "123", "placeholder": thumbhash_placeholder(),
            "thumbnail": {"proxy_url": "https://media.discordapp.net/poster.png"},
        }],
    })))
    downloader = AsyncMock(return_value=image_bytes("blue"))
    monkeypatch.setattr(media, "_download", downloader)
    result = ComicMedia()

    asyncio.run(media.load_video_previews([(item, item)], result, bot))

    assert result.images[0].getpixel((0, 0)) == (0, 0, 255, 255)
    assert result.unavailable == 0
    assert downloader.await_args.args[1] == "https://media.discordapp.net/poster.png"


def test_video_raw_thumbnail_failure_uses_placeholder(monkeypatch):
    item = message("", [video_attachment()])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{
            "id": "123", "placeholder": thumbhash_placeholder(),
            "thumbnail": {"proxy_url": "https://media.discordapp.net/poster.png"},
        }],
    })))
    monkeypatch.setattr(media, "_download", AsyncMock(side_effect=MediaUnavailable("missing")))
    result = ComicMedia()

    asyncio.run(media.load_video_previews([(item, item)], result, bot))

    assert result.images[0].size == (96, 96)
    assert result.unavailable == 0


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_video_without_preview_renders_large_camera_with_caption():
    item = message("a caption", [video_attachment()])
    item.id = 42
    item.channel = SimpleNamespace(id=99)
    item.guild = SimpleNamespace()
    bot = SimpleNamespace(http=SimpleNamespace(get_message=AsyncMock(return_value={
        "attachments": [{"id": "123"}],
    })))

    async def build():
        cog = make_cog()
        cog.bot = bot
        return await cog._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "a caption"
    assert max(panels[0][0]["image"].size) == 96


def make_cog():
    cog = WeeedBot(None)
    config = SimpleNamespace(
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="beach-paradise-beach-desktop.jpg"),
        comic_text=AsyncMock(return_value=None),
        font=AsyncMock(return_value="ComicBD.ttf"),
    )
    cog.config = SimpleNamespace(guild=lambda guild: config)
    return cog


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_sticker_preserves_inline_emoji_and_forwarded_stickers(monkeypatch):
    output = BytesIO()
    Image.new("RGB", (192, 192), "red").save(output, "PNG")
    monkeypatch.setattr(media, "_download", AsyncMock(return_value=output.getvalue()))
    first = message("😀")
    first.stickers = [sticker()]
    forwarded = message()
    snapshot = message()
    snapshot.stickers = [sticker()]
    forwarded.message_snapshots = [snapshot]
    first.guild = forwarded.guild = SimpleNamespace()

    async def build():
        return await make_cog()._messages_to_comicdata([first, forwarded])

    panels, unavailable, errors = asyncio.run(build())
    entries = [entry for panel in panels for entry in panel]
    assert not unavailable and not errors
    assert entries[0]["text"] == "😀" and entries[0]["image"].size == (96, 96)
    assert max(entries[0]["layout"].lines[0][0][0].size) == 16
    assert entries[1]["text"] == "⏩" and entries[1]["image"].size == (96, 96)


def test_unavailable_sticker_is_labeled_in_comic():
    item = message("caption", guild=SimpleNamespace())
    item.stickers = [sticker(3)]

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert unavailable == 1 and not errors
    assert panels[0][0]["text"] == "caption\n[sticker unavailable: wave]"


def test_image_only_and_inline_emoji_render_in_comic(monkeypatch):
    emoji = Image.new("RGBA", (16, 16), (255, 0, 254, 255))
    thumbnail = Image.new("RGBA", (64, 64), (0, 255, 1, 255))
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(
            emojis={"123": emoji}, images={1: thumbnail}
        ))
    )
    guild = SimpleNamespace(filesize_limit=8_000_000)
    messages = [
        message("Hi <:GES_Think:123>!", author_id=1, guild=guild),
        message("", author_id=2, guild=guild),
    ]

    async def history(**kwargs):
        for item in reversed(messages):
            yield item

    ctx = SimpleNamespace(
        guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock()
    )
    async def render():
        await WeeedBot.comic.callback(make_cog(), ctx, 2)

    asyncio.run(render())
    output = ctx.send.await_args.kwargs["file"]
    output.fp.seek(0)
    image = Image.open(output.fp).convert("RGB")

    assert image.size == (450, 300)
    colors = dict((color, count) for count, color in image.getcolors(450 * 300))
    assert colors[(255, 0, 254)] == 16 * 16
    assert colors[(0, 255, 1)] == 64 * 64


def test_crowded_message_gets_image_continuation_and_spoiler_marker(monkeypatch):
    thumbnail = Image.new("RGBA", (64, 64), "green")
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(images={0: thumbnail}, spoilers={1}))
    )
    guild = SimpleNamespace()
    messages = [
        message("word " * 400, author_id=1, guild=guild),
        message("", author_id=2, guild=guild),
    ]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, unicode_errors = asyncio.run(build())

    assert unavailable == 0
    assert unicode_errors == []
    assert panels[0][0]["image"] is None
    assert panels[1][0]["image"] is thumbnail
    assert panels[1][0]["text"] == ""
    assert panels[2][0]["layout"].wrapped == "[spoiler image omitted]"


def test_unavailable_media_is_reported_after_comic(monkeypatch):
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(
            unavailable_images={0}, unavailable=1
        ))
    )
    guild = SimpleNamespace(filesize_limit=8_000_000)
    item = message("", author_id=1, guild=guild)

    async def history(**kwargs):
        yield item

    ctx = SimpleNamespace(
        guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock()
    )

    async def render():
        await WeeedBot.comic.callback(make_cog(), ctx, 1)

    asyncio.run(render())
    assert ctx.send.await_count == 2
    assert ctx.send.await_args_list[0].kwargs["file"].filename == "comic.png"
    assert "1 media item(s) could not be displayed" in ctx.send.await_args_list[1].args[0]
