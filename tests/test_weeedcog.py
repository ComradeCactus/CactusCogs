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
    guild = SimpleNamespace(filesize_limit=8_000_000)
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


def reply_message(message_id, target=None, *, bot=False, reference_type=None, channel_id=42):
    reference = None
    if target is not None:
        reference = discord.MessageReference(message_id=target.id, channel_id=channel_id)
        reference.resolved = target
        if reference_type is not None:
            reference.type = reference_type
    return SimpleNamespace(
        id=message_id,
        author=SimpleNamespace(id=message_id, bot=bot),
        type=discord.MessageType.reply if reference else discord.MessageType.default,
        reference=reference,
    )


@pytest.mark.parametrize(
    ("selected_indexes", "expected"),
    [([7], [3, 4, 5, 6, 7, 8]), ([6, 7], [2, 3, 4, 5, 6, 7, 8])],
)
def test_reply_context_follows_five_ancestors_and_deduplicates(selected_indexes, expected):
    chain = [reply_message(1)]
    for message_id in range(2, 9):
        chain.append(reply_message(message_id, chain[-1]))
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock())

    result = asyncio.run(weeed._include_reply_context([chain[i] for i in selected_indexes], channel))

    assert [item.id for item in result] == expected
    channel.fetch_message.assert_not_awaited()


def test_reply_context_keeps_selected_messages_in_place_and_revisits_shared_chains():
    chain = [reply_message(1)]
    for message_id in range(2, 8):
        chain.append(reply_message(message_id, chain[-1]))
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock())

    result = asyncio.run(weeed._include_reply_context([chain[6], chain[3]], channel))

    assert [item.id for item in result] == [5, 6, 7, 1, 2, 3, 4]


def test_reply_context_stops_at_bots_forwards_other_channels_and_cycles():
    command = reply_message(1)
    bot = reply_message(2, command, bot=True)
    reply = reply_message(3, bot)
    forwarded = reply_message(4, command, reference_type=discord.MessageReferenceType.forward)
    other_channel = reply_message(5, command, channel_id=99)
    cycle = reply_message(6)
    cycle.type = discord.MessageType.reply
    cycle.reference = discord.MessageReference(message_id=6, channel_id=42)
    cycle.reference.resolved = cycle
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock())

    result = asyncio.run(weeed._include_reply_context([reply, forwarded, other_channel, cycle], channel))

    assert [item.id for item in result] == [2, 3, 4, 5, 6]
    channel.fetch_message.assert_not_awaited()


def test_selected_bot_reply_does_not_add_command_invocation():
    command = reply_message(1)
    bot = reply_message(2, command, bot=True)
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock())

    result = asyncio.run(weeed._include_reply_context([bot], channel))

    assert result == [bot]
    channel.fetch_message.assert_not_awaited()


@pytest.mark.parametrize("error_type", [discord.NotFound, discord.Forbidden])
def test_reply_context_omits_inaccessible_targets_and_fetches_only_once(error_type):
    target = reply_message(1)
    replies = [reply_message(2, target), reply_message(3, target)]
    for reply in replies:
        reply.reference.resolved = None
    error = error_type(SimpleNamespace(status=404, reason="unavailable"), "unavailable")
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock(side_effect=error))

    result = asyncio.run(weeed._include_reply_context(replies, channel))

    assert result == replies
    channel.fetch_message.assert_awaited_once_with(target.id)


def test_reply_context_resolves_deleted_and_unresolved_references():
    deleted = reply_message(1)
    original = reply_message(2)
    deleted_reply = reply_message(3, deleted)
    deleted_reply.reference.resolved = discord.DeletedReferencedMessage(deleted_reply.reference)
    fetched_reply = reply_message(4, original)
    fetched_reply.reference.resolved = None
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock(return_value=original))

    result = asyncio.run(weeed._include_reply_context([deleted_reply, fetched_reply], channel))

    assert [item.id for item in result] == [3, 2, 4]
    channel.fetch_message.assert_awaited_once_with(2)


def test_reply_context_surfaces_unexpected_discord_errors():
    target = reply_message(1)
    reply = reply_message(2, target)
    reply.reference.resolved = None
    error = discord.HTTPException(SimpleNamespace(status=500, reason="error"), "error")
    channel = SimpleNamespace(id=42, fetch_message=AsyncMock(side_effect=error))

    with pytest.raises(discord.HTTPException):
        asyncio.run(weeed._include_reply_context([reply], channel))


