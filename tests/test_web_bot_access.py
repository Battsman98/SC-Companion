"""Website administration uses the same live guild policy as Discord."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from src import web
from src.cache import SQLiteCache


GUILD = 100000000000000001
ROLE = 100000000000000002
OTHER_ROLE = 100000000000000003
MANAGED = 100000000000000004
USER = SimpleNamespace(id=99, username="owner")


def role(role_id, name, managed=False):
    return {"id": role_id, "name": name, "managed": managed}


def mock_web(monkeypatch, cache, *, owner=True, manager=True, public_token="public-token"):
    guild = {"id": GUILD, "name": "Test", "icon_url": None,
             "is_owner": owner, "manage_server": manager}
    settings = SimpleNamespace(public_discord_token=public_token, discord_token="peep-token",
                               public_discord_client_id=None, discord_client_id=None)
    monkeypatch.setattr(web, "state", lambda: SimpleNamespace(cache=cache, settings=settings))
    authorized = AsyncMock(return_value=guild)
    monkeypatch.setattr(web, "_managed_guild", authorized)
    monkeypatch.setattr(web, "_discord_guild_roles", AsyncMock(return_value=[
        role(GUILD, "@everyone"), role(ROLE, "Staff"), role(OTHER_ROLE, "Officers"),
        role(MANAGED, "Bot integration", managed=True),
    ]))
    monkeypatch.setattr(web, "_discord_bot_guild",
                        AsyncMock(return_value={"id": str(GUILD), "owner_id": "99" if owner else "100", "name": "Test"}))
    return authorized


def test_new_server_can_select_roles_before_features(monkeypatch, tmp_path):
    async def check():
        cache = await SQLiteCache.create(str(tmp_path / "fresh.sqlite3"))
        try:
            auth = mock_web(monkeypatch, cache, owner=False)
            result = await web.guild_bot_configuration(GUILD, USER)
            assert not result["configuration_allowed"]
            assert result["admin_access"]["can_edit"]
            assert not result["admin_access"]["can_remove"]
            assert not result["admin_access"]["configured"]
            assert {item["id"] for item in result["admin_access"]["roles"]} == {str(ROLE), str(OTHER_ROLE)}
            assert "modules" not in result
            auth.assert_awaited_once_with(USER, GUILD, allow_unconfigured=True)
            await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                role_ids=[str(ROLE), str(OTHER_ROLE)], revision=None), USER)
            assert (await cache.guild_admin_access(GUILD))["role_ids"] == [ROLE, OTHER_ROLE]
        finally:
            await cache.close()
    asyncio.run(check())


def test_owner_updates_policy_and_rejects_stale_or_invalid_selection(monkeypatch, tmp_path):
    async def check():
        cache = await SQLiteCache.create(str(tmp_path / "policy.sqlite3"))
        try:
            mock_web(monkeypatch, cache)
            await cache.save_guild_admin_access(GUILD, [ROLE], ROLE, USER.id, None)
            revision = (await cache.guild_admin_access(GUILD))["revision"]
            for invalid in (GUILD, MANAGED, 999):
                with pytest.raises(HTTPException) as exc:
                    await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                        role_ids=[invalid], revision=revision), USER)
                assert exc.value.status_code == 422
            result = await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                role_ids=[OTHER_ROLE], revision=revision), USER)
            assert result["role_ids"] == [str(OTHER_ROLE)]
            policy = await cache.guild_admin_access(GUILD)
            assert policy["created_role_id"] == ROLE
            assert policy["role_ids"] == [OTHER_ROLE]
            with pytest.raises(HTTPException) as exc:
                await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                    role_ids=[ROLE], revision=revision), USER)
            assert exc.value.status_code == 409
            await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                role_ids=[], revision=policy["revision"]), USER)
            assert (await cache.guild_admin_access(GUILD))["role_ids"] == []
        finally:
            await cache.close()
    asyncio.run(check())


def test_delegated_admin_cannot_change_saved_access(monkeypatch, tmp_path):
    async def check():
        cache = await SQLiteCache.create(str(tmp_path / "delegation.sqlite3"))
        try:
            mock_web(monkeypatch, cache, owner=False)
            await cache.save_guild_admin_access(GUILD, [ROLE], None, 100, None)
            policy = await cache.guild_admin_access(GUILD)
            with pytest.raises(HTTPException) as exc:
                await web.save_guild_admin_access(GUILD, web.GuildAdminAccessRequest(
                    role_ids=[OTHER_ROLE], revision=policy["revision"]), USER)
            assert exc.value.status_code == 403
            assert await cache.guild_admin_access(GUILD) == policy
        finally:
            await cache.close()
    asyncio.run(check())


@pytest.mark.parametrize("owner,token,confirmation,status", [
    (False, "public-token", GUILD, 403),
    (True, "", GUILD, 503),
    (True, "peep-token", GUILD, 503),
    (True, "public-token", GUILD + 1, 422),
])
def test_removal_requires_live_owner_public_bot_and_confirmation(monkeypatch, owner, token, confirmation, status):
    async def check():
        cache = SimpleNamespace(acquire_guild_setup_lease=AsyncMock(), purge_guild_data=AsyncMock())
        mock_web(monkeypatch, cache, owner=owner, public_token=token)
        discord_api = AsyncMock()
        monkeypatch.setattr(web, "_discord_api", discord_api)
        with pytest.raises(HTTPException) as exc:
            await web.remove_guild_bot(GUILD, web.GuildBotRemovalRequest(confirm_guild_id=confirmation), USER)
        assert exc.value.status_code == status
        discord_api.assert_not_awaited()
        cache.purge_guild_data.assert_not_awaited()
    asyncio.run(check())


def test_removal_leaves_only_selected_server_and_purges_after_success(monkeypatch, tmp_path):
    async def check():
        cache = await SQLiteCache.create(str(tmp_path / "removal.sqlite3"))
        try:
            mock_web(monkeypatch, cache)
            await cache.record_guild_installation(GUILD, "Test", 3)
            await cache.record_guild_installation(GUILD + 1, "Other", 3)
            await cache.save_guild_admin_access(GUILD, [ROLE], None, USER.id, None)
            await cache.save_guild_admin_access(GUILD + 1, [OTHER_ROLE], None, USER.id, None)
            discord_api = AsyncMock(side_effect=HTTPException(status_code=502, detail="Discord error"))
            monkeypatch.setattr(web, "_discord_api", discord_api)
            payload = web.GuildBotRemovalRequest(confirm_guild_id=str(GUILD))
            with pytest.raises(HTTPException):
                await web.remove_guild_bot(GUILD, payload, USER)
            assert (await cache.guild_admin_access(GUILD))["role_ids"] == [ROLE]
            discord_api.reset_mock(side_effect=True)
            assert await web.remove_guild_bot(GUILD, payload, USER) == {"status": "removed"}
            discord_api.assert_awaited_once_with("DELETE", f"/users/@me/guilds/{GUILD}", bot_token="public-token")
            assert await cache.guild_admin_access(GUILD) is None
            assert (await cache.guild_admin_access(GUILD + 1))["role_ids"] == [OTHER_ROLE]
            assert (await cache.guild_installation_stats())["active_servers"] == 1
        finally:
            await cache.close()
    asyncio.run(check())
