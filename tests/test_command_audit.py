import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from src.config import Settings
from src.bot import (
    build_about_bot_embed,
    build_guild_command_guide_embed,
    build_commodity_embed,
    build_inventory_search_embed,
    build_command_channel_directory_embed,
    build_loot_command_example_embed,
    GameAssistBot,
    GameAssistCommandTree,
    INVENTORY_CHANNEL_ID,
    LOOT_CHANNEL_ID,
    loot_search_command,
    _allowed_command_channel_id,
    _format_interaction_options,
    _format_markets,
    _interaction_command_name,
    _message_embed_matches,
    _message_records_deployment,
    _deployment_targets_for_files,
    _hub_role_permissions,
    admin_group,
    inventory_group,
    item_group,
    industry_group,
)


def test_about_panel_explains_scope_and_optional_support() -> None:
    embed = build_about_bot_embed()

    assert embed.title == "About SC Companion"
    assert "Server managers" in (embed.description or "")
    assert all(field.name != "Purpose & scope" for field in embed.fields)
    assert any("hosting, domains, storage, security" in field.value for field in embed.fields)
    assert embed.image.url.endswith("support-square-qr.png")


def test_command_channel_guide_lists_commands_and_examples() -> None:
    embed = build_guild_command_guide_embed(["ship_search", "trade_tools"])

    assert embed.title == "SC Companion Command Guide"
    assert any("`/ship`" in field.value and "`/ship name: Carrack`" in field.value for field in embed.fields)
    assert any("`/trade routing`" in field.value for field in embed.fields)
from src.sources.base import CommodityMarket
from src.sources.base import CommodityResult


def test_item_group_exposes_search_without_locator_alias() -> None:
    assert [command.name for command in item_group.commands] == ["search"]


def test_commodity_markets_show_location_update_age() -> None:
    text = _format_markets([
        CommodityMarket(
            terminal_name="Admin",
            system="Stanton",
            planet="Daymar",
            location="Jumptown",
            price=25,
            demand=100,
            game_version="4.9.0",
            updated_at=1_786_100_000,
        )
    ])
    assert "Updated: <t:1786100000:R>" in text


def test_commodity_embed_links_to_uex_and_companion() -> None:
    result = CommodityResult(
        name="Gold (Ore)",
        code="GOLD",
        kind="Ore",
        average_buy_price=10,
        average_sell_price=20,
        is_illegal=False,
        is_mineral=True,
        is_raw=True,
        is_refined=False,
        is_harvestable=False,
        wiki_url=None,
        buy_from=[],
        sell_to=[],
        source_name="UEX",
    )

    embed = build_commodity_embed(result, system="Stanton", sell_system="Pyro")

    source = next(field for field in embed.fields if field.name == "Source")
    assert source.value == (
        "UEX · [View on UEX](https://uexcorp.space/commodities/info/name/gold-ore/)"
    )
    details = next(field for field in embed.fields if field.name == "More Details")
    assert details.value == (
        "[View on SC Companion]"
        "(https://sccompanion.org/#tool=commodity&name=Gold+%28Ore%29&purchase_system=Stanton&sell_system=Pyro)"
    )


def test_deployment_changelog_targets_match_changed_application() -> None:
    assert _deployment_targets_for_files(["src/bot.py", "docs/commands.md"]) == {"discord-changelog"}
    assert _deployment_targets_for_files(["src/web.py", "web/app.js"]) == {"website-changelog"}
    assert _deployment_targets_for_files(["src/bot.py", "web/app.js"]) == {
        "discord-changelog",
        "website-changelog",
    }
    # Unknown files remain a conservative both-target fallback, but production
    # now queries GitHub before reaching it when Render omits local Git history.
    assert _deployment_targets_for_files([]) == {"discord-changelog", "website-changelog"}


def test_deployment_history_entry_deduplicates_a_revision() -> None:
    message = SimpleNamespace(
        embeds=[
            discord.Embed(
                title="Website deployed",
                description="Revision: `123456789abc`",
            )
        ]
    )

    assert _message_records_deployment(message, "123456789abcdef")
    assert not _message_records_deployment(message, "fedcba987654321")
    assert not _message_records_deployment(
        SimpleNamespace(embeds=[discord.Embed(title="Discord channel updated", description="123456789abc")]),
        "123456789abcdef",
    )


def test_website_deployment_monitor_runs_without_discord_restart() -> None:
    source = inspect.getsource(GameAssistBot)

    assert "_website_deployment_monitor_loop" in source
    assert "_record_current_website_deployment" in source
    assert 'changelog:last-observed-website-revision:v2' in source
    assert "await asyncio.sleep(60)" in source
    assert '"Website deployed"' in source


