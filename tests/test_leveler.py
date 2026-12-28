import asyncio
from collections import defaultdict
from itertools import count
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord
import pytest

from Leveler.leveler import Leveler
from Leveler.userprofile import UserProfile
from Leveler.voice import VoiceInterval


_ids = count(100000)


def voice_state(channel=None, **changes):
    values = dict(channel=channel, self_mute=False, self_deaf=False, mute=False, deaf=False)
    values.update(changes)
    return SimpleNamespace(**values)


def make_guild():
    guild = SimpleNamespace(id=next(_ids), shard_id=0, members={}, roles={})
    guild.get_member = lambda member_id: guild.members.get(member_id)
    guild.get_role = lambda role_id: guild.roles.get(role_id)
    guild.fetch_member = AsyncMock()
    guild.voice_channels = []
    return guild


def make_member(guild, bot=False):
    member = SimpleNamespace(
        id=next(_ids), guild=guild, bot=bot, voice=None, roles=[], add_roles=AsyncMock()
    )
    guild.members[member.id] = member
    return member


def make_channel(guild):
    channel = MagicMock(spec=discord.VoiceChannel)
    channel.id = next(_ids)
    channel.guild = guild
    channel.members = []
    guild.voice_channels.append(channel)
    return channel


def make_cog(profiles, clock):
    cog = Leveler.__new__(Leveler)
    cog.bot = SimpleNamespace(loop=SimpleNamespace(time=lambda: clock[0]))
    cog.profiles = profiles
    cog._voice_sessions = {}
    cog._voice_members = {}
    cog._voice_lock = asyncio.Lock()
    cog._voice_wakeup = asyncio.Event()
    cog._voice_connected = True
    cog._offline_shards = set()
    cog._returning_members = defaultdict(int)
    return cog


def join(channel, member, **state):
    member.voice = voice_state(channel, **state)
    channel.members.append(member)


def leave(channel, member):
    channel.members.remove(member)
    member.voice = voice_state()


@pytest.mark.parametrize("muted_seconds,expected", [(149, [4]), (150, [4]), (151, [])])
def test_voice_interval_requires_no_more_than_half_muted(muted_seconds, expected):
    interval = VoiceInterval(None, 1, 0, 300, 4, False)
    interval.advance(10)
    interval.muted = True
    interval.advance(10 + muted_seconds)
    interval.muted = False
    assert interval.advance(300) == expected


def test_voice_intervals_account_for_late_processing_and_rate_changes():
    interval = VoiceInterval(None, 1, 0, 300, 4, False)
    interval.next_interval = 60
    interval.next_xp = 2
    assert interval.advance(420) == [4, 2, 2]
    assert interval.deadline == 480


def test_mute_and_deafen_states_overlap_without_double_counting():
    assert Leveler._voice_muted(voice_state(self_mute=True, deaf=True))
    interval = VoiceInterval(None, 1, 0, 300, 4, True)
    interval.advance(149)
    interval.muted = Leveler._voice_muted(voice_state(deaf=True))
    interval.advance(150)
    interval.muted = False
    assert interval.advance(300) == [4]


def test_voice_membership_changes_and_awards():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second, third, bot = [make_member(guild, bot=i == 3) for i in range(4)]
        for member in (first, second, third):
            await profiles._register_user(member)
        clock = [0]
        cog = make_cog(profiles, clock)

        join(channel, first)
        join(channel, bot)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions

        join(channel, second)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert {key[1] for key in cog._voice_sessions} == {first.id, second.id}

        clock[0] = 100
        join(channel, third)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert cog._voice_sessions[(guild.id, first.id)].started == 0
        clock[0] = 200
        leave(channel, third)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert (guild.id, third.id) not in cog._voice_sessions
        assert cog._voice_sessions[(guild.id, first.id)].started == 0

        clock[0] = 300
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert await profiles._get_exp(first) == 4
        assert await profiles._get_exp(second) == 4
        assert await profiles._get_today(first) == 0
        assert await profiles._get_user_lastmessage(first) == 0
        leave(channel, second)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions

        clock[0] = 350
        join(channel, second)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert cog._voice_sessions[(guild.id, first.id)].started == 350

    asyncio.run(run())


def test_voice_mute_changes_and_separate_channel_filters():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog._refresh_voice_channels([channel], rebuild=True)

        clock[0] = 50
        first.voice.self_mute = True
        await cog._refresh_voice_channels([channel], rebuild=True)
        clock[0] = 201
        first.voice.self_mute = False
        first.voice.deaf = True
        await cog._refresh_voice_channels([channel], rebuild=True)
        clock[0] = 300
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert await profiles._get_exp(first) == 0
        assert await profiles._get_exp(second) == 4

        await profiles.data.guild(guild).voice_blacklist.set(True)
        await profiles.data.guild(guild).voice_blchannels.set([channel.id])
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions
        assert await profiles.data.guild(guild).whitelist()
        assert not await profiles.data.guild(guild).blacklist()

    asyncio.run(run())


