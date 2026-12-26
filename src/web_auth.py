import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

import aiohttp
from fastapi import HTTPException, Request

from src.config import Settings


DISCORD_API_BASE_URL = "https://discord.com/api/v10"
TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
MANAGE_GUILD_PERMISSION = 0x20
ADMINISTRATOR_PERMISSION = 0x8
SESSION_COOKIE_NAME = "game_assist_session"
OAUTH_STATE_COOKIE_NAME = "game_assist_oauth_state"
OAUTH_PROVIDER_COOKIE_NAME = "game_assist_oauth_provider"
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
VISITOR_ROLE_NAME = "Visitor"
BOT_MANAGER_ROLE_NAME = "Bot Manager"


@dataclass(frozen=True)
class ManagedGuild:
    id: int
    name: str
    icon_url: str | None
    permissions: int
    owner: bool


@dataclass(frozen=True)
class WebUser:
    id: int
    username: str
    display_name: str
    avatar_url: str | None
    roles: tuple[int, ...]
    guild_permissions: int
    can_manage_changes: bool
    can_manage_admin: bool
    auth_provider: str = "peep"
    managed_guilds: tuple[ManagedGuild, ...] = ()
    guild_memberships: tuple[ManagedGuild, ...] = ()


def discord_auth_configured(settings: Settings) -> bool:
    return bool(
        settings.discord_client_id
        and settings.discord_client_secret
        and settings.discord_redirect_uri
        and settings.discord_guild_id
        and settings.discord_token
    )


def sc_companion_auth_configured(settings: Settings) -> bool:
    return bool(
        settings.public_discord_client_id
        and settings.public_discord_client_secret
        and settings.discord_redirect_uri
        and settings.discord_token
        and settings.discord_guild_id
    )


def oauth_state() -> str:
    return secrets.token_urlsafe(32)


def build_discord_authorize_url(settings: Settings, state: str, provider: str = "peep") -> str:
    public_login = provider == "sc_companion"
    params = {
        "client_id": settings.public_discord_client_id if public_login else settings.discord_client_id,
        "redirect_uri": settings.discord_redirect_uri,
        "response_type": "code",
        "scope": "identify guilds" if public_login else "identify guilds guilds.join",
        "state": state,
    }
    query = "&".join(f"{key}={_quote(value)}" for key, value in params.items())
    return f"https://discord.com/oauth2/authorize?{query}"


