import logging
import asyncio
import io
import json
import os
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from textwrap import wrap
from urllib.parse import urlencode, urlsplit

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from src.cache import PUBLIC_DISCORD_SETUP_CHANNEL, SQLiteCache
from src.config import Settings
from src.malware import MalwareProtection, MalwareRejected, MalwareUnavailable
from src.broadcasts import broadcast_group, permitted as broadcast_permitted, deliver_broadcasts, development_group, subscription_permitted, destination_available
from src.announcements import ensure_development_panel, setup_development_announcements, announcement_group, permitted as announcement_permitted, denial_reason as announcement_denial_reason
from src.shared import (
    _same_community_mining_location, remove_community_mining_location,
    add_community_mining_location, apply_community_mining_locations,
    find_mining_location, remove_mining_location,
)
from src.guild_config import BOT_MODULES, module_for_command, normalize_module_settings
from src.security import SlidingWindowLimiter, install_secret_redaction
from src.reputation import (
    REPUTATION_LADDERS,
    canonical_reputation_giver,
    canonical_reputation_level,
    reputation_colors,
)
from src.sources.base import (
    BlueprintIngredient,
    BlueprintMission,
    BlueprintQualityEffect,
    BlueprintResult,
    CommodityMarket,
    CommodityResult,
    ItemLocatorResult,
    ItemPurchaseLocation,
    LootItemResult,
    MiningLocationResult,
    MiningSystemLocations,
    MissionResult,
    WikeloMissionResult,
    ShipResult,
    TradeRouteLeg,
    TradeRouteResult,
    TradeItemResult,
)
from src.sources.registry import SourceRegistry, build_default_registry
from src.timers import (
    ExecHangarStatus,
    calculate_countdown_end_unix,
    calculate_cycle_start_from_phase,
    calculate_exec_hangar_status,
    fetch_exec_cycle_start_unix,
)
from src.trade_stores import MAX_STORE_SHEET_BYTES, MAX_STORE_WORKBOOK_BYTES, ParsedStoreInventory, StoreInventoryItem, google_sheet_csv_url, parse_store_inventory_csv, parse_store_inventory_xlsx


EXEC_OVERRIDE_CACHE_KEY = "exec:cycle-start-override"
CZ_TIMERS_CACHE_KEY = "cz:dashboard:timers"


def exec_override_cache_key(guild_id: int | None) -> str:
    return f"{EXEC_OVERRIDE_CACHE_KEY}:guild:{guild_id}" if guild_id else EXEC_OVERRIDE_CACHE_KEY


def cz_timers_cache_key(guild_id: int | None) -> str:
    return f"{CZ_TIMERS_CACHE_KEY}:guild:{guild_id}" if guild_id else CZ_TIMERS_CACHE_KEY


def timer_scope(bot: "GameAssistBot", guild_id: int | None) -> int | None:
    return None if guild_id == bot.settings.discord_guild_id else guild_id
BLUEPRINT_PAGE_SIZE = 25
BLUEPRINT_MISSION_LINES_PER_PAGE = 25
MINING_LOCATION_LINES_PER_PAGE = 25
MINING_LOCATION_PAGE_CHARACTERS = 1000
MINING_LOCATION_PREVIEW_COUNT = 3
MINING_COMMUNITY_LOCATIONS_CACHE_KEY = "mining:community-locations:v1"
CZ_TIMER_DEFINITIONS = {
    "blue_keycard": ("Blue Keycards", 15 * 60),
    "compboard": ("Compboards / Tablets", 30 * 60),
    "red_keycard": ("Red Keycards", 30 * 60),
    "timer_door": ("Timer Doors", 20 * 60),
}
INVENTORY_CHANNEL_ID = 1533075934603772004
LOOT_CHANNEL_ID = 1533075933441822830
FEEDBACK_TEMPLATE_CACHE_PREFIX = "discord:feedback-template-thread"
VISITOR_ROLE_NAME = "Visitor"
BOT_MANAGER_ROLE_NAME = "Bot Manager"
DEFAULT_AWARD_ROLE_COLOR = 0xD5A94E
AWARD_ROLE_COLOR_OPTIONS = (
    ("Gold", 0xD5A94E, "🟡"),
    ("Red", 0xE74C3C, "🔴"),
    ("Orange", 0xE67E22, "🟠"),
    ("Yellow", 0xF1C40F, "🟡"),
    ("Green", 0x2ECC71, "🟢"),
    ("Teal", 0x1ABC9C, "🟢"),
    ("Blue", 0x3498DB, "🔵"),
    ("Navy", 0x1F4E79, "🔵"),
    ("Purple", 0x9B59B6, "🟣"),
    ("Pink", 0xE91E63, "🩷"),
    ("Silver", 0x95A5A6, "⚪"),
    ("White", 0xFFFFFF, "⚪"),
)
SC_COMPANION_CATEGORY_NAME = "🚀 SC COMPANION"
SC_COMPANION_CATEGORY_ALIASES = {SC_COMPANION_CATEGORY_NAME.casefold(), "sc companion"}
VISITOR_CATEGORY_NAME = "SC Companion Hub"
LEGACY_VISITOR_CATEGORY_NAMES = {"Visitor Bot Hub", "Discord Bot Hub"}
REMOVED_VISITOR_ARCHIVE_CATEGORY_NAME = "Bot Hub Archive"
VISITOR_ARCHIVE_CHANNEL_NAMES = {
    "bot-commands",
    "industry-operations",
    "blueprints-and-missions",
    "executive-hangar-status",
    "contested-zone-timers",
}
VISITOR_REMOVED_CHANNEL_NAMES = {"bot-start-here", "bot-status"}
AUDIT_LOG_CATEGORY_ID = 1516295744603164732
AUDIT_LOG_CATEGORY_NAME = "audit log"
LOOT_REVIEW_CHANNEL_NAME = "loot-report-reviews"
WEBSITE_CHANGELOG_CHANNEL_NAME = "website-changelog"
DISCORD_CHANGELOG_CHANNEL_NAME = "discord-changelog"
CHANGELOG_GITHUB_REPOSITORY = "Battsman98/SC-discord-Bot-Website"
WEBSITE_HEALTH_URL = os.getenv(
    "WEBSITE_HEALTH_URL",
    "https://star-citizen-game-assist.onrender.com/api/health",
).strip()
VISITOR_CHANNEL_SPECS = {
    "member-applications": "text",
    "ship-search": "text",
    "trade-tools": "text",
    "mining-tools": "text",
    "blueprints": "text",
    "missions-wikelo": "text",
    "item-locator": "text",
    "inventory-search": "text",
    "timers": "text",
    "general-chat": "text",
    "visitor-lounge": "voice",
}
VISITOR_CHANNEL_TOPICS = {
    "member-applications": "Apply to become a full community member.",
    "bot-commands": "Permanent command directory for the Star Citizen Companion bot.",
    "ship-search": "Search Star Citizen ships and vehicles with /ship.",
    "trade-tools": "Commodity prices and trade-route planning commands.",
    "mining-tools": "Mining locations, community reports, crew splits, refinery orders, and operation briefs.",
    "blueprints": "Blueprint search, ownership, ingredients, and quality calculations.",
    "missions-wikelo": "Mission search, blueprint rewards, and Wikelo contracts.",
    "item-locator": "Find in-game items and current purchase locations.",
    "inventory-search": "Search your linked Star Citizen inventory.",
    "timers": "Executive Hangar status and persistent Contested Zone timers.",
    "general-chat": "General conversation for Discord Bot Hub visitors.",
}
FEEDBACK_FORUM_TOPIC = "Submit website feedback, bug reports, screenshots, and reproducible examples."
FEEDBACK_FORUM_TAGS = (
    ("completed", True),
    ("in-progress", True),
    ("bug", False),
    ("request", False),
)
FEEDBACK_FORUM_DEFAULT_REACTION = "👍"
TRADING_FORUM_TOPIC = "Trade in-game items. Select WTS, WTB, or WTT; use the item name as the title and include your price in aUEC."
TRADING_FORUM_TAGS = ("WTS", "WTB", "WTT")
TRADING_GUIDE_TAG = "GUIDE"
TRADING_STORE_TAG = "STORE"
TRADE_STORE_SYNC_INTERVAL_SECONDS = 24 * 60 * 60
PUBLIC_DISCORD_REPAIR_INTERVAL_SECONDS = 6 * 60 * 60
MARKETPLACE_SHEET_SAMPLE_FILENAME = "marketplace-google-sheet-sample.png"
MARKETPLACE_SHEET_SAMPLE_PATH = Path(__file__).with_name("assets") / MARKETPLACE_SHEET_SAMPLE_FILENAME
HUB_PROTECTED_ROLE_NAMES = {VISITOR_ROLE_NAME, BOT_MANAGER_ROLE_NAME}
HUB_RECOVERY_COOLDOWN_SECONDS = 10
HUB_PERMANENT_MESSAGE_PREFIXES = (
    "discord:visitor-welcome",
    "discord:membership-application-panel",
    "discord:visitor-example",
    "discord:commands-reference-message",
    "discord:exec-status-message",
    "discord:cz-timers-message",
)
MEMBER_ROLE_ID = 1409117152795168799
MEMBER_ROLE_NAME = "Members"
ANNIVERSARY_ROLE_NAME = "1 Year Member"
ANNIVERSARY_CHANNEL_NAME = "welcome"
ANNIVERSARY_AGE = timedelta(days=365)
ANNIVERSARY_CHECK_INTERVAL_SECONDS = 24 * 60 * 60
APPLICATION_REVIEW_CHANNEL_NAME = "membership-application-reviews"
APPLICATION_PENDING_CACHE_PREFIX = "discord:membership-application-pending"
VISITOR_COMMAND_CHANNELS = {
    "ship": "ship-search",
    "commodity": "trade-tools",
    "trade listing": "trade-tools",
    "trade store": "trade-tools",
    "trade store-refresh": "trade-tools",
    "trade routing": "trade-tools",
    "mining": "mining-tools",
    "miningadd": "mining-tools",
    "miningsubtract": "mining-tools",
    "industry split": "mining-tools",
    "industry refinery": "mining-tools",
    "industry brief": "mining-tools",
    "blueprint": "blueprints",
    "myblueprints": "blueprints",
    "mission": "missions-wikelo",
    "wikelo": "missions-wikelo",
    "item locator": "item-locator",
    "item search": "item-locator",
    "inventory search": "inventory-search",
    "exec": "timers",
    "execset": "timers",
    "execclear": "timers",
    "cztimer": "timers",
}


def _hub_role_permissions(role_name: str) -> discord.Permissions:
    permissions = discord.Permissions.none()
    common = (
        "view_channel", "send_messages", "send_messages_in_threads", "read_message_history",
        "embed_links", "attach_files", "add_reactions", "use_application_commands",
    )
    visitor_extra = ("create_public_threads", "connect", "speak", "stream")
    for name in common + (visitor_extra if role_name == VISITOR_ROLE_NAME else ()):
        setattr(permissions, name, True)
    return permissions


def _hub_category_overwrites(
    guild: discord.Guild,
    visitor_role: discord.Role,
    bot_member: discord.Member,
) -> dict[discord.Role | discord.Member, discord.PermissionOverwrite]:
    public_access = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, send_messages_in_threads=True,
        create_public_threads=True, read_message_history=True, embed_links=True,
        attach_files=True, add_reactions=True, use_application_commands=True,
        connect=True, speak=True, stream=True,
    )
    return {
        guild.default_role: public_access,
        visitor_role: public_access,
        bot_member: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, send_messages_in_threads=True,
            create_public_threads=True, manage_threads=True, manage_channels=True,
            read_message_history=True, embed_links=True, attach_files=True,
        ),
    }


def _deployment_targets_for_files(files: list[str]) -> set[str]:
    normalized = {name.replace("\\", "/").lower() for name in files}
    website = any(
        name.startswith("web/") or name in {"src/web.py", "src/web_auth.py"}
        for name in normalized
    )
    discord_bot = "src/bot.py" in normalized or "src/timers.py" in normalized
    targets: set[str] = set()
    if website:
        targets.add(WEBSITE_CHANGELOG_CHANNEL_NAME)
    if discord_bot:
        targets.add(DISCORD_CHANGELOG_CHANNEL_NAME)
    return targets or {WEBSITE_CHANGELOG_CHANNEL_NAME, DISCORD_CHANGELOG_CHANNEL_NAME}


def _message_records_deployment(message: object, revision: str) -> bool:
    marker = revision[:12]
    return any(
        marker in (embed.description or "") and (embed.title or "").endswith(" deployed")
        for embed in getattr(message, "embeds", [])
    )


def build_feedback_template_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Example: Guide button does not display the selected information",
        description="Use this structure so maintainers can understand and reproduce your report quickly.",
        color=discord.Color.from_rgb(54, 188, 232),
    )
    embed.add_field(name="Report type", value="Issue / Bug", inline=True)
    embed.add_field(name="Website area", value="Overview → Website Guide", inline=True)
    embed.add_field(
        name="Issue / Feedback",
        value="Selecting the Trade guide button leaves the Getting Started information visible.",
        inline=False,
    )
    embed.add_field(
        name="Expected action or result",
        value="The Getting Started information should hide and the Trade guide should appear below the buttons.",
        inline=False,
    )
    embed.add_field(
        name="Steps to reproduce",
        value="1. Open the Overview page.\n2. Scroll to Website Guide.\n3. Select Trade.\n4. Observe the information below.",
        inline=False,
    )
    embed.add_field(
        name="Improvement recommendations",
        value="Highlight the selected button and automatically show only its matching guide section.",
        inline=False,
    )
    embed.add_field(
        name="Helpful attachments",
        value="Add screenshots or a short video showing the problem. Never include passwords, tokens, or private account information.",
        inline=False,
    )
    embed.set_footer(text="This is an example. Create a new forum post for your own report.")
    return embed


def build_trading_item_embed(
    item: TradeItemResult,
    listing_type: str,
    seller_terms: str | None = None,
) -> discord.Embed:
    colors = {
        "WTS": discord.Color.from_rgb(46, 204, 113),
        "WTB": discord.Color.from_rgb(52, 152, 219),
        "WTT": discord.Color.from_rgb(241, 196, 15),
    }
    descriptions = {
        "WTS": "Want to sell",
        "WTB": "Want to buy",
        "WTT": "Want to trade",
    }
    description = " ".join((item.description or "No catalog description is currently available.").split())
    if len(description) > 500:
        description = f"{description[:497].rstrip()}..."
    embed = discord.Embed(
        title=item.name,
        url=item.wiki_url,
        description=description,
        color=colors.get(listing_type, discord.Color.blurple()),
    )
    embed.add_field(name="Listing", value=f"**{listing_type}** — {descriptions.get(listing_type, 'Trade listing')}", inline=True)
    if item.manufacturer:
        embed.add_field(name="Manufacturer", value=item.manufacturer, inline=True)
    if item.category:
        embed.add_field(name="Category", value=item.category, inline=True)
    if item.size:
        embed.add_field(name="Size", value=item.size, inline=True)
    embed.add_field(
        name="Seller's terms",
        value=(seller_terms or "See the original post above for the user's aUEC price and trade details.")[:1024],
        inline=False,
    )
    embed.add_field(
        name="Item links",
        value=f"[Star Citizen Wiki]({item.wiki_url}) • [View on UEX]({item.uex_url})",
        inline=False,
    )
    if item.image_url:
        embed.set_image(url=item.image_url)
    embed.set_footer(text="Item details: Star Citizen Wiki • Player listing: verify terms before trading")
    return embed


def _trade_seller_terms(content: str) -> str | None:
    fields = []
    for label in ("Price", "Quantity", "Details"):
        match = re.search(
            rf"\*\*{label}:\*\*\s*(.+?)(?=\n\*\*[A-Za-z][^\n]*?:\*\*|\n\n|$)",
            content or "",
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match:
            value = " ".join(match.group(1).strip().split())
            if value:
                fields.append(f"**{'Notes' if label == 'Details' else label}:** {value}")
    return "\n".join(fields) or None


def build_marketplace_guide_embed(command_channel_id: int | None = None, forum_id: int | None = None) -> discord.Embed:
    command_location = f"<#{command_channel_id}>" if command_channel_id else "your server's Trade Tools channel"
    forum_location = f"<#{forum_id}>" if forum_id else "this marketplace forum"
    embed = discord.Embed(
        title="How to Use the Trading Forum",
        description=("The easiest way to create a listing is the `/trade listing` command. It provides item-name "
                     "suggestions and creates a correctly formatted post for you."),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Where to run the command",
        value=(f"Go to {command_location} and type `/trade listing`. The finished listing will be created "
               f"automatically here in {forum_location}."),
        inline=False,
    )
    embed.add_field(
        name="Create a listing",
        value=("1. Type `/trade listing` in Discord and select the command.\n"
               "2. Choose **WTS** (want to sell), **WTB** (want to buy), or **WTT** (want to trade).\n"
               "3. Begin typing the in-game item name and select the exact suggestion.\n"
               "4. Enter the price per item in aUEC.\n"
               "5. Enter the quantity. The default is 1.\n"
               "6. Add optional notes such as condition, availability, meetup location, or desired trade.\n"
               "7. Submit. The bot creates the post and adds the item image and description."),
        inline=False,
    )
    embed.add_field(
        name="Example",
        value="`/trade listing listing_type:WTS item:Overlord Core Polarity price:100000 quantity:1 notes:Meet at Seraphim Station`",
        inline=False,
    )
    embed.add_field(
        name="Posting manually",
        value=("You may also create a forum post yourself. Select exactly one **WTS**, **WTB**, or **WTT** tag, "
               "use the item's exact in-game name as the title, and include the price in aUEC. The command is "
               "recommended because its name suggestions prevent catalog-match errors."),
        inline=False,
    )
    embed.add_field(
        name="Trading safety",
        value=("• Confirm the item, quantity, price, and meetup location before exchanging anything.\n"
               "• Never share passwords, authentication codes, API keys, or account credentials.\n"
               "• Keep negotiations in the listing thread when practical.\n"
               "• This forum is for in-game items and aUEC; follow server rules and Star Citizen's terms."),
        inline=False,
    )
    embed.set_footer(text="Need help? Ask a moderator or Bot Manager in the server.")
    return embed


def build_marketplace_store_guide_embed(command_channel_id: int | None = None) -> discord.Embed:
    command_location = f"<#{command_channel_id}>" if command_channel_id else "your server's Trade Tools channel"
    embed = discord.Embed(
        title="Listing a player store",
        description=(f"Run `/trade store` in {command_location}. Add the store name, description, and exactly one "
                     "inventory source."),
        color=discord.Color.from_rgb(155, 89, 182),
    )
    embed.add_field(
        name="Google Sheet — required setup",
        value=("1. Put column names in the **first row** of the inventory tab.\n"
               "2. Add at least one item under **Item Name**.\n"
               "3. In Google Sheets, select **Share → General access → Anyone with the link → Viewer**.\n"
               "4. Copy the link while the inventory tab is open and add it to `sheet_url`."),
        inline=False,
    )
    embed.add_field(
        name="Google Sheet — columns",
        value=("**Required:** `Item Name`\n"
               "**Optional:** `Price`, `Quantity`, `Quality`, `Notes`, `Location`, `Category`\n"
               "Use one item per row. Blank rows are ignored. The sheet can contain up to 500 item rows and must "
               "be under 2 MB."),
        inline=False,
    )
    embed.add_field(
        name="Google Sheet — example",
        value=("`Item Name | Price | Quantity | Quality | Notes | Location | Category`\n"
               "`FS-9 LMG | 500000 | 2 | 100% | Includes ammo | Area18 | Weapons`\n\n"
               "Only **Item Name** is required; leave any optional cells blank. The live sheet is checked once per "
               "day, or use `/trade store-refresh` to update it immediately."),
        inline=False,
    )
    embed.add_field(
        name="Inventory Scanner Excel download",
        value=("• On the website Inventory Scanner, export the inventory as an `.xlsx` file.\n"
               "• Enable **Prepare this Excel file for selling items** so the file includes UEX selling costs.\n"
               "• Attach that file in `inventory_file`.\n"
               "• The store imports item name, quantity, quality, notes, category, location, and costs.\n"
               "• Pricing uses My price when present, then Average UEX Player Seller Price, then Average UEX Terminal Sell Price.\n"
               "• An uploaded workbook is a snapshot. Upload a new workbook when inventory changes."),
        inline=False,
    )
    embed.add_field(
        name="Optional details",
        value=("Add a default meetup location and availability. The bot creates the **STORE**-tagged forum post "
               "and attaches the uploaded workbook when one is used."),
        inline=False,
    )
    embed.set_image(url=f"attachment://{MARKETPLACE_SHEET_SAMPLE_FILENAME}")
    return embed


def _is_marketplace_store_guide_message(message: object, bot_user_id: int | None) -> bool:
    """Recognize only bot-owned store guide messages so recovery cannot remove user posts."""
    if bot_user_id is None or getattr(getattr(message, "author", None), "id", None) != bot_user_id:
        return False
    return any(
        getattr(embed, "title", None) == "Listing a player store"
        for embed in getattr(message, "embeds", [])
    )


def build_trade_store_content(store: dict) -> str:
    uploaded = store.get("source_type") == "inventory_workbook"
    inventory_label = "Download the uploaded inventory workbook" if uploaded else "Open the live Google Sheet"
    lines = [
        f"# {str(store['store_name'])[:100]}",
        "",
        str(store["description"])[:1500],
        "",
        f"**Store owner:** <@{int(store['owner_id'])}>",
    ]
    if store.get("location"):
        lines.append(f"**Default meetup:** {str(store['location'])[:300]}")
    if store.get("availability"):
        lines.append(f"**Availability:** {str(store['availability'])[:300]}")
    lines.extend(("", f"[{inventory_label}]({store['sheet_url']})"))
    return "\n".join(lines)


def build_trade_store_embed(
    store: dict,
    items: list[StoreInventoryItem],
    synced_at: int,
) -> discord.Embed:
    uploaded = store.get("source_type") == "inventory_workbook"
    inventory_label = "Download inventory workbook" if uploaded else "Open live inventory"
    embed = discord.Embed(
        title=str(store["store_name"])[:256],
        url=str(store["sheet_url"]),
        description=(
            f"{str(store['description'])[:1200]}\n\n"
            f"**{len(items):,} item{'s' if len(items) != 1 else ''} available** · "
            f"[{inventory_label}]({store['sheet_url']})"
        ),
        color=discord.Color.from_rgb(155, 89, 182),
    )
    for start in range(0, min(len(items), 15), 5):
        lines = []
        for item in items[start : start + 5]:
            details = []
            if item.price:
                price = item.price if "auec" in item.price.casefold() else f"{item.price} aUEC"
                details.append(price)
            if item.quantity:
                details.append(f"Qty {item.quantity}")
            if item.quality:
                details.append(f"Quality {item.quality}")
            if item.location:
                details.append(item.location)
            line = f"• **{item.name}**"
            if details:
                line += f" — {' · '.join(details)}"
            if item.notes:
                line += f"\n  {item.notes[:180]}"
            lines.append(line)
        embed.add_field(
            name="Inventory preview" if start == 0 else "More inventory",
            value="\n".join(lines)[:1024],
            inline=False,
        )
    if len(items) > 15:
        source_name = "uploaded workbook" if uploaded else "Google Sheet"
        embed.add_field(
            name="Complete inventory",
            value=f"{len(items) - 15:,} more item(s) are available in the [{source_name}]({store['sheet_url']}).",
            inline=False,
        )
    if store.get("location"):
        embed.add_field(name="Default meetup", value=str(store["location"])[:1024], inline=True)
    if store.get("availability"):
        embed.add_field(name="Availability", value=str(store["availability"])[:1024], inline=True)
    source_name = "Uploaded Inventory Scanner workbook" if uploaded else "Google Sheets inventory"
    embed.set_footer(text=f"{source_name} · Inventory timestamp {synced_at}")
    return embed


class GameAssistCommandTree(app_commands.CommandTree):
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        bot = self.client
        if not isinstance(bot, GameAssistBot):
            return True

        if interaction.type == discord.InteractionType.autocomplete:
            return True

        if interaction.guild_id is None:
            await interaction.response.send_message("Use this command inside a Discord server.", ephemeral=True)
            return False

        allowed, retry_after = bot.command_limiter.allow(str(interaction.user.id))
        if not allowed:
            await interaction.response.send_message(
                f"You're using commands too quickly. Try again in {retry_after}s.", ephemeral=True
            )
            return False

        command_name = _interaction_command_name(interaction)
        if command_name.startswith("development "):
            if subscription_permitted(interaction):
                return True
            await interaction.response.send_message("Development subscriptions require a server manager and an eligible server (testing Discord during the pilot).", ephemeral=True)
            return False
        if command_name.startswith("broadcast "):
            if broadcast_permitted(interaction):
                return True
            await interaction.response.send_message("Broadcasts are restricted to Peep's home-server owner and configured bot admins.", ephemeral=True)
            return False
        if command_name.startswith("announcement "):
            if announcement_permitted(interaction):
                return True
            await interaction.response.send_message(announcement_denial_reason(interaction), ephemeral=True)
            return False
        configured = await bot.cache.guild_bot_settings(interaction.guild_id)
        is_primary_guild = interaction.guild_id == bot.settings.discord_guild_id
        if configured is None and not is_primary_guild and not command_name.startswith("admin "):
            await interaction.response.send_message(
                "This server has not configured SC Companion yet. A server manager can finish setup at sccompanion.org.",
                ephemeral=True,
            )
            return False

        allowed_channel_ids: set[int] = set()
        module_key = module_for_command(command_name)
        award_progress_utility = (
            bot.settings.runtime_profile == "public"
            and (command_name in {"activity", "rep", "rep-submit"} or command_name.startswith("award "))
        )
        shared_utility = command_name == "status" or command_name.startswith("admin ") or award_progress_utility
        if configured is not None and not is_primary_guild and module_key is None and not shared_utility:
            await interaction.response.send_message(
                f"`/{command_name}` is not available in the shared bot yet.",
                ephemeral=True,
            )
            return False
        if configured is not None and module_key:
            modules = normalize_module_settings(configured.get("modules"))
            module = modules[module_key]
            if not module["enabled"]:
                await interaction.response.send_message(
                    f"`/{command_name}` is disabled for this server. A server manager can enable it at sccompanion.org.",
                    ephemeral=True,
                )
                return False
            channel_id = module["channel_id"]
            if not channel_id and configured.get("channel_setup_mode") == "automatic":
                channel_id = _automatic_module_channel_id(interaction.guild, module_key)
            if channel_id:
                allowed_channel_ids.add(int(channel_id))
            elif configured.get("channel_setup_mode") == "automatic":
                await interaction.response.send_message(
                    f"The command channel for `/{command_name}` is still being set up. "
                    "A server manager can reopen `/admin panel` to repair the setup.",
                    ephemeral=True,
                )
                return False
        elif is_primary_guild:
            allowed_channel_ids = bot.allowed_command_channel_ids(command_name)
        if allowed_channel_ids and interaction.channel_id not in allowed_channel_ids:
            allowed_channel_id = min(allowed_channel_ids)
            await interaction.response.send_message(
                f"`/{command_name}` can only be used in <#{allowed_channel_id}>.",
                ephemeral=True,
            )
            asyncio.create_task(
                bot.log_audit_event(
                    "Command Blocked",
                    {
                        "Command": f"/{command_name}",
                        "User": _audit_user(interaction.user),
                        "Used In": _audit_channel(interaction.channel_id),
                        "Allowed Channel": f"<#{allowed_channel_id}>",
                        "Options": _format_interaction_options(interaction) or "None",
                    },
                    color=discord.Color.red(),
                )
            )
            return False

        if award_progress_utility and interaction.guild_id != bot.settings.award_test_guild_id:
            category = "awards" if command_name.startswith("award ") else "reputation_progress"
            asyncio.create_task(bot.cache.record_discord_command_usage(interaction.guild_id, category))
            return True

        asyncio.create_task(
            bot.log_audit_event(
                "Command Used",
                {
                    "Command": f"/{command_name}",
                    "User": _audit_user(interaction.user),
                    "Channel": _audit_channel(interaction.channel_id),
                    "Options": _format_interaction_options(interaction) or "None",
                },
            )
        )
        if module_key and interaction.guild_id != bot.settings.award_test_guild_id:
            asyncio.create_task(bot.cache.record_discord_command_usage(interaction.guild_id, module_key))
        return True

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, discord.HTTPException) and original.status == 429:
            headers = original.response.headers
            logging.warning(
                "Discord rate limited /%s (Retry-After: %s, CF-Ray: %s)",
                _interaction_command_name(interaction),
                headers.get("Retry-After", "unavailable"),
                headers.get("CF-Ray", "unavailable"),
            )
            return
        logging.error(
            "Application command failed: %s",
            _interaction_command_name(interaction),
            exc_info=(type(original), original, original.__traceback__),
        )
        try:
            if interaction.type == discord.InteractionType.autocomplete:
                if not interaction.response.is_done():
                    await interaction.response.autocomplete([])
                return
            message = "That command encountered an error. Please try again in a moment."
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logging.warning("Could not send application-command error response")


def _allowed_command_channel_id(bot: "GameAssistBot", command_name: str) -> int | None:
    allowed_channel_id = bot.settings.command_channel_ids.get(command_name)
    if allowed_channel_id is None and command_name in {"mission", "myblueprints"}:
        allowed_channel_id = bot.settings.command_channel_ids.get("blueprint")
    if allowed_channel_id is None and command_name == "item search":
        allowed_channel_id = bot.settings.command_channel_ids.get("item locator")
    if command_name == "inventory search" and bot.inventory_channel_id:
        allowed_channel_id = bot.inventory_channel_id
    if command_name.startswith("loot "):
        allowed_channel_id = LOOT_CHANNEL_ID
    return allowed_channel_id


class MembershipDetailsModal(discord.ui.Modal, title="Membership application — Questions 3–4 of 4"):
    rsi_handle = discord.ui.TextInput(
        label="What is your RSI Handle?",
        placeholder="Enter your Star Citizen RSI handle",
        min_length=1,
        max_length=32,
        required=True,
    )
    organizations = discord.ui.TextInput(
        label="What organizations are you a part of?",
        placeholder="List your Star Citizen organizations, or enter None",
        style=discord.TextStyle.paragraph,
        min_length=1,
        max_length=500,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This application is unavailable.", ephemeral=True)
            return
        rsi_handle = str(self.rsi_handle).strip()
        if not rsi_handle:
            await interaction.response.send_message("Enter a valid RSI handle and try again.", ephemeral=True)
            return
        organizations = str(self.organizations).strip()
        if not organizations:
            await interaction.response.send_message("List your organizations, or enter None.", ephemeral=True)
            return
        await bot.submit_membership_application(interaction, rsi_handle, organizations)


class MembershipQuestionTwoView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

    @discord.ui.button(label="Yes, I will follow the rules", style=discord.ButtonStyle.success)
    async def accept_rules(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or not isinstance(interaction.user, discord.Member):
            return
        await interaction.response.send_modal(MembershipDetailsModal())

    @discord.ui.button(label="No", style=discord.ButtonStyle.danger)
    async def decline_rules(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="Application not submitted",
                description="Community members must agree to follow the server rules.",
                color=discord.Color.red(),
            ),
            view=None,
        )


class MembershipQuestionOneView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

    @discord.ui.button(label="Yes", style=discord.ButtonStyle.success)
    async def become_member(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        embed = discord.Embed(
            title="Membership application — Question 2 of 4",
            description="**Will you follow the rules in place?**",
            color=discord.Color.blurple(),
        )
        await interaction.response.edit_message(embed=embed, view=MembershipQuestionTwoView())

    @discord.ui.button(label="No", style=discord.ButtonStyle.secondary)
    async def stay_visitor(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="Application closed",
                description="No problem — you can remain a visitor and apply later if you change your mind.",
                color=discord.Color.greyple(),
            ),
            view=None,
        )


class MembershipApplicationPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Apply for Membership",
        style=discord.ButtonStyle.primary,
        custom_id="membership_application:start",
        emoji="📝",
    )
    async def start_application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Applications are only available inside the server.", ephemeral=True)
            return
        member_role = interaction.guild.get_role(MEMBER_ROLE_ID) if interaction.guild else None
        already_member = member_role is not None and member_role in interaction.user.roles
        if already_member:
            await interaction.response.send_message("You are already a community member.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Membership application — Question 1 of 4",
            description="**Do you want to become a member of the community?**",
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, view=MembershipQuestionOneView(), ephemeral=True)


class MembershipReviewView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, custom_id="membership_application:approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_membership_application(interaction, approved=True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger, custom_id="membership_application:deny")
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_membership_application(interaction, approved=False)


class ReputationApplicationReviewView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success,
                       custom_id="reputation_application:approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_reputation_application(interaction, approved=True)

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger,
                       custom_id="reputation_application:deny")
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_reputation_application(interaction, approved=False)


class ReputationSubmissionModal(discord.ui.Modal, title="Submit reputation progress"):
    def __init__(self, giver: str, level: str) -> None:
        super().__init__()
        self.giver = giver
        self.level = level
        self.screenshot = discord.ui.FileUpload(required=True, min_values=1, max_values=1)
        self.add_item(discord.ui.Label(
            text="Verification screenshot",
            description=f"{giver} — {level}. Upload a clear image showing this reputation level.",
            component=self.screenshot,
        ))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        attachment = self.screenshot.values[0]
        await reputation_submit_command.callback(
            interaction, self.giver, self.level, attachment
        )


class ReputationLevelSelect(discord.ui.Select):
    def __init__(self, giver: str) -> None:
        self.giver = giver
        super().__init__(
            placeholder=f"Choose your {giver} level…",
            min_values=1,
            max_values=1,
            options=[discord.SelectOption(label=level, value=level) for level in REPUTATION_LADDERS[giver]],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ReputationSubmissionModal(self.giver, self.values[0]))


class ReputationLevelSelectView(discord.ui.View):
    def __init__(self, giver: str) -> None:
        super().__init__(timeout=300)
        self.add_item(ReputationLevelSelect(giver))


class ReputationGiverSelect(discord.ui.Select):
    def __init__(self, page: int) -> None:
        givers = tuple(REPUTATION_LADDERS)
        start = page * 25
        super().__init__(
            placeholder="Choose a reputation giver…",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=giver[:100], value=giver)
                for giver in givers[start:start + 25]
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        giver = self.values[0]
        embed = discord.Embed(
            title="Submit reputation progress — Step 2 of 3",
            description=f"Selected giver: **{giver}**\nNow choose your current reputation level.",
            color=discord.Color.blurple(),
        )
        await interaction.response.edit_message(embed=embed, view=ReputationLevelSelectView(giver))


class ReputationGiverSelectView(discord.ui.View):
    def __init__(self, page: int = 0) -> None:
        super().__init__(timeout=300)
        self.page = page
        self.add_item(ReputationGiverSelect(page))
        self.previous_page.disabled = page == 0
        self.next_page.disabled = (page + 1) * 25 >= len(REPUTATION_LADDERS)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        total_pages = (len(REPUTATION_LADDERS) + 24) // 25
        embed = discord.Embed(
            title="Submit reputation progress — Step 1 of 3",
            description=f"Choose the reputation giver first. Page {page + 1} of {total_pages}.",
            color=discord.Color.blurple(),
        )
        await interaction.response.edit_message(embed=embed, view=ReputationGiverSelectView(page))

    @discord.ui.button(label="Previous givers", style=discord.ButtonStyle.secondary)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, max(0, self.page - 1))

    @discord.ui.button(label="More givers", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)


class ReputationSubmissionPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Submit Reputation",
        style=discord.ButtonStyle.primary,
        custom_id="reputation_application:start",
        emoji="📈",
    )
    async def start_application(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        if not isinstance(interaction.user, discord.Member) or interaction.guild is None:
            await interaction.response.send_message("Applications are only available inside the server.", ephemeral=True)
            return
        bot = interaction.client
        settings = await bot.cache.get(f"guild:{interaction.guild.id}:reputation-settings") or {}
        if not settings.get("enabled") or not _private_feature_queue(
                interaction.guild, interaction.guild.get_channel(int(settings.get("submission_channel_id") or 0)),
                int(settings.get("reviewer_role_id") or 0)):
            await interaction.response.send_message("Reputation submissions are not enabled or the private review queue is not ready.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Submit reputation progress — Step 1 of 3",
            description=(
                "Choose the reputation giver first. "
                f"Page 1 of {(len(REPUTATION_LADDERS) + 24) // 25}."
            ),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(
            embed=embed, view=ReputationGiverSelectView(), ephemeral=True
        )


class GameAssistBot(commands.Bot):
    def __init__(self, settings: Settings, cache: SQLiteCache, sources: SourceRegistry) -> None:
        intents = discord.Intents.default()
        # Required to mirror user-authored feedback text and attachments from
        # SC Companion forums into Peep. Without this privileged intent,
        # Discord deliberately returns those message fields as empty.
        intents.message_content = True
        intents.members = True
        intents.voice_states = True

        super().__init__(
            command_prefix=settings.command_prefix,
            intents=intents,
            help_command=None,
            tree_cls=GameAssistCommandTree,
        )
        self.settings = settings
        self.malware = MalwareProtection.from_env()
        self.cache = cache
        self.sources = sources
        self.started_at_unix = int(discord.utils.utcnow().timestamp())
        self._commands_reference_synced = False
        self.inventory_channel_id: int = INVENTORY_CHANNEL_ID
        self.visitor_channels: dict[str, int] = {}
        self.visitor_category_id: int | None = None
        self.application_review_channel_id: int | None = None
        self.loot_review_channel_id: int | None = None
        self._membership_application_lock = asyncio.Lock()
        self._visitor_access_lock = asyncio.Lock()
        self.hub_role_ids: dict[str, int] = {}
        self.changelog_channels: dict[str, int] = {}
        self._exec_status_task: asyncio.Task | None = None
        self._cz_timers_task: asyncio.Task | None = None
        self._timer_refresh_lock = asyncio.Lock()
        self._timer_retry_at = 0.0
        self._hub_recovery_task: asyncio.Task | None = None
        self._item_catalog_task: asyncio.Task | None = None
        self._website_deployment_task: asyncio.Task | None = None
        self._anniversary_task: asyncio.Task | None = None
        self._trade_store_sync_task: asyncio.Task | None = None
        self._guild_sync_task: asyncio.Task | None = None
        self._loot_review_task: asyncio.Task | None = None
        self._feedback_sync_task: asyncio.Task | None = None
        self._broadcast_sync_task: asyncio.Task | None = None
        self._public_setup_task: asyncio.Task | None = None
        self._public_setup_lock = asyncio.Lock()
        self._activity_tracking_guilds: set[int] = set()
        self._reputation_submission_tasks: set[asyncio.Task] = set()
        self._shared_setup_locks: dict[int, asyncio.Lock] = {}
        self._admin_access_locks: dict[int, asyncio.Lock] = {}
        self._shared_recovery_tasks: dict[int, asyncio.Task] = {}
        self._hub_last_recovery_monotonic = 0.0
        self._hub_incident_count = 0
        self._hub_pending_incident: tuple[str, discord.AuditLogAction | None, int | None] | None = None
        self.command_limiter = SlidingWindowLimiter(
            settings.discord_rate_limit_per_10_seconds, 10
        )

    def finish_reputation_submission_task(self, task: asyncio.Task) -> None:
        self._reputation_submission_tasks.discard(task)
        if task.cancelled():
            return
        try:
            task.result()
        except Exception:
            logging.exception("Background reputation submission processing failed")

    def track_reputation_submission(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._reputation_submission_tasks.add(task)
        task.add_done_callback(self.finish_reputation_submission_task)

    async def setup_hook(self) -> None:
        await self.malware.start()
        if self.settings.runtime_profile == "public":
            self.add_view(CZTimerDashboardView())
            self.add_view(FirstRunSetupView())
            self.add_view(ReputationApplicationReviewView())
            self.add_view(AwardPanelView())
            self.add_view(ReputationSubmissionPanelView())
        else:
            self.add_view(MembershipApplicationPanelView())
            self.add_view(MembershipReviewView())
        public_commands = (
            ship_command, commodity_command, mining_command, industry_group,
            miningadd_command, miningsubtract_command, blueprint_command, my_blueprints_command,
            mission_command, wikelo_command, item_group, loot_group,
            inventory_group, exec_command, execset_command, execclear_command,
            cztimer_command, trade_group, award_group, rep_command, reputation_submit_command, activity_command,
        )

        if self.settings.runtime_profile == "peep":
            # Clear legacy global game commands from the private Peep application.
            await self.tree.sync()
            if not self.settings.discord_guild_id:
                raise RuntimeError("Peep requires DISCORD_GUILD_ID for private command registration.")
            # Peep and SC Companion can coexist in the home server without two
            # applications advertising the same /admin command group.
            admin_group.name = "peep"
            admin_group.description = "Private Peep management commands."
            guild = discord.Object(id=self.settings.discord_guild_id)
            self.tree.add_command(admin_group, guild=guild)
            self.tree.add_command(audit_group, guild=guild)
            self.tree.add_command(broadcast_group, guild=guild)
            await self.tree.sync(guild=guild)
            logging.info("Synced Peep admin commands to guild %s", self.settings.discord_guild_id)
            return

        for command in public_commands:
            self.tree.add_command(command)
        self.tree.add_command(admin_group)
        self.tree.add_command(development_group)
        self.tree.add_command(setup_command)

        # Primary-community maintenance commands are deliberately excluded
        # from the global command registration.
        primary_admin_commands = [
            command
            for name in PRIMARY_GUILD_ADMIN_COMMAND_NAMES
            if (command := admin_group.remove_command(name)) is not None
        ]

        await self.tree.sync()
        logging.info("Synced global slash commands")
        if self.settings.discord_guild_id:
            guild = discord.Object(id=self.settings.discord_guild_id)
            for command in primary_admin_commands:
                admin_group.add_command(command)
            self.tree.copy_global_to(guild=guild)
            self.tree.add_command(audit_group, guild=guild)
            if self.settings.award_test_guild_id == self.settings.discord_guild_id:
                self.tree.add_command(announcement_group, guild=guild)
            await self.tree.sync(guild=guild)
            logging.info("Synced slash commands to guild %s", self.settings.discord_guild_id)
        if (self.settings.award_test_guild_id
                and self.settings.award_test_guild_id != self.settings.discord_guild_id):
            award_guild = discord.Object(id=self.settings.award_test_guild_id)
            self.tree.copy_global_to(guild=award_guild)
            self.tree.add_command(announcement_group, guild=award_guild)
            await self.tree.sync(guild=award_guild)
            logging.info("Synced testing-only announcement commands to guild %s", self.settings.award_test_guild_id)

    async def on_ready(self) -> None:
        for guild in self.guilds:
            if (
                self.settings.runtime_profile != "public"
                and guild.id == self.settings.discord_support_guild_id
                and guild.id != self.settings.discord_guild_id
            ):
                continue
            await self._run_startup_step(
                f"publish first-run setup notice in {guild.id}",
                lambda guild=guild: self.sync_first_run_notice(guild),
            )
            await self._run_startup_step(
                f"publish About panel in {guild.id}", lambda guild=guild: self.ensure_about_panel(guild)
            )
        if self._commands_reference_synced:
            return

        if self.settings.runtime_profile == "peep":
            await self._run_startup_step("create Bot Manager role", self.ensure_bot_manager_role)
            await self._run_startup_step("provision changelog channels", self.ensure_changelog_channels)
            await self._run_startup_step("record deployment changelog", self.record_deployment)
            await self._run_startup_step("provision membership applications", self.ensure_membership_applications)
            await self._run_startup_step("prepare feedback forum", self.ensure_feedback_forum)
            await self._run_startup_step("provision loot report reviews", self.ensure_loot_review_channel)
            await self._run_startup_step("restore pending loot reviews", self.restore_pending_loot_reviews)
            await self._run_startup_step("assign one-year member roles", self.sync_anniversary_roles)
            self._commands_reference_synced = True
            if self._website_deployment_task is None:
                self._website_deployment_task = asyncio.create_task(self._website_deployment_monitor_loop())
            if self._anniversary_task is None:
                self._anniversary_task = asyncio.create_task(self._anniversary_role_loop())
            if self._guild_sync_task is None:
                self._guild_sync_task = asyncio.create_task(self._guild_sync_loop())
            if self._loot_review_task is None:
                self._loot_review_task = asyncio.create_task(self._loot_review_sync_loop())
            return

        await self._run_startup_step("create Bot Manager role", self.ensure_bot_manager_role)
        if self.settings.approval_authority:
            await self._run_startup_step("provision loot report reviews", self.ensure_loot_review_channel)
        await self._run_startup_step("provision Visitor hub", self.ensure_visitor_access)
        await self._run_startup_step("provision membership applications", self.ensure_membership_applications)
        await self._run_startup_step("refresh Bot Manager channel access", self.ensure_bot_manager_role)
        await self._run_startup_step("prepare feedback forum", self.ensure_feedback_forum)
        await self._run_startup_step("prepare trading forum", self.ensure_trading_forum)
        await self._run_startup_step("verify inventory channel", self.ensure_inventory_search_channel)
        await self._run_startup_step("sync command references", self.sync_commands_reference_message)
        await self._run_startup_step("sync Visitor command examples", self.sync_visitor_command_examples)
        await self._run_startup_step("sync loot command example", self.sync_loot_command_example)
        if self.settings.approval_authority:
            await self._run_startup_step("restore pending loot reviews", self.restore_pending_loot_reviews)
        await self._run_startup_step("sync Executive Hangar status", self.sync_exec_status_message)
        await self._run_startup_step("sync contested-zone timers", self.sync_cz_timers_message)
        if self.settings.award_test_guild_id:
            reputation_guild = self.get_guild(self.settings.award_test_guild_id)
            if reputation_guild is not None:
                await self._run_startup_step(
                    "remove retired award channels",
                    lambda: self.remove_retired_award_channels(reputation_guild),
                )
                await self._run_startup_step(
                    "repair reputation submission channels",
                    lambda: self.ensure_reputation_submission_channels(reputation_guild),
                )
                await self._run_startup_step(
                    "publish award panel",
                    lambda: self.ensure_award_panel(reputation_guild),
                )
        await self._run_startup_step("assign one-year member roles", self.sync_anniversary_roles)
        self._commands_reference_synced = True

        if self._exec_status_task is None:
            self._exec_status_task = asyncio.create_task(self._exec_status_loop())
        if self._cz_timers_task is None:
            self._cz_timers_task = asyncio.create_task(self._cz_timers_loop())
        if self._item_catalog_task is None:
            self._item_catalog_task = asyncio.create_task(self._item_catalog_sync_loop())
        if self._anniversary_task is None:
            self._anniversary_task = asyncio.create_task(self._anniversary_role_loop())
        if self._trade_store_sync_task is None:
            self._trade_store_sync_task = asyncio.create_task(self._trade_store_sync_loop())
        if self._guild_sync_task is None:
            self._guild_sync_task = asyncio.create_task(self._guild_sync_loop())
        if self.settings.approval_authority and self._loot_review_task is None:
            self._loot_review_task = asyncio.create_task(self._loot_review_sync_loop())
        if self._feedback_sync_task is None:
            self._feedback_sync_task = asyncio.create_task(self._feedback_sync_loop())
        if self._broadcast_sync_task is None:
            self._broadcast_sync_task = asyncio.create_task(self._broadcast_sync_loop())
        if self.settings.runtime_profile == "public" and self._public_setup_task is None:
            self._public_setup_task = asyncio.create_task(self._public_setup_request_loop())

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self.cache.record_guild_installation(guild.id, guild.name, guild.member_count)
        if (
            self.settings.runtime_profile != "public"
            and guild.id == self.settings.discord_support_guild_id
            and guild.id != self.settings.discord_guild_id
        ):
            return
        await self.sync_first_run_notice(guild)
        await self.ensure_about_panel(guild)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        self._activity_tracking_guilds.discard(guild.id)
        self._admin_access_locks.pop(guild.id, None)
        await self.cache.record_guild_installation(guild.id, guild.name, guild.member_count, active=False)
        await self.cache.purge_guild_data(guild.id)
        logging.info("Removed saved configuration and server-owned data for uninstalled guild %s", guild.id)

    def primary_feedback_forum(self) -> discord.ForumChannel | None:
        guild = self.get_guild(self.settings.discord_support_guild_id or self.settings.discord_guild_id or 0)
        if guild is None:
            return None
        candidates: list[discord.ForumChannel] = []
        configured = guild.get_channel(self.settings.feedback_forum_channel_id or 0)
        if isinstance(configured, discord.ForumChannel):
            candidates.append(configured)
        tracked = guild.get_channel(self.visitor_channels.get("feedback-and-issues", 0))
        if isinstance(tracked, discord.ForumChannel):
            candidates.append(tracked)
        category = guild.get_channel(self.visitor_category_id or 0)
        if isinstance(category, discord.CategoryChannel):
            candidates.extend(
                item for item in category.channels
                if isinstance(item, discord.ForumChannel) and item.name == "feedback-and-issues"
            )
        candidates.extend(item for item in guild.forums if item.name == "feedback-and-issues")
        return next(iter(dict.fromkeys(candidates)), None)

    async def mirror_feedback_thread(self, thread: discord.Thread) -> None:
        if thread.name.casefold().startswith("example:") or (self.user and thread.owner_id == self.user.id):
            return
        existing = await self.cache.feedback_mirror_for_origin_thread(thread.id)
        if existing:
            await self.sync_mirrored_feedback_attachments(thread, int(existing["central_thread_id"]))
            return
        try:
            starter = await thread.fetch_message(thread.id)
            messages = [message async for message in thread.history(limit=50, oldest_first=True)]
            report_message = next(
                (message for message in messages if message.content or message.attachments or message.embeds),
                starter,
            )
            attachments = [attachment for message in messages for attachment in message.attachments]
            embedded_image = next(
                (embed.image.url for message in messages for embed in message.embeds if embed.image.url),
                None,
            )
            central = self.primary_feedback_forum()
            if not isinstance(central, discord.ForumChannel):
                logging.error("Could not find the current primary feedback forum")
                return
            mirror_embed = discord.Embed(
                title=f"Mirrored ticket from {thread.guild.name}",
                color=discord.Color.blurple(),
            )
            mirror_embed.add_field(name="Origin", value=f"[{thread.name}]({thread.jump_url})", inline=False)
            mirror_embed.add_field(name="Reported by", value=report_message.author.display_name[:1024], inline=False)
            self.add_feedback_attachments(mirror_embed, attachments)
            self.order_feedback_embed_fields(
                mirror_embed,
                self.feedback_message_description(report_message),
            )
            mirror_files: list[discord.File] = []
            image_attachment = self.feedback_image_attachment(attachments)
            if image_attachment:
                try:
                    mirror_file = await self.protected_attachment_file(image_attachment)
                    mirror_files.append(mirror_file)
                    mirror_embed.set_image(url=f"attachment://{mirror_file.filename}")
                except (MalwareRejected, MalwareUnavailable) as exc:
                    logging.warning("Feedback attachment blocked: %s", exc)
                    return
                except discord.HTTPException:
                    if self.malware.enabled:
                        logging.warning("Feedback image unavailable for malware inspection; mirror skipped")
                        return
                    logging.info("Could not download the mirrored image; using its refreshed source URL")
                    mirror_embed.set_image(url=image_attachment.url)
            if not mirror_embed.image.url and embedded_image:
                mirror_embed.set_image(url=embedded_image)
            mirror_tag = discord.utils.find(
                lambda item: item.name.casefold() == "bug", central.available_tags
            )
            applied_tags = [mirror_tag] if mirror_tag else list(central.available_tags[:1])
            try:
                created = await central.create_thread(
                    name=f"[{thread.guild.name}] {thread.name}"[:100],
                    embed=mirror_embed,
                    files=mirror_files,
                    applied_tags=applied_tags,
                )
            except discord.HTTPException:
                if not image_attachment:
                    raise
                logging.info("Peep rejected the mirrored file upload; using the source image URL")
                mirror_embed.set_image(url=image_attachment.url)
                created = await central.create_thread(
                    name=f"[{thread.guild.name}] {thread.name}"[:100],
                    embed=mirror_embed,
                    applied_tags=applied_tags,
                )
            central_thread = getattr(created, "thread", created)
            await self.cache.save_feedback_mirror(f"discord:{thread.id}", central_thread.id, thread.guild.id, thread.id)
            logging.info(
                "Mirrored feedback ticket %s from guild %s into primary thread %s",
                thread.id, thread.guild.id, central_thread.id,
            )
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            logging.exception("Could not mirror feedback thread %s", thread.id)

    @staticmethod
    def feedback_message_description(message: discord.Message) -> str:
        if message.content.strip():
            return message.content.strip()[:4000]
        sections: list[str] = []
        for embed in message.embeds:
            if embed.description:
                sections.append(embed.description)
            sections.extend(f"**{field.name}**\n{field.value}" for field in embed.fields if field.value)
            if not embed.description and not embed.fields and embed.title:
                sections.append(embed.title)
        return "\n\n".join(sections)[:4000] or "Discord forum ticket"

    @staticmethod
    def feedback_image_attachment(attachments: list[discord.Attachment]) -> discord.Attachment | None:
        return next((item for item in attachments if (item.content_type or "").startswith("image/")
                     or re.search(r"\.(?:png|jpe?g|gif|webp)$", item.filename, re.IGNORECASE)), None)

    @staticmethod
    def add_feedback_attachments(embed: discord.Embed, attachments: list[discord.Attachment]) -> None:
        if not attachments:
            return
        image = GameAssistBot.feedback_image_attachment(attachments)
        if image:
            embed.set_image(url=image.url)
        links = "\n".join(f"[{item.filename}]({item.url})" for item in attachments)
        embed.add_field(name="Attachments", value=links[:1024], inline=False)

    @staticmethod
    def order_feedback_embed_fields(embed: discord.Embed, body: str) -> None:
        values = {field.name: field.value for field in embed.fields}
        embed.description = None
        embed.clear_fields()
        for name in ("Origin", "Reported by", "Attachments"):
            if values.get(name):
                embed.add_field(name=name, value=values[name][:1024], inline=False)
        chunks = [body[index:index + 1024] for index in range(0, len(body), 1024)] or ["Discord forum ticket"]
        for index, chunk in enumerate(chunks[:4]):
            embed.add_field(name="Body" if index == 0 else "Body (continued)", value=chunk, inline=False)

    async def sync_mirrored_feedback_attachments(self, thread: discord.Thread, central_thread_id: int) -> None:
        try:
            central = await self.fetch_channel(central_thread_id)
            if not isinstance(central, discord.Thread) or central.archived:
                return
            messages = [message async for message in thread.history(limit=50, oldest_first=True)]
            attachments = [attachment for message in messages for attachment in message.attachments]
            embedded_image = next((embed.image.url for message in messages for embed in message.embeds if embed.image.url), None)
            report_message = next(
                (message for message in messages if message.content or message.attachments or message.embeds),
                None,
            )
            if not report_message and not attachments and not embedded_image:
                return
            central_starter = await central.fetch_message(central.id)
            if not central_starter.embeds:
                return
            if self.user is None or central_starter.author.id != self.user.id:
                # Peep owns central posts created by Peep or the website. The
                # public bot must not repeatedly attempt forbidden edits.
                return
            embed = central_starter.embeds[0].copy()
            has_attachment_field = any(field.name == "Attachments" for field in embed.fields)
            if has_attachment_field:
                image = self.feedback_image_attachment(attachments)
                if image:
                    embed.set_image(url=image.url)
            else:
                self.add_feedback_attachments(embed, attachments)
            if not embed.image.url and embedded_image:
                embed.set_image(url=embedded_image)
            if report_message:
                self.order_feedback_embed_fields(embed, self.feedback_message_description(report_message))
            image = self.feedback_image_attachment(attachments)
            if image:
                try:
                    mirror_file = await self.protected_attachment_file(image)
                    embed.set_image(url=f"attachment://{mirror_file.filename}")
                    await central_starter.edit(embed=embed, attachments=[mirror_file])
                except (MalwareRejected, MalwareUnavailable) as exc:
                    logging.warning("Feedback attachment blocked: %s", exc)
                    return
                except discord.HTTPException:
                    if self.malware.enabled:
                        logging.warning("Feedback image unavailable for malware inspection; mirror skipped")
                        return
                    logging.info("Could not copy the mirrored file; retaining the refreshed source image URL")
                    embed.set_image(url=image.url)
                    await central_starter.edit(embed=embed)
            elif _message_embed_matches(central_starter, embed):
                return
            else:
                await central_starter.edit(embed=embed)
            logging.info("Updated mirrored ticket %s", central_thread_id)
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            logging.exception("Could not synchronize attachments for feedback thread %s", thread.id)

    async def backfill_feedback_tickets(self) -> None:
        await self.remove_mirrored_feedback_examples()
        central = self.primary_feedback_forum()
        central_forum_id = central.id if central else 0
        for guild in self.guilds:
            if (
                guild.id in {self.settings.discord_guild_id, self.settings.discord_support_guild_id}
                and self.settings.runtime_profile != "public"
            ):
                continue
            for forum in guild.forums:
                if forum.name != "feedback-and-issues" or forum.id == central_forum_id:
                    continue
                threads = list(forum.threads)
                with suppress(discord.Forbidden, discord.HTTPException):
                    threads.extend([thread async for thread in forum.archived_threads(limit=100)])
                for thread in threads:
                    await self.mirror_feedback_thread(thread)

    async def _feedback_sync_loop(self) -> None:
        """Recover missed ticket events without relying on an open website."""
        while not self.is_closed():
            try:
                await self.backfill_feedback_tickets()
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception("Could not synchronize shared feedback tickets")
            await asyncio.sleep(PUBLIC_DISCORD_REPAIR_INTERVAL_SECONDS)

    async def _broadcast_sync_loop(self) -> None:
        while not self.is_closed():
            try:
                await deliver_broadcasts(self)
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception("Could not process development broadcasts")
            await asyncio.sleep(60)

    async def remove_mirrored_feedback_examples(self) -> None:
        forum = self.primary_feedback_forum()
        if forum is None:
            return
        threads = list(forum.threads)
        with suppress(discord.Forbidden, discord.HTTPException):
            threads.extend([thread async for thread in forum.archived_threads(limit=100)])
        for thread in threads:
            if not re.match(r"^\[[^]]+\]\s+Example:", thread.name, re.IGNORECASE):
                continue
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                starter = await thread.fetch_message(thread.id)
                if starter.embeds and (starter.embeds[0].title or "").startswith("Mirrored ticket from "):
                    await thread.delete(reason="Remove accidentally mirrored feedback template")
                    logging.info("Removed mirrored feedback template thread %s", thread.id)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        if self.settings.runtime_profile == "public" and (message.guild.id == self.settings.award_test_guild_id or message.guild.id in self._activity_tracking_guilds):
            await self.cache.record_discord_message_activity(message.guild.id, message.author.id)
        if not isinstance(message.channel, discord.Thread):
            return
        support_guild_id = self.settings.discord_support_guild_id or self.settings.discord_guild_id
        if message.guild.id != support_guild_id:
            mirror = await self.cache.feedback_mirror_for_origin_thread(message.channel.id)
            if not mirror:
                return
            try:
                central = await self.fetch_channel(int(mirror["central_thread_id"]))
                if isinstance(central, discord.Thread):
                    embed = discord.Embed(
                        title=f"Reporter update from {message.author.display_name}",
                        description=(message.content.strip() or "Image or attachment added to the ticket.")[:4000],
                        color=discord.Color.blurple(),
                        timestamp=message.created_at,
                    )
                    self.add_feedback_attachments(embed, message.attachments)
                    files: list[discord.File] = []
                    image_attachment = self.feedback_image_attachment(message.attachments)
                    if image_attachment:
                        mirror_file = await self.protected_attachment_file(image_attachment)
                        files.append(mirror_file)
                        embed.set_image(url=f"attachment://{mirror_file.filename}")
                    await central.send(
                        embed=embed,
                        files=files,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
            except (discord.Forbidden, discord.HTTPException, discord.NotFound, MalwareRejected, MalwareUnavailable):
                logging.exception("Could not sync reporter update from thread %s", message.channel.id)
            return
        if message.author.id not in self.settings.bot_admin_user_ids:
            return
        mirror = await self.cache.feedback_mirror_for_central_thread(message.channel.id)
        if not mirror or not mirror.get("origin_thread_id"):
            return
        try:
            origin = await self.fetch_channel(int(mirror["origin_thread_id"]))
            if isinstance(origin, discord.Thread):
                content = message.content.strip() or "The SC Companion team posted an update."
                embed = discord.Embed(description=content[:4000], color=discord.Color.green(),
                                      timestamp=message.created_at)
                if message.attachments:
                    embed.add_field(name="Attachments", value="\n".join(item.url for item in message.attachments)[:1024], inline=False)
                await origin.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            logging.exception("Could not sync official feedback response from thread %s", message.channel.id)

    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if (member.bot or self.settings.runtime_profile != "public" or before.channel == after.channel
                or (member.guild.id != self.settings.award_test_guild_id
                    and member.guild.id not in self._activity_tracking_guilds)):
            return
        if before.channel is None and after.channel is not None:
            await self.cache.start_discord_voice_session(member.guild.id, member.id)
        elif before.channel is not None and after.channel is None:
            await self.cache.finish_discord_voice_session(member.guild.id, member.id)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        support_guild_id = self.settings.discord_support_guild_id or self.settings.discord_guild_id
        if payload.guild_id is None or payload.guild_id == support_guild_id:
            return
        mirror = await self.cache.feedback_mirror_for_origin_thread(payload.channel_id)
        if not mirror:
            return
        try:
            thread = await self.fetch_channel(payload.channel_id)
            if isinstance(thread, discord.Thread):
                await self.sync_mirrored_feedback_attachments(thread, int(mirror["central_thread_id"]))
        except (discord.Forbidden, discord.HTTPException, discord.NotFound):
            logging.exception("Could not sync edited feedback message from thread %s", payload.channel_id)

    async def _guild_sync_loop(self) -> None:
        await self.wait_until_ready()
        public = self.settings.runtime_profile == "public"
        while not self.is_closed():
            for guild in self.guilds:
                if (
                    self.settings.runtime_profile != "public"
                    and guild.id == self.settings.discord_support_guild_id
                    and guild.id != self.settings.discord_guild_id
                ):
                    continue
                try:
                    if public:
                        await self._sync_public_guild_setup(guild, repair=True)
                    else:
                        await self._sync_guild_resources(guild)
                except Exception:
                    logging.exception("Could not repair Discord setup for guild %s", guild.id)
            await asyncio.sleep(PUBLIC_DISCORD_REPAIR_INTERVAL_SECONDS if public else 60)

    async def apply_discord_setup(
        self, guild: discord.Guild, *, queue_if_busy: bool = False
    ) -> bool:
        if not await self.ensure_about_panel(guild):
            if queue_if_busy and self.settings.runtime_profile == "public":
                await self.cache.request_public_discord_setup(guild.id)
            return False
        await self.sync_first_run_notice(guild)
        return True

    async def _sync_guild_resources(self, guild: discord.Guild) -> bool:
        if self.settings.runtime_profile == "public" and destination_available(self.settings, guild.id):
            development_key = f"guild:{guild.id}:development-announcements"
            development = await self.cache.get(development_key) or {}
            if development.get("requested") or (development.get("channel_id") and development.get("panel_version", 0) < 2):
                try:
                    await ensure_development_panel(self, guild)
                except Exception:
                    logging.exception("Development announcement setup failed for guild %s", guild.id)
                    development.update(
                        requested=False,
                        error="Setup failed. Check the bot's channel and message permissions, then retry.",
                    )
                    await self.cache.set(development_key, development, 315360000)

        await self.cache.record_guild_installation(guild.id, guild.name, guild.member_count)
        if not await self.apply_discord_setup(guild):
            return False
        if guild.id == self.settings.award_test_guild_id:
            for name in ("award", "reputation"):
                request_key = f"guild:{guild.id}:{name}-setup-requested"
                if not await self.cache.get(request_key):
                    continue
                try:
                    if name == "award":
                        award = await self.cache.award_settings(guild.id)
                        if award["enabled"]:
                            await self.repair_pilot_award_channels(guild, award.get("configured_by") or guild.owner_id)
                    else:
                        await self.ensure_reputation_submission_channels(guild)
                    await self.cache.delete(request_key)
                    await self.cache.delete(f"guild:{guild.id}:{name}-setup-error")
                except (discord.HTTPException, RuntimeError):
                    await self.cache.set(f"guild:{guild.id}:{name}-setup-error",
                                         "Channel setup could not finish. Check channel and role permissions and retry.", 315360000)
                    logging.exception("Optional %s pilot setup failed for guild %s", name, guild.id)
            needs_activity_channel_repair = (
                discord.utils.find(lambda item: item.name == "rep-progress", guild.text_channels) is not None
                or discord.utils.find(lambda item: item.name == "activity", guild.text_channels) is None
            )
            if needs_activity_channel_repair:
                await self.ensure_activity_progress_channel(guild)
            needs_reputation_channel_repair = (
                any(channel.name == "rep-submissions" for channel in guild.forums)
                or discord.utils.find(lambda item: item.name == "rep-submissions", guild.text_channels) is None
                or discord.utils.find(lambda item: item.name == "rep-review-queue", guild.text_channels) is None
            )
            if needs_reputation_channel_repair:
                await self.ensure_reputation_submission_channels(guild)
            await self.ensure_award_panel(guild)
        elif self.settings.runtime_profile == "public":
            await self.sync_public_awards_and_reputation(guild)
        return True

    async def _sync_public_guild_setup(self, guild: discord.Guild, *, repair: bool = False) -> bool:
        async with self._public_setup_lock:
            revision = await self.cache.get(f"guild:{guild.id}:discord-setup-request")
            if not repair and not revision:
                return True
            if not await self._sync_guild_resources(guild):
                return False
            if revision:
                await self.cache.finish_public_discord_setup(guild.id, revision)
            return True

    async def _apply_public_setup_request(self, guild_id: int) -> None:
        guild = self.get_guild(guild_id)
        if guild is None or guild.unavailable:
            return
        try:
            if not await self._sync_public_guild_setup(guild):
                await asyncio.sleep(5)
                await self._sync_public_guild_setup(guild)
        except Exception:
            logging.exception("Could not apply queued Discord setup for guild %s", guild_id)

    async def _drain_public_setup_requests(self) -> None:
        for guild_id in await self.cache.pending_public_discord_setups():
            await self._apply_public_setup_request(guild_id)

    async def _public_setup_request_loop(self) -> None:
        await self.wait_until_ready()
        database_path = self.settings.database_path
        uses_postgres = database_path.startswith(("postgres://", "postgresql://"))
        uses_windows_proactor = os.name == "nt" and isinstance(
            asyncio.get_running_loop(), asyncio.ProactorEventLoop
        )
        if not uses_postgres or uses_windows_proactor:
            # SQLite has no cross-process notifications, and psycopg AsyncConnection
            # requires a selector loop on Windows. Check only the stored queue.
            while not self.is_closed():
                await self._drain_public_setup_requests()
                await asyncio.sleep(5)
            return

        import psycopg

        while not self.is_closed():
            try:
                async with await psycopg.AsyncConnection.connect(
                    database_path, autocommit=True, connect_timeout=10,
                    keepalives_idle=60, keepalives_interval=30, keepalives_count=3,
                ) as connection:
                    await connection.execute(f"LISTEN {PUBLIC_DISCORD_SETUP_CHANNEL}")
                    # Read saved requests after subscribing so changes made
                    # during startup or a disconnect are also picked up.
                    await self._drain_public_setup_requests()
                    async for notification in connection.notifies():
                        payload = notification.payload
                        if len(payload) <= 20 and payload.isascii() and payload.isdecimal():
                            await self._apply_public_setup_request(int(payload))
            except (psycopg.Error, OSError) as error:
                logging.warning("Discord setup listener disconnected (%s)", type(error).__name__)
            if not self.is_closed():
                await asyncio.sleep(10)

    async def ensure_about_panel(self, guild: discord.Guild) -> bool:
        if (
            self.settings.runtime_profile == "public"
            and guild.id == self.settings.discord_support_guild_id
        ):
            # Peep owns the shared guild configuration and setup lease. Repair
            # Peep's SC Companion area independently without mutating the shared
            # guild settings row used by the public install.
            await self.ensure_sc_companion_support_resources(guild)
            await self.sync_sc_companion_category_guides(guild)
            return True
        lock = self._shared_setup_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            holder = secrets.token_hex(16)
            if not await self.cache.acquire_guild_setup_lease(guild.id, holder):
                return False
            try:
                await self._ensure_about_panel(guild)
            finally:
                await self.cache.release_guild_setup_lease(guild.id, holder)
        return True

    async def ensure_sc_companion_support_resources(self, guild: discord.Guild) -> None:
        """Remove the retired public-bot category from Peep without provisioning replacements."""
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            return
        retired_categories = [item for item in guild.categories if item.name == "SC Companion"]
        for retired in retired_categories:
            for channel in list(retired.channels):
                await channel.delete(reason="Remove retired SC Companion public-bot channel from Peep")
            await retired.delete(reason="Remove retired SC Companion public-bot category from Peep")
        # Peep owns all home-server resources. The public worker must never
        # recreate channels or categories in this Discord after cleanup. It
        # does, however, remain responsible for maintaining messages that it
        # authored in Peep's existing marketplace guide thread.
        await self.sync_support_marketplace_store_guide(guild)
        return

    async def _ensure_about_panel(self, guild: discord.Guild) -> None:
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None:
            # Do not create permanent server structure until a manager chooses
            # automatic or manual setup.
            return
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            logging.warning("Manage Channels is required to create the About page in guild %s", guild.id)
            return
        category = discord.utils.find(lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories)
        if category is None:
            category = await guild.create_category(SC_COMPANION_CATEGORY_NAME, reason="Set up SC Companion channels")
        elif category.name != SC_COMPANION_CATEGORY_NAME:
            await category.edit(name=SC_COMPANION_CATEGORY_NAME, reason="Add SC Companion category emblem")
        tracked_channel_id = await self.cache.get(f"guild:{guild.id}:about-channel")
        channel = guild.get_channel(tracked_channel_id) if isinstance(tracked_channel_id, int) else None
        if not isinstance(channel, discord.TextChannel):
            channel = discord.utils.find(lambda item: item.name == "about-the-bot", guild.text_channels)
        if channel is None:
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
                guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True),
            }
            channel = await guild.create_text_channel(
                "about-the-bot", category=category, overwrites=overwrites,
                reason="Create the SC Companion information page"
            )
        elif channel.name != "about-the-bot" or channel.category_id != category.id:
            await channel.edit(
                name="about-the-bot", category=category,
                reason="Recover the SC Companion information page",
            )
        for duplicate in [
            candidate for candidate in guild.text_channels
            if candidate.id != channel.id
            and candidate.name == "about-the-bot"
            and candidate.category_id == category.id
        ]:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await duplicate.delete(reason="Remove duplicate SC Companion About channel")
        cache_key = f"guild:{guild.id}:about-panel-message"
        message_id = await self.cache.get(cache_key)
        embed = build_about_bot_embed(guild)
        message = None
        if message_id:
            try:
                message = await channel.fetch_message(int(message_id))
            except discord.NotFound:
                message = None
            except (discord.Forbidden, discord.HTTPException):
                logging.warning(
                    "Could not fetch the saved About panel in channel %s; will retry without posting a replacement",
                    channel.id,
                )
                return

        # The cache is an optimization, not the identity of the permanent panel.
        # Recover the oldest bot-owned copy after a cache reset, then remove any
        # newer copies left by an earlier restart.
        title = embed.title or ""
        try:
            existing = []
            async for candidate in channel.history(limit=250):
                if self.user is not None and candidate.author.id != self.user.id:
                    continue
                if any(candidate_embed.title == title for candidate_embed in candidate.embeds):
                    existing.append(candidate)
        except (discord.Forbidden, discord.HTTPException):
            logging.warning(
                "Could not scan channel %s for an existing About panel; will retry without posting a replacement",
                channel.id,
            )
            return

        if message is not None and self.user is not None and message.author.id != self.user.id:
            message = None
        if message is None and existing:
            message = min(existing, key=lambda candidate: candidate.id)
        if message is None:
            message = await channel.send(embed=embed)
        elif not _message_embed_matches(message, embed):
            await message.edit(embed=embed)
        await self.cache.set(cache_key, message.id, 315360000)
        for duplicate in existing:
            if duplicate.id == message.id:
                continue
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await duplicate.delete()
                logging.info(
                    "Deleted duplicate SC Companion About panel %s in channel %s",
                    duplicate.id,
                    channel.id,
                )
        await self.cache.set(f"guild:{guild.id}:about-channel", channel.id, 315360000)
        await self.ensure_guild_feedback_forum(guild, category)
        await self._ensure_automatic_module_channels(guild)
        await self.ensure_guild_marketplace(guild, normalize_module_settings(configured.get("modules")))
        is_public_peep_install = (
            self.settings.runtime_profile == "public"
            and guild.id == self.settings.discord_support_guild_id
        )
        if self.settings.runtime_profile == "public":
            await self.remove_sc_companion_category_examples(guild, category)
        if is_public_peep_install:
            # Peep and SC Companion share a guild-settings row. Do not let the
            # public bot publish into Peep's private configured channel IDs.
            pass
        else:
            await self.sync_guild_command_examples(guild)

    async def sync_first_run_notice(self, guild: discord.Guild) -> None:
        configured = await self.cache.guild_bot_settings(guild.id)
        setup_complete = configured is not None and (
            self.settings.runtime_profile == "public"
            or any(bool(item["enabled"]) for item in normalize_module_settings(configured.get("modules")).values())
        )
        if guild.id != self.settings.discord_guild_id and not setup_complete:
            await self.ensure_first_run_notice(guild)
        else:
            await self.remove_first_run_notice(guild)

    async def ensure_first_run_notice(self, guild: discord.Guild) -> None:
        if guild.me is None:
            return
        preferred_names = ("welcome", "welcome-and-rules", "introductions", "general", "general-chat")
        preferred = [discord.utils.find(lambda item, name=name: item.name == name, guild.text_channels)
                     for name in preferred_names]
        candidates = [*preferred, guild.system_channel, *guild.text_channels]
        channel = next((candidate for candidate in candidates if isinstance(candidate, discord.TextChannel)
                        and candidate.name != "about-the-bot"
                        and candidate.permissions_for(guild.me).send_messages
                        and candidate.permissions_for(guild.me).embed_links), None)
        if channel is None:
            channel = discord.utils.find(lambda item: item.name == "about-the-bot", guild.text_channels)
        if not isinstance(channel, discord.TextChannel):
            return
        cache_key = f"guild:{guild.id}:first-run-setup"
        stored = await self.cache.get(cache_key)
        message = None
        if isinstance(stored, dict) and int(stored.get("channel_id") or 0) == channel.id:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await channel.fetch_message(int(stored.get("message_id") or 0))
        embed = build_first_run_setup_embed(can_manage_channels=guild.me.guild_permissions.manage_channels)
        if message is None:
            message = await channel.send(embed=embed, view=FirstRunSetupView())
            await self.cache.set(cache_key, {"channel_id": channel.id, "message_id": message.id}, 315360000)
        else:
            await message.edit(embed=embed, view=FirstRunSetupView())

    async def remove_first_run_notice(self, guild: discord.Guild) -> None:
        cache_key = f"guild:{guild.id}:first-run-setup"
        stored = await self.cache.get(cache_key)
        if not isinstance(stored, dict):
            return
        channel = guild.get_channel(int(stored.get("channel_id") or 0))
        if isinstance(channel, discord.TextChannel):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await channel.fetch_message(int(stored.get("message_id") or 0))
                await message.delete()
        await self.cache.delete(cache_key)

    async def ensure_automatic_module_channels(self, guild: discord.Guild) -> None:
        lock = self._shared_setup_locks.setdefault(guild.id, asyncio.Lock())
        async with lock:
            holder = secrets.token_hex(16)
            if not await self.cache.acquire_guild_setup_lease(guild.id, holder):
                return
            try:
                await self._ensure_automatic_module_channels(guild)
            finally:
                await self.cache.release_guild_setup_lease(guild.id, holder)

    async def _ensure_automatic_module_channels(self, guild: discord.Guild) -> None:
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None or guild.me is None:
            return
        category = discord.utils.find(lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories)
        standard_channel_names = {key.replace("_", "-") for key in BOT_MODULES}
        existing_standard_channels = {
            channel.name for channel in guild.text_channels
            if category is not None
            and channel.category_id == category.id
            and channel.name in standard_channel_names
        }
        inferred_public_automatic = (
            self.settings.runtime_profile == "public"
            and guild.id == self.settings.discord_support_guild_id
            and len(existing_standard_channels) >= 3
        )
        if configured.get("channel_setup_mode") != "automatic" and not inferred_public_automatic:
            return
        if not guild.me.guild_permissions.manage_channels:
            logging.warning("Manage Channels is required for automatic setup in guild %s", guild.id)
            return
        modules = normalize_module_settings(configured.get("modules"))
        if category is None:
            category = await guild.create_category(SC_COMPANION_CATEGORY_NAME, reason="Set up SC Companion feature channels")
        changed = False
        for key, item in modules.items():
            if not item["enabled"]:
                continue
            channel_name = key.replace("_", "-")
            channel = guild.get_channel(int(item["channel_id"] or 0))
            if not isinstance(channel, discord.TextChannel):
                channel = discord.utils.find(
                    lambda candidate, name=channel_name: candidate.name == name and candidate.category_id == category.id,
                    guild.text_channels,
                )
            if channel is None:
                channel = await guild.create_text_channel(
                    channel_name, category=category, topic=f"SC Companion {BOT_MODULES[key]['label']} commands and examples.",
                    reason="Automatic SC Companion channel setup",
                )
            elif (
                channel.name != channel_name
                or channel.category_id != category.id
                or channel.topic != f"SC Companion {BOT_MODULES[key]['label']} commands and examples."
            ):
                await channel.edit(
                    name=channel_name,
                    category=category,
                    topic=f"SC Companion {BOT_MODULES[key]['label']} commands and examples.",
                    sync_permissions=True,
                    reason="Recover SC Companion automatic channel",
                )
            duplicates = [
                candidate for candidate in guild.text_channels
                if candidate.id != channel.id
                and candidate.name == channel_name
                and candidate.category_id == category.id
            ]
            for duplicate in duplicates:
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    await duplicate.delete(reason="Remove duplicate SC Companion automatic channel")
            if item["channel_id"] != channel.id:
                item["channel_id"] = channel.id
                changed = True
            if key == "trade_tools":
                forum = guild.get_channel(int(item["resource_channel_id"] or 0))
                if not isinstance(forum, discord.ForumChannel):
                    forum = discord.utils.find(
                        lambda candidate: candidate.name == "marketplace" and candidate.category_id == category.id,
                        guild.forums,
                    )
                if forum is None:
                    forum = await guild.create_forum("marketplace", category=category,
                                                     topic="Marketplace listings for this Discord server.",
                                                     reason="Automatic SC Companion marketplace setup")
                elif forum.name != "marketplace" or forum.category_id != category.id:
                    await forum.edit(
                        name="marketplace",
                        category=category,
                        sync_permissions=True,
                        reason="Recover SC Companion marketplace forum",
                    )
                for duplicate in [
                    candidate for candidate in guild.forums
                    if candidate.id != forum.id
                    and candidate.name == "marketplace"
                    and candidate.category_id == category.id
                ]:
                    with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                        await duplicate.delete(reason="Remove duplicate SC Companion marketplace")
                if item["resource_channel_id"] != forum.id:
                    item["resource_channel_id"] = forum.id
                    changed = True
                await self.configure_marketplace_forum(forum, channel.id)
        if changed:
            await self.cache.save_generated_guild_channels(configured, modules)

    async def ensure_guild_feedback_forum(
        self, guild: discord.Guild, category: discord.CategoryChannel | None = None
    ) -> None:
        if (
            self.settings.runtime_profile != "public"
            and guild.id in {self.settings.discord_guild_id, self.settings.discord_support_guild_id}
        ) or guild.me is None or not guild.me.guild_permissions.manage_channels:
            return
        if category is None:
            category = discord.utils.find(lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories)
            if category is None:
                category = await guild.create_category(SC_COMPANION_CATEGORY_NAME, reason="Set up SC Companion channels")
        forum_cache_key = f"guild:{guild.id}:sc-companion-feedback-forum"
        tracked_forum_id = await self.cache.get(forum_cache_key)
        forum = guild.get_channel(tracked_forum_id) if isinstance(tracked_forum_id, int) else None
        if not isinstance(forum, discord.ForumChannel) or forum.category_id != category.id:
            forum = discord.utils.find(
                lambda item: item.name == "feedback-and-issues" and item.category_id == category.id,
                guild.forums,
            )
        if forum is None:
            forum = await guild.create_forum(
                "feedback-and-issues",
                category=category,
                topic=FEEDBACK_FORUM_TOPIC,
                default_reaction_emoji=FEEDBACK_FORUM_DEFAULT_REACTION,
                reason="Create the SC Companion feedback ticket forum",
            )
        elif (
            forum.name != "feedback-and-issues"
            or forum.category_id != category.id
            or forum.topic != FEEDBACK_FORUM_TOPIC
        ):
            await forum.edit(
                name="feedback-and-issues",
                category=category,
                topic=FEEDBACK_FORUM_TOPIC,
                reason="Recover the SC Companion feedback forum",
            )
        for duplicate in [
            candidate for candidate in guild.forums
            if candidate.id != forum.id
            and candidate.name == "feedback-and-issues"
            and candidate.category_id == category.id
        ]:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await duplicate.delete(reason="Remove duplicate SC Companion feedback forum")
        await self.configure_feedback_forum(forum)
        await self.sync_feedback_template(forum)
        await self.cache.set(forum_cache_key, forum.id, 315360000)

    async def configure_feedback_forum(self, forum: discord.ForumChannel) -> None:
        required_names = {name for name, _ in FEEDBACK_FORUM_TAGS}
        for attempt in range(3):
            existing = {tag.name.casefold() for tag in forum.available_tags}
            missing = required_names - existing
            reaction_name = getattr(forum.default_reaction_emoji, "name", None)
            if not missing and reaction_name == FEEDBACK_FORUM_DEFAULT_REACTION and forum.flags.require_tag:
                return
            if missing:
                tags = list(forum.available_tags)
                tags.extend(
                    discord.ForumTag(name=name, moderated=moderated)
                    for name, moderated in FEEDBACK_FORUM_TAGS
                    if name not in existing
                )
                if len(tags) > 20:
                    tags = [tag for tag in tags if tag.name.casefold() in required_names] + [
                        tag for tag in tags if tag.name.casefold() not in required_names
                    ][: 20 - len(required_names)]
                # Discord validates require_tag against the forum's tags before
                # applying tags included in the same PATCH (error 40066). Save
                # them first, then refetch before enabling tag enforcement.
                await forum.edit(
                    available_tags=tags,
                    reason="Create the SC Companion feedback and issue tags",
                )
                fetched = await self.fetch_channel(forum.id)
                if isinstance(fetched, discord.ForumChannel):
                    forum = fetched
                continue
            await forum.edit(
                default_reaction_emoji=FEEDBACK_FORUM_DEFAULT_REACTION,
                require_tag=True,
                reason="Require SC Companion feedback and issue tags",
            )
            fetched = await self.fetch_channel(forum.id)
            if isinstance(fetched, discord.ForumChannel):
                forum = fetched
        missing = required_names - {tag.name.casefold() for tag in forum.available_tags}
        if missing:
            raise RuntimeError(
                f"Discord did not save feedback tags in guild {forum.guild.id}: {', '.join(sorted(missing))}"
            )
        if getattr(forum.default_reaction_emoji, "name", None) != FEEDBACK_FORUM_DEFAULT_REACTION:
            raise RuntimeError(f"Discord did not save the feedback default reaction in guild {forum.guild.id}")
        if not forum.flags.require_tag:
            raise RuntimeError(f"Discord did not require a feedback tag in guild {forum.guild.id}")

    async def sync_guild_command_examples(self, guild: discord.Guild) -> None:
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None:
            return
        modules = normalize_module_settings(configured.get("modules"))
        grouped: dict[int, list[str]] = {}
        for key, settings in modules.items():
            if settings["enabled"] and settings["channel_id"]:
                grouped.setdefault(int(settings["channel_id"]), []).append(key)
        for channel_id, module_keys in grouped.items():
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.TextChannel) or guild.me is None:
                continue
            permissions = channel.permissions_for(guild.me)
            if not permissions.send_messages or not permissions.embed_links:
                continue
            cache_key = f"guild:{guild.id}:command-guide:{channel_id}"
            await self._sync_singleton_embed(
                channel,
                cache_key,
                build_guild_command_guide_embed(module_keys),
            )
        await self.sync_guild_timer_dashboard(guild, modules)

    async def _sync_singleton_embed(
        self,
        channel: discord.TextChannel,
        cache_key: str,
        embed: discord.Embed,
        *,
        silent: bool = False,
        clear_content: bool = False,
        history_limit: int = 100,
    ) -> None:
        """Keep exactly one bot-owned embed with a stable title in a channel."""
        title = embed.title or ""
        if not title:
            raise ValueError("A singleton embed requires a stable title")
        message_id = await self.cache.get(cache_key)
        message = None
        if message_id:
            try:
                message = await channel.fetch_message(int(message_id))
            except discord.NotFound:
                message = None
            except (discord.Forbidden, discord.HTTPException):
                logging.warning(
                    "Could not fetch the saved command guide in channel %s; will retry without posting a replacement",
                    channel.id,
                )
                return

        if message is not None and (
            (self.user is not None and message.author.id != self.user.id)
            or not any(candidate.title == title for candidate in message.embeds)
        ):
            message = None

        try:
            existing = (
                await self.find_recent_embed_messages(
                    channel,
                    {title},
                    limit=history_limit,
                    raise_on_error=True,
                )
            ).get(title, [])
        except (discord.Forbidden, discord.HTTPException):
            logging.warning(
                "Could not scan for the singleton embed in channel %s; will retry without posting a replacement",
                channel.id,
            )
            return
        if message is None and existing:
            # Prefer the oldest surviving guide after a cache reset so a
            # restart cannot move the permanent message down the channel.
            message = min(existing, key=lambda candidate: candidate.id)

        if message is None:
            message = await channel.send(embed=embed, silent=silent)
        elif (clear_content and message.content) or not _message_embed_matches(message, embed):
            if clear_content:
                await message.edit(content=None, embed=embed)
            else:
                await message.edit(embed=embed)
        await self.cache.set(cache_key, message.id, 315360000)

        for duplicate in existing:
            if duplicate.id == message.id:
                continue
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await duplicate.delete()
                logging.info(
                    "Deleted duplicate SC Companion command guide %s in channel %s",
                    duplicate.id,
                    channel.id,
                )

    async def remove_sc_companion_category_examples(
        self, guild: discord.Guild, category: discord.CategoryChannel
    ) -> None:
        """Remove the visitor-style examples accidentally copied into installed guilds."""
        if guild.me is None:
            return
        examples = build_visitor_command_example_embeds()
        for channel in category.text_channels:
            embed = examples.get(channel.name)
            if embed is None:
                continue
            permissions = channel.permissions_for(guild.me)
            if not permissions.read_message_history:
                continue
            cache_key = f"guild:{guild.id}:sc-companion-example:{channel.id}"
            message_id = await self.cache.get(cache_key)
            message = None
            if isinstance(message_id, int):
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    message = await channel.fetch_message(message_id)
            if message is None:
                message = await self.find_recent_embed_message(channel, embed.title or "")
            if message is not None and self.user is not None and message.author.id == self.user.id:
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    await message.delete()
            await self.cache.set(cache_key, None, 315360000)

    async def sync_sc_companion_category_guides(self, guild: discord.Guild) -> None:
        """Publish normal command guides in Peep's SC Companion feature channels."""
        if guild.me is None:
            return
        peep_category_names = {SC_COMPANION_CATEGORY_NAME, "SC Companion", VISITOR_CATEGORY_NAME}
        channels = [
            channel for channel in guild.text_channels
            if channel.category is not None and channel.category.name in peep_category_names
        ]
        for channel in channels:
            module_key = channel.name.replace("-", "_")
            if module_key not in BOT_MODULES:
                continue
            permissions = channel.permissions_for(guild.me)
            if not permissions.send_messages or not permissions.embed_links:
                continue
            try:
                embed = build_guild_command_guide_embed([module_key])
                cache_key = f"guild:{guild.id}:sc-companion-guide:{channel.id}"
                message_id = await self.cache.get(cache_key)
                message = None
                if isinstance(message_id, int):
                    with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                        message = await channel.fetch_message(message_id)
                if message is None:
                    message = await self.find_recent_embed_message(channel, embed.title or "")
                if message is None:
                    message = await channel.send(embed=embed, silent=True)
                    logging.info("Created SC Companion Command Guide in guild %s channel %s", guild.id, channel.id)
                elif self.user is not None and message.author.id == self.user.id:
                    if message.content or not _message_embed_matches(message, embed):
                        await message.edit(content=None, embed=embed)
                        logging.info("Updated SC Companion Command Guide in guild %s channel %s", guild.id, channel.id)
                else:
                    message = await channel.send(embed=embed, silent=True)
                    logging.info("Created owned SC Companion Command Guide in guild %s channel %s", guild.id, channel.id)
                await self.cache.set(cache_key, message.id, 315360000)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logging.exception(
                    "Could not publish SC Companion Command Guide in guild %s channel %s",
                    guild.id,
                    channel.id,
                )

    async def sync_guild_timer_dashboard(
        self,
        guild: discord.Guild,
        modules: dict[str, dict[str, object]] | None = None,
    ) -> None:
        if modules is None:
            configured = await self.cache.guild_bot_settings(guild.id)
            if configured is None:
                return
            modules = normalize_module_settings(configured.get("modules"))
        channel_id = timer_dashboard_channel_id(modules)
        if channel_id is None:
            return
        try:
            status_context = await self.resolve_exec_status_context(timer_scope(self, guild.id))
            await self._sync_exec_status_channel(channel_id, build_exec_status_embed(status_context))
        except Exception:
            logging.warning("Could not populate Executive Hangar timer in guild %s", guild.id)
        timers = await get_cz_dashboard_timers(self.cache, timer_scope(self, guild.id))
        await self._sync_cz_timers_channel(channel_id, build_cz_dashboard_embed(timers))

    async def _website_deployment_monitor_loop(self) -> None:
        """Record website-only Render revisions without restarting Discord."""
        while not self.is_closed():
            try:
                await self._record_current_website_deployment()
            except Exception:
                logging.exception("Could not monitor the website deployment revision")
            await asyncio.sleep(60)

    async def _record_current_website_deployment(self) -> None:
        if not WEBSITE_HEALTH_URL:
            return
        if WEBSITE_CHANGELOG_CHANNEL_NAME not in self.changelog_channels:
            await self.ensure_changelog_channels()
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(WEBSITE_HEALTH_URL) as response:
                    if response.status != 200:
                        return
                    payload = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return
        revision = str(payload.get("revision") or "").strip()
        if not re.fullmatch(r"[0-9a-fA-F]{7,40}", revision):
            return
        cache_key = "changelog:last-observed-website-revision:v2"
        if await self.cache.get(cache_key) == revision:
            return
        if not await self._deployment_already_recorded(WEBSITE_CHANGELOG_CHANNEL_NAME, revision):
            summary = await self._deployment_change_summary(revision)
            await self._send_changelog(
                WEBSITE_CHANGELOG_CHANNEL_NAME,
                "Website deployed",
                f"**Summary:** {summary}\n\nRevision: `{revision[:12]}`\nApplication: `Website`",
            )
        await self.cache.set(cache_key, revision, 315360000)

    async def _anniversary_role_loop(self) -> None:
        """Run the membership anniversary reconciliation once per day."""
        while not self.is_closed():
            await asyncio.sleep(ANNIVERSARY_CHECK_INTERVAL_SECONDS)
            try:
                await self.sync_anniversary_roles()
            except Exception:
                logging.exception("One-year member role synchronization failed")

    async def _trade_store_sync_loop(self) -> None:
        while not self.is_closed():
            try:
                now = int(discord.utils.utcnow().timestamp())
                for store in await self.cache.trade_stores():
                    if store.get("source_type") != "google_sheet":
                        continue
                    if now - int(store.get("last_synced_at") or 0) >= TRADE_STORE_SYNC_INTERVAL_SECONDS:
                        await self.sync_trade_store(store)
            except Exception:
                logging.exception("Trading store synchronization cycle failed")
            await asyncio.sleep(TRADE_STORE_SYNC_INTERVAL_SECONDS)

    async def sync_anniversary_roles(self) -> None:
        """Create and award the one-year role, announcing each new milestone."""
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None or guild.me is None:
            logging.error("Could not resolve the configured guild for anniversary roles")
            return
        if not guild.me.guild_permissions.manage_roles:
            logging.warning("Manage Roles is required to assign anniversary roles")
            return

        role = discord.utils.find(
            lambda item: item.name.casefold() == ANNIVERSARY_ROLE_NAME.casefold(),
            guild.roles,
        )
        if role is None:
            role = await guild.create_role(
                name=ANNIVERSARY_ROLE_NAME,
                permissions=discord.Permissions.none(),
                colour=discord.Colour.default(),
                hoist=False,
                mentionable=False,
                reason="Create automatic one-year membership milestone role",
            )
        if role >= guild.me.top_role:
            logging.error(
                "Cannot assign anniversary role %s because it is not below the bot's top role",
                role.id,
            )
            return

        welcome = discord.utils.find(
            lambda channel: channel.name.casefold() == ANNIVERSARY_CHANNEL_NAME.casefold(),
            guild.text_channels,
        )
        cutoff = discord.utils.utcnow() - ANNIVERSARY_AGE
        try:
            members = [member async for member in guild.fetch_members(limit=None)]
        except (discord.Forbidden, discord.HTTPException):
            logging.exception(
                "Could not fetch the complete guild member list; using the local cache"
            )
            members = list(guild.members)

        awarded = 0
        for member in members:
            if member.bot or member.joined_at is None or member.joined_at > cutoff or role in member.roles:
                continue
            try:
                await member.add_roles(role, reason="Member reached one year in the server")
                awarded += 1
            except (discord.Forbidden, discord.HTTPException):
                logging.exception("Could not award the one-year role to member %s", member.id)
                continue

            if welcome is not None:
                try:
                    await welcome.send(
                        f"{member.mention} just hit one year in the server — welcome to the **{ANNIVERSARY_ROLE_NAME}** role! 🎉",
                        allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
                    )
                except (discord.Forbidden, discord.HTTPException):
                    logging.exception(
                        "Awarded the one-year role but could not announce member %s",
                        member.id,
                    )
        logging.info(
            "Anniversary role scan complete: checked=%s awarded=%s cutoff=%s",
            len(members),
            awarded,
            cutoff.isoformat(),
        )

    async def _item_catalog_sync_loop(self) -> None:
        while not self.is_closed():
            try:
                if not await self.cache.get("loot:data:daily-sync:v1"):
                    status = await self.sources.refresh_loot_data()
                    await self.cache.set("loot:data:daily-sync:v1", True, 86400)
                    logging.info(
                        "Daily loot data status=%s items=%s marketplace_prices=%s",
                        status.get("status"),
                        status.get("item_count"),
                        status.get("marketplace_price_count"),
                    )
            except Exception:
                logging.exception("Star Citizen item catalog synchronization failed")
            await asyncio.sleep(60 * 60)

    async def _run_startup_step(self, label: str, operation) -> None:
        try:
            await operation()
        except Exception:
            logging.exception("Discord startup step failed: %s", label)

    async def on_member_join(self, member: discord.Member) -> None:
        """Give new humans only the Visitor role after membership screening."""
        if member.bot or member.guild.id != self.settings.discord_guild_id:
            return
        if member.pending:
            return
        await self._assign_new_visitor(member)

    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if after.bot or after.guild.id != self.settings.discord_guild_id:
            return
        if before.pending and not after.pending:
            await self._assign_new_visitor(after)

    async def _assign_new_visitor(self, member: discord.Member) -> None:
        role = discord.utils.find(
            lambda item: item.name.casefold() == VISITOR_ROLE_NAME.casefold(),
            member.guild.roles,
        )
        if role is None:
            logging.error("Could not assign Visitor to %s: role is missing", member.id)
            return
        try:
            await member.edit(roles=[role], reason="New member Visitor onboarding")
        except (discord.Forbidden, discord.HTTPException):
            logging.exception("Could not assign Visitor-only access to member %s", member.id)

    async def ensure_changelog_channels(self) -> None:
        """Ensure private website and Discord changelogs exist under Audit Log."""
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None:
            logging.error("Could not resolve the configured guild for changelog provisioning")
            return
        me = guild.me
        if me is None or not me.guild_permissions.manage_channels:
            logging.warning("Manage Channels is required to provision changelog channels")
            return

        category = guild.get_channel(AUDIT_LOG_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            logging.error("AUDIT_LOG_CATEGORY_ID %s is not a Discord category", AUDIT_LOG_CATEGORY_ID)
            return
        if category.name != AUDIT_LOG_CATEGORY_NAME:
            await category.edit(name=AUDIT_LOG_CATEGORY_NAME, reason="Standardize audit log category name")

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        }
        manager_role = discord.utils.find(lambda role: role.name == BOT_MANAGER_ROLE_NAME, guild.roles)
        if manager_role:
            overwrites[manager_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=False, read_message_history=True
            )
        for user_id in self.settings.bot_admin_user_ids:
            try:
                owner = guild.get_member(user_id) or await guild.fetch_member(user_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logging.warning("Could not resolve changelog notification user %s", user_id)
                continue
            overwrites[owner] = discord.PermissionOverwrite(
                view_channel=True, send_messages=False, read_message_history=True
            )

        topics = {
            WEBSITE_CHANGELOG_CHANNEL_NAME: "Website deployment history from pushed revisions.",
            DISCORD_CHANGELOG_CHANNEL_NAME: "Discord bot deployment history from pushed revisions.",
        }
        for name, topic in topics.items():
            channel = discord.utils.find(lambda item: item.name == name, guild.text_channels)
            if channel is None:
                channel = await guild.create_text_channel(
                    name, category=category, topic=topic, overwrites=overwrites, reason="Create audit changelog"
                )
            elif (
                channel.category_id != category.id
                or channel.topic != topic
                or channel.overwrites != overwrites
            ):
                await channel.edit(
                    category=category,
                    topic=topic,
                    overwrites=overwrites,
                    reason="Refresh changelog location and access",
                )
            self.changelog_channels[name] = channel.id

    async def _send_changelog(self, channel_name: str, title: str, description: str) -> None:
        channel_id = self.changelog_channels.get(channel_name)
        channel = self.get_channel(channel_id or 0)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError(f"Changelog channel {channel_name} is unavailable; revision was not recorded")
        embed = discord.Embed(
            title=title,
            description=_truncate_audit_value(description),
            color=discord.Color.dark_teal(),
            timestamp=discord.utils.utcnow(),
        )
        await channel.send(embed=embed, silent=True)

    async def record_deployment(self) -> None:
        revision = next((os.getenv(name, "").strip() for name in ("RENDER_GIT_COMMIT", "COMMIT_SHA", "GITHUB_SHA") if os.getenv(name, "").strip()), "")
        if not revision:
            return
        cache_key = "changelog:last-deployment-revision"
        previous_revision = await self.cache.get(cache_key)
        if previous_revision is None:
            previous_revision = await self.cache.get("changelog:last-website-revision")
        if previous_revision == revision:
            return
        if isinstance(previous_revision, str):
            await self._relocate_misclassified_deployment(previous_revision)
        await self._relocate_recent_misclassified_deployments()

        summary = await self._deployment_change_summary(revision)
        targets = await self._deployment_targets(revision)
        for target in targets:
            if await self._deployment_already_recorded(target, revision):
                continue
            application = "Website" if target == WEBSITE_CHANGELOG_CHANNEL_NAME else "Discord bot"
            await self._send_changelog(
                target,
                f"{application} deployed",
                f"**Summary:** {summary}\n\nRevision: `{revision[:12]}`\nApplication: `{application}`",
            )
        await self.cache.set(cache_key, revision, 315360000)

    async def _deployment_already_recorded(self, channel_name: str, revision: str) -> bool:
        channel = self.get_channel(self.changelog_channels.get(channel_name, 0))
        if not isinstance(channel, discord.TextChannel):
            return False
        try:
            async for message in channel.history(limit=100):
                if _message_records_deployment(message, revision):
                    return True
        except (discord.Forbidden, discord.HTTPException):
            logging.info("Could not inspect %s for an existing deployment entry", channel_name)
        return False

    async def _deployment_targets(self, revision: str) -> set[str]:
        files = await self._git_lines("diff-tree", "--no-commit-id", "--name-only", "-r", revision)
        if not files:
            files = await self._github_commit_files(revision)
        return _deployment_targets_for_files(files)

    async def _github_commit_files(self, revision: str) -> list[str]:
        """Resolve changed files when the deployed runtime has no local Git history."""
        url = f"https://api.github.com/repos/{CHANGELOG_GITHUB_REPOSITORY}/commits/{revision}"
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "SCCompanion-Changelog",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
                async with session.get(url) as response:
                    if response.status != 200:
                        logging.info("GitHub commit lookup returned %s for %s", response.status, revision[:12])
                        return []
                    payload = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            logging.info("GitHub commit lookup failed for deployment changelog")
            return []
        return [
            str(item.get("filename"))
            for item in payload.get("files", [])
            if isinstance(item, dict) and item.get("filename")
        ]

    async def _relocate_misclassified_deployment(self, revision: str) -> None:
        # Version the marker whenever relocation classification changes so an
        # entry previously marked under older logic is safely reconsidered.
        marker_key = f"changelog:deployment-relocated:v2:{revision}"
        if await self.cache.get(marker_key):
            return
        targets = await self._deployment_targets(revision)
        if targets != {DISCORD_CHANGELOG_CHANNEL_NAME}:
            await self.cache.set(marker_key, True, 315360000)
            return
        website_channel = self.get_channel(self.changelog_channels.get(WEBSITE_CHANGELOG_CHANNEL_NAME, 0))
        if isinstance(website_channel, discord.TextChannel):
            async for message in website_channel.history(limit=25):
                if any(
                    embed.title == "Website deployed" and revision[:12] in (embed.description or "")
                    for embed in message.embeds
                ):
                    try:
                        # PartialMessage.delete() does not accept an audit-log reason in
                        # discord.py.  Supplying one prevents the cleanup from running.
                        await message.delete()
                    except discord.HTTPException:
                        logging.info(
                            "Could not remove misclassified website changelog entry for %s",
                            revision[:12],
                        )
                    break
        if not await self._deployment_already_recorded(DISCORD_CHANGELOG_CHANNEL_NAME, revision):
            summary = await self._deployment_change_summary(revision)
            await self._send_changelog(
                DISCORD_CHANGELOG_CHANNEL_NAME,
                "Discord bot deployed",
                f"**Summary:** {summary}\n\nRevision: `{revision[:12]}`\nApplication: `Discord bot`",
            )
        await self.cache.set(marker_key, True, 315360000)

    async def _relocate_recent_misclassified_deployments(self) -> None:
        """Repair Discord-only revisions left in the website changelog."""
        website_channel = self.get_channel(self.changelog_channels.get(WEBSITE_CHANGELOG_CHANNEL_NAME, 0))
        if not isinstance(website_channel, discord.TextChannel):
            return
        try:
            async for message in website_channel.history(limit=25):
                for embed in message.embeds:
                    if embed.title != "Website deployed":
                        continue
                    match = re.search(r"Revision:\s*`([0-9a-fA-F]{7,40})`", embed.description or "")
                    if match:
                        await self._relocate_misclassified_deployment(match.group(1))
        except (discord.Forbidden, discord.HTTPException):
            logging.info("Could not inspect recent website changelog entries for relocation")

    async def _git_lines(self, *arguments: str) -> list[str]:
        try:
            process = await asyncio.create_subprocess_exec(
                "git",
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=5)
            if process.returncode == 0:
                return [line.strip() for line in stdout.decode("utf-8", errors="replace").splitlines() if line.strip()]
        except (FileNotFoundError, OSError, asyncio.TimeoutError):
            logging.info("Git metadata is unavailable for deployment changelog")
        return []

    async def _deployment_change_summary(self, revision: str) -> str:
        """Read the deployed commit subject for a concise changelog summary."""
        subjects = await self._git_lines("show", "-s", "--format=%s", revision)
        if subjects:
            subject = subjects[0]
            return subject if len(subject) <= 300 else f"{subject[:297].rstrip()}..."
        return "Application code and services were updated to the latest deployed revision."

    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        return

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if self._is_discord_bot_hub_channel(channel):
            self._schedule_hub_recovery(
                f"deleted channel {channel.name}", discord.AuditLogAction.channel_delete, channel.id
            )
            return
        if await self._is_shared_setup_channel(channel):
            self._schedule_shared_channel_recovery(
                channel.guild.id,
                f"deleted #{channel.name}",
                deleted_channel_id=channel.id,
                deleted_channel_name=channel.name,
            )

    async def _is_shared_setup_channel(self, channel: discord.abc.GuildChannel) -> bool:
        guild = channel.guild
        if guild.id == self.settings.discord_guild_id:
            return False
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None:
            return False
        tracked_ids: set[int] = set()
        for cache_key in (
            f"guild:{guild.id}:about-channel",
            f"guild:{guild.id}:sc-companion-feedback-forum",
            f"guild:{guild.id}:feedback-forum",
        ):
            tracked = await self.cache.get(cache_key)
            if isinstance(tracked, int):
                tracked_ids.add(tracked)
        if channel.id in tracked_ids or channel.name in {"about-the-bot", "feedback-and-issues"}:
            return True
        if configured.get("channel_setup_mode") != "automatic":
            return False
        modules = normalize_module_settings(configured.get("modules"))
        automatic_ids = automatic_cleanup_channel_ids(modules)
        automatic_names = {
            key.replace("_", "-") for key, item in modules.items() if item["enabled"]
        }
        automatic_names.update({SC_COMPANION_CATEGORY_NAME, "SC Companion", "marketplace"})
        return channel.id in automatic_ids or channel.name in automatic_names

    def _schedule_shared_channel_recovery(
        self,
        guild_id: int,
        reason: str,
        *,
        deleted_channel_id: int | None = None,
        deleted_channel_name: str | None = None,
    ) -> None:
        running = self._shared_recovery_tasks.get(guild_id)
        if running is not None and not running.done():
            return
        self._shared_recovery_tasks[guild_id] = asyncio.create_task(
            self._recover_shared_channels(
                guild_id,
                reason,
                deleted_channel_id=deleted_channel_id,
                deleted_channel_name=deleted_channel_name,
            )
        )

    async def _recover_shared_channels(
        self,
        guild_id: int,
        reason: str,
        *,
        deleted_channel_id: int | None = None,
        deleted_channel_name: str | None = None,
    ) -> None:
        await asyncio.sleep(2)
        guild = self.get_guild(guild_id)
        if guild is None:
            return
        logging.warning("Recovering SC Companion channels in guild %s after %s", guild_id, reason)
        configured = await self.cache.guild_bot_settings(guild_id)
        if configured is not None and configured.get("channel_setup_mode") == "automatic":
            modules = normalize_module_settings(configured.get("modules"))
            automatic_ids = automatic_cleanup_channel_ids(modules)
            automatic_names = {
                key.replace("_", "-") for key, item in modules.items() if item["enabled"]
            }
            automatic_names.add("marketplace")
            if deleted_channel_id in automatic_ids or deleted_channel_name in automatic_names:
                # Restore the missing feature channel before the slower full setup
                # reconciliation. The minute safety scan will still repair any
                # unrelated configuration that changes during this pass.
                await self.ensure_automatic_module_channels(guild)
                await self.sync_guild_command_examples(guild)
                return
        await self.ensure_about_panel(guild)

    def _is_discord_bot_hub_channel(self, channel: discord.abc.GuildChannel) -> bool:
        # Peep owns the primary server's administration, membership, and support
        # workflows, but SC Companion owns the public command hub.  Treating the
        # hub as Peep-protected would undo an owner's channel moves and recreate
        # retired SC Companion channels.
        if self.settings.runtime_profile == "peep":
            return False
        if self.settings.discord_guild_id and channel.guild.id != self.settings.discord_guild_id:
            return False
        if channel.name == APPLICATION_REVIEW_CHANNEL_NAME:
            return False
        if channel.id == self.visitor_category_id or channel.id in self.visitor_channels.values():
            return True
        if isinstance(channel, discord.CategoryChannel):
            return channel.name.casefold() == VISITOR_CATEGORY_NAME.casefold()
        return bool(
            channel.category
            and channel.category.name.casefold() == VISITOR_CATEGORY_NAME.casefold()
        )

    def _schedule_hub_recovery(
        self,
        reason: str,
        audit_action: discord.AuditLogAction | None = None,
        target_id: int | None = None,
    ) -> None:
        if self.settings.runtime_profile == "peep":
            return
        self._hub_incident_count += 1
        self._hub_pending_incident = (reason, audit_action, target_id)
        if self._hub_recovery_task is not None and not self._hub_recovery_task.done():
            return
        self._hub_recovery_task = asyncio.create_task(self._recover_discord_bot_hub())

    async def _recover_discord_bot_hub(self) -> None:
        # Discord emits a burst of child deletion events when a category is removed.
        # Debouncing and a cooldown prevent a deletion loop from flooding Discord.
        wait_seconds = max(
            1.0,
            self._hub_last_recovery_monotonic + HUB_RECOVERY_COOLDOWN_SECONDS - time.monotonic(),
        )
        await asyncio.sleep(wait_seconds)
        reason, audit_action, target_id = self._hub_pending_incident or ("hub integrity check", None, None)
        incident_count = self._hub_incident_count
        self._hub_pending_incident = None
        self._hub_incident_count = 0
        logging.warning("Restoring protected Discord Bot Hub content after %s", reason)
        await self._restore_hub_components()
        self._hub_last_recovery_monotonic = time.monotonic()
        actor = await self._find_hub_incident_actor(audit_action, target_id)
        fields: dict[str, object] = {
            "Scope": VISITOR_CATEGORY_NAME,
            "Trigger": reason,
            "Events grouped": incident_count,
            "Actor": actor or "Unavailable (bot needs View Audit Log)",
            "Result": "Protected hub configuration and permanent messages restored",
        }
        await self.log_audit_event("Discord Bot Hub failsafe activated", fields, color=discord.Color.red())

    async def _restore_hub_components(self) -> None:
        await self._run_startup_step("restore Discord Bot Hub channels", self.ensure_visitor_access)
        await self._run_startup_step("restore membership applications", self.ensure_membership_applications)
        await self._run_startup_step("restore feedback forum", self.ensure_feedback_forum)
        await self._run_startup_step("restore command references", self.sync_commands_reference_message)
        await self._run_startup_step("restore command examples", self.sync_visitor_command_examples)
        await self._run_startup_step("restore Executive Hangar status", self.sync_exec_status_message)
        await self._run_startup_step("restore contested-zone timers", self.sync_cz_timers_message)
        await self._run_startup_step("refresh Bot Manager access", self.ensure_bot_manager_role)

    async def _find_hub_incident_actor(
        self,
        action: discord.AuditLogAction | None,
        target_id: int | None,
    ) -> str | None:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None or guild.me is None or not guild.me.guild_permissions.view_audit_log:
            return None
        try:
            async for entry in guild.audit_logs(limit=10, action=action):
                entry_target_id = getattr(entry.target, "id", None)
                if target_id is not None and entry_target_id not in (None, target_id):
                    continue
                return f"{entry.user} ({entry.user.id})"
        except (discord.Forbidden, discord.HTTPException):
            logging.info("Could not inspect the Discord audit log for a hub incident")
        return None

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if payload.guild_id != self.settings.discord_guild_id:
            return
        if not await self._is_protected_hub_message(payload.channel_id, payload.message_id):
            return
        self._schedule_hub_recovery(
            f"deleted permanent message {payload.message_id}",
            discord.AuditLogAction.message_delete,
            None,
        )

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        if payload.guild_id != self.settings.discord_guild_id:
            return
        for message_id in payload.message_ids:
            if await self._is_protected_hub_message(payload.channel_id, message_id):
                self._schedule_hub_recovery(
                    "bulk-deleted permanent hub messages",
                    discord.AuditLogAction.message_bulk_delete,
                    None,
                )
                return

    async def _is_protected_hub_message(self, channel_id: int, message_id: int) -> bool:
        if channel_id not in self.visitor_channels.values():
            return False
        keys = tuple(f"{prefix}:{channel_id}" for prefix in HUB_PERMANENT_MESSAGE_PREFIXES)
        for key in keys:
            stored = await self.cache.get(key)
            if stored == message_id or isinstance(stored, list) and message_id in stored:
                return True
        return False

    async def inspect_discord_bot_hub(self) -> list[str]:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None:
            return ["Configured Discord server is unavailable"]
        issues: list[str] = []
        category = guild.get_channel(self.visitor_category_id or 0)
        if not isinstance(category, discord.CategoryChannel) or category.name != VISITOR_CATEGORY_NAME:
            issues.append("Discord Bot Hub category is missing or renamed")
            category = discord.utils.find(lambda item: item.name == VISITOR_CATEGORY_NAME, guild.categories)

        roles: dict[str, discord.Role] = {}
        for role_name in HUB_PROTECTED_ROLE_NAMES:
            role = guild.get_role(self.hub_role_ids.get(role_name, 0))
            if role is None:
                role = discord.utils.find(lambda item: item.name == role_name, guild.roles)
            if role is None:
                issues.append(f"{role_name} role is missing")
            elif (
                role.permissions != _hub_role_permissions(role_name)
                or role.colour != discord.Colour.default()
                or role.hoist
                or role.mentionable
            ):
                issues.append(f"{role_name} role settings were changed")
                roles[role_name] = role
            else:
                roles[role_name] = role

        visitor_role = roles.get(VISITOR_ROLE_NAME)
        if (
            isinstance(category, discord.CategoryChannel)
            and visitor_role is not None
            and guild.me is not None
            and category.overwrites != _hub_category_overwrites(guild, visitor_role, guild.me)
        ):
            issues.append("Discord Bot Hub category permissions were changed")

        for name, channel_type in VISITOR_CHANNEL_SPECS.items():
            channel = guild.get_channel(self.visitor_channels.get(name, 0))
            expected_type = discord.ChannelType.voice if channel_type == "voice" else discord.ChannelType.text
            if channel is None or channel.name != name or channel.type != expected_type:
                issues.append(f"#{name} is missing, renamed, or has the wrong type")
            elif category is None or channel.category_id != category.id:
                issues.append(f"#{name} is outside Discord Bot Hub")
            elif not channel.permissions_synced:
                issues.append(f"#{name} permissions are not synchronized with Discord Bot Hub")
            elif isinstance(channel, discord.TextChannel) and channel.topic != VISITOR_CHANNEL_TOPICS.get(name):
                issues.append(f"#{name} topic was changed")

        forum = guild.get_channel(self.visitor_channels.get("feedback-and-issues", 0))
        if not isinstance(forum, discord.ForumChannel) or forum.name != "feedback-and-issues":
            issues.append("feedback-and-issues forum is missing or changed")
        elif category is None or forum.category_id != category.id:
            issues.append("feedback-and-issues is outside Discord Bot Hub")
        elif not forum.permissions_synced:
            issues.append("feedback-and-issues permissions are not synchronized with Discord Bot Hub")
        elif forum.topic != FEEDBACK_FORUM_TOPIC:
            issues.append("feedback-and-issues topic was changed")

        for channel_id in set(self.visitor_channels.values()):
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.abc.Messageable) or not hasattr(channel, "fetch_message"):
                continue
            for prefix in HUB_PERMANENT_MESSAGE_PREFIXES:
                stored = await self.cache.get(f"{prefix}:{channel_id}")
                message_ids = stored if isinstance(stored, list) else [stored] if isinstance(stored, int) else []
                for message_id in message_ids:
                    try:
                        await channel.fetch_message(message_id)
                    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                        issues.append(f"Permanent bot message {message_id} is missing from <#{channel_id}>")
        if isinstance(forum, discord.ForumChannel):
            template_id = await self.cache.get(f"{FEEDBACK_TEMPLATE_CACHE_PREFIX}:{forum.id}")
            if isinstance(template_id, int):
                try:
                    template = self.get_channel(template_id) or await self.fetch_channel(template_id)
                    if not isinstance(template, discord.Thread):
                        issues.append("Feedback example thread is missing")
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    issues.append("Feedback example thread is missing")
        return issues

    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        if payload.guild_id != self.settings.discord_guild_id:
            return
        if payload.parent_id == self.settings.trading_forum_channel_id:
            store = await self.cache.trade_store(payload.thread_id)
            if store is not None:
                await self.cache.update_trade_store_sync(
                    payload.thread_id,
                    content_hash=store.get("content_hash"),
                    last_synced_at=store.get("last_synced_at"),
                    last_error="The store forum post was deleted.",
                    active=False,
                )
        forum_id = self.visitor_channels.get("feedback-and-issues") or self.settings.feedback_forum_channel_id
        if forum_id != payload.parent_id:
            return
        stored = await self.cache.get(f"{FEEDBACK_TEMPLATE_CACHE_PREFIX}:{forum_id}")
        if stored == payload.thread_id:
            self._schedule_hub_recovery(
                f"deleted feedback template {payload.thread_id}",
                discord.AuditLogAction.thread_delete,
                payload.thread_id,
            )

    async def on_thread_create(self, thread: discord.Thread) -> None:
        central = self.primary_feedback_forum()
        is_public_source = (
            self.settings.runtime_profile == "public"
            or thread.guild.id not in {self.settings.discord_guild_id, self.settings.discord_support_guild_id}
        )
        if (
            is_public_source
            and isinstance(thread.parent, discord.ForumChannel)
            and thread.parent.name == "feedback-and-issues"
            and (central is None or thread.parent_id != central.id)
        ):
            # Discord can dispatch thread creation before the starter upload is
            # fully visible. Give the message payload a moment to settle, then
            # mirror the complete thread history.
            await asyncio.sleep(1)
            await self.mirror_feedback_thread(thread)

        forum_id = await self.marketplace_forum_id(thread.guild.id)
        if thread.parent_id == forum_id:
            await self.enrich_trading_post(thread)

    async def marketplace_forum_id(self, guild_id: int | None) -> int | None:
        if guild_id is None:
            return None
        configured = await self.cache.guild_bot_settings(guild_id)
        if configured is not None:
            modules = normalize_module_settings(configured.get("modules"))
            channel_id = modules["trade_tools"].get("resource_channel_id")
            if channel_id:
                return int(channel_id)
            if guild_id == self.settings.discord_guild_id:
                return self.settings.trading_forum_channel_id
            return None
        if guild_id == self.settings.discord_guild_id:
            return self.settings.trading_forum_channel_id
        return None

    async def ensure_trading_forum(self) -> None:
        channel_id = self.settings.trading_forum_channel_id
        if not channel_id:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logging.exception("Could not resolve trading forum %s", channel_id)
                return
        if not isinstance(channel, discord.ForumChannel):
            logging.error("TRADING_FORUM_CHANNEL_ID %s is not a Discord forum channel", channel_id)
            return
        await self.configure_marketplace_forum(channel, self.visitor_channels.get("trade-tools"))

    async def ensure_guild_marketplace(
        self,
        guild: discord.Guild,
        modules: dict[str, dict[str, object]],
    ) -> None:
        trade = modules.get("trade_tools")
        if not trade or not trade.get("enabled") or not trade.get("resource_channel_id"):
            return
        forum = guild.get_channel(int(trade["resource_channel_id"]))
        if not isinstance(forum, discord.ForumChannel):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                fetched = await self.fetch_channel(int(trade["resource_channel_id"]))
                forum = fetched if isinstance(fetched, discord.ForumChannel) else None
        if isinstance(forum, discord.ForumChannel):
            await self.configure_marketplace_forum(forum, int(trade["channel_id"]) if trade.get("channel_id") else None)

    async def sync_support_marketplace_store_guide(self, guild: discord.Guild) -> None:
        """Refresh only public-bot-owned store instructions in Peep's guide thread."""
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None:
            return
        trade = normalize_module_settings(configured.get("modules")).get("trade_tools")
        if not trade or not trade.get("enabled") or not trade.get("resource_channel_id"):
            return
        forum = guild.get_channel(int(trade["resource_channel_id"]))
        if not isinstance(forum, discord.ForumChannel):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                fetched = await self.fetch_channel(int(trade["resource_channel_id"]))
                forum = fetched if isinstance(fetched, discord.ForumChannel) else None
        if not isinstance(forum, discord.ForumChannel):
            return

        guide_cache_key = f"guild:{guild.id}:marketplace-guide"
        thread = None
        thread_id = await self.cache.get(guide_cache_key)
        if isinstance(thread_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                candidate = self.get_channel(thread_id) or await self.fetch_channel(thread_id)
                thread = candidate if isinstance(candidate, discord.Thread) else None
        if thread is None:
            thread = next(
                (candidate for candidate in forum.threads if candidate.name == "How to Use the Trading Forum"),
                None,
            )
        if thread is None:
            logging.warning("Could not find Peep marketplace guide thread in forum %s", forum.id)
            return

        command_channel_id = int(trade["channel_id"]) if trade.get("channel_id") else None
        await self.sync_marketplace_store_guide_message(
            thread,
            command_channel_id,
            f"guild:{guild.id}:marketplace-guide:public-store-instructions",
        )

    async def sync_marketplace_store_guide_message(
        self,
        thread: discord.Thread,
        command_channel_id: int | None,
        store_cache_key: str,
    ) -> None:
        """Update one canonical store guide and remove this bot's duplicate copies."""
        store_message_id = await self.cache.get(store_cache_key)
        store_message = None
        if isinstance(store_message_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                store_message = await thread.fetch_message(store_message_id)
        if store_message is not None and not _is_marketplace_store_guide_message(
            store_message,
            self.user.id if self.user is not None else None,
        ):
            store_message = None
        store_messages = []
        try:
            async for candidate in thread.history(limit=None, oldest_first=True):
                if _is_marketplace_store_guide_message(
                    candidate,
                    self.user.id if self.user is not None else None,
                ):
                    store_messages.append(candidate)
        except (discord.Forbidden, discord.HTTPException):
            logging.warning("Could not inspect marketplace store guides in thread %s", thread.id)
        if store_messages:
            store_message = min(store_messages, key=lambda candidate: candidate.id)
        store_embed = build_marketplace_store_guide_embed(command_channel_id)
        if store_message is None:
            store_message = await thread.send(
                embed=store_embed,
                file=discord.File(MARKETPLACE_SHEET_SAMPLE_PATH, filename=MARKETPLACE_SHEET_SAMPLE_FILENAME),
            )
        else:
            sample_image = discord.utils.get(store_message.attachments, filename=MARKETPLACE_SHEET_SAMPLE_FILENAME)
            if sample_image is None:
                await store_message.edit(
                    embed=store_embed,
                    attachments=[
                        discord.File(
                            MARKETPLACE_SHEET_SAMPLE_PATH,
                            filename=MARKETPLACE_SHEET_SAMPLE_FILENAME,
                        )
                    ],
                )
            elif not _message_embed_matches(store_message, store_embed, attachment=sample_image):
                await store_message.edit(embed=store_embed)
        await self.cache.set(store_cache_key, store_message.id, 315360000)
        duplicate_count = 0
        for duplicate in store_messages:
            if duplicate.id == store_message.id:
                continue
            try:
                # Thread history can yield PartialMessage objects, whose delete
                # method does not accept an audit-log reason.
                await duplicate.delete()
                duplicate_count += 1
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logging.warning("Could not remove duplicate marketplace store guide %s", duplicate.id)
        if not thread.flags.pinned:
            with suppress(discord.Forbidden, discord.HTTPException):
                await thread.edit(pinned=True, reason="Keep the marketplace guide visible")
        logging.info(
            "Checked marketplace store guide %s in guild %s thread %s; removed %s duplicate(s)",
            store_message.id,
            thread.guild.id,
            thread.id,
            duplicate_count,
        )

    async def configure_marketplace_forum(
        self,
        channel: discord.ForumChannel,
        command_channel_id: int | None = None,
        *,
        cache_namespace: str | None = None,
    ) -> None:
        required = (*TRADING_FORUM_TAGS, TRADING_STORE_TAG, TRADING_GUIDE_TAG)
        required_names = set(required)

        def desired_tags(forum: discord.ForumChannel) -> list[discord.ForumTag]:
            existing = {tag.name.upper() for tag in forum.available_tags}
            tags = list(forum.available_tags)
            for name in required:
                if name not in existing:
                    tags.append(discord.ForumTag(name=name, moderated=name in {TRADING_STORE_TAG, TRADING_GUIDE_TAG}))
            if len(tags) > 20:
                tags = [tag for tag in tags if tag.name.upper() in required_names] + [
                    tag for tag in tags if tag.name.upper() not in required_names
                ][:15]
            return tags

        # Discord has occasionally accepted a combined forum edit while dropping
        # available_tags. Save tags on their own, fetch the channel again, and retry
        # once so automatic setup is self-healing instead of looking complete while
        # the forum's required marketplace tags are still absent.
        for attempt in range(2):
            missing = required_names - {tag.name.upper() for tag in channel.available_tags}
            if not missing:
                break
            await channel.edit(
                available_tags=desired_tags(channel),
                reason="Create the SC Companion marketplace tags",
            )
            fetched = await self.fetch_channel(channel.id)
            if isinstance(fetched, discord.ForumChannel):
                channel = fetched
        missing = required_names - {tag.name.upper() for tag in channel.available_tags}
        if missing:
            raise RuntimeError(
                f"Discord did not save marketplace tags in guild {channel.guild.id}: {', '.join(sorted(missing))}"
            )

        if channel.topic != TRADING_FORUM_TOPIC or not channel.flags.require_tag:
            edited_channel = await channel.edit(
                topic=TRADING_FORUM_TOPIC,
                require_tag=True,
                reason="Configure the in-game item trading forum",
            )
            if isinstance(edited_channel, discord.ForumChannel):
                channel = edited_channel
        guide_tag = discord.utils.find(
            lambda tag: tag.name.casefold() == TRADING_GUIDE_TAG.casefold(), channel.available_tags
        )
        namespace_suffix = f":{cache_namespace}" if cache_namespace else ""
        cache_key = f"guild:{channel.guild.id}:marketplace-guide{namespace_suffix}"
        thread_id = await self.cache.get(cache_key)
        thread = None
        if isinstance(thread_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                candidate = self.get_channel(thread_id) or await self.fetch_channel(thread_id)
                thread = candidate if isinstance(candidate, discord.Thread) else None
        if thread is None and self.user is not None:
            thread = next(
                (
                    candidate for candidate in channel.threads
                    if candidate.name == "How to Use the Trading Forum"
                    and candidate.owner_id == self.user.id
                ),
                None,
            )
        embed = build_marketplace_guide_embed(command_channel_id, channel.id)
        if thread is None:
            created = await channel.create_thread(
                name="How to Use the Trading Forum",
                embed=embed,
                applied_tags=[guide_tag] if guide_tag else [],
                reason="Create the SC Companion marketplace guide",
            )
            thread = created.thread
            await self.cache.set(cache_key, thread.id, 315360000)
        else:
            if thread.archived:
                await thread.edit(archived=False, reason="Refresh the marketplace guide")
            if thread.name != "How to Use the Trading Forum" or guide_tag not in thread.applied_tags:
                await thread.edit(
                    name="How to Use the Trading Forum",
                    applied_tags=[guide_tag] if guide_tag else thread.applied_tags,
                    reason="Refresh the marketplace guide",
                )
            starter = await thread.fetch_message(thread.id)
            if not _message_embed_matches(starter, embed):
                await starter.edit(embed=embed)
        await self.sync_marketplace_store_guide_message(
            thread,
            command_channel_id,
            f"{cache_key}:store-instructions",
        )

    async def enrich_trading_post(self, thread: discord.Thread) -> None:
        if self.user is not None and thread.owner_id == self.user.id:
            return
        if any(tag.name.casefold() in {TRADING_GUIDE_TAG.casefold(), TRADING_STORE_TAG.casefold()} for tag in thread.applied_tags):
            return
        selected = [tag.name.upper() for tag in thread.applied_tags if tag.name.upper() in TRADING_FORUM_TAGS]
        if len(selected) != 1:
            await thread.send(
                "Please select exactly one listing type: **WTS** (want to sell), **WTB** (want to buy), or **WTT** (want to trade)."
            )
            return
        item_query = re.sub(r"^\s*(?:WTS|WTB|WTT)\s*[-:|]?\s*", "", thread.name, flags=re.IGNORECASE).strip()
        try:
            item = await self.sources.lookup_trade_item(item_query)
        except Exception:
            logging.exception("Could not enrich trading post %s", thread.id)
            await thread.send("I couldn't load item details right now. Your listing is still available; please try again later.")
            return
        if item is None:
            await thread.send(
                f"I couldn't match **{item_query or thread.name}** to the current Star Citizen item catalog. "
                "Use the item's exact in-game name as the post title."
            )
            return
        seller_terms = None
        try:
            starter = await thread.fetch_message(thread.id)
            seller_terms = _trade_seller_terms(starter.content)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logging.exception("Could not read starter message for trading post %s", thread.id)
        await thread.send(embed=build_trading_item_embed(item, selected[0], seller_terms))

    async def protected_attachment_file(self, attachment: discord.Attachment) -> discord.File:
        if attachment.size > self.settings.max_upload_bytes:
            raise MalwareRejected()
        data = await attachment.read(use_cached=True)
        if len(data) > self.settings.max_upload_bytes:
            raise MalwareRejected()
        await self.malware.check_upload(data)
        return discord.File(io.BytesIO(data), filename=attachment.filename)

    async def fetch_trade_store_inventory(self, sheet_url: str) -> ParsedStoreInventory:
        export_url = google_sheet_csv_url(sheet_url)
        timeout = aiohttp.ClientTimeout(total=max(15, self.settings.http_timeout_seconds))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(export_url, headers={"Accept": "text/csv"}) as response:
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    data.extend(chunk)
                    if len(data) > MAX_STORE_SHEET_BYTES:
                        raise ValueError("The Google Sheet is larger than the 2 MB store limit.")
                await self.malware.check_upload(bytes(data))
                return parse_store_inventory_csv(bytes(data))

    async def sync_trade_store(self, store: dict, force: bool = False) -> tuple[bool, str]:
        thread_id = int(store["thread_id"])
        if store.get("source_type") == "inventory_workbook":
            return False, "Uploaded inventory workbooks are snapshots. Upload a new workbook to publish updated inventory."
        try:
            inventory = await self.fetch_trade_store_inventory(str(store["sheet_url"]))
            now = int(discord.utils.utcnow().timestamp())
            changed = inventory.content_hash != store.get("content_hash")
            if changed or force:
                channel = self.get_channel(thread_id) or await self.fetch_channel(thread_id)
                if not isinstance(channel, discord.Thread):
                    raise RuntimeError("The store forum post no longer exists.")
                message = await channel.fetch_message(int(store["message_id"]))
                await message.edit(
                    content=build_trade_store_content(store),
                    embed=build_trade_store_embed(store, inventory.items, now),
                    allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
                )
            await self.cache.update_trade_store_sync(
                thread_id,
                content_hash=inventory.content_hash,
                last_synced_at=now,
                last_error=None,
            )
            return True, f"Synchronized {len(inventory.items)} inventory item(s)."
        except (discord.NotFound, discord.Forbidden):
            await self.cache.update_trade_store_sync(
                thread_id,
                content_hash=store.get("content_hash"),
                last_synced_at=store.get("last_synced_at"),
                last_error="The store forum post is missing or inaccessible.",
                active=False,
            )
            return False, "The store forum post is missing or inaccessible."
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            await self.cache.update_trade_store_sync(
                thread_id,
                content_hash=store.get("content_hash"),
                last_synced_at=store.get("last_synced_at"),
                last_error=message[:500],
            )
            logging.warning("Store sync failed for thread %s: %s", thread_id, message)
            return False, message[:500]

    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> None:
        # Channel order is intentionally owner-controlled. Only recover settings
        # that affect the Hub's identity, placement, instructions, or access.
        protected_settings_changed = any(
            getattr(before, attribute, None) != getattr(after, attribute, None)
            for attribute in ("name", "category_id", "topic", "overwrites")
        )
        if protected_settings_changed and (
            self._is_discord_bot_hub_channel(before) or self._is_discord_bot_hub_channel(after)
        ):
            self._schedule_hub_recovery(
                f"modified channel {before.name}", discord.AuditLogAction.channel_update, after.id
            )
        elif protected_settings_changed and (
            await self._is_shared_setup_channel(before) or await self._is_shared_setup_channel(after)
        ):
            self._schedule_shared_channel_recovery(after.guild.id, f"modified #{before.name}")

    async def on_guild_role_create(self, role: discord.Role) -> None:
        return

    async def on_guild_role_delete(self, role: discord.Role) -> None:
        if role.name in HUB_PROTECTED_ROLE_NAMES or role.id in self.hub_role_ids.values():
            self._schedule_hub_recovery(
                f"deleted protected role {role.name}", discord.AuditLogAction.role_delete, role.id
            )

    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        changes = []
        if before.name != after.name:
            changes.append(f"Name: `{before.name}` → `{after.name}`")
        if before.permissions != after.permissions:
            changes.append("Permissions changed")
        if before.color != after.color:
            changes.append(f"Color: `{before.color}` → `{after.color}`")
        if (
            before.name in HUB_PROTECTED_ROLE_NAMES
            or after.name in HUB_PROTECTED_ROLE_NAMES
            or after.id in self.hub_role_ids.values()
        ):
            self._schedule_hub_recovery(
                f"modified protected role {before.name}", discord.AuditLogAction.role_update, after.id
            )

    def allowed_command_channel_ids(self, command_name: str) -> set[int]:
        visitor_name = VISITOR_COMMAND_CHANNELS.get(command_name)
        visitor_id = self.visitor_channels.get(visitor_name or "")
        if visitor_id:
            return {visitor_id}
        configured = _allowed_command_channel_id(self, command_name)
        return {configured} if configured else set()

    async def ensure_visitor_access(self) -> None:
        async with self._visitor_access_lock:
            await self._ensure_visitor_access()

    async def _ensure_visitor_access(self) -> None:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None:
            logging.error("Could not resolve the configured guild for Visitor onboarding")
            return
        me = guild.me
        if me is None or not me.guild_permissions.manage_roles or not me.guild_permissions.manage_channels:
            logging.error("Bot requires Manage Roles and Manage Channels to provision Visitor access")
            return

        role = guild.get_role(self.hub_role_ids.get(VISITOR_ROLE_NAME, 0))
        if role is None:
            role = discord.utils.find(lambda item: item.name.casefold() == VISITOR_ROLE_NAME.casefold(), guild.roles)
        expected_role_permissions = _hub_role_permissions(VISITOR_ROLE_NAME)
        if role is None:
            role = await guild.create_role(
                name=VISITOR_ROLE_NAME,
                permissions=expected_role_permissions,
                reason="Website Visitor onboarding",
            )
        elif (
            role.name != VISITOR_ROLE_NAME
            or role.permissions != expected_role_permissions
            or role.colour != discord.Colour.default()
            or role.hoist
            or role.mentionable
        ):
            await role.edit(
                name=VISITOR_ROLE_NAME,
                permissions=expected_role_permissions,
                colour=discord.Colour.default(),
                hoist=False,
                mentionable=False,
                reason="Restore Discord Bot Hub role settings",
            )
        self.hub_role_ids[VISITOR_ROLE_NAME] = role.id

        category = guild.get_channel(self.visitor_category_id or 0)
        if not isinstance(category, discord.CategoryChannel):
            category = discord.utils.find(
                lambda item: item.name.casefold() == VISITOR_CATEGORY_NAME.casefold()
                or item.name.casefold() in {name.casefold() for name in LEGACY_VISITOR_CATEGORY_NAMES},
                guild.categories,
            )
        category_overwrites = _hub_category_overwrites(guild, role, me)
        if category is None:
            category = await guild.create_category(
                VISITOR_CATEGORY_NAME,
                overwrites=category_overwrites,
                reason="Create isolated Visitor bot access",
            )
        elif category.name != VISITOR_CATEGORY_NAME or category.overwrites != category_overwrites:
            await category.edit(
                name=VISITOR_CATEGORY_NAME,
                overwrites=category_overwrites,
                reason="Restore Discord Bot Hub category settings",
            )
        self.visitor_category_id = category.id

        await self._remove_legacy_visitor_categories(guild, category)
        await self._delete_replaced_visitor_channels(guild, category)

        about = discord.utils.find(lambda item: item.name == "about-the-bot", guild.text_channels)
        if isinstance(about, discord.TextChannel):
            if about.category_id != category.id or not about.permissions_synced:
                await about.edit(
                    category=category,
                    sync_permissions=True,
                    reason="Move the bot information page into Discord Bot Hub",
                )
            self.visitor_channels["about-the-bot"] = about.id

        for name, channel_type in VISITOR_CHANNEL_SPECS.items():
            existing = guild.get_channel(self.visitor_channels.get(name, 0))
            expected_type = discord.ChannelType.voice if channel_type == "voice" else discord.ChannelType.text
            if existing is None or existing.type != expected_type:
                existing = discord.utils.find(
                    lambda item: item.name == name and item.type == expected_type, category.channels
                )
            if existing is None:
                if channel_type == "voice":
                    existing = await guild.create_voice_channel(name, category=category, reason="Visitor access channel")
                else:
                    existing = await guild.create_text_channel(
                        name,
                        category=category,
                        topic=VISITOR_CHANNEL_TOPICS.get(name),
                        reason="Visitor bot channel",
                    )
            elif (
                existing.name != name
                or existing.category_id != category.id
                or not existing.permissions_synced
                or isinstance(existing, discord.TextChannel)
                and existing.topic != VISITOR_CHANNEL_TOPICS.get(name)
            ):
                changes = {
                    "name": name,
                    "category": category,
                    "sync_permissions": True,
                    "reason": "Restore Discord Bot Hub channel settings",
                }
                if isinstance(existing, discord.TextChannel):
                    changes["topic"] = VISITOR_CHANNEL_TOPICS.get(name)
                await existing.edit(**changes)
            self.visitor_channels[name] = existing.id

        feedback = discord.utils.find(lambda item: item.name == "feedback-and-issues", category.channels)
        if feedback is None:
            feedback = self.get_channel(self.settings.feedback_forum_channel_id or 0)
        if isinstance(feedback, discord.ForumChannel) and (
            feedback.name != "feedback-and-issues"
            or feedback.category_id != category.id
            or feedback.topic != FEEDBACK_FORUM_TOPIC
            or not feedback.permissions_synced
        ):
            await feedback.edit(
                name="feedback-and-issues",
                category=category,
                topic=FEEDBACK_FORUM_TOPIC,
                sync_permissions=True,
                reason="Move feedback forum into Visitor hub",
            )
            self.visitor_channels["feedback-and-issues"] = feedback.id

        await self.remove_legacy_star_citizen_bot_channels(guild)

        for removed_name in VISITOR_REMOVED_CHANNEL_NAMES:
            for removed_channel in list(guild.text_channels):
                if removed_channel.name == removed_name:
                    await removed_channel.delete(
                        reason="Consolidate Discord Bot Hub information into about-the-bot"
                    )
            self.visitor_channels.pop(removed_name, None)

        allowed_ids = {category.id, *self.visitor_channels.values()}
        if isinstance(feedback, discord.ForumChannel):
            allowed_ids.add(feedback.id)
        for channel in guild.channels:
            if channel.id in allowed_ids:
                continue
            current_overwrite = channel.overwrites_for(role)
            overwrite = discord.PermissionOverwrite.from_pair(*current_overwrite.pair())
            if overwrite.view_channel is not False:
                overwrite.view_channel = False
                await channel.set_permissions(role, overwrite=overwrite, reason="Isolate Visitor access")

        welcome = self.get_channel(self.visitor_channels.get("about-the-bot", 0))
        if isinstance(welcome, discord.TextChannel):
            await self.sync_visitor_welcome(welcome, role)

    async def _delete_replaced_visitor_channels(
        self,
        guild: discord.Guild,
        active_category: discord.CategoryChannel,
    ) -> None:
        replaced_by_id = {
            channel.id: channel for channel in active_category.channels
            if channel.name in VISITOR_ARCHIVE_CHANNEL_NAMES
        }
        for name in VISITOR_CHANNEL_SPECS:
            matches = sorted(
                (channel for channel in active_category.channels if channel.name == name),
                key=lambda channel: channel.id,
            )
            for duplicate in matches[1:]:
                replaced_by_id[duplicate.id] = duplicate
        archive = discord.utils.find(
            lambda item: item.name.casefold() == REMOVED_VISITOR_ARCHIVE_CATEGORY_NAME.casefold(),
            guild.categories,
        )
        for channel in replaced_by_id.values():
            await channel.delete(reason="Remove replaced SC Companion Hub channel")
        if archive is not None:
            for channel in list(archive.channels):
                await channel.delete(reason="Permanently remove Bot Hub Archive contents")
            await archive.delete(reason="Permanently remove Bot Hub Archive")

    async def remove_legacy_star_citizen_bot_channels(
        self,
        guild: discord.Guild,
    ) -> None:
        star_citizen = discord.utils.find(
            lambda item: item.name.casefold() == "star citizen",
            guild.categories,
        )
        if star_citizen is None:
            return
        managed_ids = {
            INVENTORY_CHANNEL_ID,
            *self.settings.command_channel_ids.values(),
        }
        for channel_id in (
            self.settings.commands_channel_id,
            self.settings.exec_status_channel_id,
            self.settings.cz_timers_channel_id,
        ):
            if channel_id:
                managed_ids.add(channel_id)
        visitor_ids = set(self.visitor_channels.values())
        for channel in list(star_citizen.text_channels):
            if channel.id not in managed_ids or channel.id in visitor_ids:
                continue
            await channel.delete(reason="Consolidate bot commands into Discord Bot Hub")
            logging.info("Deleted legacy Star Citizen bot channel %s (%s)", channel.name, channel.id)

    async def _remove_legacy_visitor_categories(
        self,
        guild: discord.Guild,
        destination: discord.CategoryChannel,
    ) -> None:
        legacy_categories = [
            category
            for category in guild.categories
            if category.id != destination.id
            and category.name.casefold() in {name.casefold() for name in LEGACY_VISITOR_CATEGORY_NAMES}
        ]
        for legacy in legacy_categories:
            for channel in list(legacy.channels):
                destination_match = discord.utils.find(
                    lambda item: item.name == channel.name and item.type == channel.type,
                    destination.channels,
                )
                if channel.name in VISITOR_CHANNEL_SPECS and destination_match is not None:
                    await channel.delete(reason="Remove duplicate channel from legacy Visitor Bot Hub")
                else:
                    await channel.edit(
                        category=destination,
                        sync_permissions=True,
                        reason="Move channel into renamed Discord Bot Hub",
                    )
            await legacy.delete(reason="Remove replaced Visitor Bot Hub category")

    async def sync_visitor_welcome(self, channel: discord.TextChannel, role: discord.Role) -> None:
        cache_key = f"discord:visitor-welcome:{channel.id}"
        embed = discord.Embed(
            title="Welcome to the Star Citizen Companion Bot Hub",
            description=(
                f"Members joining through the website receive the {role.mention} role. "
                "Use the topic channels for public bot commands, general-chat for conversation, "
                "and feedback-and-issues for website reports. Administrative tools are not available here."
            ),
            color=discord.Color.from_rgb(54, 188, 232),
        )
        embed.add_field(name="Getting started", value="Open a topic channel and type `/` to see the available commands.", inline=False)
        embed.add_field(name="Website", value="https://sccompanion.org", inline=False)
        await self._sync_singleton_embed(
            channel,
            cache_key,
            embed,
            history_limit=250,
        )

    async def ensure_membership_applications(self) -> None:
        """Serialize startup and recovery provisioning to prevent duplicate channels/messages."""
        async with self._membership_application_lock:
            await self._ensure_membership_applications()

    async def _ensure_membership_applications(self) -> None:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        category = guild.get_channel(self.visitor_category_id or 0) if guild else None
        if guild is None or guild.me is None or not isinstance(category, discord.CategoryChannel):
            logging.error("Could not resolve the Discord Bot Hub for membership applications")
            return

        member_role = guild.get_role(MEMBER_ROLE_ID)
        if member_role is None:
            logging.error(
                "Existing membership role %s (%s) is missing; application provisioning stopped",
                MEMBER_ROLE_NAME,
                MEMBER_ROLE_ID,
            )
            return

        application_channel = guild.get_channel(self.visitor_channels.get("member-applications", 0))
        if not isinstance(application_channel, discord.TextChannel):
            logging.error("Could not resolve the public membership application channel")
            return
        public_overwrite = application_channel.overwrites_for(guild.default_role)
        public_overwrite.send_messages = False
        public_overwrite.create_public_threads = False
        await application_channel.set_permissions(
            guild.default_role,
            overwrite=public_overwrite,
            reason="Keep the membership application panel read-only",
        )
        visitor_role = discord.utils.find(
            lambda role: role.name.casefold() == VISITOR_ROLE_NAME.casefold(), guild.roles
        )
        if visitor_role:
            visitor_overwrite = application_channel.overwrites_for(visitor_role)
            visitor_overwrite.send_messages = False
            visitor_overwrite.create_public_threads = False
            await application_channel.set_permissions(
                visitor_role,
                overwrite=visitor_overwrite,
                reason="Keep the Visitor membership application panel read-only",
            )

        owner = guild.owner
        if owner is None:
            logging.error("Could not resolve the server owner for application reviews")
            return
        review_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            owner: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                embed_links=True, manage_messages=True,
            ),
        }
        if visitor_role:
            review_overwrites[visitor_role] = discord.PermissionOverwrite(view_channel=False)
        audit_category = guild.get_channel(AUDIT_LOG_CATEGORY_ID)
        if not isinstance(audit_category, discord.CategoryChannel):
            audit_category = discord.utils.find(
                lambda item: item.name.casefold() == AUDIT_LOG_CATEGORY_NAME.casefold(),
                guild.categories,
            )
        if not isinstance(audit_category, discord.CategoryChannel):
            logging.error("Could not resolve the audit log category for membership application reviews")
            return
        review_channel = discord.utils.find(
            lambda channel: channel.name == APPLICATION_REVIEW_CHANNEL_NAME,
            guild.text_channels,
        )
        if review_channel is None:
            review_channel = await guild.create_text_channel(
                APPLICATION_REVIEW_CHANNEL_NAME,
                category=audit_category,
                overwrites=review_overwrites,
                topic="Private membership application queue — server owner review only.",
                reason="Create private membership application review queue",
            )
        elif review_channel.category_id != audit_category.id or review_channel.overwrites != review_overwrites:
            await review_channel.edit(
                category=audit_category,
                overwrites=review_overwrites,
                sync_permissions=False,
                reason="Restore owner-only membership application reviews",
            )
        self.application_review_channel_id = review_channel.id

        cache_key = f"discord:membership-application-panel:{application_channel.id}"
        message_id = await self.cache.get(cache_key)
        panel = discord.Embed(
            title="Apply for Community Membership",
            description=(
                "Visitors can apply here to join the main Discord community as a member. "
                "Your answers and Discord identity will be sent privately to the server owner for review."
            ),
            color=discord.Color.from_rgb(54, 188, 232),
        )
        panel.add_field(name="1", value="Do you want to become a member of the community?", inline=False)
        panel.add_field(name="2", value="Will you follow the rules in place?", inline=False)
        panel.add_field(name="3", value="What is your RSI Handle?", inline=False)
        panel.add_field(name="4", value="What Star Citizen organizations are you a part of?", inline=False)
        panel.set_footer(text="Select Apply for Membership to begin. Your answers are private.")
        message = None
        if isinstance(message_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await application_channel.fetch_message(message_id)
        if message:
            await message.edit(embed=panel, view=MembershipApplicationPanelView())
        else:
            message = await application_channel.send(embed=panel, view=MembershipApplicationPanelView())
            await self.cache.set(cache_key, message.id, 315360000)

    async def submit_membership_application(
        self,
        interaction: discord.Interaction,
        rsi_handle: str,
        organizations: str,
    ) -> None:
        guild = interaction.guild
        applicant = interaction.user
        if guild is None or not isinstance(applicant, discord.Member):
            await interaction.response.send_message("This application is unavailable.", ephemeral=True)
            return
        pending_key = f"{APPLICATION_PENDING_CACHE_PREFIX}:{guild.id}:{applicant.id}"
        if await self.cache.get(pending_key):
            await interaction.response.send_message(
                embed=discord.Embed(
                    title="Application already pending",
                    description="Your application is already waiting for the server owner to review it.",
                    color=discord.Color.gold(),
                ),
                ephemeral=True,
            )
            return
        review_channel = guild.get_channel(self.application_review_channel_id or 0)
        if not isinstance(review_channel, discord.TextChannel):
            await interaction.response.send_message(
                embed=discord.Embed(title="Application unavailable", description="Please try again later.", color=discord.Color.red()),
                ephemeral=True,
            )
            return
        review_embed = discord.Embed(
            title="New Membership Application",
            description=f"{applicant.mention} has submitted a membership application.",
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow(),
        )
        review_embed.add_field(name="Applicant", value=f"{applicant} (`{applicant.id}`)", inline=False)
        review_embed.add_field(name="Applicant ID", value=str(applicant.id), inline=False)
        review_embed.add_field(name="1. Become a community member?", value="Yes", inline=False)
        review_embed.add_field(name="2. Follow the rules?", value="Yes", inline=False)
        safe_rsi_handle = discord.utils.escape_markdown(discord.utils.escape_mentions(rsi_handle))
        review_embed.add_field(name="3. RSI Handle", value=safe_rsi_handle, inline=False)
        safe_organizations = discord.utils.escape_markdown(discord.utils.escape_mentions(organizations))
        review_embed.add_field(name="4. Organizations", value=safe_organizations, inline=False)
        review_embed.set_thumbnail(url=applicant.display_avatar.url)
        review_message = await review_channel.send(embed=review_embed, view=MembershipReviewView())
        await self.cache.set(pending_key, review_message.id, 315360000)
        await interaction.response.send_message(
            embed=discord.Embed(
                title="Application submitted",
                description="Your application was sent privately to the server owner for review.",
                color=discord.Color.green(),
            ),
            ephemeral=True,
        )

    async def review_membership_application(self, interaction: discord.Interaction, approved: bool) -> None:
        guild = interaction.guild
        if guild is None or interaction.user.id != guild.owner_id:
            await interaction.response.send_message("Only the server owner can review applications.", ephemeral=True)
            return
        message = interaction.message
        embed = message.embeds[0] if message and message.embeds else None
        applicant_id_text = next(
            (field.value for field in embed.fields if field.name == "Applicant ID"), None
        ) if embed else None
        if not applicant_id_text or not str(applicant_id_text).isdigit():
            await interaction.response.send_message("The applicant could not be identified.", ephemeral=True)
            return
        applicant_id = int(applicant_id_text)
        applicant = guild.get_member(applicant_id)
        if applicant is None:
            await interaction.response.send_message("That applicant is no longer in the server.", ephemeral=True)
            return

        if approved:
            member_role = guild.get_role(MEMBER_ROLE_ID)
            visitor_role = discord.utils.find(
                lambda role: role.name.casefold() == VISITOR_ROLE_NAME.casefold(), guild.roles
            )
            if member_role is None:
                await interaction.response.send_message("The existing Members role is missing.", ephemeral=True)
                return
            updated_roles = [role for role in applicant.roles if role != visitor_role and not role.is_default()]
            if member_role not in updated_roles:
                updated_roles.append(member_role)
            await applicant.edit(roles=updated_roles, reason=f"Membership application approved by {interaction.user}")

        await self.cache.delete(f"{APPLICATION_PENDING_CACHE_PREFIX}:{guild.id}:{applicant_id}")
        result = "Approved" if approved else "Denied"
        embed.color = discord.Color.green() if approved else discord.Color.red()
        embed.title = f"Membership Application — {result}"
        embed.add_field(name="Reviewed by", value=interaction.user.mention, inline=False)
        await interaction.response.edit_message(embed=embed, view=None)
        with suppress(discord.Forbidden, discord.HTTPException):
            await applicant.send(
                f"Your membership application for **{guild.name}** was {result.lower()}."
            )

    async def process_reputation_submission(
        self,
        *,
        guild_id: int,
        applicant_id: int,
        channel_id: int,
        reviewer_role_id: int,
        giver: str,
        level: str,
        attachment: discord.Attachment,
    ) -> None:
        """Post a screenshot-backed application to the private reviewer queue."""
        guild = self.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if guild is None or not isinstance(channel, discord.TextChannel):
            return
        settings = await self.cache.get(f"guild:{guild_id}:reputation-settings") or {}
        if (not settings.get("enabled") or settings.get("submission_channel_id") != channel_id
                or settings.get("reviewer_role_id") != reviewer_role_id
                or not _private_feature_queue(guild, channel, reviewer_role_id)):
            return
        try:
            if attachment.size > self.settings.max_upload_bytes:
                raise MalwareRejected()
            image_bytes = await attachment.read(use_cached=True)
            if len(image_bytes) > self.settings.max_upload_bytes:
                raise MalwareRejected()
            await self.malware.check_upload(image_bytes)
        except (MalwareRejected, MalwareUnavailable) as exc:
            logging.warning("Reputation attachment blocked: %s", exc)
            await self.notify_reputation_applicant(applicant_id, "Your reputation evidence could not be scanned safely. Please submit a new screenshot.")
            return
        except (discord.HTTPException, OSError):
            await self.notify_reputation_applicant(applicant_id, "Your reputation screenshot could not be downloaded. Please retry.")
            return
        file = discord.File(
            io.BytesIO(image_bytes),
            filename=attachment.filename or "reputation-proof.png",
        ) if image_bytes else None
        embed = discord.Embed(
            title="Reputation progress application",
            description="Waiting for a reputation reviewer.",
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Applicant", value=f"<@{applicant_id}>", inline=False)
        embed.add_field(name="Reputation giver", value=giver, inline=True)
        embed.add_field(name="Current level", value=level, inline=True)
        embed.add_field(
            name="Review",
            value="Pending reviewer decision.",
            inline=False,
        )
        if file is not None:
            embed.set_image(url=f"attachment://{file.filename}")
        send_options = {
            "content": f"<@&{reviewer_role_id}>",
            "embed": embed,
            "view": ReputationApplicationReviewView(),
            "allowed_mentions": discord.AllowedMentions(roles=True, users=False, everyone=False),
        }
        if file is not None:
            send_options["file"] = file
        # Permissions or settings may have changed while the upload was scanned.
        settings = await self.cache.get(f"guild:{guild_id}:reputation-settings") or {}
        try:
            current = await guild.fetch_channel(channel_id)
        except discord.HTTPException:
            return
        if (not settings.get("enabled") or settings.get("submission_channel_id") != channel_id
                or settings.get("reviewer_role_id") != reviewer_role_id
                or not _private_feature_queue(guild, current, reviewer_role_id)):
            return
        message = await current.send(**send_options)
        logging.info("Reputation application queued for manual review in guild %s", guild_id)

    async def notify_reputation_applicant(self, applicant_id: int, text: str) -> None:
        user = self.get_user(applicant_id)
        if user is None:
            with suppress(discord.NotFound, discord.HTTPException):
                user = await self.fetch_user(applicant_id)
        if user is None:
            return
        with suppress(discord.Forbidden, discord.HTTPException):
            await user.send(text)

    async def review_reputation_application(
        self, interaction: discord.Interaction, approved: bool
    ) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("This review is only available in the server.", ephemeral=True)
            return
        settings = await self.cache.get(f"guild:{guild.id}:reputation-settings") or {}
        reviewer_role_id = settings.get("reviewer_role_id")
        can_review = (
            interaction.user.id == guild.owner_id
            or interaction.user.guild_permissions.manage_guild
            or bool(reviewer_role_id and any(role.id == int(reviewer_role_id) for role in interaction.user.roles))
        )
        if not can_review:
            await interaction.response.send_message(
                "Only the configured reputation reviewer role can review this application.", ephemeral=True
            )
            return
        message = interaction.message
        embed = message.embeds[0] if message and message.embeds else None
        fields = {field.name: field.value for field in embed.fields} if embed else {}
        applicant_match = re.fullmatch(r"<@(\d+)>", fields.get("Applicant", ""))
        giver = fields.get("Reputation giver", "").strip()
        level = fields.get("Current level", "").strip()
        if embed is None or applicant_match is None or not giver or not level:
            await interaction.response.send_message("This application has invalid review details.", ephemeral=True)
            return
        member = guild.get_member(int(applicant_match.group(1)))
        if member is None:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                member = await guild.fetch_member(int(applicant_match.group(1)))
        if member is None:
            await interaction.response.send_message("The applicant is no longer in this server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        if approved:
            await self.cache.save_reputation_progress(
                guild.id, member.id, giver, level, interaction.user.id
            )
        status = "Approved" if approved else "Denied"
        embed.color = discord.Color.green() if approved else discord.Color.red()
        for index, field in enumerate(embed.fields):
            if field.name == "Review":
                embed.remove_field(index)
                break
        embed.add_field(name="Review", value=f"{status} by {interaction.user.mention}", inline=False)
        if approved:
            embed.add_field(name="Saved progress", value=f"{giver} — {level}", inline=False)
        await message.edit(embed=embed, view=None)
        await interaction.followup.send(f"Application {status.lower()}.", ephemeral=True)
        await self.notify_reputation_applicant(
            member.id,
            f"{'✅' if approved else '❌'} Your **{giver} — {level}** reputation submission "
            f"was {status.lower()} by a reviewer in **{guild.name}**.",
        )

    async def _publish_public_feature_panel(
        self, guild: discord.Guild, channel: discord.TextChannel, cache_suffix: str,
        embed: discord.Embed, view: discord.ui.View | None = None,
    ) -> None:
        key = f"guild:{guild.id}:{cache_suffix}"
        saved = await self.cache.get(key)
        message = None
        if saved:
            try:
                message = await channel.fetch_message(int(saved))
            except discord.NotFound:
                pass
        if message is not None and (self.user is None or message.author.id != self.user.id):
            message = None
        if message is None:
            message = await channel.send(embed=embed, view=view)
            await self.cache.set(key, message.id, 315360000)
        elif not _message_embed_matches(message, embed) or (view is not None and not message.components):
            await message.edit(embed=embed, view=view)

    async def _special_category(self, guild: discord.Guild, key: str, name: str) -> discord.CategoryChannel:
        saved = await self.cache.get(key)
        category = guild.get_channel(int(saved)) if saved else None
        if not isinstance(category, discord.CategoryChannel):
            category = await guild.create_category(name, reason="SC Companion optional feature setup")
            await self.cache.set(key, category.id, 315360000)
        return category

    async def ensure_public_award_channels(self, guild: discord.Guild, *, create_missing: bool) -> None:
        if self.settings.runtime_profile != "public" or guild.me is None:
            return
        settings = await self.cache.award_settings(guild.id)
        if not settings["enabled"]:
            return
        key = f"guild:{guild.id}:award-channel-settings"
        channels = await self.cache.get(key) or {}
        panel = guild.get_channel(int(channels.get("panel_channel_id") or 0))
        announcements = guild.get_channel(int(settings.get("announcement_channel_id") or 0))
        category = None
        if create_missing and (not isinstance(panel, discord.TextChannel) or not isinstance(announcements, discord.TextChannel)):
            category = await self._special_category(guild, f"guild:{guild.id}:award-managed-category", "🏆 AWARDS")
        if not isinstance(panel, discord.TextChannel) and category is not None:
            panel = await guild.create_text_channel("award-panel", category=category, topic="Browse, create, and submit SC Companion awards.")
            channels["panel_channel_id"] = panel.id
            await self.cache.set(key, channels, 315360000)
        if not isinstance(announcements, discord.TextChannel) and category is not None:
            announcements = await guild.create_text_channel("award-announcements", category=category, topic="SC Companion award recipient announcements.")
            await self.cache.save_award_settings(guild.id, True, settings.get("manager_role_id"),
                settings.get("configured_by") or guild.owner_id, announcements.id)
        if isinstance(panel, discord.TextChannel):
            embed = discord.Embed(title="SC Companion Award Panel",
                description="Browse awards, submit award requests for review, or create awards if you are an award manager.",
                color=discord.Color.blurple())
            embed.add_field(name="Members", value="Use **Browse Awards** or **Submit Award**.", inline=False)
            embed.add_field(name="Managers", value="Use **Create Award** or `/award queue` to review submissions.", inline=False)
            await self._publish_public_feature_panel(guild, panel, "award-panel-message", embed, AwardPanelView())

    async def ensure_public_reputation_channels(self, guild: discord.Guild, *, create_missing: bool) -> None:
        if self.settings.runtime_profile != "public" or guild.me is None:
            return
        key = f"guild:{guild.id}:reputation-settings"
        settings = await self.cache.get(key) or {}
        if not settings.get("enabled"):
            if guild.id in self._activity_tracking_guilds:
                await self.cache.clear_discord_voice_sessions(guild.id)
            self._activity_tracking_guilds.discard(guild.id)
            return
        if guild.id not in self._activity_tracking_guilds:
            await self.cache.clear_discord_voice_sessions(guild.id)
            self._activity_tracking_guilds.add(guild.id)
            for voice in (*guild.voice_channels, *guild.stage_channels):
                for member in voice.members:
                    if not member.bot:
                        await self.cache.start_discord_voice_session(guild.id, member.id)
        role = guild.get_role(int(settings.get("reviewer_role_id") or 0))
        if role is None or role.is_default() or role.managed:
            return
        category = None
        if create_missing and any(not isinstance(guild.get_channel(int(settings.get(field) or 0)), discord.TextChannel)
                                  for field in ("submission_channel_id", "application_channel_id", "activity_channel_id")):
            category = await self._special_category(guild, f"guild:{guild.id}:reputation-managed-category", "📊 REPUTATION PROGRESS")
        private = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                               attach_files=True, embed_links=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True,
                                                   attach_files=True, embed_links=True),
        }
        queue = guild.get_channel(int(settings.get("submission_channel_id") or 0))
        if not isinstance(queue, discord.TextChannel) and category is not None:
            queue = await guild.create_text_channel("rep-review-queue", category=category, overwrites=private,
                topic="Private screenshot review queue for SC Companion reputation.")
            settings["submission_channel_id"] = queue.id
            settings["managed_submission_channel_id"] = queue.id
            await self.cache.set(key, settings, 315360000)
        elif isinstance(queue, discord.TextChannel) and queue.id == settings.get("managed_submission_channel_id"):
            if queue.overwrites != private:
                await queue.edit(overwrites=private, reason="Repair private SC Companion reviewer permissions")
                queue = await guild.fetch_channel(queue.id)
        if not _private_feature_queue(guild, queue, role.id):
            # Never send evidence to a public or ambiguously permissioned queue.
            if create_missing or isinstance(queue, discord.TextChannel):
                raise RuntimeError("Reputation setup requires a correctly permissioned private review queue.")
            return
        application = guild.get_channel(int(settings.get("application_channel_id") or 0))
        activity = guild.get_channel(int(settings.get("activity_channel_id") or 0))
        if not isinstance(application, discord.TextChannel) and category is not None:
            application = await guild.create_text_channel("rep-submissions", category=category, topic="Submit your Star Citizen reputation for private review.")
            settings["application_channel_id"] = application.id
            await self.cache.set(key, settings, 315360000)
        if not isinstance(activity, discord.TextChannel) and category is not None:
            activity = await guild.create_text_channel("activity", category=category, topic="Use /activity or /rep to see your progress.")
            settings["activity_channel_id"] = activity.id
            await self.cache.set(key, settings, 315360000)
        if isinstance(application, discord.TextChannel) and application.id != queue.id:
            embed = discord.Embed(title="Submit Reputation Progress", color=discord.Color.blurple(),
                description="Choose a reputation giver, choose your current rank and upload a clear screenshot. Only the configured reviewers and server administrators can access your submission.")
            embed.add_field(name="After approval", value="Your approved rank appears when you use `/rep`.", inline=False)
            await self._publish_public_feature_panel(guild, application, "reputation-submission-panel", embed, ReputationSubmissionPanelView())
        if isinstance(activity, discord.TextChannel) and activity.id != queue.id:
            embed = discord.Embed(title="SC Companion activity and reputation", color=discord.Color.blurple(),
                description="Use **`/activity`** for server membership time, monthly messages, voice time and active days. Use **`/rep`** for the same card with approved reputation.")
            await self._publish_public_feature_panel(guild, activity, "activity-guide-message", embed)

    async def sync_public_awards_and_reputation(self, guild: discord.Guild) -> None:
        configured = await self.cache.guild_bot_settings(guild.id)
        if configured is None:
            self._activity_tracking_guilds.discard(guild.id)
            return
        automatic = configured.get("channel_setup_mode") == "automatic"
        for name, provision in (("award", self.ensure_public_award_channels),
                                ("reputation", self.ensure_public_reputation_channels)):
            requested_key = f"guild:{guild.id}:{name}-setup-requested"
            requested = bool(await self.cache.get(requested_key))
            status_key = f"guild:{guild.id}:{name}-setup-error"
            try:
                await provision(guild, create_missing=automatic or requested)
                await self.cache.delete(status_key)
                if requested:
                    await self.cache.delete(requested_key)
            except (discord.HTTPException, RuntimeError):
                await self.cache.set(status_key, "Channel setup could not finish. Check channel and role permissions and retry.", 315360000)
                logging.exception("Optional %s setup failed for guild %s", name, guild.id)

    async def repair_pilot_award_channels(self, guild: discord.Guild, configured_by: int) -> discord.TextChannel:
        """Keep the existing testing-server migration confined to that server."""
        if guild.id != self.settings.award_test_guild_id:
            raise RuntimeError("Pilot award repair is restricted to the testing Discord.")
        category = discord.utils.find(
            lambda item: item.name.casefold() in {"🏆 awards".casefold(), "🏆 awards & progress".casefold()},
            guild.categories,
        )
        if category is None:
            category = await guild.create_category(
                "🏆 AWARDS", reason="SC Companion award system setup"
            )
        elif category.name != "🏆 AWARDS":
            await category.edit(name="🏆 AWARDS", reason="Separate awards from reputation progress")
        for retired in [
            item for item in category.channels
            if item.name in {"award-guidelines", "award-progress-tracker"}
        ]:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await retired.delete(reason="Remove retired award category channel")
        channel_specs = (
            ("award-panel", "Browse, create, and submit SC Companion awards."),
            ("award-announcements", "SC Companion award recipient announcements and recognition."),
        )
        award_channels: dict[str, discord.TextChannel] = {}
        for name, topic in channel_specs:
            aliases = {name, "awards"} if name == "award-announcements" else {name, "award-list-criteria"}
            channel = discord.utils.find(lambda item: item.name in aliases, guild.text_channels)
            if channel is None:
                channel = await guild.create_text_channel(
                    name, category=category, topic=topic, reason="SC Companion award system setup"
                )
            elif channel.category_id != category.id or channel.name != name:
                await channel.edit(name=name, category=category, topic=topic, reason="SC Companion award system repair")
            award_channels[name] = channel
        channel = award_channels["award-announcements"]
        settings = await self.cache.award_settings(guild.id)
        await self.cache.save_award_settings(
            guild.id, settings["enabled"], settings.get("manager_role_id"), configured_by, channel.id
        )
        await self.ensure_award_panel(guild)
        return channel

    async def remove_retired_award_channels(self, guild: discord.Guild) -> None:
        """Remove channels retired from the testing guild's Awards category."""
        if guild.me is None or not guild.me.guild_permissions.manage_channels:
            return
        category = discord.utils.find(
            lambda item: item.name.casefold() in {
                "🏆 awards".casefold(), "🏆 awards & progress".casefold(),
            },
            guild.categories,
        )
        if category is None:
            return
        for channel in [
            item for item in category.channels
            if item.name in {"award-guidelines", "award-progress-tracker"}
        ]:
            await channel.delete(reason="Remove retired award category channel")

    async def ensure_award_panel(self, guild: discord.Guild) -> None:
        """Publish the persistent, role-aware award workflow inside the Awards category."""
        if guild.id != self.settings.award_test_guild_id:
            await self.ensure_public_award_channels(guild, create_missing=False)
            return
        if guild.me is None:
            return
        if self.settings.runtime_profile == "public" and guild.me.guild_permissions.manage_roles:
            for award in await self.cache.award_definitions(guild.id, active_only=False):
                await _ensure_award_role(guild, award["name"], int(award["role_color"]))
        category = discord.utils.find(
            lambda item: item.name.casefold() in {
                "🏆 awards".casefold(), "🏆 awards & progress".casefold(),
            },
            guild.categories,
        )
        if category is None:
            return
        channel = discord.utils.find(
            lambda item: item.name == "award-panel" and item.category_id == category.id,
            guild.text_channels,
        )
        if channel is None and guild.me.guild_permissions.manage_channels:
            legacy = discord.utils.find(
                lambda item: item.name == "award-list-criteria" and item.category_id == category.id,
                guild.text_channels,
            )
            if legacy is not None:
                await legacy.edit(
                    name="award-panel",
                    topic="Browse, create, and submit SC Companion awards.",
                    reason="Rename the SC Companion award panel channel",
                )
                channel = legacy
        if channel is None or not channel.permissions_for(guild.me).send_messages:
            return
        cache_key = f"guild:{guild.id}:award-panel-message"
        message_id = await self.cache.get(cache_key)
        message = None
        if isinstance(message_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await channel.fetch_message(message_id)
        embed = discord.Embed(
            title="SC Companion Award Panel",
            description=("Browse available awards or submit an award request for manager review. "
                         "Award managers can also create awards here without using the website."),
            color=discord.Color.gold(),
        )
        embed.add_field(name="For everyone", value="Use **Browse Awards** or **Submit Award**.", inline=False)
        embed.add_field(name="For award managers", value="Use **Create Award** to add a new award.", inline=False)
        if message is None:
            message = await self.find_recent_embed_message(channel, embed.title or "")
        if message is None:
            message = await channel.send(embed=embed, view=AwardPanelView())
        elif self.user is not None and message.author.id == self.user.id:
            await message.edit(content=None, embed=embed, view=AwardPanelView())
        else:
            message = await channel.send(embed=embed, view=AwardPanelView())
        await self.cache.set(cache_key, message.id, 315360000)

    async def ensure_reputation_submission_channels(self, guild: discord.Guild) -> None:
        if guild.id != self.settings.award_test_guild_id:
            await self.ensure_public_reputation_channels(guild, create_missing=True)
            return
        await self.ensure_activity_progress_channel(guild)
        settings_key = f"guild:{guild.id}:reputation-settings"
        settings = await self.cache.get(settings_key) or {}
        if not settings.get("enabled") or not settings.get("reviewer_role_id"):
            return
        reviewer_role = guild.get_role(int(settings["reviewer_role_id"]))
        if reviewer_role is None:
            raise RuntimeError("The configured Reputation Reviewer role no longer exists.")
        category = discord.utils.find(
            lambda item: item.name.casefold() == "📊 reputation progress".casefold(), guild.categories
        )
        if category is None:
            category = await guild.create_category(
                "📊 REPUTATION PROGRESS", reason="Set up reputation progress channels"
            )
        main_category = discord.utils.find(
            lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories
        )
        if main_category is None:
            main_category = await guild.create_category(
                SC_COMPANION_CATEGORY_NAME, reason="Set up SC Companion activity channel"
            )
        private_overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            reviewer_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                attach_files=True, embed_links=True,
            ),
        }
        if guild.me is not None:
            private_overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                attach_files=True, embed_links=True,
            )
        for forum in [channel for channel in guild.forums if channel.name == "rep-submissions"]:
            await forum.edit(
                name="rep-submissions-archive",
                overwrites={guild.default_role: discord.PermissionOverwrite(view_channel=False)},
                reason="Replace reputation submission forum with a private text queue",
            )
        review_queue = discord.utils.find(lambda item: item.name == "rep-review-queue", guild.text_channels)
        legacy_submission = discord.utils.find(lambda item: item.name == "rep-submissions", guild.text_channels)
        legacy_submission_is_private = bool(
            legacy_submission
            and legacy_submission.overwrites_for(guild.default_role).view_channel is False
        )
        if review_queue is None:
            review_queue = await guild.create_text_channel(
                "rep-review-queue", category=category,
                topic="Private reputation application queue for the configured reviewer role.",
                overwrites=private_overwrites,
                reason="Create private reputation submission review queue",
            )
        else:
            await review_queue.edit(
                category=category,
                topic="Private reputation application queue for the configured reviewer role.",
                overwrites=private_overwrites,
                reason="Repair private reputation submission review queue",
            )
        submission = (None if legacy_submission_is_private else legacy_submission) or discord.utils.find(
            lambda item: item.name == "rep-submissions"
            and item.overwrites_for(guild.default_role).view_channel is not False,
            guild.text_channels,
        )
        if submission is None:
            submission = await guild.create_text_channel(
                "rep-submissions", category=category,
                topic="Open the private reputation progress application form.",
                reason="Create public reputation application panel",
            )
        else:
            await submission.edit(
                category=category,
                topic="Open the private reputation progress application form.",
                overwrites={},
                reason="Repair public reputation application panel",
            )
        for guidelines in [item for item in guild.text_channels if item.name == "rep-guidelines"]:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                await guidelines.delete(reason="Move reputation guidance into the application panel")
        await self.cache.delete(f"guild:{guild.id}:reputation-guide-message")
        activity_channel = discord.utils.find(lambda item: item.name == "activity", guild.text_channels)
        legacy_progress = discord.utils.find(lambda item: item.name == "rep-progress", guild.text_channels)
        if activity_channel is None and legacy_progress is not None:
            activity_channel = await legacy_progress.edit(
                name="activity", category=main_category,
                topic="Use /activity for monthly Discord activity or /rep for activity plus approved reputation.",
                reason="Replace unused reputation progress channel with SC Companion activity",
            )
        elif activity_channel is None:
            activity_channel = await guild.create_text_channel(
                "activity", category=main_category,
                topic="Use /activity for monthly Discord activity or /rep for activity plus approved reputation.",
                reason="Create SC Companion activity channel",
            )
        else:
            await activity_channel.edit(
                category=main_category,
                topic="Use /activity for monthly Discord activity or /rep for activity plus approved reputation.",
                reason="Repair SC Companion activity channel",
            )
        panel_embed = discord.Embed(
            title="Submit Reputation Progress",
            description=(
                "Submit your current Star Citizen reputation level for approval. Your answers, screenshot, "
                "and Discord identity are sent privately to the configured reviewers."
            ),
            color=discord.Color.blurple(),
        )
        panel_embed.add_field(name="1", value="Which reputation giver are you submitting?", inline=False)
        panel_embed.add_field(name="2", value="What is your current reputation level?", inline=False)
        panel_embed.add_field(name="3", value="Upload a clear verification screenshot.", inline=False)
        panel_embed.add_field(
            name="Submission requirements",
            value=(
                "Use a clear, uncropped-enough screenshot that visibly shows both the reputation giver and "
                "your current level. SC Companion sends it only to the configured reviewers."
            ),
            inline=False,
        )
        panel_embed.add_field(
            name="After approval",
            value="Your saved rank is updated and appears the next time **`/rep`** is used.",
            inline=False,
        )
        panel_embed.add_field(
            name="Private reviewer approval",
            value="The configured reviewer role checks every screenshot and approves or denies the application.",
            inline=False,
        )
        panel_embed.set_footer(text="Select Submit Reputation to begin. Your application is private.")
        panel_key = f"guild:{guild.id}:reputation-submission-panel"
        panel_message_id = await self.cache.get(panel_key)
        panel_message = None
        if panel_message_id:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                panel_message = await submission.fetch_message(int(panel_message_id))
        if panel_message is None:
            panel_message = await submission.send(embed=panel_embed, view=ReputationSubmissionPanelView())
            await self.cache.set(panel_key, panel_message.id, 315360000)
        else:
            await panel_message.edit(embed=panel_embed, view=ReputationSubmissionPanelView())
        activity_embed = discord.Embed(
            title="SC Companion activity and reputation",
            description=(
                "Use **`/activity`** in this channel for monthly Discord activity, even when no reputation has been "
                "submitted. Use **`/rep`** for the combined activity and reputation card."
            ),
            color=discord.Color.blurple(),
        )
        activity_embed.add_field(
            name="The card includes",
            value="Current-month messages, voice time, active days, and every approved reputation ladder.",
            inline=False,
        )
        activity_key = f"guild:{guild.id}:activity-guide-message"
        activity_message_id = await self.cache.get(activity_key)
        activity_message = None
        if activity_message_id:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                activity_message = await activity_channel.fetch_message(int(activity_message_id))
        if activity_message is None:
            activity_message = await activity_channel.send(embed=activity_embed)
            await self.cache.set(activity_key, activity_message.id, 315360000)
        else:
            await activity_message.edit(embed=activity_embed)
        settings["submission_channel_id"] = review_queue.id
        settings["application_channel_id"] = submission.id
        settings["activity_channel_id"] = activity_channel.id
        settings.pop("guidelines_channel_id", None)
        settings.pop("submission_forum_id", None)
        await self.cache.set(settings_key, settings, 315360000)

    async def ensure_activity_progress_channel(self, guild: discord.Guild) -> None:
        main_category = discord.utils.find(
            lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories
        )
        if main_category is None:
            main_category = await guild.create_category(
                SC_COMPANION_CATEGORY_NAME, reason="Set up SC Companion activity channel"
            )
        activity_channel = discord.utils.find(lambda item: item.name == "activity", guild.text_channels)
        legacy_progress = discord.utils.find(lambda item: item.name == "rep-progress", guild.text_channels)
        topic = "Use /activity for monthly Discord activity or /rep for activity plus approved reputation."
        if activity_channel is None and legacy_progress is not None:
            activity_channel = await legacy_progress.edit(
                name="activity", category=main_category, topic=topic,
                reason="Replace unused reputation progress channel with SC Companion activity",
            )
        elif activity_channel is None:
            activity_channel = await guild.create_text_channel(
                "activity", category=main_category, topic=topic,
                reason="Create SC Companion activity channel",
            )
        activity_embed = discord.Embed(
            title="SC Companion activity and reputation",
            description=(
                "Use **`/activity`** in this channel for monthly Discord activity, even when no reputation has been "
                "submitted. Use **`/rep`** for the combined activity and reputation card."
            ),
            color=discord.Color.blurple(),
        )
        activity_embed.add_field(
            name="The card includes",
            value="Current-month messages, voice time, active days, and every approved reputation ladder.",
            inline=False,
        )
        activity_key = f"guild:{guild.id}:activity-guide-message"
        activity_message_id = await self.cache.get(activity_key)
        activity_message = None
        if activity_message_id:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                activity_message = await activity_channel.fetch_message(int(activity_message_id))
        if activity_message is None:
            activity_message = await activity_channel.send(embed=activity_embed)
            await self.cache.set(activity_key, activity_message.id, 315360000)
        else:
            await activity_message.edit(embed=activity_embed)
        settings_key = f"guild:{guild.id}:reputation-settings"
        settings = await self.cache.get(settings_key) or {}
        settings["activity_channel_id"] = activity_channel.id
        await self.cache.set(settings_key, settings, 315360000)

    async def ensure_bot_manager_role(self) -> None:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None or guild.me is None:
            logging.error("Could not resolve the configured guild for Bot Manager provisioning")
            return
        me = guild.me
        if not me.guild_permissions.manage_roles or not me.guild_permissions.manage_channels:
            logging.error("Bot requires Manage Roles and Manage Channels to provision Bot Manager")
            return

        role = guild.get_role(self.hub_role_ids.get(BOT_MANAGER_ROLE_NAME, 0))
        if role is None:
            role = discord.utils.find(lambda item: item.name.casefold() == BOT_MANAGER_ROLE_NAME.casefold(), guild.roles)
        expected_role_permissions = _hub_role_permissions(BOT_MANAGER_ROLE_NAME)
        if role is None:
            role = await guild.create_role(
                name=BOT_MANAGER_ROLE_NAME,
                permissions=expected_role_permissions,
                reason="Create website and Discord bot management role",
            )
        elif (
            role.name != BOT_MANAGER_ROLE_NAME
            or role.permissions != expected_role_permissions
            or role.colour != discord.Colour.default()
            or role.hoist
            or role.mentionable
        ):
            await role.edit(
                name=BOT_MANAGER_ROLE_NAME,
                permissions=expected_role_permissions,
                colour=discord.Colour.default(),
                hoist=False,
                mentionable=False,
                reason="Restore Discord Bot Hub manager role",
            )
        self.hub_role_ids[BOT_MANAGER_ROLE_NAME] = role.id

        bot_channel_ids = {
            INVENTORY_CHANNEL_ID,
            *self.settings.command_channel_ids.values(),
            *self.visitor_channels.values(),
        }
        for channel_id in (
            self.settings.commands_channel_id,
            self.settings.exec_status_channel_id,
            self.settings.cz_timers_channel_id,
            self.settings.audit_log_channel_id,
            self.settings.feedback_forum_channel_id,
        ):
            if channel_id:
                bot_channel_ids.add(channel_id)

        visitor_category = discord.utils.find(
            lambda item: item.name.casefold() == VISITOR_CATEGORY_NAME.casefold(), guild.categories
        )
        if visitor_category:
            bot_channel_ids.add(visitor_category.id)
        for channel_id in bot_channel_ids:
            channel = guild.get_channel(channel_id)
            if channel is None:
                continue
            current_overwrite = channel.overwrites_for(role)
            overwrite = discord.PermissionOverwrite.from_pair(*current_overwrite.pair())
            overwrite.view_channel = True
            overwrite.send_messages = True
            overwrite.send_messages_in_threads = True
            overwrite.read_message_history = True
            overwrite.embed_links = True
            overwrite.attach_files = True
            overwrite.use_application_commands = True
            if overwrite != current_overwrite:
                await channel.set_permissions(role, overwrite=overwrite, reason="Grant Bot Manager access")
        logging.info("Bot Manager role %s is ready", role.id)

    async def ensure_loot_review_channel(self) -> None:
        guild = self.get_guild(self.settings.discord_guild_id or 0)
        if guild is None or guild.me is None:
            logging.error("Could not resolve the configured guild for loot review provisioning")
            return
        category = guild.get_channel(AUDIT_LOG_CATEGORY_ID)
        if not isinstance(category, discord.CategoryChannel):
            category = discord.utils.find(
                lambda item: item.name.casefold() == AUDIT_LOG_CATEGORY_NAME.casefold(), guild.categories
            )
        if category is None:
            logging.error("Could not resolve the audit log category for loot reviews")
            return
        channel = discord.utils.find(
            lambda item: item.name == LOOT_REVIEW_CHANNEL_NAME and item.category_id == category.id,
            guild.text_channels,
        )
        topic = "Private audit queue for community loot sightings. Only the configured service owner can approve or reject."
        if channel is None:
            channel = await guild.create_text_channel(
                LOOT_REVIEW_CHANNEL_NAME,
                category=category,
                overwrites=category.overwrites,
                topic=topic,
                reason="Create community loot sighting review queue",
            )
        elif channel.topic != topic or not channel.permissions_synced:
            await channel.edit(category=category, sync_permissions=True, topic=topic)
        self.loot_review_channel_id = channel.id

    async def publish_loot_review(self, report: dict) -> None:
        if not self.settings.approval_authority:
            raise RuntimeError("This bot collects reports; Peep owns the approval queue.")
        channel = self.get_channel(self.loot_review_channel_id or 0)
        if not isinstance(channel, discord.TextChannel):
            await self.ensure_loot_review_channel()
            channel = self.get_channel(self.loot_review_channel_id or 0)
        if not isinstance(channel, discord.TextChannel):
            raise RuntimeError("Loot review channel is unavailable.")
        view = LootSightingReviewView(int(report["id"]))
        self.add_view(view)
        message_id = report.get("review_message_id")
        message = None
        if isinstance(message_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await channel.fetch_message(message_id)
        embed = build_loot_sighting_review_embed(report)
        if message is None:
            message = await channel.send(embed=embed, view=view, silent=True)
            await self.cache.set_loot_sighting_review_message(int(report["id"]), message.id)
        else:
            await message.edit(embed=embed, view=view)

    async def restore_pending_loot_reviews(self) -> None:
        for report in await self.cache.pending_loot_sighting_reports():
            await self.publish_loot_review(report)

    async def _loot_review_sync_loop(self) -> None:
        """Refresh Peep's private approval inbox without polling Discord aggressively."""
        while not self.is_closed():
            try:
                await self.restore_pending_loot_reviews()
                await self._publish_pending_global_review_notifications()
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.exception("Could not synchronize Peep's approval inbox")
            await asyncio.sleep(60)

    async def _publish_pending_global_review_notifications(self) -> None:
        if not self.settings.audit_log_channel_id:
            return
        channel = self.get_channel(self.settings.audit_log_channel_id)
        if channel is None:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                channel = await self.fetch_channel(self.settings.audit_log_channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            return
        for review in await self.cache.pending_review_requests(100):
            notification_key = f"discord:central-review-notified:{review['id']}"
            if await self.cache.get(notification_key):
                continue
            embed = discord.Embed(
                title=f"Approval Request #{review['id']} — {str(review['review_type']).title()}",
                description="A request from SC Companion is waiting in Peep's Discord Inbox.",
                color=discord.Color.gold(),
                timestamp=discord.utils.utcnow(),
            )
            for name, value in list(review["payload"].items())[:8]:
                embed.add_field(name=str(name).replace("_", " ").title(), value=str(value)[:1024], inline=False)
            embed.set_footer(text=f"Use /admin review request_id:{review['id']} to approve or reject.")
            await channel.send(embed=embed, silent=True)
            await self.cache.set(notification_key, True, 315360000)

    async def review_loot_sighting(
        self, interaction: discord.Interaction, report_id: int, approved: bool
    ) -> None:
        if not self.settings.approval_authority or interaction.user.id not in self.settings.bot_admin_user_ids:
            await interaction.response.send_message(
                "Only Peep's configured service owner can review item reports.",
                ephemeral=True,
            )
            return
        status = "approved" if approved else "rejected"
        changed = await self.cache.review_loot_sighting(
            report_id, status, interaction.user.id, str(interaction.user)
        )
        report = await self.cache.loot_sighting_report(report_id)
        if report is None:
            await interaction.response.send_message("That loot report no longer exists.", ephemeral=True)
            return
        if not changed:
            await interaction.response.send_message(
                f"This report was already {report['status']}.", ephemeral=True
            )
            return
        embed = build_loot_sighting_review_embed(report)
        await interaction.response.edit_message(embed=embed, view=None)
        await self.log_audit_event(
            "Loot Sighting Reviewed",
            {
                "Report": f"#{report_id}", "Item": report["item_name"],
                "Location": report["location"], "Status": status.title(),
                "Reviewer": _audit_user(interaction.user),
            },
            color=discord.Color.green() if approved else discord.Color.red(),
        )

    async def ensure_feedback_forum(self) -> None:
        channel_id = self.visitor_channels.get("feedback-and-issues") or self.settings.feedback_forum_channel_id
        channel = self.get_channel(channel_id or 0)
        try:
            if channel is None and channel_id:
                channel = await self.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            channel = None
        if channel is None:
            guild = self.get_guild(self.settings.discord_guild_id or 0)
            category = discord.utils.find(
                lambda item: item.name.casefold() == VISITOR_CATEGORY_NAME.casefold(),
                guild.categories if guild else [],
            )
            if guild is None or category is None or guild.me is None or not guild.me.guild_permissions.manage_channels:
                logging.error("Could not restore feedback forum %s", channel_id)
                return
            channel = await guild.create_forum(
                "feedback-and-issues",
                category=category,
                topic=FEEDBACK_FORUM_TOPIC,
                default_reaction_emoji=FEEDBACK_FORUM_DEFAULT_REACTION,
                reason="Restore protected Discord Bot Hub forum",
            )
            channel_id = channel.id
        if not isinstance(channel, discord.ForumChannel):
            logging.error("FEEDBACK_FORUM_CHANNEL_ID %s is not a Discord forum channel", channel_id)
            return
        self.visitor_channels["feedback-and-issues"] = channel.id
        if self.settings.discord_guild_id and channel.guild.id != self.settings.discord_guild_id:
            logging.error("FEEDBACK_FORUM_CHANNEL_ID %s is not in the configured guild", channel_id)
            return
        category = channel.guild.get_channel(self.visitor_category_id or 0)
        if isinstance(category, discord.CategoryChannel) and (
            channel.name != "feedback-and-issues"
            or channel.category_id != category.id
            or channel.topic != FEEDBACK_FORUM_TOPIC
        ):
            await channel.edit(
                name="feedback-and-issues",
                category=category,
                topic=FEEDBACK_FORUM_TOPIC,
                sync_permissions=True,
                reason="Restore Discord Bot Hub feedback forum settings",
            )

        member = channel.guild.me
        if member is None:
            logging.error("Could not resolve the bot member for feedback forum %s", channel_id)
            return
        required = {
            "view_channel": True,
            "send_messages": True,
            "send_messages_in_threads": True,
            "create_public_threads": True,
            "embed_links": True,
            "attach_files": True,
            "read_message_history": True,
            "manage_threads": True,
        }
        permissions = channel.permissions_for(member)
        missing = [name for name in required if not getattr(permissions, name, False)]
        if missing and permissions.manage_channels:
            overwrite = channel.overwrites_for(member)
            for name, value in required.items():
                setattr(overwrite, name, value)
            try:
                await channel.set_permissions(
                    member,
                    overwrite=overwrite,
                    reason="Star Citizen Companion feedback forum integration",
                )
                logging.info("Applied feedback forum permissions for the bot in channel %s", channel_id)
            except (discord.Forbidden, discord.HTTPException):
                logging.exception("Could not apply feedback forum permissions in channel %s", channel_id)
        elif missing:
            logging.error(
                "Feedback forum %s is missing bot permissions (%s); grant Manage Channels once or apply them manually",
                channel_id,
                ", ".join(missing),
            )

        await self.configure_feedback_forum(channel)
        await self.sync_feedback_template(channel)

    async def sync_feedback_template(self, channel: discord.ForumChannel) -> None:
        cache_key = f"{FEEDBACK_TEMPLATE_CACHE_PREFIX}:{channel.id}"
        thread_id = await self.cache.get(cache_key)
        thread: discord.Thread | None = None
        if isinstance(thread_id, int):
            try:
                candidate = self.get_channel(thread_id) or await self.fetch_channel(thread_id)
                if isinstance(candidate, discord.Thread):
                    thread = candidate
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                thread = None

        embed = build_feedback_template_embed()
        content = (
            "Use the **Feedback / Report Issue** button beside **Log out** on "
            "[sccompanion.org](https://sccompanion.org), or copy this example into a new forum post. "
            "Reply in your post whenever you need to add more details, screenshots, or videos."
        )
        try:
            if thread is None:
                applied_tags = list(channel.available_tags[:1]) if channel.flags.require_tag else []
                created = await channel.create_thread(
                    name="Example: How to submit a helpful website report",
                    content=content,
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions.none(),
                    applied_tags=applied_tags,
                    reason="Create the Star Citizen Companion feedback template",
                )
                thread = created.thread
                await self.cache.set(cache_key, thread.id, 315360000)
            else:
                if thread.archived:
                    await thread.edit(archived=False, reason="Refresh the feedback template")
                starter = await thread.fetch_message(thread.id)
                await starter.edit(content=content, embed=embed, allowed_mentions=discord.AllowedMentions.none())
            try:
                await thread.edit(pinned=True, reason="Keep the feedback template visible")
            except (discord.Forbidden, discord.HTTPException):
                logging.warning("Could not pin feedback template thread %s", thread.id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException, ValueError):
            logging.exception("Could not create or update the feedback forum template in channel %s", channel.id)

    async def ensure_inventory_search_channel(self) -> None:
        try:
            channel = self.get_channel(INVENTORY_CHANNEL_ID) or await self.fetch_channel(INVENTORY_CHANNEL_ID)
            if not isinstance(channel, discord.TextChannel):
                logging.error("INVENTORY_CHANNEL_ID %s is not a Discord text channel", INVENTORY_CHANNEL_ID)
                return
            if self.settings.discord_guild_id and channel.guild.id != self.settings.discord_guild_id:
                logging.error("INVENTORY_CHANNEL_ID %s is not in the configured guild", INVENTORY_CHANNEL_ID)
                return
            logging.info("Inventory search restricted to Discord channel %s", INVENTORY_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logging.exception("Could not access inventory search channel %s", INVENTORY_CHANNEL_ID)

    async def _exec_status_loop(self) -> None:
        while not self.is_closed():
            await asyncio.sleep(60)
            await self.sync_exec_status_message()

    async def _cz_timers_loop(self) -> None:
        while not self.is_closed():
            await asyncio.sleep(60)
            await self.sync_cz_timers_message()

    async def sync_commands_reference_message(self) -> None:
        channel_ids = []
        visitor_channel_id = self.visitor_channels.get("about-the-bot")
        if self.settings.commands_channel_id and not visitor_channel_id:
            channel_ids.append(self.settings.commands_channel_id)
        if visitor_channel_id and visitor_channel_id not in channel_ids:
            channel_ids.append(visitor_channel_id)
        for channel_id in channel_ids:
            await self._sync_commands_reference_channel(
                channel_id,
                directory_only=channel_id == visitor_channel_id,
            )

    async def _sync_commands_reference_channel(self, channel_id: int, *, directory_only: bool = False) -> None:
        try:
            channel = await self.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logging.warning("Could not access commands reference channel %s", channel_id)
            return

        if not isinstance(channel, discord.abc.Messageable) or not hasattr(channel, "fetch_message"):
            logging.warning("Commands reference channel %s is not messageable", channel_id)
            return

        directory_only = directory_only or getattr(channel, "name", None) == "about-the-bot"
        embeds = (
            [build_visitor_channel_directory_embed(self.visitor_channels)]
            if directory_only
            else build_commands_reference_embeds(self.settings)
        )
        cache_key = f"discord:commands-reference-message:{channel_id}"
        cached_message_ids = await self.cache.get(cache_key)
        message_ids: list[int] = []
        if isinstance(cached_message_ids, int):
            message_ids = [cached_message_ids]
        elif isinstance(cached_message_ids, list):
            message_ids = [message_id for message_id in cached_message_ids if isinstance(message_id, int)]

        existing_messages = await self.find_recent_embed_messages(
            channel,
            {embed.title for embed in embeds if embed.title},
            limit=250,
        )
        updated_message_ids: list[int] = []
        for index, embed in enumerate(embeds):
            message = None
            if index < len(message_ids):
                try:
                    message = await channel.fetch_message(message_ids[index])
                    if not any(message_embed.title == embed.title for message_embed in message.embeds):
                        message = None
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    logging.info(
                        "Could not update commands reference message part %s; searching for an existing one",
                        index + 1,
                    )

            if message is None and embed.title:
                matching_messages = existing_messages.get(embed.title, [])
                if matching_messages:
                    message = matching_messages[0]

            if message is not None:
                if not _message_embed_matches(message, embed) or message.content:
                    await message.edit(content=None, embed=embed)
                    await asyncio.sleep(1)
                updated_message_ids.append(message.id)
                if embed.title:
                    await self.delete_recent_duplicate_embed_messages(channel, embed.title, message.id, limit=250)
                continue

            message = await channel.send(embed=embed, silent=True)
            await asyncio.sleep(1)
            updated_message_ids.append(message.id)
            if embed.title:
                await self.delete_recent_duplicate_embed_messages(channel, embed.title, message.id, limit=250)

        for stale_message_id in message_ids[len(embeds):]:
            try:
                message = await channel.fetch_message(stale_message_id)
                await message.delete()
                await asyncio.sleep(1)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                logging.info("Could not delete stale commands reference message %s", stale_message_id)

        if directory_only:
            async for message in channel.history(limit=250):
                if message.author.id != self.user.id or not message.embeds:
                    continue
                title = message.embeds[0].title or ""
                if title == "Discord Bot Commands - Channel Directory" or title.startswith(
                    "Welcome to the Star Citizen Companion Bot Hub"
                ):
                    continue
                if title.startswith("Discord Bot Commands - ") or title == "Example /lookup Response":
                    with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                        await message.delete()
                        await asyncio.sleep(1)

        await self.cache.set(cache_key, updated_message_ids, 315360000)
        logging.info("Synced %s commands reference message(s) in channel %s", len(updated_message_ids), channel_id)

    async def sync_exec_status_message(self) -> None:
        visitor_channel_id = self.visitor_channels.get("timers")
        channel_ids = {visitor_channel_id} if visitor_channel_id else {self.settings.exec_status_channel_id}
        channel_ids.discard(None)
        if channel_ids:
            try:
                status_context = await self.resolve_exec_status_context()
                embed = build_exec_status_embed(status_context)
                for channel_id in channel_ids:
                    await self._sync_exec_status_channel(channel_id, embed)
            except Exception:
                logging.warning("Could not fetch Executive Hangar timer for primary status message")
        for guild in self.guilds:
            if guild.id == self.settings.discord_guild_id:
                continue
            configured = await self.cache.guild_bot_settings(guild.id)
            if configured is None:
                continue
            modules = normalize_module_settings(configured.get("modules"))
            channel_id = timer_dashboard_channel_id(modules)
            if channel_id is None:
                continue
            try:
                guild_context = await self.resolve_exec_status_context(timer_scope(self, guild.id))
                await self._sync_exec_status_channel(channel_id, build_exec_status_embed(guild_context))
            except Exception:
                logging.warning("Could not refresh Executive Hangar timer in guild %s", guild.id)

    async def _sync_timer_channel(
        self,
        channel_id: int,
        embed: discord.Embed,
        update: Callable[[discord.abc.Messageable, int, discord.Embed], Awaitable[None]],
    ) -> None:
        async with self._timer_refresh_lock:
            if time.monotonic() < self._timer_retry_at:
                return
            try:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                if not isinstance(channel, discord.abc.Messageable) or not hasattr(channel, "fetch_message"):
                    logging.warning("Timer channel %s is not messageable", channel_id)
                    return
                await update(channel, channel_id, embed)
            except discord.HTTPException as error:
                if error.status != 429:
                    logging.warning(
                        "Could not refresh timer channel %s (HTTP %s, Discord code %s)",
                        channel_id, error.status, error.code,
                    )
                    return
                retry_after = _discord_retry_delay(error)
                self._timer_retry_at = time.monotonic() + retry_after
                logging.warning(
                    "Discord rate limited timer channel %s. Pausing timer refreshes for %.1fs (CF-Ray: %s)",
                    channel_id, retry_after, error.response.headers.get("CF-Ray", "unavailable"),
                )

    async def _sync_exec_status_channel(self, channel_id: int, embed: discord.Embed) -> None:
        await self._sync_timer_channel(channel_id, embed, self._update_exec_status_panel)

    async def _update_exec_status_panel(
        self, channel: discord.abc.Messageable, channel_id: int, embed: discord.Embed,
    ) -> None:
        cache_key = f"discord:exec-status-message:{channel_id}"
        message_id = await self.cache.get(cache_key)

        if isinstance(message_id, int):
            try:
                message = await channel.fetch_message(message_id)
                if not _message_embed_matches(message, embed) or message.content:
                    await message.edit(content=None, embed=embed)
                await self.delete_recent_duplicate_embed_messages(
                    channel, "Executive Hangar Clock", message.id, raise_on_rate_limit=True,
                )
                logging.info("Updated Executive Hangar status message %s", message_id)
                return
            except discord.HTTPException as error:
                if error.status == 429:
                    raise
                logging.info("Could not update previous Executive Hangar status message; searching for an existing one")

        existing_message = await self.find_recent_embed_message(
            channel, "Executive Hangar Clock", raise_on_rate_limit=True,
        )
        if existing_message is not None:
            try:
                if not _message_embed_matches(existing_message, embed) or existing_message.content:
                    await existing_message.edit(content=None, embed=embed)
                await self.cache.set(cache_key, existing_message.id, 315360000)
                await self.delete_recent_duplicate_embed_messages(
                    channel, "Executive Hangar Clock", existing_message.id, raise_on_rate_limit=True,
                )
                logging.info("Reused Executive Hangar status message %s", existing_message.id)
                return
            except discord.HTTPException as error:
                if error.status == 429:
                    raise
                logging.info("Could not reuse existing Executive Hangar status message; creating a new one")

        message = await channel.send(embed=embed)
        await self.cache.set(cache_key, message.id, 315360000)
        await self.delete_recent_duplicate_embed_messages(
            channel, "Executive Hangar Clock", message.id, raise_on_rate_limit=True,
        )
        logging.info("Created Executive Hangar status message %s", message.id)

    async def find_recent_embed_message(
        self,
        channel: discord.abc.Messageable,
        title: str,
        *,
        raise_on_rate_limit: bool = False,
    ) -> discord.Message | None:
        if not hasattr(channel, "history"):
            return None

        try:
            async for message in channel.history(limit=50):
                if self.user is not None and message.author.id != self.user.id:
                    continue
                if any(embed.title == title for embed in message.embeds):
                    return message
        except discord.HTTPException as error:
            if raise_on_rate_limit and error.status == 429:
                raise
            return None

        return None

    async def find_recent_embed_messages(
        self,
        channel: discord.abc.Messageable,
        titles: set[str],
        limit: int = 50,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, list[discord.Message]]:
        messages_by_title = {title: [] for title in titles}
        if not titles or not hasattr(channel, "history"):
            return messages_by_title

        try:
            async for message in channel.history(limit=limit):
                if self.user is not None and message.author.id != self.user.id:
                    continue
                for embed in message.embeds:
                    if embed.title in messages_by_title:
                        messages_by_title[embed.title].append(message)
                        break
        except (discord.Forbidden, discord.HTTPException):
            if raise_on_error:
                raise
            logging.info("Could not scan for existing embed messages")

        return messages_by_title

    async def delete_recent_duplicate_embed_messages(
        self,
        channel: discord.abc.Messageable,
        title: str,
        keep_message_id: int,
        limit: int = 50,
        *,
        raise_on_rate_limit: bool = False,
    ) -> None:
        if not hasattr(channel, "history"):
            return

        try:
            async for message in channel.history(limit=limit):
                if message.id == keep_message_id:
                    continue
                if self.user is not None and message.author.id != self.user.id:
                    continue
                if any(embed.title == title for embed in message.embeds):
                    try:
                        await message.delete()
                        logging.info("Deleted duplicate %s message %s", title, message.id)
                    except discord.HTTPException as error:
                        if raise_on_rate_limit and error.status == 429:
                            raise
                        logging.info("Could not delete duplicate %s message %s", title, message.id)
        except discord.HTTPException as error:
            if raise_on_rate_limit and error.status == 429:
                raise
            logging.info("Could not scan for duplicate %s messages", title)

    async def sync_cz_timers_message(self) -> None:
        visitor_channel_id = self.visitor_channels.get("timers")
        channel_ids = {visitor_channel_id} if visitor_channel_id else {self.settings.cz_timers_channel_id}
        channel_ids.discard(None)
        if not channel_ids:
            return

        timers = await get_cz_dashboard_timers(self.cache)
        embed = build_cz_dashboard_embed(timers)
        for channel_id in channel_ids:
            await self._sync_cz_timers_channel(channel_id, embed)
        for guild in self.guilds:
            if guild.id != self.settings.discord_guild_id:
                await self.sync_guild_timer_dashboard(guild)

    async def _sync_cz_timers_channel(self, channel_id: int, embed: discord.Embed) -> None:
        await self._sync_timer_channel(channel_id, embed, self._update_cz_timer_panel)

    async def _update_cz_timer_panel(
        self, channel: discord.abc.Messageable, channel_id: int, embed: discord.Embed,
    ) -> None:
        view = CZTimerDashboardView()
        cache_key = f"discord:cz-timers-message:{channel_id}"
        message_id = await self.cache.get(cache_key)

        if isinstance(message_id, int):
            try:
                message = await channel.fetch_message(message_id)
                if not _message_embed_matches(message, embed) or message.content:
                    await message.edit(content=None, embed=embed, view=view)
                else:
                    await message.edit(view=view)
                logging.info("Updated CZ timers dashboard message %s", message_id)
                await self.delete_recent_duplicate_embed_messages(
                    channel, "Contested Zone Timers", message.id, raise_on_rate_limit=True,
                )
                return
            except discord.HTTPException as error:
                if error.status == 429:
                    raise
                logging.info("Could not update previous CZ timers dashboard; scanning for an existing one")

        existing_message = await self.find_recent_embed_message(
            channel, "Contested Zone Timers", raise_on_rate_limit=True,
        )
        if existing_message is not None:
            if not _message_embed_matches(existing_message, embed) or existing_message.content:
                await existing_message.edit(content=None, embed=embed, view=view)
            else:
                await existing_message.edit(view=view)
            await self.cache.set(cache_key, existing_message.id, 315360000)
            await self.delete_recent_duplicate_embed_messages(channel, "Contested Zone Timers", existing_message.id)
            logging.info("Adopted existing CZ timers dashboard message %s", existing_message.id)
            return

        message = await channel.send(embed=embed, view=view)
        await self.cache.set(cache_key, message.id, 315360000)
        await self.delete_recent_duplicate_embed_messages(
            channel, "Contested Zone Timers", message.id, raise_on_rate_limit=True,
        )
        logging.info("Created CZ timers dashboard message %s", message.id)

    async def sync_visitor_command_examples(self) -> None:
        for channel_name, embed in build_visitor_command_example_embeds().items():
            if channel_name in VISITOR_REMOVED_CHANNEL_NAMES:
                continue
            channel = self.get_channel(self.visitor_channels.get(channel_name, 0))
            if not isinstance(channel, discord.TextChannel):
                continue
            cache_key = f"discord:visitor-example:{channel.id}"
            if channel_name == "timers":
                await self._sync_timer_command_example(channel, cache_key, embed)
                await self._ensure_timer_dashboard_below_example(channel_name, channel)
            else:
                await self._sync_singleton_embed(
                    channel,
                    cache_key,
                    embed,
                    silent=True,
                    clear_content=True,
                    history_limit=50,
                )

    async def _sync_timer_command_example(
        self,
        channel: discord.TextChannel,
        cache_key: str,
        embed: discord.Embed,
    ) -> None:
        """Preserve the ordering-aware timer example workflow until dashboards migrate."""
        message_id = await self.cache.get(cache_key)
        message = None
        if isinstance(message_id, int):
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                message = await channel.fetch_message(message_id)
        if message is None:
            message = await self.find_recent_embed_message(channel, embed.title or "")
        if message:
            await message.edit(content=None, embed=embed)
        else:
            message = await channel.send(embed=embed, silent=True)
        await self.cache.set(cache_key, message.id, 315360000)

    async def sync_loot_command_example(self) -> None:
        channel = self.get_channel(LOOT_CHANNEL_ID)
        if channel is None:
            with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                channel = await self.fetch_channel(LOOT_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            logging.warning("Loot command channel %s could not be resolved", LOOT_CHANNEL_ID)
            return
        embed = build_loot_command_example_embed()
        cache_key = f"discord:loot-example:{channel.id}"
        await self._sync_singleton_embed(
            channel,
            cache_key,
            embed,
            silent=True,
            clear_content=True,
            history_limit=50,
        )

    async def _ensure_timer_dashboard_below_example(
        self,
        channel_name: str,
        channel: discord.TextChannel,
    ) -> None:
        if channel_name != "timers":
            return
        timer_specs = (
            ("discord:exec-status-message", "Executive Hangar Clock"),
            ("discord:cz-timers-message", "Contested Zone Timers"),
        )
        for cache_prefix, embed_title in timer_specs:
            marker_key = f"discord:visitor-example-before-dashboard:v1:{cache_prefix}:{channel.id}"
            if await self.cache.get(marker_key):
                continue
            dashboard_cache_key = f"{cache_prefix}:{channel.id}"
            dashboard_message_id = await self.cache.get(dashboard_cache_key)
            dashboard_message = None
            if isinstance(dashboard_message_id, int):
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    dashboard_message = await channel.fetch_message(dashboard_message_id)
            if dashboard_message is None:
                dashboard_message = await self.find_recent_embed_message(channel, embed_title)
            if dashboard_message is not None:
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    await dashboard_message.delete()
            await self.cache.set(dashboard_cache_key, None, 315360000)
            await self.cache.set(marker_key, True, 315360000)

    async def resolve_exec_cycle_start(self, guild_id: int | None = None) -> tuple[int, str]:
        override = await self.cache.get(exec_override_cache_key(guild_id))
        if isinstance(override, dict) and isinstance(override.get("cycle_start_unix"), int):
            return override["cycle_start_unix"], "Manual override"

        cycle_start = await fetch_exec_cycle_start_unix(self.settings.http_timeout_seconds)
        return cycle_start, "contestedzonetimers.com community timer"

    async def resolve_exec_status_context(self, guild_id: int | None = None) -> dict:
        source_cycle_start = await fetch_exec_cycle_start_unix(self.settings.http_timeout_seconds)
        source_status = calculate_exec_hangar_status(source_cycle_start)
        override = await self.cache.get(exec_override_cache_key(guild_id))

        if isinstance(override, dict) and isinstance(override.get("cycle_start_unix"), int):
            corrected_status = calculate_exec_hangar_status(override["cycle_start_unix"])
            return {
                "source_status": source_status,
                "corrected_status": corrected_status,
                "override": override,
            }

        return {
            "source_status": source_status,
            "corrected_status": None,
            "override": None,
        }

    async def close(self) -> None:
        await self.malware.close()
        if self._exec_status_task:
            self._exec_status_task.cancel()
        if self._cz_timers_task:
            self._cz_timers_task.cancel()
        if self._hub_recovery_task:
            self._hub_recovery_task.cancel()
        if self._website_deployment_task:
            self._website_deployment_task.cancel()
        if self._trade_store_sync_task:
            self._trade_store_sync_task.cancel()
        if self._guild_sync_task:
            self._guild_sync_task.cancel()
        if self._loot_review_task:
            self._loot_review_task.cancel()
        if self._feedback_sync_task:
            self._feedback_sync_task.cancel()
        if self._broadcast_sync_task:
            self._broadcast_sync_task.cancel()
        if self._public_setup_task:
            self._public_setup_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._public_setup_task
        for task in self._shared_recovery_tasks.values():
            task.cancel()
        await self.sources.close()
        await self.cache.close()
        await super().close()

    async def log_audit_event(
        self,
        title: str,
        fields: dict[str, object],
        color: discord.Color = discord.Color.blurple(),
    ) -> None:
        await self.cache.add_audit_event(title, fields)

        if not self.settings.audit_log_channel_id:
            return

        try:
            channel = await self.fetch_channel(self.settings.audit_log_channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            logging.warning("Could not access AUDIT_LOG_CHANNEL_ID %s", self.settings.audit_log_channel_id)
            return

        if not isinstance(channel, discord.abc.Messageable):
            logging.warning("AUDIT_LOG_CHANNEL_ID does not point to a messageable channel")
            return

        embed = discord.Embed(title=title, color=color, timestamp=discord.utils.utcnow())
        for name, value in fields.items():
            embed.add_field(name=name, value=_truncate_audit_value(value), inline=False)

        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            logging.warning("Could not send audit log event: %s", title)



def _interaction_command_name(interaction: discord.Interaction) -> str:
    data = interaction.data if isinstance(interaction.data, dict) else {}
    names = [str(data.get("name") or "unknown")]
    options = data.get("options")

    while isinstance(options, list) and options:
        option = options[0]
        if not isinstance(option, dict) or option.get("type") not in (1, 2):
            break
        names.append(str(option.get("name") or "unknown"))
        options = option.get("options")

    return _normalize_command_name(" ".join(names))


def _automatic_module_channel_id(guild: discord.Guild | None, module_key: str) -> int | None:
    """Resolve an automatic channel even if its saved ID has not caught up yet."""
    if guild is None:
        return None
    expected_name = module_key.replace("_", "-")
    category = discord.utils.find(lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories)
    channel = discord.utils.find(
        lambda item: item.name == expected_name
        and (category is None or item.category_id == category.id),
        guild.text_channels,
    )
    return channel.id if channel is not None else None


def _normalize_command_name(value: str) -> str:
    return " ".join(value.lower().strip().removeprefix("/").replace("_", " ").split())


def _format_interaction_options(interaction: discord.Interaction) -> str:
    data = interaction.data if isinstance(interaction.data, dict) else {}
    options = _flatten_interaction_options(data.get("options"))
    if not options:
        return ""

    text = "\n".join(f"{name}: {value}" for name, value in options)
    return text if len(text) <= 900 else f"{text[:897].rstrip()}..."


def _flatten_interaction_options(options: object, prefix: str = "") -> list[tuple[str, object]]:
    if not isinstance(options, list):
        return []

    flattened: list[tuple[str, object]] = []
    for option in options:
        if not isinstance(option, dict):
            continue
        name = str(option.get("name") or "unknown")
        full_name = f"{prefix}.{name}" if prefix else name
        nested_options = option.get("options")
        if isinstance(nested_options, list):
            flattened.extend(_flatten_interaction_options(nested_options, full_name))
            continue
        if "value" in option:
            flattened.append((full_name, option["value"]))
    return flattened


def _audit_user(user: discord.abc.User) -> str:
    return f"{user} (`{user.id}`)"


def _audit_channel(channel_id: int | None) -> str:
    return f"<#{channel_id}>" if channel_id else "Unknown"


def _truncate_audit_value(value: object) -> str:
    text = str(value)
    return text if len(text) <= 1024 else f"{text[:1021].rstrip()}..."


SUPPORT_URL = "https://square.link/u/g43WPEyN?src=embed"
SUPPORT_QR_URL = "https://sccompanion.org/assets/media/support-square-qr.png"


def build_about_bot_embed(guild: discord.Guild | None = None) -> discord.Embed:
    embed = discord.Embed(
        title="About SC Companion",
        description=(
            "SC Companion is a community-built Star Citizen assistant for ship and item research, mining, "
            "blueprints, missions, Wikelo contracts, personal inventory, and trade planning. Server managers "
            "choose which modules and channels are enabled for their community."
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Support operating costs",
        value=(
            f"SC Companion is free to use. [Optional contributions through Square]({SUPPORT_URL}) help cover "
            "hosting, domains, storage, security, and other operating costs. Contributions are not tax-deductible "
            "and do not provide ownership, guaranteed service, special access, or an advantage over other members."
        ),
        inline=False,
    )
    embed.add_field(name="Website", value="https://sccompanion.org", inline=False)
    if guild is not None:
        embed.add_field(
            name="This Discord",
            value=f"Installed for **{guild.name}**. Server managers configure modules and channels at sccompanion.org.",
            inline=False,
        )
    embed.set_image(url=SUPPORT_QR_URL)
    embed.set_footer(text="Unofficial fan project · Not affiliated with Cloud Imperium Games or Roberts Space Industries")
    return embed


MODULE_EXAMPLES = {
    "ship_search": "/ship name: Carrack",
    "mining_tools": "/mining material: Quantanium\n/industry split gross:1200000 crew:Alex,Bex,Cato expenses:150000",
    "blueprints": "/blueprint name: NDB-28 Repeater\n/myblueprints name: Quantum Drive",
    "missions_wikelo": "/mission name: Bounty Hunter\n/wikelo item: Golem",
    "item_locator": "/item search name: FS-9 LMG\n/loot search name: ADP-mk4 Arms Justified",
    "inventory_search": "/inventory search item: FS-9 station: Port Tressler",
    "trade_tools": "/commodity name: Gold\n/trade routing starting_point: Area18 investment:500000",
    "timers": "/exec\n/cztimer create name: Checkmate keycard duration: 60",
}


def build_guild_command_guide_embed(module_keys: list[str]) -> discord.Embed:
    embed = discord.Embed(
        title="SC Companion Command Guide",
        description="Enabled commands for this channel. Type `/`, choose the command, and complete its options.",
        color=discord.Color.blurple(),
    )
    for key in module_keys:
        module = BOT_MODULES[key]
        commands = ", ".join(f"`/{name}`" for name in module["commands"])
        examples = "\n".join(f"`{line}`" for line in MODULE_EXAMPLES[key].splitlines())
        embed.add_field(
            name=str(module["label"]),
            value=f"{module['description']}\n**Commands:** {commands}\n**Examples:**\n{examples}",
            inline=False,
        )
    embed.set_footer(text="Examples are updated automatically from this server's Bot Management settings")
    return embed


@app_commands.command(name="ship", description="Look up a Star Citizen ship or vehicle.")
@app_commands.describe(name="The ship or vehicle name to search for.")
async def ship_command(interaction: discord.Interaction, name: str) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    result = await bot.sources.lookup_ship(name)

    if result is None:
        await interaction.followup.send(f"No ship or vehicle found for `{name}`.", ephemeral=True)
        return

    await interaction.followup.send(embed=build_ship_embed(result), ephemeral=True)


@ship_command.autocomplete("name")
async def ship_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    names = await bot.sources.autocomplete_ships(current)
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names[:25]
    ]


@app_commands.command(name="commodity", description="Look up Star Citizen commodity prices and locations.")
@app_commands.describe(
    name="Commodity name or code.",
    system="Optional star system filter for both purchase and sell locations.",
    purchase_system="Optional system filter for purchase locations only.",
    sell_system="Optional system filter for sell locations only.",
    quantity_scu="Optional SCU amount for estimated buy cost and sell payout.",
)
async def commodity_command(
    interaction: discord.Interaction,
    name: str,
    system: str | None = None,
    purchase_system: str | None = None,
    sell_system: str | None = None,
    quantity_scu: float | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if quantity_scu is not None and quantity_scu <= 0:
        await interaction.response.send_message("Quantity must be greater than 0 SCU.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    result = await bot.sources.lookup_commodity(name, system, purchase_system, sell_system)

    if result is None:
        await interaction.followup.send(f"No commodity found for `{name}`.", ephemeral=True)
        return

    await interaction.followup.send(
        embed=build_commodity_embed(result, quantity_scu, system, purchase_system, sell_system),
        ephemeral=True,
    )


@commodity_command.autocomplete("name")
async def commodity_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    names = await bot.sources.autocomplete_commodities(current)
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names[:25]
    ]


@commodity_command.autocomplete("system")
@commodity_command.autocomplete("purchase_system")
@commodity_command.autocomplete("sell_system")
async def commodity_system_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    del interaction
    systems = ["Stanton", "Pyro", "Nyx"]
    normalized = current.lower().strip()
    matches = [system for system in systems if system.lower().startswith(normalized)]
    if not matches and normalized:
        matches = [system for system in systems if normalized in system.lower()]
    return [app_commands.Choice(name=system, value=system) for system in matches[:25]]


@app_commands.command(name="mining", description="Find mining locations for a material or blueprint.")
@app_commands.describe(
    material="Material name, code, or rock signature (for example, 6400).",
    system="Optional star system filter for a material.",
    planet="Optional planet, moon, lagrange point, or location filter for a material.",
    blueprint="Show mining info for all materials in this blueprint.",
)
async def mining_command(
    interaction: discord.Interaction,
    material: str | None = None,
    system: str | None = None,
    planet: str | None = None,
    blueprint: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    material = (material or "").strip()
    blueprint = (blueprint or "").strip()
    if not (material or blueprint) or (blueprint and (material or system or planet)):
        await interaction.response.send_message(
            "Enter either a material (with optional filters) or a blueprint.", ephemeral=True,
        )
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    if blueprint:
        results = await bot.sources.lookup_blueprints(query=blueprint, limit=25)
        name = _normalize_choice(blueprint)
        recipe = next((entry for entry in results if _normalize_choice(entry.name) == name), None)
        if recipe is None:
            await interaction.followup.send(
                "Choose a blueprint from the autocomplete suggestions to see its materials.", ephemeral=True,
            )
            return
        await _send_blueprint_mining_report(interaction, bot, recipe)
        return

    result: MiningLocationResult | None = None
    terms = _mining_multi_search_terms(material)
    if len(terms) == 1 and not _has_mining_multi_separator(material):
        result = await bot.sources.lookup_mining_material(material, system, planet)
        if result is None:
            terms = _mining_space_search_terms(material)

    if len(terms) > 1:
        embed = await build_multi_mining_signature_embed(bot.sources, material, terms)
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if result is None:
        result = await bot.sources.lookup_mining_material(material, system, planet)
    if result is None:
        await interaction.followup.send(f"No mining material found for `{material}`.", ephemeral=True)
        return
    result = await apply_community_mining_locations(bot.cache, result)

    kwargs = {
        "embed": build_mining_embed(result, system, planet, material=material),
        "ephemeral": True,
    }
    if _mining_location_page_count(result) > 1:
        kwargs["view"] = MiningLocationView(result, system, planet, material=material)
    await interaction.followup.send(**kwargs)


@mining_command.autocomplete("material")
async def mining_material_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    prefix, partial = _mining_autocomplete_prefix(current)
    names = await bot.sources.autocomplete_mining_materials(partial)
    return [
        app_commands.Choice(name=f"{prefix}{name}"[:100], value=f"{prefix}{name}"[:100])
        for name in names[:25]
    ]


@mining_command.autocomplete("system")
async def mining_system_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await commodity_system_autocomplete(interaction, current)


@mining_command.autocomplete("planet")
async def mining_planet_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    namespace = interaction.namespace
    system = namespace.system if isinstance(getattr(namespace, "system", None), str) else None
    names = await bot.sources.autocomplete_mining_locations(current, system)
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names[:25]
    ]


industry_group = app_commands.Group(name="industry", description="Mining and salvage operation planning tools.")


@industry_group.command(name="split", description="Divide an operation payout evenly after shared expenses.")
@app_commands.describe(
    gross="Total operation payout in aUEC.",
    crew="Comma-separated crew names.",
    expenses="Shared operation expenses in aUEC.",
)
async def industry_split_command(
    interaction: discord.Interaction,
    gross: int,
    crew: str,
    expenses: int = 0,
) -> None:
    names = [name.strip() for name in crew.split(",") if name.strip()]
    if gross < 0 or expenses < 0 or expenses > gross:
        await interaction.response.send_message(
            "Gross and expenses cannot be negative, and expenses cannot exceed gross.", ephemeral=True
        )
        return
    if not names:
        await interaction.response.send_message("Add at least one crew member.", ephemeral=True)
        return
    net = gross - expenses
    base_share, remainder = divmod(net, len(names))
    payouts = [f"**{name}** — {base_share + (1 if index < remainder else 0):,} aUEC" for index, name in enumerate(names)]
    embed = discord.Embed(title="Industry Crew Payout", color=discord.Color.orange())
    embed.description = "\n".join(payouts)
    embed.add_field(name="Gross", value=f"{gross:,} aUEC")
    embed.add_field(name="Expenses", value=f"{expenses:,} aUEC")
    embed.add_field(name="Net", value=f"{net:,} aUEC")
    embed.set_footer(text="Any indivisible remainder is assigned one aUEC at a time in listed order.")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@industry_group.command(name="refinery", description="Calculate a refinery job's completion time.")
@app_commands.describe(job="Job label or refinery.", hours="Whole hours remaining.", minutes="Additional minutes remaining.")
async def industry_refinery_command(
    interaction: discord.Interaction,
    job: str,
    hours: app_commands.Range[int, 0, 999] = 0,
    minutes: app_commands.Range[int, 0, 59] = 0,
) -> None:
    if hours == 0 and minutes == 0:
        await interaction.response.send_message("The refinery duration must be longer than zero.", ephemeral=True)
        return
    completion_unix = int(discord.utils.utcnow().timestamp()) + ((hours * 60 + minutes) * 60)
    embed = discord.Embed(title="Refinery Completion", color=discord.Color.orange())
    embed.add_field(name="Job", value=job, inline=False)
    embed.add_field(name="Completes", value=f"<t:{completion_unix}:F> (<t:{completion_unix}:R>)", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@industry_group.command(name="brief", description="Create a Discord-ready mining or salvage operation brief.")
@app_commands.describe(
    operation="Operation name.",
    location="Rally point or operating location.",
    objective="Mining or salvage objective.",
    crew="Assigned crew or open roles.",
    notes="Equipment, route, communications, or safety notes.",
)
async def industry_brief_command(
    interaction: discord.Interaction,
    operation: str,
    location: str,
    objective: str,
    crew: str | None = None,
    notes: str | None = None,
) -> None:
    embed = discord.Embed(title=operation, description=objective, color=discord.Color.orange())
    embed.add_field(name="Rally Point", value=location, inline=False)
    if crew:
        embed.add_field(name="Crew / Open Roles", value=crew, inline=False)
    if notes:
        embed.add_field(name="Notes", value=notes, inline=False)
    embed.set_footer(text="Prepared with SC Companion Industry Operations")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.command(name="miningadd", description="Add a community-reported mining location for a material.")
@app_commands.describe(
    material="Mineable material name or code.",
    system="Star system where the material was found.",
    location_type="Type of location to add.",
    location="Planet, moon, lagrange point, or point of interest name.",
)
@app_commands.choices(
    location_type=[
        app_commands.Choice(name="Lagrange Point", value="lagrange_points"),
        app_commands.Choice(name="Planet", value="planets"),
        app_commands.Choice(name="Moon", value="moons"),
        app_commands.Choice(name="Point of Interest", value="points_of_interest"),
    ]
)
async def miningadd_command(
    interaction: discord.Interaction,
    material: str,
    system: str,
    location_type: app_commands.Choice[str],
    location: str,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if not _can_manage_change_commands(interaction, bot.settings):
        await interaction.response.send_message("You do not have permission to add mining locations.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    result = await bot.sources.lookup_mining_material(material)
    if result is None:
        await interaction.followup.send(f"No mining material found for `{material}`.", ephemeral=True)
        return

    entry = {
        "material": result.material_name,
        "system": system.strip(),
        "location_type": location_type.value,
        "location": location.strip(),
        "reported_by": str(interaction.user),
    }
    if not bot.settings.approval_authority or interaction.user.id not in bot.settings.bot_admin_user_ids:
        review_id = await bot.cache.submit_review_request(
            "mining", entry, submitted_by=interaction.user.id, submitted_by_name=str(interaction.user),
            origin_guild_id=interaction.guild_id, origin_channel_id=interaction.channel_id,
        )
        await interaction.followup.send(f"Mining report #{review_id} was sent to the central review queue.", ephemeral=True)
        return
    await add_community_mining_location(bot.cache, entry)
    await bot.log_audit_event(
        "Mining Location Added",
        {
            "User": _audit_user(interaction.user),
            "Channel": _audit_channel(interaction.channel_id),
            "Material": result.material_name,
            "System": system.strip(),
            "Location Type": location_type.name,
            "Location": location.strip(),
        },
        color=discord.Color.green(),
    )
    await interaction.followup.send(
        f"Added `{location.strip()}` to `{result.material_name}` mining locations in `{system.strip()}`.",
        ephemeral=True,
    )


@miningadd_command.autocomplete("material")
async def miningadd_material_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await mining_material_autocomplete(interaction, current)


@miningadd_command.autocomplete("system")
async def miningadd_system_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await commodity_system_autocomplete(interaction, current)


@app_commands.command(name="miningsubtract", description="Remove an incorrect mining location, including imported source locations.")
@app_commands.describe(
    material="Mineable material name or code.",
    system="Star system containing the incorrect location.",
    location_type="Type of location to remove.",
    location="Exact location name to remove, without the (Community) label.",
)
@app_commands.choices(
    location_type=[
        app_commands.Choice(name="Lagrange Point", value="lagrange_points"),
        app_commands.Choice(name="Planet", value="planets"),
        app_commands.Choice(name="Moon", value="moons"),
        app_commands.Choice(name="Point of Interest", value="points_of_interest"),
    ]
)
async def miningsubtract_command(
    interaction: discord.Interaction,
    material: str,
    system: str,
    location_type: app_commands.Choice[str],
    location: str,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if not _can_manage_change_commands(interaction, bot.settings):
        await interaction.response.send_message("You do not have permission to remove mining locations.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    result = await bot.sources.lookup_mining_material(material)
    if result is None:
        await interaction.followup.send(f"No mining material found for `{material}`.", ephemeral=True)
        return
    entry = {
        "material": result.material_name,
        "system": system.strip(),
        "location_type": location_type.value,
        "location": location.strip(),
        "reported_by": str(interaction.user),
    }
    result = await apply_community_mining_locations(bot.cache, result)
    matched_location = find_mining_location(result, entry)
    if matched_location is None:
        await interaction.followup.send(
            "No matching mining location was found. Check the material, system, location type, "
            "and location shown in `/mining` (for example, MIC L3).",
            ephemeral=True,
        )
        return
    entry["location"] = matched_location
    if not bot.settings.approval_authority or interaction.user.id not in bot.settings.bot_admin_user_ids:
        review_id = await bot.cache.submit_review_request(
            "mining_subtract", entry, submitted_by=interaction.user.id, submitted_by_name=str(interaction.user),
            origin_guild_id=interaction.guild_id, origin_channel_id=interaction.channel_id,
        )
        await interaction.followup.send(
            f"Mining removal request #{review_id} was sent to the central review queue.", ephemeral=True,
        )
        return
    removed = await remove_mining_location(bot.cache, entry)
    if not removed:
        await interaction.followup.send("That mining location has already been removed.", ephemeral=True)
        return
    await bot.log_audit_event(
        "Mining Location Removed",
        {
            "User": _audit_user(interaction.user),
            "Channel": _audit_channel(interaction.channel_id),
            "Material": result.material_name,
            "System": system.strip(),
            "Location Type": location_type.name,
            "Location": location.strip(),
        },
        color=discord.Color.orange(),
    )
    await interaction.followup.send(
        f"Removed `{matched_location}` from `{result.material_name}` mining locations in `{system.strip()}`.",
        ephemeral=True,
    )


@miningsubtract_command.autocomplete("material")
async def miningsubtract_material_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    return await mining_material_autocomplete(interaction, current)


@miningsubtract_command.autocomplete("system")
async def miningsubtract_system_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    return await commodity_system_autocomplete(interaction, current)


class MiningLocationView(discord.ui.View):
    def __init__(
        self,
        result: MiningLocationResult,
        system: str | None = None,
        planet: str | None = None,
        page: int = 1,
        *,
        material: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.result = result
        self.system = system
        self.planet = planet
        self.page = page
        self.material = material
        if (
            not system and _mining_location_page_count(result) > 1
            and any(_mining_system_group_has_locations(group) for group in result.location_groups or [])
        ):
            self.add_item(MiningSystemSelect(result, planet, material))
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        page_count = _mining_location_page_count(self.result)
        self.previous_page.disabled = self.page <= 1
        self.next_page.disabled = self.page >= page_count

    @discord.ui.button(label="Previous Page", style=discord.ButtonStyle.secondary, row=0)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = max(1, self.page - 1)
        self._sync_buttons()
        await interaction.response.edit_message(
            embed=build_mining_embed(self.result, self.system, self.planet, page=self.page, material=self.material),
            view=self,
        )

    @discord.ui.button(label="Next Page", style=discord.ButtonStyle.secondary, row=0)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = min(_mining_location_page_count(self.result), self.page + 1)
        self._sync_buttons()
        await interaction.response.edit_message(
            embed=build_mining_embed(self.result, self.system, self.planet, page=self.page, material=self.material),
            view=self,
        )


class MiningSystemSelect(discord.ui.Select):
    def __init__(
        self, result: MiningLocationResult, planet: str | None = None, material: str | None = None,
    ) -> None:
        options = [
            discord.SelectOption(label=group.system, value=group.system)
            for group in result.location_groups or []
            if _mining_system_group_has_locations(group)
        ][:25]
        super().__init__(
            placeholder="Filter by system",
            min_values=1,
            max_values=1,
            options=options,
            row=1,
        )
        self.result = result
        self.planet = planet
        self.material = material

    async def callback(self, interaction: discord.Interaction) -> None:
        system = self.values[0]
        result = _mining_result_for_system(self.result, system)
        view = (
            MiningLocationView(result, system, self.planet, material=self.material)
            if _mining_location_page_count(result) > 1 else None
        )
        await interaction.response.edit_message(
            embed=build_mining_embed(result, system, self.planet, material=self.material),
            view=view,
        )


@app_commands.command(name="blueprint", description="Search Star Citizen crafting blueprints.")
@app_commands.describe(
    name="Blueprint or item name to search.",
    category="Optional blueprint category.",
    material="Optional required material or resource.",
    mission_type="Optional mission type that can award the blueprint.",
    contractor="Optional mission contractor.",
    qualities="Material qualities, e.g. Titanium=750, Gold=800. One number applies to all.",
)
async def blueprint_command(
    interaction: discord.Interaction,
    name: str | None = None,
    category: str | None = None,
    material: str | None = None,
    mission_type: str | None = None,
    contractor: str | None = None,
    qualities: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if not any([name, category, material, mission_type, contractor]):
        await interaction.response.send_message("Add a blueprint name or at least one filter.", ephemeral=True)
        return

    try:
        quality_values = _parse_blueprint_qualities(qualities)
    except ValueError as error:
        await interaction.response.send_message(str(error), ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        lookup_name = name
        lookup_material = material
        if name and not any([category, material, mission_type, contractor]):
            exact_blueprint_name = await _exact_blueprint_name_match(bot, name)
            exact_material = await _exact_blueprint_filter_match(bot, "resource", name)
            if exact_material and not exact_blueprint_name:
                lookup_name = None
                lookup_material = exact_material

        result_limit = 3 if lookup_name else 25
        results = await bot.sources.lookup_blueprints(
            query=lookup_name,
            category=category,
            material=lookup_material,
            mission_type=mission_type,
            contractor=contractor,
            limit=result_limit,
        )

        if not results:
            await interaction.followup.send("No blueprints found for those filters.", ephemeral=True)
            return

        if not lookup_name:
            has_next = bool(
                await bot.sources.lookup_blueprints(
                    query=None,
                    category=category,
                    material=lookup_material,
                    mission_type=mission_type,
                    contractor=contractor,
                    limit=BLUEPRINT_PAGE_SIZE,
                    page=2,
                )
            )
            await interaction.followup.send(
                embed=build_blueprint_selection_embed(
                    results,
                    category=category,
                    material=lookup_material,
                    mission_type=mission_type,
                    contractor=contractor,
                    page=1,
                    has_next=has_next,
                ),
                view=BlueprintSelectView(
                    results,
                    category=category,
                    material=lookup_material,
                    mission_type=mission_type,
                    contractor=contractor,
                    page=1,
                    has_next=has_next,
                    quality_values=quality_values,
                ),
                ephemeral=True,
            )
            return

        if len(results) == 1:
            result = results[0]
            await interaction.followup.send(
                embed=build_blueprint_embed(
                    result,
                    lookup_name,
                    category,
                    lookup_material,
                    mission_type,
                    contractor,
                    mission_page=1,
                    quality_values=quality_values,
                ),
                view=BlueprintDetailView(
                    result,
                    lookup_name,
                    category,
                    lookup_material,
                    mission_type,
                    contractor,
                    quality_values=quality_values,
                ),
                ephemeral=True,
            )
            return

        embeds = [
            build_blueprint_embed(result, lookup_name, category, lookup_material, mission_type, contractor, quality_values=quality_values)
            for result in results
        ]
        if sum(len(embed) for embed in embeds) > 6000:
            embeds = [build_blueprint_selection_embed(results)]
        await interaction.followup.send(
            embeds=embeds,
            view=BlueprintSelectView(results, quality_values=quality_values, paginate=False),
            ephemeral=True,
        )
    except Exception:
        logging.exception("Blueprint command failed")
        await interaction.followup.send(
            "Blueprint lookup hit an internal error. I logged the details so it can be fixed.",
            ephemeral=True,
        )


@mining_command.autocomplete("blueprint")
@blueprint_command.autocomplete("name")
async def blueprint_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    names = await bot.sources.autocomplete_blueprints(current)
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names[:25]]


@app_commands.command(name="myblueprints", description="Look up blueprints saved by your website scanner.")
@app_commands.describe(name="Optional blueprint name or category to filter your collection.")
async def my_blueprints_command(
    interaction: discord.Interaction,
    name: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    blueprints = await bot.cache.user_blueprints(interaction.user.id)
    query = (name or "").strip().casefold()
    if query:
        blueprints = [
            item for item in blueprints
            if query in str(item.get("name") or "").casefold()
            or query in str(item.get("category") or "").casefold()
        ]

    if not blueprints:
        message = "No saved blueprints matched that search." if query else (
            "You have no saved blueprints yet. Sign in to the website with Discord and use the Blueprint Scanner to add some."
        )
        await interaction.response.send_message(message, ephemeral=True)
        return

    shown = blueprints[:40]
    lines = [
        f"**{discord.utils.escape_markdown(str(item['name']))}**"
        + (f" — {discord.utils.escape_markdown(str(item['category']))}" if item.get("category") else "")
        for item in shown
    ]
    description = "\n".join(lines)
    if len(blueprints) > len(shown):
        description += f"\n\n…and {len(blueprints) - len(shown)} more. Use `name` to narrow the list."
    embed = discord.Embed(
        title=f"My Blueprints ({len(blueprints)})",
        description=description[:4096],
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="Synced with blueprints saved through the website scanner")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@app_commands.command(name="wikelo", description="Search or browse Wikelo contracts and requirements.")
@app_commands.describe(
    item="Optional reward, contract, or turn-in item.",
    show_all="Browse every Wikelo contract in pages.",
)
async def wikelo_command(
    interaction: discord.Interaction, item: str | None = None, show_all: bool = False,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        browse_all = show_all or not item or not item.strip()
        results = await bot.sources.lookup_wikelo(item, limit=25 if browse_all else 10, page=1)
        if not results:
            await interaction.followup.send("No Wikelo missions found for that item.", ephemeral=True)
            return
        if browse_all:
            next_results = await bot.sources.lookup_wikelo(None, limit=25, page=2)
            await interaction.followup.send(
                embed=build_wikelo_browse_embed(results, page=1, has_next=bool(next_results)),
                view=WikeloBrowseView(bot.sources, results, page=1, has_next=bool(next_results)),
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            content=_companion_lookup_link("wikelo", query=item),
            embeds=[build_wikelo_embed(result) for result in results],
            ephemeral=True,
        )
    except Exception:
        logging.exception("Wikelo command failed")
        await interaction.followup.send("Wikelo lookup hit an internal error.", ephemeral=True)


@wikelo_command.autocomplete("item")
async def wikelo_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    values = await bot.sources.autocomplete_wikelo(current)
    return [app_commands.Choice(name=value[:100], value=value[:100]) for value in values[:25]]


class WikeloContractSelect(discord.ui.Select):
    def __init__(self, results: list[WikeloMissionResult]) -> None:
        self.results = results[:25]
        options = [
            discord.SelectOption(
                label=result.name[:100],
                description=_wikelo_reward_summary(result)[:100],
                value=str(index),
            )
            for index, result in enumerate(self.results)
        ]
        super().__init__(placeholder="Select a contract to view its requirements", options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        result = self.results[int(self.values[0])]
        await interaction.response.edit_message(
            content=_companion_lookup_link("wikelo", query=result.name),
            embed=build_wikelo_embed(result),
            view=None,
        )


class WikeloBrowseView(discord.ui.View):
    def __init__(
        self,
        sources,
        results: list[WikeloMissionResult],
        page: int,
        has_next: bool,
    ) -> None:
        super().__init__(timeout=300)
        self.sources = sources
        self.page = page
        self.has_next = has_next
        self.add_item(WikeloContractSelect(results))
        self.previous_page.disabled = page <= 1
        self.next_page.disabled = not has_next

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=1)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page - 1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        await interaction.response.defer()
        results = await self.sources.lookup_wikelo(None, limit=25, page=page)
        has_next = bool(await self.sources.lookup_wikelo(None, limit=25, page=page + 1))
        await interaction.edit_original_response(
            embed=build_wikelo_browse_embed(results, page=page, has_next=has_next),
            view=WikeloBrowseView(self.sources, results, page=page, has_next=has_next),
        )


@app_commands.command(name="mission", description="Search Star Citizen missions and blueprint rewards.")
@app_commands.describe(
    name="Mission name.",
    region="Region or star system.",
    rep_giver="Contractor or reputation giver.",
    rep_level="Required reputation level.",
    mission_type="Mission category or type.",
)
async def mission_command(
    interaction: discord.Interaction,
    name: str | None = None,
    region: str | None = None,
    rep_giver: str | None = None,
    rep_level: str | None = None,
    mission_type: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if not any([name, region, rep_giver, rep_level, mission_type]):
        await interaction.response.send_message("Add a mission name or at least one filter.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        results = await bot.sources.lookup_missions(
            query=name, region=region, contractor=rep_giver,
            reputation_level=rep_level, mission_type=mission_type, limit=10,
        )
        if not results:
            await interaction.followup.send("No missions found for those filters.", ephemeral=True)
            return
        filters = {
            "query": name,
            "region": region,
            "contractor": rep_giver,
            "reputation_level": rep_level,
            "mission_type": mission_type,
        }
        next_results = await bot.sources.lookup_missions(**filters, limit=10, page=2)
        await interaction.followup.send(
            content=_companion_lookup_link("missions", **filters),
            embeds=[build_mission_embed(result) for result in results],
            view=MissionResultsView(bot.sources, filters, page=1, has_next=bool(next_results)),
            ephemeral=True,
        )
    except Exception:
        logging.exception("Mission command failed")
        await interaction.followup.send(
            "Mission lookup hit an internal error. I logged the details so it can be fixed.",
            ephemeral=True,
        )


class MissionResultsView(discord.ui.View):
    def __init__(self, sources, filters: dict[str, str | None], page: int, has_next: bool) -> None:
        super().__init__(timeout=300)
        self.sources = sources
        self.filters = filters
        self.page = page
        self.has_next = has_next
        self.previous_page.disabled = page <= 1
        self.next_page.disabled = not has_next

    @discord.ui.button(label="Previous Page", style=discord.ButtonStyle.secondary)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page - 1)

    @discord.ui.button(label="Next Page", style=discord.ButtonStyle.secondary)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        page = max(1, page)
        results = await self.sources.lookup_missions(
            **self.filters,
            limit=10,
            page=page,
        )
        if not results:
            await interaction.response.send_message("No more missions found.", ephemeral=True)
            return
        next_results = await self.sources.lookup_missions(**self.filters, limit=10, page=page + 1)
        await interaction.response.edit_message(
            embeds=[build_mission_embed(result) for result in results],
            view=MissionResultsView(self.sources, self.filters, page, bool(next_results)),
        )


@mission_command.autocomplete("name")
@mission_command.autocomplete("region")
@mission_command.autocomplete("rep_giver")
@mission_command.autocomplete("rep_level")
@mission_command.autocomplete("mission_type")
async def mission_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    field_map = {
        "name": "name",
        "region": "region",
        "rep_giver": "contractor",
        "rep_level": "reputation_level",
        "mission_type": "mission_type",
    }
    focused = interaction.namespace
    parameter = next(
        (option.get("name") for option in interaction.data.get("options", []) if option.get("focused")),
        "name",
    )
    del focused
    values = await bot.sources.autocomplete_missions(field_map.get(parameter, "name"), current)
    return [app_commands.Choice(name=value[:100], value=value[:100]) for value in values[:25]]


@blueprint_command.autocomplete("category")
@blueprint_command.autocomplete("material")
@blueprint_command.autocomplete("mission_type")
@blueprint_command.autocomplete("contractor")
async def blueprint_filter_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    field_map = {
        "category": "category",
        "material": "resource",
        "mission_type": "mission_type",
        "contractor": "contractor",
    }
    names = await bot.sources.autocomplete_blueprint_filter(
        field_map.get(_focused_option_name(interaction), "category"),
        current,
    )
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names[:25]]


async def _exact_blueprint_name_match(bot: GameAssistBot, query: str) -> str | None:
    names = await bot.sources.autocomplete_blueprints(query)
    return _exact_choice_match(query, names)


async def _exact_blueprint_filter_match(bot: GameAssistBot, filter_name: str, query: str) -> str | None:
    names = await bot.sources.autocomplete_blueprint_filter(filter_name, query)
    return _exact_choice_match(query, names)


def _exact_choice_match(query: str, choices: list[str]) -> str | None:
    normalized_query = _normalize_choice(query)
    for choice in choices:
        if _normalize_choice(choice) == normalized_query:
            return choice
    return None


def _normalize_choice(value: str) -> str:
    return " ".join(value.lower().replace("-", " ").split())


class BlueprintSelect(discord.ui.Select):
    def __init__(self, results: list[BlueprintResult], quality_values: dict[str, float] | None = None) -> None:
        self.results = results[:25]
        self.quality_values = quality_values or {}
        options = [
            discord.SelectOption(
                label=result.name[:100],
                description=_blueprint_result_label(result)[:100],
                value=str(index),
            )
            for index, result in enumerate(self.results)
        ]
        super().__init__(
            placeholder="Select a blueprint for full details",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        result = self.results[int(self.values[0])]
        await interaction.response.edit_message(
            embed=build_blueprint_embed(result, quality_values=self.quality_values),
            view=BlueprintDetailView(result, quality_values=self.quality_values),
        )


async def _blueprint_mining_embeds(bot: GameAssistBot, blueprint: BlueprintResult) -> list[discord.Embed]:
    summary = discord.Embed(title=f"{blueprint.name} Mining"[:256], color=discord.Color.dark_gold())
    summary.add_field(
        name="Required Materials",
        value=_format_blueprint_ingredients(_blueprint_stat_ingredients(blueprint)),
        inline=False,
    )
    unavailable: list[str] = []
    reports = [summary]
    names = dict.fromkeys(ingredient.name.strip() for ingredient in blueprint.ingredients if ingredient.name.strip())
    for name in names:
        result = await bot.sources.lookup_mining_material(name, exact=True)
        if result is None:
            unavailable.append(name)
            continue
        result = await apply_community_mining_locations(bot.cache, result)
        for page in range(1, _mining_location_page_count(result) + 1):
            reports.append(build_mining_embed(result, page=page))

    if unavailable:
        summary.add_field(name="Mining Data Unavailable", value=_limit_lines(unavailable, 1000), inline=False)
    return reports


async def _send_blueprint_mining_report(
    interaction: discord.Interaction, bot: GameAssistBot, blueprint: BlueprintResult,
) -> None:
    embeds = await _blueprint_mining_embeds(bot, blueprint)
    batch: list[discord.Embed] = []
    characters = 0
    for embed in embeds:
        size = len(embed)
        if batch and (len(batch) == 10 or characters + size > 6000):
            await interaction.followup.send(embeds=batch, ephemeral=True)
            batch = []
            characters = 0
        batch.append(embed)
        characters += size
    if batch:
        await interaction.followup.send(embeds=batch, ephemeral=True)


class BlueprintDetailView(discord.ui.View):
    def __init__(
        self,
        result: BlueprintResult,
        name: str | None = None,
        category: str | None = None,
        material: str | None = None,
        mission_type: str | None = None,
        contractor: str | None = None,
        page: int = 1,
        quality_values: dict[str, float] | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.result = result
        self.name = name
        self.category = category
        self.material = material
        self.mission_type = mission_type
        self.contractor = contractor
        self.page = page
        self.quality_values = quality_values or {}
        self.page_count = _blueprint_mission_page_count(result.missions)
        if self.page_count <= 1:
            self.remove_item(self.previous_page)
            self.remove_item(self.next_page)

    @discord.ui.button(label="Show Material Info", style=discord.ButtonStyle.primary, row=0)
    async def show_material_info(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild_id is None:
            await interaction.response.send_message("Use this button inside a Discord server.", ephemeral=True)
            return

        allowed, retry_after = bot.command_limiter.allow(str(interaction.user.id))
        if not allowed:
            await interaction.response.send_message(f"Try again in {retry_after}s.", ephemeral=True)
            return

        await interaction.response.defer(thinking=True, ephemeral=True)
        try:
            configured = await bot.cache.guild_bot_settings(interaction.guild_id)
            if configured is not None:
                modules = normalize_module_settings(configured.get("modules"))
                if not modules["mining_tools"]["enabled"]:
                    await interaction.followup.send("Mining Tools is disabled for this server.", ephemeral=True)
                    return

            await _send_blueprint_mining_report(interaction, bot, self.result)
        except Exception:
            logging.exception("Blueprint material info lookup failed")
            await interaction.followup.send("Could not show the material info. Try again shortly.", ephemeral=True)

    @discord.ui.button(label="Previous Page", style=discord.ButtonStyle.secondary, row=0)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page - 1)

    @discord.ui.button(label="Next Page", style=discord.ButtonStyle.secondary, row=0)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        if page < 1:
            page = self.page_count
        elif page > self.page_count:
            page = 1
        self.page = page
        await interaction.response.edit_message(
            embed=build_blueprint_embed(
                self.result,
                self.name,
                self.category,
                self.material,
                self.mission_type,
                self.contractor,
                mission_page=page,
                quality_values=self.quality_values,
            ),
            view=self,
        )


class BlueprintSelectView(discord.ui.View):
    def __init__(
        self,
        results: list[BlueprintResult],
        category: str | None = None,
        material: str | None = None,
        mission_type: str | None = None,
        contractor: str | None = None,
        page: int = 1,
        has_next: bool = False,
        quality_values: dict[str, float] | None = None,
        *,
        paginate: bool = True,
    ) -> None:
        super().__init__(timeout=300)
        self.category = category
        self.material = material
        self.mission_type = mission_type
        self.contractor = contractor
        self.page = page
        self.has_next = has_next
        self.quality_values = quality_values or {}
        self.add_item(BlueprintSelect(results, self.quality_values))
        if paginate:
            self.previous_page.disabled = page <= 1
            self.next_page.disabled = not has_next
        else:
            self.remove_item(self.previous_page)
            self.remove_item(self.next_page)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=1)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page - 1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot):
            await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
            return

        await interaction.response.defer()
        results = await bot.sources.lookup_blueprints(
            query=None,
            category=self.category,
            material=self.material,
            mission_type=self.mission_type,
            contractor=self.contractor,
            limit=BLUEPRINT_PAGE_SIZE,
            page=page,
        )
        has_next = bool(
            await bot.sources.lookup_blueprints(
                query=None,
                category=self.category,
                material=self.material,
                mission_type=self.mission_type,
                contractor=self.contractor,
                limit=BLUEPRINT_PAGE_SIZE,
                page=page + 1,
            )
        )
        await interaction.edit_original_response(
            embed=build_blueprint_selection_embed(
                results,
                category=self.category,
                material=self.material,
                mission_type=self.mission_type,
                contractor=self.contractor,
                page=page,
                has_next=has_next,
            ),
            view=BlueprintSelectView(
                results,
                category=self.category,
                material=self.material,
                mission_type=self.mission_type,
                contractor=self.contractor,
                page=page,
                has_next=has_next,
                quality_values=self.quality_values,
            ),
        )


item_group = app_commands.Group(name="item", description="Item lookup tools.")

loot_group = app_commands.Group(name="loot", description="Lootable item lookup tools.")


class LootSightingReviewView(discord.ui.View):
    def __init__(self, report_id: int) -> None:
        super().__init__(timeout=None)
        self.report_id = report_id
        approve = discord.ui.Button(
            label="Approve", style=discord.ButtonStyle.success,
            custom_id=f"loot-report:approve:{report_id}",
        )
        reject = discord.ui.Button(
            label="Reject", style=discord.ButtonStyle.danger,
            custom_id=f"loot-report:reject:{report_id}",
        )
        approve.callback = self._approve
        reject.callback = self._reject
        self.add_item(approve)
        self.add_item(reject)

    async def _approve(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_loot_sighting(interaction, self.report_id, True)

    async def _reject(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if isinstance(bot, GameAssistBot):
            await bot.review_loot_sighting(interaction, self.report_id, False)


@loot_group.command(name="search", description="Find a lootable Star Citizen item and its UEX value.")
@app_commands.describe(name="Lootable item name, such as ADP-mk4 Arms Justified.")
async def loot_search_command(interaction: discord.Interaction, name: str) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    result = await bot.sources.lookup_loot_item(name)
    if result is None:
        await interaction.followup.send(
            f"No lootable item matching `{name}` was found in the current Star Citizen Wiki catalog.",
            ephemeral=True,
        )
        return
    sightings = await bot.cache.loot_location_evidence(result.name)
    await interaction.followup.send(embed=build_loot_item_embed(result, sightings), ephemeral=True)


@loot_search_command.autocomplete("name")
async def loot_search_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    names = await bot.sources.autocomplete_loot_items(current)
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names[:25]]


@loot_group.command(name="found", description="Quickly report where you found a lootable item.")
@app_commands.describe(
    name="Lootable item name.",
    location="Named point of interest or facility.",
    celestial_body="Planet or moon, such as Daymar.",
    screenshot="Optional screenshot showing the item or container.",
)
async def loot_found_command(
    interaction: discord.Interaction,
    name: str,
    location: str,
    celestial_body: str | None = None,
    screenshot: discord.Attachment | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if screenshot and not _is_image_attachment(screenshot):
        await interaction.response.send_message("Evidence must be a PNG, JPG, WEBP, or GIF image.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    item = await bot.sources.lookup_loot_item(name)
    if item is None:
        await interaction.followup.send(f"No lootable item matching `{name}` was found.", ephemeral=True)
        return
    report_id = await bot.cache.add_loot_sighting_report(
        item_uuid=item.uuid,
        item_name=item.name,
        location=location.strip()[:300],
        celestial_body=(celestial_body or "").strip()[:100] or None,
        location_type=None,
        game_version=item.game_version,
        notes=None,
        screenshot_url=screenshot.url if screenshot else None,
        reporter_id=interaction.user.id,
        reporter_name=str(interaction.user),
        guild_id=interaction.guild_id,
        channel_id=interaction.channel_id,
    )
    report = await bot.cache.loot_sighting_report(report_id)
    await bot.publish_loot_review(report or {})
    await interaction.followup.send(
        f"Thanks — sighting **#{report_id}** is waiting for Bot Manager review.", ephemeral=True
    )


@loot_found_command.autocomplete("name")
async def loot_found_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    return await loot_search_autocomplete(interaction, current)


@loot_group.command(name="report", description="Report where you found a lootable item.")
@app_commands.describe(
    name="Lootable item name.",
    location="Where you found it, including the facility, mission, or point of interest.",
    game_version="Optional patch observed, such as 4.9.0; defaults to the item's current catalog version.",
    location_type="Optional category, such as bunker, settlement, mission, or asteroid base.",
    screenshot="Optional screenshot showing the item or loot container.",
    notes="Optional directions, container details, mission name, or other verification context.",
)
async def loot_report_command(
    interaction: discord.Interaction,
    name: str,
    location: str,
    game_version: str | None = None,
    location_type: str | None = None,
    screenshot: discord.Attachment | None = None,
    notes: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if screenshot and not _is_image_attachment(screenshot):
        await interaction.response.send_message(
            "The optional evidence attachment must be a PNG, JPG, WEBP, or GIF image.", ephemeral=True
        )
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    item = await bot.sources.lookup_loot_item(name)
    if item is None:
        await interaction.followup.send(
            f"No lootable item matching `{name}` was found. Choose an item from autocomplete and try again.",
            ephemeral=True,
        )
        return
    report_id = await bot.cache.add_loot_sighting_report(
        item_uuid=item.uuid,
        item_name=item.name,
        location=location.strip()[:300],
        location_type=(location_type or "").strip()[:100] or None,
        game_version=(game_version or item.game_version or "").strip()[:50] or None,
        notes=(notes or "").strip()[:1000] or None,
        screenshot_url=screenshot.url if screenshot else None,
        reporter_id=interaction.user.id,
        reporter_name=str(interaction.user),
        guild_id=interaction.guild_id,
        channel_id=interaction.channel_id,
    )
    report = await bot.cache.loot_sighting_report(report_id)
    if not bot.settings.approval_authority:
        await interaction.followup.send(
            f"Loot sighting **#{report_id}** was sent to Peep's private approval queue.", ephemeral=True
        )
        return
    try:
        await bot.publish_loot_review(report or {})
    except (RuntimeError, discord.HTTPException):
        logging.exception("Could not publish loot report %s to the review queue", report_id)
        await interaction.followup.send(
            f"Report **#{report_id}** was saved, but the private review post could not be published yet. "
            "It will be restored when the bot reconnects.",
            ephemeral=True,
        )
        return
    await interaction.followup.send(
        f"Loot sighting **#{report_id}** was submitted privately for Bot Manager review.", ephemeral=True
    )


@loot_report_command.autocomplete("name")
async def loot_report_autocomplete(
    interaction: discord.Interaction, current: str,
) -> list[app_commands.Choice[str]]:
    return await loot_search_autocomplete(interaction, current)


@item_group.command(name="search", description="Search for in-game buyable Star Citizen items.")
@app_commands.describe(
    name="Item name to search.",
    category="Optional category. Start typing to search all choices, including those beyond Discord's first 25.",
    section="Optional item section, such as Systems, Vehicle Weapons, Armor, or Utility.",
    size="Optional item size.",
    location="Optional station, city, outpost, or point of interest.",
)
async def item_search_command(
    interaction: discord.Interaction,
    name: str | None = None,
    category: str | None = None,
    section: str | None = None,
    size: str | None = None,
    location: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if not any([name, category, section, size, location]):
        await interaction.response.send_message("Add an item name or at least one filter.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    results = await bot.sources.lookup_items(
        query=name,
        category=category,
        section=section,
        size=size,
        location=location,
        limit=BLUEPRINT_PAGE_SIZE,
        page=1,
    )
    if not results:
        await interaction.followup.send("No in-game buyable items found for those filters.", ephemeral=True)
        return

    if name and len(results) == 1:
        detail = await bot.sources.lookup_item_by_id(results[0].id, location)
        await interaction.followup.send(
            embed=build_item_locator_embed(detail or results[0], name, category, section, size, location),
            ephemeral=True,
        )
        return

    has_next = bool(
        await bot.sources.lookup_items(
            query=name,
            category=category,
            section=section,
            size=size,
            location=location,
            limit=BLUEPRINT_PAGE_SIZE,
            page=2,
        )
    )
    await interaction.followup.send(
        embed=build_item_locator_selection_embed(results, name, category, section, size, location, page=1, has_next=has_next),
        view=ItemLocatorSelectView(results, name, category, section, size, location, page=1, has_next=has_next),
        ephemeral=True,
    )


@item_search_command.autocomplete("name")
async def item_locator_name_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    names = await bot.sources.autocomplete_items(current)
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names[:25]]


@item_search_command.autocomplete("category")
@item_search_command.autocomplete("section")
@item_search_command.autocomplete("size")
@item_search_command.autocomplete("location")
async def item_locator_filter_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    names = await bot.sources.autocomplete_item_filter(_focused_option_name(interaction), current)
    return [app_commands.Choice(name=name[:100], value=name[:100]) for name in names[:25]]


class ItemLocatorSelect(discord.ui.Select):
    def __init__(self, results: list[ItemLocatorResult], location: str | None = None) -> None:
        self.location = location
        self.results = results[:25]
        options = [
            discord.SelectOption(
                label=result.name[:100],
                description=_item_locator_result_label(result)[:100],
                value=str(result.id),
            )
            for result in self.results
        ]
        super().__init__(
            placeholder="Select an item for buy locations",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot):
            await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
            return

        await interaction.response.defer()
        result = await bot.sources.lookup_item_by_id(int(self.values[0]), self.location)
        if result is None:
            await interaction.edit_original_response(content="That item is no longer available in UEX.", embed=None, view=None)
            return
        await interaction.edit_original_response(embed=build_item_locator_embed(result), view=None)


class ItemLocatorSelectView(discord.ui.View):
    def __init__(
        self,
        results: list[ItemLocatorResult],
        name: str | None = None,
        category: str | None = None,
        section: str | None = None,
        size: str | None = None,
        location: str | None = None,
        page: int = 1,
        has_next: bool = False,
    ) -> None:
        super().__init__(timeout=300)
        self.name = name
        self.category = category
        self.section = section
        self.size = size
        self.location = location
        self.page = page
        self.has_next = has_next
        self.add_item(ItemLocatorSelect(results, location))
        self.previous_page.disabled = page <= 1
        self.next_page.disabled = not has_next

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=1)
    async def previous_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page - 1)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=1)
    async def next_page(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self._show_page(interaction, self.page + 1)

    async def _show_page(self, interaction: discord.Interaction, page: int) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot):
            await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
            return

        await interaction.response.defer()
        results = await bot.sources.lookup_items(
            query=self.name,
            category=self.category,
            section=self.section,
            size=self.size,
            location=self.location,
            limit=BLUEPRINT_PAGE_SIZE,
            page=page,
        )
        has_next = bool(
            await bot.sources.lookup_items(
                query=self.name,
                category=self.category,
                section=self.section,
                size=self.size,
                location=self.location,
                limit=BLUEPRINT_PAGE_SIZE,
                page=page + 1,
            )
        )
        await interaction.edit_original_response(
            embed=build_item_locator_selection_embed(
                results,
                self.name,
                self.category,
                self.section,
                self.size,
                self.location,
                page=page,
                has_next=has_next,
            ),
            view=ItemLocatorSelectView(
                results,
                self.name,
                self.category,
                self.section,
                self.size,
                self.location,
                page=page,
                has_next=has_next,
            ),
        )


inventory_group = app_commands.Group(name="inventory", description="Search your website inventory.")


@inventory_group.command(name="search", description="Search the inventory saved through the website.")
@app_commands.describe(
    item="Item name or notes to search.",
    station="Station or inventory location.",
    category="Inventory category.",
    item_type="Item type.",
    size="Item size.",
    sort_by="How to order the results.",
)
@app_commands.choices(
    sort_by=[
        app_commands.Choice(name="Item name", value="name"),
        app_commands.Choice(name="Station", value="location"),
        app_commands.Choice(name="Category", value="category"),
        app_commands.Choice(name="Quantity", value="quantity"),
        app_commands.Choice(name="Recently updated", value="updated"),
    ]
)
async def inventory_search_command(
    interaction: discord.Interaction,
    item: str | None = None,
    station: str | None = None,
    category: str | None = None,
    item_type: str | None = None,
    size: str | None = None,
    sort_by: app_commands.Choice[str] | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    results = await bot.cache.user_inventory_items(
        interaction.user.id,
        location=station,
        category=category,
        query=item,
        sort_by=sort_by.value if sort_by else "name",
        item_type=item_type,
        item_size=size,
    )
    if not results:
        await interaction.followup.send(
            "No items in your website inventory matched those filters. Sign into the website with this Discord account to add inventory.",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        embed=build_inventory_search_embed(results, item, station, category, item_type, size),
        ephemeral=True,
    )


@inventory_search_command.autocomplete("item")
@inventory_search_command.autocomplete("station")
@inventory_search_command.autocomplete("category")
@inventory_search_command.autocomplete("item_type")
@inventory_search_command.autocomplete("size")
async def inventory_search_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    focused = _focused_option_name(interaction)
    if focused == "item":
        inventory = await bot.cache.user_inventory_items(interaction.user.id)
        values = sorted({str(row["name"]) for row in inventory if row.get("name")}, key=str.casefold)
    else:
        facets = await bot.cache.user_inventory_facets(interaction.user.id)
        values = facets.get(
            {
                "station": "locations",
                "category": "categories",
                "item_type": "item_types",
                "size": "item_sizes",
            }.get(focused, ""),
            [],
        )

    normalized = current.strip().casefold()
    matches = [value for value in values if not normalized or normalized in value.casefold()]
    return [app_commands.Choice(name=value[:100], value=value[:100]) for value in matches[:25]]


trade_group = app_commands.Group(name="trade", description="Trade planning tools.")


def _trade_listing_content(
    user: discord.abc.User,
    listing_type: str,
    price: int,
    quantity: int,
    notes: str | None,
) -> str:
    lines = [
        f"**{listing_type} listing by {user.mention}**",
        "",
        f"**Price:** {price:,} aUEC",
        f"**Quantity:** {quantity:,}",
    ]
    if notes and notes.strip():
        lines.extend(("", f"**Details:** {notes.strip()[:1000]}"))
    lines.extend(("", "Reply in this post if interested."))
    return "\n".join(lines)


@trade_group.command(name="listing", description="Create an item listing with assisted catalog-name selection.")
@app_commands.describe(
    listing_type="Choose whether you want to sell, buy, or trade the item.",
    item="Start typing, then select the exact item name from the catalog.",
    price="Price per item in aUEC.",
    quantity="Number of items included in the listing.",
    notes="Optional condition, availability, or trade details.",
)
@app_commands.choices(
    listing_type=[
        app_commands.Choice(name="WTS — Want to sell", value="WTS"),
        app_commands.Choice(name="WTB — Want to buy", value="WTB"),
        app_commands.Choice(name="WTT — Want to trade", value="WTT"),
    ]
)
async def trade_listing_command(
    interaction: discord.Interaction,
    listing_type: app_commands.Choice[str],
    item: str,
    price: app_commands.Range[int, 1, 2_147_483_647],
    quantity: app_commands.Range[int, 1, 10_000] = 1,
    notes: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    catalog_item = await bot.sources.lookup_trade_item(item)
    if catalog_item is None or catalog_item.name.casefold() != item.strip().casefold():
        await interaction.followup.send(
            "That item name was not an exact catalog match. Start typing the name and select one of the suggestions.",
            ephemeral=True,
        )
        return

    forum_id = await bot.marketplace_forum_id(interaction.guild_id)
    forum = bot.get_channel(forum_id or 0)
    if forum is None and forum_id:
        try:
            forum = await bot.fetch_channel(forum_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            forum = None
    if not isinstance(forum, discord.ForumChannel):
        await interaction.followup.send("The trading forum is currently unavailable.", ephemeral=True)
        return

    tag = discord.utils.find(
        lambda candidate: candidate.name.casefold() == listing_type.value.casefold(),
        forum.available_tags,
    )
    if tag is None:
        await interaction.followup.send(
            f"The marketplace forum needs a **{listing_type.value}** tag. Ask a server manager to add it.", ephemeral=True
        )
        return

    listing_content = _trade_listing_content(interaction.user, listing_type.value, price, quantity, notes)
    created = await forum.create_thread(
        name=catalog_item.name[:100],
        content=listing_content,
        embed=build_trading_item_embed(
            catalog_item,
            listing_type.value,
            _trade_seller_terms(listing_content),
        ),
        applied_tags=[tag],
        auto_archive_duration=10080,
        allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        reason=f"Trading listing created by {interaction.user} ({interaction.user.id})",
    )
    await interaction.followup.send(
        f"Created {created.thread.mention} with the exact catalog name **{catalog_item.name}**.",
        ephemeral=True,
    )


@trade_listing_command.autocomplete("item")
async def trade_listing_item_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    results = await bot.sources.lookup_inventory_items(current, limit=25)
    return [app_commands.Choice(name=result.name[:100], value=result.name[:100]) for result in results[:25]]


@trade_group.command(name="store", description="Create a store from Google Sheets or an Inventory Scanner workbook.")
@app_commands.describe(
    name="Store name shown in the trading forum.",
    description="Brief description of what the store sells.",
    sheet_url="View-only Google Sheets link (choose this or inventory_file).",
    inventory_file="Inventory Scanner .xlsx export (choose this or sheet_url).",
    location="Optional default in-game meetup location.",
    availability="Optional schedule or fulfillment information.",
)
async def trade_store_command(
    interaction: discord.Interaction,
    name: str,
    description: str,
    sheet_url: str | None = None,
    inventory_file: discord.Attachment | None = None,
    location: str | None = None,
    availability: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    if not name.strip() or len(name.strip()) > 100:
        await interaction.followup.send("Store names must be between 1 and 100 characters.", ephemeral=True)
        return
    if not description.strip() or len(description.strip()) > 1500:
        await interaction.followup.send("Store descriptions must be between 1 and 1,500 characters.", ephemeral=True)
        return
    if bool(sheet_url) == bool(inventory_file):
        await interaction.followup.send("Provide exactly one inventory source: a Google Sheets link or an Inventory Scanner .xlsx file.", ephemeral=True)
        return
    upload_data: bytes | None = None
    source_type = "google_sheet"
    try:
        if inventory_file:
            if not inventory_file.filename.casefold().endswith(".xlsx"):
                raise ValueError("Inventory Scanner uploads must be .xlsx files.")
            if inventory_file.size > MAX_STORE_WORKBOOK_BYTES:
                raise ValueError("The Excel inventory file is larger than the 5 MB store limit.")
            upload_data = await inventory_file.read()
            await bot.malware.check_upload(upload_data)
            inventory = parse_store_inventory_xlsx(upload_data)
            source_type = "inventory_workbook"
            source_url = inventory_file.url
        else:
            source_url = str(sheet_url).strip()
            google_sheet_csv_url(source_url)
            inventory = await bot.fetch_trade_store_inventory(source_url)
    except (ValueError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
        await interaction.followup.send(f"I couldn't import that inventory: {exc}", ephemeral=True)
        return

    forum_id = await bot.marketplace_forum_id(interaction.guild_id)
    forum = bot.get_channel(forum_id or 0)
    if not isinstance(forum, discord.ForumChannel):
        try:
            forum = await bot.fetch_channel(forum_id or 0)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            forum = None
    if not isinstance(forum, discord.ForumChannel):
        await interaction.followup.send("The trading forum is currently unavailable.", ephemeral=True)
        return
    tag = discord.utils.find(lambda item: item.name.casefold() == TRADING_STORE_TAG.casefold(), forum.available_tags)
    if tag is None:
        await interaction.followup.send(
            "The marketplace forum needs a **STORE** tag. Ask a server manager to add it.", ephemeral=True
        )
        return

    now = int(discord.utils.utcnow().timestamp())
    store = {
        "owner_id": interaction.user.id,
        "store_name": name.strip(),
        "description": description.strip(),
        "sheet_url": source_url,
        "source_type": source_type,
        "location": (location or "").strip() or None,
        "availability": (availability or "").strip() or None,
    }
    create_options = dict(
        name=f"STORE · {store['store_name']}"[:100],
        content=build_trade_store_content(store),
        embed=build_trade_store_embed(store, inventory.items, now),
        applied_tags=[tag],
        auto_archive_duration=10080,
        allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        reason=f"Trading store created by {interaction.user} ({interaction.user.id})",
    )
    if upload_data is not None and inventory_file is not None:
        create_options["file"] = discord.File(io.BytesIO(upload_data), filename=inventory_file.filename[:100])
    created = await forum.create_thread(**create_options)
    if upload_data is not None and created.message.attachments:
        store["sheet_url"] = created.message.attachments[0].url
        await created.message.edit(content=build_trade_store_content(store), embed=build_trade_store_embed(store, inventory.items, now))
    await bot.cache.save_trade_store(
        {
            **store,
            "guild_id": interaction.guild_id,
            "thread_id": created.thread.id,
            "message_id": created.message.id,
            "content_hash": inventory.content_hash,
            "last_synced_at": now,
            "last_error": None,
        }
    )
    await interaction.followup.send(
        f"Created {created.thread.mention} with {len(inventory.items):,} imported item(s). "
        + ("This uploaded workbook is a snapshot; upload a new workbook when the inventory changes." if source_type == "inventory_workbook" else "The Google Sheet will be checked automatically once per day."),
        ephemeral=True,
    )


@trade_group.command(name="store-refresh", description="Refresh one of your Google Sheets store listings now.")
@app_commands.describe(store="Choose one of your active stores.")
async def trade_store_refresh_command(interaction: discord.Interaction, store: str) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        thread_id = int(store)
    except ValueError:
        await interaction.followup.send("Choose a store from autocomplete.", ephemeral=True)
        return
    record = await bot.cache.trade_store(thread_id)
    if record is None:
        await interaction.followup.send("That active store could not be found.", ephemeral=True)
        return
    if record.get("guild_id") is not None and int(record["guild_id"]) != interaction.guild_id:
        await interaction.followup.send("That store belongs to another Discord server.", ephemeral=True)
        return
    if record.get("guild_id") is None and interaction.guild_id != bot.settings.discord_guild_id:
        await interaction.followup.send("That legacy store belongs to the primary Discord server.", ephemeral=True)
        return
    if int(record["owner_id"]) != interaction.user.id and not _can_manage_admin_commands(interaction, bot.settings):
        await interaction.followup.send("Only the store owner or a Bot Manager can refresh this store.", ephemeral=True)
        return
    success, message = await bot.sync_trade_store(record, force=True)
    await interaction.followup.send(("✅ " if success else "⚠️ ") + message, ephemeral=True)


@trade_store_refresh_command.autocomplete("store")
async def trade_store_refresh_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []
    stores = await bot.cache.trade_stores(
        owner_id=interaction.user.id,
        guild_id=interaction.guild_id,
        include_legacy=interaction.guild_id == bot.settings.discord_guild_id,
    )
    normalized = current.strip().casefold()
    matches = [store for store in stores if not normalized or normalized in str(store["store_name"]).casefold()]
    return [
        app_commands.Choice(name=str(store["store_name"])[:100], value=str(store["thread_id"]))
        for store in matches[:25]
    ]


@trade_group.command(name="routing", description="Find Star Citizen trade route candidates from UEX.")
@app_commands.describe(
    starting_point="Required starting trade terminal for the circular route.",
    ship="Ship for route planning.",
    investment="aUEC investment for route planning.",
    max_stops="Maximum route stops, from 2 to 5.",
    stay_system="Optional star system to keep the full loop inside.",
)
async def trade_routing_command(
    interaction: discord.Interaction,
    starting_point: str,
    ship: str = "Ironclad Assault",
    investment: int = 1_000_000,
    max_stops: int = 5,
    stay_system: str | None = None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if investment <= 0:
        await interaction.response.send_message("Investment must be greater than 0 aUEC.", ephemeral=True)
        return
    if max_stops < 2 or max_stops > 5:
        await interaction.response.send_message("Circular routes need max stops between 2 and 5.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    ship_result = await bot.sources.lookup_ship(ship)
    if ship_result is None:
        await interaction.followup.send(f"No ship or vehicle found for `{ship}`.", ephemeral=True)
        return
    if ship_result.cargo_capacity is None or ship_result.cargo_capacity <= 0:
        await interaction.followup.send(f"`{ship_result.name}` does not have a usable cargo capacity for trade routing.", ephemeral=True)
        return

    result = await bot.sources.lookup_trade_routes(
        ship_result.name,
        ship_result.cargo_capacity,
        starting_point,
        investment,
        max_stops,
        stay_system,
        True,
    )
    if result is None or not result.legs:
        await interaction.followup.send(
            "No profitable UEX circular route found from that starting point right now.",
            ephemeral=True,
        )
        return

    embed = build_trade_route_embed(result, starting_point, max_stops, stay_system)
    await interaction.followup.send(embed=embed, ephemeral=True)


@trade_routing_command.autocomplete("starting_point")
async def trade_starting_point_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    locations = await bot.sources.autocomplete_trade_locations(current)
    return [
        app_commands.Choice(name=location[:100], value=location[:100])
        for location in locations[:25]
    ]


@trade_routing_command.autocomplete("ship")
async def trade_ship_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        return []

    names = await bot.sources.autocomplete_ships(current)
    return [
        app_commands.Choice(name=name[:100], value=name[:100])
        for name in names[:25]
    ]


@trade_routing_command.autocomplete("stay_system")
async def trade_system_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    return await commodity_system_autocomplete(interaction, current)


admin_group = app_commands.Group(name="admin", description="Bot management commands.")


def admin_command_path(command: str) -> str:
    """Return the active application's management command path."""
    return f"/{admin_group.name} {command}"


def build_native_admin_embed(guild: discord.Guild, modules: dict[str, dict[str, object]], pending: int = 0) -> discord.Embed:
    embed = discord.Embed(
        title=f"SC Companion Admin — {guild.name}",
        description="Choose enabled tools, configure channels, and set up optional Awards and Reputation. All settings apply to this Discord only.",
        color=discord.Color.blurple(),
    )
    for key, definition in BOT_MODULES.items():
        item = modules[key]
        destination = f" <#{item['channel_id']}>" if item.get("channel_id") else " any channel"
        commands = " ".join(f"`/{command}`" for command in definition["commands"])
        embed.add_field(name=str(definition["label"]), value=("Enabled —" if item["enabled"] else "Disabled —") + destination + f"\n{commands}", inline=True)
    if pending:
        embed.add_field(name="Central reviews", value=f"{pending} pending", inline=False)
    embed.set_footer(text="Changes are isolated to this Discord server. Global approved game knowledge remains shared.")
    return embed


def build_bot_setup_guide_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Set Up SC Companion",
        description="The server owner or a member with Manage Server starts setup. After selecting administrator roles, those roles configure the bot.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="1. Open the panel",
        value=f"Type `{admin_command_path('panel')}`. Choose the roles that can configure SC Companion, or let the bot create its own admin role.",
        inline=False,
    )
    embed.add_field(
        name="2. Choose channel setup",
        value="Choose **Automatic** or **Manual** in Channel setup.",
        inline=False,
    )
    embed.add_field(
        name="3. Pick the features",
        value="Use the enabled-features selector. Awards and Reputation can be enabled there too; select or create any required manager roles.",
        inline=False,
    )
    embed.add_field(
        name="4. Finish and test",
        value=("For manual setup, choose each destination in Channel assignments. Select **Save settings** or **Save & repair**. "
               f"Then type `{admin_command_path('health')}` and try one enabled command."),
        inline=False,
    )
    embed.add_field(
        name="What the bot makes",
        value="The bot makes an **about-the-bot** page and a **feedback-and-issues** forum. It also adds command examples to the channels you choose.",
        inline=False,
    )
    embed.add_field(
        name="Need help?",
        value="Open the full panel at [sccompanion.org](https://sccompanion.org), or send a ticket in **feedback-and-issues**.",
        inline=False,
    )
    embed.set_footer(text="Settings only change this Discord server. They do not change other servers.")
    return embed


def build_first_run_setup_embed(*, can_manage_channels: bool = True) -> discord.Embed:
    embed = discord.Embed(
        title="Finish setting up SC Companion",
        description=("Choose **Open Admin Panel** to select who can administer SC Companion first, then configure features and channels. "
                     f"Server managers can also type `{admin_command_path('panel')}`."),
        color=discord.Color.blurple(),
    )
    embed.add_field(name="What happens next?", value="Select existing administrator roles or create an SC Companion Admin role. Then choose channels and features.", inline=False)
    if not can_manage_channels:
        embed.add_field(
            name="One permission is still needed",
            value=("Give the bot **Manage Channels** before choosing automatic setup. "
                   "A server owner can update the bot role in **Server Settings → Roles**."),
            inline=False,
        )
    embed.set_footer(text="This setup notice is removed after the server settings are saved.")
    return embed


class NativeAdminModuleSelect(discord.ui.Select):
    def __init__(self, modules: dict[str, dict[str, object]]) -> None:
        options = [discord.SelectOption(label=str(value["label"]), value=key,
                                        description=", ".join(f"/{command}" for command in value["commands"])[:100],
                                        default=bool(modules[key]["enabled"]))
                   for key, value in BOT_MODULES.items()]
        super().__init__(placeholder="Choose enabled features", min_values=0, max_values=len(options), options=options)

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_manage_setup(interaction, bot):
            await interaction.response.send_message("You do not have permission to change these settings.", ephemeral=True)
            return
        await interaction.response.defer()
        stored = await bot.cache.guild_bot_settings(interaction.guild.id)
        modules = normalize_module_settings(stored.get("modules") if stored else None)
        enabled = set(self.values)
        for key in modules:
            modules[key]["enabled"] = key in enabled
        await bot.cache.save_guild_bot_settings(interaction.guild.id, interaction.guild.name, modules, interaction.user.id)
        await bot.apply_discord_setup(interaction.guild, queue_if_busy=True)
        pending = len(await bot.cache.pending_review_requests()) if interaction.guild.id == bot.settings.discord_guild_id else 0
        refreshed = await bot.cache.guild_bot_settings(interaction.guild.id)
        mode = str((refreshed or {}).get("channel_setup_mode") or "manual")
        await interaction.edit_original_response(embed=build_native_admin_embed(interaction.guild, modules, pending), view=NativeAdminView(modules, mode, awards_available=_award_features_available(interaction, interaction.client), development_available=destination_available(interaction.client.settings, interaction.guild_id)))


class ChannelSetupChoiceView(discord.ui.View):
    def __init__(self, modules: dict[str, dict[str, object]]) -> None:
        super().__init__(timeout=900)
        self.modules = modules

    async def save_choice(self, interaction: discord.Interaction, mode: str) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_manage_setup(interaction, bot):
            await interaction.response.send_message("You do not have permission to choose channel setup.", ephemeral=True)
            return
        if (
            interaction.guild.me is None
            or not interaction.guild.me.guild_permissions.manage_channels
        ):
            await interaction.response.send_message(
                "SC Companion needs the **Manage Channels** permission before it can complete setup. "
                "Enable that permission for the bot role, then choose a setup mode again.",
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        await bot.cache.save_guild_bot_settings(
            interaction.guild.id, interaction.guild.name, self.modules, interaction.user.id, mode
        )
        # This creates the shared About and Feedback destinations only after the
        # manager chooses a setup mode. Automatic mode also creates enabled
        # feature channels; manual mode leaves those assignments to the wizard.
        await bot.apply_discord_setup(interaction.guild, queue_if_busy=True)
        await interaction.edit_original_response(
            embed=build_native_admin_embed(interaction.guild, self.modules),
            view=NativeAdminView(self.modules, mode, awards_available=_award_features_available(interaction, interaction.client), development_available=destination_available(interaction.client.settings, interaction.guild_id)),
        )

    @discord.ui.button(label="Let the bot set up channels", style=discord.ButtonStyle.primary)
    async def automatic(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.save_choice(interaction, "automatic")

    @discord.ui.button(label="I will set up channels", style=discord.ButtonStyle.secondary)
    async def manual(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.save_choice(interaction, "manual")


def manual_channel_steps(modules: dict[str, dict[str, object]]) -> list[tuple[str, str]]:
    steps: list[tuple[str, str]] = []
    for key, item in modules.items():
        if not item["enabled"]:
            continue
        steps.append((key, "channel_id"))
        if key == "trade_tools":
            steps.append((key, "resource_channel_id"))
    return steps


def timer_dashboard_channel_id(modules: dict[str, dict[str, object]]) -> int | None:
    timers = modules.get("timers")
    if not timers or not timers.get("enabled") or not timers.get("channel_id"):
        return None
    return int(timers["channel_id"])


def automatic_cleanup_channel_ids(modules: dict[str, dict[str, object]]) -> set[int]:
    return {
        int(channel_id)
        for item in modules.values()
        for channel_id in (item.get("channel_id"), item.get("resource_channel_id"))
        if channel_id
    }


def automatic_cleanup_channel_names(modules: dict[str, dict[str, object]]) -> set[str]:
    names = {
        key.replace("_", "-") for key, item in modules.items() if item.get("enabled")
    }
    names.update({"marketplace", "about-the-bot", "feedback-and-issues"})
    return names


class ManualChannelSelect(discord.ui.ChannelSelect):
    def __init__(self, module_key: str, field_name: str) -> None:
        channel_types = ([discord.ChannelType.forum] if field_name == "resource_channel_id"
                         else [discord.ChannelType.text, discord.ChannelType.news])
        feature_label = str(BOT_MODULES[module_key]["label"])
        label = (f"Choose a marketplace forum for {feature_label}"
                 if field_name == "resource_channel_id" else f"Choose a channel for {feature_label}")
        super().__init__(placeholder=label, min_values=1, max_values=1, channel_types=channel_types)
        self.module_key = module_key
        self.field_name = field_name

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if isinstance(view, ManualChannelWizardView):
            await view.save_selection(interaction, int(self.values[0].id))


class ManualChannelWizardView(discord.ui.View):
    def __init__(self, modules: dict[str, dict[str, object]], step_index: int = 0) -> None:
        super().__init__(timeout=900)
        self.modules = modules
        self.steps = manual_channel_steps(modules)
        self.step_index = step_index
        if self.steps and step_index < len(self.steps):
            module_key, field_name = self.steps[step_index]
            self.add_item(ManualChannelSelect(module_key, field_name))
        is_marketplace = bool(self.steps and self.steps[step_index][1] == "resource_channel_id")
        any_channel = discord.ui.Button(
            label="Disable Marketplace" if is_marketplace else "Use Any Channel",
            style=discord.ButtonStyle.secondary,
        )
        any_channel.callback = self.use_any_channel
        any_channel.disabled = not bool(self.steps)
        self.add_item(any_channel)
        back = discord.ui.Button(label="Back to Panel", style=discord.ButtonStyle.secondary)
        back.callback = self.back_to_panel
        self.add_item(back)

    def embed(self) -> discord.Embed:
        if not self.steps:
            return discord.Embed(title="No features selected",
                                 description="Go back and select at least one feature first.",
                                 color=discord.Color.orange())
        module_key, field_name = self.steps[self.step_index]
        label = str(BOT_MODULES[module_key]["label"])
        instruction = (f"Choose the **marketplace forum for {label}**."
                       if field_name == "resource_channel_id"
                       else f"Choose a **channel for {label}**.")
        return discord.Embed(
            title=f"Assign Channels — Step {self.step_index + 1} of {len(self.steps)}",
            description=instruction,
            color=discord.Color.blurple(),
        )

    async def save_selection(self, interaction: discord.Interaction, channel_id: int | None) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_manage_setup(interaction, bot):
            await interaction.response.send_message("You do not have permission to assign channels.", ephemeral=True)
            return
        await interaction.response.defer()
        module_key, field_name = self.steps[self.step_index]
        self.modules[module_key][field_name] = channel_id
        await bot.cache.save_guild_bot_settings(
            interaction.guild.id, interaction.guild.name, self.modules, interaction.user.id, "manual"
        )
        if field_name == "resource_channel_id" and channel_id is not None:
            forum = interaction.guild.get_channel(channel_id)
            if isinstance(forum, discord.ForumChannel):
                command_channel_id = self.modules[module_key].get("channel_id")
                await bot.configure_marketplace_forum(
                    forum, int(command_channel_id) if command_channel_id else None
                )
        next_index = self.step_index + 1
        if next_index < len(self.steps):
            next_view = ManualChannelWizardView(self.modules, next_index)
            await interaction.edit_original_response(embed=next_view.embed(), view=next_view)
            return
        await bot.apply_discord_setup(interaction.guild, queue_if_busy=True)
        embed = build_native_admin_embed(interaction.guild, self.modules)
        embed.description = "Manual channel setup is complete. You can change these choices at any time."
        await interaction.edit_original_response(embed=embed, view=NativeAdminView(self.modules, "manual", awards_available=_award_features_available(interaction, interaction.client), development_available=destination_available(interaction.client.settings, interaction.guild_id)))

    async def use_any_channel(self, interaction: discord.Interaction) -> None:
        await self.save_selection(interaction, None)

    async def back_to_panel(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            embed=build_native_admin_embed(interaction.guild, self.modules),
            view=NativeAdminView(self.modules, "manual", awards_available=_award_features_available(interaction, interaction.client), development_available=destination_available(interaction.client.settings, interaction.guild_id)),
        )


class ConfirmBotUninstallView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=300)

    @discord.ui.button(label="Delete Bot Setup and Uninstall", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_uninstall_bot(interaction, bot):
            await interaction.response.send_message("Only the server owner can uninstall SC Companion.", ephemeral=True)
            return
        guild = interaction.guild
        stored = await bot.cache.guild_bot_settings(guild.id)
        modules = normalize_module_settings(stored.get("modules") if stored else None)
        automatic = bool(stored and stored.get("channel_setup_mode") == "automatic")
        setup_channel_ids: set[int] = set()
        for cache_key in (
            f"guild:{guild.id}:about-channel",
            f"guild:{guild.id}:sc-companion-feedback-forum",
        ):
            channel_id = await bot.cache.get(cache_key)
            if isinstance(channel_id, int):
                setup_channel_ids.add(channel_id)

        # Older installations did not save the About channel ID. Confirm that the
        # cached About panel message belongs to this bot before treating the named
        # channel as bot-owned.
        if not any(
            getattr(guild.get_channel(channel_id), "name", None) == "about-the-bot"
            for channel_id in setup_channel_ids
        ):
            about = discord.utils.find(lambda item: item.name == "about-the-bot", guild.text_channels)
            panel_message_id = await bot.cache.get(f"guild:{guild.id}:about-panel-message")
            if isinstance(about, discord.TextChannel) and panel_message_id and bot.user is not None:
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    panel_message = await about.fetch_message(int(panel_message_id))
                    if panel_message.author.id == bot.user.id:
                        setup_channel_ids.add(about.id)
        await interaction.response.edit_message(
            content="Uninstalling SC Companion and cleaning up its channels…", embed=None, view=None
        )
        lease_holder = secrets.token_hex(16)
        lease_acquired = False
        for _ in range(5):
            lease_acquired = await bot.cache.acquire_guild_setup_lease(guild.id, lease_holder)
            if lease_acquired:
                break
            await asyncio.sleep(1)
        if not lease_acquired:
            await interaction.edit_original_response(
                content="SC Companion is still finishing channel setup. Wait a few seconds and run `/admin uninstall` again."
            )
            return

        # Remove configuration before deleting channels so another worker cannot
        # interpret uninstall deletions as damage that should be recovered.
        await bot.cache.record_guild_installation(guild.id, guild.name, guild.member_count, active=False)
        await bot.cache.purge_guild_data(guild.id)
        if automatic:
            category = discord.utils.find(lambda item: item.name.casefold() in SC_COMPANION_CATEGORY_ALIASES, guild.categories)
            cleanup_ids = automatic_cleanup_channel_ids(modules)
            cleanup_names = automatic_cleanup_channel_names(modules)
            if category is not None:
                original_children = list(category.channels)
                for channel in original_children:
                    if channel.id in cleanup_ids or channel.name in cleanup_names:
                        with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                            await channel.delete(reason="SC Companion confirmed uninstall")
                if not any(
                    channel.id not in cleanup_ids and channel.name not in cleanup_names
                    for channel in original_children
                ):
                    with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                        await category.delete(reason="SC Companion confirmed uninstall")
        for channel_id in setup_channel_ids:
            channel = guild.get_channel(channel_id)
            if channel is not None:
                with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
                    await channel.delete(reason="SC Companion confirmed uninstall")
        await guild.leave()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await interaction.response.edit_message(content="Uninstall canceled. Nothing was changed.", embed=None, view=None)


def build_uninstall_warning_embed() -> discord.Embed:
    return discord.Embed(
        title="Uninstall SC Companion?",
        description=("This removes the bot's saved settings. If the bot used automatic setup, it also deletes the "
                     "feature channels and marketplace it created inside the **SC Companion** category, then removes "
                     "the bot from this Discord. The bot-created **about-the-bot** page and **feedback-and-issues** "
                     "forum are also deleted. Manually selected channels are not deleted."),
        color=discord.Color.red(),
    )


class AwardManagerRoleSelect(discord.ui.RoleSelect):
    def __init__(self) -> None:
        super().__init__(placeholder="Choose the award manager role", min_values=1, max_values=1, row=1)

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not _award_features_available(interaction, bot):
            await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
            return
        if not await _can_configure_optional_features(interaction, bot):
            await interaction.response.send_message("You need a configured SC Companion administrator role to change the award manager role.", ephemeral=True)
            return
        if self.values[0].is_default() or self.values[0].managed:
            await interaction.response.send_message("Choose a dedicated unmanaged award-manager role.", ephemeral=True)
            return
        settings = await bot.cache.award_settings(interaction.guild.id)
        await bot.cache.save_award_settings(
            interaction.guild.id, settings["enabled"], self.values[0].id, interaction.user.id,
            settings.get("announcement_channel_id"),
        )
        await interaction.response.send_message(f"Award managers set to {self.values[0].mention}.", ephemeral=True)


class AwardAnnouncementChannelSelect(discord.ui.ChannelSelect):
    def __init__(self) -> None:
        super().__init__(placeholder="Choose the award announcement channel", min_values=1, max_values=1,
                         channel_types=[discord.ChannelType.text, discord.ChannelType.news], row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_configure_optional_features(interaction, bot):
            await interaction.response.send_message("You need a configured SC Companion administrator role to set this channel.", ephemeral=True)
            return
        settings = await bot.cache.award_settings(interaction.guild.id)
        channel = self.values[0]
        await bot.cache.save_award_settings(
            interaction.guild.id, settings["enabled"], settings.get("manager_role_id"), interaction.user.id, channel.id
        )
        await interaction.response.send_message(f"Award announcements will be posted in {channel.mention}.", ephemeral=True)


class AwardAdminView(discord.ui.View):
    def __init__(self, modules: dict[str, dict[str, object]]) -> None:
        super().__init__(timeout=900)
        self.modules = modules
        self.add_item(AwardManagerRoleSelect())
        self.add_item(AwardAnnouncementChannelSelect())

    @discord.ui.button(label="Enable / Disable", style=discord.ButtonStyle.primary, emoji="🏆", row=0)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not _award_features_available(interaction, bot):
            await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
            return
        if not await _can_configure_optional_features(interaction, bot):
            await interaction.response.send_message("You need a configured SC Companion administrator role to enable or disable awards.", ephemeral=True)
            return
        settings = await bot.cache.award_settings(interaction.guild.id)
        await bot.cache.save_award_settings(
            interaction.guild.id, not settings["enabled"], settings.get("manager_role_id"), interaction.user.id,
            settings.get("announcement_channel_id"),
        )
        await bot.cache.request_public_discord_setup(interaction.guild.id)
        await interaction.response.send_message(
            f"Award system {'enabled' if not settings['enabled'] else 'disabled'}.", ephemeral=True
        )

    @discord.ui.button(label="Create Manager Role", style=discord.ButtonStyle.secondary, emoji="👥", row=0)
    async def create_manager_role(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not _award_features_available(interaction, bot):
            await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
            return
        if not await _can_configure_optional_features(interaction, bot):
            await interaction.response.send_message("You need a configured SC Companion administrator role to create the award manager role.", ephemeral=True)
            return
        if interaction.guild.me is None or not interaction.guild.me.guild_permissions.manage_roles:
            await interaction.response.send_message("SC Companion needs Manage Roles permission first.", ephemeral=True)
            return
        role = discord.utils.find(lambda item: item.name.casefold() == "award manager" and not item.managed,
                                  interaction.guild.roles)
        if role is None:
            role = await interaction.guild.create_role(
                name="Award Manager", mentionable=True, reason="SC Companion award manager setup"
            )
        settings = await bot.cache.award_settings(interaction.guild.id)
        await bot.cache.save_award_settings(
            interaction.guild.id, settings["enabled"], role.id, interaction.user.id,
            settings.get("announcement_channel_id"),
        )
        await interaction.response.send_message(
            f"Award managers set to {role.mention}. Assign that role to the members who should manage awards.",
            ephemeral=True,
        )

    @discord.ui.button(label="Create Awards Category", style=discord.ButtonStyle.secondary, row=0)
    async def create_channel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_configure_optional_features(interaction, bot):
            await interaction.response.send_message("You need a configured SC Companion administrator role to create this category.", ephemeral=True)
            return
        if interaction.guild.me is None or not interaction.guild.me.guild_permissions.manage_channels:
            await interaction.response.send_message("SC Companion needs Manage Channels permission first.", ephemeral=True)
            return
        if interaction.guild.id != bot.settings.award_test_guild_id:
            settings = await bot.cache.award_settings(interaction.guild.id)
            if not settings["enabled"]:
                await interaction.response.send_message("Enable Awards first.", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)
            await bot.cache.set(f"guild:{interaction.guild.id}:award-setup-requested", True, 315360000)
            await bot.cache.request_public_discord_setup(interaction.guild.id)
            await interaction.followup.send("Awards channel and panel setup queued.", ephemeral=True)
            return
        channel = await bot.repair_pilot_award_channels(interaction.guild, interaction.user.id)
        await interaction.response.send_message(
            f"Awards category repaired and announcements set to {channel.mention}.", ephemeral=True
        )

    @discord.ui.button(label="Back", style=discord.ButtonStyle.secondary, row=0)
    async def back(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await interaction.response.edit_message(
            embed=build_native_admin_embed(interaction.guild, self.modules), view=NativeAdminView(self.modules, awards_available=_award_features_available(interaction, interaction.client), development_available=destination_available(interaction.client.settings, interaction.guild_id))
        )


class ReputationSetupRoleSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="Choose the reputation reviewer role", min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        role = self.values[0]
        if role.is_default() or role.managed:
            await interaction.response.send_message("Choose a dedicated, unmanaged reviewer role, not @everyone.", ephemeral=True)
            return
        key = _reputation_settings_key(interaction.guild_id)
        settings = await interaction.client.cache.get(key) or {}
        settings["reviewer_role_id"] = role.id
        await interaction.client.cache.set(key, settings, 315360000)
        await interaction.response.send_message("Reviewer role saved. Use Enable & Create / Repair to apply it to the channels.", ephemeral=True)


class ReputationAdminView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=900)
        self.add_item(ReputationSetupRoleSelect())

    async def interaction_check(self, interaction: discord.Interaction):
        bot = interaction.client
        if (isinstance(bot, GameAssistBot) and interaction.guild is not None
                and await _can_configure_optional_features(interaction, bot)):
            return True
        await interaction.response.send_message("Reputation setup requires a configured SC Companion administrator role.", ephemeral=True)
        return False

    @discord.ui.button(label="Enable & Create / Repair", style=discord.ButtonStyle.primary)
    async def enable(self, interaction: discord.Interaction, button: discord.ui.Button):
        bot = interaction.client
        key = _reputation_settings_key(interaction.guild_id)
        settings = await bot.cache.get(key) or {}
        if not settings.get("reviewer_role_id") or interaction.guild.get_role(int(settings["reviewer_role_id"])) is None:
            await interaction.response.send_message("Choose an existing reviewer role first.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        settings["enabled"] = True
        await bot.cache.set(key, settings, 315360000)
        if interaction.guild_id != bot.settings.award_test_guild_id:
            await bot.cache.set(f"guild:{interaction.guild_id}:reputation-setup-requested", True, 315360000)
            await bot.cache.request_public_discord_setup(interaction.guild_id)
            await interaction.followup.send("Reputation enabled. Private review and activity channel setup queued.", ephemeral=True)
            return
        try:
            await bot.ensure_reputation_submission_channels(interaction.guild)
        except (discord.HTTPException, RuntimeError):
            await interaction.followup.send("Settings saved, but channel setup failed. Check the bot's channel and message permissions, then retry.", ephemeral=True)
            return
        await interaction.followup.send("Reputation enabled. Application, private review, and activity channels/panels are ready.", ephemeral=True)

    @discord.ui.button(label="Disable Reputation", style=discord.ButtonStyle.secondary)
    async def disable(self, interaction: discord.Interaction, button: discord.ui.Button):
        key = _reputation_settings_key(interaction.guild_id)
        settings = await interaction.client.cache.get(key) or {}
        settings["enabled"] = False
        await interaction.client.cache.set(key, settings, 315360000)
        if interaction.guild_id != interaction.client.settings.award_test_guild_id:
            await interaction.client.cache.clear_discord_voice_sessions(interaction.guild_id)
        interaction.client._activity_tracking_guilds.discard(interaction.guild_id)
        await interaction.client.cache.request_public_discord_setup(interaction.guild_id)
        await interaction.response.send_message("Reputation submissions disabled. Existing records and channels are preserved.", ephemeral=True)


class NativeAdminView(discord.ui.View):
    def __init__(self, modules: dict[str, dict[str, object]], setup_mode: str = "manual",
                 awards_available: bool = False, development_available: bool = False) -> None:
        super().__init__(timeout=900)
        self.modules = modules
        self.add_item(NativeAdminModuleSelect(modules))
        setup = discord.ui.Button(label=f"Channels: {'Bot setup' if setup_mode == 'automatic' else 'Manual'}",
                                  style=discord.ButtonStyle.secondary, emoji="⚙️")
        setup.callback = self.show_channel_choice
        self.add_item(setup)
        if setup_mode == "manual":
            assign = discord.ui.Button(label="Next: Assign Channels", style=discord.ButtonStyle.primary, emoji="➡️")
            assign.callback = self.assign_channels
            self.add_item(assign)
        else:
            create = discord.ui.Button(label="Next: Create Channels", style=discord.ButtonStyle.primary, emoji="➡️")
            create.callback = self.create_channels
            self.add_item(create)
        guide = discord.ui.Button(label="Setup Guide", style=discord.ButtonStyle.secondary, emoji="📘")
        guide.callback = self.show_guide
        self.add_item(guide)
        if awards_available:
            reputation = discord.ui.Button(label="Reputation Setup", style=discord.ButtonStyle.secondary)
            reputation.callback = self.show_reputation
            self.add_item(reputation)
        if development_available:
            development = discord.ui.Button(label="Development Announcements", style=discord.ButtonStyle.secondary)
            development.callback = setup_development_announcements
            self.add_item(development)
        if awards_available:
            awards = discord.ui.Button(label="Award Setup", style=discord.ButtonStyle.secondary, emoji="🏆")
            awards.callback = self.show_awards
            self.add_item(awards)
        self.add_item(discord.ui.Button(label="Open full website panel", style=discord.ButtonStyle.link, url="https://sccompanion.org"))
        uninstall = discord.ui.Button(label="Uninstall Bot", style=discord.ButtonStyle.danger, emoji="🗑️")
        uninstall.callback = self.show_uninstall
        self.add_item(uninstall)

    async def show_guide(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(embed=build_bot_setup_guide_embed(), ephemeral=True)

    async def show_reputation(self, interaction: discord.Interaction):
        view = ReputationAdminView()
        if not await view.interaction_check(interaction):
            return
        settings = await interaction.client.cache.get(_reputation_settings_key(interaction.guild_id)) or {}
        embed = discord.Embed(title="Reputation Setup", description=(
            "Choose a reviewer role, then enable and create/repair the application panel, private review queue, "
            "and activity channel. These settings are shared with the website."), color=discord.Color.blue())
        embed.add_field(name="Status", value="Enabled" if settings.get("enabled") else "Disabled")
        embed.add_field(name="Reviewer role", value=f"<@&{settings['reviewer_role_id']}>" if settings.get("reviewer_role_id") else "Not selected")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def show_awards(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not _award_features_available(interaction, bot):
            await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
            return
        settings = await bot.cache.award_settings(interaction.guild.id)
        embed = discord.Embed(
            title="SC Companion Award Setup",
            description=("Enable this optional system, choose the role that manages awards, and create the dedicated "
                         "Awards & Progress category for guidelines, criteria, reports, and announcements."),
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Status", value="Enabled" if settings["enabled"] else "Disabled", inline=True)
        embed.add_field(name="Manager role", value=(f"<@&{settings['manager_role_id']}>"
                                                       if settings.get("manager_role_id") else "Server owner only"), inline=True)
        embed.add_field(name="Announcement channel", value=(f"<#{settings['announcement_channel_id']}>"
                                                              if settings.get("announcement_channel_id") else "Not set"), inline=True)
        await interaction.response.edit_message(embed=embed, view=AwardAdminView(self.modules))

    async def show_uninstall(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=build_uninstall_warning_embed(), view=ConfirmBotUninstallView(), ephemeral=True
        )

    async def assign_channels(self, interaction: discord.Interaction) -> None:
        view = ManualChannelWizardView(self.modules)
        await interaction.response.edit_message(embed=view.embed(), view=view)

    async def create_channels(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_manage_setup(interaction, bot):
            await interaction.response.send_message(
                "You do not have permission to create bot channels.", ephemeral=True
            )
            return
        if interaction.guild.me is None or not interaction.guild.me.guild_permissions.manage_channels:
            await interaction.response.send_message(
                "SC Companion needs the **Manage Channels** permission before it can create channels. "
                "Enable that permission for the bot role, then press **Next: Create Channels** again.",
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        await bot.ensure_about_panel(interaction.guild)
        await interaction.edit_original_response(
            embed=build_native_admin_embed(interaction.guild, self.modules),
            view=NativeAdminView(self.modules, "automatic", awards_available=_award_features_available(interaction, bot), development_available=destination_available(bot.settings, interaction.guild_id)),
        )

    async def show_channel_choice(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="How should channels be set up?",
            description=("Choose **Let the bot set up channels** to make one channel for every feature you turn on. "
                         "Choose **I will set up channels** if you want to pick the channels yourself."),
            color=discord.Color.blurple(),
        )
        await interaction.response.edit_message(embed=embed, view=ChannelSetupChoiceView(self.modules))


class FirstRunSetupView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Admin Panel", style=discord.ButtonStyle.primary,
                       emoji="⚙️", custom_id="sc-companion:first-run-admin-panel")
    async def open_panel(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await respond_with_admin_panel(interaction)


async def respond_with_admin_panel(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild is None:
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if bot.settings.runtime_profile == "public":
        from src.setup_access import AdminAccessPanel, bootstrap_permitted, can_configure_public_bot
        from src.setup_panel import UnifiedAdminPanel
        policy = await bot.cache.guild_admin_access(interaction.guild.id)
        if policy is None:
            if not bootstrap_permitted(interaction, None):
                await interaction.response.send_message("A server owner or member with Manage Server permission must select the bot's administrator roles first.", ephemeral=True)
                return
            await interaction.response.send_message(view=AdminAccessPanel(interaction.guild, interaction.user.id, None), ephemeral=True)
            return
        if not await can_configure_public_bot(interaction, bot):
            await interaction.response.send_message("You need one of the server's configured SC Companion administrator roles to open this panel.", ephemeral=True)
            return
        await interaction.response.send_message(view=await UnifiedAdminPanel.open(interaction), ephemeral=True)
        return
    if not await _can_manage_setup(interaction, bot):
        await interaction.response.send_message("You do not have permission to open this panel.", ephemeral=True)
        return
    stored = await bot.cache.guild_bot_settings(interaction.guild.id)
    modules = normalize_module_settings(stored.get("modules") if stored else None,
                                        enabled_default=interaction.guild.id == bot.settings.discord_guild_id)
    if stored is None and interaction.guild.id != bot.settings.discord_guild_id:
        embed = discord.Embed(
            title="Welcome to SC Companion",
            description=("First, choose how you want to set up channels. The bot can make them for you, "
                         "or you can pick each channel yourself."),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, view=ChannelSetupChoiceView(modules), ephemeral=True)
        return
    pending = len(await bot.cache.pending_review_requests()) if interaction.guild.id == bot.settings.discord_guild_id else 0
    await interaction.response.send_message(
        embed=build_native_admin_embed(interaction.guild, modules, pending),
        view=NativeAdminView(
            modules, str((stored or {}).get("channel_setup_mode") or "manual"),
            awards_available=_award_features_available(interaction, bot), development_available=destination_available(bot.settings, interaction.guild_id),
        ),
        ephemeral=True,
    )


@app_commands.command(name="setup", description="Open SC Companion setup for this server.")
@app_commands.guild_only()
async def setup_command(interaction: discord.Interaction) -> None:
    await respond_with_admin_panel(interaction)


@admin_group.command(name="panel", description="Open this server's native bot administration panel.")
async def admin_panel_command(interaction: discord.Interaction) -> None:
    await respond_with_admin_panel(interaction)


@admin_group.command(name="access", description="Choose which Discord roles can configure SC Companion.")
@app_commands.guild_only()
async def admin_access_command(interaction: discord.Interaction) -> None:
    from src.setup_access import AdminAccessPanel, bootstrap_permitted
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild is None or bot.settings.runtime_profile != "public":
        await interaction.response.send_message("This access panel is for the public SC Companion bot.", ephemeral=True)
        return
    policy = await bot.cache.guild_admin_access(interaction.guild.id)
    if not bootstrap_permitted(interaction, policy):
        await interaction.response.send_message("Only the server owner can change saved administrator roles.", ephemeral=True)
        return
    await interaction.response.send_message(view=AdminAccessPanel(interaction.guild, interaction.user.id, policy), ephemeral=True)


@admin_group.command(name="guide", description="Show simple steps for setting up the bot.")
async def admin_guide_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or not await _can_manage_setup(interaction, bot):
        await interaction.response.send_message("You need a configured SC Companion administrator role to open the setup guide.", ephemeral=True)
        return
    await interaction.response.send_message(embed=build_bot_setup_guide_embed(), ephemeral=True)


@admin_group.command(name="uninstall", description="Remove this server's bot setup before uninstalling the bot.")
async def admin_uninstall_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_uninstall_bot(interaction, bot):
        await interaction.response.send_message("Only the server owner can uninstall SC Companion.", ephemeral=True)
        return
    await interaction.response.send_message(
        embed=build_uninstall_warning_embed(), view=ConfirmBotUninstallView(), ephemeral=True
    )


@admin_group.command(name="channel", description="Assign a feature's commands to a channel in this server.")
@app_commands.describe(module="Feature key shown in /admin panel", channel="Command channel; omit to allow any channel")
async def admin_channel_command(interaction: discord.Interaction, module: str,
                                channel: discord.TextChannel | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild is None or not await _can_manage_setup(interaction, bot):
        await interaction.response.send_message("You need a configured SC Companion administrator role to change bot routing.", ephemeral=True)
        return
    key = module.strip().casefold().replace(" ", "_")
    if key not in BOT_MODULES:
        await interaction.response.send_message("Unknown feature. Use `/admin panel` to see available features.", ephemeral=True)
        return
    stored = await bot.cache.guild_bot_settings(interaction.guild.id)
    modules = normalize_module_settings(stored.get("modules") if stored else None)
    modules[key]["channel_id"] = channel.id if channel else None
    await bot.cache.save_guild_bot_settings(interaction.guild.id, interaction.guild.name, modules, interaction.user.id)
    await bot.apply_discord_setup(interaction.guild, queue_if_busy=True)
    await interaction.response.send_message(f"{BOT_MODULES[key]['label']} now works " +
                                            (f"in {channel.mention}." if channel else "in any channel."), ephemeral=True)


PRIMARY_GUILD_ADMIN_COMMAND_NAMES = ("reviews", "review", "hub-health", "hub-repair")


@admin_group.command(name="reviews", description="Show pending global knowledge and timer reviews.")
async def admin_reviews_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild_id != bot.settings.discord_guild_id or interaction.user.id not in bot.settings.bot_admin_user_ids:
        await interaction.response.send_message("Central reviews are restricted to the service owner in the primary Discord.", ephemeral=True)
        return
    reviews = await bot.cache.pending_review_requests(20)
    embed = discord.Embed(title="Central Review Queue", color=discord.Color.gold())
    embed.description = "No pending reviews." if not reviews else "Use `/admin review` with the request number."
    for review in reviews:
        summary = "\n".join(f"**{key}:** {value}" for key, value in list(review["payload"].items())[:6])
        embed.add_field(name=f"#{review['id']} — {review['review_type']}", value=summary[:1024] or "No details", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@admin_group.command(name="review", description="Approve or reject a central review request.")
@app_commands.choices(decision=[app_commands.Choice(name="Approve", value="approved"),
                               app_commands.Choice(name="Reject", value="rejected")])
async def admin_review_command(interaction: discord.Interaction, request_id: int,
                               decision: app_commands.Choice[str]) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or interaction.guild_id != bot.settings.discord_guild_id or interaction.user.id not in bot.settings.bot_admin_user_ids:
        await interaction.response.send_message("Central reviews are restricted to the service owner in the primary Discord.", ephemeral=True)
        return
    pending = {item["id"]: item for item in await bot.cache.pending_review_requests(500)}
    review = pending.get(request_id)
    if review is None:
        await interaction.response.send_message("That pending request was not found.", ephemeral=True)
        return
    if decision.value == "approved" and review["review_type"] == "timer":
        await bot.cache.set(exec_override_cache_key(review["origin_guild_id"]), review["payload"], 315360000)
    elif decision.value == "approved" and review["review_type"] == "mining":
        await add_community_mining_location(bot.cache, review["payload"])
    elif decision.value == "approved" and review["review_type"] == "mining_subtract":
        await remove_mining_location(bot.cache, review["payload"])
    changed = await bot.cache.review_request(request_id, decision.value, interaction.user.id, str(interaction.user))
    await bot.log_audit_event("Central Review Completed", {"Request": request_id, "Decision": decision.name,
                                                             "Reviewer": _audit_user(interaction.user)})
    await interaction.response.send_message(
        f"Request #{request_id} was {decision.value}." if changed else "That request was already reviewed.", ephemeral=True)


@admin_group.command(name="channels", description="Show command channel routing.")
async def admin_channels_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if not await _can_manage_setup(interaction, bot):
        await interaction.response.send_message("You do not have permission to view bot management details.", ephemeral=True)
        return

    if interaction.guild is not None and interaction.guild_id != bot.settings.discord_guild_id:
        stored = await bot.cache.guild_bot_settings(interaction.guild.id)
        modules = normalize_module_settings(stored.get("modules") if stored else None)
        embed = build_native_admin_embed(interaction.guild, modules)
    else:
        embed = build_admin_channels_embed(bot.settings)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@admin_group.command(name="health", description="Show bot health and configuration status.")
async def admin_health_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if not await _can_manage_setup(interaction, bot):
        await interaction.response.send_message("You do not have permission to view bot management details.", ephemeral=True)
        return

    embed = build_admin_health_embed(bot)
    if interaction.guild_id != bot.settings.discord_guild_id:
        stored = await bot.cache.guild_bot_settings(interaction.guild_id or 0)
        enabled = sum(bool(item["enabled"]) for item in normalize_module_settings(stored.get("modules") if stored else None).values())
        awards = await bot.cache.award_settings(interaction.guild_id or 0)
        reputation = await bot.cache.get(_reputation_settings_key(interaction.guild_id or 0)) or {}
        enabled += int(bool(awards.get("enabled"))) + int(bool(reputation.get("enabled")))
        embed = discord.Embed(title="SC Companion — Server Health",
                              description=f"Status: Online\nConfiguration: {'Saved' if stored else 'Not saved'}\nEnabled features: {enabled}\nServer isolation: Active",
                              color=discord.Color.blurple())
        embed.add_field(name="Awards", value="Enabled" if awards.get("enabled") else "Disabled", inline=True)
        embed.add_field(name="Reputation Progress", value="Enabled" if reputation.get("enabled") else "Disabled", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@admin_group.command(name="hub-health", description="Check protected Discord Bot Hub components.")
async def admin_hub_health_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if interaction.guild_id != bot.settings.discord_guild_id or interaction.user.id not in bot.settings.bot_admin_user_ids:
        await interaction.response.send_message("You do not have permission to inspect the bot hub.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    issues = await bot.inspect_discord_bot_hub()
    embed = discord.Embed(
        title="Discord Bot Hub - Integrity Check",
        description=(
            "All protected components are healthy."
            if not issues
            else "The following issues need repair:\n" + "\n".join(f"• {issue}" for issue in issues[:20])
        ),
        color=discord.Color.green() if not issues else discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@admin_group.command(name="hub-repair", description="Repair protected Discord Bot Hub components now.")
async def admin_hub_repair_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if interaction.guild_id != bot.settings.discord_guild_id or interaction.user.id not in bot.settings.bot_admin_user_ids:
        await interaction.response.send_message("You do not have permission to repair the bot hub.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    before = await bot.inspect_discord_bot_hub()
    await bot._restore_hub_components()
    after = await bot.inspect_discord_bot_hub()
    await bot.log_audit_event(
        "Discord Bot Hub manual repair",
        {
            "User": _audit_user(interaction.user),
            "Issues before": len(before),
            "Issues after": len(after),
            "Scope": VISITOR_CATEGORY_NAME,
        },
    )
    result = "Repair completed; all protected components are healthy." if not after else (
        f"Repair completed, but {len(after)} issue(s) remain. Check `/admin hub-health`."
    )
    await interaction.followup.send(result, ephemeral=True)


audit_group = app_commands.Group(name="audit", description="Audit log commands.")


AWARD_NAME_LIMIT = 80
AWARD_DESCRIPTION_LIMIT = 500
AWARD_TASK_LIMIT = 100
AWARD_CITATION_LIMIT = 280
AWARD_MAX_REQUIREMENTS = 20


def _award_requirements(value: str | None) -> list[str]:
    if not value:
        return []
    requirements = [part.strip() for part in re.split(r"[;|\n]+", value) if part.strip()]
    unique: list[str] = []
    seen: set[str] = set()
    for requirement in requirements:
        key = requirement.casefold()
        if key not in seen:
            unique.append(requirement)
            seen.add(key)
    return unique


def _award_text_error(name: str, description: str, requirements: list[str]) -> str | None:
    if not name.strip() or len(name.strip()) > AWARD_NAME_LIMIT:
        return f"Award names must be 1-{AWARD_NAME_LIMIT} characters."
    if not description.strip() or len(description.strip()) > AWARD_DESCRIPTION_LIMIT:
        return f"Descriptions must be 1-{AWARD_DESCRIPTION_LIMIT} characters."
    if len(requirements) > AWARD_MAX_REQUIREMENTS:
        return f"An award can have at most {AWARD_MAX_REQUIREMENTS} requirements."
    if any(len(item) > AWARD_TASK_LIMIT for item in requirements):
        return f"Each task or contract name must be at most {AWARD_TASK_LIMIT} characters."
    return None


def _private_feature_queue(guild: discord.Guild, channel: object, reviewer_role_id: int) -> bool:
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild.id or guild.me is None:
        return False
    role = guild.get_role(reviewer_role_id)
    if role is None or role.is_default() or role.managed:
        return False
    if channel.overwrites_for(guild.default_role).view_channel is not False:
        return False
    if channel.overwrites_for(role).view_channel is not True:
        return False
    trusted = {guild.id, reviewer_role_id, guild.me.id}
    return all(target.id in trusted or overwrite.view_channel is not True
               for target, overwrite in channel.overwrites.items())


def _award_features_available(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    return bool(
        bot.settings.runtime_profile == "public"
        and interaction.guild_id is not None
    )


async def _can_manage_setup(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    if bot.settings.runtime_profile == "public":
        from src.setup_access import can_configure_public_bot
        return await can_configure_public_bot(interaction, bot)
    return _can_manage_admin_commands(interaction, bot.settings)


async def _can_uninstall_bot(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    if bot.settings.runtime_profile == "public":
        return interaction.guild is not None and interaction.user.id == interaction.guild.owner_id
    return _can_manage_admin_commands(interaction, bot.settings)


async def _can_configure_optional_features(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    """Bot administrators may configure optional systems, not automatically grant awards."""
    return _award_features_available(interaction, bot) and await _can_manage_setup(interaction, bot)


async def _can_manage_awards(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    if not _award_features_available(interaction, bot) or interaction.guild is None:
        return False
    if interaction.guild.owner_id == interaction.user.id:
        return True
    settings = await bot.cache.award_settings(interaction.guild.id)
    role_id = settings.get("manager_role_id")
    return bool(role_id and role_id != interaction.guild.id and isinstance(interaction.user, discord.Member)
                and any(role.id == role_id for role in interaction.user.roles))


async def _has_award_manager_role(interaction: discord.Interaction, bot: "GameAssistBot") -> bool:
    """Allow the server owner or dedicated award manager for panel creation."""
    if not _award_features_available(interaction, bot) or interaction.guild is None:
        return False
    if interaction.guild.owner_id == interaction.user.id:
        return True
    settings = await bot.cache.award_settings(interaction.guild.id)
    role_id = settings.get("manager_role_id")
    return bool(role_id and role_id != interaction.guild.id and isinstance(interaction.user, discord.Member)
                and any(role.id == role_id for role in interaction.user.roles))


async def _enabled_award_settings(interaction: discord.Interaction, bot: "GameAssistBot") -> dict | None:
    if not _award_features_available(interaction, bot):
        await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
        return None
    settings = await bot.cache.award_settings(interaction.guild_id or 0)
    if not settings["enabled"]:
        await interaction.response.send_message("The optional award system is not enabled in this server.", ephemeral=True)
        return None
    return settings


AWARDS_PER_DISCORD_PAGE = 5


def _award_list_embed(awards: list[dict], page: int) -> discord.Embed:
    total_pages = max(1, (len(awards) + AWARDS_PER_DISCORD_PAGE - 1) // AWARDS_PER_DISCORD_PAGE)
    page = max(0, min(page, total_pages - 1))
    embed = discord.Embed(title="Available Awards", color=discord.Color.blurple())
    if not awards:
        embed.description = "No awards have been created yet."
    start = page * AWARDS_PER_DISCORD_PAGE
    for award in awards[start:start + AWARDS_PER_DISCORD_PAGE]:
        requirements = "\n".join(f"• {item}" for item in award["requirements"])
        kind = "Tracked" if award["award_type"] == "tracker" else "Custom"
        value = f"{award['description']}\n**Type:** {kind}"
        if requirements:
            value += f"\n**Requirements:**\n{requirements}"
        embed.add_field(name=award["name"], value=value[:1024], inline=False)
    embed.set_footer(text=f"Page {page + 1} of {total_pages} · Submit from the Award Panel")
    return embed


class AwardBrowseView(discord.ui.View):
    def __init__(self, awards: list[dict], user_id: int, page: int = 0) -> None:
        super().__init__(timeout=300)
        self.awards = awards
        self.user_id = user_id
        self.page = page
        self.total_pages = max(1, (len(awards) + AWARDS_PER_DISCORD_PAGE - 1) // AWARDS_PER_DISCORD_PAGE)
        self.previous.disabled = page <= 0
        self.next.disabled = page >= self.total_pages - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open the Award Panel to browse your own pages.", ephemeral=True)
        return False

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = max(0, self.page - 1)
        await interaction.response.edit_message(
            embed=_award_list_embed(self.awards, self.page),
            view=AwardBrowseView(self.awards, self.user_id, self.page),
        )

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = min(self.total_pages - 1, self.page + 1)
        await interaction.response.edit_message(
            embed=_award_list_embed(self.awards, self.page),
            view=AwardBrowseView(self.awards, self.user_id, self.page),
        )


class AwardRoleColorSelect(discord.ui.Select):
    def __init__(self) -> None:
        super().__init__(
            placeholder="Choose the Discord role color",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label=name, value=str(value), emoji=emoji)
                for name, value, emoji in AWARD_ROLE_COLOR_OPTIONS
            ],
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, AwardRoleColorView):
            return
        await interaction.response.send_modal(AwardCreationModal(int(self.values[0])))


class AwardRoleColorView(discord.ui.View):
    def __init__(self, user_id: int) -> None:
        super().__init__(timeout=300)
        self.user_id = user_id
        self.add_item(AwardRoleColorSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open the Award Panel to create your own award.", ephemeral=True)
        return False

class AwardCreationModal(discord.ui.Modal, title="Create an Award"):
    award_name = discord.ui.TextInput(label="Award title", max_length=AWARD_NAME_LIMIT)
    award_description = discord.ui.TextInput(
        label="Description", style=discord.TextStyle.paragraph, max_length=AWARD_DESCRIPTION_LIMIT,
    )
    requirements = discord.ui.TextInput(
        label="Requirements (optional, one per line)", style=discord.TextStyle.paragraph,
        required=False, max_length=2000,
    )

    def __init__(self, role_color: int) -> None:
        super().__init__()
        self.role_color = role_color

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None:
            await interaction.response.send_message("Award creation is unavailable here.", ephemeral=True)
            return
        if await _enabled_award_settings(interaction, bot) is None:
            return
        if not await _has_award_manager_role(interaction, bot):
            await interaction.response.send_message("Only the configured Award Manager role can create awards.", ephemeral=True)
            return
        tasks = _award_requirements(str(self.requirements.value))
        error = _award_text_error(str(self.award_name.value), str(self.award_description.value), tasks)
        if error:
            await interaction.response.send_message(error, ephemeral=True)
            return
        existing = await bot.cache.award_definitions(interaction.guild.id, active_only=False)
        if any(item["name"].casefold() == str(self.award_name.value).strip().casefold() for item in existing):
            await interaction.response.send_message("An award with that title already exists.", ephemeral=True)
            return
        award_id = await bot.cache.create_award_definition(
            interaction.guild.id, str(self.award_name.value).strip(),
            str(self.award_description.value).strip(), "tracker" if tasks else "custom",
            tasks, interaction.user.id, auto_grant=False, role_color=self.role_color,
        )
        role = await _ensure_guild_award_role(
            bot, interaction.guild, award_id, str(self.award_name.value).strip(), self.role_color,
        )
        role_note = f" Discord role: {role.mention}." if role is not None else (
            " SC Companion needs Manage Roles permission to create the matching award role."
        )
        await interaction.response.send_message(
            f"Created award **{str(self.award_name.value).strip()}**.{role_note}", ephemeral=True,
        )


class AwardRecommendationModal(discord.ui.Modal, title="Recommend an Award"):
    reason = discord.ui.TextInput(
        label="Why do you recommend this award?", style=discord.TextStyle.paragraph,
        placeholder="Describe why this member should receive the award.",
        max_length=AWARD_CITATION_LIMIT,
    )

    def __init__(self, award: dict, nominees: list[discord.Member | discord.User]) -> None:
        super().__init__()
        self.award = award
        self.nominees = nominees

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None:
            await interaction.response.send_message("Award submissions are unavailable here.", ephemeral=True)
            return
        if await _enabled_award_settings(interaction, bot) is None:
            return
        report_ids = await bot.cache.submit_award_nominations(
            interaction.guild.id, int(self.award["id"]),
            [(nominee.id, str(nominee)) for nominee in self.nominees],
            str(self.reason.value).strip(),
        )
        if report_ids is None:
            await interaction.response.send_message(
                "At least one selected member already has this award, already has this award awaiting review, "
                "or has 20 award recommendations pending. Choose eligible recipients or wait for a manager review.",
                ephemeral=True,
            )
            return
        mentions = ", ".join(nominee.mention for nominee in self.nominees)
        settings = await bot.cache.award_settings(interaction.guild.id)
        manager_role_id = settings.get("manager_role_id")
        if manager_role_id:
            try:
                manager_role = interaction.guild.get_role(int(manager_role_id))
                if (interaction.guild.id == bot.settings.award_test_guild_id
                        and manager_role is not None and not manager_role.mentionable
                        and interaction.guild.me is not None
                        and interaction.guild.me.guild_permissions.manage_roles):
                    await manager_role.edit(mentionable=True, reason="SC Companion award review notifications")
                review_channel = (await _ensure_award_review_channel(interaction.guild, int(manager_role_id))
                                  if interaction.guild.id == bot.settings.award_test_guild_id
                                  else await _public_award_review_channel(bot, interaction.guild, int(manager_role_id)))
                if review_channel is not None:
                    await review_channel.send(
                        f"<@&{manager_role_id}> **{len(report_ids)} award recommendation(s) ready for review**\n"
                        f"Award: **{self.award['name']}**\nRecipients: {mentions}"[:1900],
                        allowed_mentions=discord.AllowedMentions(roles=True, users=False),
                        view=AwardNotificationReviewView(report_ids, self.award["name"]),
                    )
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                logging.warning("Could not notify award manager role %s in guild %s",
                                manager_role_id, interaction.guild.id)
        await interaction.response.send_message(
            f"Submitted **{self.award['name']}** for {len(report_ids)} member(s): {mentions}"[:1900],
            ephemeral=True,
        )


class AwardNomineeSelect(discord.ui.UserSelect):
    def __init__(self) -> None:
        super().__init__(placeholder="Who is the award for? Add up to 25 at a time", min_values=1, max_values=25, row=0)

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, AwardNominationView):
            return
        known_ids = {nominee.id for nominee in view.nominees}
        view.nominees.extend(nominee for nominee in self.values if nominee.id not in known_ids)
        await interaction.response.edit_message(content=view.summary(), view=view)


class AwardChoiceSelect(discord.ui.Select):
    def __init__(self, awards: list[dict], page: int) -> None:
        start = page * 25
        options = [
            discord.SelectOption(
                label=str(award["name"])[:100],
                value=str(award["id"]),
                description=(str(award["description"]).strip() or "No description provided.")[:100],
            )
            for award in awards[start:start + 25]
        ]
        super().__init__(
            placeholder="What award do you want to submit?", options=options,
            min_values=1, max_values=1, row=1,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, AwardNominationView):
            return
        view.award_id = int(self.values[0])
        for item in list(view.children):
            if isinstance(item, AwardChoiceSelect) or (
                isinstance(item, discord.ui.Button) and item.label in {"Previous awards", "Next awards"}
            ):
                view.remove_item(item)
        await interaction.response.edit_message(content=view.summary(), view=view)


class AwardNominationView(discord.ui.View):
    def __init__(self, awards: list[dict], user_id: int, page: int = 0) -> None:
        super().__init__(timeout=300)
        self.awards = awards
        self.user_id = user_id
        self.page = page
        self.nominees: list[discord.Member | discord.User] = []
        self.award_id: int | None = None
        self.add_item(AwardNomineeSelect())
        self.add_item(AwardChoiceSelect(awards, page))
        self.previous.disabled = page <= 0
        self.next.disabled = (page + 1) * 25 >= len(awards)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("Open the Award Panel to start your own submission.", ephemeral=True)
        return False

    def selected_award(self) -> dict | None:
        return next((award for award in self.awards if award["id"] == self.award_id), None)

    def summary(self) -> str:
        nominees = ", ".join(nominee.mention for nominee in self.nominees) if self.nominees else "Not selected"
        award = self.selected_award()
        award_text = f"**{award['name']}** — {award['description']}" if award else "Not selected"
        return (
            "Select the member and award, then continue.\n"
            f"**Who is the award for?** {nominees}\n"
            f"**Recipients selected:** {len(self.nominees)}\n"
            f"**Selected award:** {award_text}"
        )[:1900]

    def rebuild_award_select(self) -> None:
        for item in list(self.children):
            if isinstance(item, AwardChoiceSelect):
                self.remove_item(item)
        self.add_item(AwardChoiceSelect(self.awards, self.page))
        self.previous.disabled = self.page <= 0
        self.next.disabled = (self.page + 1) * 25 >= len(self.awards)

    @discord.ui.button(label="Previous awards", style=discord.ButtonStyle.secondary, row=2)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = max(0, self.page - 1)
        self.rebuild_award_select()
        await interaction.response.edit_message(content=self.summary(), view=self)

    @discord.ui.button(label="Next awards", style=discord.ButtonStyle.secondary, row=2)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = min((len(self.awards) - 1) // 25, self.page + 1)
        self.rebuild_award_select()
        await interaction.response.edit_message(content=self.summary(), view=self)

    @discord.ui.button(label="Clear members", style=discord.ButtonStyle.secondary, row=2)
    async def clear_members(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.nominees.clear()
        await interaction.response.edit_message(content=self.summary(), view=self)

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.success, row=3)
    async def continue_submission(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        award = self.selected_award()
        if not self.nominees or award is None:
            await interaction.response.send_message("Select at least one member and one award first.", ephemeral=True)
            return
        await interaction.response.send_modal(AwardRecommendationModal(award, self.nominees))


class AwardReportSelect(discord.ui.Select):
    def __init__(self, reports: list[dict], page: int) -> None:
        start = page * 25
        options = [
            discord.SelectOption(
                label=report["award_name"][:100],
                value=str(report["id"]),
                description=f"{report['user_name']}: {report['citation']}"[:100],
            )
            for report in reports[start:start + 25]
        ]
        super().__init__(
            placeholder="Choose an award recommendation to review", options=options,
            min_values=1, max_values=1, row=0,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        view = self.view
        if not isinstance(view, AwardReviewView):
            return
        view.report_id = int(self.values[0])
        view.approve.disabled = False
        view.reject.disabled = False
        await interaction.response.edit_message(content=view.summary(), view=view)


class AwardNotificationReviewView(discord.ui.View):
    """Approve or reject every recipient in one award-panel submission."""

    def __init__(self, report_ids: list[int], award_name: str) -> None:
        super().__init__(timeout=604800)
        self.report_ids = list(report_ids)
        self.award_name = award_name

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        bot = interaction.client
        if isinstance(bot, GameAssistBot) and await _has_award_manager_role(interaction, bot):
            return True
        await interaction.response.send_message(
            "Only the configured Award Manager role can review this recommendation.", ephemeral=True,
        )
        return False

    async def review_batch(self, interaction: discord.Interaction, decision: str) -> None:
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None:
            await interaction.response.send_message("Award review is unavailable here.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        reviewed = 0
        granted = 0
        for report_id in self.report_ids:
            result = await bot.cache.review_award_report(
                interaction.guild.id, report_id, decision, interaction.user.id,
            )
            if result is None:
                continue
            reviewed += 1
            if decision == "approved" and result.get("task_name", "").casefold() == "award nomination":
                award_granted, _role_assigned, _announced = await _grant_approved_award_nomination(
                    bot, interaction.guild, result, interaction.user.id,
                )
                granted += int(award_granted)
        action = "Approved" if decision == "approved" else "Rejected"
        original = interaction.message.content if interaction.message is not None else "Award recommendation"
        result_line = f"\n\n**{action} by {interaction.user.mention}** · {reviewed} reviewed"
        if decision == "approved":
            result_line += f" · {granted} granted"
        if interaction.message is not None:
            await interaction.message.edit(content=(original + result_line)[:2000], view=None)
        await interaction.followup.send(
            f"{action} {reviewed} recommendation(s) for **{self.award_name}**."
            + (f" {granted} award(s) were granted." if decision == "approved" else ""),
            ephemeral=True,
        )

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.review_batch(interaction, "approved")

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger)
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.review_batch(interaction, "rejected")


class AwardReviewView(discord.ui.View):
    def __init__(self, reports: list[dict], manager_id: int, page: int = 0) -> None:
        super().__init__(timeout=600)
        self.reports = reports
        self.manager_id = manager_id
        self.page = page
        self.report_id: int | None = None
        if reports:
            self.add_item(AwardReportSelect(reports, page))
        self.previous.disabled = page <= 0
        self.next.disabled = (page + 1) * 25 >= len(reports)
        self.approve.disabled = True
        self.reject.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        bot = interaction.client
        if interaction.user.id == self.manager_id and isinstance(bot, GameAssistBot):
            if await _has_award_manager_role(interaction, bot):
                return True
        await interaction.response.send_message(
            "Only the configured Award Manager role can use this review session.", ephemeral=True,
        )
        return False

    def selected_report(self) -> dict | None:
        return next((report for report in self.reports if report["id"] == self.report_id), None)

    def summary(self, notice: str = "") -> str:
        if not self.reports:
            body = "No award recommendations are awaiting review."
        else:
            report = self.selected_report()
            if report is None:
                body = "Choose a recommendation to see its details, then approve or reject it."
            else:
                body = (
                    f"**Award:** {report['award_name']}\n"
                    f"**Recipient:** <@{report['user_id']}>\n"
                    f"**Recommendation reason:** {report['citation']}"
                )
            pages = max(1, (len(self.reports) + 24) // 25)
            body += f"\n\nQueue: {len(self.reports)} pending · Page {self.page + 1} of {pages}"
        return (f"{notice}\n\n{body}" if notice else body)[:1900]

    def rebuild_report_select(self) -> None:
        for item in list(self.children):
            if isinstance(item, AwardReportSelect):
                self.remove_item(item)
        if self.reports:
            self.page = min(self.page, (len(self.reports) - 1) // 25)
            self.add_item(AwardReportSelect(self.reports, self.page))
        else:
            self.page = 0
        self.report_id = None
        self.previous.disabled = self.page <= 0
        self.next.disabled = (self.page + 1) * 25 >= len(self.reports)
        self.approve.disabled = True
        self.reject.disabled = True

    async def review(self, interaction: discord.Interaction, decision: str) -> None:
        report = self.selected_report()
        bot = interaction.client
        if report is None or not isinstance(bot, GameAssistBot) or interaction.guild_id is None:
            await interaction.response.send_message("Choose a pending recommendation first.", ephemeral=True)
            return
        result = await bot.cache.review_award_report(
            interaction.guild_id, report["id"], decision, interaction.user.id,
        )
        if result is None:
            notice = "That recommendation was already reviewed."
        else:
            notice = f"The recommendation for **{report['award_name']}** was **{decision}**."
            if decision == "approved" and result.get("task_name", "").casefold() == "award nomination":
                granted, role_assigned, announced = await _grant_approved_award_nomination(
                    bot, interaction.guild, result, interaction.user.id,
                )
                if granted:
                    notice += " The award was granted"
                    notice += ", its Discord role was assigned" if role_assigned else ", but its role could not be assigned"
                    notice += ", and the announcement was posted." if announced else ", but the announcement could not be posted."
        self.reports = await bot.cache.pending_award_reports(interaction.guild_id, 500)
        self.rebuild_report_select()
        await interaction.response.edit_message(content=self.summary(notice), view=self)

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, row=1)
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = max(0, self.page - 1)
        self.rebuild_report_select()
        await interaction.response.edit_message(content=self.summary(), view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.secondary, row=1)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        self.page = min((len(self.reports) - 1) // 25, self.page + 1)
        self.rebuild_report_select()
        await interaction.response.edit_message(content=self.summary(), view=self)

    @discord.ui.button(label="Approve", style=discord.ButtonStyle.success, row=2)
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.review(interaction, "approved")

    @discord.ui.button(label="Reject", style=discord.ButtonStyle.danger, row=2)
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await self.review(interaction, "rejected")


class AwardPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Browse Awards", style=discord.ButtonStyle.primary,
                       emoji="🏆", custom_id="sc-companion:awards:browse")
    async def browse(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
            return
        awards = await bot.cache.award_definitions(interaction.guild_id or 0)
        view = AwardBrowseView(awards, interaction.user.id) if len(awards) > AWARDS_PER_DISCORD_PAGE else None
        await interaction.response.send_message(embed=_award_list_embed(awards, 0), view=view, ephemeral=True)

    @discord.ui.button(label="Submit Award", style=discord.ButtonStyle.success,
                       emoji="📝", custom_id="sc-companion:awards:submit")
    async def submit(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
            return
        awards = await bot.cache.award_definitions(interaction.guild_id or 0)
        if not awards:
            await interaction.response.send_message("No active awards are available yet.", ephemeral=True)
            return
        view = AwardNominationView(awards, interaction.user.id)
        await interaction.response.send_message(content=view.summary(), view=view, ephemeral=True)

    @discord.ui.button(label="Create Award", style=discord.ButtonStyle.secondary,
                       emoji="➕", custom_id="sc-companion:awards:create")
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None:
            await interaction.response.send_message("Award creation is unavailable here.", ephemeral=True)
            return
        if await _enabled_award_settings(interaction, bot) is None:
            return
        if not await _has_award_manager_role(interaction, bot):
            await interaction.response.send_message("Only the configured Award Manager role can create awards.", ephemeral=True)
            return
        await interaction.response.send_message(
            "Choose a color for the award's Discord role.",
            view=AwardRoleColorView(interaction.user.id), ephemeral=True,
        )

    @discord.ui.button(label="Review Awards", style=discord.ButtonStyle.secondary,
                       emoji="🔎", custom_id="sc-companion:awards:review")
    async def review_awards(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        bot = interaction.client
        if not isinstance(bot, GameAssistBot) or interaction.guild is None:
            await interaction.response.send_message("Award review is unavailable here.", ephemeral=True)
            return
        if await _enabled_award_settings(interaction, bot) is None:
            return
        if not await _has_award_manager_role(interaction, bot):
            await interaction.response.send_message(
                "Only the configured Award Manager role can review awards.", ephemeral=True,
            )
            return
        reports = await bot.cache.pending_award_reports(interaction.guild.id, 500)
        view = AwardReviewView(reports, interaction.user.id)
        await interaction.response.send_message(content=view.summary(), view=view, ephemeral=True)


async def _ensure_award_role(guild: discord.Guild, award_name: str,
                             role_color: int | None = None) -> discord.Role | None:
    role = discord.utils.find(
        lambda item: item.name.casefold() == award_name.casefold() and not item.managed,
        guild.roles,
    )
    if role is not None:
        if role_color is not None and role.color.value != role_color:
            with suppress(discord.Forbidden, discord.HTTPException):
                await role.edit(color=discord.Color(role_color), mentionable=True,
                                reason="Synchronize SC Companion award role color")
        return role
    if guild.me is None or not guild.me.guild_permissions.manage_roles:
        return None
    try:
        return await guild.create_role(
            name=award_name[:100],
            color=discord.Color(DEFAULT_AWARD_ROLE_COLOR if role_color is None else role_color),
            mentionable=True, reason="SC Companion award role",
        )
    except (discord.Forbidden, discord.HTTPException):
        logging.warning("Could not create award role %s in guild %s", award_name, guild.id)
        return None


async def _ensure_guild_award_role(bot: "GameAssistBot", guild: discord.Guild, award_id: int,
                                   name: str, color: int) -> discord.Role | None:
    if guild.id == bot.settings.award_test_guild_id:
        return await _ensure_award_role(guild, name, color)
    if guild.me is None or not guild.me.guild_permissions.manage_roles:
        return None
    key = f"guild:{guild.id}:award-role:{award_id}"
    role_id = await bot.cache.get(key)
    role = guild.get_role(int(role_id)) if role_id else None
    if role is not None and (role.is_default() or role.managed or role.permissions.value != 0):
        logging.warning("Refusing to assign privileged or managed award role %s in guild %s", role.id, guild.id)
        return None
    try:
        if role is None:
            role = await guild.create_role(name=name[:100], permissions=discord.Permissions.none(),
                color=discord.Color(color), mentionable=True, reason="SC Companion award role")
            await bot.cache.set(key, role.id, 315360000)
        elif role.name != name[:100] or role.color.value != color:
            role = await role.edit(name=name[:100], color=discord.Color(color), reason="Update SC Companion award role")
        return role
    except (discord.Forbidden, discord.HTTPException):
        logging.warning("Could not manage award role for guild %s award %s", guild.id, award_id)
        return None


async def _public_award_review_channel(bot: "GameAssistBot", guild: discord.Guild, role_id: int) -> discord.TextChannel | None:
    # A public server without an automatic bot-managed Awards category can
    # still review nominations with /award queue; do not modify its channels.
    if guild.me is None or not guild.me.guild_permissions.manage_channels:
        return None
    category_id = await bot.cache.get(f"guild:{guild.id}:award-managed-category")
    category = guild.get_channel(int(category_id)) if category_id else None
    role = guild.get_role(role_id)
    if not isinstance(category, discord.CategoryChannel) or role is None or role.is_default() or role.managed:
        return None
    key = f"guild:{guild.id}:award-review-channel"
    saved = await bot.cache.get(key)
    channel = guild.get_channel(int(saved)) if saved else None
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }
    if not isinstance(channel, discord.TextChannel):
        channel = await guild.create_text_channel("award-review", category=category,
            overwrites=overwrites, topic="Private SC Companion award review queue.")
        await bot.cache.set(key, channel.id, 315360000)
    elif channel.overwrites != overwrites:
        channel = await channel.edit(overwrites=overwrites, reason="Repair private award manager permissions")
    return channel if _private_feature_queue(guild, channel, role_id) else None


async def _ensure_award_review_channel(guild: discord.Guild, manager_role_id: int) -> discord.TextChannel | None:
    """Create or repair a reviewer-only notification channel for award managers."""
    manager_role = guild.get_role(manager_role_id)
    if manager_role is None or guild.me is None or not guild.me.guild_permissions.manage_channels:
        return None
    category = discord.utils.find(
        lambda item: item.name.casefold() in {"🏆 awards".casefold(), "🏆 awards & progress".casefold()},
        guild.categories,
    )
    if category is None:
        return None
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        manager_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
        guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
    }
    channel = discord.utils.find(
        lambda item: item.name == "award-review" and item.category_id == category.id,
        guild.text_channels,
    )
    if channel is None:
        return await guild.create_text_channel(
            "award-review", category=category,
            topic="Private SC Companion award recommendations awaiting manager review.",
            overwrites=overwrites, reason="Private award manager review notifications",
        )
    await channel.edit(
        topic="Private SC Companion award recommendations awaiting manager review.",
        overwrites=overwrites, reason="Repair private award manager review access",
    )
    return channel


async def _grant_approved_award_nomination(bot: "GameAssistBot", guild: discord.Guild, result: dict,
                                            reviewer_id: int) -> tuple[bool, bool, bool]:
    """Grant an approved panel nomination and apply its Discord-facing effects."""
    award = await bot.cache.award_definition(guild.id, int(result["award_id"]))
    if award is None or not award.get("active", True):
        return False, False, False
    granted = await bot.cache.grant_award(
        guild.id, int(award["id"]), int(result["user_id"]), str(result["user_name"]),
        str(result["citation"]), reviewer_id,
    )
    role = await _ensure_guild_award_role(bot, guild, int(award["id"]), str(award["name"]), int(award["role_color"]))
    member = guild.get_member(int(result["user_id"]))
    if member is None:
        with suppress(discord.NotFound, discord.Forbidden, discord.HTTPException):
            member = await guild.fetch_member(int(result["user_id"]))
    role_assigned = False
    if role is not None and member is not None:
        try:
            if role not in member.roles:
                await member.add_roles(role, reason=f"Award approved by {reviewer_id}")
            role_assigned = True
        except (discord.Forbidden, discord.HTTPException):
            logging.warning("Could not assign award role %s to member %s in guild %s",
                            role.id, result["user_id"], guild.id)
    announced = False
    if granted:
        announced = await _announce_award(
            bot, guild.id, int(result["user_id"]), str(award["name"]), str(award["description"]),
        )
    return granted, role_assigned, announced


async def _announce_award(bot: "GameAssistBot", guild_id: int, user_id: int,
                          award_name: str, award_description: str) -> bool:
    settings = await bot.cache.award_settings(guild_id)
    channel_id = settings.get("announcement_channel_id")
    channel = bot.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel) and guild_id == bot.settings.award_test_guild_id:
        guild = bot.get_guild(guild_id)
        channel = discord.utils.find(
            lambda item: item.name == "award-announcements", guild.text_channels,
        ) if guild is not None else None
    if not isinstance(channel, discord.TextChannel) or channel.guild.id != guild_id:
        return False
    embed = discord.Embed(
        title=f"🏆 {award_name}",
        description=f"<@{user_id}> has earned this award.",
        color=discord.Color.gold(),
    )
    embed.add_field(name="Award description", value=award_description[:AWARD_DESCRIPTION_LIMIT], inline=False)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions(users=True))
        return True
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        logging.warning("Could not post award announcement in channel %s", channel_id)
        return False


award_group = app_commands.Group(name="award", description="Optional server awards and contract tracking.")


def _reputation_settings_key(guild_id: int) -> str:
    return f"guild:{guild_id}:reputation-settings"


def _progress_card_image(
    member: discord.Member,
    avatar_bytes: bytes,
    activity: dict,
    progress: list[dict] | None = None,
) -> io.BytesIO:
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    def font(size: int, bold: bool = False):
        names = ("DejaVuSans-Bold.ttf", "arialbd.ttf") if bold else ("DejaVuSans.ttf", "arial.ttf")
        for name in names:
            with suppress(OSError):
                return ImageFont.truetype(name, size)
        return ImageFont.load_default()

    width = 1000
    includes_rep = progress is not None
    rows = (progress or [{"giver": "No approved reputation yet", "level": "Use /rep-submit to apply"}]) if includes_rep else []
    height = 470 + len(rows) * 54 if includes_rep else 500
    image = Image.new("RGB", (width, height), "#090c13")
    draw = ImageDraw.Draw(image)
    accent = "#38c8f4"
    draw.rounded_rectangle((20, 20, width - 20, height - 20), radius=30, fill="#111827", outline=accent, width=3)
    avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGB").resize((128, 128))
    mask = Image.new("L", avatar.size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 127, 127), fill=255)
    avatar = ImageOps.fit(avatar, (128, 128))
    image.paste(avatar, (60, 58), mask)
    draw.text((220, 66), member.display_name[:32], font=font(42, True), fill="#f8fafc")
    month = datetime.strptime(str(activity["month"]), "%Y-%m").strftime("%B %Y")
    card_name = "Reputation & Activity" if includes_rep else "Discord Activity"
    draw.text((220, 124), f"SC Companion {card_name}  |  {month} (UTC)", font=font(22), fill="#94a3b8")

    joined_at = member.joined_at
    days_in_server = max(0, (discord.utils.utcnow() - joined_at).days) if joined_at is not None else None

    stats = (
        ("MESSAGES", f"{int(activity['message_count']):,}"),
        ("VOICE", f"{int(activity['voice_seconds']) / 3600:.1f} hrs"),
        ("ACTIVE DAYS", str(activity["active_days"])),
        ("REP GIVERS", str(len(progress or []))) if includes_rep
        else ("MEMBER FOR", f"{days_in_server:,} days" if days_in_server is not None else "Unknown"),
    )
    for index, (label, value) in enumerate(stats):
        left = 60 + index * 225
        draw.rounded_rectangle((left, 220, left + 205, 330), radius=16, fill="#1e293b")
        draw.text((left + 18, 240), label, font=font(16, True), fill=accent)
        draw.text((left + 18, 275), value, font=font(28, True), fill="#f8fafc")

    if includes_rep:
        draw.text((60, 370), "APPROVED REPUTATION LADDERS", font=font(20, True), fill=accent)
        for index, item in enumerate(rows):
            top = 410 + index * 54
            giver = str(item["giver"])
            first, second = reputation_colors(giver)
            draw.rounded_rectangle((50, top - 8, width - 50, top + 40), radius=10, fill="#172033", outline=first, width=2)
            draw.rectangle((50, top - 8, 62, top + 16), fill=first)
            draw.rectangle((50, top + 16, 62, top + 40), fill=second)
            draw.polygon(((62, top - 8), (78, top + 16), (62, top + 40)), fill=second)
            draw.text((88, top), giver[:40], font=font(19, True), fill="#e2e8f0")
            draw.text((600, top), str(item["level"])[:32], font=font(19), fill="#f4cf70")
    else:
        draw.text((60, 370), "MEMBER SINCE", font=font(20, True), fill=accent)
        membership = (
            f"{joined_at.strftime('%B')} {joined_at.day}, {joined_at.year}  |  {days_in_server:,} days in this Discord"
            if joined_at is not None and days_in_server is not None
            else "Discord join date unavailable"
        )
        draw.rounded_rectangle((50, 402, width - 50, 454), radius=10, fill="#172033")
        draw.text((72, 414), membership, font=font(20), fill="#e2e8f0")
    output = io.BytesIO()
    image.save(output, "PNG", optimize=True)
    output.seek(0)
    return output


@app_commands.command(name="rep", description="Show approved reputation and monthly Discord activity.")
@app_commands.describe(member="Member to display; leave blank to show yourself")
async def rep_command(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or not _award_features_available(interaction, bot) or interaction.guild is None:
        await interaction.response.send_message("Progress tracking is only available in a server using SC Companion.", ephemeral=True)
        return
    if interaction.guild_id != bot.settings.award_test_guild_id:
        settings = await bot.cache.get(_reputation_settings_key(interaction.guild.id)) or {}
        if not settings.get("enabled"):
            await interaction.response.send_message("The optional Reputation Progress Tracker is disabled in this server.", ephemeral=True)
            return
    target = member or interaction.user
    if not isinstance(target, discord.Member):
        await interaction.response.send_message("That member is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True)
    activity = await bot.cache.discord_monthly_activity(interaction.guild.id, target.id)
    progress = await bot.cache.reputation_progress(interaction.guild.id, target.id)
    avatar_bytes = await target.display_avatar.with_size(256).read()
    try:
        await bot.malware.check_upload(avatar_bytes)
    except (MalwareRejected, MalwareUnavailable) as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    card = _progress_card_image(target, avatar_bytes, activity, progress)
    await interaction.followup.send(file=discord.File(card, filename=f"sc-rep-{target.id}.png"))


@app_commands.command(name="activity", description="Show monthly Discord message and voice activity.")
@app_commands.describe(member="Member to display; leave blank to show yourself")
async def activity_command(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or not _award_features_available(interaction, bot) or interaction.guild is None:
        await interaction.response.send_message("Activity tracking is only available in a server using SC Companion.", ephemeral=True)
        return
    if interaction.guild_id != bot.settings.award_test_guild_id:
        settings = await bot.cache.get(_reputation_settings_key(interaction.guild.id)) or {}
        if not settings.get("enabled"):
            await interaction.response.send_message("The optional Reputation Progress Tracker is disabled in this server.", ephemeral=True)
            return
    target = member or interaction.user
    if not isinstance(target, discord.Member):
        await interaction.response.send_message("That member is unavailable.", ephemeral=True)
        return
    await interaction.response.defer(thinking=True)
    activity = await bot.cache.discord_monthly_activity(interaction.guild.id, target.id)
    avatar_bytes = await target.display_avatar.with_size(256).read()
    try:
        await bot.malware.check_upload(avatar_bytes)
    except (MalwareRejected, MalwareUnavailable) as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    card = _progress_card_image(target, avatar_bytes, activity)
    await interaction.followup.send(file=discord.File(card, filename=f"sc-activity-{target.id}.png"))


@app_commands.command(name="rep-submit", description="Submit a Star Citizen reputation level for review.")
@app_commands.describe(rep_giver="Reputation giver, such as Head Hunters or Covalex",
                       level="Your current reputation level", screenshot="Screenshot showing the reputation status")
async def reputation_submit_command(interaction: discord.Interaction, rep_giver: str, level: str,
                                    screenshot: discord.Attachment) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or not _award_features_available(interaction, bot) or interaction.guild is None:
        await interaction.response.send_message("Reputation tracking is only available in a server using SC Companion.", ephemeral=True)
        return
    settings = await bot.cache.get(_reputation_settings_key(interaction.guild.id)) or {}
    if not settings.get("enabled") or not settings.get("submission_channel_id"):
        await interaction.response.send_message("The Reputation Progress Tracker is not configured yet.", ephemeral=True)
        return
    if not (screenshot.content_type or "").startswith("image/"):
        await interaction.response.send_message("Attach an image screenshot of your reputation status.", ephemeral=True)
        return
    giver, rep_level = rep_giver.strip(), level.strip()
    if not giver or len(giver) > 80 or not rep_level or len(rep_level) > 80:
        await interaction.response.send_message("Rep giver and level must each be 1-80 characters.", ephemeral=True)
        return
    canonical_giver = canonical_reputation_giver(giver)
    canonical_level = canonical_reputation_level(canonical_giver or giver, rep_level)
    if canonical_giver is None or canonical_level is None:
        await interaction.response.send_message(
            "Choose a reputation giver and level from the supported reputation ladders.", ephemeral=True
        )
        return
    giver, rep_level = canonical_giver, canonical_level
    channel = interaction.guild.get_channel(int(settings["submission_channel_id"]))
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message("The private reputation application queue is unavailable.", ephemeral=True)
        return
    reviewer_role_id = settings.get("reviewer_role_id")
    if not reviewer_role_id or not _private_feature_queue(interaction.guild, channel, int(reviewer_role_id)):
        await interaction.response.send_message("A correctly permissioned private review queue and dedicated reviewer role are required.", ephemeral=True)
        return
    await interaction.response.send_message(
        "Your reputation application was submitted to the private review queue. "
        "You will receive a DM after a reviewer approves or denies it.",
        ephemeral=True,
    )
    bot.track_reputation_submission(bot.process_reputation_submission(
        guild_id=interaction.guild.id,
        applicant_id=interaction.user.id,
        channel_id=channel.id,
        reviewer_role_id=int(reviewer_role_id),
        giver=giver,
        level=rep_level,
        attachment=screenshot,
    ))


@reputation_submit_command.autocomplete("rep_giver")
async def reputation_giver_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    del interaction
    query = current.casefold().strip()
    values = [name for name in REPUTATION_LADDERS if query in name.casefold()][:25]
    return [app_commands.Choice(name=value[:100], value=value[:100]) for value in values]


@reputation_submit_command.autocomplete("level")
async def reputation_level_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[app_commands.Choice[str]]:
    giver = str(getattr(interaction.namespace, "rep_giver", "") or "")
    canonical_giver = canonical_reputation_giver(giver)
    query = current.casefold().strip()
    values = [
        level for level in REPUTATION_LADDERS.get(canonical_giver, ())
        if query in level.casefold()
    ][:25]
    return [app_commands.Choice(name=value[:100], value=value[:100]) for value in values]


@award_group.command(name="configure", description="Enable awards and choose the role that can manage them.")
@app_commands.describe(enabled="Turn the optional award system on or off", manager_role="Role allowed to manage awards")
async def award_configure_command(interaction: discord.Interaction, enabled: bool,
                                  manager_role: discord.Role | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or not _award_features_available(interaction, bot) or interaction.guild is None:
        await interaction.response.send_message("Awards are only available in a server using SC Companion.", ephemeral=True)
        return
    if not await _can_configure_optional_features(interaction, bot):
        await interaction.response.send_message("You need a configured SC Companion administrator role to configure award managers.", ephemeral=True)
        return
    existing = await bot.cache.award_settings(interaction.guild.id)
    if manager_role is not None and (manager_role.is_default() or manager_role.managed):
        await interaction.response.send_message("Choose a dedicated unmanaged award-manager role.", ephemeral=True)
        return
    role_id = manager_role.id if manager_role else existing.get("manager_role_id")
    await bot.cache.save_award_settings(
        interaction.guild.id, enabled, role_id, interaction.user.id, existing.get("announcement_channel_id")
    )
    await bot.cache.request_public_discord_setup(interaction.guild.id)
    role_text = f" Managers: <@&{role_id}>." if role_id else " Only the server owner can manage awards."
    await interaction.response.send_message(
        f"Award system {'enabled' if enabled else 'disabled'}.{role_text}", ephemeral=True
    )


@award_group.command(name="create", description="Create a tracked or custom award.")
@app_commands.describe(name="Award name", description="What this award recognizes",
                       award_type="Tracked awards require reported tasks; custom awards are granted directly",
                       requirements="Tracked task/contract names separated by semicolons",
                       role_color="Choose the Discord role color")
@app_commands.choices(award_type=[app_commands.Choice(name="Tracked contracts/tasks", value="tracker"),
                                  app_commands.Choice(name="Custom award", value="custom")],
                     role_color=[
                         app_commands.Choice(name=name, value=str(value))
                         for name, value, _emoji in AWARD_ROLE_COLOR_OPTIONS
                     ])
async def award_create_command(interaction: discord.Interaction, name: str, description: str,
                               award_type: app_commands.Choice[str], requirements: str | None = None,
                               role_color: app_commands.Choice[str] | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    if not await _can_manage_awards(interaction, bot):
        await interaction.response.send_message("Only the server owner or configured award role can create awards.", ephemeral=True)
        return
    tasks = _award_requirements(requirements)
    color_value = int(role_color.value) if role_color is not None else DEFAULT_AWARD_ROLE_COLOR
    error = _award_text_error(name, description, tasks)
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return
    if award_type.value == "tracker" and not tasks:
        await interaction.response.send_message("A tracked award needs at least one named task or contract.", ephemeral=True)
        return
    if award_type.value == "custom" and tasks:
        await interaction.response.send_message("Custom awards are granted directly and cannot have tracker requirements.", ephemeral=True)
        return
    existing = await bot.cache.award_definitions(interaction.guild_id or 0, active_only=False)
    if any(item["name"].casefold() == name.strip().casefold() for item in existing):
        await interaction.response.send_message("An award with that name already exists.", ephemeral=True)
        return
    award_id = await bot.cache.create_award_definition(
        interaction.guild_id or 0, name.strip(), description.strip(), award_type.value, tasks, interaction.user.id,
        auto_grant=False, role_color=color_value,
    )
    role = await _ensure_guild_award_role(bot, interaction.guild, award_id, name.strip(), color_value) if interaction.guild else None
    role_note = f" Discord role: {role.mention}." if role is not None else ""
    await interaction.response.send_message(
        f"Created award **{name.strip()}**.{role_note}", ephemeral=True,
    )


@award_group.command(name="edit", description="Edit an award's name, description, requirements, or availability.")
@app_commands.describe(award_id="Award number from /award list", name="New name", description="New description",
                       requirements="Replacement semicolon-separated tasks", active="Whether members can use this award")
async def award_edit_command(interaction: discord.Interaction, award_id: int, name: str | None = None,
                             description: str | None = None, requirements: str | None = None,
                             active: bool | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    if not await _can_manage_awards(interaction, bot):
        await interaction.response.send_message("Only the server owner or configured award role can edit awards.", ephemeral=True)
        return
    award = await bot.cache.award_definition(interaction.guild_id or 0, award_id)
    if award is None:
        await interaction.response.send_message("That award was not found.", ephemeral=True)
        return
    tasks = _award_requirements(requirements) if requirements is not None else award["requirements"]
    next_name = name.strip() if name is not None else award["name"]
    next_description = description.strip() if description is not None else award["description"]
    error = _award_text_error(next_name, next_description, tasks)
    if error:
        await interaction.response.send_message(error, ephemeral=True)
        return
    if award["award_type"] == "tracker" and not tasks:
        await interaction.response.send_message("A tracked award must keep at least one requirement.", ephemeral=True)
        return
    existing = await bot.cache.award_definitions(interaction.guild_id or 0, active_only=False)
    if any(item["id"] != award_id and item["name"].casefold() == next_name.casefold() for item in existing):
        await interaction.response.send_message("An award with that name already exists.", ephemeral=True)
        return
    await bot.cache.update_award_definition(
        interaction.guild_id or 0, award_id, name=next_name, description=next_description,
        requirements=tasks, active=award["active"] if active is None else active,
        auto_grant=False,
    )
    if interaction.guild is not None and interaction.guild.id != bot.settings.award_test_guild_id:
        await _ensure_guild_award_role(bot, interaction.guild, award_id, next_name, int(award["role_color"]))
    elif interaction.guild is not None and next_name.casefold() != award["name"].casefold():
        old_role = discord.utils.find(
            lambda item: item.name.casefold() == award["name"].casefold() and not item.managed,
            interaction.guild.roles,
        )
        if old_role is not None:
            with suppress(discord.Forbidden, discord.HTTPException):
                await old_role.edit(name=next_name[:100], reason="SC Companion award renamed")
        else:
            await _ensure_award_role(interaction.guild, next_name)
    await interaction.response.send_message(f"Updated award `#{award_id}` — **{next_name}**.", ephemeral=True)


@award_group.command(name="report", description="Report completion of one tracked task or contract.")
@app_commands.describe(award_id="Tracked award number", task="Exact task or contract name", citation="Brief proof or citation")
async def award_report_command(interaction: discord.Interaction, award_id: int, task: str, citation: str) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    award = await bot.cache.award_definition(interaction.guild_id or 0, award_id)
    if award is None or not award["active"] or award["award_type"] != "tracker":
        await interaction.response.send_message("That active tracked award was not found.", ephemeral=True)
        return
    if not citation.strip() or len(citation.strip()) > AWARD_CITATION_LIMIT:
        await interaction.response.send_message(f"Citations must be 1-{AWARD_CITATION_LIMIT} characters.", ephemeral=True)
        return
    matched = next((item for item in award["requirements"] if item.casefold() == task.strip().casefold()), None)
    if matched is None:
        available = ", ".join(award["requirements"])
        await interaction.response.send_message(f"Use one of these exact requirements: {available}"[:1900], ephemeral=True)
        return
    approved = await bot.cache.approved_award_tasks(interaction.guild_id or 0, award_id, interaction.user.id)
    if matched.casefold() in approved:
        await interaction.response.send_message("That requirement is already approved for you.", ephemeral=True)
        return
    report_id = await bot.cache.submit_award_report(
        interaction.guild_id or 0, award_id, interaction.user.id, str(interaction.user), matched, citation.strip()
    )
    await interaction.response.send_message(
        f"Completion report `#{report_id}` submitted for **{award['name']}** — **{matched}**.", ephemeral=True
    )


@award_group.command(name="queue", description="Show completion reports waiting for review.")
async def award_queue_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    if not await _can_manage_awards(interaction, bot):
        await interaction.response.send_message("Only configured award managers can view this queue.", ephemeral=True)
        return
    reports = await bot.cache.pending_award_reports(interaction.guild_id or 0)
    embed = discord.Embed(title="Award completion review queue", color=discord.Color.gold())
    embed.description = "No reports are waiting." if not reports else "Review with `/award review`."
    for report in reports[:10]:
        embed.add_field(
            name=f"#{report['id']} · {report['award_name']} · {report['task_name']}",
            value=f"<@{report['user_id']}> — {report['citation']}"[:1024], inline=False,
        )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@award_group.command(name="review", description="Approve or reject a reported task completion.")
@app_commands.choices(decision=[app_commands.Choice(name="Approve", value="approved"),
                               app_commands.Choice(name="Reject", value="rejected")])
async def award_review_command(interaction: discord.Interaction, report_id: int,
                               decision: app_commands.Choice[str]) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    if not await _can_manage_awards(interaction, bot):
        await interaction.response.send_message("Only configured award managers can review reports.", ephemeral=True)
        return
    result = await bot.cache.review_award_report(interaction.guild_id or 0, report_id, decision.value, interaction.user.id)
    if result is None:
        await interaction.response.send_message("That pending report was not found.", ephemeral=True)
        return
    completion = ""
    if decision.value == "approved":
        award = await bot.cache.award_definition(interaction.guild_id or 0, result["award_id"])
        approved = await bot.cache.approved_award_tasks(interaction.guild_id or 0, result["award_id"], result["user_id"])
        if award and "award nomination" in approved:
            completion = (f" <@{result['user_id']}> has an approved recommendation; "
                          f"a manager can now grant **{award['name']}**.")
        elif award and all(task.casefold() in approved for task in award["requirements"]):
            completion = (f" All requirements are approved for <@{result['user_id']}>; "
                          f"a manager can now grant **{award['name']}**.")
    await interaction.response.send_message(f"Report `#{report_id}` {decision.value}.{completion}", ephemeral=True)


@award_group.command(name="grant", description="Grant an eligible award with a short citation.")
async def award_grant_command(interaction: discord.Interaction, member: discord.Member,
                              award_id: int, citation: str) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    if not await _can_manage_awards(interaction, bot):
        await interaction.response.send_message("Only configured award managers can grant awards.", ephemeral=True)
        return
    award = await bot.cache.award_definition(interaction.guild_id or 0, award_id)
    if award is None or not award["active"]:
        await interaction.response.send_message("That active award was not found.", ephemeral=True)
        return
    if not citation.strip() or len(citation.strip()) > AWARD_CITATION_LIMIT:
        await interaction.response.send_message(f"Citations must be 1-{AWARD_CITATION_LIMIT} characters.", ephemeral=True)
        return
    if award["requirements"]:
        approved = await bot.cache.approved_award_tasks(interaction.guild_id or 0, award_id, member.id)
        if "award nomination" not in approved and not all(
            task.casefold() in approved for task in award["requirements"]
        ):
            await interaction.response.send_message(
                "That member has not completed every award requirement.", ephemeral=True
            )
            return
    granted = await bot.cache.grant_award(
        interaction.guild_id or 0, award_id, member.id, str(member), citation.strip(), interaction.user.id
    )
    message = f"<@{member.id}> earned **{award['name']}** — {citation.strip()}" if granted else (
        f"<@{member.id}> already has **{award['name']}**."
    )
    role = await _ensure_guild_award_role(
        bot, interaction.guild, award_id, award["name"], int(award["role_color"]),
    ) if interaction.guild else None
    if role is not None and role not in member.roles:
        try:
            await member.add_roles(role, reason=f"Granted SC Companion award: {award['name']}")
        except (discord.Forbidden, discord.HTTPException):
            logging.warning("Could not assign award role %s to member %s", role.id, member.id)
    if granted:
        await _announce_award(
            bot, interaction.guild_id or 0, member.id, award["name"], award["description"],
        )
    await interaction.response.send_message(message)


@award_group.command(name="list", description="List available tracked and custom awards.")
async def award_list_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    awards = await bot.cache.award_definitions(interaction.guild_id or 0)
    embed = discord.Embed(title="Available awards", color=discord.Color.blurple())
    embed.description = "No awards have been created." if not awards else None
    for award in awards[:20]:
        requirements = "\n".join(f"• {item}" for item in award["requirements"])
        kind = "Tracked" if award["award_type"] == "tracker" else "Custom"
        value = f"{award['description']}\n**Type:** {kind}"
        if requirements:
            value += f"\n**Requirements:**\n{requirements}"
        embed.add_field(name=f"#{award['id']} · {award['name']}", value=value[:1024], inline=False)
    if awards:
        embed.set_footer(text="Submit one completed requirement at a time with /award report.")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@award_group.command(name="profile", description="Show awards earned by you or another member.")
async def award_profile_command(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot) or await _enabled_award_settings(interaction, bot) is None:
        return
    target = member or interaction.user
    awards = await bot.cache.member_awards(interaction.guild_id or 0, target.id)
    embed = discord.Embed(title=f"Awards · {target.display_name}", color=discord.Color.green())
    embed.description = "No awards earned yet." if not awards else None
    for award in awards[:20]:
        embed.add_field(name=award["name"], value=f"{award['description']}\n*{award['citation']}*"[:1024], inline=False)
    await interaction.response.send_message(embed=embed)


@audit_group.command(name="recent", description="Show recent bot audit events.")
@app_commands.describe(limit="Number of recent audit events to show, from 1 to 20.")
async def audit_recent_command(interaction: discord.Interaction, limit: int = 10) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return
    if interaction.guild_id != bot.settings.discord_guild_id or interaction.user.id not in bot.settings.bot_admin_user_ids:
        await interaction.response.send_message("You do not have permission to view audit logs.", ephemeral=True)
        return
    if limit < 1 or limit > 20:
        await interaction.response.send_message("Limit must be between 1 and 20.", ephemeral=True)
        return

    events = await bot.cache.recent_audit_events(limit)
    await interaction.response.send_message(embed=build_audit_recent_embed(events), ephemeral=True)


@app_commands.command(name="exec", description="Show the current Executive Hangar clock.")
async def exec_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    await interaction.response.defer(thinking=True, ephemeral=True)
    if interaction.guild_id != bot.settings.discord_guild_id:
        context = await bot.resolve_exec_status_context(timer_scope(bot, interaction.guild_id))
        await interaction.followup.send(embed=build_exec_status_embed(context), ephemeral=True)
        return
    await bot.sync_exec_status_message()

    if bot.settings.exec_status_channel_id:
        await interaction.followup.send(
            f"Executive Hangar panel refreshed in <#{bot.settings.exec_status_channel_id}>.",
            ephemeral=True,
        )
        return

    await interaction.followup.send("Executive Hangar status channel is not configured.", ephemeral=True)


@app_commands.command(name="execset", description="Correct the Executive Hangar timer.")
@app_commands.describe(
    phase="Current Executive Hangar phase.",
    remaining_minutes="Minutes remaining in the selected phase.",
)
@app_commands.choices(
    phase=[
        app_commands.Choice(name="Closed", value="closed"),
        app_commands.Choice(name="Open", value="open"),
        app_commands.Choice(name="Resetting", value="resetting"),
    ]
)
async def execset_command(
    interaction: discord.Interaction,
    phase: app_commands.Choice[str],
    remaining_minutes: int,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if not _can_manage_exec_timer(interaction, bot.settings):
        await interaction.response.send_message("You do not have permission to update the Executive Hangar timer.", ephemeral=True)
        return

    try:
        cycle_start = calculate_cycle_start_from_phase(phase.value, remaining_minutes)
    except ValueError as error:
        await interaction.response.send_message(str(error), ephemeral=True)
        return

    payload = {
            "cycle_start_unix": cycle_start,
            "updated_by": interaction.user.id,
            "updated_by_name": str(interaction.user),
            "updated_at_unix": discord.utils.utcnow().timestamp(),
            "phase": phase.value,
            "remaining_minutes": remaining_minutes,
        }
    if interaction.guild_id != bot.settings.discord_guild_id:
        review_id = await bot.cache.submit_review_request(
            "timer", payload, submitted_by=interaction.user.id, submitted_by_name=str(interaction.user),
            origin_guild_id=interaction.guild_id, origin_channel_id=interaction.channel_id,
        )
        await interaction.response.send_message(
            f"Timer correction #{review_id} was sent to the central review queue. It will only affect this server after approval.",
            ephemeral=True,
        )
        return
    await bot.cache.set(exec_override_cache_key(None), payload, 315360000)
    await bot.sync_exec_status_message()
    await bot.log_audit_event(
        "Executive Timer Corrected",
        {
            "User": _audit_user(interaction.user),
            "Channel": _audit_channel(interaction.channel_id),
            "Phase": phase.name,
            "Remaining Minutes": remaining_minutes,
        },
        color=discord.Color.gold(),
    )
    await interaction.response.send_message("Executive Hangar timer override saved and status message updated.", ephemeral=True)


@app_commands.command(name="execclear", description="Clear the manual Executive Hangar timer override.")
async def execclear_command(interaction: discord.Interaction) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    if not _can_manage_exec_timer(interaction, bot.settings):
        await interaction.response.send_message("You do not have permission to clear the Executive Hangar timer.", ephemeral=True)
        return

    await bot.cache.delete(exec_override_cache_key(timer_scope(bot, interaction.guild_id)))
    await bot.sync_exec_status_message()
    await bot.log_audit_event(
        "Executive Timer Override Cleared",
        {
            "User": _audit_user(interaction.user),
            "Channel": _audit_channel(interaction.channel_id),
        },
        color=discord.Color.gold(),
    )
    await interaction.response.send_message("Executive Hangar timer override cleared. Using community timer source again.", ephemeral=True)


def build_exec_status_embed(status_context: dict) -> discord.Embed:
    source_status = status_context["source_status"]
    corrected_status = status_context.get("corrected_status")
    override = status_context.get("override")
    display_status = corrected_status or source_status

    embed = discord.Embed(
        title="Executive Hangar Clock",
        description=f"Status: {display_status.status}\nPhase: {display_status.status_detail}",
        url=display_status.source_url,
        color=discord.Color.green() if display_status.status == "Open" else discord.Color.red(),
    )
    embed.add_field(name="Active Timer", value=_format_exec_status(display_status), inline=False)

    if corrected_status is not None and isinstance(override, dict):
        embed.add_field(name="Website Source Timer", value=_format_exec_status(source_status), inline=False)
        updated_by = override.get("updated_by")
        updated_by_name = override.get("updated_by_name")
        if isinstance(updated_by, int):
            user = f"<@{updated_by}>"
        else:
            user = str(updated_by_name or "Unknown user")
        updated_at = override.get("updated_at_unix")
        updated_line = f"\nUpdated: <t:{int(updated_at)}:R>" if isinstance(updated_at, (int, float)) else ""
        embed.add_field(
            name="Manual Correction",
            value=f"Corrected by: {user}{updated_line}",
            inline=False,
        )

    embed.set_footer(
        text="Source timer: contestedzonetimers.com community timer. Corrected timer shown when manually adjusted."
    )
    return embed


def build_exec_example_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Example /exec Response",
        description="This is an example of what the live Executive Hangar response shows.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Information included",
        value="Current open/closed status, active phase, light state, and Discord-relative time until the next change.",
        inline=False,
    )
    embed.add_field(
        name="How to run it",
        value="1. Type `/exec`.\n2. Select the **/exec** command from **Peep**.\n3. Press **Enter**.",
        inline=False,
    )
    embed.set_footer(text="The separate Executive Hangar Clock embed in this channel updates automatically.")
    return embed


def _visitor_example_embed(
    title: str,
    command: str,
    description: str,
    fields: tuple[tuple[str, str], ...],
) -> discord.Embed:
    embed = discord.Embed(
        title=title,
        description=f"**Example command:** `{command}`\n{description}",
        color=discord.Color.blurple(),
    )
    for name, value in fields:
        embed.add_field(name=name, value=value, inline=False)
    embed.set_footer(text="Example data only. Run the command for current results.")
    return embed


def build_visitor_command_example_embeds() -> dict[str, discord.Embed]:
    """Return one durable, realistic response example for every Visitor command channel."""
    return {
        "ship-search": _visitor_example_embed(
            "Example /ship Response",
            "/ship name: Carrack",
            "Type `/ship`, select the `name` option, enter or choose `Carrack`, then submit. Results summarize role, manufacturer, crew, cargo, and useful specifications.",
            (("Anvil Carrack", "Expedition · Crew 4–6 · Cargo 456 SCU"), ("Key data", "Length 126.5 m · Large hangar · Medical facility"), ("Source", "Current game-data reference link")),
        ),
        "trade-tools": _visitor_example_embed(
            "Example Trade Response",
            "/trade routing starting_point: Area18 investment: 500000",
            "Type `/trade`, select `routing`, choose `starting_point`, and enter or choose `Area18`. Optionally set `ship`, `investment`, `max_stops`, or `stay_system`, then submit.",
            (("Buy", "Medical Supplies at Area18 · 18.25 aUEC/unit"), ("Sell", "Baijini Point · 19.41 aUEC/unit"), ("Estimate", "Cost 492,750 aUEC · Revenue 524,070 aUEC · Profit 31,320 aUEC"), ("Commodity search", "Type `/commodity`, select `name`, enter or choose `Gold`, then submit for market locations and prices.")),
        ),
        "mining-tools": _visitor_example_embed(
            "Example /mining Response",
            "/mining material: Quantanium",
            "Type `/mining`, select the `material` option, enter or choose `Quantanium`, then submit. Optional `system` and `planet` options narrow the results.",
            (("Best locations", "Lyria · Aaron Halo · microTech moon belts"), ("Scan signature", "High-value volatile mineral; confirm cluster composition before extraction"), ("Handling", "Transport promptly after collection and monitor instability"), ("Community data", "Type `/miningadd`, then fill `material`, `system`, `location_type`, and `location` to submit a verified location. Use `/miningsubtract` with the same fields to remove an incorrect location, including imported data."), ("Industry tools", "Use `/industry split` for crew payouts, `/industry refinery` for completion times, or `/industry brief` for an operation brief.")),
        ),
        "blueprints": _visitor_example_embed(
            "Example Blueprint Response",
            "/blueprint name: NDB-28 Repeater qualities: Titanium=750, Gold=820, Lindinium=910",
            "Type `/blueprint`, select `name`, and choose the blueprint. Add `qualities` to calculate crafted stats. Enter one number, such as `750`, to apply it to every material, or enter comma-separated `Material=quality` pairs to give every required material a different value. Qualities must be from 0 to 1000.",
            (("NDB-28 Repeater", "Vehicle weapon · Blueprint available"), ("Required materials", "Titanium 0.64 SCU · Gold 0.22 SCU · Lindinium 0.13 SCU"), ("Quality calculation", "Titanium Q750: Integrity +5.0%\nGold Q820: Impact Force +3.2%\nLindinium Q910: Impact Force +4.1%"), ("Command tips", "Use `qualities: 750` for the same quality on all materials. Use `/myblueprints` to search saved blueprints.")),
        ),
        "missions-wikelo": _visitor_example_embed(
            "Example Mission & Wikelo Response",
            "/mission rep_giver: Wikelo",
            "Type `/mission` and choose a name or filter. Use `/wikelo` when you want to search Wikelo contracts by reward or required item.",
            (("Mission search", "Filter by region, reputation giver, reputation level, or mission type."), ("Wikelo search", "Use `/wikelo` and choose a reward or mission such as `Golem` to see the turn-in list, required reputation, and reputation awarded.")),
        ),
        "item-locator": _visitor_example_embed(
            "Example Item Locator Response",
            "/item search name: FS-9 LMG",
            "Type `/item`, select `search`, choose the `name` option, enter or choose `FS-9 LMG`, then submit. Optional `category`, `section`, `size`, and `location` options narrow the results.",
            (("FS-9 LMG", "Personal Weapons · Light machine gun"), ("Purchase locations", "CenterMass, Area18 · Live Fire Weapons, Port Tressler"), ("Details", "Price, stock status, manufacturer, size, and source link when available")),
        ),
        "inventory-search": _visitor_example_embed(
            "Example /inventory search Response",
            "/inventory search item: FS-9 station: Port Tressler",
            "Type `/inventory`, select `search`, choose `item`, and enter or choose `FS-9`. Add `station` only if you want to limit the search to `Port Tressler`, then submit.",
            (("FS-9 LMG × 2", "Port Tressler · Personal Weapons / Weapons"), ("FS-9 Magazine × 14", "Port Tressler · Personal Weapons / Ammunition"), ("Privacy", "Only your linked inventory is searched")),
        ),
        "timers": _visitor_example_embed(
            "Example Timer Responses",
            "/exec",
            "Use `/exec` for the Executive Hangar clock. Use `/cztimer` to create and manage this server's Contested Zone timers.",
            (("Executive Hangar", "Current phase, lights, and next change time."), ("Contested Zone", "Persistent keycard, compboard, and door countdowns for this Discord.")),
        ),
    }


def _format_exec_status(status: ExecHangarStatus) -> str:
    return (
        f"Status: {status.status}\n"
        f"Phase: {status.status_detail}\n"
        f"Lights: {status.lights}\n"
        f"Next Change: <t:{status.next_change_unix}:R>\n"
        f"At: <t:{status.next_change_unix}:T>"
    )


def build_admin_channels_embed(settings: Settings) -> discord.Embed:
    embed = build_command_channel_directory_embed(settings)
    embed.title = "Bot Management - Command Channels"

    special_channels = [
        _line("Command Reference", f"<#{settings.commands_channel_id}>" if settings.commands_channel_id else None),
        _line("Audit Log", f"<#{settings.audit_log_channel_id}>" if settings.audit_log_channel_id else None),
        _line("Executive Status", f"<#{settings.exec_status_channel_id}>" if settings.exec_status_channel_id else None),
        _line("CZ Dashboard", f"<#{settings.cz_timers_channel_id}>" if settings.cz_timers_channel_id else None),
    ]
    embed.add_field(
        name="Bot Channels",
        value="\n".join(line for line in special_channels if line) or "No bot channels configured.",
        inline=False,
    )
    return embed


def build_admin_health_embed(bot: GameAssistBot) -> discord.Embed:
    settings = bot.settings
    now = int(discord.utils.utcnow().timestamp())
    description = [
        _line("Status", "Online"),
        _line("File protection", bot.malware.summary()["status"]),
        _line("Malware definitions", bot.malware.version or "Not loaded"),
        _line("Uptime", _format_duration(max(0, now - bot.started_at_unix))),
        _line("Guild ID", str(settings.discord_guild_id) if settings.discord_guild_id else "Global commands"),
        _line("Command Channels", str(len(settings.command_channel_ids))),
        _line("Audit Log", f"<#{settings.audit_log_channel_id}>" if settings.audit_log_channel_id else "Not configured"),
        _line("Change Command Roles", _format_role_ids(settings.exec_admin_role_ids)),
        _line("Admin/Audit Roles", _format_role_ids(settings.bot_admin_role_ids)),
        _line("Admin/Audit Users", _format_user_ids(settings.bot_admin_user_ids)),
        _line("Database", settings.database_path),
        _line("Cache TTL", _format_duration(settings.cache_ttl_seconds)),
    ]
    return discord.Embed(
        title="Bot Management - Health",
        description="\n".join(line for line in description if line),
        color=discord.Color.green(),
    )


def build_audit_recent_embed(events: list[dict]) -> discord.Embed:
    embed = discord.Embed(
        title="Audit - Recent Events",
        color=discord.Color.blurple(),
        timestamp=discord.utils.utcnow(),
    )
    if not events:
        embed.description = "No audit events recorded yet."
        return embed

    for event in events:
        fields = event.get("fields") if isinstance(event.get("fields"), dict) else {}
        summary_parts = []
        for key in ("Command", "User", "Channel", "Action", "Timer", "Material", "Phase"):
            value = fields.get(key)
            if value:
                summary_parts.append(f"{key}: {value}")
        summary = "\n".join(summary_parts) or "No details recorded."
        created_at = event.get("created_at")
        when = f" <t:{created_at}:R>" if isinstance(created_at, int) else ""
        embed.add_field(
            name=f"{event.get('title', 'Audit Event')}{when}",
            value=_truncate_audit_value(summary),
            inline=False,
        )
    return embed


def _can_manage_exec_timer(interaction: discord.Interaction, settings: Settings) -> bool:
    return _can_manage_change_commands(interaction, settings)


def _can_manage_change_commands(interaction: discord.Interaction, settings: Settings) -> bool:
    user = interaction.user
    if not isinstance(user, discord.Member):
        return False

    if any(role.name.casefold() == BOT_MANAGER_ROLE_NAME.casefold() for role in user.roles):
        return True

    if settings.exec_admin_role_ids:
        user_role_ids = {role.id for role in user.roles}
        return bool(user_role_ids.intersection(settings.exec_admin_role_ids))

    return user.guild_permissions.manage_guild


def _can_manage_admin_commands(interaction: discord.Interaction, settings: Settings) -> bool:
    user = interaction.user
    if not isinstance(user, discord.Member):
        return False

    if any(role.name.casefold() == BOT_MANAGER_ROLE_NAME.casefold() for role in user.roles):
        return True

    # Public installations are governed only by authority granted in that
    # Discord server. Global Peep administrator IDs must not grant access in a
    # third-party SC Companion server.
    if settings.runtime_profile == "public":
        return user.guild_permissions.manage_guild

    if user.id in settings.bot_admin_user_ids:
        return True

    if settings.bot_admin_role_ids:
        user_role_ids = {role.id for role in user.roles}
        return bool(user_role_ids.intersection(settings.bot_admin_role_ids))

    return user.guild_permissions.manage_guild


def _format_role_ids(role_ids: tuple[int, ...]) -> str:
    return ", ".join(f"<@&{role_id}>" for role_id in role_ids) if role_ids else "Manage Server fallback"


def _format_user_ids(user_ids: tuple[int, ...]) -> str:
    return ", ".join(f"<@{user_id}>" for user_id in user_ids) if user_ids else "None configured"


@app_commands.command(name="cztimer", description="Start a local contested-zone countdown.")
@app_commands.describe(
    timer="The contested-zone timer to track.",
    started_minutes_ago="Optional minutes already elapsed.",
)
@app_commands.choices(
    timer=[
        app_commands.Choice(name="Blue keycard terminal - 15 min", value="blue_keycard"),
        app_commands.Choice(name="Compboard/tablet - 30 min", value="compboard"),
        app_commands.Choice(name="Red supervisor keycard - 30 min", value="red_keycard"),
        app_commands.Choice(name="Ruin timer door cycle - 20 min", value="ruin_timer_door"),
    ]
)
async def cztimer_command(
    interaction: discord.Interaction,
    timer: app_commands.Choice[str],
    started_minutes_ago: int = 0,
) -> None:
    if started_minutes_ago < 0:
        await interaction.response.send_message("Elapsed minutes cannot be negative.", ephemeral=True)
        return

    durations = {
        "blue_keycard": ("Blue Keycard Terminal", 15 * 60),
        "compboard": ("Compboard / Tablet", 30 * 60),
        "red_keycard": ("Red Supervisor Keycard", 30 * 60),
        "ruin_timer_door": ("Ruin Timer Door Cycle", 20 * 60),
    }
    label, duration = durations[timer.value]
    ends_at = calculate_countdown_end_unix(duration, started_minutes_ago)

    embed = discord.Embed(
        title=label,
        description=f"Ready <t:{ends_at}:R>\nReady at <t:{ends_at}:T>",
        color=discord.Color.orange(),
    )
    embed.set_footer(text="Local helper timer based on known contested-zone durations")
    await interaction.response.send_message(embed=embed, ephemeral=True)


class CZTimerDashboardView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Start Blue Keycards", style=discord.ButtonStyle.primary, custom_id="cz:start:blue_keycard", row=0)
    async def start_blue_keycard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "start", "blue_keycard")

    @discord.ui.button(label="Reset Blue Keycards", style=discord.ButtonStyle.secondary, custom_id="cz:reset:blue_keycard", row=0)
    async def reset_blue_keycard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "reset", "blue_keycard")

    @discord.ui.button(label="Start Compboards", style=discord.ButtonStyle.primary, custom_id="cz:start:compboard", row=1)
    async def start_compboard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "start", "compboard")

    @discord.ui.button(label="Reset Compboards", style=discord.ButtonStyle.secondary, custom_id="cz:reset:compboard", row=1)
    async def reset_compboard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "reset", "compboard")

    @discord.ui.button(label="Start Red Keycards", style=discord.ButtonStyle.primary, custom_id="cz:start:red_keycard", row=2)
    async def start_red_keycard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "start", "red_keycard")

    @discord.ui.button(label="Reset Red Keycards", style=discord.ButtonStyle.secondary, custom_id="cz:reset:red_keycard", row=2)
    async def reset_red_keycard(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "reset", "red_keycard")

    @discord.ui.button(label="Start Timer Doors", style=discord.ButtonStyle.primary, custom_id="cz:start:timer_door", row=3)
    async def start_timer_door(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "start", "timer_door")

    @discord.ui.button(label="Reset Timer Doors", style=discord.ButtonStyle.secondary, custom_id="cz:reset:timer_door", row=3)
    async def reset_timer_door(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "reset", "timer_door")

    @discord.ui.button(label="Reset All", style=discord.ButtonStyle.danger, custom_id="cz:reset:all", row=4)
    async def reset_all(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        del button
        await handle_cz_timer_button(interaction, "reset_all", None)


async def handle_cz_timer_button(
    interaction: discord.Interaction,
    action: str,
    timer_key: str | None,
) -> None:
    bot = interaction.client
    if not isinstance(bot, GameAssistBot):
        await interaction.response.send_message("Bot is not fully initialized.", ephemeral=True)
        return

    scope = timer_scope(bot, interaction.guild_id)
    timers = await get_cz_dashboard_timers(bot.cache, scope)
    now = int(discord.utils.utcnow().timestamp())

    if action == "start" and timer_key in CZ_TIMER_DEFINITIONS:
        label, duration = CZ_TIMER_DEFINITIONS[timer_key]
        timers[timer_key] = {
            "end_unix": now + duration,
            "updated_by": interaction.user.id,
            "updated_by_name": str(interaction.user),
            "updated_at_unix": now,
        }
        message = f"{label} timer started."
    elif action == "reset" and timer_key in CZ_TIMER_DEFINITIONS:
        label, _duration = CZ_TIMER_DEFINITIONS[timer_key]
        timers.pop(timer_key, None)
        message = f"{label} timer reset."
    elif action == "reset_all":
        timers = {}
        message = "All CZ timers reset."
    else:
        await interaction.response.send_message("Unknown CZ timer action.", ephemeral=True)
        return

    await set_cz_dashboard_timers(bot.cache, timers, scope)
    embed = build_cz_dashboard_embed(timers)
    await interaction.response.edit_message(embed=embed, view=CZTimerDashboardView())
    await bot.log_audit_event(
        "CZ Timer Updated",
        {
            "User": _audit_user(interaction.user),
            "Channel": _audit_channel(interaction.channel_id),
            "Action": action,
            "Timer": CZ_TIMER_DEFINITIONS[timer_key][0] if timer_key in CZ_TIMER_DEFINITIONS else "All",
        },
        color=discord.Color.orange(),
    )
    await interaction.followup.send(message, ephemeral=True)


async def get_cz_dashboard_timers(cache: SQLiteCache, guild_id: int | None = None) -> dict:
    timers = await cache.get(cz_timers_cache_key(guild_id))
    return timers if isinstance(timers, dict) else {}


async def set_cz_dashboard_timers(cache: SQLiteCache, timers: dict, guild_id: int | None = None) -> None:
    await cache.set(cz_timers_cache_key(guild_id), timers, 315360000)


def build_cz_dashboard_embed(timers: dict) -> discord.Embed:
    embed = discord.Embed(
        title="Contested Zone Timers",
        description="Use the buttons below to start or reset shared CZ timers.",
        color=discord.Color.orange(),
    )

    for key, (label, duration) in CZ_TIMER_DEFINITIONS.items():
        timer = timers.get(key)
        value = _format_cz_timer_value(timer, duration)
        embed.add_field(name=label, value=value, inline=False)

    embed.set_footer(text="Shared dashboard. Timers update when buttons are used and refresh every 60s while the bot is running.")
    return embed


def build_cz_example_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Example /cztimer Response",
        description="This is an example of how shared Contested Zone timer responses work.",
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="After starting a timer",
        value="The response confirms the selected objective, shows when it will be ready, and records who started it.",
        inline=False,
    )
    embed.add_field(
        name="How to run it",
        value="Type `/cztimer`, select the required `timer` option, choose the objective, optionally set `started_minutes_ago`, then submit. You can also use the live dashboard buttons below.",
        inline=False,
    )
    embed.set_footer(text="The live dashboard updates automatically every 60 seconds.")
    return embed


def _format_cz_timer_value(timer: object, duration: int) -> str:
    if not isinstance(timer, dict):
        return f"Ready\nDefault duration: {_format_duration(duration)}"

    end_unix = timer.get("end_unix")
    if not isinstance(end_unix, int):
        return f"Ready\nDefault duration: {_format_duration(duration)}"

    now = int(discord.utils.utcnow().timestamp())
    user_id = timer.get("updated_by")
    user = f"<@{user_id}>" if isinstance(user_id, int) else str(timer.get("updated_by_name") or "Unknown user")

    if end_unix <= now:
        return f"Ready\nLast started by: {user}"

    return f"Ready <t:{end_unix}:R>\nAt <t:{end_unix}:T>\nStarted by: {user}"


def _format_duration(seconds: int) -> str:
    minutes = seconds // 60
    return f"{minutes} min"


def _companion_lookup_link(tool: str, **filters: str | int | float | None) -> str:
    params = {"tool": tool}
    params.update({key: str(value) for key, value in filters.items() if value is not None and value != ""})
    return f"[View on SC Companion](https://sccompanion.org/#{urlencode(params)})"


def _add_companion_lookup(
    embed: discord.Embed, tool: str, **filters: str | int | float | None,
) -> None:
    link = _companion_lookup_link(tool, **filters)
    if len(link) <= 1024:
        embed.add_field(name="More Details", value=link, inline=False)


def build_ship_embed(result: ShipResult) -> discord.Embed:
    embed = discord.Embed(
        title=result.name,
        description=result.description or "No basic description available.",
        url=result.source_url,
        color=discord.Color.dark_teal(),
    )

    overview = [
        _line("Manufacturer", result.manufacturer),
        _line("Type", result.vehicle_type),
        _line("Role", result.role),
        _line("Size", result.size),
        _line("Status", result.status),
    ]
    embed.add_field(name="Overview", value="\n".join(line for line in overview if line) or "Unknown", inline=False)

    specs = [
        _line("Cargo", f"{_format_number(result.cargo_capacity)} SCU" if result.cargo_capacity is not None else None),
        _line("Crew", str(result.crew) if result.crew is not None else None),
    ]
    embed.add_field(name="Specs", value="\n".join(line for line in specs if line) or "Unknown", inline=False)

    embed.add_field(name="Pledge Store", value=_format_pledge(result), inline=False)
    embed.add_field(name="In-Game Purchase", value=_format_purchases(result), inline=False)
    _add_companion_lookup(embed, "ship", query=result.name)
    embed.set_footer(text=f"Source: {result.source_name} + UEX pledge/pricing data")
    return embed


def build_commodity_embed(
    result: CommodityResult,
    quantity_scu: float | None = None,
    system: str | None = None,
    purchase_system: str | None = None,
    sell_system: str | None = None,
) -> discord.Embed:
    purchase_filter = purchase_system or system
    sell_filter = sell_system or system
    description = [
        _line("Code", result.code),
        _line("Purchase System", purchase_filter),
        _line("Sell System", sell_filter),
    ]

    embed = discord.Embed(
        title=result.name,
        description="\n".join(line for line in description if line),
        url=result.wiki_url,
        color=discord.Color.gold(),
    )
    embed.add_field(
        name="Purchase Locations",
        value=_format_markets(result.buy_from),
        inline=False,
    )
    embed.add_field(
        name="Sell Locations",
        value=_format_markets(result.sell_to),
        inline=False,
    )
    if quantity_scu is not None:
        embed.add_field(
            name=f"Estimate for {_format_number(quantity_scu)} SCU",
            value=_format_commodity_estimate(result, quantity_scu),
            inline=False,
        )
    uex_url = _uex_commodity_url(result.name)
    embed.add_field(
        name="Source",
        value=f"{result.source_name} · [View on UEX]({uex_url})",
        inline=False,
    )
    _add_companion_lookup(
        embed, "commodity", name=result.name, purchase_system=purchase_filter, sell_system=sell_filter,
    )
    return embed


def _uex_commodity_url(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
    return f"https://uexcorp.space/commodities/info/name/{slug}/"


def build_mining_embed(
    result: MiningLocationResult,
    system: str | None = None,
    planet: str | None = None,
    page: int = 1,
    *,
    material: str | None = None,
) -> discord.Embed:
    page_count = _mining_location_page_count(result)
    matching_systems = ", ".join(
        group.system for group in result.location_groups or [] if _mining_system_group_has_locations(group)
    )
    description = [
        _line("Code", result.code),
        _format_mining_signature_block(result.rock_signatures),
        _line("System Filter", system),
        _line("Location Filter", planet),
        _line("Matching Systems", matching_systems if page_count > 1 and not system else None),
        _line("Location Basis", result.location_basis),
        _line("Refined Sell", _format_currency(result.refined_sell_price, "aUEC") if result.refined_sell_price else None),
        _line("Raw Sell", _format_currency(result.raw_sell_price, "aUEC") if result.raw_sell_price else None),
        _line("Tip", "Use the system selector or optional `system` field to narrow results." if page_count > 1 and not system else None),
    ]
    flags = _format_mining_flags(result)
    if flags:
        description.append(_line("Flags", flags))
    description.append(
        _companion_lookup_link("mining", material=material or result.material_name, system=system, planet=planet)
    )

    embed = discord.Embed(
        title=f"{result.material_name} Mining",
        description="\n".join(line for line in description if line),
        url=result.source_url,
        color=discord.Color.dark_gold(),
    )
    field_name = "Mining Locations"
    if page_count > 1:
        field_name = f"{field_name} (Page {page}/{page_count})"
    embed.add_field(name=field_name, value=_format_mining_location_page(result, page), inline=False)
    embed.set_footer(text=f"Source: {result.source_name} mining locations")
    return embed


async def build_multi_mining_signature_embed(
    sources: SourceRegistry,
    query: str,
    terms: list[str],
) -> discord.Embed:
    results: list[tuple[str, MiningLocationResult, list[int]]] = []
    missing: list[str] = []
    for term in terms:
        result = await sources.lookup_mining_material(term)
        if result is None:
            missing.append(term)
            continue
        signatures = _mining_term_signatures(result, term)
        results.append((term, result, signatures))

    material_names = _unique_preserve_order([result.material_name for _, result, _ in results])
    shared_signatures = _shared_mining_signatures([signatures for _, _, signatures in results])
    description = [
        _line("Search", query),
        _line("Materials", ", ".join(material_names) if material_names else None),
    ]
    if missing:
        description.append(_line("Not Found", ", ".join(missing)))

    embed = discord.Embed(
        title="Mining Signature Match",
        description="\n".join(line for line in description if line) or "No matching materials found.",
        color=discord.Color.dark_gold(),
    )
    embed.add_field(
        name="Rock Signatures",
        value=_format_rock_signatures(shared_signatures)
        if shared_signatures
        else "No shared rock signatures found for those materials.",
        inline=False,
    )
    _add_companion_lookup(embed, "mining", material=query)
    embed.set_footer(text="Multi-material mining searches show shared rock signatures only.")
    return embed


def build_blueprint_embed(
    result: BlueprintResult,
    name: str | None = None,
    category: str | None = None,
    material: str | None = None,
    mission_type: str | None = None,
    contractor: str | None = None,
    mission_page: int = 1,
    quality_values: dict[str, float] | None = None,
) -> discord.Embed:
    description = [
        _line("Category", result.category),
        _line("Craft Time", _format_seconds_duration(result.craft_time_seconds)),
        _line("Tiers", str(result.tiers) if result.tiers is not None else None),
        _line("Search", name),
        _line("Category Filter", category),
        _line("Material Filter", material),
        _line("Mission Type Filter", mission_type),
        _line("Contractor Filter", contractor),
    ]
    embed = discord.Embed(
        title=result.name,
        description="\n".join(line for line in description if line),
        color=discord.Color.dark_gold(),
    )
    ingredients = _blueprint_stat_ingredients(result)
    embed.add_field(name="Materials", value=_format_blueprint_ingredients(ingredients), inline=False)
    if quality_values:
        embed.add_field(
            name="Quality Calculation",
            value=_format_blueprint_quality_calculation(ingredients, quality_values),
            inline=False,
        )
    page_count = _blueprint_mission_page_count(result.missions)
    field_name = "Blueprint Missions"
    if page_count > 1:
        field_name = f"{field_name} (Page {mission_page}/{page_count})"
    embed.add_field(
        name=field_name,
        value=_format_blueprint_missions(result.missions, page=mission_page),
        inline=False,
    )
    _add_companion_lookup(
        embed, "blueprints", query=result.name, category=category, material=material,
        mission_type=mission_type, contractor=contractor,
    )
    embed.set_footer(text=result.version or "Current version")
    return embed


def build_mission_embed(result: MissionResult) -> discord.Embed:
    embed = discord.Embed(
        title=result.name,
        color=discord.Color(0x2F8FE5),
    )
    if result.contractor:
        embed.add_field(name="Reputation Giver", value=result.contractor, inline=True)
    if result.region:
        embed.add_field(name="Region", value=result.region, inline=True)
    if result.mission_type:
        embed.add_field(name="Mission Type", value=result.mission_type, inline=True)
    standing = " · ".join(filter(None, [
        result.min_standing_name,
        f"{result.min_standing_reputation:g} rep"
        if result.min_standing_reputation is not None else None,
    ]))
    if standing:
        embed.add_field(name="Required Reputation", value=standing, inline=False)
    rewards = []
    for reward in result.blueprint_rewards:
        chance = f" ({reward.drop_chance * 100:g}%)" if reward.drop_chance is not None else ""
        rewards.append(f"• {reward.name}{chance}")
    embed.add_field(
        name="Blueprint Rewards",
        value="\n".join(rewards)[:1024] if rewards else "No blueprint reward in the current dataset.",
        inline=False,
    )
    embed.set_footer(text=" · ".join(filter(None, [
        "Crusader Industries Contract Network",
        result.version,
    ])))
    return embed


def build_blueprint_selection_embed(
    results: list[BlueprintResult],
    category: str | None = None,
    material: str | None = None,
    mission_type: str | None = None,
    contractor: str | None = None,
    page: int = 1,
    has_next: bool = False,
) -> discord.Embed:
    description = [
        _line("Category Filter", category),
        _line("Material Filter", material),
        _line("Mission Type Filter", mission_type),
        _line("Contractor Filter", contractor),
    ]
    embed = discord.Embed(
        title="Blueprint Results",
        description="\n".join(line for line in description if line) or "Available blueprints matching your filters.",
        color=discord.Color.dark_gold(),
    )
    lines = []
    for index, result in enumerate(results[:25], start=1):
        lines.append(f"{index}. {result.name} - {_blueprint_result_label(result)}")

    embed.add_field(
        name="Available Blueprints",
        value=_limit_lines(lines, 1000),
        inline=False,
    )
    _add_companion_lookup(
        embed, "blueprints", category=category, material=material, mission_type=mission_type, contractor=contractor,
    )
    page_hint = f"Page {page}"
    if has_next:
        page_hint = f"{page_hint} | More results available"
    embed.set_footer(text=f"{page_hint} | Select a blueprint below to view materials and mission details.")
    return embed


def _blueprint_result_label(result: BlueprintResult) -> str:
    details = [value for value in [result.category, result.component_size] if value]
    return " | ".join(details) if details else "Blueprint"


def build_item_locator_selection_embed(
    results: list[ItemLocatorResult],
    name: str | None = None,
    category: str | None = None,
    section: str | None = None,
    size: str | None = None,
    location: str | None = None,
    page: int = 1,
    has_next: bool = False,
) -> discord.Embed:
    description = [
        _line("Search", name),
        _line("Category Filter", category),
        _line("Section Filter", section),
        _line("Size Filter", size),
        _line("Location Filter", location),
    ]
    embed = discord.Embed(
        title="Item Locator Results",
        description="\n".join(line for line in description if line) or "In-game buyable items matching your filters.",
        color=discord.Color.green(),
    )
    lines = [
        f"{index}. {result.name} - {_item_locator_result_label(result)}"
        for index, result in enumerate(results[:25], start=1)
    ]
    embed.add_field(name="Available Items", value=_limit_lines(lines, 1000), inline=False)
    _add_companion_lookup(embed, "items", query=name, category=category, section=section, size=size, location=location)
    page_hint = f"Page {page}"
    if has_next:
        page_hint = f"{page_hint} | More results available"
    embed.set_footer(text=f"{page_hint} | Select an item below to view buy locations.")
    return embed


def build_item_locator_embed(
    result: ItemLocatorResult,
    name: str | None = None,
    category: str | None = None,
    section: str | None = None,
    size: str | None = None,
    location: str | None = None,
) -> discord.Embed:
    description = [
        _line("Section", result.section),
        _line("Category", result.category),
        _line("Size", _item_size_label(result.size)),
        _line("Manufacturer", result.company_name),
        _line("Search", name),
        _line("Category Filter", category),
        _line("Section Filter", section),
        _line("Size Filter", size),
        _line("Location Filter", location),
    ]
    embed = discord.Embed(
        title=result.name,
        description="\n".join(line for line in description if line),
        url=result.wiki_url or result.source_url,
        color=discord.Color.green(),
    )
    embed.add_field(name="Purchase Locations", value=_format_item_purchase_locations(result.purchases), inline=False)
    _add_companion_lookup(
        embed, "items", query=result.name, category=category, section=section, size=size, location=location,
    )
    embed.set_footer(text=f"Source: {result.source_name}")
    return embed


def build_loot_item_embed(
    result: LootItemResult, sightings: list[dict] | None = None
) -> discord.Embed:
    details = [
        _line("Lootable", "Yes — game catalog flag"),
        _line("Type", result.classification),
        _line("Category", result.category),
        _line("Manufacturer", result.manufacturer),
        _line("Size", _item_size_label(result.size)),
        _line("Rarity", result.rarity),
        _line("Game Version", result.game_version),
    ]
    description = "\n".join(line for line in details if line)
    if result.description:
        summary = " ".join(result.description.split())
        description = f"{description}\n\n{summary[:700]}" if description else summary[:700]
    embed = discord.Embed(
        title=result.name,
        description=description,
        url=result.wiki_url,
        color=discord.Color.gold(),
    )
    prices = []
    if result.marketplace_sell_average:
        prices.append(f"Player marketplace average: {_format_currency(result.marketplace_sell_average, 'aUEC')}")
    if result.terminal_sell_average:
        prices.append(f"Terminal sell average: {_format_currency(result.terminal_sell_average, 'aUEC')}")
    embed.add_field(
        name="UEX Pricing",
        value="\n".join(prices) if prices else "No current UEX price average found.",
        inline=False,
    )
    embed.add_field(
        name="Locations",
        value=_format_approved_loot_sightings(sightings or []),
        inline=False,
    )
    embed.add_field(
        name="Links",
        value=f"[Star Citizen Wiki]({result.wiki_url}) • [Live prices on UEX]({result.uex_url})",
        inline=False,
    )
    _add_companion_lookup(embed, "lootItems", query=result.name)
    if result.image_url:
        embed.set_thumbnail(url=result.image_url)
    embed.set_footer(text="Item data: Star Citizen Wiki API • Prices: UEX • Unofficial community tool")
    return embed


def _wikelo_reward_summary(result: WikeloMissionResult) -> str:
    names = [reward.name for reward in result.rewards]
    return ", ".join(names) if names else "Reward details unavailable"


def build_wikelo_browse_embed(
    results: list[WikeloMissionResult], page: int, has_next: bool,
) -> discord.Embed:
    lines = [
        f"{index}. **{discord.utils.escape_markdown(result.name)}** — "
        f"{discord.utils.escape_markdown(_wikelo_reward_summary(result))}"
        for index, result in enumerate(results, start=(page - 1) * 25 + 1)
    ]
    embed = discord.Embed(
        title="Wikelo Contracts",
        description=_limit_lines(lines, 3900),
        color=discord.Color.gold(),
    )
    _add_companion_lookup(embed, "wikelo")
    page_hint = f"Page {page}"
    if has_next:
        page_hint += " · More contracts available"
    embed.set_footer(text=f"{page_hint} · Select a contract below to view requirements")
    return embed


def build_wikelo_embed(result: WikeloMissionResult) -> discord.Embed:
    embed = discord.Embed(title=result.name, color=discord.Color(0xE4A63A), url=result.source_url or None)

    def format_items(items) -> str:
        lines = []
        for item in items:
            quantity = f"{item.quantity:g}" if isinstance(item.quantity, (int, float)) else str(item.quantity)
            if item.max_quantity is not None and item.max_quantity > item.quantity:
                quantity += f"–{item.max_quantity:g}"
            note = f" ({item.note})" if item.note else ""
            unit = " SCU" if item.unit == "SCU" else "×"
            lines.append(f"• {quantity}{unit} {item.name}{note}")
        return "\n".join(lines)[:1024]

    embed.add_field(name="Reward", value=format_items(result.rewards) or "Reward details unavailable", inline=False)
    embed.add_field(name="Turn In", value=format_items(result.requirements) or "No turn-in items listed", inline=False)
    if any(item.name == "Metamaterial Test #146" for item in result.requirements):
        embed.add_field(
            name="How to Get Metamaterial Test #146",
            value=(
                "Search Blueprints for **Metamaterial Test #146** to see the current "
                "unlock mission and crafting materials."
            ),
            inline=False,
        )
    embed.add_field(
        name="Wikelo Reputation Required",
        value=f"{result.reputation_required_name} ({result.reputation_required:g} rep)",
        inline=True,
    )
    embed.add_field(
        name="Wikelo Reputation Awarded",
        value=f"+{result.reputation_reward:g} rep" if result.reputation_reward is not None else "No Wikelo reputation awarded",
        inline=True,
    )
    embed.add_field(name="Availability", value="Released" if result.released else "Unreleased / verify in game", inline=True)
    embed.set_footer(text=" · ".join(filter(None, ["Wikelo Emporium", result.version])))
    return embed


def _format_approved_loot_sightings(sightings: list[dict]) -> str:
    if not sightings:
        return (
            "No community sighting has been approved for this item yet. "
            "Use `/loot found` to submit one."
        )
    lines = []
    for sighting in sightings[:5]:
        details = [sighting.get("celestial_body"), sighting.get("location_type"), sighting.get("game_version")]
        if sighting.get("confidence"):
            reports = int(sighting.get("report_count") or 0)
            details.append(
                f"{sighting['confidence']} confidence"
                + (f" ({reports} report{'s' if reports != 1 else ''})" if reports else "")
            )
        suffix = " · ".join(str(value) for value in details if value)
        timestamp = sighting.get("latest_confirmed_at") or sighting.get("reviewed_at")
        confirmed = f" · approved <t:{timestamp}:R>" if isinstance(timestamp, int) else ""
        lines.append(f"• **{sighting['location']}**{f' — {suffix}' if suffix else ''}{confirmed}")
    return "\n".join(lines)[:1024]


def build_loot_sighting_review_embed(report: dict) -> discord.Embed:
    status = str(report.get("status") or "pending")
    colors = {
        "pending": discord.Color.orange(),
        "approved": discord.Color.green(),
        "rejected": discord.Color.red(),
    }
    embed = discord.Embed(
        title=f"Loot Sighting #{report.get('id')} — {status.title()}",
        description=f"**{report.get('item_name', 'Unknown item')}**",
        color=colors.get(status, discord.Color.blurple()),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Location", value=str(report.get("location") or "Unknown")[:1024], inline=False)
    embed.add_field(name="Planet / Moon", value=report.get("celestial_body") or "Not supplied", inline=True)
    embed.add_field(name="Location Type", value=report.get("location_type") or "Not supplied", inline=True)
    embed.add_field(name="Game Version", value=report.get("game_version") or "Not supplied", inline=True)
    embed.add_field(
        name="Reported By",
        value=f"<@{report.get('reporter_id')}> · {report.get('reporter_name')}",
        inline=False,
    )
    if report.get("notes"):
        embed.add_field(name="Verification Notes", value=str(report["notes"])[:1024], inline=False)
    if report.get("screenshot_url"):
        embed.add_field(name="Evidence", value=f"[Open original screenshot]({report['screenshot_url']})", inline=False)
        embed.set_image(url=str(report["screenshot_url"]))
    if status != "pending":
        embed.add_field(
            name="Reviewed By",
            value=f"<@{report.get('reviewer_id')}> · {report.get('reviewer_name')}",
            inline=False,
        )
    embed.set_footer(
        text="Only Bot Managers can approve or reject. Approval publishes the location in item searches."
    )
    return embed


def _is_bot_manager(user: discord.User | discord.Member) -> bool:
    return isinstance(user, discord.Member) and any(
        role.name.casefold() == BOT_MANAGER_ROLE_NAME.casefold() for role in user.roles
    )


def _is_image_attachment(attachment: discord.Attachment) -> bool:
    if attachment.content_type and attachment.content_type.casefold().startswith("image/"):
        return True
    return Path(attachment.filename).suffix.casefold() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}


def build_loot_command_example_embed() -> discord.Embed:
    embed = discord.Embed(
        title="Example /loot search Response",
        description=(
            "**Example command:** `/loot search name:ADP-mk4 Arms Justified`\n"
            "Searches the current local lootable-item catalog, then adds cached UEX pricing."
        ),
        color=discord.Color.gold(),
    )
    embed.add_field(
        name="ADP-mk4 Arms Justified",
        value=(
            "Lootable: Yes — game catalog flag\n"
            "Type: Arms · Category: Heavy · Clark Defense Systems\n"
            "Rarity and current game version are shown when available."
        ),
        inline=False,
    )
    embed.add_field(
        name="UEX Pricing",
        value=(
            "Player marketplace average and terminal sell average appear when available.\n"
            "Every result includes a **Live prices on UEX** link."
        ),
        inline=False,
    )
    embed.add_field(
        name="Location Confidence",
        value=(
            "Approved community sightings show their location, patch, type, and approval age. "
            "Use `/loot report` to submit a sighting with an optional screenshot."
        ),
        inline=False,
    )
    embed.add_field(
        name="Community Review",
        value=(
            "Reports go to the private audit-log review queue. Only members with the Bot Manager role "
            "can approve or reject them."
        ),
        inline=False,
    )
    embed.add_field(
        name="Privacy",
        value="Command results are visible only to the person who requested them.",
        inline=False,
    )
    embed.add_field(
        name="Try a few searches",
        value=(
            "`/loot search name:ADP-mk4 Arms Justified`\n"
            "`/loot search name:ADP-mk4 Core Justified`\n"
            "`/loot search name:ADP-mk4 Helmet Justified`"
        ),
        inline=False,
    )
    embed.set_footer(text="Example data only • The deployment refreshes this post without creating duplicates")
    return embed


def build_inventory_search_embed(
    results: list[dict],
    item: str | None = None,
    station: str | None = None,
    category: str | None = None,
    item_type: str | None = None,
    size: str | None = None,
) -> discord.Embed:
    filters = [
        _line("Item", item),
        _line("Station", station),
        _line("Category", category),
        _line("Type", item_type),
        _line("Size", size),
    ]
    filter_text = "\n".join(line for line in filters if line)
    lines: list[str] = []
    shown = 0
    for row in results:
        name = discord.utils.escape_markdown(str(row.get("name") or "Unknown item"))
        location = discord.utils.escape_markdown(str(row.get("location") or "Unknown location"))
        details = [row.get("category"), row.get("item_type")]
        if row.get("item_size"):
            details.append(f"Size {row['item_size']}")
        detail_text = " / ".join(discord.utils.escape_markdown(str(value)) for value in details if value)
        line = f"**{name}** × {_format_number(row.get('quantity'))}"
        if not station:
            line = f"{line} — {location}"
        if detail_text:
            line = f"{line}\n{detail_text}"
        candidate = "\n".join([*lines, line])
        if len(candidate) > 3600:
            break
        lines.append(line)
        shown += 1

    description_parts = [filter_text, "\n".join(lines)]
    embed = discord.Embed(
        title="Your Website Inventory",
        description="\n\n".join(part for part in description_parts if part),
        color=discord.Color.blurple(),
    )
    footer = f"Showing {shown} of {len(results)} matching item{'s' if len(results) != 1 else ''}. Results are private to you."
    embed.set_footer(text=footer)
    return embed


def _item_locator_result_label(result: ItemLocatorResult) -> str:
    details = [
        value
        for value in [result.section, result.category, _item_size_label(result.size)]
        if value
    ]
    return " | ".join(details) if details else "Item"


def _item_size_label(size: str | None) -> str | None:
    if not size:
        return None
    return f"Size {size}" if str(size).isdigit() else str(size)


def _format_item_purchase_locations(purchases: list[ItemPurchaseLocation]) -> str:
    if not purchases:
        return "No current in-game purchase locations found."

    lines = []
    for purchase in purchases[:25]:
        place = " / ".join(part for part in [purchase.system, purchase.planet, purchase.location] if part)
        if not place:
            place = "Unknown location"
        lines.append(
            f"{_format_currency(purchase.price, 'aUEC')} at {purchase.terminal_name} - {place}"
        )
    if len(purchases) > 25:
        lines.append(f"{len(purchases) - 25} more location(s) available in UEX.")
    return _limit_lines(lines, 1000)


@lru_cache(maxsize=1)
def _blueprint_stat_catalog() -> dict:
    path = Path(__file__).resolve().parents[1] / "data" / "blueprint_quality_effects.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logging.warning("Blueprint material stat catalog could not be loaded")
        return {}


def _blueprint_stat_ingredients(blueprint: BlueprintResult) -> list[BlueprintIngredient]:
    if not blueprint.blueprint_id:
        return blueprint.ingredients
    catalog = _blueprint_stat_catalog()
    if catalog.get("catalog_version") != blueprint.version:
        return blueprint.ingredients
    rows = catalog["recipes"].get(blueprint.blueprint_id.casefold())
    if rows is None or len(rows) != len(blueprint.ingredients):
        return blueprint.ingredients

    ingredients = []
    for ingredient, row in zip(blueprint.ingredients, rows):
        if (
            row is None or ingredient.quality_effects
            or ingredient.name != row["name"] or ingredient.quantity != row["quantity"]
        ):
            ingredients.append(ingredient)
            continue
        effects = catalog["profiles"][row["profile"]]
        ingredients.append(replace(
            ingredient,
            slot=ingredient.slot or row["slot"],
            min_quality=ingredient.min_quality if ingredient.min_quality is not None else row["min_quality"],
            quality_effects=[BlueprintQualityEffect(**effect) for effect in effects],
        ))
    return ingredients


def _format_blueprint_ingredients(ingredients: list[BlueprintIngredient]) -> str:
    if not ingredients:
        return "No material data found."

    lines = []
    for ingredient in ingredients:
        quantity = _format_number(ingredient.quantity) if ingredient.quantity is not None else "Unknown"
        unit = ingredient.unit or "SCU"
        slot = f" ({ingredient.slot})" if ingredient.slot else ""
        lines.append(f"**{ingredient.name}**: {quantity} {unit}{slot}")
        ranges_by_stat: dict[str, list[str]] = {}
        for effect in ingredient.quality_effects or []:
            ranges = ranges_by_stat.setdefault(effect.stat, [])
            if effect.effect_type == "additive":
                delta = f"{effect.modifier_at_min:+g}"
                if effect.modifier_at_min != effect.modifier_at_max:
                    delta += f" to {effect.modifier_at_max:+g}"
                ranges.append(f"Q{effect.quality_min:g}–{effect.quality_max:g} {delta}")
            elif effect.effect_type != "unquantified":
                low = (effect.modifier_at_min - 1) * 100
                high = (effect.modifier_at_max - 1) * 100
                ranges.append(f"Q{effect.quality_min:g} {low:+g}% → Q{effect.quality_max:g} {high:+g}%")
        for stat, ranges in ranges_by_stat.items():
            detail = f" · {' / '.join(ranges)}" if ranges else " · Numerical range unavailable"
            lines.append(f"  ↳ **{stat}**{detail}")
    return _limit_lines(lines, 1000)


def _parse_blueprint_qualities(value: str | None) -> dict[str, float]:
    if not value or not value.strip():
        return {}
    raw = value.strip()
    try:
        shared = float(raw)
    except ValueError:
        shared = None
    if shared is not None:
        if not 0 <= shared <= 1000:
            raise ValueError("Blueprint quality must be between 0 and 1000.")
        return {"*": shared}

    qualities = {}
    for entry in raw.replace(";", ",").split(","):
        if not entry.strip():
            continue
        if "=" not in entry:
            raise ValueError("Use `Material=quality`, for example `Titanium=750, Gold=800`.")
        material, number = (part.strip() for part in entry.split("=", 1))
        try:
            quality = float(number)
        except ValueError as error:
            raise ValueError(f"Quality for `{material}` must be a number from 0 to 1000.") from error
        if not material or not 0 <= quality <= 1000:
            raise ValueError("Every material quality must be between 0 and 1000.")
        qualities[_normalize_choice(material)] = quality
    return qualities


def _format_blueprint_quality_calculation(
    ingredients: list[BlueprintIngredient], quality_values: dict[str, float]
) -> str:
    lines = []
    for ingredient in ingredients:
        quality = quality_values.get(_normalize_choice(ingredient.name), quality_values.get("*"))
        if quality is None:
            continue
        amount = _format_number(ingredient.quantity) if ingredient.quantity is not None else "Unknown"
        lines.append(f"**{ingredient.name} - {amount} {ingredient.unit or 'SCU'} - Q{quality:g}**")
        effects_by_stat: dict[str, list[BlueprintQualityEffect]] = {}
        for effect in ingredient.quality_effects or []:
            if effect.effect_type != "unquantified":
                effects_by_stat.setdefault(effect.stat, []).append(effect)
        for effects in effects_by_stat.values():
            effect = min(effects, key=lambda item: max(item.quality_min - quality, quality - item.quality_max, 0))
            span = effect.quality_max - effect.quality_min
            progress = 1 if span == 0 else max(0, min(1, (quality - effect.quality_min) / span))
            modifier = effect.modifier_at_min + progress * (effect.modifier_at_max - effect.modifier_at_min)
            if effect.effect_type == "additive":
                lines.append(f"{effect.stat}: {modifier:+g}")
            else:
                lines.append(f"{effect.stat}: x{modifier:.3f} ({(modifier - 1) * 100:+.1f}%)")
    return _limit_lines(lines, 1000) if lines else "No entered material names matched this blueprint."


def _blueprint_mission_lines(missions: list[BlueprintMission]) -> list[str]:
    groups = []
    group_indexes = {}
    for mission in missions:
        rep = mission.min_standing_name or "Unknown"
        if mission.min_standing_reputation is not None:
            rep = f"{rep} ({_format_number(mission.min_standing_reputation)} rep)"
        drop = _format_drop_chance(mission.drop_chance) or "Unknown"
        key = (
            mission.contractor or "Unknown",
            drop,
        )
        if key not in group_indexes:
            group_indexes[key] = len(groups)
            groups.append(
                {
                    "contractor": mission.contractor or "Unknown",
                    "rep": rep,
                    "rep_value": _mission_rep_value(mission),
                    "drop": drop,
                    "missions": [],
                    "seen_missions": set(),
                }
            )
        group = groups[group_indexes[key]]
        if _mission_rep_value(mission) < group["rep_value"]:
            group["rep"] = rep
            group["rep_value"] = _mission_rep_value(mission)

        mission_name = mission.name or "Unknown mission"
        if mission_name in group["seen_missions"]:
            continue
        group["seen_missions"].add(mission_name)
        group["missions"].append(mission_name)

    lines = []
    for group in groups:
        lines.append(
            " | ".join(
                [
                    f"- Contractor: {group['contractor']}",
                    f"Minimum Rep: {group['rep']}",
                    f"Drop Rate: {group['drop']}",
                ]
            )
        )
        for mission_name in group["missions"]:
            lines.append(f"  - {mission_name}")
    return lines


def _format_blueprint_missions(missions: list[BlueprintMission], page: int = 1) -> str:
    if not missions:
        return "No mission drop data found."

    lines = _blueprint_mission_lines(missions)
    start = max(0, page - 1) * BLUEPRINT_MISSION_LINES_PER_PAGE
    page_lines = lines[start : start + BLUEPRINT_MISSION_LINES_PER_PAGE]
    if not page_lines:
        return "No mission drop data found for this page."
    return _limit_lines(page_lines, 1000)


def _blueprint_mission_page_count(missions: list[BlueprintMission]) -> int:
    line_count = len(_blueprint_mission_lines(missions))
    return max(1, (line_count + BLUEPRINT_MISSION_LINES_PER_PAGE - 1) // BLUEPRINT_MISSION_LINES_PER_PAGE)


def _mission_rep_value(mission: BlueprintMission) -> float:
    if mission.min_standing_reputation is None:
        return float("inf")
    return float(mission.min_standing_reputation)


def _format_drop_chance(value: int | float | None) -> str | None:
    if value is None:
        return None
    percent = float(value) * 100 if float(value) <= 1 else float(value)
    return f"{_format_number(percent)}%"


def build_trade_route_embed(
    result: TradeRouteResult,
    starting_point: str,
    max_stops: int,
    stay_system: str | None = None,
) -> discord.Embed:
    loop_line = (
        "Loop: each sell stop is the next buy stop, and the final sell stop returns to the start."
        if not result.requires_empty_return_to_start
        else "Loop: trade legs are chained, then return empty to the starting point because UEX does not list it as a buyer."
    )
    description = [
        _line("Ship", result.ship),
        _line("Starting Point", starting_point),
        _line("Cargo", f"{_format_number(result.cargo_capacity_scu)} SCU"),
        _line("Starting Cash", _format_currency(result.investment, "aUEC")),
        _line("Max Stops", str(max_stops)),
        _line("Estimated Loop Profit", _format_currency(_trade_route_total_profit(result), "aUEC")),
        _line("Estimated Ending Cash", _format_currency(_trade_route_ending_cash(result), "aUEC")),
        _line("Stay In System", stay_system),
        loop_line,
    ]
    embed = discord.Embed(
        title="Circular Route",
        description="\n".join(line for line in description if line),
        color=discord.Color.teal(),
    )
    _add_companion_lookup(
        embed, "trade", starting_point=starting_point, ship=result.ship, investment=result.investment,
        max_stops=max_stops, stay_system=stay_system,
    )

    for index, leg in enumerate(result.legs, start=1):
        embed.add_field(
            name=f"Leg {index}: {leg.commodity_name} - {_format_currency(leg.profit, 'aUEC')} profit",
            value=_format_trade_route_leg(leg),
            inline=False,
        )

    if result.requires_empty_return_to_start and result.legs:
        final_location = _format_route_location(
            result.legs[-1].sell_system,
            result.legs[-1].sell_planet,
            result.legs[-1].sell_location,
            result.legs[-1].sell_terminal,
        )
        embed.add_field(
            name="Return",
            value=f"Fly empty from {final_location} back to {starting_point}.",
            inline=False,
        )

    embed.set_footer(text=f"Source: {result.source_name} average prices, stock, and demand")
    return embed


def _trade_route_total_profit(result: TradeRouteResult) -> float:
    return sum(float(leg.profit) for leg in result.legs)


def _trade_route_ending_cash(result: TradeRouteResult) -> float:
    return float(result.investment) + _trade_route_total_profit(result)


def _format_trade_route_leg(leg: TradeRouteLeg) -> str:
    buy_location = _format_route_location(leg.buy_system, leg.buy_planet, leg.buy_location, leg.buy_terminal)
    sell_location = _format_route_location(leg.sell_system, leg.sell_planet, leg.sell_location, leg.sell_terminal)
    return (
        f"Buy: {_format_currency(leg.buy_price, 'aUEC')}/SCU at {buy_location}\n"
        f"Sell: {_format_currency(leg.sell_price, 'aUEC')}/SCU at {sell_location}\n"
        f"Quantity: {_format_number(leg.quantity_scu)} SCU | "
        f"Cost: {_format_currency(leg.investment_used, 'aUEC')}"
    )


def _format_route_location(
    system: str | None,
    planet: str | None,
    location: str | None,
    terminal: str,
) -> str:
    parts = [part for part in [system, planet, location or terminal] if part]
    return " / ".join(parts) or terminal


def build_commands_reference_embeds(settings: Settings | None = None) -> list[discord.Embed]:
    reference_path = Path("docs/commands.md")
    markdown = reference_path.read_text(encoding="utf-8").strip()
    if markdown.startswith("# Discord Bot Commands"):
        markdown = markdown.removeprefix("# Discord Bot Commands").strip()

    embeds = []
    if settings and settings.command_channel_ids:
        embeds.append(build_command_channel_directory_embed(settings))

    sections = _command_reference_sections(markdown)
    for command_name, body in sections:
        chunks = _chunk_text(body, 3500)
        for index, chunk in enumerate(chunks):
            title = f"Discord Bot Commands - {command_name}"
            if len(chunks) > 1:
                title = f"{title} ({index + 1}/{len(chunks)})"
            embed = discord.Embed(
                title=title,
                description=chunk,
                color=discord.Color.blurple(),
            )
            embed.set_footer(text="Auto-updated from docs/commands.md when the bot starts")
            embeds.append(embed)

    return embeds


def _message_embed_matches(
    message: discord.Message,
    embed: discord.Embed,
    *,
    attachment: discord.Attachment | None = None,
) -> bool:
    if len(message.embeds) != 1:
        return False
    current = message.embeds[0].to_dict()
    expected = embed.to_dict()
    if not expected.get("flags") and current.get("flags") == 0:
        current.pop("flags")
        expected.pop("flags", None)
    if attachment is not None:
        # Discord resolves attachment URLs and adds image dimensions on read.
        current_image = current.get("image", {}).get("url", "")
        if current_image and urlsplit(current_image).path == urlsplit(attachment.url).path:
            current["image"] = expected["image"]
    return current == expected


def build_command_channel_directory_embed(settings: Settings) -> discord.Embed:
    channel_commands: dict[int, list[str]] = {}
    for command_name, channel_id in settings.command_channel_ids.items():
        channel_commands.setdefault(channel_id, []).append(f"/{command_name}")
    blueprint_channel = settings.command_channel_ids.get("blueprint")
    if blueprint_channel and "mission" not in settings.command_channel_ids:
        blueprint_commands = channel_commands.setdefault(blueprint_channel, [])
        if "/mission" not in blueprint_commands:
            blueprint_commands.append("/mission")
        if "/myblueprints" not in blueprint_commands:
            blueprint_commands.append("/myblueprints")
    inventory_commands = channel_commands.setdefault(INVENTORY_CHANNEL_ID, [])
    if "/inventory search" not in inventory_commands:
        inventory_commands.append("/inventory search")
    loot_commands = channel_commands.setdefault(LOOT_CHANNEL_ID, [])
    if "/loot search" not in loot_commands:
        loot_commands.append("/loot search")

    lines = []
    for channel_id, command_names in sorted(channel_commands.items(), key=lambda item: min(item[1])):
        commands = ", ".join(sorted(command_names))
        lines.append(f"<#{channel_id}>: {commands}")

    embed = discord.Embed(
        title="Discord Bot Commands - Channel Directory",
        description="\n".join(lines) if lines else "No command channel restrictions configured.",
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="Channel names are rendered by Discord from the configured channel IDs")
    return embed


def build_visitor_channel_directory_embed(visitor_channels: dict[str, int]) -> discord.Embed:
    grouped: dict[str, list[str]] = {}
    for command_name, channel_name in VISITOR_COMMAND_CHANNELS.items():
        if channel_name in visitor_channels:
            grouped.setdefault(channel_name, []).append(f"/{command_name}")
    lines = [
        f"<#{visitor_channels[channel_name]}>: {', '.join(sorted(commands))}"
        for channel_name, commands in grouped.items()
    ]
    embed = discord.Embed(
        title="Discord Bot Commands - Channel Directory",
        description="\n".join(lines) if lines else "No command channels are available.",
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="Each command is limited to its listed channel")
    return embed


def _command_reference_sections(markdown: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    for line in markdown.splitlines():
        if line.startswith("## "):
            if current_title is not None:
                sections.append((current_title, "\n".join(current_lines).strip()))
            current_title = line.removeprefix("## ").strip()
            current_lines = []
            continue

        if current_title is not None:
            current_lines.append(line)

    if current_title is not None:
        sections.append((current_title, "\n".join(current_lines).strip()))

    return sections


def _chunk_text(text: str, max_length: int) -> list[str]:
    paragraphs = text.split("\n\n")
    chunks: list[str] = []
    current = ""

    for paragraph in paragraphs:
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= max_length:
            current = candidate
            continue

        if current:
            chunks.append(current)
        current = paragraph

    if current:
        chunks.append(current)

    return chunks


def _format_markets(markets: list[CommodityMarket]) -> str:
    if not markets:
        return "No current locations found."

    lines = []
    for index, market in enumerate(markets, start=1):
        system = market.system or "Unknown"
        planet = market.planet or "Unknown"
        location = market.location or market.terminal_name
        demand = f"{_format_number(market.demand)} SCU" if market.demand is not None else "Unknown"
        line = (
            f"{index}. {_format_currency(market.price, 'aUEC')}/SCU avg | "
            f"System: {system} | Planet: {planet} | Location: {location} | Demand: {demand}"
        )
        if market.updated_at:
            line += f" | Updated: <t:{market.updated_at}:R>"
        candidate = "\n".join([*lines, line])
        if len(candidate) > 1000:
            lines.append("More locations available in UEX.")
            break
        lines.append(line)
    return "\n".join(lines)


def _format_location_group(locations: list[str]) -> str:
    if not locations:
        return "No matching locations found."

    lines = []
    for location in locations:
        candidate = "\n".join([*lines, location])
        if len(candidate) > 1000:
            lines.append("More locations available in UEX.")
            break
        lines.append(location)
    return "\n".join(lines)


def _has_mining_multi_separator(value: str) -> bool:
    return bool(re.search(r"\s*(,|;|\+|&|\band\b)\s*", value, flags=re.IGNORECASE))


def _mining_multi_search_terms(value: str) -> list[str]:
    if not _has_mining_multi_separator(value):
        return [value.strip()] if value.strip() else []
    return [
        term.strip()
        for term in re.split(r"\s*(?:,|;|\+|&|\band\b)\s*", value, flags=re.IGNORECASE)
        if term.strip()
    ]


def _mining_space_search_terms(value: str) -> list[str]:
    return [term.strip() for term in value.split() if term.strip()]


def _mining_autocomplete_prefix(value: str) -> tuple[str, str]:
    match = re.search(r"^(?P<prefix>.*(?:,|;|\+|&|\band\b)\s*)(?P<partial>[^,;+&]*)$", value, flags=re.IGNORECASE)
    if match is None:
        return "", value
    return match.group("prefix"), match.group("partial")


def _mining_term_signatures(result: MiningLocationResult, term: str) -> list[int]:
    signatures = result.rock_signatures or []
    signature = _mining_signature_number(term)
    if signature is None:
        return signatures
    return [
        base_signature
        for base_signature in signatures
        if _mining_signature_matches_cluster(signature, base_signature)
    ]


def _mining_signature_number(value: object) -> int | None:
    text = str(value or "").replace(",", "").strip()
    return int(text) if text.isdigit() else None


def _mining_signature_matches_cluster(signature: int, base_signature: int) -> bool:
    return signature == base_signature or (signature % base_signature == 0 and 1 <= signature // base_signature <= 6)


def _shared_mining_signatures(signature_groups: list[list[int]]) -> list[int]:
    if not signature_groups or any(not signatures for signatures in signature_groups):
        return []
    shared = set(signature_groups[0])
    for signatures in signature_groups[1:]:
        shared.intersection_update(signatures)
    return sorted(shared)


def _unique_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        key = _normalize_text(value)
        if key in seen:
            continue
        seen.add(key)
        unique.append(value)
    return unique


async def _community_mining_entries(cache: SQLiteCache) -> dict:
    entries = await cache.get(MINING_COMMUNITY_LOCATIONS_CACHE_KEY)
    return entries if isinstance(entries, dict) else {}


def _mining_location_type_labels() -> dict[str, str]:
    return {
        "lagrange_points": "Lagrange Points",
        "planets": "Planets",
        "moons": "Moons",
        "points_of_interest": "Points of Interest",
    }


def _append_unique(values: list[str], value: str) -> None:
    if all(_normalize_text(existing) != _normalize_text(value) for existing in values):
        values.append(value)


def _mining_location_lines(result: MiningLocationResult) -> list[str]:
    groups = result.location_groups or []
    if not groups and result.systems:
        groups = [
            MiningSystemLocations(
                system="All Systems",
                lagrange_points=result.lagrange_points,
                planets=result.planets,
                moons=result.moons,
                points_of_interest=result.points_of_interest,
            )
        ]

    lines: list[str] = []
    for group in groups:
        detail_lines = [
            _mining_location_detail_line("Planets", group.planets),
            _mining_location_detail_line("Moons", group.moons),
            _mining_location_detail_line("Lagrange Points", group.lagrange_points, MINING_LOCATION_PREVIEW_COUNT),
        ]
        detail_lines = [line for line in detail_lines if line]
        if not detail_lines:
            sites = _mining_location_detail_line("Points of Interest", group.points_of_interest, MINING_LOCATION_PREVIEW_COUNT)
            if not sites:
                continue
            detail_lines.append(sites)
        if lines:
            lines.append("")
        lines.append(f"**{group.system}**")
        lines.extend(detail_lines)

    return lines or ["No matching locations found."]


def _mining_system_group_has_locations(group: MiningSystemLocations) -> bool:
    return any([group.lagrange_points, group.planets, group.moons, group.points_of_interest])


def _mining_result_for_system(result: MiningLocationResult, system: str) -> MiningLocationResult:
    normalized_system = _normalize_text(system)
    group = next(
        (
            group
            for group in result.location_groups or []
            if _normalize_text(group.system) == normalized_system
        ),
        None,
    )
    if group is None:
        return result

    return MiningLocationResult(
        material_name=result.material_name,
        code=result.code,
        kind=result.kind,
        refined_sell_price=result.refined_sell_price,
        raw_sell_price=result.raw_sell_price,
        is_harvestable=result.is_harvestable,
        is_volatile_qt=result.is_volatile_qt,
        is_volatile_time=result.is_volatile_time,
        is_explosive=result.is_explosive,
        systems=[group.system],
        lagrange_points=group.lagrange_points,
        planets=group.planets,
        moons=group.moons,
        points_of_interest=group.points_of_interest,
        source_url=result.source_url,
        source_name=result.source_name,
        location_basis=result.location_basis,
        rock_signatures=result.rock_signatures,
        location_groups=[group],
    )


def _mining_location_detail_line(label: str, locations: list[str], limit: int | None = None) -> str | None:
    if not locations:
        return None
    visible = locations[:limit]
    remaining = len(locations) - len(visible)
    suffix = f" (+{remaining} more on the website)" if remaining else ""
    return f"{label}: {', '.join(visible)}{suffix}"


def _normalize_text(value: object) -> str:
    return " ".join(str(value or "").lower().replace("-", " ").split())


def _mining_location_pages(result: MiningLocationResult) -> list[list[str]]:
    pages: list[list[str]] = []
    page: list[str] = []
    page_length = 0
    for line in _mining_location_lines(result):
        chunks = wrap(line, MINING_LOCATION_PAGE_CHARACTERS, break_on_hyphens=False) or [""]
        for chunk in chunks:
            if (
                len(page) >= MINING_LOCATION_LINES_PER_PAGE
                or page_length + bool(page) + len(chunk) > MINING_LOCATION_PAGE_CHARACTERS
            ):
                pages.append(page)
                page = []
                page_length = 0
            page_length += bool(page) + len(chunk)
            page.append(chunk)
    if page:
        pages.append(page)
    return pages


def _mining_location_page_count(result: MiningLocationResult) -> int:
    return len(_mining_location_pages(result))


def _format_mining_location_page(result: MiningLocationResult, page: int = 1) -> str:
    pages = _mining_location_pages(result)
    page = max(1, min(page, len(pages)))
    return "\n".join(pages[page - 1]).strip()


def _format_mining_flags(result: MiningLocationResult) -> str | None:
    flags = []
    if result.is_harvestable:
        flags.append("Harvestable")
    if result.is_volatile_qt:
        flags.append("QT sensitive")
    if result.is_volatile_time:
        flags.append("Time sensitive")
    if result.is_explosive:
        flags.append("Explosive")
    return ", ".join(flags) if flags else None


def _format_rock_signatures(signatures: list[int] | None) -> str:
    if not signatures:
        return "No rock signature data found."

    lines = []
    for signature in signatures[:8]:
        clusters = [f"{count}x {_format_number(signature * count)}" for count in range(1, 7)]
        lines.append(f"{_format_number(signature)}: {' | '.join(clusters)}")
    if len(signatures) > 8:
        lines.append("Additional signatures are available from the Star Citizen Wiki.")
    return _limit_lines(lines, 1000)


def _format_mining_signature_block(signatures: list[int] | None) -> str:
    return f"Rock Signatures:\n{_format_rock_signatures(signatures)}"


def _format_commodity_estimate(result: CommodityResult, quantity_scu: float) -> str:
    lines = []
    if result.buy_from:
        purchase = result.buy_from[0]
        lines.append(
            f"Estimated buy cost: {_format_currency(purchase.price * quantity_scu, 'aUEC')} "
            f"at {purchase.location or purchase.terminal_name}"
        )
    else:
        lines.append("Estimated buy cost: No purchase location found.")

    if result.sell_to:
        sale = result.sell_to[0]
        lines.append(
            f"Estimated sell payout: {_format_currency(sale.price * quantity_scu, 'aUEC')} "
            f"at {sale.location or sale.terminal_name}"
        )
    else:
        lines.append("Estimated sell payout: No sell location found.")

    return "\n".join(lines)


def _format_pledge(result: ShipResult) -> str:
    pledge = result.pledge
    if pledge is None:
        return "No pledge store data found."

    lines = []
    if pledge.is_on_sale is True:
        lines.append("Availability: Available")
    elif pledge.is_on_sale is False:
        lines.append("Availability: Not currently listed as on sale")
    else:
        lines.append("Availability: Unknown")

    if pledge.price is not None:
        lines.append(f"Pledge price: {_format_currency(pledge.price, pledge.currency)}")
    if pledge.warbond_price is not None:
        lines.append(f"Warbond: {_format_currency(pledge.warbond_price, pledge.currency)}")
    if pledge.package_price is not None:
        lines.append(f"Package: {_format_currency(pledge.package_price, pledge.currency)}")
    if pledge.pledge_url:
        lines.append(f"[Open pledge page]({pledge.pledge_url})")
    else:
        lines.append("[Open RSI pledge store](https://robertsspaceindustries.com/en/pledge)")

    return "\n".join(lines)


def _format_purchases(result: ShipResult) -> str:
    if not result.purchases:
        return ("No in-game purchase locations found." if result.purchase_data_available
                else "In-game purchase data temporarily unavailable.")

    lines = []
    for purchase in result.purchases:
        terminal = purchase.terminal_name
        if purchase.uex_link:
            terminal = f"[{terminal}]({purchase.uex_link})"
        location = f" - {purchase.location}" if purchase.location else ""
        lines.append(f"{_format_currency(purchase.price, 'aUEC')} at {terminal}{location}")
    return "\n".join(lines)


def _line(label: str, value: str | None) -> str | None:
    return f"{label}: {value}" if value else None


def _format_currency(value: int | float, currency: str) -> str:
    amount = _format_number(value)
    if currency == "aUEC":
        return f"{amount} aUEC"
    if currency == "USD":
        return f"${amount} USD"
    return f"{amount} {currency}"


def _format_number(value: int | float | None) -> str:
    if value is None:
        return "Unknown"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{int(value):,}"


def _format_seconds_duration(seconds: int | None) -> str | None:
    if seconds is None:
        return None
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    remaining_minutes = minutes % 60
    return f"{hours} hr {remaining_minutes} min" if remaining_minutes else f"{hours} hr"


def _limit_lines(lines: list[str], max_length: int) -> str:
    kept = []
    for line in lines:
        candidate = "\n".join([*kept, line])
        if len(candidate) > max_length:
            kept.append("More available.")
            break
        kept.append(line)
    return "\n".join(kept)


def _focused_option_name(interaction: discord.Interaction) -> str:
    def find_focused(options: list[dict]) -> str | None:
        for option in options:
            if option.get("focused"):
                return str(option.get("name") or "")
            nested = option.get("options")
            if isinstance(nested, list):
                focused = find_focused(nested)
                if focused:
                    return focused
        return None

    data = interaction.data if isinstance(interaction.data, dict) else {}
    options = data.get("options")
    if not isinstance(options, list):
        return ""
    return find_focused(options) or ""


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    install_secret_redaction()


def _discord_retry_delay(error: discord.HTTPException) -> float:
    try:
        return max(1.0, float(error.response.headers.get("Retry-After", "")))
    except ValueError:
        return 10 * 60


async def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    while True:
        cache = await SQLiteCache.create(settings.database_path)
        sources = await build_default_registry(settings, cache)
        async with GameAssistBot(settings, cache, sources) as bot:
            try:
                await bot.login(settings.discord_token)
            except discord.HTTPException as error:
                if error.status != 429:
                    raise
                retry_after = _discord_retry_delay(error)
                logging.warning(
                    "Discord rate limited bot startup. Retrying in %.1fs (CF-Ray: %s)",
                    retry_after, error.response.headers.get("CF-Ray", "unavailable"),
                )
            else:
                await bot.connect()
                return
        await asyncio.sleep(retry_after)


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())
