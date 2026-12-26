import json
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from src.postgres_compat import PostgresConnection
from src.sources.p4k_inventory import WEAPON_ATTACHMENT_SUBTYPES
from src.reputation import canonical_reputation_giver, canonical_reputation_level


AUDIT_ACTION_TYPES = {
    "admin", "audit", "authentication", "blueprints", "commands", "crashes", "inventory",
    "items", "mining", "other", "ships", "timers", "trade", "updates",
}

PUBLIC_DISCORD_SETUP_CHANNEL = "sc_companion_guild_setup"
SCANNER_DIAGNOSTIC_RETENTION_SECONDS = 6 * 60 * 60
WEBSITE_VISIT_RETENTION_DAYS = 90
WEBSITE_LANGUAGE_RETENTION_DAYS = 180

# Earlier scanner imports stored the catalog subtype for weapon attachments.
_WEAPON_ATTACHMENT_SUBTYPE_SQL = ", ".join(f"'{subtype}'" for subtype in WEAPON_ATTACHMENT_SUBTYPES)
_INVENTORY_ITEM_TYPE_SQL = f"""
    CASE WHEN LOWER(TRIM(category)) IN ('weapons', 'personal weapons')
        AND LOWER(TRIM(item_type)) IN ({_WEAPON_ATTACHMENT_SUBTYPE_SQL})
        THEN 'Attachments'
        WHEN LOWER(TRIM(category)) = 'armor'
        AND LOWER(TRIM(item_type)) IN ('torso', 'torso armor', 'core armor', 'char_armor_torso')
        THEN 'Core'
        ELSE item_type END
"""