async def exchange_discord_code(settings: Settings, code: str, provider: str = "peep") -> dict[str, Any]:
    public_login = provider == "sc_companion"
    async with aiohttp.ClientSession() as session:
        async with session.post(
            f"{DISCORD_API_BASE_URL}/oauth2/token",
            data={
                "client_id": settings.public_discord_client_id if public_login else settings.discord_client_id,
                "client_secret": settings.public_discord_client_secret if public_login else settings.discord_client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": settings.discord_redirect_uri,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        ) as response:
            payload = await response.json()
            if response.status >= 400:
                raise HTTPException(status_code=401, detail="Discord login failed.")
            return payload


async def fetch_web_user(settings: Settings, access_token: str, provider: str = "peep") -> WebUser:
    async with aiohttp.ClientSession() as session:
        async with session.get(
            f"{DISCORD_API_BASE_URL}/users/@me",
            headers={"Authorization": f"Bearer {access_token}"},
        ) as response:
            user_payload = await response.json()
            if response.status >= 400:
                raise HTTPException(status_code=401, detail="Could not read Discord user.")

        async with session.get(
            f"{DISCORD_API_BASE_URL}/users/@me/guilds",
            headers={"Authorization": f"Bearer {access_token}"},
        ) as response:
            guild_payload = await response.json()
            if response.status >= 400 or not isinstance(guild_payload, list):
                raise HTTPException(status_code=401, detail="Could not read your Discord servers.")

        user_id = int(user_payload["id"])
        member_payload = await _fetch_or_join_guild_member(
            session, settings, user_id, access_token, allow_join=provider == "peep"
        )
        role_ids = tuple(int(role_id) for role_id in member_payload.get("roles", []))
        permissions = await _resolve_member_permissions(session, settings, role_ids)
        is_bot_manager = await _member_has_named_role(
            session, settings, role_ids, BOT_MANAGER_ROLE_NAME
        )

    username = str(user_payload.get("username") or "")
    global_name = user_payload.get("global_name")
    discriminator = user_payload.get("discriminator")
    display_name = str(global_name or username)
    if discriminator and discriminator != "0":
        username = f"{username}#{discriminator}"

    return WebUser(
        id=user_id,
        username=username,
        display_name=display_name,
        avatar_url=_avatar_url(user_payload),
        roles=role_ids,
        guild_permissions=permissions,
        can_manage_changes=is_bot_manager or can_manage_change_commands(settings, role_ids, permissions),
        can_manage_admin=is_bot_manager or can_manage_admin_commands(settings, user_id, role_ids, permissions),
        auth_provider=provider,
        managed_guilds=tuple(
            ManagedGuild(int(guild["id"]), str(guild.get("name") or "Discord Server"), _guild_icon_url(guild),
                         int(guild.get("permissions", "0")), bool(guild.get("owner")))
            for guild in guild_payload
            if bool(guild.get("owner")) or has_manage_guild(int(guild.get("permissions", "0")))
        ),
        guild_memberships=tuple(
            ManagedGuild(int(guild["id"]), str(guild.get("name") or "Discord Server"), _guild_icon_url(guild),
                         int(guild.get("permissions", "0")), bool(guild.get("owner")))
            for guild in guild_payload
        ),
    )


async def _fetch_or_join_guild_member(
    session: aiohttp.ClientSession,
    settings: Settings,
    user_id: int,
    access_token: str,
    allow_join: bool = True,
) -> dict[str, Any]:
    async with session.get(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/members/{user_id}",
        headers={"Authorization": f"Bot {settings.discord_token}"},
    ) as response:
        payload = await response.json()
        if response.status == 404:
            if not allow_join:
                return {"roles": []}
            return await _join_guild_as_visitor(session, settings, user_id, access_token)
        if response.status >= 400:
            raise HTTPException(status_code=403, detail="Could not verify Discord server membership.")
        return payload


async def _join_guild_as_visitor(
    session: aiohttp.ClientSession,
    settings: Settings,
    user_id: int,
    access_token: str,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bot {settings.discord_token}"}
    async with session.get(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/roles",
        headers=headers,
    ) as response:
        roles = await response.json()
        if response.status >= 400:
            raise HTTPException(status_code=503, detail="Could not prepare Visitor access.")
    visitor_role = next(
        (role for role in roles if str(role.get("name") or "").strip().casefold() == VISITOR_ROLE_NAME.casefold()),
        None,
    )
    if visitor_role is None:
        raise HTTPException(status_code=503, detail="Visitor access is still being prepared. Try again shortly.")

    async with session.put(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/members/{user_id}",
        headers=headers,
        json={"access_token": access_token, "roles": [str(visitor_role["id"])]},
    ) as response:
        if response.status not in {201, 204}:
            raise HTTPException(status_code=403, detail="Discord could not add you as a Visitor.")

    async with session.get(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/members/{user_id}",
        headers=headers,
    ) as response:
        member = await response.json()
        if response.status >= 400:
            raise HTTPException(status_code=403, detail="Discord could not confirm Visitor access.")
        return member


def human_verification_configured(settings: Settings) -> bool:
    return bool(settings.turnstile_site_key and settings.turnstile_secret_key)


async def verify_human(
    settings: Settings,
    response_token: str,
    remote_ip: str | None = None,
) -> bool:
    """Verify a single-use Cloudflare Turnstile response on the server."""
    if not human_verification_configured(settings) or not response_token:
        return False
    payload = {
        "secret": settings.turnstile_secret_key,
        "response": response_token,
        "idempotency_key": secrets.token_hex(16),
    }
    if remote_ip:
        payload["remoteip"] = remote_ip
    timeout = aiohttp.ClientTimeout(total=settings.http_timeout_seconds)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(TURNSTILE_VERIFY_URL, data=payload) as response:
                result = await response.json()
                return response.status < 400 and result.get("success") is True
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return False


async def _resolve_member_permissions(
    session: aiohttp.ClientSession,
    settings: Settings,
    role_ids: tuple[int, ...],
) -> int:
    role_set = {int(settings.discord_guild_id or 0), *role_ids}
    async with session.get(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/roles",
        headers={"Authorization": f"Bot {settings.discord_token}"},
    ) as response:
        roles = await response.json()
        if response.status >= 400:
            raise HTTPException(status_code=403, detail="Could not read Discord role permissions.")

    permissions = 0
    for role in roles:
        role_id = int(role.get("id", 0))
        if role_id in role_set:
            permissions |= int(role.get("permissions", "0"))
    return permissions


async def _member_has_named_role(
    session: aiohttp.ClientSession,
    settings: Settings,
    role_ids: tuple[int, ...],
    role_name: str,
) -> bool:
    if not role_ids:
        return False
    async with session.get(
        f"{DISCORD_API_BASE_URL}/guilds/{settings.discord_guild_id}/roles",
        headers={"Authorization": f"Bot {settings.discord_token}"},
    ) as response:
        roles = await response.json()
        if response.status >= 400:
            raise HTTPException(status_code=403, detail="Could not read Discord role access.")
    member_role_ids = set(role_ids)
    return any(
        int(role.get("id", 0)) in member_role_ids
        and str(role.get("name") or "").casefold() == role_name.casefold()
        for role in roles
    )


def can_manage_change_commands(settings: Settings, role_ids: tuple[int, ...], permissions: int) -> bool:
    if settings.exec_admin_role_ids:
        return bool(set(role_ids).intersection(settings.exec_admin_role_ids))
    return has_manage_guild(permissions)


def can_manage_admin_commands(
    settings: Settings,
    user_id: int,
    role_ids: tuple[int, ...],
    permissions: int,
) -> bool:
    if user_id in settings.bot_admin_user_ids:
        return True
    if settings.bot_admin_role_ids:
        return bool(set(role_ids).intersection(settings.bot_admin_role_ids))
    return has_manage_guild(permissions)


def has_manage_guild(permissions: int) -> bool:
    return bool(permissions & ADMINISTRATOR_PERMISSION or permissions & MANAGE_GUILD_PERMISSION)


def encode_session(user: WebUser, secret: str) -> str:
    payload = {
        "user": {
            "id": user.id,
            "username": user.username,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "roles": list(user.roles),
            "guild_permissions": user.guild_permissions,
            "can_manage_changes": user.can_manage_changes,
            "can_manage_admin": user.can_manage_admin,
            "auth_provider": user.auth_provider,
        },
        "expires_at": int(time.time()) + SESSION_TTL_SECONDS,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_text = _b64encode(payload_bytes)
    signature = _sign(payload_text, secret)
    return f"{payload_text}.{signature}"


def decode_session(value: str | None, secret: str) -> WebUser | None:
    if not value or not secret or "." not in value:
        return None
    payload_text, signature = value.rsplit(".", 1)
    if not hmac.compare_digest(_sign(payload_text, secret), signature):
        return None
    try:
        payload = json.loads(_b64decode(payload_text))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(payload.get("expires_at", 0)) <= int(time.time()):
        return None
    user = payload.get("user")
    if not isinstance(user, dict):
        return None
    return WebUser(
        id=int(user["id"]),
        username=str(user.get("username") or ""),
        display_name=str(user.get("display_name") or ""),
        avatar_url=user.get("avatar_url"),
        roles=tuple(int(role_id) for role_id in user.get("roles", [])),
        guild_permissions=int(user.get("guild_permissions", 0)),
        can_manage_changes=bool(user.get("can_manage_changes")),
        can_manage_admin=bool(user.get("can_manage_admin")),
        auth_provider=str(user.get("auth_provider") or "peep"),
    )


def current_user_from_request(request: Request, settings: Settings) -> WebUser | None:
    secret = session_secret(settings)
    return decode_session(request.cookies.get(SESSION_COOKIE_NAME), secret)


def session_secret(settings: Settings) -> str:
    return settings.web_session_secret or settings.web_admin_token or settings.discord_client_secret


def _avatar_url(user_payload: dict[str, Any]) -> str | None:
    avatar = user_payload.get("avatar")
    if not avatar:
        return None
    extension = "gif" if str(avatar).startswith("a_") else "png"
    return f"https://cdn.discordapp.com/avatars/{user_payload['id']}/{avatar}.{extension}?size=128"


def _guild_icon_url(guild_payload: dict[str, Any]) -> str | None:
    icon = guild_payload.get("icon")
    if not icon:
        return None
    extension = "gif" if str(icon).startswith("a_") else "png"
    return f"https://cdn.discordapp.com/icons/{guild_payload['id']}/{icon}.{extension}?size=128"


def _sign(payload_text: str, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), payload_text.encode("utf-8"), hashlib.sha256).digest()
    return _b64encode(digest)


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _quote(value: object) -> str:
    from urllib.parse import quote

    return quote(str(value), safe="")
