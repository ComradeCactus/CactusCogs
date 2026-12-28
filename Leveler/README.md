# Leveler

Leveler awards XP for messages and voice activity to registered server members.
Use `[p]register` to register, or enable automatic registration with
`[p]levelerset autoregister`.

## Voice XP

By default, registered members earn 4 XP for every 5 continuous minutes in a
voice channel containing at least two people, excluding bots. Muted and
deafened people still count toward the minimum. A member earns no XP for an
interval if they are self-muted, server-muted, self-deafened, or server-deafened
for more than half of it; overlapping mute and deafen time is counted once.

Joining or leaving does not interrupt the other members' intervals unless fewer
than two people remain. A departing member's own interval resets. Partial
intervals also reset if the bot disconnects or restarts, or the channel
becomes ineligible under the voice filters. Existing voice participants are
tracked when the cog starts or reconnects. Voice XP does not use the message cooldown, count
as a message, or send level-up announcements.

Moderators can configure:

- `[p]levelerset voice rate <xp> <minutes>` — set the positive XP amount and
  interval; the minimum interval is one second. Changes apply to the next
  interval, without restarting an interval already in progress.
- `[p]levelerset voice whitelist add|remove <voice channel>`,
  `[p]levelerset voice whitelist toggle`, and
  `[p]levelerset voice whitelist show`.
- `[p]levelerset voice blacklist add|remove <voice channel>`,
  `[p]levelerset voice blacklist toggle`, and
  `[p]levelerset voice blacklist show`.

Both voice filters are disabled by default, independently of message-channel
filters. When both are enabled, a channel must be whitelisted and not
blacklisted. These settings apply to voice channels, not stage channels.

## Returning members

When a registered member rejoins before daily cleanup removes their data,
Leveler restores missing configured level roles at or below their saved level.
The bot needs permission to manage those roles, and the member and voice-state
intents must be enabled. Missing roles and Discord permission failures are logged.
After cleanup has removed a departed member's data, it cannot be restored.