@pytest.mark.parametrize("anchored", [False, True])
def test_comic_expands_reply_context_after_selecting_requested_messages(anchored):
    class MessagesCollected(Exception):
        pass

    original = reply_message(1)
    reply = reply_message(2, original)
    collected = []

    async def collect_messages(messages):
        collected.extend(messages)
        raise MessagesCollected

    cog = SimpleNamespace(
        config=SimpleNamespace(guild=lambda guild: SimpleNamespace(
            max_messages=AsyncMock(return_value=1),
            background_image=AsyncMock(return_value="background.jpg"),
            comic_text=AsyncMock(return_value=None),
        )),
        _messages_to_comicdata=collect_messages,
    )
    history_limits = []

    async def history(**kwargs):
        history_limits.append(kwargs["limit"])
        if kwargs["limit"]:
            yield reply

    ctx = SimpleNamespace(
        guild=object(),
        channel=SimpleNamespace(id=42, fetch_message=AsyncMock()),
        message=object(),
        fetch_message=AsyncMock(return_value=reply),
        history=history,
        defer=AsyncMock(),
    )
    with pytest.raises(MessagesCollected):
        asyncio.run(WeeedBot.comic.callback(cog, ctx, 1, "2" if anchored else None))

    assert history_limits == [0 if anchored else 1]
    assert [item.id for item in collected] == [1, 2]


def test_comic_reuses_character_images_when_pool_is_exhausted(monkeypatch):
    original = reply_message(1)
    reply = reply_message(2, original)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    for item in (original, reply):
        item.guild = guild
        item.content = "hello"
        item.attachments = []
    chars = weeed.listdir(str(Path(weeed.__file__).parent / "data" / "char"))
    monkeypatch.setattr(weeed, "listdir", lambda path: chars[:1])
    monkeypatch.setattr(weeed, "MAX_COMIC_PIXELS", 450 * 300)

    async def history(**kwargs):
        yield reply

    ctx = SimpleNamespace(
        guild=guild, channel=SimpleNamespace(id=42), message=object(), history=history,
        defer=AsyncMock(), send=AsyncMock(),
    )

    async def render():
        cog = WeeedBot(None)
        cog.config = SimpleNamespace(guild=lambda _: SimpleNamespace(
            max_messages=AsyncMock(return_value=1),
            background_image=AsyncMock(return_value="beach-paradise-beach-desktop.jpg"),
            comic_text=AsyncMock(return_value=None),
            font=AsyncMock(return_value="ComicBD.ttf"),
        ))
        await WeeedBot.comic.callback(cog, ctx, 1)

    asyncio.run(render())

    assert ctx.send.await_args.kwargs["file"].filename == "comic.png"


@pytest.mark.parametrize("limit_type", ["pixels", "guild_upload", "interaction_upload"])
def test_comic_reports_size_limits_without_uploading(limit_type, monkeypatch):
    guild = SimpleNamespace(filesize_limit=1 if limit_type == "guild_upload" else 8_000_000)
    item = SimpleNamespace(guild=guild, author=SimpleNamespace(id=1), content="", attachments=[])
    if limit_type == "pixels":
        monkeypatch.setattr(weeed, "MAX_COMIC_PIXELS", 450 * 300 - 1)

    async def history(**kwargs):
        yield item

    ctx = SimpleNamespace(
        guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock(),
        interaction=SimpleNamespace(filesize_limit=1) if limit_type == "interaction_upload" else None,
    )
    async def render():
        cog = WeeedBot(None)
        cog.config = SimpleNamespace(guild=lambda _: SimpleNamespace(
            max_messages=AsyncMock(return_value=1),
            background_image=AsyncMock(return_value="beach-paradise-beach-desktop.jpg"),
            comic_text=AsyncMock(return_value=None),
            font=AsyncMock(return_value="ComicBD.ttf"),
        ))
        await WeeedBot.comic.callback(cog, ctx, 1)

    asyncio.run(render())

    ctx.send.assert_awaited_once_with(
        "The comic is too large to render. Try selecting fewer messages."
        if limit_type == "pixels"
        else "The comic is too large to upload. Try selecting fewer messages."
    )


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


def test_background_picker_contains_the_loaded_filenames():
    parameters = {
        parameter.name: parameter
        for parameter in WeeedBot.weeed.app_command.get_command("comic").parameters
    }
    background = parameters["background"]
    assert not background.required
    assert [choice.value for choice in background.choices] == list(weeed.BACKGROUNDS)
    assert "beach-paradise-beach-desktop.jpg" in weeed.BACKGROUNDS


def test_background_crop_picker_has_two_optional_choices():
    parameters = {
        parameter.name: parameter
        for parameter in WeeedBot.weeed.app_command.get_command("comic").parameters
    }
    crop = parameters["background_crop"]
    assert not crop.required
    assert [choice.value for choice in crop.choices] == ["default", "full"]


def test_background_names_are_snapshotted_from_image_files(tmp_path):
    (tmp_path / "forest.png").touch()
    (tmp_path / "notes.txt").touch()
    (tmp_path / "folder.jpg").mkdir()
    loaded = weeed._background_names(tmp_path)
    (tmp_path / "beach.jpg").touch()

    assert loaded == ("forest.png",)
    assert weeed._background_names(tmp_path) == ("beach.jpg", "forest.png")


@pytest.mark.parametrize("names", [[], [f"{i}.jpg" for i in range(26)], ["a" * 100 + ".png"]])
def test_background_picker_rejects_unrepresentable_file_lists(tmp_path, names):
    for name in names:
        (tmp_path / name).touch()
    with pytest.raises(RuntimeError, match="1-25"):
        weeed._background_names(tmp_path)


