import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageFont, features
from redbot.core import commands

import weeedcog.media as media
import weeedcog.textwrapper as textwrapper
import weeedcog.weeed as weeed
from weeedcog.formatting import emoji_only_size, emoji_spans, format_urls
from weeedcog.media import ComicMedia, is_video_only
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
    guild = SimpleNamespace()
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
    assert sizes == [21, 16, 21, 16]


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


def test_video_only_requires_no_text_or_other_attachment():
    video = SimpleNamespace(content_type="video/mp4", filename="video.mp4")
    image = SimpleNamespace(content_type="image/png", filename="image.png")

    assert is_video_only(make_message("  ", [video]))
    assert is_video_only(make_message("", [video, video]))
    assert not is_video_only(make_message("caption", [video]))
    assert not is_video_only(make_message("", [video, image]))
    assert not is_video_only(make_message(""))


@pytest.mark.skipif(not features.check("raqm"), reason="Pillow lacks libraqm")
def test_video_and_urls_are_processed_into_renderable_emoji(monkeypatch):
    monkeypatch.setattr(weeed, "load_media", AsyncMock(return_value=ComicMedia()))
    video = SimpleNamespace(content_type="video/mp4", filename="video.mp4")
    messages = [
        make_message("", [video], 1),
        make_message("See https://example.com/secret?q=token", author_id=2),
    ]

    async def build():
        return await make_cog()._messages_to_comicdata(messages)

    panels, unavailable, errors = asyncio.run(build())
    assert not unavailable and not errors
    assert panels[0][0]["text"] == "📹"
    assert panels[0][0]["layout"].line_height == 18
    assert panels[0][1]["text"] == "See 🔗 example.com"
    assert any(not isinstance(part, str) for part in panels[0][1]["layout"].lines[0][0])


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