def test_missing_changelog_channel_does_not_mark_deployment_recorded(monkeypatch) -> None:
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abcdef1234567890")
    cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
    bot = SimpleNamespace(
        cache=cache,
        changelog_channels={},
        get_channel=lambda channel_id: None,
        _relocate_recent_misclassified_deployments=AsyncMock(),
        _deployment_change_summary=AsyncMock(return_value="Ice fix"),
        _deployment_targets=AsyncMock(return_value={"discord-changelog"}),
        _deployment_already_recorded=AsyncMock(return_value=False),
    )
    bot._send_changelog = lambda *args: GameAssistBot._send_changelog(bot, *args)

    with pytest.raises(RuntimeError, match="revision was not recorded"):
        asyncio.run(GameAssistBot.record_deployment(bot))

    cache.set.assert_not_awaited()


def test_interaction_command_name_handles_grouped_commands() -> None:
    interaction = SimpleNamespace(
        data={
            "name": "trade",
            "options": [
                {
                    "name": "routing",
                    "type": 1,
                    "options": [{"name": "starting_point", "value": "ARC-L3"}],
                }
            ],
        }
    )

    assert _interaction_command_name(interaction) == "trade routing"


def test_format_interaction_options_flattens_subcommand_options() -> None:
    interaction = SimpleNamespace(
        data={
            "name": "item",
            "options": [
                {
                    "name": "locator",
                    "type": 1,
                    "options": [
                        {"name": "category", "value": "Quantum Drives"},
                        {"name": "size", "value": 1},
                    ],
                }
            ],
        }
    )

    assert _interaction_command_name(interaction) == "item locator"
    assert _format_interaction_options(interaction) == "locator.category: Quantum Drives\nlocator.size: 1"


def test_command_channel_directory_groups_commands_by_channel() -> None:
    settings = Settings(
        discord_token="token",
        discord_client_id="",
        discord_client_secret="",
        discord_redirect_uri="http://127.0.0.1:8000/auth/discord/callback",
        discord_guild_id=123,
        commands_channel_id=456,
        exec_status_channel_id=None,
        exec_admin_role_ids=(),
        bot_admin_role_ids=(),
        bot_admin_user_ids=(),
        cz_timers_channel_id=None,
        audit_log_channel_id=None,
        command_channel_ids={
            "ship": 111,
            "commodity": 222,
            "trade routing": 222,
            "blueprint": 333,
        },
        command_prefix="!",
        database_path="data/test.sqlite3",
        http_timeout_seconds=15,
        cache_ttl_seconds=300,
    )

    embed = build_command_channel_directory_embed(settings)

    assert "<#111>: /ship" in embed.description
    assert "<#222>: /commodity, /trade routing" in embed.description
    assert "<#333>: /blueprint, /mission, /myblueprints" in embed.description
    assert f"<#{INVENTORY_CHANNEL_ID}>: /inventory search" in embed.description


def test_message_embed_matches_existing_embed_payload() -> None:
    embed = discord.Embed(title="Discord Bot Commands - /mining", description="Mining help")
    message = SimpleNamespace(embeds=[embed])

    assert _message_embed_matches(message, embed)

    changed_embed = discord.Embed(title="Discord Bot Commands - /mining", description="Updated help")
    assert not _message_embed_matches(message, changed_embed)


def test_only_cached_bot_hub_messages_are_protected() -> None:
    async def scenario() -> None:
        bot = GameAssistBot.__new__(GameAssistBot)
        bot.visitor_channels = {"bot-start-here": 123}
        bot.cache = SimpleNamespace(get=AsyncMock(side_effect=lambda key: [456, 789] if "commands-reference" in key else None))

        assert await bot._is_protected_hub_message(123, 789)
        assert not await bot._is_protected_hub_message(123, 999)
        assert not await bot._is_protected_hub_message(321, 789)

    asyncio.run(scenario())


def test_hub_admin_commands_are_registered() -> None:
    assert admin_group.get_command("hub-health") is not None
    assert admin_group.get_command("hub-repair") is not None


def test_peep_profile_does_not_protect_sc_companion_hub_channels() -> None:
    bot = GameAssistBot.__new__(GameAssistBot)
    bot.settings = SimpleNamespace(runtime_profile="peep", discord_guild_id=123)
    bot.visitor_category_id = 50
    bot.visitor_channels = {"ship-search": 51}
    channel = SimpleNamespace(
        id=51,
        name="ship-search",
        guild=SimpleNamespace(id=123),
        category=SimpleNamespace(name="SC Companion Hub"),
    )

    assert not bot._is_discord_bot_hub_channel(channel)


