import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from PIL import Image, ImageFont, features
from redbot.core import commands

import weeedcog.media as media
import weeedcog.textwrapper as textwrapper
import weeedcog.weeed as weeed
from weeedcog.formatting import emoji_only_size, emoji_spans, format_urls
from weeedcog.media import ComicMedia
from weeedcog.textwrapper import InlineText, UnicodeEmojiRenderer
from weeedcog.weeed import WeeedBot


FONT_DIR = Path(__file__).resolve().parents[1] / "weeedcog" / "data" / "font"


def make_message(content, attachments=(), author_id=1):
    return SimpleNamespace(
        content=content, attachments=attachments,
        author=SimpleNamespace(id=author_id), guild=SimpleNamespace(),
    )


def make_cog():
    cog = WeeedBot(None)
    config = SimpleNamespace(
        font=AsyncMock(return_value="ComicBD.ttf"),
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="beach-paradise-beach-desktop.jpg"),
        comic_text=AsyncMock(return_value=None),
    )
    cog.config = SimpleNamespace(guild=lambda guild: config)
    return cog


@pytest.mark.parametrize(
    ("text", "attachments", "expected"),
    [
        ("😀", (), 21),
        ("😀" * 7, (), 21),
        ("😀" * 8, (), 16),
        ("😀 👩‍💻 👍🏽 🇺🇸 1️⃣ <:party:123> ❤️", (), 21),
        ("😀 👩‍💻 👍🏽 🇺🇸 1️⃣ <:party:123> ❤️ 🎉", (), 16),
        ("hello 😀", (), 16),
        ("😀!", (), 16),
        ("😀", (object(),), 16),
        ("   ", (), 16),
    ],
)
def test_emoji_only_size_counts_complete_sequences(text, attachments, expected):
    assert emoji_only_size(text, attachments) == expected


def test_emoji_spans_preserve_sequences_and_text_presentation():
    spans = emoji_spans("x 👩‍💻 👍🏽 🇺🇸 1️⃣ <:party:123> ❤︎")
    assert [span.value for span in spans] == ["👩‍💻", "👍🏽", "🇺🇸", "1️⃣", "<:party:123>"]


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
@pytest.mark.parametrize("value", ["😀", "👩‍💻", "👍🏽", "🇺🇸", "1️⃣", "❤️"])
def test_unicode_font_renders_color_emoji_sequences(value):
    renderer = UnicodeEmojiRenderer(str(FONT_DIR / "NotoColorEmoji.ttf"))
    normal = renderer.render(value, 16)
    larger = renderer.render(value, 21)

    assert normal is not None and max(normal.size) == 16
    assert larger is not None and max(larger.size) == 21
    assert len({pixel for pixel in larger.getdata() if pixel[3]}) > 1
    assert not renderer.errors


def test_missing_shaping_support_falls_back_and_reports(monkeypatch):
    monkeypatch.setattr(textwrapper.features, "check", lambda name: False)
    renderer = UnicodeEmojiRenderer(str(FONT_DIR / "NotoColorEmoji.ttf"))
    font = ImageFont.truetype(str(FONT_DIR / "ComicBD.ttf"), 15)

    layout = InlineText("Hi 😀", font, 300, {}, renderer)

    assert layout.wrapped == "Hi :grinning_face:"
    assert renderer.errors == {"Pillow lacks libraqm text-shaping support"}


def test_missing_shaping_support_is_reported_to_command_user(monkeypatch):
    monkeypatch.setattr(textwrapper.features, "check", lambda name: False)
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    item = make_message("😀")
    item.guild = guild

    async def history(**kwargs):
        yield item

    ctx = SimpleNamespace(
        guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock()
    )

    async def render():
        await WeeedBot.comic.callback(make_cog(), ctx, 1)

    asyncio.run(render())
    assert ctx.send.await_count == 2
    assert "Pillow lacks libraqm" in ctx.send.await_args_list[1].args[0]


def test_custom_and_unicode_emoji_use_requested_size():
    class Renderer:
        def render(self, value, size):
            return Image.new("RGBA", (size, size), "blue")

    font = ImageFont.truetype(str(FONT_DIR / "ComicBD.ttf"), 15)
    custom = Image.new("RGBA", (32, 32), "red")
    for size in (16, 21):
        layout = InlineText("😀 <:party:123>", font, 300, {"123": custom}, Renderer(), size)
        images = [part for part in layout.lines[0][0] if not isinstance(part, str)]
        assert [image.size for image in images] == [(size, size), (size, size)]


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_sizing_rule_is_applied_in_comic_data(monkeypatch):
    custom = Image.new("RGBA", (32, 32), "red")
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(emojis={"123": custom}))
    )
    attachment = SimpleNamespace(content_type="text/plain")
    messages = [
        make_message("😀" * 2, author_id=5),
        make_message("😀" * 7, author_id=1),
        make_message("😀" * 8, author_id=2),
        make_message("<:party:123>" * 7, author_id=3),
        make_message("😀", [attachment], author_id=4),
    ]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    entries = [entry for panel in panels for entry in panel]
    sizes = [
        max(next(part for parts, _ in entry["layout"].lines for part in parts
                 if not isinstance(part, str)).size)
        for entry in entries
    ]
    assert sizes == [21, 21, 16, 21, 16]


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
@pytest.mark.parametrize("content", [" 😀 ", "👩‍💻"])
def test_single_unicode_emoji_is_an_image(monkeypatch, content):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))

    async def build():
        return await make_cog()._messages_to_comicdata([make_message(content)])

    panels, unavailable, errors = asyncio.run(build())

    entry = panels[0][0]
    assert not unavailable and not errors
    assert entry["text"] == ""
    assert max(entry["image"].size) == 96


