import re
from io import BytesIO
from os import listdir
from pathlib import Path
from typing import List
from random import shuffle
import discord
from redbot.core import commands, Config, checks
from redbot.core.data_manager import bundled_data_path
from redbot.core.bot import Red
from PIL import Image, ImageOps, ImageDraw, ImageFont
from .formatting import emoji_only_size, emoji_spans, format_urls
from .media import has_video, load_media, load_video_previews
from .textwrapper import InlineText, UnicodeEmojiRenderer


EMOJI_FONT = "NotoColorEmoji.ttf"
MAX_REPLY_DEPTH = 5
MAX_COMIC_PIXELS = 32_000_000


def _background_names(directory):
    extensions = Image.registered_extensions()
    names = tuple(sorted(
        path.name for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in extensions
    ))
    if not names or len(names) > 25 or any(len(name) > 100 for name in names):
        raise RuntimeError(
            "The background picker requires 1-25 image files with filenames of at most 100 characters."
        )
    return names


BACKGROUNDS = _background_names(Path(__file__).parent / "data" / "background")


async def _include_reply_context(messages, channel):
    result = list(messages)
    known = {message.id: message for message in messages}
    unavailable = set()

    for selected in messages:
        current = selected
        visited = {selected.id}
        for _ in range(MAX_REPLY_DEPTH):
            reference = current.reference
            if (
                current.author.bot
                or current.type != discord.MessageType.reply
                or reference is None
                or getattr(getattr(reference, "type", None), "value", 0) != 0
                or reference.channel_id != channel.id
                or reference.message_id is None
                or reference.message_id in visited
                or reference.message_id in unavailable
            ):
                break

            target_id = reference.message_id
            target = known.get(target_id)
            if target is None:
                target = reference.resolved
                if isinstance(target, discord.DeletedReferencedMessage):
                    unavailable.add(target_id)
                    break
                if target is None:
                    try:
                        target = await channel.fetch_message(target_id)
                    except (discord.NotFound, discord.Forbidden):
                        unavailable.add(target_id)
                        break
                known[target_id] = target
                index = next(i for i, message in enumerate(result) if message.id == current.id)
                result.insert(index, target)
            visited.add(target_id)
            current = target
    return result


