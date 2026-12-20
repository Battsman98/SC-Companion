import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import psycopg
import pytest

from src import bot as bot_module
from src.cache import PUBLIC_DISCORD_SETUP_CHANNEL, SQLiteCache
from src.postgres_compat import PostgresConnection
from src.bot import (
    MARKETPLACE_SHEET_SAMPLE_FILENAME,
    GameAssistBot,
    build_marketplace_store_guide_embed,
)


def test_public_guild_repair_runs_every_six_hours(monkeypatch):
    guild = SimpleNamespace(id=42)
    sleep = AsyncMock()
    monkeypatch.setattr(bot_module.asyncio, "sleep", sleep)
    instance = SimpleNamespace(
        settings=SimpleNamespace(runtime_profile="public"),
        guilds=[guild],
        is_closed=MagicMock(side_effect=[False, False, True]),
        wait_until_ready=AsyncMock(),
        _sync_public_guild_setup=AsyncMock(),
    )

    asyncio.run(GameAssistBot._guild_sync_loop(instance))

    assert [call.args for call in sleep.await_args_list] == [(21600,), (21600,)]
    assert [call.kwargs for call in instance._sync_public_guild_setup.await_args_list] == [
        {"repair": True}, {"repair": True},
    ]


def test_setup_command_opens_the_existing_manager_setup_panel(monkeypatch):
    open_setup = AsyncMock()
    monkeypatch.setattr(bot_module, "respond_with_admin_panel", open_setup)
    interaction = SimpleNamespace()

    asyncio.run(bot_module.setup_command.callback(interaction))

    open_setup.assert_awaited_once_with(interaction)


def test_postgres_setup_request_stores_the_revision_and_notifies_in_one_statement():
    connection = MagicMock()
    cache = SQLiteCache(PostgresConnection(connection))

    asyncio.run(cache.request_public_discord_setup(42))

    connection.execute.assert_called_once()
    statement, params = connection.execute.call_args.args
    assert "INSERT INTO cache_entries" in statement
    assert "SELECT pg_notify(%s, %s) FROM queued" in statement
    assert params[0] == "guild:42:discord-setup-request"
    assert params[-2:] == (PUBLIC_DISCORD_SETUP_CHANNEL, "42")
    connection.commit.assert_called_once()


def test_postgres_setup_lookup_binds_the_wildcard_as_a_parameter():
    connection = MagicMock()
    connection.execute.return_value.fetchall.return_value = [("guild:42:discord-setup-request",)]
    cache = SQLiteCache(PostgresConnection(connection))

    assert asyncio.run(cache.pending_public_discord_setups()) == [42]

    statement, params = connection.execute.call_args.args
    assert "WHERE cache_key LIKE %s AND expires_at > %s" in statement
    assert params[0] == "guild:%:discord-setup-request"


def test_award_panel_repairs_roles_for_the_public_worker(monkeypatch):
    ensure_role = AsyncMock()
    monkeypatch.setattr(bot_module, "_ensure_award_role", ensure_role)
    guild = SimpleNamespace(
        id=42,
        me=SimpleNamespace(guild_permissions=SimpleNamespace(manage_roles=True)),
        categories=[],
    )
    definitions = AsyncMock(return_value=[{"name": "Explorer", "role_color": 25}])
    instance = SimpleNamespace(
        settings=SimpleNamespace(runtime_profile="public"),
        cache=SimpleNamespace(award_definitions=definitions),
    )

    asyncio.run(GameAssistBot.ensure_award_panel(instance, guild))

    definitions.assert_awaited_once_with(42, active_only=False)
    ensure_role.assert_awaited_once_with(guild, "Explorer", 25)

    instance.settings.runtime_profile = "peep"
    ensure_role.reset_mock()
    asyncio.run(GameAssistBot.ensure_award_panel(instance, guild))
    ensure_role.assert_not_awaited()


