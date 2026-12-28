# WeeedCog

Requires Pillow 9.5 or newer.

Create comics from recent channel messages with either `[p]weeed comic <count> [message_id]`
or `/weeed comic`. The optional message ID is the last message included in the comic;
enter it as text in the slash command to preserve the full Discord ID.

Moderators can configure the background, font, message limit, and accompanying text
with `[p]weeed set` or `/weeed set`.

Custom Discord emoji are rendered inline. The first image attachment in each message
is shown above its character; animated media uses its first frame. Image links and
embedded previews are not included. Spoiler images are omitted and marked in the comic.
Unavailable or oversized media is marked or replaced with its emoji name, and reported
after the comic. Downloads are limited to 50 distinct emoji, 40 images, and 32 MiB
total per comic; individual images are limited to 8 MiB and 16 million pixels.

To enable slash commands, the bot owner can run `[p]slash enable weeed` followed by
`[p]slash sync` after loading the cog.
