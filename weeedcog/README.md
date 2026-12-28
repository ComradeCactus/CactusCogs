# WeeedCog

Requires Pillow 9.5 or newer with libraqm support for Unicode emoji. The bundled
Noto Color Emoji font is used only for emoji, not as a selectable comic text font.
Its license is included in `data/NOTO_EMOJI_LICENSE`.

Create comics from recent channel messages with either
`[p]weeed comic <count> [message_id] [background] [background_crop]` or `/weeed comic`. The optional
message ID is the last message included in the comic; enter it as text in the slash
command to preserve the full Discord ID. An optional background overrides the
moderator-configured background for that comic only. Without a message ID, prefix
users can put the background immediately after the count and should quote filenames
containing spaces. The initial configured default is `beach-paradise-beach-desktop.jpg`.
The optional `background_crop` is `default` for the existing crop or `full` to
stretch the whole background across each panel. Prefix users may omit the message
ID and background when specifying the crop mode.

For replies by users, the comic also includes up to five messages in the reply
chain, without counting them against the requested message count. Messages already
included are not duplicated or moved. Deleted or inaccessible originals are omitted.
Bot messages can be included, but their own reply chains are not followed.
Comics are limited to 32 million pixels and the applicable Discord upload limit;
if the result is too large, select fewer messages.

The slash background picker lists image filenames present when the cog was loaded.
Reload the cog and sync slash commands to refresh it. Discord allows up to 25 choices,
with filenames no longer than 100 characters; the cog cannot load if those limits
are exceeded.

Moderators can configure the background, font, message limit, and accompanying text
with `[p]weeed set` or `/weeed set`.

Unicode and custom Discord emoji are rendered inline. A message containing only one
emoji and whitespace, with no attachments or stickers, shows it above the character at up to
96 × 96 pixels, like an image. Messages containing two to seven emoji and whitespace,
with no attachments or stickers, use 21-pixel emoji; other messages use 16-pixel emoji. The first
image attachment is shown above its character at up to 96 × 96 pixels. Animated media
uses its first frame. Image links and embedded previews are not included. Spoiler
images are omitted and marked in the comic.

The first supported Discord sticker is shown above its character like an image when there is
no image attachment. PNG, APNG, and GIF stickers are supported; Lottie stickers
are labeled as unavailable. Animated stickers use their first frame.

Video attachments show a Discord thumbnail or a low-resolution placeholder above
the character. If neither is available, a large camera emoji is shown instead.
Spoiler videos are omitted. Videos are not downloaded or decoded; fetching a video
placeholder may require an additional Discord API request. Links in message text
are reduced to a link emoji and hostname; their paths, queries, fragments,
credentials, and ports are not rendered or fetched.

Forwarded messages use the forwarder's character and are prefixed with ⏩. Their
text, emoji, and attachments are handled like ordinary messages. Forwarded-message
snapshots require discord.py 2.5 or newer.

Unavailable or oversized media is marked or replaced with its emoji name, and reported
after the comic. Downloads are limited to 50 distinct custom emoji, 40 images, and
32 MiB total per comic; individual images and stickers are limited to 8 MiB and
16 million pixels. Stickers count toward the image limit.

To enable slash commands, the bot owner can run `[p]slash enable weeed` followed by
`[p]slash sync` after loading the cog.