def test_hub_roles_have_scoped_permissions() -> None:
    visitor = _hub_role_permissions("Visitor")
    manager = _hub_role_permissions("Bot Manager")

    assert visitor.view_channel and visitor.connect and visitor.use_application_commands
    assert manager.view_channel and manager.send_messages
    assert not manager.manage_guild
    assert not visitor.administrator


def test_inventory_search_command_is_registered() -> None:
    assert inventory_group.get_command("search") is not None
    assert INVENTORY_CHANNEL_ID == 1533075934603772004


def test_mission_command_uses_blueprint_channel_by_default() -> None:
    bot = SimpleNamespace(
        settings=SimpleNamespace(command_channel_ids={"blueprint": 2468}),
        inventory_channel_id=INVENTORY_CHANNEL_ID,
    )

    assert _allowed_command_channel_id(bot, "mission") == 2468
    assert _allowed_command_channel_id(bot, "myblueprints") == 2468


def test_loot_search_is_locked_to_requested_channel() -> None:
    bot = SimpleNamespace(
        settings=SimpleNamespace(command_channel_ids={}),
        inventory_channel_id=INVENTORY_CHANNEL_ID,
    )

    assert LOOT_CHANNEL_ID == 1533075933441822830
    assert _allowed_command_channel_id(bot, "loot search") == LOOT_CHANNEL_ID


def test_loot_example_embed_documents_command_prices_and_confidence() -> None:
    embed = build_loot_command_example_embed()
    values = "\n".join(field.value for field in embed.fields)

    assert embed.title == "Example /loot search Response"
    assert "/loot search name:ADP-mk4 Arms Justified" in embed.description
    assert "Live prices on UEX" in values
    assert "Approved community sightings" in values
    assert "/loot report" in values
    assert "visible only to the person" in values


def test_loot_search_response_is_private_to_requester() -> None:
    source = inspect.getsource(loot_search_command.callback)

    assert "defer(thinking=True, ephemeral=True)" in source
    assert "embed=build_loot_item_embed(result, sightings), ephemeral=True" in source


def test_visitor_hub_channel_replaces_legacy_command_channel() -> None:
    bot = SimpleNamespace(
        settings=SimpleNamespace(command_channel_ids={"ship": 2468}),
        inventory_channel_id=INVENTORY_CHANNEL_ID,
        visitor_channels={"ship-search": 1357},
    )

    assert GameAssistBot.allowed_command_channel_ids(bot, "ship") == {1357}


def test_industry_planning_commands_are_registered() -> None:
    assert industry_group.get_command("split") is not None
    assert industry_group.get_command("refinery") is not None
    assert industry_group.get_command("brief") is not None


def test_inventory_search_embed_shows_station_and_item_metadata() -> None:
    embed = build_inventory_search_embed(
        [
            {
                "name": "250-E Laser Pointer",
                "location": "Everus Harbor",
                "quantity": 3,
                "category": "Personal Weapons",
                "item_type": "Attachments",
                "item_size": "1",
            }
        ],
        station="Everus Harbor",
        item_type="Attachments",
    )

    assert "Station: Everus Harbor" in embed.description
    assert "250-E Laser Pointer" in embed.description
    assert "250-E Laser Pointer** × 3 — Everus Harbor" not in embed.description
    assert "Personal Weapons / Attachments / Size 1" in embed.description
    assert "Showing 1 of 1 matching item" in embed.footer.text


def test_inventory_search_embed_keeps_locations_without_station_filter() -> None:
    embed = build_inventory_search_embed(
        [{"name": "FS-9 LMG", "location": "Port Tressler", "quantity": 1}]
    )

    assert "FS-9 LMG** × 1 — Port Tressler" in embed.description


def test_autocomplete_skips_synchronous_command_auditing() -> None:
    settings = Settings(
        discord_token="token",
        discord_client_id="",
        discord_client_secret="",
        discord_redirect_uri="http://127.0.0.1:8000/auth/discord/callback",
        discord_guild_id=123,
        commands_channel_id=None,
        exec_status_channel_id=None,
        exec_admin_role_ids=(),
        bot_admin_role_ids=(),
        bot_admin_user_ids=(),
        cz_timers_channel_id=None,
        audit_log_channel_id=456,
        command_channel_ids={},
        command_prefix="!",
        database_path="data/test.sqlite3",
        http_timeout_seconds=15,
        cache_ttl_seconds=300,
    )
    cache = SimpleNamespace(close=AsyncMock())
    sources = SimpleNamespace(close=AsyncMock())
    bot = GameAssistBot(settings, cache, sources)
    bot.log_audit_event = AsyncMock()
    interaction = SimpleNamespace(type=discord.InteractionType.autocomplete)

    assert asyncio.run(bot.tree.interaction_check(interaction))
    bot.log_audit_event.assert_not_awaited()