def normalize_audit_action_type(value: object) -> str | None:
    normalized = str(value or "").strip().lower().replace("_", " ").replace("-", " ")
    aliases = {
        "blueprint": "blueprints", "command": "commands", "inventory search": "inventory",
        "item": "items", "item locator": "items", "ship": "ships", "timer": "timers",
        "cz timer": "timers", "exec": "timers", "commodity": "trade", "trade routing": "trade",
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if normalized in AUDIT_ACTION_TYPES else None


def audit_action_type(title: str, fields: dict[str, Any]) -> str:
    command = str(fields.get("Command") or fields.get("Action") or "").strip().lower().removeprefix("/")
    first_command = command.split()[0] if command else ""
    explicit = normalize_audit_action_type(first_command) or normalize_audit_action_type(command)
    if explicit:
        return explicit

    text = " ".join([title, command]).lower()
    keywords = (
        ("crashes", ("crash", "unhandled exception")),
        ("authentication", ("login", "logout", "oauth", "authentication")),
        ("inventory", ("inventory",)),
        ("blueprints", ("blueprint", "crafting")),
        ("mining", ("mining", "material location")),
        ("ships", ("ship", "hangar", "pledge")),
        ("trade", ("trade", "commodity")),
        ("items", ("item locator", "item search")),
        ("timers", ("timer", "executive", "exec ", "contested zone", "cz ")),
        ("audit", ("audit",)),
        ("updates", ("updates", "patch notes", "server status", "sneak peek", "leak")),
        ("admin", ("admin", "command blocked")),
        ("commands", ("command",)),
    )
    for action_type, terms in keywords:
        if any(term in text for term in terms):
            return action_type
    return "other"


class SQLiteCache:
    def __init__(self, connection: Any) -> None:
        self._connection = connection

    @classmethod
    async def create(cls, database_path: str) -> "SQLiteCache":
        if database_path.startswith(("postgres://", "postgresql://")):
            connection = PostgresConnection.connect(database_path)
        else:
            path = Path(database_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(path)
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS cache_entries (
                cache_key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at INTEGER NOT NULL,
                title TEXT NOT NULL,
                action_type TEXT NOT NULL DEFAULT 'other',
                fields_json TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS website_daily_visits (
                visit_day TEXT NOT NULL,
                visitor_hash TEXT NOT NULL,
                user_id INTEGER,
                page_views INTEGER NOT NULL DEFAULT 1,
                first_seen_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                PRIMARY KEY (visit_day, visitor_hash)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS website_active_visitors (
                visitor_hash TEXT PRIMARY KEY,
                user_id INTEGER,
                last_seen_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS website_language_samples (
                week_start TEXT NOT NULL,
                visitor_hash TEXT NOT NULL,
                language_code TEXT NOT NULL,
                sampled_at INTEGER NOT NULL,
                PRIMARY KEY (week_start, visitor_hash)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_blueprints (
                user_id INTEGER NOT NULL,
                blueprint_name TEXT NOT NULL,
                category TEXT,
                source_name TEXT,
                source_url TEXT,
                saved_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, blueprint_name)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_ships (
                user_id INTEGER NOT NULL,
                ship_name TEXT NOT NULL,
                ownership_type TEXT NOT NULL,
                manufacturer TEXT,
                role TEXT,
                source_name TEXT,
                source_url TEXT,
                image_url TEXT,
                notes TEXT,
                loaner_for TEXT,
                quantity INTEGER NOT NULL DEFAULT 1,
                saved_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, ship_name)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_inventory_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                category TEXT,
                location TEXT NOT NULL,
                quantity REAL NOT NULL DEFAULT 1,
                quality REAL,
                item_type TEXT,
                item_size TEXT,
                volume_scu REAL,
                notes TEXT,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_refinery_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                material TEXT,
                quantity REAL,
                refinery TEXT,
                method TEXT,
                location TEXT,
                crew TEXT,
                notes TEXT,
                completes_at INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'refining',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_refinery_orders_user_status ON user_refinery_orders(user_id, status, completes_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS item_catalog (
                item_uuid TEXT PRIMARY KEY,
                stable_id INTEGER NOT NULL,
                item_name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                category TEXT,
                item_type TEXT,
                company_name TEXT,
                item_size TEXT,
                source_url TEXT NOT NULL,
                source_name TEXT NOT NULL,
                game_version TEXT,
                source_updated_at TEXT,
                class_name TEXT,
                is_lootable INTEGER,
                verified_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS item_catalog_metadata (
                metadata_key TEXT PRIMARY KEY,
                metadata_value TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS loot_sighting_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_uuid TEXT NOT NULL,
                item_name TEXT NOT NULL,
                normalized_item_name TEXT NOT NULL,
                location TEXT NOT NULL,
                celestial_body TEXT,
                location_type TEXT,
                game_version TEXT,
                notes TEXT,
                screenshot_url TEXT,
                source_url TEXT,
                reporter_id INTEGER NOT NULL,
                reporter_name TEXT NOT NULL,
                guild_id INTEGER,
                channel_id INTEGER,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewer_id INTEGER,
                reviewer_name TEXT,
                review_message_id INTEGER,
                created_at INTEGER NOT NULL,
                reviewed_at INTEGER
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_item_catalog_normalized_name ON item_catalog(normalized_name)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_loot_sightings_item_status ON loot_sighting_reports(normalized_item_name, status, reviewed_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory_scan_diagnostics (
                diagnostic_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                capture_index INTEGER NOT NULL,
                capture_token TEXT,
                category TEXT,
                item_type TEXT,
                ocr_text TEXT,
                matched_items_json TEXT NOT NULL,
                attempted_titles_json TEXT NOT NULL,
                diagnostics_json TEXT NOT NULL,
                calibration_json TEXT,
                error_text TEXT,
                queue_ms INTEGER NOT NULL DEFAULT 0,
                ocr_ms INTEGER NOT NULL DEFAULT 0,
                match_ms INTEGER NOT NULL DEFAULT 0,
                server_ms INTEGER NOT NULL DEFAULT 0,
                client_elapsed_ms INTEGER,
                client_queue_depth INTEGER,
                image_content_type TEXT NOT NULL,
                image_data BYTEA NOT NULL,
                image_size INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_inventory_scan_diagnostics_session ON inventory_scan_diagnostics(user_id, session_id, capture_index)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_inventory_scan_diagnostics_expiry ON inventory_scan_diagnostics(expires_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS trade_store_listings (
                thread_id INTEGER PRIMARY KEY,
                message_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                guild_id INTEGER,
                store_name TEXT NOT NULL,
                description TEXT NOT NULL,
                sheet_url TEXT NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'google_sheet',
                location TEXT,
                availability TEXT,
                content_hash TEXT,
                last_synced_at INTEGER,
                last_error TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS discord_ticket_statuses (
                thread_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                updated_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_trade_stores_owner_active ON trade_store_listings(owner_id, active, updated_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_bot_settings (
                guild_id INTEGER PRIMARY KEY,
                guild_name TEXT NOT NULL,
                modules_json TEXT NOT NULL,
                configured_by INTEGER NOT NULL,
                configured_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_admin_access (
                guild_id INTEGER PRIMARY KEY,
                role_ids_json TEXT NOT NULL,
                created_role_id INTEGER,
                configured_by INTEGER NOT NULL,
                revision TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS user_managed_guilds (
                user_id INTEGER NOT NULL,
                guild_id INTEGER NOT NULL,
                guild_name TEXT NOT NULL,
                icon_url TEXT,
                permissions INTEGER NOT NULL,
                is_owner INTEGER NOT NULL DEFAULT 0,
                refreshed_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, guild_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS global_review_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                review_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                origin_guild_id INTEGER,
                origin_channel_id INTEGER,
                submitted_by INTEGER NOT NULL,
                submitted_by_name TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                reviewer_id INTEGER,
                reviewer_name TEXT,
                created_at INTEGER NOT NULL,
                reviewed_at INTEGER
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_global_reviews_status ON global_review_requests(status, created_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_installations (
                guild_id INTEGER PRIMARY KEY,
                guild_name TEXT NOT NULL,
                member_count INTEGER,
                active INTEGER NOT NULL DEFAULT 1,
                joined_at INTEGER NOT NULL,
                last_seen_at INTEGER NOT NULL,
                removed_at INTEGER
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS discord_command_usage_daily (
                usage_day TEXT NOT NULL,
                guild_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                command_count INTEGER NOT NULL DEFAULT 0,
                last_used_at INTEGER NOT NULL,
                PRIMARY KEY (usage_day, guild_id, category)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_discord_command_usage_day "
            "ON discord_command_usage_daily(usage_day, category)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS award_guild_settings (
                guild_id INTEGER PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                manager_role_id INTEGER,
                announcement_channel_id INTEGER,
                configured_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS award_definitions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                award_type TEXT NOT NULL,
                requirements_json TEXT NOT NULL DEFAULT '[]',
                auto_grant INTEGER NOT NULL DEFAULT 0,
                role_color INTEGER NOT NULL DEFAULT 14002510,
                active INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE (guild_id, name)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS award_completion_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                award_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                user_name TEXT NOT NULL,
                task_name TEXT NOT NULL,
                citation TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by INTEGER,
                reviewed_at INTEGER,
                created_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS award_grants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                award_id INTEGER NOT NULL,
                recipient_id INTEGER NOT NULL,
                recipient_name TEXT NOT NULL,
                citation TEXT NOT NULL,
                granted_by INTEGER NOT NULL,
                granted_at INTEGER NOT NULL,
                UNIQUE (guild_id, award_id, recipient_id)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_award_reports_review ON award_completion_reports(guild_id, status, created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_award_grants_recipient ON award_grants(guild_id, recipient_id, granted_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS discord_monthly_activity (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                activity_month TEXT NOT NULL,
                message_count INTEGER NOT NULL DEFAULT 0,
                voice_seconds INTEGER NOT NULL DEFAULT 0,
                active_days_json TEXT NOT NULL DEFAULT '[]',
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id, activity_month)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS discord_voice_sessions (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS reputation_progress (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                giver TEXT NOT NULL,
                level TEXT NOT NULL,
                approved_by INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id, giver)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_reputation_progress_user ON reputation_progress(guild_id, user_id, updated_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS guild_setup_leases (
                guild_id INTEGER PRIMARY KEY,
                holder TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS feedback_ticket_mirrors (
                ticket_key TEXT PRIMARY KEY,
                origin_guild_id INTEGER,
                origin_thread_id INTEGER,
                central_thread_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL
            )
            """
        )
        cls._ensure_column(connection, "trade_store_listings", "source_type", "TEXT NOT NULL DEFAULT 'google_sheet'")
        cls._ensure_column(connection, "trade_store_listings", "guild_id", "INTEGER")
        cls._ensure_column(connection, "user_ships", "image_url", "TEXT")
        cls._ensure_column(connection, "user_ships", "notes", "TEXT")
        cls._ensure_column(connection, "user_ships", "loaner_for", "TEXT")
        cls._ensure_column(connection, "user_ships", "quantity", "INTEGER NOT NULL DEFAULT 1")
        cls._ensure_column(connection, "user_inventory_items", "quality", "REAL")
        cls._ensure_column(connection, "user_inventory_items", "item_type", "TEXT")
        cls._ensure_column(connection, "user_inventory_items", "item_size", "TEXT")
        cls._ensure_column(connection, "user_inventory_items", "volume_scu", "REAL")
        cls._ensure_column(connection, "item_catalog", "class_name", "TEXT")
        cls._ensure_column(connection, "item_catalog", "is_lootable", "INTEGER")
        cls._ensure_column(connection, "loot_sighting_reports", "celestial_body", "TEXT")
        cls._ensure_column(connection, "loot_sighting_reports", "source_url", "TEXT")
        cls._ensure_column(connection, "audit_events", "action_type", "TEXT NOT NULL DEFAULT 'other'")
        cls._ensure_column(connection, "guild_bot_settings", "channel_setup_mode", "TEXT NOT NULL DEFAULT 'manual'")
        cls._ensure_column(connection, "award_guild_settings", "announcement_channel_id", "INTEGER")
        cls._ensure_column(connection, "award_definitions", "auto_grant", "INTEGER NOT NULL DEFAULT 0")
        cls._ensure_column(connection, "award_definitions", "role_color", "INTEGER NOT NULL DEFAULT 14002510")
        connection.execute("UPDATE award_definitions SET auto_grant = 0 WHERE auto_grant <> 0")
        cls._backfill_audit_action_types(connection)
        # Scanner diagnostics are transient. PostgreSQL TRUNCATE releases the
        # legacy image/TOAST allocation without needing the free space that a
        # row-by-row rewrite would require on an already-full database.
        if isinstance(connection, PostgresConnection):
            connection.execute("TRUNCATE TABLE inventory_scan_diagnostics")
        else:
            connection.execute(
                "UPDATE inventory_scan_diagnostics SET image_data = ?, image_size = 0 WHERE image_size > 0",
                (b"",),
            )
        connection.commit()
        return cls(connection)

    async def guild_bot_settings(self, guild_id: int) -> dict[str, Any] | None:
        row = self._connection.execute(
            "SELECT guild_id, guild_name, modules_json, configured_by, configured_at, updated_at, channel_setup_mode "
            "FROM guild_bot_settings WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "guild_id": int(row[0]),
            "guild_name": str(row[1]),
            "modules": json.loads(row[2]),
            "configured_by": int(row[3]),
            "configured_at": int(row[4]),
            "updated_at": int(row[5]),
            "channel_setup_mode": str(row[6] or "manual"),
        }

    async def award_settings(self, guild_id: int) -> dict[str, Any]:
        row = self._connection.execute(
            "SELECT enabled, manager_role_id, announcement_channel_id, configured_by, updated_at "
            "FROM award_guild_settings WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if row is None:
            return {"enabled": False, "manager_role_id": None, "announcement_channel_id": None,
                    "configured_by": None, "updated_at": None}
        return {"enabled": bool(row[0]), "manager_role_id": int(row[1]) if row[1] else None,
                "announcement_channel_id": int(row[2]) if row[2] else None,
                "configured_by": int(row[3]), "updated_at": int(row[4])}

    async def save_award_settings(self, guild_id: int, enabled: bool, manager_role_id: int | None,
                                  configured_by: int, announcement_channel_id: int | None = None) -> None:
        now = int(time.time())
        self._connection.execute(
            """INSERT INTO award_guild_settings
               (guild_id, enabled, manager_role_id, announcement_channel_id, configured_by, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled,
               manager_role_id=excluded.manager_role_id,
               announcement_channel_id=excluded.announcement_channel_id,
               configured_by=excluded.configured_by,
               updated_at=excluded.updated_at""",
            (guild_id, int(enabled), manager_role_id, announcement_channel_id, configured_by, now),
        )
        self._connection.commit()

    async def create_award_definition(self, guild_id: int, name: str, description: str, award_type: str,
                                      requirements: list[str], created_by: int, auto_grant: bool = False,
                                      role_color: int = 14002510) -> int:
        del auto_grant  # Retained in the signature for compatibility with older callers.
        if award_type not in {"tracker", "custom"}:
            raise ValueError("Unknown award type")
        now = int(time.time())
        cursor = self._connection.execute(
            """INSERT INTO award_definitions
               (guild_id, name, description, award_type, requirements_json, auto_grant, role_color,
                created_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (guild_id, name, description, award_type, json.dumps(requirements), 0, role_color,
             created_by, now, now),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def award_definition(self, guild_id: int, award_id: int) -> dict[str, Any] | None:
        row = self._connection.execute(
            """SELECT id, guild_id, name, description, award_type, requirements_json, auto_grant, active,
                      role_color,
                      created_by, created_at, updated_at
               FROM award_definitions WHERE guild_id = ? AND id = ?""",
            (guild_id, award_id),
        ).fetchone()
        return self._award_definition_row(row)

    async def award_definitions(self, guild_id: int, *, active_only: bool = True) -> list[dict[str, Any]]:
        suffix = " AND active = 1" if active_only else ""
        rows = self._connection.execute(
            """SELECT id, guild_id, name, description, award_type, requirements_json, auto_grant, active,
                      role_color,
                      created_by, created_at, updated_at
               FROM award_definitions WHERE guild_id = ?""" + suffix + " ORDER BY LOWER(name), id",
            (guild_id,),
        ).fetchall()
        return [self._award_definition_row(row) for row in rows]

    @staticmethod
    def _award_definition_row(row: Any) -> dict[str, Any] | None:
        if row is None:
            return None
        return {"id": int(row[0]), "guild_id": int(row[1]), "name": str(row[2]),
                "description": str(row[3]), "award_type": str(row[4]),
                "requirements": json.loads(row[5]), "auto_grant": bool(row[6]), "active": bool(row[7]),
                "role_color": int(row[8]), "created_by": int(row[9]), "created_at": int(row[10]),
                "updated_at": int(row[11])}

    async def update_award_definition(self, guild_id: int, award_id: int, *, name: str,
                                      description: str, requirements: list[str], active: bool,
                                      auto_grant: bool = False, role_color: int | None = None) -> bool:
        del auto_grant  # Automatic granting has been retired.
        cursor = self._connection.execute(
            """UPDATE award_definitions SET name = ?, description = ?, requirements_json = ?, auto_grant = ?,
               role_color = COALESCE(?, role_color), active = ?, updated_at = ?
               WHERE guild_id = ? AND id = ?""",
            (name, description, json.dumps(requirements), 0, role_color, int(active), int(time.time()), guild_id, award_id),
        )
        self._connection.commit()
        return bool(cursor.rowcount)

    async def delete_award_definition(self, guild_id: int, award_id: int) -> bool:
        """Delete an award and all of its reports and grants as one local transaction."""
        exists = self._connection.execute(
            "SELECT 1 FROM award_definitions WHERE guild_id = ? AND id = ?",
            (guild_id, award_id),
        ).fetchone()
        if exists is None:
            return False
        try:
            self._connection.execute(
                "DELETE FROM award_completion_reports WHERE guild_id = ? AND award_id = ?",
                (guild_id, award_id),
            )
            self._connection.execute(
                "DELETE FROM award_grants WHERE guild_id = ? AND award_id = ?",
                (guild_id, award_id),
            )
            self._connection.execute(
                "DELETE FROM award_definitions WHERE guild_id = ? AND id = ?",
                (guild_id, award_id),
            )
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise
        return True

    async def submit_award_report(self, guild_id: int, award_id: int, user_id: int, user_name: str,
                                  task_name: str, citation: str) -> int:
        cursor = self._connection.execute(
            """INSERT INTO award_completion_reports
               (guild_id, award_id, user_id, user_name, task_name, citation, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (guild_id, award_id, user_id, user_name, task_name, citation, int(time.time())),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def submit_award_nominations(self, guild_id: int, award_id: int,
                                       recipients: list[tuple[int, str]], citation: str,
                                       max_pending_per_recipient: int = 20) -> list[int] | None:
        """Submit one award for several recipients unless it is pending or already granted."""
        if len({user_id for user_id, _user_name in recipients}) != len(recipients):
            return None
        for user_id, _user_name in recipients:
            existing = self._connection.execute(
                "SELECT 1 FROM award_grants WHERE guild_id = ? AND award_id = ? AND recipient_id = ?",
                (guild_id, award_id, user_id),
            ).fetchone()
            pending = self._connection.execute(
                """SELECT 1 FROM award_completion_reports
                   WHERE guild_id = ? AND award_id = ? AND user_id = ? AND status = 'pending'
                   AND LOWER(task_name) = 'award nomination' LIMIT 1""",
                (guild_id, award_id, user_id),
            ).fetchone()
            if existing is not None or pending is not None:
                return None
            row = self._connection.execute(
                """SELECT COUNT(*) FROM award_completion_reports
                   WHERE guild_id = ? AND user_id = ? AND status = 'pending'
                   AND LOWER(task_name) = 'award nomination'""",
                (guild_id, user_id),
            ).fetchone()
            if row is not None and int(row[0]) >= max_pending_per_recipient:
                return None
        report_ids: list[int] = []
        now = int(time.time())
        for user_id, user_name in recipients:
            cursor = self._connection.execute(
                """INSERT INTO award_completion_reports
                   (guild_id, award_id, user_id, user_name, task_name, citation, created_at)
                   VALUES (?, ?, ?, ?, 'Award nomination', ?, ?)""",
                (guild_id, award_id, user_id, user_name, citation, now),
            )
            report_ids.append(int(cursor.lastrowid))
        self._connection.commit()
        return report_ids

    async def pending_award_reports(self, guild_id: int, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """SELECT r.id, r.award_id, d.name, r.user_id, r.user_name, r.task_name, r.citation, r.created_at
               FROM award_completion_reports r JOIN award_definitions d ON d.id = r.award_id
               WHERE r.guild_id = ? AND r.status = 'pending' ORDER BY r.created_at, r.id LIMIT ?""",
            (guild_id, limit),
        ).fetchall()
        return [{"id": int(row[0]), "award_id": int(row[1]), "award_name": str(row[2]),
                 "user_id": int(row[3]), "user_name": str(row[4]), "task_name": str(row[5]),
                 "citation": str(row[6]), "created_at": int(row[7])} for row in rows]

    async def review_award_report(self, guild_id: int, report_id: int, status: str,
                                  reviewer_id: int) -> dict[str, Any] | None:
        if status not in {"approved", "rejected"}:
            raise ValueError("Unknown review status")
        row = self._connection.execute(
            "SELECT award_id, user_id, user_name, task_name, citation FROM award_completion_reports "
            "WHERE guild_id = ? AND id = ? AND status = 'pending'",
            (guild_id, report_id),
        ).fetchone()
        if row is None:
            return None
        self._connection.execute(
            "UPDATE award_completion_reports SET status = ?, reviewed_by = ?, reviewed_at = ? "
            "WHERE guild_id = ? AND id = ? AND status = 'pending'",
            (status, reviewer_id, int(time.time()), guild_id, report_id),
        )
        self._connection.commit()
        return {"award_id": int(row[0]), "user_id": int(row[1]), "user_name": str(row[2]),
                "task_name": str(row[3]), "citation": str(row[4]), "status": status}

    async def approved_award_tasks(self, guild_id: int, award_id: int, user_id: int) -> set[str]:
        rows = self._connection.execute(
            "SELECT task_name FROM award_completion_reports WHERE guild_id = ? AND award_id = ? "
            "AND user_id = ? AND status = 'approved'",
            (guild_id, award_id, user_id),
        ).fetchall()
        return {str(row[0]).casefold() for row in rows}

    async def grant_award(self, guild_id: int, award_id: int, recipient_id: int, recipient_name: str,
                          citation: str, granted_by: int) -> bool:
        cursor = self._connection.execute(
            """INSERT INTO award_grants
               (guild_id, award_id, recipient_id, recipient_name, citation, granted_by, granted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, award_id, recipient_id) DO NOTHING""",
            (guild_id, award_id, recipient_id, recipient_name, citation, granted_by, int(time.time())),
        )
        self._connection.commit()
        return bool(cursor.rowcount)

    async def member_awards(self, guild_id: int, recipient_id: int) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """SELECT g.id, g.award_id, d.name, d.description, g.citation, g.granted_by, g.granted_at
               FROM award_grants g JOIN award_definitions d ON d.id = g.award_id
               WHERE g.guild_id = ? AND g.recipient_id = ? ORDER BY g.granted_at DESC, g.id DESC""",
            (guild_id, recipient_id),
        ).fetchall()
        return [{"id": int(row[0]), "award_id": int(row[1]), "name": str(row[2]),
                 "description": str(row[3]), "citation": str(row[4]),
                 "granted_by": int(row[5]), "granted_at": int(row[6])} for row in rows]

    async def award_grants(self, guild_id: int, limit: int = 100) -> list[dict[str, Any]]:
        """Return the server's issued-award log, newest first."""
        rows = self._connection.execute(
            """SELECT g.id, g.award_id, d.name, g.recipient_id, g.recipient_name,
                      g.citation, g.granted_by, g.granted_at
               FROM award_grants g JOIN award_definitions d ON d.id = g.award_id
               WHERE g.guild_id = ? ORDER BY g.granted_at DESC, g.id DESC LIMIT ?""",
            (guild_id, limit),
        ).fetchall()
        return [{"id": int(row[0]), "award_id": int(row[1]), "award_name": str(row[2]),
                 "recipient_id": int(row[3]), "recipient_name": str(row[4]),
                 "citation": str(row[5]), "granted_by": int(row[6]),
                 "granted_at": int(row[7])} for row in rows]

    async def guild_admin_access(self, guild_id: int) -> dict[str, Any] | None:
        row = self._connection.execute(
            "SELECT role_ids_json, created_role_id, configured_by, revision FROM guild_admin_access WHERE guild_id = ?",
            (guild_id,),
        ).fetchone()
        if row is None:
            return None
        return {"role_ids": [int(role_id) for role_id in json.loads(row[0])],
                "created_role_id": int(row[1]) if row[1] else None,
                "configured_by": int(row[2]), "revision": str(row[3])}

    async def save_guild_admin_access(
        self, guild_id: int, role_ids: list[int], created_role_id: int | None,
        configured_by: int, expected_revision: str | None,
    ) -> bool:
        # An empty approved list means owner-only access, not an unconfigured
        # installation. The row is permanent rather than an expiring cache key.
        selected = sorted(set(int(role_id) for role_id in role_ids))
        if guild_id in selected or any(role_id <= 0 for role_id in selected) or len(selected) > 25:
            raise ValueError("Invalid bot-administrator role selection")
        revision = uuid4().hex
        if expected_revision is None:
            cursor = self._connection.execute(
                "INSERT INTO guild_admin_access (guild_id, role_ids_json, created_role_id, configured_by, revision) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(guild_id) DO NOTHING",
                (guild_id, json.dumps(selected), created_role_id, configured_by, revision),
            )
        else:
            cursor = self._connection.execute(
                "UPDATE guild_admin_access SET role_ids_json = ?, created_role_id = ?, configured_by = ?, revision = ? "
                "WHERE guild_id = ? AND revision = ?",
                (json.dumps(selected), created_role_id, configured_by, revision, guild_id, expected_revision),
            )
        self._connection.commit()
        return cursor.rowcount == 1

    async def save_guild_bot_settings(
        self,
        guild_id: int,
        guild_name: str,
        modules: dict[str, dict[str, object]],
        configured_by: int,
        channel_setup_mode: str | None = None,
    ) -> None:
        now = int(time.time())
        self._connection.execute(
            """
            INSERT INTO guild_bot_settings (
                guild_id, guild_name, modules_json, configured_by, configured_at, updated_at, channel_setup_mode
            ) VALUES (?, ?, ?, ?, ?, ?, COALESCE(?, 'manual'))
            ON CONFLICT(guild_id) DO UPDATE SET
                guild_name = excluded.guild_name,
                modules_json = excluded.modules_json,
                configured_by = excluded.configured_by,
                channel_setup_mode = COALESCE(?, guild_bot_settings.channel_setup_mode),
                updated_at = excluded.updated_at
            """,
            (guild_id, guild_name, json.dumps(modules), configured_by, now, now, channel_setup_mode, channel_setup_mode),
        )
        self._connection.commit()

    async def save_generated_guild_channels(
        self,
        configured: dict[str, Any],
        modules: dict[str, dict[str, object]],
    ) -> None:
        # A manager may save newer settings while channel creation awaits Discord.
        self._connection.execute(
            """
            UPDATE guild_bot_settings SET modules_json = ?, updated_at = ?
            WHERE guild_id = ? AND channel_setup_mode = 'automatic'
                AND modules_json = ? AND updated_at = ? AND configured_by = ?
            """,
            (
                json.dumps(modules), int(time.time()), configured["guild_id"],
                json.dumps(configured["modules"]), configured["updated_at"], configured["configured_by"],
            ),
        )
        self._connection.commit()

    async def request_public_discord_setup(self, guild_id: int) -> None:
        key = f"guild:{guild_id}:discord-setup-request"
        revision = uuid4().hex
        if not isinstance(self._connection, PostgresConnection):
            await self.set(key, revision, 315360000)
            return

        # The pending request and its notification commit together.
        self._connection.execute(
            """
            WITH queued AS (
                INSERT INTO cache_entries (cache_key, value_json, expires_at)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    value_json = excluded.value_json,
                    expires_at = excluded.expires_at
                RETURNING cache_key
            )
            SELECT pg_notify(?, ?) FROM queued
            """,
            (key, json.dumps(revision), int(time.time()) + 315360000,
             PUBLIC_DISCORD_SETUP_CHANNEL, str(guild_id)),
        ).fetchone()
        self._connection.commit()

    async def pending_public_discord_setups(self) -> list[int]:
        rows = self._connection.execute(
            "SELECT cache_key FROM cache_entries "
            "WHERE cache_key LIKE ? AND expires_at > ?",
            ("guild:%:discord-setup-request", int(time.time())),
        ).fetchall()
        return [int(key.split(":")[1]) for (key,) in rows]

    async def finish_public_discord_setup(self, guild_id: int, revision: str) -> None:
        # Leave a newer request pending if it arrived during Discord setup.
        self._connection.execute(
            "DELETE FROM cache_entries WHERE cache_key = ? AND value_json = ?",
            (f"guild:{guild_id}:discord-setup-request", json.dumps(revision)),
        )
        self._connection.commit()

    async def acquire_guild_setup_lease(
        self, guild_id: int, holder: str, ttl_seconds: int = 120
    ) -> bool:
        now = int(time.time())
        cursor = self._connection.execute(
            """
            INSERT INTO guild_setup_leases (guild_id, holder, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                holder = excluded.holder,
                expires_at = excluded.expires_at
            WHERE guild_setup_leases.expires_at <= ? OR guild_setup_leases.holder = ?
            """,
            (guild_id, holder, now + ttl_seconds, now, holder),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    async def release_guild_setup_lease(self, guild_id: int, holder: str) -> None:
        self._connection.execute(
            "DELETE FROM guild_setup_leases WHERE guild_id = ? AND holder = ?",
            (guild_id, holder),
        )
        self._connection.commit()

    async def replace_user_managed_guilds(self, user_id: int, guilds: list[dict[str, Any]]) -> None:
        now = int(time.time())
        self._connection.execute("DELETE FROM user_managed_guilds WHERE user_id = ?", (user_id,))
        if guilds:
            self._connection.executemany(
                """
                INSERT INTO user_managed_guilds (
                    user_id, guild_id, guild_name, icon_url, permissions, is_owner, refreshed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        user_id,
                        int(guild["id"]),
                        str(guild.get("name") or "Discord Server"),
                        guild.get("icon_url"),
                        int(guild.get("permissions", 0)),
                        int(bool(guild.get("owner"))),
                        now,
                    )
                    for guild in guilds
                ],
            )
        self._connection.commit()

    async def user_managed_guilds(self, user_id: int) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT guild_id, guild_name, icon_url, permissions, is_owner, refreshed_at
            FROM user_managed_guilds
            WHERE user_id = ?
            ORDER BY LOWER(guild_name), guild_id
            """,
            (user_id,),
        ).fetchall()
        return [
            {
                "id": int(row[0]),
                "name": str(row[1]),
                "icon_url": row[2],
                "permissions": int(row[3]),
                "owner": bool(row[4]),
                "refreshed_at": int(row[5]),
            }
            for row in rows
        ]

    async def submit_review_request(self, review_type: str, payload: dict[str, Any], *, submitted_by: int,
                                    submitted_by_name: str, origin_guild_id: int | None = None,
                                    origin_channel_id: int | None = None) -> int:
        now = int(time.time())
        cursor = self._connection.execute(
            "INSERT INTO global_review_requests (review_type, origin_guild_id, origin_channel_id, submitted_by, "
            "submitted_by_name, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (review_type, origin_guild_id, origin_channel_id, submitted_by, submitted_by_name,
             json.dumps(payload), now),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def pending_review_requests(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            "SELECT id, review_type, status, origin_guild_id, origin_channel_id, submitted_by, "
            "submitted_by_name, payload_json, created_at FROM global_review_requests "
            "WHERE status = 'pending' ORDER BY created_at ASC LIMIT ?", (limit,),
        ).fetchall()
        return [{"id": int(r[0]), "review_type": r[1], "status": r[2], "origin_guild_id": r[3],
                 "origin_channel_id": r[4], "submitted_by": int(r[5]), "submitted_by_name": r[6],
                 "payload": json.loads(r[7]), "created_at": int(r[8])} for r in rows]

    async def review_request(self, review_id: int, status: str, reviewer_id: int, reviewer_name: str) -> bool:
        if status not in {"approved", "rejected"}:
            raise ValueError("Unknown review status")
        cursor = self._connection.execute(
            "UPDATE global_review_requests SET status = ?, reviewer_id = ?, reviewer_name = ?, reviewed_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (status, reviewer_id, reviewer_name, int(time.time()), review_id),
        )
        self._connection.commit()
        return bool(cursor.rowcount)

    async def record_guild_installation(self, guild_id: int, guild_name: str, member_count: int | None,
                                        *, active: bool = True) -> None:
        now = int(time.time())
        self._connection.execute(
            "INSERT INTO guild_installations (guild_id, guild_name, member_count, active, joined_at, last_seen_at, removed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(guild_id) DO UPDATE SET guild_name=excluded.guild_name, "
            "member_count=excluded.member_count, active=excluded.active, last_seen_at=excluded.last_seen_at, "
            "removed_at=excluded.removed_at",
            (guild_id, guild_name, member_count, int(active), now, now, None if active else now),
        )
        self._connection.commit()

    async def purge_guild_data(self, guild_id: int) -> None:
        """Remove server-owned configuration and transient data after uninstall."""
        guild_prefix = f"guild:{guild_id}:%"
        guild_suffix = f"%:guild:{guild_id}"
        statements = (
            ("DELETE FROM award_grants WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM award_completion_reports WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM award_definitions WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM award_guild_settings WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM reputation_progress WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM discord_monthly_activity WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM discord_voice_sessions WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM guild_bot_settings WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM guild_admin_access WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM user_managed_guilds WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM feedback_ticket_mirrors WHERE origin_guild_id = ?", (guild_id,)),
            ("DELETE FROM global_review_requests WHERE origin_guild_id = ?", (guild_id,)),
            ("DELETE FROM trade_store_listings WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM guild_setup_leases WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM discord_command_usage_daily WHERE guild_id = ?", (guild_id,)),
            ("DELETE FROM cache_entries WHERE cache_key LIKE ? OR cache_key LIKE ?", (guild_prefix, guild_suffix)),
        )
        for statement, parameters in statements:
            self._connection.execute(statement, parameters)
        self._connection.commit()

    async def guild_installation_stats(self) -> dict[str, int]:
        row = self._connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(member_count), 0) FROM guild_installations WHERE active = 1"
        ).fetchone()
        configured = self._connection.execute("SELECT COUNT(*) FROM guild_bot_settings").fetchone()
        return {"active_servers": int(row[0]), "visible_members": int(row[1]), "configured_servers": int(configured[0])}

    async def record_discord_command_usage(self, guild_id: int, category: str) -> None:
        now = int(time.time())
        usage_day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
        self._connection.execute(
            "INSERT INTO discord_command_usage_daily "
            "(usage_day, guild_id, category, command_count, last_used_at) VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(usage_day, guild_id, category) DO UPDATE SET "
            "command_count = discord_command_usage_daily.command_count + 1, "
            "last_used_at = excluded.last_used_at",
            (usage_day, guild_id, category, now),
        )
        self._connection.commit()

    async def discord_command_usage_report(self, days: int) -> dict[str, Any]:
        if days not in {7, 30}:
            raise ValueError("Usage reports support 7 or 30 days")
        end_day = datetime.now(timezone.utc).date()
        start_day = end_day - timedelta(days=days - 1)
        parameters = (start_day.isoformat(), end_day.isoformat())
        category_rows = self._connection.execute(
            "SELECT category, SUM(command_count), MAX(last_used_at) "
            "FROM discord_command_usage_daily WHERE usage_day BETWEEN ? AND ? "
            "GROUP BY category ORDER BY SUM(command_count) DESC, category",
            parameters,
        ).fetchall()
        guild_rows = self._connection.execute(
            "SELECT usage.guild_id, COALESCE(install.guild_name, CAST(usage.guild_id AS TEXT)), "
            "SUM(usage.command_count), MAX(usage.last_used_at) "
            "FROM discord_command_usage_daily usage "
            "LEFT JOIN guild_installations install ON install.guild_id = usage.guild_id "
            "WHERE usage.usage_day BETWEEN ? AND ? GROUP BY usage.guild_id, install.guild_name "
            "ORDER BY SUM(usage.command_count) DESC, install.guild_name",
            parameters,
        ).fetchall()
        daily_rows = self._connection.execute(
            "SELECT usage_day, SUM(command_count) FROM discord_command_usage_daily "
            "WHERE usage_day BETWEEN ? AND ? GROUP BY usage_day ORDER BY usage_day",
            parameters,
        ).fetchall()
        categories = [
            {"category": str(row[0]), "count": int(row[1]), "last_used_at": int(row[2])}
            for row in category_rows
        ]
        guilds = [
            {"guild_id": int(row[0]), "guild_name": str(row[1]), "count": int(row[2]), "last_used_at": int(row[3])}
            for row in guild_rows
        ]
        daily_by_day = {str(row[0]): int(row[1]) for row in daily_rows}
        daily = [
            {"date": (start_day + timedelta(days=offset)).isoformat(),
             "count": daily_by_day.get((start_day + timedelta(days=offset)).isoformat(), 0)}
            for offset in range(days)
        ]
        return {
            "days": days,
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "total_commands": sum(item["count"] for item in categories),
            "active_servers": len(guilds),
            "categories": categories,
            "guilds": guilds,
            "daily": daily,
        }

    async def save_feedback_mirror(self, ticket_key: str, central_thread_id: int,
                                   origin_guild_id: int | None = None, origin_thread_id: int | None = None) -> None:
        self._connection.execute(
            "INSERT INTO feedback_ticket_mirrors (ticket_key, origin_guild_id, origin_thread_id, central_thread_id, created_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(ticket_key) DO UPDATE SET origin_guild_id=excluded.origin_guild_id, "
            "origin_thread_id=excluded.origin_thread_id, central_thread_id=excluded.central_thread_id",
            (ticket_key, origin_guild_id, origin_thread_id, central_thread_id, int(time.time())),
        )
        self._connection.commit()

    async def feedback_mirror_for_central_thread(self, central_thread_id: int) -> dict[str, Any] | None:
        row = self._connection.execute(
            "SELECT ticket_key, origin_guild_id, origin_thread_id, central_thread_id, created_at "
            "FROM feedback_ticket_mirrors WHERE central_thread_id = ?", (central_thread_id,),
        ).fetchone()
        if row is None:
            return None
        return {"ticket_key": row[0], "origin_guild_id": row[1], "origin_thread_id": row[2],
                "central_thread_id": int(row[3]), "created_at": int(row[4])}

    async def feedback_mirror_for_origin_thread(self, origin_thread_id: int) -> dict[str, Any] | None:
        row = self._connection.execute(
            "SELECT ticket_key, origin_guild_id, origin_thread_id, central_thread_id, created_at "
            "FROM feedback_ticket_mirrors WHERE origin_thread_id = ? ORDER BY created_at DESC LIMIT 1",
            (origin_thread_id,),
        ).fetchone()
        if row is None:
            return None
        return {"ticket_key": row[0], "origin_guild_id": row[1], "origin_thread_id": row[2],
                "central_thread_id": int(row[3]), "created_at": int(row[4])}

    async def save_inventory_scan_diagnostic(
        self,
        *,
        diagnostic_id: str,
        session_id: str,
        user_id: int,
        capture_index: int,
        capture_token: str | None,
        category: str | None,
        item_type: str | None,
        ocr_text: str,
        matched_items: list[str],
        attempted_titles: list[tuple[str, str]],
        diagnostics: dict[str, Any],
        calibration: dict[str, Any] | None,
        error_text: str | None,
        queue_ms: int,
        ocr_ms: int,
        match_ms: int,
        server_ms: int,
        client_elapsed_ms: int | None,
        client_queue_depth: int | None,
        image_content_type: str,
        image_data: bytes,
        ttl_seconds: int = SCANNER_DIAGNOSTIC_RETENTION_SECONDS,
    ) -> None:
        now = int(time.time())
        self._connection.execute(
            """
            INSERT INTO inventory_scan_diagnostics (
                diagnostic_id, session_id, user_id, capture_index, capture_token,
                category, item_type, ocr_text, matched_items_json,
                attempted_titles_json, diagnostics_json, calibration_json,
                error_text, queue_ms, ocr_ms, match_ms, server_ms,
                client_elapsed_ms, client_queue_depth, image_content_type,
                image_data, image_size, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(diagnostic_id) DO UPDATE SET
                ocr_text = excluded.ocr_text,
                matched_items_json = excluded.matched_items_json,
                attempted_titles_json = excluded.attempted_titles_json,
                diagnostics_json = excluded.diagnostics_json,
                calibration_json = excluded.calibration_json,
                error_text = excluded.error_text,
                queue_ms = excluded.queue_ms,
                ocr_ms = excluded.ocr_ms,
                match_ms = excluded.match_ms,
                server_ms = excluded.server_ms,
                image_data = excluded.image_data,
                image_size = excluded.image_size,
                expires_at = excluded.expires_at
            """,
            (
                diagnostic_id, session_id, user_id, capture_index, capture_token,
                category, item_type, ocr_text, json.dumps(matched_items),
                json.dumps(attempted_titles), json.dumps(diagnostics),
                json.dumps(calibration) if calibration is not None else None,
                error_text, queue_ms, ocr_ms, match_ms, server_ms,
                client_elapsed_ms, client_queue_depth, image_content_type,
                b"", 0, now, now + ttl_seconds,
            ),
        )
        self._connection.commit()

    async def purge_expired_inventory_scan_diagnostics(self) -> int:
        cursor = self._connection.execute(
            "DELETE FROM inventory_scan_diagnostics WHERE expires_at <= ?",
            (int(time.time()),),
        )
        self._connection.commit()
        return cursor.rowcount

    async def purge_expired_data(self, now: int | None = None) -> dict[str, int]:
        """Bound transient and analytics data without touching user-owned data."""
        timestamp = int(time.time()) if now is None else int(now)
        visit_cutoff = datetime.fromtimestamp(
            timestamp - WEBSITE_VISIT_RETENTION_DAYS * 86400, timezone.utc
        ).date().isoformat()
        language_cutoff = datetime.fromtimestamp(
            timestamp - WEBSITE_LANGUAGE_RETENTION_DAYS * 86400, timezone.utc
        ).date().isoformat()
        statements = {
            "cache_entries": ("DELETE FROM cache_entries WHERE expires_at <= ?", (timestamp,)),
            "inventory_scan_diagnostics": (
                "DELETE FROM inventory_scan_diagnostics WHERE expires_at <= ?", (timestamp,),
            ),
            "website_active_visitors": (
                "DELETE FROM website_active_visitors WHERE last_seen_at < ?", (timestamp - 86400,),
            ),
            "website_daily_visits": (
                "DELETE FROM website_daily_visits WHERE visit_day < ?", (visit_cutoff,),
            ),
            "website_language_samples": (
                "DELETE FROM website_language_samples WHERE week_start < ?", (language_cutoff,),
            ),
        }
        removed: dict[str, int] = {}
        for table, (sql, parameters) in statements.items():
            removed[table] = max(0, self._connection.execute(sql, parameters).rowcount)
        self._connection.commit()
        return removed

    async def storage_usage(self) -> dict[str, Any]:
        """Return safe database sizing data for health checks and alerting."""
        if isinstance(self._connection, PostgresConnection):
            total = self._connection.execute(
                "SELECT pg_database_size(current_database())"
            ).fetchone()
            rows = self._connection.execute(
                """
                SELECT relname, pg_total_relation_size(relid)
                FROM pg_stat_user_tables
                ORDER BY pg_total_relation_size(relid) DESC
                LIMIT 5
                """
            ).fetchall()
            return {
                "engine": "postgresql",
                "total_bytes": int(total[0]),
                "largest_tables": [
                    {"name": str(name), "total_bytes": int(size)} for name, size in rows
                ],
            }
        page_count = self._connection.execute("PRAGMA page_count").fetchone()[0]
        page_size = self._connection.execute("PRAGMA page_size").fetchone()[0]
        return {
            "engine": "sqlite",
            "total_bytes": int(page_count) * int(page_size),
            "largest_tables": [],
        }

    async def list_inventory_scan_sessions(self, user_id: int, limit: int = 10) -> list[dict[str, Any]]:
        await self.purge_expired_inventory_scan_diagnostics()
        rows = self._connection.execute(
            """
            SELECT session_id, MIN(created_at), MAX(created_at), COUNT(*),
                   SUM(image_size), SUM(CASE WHEN matched_items_json <> '[]' THEN 1 ELSE 0 END),
                   MAX(expires_at)
            FROM inventory_scan_diagnostics
            WHERE user_id = ?
            GROUP BY session_id
            ORDER BY MAX(created_at) DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [
            {
                "session_id": row[0], "started_at": row[1], "last_capture_at": row[2],
                "capture_count": row[3], "storage_bytes": row[4] or 0,
                "matched_capture_count": row[5] or 0, "expires_at": row[6],
            }
            for row in rows
        ]

    async def get_inventory_scan_session(self, user_id: int, session_id: str) -> list[dict[str, Any]]:
        await self.purge_expired_inventory_scan_diagnostics()
        rows = self._connection.execute(
            """
            SELECT diagnostic_id, capture_index, capture_token, category, item_type,
                   ocr_text, matched_items_json, attempted_titles_json, diagnostics_json,
                   calibration_json, error_text, queue_ms, ocr_ms, match_ms, server_ms,
                   client_elapsed_ms, client_queue_depth, image_content_type, image_size,
                   created_at, expires_at
            FROM inventory_scan_diagnostics
            WHERE user_id = ? AND session_id = ?
            ORDER BY capture_index, created_at
            """,
            (user_id, session_id),
        ).fetchall()
        return [
            {
                "diagnostic_id": row[0], "capture_index": row[1], "capture_token": row[2],
                "category": row[3], "item_type": row[4], "ocr_text": row[5],
                "matched_items": json.loads(row[6]), "attempted_titles": json.loads(row[7]),
                "diagnostics": json.loads(row[8]),
                "calibration": json.loads(row[9]) if row[9] else None,
                "error": row[10], "performance": {
                    "queue_ms": row[11], "ocr_ms": row[12], "match_ms": row[13],
                    "server_ms": row[14], "client_elapsed_ms": row[15],
                    "client_queue_depth": row[16],
                },
                "image_content_type": row[17], "image_size": row[18],
                "created_at": row[19], "expires_at": row[20],
            }
            for row in rows
        ]

    @staticmethod
    def _ensure_column(connection: sqlite3.Connection, table: str, column: str, column_type: str) -> None:
        columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")

    @staticmethod
    def _backfill_audit_action_types(connection: sqlite3.Connection) -> None:
        rows = connection.execute(
            "SELECT id, title, fields_json FROM audit_events WHERE action_type IS NULL OR action_type = 'other'"
        ).fetchall()
        for event_id, title, fields_json in rows:
            try:
                fields = json.loads(fields_json)
            except (TypeError, json.JSONDecodeError):
                fields = {}
            action_type = audit_action_type(str(title), fields if isinstance(fields, dict) else {})
            connection.execute(
                "UPDATE audit_events SET action_type = ? WHERE id = ?",
                (action_type, event_id),
            )

    async def get(self, cache_key: str) -> Any | None:
        row = self._connection.execute(
            "SELECT value_json, expires_at FROM cache_entries WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()

        if row is None:
            return None

        value_json, expires_at = row
        if expires_at <= int(time.time()):
            self._connection.execute("DELETE FROM cache_entries WHERE cache_key = ?", (cache_key,))
            self._connection.commit()
            return None

        return json.loads(value_json)

    async def set(self, cache_key: str, value: Any, ttl_seconds: int) -> None:
        expires_at = int(time.time()) + ttl_seconds
        self._connection.execute(
            """
            INSERT INTO cache_entries (cache_key, value_json, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                value_json = excluded.value_json,
                expires_at = excluded.expires_at
            """,
            (cache_key, json.dumps(value), expires_at),
        )
        self._connection.commit()

    async def delete(self, cache_key: str) -> None:
        self._connection.execute("DELETE FROM cache_entries WHERE cache_key = ?", (cache_key,))
        self._connection.commit()

    async def add_loot_sighting_report(
        self,
        *,
        item_uuid: str,
        item_name: str,
        location: str,
        location_type: str | None,
        game_version: str | None,
        notes: str | None,
        screenshot_url: str | None,
        reporter_id: int,
        reporter_name: str,
        guild_id: int | None,
        channel_id: int | None,
        celestial_body: str | None = None,
        source_url: str | None = None,
    ) -> int:
        normalized = " ".join(item_name.casefold().replace("-", " ").split())
        cursor = self._connection.execute(
            """
            INSERT INTO loot_sighting_reports (
                item_uuid, item_name, normalized_item_name, location, celestial_body, location_type,
                game_version, notes, screenshot_url, source_url, reporter_id, reporter_name,
                guild_id, channel_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item_uuid, item_name, normalized, location, celestial_body, location_type, game_version,
                notes, screenshot_url, source_url, reporter_id, reporter_name, guild_id, channel_id,
                int(time.time()),
            ),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def loot_sighting_report(self, report_id: int) -> dict[str, Any] | None:
        rows = await self._loot_sighting_rows("WHERE id = ?", (report_id,))
        return rows[0] if rows else None

    async def pending_loot_sighting_reports(self, limit: int = 100) -> list[dict[str, Any]]:
        return await self._loot_sighting_rows(
            "WHERE status = 'pending' ORDER BY id ASC LIMIT ?", (max(1, min(limit, 500)),)
        )

    async def approved_loot_sightings(self, item_name: str, limit: int = 10) -> list[dict[str, Any]]:
        normalized = " ".join(item_name.casefold().replace("-", " ").split())
        return await self._loot_sighting_rows(
            "WHERE normalized_item_name = ? AND status = 'approved' ORDER BY reviewed_at DESC, id DESC LIMIT ?",
            (normalized, max(1, min(limit, 25))),
        )

    async def loot_location_evidence(self, item_name: str, limit: int = 10) -> list[dict[str, Any]]:
        """Group approved observations into useful, confidence-scored POI evidence."""
        sightings = await self.approved_loot_sightings(item_name, 25)
        grouped: dict[str, list[dict[str, Any]]] = {}
        for sighting in sightings:
            key = " ".join(str(sighting["location"]).casefold().replace("-", " ").split())
            grouped.setdefault(key, []).append(sighting)
        evidence: list[dict[str, Any]] = []
        now = int(time.time())
        for rows in grouped.values():
            reporters = {row["reporter_id"] for row in rows}
            screenshots = sum(bool(row.get("screenshot_url")) for row in rows)
            sources = sum(bool(row.get("source_url")) for row in rows)
            latest = max(int(row.get("reviewed_at") or row.get("created_at") or 0) for row in rows)
            score = 25 + min(45, len(reporters) * 15) + min(10, screenshots * 5) + min(10, sources * 5)
            if latest and now - latest <= 180 * 86400:
                score += 10
            score = min(100, score)
            confidence = "Confirmed" if score >= 80 else "Likely" if score >= 55 else "Possible"
            newest = max(rows, key=lambda row: int(row.get("reviewed_at") or 0))
            location_type = next((row.get("location_type") for row in rows if row.get("location_type")), None)
            discord_location_type = " · ".join(
                value for value in (
                    next((row.get("celestial_body") for row in rows if row.get("celestial_body")), None),
                    location_type,
                    f"{confidence} confidence ({len(rows)} report{'s' if len(rows) != 1 else ''})",
                ) if value
            )
            evidence.append({
                "location": newest["location"],
                "celestial_body": next((row.get("celestial_body") for row in rows if row.get("celestial_body")), None),
                "location_type": discord_location_type,
                "game_version": next((row.get("game_version") for row in rows if row.get("game_version")), None),
                "confidence": confidence,
                "confidence_score": score,
                "report_count": len(rows),
                "independent_reporters": len(reporters),
                "evidence_count": screenshots + sources,
                "latest_confirmed_at": latest,
                "reviewed_at": latest,
                "source_urls": list(dict.fromkeys(row["source_url"] for row in rows if row.get("source_url")))[:3],
            })
        evidence.sort(key=lambda row: (-row["confidence_score"], -row["report_count"], row["location"].casefold()))
        return evidence[:max(1, min(limit, 25))]

    async def set_loot_sighting_review_message(self, report_id: int, message_id: int) -> None:
        self._connection.execute(
            "UPDATE loot_sighting_reports SET review_message_id = ? WHERE id = ?",
            (message_id, report_id),
        )
        self._connection.commit()

    async def review_loot_sighting(
        self, report_id: int, status: str, reviewer_id: int, reviewer_name: str
    ) -> bool:
        if status not in {"approved", "rejected"}:
            raise ValueError("Loot sighting status must be approved or rejected.")
        cursor = self._connection.execute(
            """
            UPDATE loot_sighting_reports
            SET status = ?, reviewer_id = ?, reviewer_name = ?, reviewed_at = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, reviewer_id, reviewer_name, int(time.time()), report_id),
        )
        self._connection.commit()
        return cursor.rowcount == 1

    async def _loot_sighting_rows(self, where: str, parameters: tuple[Any, ...]) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            f"""
            SELECT id, item_uuid, item_name, location, celestial_body, location_type, game_version,
                   notes, screenshot_url, source_url, reporter_id, reporter_name, guild_id, channel_id,
                   status, reviewer_id, reviewer_name, review_message_id, created_at, reviewed_at
            FROM loot_sighting_reports {where}
            """,
            parameters,
        ).fetchall()
        keys = (
            "id", "item_uuid", "item_name", "location", "celestial_body", "location_type", "game_version",
            "notes", "screenshot_url", "source_url", "reporter_id", "reporter_name", "guild_id", "channel_id",
            "status", "reviewer_id", "reviewer_name", "review_message_id", "created_at", "reviewed_at",
        )
        return [dict(zip(keys, row)) for row in rows]

    async def add_audit_event(
        self,
        title: str,
        fields: dict[str, Any],
        action_type: str | None = None,
    ) -> None:
        now = int(time.time())
        clean_fields = {str(key): str(value) for key, value in fields.items()}
        clean_action_type = normalize_audit_action_type(action_type) or audit_action_type(title, clean_fields)
        self._connection.execute(
            """
            INSERT INTO audit_events (created_at, title, action_type, fields_json)
            VALUES (?, ?, ?, ?)
            """,
            (now, title, clean_action_type, json.dumps(clean_fields)),
        )
        self._connection.execute(
            """
            DELETE FROM audit_events
            WHERE id NOT IN (
                SELECT id FROM audit_events
                ORDER BY id DESC
                LIMIT 1000
            )
            """
        )
        self._connection.commit()

    async def recent_audit_events(
        self,
        limit: int = 10,
        action_type: str | None = None,
        sort_order: str = "newest",
    ) -> list[dict[str, Any]]:
        clean_action_type = normalize_audit_action_type(action_type)
        where = "WHERE action_type = ?" if clean_action_type else ""
        values: list[Any] = [clean_action_type] if clean_action_type else []
        order_clause = (
            "action_type ASC, id DESC"
            if sort_order == "action"
            else f"id {'ASC' if sort_order == 'oldest' else 'DESC'}"
        )
        values.append(max(1, min(limit, 100)))
        rows = self._connection.execute(
            f"""
            SELECT id, created_at, title, action_type, fields_json
            FROM audit_events
            {where}
            ORDER BY {order_clause}
            LIMIT ?
            """,
            values,
        ).fetchall()
        return [
            {
                "id": row[0],
                "created_at": row[1],
                "title": row[2],
                "action_type": row[3],
                "fields": json.loads(row[4]),
            }
            for row in rows
        ]

    async def record_website_visit(
        self,
        visitor_hash: str,
        user_id: int | None = None,
        now: int | None = None,
    ) -> None:
        timestamp = int(time.time()) if now is None else int(now)
        visit_day = datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()
        self._connection.execute(
            """
            INSERT INTO website_daily_visits (
                visit_day, visitor_hash, user_id, page_views, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, 1, ?, ?)
            ON CONFLICT(visit_day, visitor_hash) DO UPDATE SET
                user_id = COALESCE(excluded.user_id, website_daily_visits.user_id),
                page_views = website_daily_visits.page_views + 1,
                last_seen_at = excluded.last_seen_at
            """,
            (visit_day, visitor_hash, user_id, timestamp, timestamp),
        )
        self._connection.commit()

    async def touch_website_activity(
        self,
        visitor_hash: str,
        user_id: int | None = None,
        now: int | None = None,
    ) -> None:
        timestamp = int(time.time()) if now is None else int(now)
        self._connection.execute(
            """
            INSERT INTO website_active_visitors (visitor_hash, user_id, last_seen_at)
            VALUES (?, ?, ?)
            ON CONFLICT(visitor_hash) DO UPDATE SET
                user_id = COALESCE(excluded.user_id, website_active_visitors.user_id),
                last_seen_at = excluded.last_seen_at
            """,
            (visitor_hash, user_id, timestamp),
        )
        self._connection.execute(
            "DELETE FROM website_active_visitors WHERE last_seen_at < ?",
            (timestamp - 24 * 60 * 60,),
        )
        self._connection.commit()

    async def record_website_language(
        self,
        visitor_hash: str,
        language_code: str,
        now: int | None = None,
    ) -> None:
        timestamp = int(time.time()) if now is None else int(now)
        sampled_date = datetime.fromtimestamp(timestamp, timezone.utc).date()
        week_start = (sampled_date - timedelta(days=sampled_date.weekday())).isoformat()
        self._connection.execute(
            """
            INSERT INTO website_language_samples (
                week_start, visitor_hash, language_code, sampled_at
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(week_start, visitor_hash) DO NOTHING
            """,
            (week_start, visitor_hash, language_code, timestamp),
        )
        self._connection.commit()

    async def website_visitor_analytics(self, now: int | None = None) -> dict[str, Any]:
        timestamp = int(time.time()) if now is None else int(now)
        today = datetime.fromtimestamp(timestamp, timezone.utc).date()
        active_window_minutes = 5
        active_row = self._connection.execute(
            """
            SELECT COUNT(DISTINCT visitor_hash),
                   COUNT(DISTINCT CASE WHEN user_id IS NOT NULL THEN user_id END)
            FROM website_active_visitors
            WHERE last_seen_at >= ?
            """,
            (timestamp - active_window_minutes * 60,),
        ).fetchone()

        def totals(days: int) -> dict[str, int]:
            cutoff = (today - timedelta(days=days - 1)).isoformat()
            row = self._connection.execute(
                """
                SELECT COUNT(DISTINCT visitor_hash), COALESCE(SUM(page_views), 0),
                       COUNT(DISTINCT CASE WHEN user_id IS NOT NULL THEN user_id END)
                FROM website_daily_visits
                WHERE visit_day >= ?
                """,
                (cutoff,),
            ).fetchone()
            return {
                "unique_visitors": int(row[0] or 0),
                "page_views": int(row[1] or 0),
                "signed_in_users": int(row[2] or 0),
            }

        daily_rows = self._connection.execute(
            """
            SELECT visit_day, COUNT(DISTINCT visitor_hash), SUM(page_views),
                   COUNT(DISTINCT CASE WHEN user_id IS NOT NULL THEN user_id END)
            FROM website_daily_visits
            WHERE visit_day >= ?
            GROUP BY visit_day
            ORDER BY visit_day DESC
            """,
            ((today - timedelta(days=13)).isoformat(),),
        ).fetchall()
        language_rows = self._connection.execute(
            """
            SELECT language_code, COUNT(*)
            FROM website_language_samples
            WHERE sampled_at >= ?
            GROUP BY language_code
            ORDER BY COUNT(*) DESC, language_code ASC
            """,
            (timestamp - 30 * 24 * 60 * 60,),
        ).fetchall()
        return {
            "timezone": "UTC",
            "active_now": {
                "unique_visitors": int(active_row[0] or 0),
                "signed_in_users": int(active_row[1] or 0),
                "window_minutes": active_window_minutes,
            },
            "today": totals(1),
            "last_7_days": totals(7),
            "last_30_days": totals(30),
            "languages_last_30_days": [
                {"language": row[0], "samples": int(row[1] or 0)}
                for row in language_rows
            ],
            "daily": [
                {
                    "date": row[0],
                    "unique_visitors": int(row[1] or 0),
                    "page_views": int(row[2] or 0),
                    "signed_in_users": int(row[3] or 0),
                }
                for row in daily_rows
            ],
        }


    async def user_blueprints(self, user_id: int) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT blueprint_name, category, source_name, source_url, saved_at
            FROM user_blueprints
            WHERE user_id = ?
            ORDER BY blueprint_name COLLATE NOCASE
            """,
            (user_id,),
        ).fetchall()
        return [
            {
                "name": row[0],
                "category": row[1],
                "source_name": row[2],
                "source_url": row[3],
                "saved_at": row[4],
            }
            for row in rows
        ]

    async def save_user_blueprint(
        self,
        user_id: int,
        blueprint_name: str,
        category: str | None,
        source_name: str | None,
        source_url: str | None,
    ) -> None:
        now = int(time.time())
        self._connection.execute(
            """
            INSERT INTO user_blueprints (user_id, blueprint_name, category, source_name, source_url, saved_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, blueprint_name) DO UPDATE SET
                category = excluded.category,
                source_name = excluded.source_name,
                source_url = excluded.source_url,
                saved_at = excluded.saved_at
            """,
            (user_id, blueprint_name, category, source_name, source_url, now),
        )
        self._connection.commit()

    async def delete_user_blueprint(self, user_id: int, blueprint_name: str) -> None:
        self._connection.execute(
            "DELETE FROM user_blueprints WHERE user_id = ? AND blueprint_name = ?",
            (user_id, blueprint_name),
        )
        self._connection.commit()

    async def user_ships(self, user_id: int) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT ship_name, ownership_type, manufacturer, role, source_name, source_url, image_url, notes, loaner_for, quantity, saved_at
            FROM user_ships
            WHERE user_id = ?
            ORDER BY loaner_for IS NOT NULL, ship_name COLLATE NOCASE
            """,
            (user_id,),
        ).fetchall()
        return [
            {
                "name": row[0],
                "ownership_type": row[1],
                "manufacturer": row[2],
                "role": row[3],
                "source_name": row[4],
                "source_url": row[5],
                "image_url": row[6],
                "notes": row[7],
                "loaner_for": row[8],
                "quantity": max(1, int(row[9] or 1)),
                "saved_at": row[10],
            }
            for row in rows
        ]

    async def save_user_ship(
        self,
        user_id: int,
        ship_name: str,
        ownership_type: str,
        manufacturer: str | None,
        role: str | None,
        source_name: str | None,
        source_url: str | None,
        image_url: str | None = None,
        notes: str | None = None,
        loaner_for: str | None = None,
        quantity: int | None = None,
    ) -> None:
        now = int(time.time())
        self._connection.execute(
            """
            INSERT INTO user_ships (
                user_id, ship_name, ownership_type, manufacturer, role, source_name, source_url,
                image_url, notes, loaner_for, quantity, saved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, 1), ?)
            ON CONFLICT(user_id, ship_name) DO UPDATE SET
                ownership_type = excluded.ownership_type,
                manufacturer = excluded.manufacturer,
                role = excluded.role,
                source_name = excluded.source_name,
                source_url = excluded.source_url,
                image_url = excluded.image_url,
                notes = excluded.notes,
                loaner_for = excluded.loaner_for,
                quantity = CASE WHEN CAST(? AS BIGINT) IS NULL THEN user_ships.quantity ELSE excluded.quantity END,
                saved_at = excluded.saved_at
            """,
            (user_id, ship_name, ownership_type, manufacturer, role, source_name, source_url, image_url, notes, loaner_for, quantity, now, quantity),
        )
        self._connection.commit()

    async def delete_user_ship(self, user_id: int, ship_name: str) -> None:
        self._connection.execute(
            "DELETE FROM user_ships WHERE user_id = ? AND ship_name = ?",
            (user_id, ship_name),
        )
        self._connection.commit()

    async def delete_user_loaners_for_ship(self, user_id: int, ship_name: str) -> None:
        self._connection.execute(
            "DELETE FROM user_ships WHERE user_id = ? AND loaner_for = ?",
            (user_id, ship_name),
        )
        self._connection.commit()

    async def backfill_user_inventory_item_types(
        self, user_id: int, resolve: Callable[[str, str], str | None]
    ) -> None:
        candidates = self._connection.execute(
            """
            SELECT id, item_name, category
            FROM user_inventory_items
            WHERE user_id = ? AND TRIM(COALESCE(item_type, '')) = ''
                AND TRIM(COALESCE(category, '')) <> ''
            """,
            (user_id,),
        ).fetchall()
        updates = [
            (item_type, user_id, item_id, name, category)
            for item_id, name, category in candidates
            if (item_type := resolve(name, category))
        ]
        if updates:
            with self._connection:
                self._connection.executemany(
                    """
                    UPDATE user_inventory_items SET item_type = ?
                    WHERE user_id = ? AND id = ? AND item_name = ? AND category = ?
                        AND TRIM(COALESCE(item_type, '')) = ''
                    """,
                    updates,
                )

    async def user_inventory_items(
        self,
        user_id: int,
        location: str | None = None,
        category: str | None = None,
        query: str | None = None,
        sort_by: str = "name",
        item_type: str | None = None,
        item_size: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        values: list[Any] = [user_id]
        if location:
            clauses.append("LOWER(TRIM(location)) = LOWER(TRIM(?))")
            values.append(location)
        if category:
            clauses.append("LOWER(TRIM(category)) = LOWER(TRIM(?))")
            values.append(category)
        if item_type:
            item_type_column = (
                _INVENTORY_ITEM_TYPE_SQL if item_type.strip().lower() in {"attachments", "core"} else "item_type"
            )
            clauses.append(f"LOWER(TRIM({item_type_column})) = LOWER(TRIM(?))")
            values.append(item_type)
        if item_size:
            clauses.append("LOWER(TRIM(item_size)) = LOWER(TRIM(?))")
            values.append(item_size)
        if query:
            clauses.append(
                "(LOWER(COALESCE(item_name, '')) LIKE LOWER(?) "
                "OR LOWER(COALESCE(notes, '')) LIKE LOWER(?))"
            )
            pattern = f"%{query}%"
            values.extend([pattern, pattern])

        order_by = {
            "location": "location COLLATE NOCASE, category COLLATE NOCASE, item_name COLLATE NOCASE",
            "category": "category COLLATE NOCASE, item_name COLLATE NOCASE, location COLLATE NOCASE",
            "quantity": "quantity DESC, item_name COLLATE NOCASE",
            "updated": "updated_at DESC, item_name COLLATE NOCASE",
            "name": "item_name COLLATE NOCASE, location COLLATE NOCASE",
        }.get(sort_by, "item_name COLLATE NOCASE, location COLLATE NOCASE")

        rows = self._connection.execute(
            f"""
            SELECT id, item_name, category, location, quantity, quality,
                   {_INVENTORY_ITEM_TYPE_SQL} AS display_item_type, item_size, volume_scu, notes, updated_at
            FROM user_inventory_items
            WHERE {" AND ".join(clauses)}
            ORDER BY {order_by}
            """,
            values,
        ).fetchall()
        return [
            {
                "id": row[0],
                "name": row[1],
                "category": row[2],
                "location": row[3],
                "quantity": row[4],
                "quality": row[5],
                "item_type": row[6],
                "item_size": row[7],
                "volume_scu": row[8],
                "notes": row[9],
                "updated_at": row[10],
            }
            for row in rows
        ]

    async def save_user_inventory_item(
        self,
        user_id: int,
        item_name: str,
        category: str | None,
        location: str,
        quantity: float,
        quality: float | None = None,
        item_type: str | None = None,
        item_size: str | None = None,
        volume_scu: float | None = None,
        notes: str | None = None,
    ) -> int:
        now = int(time.time())
        cursor = self._connection.execute(
            """
            INSERT INTO user_inventory_items (
                user_id, item_name, category, location, quantity, quality, item_type, item_size, volume_scu, notes, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, item_name, category, location, quantity, quality, item_type, item_size, volume_scu, notes, now),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def update_user_inventory_item(
        self,
        user_id: int,
        item_id: int,
        item_name: str,
        category: str | None,
        location: str,
        quantity: float,
        quality: float | None = None,
        item_type: str | None = None,
        item_size: str | None = None,
        volume_scu: float | None = None,
        notes: str | None = None,
    ) -> bool:
        now = int(time.time())
        cursor = self._connection.execute(
            """
            UPDATE user_inventory_items
            SET item_name = ?, category = ?, location = ?, quantity = ?, quality = ?, item_type = ?, item_size = ?, volume_scu = ?,
                notes = ?, updated_at = ?
            WHERE user_id = ? AND id = ?
            """,
            (item_name, category, location, quantity, quality, item_type, item_size, volume_scu, notes, now, user_id, item_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    async def merge_user_inventory_duplicates(self, user_id: int) -> int:
        rows = self._connection.execute(
            """
            SELECT id, item_name, category, location, quantity, quality, item_type, item_size, volume_scu, notes
            FROM user_inventory_items
            WHERE user_id = ?
            ORDER BY updated_at DESC, id ASC
            """,
            (user_id,),
        ).fetchall()
        groups: dict[tuple[str, str], list[Any]] = {}
        for row in rows:
            key = (self._inventory_merge_key(row[1]), self._inventory_merge_key(row[3]))
            if not key[0] or not key[1]:
                continue
            groups.setdefault(key, []).append(row)

        removed = 0
        now = int(time.time())
        for group in groups.values():
            if len(group) < 2:
                continue
            keeper = group[0]
            duplicates = group[1:]
            quantity = sum(float(row[4] or 0) for row in group)
            quality = next((row[5] for row in group if row[5] is not None), None)
            category = next((row[2] for row in group if row[2]), None)
            item_type = next((row[6] for row in group if row[6]), None)
            item_size = next((row[7] for row in group if row[7]), None)
            volume_scu = next((row[8] for row in group if row[8] is not None), None)
            notes = self._merge_inventory_notes(row[9] for row in group)
            self._connection.execute(
                """
                UPDATE user_inventory_items
                SET category = ?, quantity = ?, quality = ?, item_type = ?, item_size = ?, volume_scu = ?, notes = ?, updated_at = ?
                WHERE user_id = ? AND id = ?
                """,
                (category, quantity, quality, item_type, item_size, volume_scu, notes, now, user_id, keeper[0]),
            )
            duplicate_ids = [row[0] for row in duplicates]
            placeholders = ",".join("?" for _ in duplicate_ids)
            self._connection.execute(
                f"DELETE FROM user_inventory_items WHERE user_id = ? AND id IN ({placeholders})",
                [user_id, *duplicate_ids],
            )
            removed += len(duplicate_ids)
        self._connection.commit()
        return removed

    def _inventory_merge_key(self, value: str | None) -> str:
        return " ".join("".join(char.lower() if char.isalnum() else " " for char in str(value or "")).split())

    def _merge_inventory_notes(self, values) -> str | None:
        notes: list[str] = []
        seen: set[str] = set()
        for value in values:
            for line in str(value or "").splitlines():
                cleaned = line.strip()
                if not cleaned or cleaned in seen:
                    continue
                seen.add(cleaned)
                notes.append(cleaned)
        return "\n".join(notes) if notes else None

    async def transfer_user_inventory_item(self, user_id: int, item_id: int, location: str) -> bool:
        cursor = self._connection.execute(
            """
            UPDATE user_inventory_items
            SET location = ?, updated_at = ?
            WHERE user_id = ? AND id = ?
            """,
            (location, int(time.time()), user_id, item_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    async def delete_user_inventory_item(self, user_id: int, item_id: int) -> bool:
        cursor = self._connection.execute(
            "DELETE FROM user_inventory_items WHERE user_id = ? AND id = ?",
            (user_id, item_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    async def clear_user_inventory_items(self, user_id: int, location: str | None = None) -> int:
        if location:
            cursor = self._connection.execute(
                """
                DELETE FROM user_inventory_items
                WHERE user_id = ? AND LOWER(TRIM(location)) = LOWER(TRIM(?))
                """,
                (user_id, location),
            )
        else:
            cursor = self._connection.execute(
                "DELETE FROM user_inventory_items WHERE user_id = ?",
                (user_id,),
            )
        self._connection.commit()
        return cursor.rowcount

    async def user_inventory_facets(self, user_id: int) -> dict[str, list[str]]:
        def values_for(column: str) -> list[str]:
            value = _INVENTORY_ITEM_TYPE_SQL if column == "item_type" else column
            rows = self._connection.execute(
                f"""
                SELECT DISTINCT {value} AS facet
                FROM user_inventory_items
                WHERE user_id = ? AND {column} IS NOT NULL AND TRIM({column}) != ''
                ORDER BY facet COLLATE NOCASE
                """,
                (user_id,),
            ).fetchall()
            return [row[0] for row in rows]

        return {
            "locations": values_for("location"),
            "categories": values_for("category"),
            "item_types": values_for("item_type"),
            "item_sizes": values_for("item_size"),
        }

    async def item_catalog_rows(self) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT item_uuid, stable_id, item_name, normalized_name, category, item_type,
                   company_name, item_size, source_url, source_name, game_version,
                   source_updated_at, class_name, is_lootable, verified_at
            FROM item_catalog
            ORDER BY item_name COLLATE NOCASE
            """
        ).fetchall()
        columns = (
            "item_uuid", "stable_id", "item_name", "normalized_name", "category", "item_type",
            "company_name", "item_size", "source_url", "source_name", "game_version",
            "source_updated_at", "class_name", "is_lootable", "verified_at",
        )
        return [dict(zip(columns, row)) for row in rows]

    async def item_catalog_metadata(self) -> dict[str, Any]:
        rows = self._connection.execute(
            "SELECT metadata_key, metadata_value FROM item_catalog_metadata"
        ).fetchall()
        metadata: dict[str, Any] = {}
        for key, value in rows:
            try:
                metadata[key] = json.loads(value)
            except (TypeError, json.JSONDecodeError):
                metadata[key] = value
        return metadata

    async def set_item_catalog_metadata(self, values: dict[str, Any]) -> None:
        self._connection.executemany(
            """
            INSERT INTO item_catalog_metadata (metadata_key, metadata_value)
            VALUES (?, ?)
            ON CONFLICT(metadata_key) DO UPDATE SET metadata_value = excluded.metadata_value
            """,
            [(str(key), json.dumps(value)) for key, value in values.items()],
        )
        self._connection.commit()

    async def replace_item_catalog(
        self,
        rows: list[dict[str, Any]],
        metadata: dict[str, Any],
    ) -> None:
        required = {"item_uuid", "stable_id", "item_name", "normalized_name", "source_url"}
        if not rows or any(not required.issubset(row) for row in rows):
            raise ValueError("Item catalog replacement is empty or missing required fields.")
        now = int(time.time())
        values = [
            (
                row["item_uuid"], row["stable_id"], row["item_name"], row["normalized_name"],
                row.get("category"), row.get("item_type"), row.get("company_name"),
                row.get("item_size"), row["source_url"], row.get("source_name") or "Star Citizen Wiki",
                row.get("game_version"), row.get("source_updated_at"), now,
                row.get("class_name"), 1 if row.get("is_lootable") else 0,
            )
            for row in rows
        ]

        with self._connection:
            self._connection.execute("DELETE FROM item_catalog")
            self._connection.executemany(
                """
                INSERT INTO item_catalog (
                    item_uuid, stable_id, item_name, normalized_name, category, item_type,
                    company_name, item_size, source_url, source_name, game_version,
                    source_updated_at, verified_at, class_name, is_lootable
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )
            self._connection.executemany(
                """
                INSERT INTO item_catalog_metadata (metadata_key, metadata_value)
                VALUES (?, ?)
                ON CONFLICT(metadata_key) DO UPDATE SET metadata_value = excluded.metadata_value
                """,
                [(str(key), json.dumps(value)) for key, value in metadata.items()],
            )

    async def user_refinery_orders(self, user_id: int) -> list[dict[str, Any]]:
        self._connection.execute(
            "UPDATE user_refinery_orders SET status = 'ready', updated_at = ? WHERE user_id = ? AND status = 'refining' AND completes_at <= ?",
            (int(time.time()), user_id, int(time.time())),
        )
        self._connection.commit()
        rows = self._connection.execute(
            """
            SELECT id, label, material, quantity, refinery, method, location, crew, notes,
                   completes_at, status, created_at, updated_at
            FROM user_refinery_orders
            WHERE user_id = ?
            ORDER BY CASE status WHEN 'refining' THEN 0 WHEN 'ready' THEN 1 ELSE 2 END,
                     completes_at ASC, id DESC
            """,
            (user_id,),
        ).fetchall()
        return [
            {
                "id": row[0], "label": row[1], "material": row[2], "quantity": row[3],
                "refinery": row[4], "method": row[5], "location": row[6], "crew": row[7],
                "notes": row[8], "completes_at": row[9], "status": row[10],
                "created_at": row[11], "updated_at": row[12],
            }
            for row in rows
        ]

    async def save_user_refinery_order(self, user_id: int, values: dict[str, Any]) -> int:
        now = int(time.time())
        cursor = self._connection.execute(
            """
            INSERT INTO user_refinery_orders (
                user_id, label, material, quantity, refinery, method, location, crew, notes,
                completes_at, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'refining', ?, ?)
            """,
            (
                user_id, values["label"], values.get("material"), values.get("quantity"),
                values.get("refinery"), values.get("method"), values.get("location"),
                values.get("crew"), values.get("notes"), values["completes_at"], now, now,
            ),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    async def update_user_refinery_order_status(self, user_id: int, order_id: int, status: str) -> bool:
        cursor = self._connection.execute(
            "UPDATE user_refinery_orders SET status = ?, updated_at = ? WHERE user_id = ? AND id = ?",
            (status, int(time.time()), user_id, order_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    async def delete_user_refinery_order(self, user_id: int, order_id: int) -> bool:
        cursor = self._connection.execute(
            "DELETE FROM user_refinery_orders WHERE user_id = ? AND id = ?",
            (user_id, order_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    async def discord_ticket_statuses(self, thread_ids: list[int]) -> dict[int, str]:
        if not thread_ids:
            return {}
        placeholders = ",".join("?" for _ in thread_ids)
        rows = self._connection.execute(
            f"SELECT thread_id, status FROM discord_ticket_statuses WHERE thread_id IN ({placeholders})",
            thread_ids,
        ).fetchall()
        return {int(thread_id): str(status) for thread_id, status in rows}

    async def set_discord_ticket_status(
        self, thread_id: int, guild_id: int, status: str, updated_by: int
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO discord_ticket_statuses (thread_id, guild_id, status, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                guild_id = excluded.guild_id,
                status = excluded.status,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (thread_id, guild_id, status, updated_by, int(time.time())),
        )
        self._connection.commit()

    async def save_trade_store(self, values: dict[str, Any]) -> None:
        now = int(time.time())
        self._connection.execute(
            """
            INSERT INTO trade_store_listings (
                thread_id, message_id, owner_id, guild_id, store_name, description, sheet_url, source_type,
                location, availability, content_hash, last_synced_at, last_error,
                active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                message_id = excluded.message_id,
                owner_id = excluded.owner_id,
                guild_id = excluded.guild_id,
                store_name = excluded.store_name,
                description = excluded.description,
                sheet_url = excluded.sheet_url,
                source_type = excluded.source_type,
                location = excluded.location,
                availability = excluded.availability,
                content_hash = excluded.content_hash,
                last_synced_at = excluded.last_synced_at,
                last_error = excluded.last_error,
                active = 1,
                updated_at = excluded.updated_at
            """,
            (
                values["thread_id"], values["message_id"], values["owner_id"], values.get("guild_id"),
                values["store_name"], values["description"], values["sheet_url"], values.get("source_type", "google_sheet"),
                values.get("location"), values.get("availability"), values.get("content_hash"),
                values.get("last_synced_at"), values.get("last_error"), now, now,
            ),
        )
        self._connection.commit()

    async def trade_stores(
        self, owner_id: int | None = None, guild_id: int | None = None, include_legacy: bool = False,
    ) -> list[dict[str, Any]]:
        where = "WHERE active = 1"
        parameters: tuple[Any, ...] = ()
        if owner_id is not None:
            where += " AND owner_id = ?"
            parameters = (owner_id,)
        if guild_id is not None:
            where += " AND (guild_id = ? OR guild_id IS NULL)" if include_legacy else " AND guild_id = ?"
            parameters = (*parameters, guild_id)
        rows = self._connection.execute(
            f"""
            SELECT thread_id, message_id, owner_id, guild_id, store_name, description, sheet_url, source_type,
                   location, availability, content_hash, last_synced_at, last_error,
                   active, created_at, updated_at
            FROM trade_store_listings
            {where}
            ORDER BY updated_at DESC
            """,
            parameters,
        ).fetchall()
        keys = (
            "thread_id", "message_id", "owner_id", "guild_id", "store_name", "description", "sheet_url", "source_type",
            "location", "availability", "content_hash", "last_synced_at", "last_error",
            "active", "created_at", "updated_at",
        )
        return [dict(zip(keys, row)) for row in rows]

    async def trade_store(self, thread_id: int) -> dict[str, Any] | None:
        stores = await self.trade_stores()
        return next((store for store in stores if int(store["thread_id"]) == int(thread_id)), None)

    async def update_trade_store_sync(
        self,
        thread_id: int,
        *,
        content_hash: str | None,
        last_synced_at: int | None,
        last_error: str | None,
        active: bool = True,
    ) -> None:
        self._connection.execute(
            """
            UPDATE trade_store_listings
            SET content_hash = ?, last_synced_at = ?, last_error = ?, active = ?, updated_at = ?
            WHERE thread_id = ?
            """,
            (content_hash, last_synced_at, last_error, int(active), int(time.time()), thread_id),
        )
        self._connection.commit()

    async def record_discord_message_activity(self, guild_id: int, user_id: int, at: int | None = None) -> None:
        timestamp = int(at or time.time())
        moment = datetime.fromtimestamp(timestamp, timezone.utc)
        month, day = moment.strftime("%Y-%m"), moment.strftime("%Y-%m-%d")
        row = self._connection.execute(
            "SELECT active_days_json FROM discord_monthly_activity WHERE guild_id = ? AND user_id = ? AND activity_month = ?",
            (guild_id, user_id, month),
        ).fetchone()
        active_days = set(json.loads(row[0])) if row else set()
        active_days.add(day)
        self._connection.execute(
            """
            INSERT INTO discord_monthly_activity
                (guild_id, user_id, activity_month, message_count, voice_seconds, active_days_json, updated_at)
            VALUES (?, ?, ?, 1, 0, ?, ?)
            ON CONFLICT(guild_id, user_id, activity_month) DO UPDATE SET
                message_count = discord_monthly_activity.message_count + 1,
                active_days_json = excluded.active_days_json,
                updated_at = excluded.updated_at
            """,
            (guild_id, user_id, month, json.dumps(sorted(active_days)), timestamp),
        )
        self._connection.commit()

    async def clear_discord_voice_sessions(self, guild_id: int) -> None:
        self._connection.execute("DELETE FROM discord_voice_sessions WHERE guild_id = ?", (guild_id,))
        self._connection.commit()

    async def start_discord_voice_session(self, guild_id: int, user_id: int, at: int | None = None) -> None:
        self._connection.execute(
            """INSERT INTO discord_voice_sessions (guild_id, user_id, joined_at) VALUES (?, ?, ?)
               ON CONFLICT(guild_id, user_id) DO NOTHING""",
            (guild_id, user_id, int(at or time.time())),
        )
        self._connection.commit()

    async def finish_discord_voice_session(self, guild_id: int, user_id: int, at: int | None = None) -> None:
        timestamp = int(at or time.time())
        row = self._connection.execute(
            "SELECT joined_at FROM discord_voice_sessions WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        self._connection.execute(
            "DELETE FROM discord_voice_sessions WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        if row:
            joined_at = min(int(row[0]), timestamp)
            moment = datetime.fromtimestamp(timestamp, timezone.utc)
            month, day = moment.strftime("%Y-%m"), moment.strftime("%Y-%m-%d")
            existing = self._connection.execute(
                "SELECT active_days_json FROM discord_monthly_activity WHERE guild_id = ? AND user_id = ? AND activity_month = ?",
                (guild_id, user_id, month),
            ).fetchone()
            active_days = set(json.loads(existing[0])) if existing else set()
            active_days.add(day)
            self._connection.execute(
                """
                INSERT INTO discord_monthly_activity
                    (guild_id, user_id, activity_month, message_count, voice_seconds, active_days_json, updated_at)
                VALUES (?, ?, ?, 0, ?, ?, ?)
                ON CONFLICT(guild_id, user_id, activity_month) DO UPDATE SET
                    voice_seconds = discord_monthly_activity.voice_seconds + excluded.voice_seconds,
                    active_days_json = excluded.active_days_json,
                    updated_at = excluded.updated_at
                """,
                (guild_id, user_id, month, timestamp - joined_at, json.dumps(sorted(active_days)), timestamp),
            )
        self._connection.commit()

    async def discord_monthly_activity(self, guild_id: int, user_id: int, month: str | None = None) -> dict[str, int | str]:
        month = month or datetime.now(timezone.utc).strftime("%Y-%m")
        row = self._connection.execute(
            """SELECT message_count, voice_seconds, active_days_json FROM discord_monthly_activity
               WHERE guild_id = ? AND user_id = ? AND activity_month = ?""",
            (guild_id, user_id, month),
        ).fetchone()
        messages, voice_seconds, days = (int(row[0]), int(row[1]), len(json.loads(row[2]))) if row else (0, 0, 0)
        session = self._connection.execute(
            "SELECT joined_at FROM discord_voice_sessions WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        if session and month == datetime.now(timezone.utc).strftime("%Y-%m"):
            voice_seconds += max(0, int(time.time()) - int(session[0]))
        return {"month": month, "message_count": messages, "voice_seconds": voice_seconds, "active_days": days}

    async def save_reputation_progress(
        self, guild_id: int, user_id: int, giver: str, level: str, approved_by: int, at: int | None = None
    ) -> None:
        canonical_giver = canonical_reputation_giver(giver) or giver
        canonical_level = canonical_reputation_level(canonical_giver, level) or level
        self._connection.execute(
            """INSERT INTO reputation_progress (guild_id, user_id, giver, level, approved_by, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, giver) DO UPDATE SET
                   level = excluded.level, approved_by = excluded.approved_by, updated_at = excluded.updated_at""",
            (guild_id, user_id, canonical_giver, canonical_level, approved_by, int(at or time.time())),
        )
        self._connection.commit()

    async def reputation_progress(self, guild_id: int, user_id: int) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """SELECT giver, level, approved_by, updated_at FROM reputation_progress
               WHERE guild_id = ? AND user_id = ? ORDER BY giver COLLATE NOCASE""",
            (guild_id, user_id),
        ).fetchall()
        progress: dict[str, dict[str, Any]] = {}
        for row in rows:
            item = dict(zip(("giver", "level", "approved_by", "updated_at"), row))
            giver = canonical_reputation_giver(str(item["giver"])) or str(item["giver"])
            level = canonical_reputation_level(giver, str(item["level"])) or str(item["level"])
            item.update(giver=giver, level=level)
            previous = progress.get(giver.casefold())
            if previous is None or int(item["updated_at"]) >= int(previous["updated_at"]):
                progress[giver.casefold()] = item
        return sorted(progress.values(), key=lambda item: str(item["giver"]).casefold())

    async def close(self) -> None:
        self._connection.close()
