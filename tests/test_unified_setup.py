"""Public Discord setup regression coverage using the actual Components V2 payload."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord
import pytest

from src.bot import GameAssistBot, _can_configure_optional_features, _can_manage_awards, respond_with_admin_panel
from src.guild_config import default_module_settings
from src.setup_panel import UnifiedAdminPanel, _merge_setup, read_setup


def run(coro):
    return asyncio.run(coro)


def make_context(*, manage_server=True, manage_roles=True, owner=False, pilot=False):
    member = Mock(spec=discord.Member)
    member.id = 10
    admin_role = Mock(spec=discord.Role)
    admin_role.id, admin_role.name, admin_role.managed, admin_role.mention = 77, "Existing admin", False, "<@&77>"
    admin_role.is_default.return_value = False
    member.roles = [admin_role] if manage_server else []
    member.guild_permissions = discord.Permissions(manage_guild=manage_server)
    bot_member = SimpleNamespace(guild_permissions=discord.Permissions(manage_channels=True, manage_roles=manage_roles))
    guild = SimpleNamespace(id=20, name="Test Discord", owner_id=10 if owner else 11,
                            me=bot_member, roles=[admin_role], get_role=lambda key: admin_role if key == admin_role.id else None, get_channel=lambda key: None,
                            create_role=AsyncMock())
    bot = Mock(spec=GameAssistBot)
    bot.settings = SimpleNamespace(runtime_profile="public", discord_guild_id=1,
                                   award_test_guild_id=20 if pilot else 1, announcement_testing_only=True)
    bot._activity_tracking_guilds = set()
    bot._admin_access_locks = {}
    state = {"access": {"role_ids": [77], "revision": "initial", "created_role_id": None, "configured_by": 11}}
    award = {"enabled": False, "manager_role_id": None, "announcement_channel_id": None}
    state["guild"] = {"channel_setup_mode": "manual", "modules": default_module_settings(False)}

    async def save_guild(guild_id, name, modules, user_id, mode):
        state["guild"] = {"channel_setup_mode": mode, "modules": modules}

    async def save_award(guild_id, enabled, role_id, user_id, announcement_id):
        award.update(enabled=enabled, manager_role_id=role_id, announcement_channel_id=announcement_id)

    async def set_cache(key, value, ttl):
        state[key] = value

    async def save_access(guild_id, role_ids, created_role_id, user_id, expected_revision):
        if (state["access"] or {}).get("revision") != expected_revision:
            return False
        state["access"] = {"role_ids": role_ids, "created_role_id": created_role_id, "configured_by": user_id, "revision": "next"}
        return True

    bot.cache = SimpleNamespace(guild_admin_access=AsyncMock(side_effect=lambda _: state["access"]),
                                save_guild_admin_access=AsyncMock(side_effect=save_access), guild_bot_settings=AsyncMock(side_effect=lambda _: state["guild"]),
                                award_settings=AsyncMock(return_value=award), get=AsyncMock(side_effect=state.get),
                                set=AsyncMock(side_effect=set_cache), save_guild_bot_settings=AsyncMock(side_effect=save_guild),
                                save_award_settings=AsyncMock(side_effect=save_award), request_public_discord_setup=AsyncMock(),
                                clear_discord_voice_sessions=AsyncMock())
    interaction = SimpleNamespace(client=bot, guild=guild, guild_id=guild.id, user=member,
                                  response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), defer=AsyncMock()),
                                  edit_original_response=AsyncMock())
    return interaction, state


def get_control(view, kind, label):
    return next(item for item in view.walk_children() if isinstance(item, kind)
                and (getattr(item, "label", None) == label or getattr(item, "placeholder", None) == label))


def test_public_setup_opens_single_ephemeral_components_v2_message():
    async def check():
        interaction, _ = make_context()
        await respond_with_admin_panel(interaction)
        call = interaction.response.send_message.await_args
        assert call.kwargs["ephemeral"]
        assert "embed" not in call.kwargs
        view = call.kwargs["view"]
        assert isinstance(view, UnifiedAdminPanel)
        assert len(view.to_components()) == 1
        data = view.to_components()[0]
        assert data["type"] == 17
        assert view.total_children_count <= 40
        labels = [getattr(i, "label", "") for i in view.walk_children()]
        assert "Create Award Manager" in labels and "Create Reputation Reviewer" in labels
        assert "Award Setup" not in labels and "Reputation Setup" not in labels
        assert "Save & repair" in labels
        selector = get_control(view, discord.ui.Select, "Select enabled features")
        assert {i.value for i in selector.options} >= {"award", "reputation", "mining_tools"}
    run(check())


@pytest.mark.parametrize("manage,owner,expected", [(True, False, True), (False, True, True), (False, False, False)])
def test_setup_authority_does_not_grant_award_manager_authority(manage, owner, expected):
    async def check():
        interaction, _ = make_context(manage_server=manage, owner=owner)
        assert await _can_configure_optional_features(interaction, interaction.client) is expected
        assert await _can_manage_awards(interaction, interaction.client) is owner
    run(check())


def test_not_server_owner_can_create_manager_role_and_enable_awards():
    async def check():
        interaction, _ = make_context()
        guild = interaction.guild
        role = Mock(spec=discord.Role)
        role.id, role.name, role.managed = 123, "Award Manager", False
        role.is_default.return_value = False
        async def create_role(**kwargs):
            guild.roles.append(role)
            guild.get_role = lambda role_id: role if role_id == 123 else None
            return role
        guild.create_role.side_effect = create_role
        view = await UnifiedAdminPanel.open(interaction)
        assert await view.interaction_check(interaction)
        await get_control(view, discord.ui.Button, "Create Award Manager").callback(interaction)
        updated = interaction.response.edit_message.await_args.kwargs["view"]
        assert updated.create_roles == {"award"}
        guild.create_role.assert_not_awaited()  # no role or settings change until save
        updated.draft["award"]["enabled"] = True
        await updated._repair(interaction)
        guild.create_role.assert_awaited_once()
        assert guild.create_role.await_args.kwargs["permissions"].value == 0
        interaction.client.cache.save_award_settings.assert_awaited_once_with(20, True, 123, 10, None)
        interaction.client.cache.request_public_discord_setup.assert_awaited_once_with(20)
        assert interaction.edit_original_response.await_args.kwargs["view"].draft["award"]["manager_role_id"] == 123
    run(check())


def test_manager_can_pick_existing_award_role_in_same_message():
    async def check():
        interaction, _ = make_context()
        role = Mock(spec=discord.Role)
        role.id, role.managed = 124, False
        role.is_default.return_value = False
        interaction.guild.get_role = lambda key: role if key == role.id else None
        view = await UnifiedAdminPanel.open(interaction)
        picker = get_control(view, discord.ui.RoleSelect, "Choose existing award manager")
        picker._values = [role]
        # Discord routes select values through ContextVar; directly populate the
        # handler's values for this unit test.
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(type(picker), "values", property(lambda self: [role]))
            await picker.callback(interaction)
        new = interaction.response.edit_message.await_args.kwargs["view"]
        assert new.draft["award"]["manager_role_id"] == 124
        interaction.client.cache.save_award_settings.assert_not_awaited()
        await new._save(interaction)
        interaction.client.cache.save_award_settings.assert_awaited_once_with(20, False, 124, 10, None)
    run(check())


def test_missing_bot_manage_roles_is_explained_without_saving():
    async def check():
        interaction, _ = make_context(manage_roles=False)
        view = await UnifiedAdminPanel.open(interaction)
        view.create_roles.add("award")
        await view._save(interaction)
        interaction.guild.create_role.assert_not_awaited()
        interaction.client.cache.save_guild_bot_settings.assert_not_awaited()
        payload = str(interaction.edit_original_response.await_args.kwargs["view"].to_components())
        assert "Manage Roles permission" in payload
    run(check())


def test_reputation_requires_reviewer_and_preserves_private_queue():
    async def check():
        interaction, _ = make_context()
        view = await UnifiedAdminPanel.open(interaction)
        view.draft["reputation"]["enabled"] = True
        await view._save(interaction)
        assert "Reputation Reviewer role" in str(interaction.edit_original_response.await_args.kwargs["view"].to_components())
        interaction.client.cache.save_guild_bot_settings.assert_not_awaited()
        interaction.client.cache.request_public_discord_setup.assert_not_awaited()
        role = Mock(spec=discord.Role)
        role.id, role.managed = 124, False
        role.is_default.return_value = False
        interaction.guild.get_role = lambda key: role if key == role.id else None
        view = await UnifiedAdminPanel.open(interaction)
        view.draft["reputation"].update(enabled=True, reviewer_role_id=124, submission_channel_id=999)
        await view._save(interaction)
        assert "private review queue must deny" in str(interaction.edit_original_response.await_args.kwargs["view"].to_components())
        interaction.client.cache.set.assert_not_awaited()
    run(check())


def test_merged_changes_keep_other_admins_settings_and_clear_manual_routes_on_automatic():
    async def check():
        interaction, _ = make_context()
        initial = await read_setup(interaction.client, interaction.guild)
        draft = await read_setup(interaction.client, interaction.guild)
        current = await read_setup(interaction.client, interaction.guild)
        draft["mode"] = "automatic"
        draft["modules"]["blueprints"]["enabled"] = True
        current["modules"]["ship_search"].update(enabled=True, channel_id=111)
        current["award"]["manager_role_id"] = 123
        merged = _merge_setup(initial, draft, current)
        assert merged["modules"]["blueprints"]["enabled"]
        assert merged["modules"]["ship_search"] == {"enabled": True, "channel_id": None, "resource_channel_id": None}
        assert merged["award"]["manager_role_id"] == 123
    run(check())


def test_pilot_layout_with_all_controls_and_errors_stays_under_discord_limit():
    async def check():
        interaction, _ = make_context(pilot=True, owner=True)
        initial = await read_setup(interaction.client, interaction.guild)
        panel = UnifiedAdminPanel(interaction.guild, interaction.user.id, initial, optional=True, pilot=True,
                                  development=True, errors=["Awards: permission issue", "Reputation: permission issue"])
        assert panel.total_children_count == len(list(panel.walk_children()))
        assert panel.total_children_count <= 40
        assert "Development announcements" in [getattr(i, "label", "") for i in panel.walk_children()]
    run(check())

def test_award_configure_slash_command_uses_same_manager_permission():
    from src.bot import award_configure_command
    async def check():
        interaction, _ = make_context()
        await award_configure_command.callback(interaction, True)
        interaction.client.cache.save_award_settings.assert_awaited_once_with(20, True, None, 10, None)
        ordinary, _ = make_context(manage_server=False)
        await award_configure_command.callback(ordinary, True)
        ordinary.client.cache.save_award_settings.assert_not_awaited()
    run(check())
