"""Regression coverage for third-party guilds using Awards and Reputation."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from fastapi import HTTPException

from src import bot as bot_module, web
from src.bot import GameAssistBot, _private_feature_queue


def run(coro):
    return asyncio.run(coro)


def test_public_global_registration_keeps_announcements_pilot_only(monkeypatch):
    async def check():
        worker = Mock(spec=GameAssistBot)
        worker.settings = SimpleNamespace(runtime_profile="public", discord_guild_id=None, award_test_guild_id=1)
        worker.malware = SimpleNamespace(start=AsyncMock())
        worker.tree = SimpleNamespace(add_command=Mock(), sync=AsyncMock(), copy_global_to=Mock())
        monkeypatch.setattr(bot_module, "admin_group", discord.app_commands.Group(name="admin", description="Management"))
        await GameAssistBot.setup_hook(worker)
        global_names = {call.args[0].name for call in worker.tree.add_command.call_args_list if not call.kwargs}
        pilot_names = {call.args[0].name for call in worker.tree.add_command.call_args_list if call.kwargs}
        assert {"award", "rep", "rep-submit", "activity"} <= global_names
        assert "announcement" not in global_names
        assert pilot_names == {"announcement"}
    run(check())


def test_public_optional_features_are_off_by_default():
    async def check():
        worker = Mock(spec=GameAssistBot)
        worker.settings = SimpleNamespace(runtime_profile="public")
        worker.cache = SimpleNamespace(award_settings=AsyncMock(return_value={"enabled": False}),
                                      get=AsyncMock(return_value={}))
        worker._activity_tracking_guilds = set()
        guild = SimpleNamespace(id=2, me=object(), create_text_channel=AsyncMock(), create_category=AsyncMock())
        await GameAssistBot.ensure_public_award_channels(worker, guild, create_missing=True)
        await GameAssistBot.ensure_public_reputation_channels(worker, guild, create_missing=True)
        guild.create_category.assert_not_awaited()
        guild.create_text_channel.assert_not_awaited()
    run(check())


def test_public_setup_requests_only_queue_work(monkeypatch):
    async def check():
        cache = SimpleNamespace(award_settings=AsyncMock(return_value={"enabled": True}),
            get=AsyncMock(return_value={"enabled": True, "reviewer_role_id": 7}), set=AsyncMock(),
            request_public_discord_setup=AsyncMock())
        monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=cache, settings=SimpleNamespace(award_test_guild_id=1)))
        monkeypatch.setattr(web, "_award_dashboard_manager", AsyncMock())
        direct_api = AsyncMock()
        monkeypatch.setattr(web, "_discord_api", direct_api)
        user = SimpleNamespace(id=9)
        assert (await web.create_award_announcement_channel(2, user))["status"] == "pending"
        assert (await web.create_reputation_channels(2, user))["status"] == "pending"
        direct_api.assert_not_awaited()
        assert cache.request_public_discord_setup.await_count == 2
        assert [c.args[0] for c in cache.set.await_args_list] == ["guild:2:award-setup-requested", "guild:2:reputation-setup-requested"]
    run(check())


def test_private_queue_rejects_other_visibility_grants():
    everyone, reviewer, outsider = Mock(spec=discord.Role), Mock(spec=discord.Role), Mock(spec=discord.Role)
    everyone.id, reviewer.id, outsider.id = 20, 21, 22
    reviewer.is_default.return_value = False
    reviewer.managed = False
    bot_member = Mock(spec=discord.Member)
    bot_member.id = 23
    guild = SimpleNamespace(id=20, default_role=everyone, me=bot_member, get_role=lambda _: reviewer)
    channel = Mock(spec=discord.TextChannel)
    channel.guild = guild
    channel.overwrites = {
        everyone: discord.PermissionOverwrite(view_channel=False),
        reviewer: discord.PermissionOverwrite(view_channel=True),
        bot_member: discord.PermissionOverwrite(view_channel=True),
    }
    channel.overwrites_for.side_effect = lambda target: channel.overwrites.get(target, discord.PermissionOverwrite())
    assert _private_feature_queue(guild, channel, reviewer.id)
    channel.overwrites[outsider] = discord.PermissionOverwrite(view_channel=True)
    assert not _private_feature_queue(guild, channel, reviewer.id)
    del channel.overwrites[outsider]
    channel.overwrites[everyone] = discord.PermissionOverwrite(view_channel=True)
    assert not _private_feature_queue(guild, channel, reviewer.id)


def test_public_award_does_not_adopt_same_named_privileged_role(monkeypatch):
    async def check():
        cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
        monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=cache, settings=SimpleNamespace(award_test_guild_id=1)))
        existing = {"id": 9, "name": "Admin", "managed": False, "permissions": "8"}
        roles = AsyncMock(return_value=[existing])
        api = AsyncMock(return_value={"id": "10", "name": "Admin", "permissions": "0"})
        monkeypatch.setattr(web, "_discord_guild_roles", roles)
        monkeypatch.setattr(web, "_discord_api", api)
        monkeypatch.setattr(web, "_public_bot_token", lambda: "example")
        assert (await web._ensure_discord_award_role(2, "Admin", award_id=5))["id"] == "10"
        assert api.await_args.args == ("POST", "/guilds/2/roles")
        assert api.await_args.kwargs["json_payload"]["permissions"] == "0"
        cache.set.assert_awaited_once_with("guild:2:award-role:5", 10, 315360000)
        cache.get.return_value = 9
        api.reset_mock()
        with pytest.raises(HTTPException):
            await web._ensure_discord_award_role(2, "Admin", award_id=5)
        api.assert_not_awaited()
    run(check())