def test_postgres_listener_subscribes_before_draining_and_handles_a_setup_event(monkeypatch):
    calls = []

    async def execute(statement):
        calls.append(statement)

    async def drain():
        calls.append("drain")

    async def apply(guild_id):
        calls.append(guild_id)

    async def notifies():
        yield SimpleNamespace(payload="invalid")
        yield SimpleNamespace(payload="42")

    connection = MagicMock()
    connection.__aenter__ = AsyncMock(return_value=connection)
    connection.__aexit__ = AsyncMock(return_value=False)
    connection.execute = execute
    connection.notifies = notifies
    connect = AsyncMock(return_value=connection)
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    instance = SimpleNamespace(
        settings=SimpleNamespace(database_path="postgresql://setup-test"),
        is_closed=MagicMock(side_effect=[False, True, True]),
        wait_until_ready=AsyncMock(),
        _drain_public_setup_requests=drain,
        _apply_public_setup_request=apply,
    )

    # PostgreSQL LISTEN requires a selector loop on Windows. The default
    # Windows Proactor loop deliberately takes the polling fallback instead.
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(GameAssistBot._public_setup_request_loop(instance))

    assert calls == [f"LISTEN {PUBLIC_DISCORD_SETUP_CHANNEL}", "drain", 42]
    assert connect.await_args.kwargs["autocommit"] is True


