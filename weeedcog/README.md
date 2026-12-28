# WeeedCog

Requires Pillow 9.5 or newer.

Create comics from recent channel messages with either `[p]weeed comic <count> [message_id]`
or `/weeed comic`. The optional message ID is the last message included in the comic;
enter it as text in the slash command to preserve the full Discord ID.

Moderators can configure the background, font, message limit, and accompanying text
with `[p]weeed set` or `/weeed set`.

To enable slash commands, the bot owner can run `[p]slash enable weeed` followed by
`[p]slash sync` after loading the cog.