class WeeedBot(commands.Cog):

    """It's weeedbot."""

    def __init__(self, red: Red):
        self.bot = red
        # In case anyone's wondering, this is "luna" in binary
        # but with a 9 at the front
        config_id = 901101100011101010110111001100001
        # Grab our config object
        self.config = Config.get_conf(self, identifier=config_id)
        self.deafult_config_guild = {
            "max_messages": 10,
            "background_image": 'beach-paradise-beach-desktop.jpg',
            "comic_text": None,
            "font": 'ComicBD.ttf'
            }
        self.config.register_guild(**self.deafult_config_guild)
        # Panels are 450px wide, so we make the text 300 wide to keep the
        # noticable offset of the left and right text blocks
        # This is our global text block width
        self.text_width = 300

    # self.datapath is a property here since the data path doesn't exist
    # yet when we create the cog's instance
    # For anyone unfamiliar, the @property decorator makes the subsequent
    # function a getter for a property of the same name as the function
    @property
    def datapath(self):
        """Returns the path to the bundled data folder."""
        return str(bundled_data_path(self))

    def _get_font(self, font):
        if font == EMOJI_FONT:
            raise commands.UserFeedbackCheckFailure(
                "Noto Color Emoji is reserved for emoji. Set a different comic font with "
                "`[p]weeed set font`."
            )
        font_path = f"{self.datapath}/font/{font}"
        return ImageFont.truetype(font_path, size=15)

    # This decorator defines the cog's command group, basically our own
    # namespace where we can make all our commands common words without
    # worrying about command name collisions
    @commands.hybrid_group(description="Create comics from channel messages.")
    async def weeed(self, ctx: commands.Context):
        """This is the primary cog group. Try ``"""
        pass

    @weeed.group(name='set', description="Configure comic settings.")
    @checks.mod()
    async def wset(self, ctx: commands.Context):
        """Configure various WeeedCog settings."""
        pass

    @wset.command(description="View or change the comic background.")
    @checks.mod()
    @commands.guild_only()
    async def background_image(self, ctx, filename: str = None):
        """Changes the background to use for the comics, or "list"."""
        if not filename:
            current_bg = await self.config.guild(ctx.guild).background_image()
            await ctx.send(f"background_image is currently `{current_bg}` for this guild.")
        elif filename == "list":
            files = listdir(f"{self.datapath}/background")
            await ctx.send(f"backgrounds: {files}")
        else:
            files = listdir(f"{self.datapath}/background")
            if filename in files:
                await self.config.guild(ctx.guild).background_image.set(filename)
                new_bg = await self.config.guild(ctx.guild).background_image()
                await ctx.send(f"New background_image for this guild is {new_bg}")
            else:
                await ctx.send(f"Couldn't find a background file called '{filename}'")

    @wset.command(description="View or change the comic font.")
    @checks.mod()
    @commands.guild_only()
    async def font(self, ctx, filename: str = None):
        """Changes the font to use for the comics, or "list"."""
        if not filename:
            current_font = await self.config.guild(ctx.guild).font()
            await ctx.send(f"font is currently `{current_font}` for this guild.")
        elif filename == "list":
            files = [name for name in listdir(f"{self.datapath}/font") if name != EMOJI_FONT]
            await ctx.send(f"fonts: {files}")
        elif filename == EMOJI_FONT:
            await ctx.send("Noto Color Emoji is reserved for emoji, not comic text.")
        else:
            files = listdir(f"{self.datapath}/font")
            if filename in files:
                await self.config.guild(ctx.guild).font.set(filename)
                new_font = await self.config.guild(ctx.guild).font()
                await ctx.send(f"New font for this guild is {new_font}")
            else:
                await ctx.send(f"Couldn't find a font file called '{filename}'")

    @wset.command(description="View or change the comic message limit.")
    @checks.mod()
    @commands.guild_only()
    async def max_messages(self, ctx: commands.Context, max: int = None):
        """ The max number of messages you can put in a comic """
        if not max:
            current_max = await self.config.guild(ctx.guild).max_messages()
            await ctx.send(f"max_messages is currently {current_max} for this guild.")
        elif max < 1:
            await ctx.send("That number is too small.")
        elif max > 80:
            await ctx.send("Setting this higher than 80 will result in files too big to post.")
        elif max not in range(1, 81):
            await ctx.send("Invalid value for max_messages")
        else:
            await self.config.guild(ctx.guild).max_messages.set(max)
            new_max = await self.config.guild(ctx.guild).max_messages()
            await ctx.send(f"max_messages for this guild is now set to {new_max}")

    @wset.command(description="View or change text sent with comics.")
    @checks.mod()
    @commands.guild_only()
    async def comic_text(self, ctx: commands.Context, *, text: str = None):
        """ Optional text element to accompany the post e.g. "Whoa, here's a comic:", or 'none' """
        if not text:
            current_text = await self.config.guild(ctx.guild).comic_text()
            await ctx.send(f"comic_text is currently {current_text} for this guild.")
        elif text.lower() == "none":
            await self.config.guild(ctx.guild).comic_text.set(None)
            await ctx.send("comic_text has been removed for this guild.")
        else:
            await self.config.guild(ctx.guild).comic_text.set(text)
            new_text = await self.config.guild(ctx.guild).comic_text()
            await ctx.send(f"comic_text is now set to {new_text}")

    @staticmethod
    def _sanitize_usernames(guild, text):
        regex = re.compile(r"(?:<@!?)([0-9]+)(?:>)")
        def display_name(match):
            member = guild.get_member(int(match.group(1)))
            return member.display_name if member else f"@user-{match.group(1)}"

        result = re.sub(
                    regex,
                    display_name,
                    text)
        return result

    @staticmethod
    def _sanitize_channelnames(guild, text):
        regex = re.compile(r"(?:<#)([0-9]+)(?:>)")
        def channel_name(match):
            channel = guild.get_channel(int(match.group(1)))
            return f"#{channel.name}" if channel else f"#channel-{match.group(1)}"

        result = re.sub(
                    regex,
                    channel_name,
                    text
                    )
        return result

    async def _messages_to_comicdata(self, messages: List[discord.Message]):
        """Convert list of discord messages to comic data."""
        comic = []
        panel = []
        if not messages:
            return comic, 0, []
        entries = []
        for action in messages:
            snapshots = getattr(action, "message_snapshots", ())
            reference = getattr(action, "reference", None)
            is_forward = getattr(getattr(reference, "type", None), "name", None) == "forward"
            if not snapshots:
                entries.append((action, action, is_forward, is_forward))
            else:
                if action.content.strip() or action.attachments or getattr(action, "stickers", ()):
                    entries.append((action, action, False, False))
                entries.extend((action, snapshot, True, False) for snapshot in snapshots)
        guild_font = await self.config.guild(messages[0].guild).font()
        font = self._get_font(guild_font)
        media = await load_media([source for _, source, _, _ in entries])
        video_spoilers = await load_video_previews(
            [(action, source) for action, source, _, _ in entries], media, self.bot
        )
        unicode_renderer = UnicodeEmojiRenderer(f"{self.datapath}/font/{EMOJI_FONT}")
        for index, (action, source, forwarded, missing_snapshot) in enumerate(entries):
            this_text = format_urls(source.content)
            this_text = self._sanitize_usernames(action.guild, this_text)
            this_text = self._sanitize_channelnames(action.guild, this_text)
            image = media.images.get(index)
            content = source.content.strip()
            attachments = source.attachments or getattr(source, "stickers", ())
            spans = emoji_spans(content) if not attachments else []
            if len(spans) == 1 and spans[0].value == content:
                span = spans[0]
                if span.custom_id is not None:
                    image = media.emojis.get(span.custom_id)
                else:
                    image = unicode_renderer.render(span.value, 96)
                if image is not None:
                    this_text = ""
            if has_video(source) and index not in video_spoilers and image is None:
                image = unicode_renderer.render("📹", 96)
                if image is None:
                    this_text = f"{this_text} 📹".strip()
            if missing_snapshot:
                this_text = f"{this_text}\n[forwarded message unavailable]".strip()
            if forwarded:
                this_text = f"⏩ {this_text}".rstrip()
            if index in media.spoilers:
                this_text = f"{this_text}\n[spoiler image omitted]".strip()
            elif index in media.unavailable_images:
                this_text = f"{this_text}\n[image unavailable]".strip()
            if index in media.unavailable_stickers:
                this_text = f"{this_text}\n[sticker unavailable: {media.unavailable_stickers[index]}]".strip()
            if index in video_spoilers:
                this_text = f"{this_text}\n[spoiler video omitted]".strip()
            if panel and (
                action.author == entries[index-1][0].author or panel[0]['layout'].line_count > 3
            ):
                comic.append(panel)
                panel = []
            panel.append({
                'text': this_text,
                'id': action.author.id,
                'layout': InlineText(
                    this_text, font, self.text_width, media.emojis, unicode_renderer,
                    emoji_only_size(source.content, attachments),
                ),
                'image': image,
            })
            if len(panel) == 2:
                comic.append(panel)
                panel = []
        if panel:
            comic.append(panel)

        expanded = []
        for panel in comic:
            chunks = [entry['layout'].split(180) for entry in panel]
            if all(len(parts) == 1 for parts in chunks):
                expanded.append(panel)
                continue
            for entry, parts in zip(panel, chunks):
                for index, part in enumerate(parts):
                    expanded.append([{
                        **entry,
                        'layout': part,
                        'image': entry['image'] if index == len(parts) - 1 else None,
                    }])

        def fits(panel):
            images = [entry['image'] for entry in panel if entry['image'] is not None]
            if not images and all(entry['layout'].lines is None for entry in panel):
                return True
            text_height = panel[0]['layout'].height
            if len(panel) == 2 and panel[1]['text']:
                text_height += 10 + panel[1]['layout'].height
            image_height = max((image.height for image in images), default=0)
            return 10 + text_height + 10 + image_height + (8 if images else 0) + 48 <= 300

        fitted = []
        for panel in expanded:
            if fits(panel):
                fitted.append(panel)
                continue
            for entry in panel:
                if fits([entry]):
                    fitted.append([entry])
                elif entry['image'] is not None:
                    fitted.append([{**entry, 'image': None}])
                    fitted.append([{
                        **entry,
                        'text': '',
                        'layout': InlineText('', font, self.text_width, {}),
                    }])
                else:
                    fitted.append([entry])
        return fitted, media.unavailable, sorted(unicode_renderer.errors)

    # Defines our main 'comic' command
    # Takes one int for comic length and another optional int to let us pick
    # what message should be the last
    # TODO: make the count var optional, and if it's not defined the comic
    # should be the last N messages where N is the number of messages in the
    # past 120 seconds or until there's a gap greater than 20 seconds between
    # any message and the one prior
    @weeed.command(description="Create a comic from channel messages.")
    @commands.guild_only()
    @discord.app_commands.describe(
        count="Number of messages to include.",
        message_id="Optional ID of the last message to include.",
        background="Optional background for this comic.",
        background_crop="Show the default crop or the full background.",
    )
    @discord.app_commands.choices(
        background=[discord.app_commands.Choice(name=name, value=name) for name in BACKGROUNDS],
        background_crop=[
            discord.app_commands.Choice(name="default", value="default"),
            discord.app_commands.Choice(name="full", value="full"),
        ],
    )
    async def comic(
        self, ctx: commands.Context, count: int, message_id: str = None,
        background: str = None, background_crop: str = "default"
    ):
        """
            Generates a comic using the last specified number of messages. Can optionally send a message ID as well
            and it will grab that message and the specified number prior to it. If "comic_text" option is set,
            the comic will be accompanied by that configured text.
        """
        await ctx.defer()
        server_cfg = self.config.guild(ctx.guild)
        max_messages = await server_cfg.max_messages()
        background_image = await server_cfg.background_image()
        comic_text = await server_cfg.comic_text()

        if background in ("default", "full") and background_crop == "default":
            background, background_crop = None, background
        if message_id in ("default", "full") and background is None and background_crop == "default":
            message_id, background_crop = None, message_id
        if background is None and message_id in BACKGROUNDS:
            background, message_id = message_id, None
        if background_crop not in ("default", "full"):
            await ctx.send("Background crop must be `default` or `full`.")
            return
        if background is not None:
            if background not in BACKGROUNDS:
                await ctx.send("That background is not available. Reload the cog to refresh the picker.")
                return
            background_image = background

        if count > max_messages:
            await ctx.send("Whoa there, shitlord! You expect me to parse _All That Shit_ by _you_?")
            return
        # Yeah yeah ok so -1 is technically an integer... Let's handle that
        elif count < 1:
            await ctx.send("Nice try there ;-]")
            return
        # Now let's just catch any other input that's invalid.
        elif count not in range(1, max_messages+1):
            await ctx.send("What to heck are u doin??? The number needs to be between 1 and 10.")
            return
        if message_id:
            try:
                message_id = int(message_id)
            except ValueError:
                await ctx.send("The message ID must be a number.")
                return
        # TODO: also make the messages either configurable, i18n, or both
        # So if we're passed a message ID as a second argument...
        if message_id:
            # ...see if we can pull a valid message object...
            try:
                anchor_msg = await ctx.fetch_message(message_id)
            # ...and if we can't, throw an error
            # TODO: expand this to actually catch the exceptions this can throw
            except (discord.NotFound, discord.Forbidden, discord.HTTPException) as error:
                await ctx.send(f"Unable to find a message with that ID...{error}")
                return
            # So the except returns, which means this happens only if we
            # were successful. We subtract 1 from the count so that we can
            # later make up for the offset inherent to ctx.history()
            finally:
                count = count-1
        # By default if we're not given a message, we use the message that
        # called the command as our "anchor"
        else:
            anchor_msg = ctx.message
        # Get the specified number of messages using ctx.history()
        messages = [
            message async for message in ctx.history(
                before=anchor_msg, limit=count, oldest_first=False
            )
        ]
        messages.reverse()
        # Again, if given a message ID, we need to get the history but also
        # add the message with the ID that was passed and, since we're using
        # reverse=True we append (otherwise we'd prepend)
        if message_id:
            messages.append(anchor_msg)

        if not messages:
            await ctx.send("There are no messages to include in a comic.")
            return
        if any(getattr(message, "reference", None) for message in messages):
            messages = await _include_reply_context(messages, ctx.channel)
        comic, unavailable_media, unicode_errors = await self._messages_to_comicdata(messages)
        # These have been the defaults since the dawn of time. Do we ever want
        # to make them configurable? That would require some other changes too.
        panel_width = 450
        panel_height = 300
        # Create a canvas for us to put our stuff in
        canvas_height = panel_height*len(comic)
        if panel_width * canvas_height > MAX_COMIC_PIXELS:
            await ctx.send("The comic is too large to render. Try selecting fewer messages.")
            return
        canvas = Image.new("RGBA", (panel_width, canvas_height))
        # canvas_bytes is the in-memory image since we can't use the Image
        # object directly as our attached file.
        canvas_bytes = BytesIO()
        # Again, since the dawn of time this is the only background the comic
        # has ever used, but prescriptivism is shit so...
        # TODO: make this configurable per-server. One option is a specific
        # background with the default being the standard one, and the other
        # option should be to pick a random background and use it for every
        # panel, and maybe even one last option of a random background per panel
        background = Image.open(f"{self.datapath}/background/{background_image}").convert("RGBA")
        if background_crop == "full":
            background = background.resize((panel_width, panel_height), Image.Resampling.LANCZOS)
        # Create our Draw object
        draw = ImageDraw.Draw(canvas)
        # This is the top and sides margin size for text and characters
        # TODO: make this configurable per-server and take into account how
        # changing this changes text and char rendering
        text_buffer = 10
        # Here's where we load our characters. The stuff way above where we
        # pick a bunch of chars for each unique author should probably just be
        # a simple list of unique IDs and we'll do the rest here instead.
        # TODO: refactor per previous comment
        # Now get a list of authors of messages that will be in the comic
        # Specifically we are getting _unique_ authors, thus the list(set())
        author_ids = list(set([m.author.id for m in messages]))
        char_img_map = {}
        all_chars = listdir(f"{self.datapath}/char")
        shuffle(all_chars)
        loaded_chars = {}
        for inc, id in enumerate(author_ids):
            filename = all_chars[inc % len(all_chars)]
            if filename not in loaded_chars:
                loaded_chars[filename] = Image.open(f"{self.datapath}/char/{filename}")
            char_img_map[id] = loaded_chars[filename]
        # I think instead of iterating against a range like this, we should
        # probably iterate against the comic object directly?
        # This is where things get messy tbh, lots of possible refactoring and
        # optimizing inside this for-loop
        for panel_count in range(0, len(comic)):
            # Paste in our background first
            canvas.paste(background, (0, (panel_height*panel_count)))
            # Calculate the bottom edge for various reasons
            bottom_edge = panel_height*(panel_count+1)
            # Next we need to draw text...
            # We start by wrapping the text using our helper class
            # TextWrapper, just to be clear, calculates the length of rendered
            # text and wraps any words that would be wider than a given width
            left_entry = comic[panel_count][0]
            left_text = left_entry['layout']
            # Now we find out how tall the left side text is so we can scale
            # the chars properly beneath it.
            left_text_height = left_text.height
            # We also need to calculate the right side text height because we
            # have the two chars scaled to be as tall as the space left beneath
            # both of the rendered text blocks
            # Here we check if there's going to be right side text at all
            right_entry = comic[panel_count][1] if len(comic[panel_count]) == 2 else None
            if not right_entry or not (right_entry['text'] or right_entry['image'] is not None):
                right_text_height = 0
                right_entry = None
            else:
                right_text = right_entry['layout']
                # left side buffer is rendered text width + text_buffer and find
                # the difference between that and panel_width
                right_text_width = right_text.width
                right_text_height = right_text.height if right_entry['text'] else 0
            # Left side character time
            # We want to thumbnail the character to fit between the bottom of
            # the left text and the bottom of the panel, taking into account
            # buffers at the top and bottom
            left_bottom_edge = left_text_height+(text_buffer*2)
            char_height = panel_height-left_bottom_edge-(text_buffer*2)-right_text_height
            if char_height < 150:
                char_height = 150
            images = [entry['image'] for entry in comic[panel_count] if entry['image'] is not None]
            if images or any(entry['layout'].lines is not None for entry in comic[panel_count]):
                text_height = left_text_height
                if right_entry and right_entry['text']:
                    text_height += text_buffer + right_text_height
                available = panel_height - (text_buffer + text_height + text_buffer)
                image_height = max((image.height for image in images), default=0)
                char_height = min(char_height, available - image_height - (8 if images else 0))
            char_width = 225-(text_buffer*2)
            # Here we make a copy of the image so we can scale per-panel
            # without worrying about destroying the char loaded into memory
            thumb = char_img_map[left_entry['id']].copy()
            thumb.thumbnail((char_width, char_height))
            char_top = bottom_edge - thumb.height
            canvas.paste(thumb, (text_buffer, char_top), mask=thumb)
            if left_entry['image'] is not None:
                image = left_entry['image']
                image_x = max(text_buffer, text_buffer + (thumb.width - image.width) // 2)
                canvas.paste(image, (image_x, char_top - image.height - 8), image)
            # Now we draw the left side text, easy
            # left side buffer
            left_buffer = text_buffer
            # top side buffer based on which panel we're in
            top_buffer = text_buffer+(panel_height*panel_count)
            # TODO: make this font pull from config instead of defaulting to
            # our font object. Maybe make the text color configurable too?
            left_text.render(canvas, draw, (left_buffer, top_buffer))

            # Non-DRY code here, checking again if there's a right side of
            # this panel
            if not right_entry:
                continue

            # And then we need to draw the right size text, giving it a top
            # buffer equal to the height of the left text + 10 + text_buffer
            left_buffer = panel_width - (right_text_width+text_buffer)
            # top side buffer should be the same, but add previous text height and text_buffer and an extra 20
            top_buffer = top_buffer+left_text_height+text_buffer
            # Time for right side char
            thumb = char_img_map[right_entry['id']].copy()
            thumb.thumbnail((char_width, char_height))
            thumb = ImageOps.mirror(thumb)
            left_char_buffer = panel_width-(text_buffer+thumb.width)
            char_top = bottom_edge - thumb.height
            canvas.paste(thumb, (left_char_buffer, char_top), mask=thumb)
            if right_entry['image'] is not None:
                image = right_entry['image']
                image_x = min(panel_width - text_buffer - image.width,
                              left_char_buffer + (thumb.width - image.width) // 2)
                canvas.paste(image, (image_x, char_top - image.height - 8), image)
            right_text.render(canvas, draw, (left_buffer, top_buffer))
            # Now we need to draw a line to separate panels
            # TODO: don't draw this line on the last panel
            draw.line([(0, bottom_edge-1), (panel_width, bottom_edge-1)], width=4, fill="black")
        # Write the Image object to our BytesIO file-in-memory object
        canvas.save(canvas_bytes, format="PNG")
        interaction = getattr(ctx, "interaction", None)
        upload_limit = ctx.guild.filesize_limit
        if interaction is not None:
            upload_limit = min(upload_limit, getattr(interaction, "filesize_limit", upload_limit))
        if canvas_bytes.tell() > upload_limit:
            await ctx.send("The comic is too large to upload. Try selecting fewer messages.")
            return
        # Send the file away~~
        # TODO: make the filename a unique hash or something so that we can
        # also store comic data under the same name with a different extension
        # This would let us debug any weird stuff rendered into comics.
        canvas_bytes.seek(0)
        await ctx.send(
            content=comic_text, file=discord.File(
                canvas_bytes,
                filename="comic.png"
                )
            )
        if unavailable_media:
            await ctx.send(
                f"{unavailable_media} media item(s) could not be displayed because they were "
                "unavailable, unsupported, or exceeded the comic's limits."
            )
        if unicode_errors:
            await ctx.send("Some Unicode emoji could not be rendered: " + "; ".join(unicode_errors))