def test_discord_audit_is_saved_when_channel_is_not_configured() -> None:
    settings = Settings(
        discord_token="token",
        discord_client_id="",
        discord_client_secret="",
        discord_redirect_uri="http://127.0.0.1:8000/auth/discord/callback",
        discord_guild_id=123,
        commands_channel_id=None,
        exec_status_channel_id=None,
        exec_admin_role_ids=(),
        bot_admin_role_ids=(),
        bot_admin_user_ids=(),
        cz_timers_channel_id=None,
        audit_log_channel_id=None,
        command_channel_ids={},
        command_prefix="!",
        database_path="data/test.sqlite3",
        http_timeout_seconds=15,
        cache_ttl_seconds=300,
    )
    cache = SimpleNamespace(add_audit_event=AsyncMock(), close=AsyncMock())
    sources = SimpleNamespace(close=AsyncMock())
    bot = GameAssistBot(settings, cache, sources)

    asyncio.run(bot.log_audit_event("Command Used", {"Command": "/mining"}))

    cache.add_audit_event.assert_awaited_once_with("Command Used", {"Command": "/mining"})
def test_reputation_approval_saves_progress_without_creating_roles() -> None:
    source = inspect.getsource(GameAssistBot.review_reputation_application)

    assert "await self.cache.save_reputation_progress(" in source
    assert "create_role" not in source
    assert "add_roles" not in source
    assert "remove_roles" not in source
    assert 'role.id == int(reviewer_role_id)' in source


def test_reputation_review_buttons_survive_bot_restarts() -> None:
    setup_source = inspect.getsource(GameAssistBot.setup_hook)

    assert "self.add_view(ReputationApplicationReviewView())" in setup_source


def test_reputation_panel_uses_dependent_giver_and_level_selects() -> None:
    from src.bot import (
        ReputationGiverSelect,
        ReputationLevelSelect,
        ReputationSubmissionModal,
    )

    giver_source = inspect.getsource(ReputationGiverSelect)
    level_source = inspect.getsource(ReputationLevelSelect)
    modal_source = inspect.getsource(ReputationSubmissionModal)
    assert "givers[start:start + 25]" in giver_source
    assert "REPUTATION_LADDERS[giver]" in level_source
    assert "ReputationSubmissionModal(self.giver, self.values[0])" in level_source
    assert "discord.ui.TextInput" not in modal_source


def test_reputation_submission_goes_directly_to_private_review() -> None:
    from src.bot import GameAssistBot, reputation_submit_command

    source = inspect.getsource(reputation_submit_command.callback)
    assert "process_reputation_submission" in source
    assert "track_reputation_submission" in source
    assert "auto_verify" not in source
    worker_source = inspect.getsource(GameAssistBot.process_reputation_submission)
    assert "Waiting for a reputation reviewer" in worker_source
    assert "Pending reviewer decision" in worker_source
    assert "ReputationApplicationReviewView()" in worker_source
    assert "verify_reputation_screenshot" not in worker_source


def test_activity_tracking_uses_message_and_voice_events() -> None:
    message_source = inspect.getsource(GameAssistBot.on_message)
    voice_source = inspect.getsource(GameAssistBot.on_voice_state_update)

    assert "record_discord_message_activity" in message_source
    assert "start_discord_voice_session" in voice_source
    assert "finish_discord_voice_session" in voice_source


def test_activity_command_does_not_require_reputation() -> None:
    from src.bot import _progress_card_image, activity_command, rep_command

    source = inspect.getsource(activity_command.callback)
    rep_source = inspect.getsource(rep_command.callback)
    card_source = inspect.getsource(_progress_card_image)
    setup_source = inspect.getsource(GameAssistBot.setup_hook)
    assert "discord_monthly_activity" in source
    assert "reputation_progress" not in source
    assert "_progress_card_image" in source
    assert "_progress_card_image" in rep_source
    assert "member.joined_at" in card_source
    assert '"MESSAGES"' in card_source
    assert '"VOICE"' in card_source
    assert '"ACTIVE DAYS"' in card_source
    assert 'accent = "#38c8f4"' in card_source
    assert "award_group, rep_command, reputation_submit_command, activity_command" in setup_source


def test_public_award_progress_commands_pass_the_shared_bot_gate() -> None:
    source = inspect.getsource(GameAssistCommandTree.interaction_check)

    assert "award_progress_utility" in source
    assert 'command_name in {"activity", "rep", "rep-submit"}' in source
    assert 'command_name.startswith("award ")' in source