@pytest.mark.parametrize(
    ("message_id", "background", "expected"),
    [
        (None, None, "forest1.jpg"),
        (None, "glitchscene.jpg", "glitchscene.jpg"),
        ("forest2.jpg", None, "forest2.jpg"),
        ("123", "forest3.jpg", "forest3.jpg"),
    ],
)
def test_comic_uses_configured_or_selected_background(message_id, background, expected, monkeypatch):
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    item = SimpleNamespace(
        guild=guild, author=SimpleNamespace(id=1), content="", attachments=[]
    )

    async def render():
        cog = WeeedBot(None)
        config = SimpleNamespace(
            max_messages=AsyncMock(return_value=10),
            background_image=AsyncMock(return_value="forest1.jpg"),
            comic_text=AsyncMock(return_value=None),
            font=AsyncMock(return_value="ComicBD.ttf"),
        )
        cog.config = SimpleNamespace(guild=lambda _: config)

        async def history(**kwargs):
            if kwargs["limit"]:
                yield item

        ctx = SimpleNamespace(
            guild=guild, message=object(), history=history, fetch_message=AsyncMock(return_value=item),
            defer=AsyncMock(), send=AsyncMock(),
        )
        await WeeedBot.comic.callback(cog, ctx, 1, message_id, background)
        output = ctx.send.await_args.kwargs["file"]
        output.fp.seek(0)
        return Image.open(output.fp).convert("RGB")

    image = asyncio.run(render())
    with Image.open(Path(weeed.__file__).parent / "data" / "background" / expected) as source:
        assert image.getpixel((440, 10)) == source.convert("RGB").getpixel((440, 10))


@pytest.mark.parametrize("background", ["../forest1.jpg", "newly-added.jpg"])
def test_comic_rejects_background_not_in_loaded_picker(background):
    config = SimpleNamespace(
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="forest1.jpg"),
        comic_text=AsyncMock(return_value=None),
    )
    cog = SimpleNamespace(config=SimpleNamespace(guild=lambda guild: config))
    ctx = SimpleNamespace(guild=object(), defer=AsyncMock(), send=AsyncMock())

    asyncio.run(WeeedBot.comic.callback(cog, ctx, 1, background=background))

    assert "not available" in ctx.send.await_args.args[0]


@pytest.mark.parametrize(
    ("message_id", "background", "crop", "expected_mode"),
    [
        (None, None, None, "default"),
        (None, None, "default", "default"),
        (None, None, "full", "full"),
        ("full", None, None, "full"),
        ("glitchscene2.jpg", "full", None, "full"),
    ],
)
def test_background_crop_renders_each_panel(message_id, background, crop, expected_mode, monkeypatch):
    monkeypatch.setattr(weeed, "shuffle", lambda chars: None)
    guild = SimpleNamespace(filesize_limit=8_000_000)
    messages = [
        SimpleNamespace(guild=guild, author=SimpleNamespace(id=1), content="", attachments=[])
        for _ in range(2)
    ]

    async def render():
        cog = WeeedBot(None)
        cog.config = SimpleNamespace(guild=lambda _: SimpleNamespace(
            max_messages=AsyncMock(return_value=10),
            background_image=AsyncMock(return_value="glitchscene2.jpg"),
            comic_text=AsyncMock(return_value=None),
            font=AsyncMock(return_value="ComicBD.ttf"),
        ))

        async def history(**kwargs):
            for item in messages:
                yield item

        ctx = SimpleNamespace(
            guild=guild, message=object(), history=history, defer=AsyncMock(), send=AsyncMock(),
        )
        kwargs = {} if crop is None else {"background_crop": crop}
        await WeeedBot.comic.callback(cog, ctx, 2, message_id, background, **kwargs)
        output = ctx.send.await_args.kwargs["file"]
        output.fp.seek(0)
        return Image.open(output.fp).convert("RGB")

    actual = asyncio.run(render())
    with Image.open(Path(weeed.__file__).parent / "data" / "background" / "glitchscene2.jpg") as source:
        expected = source.convert("RGBA")
        if expected_mode == "full":
            expected = expected.resize((450, 300), Image.Resampling.LANCZOS)
        expected = expected.convert("RGB")
    assert actual.size == (450, 600)
    for panel in range(2):
        for x, y in ((440, 10), (440, 150), (440, 285)):
            assert actual.getpixel((x, panel * 300 + y)) == expected.getpixel((x, y))


def test_comic_rejects_invalid_background_crop():
    config = SimpleNamespace(
        max_messages=AsyncMock(return_value=10),
        background_image=AsyncMock(return_value="forest1.jpg"),
        comic_text=AsyncMock(return_value=None),
    )
    cog = SimpleNamespace(config=SimpleNamespace(guild=lambda guild: config))
    ctx = SimpleNamespace(guild=object(), defer=AsyncMock(), send=AsyncMock())

    asyncio.run(WeeedBot.comic.callback(cog, ctx, 1, background_crop="invalid"))

    ctx.send.assert_awaited_once_with("Background crop must be `default` or `full`.")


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