def test_voice_autoregistration_and_concurrent_xp():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        join(channel, first)
        join(channel, second)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions

        await profiles._set_auto_register(guild, True)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert await profiles._is_registered(first)
        assert len(cog._voice_sessions) == 2
        await asyncio.gather(
            *(profiles._give_exp(first, 1) for _ in range(30)),
            *(profiles._give_exp_if_registered(first, 4) for _ in range(30)),
            profiles._register_user(first),
        )
        assert await profiles._get_exp(first) == 150
        assert await profiles._get_level(first) == 2
        assert (await profiles.data.guild(guild).database()).count(first.id) == 1

    asyncio.run(run())


def test_voice_move_resets_departing_member_not_remaining_members():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        old_channel, new_channel = make_channel(guild), make_channel(guild)
        first, second, third, fourth = [make_member(guild) for _ in range(4)]
        for member in (first, second, third, fourth):
            await profiles._register_user(member)
        for member in (first, second, third):
            join(old_channel, member)
        join(new_channel, fourth)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog._refresh_voice_channels([old_channel, new_channel], rebuild=True)
        clock[0] = 100
        leave(old_channel, first)
        join(new_channel, first)
        await cog._refresh_voice_channels([old_channel, new_channel], rebuild=True)
        assert cog._voice_sessions[(guild.id, second.id)].started == 0
        assert cog._voice_sessions[(guild.id, first.id)].started == 100
        assert cog._voice_sessions[(guild.id, fourth.id)].started == 100

    asyncio.run(run())


def test_voice_events_preserve_brief_eligibility_and_mute_changes():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog._refresh_voice_channels([channel], rebuild=True)

        # The Discord cache can already show a rejoin when an earlier leave is processed.
        clock[0] = 100
        await cog.on_voice_state_update(second, voice_state(channel), voice_state())
        assert not cog._voice_sessions
        clock[0] = 101
        await cog.on_voice_state_update(second, voice_state(), voice_state(channel))
        assert cog._voice_sessions[(guild.id, first.id)].started == 101

        clock[0] = 120
        await cog.on_voice_state_update(first, voice_state(channel), voice_state(channel, self_mute=True))
        clock[0] = 271
        await cog.on_voice_state_update(first, voice_state(channel, self_mute=True), voice_state(channel))
        clock[0] = 401
        await cog._refresh_voice_channels([channel])
        assert await profiles._get_exp(first) == 0
        assert await profiles._get_exp(second) == 4

    asyncio.run(run())


def test_voice_join_events_start_tracking_new_channel():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog.on_voice_state_update(first, voice_state(), voice_state(channel))
        assert not cog._voice_sessions
        clock[0] = 50
        await cog.on_voice_state_update(second, voice_state(), voice_state(channel))
        assert len(cog._voice_sessions) == 2
        clock[0] = 350
        await cog._refresh_voice_channels([channel])
        assert await profiles._get_exp(first) == 4
        assert await profiles._get_exp(second) == 4

    asyncio.run(run())


def test_voice_loop_starts_tracking_existing_members():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        await profiles.data.guild(guild).voice_rate.set({"xp": 4, "interval": 0.03})
        cog = make_cog(profiles, [0])
        cog.bot = SimpleNamespace(
            loop=asyncio.get_running_loop(), guilds=[guild], wait_until_ready=AsyncMock()
        )
        task = asyncio.create_task(cog._voice_loop())
        try:
            async def wait_for_award():
                while await profiles._get_exp(first) == 0:
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_award(), timeout=2)
            assert await profiles._get_exp(first) >= 4
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())


def test_disconnect_discards_intervals_and_resume_restarts_them():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        clock = [0]
        cog = make_cog(profiles, clock)
        cog.bot.guilds = [guild]
        await cog._refresh_voice_channels([channel], rebuild=True)
        clock[0] = 250
        await cog.on_shard_disconnect(guild.shard_id)
        clock[0] = 600
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions
        assert await profiles._get_exp(first) == 0
        await cog.on_shard_resumed(guild.shard_id)
        assert cog._voice_sessions[(guild.id, first.id)].started == 600
        clock[0] = 900
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert await profiles._get_exp(first) == 4

    asyncio.run(run())


