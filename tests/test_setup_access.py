"""Permissions-first setup and live authorization regression coverage."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest
from fastapi import HTTPException

from src import web
from src.bot import respond_with_admin_panel, _can_manage_setup, _can_uninstall_bot
from src.cache import SQLiteCache
from src.setup_access import AdminAccessPanel, can_configure_public_bot
from src.setup_panel import UnifiedAdminPanel
from tests.test_unified_setup import make_context, get_control


def test_first_setup_selects_roles_before_features():
    async def check():
        interaction, state = make_context()
        state.update(access=None, guild=None)
        assert not await _can_manage_setup(interaction, interaction.client)
        await respond_with_admin_panel(interaction)
        panel = interaction.response.send_message.await_args.kwargs["view"]
        assert isinstance(panel, AdminAccessPanel)
        assert panel.total_children_count <= 40
        assert "Select enabled features" not in str(panel.to_components())
        assert get_control(panel, discord.ui.RoleSelect, "Select all roles that can configure SC Companion").max_values == 25
        assert get_control(panel, discord.ui.Button, "Create bot admin role: No")
        interaction.client.cache.save_guild_bot_settings.assert_not_awaited()

        # A native role picker lists roles by ID, not a hard-coded name list.
        role = interaction.guild.roles[0]
        picker = get_control(panel, discord.ui.RoleSelect, "Select all roles that can configure SC Companion")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(type(picker), "values", property(lambda self: [role]))
            await picker.callback(interaction)
        panel = interaction.response.edit_message.await_args.kwargs["view"]
        await panel.save(interaction)
        assert state["access"]["role_ids"] == [77]
        assert isinstance(interaction.edit_original_response.await_args.kwargs["view"], UnifiedAdminPanel)
        interaction.guild.create_role.assert_not_awaited()
        interaction.client.cache.save_guild_bot_settings.assert_not_awaited()
        assert await _can_manage_setup(interaction, interaction.client)
    asyncio.run(check())


def test_create_dedicated_admin_role_with_existing_roles():
    async def check():
        interaction, state = make_context(owner=True)
        state.update(access=None, guild=None)
        role = Mock(spec=discord.Role)
        role.id, role.name, role.managed, role.mention = 88, "SC Companion Admin", False, "<@&88>"
        role.is_default.return_value = False
        interaction.guild.create_role.return_value = role
        panel = AdminAccessPanel(interaction.guild, interaction.user.id, None, selected=[77])
        await get_control(panel, discord.ui.Button, "Create bot admin role: No").callback(interaction)
        panel = interaction.response.edit_message.await_args.kwargs["view"]
        assert panel.create
        assert await panel.interaction_check(interaction)
        await panel.save(interaction)
        assert set(state["access"]["role_ids"]) == {77, 88}
        assert state["access"]["created_role_id"] == 88
        assert interaction.guild.create_role.await_args.kwargs["permissions"].value == 0
        interaction.user.add_roles.assert_not_called()
    asyncio.run(check())


def test_role_policy_overrides_discord_permissions_and_revokes_open_panels():
    async def check():
        interaction, state = make_context()
        bot = interaction.client
        interaction.user.guild_permissions = discord.Permissions.none()
        assert await can_configure_public_bot(interaction, bot)
        panel = await UnifiedAdminPanel.open(interaction)
        assert await panel.interaction_check(interaction)
        assert not await _can_uninstall_bot(interaction, bot)
        state["access"]["role_ids"] = []
        interaction.user.guild_permissions = discord.Permissions(administrator=True)
        assert not await can_configure_public_bot(interaction, bot)
        assert not await panel.interaction_check(interaction)
        await panel._save(interaction)
        bot.cache.save_guild_bot_settings.assert_not_awaited()
        interaction.guild.owner_id = interaction.user.id
        assert await can_configure_public_bot(interaction, bot)
        assert await _can_uninstall_bot(interaction, bot)
        assert await AdminAccessPanel(interaction.guild, interaction.user.id, state["access"]).interaction_check(interaction)
    asyncio.run(check())


def test_no_role_name_or_everyone_bypass_and_no_nonowner_policy_edits():
    async def check():
        interaction, state = make_context()
        bot = interaction.client
        interaction.user.roles[0].name = "SC Companion Admin"
        state["access"]["role_ids"] = [99]
        assert not await can_configure_public_bot(interaction, bot)
        assert not await AdminAccessPanel(interaction.guild, interaction.user.id, state["access"]).interaction_check(interaction)
        state.update(access=None, guild=None)
        panel = AdminAccessPanel(interaction.guild, interaction.user.id, None, selected=[interaction.guild.id])
        await panel.save(interaction)
        bot.cache.save_guild_admin_access.assert_not_awaited()
        assert "no longer available" in str(interaction.edit_original_response.await_args.kwargs["view"].to_components())
    asyncio.run(check())


def test_create_role_missing_permission_does_not_save():
    async def check():
        interaction, state = make_context(manage_roles=False, owner=True)
        state.update(access=None, guild=None)
        panel = AdminAccessPanel(interaction.guild, interaction.user.id, None, create=True)
        await panel.save(interaction)
        interaction.guild.create_role.assert_not_awaited()
        interaction.client.cache.save_guild_admin_access.assert_not_awaited()
        assert "Manage Roles permission" in str(interaction.edit_original_response.await_args.kwargs["view"].to_components())
    asyncio.run(check())


def test_policy_persisted_per_guild_and_compare_and_swap(tmp_path):
    async def check():
        path = str(tmp_path / "access.sqlite")
        cache = await SQLiteCache.create(path)
        assert await cache.guild_admin_access(20) is None
        assert await cache.save_guild_admin_access(20, [77, 88, 77], 88, 10, None)
        policy = await cache.guild_admin_access(20)
        assert policy["role_ids"] == [77, 88]
        assert not await cache.save_guild_admin_access(20, [99], None, 11, None)
        assert await cache.save_guild_admin_access(20, [], 88, 10, policy["revision"])
        assert not await cache.save_guild_admin_access(20, [99], None, 10, policy["revision"])
        assert await cache.guild_admin_access(21) is None
        with pytest.raises(ValueError):
            await cache.save_guild_admin_access(21, [21], None, 10, None)
        await cache.close()
        cache = await SQLiteCache.create(path)
        assert (await cache.guild_admin_access(20))["role_ids"] == []
        await cache.purge_guild_data(20)
        assert await cache.guild_admin_access(20) is None
        await cache.close()
    asyncio.run(check())


@pytest.mark.parametrize("policy,role_ids,discord_permissions,owner,legacy,expected", [
    (None, [], 32, False, False, 409),
    (None, [], 32, True, False, 409),
    (None, [], 32, False, True, 200),
    ({"role_ids": [77]}, [77], 0, False, False, 200),
    ({"role_ids": [77]}, [], 8, False, True, 403),
    ({"role_ids": []}, [], 8, False, True, 403),
    ({"role_ids": []}, [], 0, True, False, 200),
])
def test_website_checks_live_membership_and_same_policy(monkeypatch, policy, role_ids, discord_permissions, owner, legacy, expected):
    async def check():
        cache = SimpleNamespace(guild_admin_access=AsyncMock(return_value=policy),
                                guild_bot_settings=AsyncMock(return_value={} if legacy else None))
        monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=cache,
            settings=SimpleNamespace(http_timeout_seconds=3, public_discord_token="fake", discord_token="fake")))
        def response(payload):
            result = AsyncMock()
            result.status = 200
            result.json.return_value = payload
            context = AsyncMock()
            context.__aenter__.return_value = result
            return context
        session = Mock()
        session.get.side_effect = [
            response({"id": "20", "owner_id": "10" if owner else "11"}),
            response({"roles": [str(role_id) for role_id in role_ids]}),
            response([{"id": "20", "permissions": str(discord_permissions)}, {"id": "77", "permissions": "0"}]),
        ]
        context = AsyncMock()
        context.__aenter__.return_value = session
        monkeypatch.setattr(web.aiohttp, "ClientSession", lambda **_: context)
        if expected == 200:
            assert (await web._verify_live_guild_manager(20, 10))["id"] == "20"
        else:
            with pytest.raises(HTTPException) as exc:
                await web._verify_live_guild_manager(20, 10)
            assert exc.value.status_code == expected
    asyncio.run(check())