def test_single_custom_emoji_is_rendered_above_character(monkeypatch):
    custom = Image.new("RGBA", (96, 96), (255, 0, 254, 255))
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(emojis={"123": custom}))
    )
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    messages = [make_message("hello", author_id=1), make_message(" <:party:123> ", author_id=2)]
    for item in messages:
        item.guild = guild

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
    colors = dict((color, count) for count, color in image.getcolors(450 * 300))
    assert colors[(255, 0, 254)] == 96 * 96


def test_single_emoji_does_not_replace_text_when_media_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(unavailable=1))
    )
    async def build():
        return await make_cog()._messages_to_comicdata([make_message("<:party:123>")])

    panels, unavailable, errors = asyncio.run(build())
    assert unavailable == 1 and not errors
    assert panels[0][0]["image"] is None
    assert panels[0][0]["layout"].wrapped == ":party:"


def forwarded_message(content, attachments=(), outer_content="", outer_attachments=()):
    item = make_message(outer_content, outer_attachments)
    item.message_snapshots = [SimpleNamespace(content=content, attachments=attachments)]
    return item


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_forwarded_text_uses_original_formatting_and_handles_unknown_mentions(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    item = forwarded_message("Hi <@123> in <#456>: https://example.com/secret")
    item.guild = SimpleNamespace(get_member=lambda _: None, get_channel=lambda _: None)

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "⏩ Hi @user-123 in #channel-456: 🔗 example.com"


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_forwarded_custom_emoji_and_image_are_loaded_from_snapshot(monkeypatch):
    output = BytesIO()
    Image.new("RGBA", (128, 128), "red").save(output, "PNG")
    downloader = AsyncMock(return_value=output.getvalue())
    monkeypatch.setattr(media, "_download", downloader)
    image = SimpleNamespace(
        content_type="image/png", width=128, height=128, size=100,
        url="https://cdn.discordapp.com/image", is_spoiler=lambda: False,
    )
    messages = [
        forwarded_message("<:party:123>"),
        forwarded_message("picture", [image]),
    ]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, errors = asyncio.run(build())
    entries = [entry for panel in panels for entry in panel]
    assert not unavailable and not errors
    assert [entry["text"] for entry in entries] == ["⏩", "⏩ picture"]
    assert [entry["image"].size for entry in entries] == [(96, 96), (96, 96)]
    urls = [call.args[1] for call in downloader.await_args_list]
    assert any(url.endswith("/123.png?size=128") for url in urls)
    assert "https://cdn.discordapp.com/image" in urls


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_forwarded_video_and_unicode_emoji_keep_regular_behavior(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    monkeypatch.setattr(weeed, "load_video_previews", AsyncMock(return_value=set()))
    video = SimpleNamespace(content_type="video/mp4", filename="video.mp4")
    messages = [forwarded_message("", [video]), forwarded_message("😀")]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, errors = asyncio.run(build())
    entries = [entry for panel in panels for entry in panel]
    assert not unavailable and not errors
    assert entries[0]["text"] == "⏩"
    assert max(entries[0]["image"].size) == 96
    assert entries[1]["text"] == "⏩"
    assert max(entries[1]["image"].size) == 96


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
@pytest.mark.parametrize(("count", "size"), [(2, 21), (8, 16)])
def test_forward_marker_does_not_change_emoji_only_sizing(monkeypatch, count, size):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    item = forwarded_message("😀" * count)

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    parts = panels[0][0]["layout"].lines[0][0]
    assert [max(part.size) for part in parts if not isinstance(part, str)] == [size] * (count + 1)


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_discord_snapshot_objects_are_processed(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    item = make_message("")
    item.message_snapshots = [discord.MessageSnapshot(state=None, data={
        "type": 0, "content": "Forwarded text", "embeds": [], "attachments": [],
        "timestamp": "2026-01-01T00:00:00+00:00", "edited_timestamp": None,
    })]

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "⏩ Forwarded text"


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_forwarded_emoji_image_is_in_sent_comic(monkeypatch):
    custom = Image.new("RGBA", (96, 96), (255, 0, 254, 255))
    monkeypatch.setattr(
        weeed, "load_media", AsyncMock(return_value=ComicMedia(emojis={"123": custom}))
    )
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    item = forwarded_message("<:party:123>")
    item.guild = guild

    async def history(**kwargs):
        yield item

    ctx = SimpleNamespace(
        guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock()
    )

    async def render():
        await WeeedBot.comic.callback(make_cog(), ctx, 1)

    asyncio.run(render())
    output = ctx.send.await_args.kwargs["file"]
    output.fp.seek(0)
    image = Image.open(output.fp).convert("RGB")
    colors = dict((color, count) for count, color in image.getcolors(450 * 300))
    assert colors[(255, 0, 254)] == 96 * 96


def test_forward_snapshots_keep_outer_content_and_missing_snapshot_is_visible(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    item = forwarded_message("first", outer_content="caption")
    item.message_snapshots.append(SimpleNamespace(content="second", attachments=()))
    missing = make_message("")
    missing.reference = SimpleNamespace(type=SimpleNamespace(name="forward"))

    async def build():
        return await make_cog()._messages_to_comicdata([item, missing])

    panels, unavailable, _ = asyncio.run(build())
    entries = [entry for panel in panels for entry in panel]
    assert not unavailable
    assert [entry["text"] for entry in entries] == [
        "caption", "⏩ first", "⏩ second", "⏩ [forwarded message unavailable]",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://user:pass@sub.example.com:8443/path?q=secret#frag",
         "🔗 sub.example.com"),
        ("See example.com/path, then www.example.org/a!", "See 🔗 example.com, then 🔗 www.example.org!"),
        ("<https://example.com/a>", "🔗 example.com"),
        ("(https://example.com/a).", "(🔗 example.com)."),
        ("Contact me@example.com", "Contact me@example.com"),
        ("https://example.com/a https://example.net/b", "🔗 example.com 🔗 example.net"),
        ("site.dev/foo, discord.gg/invite!", "🔗 site.dev, 🔗 discord.gg!"),
        ("Read notes.txt or email user@site.dev", "Read notes.txt or email user@site.dev"),
    ],
)
def test_urls_show_only_hostnames(text, expected):
    assert format_urls(text) == expected


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_video_and_urls_are_processed_into_renderable_emoji(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    monkeypatch.setattr(weeed, "load_video_previews", AsyncMock(return_value=set()))
    video = SimpleNamespace(content_type="video/mp4", filename="video.mp4")
    messages = [
        make_message("", [video], 1),
        make_message("See https://example.com/secret?q=token", author_id=2),
    ]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == ""
    assert max(panels[0][0]["image"].size) == 96
    assert panels[0][1]["text"] == "See 🔗 example.com"
    assert any(not isinstance(part, str) for part in panels[0][1]["layout"].lines[0][0])


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_video_caption_keeps_text_with_large_camera_fallback(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    monkeypatch.setattr(weeed, "load_video_previews", AsyncMock(return_value=set()))
    video = SimpleNamespace(content_type="video/mp4", filename="video.mp4")
    item = make_message("Watch this", [video])

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "Watch this"
    assert max(panels[0][0]["image"].size) == 96


def test_spoiler_video_is_omitted_in_comic(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    monkeypatch.setattr(weeed, "load_video_previews", AsyncMock(return_value={0}))
    item = make_message("", [SimpleNamespace(content_type="video/mp4")])

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "[spoiler video omitted]"
    assert panels[0][0]["image"] is None


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_long_emoji_message_uses_continuation_panels_without_losing_emoji(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    item = make_message("😀" * 200)

    async def build():
        return await make_cog()._messages_to_comicdata([item])

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert len(panels) > 1
    assert all(panel[0]["layout"].height <= 180 for panel in panels)
    assert sum(
        sum(not isinstance(part, str) for part in parts)
        for panel in panels for parts, _ in panel[0]["layout"].lines
    ) == 200


def test_larger_image_thumbnail_preserves_aspect_ratio(monkeypatch):
    output = BytesIO()
    Image.new("RGB", (400, 200), "blue").save(output, "PNG")
    monkeypatch.setattr(media, "_download", AsyncMock(return_value=output.getvalue()))
    attachment = SimpleNamespace(
        content_type="image/png", width=400, height=200, size=100,
        url="https://cdn.discordapp.com/image", is_spoiler=lambda: False,
    )

    result = asyncio.run(media.load_media([make_message("", [attachment])]))
    assert result.images[0].size == (96, 48)


def test_noto_is_not_a_selectable_text_font():
    ctx = SimpleNamespace(send=AsyncMock())

    async def check():
        cog = make_cog()
        await WeeedBot.font.callback(cog, ctx, "list")
        await WeeedBot.font.callback(cog, ctx, "NotoColorEmoji.ttf")
        with pytest.raises(commands.UserFeedbackCheckFailure):
            cog._get_font("NotoColorEmoji.ttf")

    asyncio.run(check())
    assert "NotoColorEmoji.ttf" not in ctx.send.await_args_list[0].args[0]
    assert "reserved" in ctx.send.await_args_list[1].args[0]