def test_disconnecting_one_shard_keeps_other_shard_intervals():
    async def run():
        profiles = UserProfile()
        first_guild, second_guild = make_guild(), make_guild()
        second_guild.shard_id = 1
        first_channel, second_channel = make_channel(first_guild), make_channel(second_guild)
        first, second = make_member(first_guild), make_member(first_guild)
        third, fourth = make_member(second_guild), make_member(second_guild)
        for member, channel in ((first, first_channel), (second, first_channel),
                                (third, second_channel), (fourth, second_channel)):
            await profiles._register_user(member)
            join(channel, member)
        clock = [0]
        cog = make_cog(profiles, clock)
        cog.bot.guilds = [first_guild, second_guild]
        await cog._refresh_voice_channels([first_channel, second_channel], rebuild=True)
        clock[0] = 100
        await cog.on_shard_disconnect(0)
        assert (first_guild.id, first.id) not in cog._voice_sessions
        assert cog._voice_sessions[(second_guild.id, third.id)].started == 0
        clock[0] = 300
        await cog._refresh_voice_channels([second_channel])
        assert await profiles._get_exp(first) == 0
        assert await profiles._get_exp(third) == 4

    asyncio.run(run())


def test_voice_award_grants_roles_for_each_crossed_level():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        roles = [SimpleNamespace(id=next(_ids)) for _ in range(3)]
        guild.roles = {role.id: role for role in roles}
        await profiles._register_user(member)
        await profiles.data.guild(guild).roles.set(
            {"2": roles[0].id, "3": roles[1].id, "4": roles[2].id}
        )
        cog = make_cog(profiles, [0])
        await cog._award_voice([(member, 155)])
        assert await profiles._get_level(member) == 3
        assert member.add_roles.await_args.args == (roles[0], roles[1])

    asyncio.run(run())


def test_message_award_level_snapshot_excludes_prior_voice_level_up():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        await profiles._register_user(member)
        assert await profiles._give_exp_if_registered(member, 100) == (1, 2)
        assert await profiles._give_exp(member, 1) == (2, 2)

    asyncio.run(run())


def test_large_voice_award_can_cross_more_than_one_thousand_levels():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        await profiles._register_user(member)
        amount = 10**80
        levels = await profiles._give_exp_if_registered(member, amount)
        assert levels[1] > 1000
        assert await profiles._get_xp_for_level(levels[1] - 1) <= amount
        assert await profiles._get_xp_for_level(levels[1]) > amount

    asyncio.run(run())


def test_rejoin_restores_only_missing_earned_roles():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        roles = [SimpleNamespace(id=next(_ids)) for _ in range(3)]
        guild.roles = {role.id: role for role in roles}
        await profiles._register_user(member)
        await profiles._set_exp(member, 155)
        await profiles.data.guild(guild).roles.set(
            {"1": roles[0].id, "2": roles[1].id, "4": roles[2].id}
        )
        member.roles = [roles[0]]
        cog = make_cog(profiles, [0])
        await cog.on_member_join(member)
        member.add_roles.assert_awaited_once()
        assert member.add_roles.await_args.args == (roles[1],)

    asyncio.run(run())


def test_rejoin_logs_role_permission_failures(caplog):
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        role = SimpleNamespace(id=next(_ids))
        guild.roles[role.id] = role
        await profiles._register_user(member)
        await profiles.data.guild(guild).roles.set({"1": role.id})
        member.add_roles.side_effect = discord.Forbidden(
            MagicMock(status=403, reason="Forbidden"), "missing access"
        )
        cog = make_cog(profiles, [0])
        await cog.on_member_join(member)
        assert await profiles._is_registered(member)
        assert "Could not grant Leveler roles" in caplog.text

    asyncio.run(run())


def test_voice_rate_validation_and_separate_whitelist():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        cog = make_cog(profiles, [0])
        ctx = SimpleNamespace(guild=guild, send=AsyncMock())
        await Leveler.rate.callback(cog, ctx, 4, float("nan"))
        await Leveler.rate.callback(cog, ctx, 4, 0)
        assert await profiles.data.guild(guild).voice_rate() == {"xp": 4, "interval": 300}
        await Leveler.rate.callback(cog, ctx, 8, 2)
        assert await profiles.data.guild(guild).voice_rate() == {"xp": 8, "interval": 120}

        await profiles.data.guild(guild).voice_whitelist.set(True)
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions
        await profiles.data.guild(guild).voice_wlchannels.set([channel.id])
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert len(cog._voice_sessions) == 2
        await profiles.data.guild(guild).voice_blacklist.set(True)
        await profiles.data.guild(guild).voice_blchannels.set([channel.id])
        await cog._refresh_voice_channels([channel], rebuild=True)
        assert not cog._voice_sessions

    asyncio.run(run())


