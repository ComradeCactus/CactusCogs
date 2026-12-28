import asyncio
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont
from redbot.core.commands.requires import PermState, PrivilegeLevel

import weeedcog.textwrapper as textwrapper
import weeedcog.weeed as weeed
from weeedcog.textwrapper import TextWrapper, multiline_text_size, text_width
from weeedcog.weeed import WeeedBot


FONT_DIR = Path(__file__).resolve().parents[1] / "weeedcog" / "data" / "font"


@pytest.mark.parametrize(
    ("text", "expected_size"),
    [
        ("", (0, 18)),
        (" ", (7, 18)),
        ("j", (7, 18)),
        ("gyp", (24, 18)),
        ("Hello\ngyp", (36, 40)),
        ("Hello\n", (36, 40)),
    ],
)
def test_multiline_dimensions_preserve_legacy_layout(text, expected_size):
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    font = ImageFont.truetype(str(FONT_DIR / "ComicBD.ttf"), 15)

    assert multiline_text_size(draw, text, font) == expected_size


def test_wrapping_preserves_legacy_width_boundary():
    font = ImageFont.truetype(str(FONT_DIR / "ComicBD.ttf"), 15)

    assert TextWrapper("Hello Hello", font, 79).wrapped_text() == "Hello Hello"
    assert TextWrapper("Hello Hello", font, 78).wrapped_text() == "Hello\nHello"


@pytest.mark.skipif(
    not hasattr(ImageDraw.ImageDraw, "multiline_textsize"),
    reason="Pillow 9 is needed to compare legacy measurements",
)
def test_dimensions_match_pillow_9_for_bundled_fonts():
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    texts = ("", " ", "j", "gyp", "Ágyp", "a b  ", "Hello\ngyp", "Hello\n", "\n")

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        for font_path in FONT_DIR.glob("*.ttf"):
            if font_path.name == "NotoColorEmoji.ttf":
                continue
            font = ImageFont.truetype(str(font_path), 15)
            for text in texts:
                assert multiline_text_size(draw, text, font) == draw.multiline_textsize(
                    text, font=font
                )
                if "\n" not in text:
                    assert text_width(draw, text, font) == draw.textsize(text, font=font)[0]


def test_comic_renders_with_both_text_blocks(monkeypatch):
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace()
    authors = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
    messages = [
        SimpleNamespace(guild=guild, author=authors[0], content="Hello jgyp\nsecond line", attachments=[]),
        SimpleNamespace(guild=guild, author=authors[1], content="Right-side text!", attachments=[]),
        SimpleNamespace(guild=guild, author=authors[1], content="Another message.", attachments=[]),
    ]

    async def render():
        cog = WeeedBot(None)
        config = SimpleNamespace(
            max_messages=AsyncMock(return_value=10),
            background_image=AsyncMock(return_value="beach-paradise-beach-desktop.jpg"),
            comic_text=AsyncMock(return_value=None),
            font=AsyncMock(return_value="ComicBD.ttf"),
        )
        cog.config = SimpleNamespace(guild=lambda _: config)

        async def history(**kwargs):
            for message in reversed(messages):
                yield message

        ctx = SimpleNamespace(
            guild=guild,
            message=object(),
            history=history,
            defer=AsyncMock(),
            send=AsyncMock(),
        )
        await WeeedBot.comic.callback(cog, ctx, len(messages))
        attachment = ctx.send.await_args.kwargs["file"]
        attachment.fp.seek(0)
        return Image.open(attachment.fp).convert("RGB")

    actual = asyncio.run(render())
    assert actual.size == (450, 600)

    if hasattr(ImageDraw.ImageDraw, "multiline_textsize"):
        with monkeypatch.context() as legacy, warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            legacy.setattr(
                textwrapper, "multiline_text_size",
                lambda draw, text, font: draw.multiline_textsize(text, font=font),
            )
            legacy.setattr(
                textwrapper, "text_width",
                lambda draw, text, font: draw.textsize(text, font=font)[0],
            )
            expected = asyncio.run(render())
        assert ImageChops.difference(actual, expected).getbbox() is None