def test_public_setup_loop_polls_without_postgres(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(bot_module.asyncio, "sleep", sleep)
    connect = AsyncMock()
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    instance = SimpleNamespace(
        settings=SimpleNamespace(database_path=":memory:"),
        is_closed=MagicMock(side_effect=[False, True]),
        wait_until_ready=AsyncMock(),
        _drain_public_setup_requests=AsyncMock(),
        _apply_public_setup_request=AsyncMock(),
    )

    asyncio.run(GameAssistBot._public_setup_request_loop(instance))

    instance._drain_public_setup_requests.assert_awaited_once()
    sleep.assert_awaited_once_with(5)
    connect.assert_not_awaited()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Proactor loop only")
def test_public_setup_loop_polls_postgres_on_windows_proactor(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(bot_module.asyncio, "sleep", sleep)
    connect = AsyncMock()
    monkeypatch.setattr(psycopg.AsyncConnection, "connect", connect)
    instance = SimpleNamespace(
        settings=SimpleNamespace(database_path="postgresql://setup-test"),
        is_closed=MagicMock(side_effect=[False, True]),
        wait_until_ready=AsyncMock(),
        _drain_public_setup_requests=AsyncMock(),
        _apply_public_setup_request=AsyncMock(),
    )

    with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop) as runner:
        runner.run(GameAssistBot._public_setup_request_loop(instance))

    instance._drain_public_setup_requests.assert_awaited_once()
    sleep.assert_awaited_once_with(5)
    connect.assert_not_awaited()


def test_newer_website_setup_remains_pending_when_an_older_request_finishes(tmp_path):
    async def scenario():
        database = str(tmp_path / "setup.sqlite3")
        website = await SQLiteCache.create(database)
        worker = await SQLiteCache.create(database)
        try:
            await website.request_public_discord_setup(42)
            assert await worker.pending_public_discord_setups() == [42]
            first = await worker.get("guild:42:discord-setup-request")

            guild = SimpleNamespace(id=42)
            requests_handled = []

            async def reconcile(server):
                requests_handled.append(server.id)
                if len(requests_handled) == 1:
                    await website.request_public_discord_setup(42)
                return True

            instance = SimpleNamespace(
                cache=worker,
                _public_setup_lock=asyncio.Lock(),
                _sync_guild_resources=reconcile,
            )
            await GameAssistBot._sync_public_guild_setup(instance, guild)
            assert await worker.get("guild:42:discord-setup-request") != first
            assert await worker.pending_public_discord_setups() == [42]

            await GameAssistBot._sync_public_guild_setup(instance, guild)
            await GameAssistBot._sync_public_guild_setup(instance, guild)
            assert requests_handled == [42, 42]
            assert await worker.pending_public_discord_setups() == []
        finally:
            await worker.close()
            await website.close()

    asyncio.run(scenario())


def test_automatic_setup_cannot_overwrite_newer_website_settings(tmp_path):
    async def scenario():
        cache = await SQLiteCache.create(str(tmp_path / "settings.sqlite3"))
        try:
            initial = {"trade_tools": {"enabled": True, "channel_id": None}}
            newer = {"trade_tools": {"enabled": False, "channel_id": None}}
            generated = {"trade_tools": {"enabled": True, "channel_id": 50}}
            await cache.save_guild_bot_settings(42, "Guild", initial, 7, "automatic")
            snapshot = await cache.guild_bot_settings(42)
            await cache.save_guild_bot_settings(42, "Guild", newer, 7, "automatic")
            await cache.save_generated_guild_channels(snapshot, generated)
            assert (await cache.guild_bot_settings(42))["modules"] == newer
        finally:
            await cache.close()

    asyncio.run(scenario())


def test_feedback_recovery_and_broadcasts_use_separate_intervals(monkeypatch):
    sleeps = []
    deliver = AsyncMock()
    recover = AsyncMock()

    async def sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(bot_module.asyncio, "sleep", sleep)
    monkeypatch.setattr(bot_module, "deliver_broadcasts", deliver)
    instance = SimpleNamespace(
        backfill_feedback_tickets=recover,
        is_closed=lambda: len(sleeps) == 1,
    )

    asyncio.run(GameAssistBot._feedback_sync_loop(instance))
    assert sleeps == [21600]
    recover.assert_awaited_once()
    deliver.assert_not_awaited()

    sleeps.clear()
    asyncio.run(GameAssistBot._broadcast_sync_loop(instance))
    assert sleeps == [60]
    recover.assert_awaited_once()
    deliver.assert_awaited_once_with(instance)


def test_archived_feedback_mirror_skips_history_and_attachment_upload():
    central = MagicMock(spec=discord.Thread)
    central.archived = True
    origin = SimpleNamespace(history=MagicMock())
    instance = SimpleNamespace(
        fetch_channel=AsyncMock(return_value=central),
        protected_attachment_file=AsyncMock(),
    )

    asyncio.run(GameAssistBot.sync_mirrored_feedback_attachments(instance, origin, 42))

    instance.fetch_channel.assert_awaited_once_with(42)
    origin.history.assert_not_called()
    central.fetch_message.assert_not_awaited()
    instance.protected_attachment_file.assert_not_awaited()


def test_unchanged_pinned_marketplace_guide_skips_discord_writes():
    sample_url = f"https://cdn.discordapp.com/attachments/42/99/{MARKETPLACE_SHEET_SAMPLE_FILENAME}"
    delivered = build_marketplace_store_guide_embed(12).to_dict()
    delivered["image"] = {
        "url": f"{sample_url}?signed=embed",
        "proxy_url": "https://media.discordapp.net/attachments/42/99/sample.png",
        "width": 100,
        "height": 50,
    }
    delivered["flags"] = 0
    guide = SimpleNamespace(
        id=99,
        author=SimpleNamespace(id=7),
        embeds=[discord.Embed.from_dict(delivered)],
        attachments=[SimpleNamespace(filename=MARKETPLACE_SHEET_SAMPLE_FILENAME, url=f"{sample_url}?signed=attachment")],
        edit=AsyncMock(),
    )

    async def history(**_kwargs):
        yield guide

    thread = SimpleNamespace(
        id=42,
        guild=SimpleNamespace(id=1),
        flags=SimpleNamespace(pinned=True),
        fetch_message=AsyncMock(return_value=guide),
        send=AsyncMock(),
        edit=AsyncMock(),
        history=history,
    )
    instance = SimpleNamespace(
        user=SimpleNamespace(id=7),
        cache=SimpleNamespace(get=AsyncMock(return_value=guide.id), set=AsyncMock()),
    )

    asyncio.run(GameAssistBot.sync_marketplace_store_guide_message(instance, thread, 12, "store-guide"))

    guide.edit.assert_not_awaited()
    thread.edit.assert_not_awaited()
    thread.send.assert_not_awaited()