def test_rate_change_preserves_current_interval():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        channel = make_channel(guild)
        first, second = make_member(guild), make_member(guild)
        for member in (first, second):
            await profiles._register_user(member)
            join(channel, member)
        clock = [0]
        cog = make_cog(profiles, clock)
        await cog._refresh_voice_channels([channel], rebuild=True)
        clock[0] = 100
        ctx = SimpleNamespace(guild=guild, send=AsyncMock())
        await Leveler.rate.callback(cog, ctx, 8, 2)
        clock[0] = 300
        await cog._refresh_voice_channels([channel])
        assert await profiles._get_exp(first) == 4
        clock[0] = 420
        await cog._refresh_voice_channels([channel])
        assert await profiles._get_exp(first) == 12

    asyncio.run(run())


def test_cleanup_rechecks_rejoining_member_and_clears_absent_registration():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        await profiles._register_user(member)
        await profiles._set_exp(member, 100)
        del guild.members[member.id]
        fetch_started, finish_fetch = asyncio.Event(), asyncio.Event()

        async def fetch(_):
            fetch_started.set()
            await finish_fetch.wait()
            raise discord.NotFound(MagicMock(status=404, reason="Not Found"), "missing")

        guild.fetch_member.side_effect = fetch
        cog = make_cog(profiles, [0])
        cleanup = asyncio.create_task(cog._reset_member(guild, member.id))
        await fetch_started.wait()
        guild.members[member.id] = member
        finish_fetch.set()
        await cleanup
        assert await profiles._get_exp(member) == 100
        assert await profiles._is_registered(member)

        del guild.members[member.id]
        await cog._reset_member(guild, member.id)
        assert not await profiles._is_registered(member)
        assert await profiles._get_exp(member) == 0

    asyncio.run(run())


def test_cleanup_retains_data_if_discord_cannot_verify_membership(caplog):
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        await profiles._register_user(member)
        await profiles._set_exp(member, 100)
        del guild.members[member.id]
        guild.fetch_member.side_effect = discord.Forbidden(
            MagicMock(status=403, reason="Forbidden"), "missing access"
        )
        cog = make_cog(profiles, [0])
        await cog._reset_member(guild, member.id)
        assert await profiles._is_registered(member)
        assert await profiles._get_exp(member) == 100
        assert "Could not verify membership" in caplog.text

    asyncio.run(run())


def test_rejoin_during_data_deletion_restores_data_and_roles():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        role = SimpleNamespace(id=next(_ids))
        guild.roles[role.id] = role
        await profiles._register_user(member)
        await profiles._set_exp(member, 100)
        await profiles.data.guild(guild).roles.set({"2": role.id})
        del guild.members[member.id]
        guild.fetch_member.side_effect = discord.NotFound(
            MagicMock(status=404, reason="Not Found"), "missing"
        )
        cog = make_cog(profiles, [0])
        deleted, resume = asyncio.Event(), asyncio.Event()
        get_base = profiles.data._get_base_group
        base = get_base(profiles.data.MEMBER)

        async def delayed_clear(*args):
            await base.clear_raw(*args)
            deleted.set()
            await resume.wait()

        def intercept(group, *args):
            if group == profiles.data.MEMBER and not args:
                return SimpleNamespace(clear_raw=delayed_clear)
            return get_base(group, *args)

        with patch.object(profiles.data, "_get_base_group", side_effect=intercept):
            cleanup = asyncio.create_task(cog._reset_member(guild, member.id))
            await deleted.wait()
            guild.members[member.id] = member
            rejoin = asyncio.create_task(cog.on_member_join(member))
            await asyncio.sleep(0)
            resume.set()
            await asyncio.gather(cleanup, rejoin)

        assert await profiles._is_registered(member)
        assert await profiles._get_exp(member) == 100
        assert await profiles._get_level(member) == 2
        assert member.add_roles.await_args.args == (role,)

    asyncio.run(run())


def test_leaderboard_does_not_remove_absent_members_before_cleanup():
    async def run():
        profiles = UserProfile()
        guild = make_guild()
        member = make_member(guild)
        await profiles._register_user(member)
        await profiles._set_exp(member, 100)
        del guild.members[member.id]
        cog = make_cog(profiles, [0])
        ctx = SimpleNamespace(guild=guild, send=AsyncMock())
        await Leveler.toplevel.callback(cog, ctx)
        assert await profiles._is_registered(member)
        assert await profiles._get_exp(member) == 100
        guild.fetch_member.assert_not_awaited()

    asyncio.run(run())