@pytest.mark.parametrize(
    ("count", "message_id", "expected_limit", "expected_messages"),
    [
        (3, None, 3, ["oldest", "middle", "newest"]),
        (3, "1234567890123456789", 2, ["middle", "newest", "anchor"]),
        (1, "123", 0, ["anchor"]),
    ],
)
def test_comic_collects_history_in_chronological_order(
    count, message_id, expected_limit, expected_messages
):
    class MessagesCollected(Exception):
        pass

    collected = []

    async def collect_messages(messages):
        collected.extend(messages)
        raise MessagesCollected

    config = SimpleNamespace(
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="background.jpg"),
        comic_text=AsyncMock(return_value=None),
    )
    cog = SimpleNamespace(
        config=SimpleNamespace(guild=lambda guild: config),
        _messages_to_comicdata=collect_messages,
    )
    history_calls = []

    async def history(**kwargs):
        history_calls.append(kwargs)
        for message in ["newest", "middle", "oldest"][:kwargs["limit"]]:
            yield message

    ctx = SimpleNamespace(
        guild=object(),
        message="command",
        fetch_message=AsyncMock(return_value="anchor"),
        history=history,
        defer=AsyncMock(),
    )

    with pytest.raises(MessagesCollected):
        asyncio.run(WeeedBot.comic.callback(cog, ctx, count, message_id))

    assert history_calls == [{
        "before": "anchor" if message_id else "command",
        "limit": expected_limit,
        "oldest_first": False,
    }]
    assert collected == expected_messages
    ctx.defer.assert_awaited_once()
    if message_id:
        ctx.fetch_message.assert_awaited_once_with(int(message_id))
    else:
        ctx.fetch_message.assert_not_awaited()


def test_comic_rejects_non_numeric_message_id():
    config = SimpleNamespace(
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="background.jpg"),
        comic_text=AsyncMock(return_value=None),
    )
    cog = SimpleNamespace(config=SimpleNamespace(guild=lambda guild: config))
    ctx = SimpleNamespace(
        guild=object(),
        defer=AsyncMock(),
        send=AsyncMock(),
        fetch_message=AsyncMock(),
    )

    asyncio.run(WeeedBot.comic.callback(cog, ctx, 1, "not-an-id"))

    ctx.send.assert_awaited_once_with("The message ID must be a number.")
    ctx.fetch_message.assert_not_awaited()


def test_hybrid_command_tree_and_message_id_type():
    group = WeeedBot.weeed.app_command
    assert {command.name for command in group.commands} == {"comic", "set"}
    settings = group.get_command("set")
    assert {command.name for command in settings.commands} == {
        "background_image", "font", "max_messages", "comic_text"
    }
    parameters = {parameter.name: parameter for parameter in group.get_command("comic").parameters}
    assert parameters["message_id"].type == discord.AppCommandOptionType.string
    assert not parameters["message_id"].required


@pytest.mark.parametrize("name", ["background_image", "font", "max_messages", "comic_text"])
@pytest.mark.parametrize(
    ("level", "expected"), [(PrivilegeLevel.NONE, False), (PrivilegeLevel.MOD, True)]
)
def test_settings_require_moderator(name, level, expected, monkeypatch):
    command = WeeedBot.wset.get_command(name)
    command.requires.ready_event.set()
    monkeypatch.setattr(PrivilegeLevel, "from_ctx", AsyncMock(return_value=level))
    ctx = SimpleNamespace(
        cog=None,
        guild=SimpleNamespace(id=1),
        bot_permissions=discord.Permissions.all(),
        permissions=discord.Permissions.none(),
        author=SimpleNamespace(id=2, voice=None, roles=[]),
        channel=SimpleNamespace(id=3, category=None),
        bot=SimpleNamespace(
            is_owner=AsyncMock(return_value=False),
            verify_permissions_hooks=AsyncMock(return_value=None),
        ),
        permission_state=PermState.NORMAL,
    )

    assert asyncio.run(command.requires.verify(ctx)) is expected
