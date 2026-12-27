import asyncio
import difflib
import hashlib
import html
import json
import logging
import os
import queue
import re
import secrets
import threading
import traceback
import aiohttp
from io import BytesIO
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.shared import (
    CZ_TIMER_DEFINITIONS,
    CZ_TIMERS_CACHE_KEY,
    EXEC_OVERRIDE_CACHE_KEY,
    _has_mining_multi_separator,
    _mining_multi_search_terms,
    _mining_space_search_terms,
    _mining_term_signatures,
    _shared_mining_signatures,
    _unique_preserve_order,
    add_community_mining_location,
    remove_mining_location,
    apply_community_mining_locations,
    get_cz_dashboard_timers,
)
from src.ccu_planner import Planner, find_routes
from src.ccu_storage import CcuStore
from src.ccu_deals import planner_market
from src.cache import AUDIT_ACTION_TYPES, SCANNER_DIAGNOSTIC_RETENTION_SECONDS, SQLiteCache
from src.config import Settings
from src.malware import MalwareProtection, MalwareRejected, MalwareUnavailable
from src.guild_config import BOT_MODULES, default_module_settings, normalize_module_settings
from src.security import SlidingWindowLimiter, install_secret_redaction
from src.sources.base import ItemLocatorResult
from src.sources.citizen_updates import CitizenUpdatesSource
from src.sources.p4k_inventory import CATALOG_INVENTORY_ITEM_TYPES, P4KInventoryCatalog
from src.sources.registry import SourceRegistry, build_default_registry
from src.sources.warbonds import WarbondTrackerSource
from src.timers import (
    calculate_countdown_end_unix,
    calculate_cycle_start_from_phase,
    calculate_exec_hangar_status,
    fetch_exec_cycle_start_unix,
)
from src.web_auth import (
    OAUTH_PROVIDER_COOKIE_NAME,
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    build_discord_authorize_url,
    current_user_from_request,
    discord_auth_configured,
    encode_session,
    exchange_discord_code,
    fetch_web_user,
    human_verification_configured,
    oauth_state,
    sc_companion_auth_configured,
    session_secret,
    verify_human,
)


ROOT_DIR = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT_DIR / "web"
P4K_INVENTORY_CATALOG = P4KInventoryCatalog(ROOT_DIR / "data" / "p4k_inventory_snapshot.json")
COMMANDS_PATH = ROOT_DIR / "docs" / "commands.md"
SHIP_LOANERS = {
    "600i explorer": ["Cyclone"],
    "600i executive": ["Cyclone"],
    "890 jump": ["85x"],
    "arrastra": ["Anvil Arrow", "Argo MOLE", "MISC Prospector"],
    "rsi arrastra": ["Anvil Arrow", "Argo MOLE", "MISC Prospector"],
    "carrack": ["C8 Pisces", "URSA Rover"],
    "carrack expedition": ["C8 Pisces", "URSA Rover"],
    "carrack w c8x": ["C8X Pisces Expedition", "URSA Rover"],
    "carrack expedition w c8x": ["C8X Pisces Expedition", "URSA Rover"],
    "centurion": ["Aurora MR"],
    "constellation andromeda": ["P-52 Merlin"],
    "constellation aquila": ["P-52 Merlin", "URSA Rover"],
    "constellation phoenix": ["P-72 Archimedes", "Lynx Rover"],
    "constellation phoenix emerald": ["P-72 Archimedes", "Lynx Rover"],
    "crucible": ["Constellation Andromeda"],
    "csv sm": ["Aurora MR"],
    "cyclone": ["Aurora MR"],
    "cyclone aa": ["Aurora MR"],
    "cyclone mt": ["Aurora MR"],
    "cyclone rc": ["Aurora MR"],
    "cyclone rn": ["Aurora MR"],
    "cyclone tr": ["Aurora MR"],
    "dragonfly": ["Aurora MR"],
    "e1 spirit": ["A1 Spirit"],
    "endeavor": ["Starfarer", "Cutlass Red"],
    "expanse": ["Prospector", "Reliant Kore"],
    "fury": ["Aurora MR"],
    "fury lx": ["Aurora MR"],
    "fury mx": ["Aurora MR"],
    "g12": ["Lynx"],
    "g12 a": ["Lynx"],
    "g12 r": ["Lynx"],
    "galaxy": ["Anvil Carrack"],
    "rsi galaxy": ["Anvil Carrack"],
    "genesis starliner": ["Hercules C2"],
    "hull d": ["Hull C", "Hercules C2"],
    "hull e": ["Hull C", "Hercules C2"],
    "idris m": ["F7C-M Super Hornet", "MPUV Passenger"],
    "idris p": ["F7C-M Super Hornet", "MPUV Passenger"],
    "javelin": ["Idris-P", "MPUV Cargo"],
    "kraken": ["Polaris", "Ironclad Assault", "Buccaneer"],
    "kraken privateer": ["Polaris", "Ironclad", "Buccaneer"],
    "liberator": ["Ironclad Assault", "F7C-M Super Hornet"],
    "legionnaire": ["Vanguard Hoplite"],
    "lynx": ["Aurora MR"],
    "mantis": ["Aurora LN"],
    "merchantman": ["Hull C", "Defender", "Hercules C2"],
    "banu merchantman": ["Hull C", "Defender", "Hercules C2"],
    "mole": ["Prospector"],
    "mpuv tractor": ["Aurora MR"],
    "mxc": ["Aurora MR"],
    "mule": ["Aurora MR"],
    "nautilus": ["Polaris", "Avenger Titan"],
    "nova": ["Aurora MR"],
    "nox": ["Aurora MR"],
    "odin": ["Idris-P"],
    "odyssey": ["Carrack", "Reliant Kore"],
    "orion": ["Prospector", "Mole"],
    "pioneer": ["Caterpillar", "Nomad"],
    "pitbull": ["Aurora MR"],
    "pulse": ["Aurora MR"],
    "pulse lx": ["Aurora MR"],
    "railen": ["Hercules C2", "Syulen"],
    "ranger cv": ["Cyclone"],
    "ranger rc": ["Cyclone RC"],
    "ranger tr": ["Cyclone TR"],
    "redeemer": ["Arrow"],
    "srv": ["Aurora LN"],
    "storm": ["Aurora MR"],
    "storm aa": ["Aurora MR"],
    "storm variants": ["Aurora MR"],
    "stv": ["Aurora MR"],
    "utv": ["Aurora MR"],
    "vulcan": ["Starfarer"],
    "x1": ["Aurora MR"],
    "x1 force": ["Aurora MR"],
    "x1 velocity": ["Aurora MR"],
    "zeus mk ii mr": ["Zeus Mk II ES"],
}
RSI_IMPORT_HEALTH_KEY = "rsi-import-health:v1"
FEEDBACK_SYNC_LOCK = asyncio.Lock()
SHIP_DISPLAY_PREFIXES = (
    "Aegis ",
    "Anvil ",
    "Aopoa ",
    "Argo ",
    "Banu ",
    "Consolidated Outland ",
    "Crusader ",
    "Drake ",
    "Esperia ",
    "Gatac ",
    "Greycat ",
    "Kruger ",
    "MISC ",
    "Mirai ",
    "Origin ",
    "RSI ",
    "Tumbril ",
)


class AppState:
    malware: MalwareProtection
    settings: Settings
    cache: SQLiteCache
    sources: SourceRegistry
    updates: CitizenUpdatesSource
    warbonds: WarbondTrackerSource
    item_catalog_task: asyncio.Task | None
    warbond_task: asyncio.Task | None
    scanner_warmup_task: asyncio.Task | None
    scanner_diagnostics_cleanup_task: asyncio.Task | None
    scanner_gate: "InventoryScannerGate"
    request_limiter: SlidingWindowLimiter


class InventoryScannerGate:
    """Bound live OCR concurrency while keeping each admitted scan user-bound."""

    def __init__(self, worker_count: int = 2, capacity: int = 4) -> None:
        self.worker_count = max(1, worker_count)
        self.capacity = max(self.worker_count, capacity)
        self.per_user_capacity = min(2, self.worker_count)
        self._workers = asyncio.Semaphore(self.worker_count)
        self._state_lock = asyncio.Lock()
        self._admitted_users: dict[int, int] = {}

    @asynccontextmanager
    async def admit(self, user_id: int):
        scan_id = secrets.token_urlsafe(12)
        async with self._state_lock:
            if self._admitted_users.get(user_id, 0) >= self.per_user_capacity:
                raise HTTPException(
                    status_code=409,
                    detail="This account already has the maximum number of inventory scans in progress.",
                )
            if sum(self._admitted_users.values()) >= self.capacity:
                raise HTTPException(
                    status_code=429,
                    detail="The inventory scanner is busy. Try again in a few seconds.",
                    headers={"Retry-After": "2"},
                )
            self._admitted_users[user_id] = self._admitted_users.get(user_id, 0) + 1

        queued_at = time.perf_counter()
        try:
            async with self._workers:
                yield scan_id, round((time.perf_counter() - queued_at) * 1000)
        finally:
            async with self._state_lock:
                remaining = self._admitted_users.get(user_id, 1) - 1
                if remaining:
                    self._admitted_users[user_id] = remaining
                else:
                    self._admitted_users.pop(user_id, None)


class MiningCommunityRequest(BaseModel):
    material: str = Field(min_length=1)
    system: str = Field(min_length=1)
    location_type: str = Field(min_length=1)
    location: str = Field(min_length=1)
    reported_by: str = "Website"


class LootSightingRequest(BaseModel):
    item_name: str = Field(min_length=2, max_length=160)
    location: str = Field(min_length=2, max_length=300)
    celestial_body: str | None = Field(default=None, max_length=100)
    location_type: str | None = Field(default=None, max_length=100)
    game_version: str | None = Field(default=None, max_length=50)
    source_url: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=1000)


class RefineryOrderRequest(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    material: str | None = Field(default=None, max_length=120)
    quantity: float | None = Field(default=None, ge=0)
    refinery: str | None = Field(default=None, max_length=120)
    method: str | None = Field(default=None, max_length=120)
    location: str | None = Field(default=None, max_length=120)
    crew: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    completes_at: int = Field(gt=0)


class RefineryOrderStatusRequest(BaseModel):
    status: str


class ExecOverrideRequest(BaseModel):
    phase: str
    remaining_minutes: int = Field(gt=0)
    corrected_by: str = "Website"


class CZTimerRequest(BaseModel):
    timer: str
    started_minutes_ago: int = Field(default=0, ge=0)


class BlueprintOwnershipRequest(BaseModel):
    name: str = Field(min_length=1)
    category: str | None = None
    source_name: str | None = None
    source_url: str | None = None


class BlueprintTextImportRequest(BaseModel):
    text: str = Field(min_length=1)


class ShipOwnershipRequest(BaseModel):
    name: str = Field(min_length=1)
    ownership_type: str
    manufacturer: str | None = None
    role: str | None = None
    vehicle_type: str | None = None
    size: str | None = None
    status: str | None = None
    cargo_capacity: float | None = None
    source_name: str | None = None
    source_url: str | None = None
    image_url: str | None = None
    notes: str | None = None
    quantity: int | None = Field(default=None, ge=1, le=999)
    increment: bool = False


class RsiImportDiagnostics(BaseModel):
    connector_version: str = Field(min_length=1, max_length=20)
    parser_version: str = Field(min_length=1, max_length=40)
    page_count: int = Field(ge=0, le=25)
    scanned_pages: int = Field(ge=0, le=25)
    pledge_count: int = Field(ge=0, le=5000)
    typed_candidates: int = Field(ge=0, le=500)
    markup_fingerprint: str = Field(min_length=8, max_length=64)


class RsiPledgeImportRequest(BaseModel):
    pages: list[str] = Field(default_factory=list)
    candidates: list[str] = Field(default_factory=list)
    authoritative: bool = False
    diagnostics: RsiImportDiagnostics | None = None


class RsiImportDiagnosticReport(BaseModel):
    diagnostics: RsiImportDiagnostics
    outcome: str = Field(min_length=1, max_length=40)


class InventoryItemRequest(BaseModel):
    name: str = Field(min_length=1)
    category: str | None = None
    location: str = Field(min_length=1)
    quantity: int = Field(default=1, ge=0)
    quality: float | None = Field(default=None, ge=0)
    item_type: str | None = None
    item_size: str | None = None
    volume_scu: float | None = Field(default=None, ge=0)
    notes: str | None = None


class InventoryTransferRequest(BaseModel):
    location: str = Field(min_length=1)


class InventoryClearRequest(BaseModel):
    location: str | None = None


class InventoryTextImportRequest(BaseModel):
    text: str = Field(min_length=1)
    default_location: str | None = None
    default_category: str | None = None
    default_item_type: str | None = None
    scanner_mode: bool = False
    min_score: float = Field(default=0.72, ge=0, le=1)
    exclude_words: str | None = None


class LanguageMeasurementRequest(BaseModel):
    language: str = Field(min_length=2, max_length=3, pattern="^[A-Za-z]{2,3}$")


class GuildModuleRequest(BaseModel):
    enabled: bool = False
    channel_id: int | None = None
    resource_channel_id: int | None = None


class GuildBotSettingsRequest(BaseModel):
    modules: dict[str, GuildModuleRequest]
    channel_setup_mode: str = Field(default="manual", pattern="^(automatic|manual)$")


class GuildAdminAccessRequest(BaseModel):
    role_ids: list[int] = Field(max_length=25)
    revision: str | None = Field(max_length=64)


class GuildBotRemovalRequest(BaseModel):
    confirm_guild_id: int


class AwardSettingsRequest(BaseModel):
    enabled: bool
    manager_role_id: int | None = None
    announcement_channel_id: int | None = None
    auto_create_role: bool = False
    panel_channel_id: int | None = None


class ReputationSettingsRequest(BaseModel):
    enabled: bool
    reviewer_role_id: int | None = None
    auto_create_role: bool = False
    application_channel_id: int | None = None
    activity_channel_id: int | None = None
    submission_channel_id: int | None = None


class AwardDefinitionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    award_type: str = Field(pattern="^(tracker|custom)$")
    requirements: list[str] = Field(default_factory=list, max_length=20)
    role_color: str = Field(default="#D5A94E", pattern="^#[0-9A-Fa-f]{6}$")


class AwardDefinitionUpdateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    requirements: list[str] = Field(default_factory=list, max_length=20)
    active: bool = True
    role_color: str = Field(default="#D5A94E", pattern="^#[0-9A-Fa-f]{6}$")


class AwardReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")


class AwardGrantRequest(BaseModel):
    award_id: int
    member_id: int
    citation: str = Field(min_length=1, max_length=280)


class ReviewDecisionRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    queue: str = Field(default="global", pattern="^(global|loot)$")


class DiscordMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=2000)


class DiscordTicketStatusRequest(BaseModel):
    status: str = Field(pattern="^(open|in_progress|waiting|resolved)$")


async def _warm_inventory_scanner(sources: SourceRegistry) -> None:
    """Prepare OCR and catalog indexes without delaying web readiness."""
    warmup_started = time.perf_counter()
    try:
        await asyncio.to_thread(_initialize_rapid_ocr_pool)
        await asyncio.gather(*(
            asyncio.to_thread(_warm_rapid_title_ocr)
            for _ in range(_RAPID_TITLE_OCR_POOL_SIZE)
        ))
        from PIL import Image

        warm_frame = Image.new("RGB", (1280, 720), "black")
        warm_output = BytesIO()
        warm_frame.save(warm_output, format="PNG")
        warm_image_data = warm_output.getvalue()
        await asyncio.gather(*(
            asyncio.to_thread(
                _read_calibrated_inventory_title,
                warm_image_data,
                _DEFAULT_INVENTORY_TITLE_BOX,
            )
            for _ in range(_RAPID_TITLE_OCR_POOL_SIZE)
        ))
        await sources.lookup_inventory_items("inventory scanner warmup", limit=1)
        logging.getLogger("uvicorn.error").info(
            "Inventory scanner background warmup complete in %.3f seconds",
            time.perf_counter() - warmup_started,
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logging.getLogger("uvicorn.error").exception(
            "Inventory scanner background warmup failed"
        )


async def _database_storage_maintenance_loop(cache: SQLiteCache) -> None:
    """Bound transient database data and report storage pressure hourly."""
    while True:
        try:
            removed = await cache.purge_expired_data()
            removed_total = sum(removed.values())
            if removed_total:
                logging.getLogger("uvicorn.error").info(
                    "Purged %d expired database rows: %s", removed_total, removed
                )
            usage = await cache.storage_usage()
            limit = int(os.getenv("DATABASE_STORAGE_LIMIT_BYTES", "1073741824"))
            used = int(usage["total_bytes"])
            level = logging.WARNING if limit and used >= limit * 0.8 else logging.INFO
            logging.getLogger("uvicorn.error").log(
                level,
                "Database storage is %.1f%% full (%d/%d bytes); largest tables: %s",
                used * 100 / limit if limit else 0,
                used,
                limit,
                usage["largest_tables"],
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.getLogger("uvicorn.error").exception(
                "Could not purge expired inventory scanner diagnostics"
            )
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    startup_started = time.perf_counter()
    settings = Settings.from_env(require_discord_token=False)
    install_secret_redaction()
    cache = await SQLiteCache.create(settings.database_path)
    sources = await build_default_registry(settings, cache)
    updates = CitizenUpdatesSource(settings, cache)
    warbonds = WarbondTrackerSource(cache, settings.http_timeout_seconds)
    app.state.game_assist = AppState()
    app.state.game_assist.settings = settings
    app.state.game_assist.malware = MalwareProtection.from_env()
    await app.state.game_assist.malware.start()
    app.state.game_assist.cache = cache
    app.state.game_assist.sources = sources
    app.state.game_assist.updates = updates
    app.state.game_assist.warbonds = warbonds
    app.state.game_assist.scanner_gate = InventoryScannerGate(
        worker_count=1,
        capacity=int(os.getenv("INVENTORY_SCANNER_CAPACITY", "4")),
    )
    app.state.game_assist.request_limiter = SlidingWindowLimiter(
        settings.web_rate_limit_per_minute, 60
    )
    app.state.game_assist.item_catalog_task = asyncio.create_task(
        _item_catalog_maintenance_loop(sources),
        name="item-catalog-maintenance",
    )
    app.state.game_assist.warbond_task = asyncio.create_task(
        _warbond_maintenance_loop(warbonds),
        name="warbond-maintenance",
    )
    app.state.game_assist.scanner_warmup_task = asyncio.create_task(
        _warm_inventory_scanner(sources),
        name="inventory-scanner-warmup",
    )
    app.state.game_assist.storage_maintenance_task = asyncio.create_task(
        _database_storage_maintenance_loop(cache),
        name="database-storage-maintenance",
    )
    # Do not advertise the service as ready while the OCR engines are still
    # loading. A request that wins this startup race otherwise pays several
    # seconds of model initialization and holds one of the scarce scan slots.
    await app.state.game_assist.scanner_warmup_task
    logging.getLogger("uvicorn.error").info(
        "Web startup ready in %.3f seconds; inventory scanner warm",
        time.perf_counter() - startup_started,
    )
    try:
        yield
    finally:
        await app.state.game_assist.malware.close()
        app.state.game_assist.item_catalog_task.cancel()
        app.state.game_assist.warbond_task.cancel()
        app.state.game_assist.scanner_warmup_task.cancel()
        app.state.game_assist.storage_maintenance_task.cancel()
        with suppress(asyncio.CancelledError):
            await app.state.game_assist.item_catalog_task
        with suppress(asyncio.CancelledError):
            await app.state.game_assist.warbond_task
        with suppress(asyncio.CancelledError):
            await app.state.game_assist.scanner_warmup_task
        with suppress(asyncio.CancelledError):
            await app.state.game_assist.storage_maintenance_task
        await warbonds.close()
        await updates.close()
        await sources.close()
        await cache.close()


app = FastAPI(
    title="Game Assist Web",
    description="Website companion API for the Star Citizen Discord bot.",
    version="0.1.0",
    lifespan=lifespan,
)
_RAPID_OCR = None
_RAPID_OCR_LOCK = threading.Lock()
_RAPID_OCR_POOL_SIZE = 1
_RAPID_OCR_POOL: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=_RAPID_OCR_POOL_SIZE)
_RAPID_OCR_POOL_READY = False
_RAPID_TITLE_OCR_POOL_SIZE = 1
_RAPID_TITLE_OCR_POOL: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=_RAPID_TITLE_OCR_POOL_SIZE)
_RAPID_TITLE_OCR_POOL_READY = False
_DEFAULT_INVENTORY_TITLE_BOX = "0.300000,0.245000,0.380000,0.027500"
_INVENTORY_TITLE_FALLBACK_BOXES = (
    "0.300000,0.250000,0.380000,0.027500",
    "0.300000,0.205000,0.380000,0.027500",
    "0.300000,0.295000,0.380000,0.027500",
    "0.300000,0.340000,0.380000,0.027500",
    "0.300000,0.160000,0.380000,0.027500",
    "0.300000,0.385000,0.380000,0.027500",
    "0.300000,0.430000,0.380000,0.027500",
    "0.300000,0.475000,0.380000,0.027500",
    "0.300000,0.520000,0.380000,0.027500",
    "0.300000,0.565000,0.380000,0.027500",
    "0.300000,0.610000,0.380000,0.027500",
)
VISITOR_COOKIE_NAME = "sc_companion_visitor"
_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def security_controls(request: Request, call_next):
    """Apply browser, request-size, origin, and abuse protections in one place."""
    if hasattr(app.state, "game_assist"):
        settings = state().settings
        # Uvicorn resolves trusted proxy headers into request.client. Reading a raw
        # X-Forwarded-For value here would let clients rotate a spoofed rate-limit key.
        client_ip = request.client.host if request.client else "unknown"
        allowed, retry_after = state().request_limiter.allow(client_ip)
        if not allowed:
            return Response(status_code=429, headers={"Retry-After": str(retry_after)})

        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > settings.max_upload_bytes:
                    return Response(status_code=413)
            except ValueError:
                return Response(status_code=400)

        if request.method in _STATE_CHANGING_METHODS:
            origin = request.headers.get("origin", "").rstrip("/")
            fetch_site = request.headers.get("sec-fetch-site", "").lower()
            request_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
            trusted = {request_origin, *settings.trusted_origins}
            if fetch_site == "cross-site" or (origin and origin not in trusted):
                return Response(status_code=403)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'self'; frame-ancestors 'none'; object-src 'none'; "
        "img-src 'self' data: https://cdn.discordapp.com https:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self' https://challenges.cloudflare.com; "
        "frame-src https://challenges.cloudflare.com; connect-src 'self' https:"
    )
    if request.url.path.startswith(("/api/me", "/api/audit", "/auth/")):
        response.headers["Cache-Control"] = "no-store"
    return response


def state() -> AppState:
    return app.state.game_assist


async def _item_catalog_maintenance_loop(sources: SourceRegistry) -> None:
    while True:
        try:
            status = await sources.validate_item_catalog()
        except Exception:
            status = {"status": "unavailable"}
        retry_seconds = 5 * 60 if status.get("status") in {"empty", "unavailable"} else 6 * 60 * 60
        await asyncio.sleep(retry_seconds)


async def _warbond_maintenance_loop(warbonds: WarbondTrackerSource) -> None:
    while True:
        try:
            await planner_market(warbonds, warbonds._cache, force_refresh=True)
        except Exception:
            pass
        await asyncio.sleep(15 * 60)


@app.middleware("http")
async def track_website_visitors(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/assets/app.js", "/assets/styles.css"}:
        response.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
    is_page_visit = request.method == "GET" and request.url.path == "/"
    is_activity_ping = request.method == "POST" and request.url.path == "/api/activity"
    if (is_page_visit or is_activity_ping) and response.status_code < 400 and hasattr(app.state, "game_assist"):
        visitor_id = request.cookies.get(VISITOR_COOKIE_NAME, "")
        new_visitor = re.fullmatch(r"[a-f0-9]{32}", visitor_id) is None
        if new_visitor:
            visitor_id = secrets.token_hex(16)
        visitor_hash = hashlib.sha256(visitor_id.encode("ascii")).hexdigest()
        user = current_user_from_request(request, state().settings)
        try:
            if is_page_visit:
                await state().cache.record_website_visit(visitor_hash, user.id if user else None)
            await state().cache.touch_website_activity(visitor_hash, user.id if user else None)
        except Exception:
            pass
        if new_visitor:
            response.set_cookie(
                VISITOR_COOKIE_NAME,
                visitor_id,
                max_age=365 * 24 * 60 * 60,
                httponly=True,
                secure=request.url.scheme == "https",
                samesite="lax",
            )
    return response


@app.middleware("http")
async def audit_website_action(request: Request, call_next):
    metadata = _website_audit_metadata(request.method, request.url.path)
    response = None
    error_name = None
    error_message = None
    error_location = None
    try:
        response = await call_next(request)
        return response
    except Exception as error:
        error_name = type(error).__name__
        error_message = _safe_crash_message(str(error))
        frames = traceback.extract_tb(error.__traceback__)
        if frames:
            frame = frames[-1]
            error_location = f"{Path(frame.filename).name}:{frame.lineno} in {frame.name}"
        raise
    finally:
        explicit_success = (
            _website_has_explicit_audit(request.method, request.url.path)
            and response is not None
            and response.status_code < 400
        )
        should_record = error_name is not None or (metadata and not explicit_success)
        if should_record and hasattr(app.state, "game_assist"):
            action_type, title = ("crashes", "Website Crash") if error_name else metadata
            user = current_user_from_request(request, state().settings)
            fields = {
                "Source": "Website",
                "User": _website_audit_user(user),
                "Method": request.method,
                "Path": request.url.path,
                "Function": _website_audit_function(request),
                "Status": response.status_code if response is not None else 500,
                "Outcome": "Success" if response is not None and response.status_code < 400 else "Failed",
            }
            visitor = _website_audit_visitor(request)
            if visitor:
                fields["Visitor"] = visitor
            safe_query = _safe_audit_query(request)
            if safe_query:
                fields["Query"] = safe_query
            if error_name:
                fields["Error"] = error_name
                if error_message:
                    fields["Cause"] = error_message
                if error_location:
                    fields["Location"] = error_location
                fields["Revision"] = os.getenv("RENDER_GIT_COMMIT", "local")[:12]
            try:
                await state().cache.add_audit_event(title, fields, action_type)
            except Exception:
                pass


def _safe_crash_message(message: str) -> str:
    """Keep a useful admin-facing cause without persisting common secret values."""
    clean = re.sub(
        r"(?i)(token|secret|password|authorization|cookie)(\s*[=:]\s*)[^\s,;]+",
        r"\1\2[redacted]",
        message,
    )
    return clean[:500]


def _website_audit_metadata(method: str, path: str) -> tuple[str, str] | None:
    if method in {"HEAD", "OPTIONS"} or path in {
        "/api/health", "/api/me", "/api/activity", "/api/analytics/language",
    } or "/autocomplete/" in path:
        return None
    if path.endswith("/facets"):
        return None
    mappings = (
        ("/api/me/inventory", "inventory", "Website Inventory Action"),
        ("/api/me/blueprints", "blueprints", "Website Blueprint Collection Action"),
        ("/api/me/ships", "ships", "Website Hangar Action"),
        ("/api/ships", "ships", "Website Ship Search"),
        ("/api/mining", "mining", "Website Mining Action"),
        ("/api/commodities", "trade", "Website Commodity Search"),
        ("/api/trade", "trade", "Website Trade Route Search"),
        ("/api/blueprints", "blueprints", "Website Blueprint Search"),
        ("/api/missions/wikelo", "blueprints", "Website Wikelo Search"),
        ("/api/missions", "blueprints", "Website Mission Search"),
        ("/api/items", "items", "Website Item Search"),
        ("/api/loot/items", "items", "Website Lootable Item Search"),
        ("/api/exec", "timers", "Website Executive Timer Action"),
        ("/api/cz", "timers", "Website CZ Timer Action"),
        ("/api/commands", "commands", "Website Commands Viewed"),
        ("/api/updates", "updates", "Website Updates Viewed"),
        ("/api/audit", "audit", "Website Audit Viewed"),
        ("/api/lookup", "other", "Website General Lookup"),
        ("/auth/", "authentication", "Website Authentication Action"),
    )
    mapped = next(
        ((action_type, title) for prefix, action_type, title in mappings if path.startswith(prefix)),
        None,
    )
    if mapped:
        return mapped
    if path.startswith("/api/"):
        return "other", "Website Function Used"
    return None


def _website_has_explicit_audit(method: str, path: str) -> bool:
    return method != "GET" and (
        path == "/api/mining/community"
        or path == "/api/exec/override"
        or path.startswith("/api/cz/timers")
    )
def _website_audit_user(user: Any) -> str:
    if user is None:
        return "Anonymous"
    return f"{user.display_name or user.username} ({user.id})"


def _website_audit_visitor(request: Request) -> str | None:
    visitor_id = request.cookies.get(VISITOR_COOKIE_NAME, "")
    if re.fullmatch(r"[a-f0-9]{32}", visitor_id) is None:
        return None
    return hashlib.sha256(visitor_id.encode("ascii")).hexdigest()[:12]


def _website_audit_function(request: Request) -> str:
    route = request.scope.get("route")
    route_name = getattr(route, "name", None)
    return str(route_name or "unresolved")[:100]


def _safe_audit_query(request: Request) -> str:
    secret_names = {"code", "state", "token", "secret", "password"}
    values = [
        f"{key}={value}"
        for key, value in request.query_params.multi_items()
        if key.lower() not in secret_names
    ]
    return "&".join(values)[:500]


def require_change_admin(
    request: Request,
    x_admin_token: str | None = Header(default=None),
) -> None:
    user = current_user_from_request(request, state().settings)
    if user and user.can_manage_changes:
        return
    require_legacy_admin_token(x_admin_token)


async def require_bot_admin(
    request: Request,
    x_admin_token: str | None = Header(default=None),
) -> None:
    user = current_user_from_request(request, state().settings)
    if user and user.can_manage_admin:
        return
    # The primary Discord owner is always the service creator, even when an
    # explicit BOT_ADMIN role/user list or an older session says otherwise.
    if user and state().settings.discord_guild_id:
        guild = await _discord_bot_guild(state().settings.discord_guild_id)
        if guild and int(guild.get("owner_id") or 0) == user.id:
            return
    require_legacy_admin_token(x_admin_token)


def require_legacy_admin_token(x_admin_token: str | None = Header(default=None)) -> None:
    token = state().settings.web_admin_token
    if not token:
        raise HTTPException(status_code=401, detail="Discord login with the required permissions is needed.")
    if x_admin_token != token:
        raise HTTPException(status_code=401, detail="Discord login with the required permissions is needed.")


def require_user(request: Request):
    user = current_user_from_request(request, state().settings)
    if user is None:
        raise HTTPException(status_code=401, detail="Discord login is required.")
    return user


def encode(value: Any) -> Any:
    if is_dataclass(value):
        return encode(asdict(value))
    if isinstance(value, list):
        return [encode(item) for item in value]
    if isinstance(value, dict):
        return {str(key): encode(item) for key, item in value.items()}
    return value


def not_found(message: str) -> None:
    raise HTTPException(status_code=404, detail=message)


@app.get("/api/health")
async def health() -> dict[str, Any]:
    settings = state().settings
    catalog = await state().sources.item_catalog_status()
    database = await state().cache.storage_usage()
    storage_limit = int(os.getenv("DATABASE_STORAGE_LIMIT_BYTES", "1073741824"))
    database["limit_bytes"] = storage_limit
    database["used_percent"] = round(database["total_bytes"] * 100 / storage_limit, 1) if storage_limit else None
    database["storage_warning"] = bool(storage_limit and database["total_bytes"] >= storage_limit * 0.8)
    return {
        "status": "online",
        "revision": os.getenv("RENDER_GIT_COMMIT", "local")[:12],
        "malware_protection": state().malware.summary(),
        "discord_auth_enabled": sc_companion_auth_configured(settings) or discord_auth_configured(settings),
        "sc_companion_auth_enabled": sc_companion_auth_configured(settings),
        "inventory_scanner": {
            "workers": state().scanner_gate.worker_count,
            "capacity": state().scanner_gate.capacity,
            "p4k_catalog_items": P4K_INVENTORY_CATALOG.item_count,
            "p4k_catalog_version": P4K_INVENTORY_CATALOG.version,
        },
        "item_catalog": catalog,
        "database": database,
    }


@app.get("/api/me")
async def me(request: Request) -> dict[str, Any]:
    user = current_user_from_request(request, state().settings)
    if user is None:
        return {
            "authenticated": False,
            "discord_auth_enabled": sc_companion_auth_configured(state().settings) or discord_auth_configured(state().settings),
            "login_provider": "sc_companion" if sc_companion_auth_configured(state().settings) else "peep",
        }
    managed_guilds = await state().cache.user_managed_guilds(user.id)
    try:
        # OAuth guild membership is a discovery hint. A saved role policy is
        # always checked against the member's current Discord roles.
        bot_guilds = await _management_guild_list(user.id, managed_guilds, discover_owners=False) if managed_guilds else []
    except HTTPException:
        logging.warning("Could not check installed Discord servers while loading the user panel")
        bot_guilds = []
    can_manage_bot = bool(bot_guilds)
    can_manage_admin = user.can_manage_admin
    if not can_manage_admin and state().settings.discord_guild_id:
        guild = await _discord_bot_guild(state().settings.discord_guild_id)
        can_manage_admin = bool(guild and int(guild.get("owner_id") or 0) == user.id)
    return {
        "authenticated": True,
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "avatar_url": user.avatar_url,
        "roles": user.roles,
        "guild_permissions": user.guild_permissions,
        "can_manage_changes": user.can_manage_changes,
        "can_manage_admin": can_manage_admin,
        "can_manage_guilds": can_manage_bot,
        "can_manage_bot": can_manage_bot,
        "auth_provider": user.auth_provider,
        "can_connect_peep": can_manage_admin and user.auth_provider != "peep",
        "bot_invite_url": _bot_invite_url(),
    }


@app.get("/api/bot-stats")
async def public_bot_stats() -> dict[str, int]:
    stats = await state().cache.guild_installation_stats()
    return {"active_servers": stats["active_servers"]}


async def _managed_guild(user: Any, guild_id: int, *, allow_unconfigured: bool = False) -> dict[str, Any]:
    # This is the authorization boundary, not the login-time guild list.
    bot_guild = (await _verify_live_guild_manager(guild_id, user.id, allow_unconfigured=True)
                 if allow_unconfigured else await _verify_live_guild_manager(guild_id, user.id))
    guilds = await state().cache.user_managed_guilds(user.id)
    cached = next((item for item in guilds if item["id"] == guild_id), None)
    icon_hash = bot_guild.get("icon")
    return {
        "id": guild_id,
        "name": str(bot_guild.get("name") or (cached or {}).get("name") or "Discord Server"),
        "icon_url": (
            f"https://cdn.discordapp.com/icons/{guild_id}/{icon_hash}.png?size=128"
            if icon_hash else (cached or {}).get("icon_url")
        ),
        "is_owner": int(bot_guild.get("owner_id") or 0) == user.id,
        "manage_server": bot_guild.get("_sc_manage_server", False),
        "member_role_ids": bot_guild.get("_sc_member_role_ids", []),
    }


async def _discord_bot_guild(guild_id: int) -> dict[str, Any] | None:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as response:
            if response.status in {403, 404}:
                return None
            payload = await response.json()
            if response.status >= 400:
                raise HTTPException(status_code=503, detail="Discord server details are temporarily unavailable.")
            return payload


async def _discord_bot_guild_ids() -> set[int]:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    guild_ids: set[int] = set()
    after: int | None = None
    async with aiohttp.ClientSession(timeout=timeout) as session:
        while True:
            suffix = f"&after={after}" if after else ""
            async with session.get(
                f"https://discord.com/api/v10/users/@me/guilds?limit=200{suffix}", headers=headers
            ) as response:
                payload = await response.json()
                if response.status >= 400 or not isinstance(payload, list):
                    raise HTTPException(status_code=503, detail="Discord server availability is temporarily unavailable.")
            page_ids = [int(guild["id"]) for guild in payload if guild.get("id")]
            guild_ids.update(page_ids)
            if len(payload) < 200 or not page_ids:
                return guild_ids
            after = page_ids[-1]


async def _discord_guild_channels(guild_id: int) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/channels", headers=headers) as response:
            payload = await response.json()
            if response.status >= 400 or not isinstance(payload, list):
                raise HTTPException(status_code=503, detail="Discord channels are temporarily unavailable.")
            return [
                {
                    "id": int(channel["id"]),
                    "name": str(channel.get("name") or "channel"),
                    "type": int(channel.get("type", -1)),
                    "parent_id": int(channel["parent_id"]) if channel.get("parent_id") else None,
                }
                for channel in payload
                if int(channel.get("type", -1)) in {0, 4, 5, 15, 16}
            ]


async def _discord_guild_roles(guild_id: int) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers) as response:
            payload = await response.json()
            if response.status >= 400 or not isinstance(payload, list):
                raise HTTPException(status_code=503, detail="Discord roles are temporarily unavailable.")
    return [{"id": int(role["id"]), "name": str(role.get("name") or "role"),
             "managed": bool(role.get("managed")), "color": int(role.get("color") or 0),
             "permissions": str(role.get("permissions") or "0")} for role in payload]


async def _discord_guild_member(guild_id: int, member_id: int) -> dict[str, Any]:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/members/{member_id}", headers=headers
        ) as response:
            payload = await response.json()
            if response.status == 404:
                raise HTTPException(status_code=422, detail="That Discord member was not found in this server.")
            if response.status >= 400:
                raise HTTPException(status_code=503, detail="Discord member details are temporarily unavailable.")
    user = payload.get("user") or {}
    return {"id": int(user.get("id") or member_id),
            "name": str(payload.get("nick") or user.get("global_name") or user.get("username") or member_id)}


async def _send_award_announcement(channel_id: int | None, content: str) -> None:
    if not channel_id:
        return
    headers = {"Authorization": f"Bot {_public_bot_token()}", "Content-Type": "application/json"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"https://discord.com/api/v10/channels/{channel_id}/messages", headers=headers,
            json={"content": content[:2000], "allowed_mentions": {"parse": ["users"]}},
        ) as response:
            if response.status >= 400:
                raise HTTPException(status_code=502, detail="The award was saved, but its Discord announcement failed.")


async def _ensure_discord_award_role(guild_id: int, award_name: str,
                                     role_color: int | None = None, *, award_id: int | None = None) -> dict[str, Any]:
    roles = await _discord_guild_roles(guild_id)
    if award_id is not None and guild_id != state().settings.award_test_guild_id:
        key = f"guild:{guild_id}:award-role:{award_id}"
        saved = await state().cache.get(key)
        role = next((item for item in roles if saved and int(item["id"]) == int(saved)), None)
        if role is not None and (int(role["id"]) == guild_id or role["managed"] or int(role.get("permissions") or 0)):
            raise HTTPException(status_code=409, detail="The tracked award role now has server permissions or is managed; remove those permissions before using it for awards.")
        color = 14002510 if role_color is None else role_color
        if role is None:
            role = await _discord_api("POST", f"/guilds/{guild_id}/roles", bot_token=_public_bot_token(),
                json_payload={"name": award_name[:100], "permissions": "0", "color": color, "mentionable": True})
            await state().cache.set(key, int(role["id"]), 315360000)
        elif role["name"] != award_name[:100] or int(role.get("color") or 0) != color:
            role = await _discord_api("PATCH", f"/guilds/{guild_id}/roles/{role['id']}", bot_token=_public_bot_token(),
                json_payload={"name": award_name[:100], "color": color, "mentionable": True})
        return role
    role = next(
        (item for item in roles if item["name"].casefold() == award_name.casefold() and not item["managed"]),
        None,
    )
    if role is not None:
        if role_color is not None and int(role.get("color") or 0) != role_color:
            role = await _discord_api(
                "PATCH", f"/guilds/{guild_id}/roles/{role['id']}", bot_token=_public_bot_token(),
                json_payload={"color": role_color, "mentionable": True},
            )
        return role
    return await _discord_api(
        "POST", f"/guilds/{guild_id}/roles", bot_token=_public_bot_token(),
        json_payload={"name": award_name[:100], "color": 14002510 if role_color is None else role_color,
                      "mentionable": True},
    )


async def _assign_discord_award_role(guild_id: int, member_id: int, award_name: str,
                                     role_color: int | None = None, *, award_id: int | None = None) -> int:
    role = await (_ensure_discord_award_role(guild_id, award_name, role_color, award_id=award_id)
                  if award_id is not None else _ensure_discord_award_role(guild_id, award_name, role_color))
    await _discord_api(
        "PUT", f"/guilds/{guild_id}/members/{member_id}/roles/{role['id']}",
        bot_token=_public_bot_token(),
    )
    return int(role["id"])


async def _verify_live_guild_manager(guild_id: int, user_id: int, *, allow_unconfigured: bool = False) -> dict[str, Any]:
    headers = {"Authorization": f"Bot {_public_bot_token()}"}
    timeout = aiohttp.ClientTimeout(total=state().settings.http_timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}", headers=headers) as response:
            guild = await response.json()
            if response.status >= 400:
                raise HTTPException(status_code=409, detail="Invite the bot to this server before saving settings.")
        if int(guild.get("owner_id", 0)) == user_id:
            if (not allow_unconfigured and await state().cache.guild_admin_access(guild_id) is None
                    and await state().cache.guild_bot_settings(guild_id) is None):
                raise HTTPException(status_code=409, detail="Select SC Companion administrator roles in Bot Management on the website or with /setup in Discord first.")
            return {**guild, "_sc_manage_server": True, "_sc_member_role_ids": []}
        async with session.get(
            f"https://discord.com/api/v10/guilds/{guild_id}/members/{user_id}", headers=headers
        ) as response:
            member = await response.json()
            if response.status >= 400:
                raise HTTPException(status_code=403, detail="Your current server permissions could not be verified.")
        async with session.get(f"https://discord.com/api/v10/guilds/{guild_id}/roles", headers=headers) as response:
            roles = await response.json()
            if response.status >= 400 or not isinstance(roles, list):
                raise HTTPException(status_code=503, detail="Discord role permissions are temporarily unavailable.")
    role_ids = {guild_id, *(int(role_id) for role_id in member.get("roles", []))}
    permissions = 0
    ordinary_roles = set()
    for role in roles:
        role_id = int(role.get("id", 0))
        if role_id in role_ids:
            permissions |= int(role.get("permissions", "0"))
            if role_id != guild_id and not role.get("managed"):
                ordinary_roles.add(role_id)
    manage_server = bool(permissions & (0x8 | 0x20))
    policy = await state().cache.guild_admin_access(guild_id)
    if policy is not None:
        if not ordinary_roles.intersection(policy["role_ids"]):
            raise HTTPException(status_code=403, detail="You no longer hold one of this server's configured SC Companion administrator roles.")
    elif not manage_server:
        raise HTTPException(status_code=403, detail="You need Manage Server permission until this server selects SC Companion administrator roles.")
    elif not allow_unconfigured and await state().cache.guild_bot_settings(guild_id) is None:
        raise HTTPException(status_code=409, detail="Select SC Companion administrator roles in Bot Management on the website or with /setup in Discord first.")
    return {**guild, "_sc_manage_server": manage_server, "_sc_member_role_ids": sorted(ordinary_roles)}


def _bot_invite_url(guild_id: int | None = None) -> str:
    client_id = state().settings.public_discord_client_id or state().settings.discord_client_id
    if not client_id:
        return ""
    # View/send messages, embed links, attach files, read history, use commands,
    # manage messages/threads, and create public threads. Server owners retain
    # control and can grant additional channel-management access separately.
    permissions = 397821234192
    url = (
        "https://discord.com/oauth2/authorize"
        f"?client_id={client_id}&scope=bot%20applications.commands"
        f"&permissions={permissions}"
    )
    if guild_id is not None:
        url += f"&guild_id={guild_id}&disable_guild_select=true"
    return url


def _public_bot_token() -> str:
    """Use SC Companion for shared-server management while Peep retains website auth/support."""
    return state().settings.public_discord_token or state().settings.discord_token


def _snowflake(value: int | None) -> str | None:
    """Send Discord IDs as strings so browsers do not round their 64-bit values."""
    return str(value) if value is not None else None


_EXISTING_MODULE_ROUTES: dict[str, dict[str, str]] = {
    "ship_search": {"ship": "ship-search"},
    "mining_tools": {
        "mining": "mining-tools", "miningadd": "mining-tools", "miningsubtract": "mining-tools",
        "industry split": "industry-operations", "industry refinery": "industry-operations",
        "industry brief": "industry-operations",
    },
    "blueprints": {"blueprint": "blueprints-and-missions", "myblueprints": "blueprints-and-missions"},
    "missions_wikelo": {"mission": "blueprints-and-missions", "wikelo": "blueprints-and-missions"},
    "item_locator": {
        "item search": "item-locator", "loot search": "item-locator",
        "loot found": "item-locator", "loot report": "item-locator",
    },
    "inventory_search": {"inventory search": "inventory-search"},
    "trade_tools": {
        "commodity": "trade-tools", "trade routing": "trade-tools", "trade listing": "trade-tools",
        "trade store": "trade-tools", "trade store-refresh": "trade-tools",
    },
    "timers": {
        "exec": "executive-hangar-status", "execset": "executive-hangar-status",
        "execclear": "executive-hangar-status", "cztimer": "contested-zone-timers",
    },
}


def _discover_existing_routes(channels: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_name = {str(channel["name"]): channel for channel in channels}
    return {
        module_key: [
            {"command": command, "channel_id": _snowflake(by_name[channel_name]["id"]), "channel_name": channel_name}
            for command, channel_name in command_routes.items()
            if channel_name in by_name
        ]
        for module_key, command_routes in _EXISTING_MODULE_ROUTES.items()
    }


async def _management_guild_list(user_id: int, memberships: list[dict[str, Any]], *, discover_owners: bool = True) -> list[dict[str, Any]]:
    configured_guilds = []
    considered_ids: set[int] = set()
    bot_guild_ids = await _discord_bot_guild_ids()
    for guild in memberships:
        guild_id = guild["id"]
        if guild_id not in bot_guild_ids:
            continue
        considered_ids.add(guild_id)
        policy = await state().cache.guild_admin_access(guild_id)
        if policy is not None:
            # Even an OAuth Administrator cannot bypass explicit role selection.
            try:
                await _verify_live_guild_manager(guild_id, user_id)
            except HTTPException as error:
                if error.status_code not in (403, 409):
                    logging.warning("Could not verify SC Companion access for a guild")
                continue
        elif not (guild.get("owner") or int(guild.get("permissions", 0)) & (0x8 | 0x20)):
            continue
        configured_guilds.append({
            "id": _snowflake(guild_id), "name": guild["name"], "icon_url": guild["icon_url"], "bot_installed": True,
        })
    # Existing sessions may predate a new guild. Preserve owner discovery
    # without trusting a cached role or exposing other guild metadata.
    for guild_id in sorted(bot_guild_ids - considered_ids) if discover_owners else []:
        guild = await _discord_bot_guild(guild_id)
        if guild is None or int(guild.get("owner_id") or 0) != user_id:
            continue
        icon_hash = guild.get("icon")
        configured_guilds.append({
            "id": _snowflake(guild_id),
            "name": str(guild.get("name") or "Discord Server"),
            "icon_url": f"https://cdn.discordapp.com/icons/{guild_id}/{icon_hash}.png?size=128" if icon_hash else None,
            "bot_installed": True,
        })
    configured_guilds.sort(key=lambda item: item["name"].casefold())
    return configured_guilds


@app.get("/api/bot-management/guilds")
async def manageable_bot_guilds(user=Depends(require_user)) -> list[dict[str, Any]]:
    return await _management_guild_list(user.id, await state().cache.user_managed_guilds(user.id))


def _guild_admin_access_payload(guild: dict[str, Any], policy, roles: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "configured": policy is not None,
        "can_edit": bool(guild.get("is_owner") or (policy is None and guild.get("manage_server"))),
        "can_remove": bool(guild.get("is_owner")),
        "revision": policy["revision"] if policy is not None else None,
        "role_ids": [_snowflake(role_id) for role_id in (policy or {}).get("role_ids", [])],
        "created_role_id": _snowflake((policy or {}).get("created_role_id")),
        "roles": [{"id": _snowflake(role["id"]), "name": role["name"]} for role in roles
                  if not role["managed"] and int(role["id"]) != guild["id"]],
    }


@app.put("/api/bot-management/guilds/{guild_id}/admin-access")
async def save_guild_admin_access(guild_id: int, payload: GuildAdminAccessRequest,
                                  user=Depends(require_user)) -> dict[str, Any]:
    guild = await _managed_guild(user, guild_id, allow_unconfigured=True)
    cache = state().cache
    policy = await cache.guild_admin_access(guild_id)
    # Only the owner can modify an established policy; before initial setup,
    # current Discord server managers may bootstrap it, just as in /setup.
    if not (guild["is_owner"] or (policy is None and guild["manage_server"])):
        raise HTTPException(status_code=403, detail="Only the server owner can change saved bot administrator access.")
    if payload.revision != (policy or {}).get("revision"):
        raise HTTPException(status_code=409, detail="Administrator access changed. Refresh the server settings and try again.")
    roles = await _discord_guild_roles(guild_id)
    eligible = {int(role["id"]) for role in roles if not role["managed"] and int(role["id"]) != guild_id}
    selected = sorted(set(payload.role_ids))
    if not set(selected).issubset(eligible):
        raise HTTPException(status_code=422, detail="Select existing server roles, not @everyone, managed roles, or roles from another server.")
    if not await cache.save_guild_admin_access(guild_id, selected, (policy or {}).get("created_role_id"),
                                               user.id, payload.revision):
        raise HTTPException(status_code=409, detail="Administrator access changed. Refresh the server settings and try again.")
    return {"status": "saved", "role_ids": [_snowflake(role_id) for role_id in selected]}


@app.delete("/api/bot-management/guilds/{guild_id}/installation")
async def remove_guild_bot(guild_id: int, payload: GuildBotRemovalRequest,
                           user=Depends(require_user)) -> dict[str, Any]:
    if payload.confirm_guild_id != guild_id:
        raise HTTPException(status_code=422, detail="Confirm the selected server before removing SC Companion.")
    settings = state().settings
    # Never fall back to Peep's token for a destructive public-bot action.
    token = settings.public_discord_token
    if not token or token == settings.discord_token:
        raise HTTPException(status_code=503, detail="SC Companion removal is not configured.")
    guild = await _discord_bot_guild(guild_id)
    if guild is None:
        raise HTTPException(status_code=409, detail="SC Companion is not installed in this server.")
    if int(guild.get("owner_id") or 0) != user.id:
        raise HTTPException(status_code=403, detail="Only the Discord server owner can remove SC Companion.")
    cache = state().cache
    holder = secrets.token_hex(16)
    if not await cache.acquire_guild_setup_lease(guild_id, holder):
        raise HTTPException(status_code=409, detail="Bot setup is still running. Try again in a few seconds.")
    try:
        # Leave this guild as SC Companion, not the signed-in Discord user.
        # Discord channels and roles are never deleted by the website.
        await _discord_api("DELETE", f"/users/@me/guilds/{guild_id}", bot_token=token)
        # The bot's existing guild-remove event also performs this idempotent
        # cleanup. Do it here as well in case the worker is offline.
        try:
            await cache.record_guild_installation(guild_id, str(guild.get("name") or "Discord Server"),
                                                  guild.get("approximate_member_count"), active=False)
            await cache.purge_guild_data(guild_id)
        except Exception:
            logging.exception("SC Companion left guild %s, but server data cleanup failed", guild_id)
            return {"status": "removed", "cleanup_pending": True}
    finally:
        await cache.release_guild_setup_lease(guild_id, holder)
    return {"status": "removed"}


@app.get("/api/bot-management/guilds/{guild_id}")
async def guild_bot_configuration(guild_id: int, user=Depends(require_user)) -> dict[str, Any]:
    guild = await _managed_guild(user, guild_id, allow_unconfigured=True)
    bot_guild = await _discord_bot_guild(guild_id)
    stored = await state().cache.guild_bot_settings(guild_id)
    policy = await state().cache.guild_admin_access(guild_id)
    roles = await _discord_guild_roles(guild_id) if bot_guild is not None else []
    admin_access = _guild_admin_access_payload(guild, policy, roles)
    guild_summary = {"id": _snowflake(guild["id"]), "name": guild["name"], "icon_url": guild["icon_url"]}
    if policy is None and stored is None:
        # A fresh server can select its administrators on the site, but no
        # feature configuration is exposed until access has been saved.
        return {"guild": guild_summary, "bot_installed": bot_guild is not None,
                "invite_url": _bot_invite_url(guild_id), "admin_access": admin_access,
                "configuration_allowed": False}
    enabled_default = guild_id == state().settings.discord_guild_id and stored is None
    modules = normalize_module_settings(stored.get("modules") if stored else None, enabled_default=enabled_default)
    channels = await _discord_guild_channels(guild_id) if bot_guild is not None else []
    awards_available = bot_guild is not None
    testing_guild = guild_id == state().settings.award_test_guild_id
    development = (await state().cache.get(f"guild:{guild_id}:development-announcements") or {}) if awards_available and testing_guild else None
    if development is not None:
        detected = next((item for item in channels if item["name"] == "development-announcements" and item["type"] in {0, 5}), None)
        if not any(int(item["id"]) == development.get("channel_id") for item in channels):
            development["channel_id"] = int(detected["id"]) if detected else None
        development["channel_id"] = _snowflake(development.get("channel_id"))
        development["can_manage"] = bool(bot_guild and (str(bot_guild.get("owner_id")) == str(user.id) or user.id in state().settings.bot_admin_user_ids))
    award_settings = await state().cache.award_settings(guild_id) if awards_available else None
    award_channel_settings = (await state().cache.get(f"guild:{guild_id}:award-channel-settings") or {}) if awards_available else {}
    award_definitions = await state().cache.award_definitions(guild_id, active_only=False) if awards_available else []
    award_reports = await state().cache.pending_award_reports(guild_id, 50) if awards_available else []
    award_grants = await state().cache.award_grants(guild_id, 100) if awards_available else []
    reputation_settings = (await state().cache.get(f"guild:{guild_id}:reputation-settings") or {}) if awards_available else None
    if awards_available and testing_guild:
        channel_by_name = {item["name"]: int(item["id"]) for item in channels}
        award_channel_settings.setdefault("panel_channel_id", channel_by_name.get("award-panel"))
        reputation_settings.pop("guidelines_channel_id", None)
        reputation_settings.setdefault("submission_channel_id", channel_by_name.get("rep-review-queue"))
        reputation_settings.setdefault("application_channel_id", channel_by_name.get("rep-submissions"))
        reputation_settings.setdefault("activity_channel_id", channel_by_name.get("activity"))
        reputation_settings.pop("auto_verify", None)
    if bot_guild is not None and testing_guild:
        for award in award_definitions:
            try:
                await _ensure_discord_award_role(guild_id, award["name"], award["role_color"])
            except HTTPException:
                logging.warning("Could not synchronize Discord role for award %s in guild %s",
                                award["id"], guild_id)
    detected_routes = _discover_existing_routes(channels)
    if stored is None:
        for key, routes in detected_routes.items():
            if routes:
                modules[key]["enabled"] = True
                modules[key]["channel_id"] = int(routes[0]["channel_id"])
        marketplace = next((channel for channel in channels
                            if channel["id"] == state().settings.trading_forum_channel_id), None)
        if marketplace is None:
            marketplace = next((channel for channel in channels if channel["name"] in {"marketplace", "trading"}
                                and channel["type"] in {15, 16}), None)
        if marketplace is not None:
            modules["trade_tools"]["resource_channel_id"] = int(marketplace["id"])
    return {
        "guild": guild_summary,
        "admin_access": admin_access,
        "configuration_allowed": True,
        "bot_installed": bot_guild is not None,
        "invite_url": _bot_invite_url(guild_id),
        "configured": stored is not None,
        "channel_setup_mode": stored.get("channel_setup_mode", "manual") if stored else (
            "manual" if any(detected_routes.values()) else None
        ),
        "setup_source": "saved" if stored else ("detected" if any(detected_routes.values()) else "new"),
        "modules": [
            {
                "key": key,
                "label": definition["label"],
                "description": definition["description"],
                "commands": list(definition["commands"]),
                **modules[key],
                "channel_id": _snowflake(modules[key]["channel_id"]),
                "resource_channel_id": _snowflake(modules[key]["resource_channel_id"]),
                "detected_routes": detected_routes.get(key, []),
            }
            for key, definition in BOT_MODULES.items()
        ],
        "channels": [
            {
                **channel,
                "id": _snowflake(channel["id"]),
                "parent_id": _snowflake(channel.get("parent_id")),
            }
            for channel in channels
        ],
        "development_announcements": development,
        "awards_available": awards_available,
        "awards": {
            "settings": {
                **award_settings,
                "manager_role_id": _snowflake(award_settings.get("manager_role_id")),
                "announcement_channel_id": _snowflake(award_settings.get("announcement_channel_id")),
                "panel_channel_id": _snowflake(award_channel_settings.get("panel_channel_id")),
                "setup_error": await state().cache.get(f"guild:{guild_id}:award-setup-error"),
            } if award_settings else None,
            "definitions": award_definitions,
            "pending_reports": award_reports,
            "grants": award_grants,
            "roles": [{**role, "id": _snowflake(role["id"])} for role in roles if not role["managed"] and int(role["id"]) != guild_id],
        } if awards_available else None,
        "reputation": {
            **reputation_settings,
            "setup_error": await state().cache.get(f"guild:{guild_id}:reputation-setup-error"),
            "reviewer_role_id": _snowflake(reputation_settings.get("reviewer_role_id")),
            "submission_channel_id": _snowflake(reputation_settings.get("submission_channel_id")),
            "application_channel_id": _snowflake(reputation_settings.get("application_channel_id")),
            "activity_channel_id": _snowflake(reputation_settings.get("activity_channel_id")),
        } if reputation_settings is not None else None,
        "updated_at": stored.get("updated_at") if stored else None,
    }


@app.put("/api/bot-management/guilds/{guild_id}")
async def save_guild_bot_configuration(
    guild_id: int,
    payload: GuildBotSettingsRequest,
    user=Depends(require_user),
) -> dict[str, Any]:
    guild = await _managed_guild(user, guild_id)
    channels = await _discord_guild_channels(guild_id)
    channel_ids = {channel["id"] for channel in channels}
    command_channel_ids = {channel["id"] for channel in channels if channel["type"] in {0, 5}}
    unknown_modules = set(payload.modules).difference(BOT_MODULES)
    if unknown_modules:
        raise HTTPException(status_code=422, detail="One or more bot modules are not recognized.")
    modules = normalize_module_settings(
        {key: value.model_dump() for key, value in payload.modules.items()},
        enabled_default=False,
    )
    if payload.channel_setup_mode == "automatic":
        for item in modules.values():
            item["channel_id"] = None
            item["resource_channel_id"] = None
    if any(
        channel_id and channel_id not in channel_ids
        for item in modules.values()
        for channel_id in (item["channel_id"], item["resource_channel_id"])
    ):
        raise HTTPException(status_code=422, detail="One or more selected channels are unavailable.")
    if any(item["channel_id"] and item["channel_id"] not in command_channel_ids for item in modules.values()):
        raise HTTPException(status_code=422, detail="Command destinations must be Discord text channels.")
    forum_ids = {channel["id"] for channel in channels if channel["type"] in {15, 16}}
    trade_forum_id = modules["trade_tools"]["resource_channel_id"]
    if trade_forum_id and trade_forum_id not in forum_ids:
        raise HTTPException(status_code=422, detail="The marketplace destination must be a Discord forum channel.")
    await state().cache.save_guild_bot_settings(
        guild_id, guild["name"], modules, user.id, payload.channel_setup_mode
    )
    await state().cache.request_public_discord_setup(guild_id)
    await state().cache.add_audit_event(
        "Bot Configuration Updated",
        {"Server": guild["name"], "Server ID": str(guild_id), "Updated By": user.username},
    )
    return {"status": "saved", "guild_id": guild_id, "modules": modules,
            "channel_setup_mode": payload.channel_setup_mode}


async def _award_dashboard_manager(guild_id: int, user: Any) -> dict[str, Any]:
    guild = await _managed_guild(user, guild_id)
    return guild


async def _award_operation_manager(guild_id: int, user: Any) -> dict[str, Any]:
    guild = await _award_dashboard_manager(guild_id, user)
    if guild.get("is_owner") or guild.get("manage_server"):
        return guild
    settings = await state().cache.award_settings(guild_id)
    if settings.get("manager_role_id") in guild.get("member_role_ids", []):
        return guild
    raise HTTPException(status_code=403, detail="Managing award definitions, reviews or grants also requires the Award Manager role.")


def _clean_award_requirements(requirements: list[str], award_type: str) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in requirements:
        value = str(raw).strip()
        if not value or len(value) > 100:
            raise HTTPException(status_code=422, detail="Each requirement must be 1-100 characters.")
        if value.casefold() not in seen:
            cleaned.append(value)
            seen.add(value.casefold())
    if award_type == "tracker" and not cleaned:
        raise HTTPException(status_code=422, detail="Tracked awards need at least one task or contract.")
    if award_type == "custom" and cleaned:
        raise HTTPException(status_code=422, detail="Custom awards cannot have tracker requirements.")
    return cleaned


@app.post("/api/bot-management/guilds/{guild_id}/development-announcements/setup")
async def setup_development_dashboard(guild_id: int, user=Depends(require_user)) -> dict[str, Any]:
    if guild_id != state().settings.award_test_guild_id:
        raise HTTPException(status_code=404, detail="Development announcements are limited to the testing Discord.")
    await _managed_guild(user, guild_id)
    guild = await _discord_bot_guild(guild_id)
    if not guild:
        raise HTTPException(status_code=409, detail="SC Companion is not installed in this server.")
    if str(guild.get("owner_id")) != str(user.id) and user.id not in state().settings.bot_admin_user_ids:
        raise HTTPException(status_code=403, detail="Only the testing-server owner or a configured bot admin can manage announcements.")
    key = f"guild:{guild_id}:development-announcements"
    settings = await state().cache.get(key) or {}
    settings.update(requested=True, error=None)
    await state().cache.set(key, settings, 315360000)
    await state().cache.request_public_discord_setup(guild_id)
    return {"status": "queued"}


@app.put("/api/bot-management/guilds/{guild_id}/awards/settings")
async def save_award_dashboard_settings(guild_id: int, payload: AwardSettingsRequest,
                                        user=Depends(require_user)) -> dict[str, Any]:
    await _award_dashboard_manager(guild_id, user)
    roles = await _discord_guild_roles(guild_id)
    valid_roles = {role["id"] for role in roles if not role["managed"] and int(role["id"]) != guild_id}
    manager_role_id = payload.manager_role_id
    if payload.auto_create_role:
        role = next((item for item in roles
                     if item["name"].casefold() == "award manager" and not item["managed"] and int(item["id"]) != guild_id), None)
        if role is None:
            role = await _discord_api(
                "POST", f"/guilds/{guild_id}/roles", bot_token=_public_bot_token(),
                json_payload={"name": "Award Manager", "mentionable": True},
            )
        manager_role_id = int(role["id"])
    channels = await _discord_guild_channels(guild_id)
    valid_channels = {channel["id"] for channel in channels if channel["type"] in {0, 5}}
    if manager_role_id is not None and manager_role_id not in valid_roles and not payload.auto_create_role:
        raise HTTPException(status_code=422, detail="The selected award-manager role is unavailable.")
    if payload.announcement_channel_id is not None and payload.announcement_channel_id not in valid_channels:
        raise HTTPException(status_code=422, detail="The selected announcement channel is unavailable.")
    if "panel_channel_id" in payload.model_fields_set and payload.panel_channel_id is not None and payload.panel_channel_id not in valid_channels:
        raise HTTPException(status_code=422, detail="The selected award panel channel is unavailable.")
    await state().cache.save_award_settings(
        guild_id, payload.enabled, manager_role_id, user.id, payload.announcement_channel_id
    )
    if "panel_channel_id" in payload.model_fields_set:
        await state().cache.set(
            f"guild:{guild_id}:award-channel-settings",
            {"panel_channel_id": payload.panel_channel_id}, 315360000,
        )
    await state().cache.request_public_discord_setup(guild_id)
    return {"status": "saved", "manager_role_id": _snowflake(manager_role_id)}


@app.post("/api/bot-management/guilds/{guild_id}/awards/channel")
async def create_award_announcement_channel(guild_id: int, user=Depends(require_user)) -> dict[str, Any]:
    await _award_dashboard_manager(guild_id, user)
    if guild_id != state().settings.award_test_guild_id:
        settings = await state().cache.award_settings(guild_id)
        if not settings.get("enabled"):
            raise HTTPException(status_code=422, detail="Enable Awards before creating channels.")
        await state().cache.set(f"guild:{guild_id}:award-setup-requested", True, 315360000)
        await state().cache.request_public_discord_setup(guild_id)
        return {"status": "pending", "message": "Awards setup queued."}
    channels = await _discord_guild_channels(guild_id)
    category = next(
        (channel for channel in channels if channel["type"] == 4 and channel["name"].casefold()
         in {"🏆 awards".casefold(), "🏆 awards & progress".casefold()}),
        None,
    )
    created = category is None
    if category is None:
        category = await _discord_api(
            "POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
            json_payload={"name": "🏆 AWARDS", "type": 4},
        )
    elif category["name"] != "🏆 AWARDS":
        category = await _discord_api("PATCH", f"/channels/{category['id']}", bot_token=_public_bot_token(),
                                      json_payload={"name": "🏆 AWARDS"})
    retired_names = {"award-guidelines", "award-progress-tracker"}
    for channel in channels:
        if channel.get("parent_id") == category["id"] and channel["name"] in retired_names:
            await _discord_api(
                "DELETE", f"/channels/{channel['id']}", bot_token=_public_bot_token()
            )
    channel_specs = (
        ("award-panel", "Browse, create, and submit SC Companion awards."),
        ("award-announcements", "SC Companion award recipient announcements and recognition."),
    )
    award_channels: dict[str, Any] = {}
    for name, topic in channel_specs:
        aliases = {name, "award-list-criteria"} if name == "award-panel" else {name}
        if name == "award-announcements":
            aliases.update({"awards"})
        channel = next(
            (item for item in channels if item["type"] in {0, 5} and item["name"] in aliases), None
        )
        if channel is None:
            channel = await _discord_api(
                "POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
                json_payload={"name": name, "type": 0, "parent_id": str(category["id"]), "topic": topic},
            )
            created = True
        elif channel.get("parent_id") != category["id"] or channel["name"] != name:
            channel = await _discord_api(
                "PATCH", f"/channels/{channel['id']}", bot_token=_public_bot_token(),
                json_payload={"name": name, "parent_id": str(category["id"]), "topic": topic},
            )
        award_channels[name] = channel
    award_channel = award_channels["award-announcements"]
    channel_id = int(award_channel["id"])
    settings = await state().cache.award_settings(guild_id)
    await state().cache.save_award_settings(
        guild_id, bool(settings.get("enabled")), settings.get("manager_role_id"), user.id, channel_id
    )
    return {
        "status": "created" if created else "associated",
        "category_id": _snowflake(category["id"]),
        "channel_id": _snowflake(channel_id),
        "channels": {name: _snowflake(channel["id"]) for name, channel in award_channels.items()},
    }


@app.put("/api/bot-management/guilds/{guild_id}/reputation/settings")
async def save_reputation_settings(guild_id: int, payload: ReputationSettingsRequest,
                                   user=Depends(require_user)) -> dict[str, Any]:
    await _award_dashboard_manager(guild_id, user)
    roles = await _discord_guild_roles(guild_id)
    channels = await _discord_guild_channels(guild_id)
    valid_channel_ids = {int(item["id"]) for item in channels if item["type"] in {0, 5}}
    for field_name in ("application_channel_id", "activity_channel_id", "submission_channel_id"):
        channel_id = getattr(payload, field_name)
        if channel_id is not None and channel_id not in valid_channel_ids:
            raise HTTPException(status_code=422, detail="The selected reputation channel is unavailable.")
    role_id = payload.reviewer_role_id
    if payload.auto_create_role:
        role = next((item for item in roles if item["name"] == "Reputation Reviewer" and not item["managed"]), None)
        if role is None:
            role = await _discord_api(
                "POST", f"/guilds/{guild_id}/roles", bot_token=_public_bot_token(),
                json_payload={"name": "Reputation Reviewer", "mentionable": True},
            )
        role_id = int(role["id"])
    elif role_id is not None and role_id not in {item["id"] for item in roles if not item["managed"] and int(item["id"]) != guild_id}:
        raise HTTPException(status_code=422, detail="The selected reputation reviewer role is unavailable.")
    current = await state().cache.get(f"guild:{guild_id}:reputation-settings") or {}
    settings = {**current, "enabled": payload.enabled, "reviewer_role_id": role_id}
    settings.pop("auto_verify", None)
    for field_name in ("application_channel_id", "activity_channel_id", "submission_channel_id"):
        if field_name in payload.model_fields_set:
            settings[field_name] = getattr(payload, field_name)
    settings.pop("guidelines_channel_id", None)
    if settings.get("submission_channel_id") and settings["submission_channel_id"] in (
        settings.get("application_channel_id"), settings.get("activity_channel_id")
    ):
        raise HTTPException(status_code=422, detail="The private review queue must be separate from public application and activity channels.")
    await state().cache.set(f"guild:{guild_id}:reputation-settings", settings, 315360000)
    if not payload.enabled and guild_id != state().settings.award_test_guild_id:
        await state().cache.clear_discord_voice_sessions(guild_id)
    await state().cache.request_public_discord_setup(guild_id)
    return {"status": "saved", **settings}


async def _create_reputation_channels(guild_id: int, user: Any) -> dict[str, Any]:
    await _award_dashboard_manager(guild_id, user)
    if guild_id != state().settings.award_test_guild_id:
        settings = await state().cache.get(f"guild:{guild_id}:reputation-settings") or {}
        if not settings.get("enabled") or not settings.get("reviewer_role_id"):
            raise HTTPException(status_code=422, detail="Enable Reputation and choose a dedicated reviewer role first.")
        await state().cache.set(f"guild:{guild_id}:reputation-setup-requested", True, 315360000)
        await state().cache.request_public_discord_setup(guild_id)
        return {"status": "pending", "message": "Reputation channels and private review setup queued."}
    channels = await _discord_guild_channels(guild_id)
    category = next((item for item in channels if item["type"] == 4 and item["name"].casefold() == "📊 reputation progress".casefold()), None)
    if category is None:
        category = await _discord_api("POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
                                      json_payload={"name": "📊 REPUTATION PROGRESS", "type": 4})
    main_category = next(
        (item for item in channels if item["type"] == 4 and item["name"].casefold() in {"🚀 sc companion", "sc companion"}),
        None,
    )
    if main_category is None:
        main_category = await _discord_api(
            "POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
            json_payload={"name": "🚀 SC COMPANION", "type": 4},
        )
    settings = await state().cache.get(f"guild:{guild_id}:reputation-settings") or {}
    reviewer_role_id = settings.get("reviewer_role_id")
    if not reviewer_role_id:
        raise HTTPException(
            status_code=422,
            detail="Choose a reputation reviewer role before creating the private application queue.",
        )
    private_overwrites = [
        {"id": str(guild_id), "type": 0, "allow": "0", "deny": str(1 << 10)},
        {
            "id": str(reviewer_role_id),
            "type": 0,
            "allow": str((1 << 10) | (1 << 11) | (1 << 14) | (1 << 15) | (1 << 16)),
            "deny": "0",
        },
    ]
    public_bot_id = state().settings.public_discord_client_id
    if public_bot_id:
        private_overwrites.append({
            "id": str(public_bot_id),
            "type": 1,
            "allow": str((1 << 10) | (1 << 11) | (1 << 14) | (1 << 15) | (1 << 16)),
            "deny": "0",
        })
    legacy_forum = next(
        (item for item in channels if item["name"] == "rep-submissions" and item["type"] == 15), None
    )
    if legacy_forum is not None:
        await _discord_api(
            "PATCH", f"/channels/{legacy_forum['id']}", bot_token=_public_bot_token(),
            json_payload={
                "name": "rep-submissions-archive",
                "permission_overwrites": [{
                    "id": str(guild_id), "type": 0, "allow": "0", "deny": str(1 << 10),
                }],
            },
        )
    application_channel_id = int(settings.get("application_channel_id") or 0)
    application_channel = next(
        (
            item for item in channels
            if int(item["id"]) == application_channel_id
            and item["type"] == 0
            and not any(
                str(overwrite.get("id")) == str(guild_id)
                and int(overwrite.get("type", 0)) == 0
                and int(overwrite.get("deny", "0")) & (1 << 10)
                for overwrite in item.get("permission_overwrites", [])
            )
        ),
        None,
    )
    review_queue = next(
        (item for item in channels if item["name"] == "rep-review-queue" and item["type"] == 0), None
    )
    if review_queue is None:
        review_queue = await _discord_api(
            "POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
            json_payload={
                "name": "rep-review-queue", "type": 0, "parent_id": str(category["id"]),
                "topic": "Private reputation application queue for the configured reviewer role.",
                "permission_overwrites": private_overwrites,
            },
        )
    else:
        review_queue = await _discord_api(
            "PATCH", f"/channels/{review_queue['id']}", bot_token=_public_bot_token(),
            json_payload={
                "parent_id": str(category["id"]),
                "topic": "Private reputation application queue for the configured reviewer role.",
                "permission_overwrites": private_overwrites,
            },
        )
    for guidelines in [item for item in channels if item["name"] == "rep-guidelines" and item["type"] == 0]:
        try:
            await _discord_api(
                "DELETE", f"/channels/{guidelines['id']}", bot_token=_public_bot_token(),
            )
        except HTTPException as error:
            if error.status_code != 404:
                raise
    await state().cache.delete(f"guild:{guild_id}:reputation-guide-message")
    specs = (("rep-submissions", 0, "Open the private reputation progress application form."),)
    made = {}
    for name, channel_type, topic in specs:
        channel = (
            application_channel if name == "rep-submissions"
            else next((item for item in channels if item["name"] == name and item["type"] == channel_type), None)
        )
        if channel is None:
            payload = {"name": name, "type": channel_type,
                       "parent_id": str(category["id"]), "topic": topic}
            channel = await _discord_api("POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
                                         json_payload=payload)
        elif name == "rep-submissions":
            channel = await _discord_api(
                "PATCH", f"/channels/{channel['id']}", bot_token=_public_bot_token(),
                json_payload={"parent_id": str(category["id"]), "topic": topic,
                              "permission_overwrites": []},
            )
        made[name] = channel
    activity = next((item for item in channels if item["name"] == "activity" and item["type"] == 0), None)
    legacy_progress = next((item for item in channels if item["name"] == "rep-progress" and item["type"] == 0), None)
    activity_payload = {
        "name": "activity", "type": 0, "parent_id": str(main_category["id"]),
        "topic": "Use /activity for monthly Discord activity or /rep for activity plus approved reputation.",
    }
    if activity is None and legacy_progress is not None:
        activity = await _discord_api(
            "PATCH", f"/channels/{legacy_progress['id']}", bot_token=_public_bot_token(),
            json_payload=activity_payload,
        )
    elif activity is None:
        activity = await _discord_api(
            "POST", f"/guilds/{guild_id}/channels", bot_token=_public_bot_token(),
            json_payload=activity_payload,
        )
    else:
        activity = await _discord_api(
            "PATCH", f"/channels/{activity['id']}", bot_token=_public_bot_token(),
            json_payload=activity_payload,
        )
    settings["submission_channel_id"] = int(review_queue["id"])
    settings["application_channel_id"] = int(made["rep-submissions"]["id"])
    settings["activity_channel_id"] = int(activity["id"])
    settings.pop("submission_forum_id", None)
    settings.pop("guidelines_channel_id", None)
    panel_payload = {
        "embeds": [{
            "title": "Submit Reputation Progress",
            "description": (
                "Submit your current Star Citizen reputation level for approval. Your answers, screenshot, "
                "and Discord identity are sent privately to the configured reviewers."
            ),
            "color": 5793266,
            "fields": [
                {"name": "1", "value": "Which reputation giver are you submitting?", "inline": False},
                {"name": "2", "value": "What is your current reputation level?", "inline": False},
                {"name": "3", "value": "Upload a clear verification screenshot.", "inline": False},
                {
                    "name": "Submission requirements",
                    "value": (
                        "Use a clear, uncropped-enough screenshot that visibly shows both the reputation giver "
                        "and your current level. SC Companion sends it only to the configured reviewers."
                    ),
                    "inline": False,
                },
                {
                    "name": "After approval",
                    "value": "Your saved rank is updated and appears the next time **`/rep`** is used.",
                    "inline": False,
                },
                {
                    "name": "Private reviewer approval",
                    "value": "The configured reviewer role checks every screenshot and approves or denies it.",
                    "inline": False,
                },
            ],
            "footer": {"text": "Select Submit Reputation to begin. Your application is private."},
        }],
        "components": [{
            "type": 1,
            "components": [{
                "type": 2, "style": 1, "label": "Submit Reputation",
                "custom_id": "reputation_application:start", "emoji": {"name": "📈"},
            }],
        }],
    }
    panel_key = f"guild:{guild_id}:reputation-submission-panel"
    panel_message_id = await state().cache.get(panel_key)
    panel_message = None
    if panel_message_id:
        try:
            panel_message = await _discord_api(
                "PATCH", f"/channels/{made['rep-submissions']['id']}/messages/{panel_message_id}",
                bot_token=_public_bot_token(), json_payload=panel_payload,
            )
        except HTTPException as error:
            if error.status_code != 404:
                raise
    if panel_message is None:
        panel_message = await _discord_api(
            "POST", f"/channels/{made['rep-submissions']['id']}/messages",
            bot_token=_public_bot_token(), json_payload=panel_payload,
        )
        await state().cache.set(panel_key, int(panel_message["id"]), 315360000)
    activity_guide_payload = {
        "embeds": [{
            "title": "SC Companion activity and reputation",
            "description": (
                "Use **`/activity`** in this channel for monthly Discord activity, even when no reputation has been "
                "submitted. Use **`/rep`** for the combined activity and reputation card."
            ),
            "color": 5793266,
            "fields": [{
                "name": "The card includes",
                "value": "Current-month messages, voice time, active days, and every approved reputation ladder.",
                "inline": False,
            }],
        }],
    }
    activity_key = f"guild:{guild_id}:activity-guide-message"
    activity_message_id = await state().cache.get(activity_key)
    activity_message = None
    if activity_message_id:
        try:
            activity_message = await _discord_api(
                "PATCH", f"/channels/{activity['id']}/messages/{activity_message_id}",
                bot_token=_public_bot_token(), json_payload=activity_guide_payload,
            )
        except HTTPException as error:
            if error.status_code != 404:
                raise
    if activity_message is None:
        activity_message = await _discord_api(
            "POST", f"/channels/{activity['id']}/messages",
            bot_token=_public_bot_token(), json_payload=activity_guide_payload,
        )
        await state().cache.set(activity_key, int(activity_message["id"]), 315360000)
    await state().cache.set(f"guild:{guild_id}:reputation-settings", settings, 315360000)
    return {"status": "ready", "channel_id": _snowflake(review_queue["id"])}


@app.post("/api/bot-management/guilds/{guild_id}/reputation/channels")
async def create_reputation_channels(guild_id: int, user=Depends(require_user)) -> dict[str, Any]:
    try:
        return await _create_reputation_channels(guild_id, user)
    except HTTPException as error:
        if error.status_code != 502:
            raise
        # The reviewer settings are already saved. Let the worker retry the Discord work.
        await state().cache.request_public_discord_setup(guild_id)
        logging.warning("Discord deferred reputation channel provisioning for guild %s", guild_id)
        return {
            "status": "pending",
            "message": "Settings saved. SC Companion will retry the Discord channels automatically.",
        }


@app.post("/api/bot-management/guilds/{guild_id}/awards")
async def create_award_from_dashboard(guild_id: int, payload: AwardDefinitionRequest,
                                      user=Depends(require_user)) -> dict[str, Any]:
    await _award_operation_manager(guild_id, user)
    requirements = _clean_award_requirements(payload.requirements, payload.award_type)
    existing = await state().cache.award_definitions(guild_id, active_only=False)
    if any(item["name"].casefold() == payload.name.strip().casefold() for item in existing):
        raise HTTPException(status_code=409, detail="An award with that name already exists.")
    award_id = await state().cache.create_award_definition(
        guild_id, payload.name.strip(), payload.description.strip(), payload.award_type, requirements, user.id,
        auto_grant=False, role_color=int(payload.role_color[1:], 16),
    )
    role = await _ensure_discord_award_role(guild_id, payload.name.strip(), int(payload.role_color[1:], 16), award_id=award_id)
    return {"status": "created", "award_id": award_id, "role_id": _snowflake(role["id"])}


@app.put("/api/bot-management/guilds/{guild_id}/awards/{award_id}")
async def update_award_from_dashboard(guild_id: int, award_id: int, payload: AwardDefinitionUpdateRequest,
                                      user=Depends(require_user)) -> dict[str, str]:
    await _award_operation_manager(guild_id, user)
    award = await state().cache.award_definition(guild_id, award_id)
    if award is None:
        raise HTTPException(status_code=404, detail="That award was not found.")
    requirements = _clean_award_requirements(payload.requirements, award["award_type"])
    existing = await state().cache.award_definitions(guild_id, active_only=False)
    if any(item["id"] != award_id and item["name"].casefold() == payload.name.strip().casefold()
           for item in existing):
        raise HTTPException(status_code=409, detail="An award with that name already exists.")
    next_name = payload.name.strip()
    if guild_id != state().settings.award_test_guild_id:
        role_color = int(payload.role_color[1:], 16)
        await _ensure_discord_award_role(guild_id, next_name, role_color, award_id=award_id)
        await state().cache.update_award_definition(
            guild_id, award_id, name=next_name, description=payload.description.strip(),
            requirements=requirements, active=payload.active, auto_grant=False, role_color=role_color)
        return {"status": "saved"}
    if next_name.casefold() != award["name"].casefold():
        roles = await _discord_guild_roles(guild_id)
        old_role = next(
            (item for item in roles if item["name"].casefold() == award["name"].casefold() and not item["managed"]),
            None,
        )
        if old_role is not None:
            await _discord_api(
                "PATCH", f"/guilds/{guild_id}/roles/{old_role['id']}", bot_token=_public_bot_token(),
                json_payload={"name": next_name[:100], "mentionable": True},
            )
        else:
            await _ensure_discord_award_role(guild_id, next_name)
    role_color = int(payload.role_color[1:], 16)
    roles = await _discord_guild_roles(guild_id)
    award_role = next((item for item in roles if item["name"].casefold() == next_name.casefold()
                       and not item["managed"]), None)
    if award_role is not None:
        await _discord_api(
            "PATCH", f"/guilds/{guild_id}/roles/{award_role['id']}", bot_token=_public_bot_token(),
            json_payload={"color": role_color, "mentionable": True},
        )
    else:
        await _ensure_discord_award_role(guild_id, next_name, role_color)
    await state().cache.update_award_definition(
        guild_id, award_id, name=next_name, description=payload.description.strip(),
        requirements=requirements, active=payload.active,
        auto_grant=False, role_color=role_color,
    )
    return {"status": "saved"}


@app.delete("/api/bot-management/guilds/{guild_id}/awards/{award_id}")
async def delete_award_from_dashboard(guild_id: int, award_id: int,
                                      user=Depends(require_user)) -> dict[str, str]:
    await _award_operation_manager(guild_id, user)
    award = await state().cache.award_definition(guild_id, award_id)
    if award is None:
        raise HTTPException(status_code=404, detail="That award was not found.")
    roles = await _discord_guild_roles(guild_id)
    if guild_id != state().settings.award_test_guild_id:
        saved = await state().cache.get(f"guild:{guild_id}:award-role:{award_id}")
        role = next((item for item in roles if saved and int(item["id"]) == int(saved)
                     and int(item["id"]) != guild_id and not item["managed"]
                     and not int(item.get("permissions") or 0)), None)
    else:
        role = next((item for item in roles if item["name"].casefold() == award["name"].casefold() and not item["managed"]), None)
    if role is not None:
        await _discord_api("DELETE", f"/guilds/{guild_id}/roles/{role['id']}", bot_token=_public_bot_token())
    if guild_id != state().settings.award_test_guild_id:
        await state().cache.delete(f"guild:{guild_id}:award-role:{award_id}")
    deleted = await state().cache.delete_award_definition(guild_id, award_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="That award was not found.")
    return {"status": "deleted"}


@app.post("/api/bot-management/guilds/{guild_id}/awards/reports/{report_id}")
async def review_award_from_dashboard(guild_id: int, report_id: int, payload: AwardReviewRequest,
                                      user=Depends(require_user)) -> dict[str, Any]:
    await _award_operation_manager(guild_id, user)
    result = await state().cache.review_award_report(guild_id, report_id, payload.decision, user.id)
    if result is None:
        raise HTTPException(status_code=409, detail="That pending report was not found or was already reviewed.")
    granted = False
    role_id = None
    if payload.decision == "approved" and result.get("task_name", "").casefold() == "award nomination":
        award = await state().cache.award_definition(guild_id, result["award_id"])
        if award is not None and award["active"]:
            granted = await state().cache.grant_award(
                guild_id, award["id"], result["user_id"], result["user_name"], result["citation"], user.id,
            )
            role_id = await _assign_discord_award_role(
                guild_id, result["user_id"], award["name"], int(award["role_color"]), award_id=int(award["id"]),
            )
            if granted:
                settings = await state().cache.award_settings(guild_id)
                announcement_channel_id = settings.get("announcement_channel_id")
                if not announcement_channel_id and guild_id == state().settings.award_test_guild_id:
                    channels = await _discord_guild_channels(guild_id)
                    announcement = next((item for item in channels if item["name"] == "award-announcements"), None)
                    announcement_channel_id = announcement["id"] if announcement else None
                await _send_award_announcement(
                    announcement_channel_id,
                    f"🏆 <@{result['user_id']}> earned **{award['name']}**\n"
                    f"**Award description:** {award['description']}",
                )
    return {"status": payload.decision, "award_granted": granted, "role_id": _snowflake(role_id)}


@app.post("/api/bot-management/guilds/{guild_id}/awards/grants")
async def grant_award_from_dashboard(guild_id: int, payload: AwardGrantRequest,
                                     user=Depends(require_user)) -> dict[str, Any]:
    await _award_operation_manager(guild_id, user)
    award = await state().cache.award_definition(guild_id, payload.award_id)
    if award is None or not award["active"]:
        raise HTTPException(status_code=422, detail="Choose an active award.")
    member = await _discord_guild_member(guild_id, payload.member_id)
    if award["requirements"]:
        approved = await state().cache.approved_award_tasks(guild_id, award["id"], member["id"])
        if "award nomination" not in approved and not all(
            task.casefold() in approved for task in award["requirements"]
        ):
            raise HTTPException(status_code=422, detail="This member has not completed every award requirement.")
    granted = await state().cache.grant_award(
        guild_id, award["id"], member["id"], member["name"], payload.citation.strip(), user.id
    )
    if not granted:
        raise HTTPException(status_code=409, detail="That member already has this award.")
    role_id = await _assign_discord_award_role(
        guild_id, member["id"], award["name"], int(award["role_color"]), award_id=int(award["id"]),
    )
    settings = await state().cache.award_settings(guild_id)
    announcement_channel_id = settings.get("announcement_channel_id")
    if not announcement_channel_id and guild_id == state().settings.award_test_guild_id:
        channels = await _discord_guild_channels(guild_id)
        announcement = next((item for item in channels if item["name"] == "award-announcements"), None)
        announcement_channel_id = announcement["id"] if announcement else None
    await _send_award_announcement(
        announcement_channel_id,
        f"🏆 <@{member['id']}> earned **{award['name']}**\n"
        f"**Award description:** {award['description']}",
    )
    return {"status": "granted", "member": member, "award": award["name"], "role_id": _snowflake(role_id)}


@app.get("/api/bot-management/analytics", dependencies=[Depends(require_bot_admin)])
async def bot_management_analytics() -> dict[str, int]:
    return await state().cache.guild_installation_stats()


@app.get("/api/bot-management/usage", dependencies=[Depends(require_bot_admin)])
async def bot_management_usage(days: Annotated[int, Query()] = 7) -> dict[str, Any]:
    if days not in {7, 30}:
        raise HTTPException(status_code=422, detail="Usage reports support 7 or 30 days.")
    return await state().cache.discord_command_usage_report(days)


@app.get("/api/reviews/pending", dependencies=[Depends(require_bot_admin)])
async def pending_global_reviews() -> list[dict[str, Any]]:
    global_reviews = [{**item, "queue": "global"} for item in await state().cache.pending_review_requests(100)]
    loot_reviews = [{
        **item, "queue": "loot", "review_type": "item",
        "origin_guild_id": item.get("guild_id"),
        "payload": {"item": item["item_name"], "location": item["location"],
                    "location_type": item.get("location_type"), "notes": item.get("notes")},
    } for item in await state().cache.pending_loot_sighting_reports(100)]
    return sorted(global_reviews + loot_reviews, key=lambda item: int(item.get("created_at") or 0))


@app.post("/api/reviews/{review_id}", dependencies=[Depends(require_bot_admin)])
async def decide_global_review(review_id: int, payload: ReviewDecisionRequest, request: Request) -> dict[str, str]:
    user = current_user_from_request(request, state().settings)
    if payload.queue == "loot":
        changed = await state().cache.review_loot_sighting(review_id, payload.decision, user.id, user.username)
        if not changed:
            raise HTTPException(status_code=409, detail="That item report was already reviewed or was not found.")
        await state().cache.add_audit_event("Website Item Review Completed", {
            "Request": review_id, "Decision": payload.decision, "User": _website_audit_user(user),
        }, "items")
        return {"status": payload.decision}
    reviews = {item["id"]: item for item in await state().cache.pending_review_requests(500)}
    review = reviews.get(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="That pending review was not found.")
    if payload.decision == "approved" and review["review_type"] == "mining":
        await add_community_mining_location(state().cache, review["payload"])
    elif payload.decision == "approved" and review["review_type"] == "mining_subtract":
        await remove_mining_location(state().cache, review["payload"])
    elif payload.decision == "approved" and review["review_type"] == "timer":
        guild_id = review.get("origin_guild_id")
        key = f"{EXEC_OVERRIDE_CACHE_KEY}:guild:{guild_id}" if guild_id else EXEC_OVERRIDE_CACHE_KEY
        await state().cache.set(key, review["payload"], 315360000)
    changed = await state().cache.review_request(review_id, payload.decision, user.id, user.username)
    if not changed:
        raise HTTPException(status_code=409, detail="That request was already reviewed.")
    await state().cache.add_audit_event("Website Central Review Completed", {
        "Request": review_id, "Decision": payload.decision, "User": _website_audit_user(user),
    }, "admin")
    return {"status": payload.decision}


def _feedback_embed(
    *,
    report_type: str,
    details: str,
    expected_action: str,
    steps: str,
    recommendations: str,
    user: Any,
) -> dict[str, Any]:
    labels = {
        "issue": "Issue / Bug",
        "improvement": "Improvement recommendation",
        "feedback": "General feedback",
    }

    def field(name: str, value: str, *, inline: bool = False) -> dict[str, Any]:
        cleaned = value.strip() or "Not provided"
        if len(cleaned) > 1024:
            cleaned = cleaned[:1021].rstrip() + "..."
        return {"name": name, "value": cleaned, "inline": inline}

    embed: dict[str, Any] = {
        "title": "Star Citizen Companion Website Report",
        "color": 3587304,
        "fields": [
            field("Report type", labels.get(report_type, "Website report"), inline=True),
            field("Reported by", f"{user.display_name or user.username} (`{user.id}`)", inline=True),
            field("Issue / Feedback", details),
            field("Expected action or result", expected_action),
            field("Steps to reproduce", steps),
            field("Improvement recommendations", recommendations),
        ],
        "footer": {"text": "Submitted from sccompanion.org • Reply in this thread to add more information or images."},
    }
    if user.avatar_url:
        embed["author"] = {"name": user.display_name or user.username, "icon_url": user.avatar_url}
    return embed


def _provided_feedback_images(images: list[UploadFile]) -> list[UploadFile]:
    """Discard the empty multipart placeholder emitted for an unselected file input."""
    return [upload for upload in images if (upload.filename or "").strip()]


async def _main_feedback_forum_ids() -> list[int]:
    settings = state().settings
    if not settings.discord_guild_id:
        raise HTTPException(status_code=503, detail="The primary Discord server is not configured.")
    try:
        channels = await _discord_guild_channels(settings.discord_guild_id)
        hub_ids = {
            int(item["id"])
            for item in channels
            if item["type"] == 4 and item["name"].casefold() == "discord bot hub"
        }
        forums = [
            item for item in channels
            if item["name"].casefold() == "feedback-and-issues" and item["type"] in {15, 16}
        ]
        forums.sort(key=lambda item: (item.get("parent_id") not in hub_ids, -int(item["id"])))
        if forums:
            return [int(item["id"]) for item in forums]
    except HTTPException:
        if not settings.feedback_forum_channel_id:
            raise
    if settings.feedback_forum_channel_id:
        return [settings.feedback_forum_channel_id]
    raise HTTPException(status_code=503, detail="The main Discord feedback forum could not be found.")


async def _main_feedback_forum_id() -> int:
    return (await _main_feedback_forum_ids())[0]


async def _feedback_forum_tag_id(forum_id: int, report_type: str) -> str | None:
    forum = await _discord_api("GET", f"/channels/{forum_id}")
    preferred = "bug" if report_type == "issue" else "request"
    tags = forum.get("available_tags", [])
    tag = next(
        (item for item in tags if str(item.get("name") or "").casefold() == preferred),
        tags[0] if tags else None,
    )
    return str(tag["id"]) if tag and tag.get("id") else None


async def _feedback_forum_tag_ids(forum_id: int) -> dict[str, str]:
    forum = await _discord_api("GET", f"/channels/{forum_id}")
    return {
        str(tag.get("name") or "").casefold(): str(tag["id"])
        for tag in forum.get("available_tags", [])
        if tag.get("id")
    }


@app.post("/api/me/feedback")
async def submit_feedback(
    report_type: str = Form(...),
    title: str = Form(...),
    details: str = Form(...),
    expected_action: str = Form(default=""),
    steps: str = Form(default=""),
    recommendations: str = Form(default=""),
    guild_id: int | None = Form(default=None),
    images: list[UploadFile] = File(default=[]),
    user=Depends(require_user),
) -> dict[str, str]:
    settings = state().settings
    if not settings.discord_token:
        raise HTTPException(status_code=503, detail="The Discord feedback forum is not configured.")
    channel_id = await _main_feedback_forum_id()
    if report_type not in {"issue", "improvement", "feedback"}:
        raise HTTPException(status_code=400, detail="Choose a valid report type.")
    title = " ".join(title.split())
    details = details.strip()
    if not title or not details:
        raise HTTPException(status_code=400, detail="A title and report details are required.")
    if len(title) > 100 or len(details) > 3000:
        raise HTTPException(status_code=400, detail="The report title or details are too long.")
    # Multipart forms may represent an unselected optional file input as an
    # UploadFile with an empty filename and application/octet-stream type.
    images = _provided_feedback_images(images)
    if len(images) > 4:
        raise HTTPException(status_code=400, detail="Attach no more than 4 images.")

    attachments: list[tuple[str, bytes, str]] = []
    total_bytes = 0
    allowed_types = {"image/png", "image/jpeg", "image/webp", "image/gif"}
    for index, upload in enumerate(images):
        content_type = (upload.content_type or "").lower()
        if content_type not in allowed_types:
            raise HTTPException(status_code=400, detail="Only PNG, JPG, WebP, and GIF images are supported.")
        data = await upload.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Each image must be 8 MB or smaller.")
        await _protect_upload(data)
        total_bytes += len(data)
        if total_bytes > 20 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Combined image size must be 20 MB or smaller.")
        try:
            from PIL import Image
            Image.open(BytesIO(data)).verify()
        except Exception as error:
            raise HTTPException(status_code=400, detail="One of the attachments is not a valid image.") from error
        filename = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(upload.filename or f"image-{index + 1}").name).strip(".-")
        attachments.append((filename or f"image-{index + 1}.png", data, content_type))

    message: dict[str, Any] = {
        "embeds": [_feedback_embed(
            report_type=report_type,
            details=details,
            expected_action=expected_action,
            steps=steps,
            recommendations=recommendations,
            user=user,
        )],
        "allowed_mentions": {"parse": []},
    }
    if attachments:
        message["attachments"] = [
            {"id": index, "filename": filename}
            for index, (filename, _data, _content_type) in enumerate(attachments)
        ]
    origin_channel_id: int | None = None
    if guild_id and guild_id != settings.discord_guild_id:
        await _managed_guild(user, guild_id)
        channels = await _discord_guild_channels(guild_id)
        origin = next((channel for channel in channels if channel["name"] == "feedback-and-issues" and channel["type"] in {15, 16}), None)
        if origin is None:
            raise HTTPException(status_code=409, detail="The bot has not finished creating this server's feedback forum. Try Refresh shortly.")
        origin_channel_id = int(origin["id"])

    central_tag_id = await _feedback_forum_tag_id(channel_id, report_type)
    origin_tag_id = await _feedback_forum_tag_id(origin_channel_id, report_type) if origin_channel_id else None

    def feedback_form(tag_id: str | None) -> aiohttp.FormData:
        payload = {"name": title, "message": message}
        if tag_id:
            payload["applied_tags"] = [tag_id]
        form = aiohttp.FormData()
        form.add_field("payload_json", json.dumps(payload), content_type="application/json")
        for index, (filename, data, content_type) in enumerate(attachments):
            form.add_field(f"files[{index}]", data, filename=filename, content_type=content_type)
        return form

    try:
        timeout = aiohttp.ClientTimeout(total=max(30, settings.http_timeout_seconds))
        async with aiohttp.ClientSession(timeout=timeout) as session:
            origin_payload: dict[str, Any] | None = None
            if origin_channel_id:
                async with session.post(
                    f"https://discord.com/api/v10/channels/{origin_channel_id}/threads",
                    headers={"Authorization": f"Bot {_public_bot_token()}"}, data=feedback_form(origin_tag_id),
                ) as response:
                    origin_payload = await response.json(content_type=None)
                    if response.status >= 400:
                        raise HTTPException(status_code=502, detail="Discord could not create the server feedback post.")
            async with session.post(
                f"https://discord.com/api/v10/channels/{channel_id}/threads",
                headers={"Authorization": f"Bot {settings.discord_token}"},
                data=feedback_form(central_tag_id),
            ) as response:
                response_payload = await response.json(content_type=None)
                if response.status >= 400:
                    logging.error("Discord feedback forum returned status %s", response.status)
                    raise HTTPException(status_code=502, detail="Discord could not create the feedback post.")
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
        logging.exception("Could not create Discord feedback forum post")
        raise HTTPException(status_code=502, detail="The feedback post could not reach Discord.") from error

    thread_id = str(response_payload.get("id") or "")
    if not thread_id:
        raise HTTPException(status_code=502, detail="Discord created the post but did not confirm the ticket.")
    ticket_key = secrets.token_hex(12)
    await state().cache.save_feedback_mirror(ticket_key, int(thread_id), guild_id,
                                             int(origin_payload["id"]) if origin_channel_id and origin_payload else None)
    central_guild_id = str(response_payload.get("guild_id") or settings.discord_guild_id or "")
    ticket_url = f"https://discord.com/channels/{central_guild_id}/{thread_id}" if central_guild_id else ""
    return {"status": "submitted", "thread_id": thread_id, "ticket_url": ticket_url}


async def _discord_api(
    method: str,
    path: str,
    *,
    json_payload: dict[str, Any] | None = None,
    bot_token: str | None = None,
) -> Any:
    settings = state().settings
    token = bot_token or settings.discord_token
    if not token:
        raise HTTPException(status_code=503, detail="Discord is not configured.")
    timeout = aiohttp.ClientTimeout(total=max(30, settings.http_timeout_seconds))
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.request(
                method,
                f"https://discord.com/api/v10{path}",
                headers={"Authorization": f"Bot {token}"},
                json=json_payload,
            ) as response:
                payload = {} if response.status == 204 else await response.json(content_type=None)
                if response.status >= 400:
                    logging.error("Discord API %s %s returned %s", method, path, response.status)
                    raise HTTPException(status_code=502, detail="Discord could not complete that request.")
                return payload
    except HTTPException:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
        raise HTTPException(status_code=502, detail="Discord could not be reached.") from error


async def _send_discord_channel_message(channel_id: int, content: str) -> dict[str, Any]:
    payload = {"content": content.strip(), "allowed_mentions": {"parse": []}}
    message = await _discord_api("POST", f"/channels/{channel_id}/messages", json_payload=payload)
    mirror = await state().cache.feedback_mirror_for_central_thread(channel_id)
    origin_thread_id = int(mirror.get("origin_thread_id") or 0) if mirror else 0
    if origin_thread_id and origin_thread_id != channel_id:
        await _discord_api("POST", f"/channels/{origin_thread_id}/messages", bot_token=_public_bot_token(), json_payload={
            "content": content.strip(),
            "allowed_mentions": {"parse": []},
        })
    return message


async def _sync_installed_server_feedback() -> int:
    async with FEEDBACK_SYNC_LOCK:
        settings = state().settings
        central_forum_id = await _main_feedback_forum_id()
        central_tag_id = await _feedback_forum_tag_id(central_forum_id, "issue")
        public_token = _public_bot_token()
        guilds = await _discord_api("GET", "/users/@me/guilds?limit=200", bot_token=public_token)
        mirrored = 0
        for guild in guilds:
            guild_id = int(guild.get("id") or 0)
            if not guild_id or guild_id == settings.discord_guild_id:
                continue
            try:
                channels = await _discord_guild_channels(guild_id)
                forums = [
                    item for item in channels
                    if item["type"] in {15, 16} and item["name"].casefold() == "feedback-and-issues"
                ]
                if not forums:
                    continue
                active = await _discord_api("GET", f"/guilds/{guild_id}/threads/active", bot_token=public_token)
                active_threads = active.get("threads", [])
                archived_pages = await asyncio.gather(*(
                    _discord_api("GET", f"/channels/{forum['id']}/threads/archived/public?limit=50", bot_token=public_token)
                    for forum in forums
                ))
                forum_ids = {int(item["id"]) for item in forums}
                threads = {
                    str(item["id"]): item
                    for item in [*active_threads, *(thread for page in archived_pages for thread in page.get("threads", []))]
                    if int(item.get("parent_id") or 0) in forum_ids
                }
                for thread in threads.values():
                    thread_id = int(thread["id"])
                    if str(thread.get("name") or "").casefold().startswith("example:"):
                        continue
                    placeholder = await _discord_api(
                        "GET", f"/channels/{thread_id}/messages/{thread_id}", bot_token=public_token
                    )
                    messages = await _discord_api(
                        "GET", f"/channels/{thread_id}/messages?limit=50", bot_token=public_token
                    )
                    starter = next(
                        (item for item in reversed(messages)
                         if item.get("content") or item.get("attachments") or item.get("embeds")),
                        placeholder,
                    )
                    existing_mirror = await state().cache.feedback_mirror_for_origin_thread(thread_id)
                    if existing_mirror:
                        await _sync_mirrored_feedback_attachments(
                            starter, int(existing_mirror["central_thread_id"]), public_token
                        )
                        continue
                    author = starter.get("author", {})
                    if author.get("bot"):
                        continue
                    author_name = str(author.get("global_name") or author.get("username") or "Discord user")
                    description = _discord_message_description(starter)
                    embed = {
                        "title": f"Mirrored ticket from {guild.get('name') or 'Discord server'}",
                        "description": description,
                        "color": 5793266,
                        "fields": [{
                            "name": "Origin",
                            "value": f"[{thread.get('name') or 'Ticket'}](https://discord.com/channels/{guild_id}/{thread_id})",
                            "inline": False,
                        }, {"name": "Reported by", "value": author_name[:1024], "inline": True}],
                    }
                    all_attachments = [
                        attachment for message in messages for attachment in message.get("attachments", [])
                    ]
                    embedded_images = [
                        str(image["url"]) for message in messages for item in message.get("embeds", [])
                        for image in [item.get("image") or item.get("thumbnail")] if image and image.get("url")
                    ]
                    _add_feedback_attachments_to_embed(embed, all_attachments, embedded_images)
                    _order_feedback_embed_fields(embed, description)
                    payload: dict[str, Any] = {
                        "name": f"[{guild.get('name') or 'Discord'}] {thread.get('name') or 'Ticket'}"[:100],
                        "message": {"embeds": [embed], "allowed_mentions": {"parse": []}},
                    }
                    if central_tag_id:
                        payload["applied_tags"] = [central_tag_id]
                    created = await _discord_api(
                        "POST", f"/channels/{central_forum_id}/threads", json_payload=payload
                    )
                    central_thread_id = int(created["id"])
                    await state().cache.save_feedback_mirror(
                        f"website-sync:{thread_id}", central_thread_id, guild_id, thread_id
                    )
                    mirrored += 1
            except HTTPException:
                logging.exception("Could not synchronize feedback tickets for guild %s", guild_id)
        return mirrored


def _add_feedback_attachments_to_embed(
    embed: dict[str, Any], attachments: list[dict[str, Any]], embedded_images: list[str] | None = None
) -> None:
    if not attachments and not embedded_images:
        return
    image = next((item for item in attachments if str(item.get("content_type") or "").startswith("image/")
                  or re.search(r"\.(?:png|jpe?g|gif|webp)$", str(item.get("filename") or ""), re.IGNORECASE)), None)
    if image and image.get("url"):
        embed["image"] = {"url": str(image["url"])}
    elif embedded_images:
        embed["image"] = {"url": embedded_images[0]}
    links = "\n".join(
        f"[{item.get('filename') or 'Attachment'}]({item['url']})"
        for item in attachments if item.get("url")
    )
    if links:
        embed.setdefault("fields", []).append({"name": "Attachments", "value": links[:1024], "inline": False})


def _discord_message_description(message: dict[str, Any]) -> str:
    content = str(message.get("content") or "").strip()
    if content:
        return content[:4000]
    sections: list[str] = []
    for embed in message.get("embeds", []):
        description = str(embed.get("description") or "").strip()
        if description:
            sections.append(description)
        fields = embed.get("fields", [])
        sections.extend(
            f"**{str(field.get('name') or 'Details')}**\n{str(field.get('value') or '').strip()}"
            for field in fields if str(field.get("value") or "").strip()
        )
        if not description and not fields and embed.get("title"):
            sections.append(str(embed["title"]))
    return "\n\n".join(sections)[:4000] or "Discord forum ticket"


def _order_feedback_embed_fields(embed: dict[str, Any], body: str) -> None:
    values = {
        str(field.get("name") or ""): str(field.get("value") or "")
        for field in embed.get("fields", [])
    }
    embed.pop("description", None)
    embed["fields"] = [
        {"name": name, "value": values[name][:1024], "inline": False}
        for name in ("Origin", "Reported by", "Attachments")
        if values.get(name)
    ]
    chunks = [body[index:index + 1024] for index in range(0, len(body), 1024)] or ["Discord forum ticket"]
    embed["fields"].extend(
        {"name": "Body" if index == 0 else "Body (continued)", "value": chunk, "inline": False}
        for index, chunk in enumerate(chunks[:4])
    )


async def _sync_mirrored_feedback_attachments(
    starter: dict[str, Any], central_thread_id: int, origin_bot_token: str
) -> None:
    messages = await _discord_api(
        "GET", f"/channels/{int(starter['channel_id'])}/messages?limit=50", bot_token=origin_bot_token
    )
    attachments = [attachment for message in messages for attachment in message.get("attachments", [])]
    embedded_images = [str(image["url"]) for message in messages for item in message.get("embeds", [])
                       for image in [item.get("image") or item.get("thumbnail")] if image and image.get("url")]
    report_message = next(
        (item for item in reversed(messages)
         if item.get("content") or item.get("attachments") or item.get("embeds")),
        None,
    )
    if not report_message and not attachments and not embedded_images:
        return
    central_starter = await _discord_api("GET", f"/channels/{central_thread_id}/messages/{central_thread_id}")
    embeds = central_starter.get("embeds", [])
    if not embeds:
        return
    embed = embeds[0]
    has_attachment_field = any(field.get("name") == "Attachments" for field in embed.get("fields", []))
    if has_attachment_field:
        image = next((item for item in attachments if str(item.get("content_type") or "").startswith("image/")
                      or re.search(r"\.(?:png|jpe?g|gif|webp)$", str(item.get("filename") or ""), re.IGNORECASE)), None)
        if image and image.get("url"):
            embed["image"] = {"url": str(image["url"])}
        elif embedded_images:
            embed["image"] = {"url": embedded_images[0]}
    else:
        _add_feedback_attachments_to_embed(embed, attachments, embedded_images)
    if report_message:
        _order_feedback_embed_fields(embed, _discord_message_description(report_message))
    await _discord_api("PATCH", f"/channels/{central_thread_id}/messages/{central_thread_id}", json_payload={"embeds": [embed]})


async def _require_feedback_thread(thread_id: int) -> dict[str, Any]:
    thread = await _discord_api("GET", f"/channels/{thread_id}")
    if int(thread.get("parent_id") or 0) not in await _main_feedback_forum_ids():
        raise HTTPException(status_code=404, detail="That feedback ticket was not found.")
    return thread


@app.get("/api/admin/discord/guilds", dependencies=[Depends(require_bot_admin)])
async def discord_guilds() -> list[dict[str, str]]:
    guilds = await _discord_api("GET", "/users/@me/guilds")
    return [{"id": str(item["id"]), "name": str(item["name"])} for item in guilds]


@app.get("/api/admin/discord/guilds/{guild_id}/channels", dependencies=[Depends(require_bot_admin)])
async def discord_channels(guild_id: int) -> list[dict[str, str]]:
    channels = await _discord_api("GET", f"/guilds/{guild_id}/channels")
    supported = {0, 5, 15}  # text, announcement, forum
    return [
        {"id": str(item["id"]), "name": str(item.get("name") or item["id"]), "type": str(item["type"])}
        for item in channels if item.get("type") in supported
    ]


@app.post("/api/admin/discord/channels/{channel_id}/messages", dependencies=[Depends(require_bot_admin)])
async def send_discord_message(channel_id: int, payload: DiscordMessageRequest) -> dict[str, str]:
    message = await _send_discord_channel_message(channel_id, payload.content)
    return {"status": "sent", "message_id": str(message.get("id") or "")}


@app.get("/api/admin/feedback/tickets", dependencies=[Depends(require_bot_admin)])
async def feedback_tickets() -> list[dict[str, Any]]:
    settings = state().settings
    await _sync_installed_server_feedback()
    forum_ids = await _main_feedback_forum_ids()
    active = await _discord_api("GET", f"/guilds/{settings.discord_guild_id}/threads/active")
    archived_pages = await asyncio.gather(*(
        _discord_api("GET", f"/channels/{forum_id}/threads/archived/public?limit=50")
        for forum_id in forum_ids
    ))
    archived_threads = [thread for page in archived_pages for thread in page.get("threads", [])]
    by_id = {
        str(item["id"]): item
        for item in [*active.get("threads", []), *archived_threads]
        if int(item.get("parent_id") or 0) in forum_ids
    }
    threads = list(by_id.values())
    threads = [
        item for item in threads
        if not re.match(r"^\[[^]]+\]\s+Example:", str(item.get("name") or ""), re.IGNORECASE)
    ]
    statuses = await state().cache.discord_ticket_statuses([int(item["id"]) for item in threads])
    return [{
        "id": str(item["id"]), "name": str(item.get("name") or "Untitled ticket"),
        "guild_id": str(settings.discord_guild_id),
        "status": statuses.get(int(item["id"]), "resolved" if item.get("thread_metadata", {}).get("archived") else "open"),
        "archived": bool(item.get("thread_metadata", {}).get("archived")),
        "message_count": int(item.get("message_count") or 0),
        "url": f"https://discord.com/channels/{settings.discord_guild_id}/{item['id']}",
    } for item in sorted(threads, key=lambda item: str(item.get("id") or ""), reverse=True)]


@app.get("/api/admin/feedback/tickets/{thread_id}/messages", dependencies=[Depends(require_bot_admin)])
async def feedback_ticket_messages(thread_id: int) -> list[dict[str, Any]]:
    await _require_feedback_thread(thread_id)
    mirror = await state().cache.feedback_mirror_for_central_thread(thread_id)
    origin_thread_id = int(mirror.get("origin_thread_id") or 0) if mirror else 0
    conversation_thread_id = origin_thread_id or thread_id
    messages = await _discord_api(
        "GET",
        f"/channels/{conversation_thread_id}/messages?limit=50",
        bot_token=_public_bot_token() if origin_thread_id else None,
    )
    # Mirrored images are copied into Peep so the inbox does not depend on an
    # expiring CDN URL belonging to the public server. Include that durable
    # attachment alongside the original conversation.
    if origin_thread_id and messages:
        central_starter = await _discord_api("GET", f"/channels/{thread_id}/messages/{thread_id}")
        central_attachments = central_starter.get("attachments", [])
        if central_attachments:
            oldest = messages[-1]
            source_attachments = oldest.get("attachments", [])
            durable_image_names = {
                str(item.get("filename") or "") for item in central_attachments
                if str(item.get("content_type") or "").startswith("image/")
            }
            oldest["attachments"] = [
                item for item in source_attachments
                if str(item.get("filename") or "") not in durable_image_names
            ] + central_attachments
    return [{
        "id": str(item["id"]), "content": str(item.get("content") or ""),
        "author": str(item.get("author", {}).get("global_name") or item.get("author", {}).get("username") or "Unknown"),
        "timestamp": str(item.get("timestamp") or ""), "attachments": item.get("attachments", []),
        "embeds": item.get("embeds", []),
    } for item in reversed(messages)]


@app.post("/api/admin/feedback/tickets/{thread_id}/reply", dependencies=[Depends(require_bot_admin)])
async def reply_to_feedback_ticket(thread_id: int, payload: DiscordMessageRequest) -> dict[str, str]:
    await _require_feedback_thread(thread_id)
    message = await _send_discord_channel_message(thread_id, payload.content)
    return {"status": "sent", "message_id": str(message.get("id") or "")}


@app.put("/api/admin/feedback/tickets/{thread_id}/status", dependencies=[Depends(require_bot_admin)])
async def update_feedback_ticket_status(
    thread_id: int, payload: DiscordTicketStatusRequest, user=Depends(require_user)
) -> dict[str, str]:
    settings = state().settings
    if not settings.discord_guild_id:
        raise HTTPException(status_code=503, detail="Discord is not configured.")
    thread = await _require_feedback_thread(thread_id)
    await state().cache.set_discord_ticket_status(thread_id, settings.discord_guild_id, payload.status, user.id)
    label = payload.status.replace("_", " ").title()
    await _send_discord_channel_message(thread_id, f"**Ticket status updated: {label}**")
    await _apply_feedback_ticket_state(thread, payload.status)
    mirror = await state().cache.feedback_mirror_for_central_thread(thread_id)
    origin_thread_id = int(mirror.get("origin_thread_id") or 0) if mirror else 0
    if origin_thread_id and origin_thread_id != thread_id:
        origin_thread = await _discord_api(
            "GET", f"/channels/{origin_thread_id}", bot_token=_public_bot_token()
        )
        await _apply_feedback_ticket_state(
            origin_thread, payload.status, bot_token=_public_bot_token()
        )
    return {"status": payload.status}


async def _apply_feedback_ticket_state(
    thread: dict[str, Any], status: str, *, bot_token: str | None = None
) -> None:
    forum = await _discord_api("GET", f"/channels/{int(thread['parent_id'])}", bot_token=bot_token)
    tag_ids = {
        str(tag.get("name") or "").casefold(): str(tag["id"])
        for tag in forum.get("available_tags", [])
        if tag.get("id")
    }
    completed_tag = tag_ids.get("completed")
    in_progress_tag = tag_ids.get("in-progress")
    applied_tags = [str(tag_id) for tag_id in thread.get("applied_tags", [])]
    applied_tags = [tag_id for tag_id in applied_tags if tag_id not in {completed_tag, in_progress_tag}]
    status_tag = completed_tag if status == "resolved" else in_progress_tag if status == "in_progress" else None
    if status_tag:
        applied_tags.append(status_tag)
    await _discord_api("PATCH", f"/channels/{int(thread['id'])}", bot_token=bot_token, json_payload={
        "archived": status == "resolved",
        "applied_tags": applied_tags[:5],
    })


@app.post("/api/activity", status_code=204)
async def website_activity() -> None:
    return None


@app.post("/api/analytics/language", status_code=204)
async def website_language_measurement(
    payload: LanguageMeasurementRequest,
    request: Request,
) -> None:
    visitor_id = request.cookies.get(VISITOR_COOKIE_NAME, "")
    if re.fullmatch(r"[a-f0-9]{32}", visitor_id) is None:
        return None
    visitor_hash = hashlib.sha256(visitor_id.encode("ascii")).hexdigest()
    await state().cache.record_website_language(visitor_hash, payload.language.lower())
    return None


def _begin_discord_login(settings: Settings, provider: str = "sc_companion") -> RedirectResponse:
    state_token = oauth_state()
    response = RedirectResponse(build_discord_authorize_url(settings, state_token, provider), status_code=303)
    response.set_cookie(
        OAUTH_STATE_COOKIE_NAME,
        state_token,
        httponly=True,
        secure=settings.discord_redirect_uri.startswith("https://"),
        samesite="lax",
        max_age=300,
    )
    response.set_cookie(
        OAUTH_PROVIDER_COOKIE_NAME,
        provider,
        httponly=True,
        secure=settings.discord_redirect_uri.startswith("https://"),
        samesite="lax",
        max_age=300,
    )
    return response


@app.get("/auth/discord/login", response_model=None)
async def discord_login() -> RedirectResponse | HTMLResponse:
    settings = state().settings
    provider = "sc_companion" if sc_companion_auth_configured(settings) else "peep"
    if provider == "peep" and not discord_auth_configured(settings):
        raise HTTPException(status_code=503, detail="Discord OAuth is not configured.")
    if not human_verification_configured(settings):
        return _begin_discord_login(settings, provider)
    site_key = html.escape(settings.turnstile_site_key, quote=True)
    return HTMLResponse(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Human verification</title><script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
<style>body{{margin:0;background:#07131d;color:#e7f7ff;font:16px system-ui;display:grid;min-height:100vh;place-items:center}}
main{{width:min(420px,calc(100% - 40px));padding:28px;border:1px solid #247493;border-radius:12px;background:#0d2130}}
h1{{margin-top:0}}button{{margin-top:20px;padding:11px 18px;background:#26a9df;color:#031018;border:0;border-radius:6px;font-weight:700;cursor:pointer}}</style>
</head><body><main><h1>Verify you are human</h1><p>Complete this check before joining or linking Discord.</p>
<form method="post" action="/auth/discord/login"><div class="cf-turnstile" data-sitekey="{site_key}" data-theme="dark"></div>
<button type="submit">Continue with Discord</button></form></main></body></html>""")


@app.post("/auth/discord/login")
async def discord_login_verified(
    request: Request,
    turnstile_response: str | None = Form(default=None, alias="cf-turnstile-response"),
) -> RedirectResponse:
    settings = state().settings
    provider = "sc_companion" if sc_companion_auth_configured(settings) else "peep"
    if provider == "peep" and not discord_auth_configured(settings):
        raise HTTPException(status_code=503, detail="Discord OAuth is not configured.")
    if not human_verification_configured(settings):
        return _begin_discord_login(settings, provider)
    client_ip = request.client.host if request.client else None
    if not await verify_human(settings, turnstile_response or "", client_ip):
        raise HTTPException(status_code=400, detail="Human verification failed. Please go back and try again.")
    return _begin_discord_login(settings, provider)


@app.get("/auth/peep/login")
async def peep_login(request: Request) -> RedirectResponse:
    settings = state().settings
    user = current_user_from_request(request, settings)
    if user is None or not user.can_manage_admin or user.auth_provider == "peep":
        raise HTTPException(status_code=403, detail="Peep connection is available only to authorized bot managers.")
    if not discord_auth_configured(settings):
        raise HTTPException(status_code=503, detail="Peep OAuth is not configured.")
    return _begin_discord_login(settings, "peep")


@app.get("/auth/discord/callback")
async def discord_callback(
    request: Request,
    code: str,
    oauth_state_value: str = Query(alias="state"),
) -> RedirectResponse:
    settings = state().settings
    expected_state = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    if not expected_state or expected_state != oauth_state_value:
        raise HTTPException(status_code=400, detail="Discord login state did not match.")
    provider = request.cookies.get(OAUTH_PROVIDER_COOKIE_NAME, "sc_companion")
    if provider not in {"sc_companion", "peep"}:
        raise HTTPException(status_code=400, detail="Discord login provider did not match.")
    existing_user = current_user_from_request(request, settings)
    token_payload = await exchange_discord_code(settings, code, provider)
    user = await fetch_web_user(settings, str(token_payload.get("access_token")), provider)
    if provider == "peep":
        if existing_user is None or not existing_user.can_manage_admin:
            raise HTTPException(status_code=403, detail="Peep connection is available only to authorized bot managers.")
        if existing_user.id != user.id:
            raise HTTPException(status_code=403, detail="The Peep account must match the SC Companion login.")
    await state().cache.replace_user_managed_guilds(
        user.id,
        [asdict(guild) for guild in (user.guild_memberships or user.managed_guilds)],
    )
    secret = session_secret(settings)
    if not secret:
        raise HTTPException(status_code=503, detail="WEB_SESSION_SECRET or DISCORD_CLIENT_SECRET is required.")
    response = RedirectResponse("/")
    response.set_cookie(
        SESSION_COOKIE_NAME,
        encode_session(user, secret),
        httponly=True,
        secure=settings.discord_redirect_uri.startswith("https://"),
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
    )
    response.delete_cookie(OAUTH_STATE_COOKIE_NAME)
    response.delete_cookie(OAUTH_PROVIDER_COOKIE_NAME)
    return response


@app.post("/auth/logout")
async def logout() -> RedirectResponse:
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(SESSION_COOKIE_NAME)
    return response


@app.get("/api/commands")
async def commands() -> dict[str, str]:
    return {"markdown": COMMANDS_PATH.read_text(encoding="utf-8")}


@app.get("/api/updates")
async def citizen_updates() -> dict[str, Any]:
    return await state().updates.get_updates()


@app.get("/api/lookup")
async def lookup(query: str) -> dict[str, Any]:
    result = await state().sources.lookup(query)
    if result is None:
        not_found(f"No result found for {query}.")
    return encode(result)


@app.get("/api/autocomplete/ships")
async def autocomplete_ships(query: str = "") -> list[str]:
    return await state().sources.autocomplete_ships(query)


@app.get("/api/ships/facets")
async def ship_facets() -> dict[str, list[str]]:
    return await state().sources.ship_facets()


def ccu_store():
    return CcuStore(state().cache)


async def ccu_market():
    return await planner_market(state().warbonds, state().cache)


@app.get("/api/ccu/deals")
async def ccu_deals():
    return await ccu_market()


@app.post("/api/ccu/validate")
async def validate_ccu_draft(request: Planner):
    return request.model_dump()


@app.post("/api/ccu/routes/{goal_id}")
async def preview_ccu_routes(goal_id: str, request: Planner):
    # Guest plans remain stateless; only shared public market observations are stored.
    try:
        market = await ccu_market()
        return {"routes": find_routes(request, goal_id, market), "market_warning": market.get('warning', ''),
                "checked_at": market.get('checked_at')}
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.get("/api/me/ccu")
async def get_ccu_plan(user=Depends(require_user)):
    return Planner.model_validate(await ccu_store().ccu_plan(user.id)).model_dump()


@app.put("/api/me/ccu")
async def put_ccu_plan(request: Planner, user=Depends(require_user)):
    # Browser revisions prevent a second tab from silently overwriting a plan.
    if not await ccu_store().save_ccu_plan(user.id, request.revision, request.model_dump()):
        raise HTTPException(status_code=409, detail="Plan changed in another tab. Reload before editing.")
    return {**request.model_dump(), "revision": request.revision + 1}


@app.get("/api/me/ccu/routes/{goal_id}")
async def get_ccu_routes(goal_id: str, user=Depends(require_user)):
    plan = Planner.model_validate(await ccu_store().ccu_plan(user.id))
    try:
        return {"revision": plan.revision, "routes": find_routes(plan, goal_id, await ccu_market())}
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@app.post("/api/me/ccu/reserve/{goal_id}/{mode}")
async def reserve_ccu_route(goal_id: str, mode: str, revision: int, user=Depends(require_user)):
    plan = Planner.model_validate(await ccu_store().ccu_plan(user.id))
    if revision != plan.revision:
        raise HTTPException(status_code=409, detail="Plan changed. Find routes again before reserving.")
    try:
        route = next((r for r in find_routes(plan, goal_id, await ccu_market()) if r["mode"] == mode), None)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    if route is None:
        raise HTTPException(status_code=422, detail="No eligible route to reserve.")
    goal = next(g for g in plan.goals if g.id == goal_id)
    from src.ccu_planner import Ship
    if not any(s.name == route['base']['ship'] for s in plan.ships):
        plan.ships.append(Ship(name=route['base']['ship'], value=route['base_value']))
    if route["base"]["id"].startswith("suggested:"):
        from uuid import uuid4
        from src.ccu_planner import Base
        route["base"]["id"] = str(uuid4())
        plan.bases.append(Base.model_validate(route["base"]))
    goal.reserved_base = route["base"]["id"]
    goal.reserved_ccus = [e["id"] for e in route["steps"] if e["id"]]
    goal.saved_path = [route["base"]["ship"]] + [e["target"] for e in route["steps"]]
    return await put_ccu_plan(Planner.model_validate(plan.model_dump()), user)



@app.get("/api/ships/warbonds")
async def active_warbonds(refresh: bool = False) -> dict[str, Any]:
    return await state().warbonds.active(force_refresh=refresh)


@app.get("/api/ships")
async def ships(
    query: str | None = None,
    manufacturer: str | None = None,
    vehicle_type: str | None = None,
    size: str | None = None,
    role: str | None = None,
    status: str | None = None,
    sort_by: str = "name",
    min_cargo: float | None = Query(default=None, ge=0),
    max_cargo: float | None = Query(default=None, ge=0),
    limit: int = Query(default=24, ge=1, le=100),
    page: int = Query(default=1, ge=1),
) -> list[dict[str, Any]]:
    if min_cargo is not None and max_cargo is not None and min_cargo > max_cargo:
        raise HTTPException(status_code=422, detail="Minimum cargo cannot be greater than maximum cargo.")
    results = await state().sources.search_ships(
            query,
            manufacturer,
            vehicle_type,
            size,
            role,
            status,
            min_cargo,
            max_cargo,
            1000,
            1,
        )
    if sort_by == "cargo":
        results = sorted(results, key=lambda ship: float(ship.cargo_capacity or 0), reverse=True)
    elif sort_by == "manufacturer":
        results = sorted(results, key=lambda ship: ((ship.manufacturer or "").lower(), ship.name.lower()))
    elif sort_by == "size":
        results = sorted(results, key=lambda ship: ((ship.size or "").lower(), ship.name.lower()))
    else:
        results = sorted(results, key=lambda ship: ship.name.lower())
    start = max(0, (page - 1) * limit)
    return encode(results[start : start + limit])


@app.get("/api/ships/{name}")
async def ship(name: str) -> dict[str, Any]:
    result = await state().sources.lookup_ship(name)
    if result is None:
        not_found(f"No ship or vehicle found for {name}.")
    return encode(result)


@app.get("/api/me/ships")
async def my_ships(user=Depends(require_user)) -> list[dict[str, Any]]:
    ships = await state().cache.user_ships(user.id)
    repaired = False
    for ship in ships:
        try:
            display_name = _ship_display_name(str(ship.get("name") or ""))
            display_loaner_for = _ship_display_name(str(ship.get("loaner_for") or "")) if ship.get("loaner_for") else None
            cleaned_notes = _clean_redundant_loaner_note(
                ship.get("notes"),
                display_loaner_for,
            ) if ship.get("ownership_type") == "loaner" else ship.get("notes")
            if display_name and (
                display_name != ship.get("name")
                or display_loaner_for != ship.get("loaner_for")
                or cleaned_notes != ship.get("notes")
            ):
                await state().cache.save_user_ship(
                    user.id,
                    display_name,
                    str(ship.get("ownership_type") or "in_game"),
                    ship.get("manufacturer"),
                    ship.get("role"),
                    ship.get("source_name"),
                    ship.get("source_url"),
                    ship.get("image_url"),
                    cleaned_notes,
                    display_loaner_for,
                )
                if display_name != ship.get("name"):
                    await state().cache.delete_user_ship(user.id, str(ship.get("name")))
                ship["name"] = display_name
                ship["loaner_for"] = display_loaner_for
                ship["notes"] = cleaned_notes
                repaired = True
            if not _ship_image_needs_refresh(ship.get("image_url")) and ship.get("manufacturer") and _has_ship_basic_info(ship.get("role")):
                if ship.get("ownership_type") == "pledged":
                    repaired = await _sync_auto_loaners(user.id, str(ship.get("name") or ""), "pledged") or repaired
                continue
            detail = await state().sources.lookup_ship(str(ship.get("name") or ""))
            if ship.get("ownership_type") == "pledged":
                repaired = await _sync_auto_loaners(
                    user.id,
                    str(ship.get("name") or ""),
                    "pledged",
                    detail.status if detail else None,
                ) or repaired
            if detail is None:
                continue
            await state().cache.save_user_ship(
                user.id,
                _ship_display_name(detail.name),
                str(ship.get("ownership_type") or "in_game"),
                detail.manufacturer or ship.get("manufacturer"),
                _ship_basic_info(detail) or ship.get("role"),
                detail.source_name or ship.get("source_name"),
                detail.source_url or ship.get("source_url"),
                detail.image_url,
                ship.get("notes"),
                _ship_display_name(str(ship.get("loaner_for") or "")) if ship.get("loaner_for") else None,
            )
            repaired = True
        except Exception:
            logging.exception("Could not enrich saved ship %r for user %s", ship.get("name"), user.id)
    return await state().cache.user_ships(user.id) if repaired else ships


def _ship_image_needs_refresh(image_url: object) -> bool:
    value = str(image_url or "").strip().lower()
    return not value or "/thumb/" in value or "store_small" in value


@app.put("/api/me/ships")
async def save_my_ship(request: ShipOwnershipRequest, user=Depends(require_user)) -> dict[str, str]:
    ownership_type = request.ownership_type.strip().lower()
    if ownership_type not in {"pledged", "loaner", "in_game"}:
        raise HTTPException(status_code=422, detail="Ship ownership type must be pledged, loaner, or in_game.")
    ship_name = request.name.strip()
    display_name = _ship_display_name(ship_name)
    quantity = request.quantity
    if request.increment:
        existing = next(
            (ship for ship in await state().cache.user_ships(user.id) if _normalize_text(ship.get("name")) == _normalize_text(display_name)),
            None,
        )
        quantity = int(existing.get("quantity") or 1) + 1 if existing else 1
    await state().cache.save_user_ship(
        user.id,
        display_name,
        ownership_type,
        request.manufacturer.strip() if request.manufacturer else None,
        _ship_basic_info_from_values(
            request.role,
            request.vehicle_type,
            request.size,
            request.status,
            request.cargo_capacity,
        ),
        request.source_name.strip() if request.source_name else None,
        str(request.source_url).strip() if request.source_url else None,
        str(request.image_url).strip() if request.image_url else None,
        request.notes.strip() if request.notes else None,
        None,
        quantity,
    )
    await _sync_auto_loaners(user.id, display_name, ownership_type, request.status)
    return {"status": "saved"}


@app.post("/api/me/ships/import/rsi")
async def import_rsi_pledges(request: RsiPledgeImportRequest, user=Depends(require_user)) -> dict[str, Any]:
    imported: list[str] = []
    skipped: list[str] = []
    removed: list[str] = []
    candidates: set[str] = {
        cleaned
        for value in request.candidates[:500]
        if (cleaned := _clean_rsi_pledge_ship_name(value))
    }
    for page in request.pages:
        candidates.update(_extract_rsi_pledge_ship_names(page))
    if not candidates:
        raise HTTPException(status_code=400, detail="No ship or vehicle candidates were supplied.")
    resolved_candidates: list[tuple[str, Any]] = []
    for candidate in sorted(candidates, key=str.lower):
        try:
            detail = await _resolve_imported_ship(candidate)
        except Exception:
            logging.exception("Could not resolve RSI hangar candidate %r for user %s", candidate, user.id)
            detail = None
        resolved_candidates.append((candidate, detail))
    for candidate, detail in resolved_candidates:
        if detail is None:
            skipped.append(candidate)
            continue
        display_name = _ship_display_name(detail.name)
        try:
            await state().cache.save_user_ship(
                user.id,
                display_name,
                "pledged",
                detail.manufacturer,
                _ship_basic_info(detail),
                detail.source_name,
                detail.source_url,
                detail.image_url,
                None,
                None,
            )
        except Exception:
            logging.exception("Could not save imported ship %r for user %s", display_name, user.id)
            skipped.append(candidate)
            continue
        try:
            await _sync_auto_loaners(user.id, display_name, "pledged", detail.status)
        except Exception:
            logging.exception("Could not sync loaners for imported ship %r for user %s", display_name, user.id)
        imported.append(display_name)
    # Candidate-based imports come from the extension's complete paginated scan.
    # Saved HTML uploads remain additive because users may upload only some pages.
    import_complete = bool(imported) and request.authoritative
    if request.candidates and import_complete:
        protected_names = _rsi_import_protected_names(candidates, imported)
        existing_ships = await state().cache.user_ships(user.id)
        for ship in existing_ships:
            if ship.get("ownership_type") != "pledged":
                continue
            ship_name = str(ship.get("name") or "").strip()
            if not ship_name or _normalize_text(ship_name) in protected_names:
                continue
            try:
                await state().cache.delete_user_ship(user.id, ship_name)
                await state().cache.delete_user_loaners_for_ship(user.id, ship_name)
                removed.append(ship_name)
            except Exception:
                logging.exception("Could not remove stale pledged ship %r for user %s", ship_name, user.id)
    result = {
        "status": "imported" if imported else "no_recognized_ships",
        "complete": import_complete,
        "candidates": sorted(candidates, key=str.lower),
        "imported": sorted(set(imported), key=str.lower),
        "skipped": sorted(set(skipped), key=str.lower),
        "removed": sorted(set(removed), key=str.lower),
    }
    if request.diagnostics is not None:
        await _record_rsi_import_health(
            request.diagnostics,
            "success" if imported else "no_recognized_ships",
            len(result["imported"]),
            len(result["skipped"]),
        )
    return result


@app.post("/api/me/ships/import/rsi/diagnostics")
async def report_rsi_import_diagnostics(
    request: RsiImportDiagnosticReport,
    _user=Depends(require_user),
) -> dict[str, str]:
    await _record_rsi_import_health(request.diagnostics, request.outcome, 0, 0)
    return {"status": "recorded"}


async def _record_rsi_import_health(
    diagnostics: RsiImportDiagnostics,
    outcome: str,
    imported: int,
    skipped: int,
) -> dict[str, Any]:
    previous = await state().cache.get(RSI_IMPORT_HEALTH_KEY) or {}
    fingerprint = diagnostics.markup_fingerprint.lower()
    previous_fingerprint = str(previous.get("markup_fingerprint") or "").lower()
    fingerprint_changed = bool(previous_fingerprint and fingerprint != previous_fingerprint)
    scan_complete = diagnostics.page_count > 0 and diagnostics.scanned_pages == diagnostics.page_count
    healthy = outcome == "success" and scan_complete and diagnostics.typed_candidates > 0 and imported > 0
    status = "healthy" if healthy else "warning"
    payload = {
        "status": status,
        "checked_at": int(time.time()),
        "outcome": outcome,
        "connector_version": diagnostics.connector_version,
        "parser_version": diagnostics.parser_version,
        "page_count": diagnostics.page_count,
        "scanned_pages": diagnostics.scanned_pages,
        "pledge_count": diagnostics.pledge_count,
        "typed_candidates": diagnostics.typed_candidates,
        "imported": imported,
        "skipped": skipped,
        "markup_fingerprint": fingerprint,
        "previous_fingerprint": previous_fingerprint or None,
        "fingerprint_changed": fingerprint_changed,
    }
    await state().cache.set(RSI_IMPORT_HEALTH_KEY, payload, 315360000)
    if fingerprint_changed or not healthy:
        title = "RSI Import Markup Changed" if fingerprint_changed else "RSI Import Parser Warning"
        await state().cache.add_audit_event(
            title,
            {
                "Status": status,
                "Outcome": outcome,
                "Connector": diagnostics.connector_version,
                "Parser": diagnostics.parser_version,
                "Pages": f"{diagnostics.scanned_pages}/{diagnostics.page_count}",
                "Pledges": diagnostics.pledge_count,
                "Candidates": diagnostics.typed_candidates,
                "Imported": imported,
                "Skipped": skipped,
                "Fingerprint": fingerprint,
                "Previous Fingerprint": previous_fingerprint or "none",
            },
            "ships",
        )
    return payload


def _rsi_import_protected_names(candidates: set[str], imported: list[str]) -> set[str]:
    protected = {_normalize_text(name) for name in [*candidates, *imported]}
    for candidate in candidates:
        protected.update(_normalize_text(name) for name in _rsi_import_lookup_candidates(candidate))
    return protected


async def _resolve_imported_ship(candidate: str) -> Any:
    for name in _rsi_import_lookup_candidates(candidate):
        results = await state().sources.search_ships(query=name, limit=5)
        if results:
            normalized = _normalize_text(name)
            exact = next(
                (
                    ship
                    for ship in results
                    if _normalize_text(ship.name) == normalized
                    or _normalize_text(_ship_display_name(ship.name)) == normalized
                ),
                None,
            )
            return exact or results[0]
    for name in _rsi_import_lookup_candidates(candidate):
        detail = await state().sources.lookup_ship(name)
        if detail is not None:
            return detail
    return None


@app.delete("/api/me/ships/{ship_name}")
async def delete_my_ship(ship_name: str, user=Depends(require_user)) -> dict[str, str]:
    await state().cache.delete_user_ship(user.id, ship_name)
    await state().cache.delete_user_loaners_for_ship(user.id, ship_name)
    return {"status": "removed"}


async def _sync_auto_loaners(
    user_id: int,
    ship_name: str,
    ownership_type: str,
    status_hint: str | None = None,
) -> bool:
    loaner_names = SHIP_LOANERS.get(_normalize_text(ship_name), [])
    if not loaner_names:
        return False
    if ownership_type != "pledged":
        await state().cache.delete_user_loaners_for_ship(user_id, ship_name)
        return True
    detail = None
    if not _ship_is_in_concept(status_hint):
        detail = await state().sources.lookup_ship(ship_name)
        if not _ship_is_in_concept(detail.status if detail else None):
            await state().cache.delete_user_loaners_for_ship(user_id, ship_name)
            return True
    existing_ships = await state().cache.user_ships(user_id)
    existing_by_name = {
        _normalize_text(existing.get("name")): existing
        for existing in existing_ships
    }
    changed = False
    for loaner_name in loaner_names:
        loaner_display_name = _ship_display_name(loaner_name)
        existing = existing_by_name.get(_normalize_text(loaner_name)) or existing_by_name.get(_normalize_text(loaner_display_name))
        if existing and existing.get("loaner_for") != ship_name:
            continue
        loaner = await state().sources.lookup_ship(loaner_name)
        await state().cache.save_user_ship(
            user_id,
            _ship_display_name(loaner.name if loaner else loaner_display_name),
            "loaner",
            loaner.manufacturer if loaner else None,
            _ship_basic_info(loaner) if loaner else None,
            loaner.source_name if loaner else "RSI Loaner Ship Matrix",
            loaner.source_url if loaner else "https://support.robertsspaceindustries.com/hc/en-us/articles/360003093114-Loaner-Ship-Matrix",
            loaner.image_url if loaner else None,
            None,
            ship_name,
        )
        changed = True
    return changed


def _normalize_text(value: object) -> str:
    return " ".join(str(value or "").lower().replace("-", " ").split())


def _clean_redundant_loaner_note(notes: object, loaner_for: str | None) -> str | None:
    value = str(notes or "").strip()
    if not value:
        return None
    if loaner_for and _normalize_text(value) == _normalize_text(f"Loaner for {loaner_for}"):
        return None
    return value


def _extract_rsi_pledge_ship_names(page_html: str) -> set[str]:
    candidates: set[str] = set()
    candidates.update(_extract_rsi_typed_item_ship_names(page_html))
    candidates.update(_extract_rsi_pledge_ship_names_from_links(page_html))
    candidates.update(_extract_rsi_pledge_ship_names_from_json(page_html))
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page_html))
    text = re.sub(r"\s+", " ", text)
    candidates.update(_extract_rsi_pledge_ship_names_from_blocks(text))
    patterns = [
        r"(?:Contains|Also Contains)\s*:?\s+([^$<>]{2,120}?)(?=\s+(?:Also Contains|Standalone Ship|Package|Serial|Insurance|Starting Money|Hangar|Downloadable|Contains|$))",
        r"(?:Standalone Ship|Game Package|Package)\s*[-:]\s*([^$<>]{2,100}?)(?=\s+(?:Attributed|Created|Serial|Insurance|Contains|$))",
        r"Ship\s*[:\-]\s*([^$<>]{2,100}?)(?=\s+(?:Serial|Insurance|Contains|$))",
    ]
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            for name in re.split(r"\s+(?:and|&|\+)\s+", match.group(1)):
                cleaned = _clean_rsi_pledge_ship_name(name)
                if cleaned:
                    candidates.add(cleaned)
    return candidates


def _extract_rsi_typed_item_ship_names(page_html: str) -> set[str]:
    candidates: set[str] = set()
    item_starts = [
        match.start()
        for match in re.finditer(r'''<[^>]+class=["'][^"']*\bitem\b[^"']*["'][^>]*>''', page_html, flags=re.IGNORECASE)
    ]
    for index, start in enumerate(item_starts):
        end = min(item_starts[index + 1] if index + 1 < len(item_starts) else len(page_html), start + 2400)
        block = page_html[start:end]
        kind_match = re.search(r'''class=["'][^"']*\bkind\b[^"']*["'][^>]*>([\s\S]{0,240}?)</[^>]+>''', block, flags=re.IGNORECASE)
        title_match = re.search(r'''class=["'][^"']*\btitle\b[^"']*["'][^>]*>([\s\S]{0,240}?)</[^>]+>''', block, flags=re.IGNORECASE)
        if not kind_match or not title_match:
            continue
        kind_text = html.unescape(re.sub(r"<[^>]+>", " ", kind_match.group(1)))
        if not re.search(r"\b(?:ship|vehicle)\b", kind_text, flags=re.IGNORECASE):
            continue
        title_text = html.unescape(re.sub(r"<[^>]+>", " ", title_match.group(1)))
        cleaned = _clean_rsi_pledge_ship_name(title_text)
        if cleaned:
            candidates.add(cleaned)
    return candidates


def _extract_rsi_pledge_ship_names_from_links(page_html: str) -> set[str]:
    candidates: set[str] = set()
    for match in re.finditer(r"/pledge/ships/[^\"'<> ]+/([^\"'<>?#]+)", page_html, flags=re.IGNORECASE):
        slug = html.unescape(match.group(1))
        cleaned = _clean_rsi_pledge_ship_name(slug.replace("-", " "))
        if cleaned:
            candidates.add(cleaned)
    return candidates


def _extract_rsi_pledge_ship_names_from_blocks(text: str) -> set[str]:
    candidates: set[str] = set()
    block_pattern = (
        r"(?P<kind>Standalone Ship|Game Package|Package)\s+"
        r"(?P<body>.{0,900}?)(?=\s+(?:Standalone Ship|Game Package|Package|Upgrade|Add-Ons|Paints|$))"
    )
    for block in re.finditer(block_pattern, text, flags=re.IGNORECASE):
        body = block.group("body")
        for pattern in (
            r"(?:Contains|Also Contains)\s*:?\s+([^$<>]{2,140}?)(?=\s+(?:Also Contains|Attributed|Created|Serial|Insurance|Starting Money|Hangar|Downloadable|Contains|$))",
            r"^\s*[-:]?\s*([^$<>]{2,120}?)(?=\s+(?:Attributed|Created|Serial|Insurance|Contains|$))",
        ):
            for match in re.finditer(pattern, body, flags=re.IGNORECASE):
                cleaned = _clean_rsi_pledge_ship_name(match.group(1))
                if cleaned:
                    candidates.add(cleaned)
    return candidates


def _extract_rsi_pledge_ship_names_from_json(page_html: str) -> set[str]:
    candidates: set[str] = set()
    for key in ("name", "title", "label"):
        pattern = rf'"{key}"\s*:\s*"([^"]{{2,120}})"'
        for match in re.finditer(pattern, page_html, flags=re.IGNORECASE):
            raw_value = match.group(1).encode("utf-8").decode("unicode_escape", errors="ignore")
            # RSI pages contain JSON labels for paints, equipment, flair, currencies,
            # navigation, and recommendations. Only pledge titles that explicitly
            # identify a ship or ship-bearing package belong in the hangar import.
            if not re.match(r"^\s*(?:Standalone Ship|Game Package|Package)\s*(?:[-:]|\s)", raw_value, flags=re.IGNORECASE):
                continue
            cleaned = _clean_rsi_pledge_ship_name(raw_value)
            if cleaned:
                candidates.add(cleaned)
    return candidates


def _clean_rsi_pledge_ship_name(name: str) -> str | None:
    value = " ".join(name.split())
    value = re.sub(r"^(?:Standalone Ship|Package|Upgrade|Ship)\s*[-:]\s*", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(?:with Lifetime Insurance|with Lifetime|Lifetime Insurance|Best In Show|BIS|ILW|IAE|Warbond|Edition|Paint|Poster|Model|Serial|LTI)\b.*$", "", value, flags=re.IGNORECASE).strip(" -:,.")
    if not value or len(value) < 2:
        return None
    if len(value) > 72 or len(value.split()) > 10:
        return None
    blocked_words = {"insurance", "hangar", "poster", "paint", "skin", "flair", "manual", "downloadable"}
    blocked_terms = {
        "add on",
        "add-on",
        "attributed",
        "canadian dollar",
        "created",
        "download",
        "downloadable",
        "english",
        "figurine",
        "flair",
        "gift card",
        "gold livery",
        "hangar",
        "name reservation",
        "paint",
        "plushie",
        "poster",
        "pound sterling",
        "referral reward",
        "self land",
        "skin",
        "store",
        "subscriber",
        "support",
        "upgrade",
        "united states dollar",
    }
    normalized = _normalize_text(value)
    if re.search(r"\bto\b.*\b(?:year|insurance)\b|\b\d+\s*year\b", normalized):
        return None
    if normalized in blocked_words or any(term in normalized for term in blocked_terms):
        return None
    return value


def _rsi_import_lookup_candidates(value: str) -> list[str]:
    cleaned = _clean_rsi_pledge_ship_name(value) or value
    candidates = [cleaned, _ship_display_name(cleaned)]
    normalized = _normalize_text(cleaned)
    package_markers = [
        "starter pack",
        "starter package",
        "game package",
        "pack",
        "package",
    ]
    simplified = cleaned
    for marker in package_markers:
        simplified = re.sub(rf"\b{re.escape(marker)}\b", "", simplified, flags=re.IGNORECASE)
    simplified = " ".join(simplified.split()).strip(" -:,.")
    if simplified:
        candidates.extend([simplified, _ship_display_name(simplified)])
    if " - " in cleaned:
        candidates.append(cleaned.split(" - ")[-1].strip())
    result: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            continue
        key = _normalize_text(candidate)
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result


def _ship_is_in_concept(status: object) -> bool:
    return _normalize_text(status) == "in concept"


def _ship_basic_info(ship: Any) -> str | None:
    role = " / ".join(str(value) for value in [getattr(ship, "career", None), getattr(ship, "role", None)] if value)
    return _ship_basic_info_from_values(
        role,
        getattr(ship, "vehicle_type", None),
        getattr(ship, "size", None),
        getattr(ship, "status", None),
        getattr(ship, "cargo_capacity", None),
    )


def _ship_basic_info_from_values(
    role: object,
    vehicle_type: object,
    size: object,
    status: object,
    cargo_capacity: object,
) -> str | None:
    parts = [role, vehicle_type, size, status]
    if cargo_capacity is not None and cargo_capacity != "":
        parts.append(f"{cargo_capacity} SCU")
    return " | ".join(str(part) for part in parts if part) or None


def _has_ship_basic_info(value: object) -> bool:
    return " | " in str(value or "")


def _ship_display_name(name: str) -> str:
    value = " ".join(str(name or "").split())
    for prefix in SHIP_DISPLAY_PREFIXES:
        if value.startswith(prefix):
            return value.removeprefix(prefix).strip()
    return value


@app.get("/api/commodities/{name}")
async def commodity(
    name: str,
    system: str | None = None,
    purchase_system: str | None = None,
    sell_system: str | None = None,
) -> dict[str, Any]:
    result = await state().sources.lookup_commodity(name, system, purchase_system, sell_system)
    if result is None:
        not_found(f"No commodity found for {name}.")
    return encode(result)


@app.get("/api/autocomplete/commodities")
async def autocomplete_commodities(query: str = "") -> list[str]:
    return await state().sources.autocomplete_commodities(query)


@app.get("/api/mining/{material}")
async def mining(material: str, system: str | None = None, planet: str | None = None) -> dict[str, Any]:
    terms = _mining_multi_search_terms(material)
    result = None
    if len(terms) == 1 and not _has_mining_multi_separator(material):
        result = await state().sources.lookup_mining_material(material, system, planet)
        if result is None:
            terms = _mining_space_search_terms(material)

    if len(terms) > 1:
        return await multi_mining_signature_payload(material, terms)

    if result is None:
        result = await state().sources.lookup_mining_material(material, system, planet)
    if result is None:
        not_found(f"No mining material found for {material}.")
    return encode(await apply_community_mining_locations(state().cache, result))


async def multi_mining_signature_payload(query: str, terms: list[str]) -> dict[str, Any]:
    results = []
    missing = []
    location_materials: dict[tuple[str, str], set[str]] = {}
    for term in terms:
        result = await state().sources.lookup_mining_material(term)
        if result is None:
            missing.append(term)
            continue
        result = await apply_community_mining_locations(state().cache, result)
        results.append(
            {
                "term": term,
                "material": result.material_name,
                "signatures": _mining_term_signatures(result, term),
            }
        )
        groups = result.location_groups or []
        if groups:
            for group in groups:
                locations = [*group.lagrange_points, *group.planets, *group.moons, *group.points_of_interest]
                for location in locations:
                    location_materials.setdefault((group.system, location), set()).add(result.material_name)
        else:
            locations = [*result.lagrange_points, *result.planets, *result.moons, *result.points_of_interest]
            for location in locations:
                location_materials.setdefault(("", location), set()).add(result.material_name)

    shared_signatures = _shared_mining_signatures([result["signatures"] for result in results])
    ranked_locations = sorted(
        (
            {"system": system or None, "location": location, "materials": sorted(materials), "match_count": len(materials)}
            for (system, location), materials in location_materials.items()
        ),
        key=lambda item: (-item["match_count"], str(item["system"] or ""), item["location"]),
    )[:30]
    return {
        "result_type": "multi_mining_signatures",
        "material_name": "Mining Signature Match",
        "query": query,
        "materials": _unique_preserve_order([result["material"] for result in results]),
        "missing": missing,
        "rock_signatures": shared_signatures,
        "ranked_locations": ranked_locations,
        "source_name": "Star Citizen Wiki mining signatures",
    }


@app.post("/api/mining/community", dependencies=[Depends(require_change_admin)])
async def mining_community(payload: MiningCommunityRequest, request: Request) -> dict[str, str]:
    await add_community_mining_location(state().cache, payload.model_dump())
    await state().cache.add_audit_event(
        "Website Mining Location Added",
        {
            "User": _website_audit_user(current_user_from_request(request, state().settings)),
            "Material": payload.material,
            "System": payload.system,
            "Location Type": payload.location_type,
            "Location": payload.location,
            "Reported By": payload.reported_by,
        },
        "mining",
    )
    return {"status": "saved"}


@app.get("/api/me/refinery-orders")
async def my_refinery_orders(user=Depends(require_user)) -> list[dict[str, Any]]:
    return await state().cache.user_refinery_orders(user.id)


@app.post("/api/me/refinery-orders")
async def save_my_refinery_order(
    payload: RefineryOrderRequest,
    user=Depends(require_user),
) -> dict[str, Any]:
    values = payload.model_dump()
    order_id = await state().cache.save_user_refinery_order(user.id, values)
    return {"status": "saved", "id": order_id}


@app.put("/api/me/refinery-orders/{order_id}/status")
async def update_my_refinery_order_status(
    order_id: int,
    payload: RefineryOrderStatusRequest,
    user=Depends(require_user),
) -> dict[str, str]:
    status = payload.status.strip().lower()
    if status not in {"refining", "ready", "collected", "sold", "archived"}:
        raise HTTPException(status_code=422, detail="Unsupported refinery order status.")
    if not await state().cache.update_user_refinery_order_status(user.id, order_id, status):
        not_found("Refinery order not found.")
    return {"status": "updated"}


@app.delete("/api/me/refinery-orders/{order_id}")
async def delete_my_refinery_order(order_id: int, user=Depends(require_user)) -> dict[str, str]:
    if not await state().cache.delete_user_refinery_order(user.id, order_id):
        not_found("Refinery order not found.")
    return {"status": "deleted"}


@app.get("/api/autocomplete/mining-materials")
async def autocomplete_mining_materials(query: str = "") -> list[str]:
    return await state().sources.autocomplete_mining_materials(query)


@app.get("/api/blueprints")
async def blueprints(
    query: str | None = None,
    category: str | None = None,
    material: str | None = None,
    mission_type: str | None = None,
    contractor: str | None = None,
    location: str | None = None,
    limit: int = Query(default=12, ge=1, le=50),
    page: int = Query(default=1, ge=1),
) -> list[dict[str, Any]]:
    return encode(
        await state().sources.lookup_blueprints(
            query,
            category,
            material,
            mission_type,
            contractor,
            location,
            limit,
            page,
        )
    )


@app.get("/api/autocomplete/blueprints")
async def autocomplete_blueprints(query: str = "") -> list[str]:
    return await state().sources.autocomplete_blueprints(query)


@app.post("/api/blueprints/import/text")
async def import_blueprints_from_text(request: BlueprintTextImportRequest) -> dict[str, Any]:
    return {
        "ocr_available": True,
        "ocr_text": request.text,
        "matches": encode(await _match_blueprints_from_text(request.text)),
    }


@app.post("/api/blueprints/import/images")
async def import_blueprints_from_images(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    ocr_text, ocr_error = await _ocr_blueprint_images(files)
    return {
        "ocr_available": ocr_error is None,
        "ocr_error": ocr_error,
        "ocr_text": ocr_text,
        "matches": encode(await _match_blueprints_from_text(ocr_text)) if ocr_text.strip() else [],
    }


@app.get("/api/me/blueprints")
async def my_blueprints(user=Depends(require_user)) -> list[dict[str, Any]]:
    return await state().cache.user_blueprints(user.id)


@app.put("/api/me/blueprints")
async def save_my_blueprint(request: BlueprintOwnershipRequest, user=Depends(require_user)) -> dict[str, str]:
    await state().cache.save_user_blueprint(
        user.id,
        request.name.strip(),
        request.category.strip() if request.category else None,
        request.source_name.strip() if request.source_name else None,
        str(request.source_url).strip() if request.source_url else None,
    )
    return {"status": "saved"}


@app.delete("/api/me/blueprints/{blueprint_name}")
async def delete_my_blueprint(blueprint_name: str, user=Depends(require_user)) -> dict[str, str]:
    await state().cache.delete_user_blueprint(user.id, blueprint_name)
    return {"status": "removed"}


@app.get("/api/me/inventory")
async def my_inventory(
    location: str | None = None,
    category: str | None = None,
    query: str | None = None,
    sort_by: str = "name",
    item_type: str | None = None,
    user=Depends(require_user),
) -> list[dict[str, Any]]:
    return await _web_inventory_items(user.id, location, category, query, sort_by, item_type)


async def _web_inventory_items(
    user_id: int,
    location: str | None,
    category: str | None,
    query: str | None,
    sort_by: str,
    item_type: str | None,
) -> list[dict[str, Any]]:
    selected_type = (item_type or "").strip()
    catalog_type_filter = selected_type.casefold() in CATALOG_INVENTORY_ITEM_TYPES
    cache = state().cache
    await cache.backfill_user_inventory_item_types(user_id, _resolve_missing_inventory_item_type)
    items = await cache.user_inventory_items(
        user_id,
        location.strip() if location else None,
        category.strip() if category else None,
        query.strip() if query else None,
        sort_by,
        item_type=None if catalog_type_filter else selected_type or None,
    )
    for item in items:
        if not str(item.get("item_type") or "").strip() and item.get("category"):
            catalog_type = _inventory_type_from_catalog(item["name"], item["category"])
            if catalog_type:
                item["item_type"] = catalog_type
    if catalog_type_filter:
        return [item for item in items if _normalize_text(item.get("item_type")) == selected_type.casefold()]
    return items


@app.get("/api/me/inventory/facets")
async def my_inventory_facets(user=Depends(require_user)) -> dict[str, list[str]]:
    cache = state().cache
    await cache.backfill_user_inventory_item_types(user.id, _resolve_missing_inventory_item_type)
    facets = await cache.user_inventory_facets(user.id)
    categories = {_normalize_text(value) for value in facets["categories"]}
    item_types = {_normalize_text(value) for value in facets["item_types"]}
    if "attachments" not in item_types and categories & {"weapons", "personal weapons"}:
        facets["item_types"].append("Attachments")
    if "core" not in item_types and "armor" in categories:
        facets["item_types"].append("Core")
    facets["item_types"].sort(key=str.casefold)
    return facets


@app.get("/api/me/inventory/catalog")
async def inventory_catalog_suggestions(
    query: str = Query(default="", max_length=120),
    category: str = Query(min_length=1, max_length=40),
    limit: int = Query(default=12, ge=1, le=25),
    user=Depends(require_user),
) -> list[dict[str, Any]]:
    """Autocomplete manual entry from the bundled Data.p4k catalog."""
    del user
    clean_query = " ".join(query.split())
    clean_category = " ".join(category.split())
    if not clean_category:
        raise HTTPException(status_code=422, detail="Select a category before searching the game catalog.")
    if len(clean_query) < 2:
        return []
    query_norm = _normalize_text(clean_query)
    clean_category = clean_category.casefold()
    query_words = re.findall(r"[a-z0-9]+", query_norm)

    candidates: list[tuple[ItemLocatorResult, str, str | None]] = []
    for result in P4K_INVENTORY_CATALOG.search_display_names(clean_query):
        if query_norm not in _normalize_text(result.name):
            continue
        catalog_type = P4K_INVENTORY_CATALOG.inventory_type(result.name)
        if catalog_type:
            result_category, item_type = catalog_type
        else:
            result_category = _inventory_manual_catalog_category(result)
            item_type = _inventory_catalog_item_type(result.name, result_category) or result.section
        if not result_category or result_category.casefold() != clean_category:
            continue
        candidates.append((result, result_category, item_type))

    def rank(candidate: tuple[ItemLocatorResult, str, str | None]) -> tuple[bool, bool, float, bool, int, str]:
        result, result_category, item_type = candidate
        name = result.name
        name_norm = _normalize_text(name)
        name_words = re.findall(r"[a-z0-9]+", name_norm)
        token_coverage = sum(
            1 for word in query_words if any(name_word.startswith(word) for name_word in name_words)
        ) / max(len(query_words), 1)
        return (
            result_category == "Components" and item_type == "Liveries",
            name_norm != query_norm,
            -token_coverage,
            not name_norm.startswith(query_norm),
            len(name_norm),
            name.casefold(),
        )

    suggestions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for result, result_category, item_type in sorted(candidates, key=rank):
        name_norm = _normalize_text(result.name)
        if name_norm in seen:
            continue
        seen.add(name_norm)
        suggestions.append({
            "name": result.name,
            "category": result_category,
            "item_type": item_type,
            "item_size": result.size,
            "source_name": result.source_name,
        })
        if len(suggestions) >= limit:
            break
    return suggestions


@app.post("/api/me/inventory/import/text")
async def import_inventory_from_text(
    request: InventoryTextImportRequest,
    user=Depends(require_user),
) -> dict[str, Any]:
    del user
    if request.scanner_mode:
        if not (request.default_category or "").strip():
            raise HTTPException(
                status_code=422,
                detail="Select the matching in-game inventory category before scanning.",
            )
        scanner_lookups = await _inventory_scanner_lookups(
            request.text,
            request.exclude_words,
            category=request.default_category,
            item_type=request.default_item_type,
        )
        return {
            "ocr_available": True,
            "ocr_text": request.text,
            "items": await _match_inventory_scanner_text(
                request.text,
                request.default_location,
                request.default_category,
                request.min_score,
                request.exclude_words,
                scanner_lookups,
            ),
            "diagnostics": await _inventory_scanner_diagnostics(
                request.text,
                request.min_score,
                request.exclude_words,
                scanner_lookups,
            ),
        }
    return {
        "ocr_available": True,
        "ocr_text": request.text,
        "items": await _enrich_inventory_items(
            _inventory_items_from_text(
                request.text,
                request.default_location,
                request.default_category,
                first_match=request.scanner_mode,
            )
        ),
    }


@app.post("/api/me/inventory/import/images")
async def import_inventory_from_images(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    default_location: str | None = None,
    default_category: str | None = None,
    default_item_type: str | None = None,
    scanner_mode: bool = False,
    live_scan: bool = False,
    title_box: str | None = None,
    diagnostic_session_id: str | None = Query(default=None, min_length=8, max_length=80, pattern="^[A-Za-z0-9_-]+$"),
    capture_index: int = Query(default=0, ge=0, le=10000),
    capture_token: str | None = Query(default=None, max_length=1200),
    client_elapsed_ms: int | None = Query(default=None, ge=0, le=86400000),
    client_queue_depth: int | None = Query(default=None, ge=0, le=1000),
    min_score: float = Query(default=0.72, ge=0, le=1),
    exclude_words: str | None = None,
    user=Depends(require_user),
) -> dict[str, Any]:
    if scanner_mode and not (default_category or "").strip():
        raise HTTPException(
            status_code=422,
            detail="Select the matching in-game inventory category before scanning.",
        )
    if scanner_mode:
        async with state().scanner_gate.admit(user.id) as (scan_id, queue_ms):
            return await _import_inventory_scanner_images(
                files,
                default_location,
                default_category,
                default_item_type,
                live_scan,
                title_box,
                min_score,
                exclude_words,
                scan_id,
                queue_ms,
                user.id,
                diagnostic_session_id,
                capture_index,
                capture_token,
                client_elapsed_ms,
                client_queue_depth,
                background_tasks,
            )

    ocr_text, ocr_error = await _ocr_blueprint_images(files)
    return {
        "ocr_available": ocr_error is None,
        "ocr_error": ocr_error,
        "ocr_text": ocr_text,
        "items": await _enrich_inventory_items(
            _inventory_items_from_text(ocr_text, default_location, default_category)
        ) if ocr_text.strip() else [],
    }


async def _import_inventory_scanner_images(
    files: list[UploadFile],
    default_location: str | None,
    default_category: str | None,
    default_item_type: str | None,
    live_scan: bool,
    title_box: str | None,
    min_score: float,
    exclude_words: str | None,
    scan_id: str,
    queue_ms: int,
    user_id: int,
    diagnostic_session_id: str | None,
    capture_index: int,
    capture_token: str | None,
    client_elapsed_ms: int | None,
    client_queue_depth: int | None,
    background_tasks: BackgroundTasks | None = None,
) -> dict[str, Any]:
    started_at = time.perf_counter()
    ocr_started_at = time.perf_counter()
    calibration: dict[str, Any] | None = None
    effective_min_score = max(min_score, 0.88) if live_scan else min_score
    if not live_scan:
        ocr_text, ocr_error = await _ocr_blueprint_images(files)
        ocr_ms = round((time.perf_counter() - ocr_started_at) * 1000)
        match_started_at = time.perf_counter()
        scanner_lookups = await _inventory_scanner_lookups(
            ocr_text,
            exclude_words,
            category=default_category,
            item_type=default_item_type,
        ) if ocr_text.strip() else {}
        items = await _match_inventory_scanner_text(
            ocr_text,
            default_location,
            default_category,
            effective_min_score,
            exclude_words,
            scanner_lookups,
        ) if ocr_text.strip() else []
        match_ms = round((time.perf_counter() - match_started_at) * 1000)
        attempted_titles: list[tuple[str, str]] = []
    else:
        image_content_type = files[0].content_type or "image/png" if files else "image/png"
        image_data, ocr_error = await _read_inventory_scanner_image(files)
        ocr_text = ""
        scanner_lookups: dict[str, list[tuple[Any, float]]] = {}
        items: list[dict[str, Any]] = []
        attempted_titles = []
        best_review: tuple[float, str, str, dict[str, list[tuple[Any, float]]]] | None = None
        candidate_boxes = _inventory_title_boxes(title_box)
        candidate_texts = await asyncio.gather(*(
            asyncio.to_thread(_read_calibrated_inventory_title, image_data, candidate_box)
            for candidate_box in candidate_boxes
        )) if image_data else [""] * len(candidate_boxes)
        ocr_ms = round((time.perf_counter() - ocr_started_at) * 1000)
        plausible_titles: list[tuple[str, str]] = []
        seen_titles: set[str] = set()
        for candidate_box, candidate_text in zip(candidate_boxes, candidate_texts):
            if not _inventory_title_candidate_is_plausible(candidate_text):
                continue
            normalized_title = _normalize_text(candidate_text)
            if normalized_title in seen_titles:
                continue
            seen_titles.add(normalized_title)
            attempted_titles.append((candidate_text, candidate_box))
            plausible_titles.append((candidate_text, candidate_box))
        match_started_at = time.perf_counter()
        lookup_groups = await asyncio.gather(*(
            _inventory_scanner_lookups(
                candidate_text, exclude_words, candidate_limit=1,
                category=default_category, item_type=default_item_type,
            )
            for candidate_text, _ in plausible_titles
        ))
        for (candidate_text, candidate_box), candidate_lookups in zip(plausible_titles, lookup_groups):
            candidate_items = await _match_inventory_scanner_text(
                candidate_text,
                default_location,
                default_category,
                effective_min_score,
                exclude_words,
                candidate_lookups,
            )
            best_score = max(
                (
                    score
                    for matches in candidate_lookups.values()
                    for _, score in matches
                ),
                default=0.0,
            )
            if best_review is None or best_score > best_review[0]:
                best_review = (best_score, candidate_text, candidate_box, candidate_lookups)
            if candidate_items:
                ocr_text = candidate_text
                scanner_lookups = candidate_lookups
                items = candidate_items
                calibration = {"title_box": candidate_box, "fast_title": True}
                break
        if not items and best_review is not None:
            _, ocr_text, candidate_box, scanner_lookups = best_review
            calibration = {"title_box": candidate_box, "fast_title": False}
        elif calibration is None:
            calibration = {"title_box": None, "fast_title": False}
        match_ms = round((time.perf_counter() - match_started_at) * 1000)
    diagnostic_details = await _inventory_scanner_diagnostics(
        ocr_text,
        effective_min_score,
        exclude_words,
        scanner_lookups,
    ) if ocr_text.strip() else {"candidates": [], "rejected_lines": []}
    server_ms = round((time.perf_counter() - started_at) * 1000)
    diagnostic_id: str | None = None
    if live_scan and diagnostic_session_id and image_data:
        diagnostic_id = f"{diagnostic_session_id}-{capture_index}-{scan_id}"
        diagnostic_write = {
            "diagnostic_id": diagnostic_id,
            "session_id": diagnostic_session_id,
            "user_id": user_id,
            "capture_index": capture_index,
            "capture_token": capture_token,
            "category": default_category,
            "item_type": default_item_type,
            "ocr_text": ocr_text,
            "matched_items": [str(item.get("name")) for item in items if item.get("name")],
            "attempted_titles": attempted_titles,
            "diagnostics": diagnostic_details,
            "calibration": calibration,
            "error_text": str(ocr_error) if ocr_error else None,
            "queue_ms": queue_ms,
            "ocr_ms": ocr_ms,
            "match_ms": match_ms,
            "server_ms": server_ms,
            "client_elapsed_ms": client_elapsed_ms,
            "client_queue_depth": client_queue_depth,
            "image_content_type": image_content_type,
            "image_data": image_data,
        }
        if background_tasks is not None:
            # Preserve 24-hour diagnostics without making the user wait for a
            # multi-megabyte database write before receiving the OCR result.
            background_tasks.add_task(
                state().cache.save_inventory_scan_diagnostic,
                **diagnostic_write,
            )
        else:
            await state().cache.save_inventory_scan_diagnostic(**diagnostic_write)
    logging.info(
        "Inventory scanner scan_id=%s category=%r type=%r ocr=%r matches=%r attempts=%r queue_ms=%d ocr_ms=%d match_ms=%d",
        scan_id,
        default_category,
        default_item_type,
        " | ".join(ocr_text.splitlines())[:500],
        [item.get("name") for item in items],
        [(text[:120], box) for text, box in attempted_titles],
        queue_ms,
        ocr_ms,
        match_ms,
    )
    return {
        "scan_id": scan_id,
        "diagnostic_session_id": diagnostic_session_id,
        "diagnostic_id": diagnostic_id,
        "ocr_available": ocr_error is None,
        "ocr_error": ocr_error,
        "ocr_text": ocr_text,
        "items": items,
        "calibration": calibration,
        "diagnostics": diagnostic_details,
        "performance": {
            "queue_ms": queue_ms,
            "ocr_ms": ocr_ms,
            "match_ms": match_ms,
            "server_ms": server_ms,
            "diagnostic_write_deferred": bool(background_tasks and diagnostic_id),
        },
    }


@app.get("/api/me/inventory/scans/recent")
async def recent_inventory_scan_sessions(user=Depends(require_user)) -> list[dict[str, Any]]:
    return await state().cache.list_inventory_scan_sessions(user.id)


@app.get("/api/me/inventory/scans/{session_id}")
async def inventory_scan_session(session_id: str, user=Depends(require_user)) -> dict[str, Any]:
    captures = await state().cache.get_inventory_scan_session(user.id, session_id)
    if not captures:
        raise HTTPException(status_code=404, detail="Scanner diagnostic session not found or expired.")
    return {
        "session_id": session_id,
        "retention_hours": SCANNER_DIAGNOSTIC_RETENTION_SECONDS // 3600,
        "captures": captures,
    }


@app.get("/api/admin/inventory/scans/latest/download")
async def download_latest_inventory_scan_diagnostics(
    user=Depends(require_user),
    _admin: None = Depends(require_bot_admin),
) -> Response:
    sessions = await state().cache.list_inventory_scan_sessions(user.id, limit=1)
    if not sessions:
        raise HTTPException(status_code=404, detail="No retained inventory scanner diagnostics were found.")
    session = sessions[0]
    session_id = str(session["session_id"])
    captures = await state().cache.get_inventory_scan_session(user.id, session_id)
    payload = {
        "session_id": session_id,
        "retention_hours": SCANNER_DIAGNOSTIC_RETENTION_SECONDS // 3600,
        "session": session,
        "captures": captures,
    }
    filename = f"inventory-scan-{session_id}.json"
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/me/inventory")
async def add_my_inventory_item(request: InventoryItemRequest, user=Depends(require_user)) -> dict[str, Any]:
    await state().cache.merge_user_inventory_duplicates(user.id)
    item_id = await state().cache.save_user_inventory_item(
        user.id,
        request.name.strip(),
        request.category.strip() if request.category else None,
        request.location.strip(),
        request.quantity,
        request.quality,
        request.item_type.strip() if request.item_type else None,
        request.item_size.strip() if request.item_size else None,
        request.volume_scu,
        request.notes.strip() if request.notes else None,
    )
    return {"status": "saved", "id": item_id}


@app.post("/api/me/inventory/merge-duplicates")
async def merge_my_inventory_duplicates(user=Depends(require_user)) -> dict[str, Any]:
    removed = await state().cache.merge_user_inventory_duplicates(user.id)
    return {"status": "merged", "removed": removed}


@app.post("/api/me/inventory/clear")
async def clear_my_inventory(request: InventoryClearRequest, user=Depends(require_user)) -> dict[str, Any]:
    location = request.location.strip() if request.location else None
    removed = await state().cache.clear_user_inventory_items(user.id, location or None)
    return {"status": "cleared", "removed": removed, "location": location}


@app.get("/api/me/inventory/export")
async def export_my_inventory(
    location: str | None = None,
    category: list[str] = Query(default=[]),
    query: str | None = None,
    sort_by: str = "location",
    selling: bool = False,
    filename: str = Query(default="station-inventory.xlsx", max_length=80),
    item_type: str | None = None,
    seller_discount: Annotated[float | None, Query(ge=0, le=100)] = None,
    user=Depends(require_user),
) -> Response:
    from decimal import Decimal, ROUND_HALF_UP

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    safe_filename = filename.strip().encode("ascii", "ignore").decode("ascii")
    safe_filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", safe_filename).strip(" .")
    if safe_filename.casefold().endswith(".xlsx"):
        safe_filename = safe_filename[:-5].strip(" .")
    title = (safe_filename or "station-inventory")[:75].rstrip(" .")
    safe_filename = f"{title}.xlsx"

    items = await _web_inventory_items(
        user.id,
        location,
        None,
        query,
        sort_by,
        item_type,
    )
    selected_categories = {value.strip().casefold() for value in category if value.strip()}
    if selected_categories:
        items = [item for item in items if str(item.get("category") or "").strip().casefold() in selected_categories]

    price_comparisons: dict[str, dict[str, float]] = {}
    if selling and items:
        try:
            price_comparisons = await state().sources.inventory_sell_price_comparison([str(item["name"]) for item in items])
        except Exception:
            logging.exception("UEX inventory selling prices were unavailable during export")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Station Inventory"
    headers = ["Location", "Category", "Item Type", "Quantity", "Name", "Size", "Quality", "Volume SCU"]
    if selling:
        headers.extend(["Average UEX Player Seller Price (aUEC)", "My price"])
    headers.append("Notes")
    sheet.append([title])
    sheet["A1"].data_type = "s"
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    sheet["A1"].font = Font(size=24, bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="253447")
    sheet["A1"].alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[1].height = 38
    if selling:
        sheet.append(["Seller discount", None if seller_discount is None else seller_discount / 100])
        sheet["A2"].font = Font(bold=True)
        sheet["B2"].number_format = "0.00%"
    sheet.append(headers)
    header_row = sheet.max_row
    multiplier = 1 - Decimal(str(seller_discount or 0)) / 100
    for item in items:
        row = [
                item["location"],
                item["category"] or "",
                item["item_type"] or "",
                item["quantity"],
                item["name"],
                item["item_size"] or "",
                item["quality"] if item["quality"] is not None else "",
                item["volume_scu"] if item["volume_scu"] is not None else "",
            ]
        if selling:
            name = str(item["name"])
            normalized_name = " ".join(re.sub(r"[^a-z0-9]+", " ", name.casefold()).split())
            comparison = price_comparisons.get(normalized_name, {})
            terminal_price = comparison.get("terminal_average")
            player_price = comparison.get("player_average")
            selected_price = player_price if player_price is not None else terminal_price
            my_price = (
                (Decimal(str(selected_price)) * multiplier).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if selected_price is not None else None
            )
            row.extend([player_price, my_price])
        row.append("")
        sheet.append(row)
    edge = Side(style="thin", color="D1D5DB")
    border = Border(left=edge, right=edge, top=edge, bottom=edge)
    for row_number, cells in enumerate(sheet.iter_rows(min_row=header_row), header_row):
        is_header = row_number == header_row
        color = "DCE4ED" if is_header else "FFFFFF" if (row_number - header_row) % 2 else "F2F2F2"
        fill = PatternFill("solid", fgColor=color)
        for cell in cells:
            cell.fill = fill
            cell.border = border
            if is_header:
                cell.font = Font(bold=True, color="253447")
            elif selling and headers[cell.column - 1] in {"Average UEX Player Seller Price (aUEC)", "My price"}:
                cell.number_format = "#,##0.00"
    if selling:
        for cell in sheet[2][:2]:
            cell.border = border
        link = sheet.cell(row=2, column=len(headers), value="Make a Cart")
        _inventory_workbook_link(link, "Cart")
        _add_inventory_cart(workbook, sheet, header_row, border)
    sheet["A1"].border = border
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = f"A{header_row + 1}"
    sheet.auto_filter.ref = f"A{header_row}:{get_column_letter(len(headers))}{sheet.max_row}"
    for index, column in enumerate(sheet.iter_cols(min_row=header_row), 1):
        max_length = max(len(str(cell.value or "")) for cell in column)
        min_width = 17 if selling and index == len(headers) else 12
        sheet.column_dimensions[get_column_letter(index)].width = min(max(max_length + 4, min_width), 52)
    output = BytesIO()
    workbook.save(output)
    return Response(
        content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


def _inventory_workbook_link(cell, sheet_name: str) -> None:
    from openpyxl.styles import Alignment
    from openpyxl.utils import quote_sheetname
    from openpyxl.worksheet.hyperlink import Hyperlink

    cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"{quote_sheetname(sheet_name)}!A1")
    cell.style = "Hyperlink"
    cell.alignment = Alignment(horizontal="right")


def _add_inventory_cart(workbook, inventory, header_row: int, border) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter, quote_sheetname
    from openpyxl.worksheet.datavalidation import DataValidation

    headers = {cell.value: cell.column for cell in inventory[header_row]}
    catalog: dict[str, str] = {}
    for row in range(header_row + 1, inventory.max_row + 1):
        name = str(inventory.cell(row=row, column=headers["Name"]).value or "")
        if name:
            catalog.setdefault(name.casefold(), name)

    cart = workbook.create_sheet("Cart")
    cart.merge_cells("A1:F1")
    cart["A1"] = """=IF(TRIM(B2)="","Buyer Cart",TRIM(B2)&"'s Cart")"""
    cart["A1"].font = Font(size=24, bold=True, color="FFFFFF")
    cart["A1"].fill = PatternFill("solid", fgColor="253447")
    cart["A1"].alignment = Alignment(vertical="center", indent=1)
    cart.row_dimensions[1].height = 38
    cart["A2"] = "Buyer name"
    cart["A2"].font = Font(bold=True)
    cart.merge_cells("B2:E2")
    input_fill = PatternFill("solid", fgColor="E8F0FB")
    cart["B2"].fill = input_fill
    cart["B2"].border = border
    cart["F2"] = "Back to inventory"
    _inventory_workbook_link(cart["F2"], inventory.title)
    cart.merge_cells("A3:F3")
    cart["A3"] = (
        "Choose from the dropdown or type an item name, then enter a quantity."
        if catalog else "There are no items in this export."
    )
    cart["A4"] = "Priced total (aUEC)"
    cart["A4"].font = Font(bold=True)
    first_line, last_line = 6, 35
    subtotal_range = f"F{first_line}:F{last_line}"
    cart["F4"] = f'=IF(COUNT({subtotal_range})=0,"",SUM({subtotal_range}))'
    cart["F4"].font = Font(bold=True)
    cart["F4"].number_format = "#,##0.00"
    for column, header in enumerate(("Item", "Category", "Item Type", "Quantity", "My price", "Subtotal (aUEC)"), 1):
        cell = cart.cell(row=5, column=column, value=header)
        cell.font = Font(bold=True, color="253447")
        cell.fill = PatternFill("solid", fgColor="DCE4ED")
        cell.border = border

    if catalog:
        inventory_ref = quote_sheetname(inventory.title)
        for index, name in enumerate(sorted(catalog.values(), key=str.casefold), 2):
            cart.cell(row=index, column=8, value=name).data_type = "s"
        last_catalog_row = len(catalog) + 1
        names = f"$H$2:$H${last_catalog_row}"
        picker = DataValidation(type="list", formula1=names, allow_blank=True, showErrorMessage=True)
        picker.errorTitle = "Choose an inventory item"
        picker.error = "Select an item from the list or type its exact name."
        cart.add_data_validation(picker)
        picker.add(f"A{first_line}:A{last_line}")

        def inventory_column(header: str) -> str:
            letter = get_column_letter(headers[header])
            return f"{inventory_ref}!${letter}${header_row + 1}:${letter}${inventory.max_row}"

        item = f"INDEX($A${first_line}:$A${last_line},ROW()-{first_line - 1})"
        exact_name = f'SUBSTITUTE(SUBSTITUTE(SUBSTITUTE({item},"~","~~"),"*","~*"),"?","~?")'
        match = f'MATCH({exact_name},{inventory_column("Name")},0)'
        quantity_value = f"INDEX($D${first_line}:$D${last_line},ROW()-{first_line - 1})"
        price_value = f"INDEX($E${first_line}:$E${last_line},ROW()-{first_line - 1})"
        fields = (("B", "Category", ""), ("C", "Item Type", ""), ("E", "My price", "Price unavailable"))
        for row in range(first_line, last_line + 1):
            for column, header, missing in fields:
                found = f"INDEX({inventory_column(header)},{match})"
                cart[f"{column}{row}"] = (
                    f'=IF({item}="","",IFERROR(IF({found}="","{missing}",{found}),"{missing}"))'
                )
            cart[f"F{row}"] = (
                f'=IF(AND(ISNUMBER({quantity_value}),{quantity_value}>0,ISNUMBER({price_value})),'
                f'ROUND({quantity_value}*{price_value},2),"")'
            )
        quantity = DataValidation(type="decimal", operator="greaterThan", formula1=0, allow_blank=True, showErrorMessage=True)
        quantity.error = "Enter a quantity greater than zero."
        cart.add_data_validation(quantity)
        quantity.add(f"D{first_line}:D{last_line}")

    for row in cart.iter_rows(min_row=first_line, max_row=last_line, max_col=6):
        for cell in row:
            cell.border = border
            if cell.column in (1, 4):
                cell.fill = input_fill
            else:
                cell.fill = PatternFill("solid", fgColor="FFFFFF" if cell.row % 2 == 0 else "F2F2F2")
                if cell.column >= 5:
                    cell.number_format = "#,##0.00"
    for column, width in {"A": 51, "B": 15, "C": 19, "D": 12, "E": 18, "F": 22}.items():
        cart.column_dimensions[column].width = width
    cart.column_dimensions["H"].hidden = True
    cart.sheet_view.showGridLines = False
    cart.freeze_panes = f"A{first_line}"
    cart.auto_filter.ref = f"A5:F{last_line}"


@app.put("/api/me/inventory/{item_id}")
async def update_my_inventory_item(
    item_id: int,
    request: InventoryItemRequest,
    user=Depends(require_user),
) -> dict[str, str]:
    updated = await state().cache.update_user_inventory_item(
        user.id,
        item_id,
        request.name.strip(),
        request.category.strip() if request.category else None,
        request.location.strip(),
        request.quantity,
        request.quality,
        request.item_type.strip() if request.item_type else None,
        request.item_size.strip() if request.item_size else None,
        request.volume_scu,
        request.notes.strip() if request.notes else None,
    )
    if not updated:
        not_found("Inventory item not found.")
    return {"status": "updated"}


@app.post("/api/me/inventory/{item_id}/transfer")
async def transfer_my_inventory_item(
    item_id: int,
    request: InventoryTransferRequest,
    user=Depends(require_user),
) -> dict[str, str]:
    updated = await state().cache.transfer_user_inventory_item(user.id, item_id, request.location.strip())
    if not updated:
        not_found("Inventory item not found.")
    return {"status": "transferred"}


@app.delete("/api/me/inventory/{item_id}")
async def delete_my_inventory_item(item_id: int, user=Depends(require_user)) -> dict[str, str]:
    deleted = await state().cache.delete_user_inventory_item(user.id, item_id)
    if not deleted:
        not_found("Inventory item not found.")
    return {"status": "removed"}


async def _protect_upload(data: bytes) -> None:
    protection = getattr(state(), "malware", None)
    if protection is None:
        # Test fixtures and legacy callers may not create a lifespan state.
        # A configured production instance must never silently bypass protection.
        if os.getenv("MALWARE_PROTECTION_ENABLED", os.getenv("RENDER", "false")).casefold() in {"1", "true", "yes"}:
            raise HTTPException(status_code=503, detail=str(MalwareUnavailable()))
        return
    try:
        await protection.check_upload(data)
    except MalwareRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except MalwareUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "30"}) from exc


async def _ocr_blueprint_images(files: list[UploadFile]) -> tuple[str, str | None]:
    try:
        from PIL import Image
    except Exception:
        return "", "Image OCR needs Pillow installed on the server."

    texts: list[str] = []
    for file in files[:8]:
        data = await file.read(state().settings.max_upload_bytes + 1)
        if len(data) > state().settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Uploaded image is too large.")
        if not data:
            continue
        await _protect_upload(data)
        try:
            Image.open(BytesIO(data)).verify()
            texts.append(await asyncio.to_thread(_read_image_text, data))
        except Exception as exc:
            return "\n".join(texts), f"Could not read {file.filename or 'image'}: {exc}"
    return "\n".join(texts), None


async def _ocr_inventory_title_images(
    files: list[UploadFile],
    title_box: str | None,
) -> tuple[str, str | None, str | None, bool]:
    for file in files[:1]:
        data = await file.read(state().settings.max_upload_bytes + 1)
        if len(data) > state().settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Uploaded image is too large.")
        if not data:
            continue
        await _protect_upload(data)
        try:
            text, calibrated_box, used_fast = await asyncio.to_thread(
                _read_inventory_title,
                data,
                title_box,
            )
            return text, None, calibrated_box, used_fast
        except Exception as exc:
            return "", f"Could not read {file.filename or 'image'}: {exc}", title_box, False
    return "", None, title_box, False


async def _ocr_inventory_title_candidates(
    files: list[UploadFile],
    title_box: str | None,
) -> tuple[list[tuple[str, str]], str | None]:
    for file in files[:1]:
        data = await file.read(state().settings.max_upload_bytes + 1)
        if len(data) > state().settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Uploaded image is too large.")
        if not data:
            continue
        await _protect_upload(data)
        try:
            candidates = await asyncio.to_thread(
                _read_inventory_title_candidates,
                data,
                title_box,
            )
            return candidates, None
        except Exception as exc:
            return [], f"Could not read {file.filename or 'image'}: {exc}"
    return [], None


async def _read_inventory_scanner_image(
    files: list[UploadFile],
) -> tuple[bytes, str | None]:
    for file in files[:1]:
        data = await file.read(state().settings.max_upload_bytes + 1)
        if len(data) > state().settings.max_upload_bytes:
            raise HTTPException(status_code=413, detail="Uploaded image is too large.")
        if not data:
            continue
        await _protect_upload(data)
        return data, None
    return b"", None


def _read_inventory_title(
    image_data: bytes,
    title_box: str | None,
) -> tuple[str, str | None, bool]:
    # Tooltip placement can change from one inventory slot to the next. Always
    # check the normal title row first instead of trusting the previous frame's
    # calibration, which may now point at unrelated game UI.
    candidate_boxes = (
        _DEFAULT_INVENTORY_TITLE_BOX,
        title_box,
        *_INVENTORY_TITLE_FALLBACK_BOXES,
    )
    attempted: set[str] = set()
    for candidate_box in candidate_boxes:
        if not candidate_box or candidate_box in attempted:
            continue
        attempted.add(candidate_box)
        fast_text = _read_calibrated_inventory_title(image_data, candidate_box)
        if _inventory_title_candidate_is_plausible(fast_text):
            return fast_text, candidate_box, True
    # Keep live requests bounded to the title-only recognition path. Falling
    # back to full-frame detection takes several seconds and skips items that
    # users hover for the required one-second interval.
    return "", title_box, False


def _read_inventory_title_candidates(
    image_data: bytes,
    title_box: str | None,
) -> list[tuple[str, str]]:
    candidate_boxes = (
        _DEFAULT_INVENTORY_TITLE_BOX,
        title_box,
        *_INVENTORY_TITLE_FALLBACK_BOXES,
    )
    attempted_boxes: set[str] = set()
    seen_text: set[str] = set()
    candidates: list[tuple[str, str]] = []
    for candidate_box in candidate_boxes:
        if not candidate_box or candidate_box in attempted_boxes:
            continue
        attempted_boxes.add(candidate_box)
        text = _read_calibrated_inventory_title(image_data, candidate_box)
        normalized = _normalize_text(text)
        if not _inventory_title_candidate_is_plausible(text) or normalized in seen_text:
            continue
        seen_text.add(normalized)
        candidates.append((text, candidate_box))
    return candidates


def _inventory_title_boxes(title_box: str | None) -> tuple[str, ...]:
    boxes: list[str] = []
    for candidate_box in (
        _DEFAULT_INVENTORY_TITLE_BOX,
        title_box,
    ):
        if candidate_box and candidate_box not in boxes:
            boxes.append(candidate_box)
    return tuple(boxes)


def _inventory_title_candidate_is_plausible(text: str) -> bool:
    normalized = _normalize_text(text)
    compact = normalized.replace(" ", "")
    if len(compact) < 5 or sum(character.isalpha() for character in compact) < 2:
        return False
    scanner_chrome = {
        "star",
        "start",
        "tostar",
        "totostar",
        "focotostat",
    }
    if compact in scanner_chrome:
        return False
    return not _inventory_scanner_line_is_metadata(text)


def _read_inventory_title_bands(image_data: bytes) -> str:
    """Read overlapping horizontal lines without assuming a fixed tooltip position."""
    try:
        from PIL import Image

        image = Image.open(BytesIO(image_data)).convert("RGB")
        width, height = image.size
        if width < 2 or height < 2:
            return ""
        engine = _initialize_rapid_title_ocr()
        band_height = min(height, 32)
        step = 16
        texts: list[str] = []
        seen: set[str] = set()
        for top in range(0, max(1, height - band_height + step), step):
            bottom = min(height, top + band_height)
            if bottom - top < 16:
                continue
            band = image.crop((0, top, width, bottom))
            band = band.resize((width * 2, (bottom - top) * 2))
            output = BytesIO()
            band.save(output, format="PNG")
            result, _ = _run_rapid_title_ocr(output.getvalue(), engine)
            text = " ".join(
                str(item[1]).strip()
                for item in result or []
                if len(item) > 1 and str(item[1]).strip()
            ).strip()
            normalized = _normalize_text(text)
            if (
                not text
                or len(normalized) < 3
                or normalized in seen
                or _inventory_scanner_line_is_metadata(text)
            ):
                continue
            seen.add(normalized)
            texts.append(text)
        return "\n".join(texts)
    except Exception:
        return ""


def _top_inventory_ocr_candidate(result: object) -> Any | None:
    candidates = [
        item for item in result or []
        if len(item) > 1 and str(item[1]).strip()
    ]
    if not candidates:
        return None

    def bounds(item: Any) -> tuple[float, float, float, float]:
        try:
            xs = [float(point[0]) for point in item[0]]
            ys = [float(point[1]) for point in item[0]]
            return min(xs), min(ys), max(xs), max(ys)
        except Exception:
            return float("inf"), float("inf"), float("inf"), float("inf")

    volume_anchors = [
        item for item in candidates
        if re.search(r"\bvol(?:ume)?\s*[:;]?", _normalize_text(str(item[1])), re.IGNORECASE)
    ]
    anchored_titles: list[tuple[float, float, Any]] = []
    for anchor in volume_anchors:
        anchor_left, anchor_top, anchor_right, anchor_bottom = bounds(anchor)
        anchor_height = max(1.0, anchor_bottom - anchor_top)
        for item in candidates:
            if item is anchor or _inventory_scanner_line_is_metadata(str(item[1])):
                continue
            left, top, right, bottom = bounds(item)
            vertical_gap = anchor_top - bottom
            if vertical_gap < -anchor_height or vertical_gap > max(70.0, anchor_height * 5.0):
                continue
            horizontal_overlap = max(0.0, min(right, anchor_right) - max(left, anchor_left))
            left_delta = abs(left - anchor_left)
            if horizontal_overlap <= 0 and left_delta > max(80.0, (anchor_right - anchor_left) * 1.5):
                continue
            anchored_titles.append((
                anchor_top,
                max(0.0, vertical_gap) + (left_delta * 0.12),
                item,
            ))
    if anchored_titles:
        return min(anchored_titles, key=lambda entry: (entry[0], entry[1]))[2]

    candidate = min(candidates, key=lambda item: bounds(item)[1])
    text = str(candidate[1]).strip()
    if _inventory_scanner_line_is_metadata(text):
        return None
    return candidate


def _read_title_above_volume_anchor(
    image_data: bytes,
    result: object,
    selected_candidate: Any,
) -> tuple[str, list[list[float]]] | None:
    anchors: list[tuple[float, Any]] = []
    for item in result or []:
        if len(item) <= 1:
            continue
        if not re.search(r"\bvol(?:ume)?\s*[:;]?", _normalize_text(str(item[1])), re.IGNORECASE):
            continue
        try:
            anchor_top = min(float(point[1]) for point in item[0])
        except Exception:
            continue
        anchors.append((anchor_top, item))
    if not anchors:
        return None

    _, anchor = min(anchors, key=lambda entry: entry[0])
    try:
        anchor_xs = [float(point[0]) for point in anchor[0]]
        anchor_ys = [float(point[1]) for point in anchor[0]]
        candidate_bottom = max(float(point[1]) for point in selected_candidate[0])
        anchor_left = min(anchor_xs)
        anchor_top = min(anchor_ys)
        anchor_height = max(1.0, max(anchor_ys) - anchor_top)
    except Exception:
        return None

    # When detection found a line immediately above Volume, it is already the
    # strongest title read. Recognition-only recovery is for faint/missed titles.
    if -anchor_height <= anchor_top - candidate_bottom <= anchor_height * 1.5:
        text = str(selected_candidate[1]).strip()
        if not text or _inventory_scanner_line_is_metadata(text):
            return None
        return text, [
            [float(point[0]), float(point[1])]
            for point in selected_candidate[0]
        ]

    try:
        from PIL import Image

        image = Image.open(BytesIO(image_data)).convert("RGB")
        width, height = image.size
        left = max(0, round(anchor_left - 6))
        top = max(0, round(anchor_top - (anchor_height * 1.45)))
        right = min(width, round(left + max(300.0, width * 0.24)))
        bottom = min(height, round(anchor_top))
        if right <= left or bottom <= top:
            return None
        crop = image.crop((left, top, right, bottom))
        output = BytesIO()
        crop.save(output, format="PNG")
        recovered, _ = _run_rapid_title_ocr(output.getvalue())
        text = " ".join(
            str(item[1]).strip()
            for item in recovered or []
            if len(item) > 1 and str(item[1]).strip()
        ).strip()
        if not text or _inventory_scanner_line_is_metadata(text):
            return None
        points = [
            [float(left), float(top)],
            [float(right), float(top)],
            [float(right), float(bottom)],
            [float(left), float(bottom)],
        ]
        return text, points
    except Exception:
        return None


def _normalized_ocr_box(image_data: bytes, points: object) -> str | None:
    try:
        from PIL import Image
        image = Image.open(BytesIO(image_data))
        width, height = image.size
        coordinates = list(points)
        ys = [float(point[1]) for point in coordinates]
        padding_y = max(2, (max(ys) - min(ys)) * 0.12)
        left = 0
        top = max(0, min(ys) - padding_y)
        right = width
        bottom = min(height, max(ys) + padding_y)
        values = (left / width, top / height, (right - left) / width, (bottom - top) / height)
        return ",".join(f"{value:.6f}" for value in values)
    except Exception:
        return None


def _read_calibrated_inventory_title(image_data: bytes, title_box: str) -> str:
    try:
        from PIL import Image
        values = [float(value) for value in title_box.split(",")]
        if len(values) != 4 or any(value < 0 or value > 1 for value in values):
            return ""
        image = Image.open(BytesIO(image_data)).convert("RGB")
        width, height = image.size
        left = round(values[0] * width)
        top = round(values[1] * height)
        right = round((values[0] + values[2]) * width)
        bottom = round((values[1] + values[3]) * height)
        if right <= left or bottom <= top:
            return ""
        crop = image.crop((left, top, right, bottom))
        crop = crop.resize((crop.width * 3, crop.height * 3))
        output = BytesIO()
        crop.save(output, format="PNG")
        result, _ = _run_rapid_title_ocr(output.getvalue())
        text = " ".join(
            str(item[1]).strip()
            for item in result or []
            if len(item) > 1 and str(item[1]).strip()
        ).strip()
        # A tight crop can include the beginning of the Volume line. Remove
        # only the characteristic OCR form of its µSCU unit from the end of
        # the title; legitimate model numbers and variant suffixes remain.
        text = re.sub(r"(?i)\s*[o0uµ]*\s*s[c(]u\s*$", "", text).strip()
        return "" if _inventory_scanner_line_is_metadata(text) else text
    except Exception:
        return ""


def _read_image_text(image_data: bytes) -> str:
    rapid_text, rapid_error = _read_image_text_with_rapidocr(image_data)
    if rapid_text.strip() or rapid_error is None:
        return rapid_text

    tesseract_text, tesseract_error = _read_image_text_with_tesseract(image_data)
    if tesseract_text.strip() or tesseract_error is None:
        return tesseract_text
    raise RuntimeError(f"Bundled OCR failed: {rapid_error}. Optional Tesseract fallback failed: {tesseract_error}")


def _read_image_text_with_rapidocr(image_data: bytes) -> tuple[str, str | None]:
    try:
        _initialize_rapid_ocr_pool()
        engine = _RAPID_OCR_POOL.get(timeout=30)
    except Exception as exc:
        return "", str(exc)

    try:
        result, _ = engine(image_data)
        lines = [str(item[1]).strip() for item in result or [] if len(item) > 1 and str(item[1]).strip()]
        return "\n".join(lines), None
    except Exception as exc:
        return "", str(exc)
    finally:
        _RAPID_OCR_POOL.put(engine)


def _initialize_rapid_ocr_pool() -> None:
    """Warm the full OCR engine used to calibrate the title position."""
    global _RAPID_OCR_POOL_READY
    if _RAPID_OCR_POOL_READY:
        return
    from rapidocr_onnxruntime import RapidOCR
    with _RAPID_OCR_LOCK:
        if _RAPID_OCR_POOL_READY:
            return
        while _RAPID_OCR_POOL.qsize() < _RAPID_OCR_POOL_SIZE:
            _RAPID_OCR_POOL.put(RapidOCR())
        _RAPID_OCR_POOL_READY = True


def _initialize_rapid_title_ocr():
    global _RAPID_TITLE_OCR_POOL_READY
    if _RAPID_TITLE_OCR_POOL_READY:
        return None
    from rapidocr_onnxruntime import RapidOCR
    with _RAPID_OCR_LOCK:
        if _RAPID_TITLE_OCR_POOL_READY:
            return None
        while _RAPID_TITLE_OCR_POOL.qsize() < _RAPID_TITLE_OCR_POOL_SIZE:
            _RAPID_TITLE_OCR_POOL.put(RapidOCR(use_text_det=False, use_angle_cls=False))
        _RAPID_TITLE_OCR_POOL_READY = True
    return None


def _warm_rapid_title_ocr() -> None:
    from PIL import Image

    _initialize_rapid_title_ocr()
    image = Image.new("RGB", (320, 48), "black")
    output = BytesIO()
    image.save(output, format="PNG")
    _run_rapid_title_ocr(output.getvalue())


def _run_rapid_title_ocr(image_data: bytes, engine: Any | None = None) -> tuple[Any, Any]:
    """Run recognition with a dedicated pooled engine per concurrent request."""
    if engine is not None:
        return engine(image_data)
    _initialize_rapid_title_ocr()
    title_engine = _RAPID_TITLE_OCR_POOL.get(timeout=30)
    try:
        return title_engine(image_data)
    finally:
        _RAPID_TITLE_OCR_POOL.put(title_engine)


def _rapid_ocr_engine():
    """Retained for compatibility with non-live OCR callers and tests."""
    global _RAPID_OCR
    if _RAPID_OCR is not None:
        return _RAPID_OCR
    from rapidocr_onnxruntime import RapidOCR
    with _RAPID_OCR_LOCK:
        if _RAPID_OCR is None:
            _RAPID_OCR = RapidOCR()
    return _RAPID_OCR


def _read_image_text_with_tesseract(image_data: bytes) -> tuple[str, str | None]:
    try:
        from PIL import Image
        import pytesseract
    except Exception as exc:
        return "", str(exc)

    try:
        image = Image.open(BytesIO(image_data))
        return pytesseract.image_to_string(image), None
    except Exception as exc:
        return "", str(exc)


async def _match_blueprints_from_text(text: str) -> list[dict[str, Any]]:
    matches: dict[str, dict[str, Any]] = {}
    for candidate in _blueprint_text_candidates(text):
        results = await state().sources.lookup_blueprints(query=candidate, limit=5)
        for result in results:
            confidence = _blueprint_match_confidence(candidate, result.name)
            if confidence < 0.58:
                continue
            existing = matches.get(result.name)
            if existing and existing["confidence"] >= confidence:
                continue
            matches[result.name] = {
                "name": result.name,
                "category": result.category,
                "source_name": result.source_name,
                "source_url": result.source_url,
                "component_size": result.component_size,
                "confidence": round(confidence, 2),
                "matched_text": candidate,
            }
    return sorted(matches.values(), key=lambda item: (-item["confidence"], item["name"].lower()))


def _blueprint_text_candidates(text: str) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    for raw_line in re.split(r"[\r\n]+", text):
        line = _clean_blueprint_ocr_line(raw_line)
        if not line:
            continue
        parts = [line]
        parts.extend(part.strip() for part in re.split(r"\s{2,}|[|•·]", line) if part.strip())
        for part in parts:
            if 3 <= len(part) <= 80 and _normalize_text(part) not in seen:
                seen.add(_normalize_text(part))
                candidates.append(part)
        if len(candidates) >= 120:
            break
    return candidates


def _inventory_items_from_text(
    text: str,
    default_location: str | None = None,
    default_category: str | None = None,
    first_match: bool = False,
) -> list[dict[str, Any]]:
    location = (default_location or "").strip() or "Unknown location"
    category = (default_category or "").strip() or None
    if first_match:
        tooltip_item = _inventory_item_from_tooltip_text(text, location, category)
        return [tooltip_item] if tooltip_item else []

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str | None]] = set()
    for raw_line in re.split(r"[\r\n]+", text):
        parsed = _inventory_item_from_ocr_line(raw_line, location, category)
        if parsed is None:
            continue
        key = (parsed["name"].casefold(), parsed["location"].casefold(), parsed["category"])
        if key in seen:
            continue
        seen.add(key)
        items.append(parsed)
        if first_match:
            break
        if len(items) >= 80:
            break
    return items


async def _enrich_inventory_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for item in items:
        enriched_item = item.copy()
        try:
            results = await state().sources.lookup_inventory_items(item["name"], limit=5)
        except Exception:
            results = []
        match = _best_inventory_item_lookup(item["name"], results)
        if match:
            enriched_item["name"] = match.name
            enriched_item["category"] = match.category or enriched_item.get("category")
            enriched_item["item_type"] = (
                match.section
                or _inventory_catalog_item_type(match.name, enriched_item.get("category"))
                or enriched_item.get("item_type")
            )
            enriched_item["item_size"] = match.size or enriched_item.get("item_size")
            enriched_item["source_name"] = match.source_name
            enriched_item["source_url"] = match.source_url
        enriched.append(enriched_item)
    return enriched


async def _match_inventory_scanner_text(
    text: str,
    default_location: str | None,
    default_category: str | None,
    min_score: float,
    exclude_words: str | None,
    scanner_lookups: dict[str, list[tuple[Any, float]]] | None = None,
) -> list[dict[str, Any]]:
    location = (default_location or "").strip() or "Unknown location"
    category = (default_category or "").strip() or None
    matches: dict[str, dict[str, Any]] = {}
    exclude = {_normalize_text(word) for word in re.split(r"[,;\n]+", exclude_words or "") if word.strip()}

    for candidate in _inventory_scanner_text_candidates(text, exclude):
        for result, confidence in _inventory_scanner_accepted_matches(
            scanner_lookups.get(candidate, []) if scanner_lookups is not None else await _inventory_lookup_scored_matches(candidate, 5),
            min_score,
            candidate,
        ):
            existing = matches.get(result.name)
            if existing and existing["confidence"] >= confidence:
                continue
            item = _inventory_item_from_tooltip_text(text, location, category, result.name) or _inventory_item_from_ocr_line(
                result.name,
                location,
                category,
            )
            if item is None:
                continue
            if not _inventory_tooltip_match_agrees_with_result(item, result.name):
                continue
            item.update(
                {
                    "name": result.name,
                    # Keep the website taxonomy selected by the user. Upstream
                    # has additional labels such as Cargo and Usable.
                    "category": category or result.category or item.get("category"),
                    "item_type": (
                        _inventory_scanner_item_type(result, category or item.get("category"))
                        or item.get("item_type")
                    ),
                    "item_size": result.size or item.get("item_size"),
                    "source_name": result.source_name,
                    "source_url": result.source_url,
                    "confidence": round(confidence, 2),
                    "matched_text": candidate,
                }
            )
            item["notes"] = _inventory_scanner_notes(item.get("notes"), confidence, candidate)
            matches[result.name] = item

    return sorted(matches.values(), key=lambda item: (-float(item["confidence"]), item["name"].lower()))


def _inventory_scanner_item_type(result: ItemLocatorResult, category: str | None) -> str | None:
    catalog_type = _inventory_type_from_catalog(result.name, category)
    if catalog_type:
        return catalog_type
    if _normalize_text(category) in {"", "armor"} and _normalize_text(result.section) in {
        "torso", "torso armor", "core armor", "char_armor_torso",
    }:
        return "Core"
    return result.section or _inventory_catalog_item_type(result.name, result.category or category)


def _inventory_type_from_catalog(name: str, category: str | None) -> str | None:
    catalog_type = P4K_INVENTORY_CATALOG.inventory_type(name)
    if not catalog_type:
        return None
    catalog_category, item_type = catalog_type
    selected_category = _normalize_text(category)
    if selected_category == "personal weapons":
        selected_category = "weapons"
    return item_type if not selected_category or selected_category == catalog_category.casefold() else None


def _resolve_missing_inventory_item_type(name: str, category: str) -> str | None:
    return _inventory_type_from_catalog(name, category) or _inventory_catalog_item_type(name, category)


def _inventory_catalog_item_type(name: str, category: str | None) -> str | None:
    normalized = f" {' '.join(re.findall(r'[a-z0-9]+', name.casefold()))} "
    word_groups = {
        "Armor": (
            ("Helmet", ("helmet",)),
            ("Core", ("torso", "chest", "core")),
            ("Arm Armor", ("arm armor", "arms")),
            ("Leg Armor", ("leg armor", "legs")),
            ("Backpack", ("backpack",)),
            ("Undersuit", ("undersuit",)),
        ),
        "Clothing": (
            ("Footwear", ("boot", "boots", "shoe", "shoes", "footwear")),
            ("Gloves", ("glove", "gloves")),
            ("Pants", ("pants", "trouser", "trousers")),
            ("Jacket", ("jacket", "coat")),
            ("Shirt", ("shirt", "sweater")),
            ("Hat", ("hat", "cap", "head gear", "headgear")),
        ),
        "Weapons": (
            ("Attachments", ("scope", "optic", "suppressor", "compensator", "attachment")),
            ("Medical", ("paramed", "medical device")),
            ("Sidearm", ("pistol", "sidearm")),
            ("Melee", ("knife", "melee")),
            ("Primary", ("rifle", "shotgun", "smg", "lmg", "hmg", "sniper", "launcher", "railgun", "crossbow")),
        ),
        "Utility": (
            ("Medical", ("medical", "medpen", "med pen", "paramed")),
            ("Multitool", ("multi tool", "multitool")),
            ("Mining", ("mining",)),
            ("Salvage", ("salvage",)),
            ("Container", ("container",)),
            ("Tool", ("tool", "tractor beam")),
        ),
        "Ammunition": (
            ("Magazine", ("magazine",)),
            ("Battery", ("battery",)),
            ("Ammunition", ("ammunition", "ammo")),
        ),
        "Components": (
            ("Ordnance", ("ordnance", "bomb", "missile", "torpedo", "rocket pod")),
            ("Coolers", ("cooler",)),
            ("EMP", ("emp",)),
            ("Mining", ("mining",)),
            ("Missile Racks", ("missile rack",)),
            ("Power Plants", ("power plant", "powerplant")),
            ("Quantum Drives", ("quantum drive",)),
            ("Shields", ("shield generator", "shield")),
            ("Turrets", ("turret",)),
            ("Weapons", ("vehicle weapon", "ship weapon", "cannon", "repeater")),
            ("CM Launchers", ("cm launcher", "countermeasure launcher")),
            ("Liveries", ("livery", "paint")),
            ("Jump Modules", ("jump module", "jump drive")),
            ("Radar", ("radar",)),
        ),
        "Sustenance": (
            ("Drink", ("drink", "water", "soda")),
            ("Food", ("food",)),
        ),
        "Other": (
            ("Paint", ("paint",)),
            ("Flair", ("flair",)),
            ("Collectible", ("collectible",)),
            ("Container", ("container",)),
        ),
    }
    selected_category = _normalize_text(category)
    if selected_category == "personal weapons":
        selected_category = "weapons"
    for item_type, terms in word_groups.get(selected_category.title(), ()):
        if any(f" {term} " in normalized for term in terms):
            return item_type
    return None


def _inventory_manual_catalog_category(result: Any) -> str | None:
    source_category = _normalize_text(getattr(result, "category", "") or "")
    section = _normalize_text(getattr(result, "section", "") or "")
    combined = f"{source_category} {section}"
    direct_markers = (
        ("Armor", ("armor", "armour", "undersuit", "backpack")),
        ("Clothing", ("clothing", "clothes")),
        ("Ammunition", ("ammunition", "magazine", "ammo")),
        ("Sustenance", ("food", "drink", "sustenance")),
        ("Utility", ("usable", "utility", "multitool", "tractor beam", "medical")),
        ("Components", ("vehicle component", "cooler", "power plant", "quantum drive", "shield")),
        ("Weapons", ("personal weapon", "weaponpersonal")),
    )
    for category, markers in direct_markers:
        if any(marker in combined for marker in markers):
            return category
    name = str(getattr(result, "name", "") or "")
    for category in ("Armor", "Clothing", "Weapons", "Utility", "Ammunition", "Components", "Sustenance", "Other"):
        if _inventory_catalog_item_type(name, category):
            return category
    return None


def _inventory_scanner_accepted_matches(
    scored_matches: list[tuple[Any, float]],
    min_score: float,
    candidate: str | None = None,
) -> list[tuple[Any, float]]:
    # A long tooltip title with a clearly separated catalog winner remains safe
    # slightly below the live threshold. This recovers screen-share OCR damage
    # without weakening short or ambiguous names.
    if candidate:
        candidate_words = re.findall(r"[a-z0-9]+", _normalize_text(_normalize_inventory_tooltip_name(candidate)))
        variants = {"stronghold", "scorched"}.intersection(candidate_words)
        if variants and len(candidate_words) > 1:
            scored_matches = [
                (result, confidence)
                for result, confidence in scored_matches
                if len(result_words := re.findall(r"[a-z0-9]+", _normalize_text(result.name))) > 1
                and variants.issubset(result_words)
            ]
    ranked = sorted(scored_matches, key=lambda item: (-item[1], -len(item[0].name), item[0].name.lower()))
    adaptive_floor = min_score
    if candidate and ranked:
        normalized_candidate = _normalize_text(_normalize_inventory_tooltip_name(candidate))
        runner_up = ranked[1][1] if len(ranked) > 1 else 0
        if len(normalized_candidate) >= 14 and ranked[0][1] >= 0.82 and ranked[0][1] - runner_up >= 0.05:
            adaptive_floor = 0.82
    accepted = sorted(
        [(result, confidence) for result, confidence in scored_matches if confidence >= adaptive_floor],
        key=lambda item: (-item[1], -len(item[0].name), item[0].name.lower()),
    )
    if not accepted:
        return []
    if candidate:
        candidate_words = _normalize_text(_normalize_inventory_tooltip_name(candidate)).split()
        result_words = _normalize_text(accepted[0][0].name).split()
        if len(candidate_words) >= 3 and len(result_words) >= 3:
            family_similarity = difflib.SequenceMatcher(
                None, candidate_words[0], result_words[0]
            ).ratio()
            # CamelCase catalog families such as RediMake may be split by OCR
            # normalization. Compare the joined leading token as well.
            family_similarity = max(
                family_similarity,
                difflib.SequenceMatcher(
                    None, "".join(candidate_words[:2]), result_words[0]
                ).ratio(),
                difflib.SequenceMatcher(
                    None,
                    "".join(candidate_words)[:14],
                    "".join(result_words)[:14],
                ).ratio()
                if "".join(candidate_words)[:3] == "".join(result_words)[:3]
                else 0,
            )
            if family_similarity < 0.70:
                return []
    if len(accepted) > 1 and accepted[0][1] - accepted[1][1] < 0.04:
        if not candidate or not _inventory_top_match_has_distinctive_candidate_word(
            candidate, accepted[0][0].name, accepted[1][0].name
        ):
            return []
    return [accepted[0]]


def _inventory_top_match_has_distinctive_candidate_word(
    candidate: str, top_name: str, runner_up_name: str
) -> bool:
    words = lambda value: set(re.findall(r"[a-z0-9]+", _normalize_text(value)))
    candidate_words = words(_normalize_inventory_tooltip_name(candidate))
    top_words = words(top_name)
    runner_up_words = words(runner_up_name)
    distinctive = {
        word for word in top_words - runner_up_words if len(word) >= 3 and not word.isdigit()
    }
    return bool(candidate_words & distinctive)


def _inventory_tooltip_match_agrees_with_result(item: dict[str, Any], result_name: str) -> bool:
    item_name = _normalize_text(str(item.get("name") or ""))
    result = _normalize_text(result_name)
    attachment_terms = {"compensator", "suppressor"}
    item_terms = {term for term in attachment_terms if term in item_name}
    result_terms = {term for term in attachment_terms if term in result}
    if item_terms and result_terms and item_terms.isdisjoint(result_terms):
        return False
    return True


async def _inventory_scanner_diagnostics(
    text: str,
    min_score: float,
    exclude_words: str | None,
    scanner_lookups: dict[str, list[tuple[Any, float]]] | None = None,
) -> dict[str, Any]:
    exclude = {_normalize_text(word) for word in re.split(r"[,;\n]+", exclude_words or "") if word.strip()}
    raw_lines = [_clean_inventory_ocr_line(line) for line in re.split(r"[\r\n]+", text)]
    raw_lines = [line for line in raw_lines if line]
    candidate_values = _inventory_scanner_text_candidates(text, exclude)
    candidates: list[dict[str, Any]] = []

    for candidate in candidate_values[:30]:
        try:
            results = scanner_lookups.get(candidate, []) if scanner_lookups is not None else await _inventory_lookup_scored_matches(candidate, 5)
        except Exception as exc:
            candidates.append(
                {
                    "text": candidate,
                    "status": "lookup_error",
                    "reason": str(exc),
                    "matches": [],
                }
            )
            continue

        scored_matches = []
        for result, score in results:
            scored_matches.append(
                {
                    "name": result.name,
                    "category": result.category,
                    "item_type": _inventory_scanner_item_type(result, result.category),
                    "size": result.size,
                    "source_name": result.source_name,
                    "source_url": result.source_url,
                    "score": round(score, 2),
                    "accepted": score >= min_score,
                }
            )
        best_score = max((float(match["score"]) for match in scored_matches), default=0.0)
        candidates.append(
            {
                "text": candidate,
                "status": "accepted" if best_score >= min_score else "rejected",
                "reason": "catalog score passed" if best_score >= min_score else f"best score below {min_score:g}",
                "matches": sorted(scored_matches, key=lambda match: -float(match["score"])),
            }
        )

    candidate_norms = {_normalize_text(candidate) for candidate in candidate_values}
    rejected_lines = [
        {
            "text": line,
            "reason": "metadata/noise" if _inventory_scanner_line_is_metadata(line) else "not selected as candidate",
        }
        for line in raw_lines[:80]
        if _normalize_text(line) not in candidate_norms
    ]
    return {
        "min_score": min_score,
        "candidate_count": len(candidate_values),
        "candidates": candidates,
        "rejected_lines": rejected_lines[:40],
    }


async def _inventory_scanner_lookups(
    text: str,
    exclude_words: str | None,
    candidate_limit: int | None = None,
    category: str | None = None,
    item_type: str | None = None,
) -> dict[str, list[tuple[Any, float]]]:
    """Resolve each OCR candidate once for both matching and diagnostics.

    Catalog lookups are network-bound. A small concurrency limit keeps a scan
    inside reverse-proxy timeouts without flooding the upstream data source.
    """
    exclude = {_normalize_text(word) for word in re.split(r"[,;\n]+", exclude_words or "") if word.strip()}
    candidates = _inventory_scanner_text_candidates(text, exclude)
    if candidate_limit is not None:
        candidates = candidates[:max(1, candidate_limit)]
    semaphore = asyncio.Semaphore(4)

    async def lookup(candidate: str) -> tuple[str, list[tuple[Any, float]]]:
        async with semaphore:
            matches = (
                await _inventory_lookup_scored_matches(candidate, 5, category, quick=True)
                if category
                else await _inventory_lookup_scored_matches(candidate, 5, quick=True)
            )
            selected_type = _normalize_text(item_type or "")
            if selected_type:
                typed_matches = [
                    (result, score)
                    for result, score in matches
                    if selected_type in {
                        _normalize_text(getattr(result, "section", "") or ""),
                        _normalize_text(_inventory_scanner_item_type(result, category)),
                        _normalize_text(
                            _inventory_catalog_item_type(
                                getattr(result, "name", ""),
                                getattr(result, "category", None) or category,
                            )
                            or ""
                        ),
                    }
                ]
                if typed_matches:
                    matches = typed_matches
            return candidate, matches

    return dict(await asyncio.gather(*(lookup(candidate) for candidate in candidates)))


async def _inventory_lookup_scored_matches(
    candidate: str,
    limit: int = 5,
    category: str | None = None,
    quick: bool = False,
) -> list[tuple[Any, float]]:
    seen: set[str] = set()
    scored: list[tuple[Any, float]] = []

    # Live scans must not depend on PostgreSQL catalog hydration or an upstream
    # HTTP request. The bundled P4K index is already memory-resident and covers
    # the scanner's exact-title/alias use case. Keep richer catalog lookup as a
    # fallback only when local data cannot produce a confident answer.
    local_results = [
        *_inventory_scanner_catalog_supplements(candidate),
        *P4K_INVENTORY_CATALOG.lookup(candidate, limit * 2),
    ]
    for result in local_results:
        key = _normalize_text(getattr(result, "name", ""))
        if not key or key in seen:
            continue
        seen.add(key)
        names = (result.name, *getattr(result, "catalog_aliases", ()))
        scored.append(
            (
                result,
                max(_inventory_match_confidence(candidate, name) for name in names),
            )
        )
    if quick:
        ranked_local = sorted(scored, key=lambda item: (-item[1], -len(item[0].name), item[0].name.lower()))
        ranked_local = [
            item for item in ranked_local
            if len(_normalize_text(item[0].name).split()) > 1
            or not any(
                other_score >= item[1] and len(_normalize_text(other.name).split()) > 1
                for other, other_score in ranked_local
            )
        ]
        return ranked_local[:limit]

    async def lookup(query: str) -> list[Any]:
        try:
            categorized = (
                await state().sources.lookup_inventory_items(
                    query, limit=limit, category=category
                )
                if category
                else []
            )
            if any(
                max(
                    _inventory_match_confidence(candidate, name)
                    for name in (
                        result.name,
                        *getattr(result, "catalog_aliases", ()),
                    )
                )
                >= 0.88
                for result in categorized
            ):
                return categorized
            # Source categories do not map one-to-one to the website taxonomy
            # (for example Cargo -> Commodities and Usable -> Utility). Search
            # the complete catalog too, then rely on confidence and ambiguity
            # checks instead of silently hiding valid items.
            complete = await state().sources.lookup_inventory_items(query, limit=limit)
            combined: list[Any] = []
            combined_names: set[str] = set()
            for result in [*categorized, *complete]:
                key = _normalize_text(getattr(result, "name", ""))
                if not key or key in combined_names:
                    continue
                combined_names.add(key)
                combined.append(result)
            return combined[: limit * 2]
        except Exception:
            return []

    queries = _inventory_lookup_queries(candidate)
    if quick:
        queries = queries[:2]
    result_groups = await asyncio.gather(*(lookup(query) for query in queries))
    # Prefer supplements so their OCR aliases are retained when an incomplete
    # upstream result has the same canonical name.
    supplements = _inventory_scanner_catalog_supplements(candidate)
    result_groups.insert(0, supplements)
    existing_results = [result for group in result_groups for result in group]
    existing_is_confident = any(
        max(
            _inventory_match_confidence(candidate, name)
            for name in (result.name, *getattr(result, "catalog_aliases", ()))
        )
        >= 0.88
        for result in existing_results
    )
    # Data.p4k closes catalog/version gaps. Keep the richer Wiki result when
    # it already matches confidently, and pay the P4K fuzzy-index cost only
    # when the external catalog cannot resolve the OCR candidate.
    if not existing_is_confident:
        result_groups.append(P4K_INVENTORY_CATALOG.lookup(candidate, limit * 2))
    for results in result_groups:
        for result in results:
            key = _normalize_text(getattr(result, "name", ""))
            if not key or key in seen:
                continue
            seen.add(key)
            names = (result.name, *getattr(result, "catalog_aliases", ()))
            scored.append(
                (
                    result,
                    max(_inventory_match_confidence(candidate, name) for name in names),
                )
            )
    return sorted(scored, key=lambda item: (-item[1], item[0].name.lower()))[:limit]


def _inventory_scanner_catalog_supplements(candidate: str) -> list[ItemLocatorResult]:
    """Supply confirmed variants missing from the upstream searchable item catalog."""
    normalized = _normalize_text(_normalize_inventory_tooltip_name(candidate))
    variants = (
        (("bloodline",), 'Pyro RYT "Bloodline" Multi-Tool', "Multitool", "Utility", "Greycat Industrial"),
        (("hurston",), 'Pyro RYT "Hurston" Multi-Tool', "Multitool", "Utility", "Greycat Industrial"),
        (("microtech",), 'Pyro RYT "microTech" Multi-Tool', "Multitool", "Utility", "Greycat Industrial"),
        (("xdl", "mark", "monocular", "rangefinder"), 'XDL "Mark I" Monocular Rangefinder', "Gadgets", "Utility", "Behring Applied Technology"),
        (("maxlift", "aa", "support", "tractor", "beam"), "MaxLift AA Support Tractor Beam", "Tractor Beams", "Utility", "Greycat Industrial"),
        (("maxlift", "aa", "transport", "tractor", "beam"), "MaxLift AA Transport Tractor Beam", "Tractor Beams", "Utility", "Greycat Industrial"),
        (("bul", "h4", "armor", "steeltek"), "BUL-H4 Armor SteelTek", "Heavy", "Armor", "Clark Defense Systems"),
        (("c54", "ochelo", "smg"), 'C54 "Ochelo" SMG', "SMG", "Weapons", "Gemini"),
        (("c54", "0chelo", "smg"), 'C54 "Ochelo" SMG', "SMG", "Weapons", "Gemini"),
        (("tumbril", "cargo", "plushie"), "Tumbril Cargo Plushie", "Flair", "Other", "Tumbril Land Systems"),
        (("redimake", "item", "fabricator", "aa", "support"), "RediMake Item Fabricator AA Support", "Crafter", "Other", "RediMake"),
        (("morozov", "core", "stronghold"), "Morozov-SH-I Core Stronghold", "Core", "Armor", "Greycat Industrial"),
        (("morozov", "arms", "stronghold"), "Morozov-SH-I Arms Stronghold", "Arms", "Armor", "Greycat Industrial"),
        (("morozov", "legs", "stronghold"), "Morozov-SH-I Legs Stronghold", "Legs", "Armor", "Greycat Industrial"),
        (("palatino", "core", "stronghold"), "Palatino Core Stronghold", "Core", "Armor", "Roussimoff Rehabilitation Systems"),
        (("palatino", "backpack", "stronghold"), "Palatino Backpack Stronghold", "Backpack", "Armor", "Roussimoff Rehabilitation Systems"),
        (("testudo", "arms", "stronghold"), "Testudo Arms Stronghold", "Arms", "Armor", "Roussimoff Rehabilitation Systems"),
        (("testudo", "legs", "stronghold"), "Testudo Legs Stronghold", "Legs", "Armor", "Roussimoff Rehabilitation Systems"),
    )
    results: list[ItemLocatorResult] = []
    compact = normalized.replace(" ", "")
    if compact in {"tractorbeam", "xtractorbeam", "extractorbeam"}:
        results.append(
            ItemLocatorResult(
                id=-9_999,
                name="TruHold Tractor Beam Attachment",
                section="Attachments",
                category="Utility",
                company_name="Greycat Industrial",
                size=None,
                wiki_url="https://starcitizen.tools/TruHold_Tractor_Beam_Attachment",
                source_url="https://starcitizen.tools/TruHold_Tractor_Beam_Attachment",
                source_name="Star Citizen Wiki",
                purchases=[],
                catalog_aliases=("Tractorbeam", "Tractor Beam"),
            )
        )
    for markers, name, section, category, company in variants:
        if not all(marker in compact for marker in markers):
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
        wiki_title = name.replace(" ", "_").replace('"', "%22")
        results.append(
            ItemLocatorResult(
                id=-(10_000 + len(results)),
                name=name,
                section=section,
                category=category,
                company_name=company,
                size=None,
                wiki_url=f"https://starcitizen.tools/{wiki_title}",
                source_url=f"https://starcitizen.tools/{wiki_title}",
                source_name="Star Citizen Wiki",
                purchases=[],
                catalog_aliases=(f"pyro_ryt_{slug}_multitool",),
            )
        )
    return results


def _inventory_lookup_queries(candidate: str) -> list[str]:
    normalized = _normalize_inventory_tooltip_name(candidate)
    words = [word for word in re.split(r"\s+", normalized.strip()) if word]
    queries = [normalized]
    if len(words) >= 2:
        queries.append(" ".join(words[:2]))
        if len(words[0]) >= 5 or re.search(r"\d", words[0]):
            queries.append(words[0])
    if len(words) >= 3:
        queries.append(" ".join(words[:3]))
        queries.append(" ".join(words[-2:]))
    return _unique_preserve_order(query for query in queries if len(query) >= 3)


def _inventory_scanner_notes(notes: object, confidence: float, candidate: str) -> str:
    base = str(notes or "Imported from hover scanner")
    suffix = f"Match: {round(confidence * 100)}% from '{candidate}'"
    if suffix in base:
        return base
    return f"{base} ({suffix})"


def _inventory_scanner_text_candidates(text: str, exclude_words: set[str] | None = None) -> list[str]:
    exclude_words = exclude_words or set()
    candidates: list[str] = []
    seen: set[str] = set()
    raw_lines = [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]
    # Some game builds expose an internal localization key instead of a
    # display title. Preserve its separators for class-name alias matching;
    # generic OCR cleanup would otherwise lower an otherwise exact match.
    for raw_line in raw_lines:
        if re.search(r"(?i)item[\W_]*name", raw_line):
            _add_inventory_candidate(candidates, seen, raw_line, exclude_words)
    lines = [_clean_inventory_ocr_line(line) for line in raw_lines]
    lines = [line for line in lines if line]
    blocks = _inventory_tooltip_blocks(lines)

    for block in blocks:
        tooltip_name = _inventory_tooltip_name(block)
        if tooltip_name:
            _add_inventory_candidate(candidates, seen, tooltip_name, exclude_words)

    relevant_lines = [line for block in blocks for line in block]
    for line in relevant_lines:
        if _inventory_scanner_line_is_metadata(line):
            continue
        normalized_line = _normalize_inventory_tooltip_name(line)
        _add_inventory_candidate(candidates, seen, normalized_line, exclude_words)
        for part in re.split(r"\s{2,}|[|•·]", normalized_line):
            _add_inventory_candidate(candidates, seen, part, exclude_words)

    joined = " ".join(relevant_lines)
    for pattern in (
        r"\b[A-Z]{2,4}[- ]\d+\s+[A-Z][A-Za-z0-9'\"() -]{2,40}",
        r"\b[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z0-9'\"() -]+){1,5}\b",
    ):
        for match in re.finditer(pattern, joined):
            _add_inventory_candidate(candidates, seen, _normalize_inventory_tooltip_name(match.group(0)), exclude_words)
            if len(candidates) >= 30:
                return candidates
    return candidates[:30]


def _add_inventory_candidate(
    candidates: list[str],
    seen: set[str],
    value: str,
    exclude_words: set[str],
) -> None:
    candidate = " ".join(str(value or "").split()).strip(" -:,.")
    normalized = _normalize_text(candidate)
    if not normalized or normalized in seen:
        return
    if len(candidate) < 3 or len(candidate) > 80:
        return
    if any(word and word in normalized for word in exclude_words):
        return
    if _inventory_scanner_line_is_metadata(candidate):
        return
    if not any(char.isalpha() for char in candidate):
        return
    seen.add(normalized)
    candidates.append(candidate)


def _inventory_scanner_line_is_metadata(line: str) -> bool:
    normalized = _normalize_text(line)
    if not normalized:
        return True
    compact = normalized.replace(" ", "")
    blocked_exact = {
        "inventory",
        "personal all",
        "personal backpack",
        "local local",
        "looting view",
        "move all",
        "clear filters",
        "empty",
    }
    blocked_compact = {
        "inventory",
        "personalall",
        "personalbackpack",
        "locallocal",
        "lootingview",
        "moveall",
        "clearfilters",
        "empty",
    }
    if normalized in blocked_exact or compact in blocked_compact:
        return True
    if compact.startswith("move") and len(compact) <= 8:
        return True
    blocked_prefixes = (
        "volume",
        "capacity",
        "manufacturer",
        "type",
        "item type",
        "class",
        "magazine size",
        "rate of fire",
        "fire rate",
        "effective range",
        "attachments",
        "attachment point",
        "underbarrel",
        "barrel",
        "optics",
        "magnification",
        "zoom",
        "aim time",
        "impact force",
        "recoil",
        "damage",
        "size",
        "quality",
    )
    if any(
        re.match(rf"^{re.escape(prefix)}(?:\b|\s|:)", normalized)
        for prefix in blocked_prefixes
    ):
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:scu|uscu|q|rpm|m)", normalized):
        return True
    words = normalized.split()
    if len(words) > 10:
        return True
    if len(words) >= 9 and sum(1 for word in words if word in {"the", "and", "to", "of", "for", "that", "with"}) >= 3:
        return True
    return False


def _inventory_match_confidence(candidate: str, item_name: str) -> float:
    if _inventory_scanner_line_is_metadata(candidate):
        return 0
    candidate_norm = _normalize_text(_normalize_inventory_tooltip_name(candidate))
    item_norm = _normalize_text(_strip_inventory_item_prefix(item_name))
    if not candidate_norm or not item_norm:
        return 0
    if candidate_norm == item_norm:
        return 1
    suffix_score = _inventory_distinctive_suffix_score(candidate_norm, item_norm)
    if item_norm in candidate_norm:
        extra_words = set(candidate_norm.split()) - set(item_norm.split())
        ceiling = 0.88 if extra_words else 0.96
        containment_score = min(
            ceiling,
            len(item_norm) / max(len(candidate_norm), 1) + 0.25,
        )
        if suffix_score >= 0.82:
            return max(containment_score, min(0.99, 0.9 + ((suffix_score - 0.82) * 0.5)))
        return containment_score
    if candidate_norm in item_norm:
        return min(0.9, len(candidate_norm) / max(len(item_norm), 1) + 0.2)
    candidate_words = set(candidate_norm.split())
    item_words = set(item_norm.split())
    overlap = len(candidate_words & item_words)
    word_score = (
        (2 * overlap) / max(len(candidate_words) + len(item_words), 1)
        if overlap else 0
    )
    typo_score = difflib.SequenceMatcher(None, candidate_norm, item_norm).ratio()
    compact_typo_score = difflib.SequenceMatcher(
        None,
        candidate_norm.replace(" ", ""),
        item_norm.replace(" ", ""),
    ).ratio()
    score = max(word_score, typo_score * 0.95, compact_typo_score * 0.99)
    if suffix_score >= 0.82:
        score = max(score, min(0.99, 0.9 + ((suffix_score - 0.82) * 0.5)))
    candidate_family = _inventory_name_family(candidate_norm)
    item_family = _inventory_name_family(item_norm)
    if candidate_family and item_family and candidate_family != item_family:
        family_similarity = difflib.SequenceMatcher(None, candidate_family, item_family).ratio()
        if family_similarity < 0.72 and compact_typo_score < 0.85 and suffix_score < 0.82:
            score = min(score, 0.65)
    candidate_numbers = set(re.findall(r"\d+", candidate_norm))
    item_numbers = set(re.findall(r"\d+", item_norm))
    if candidate_numbers and item_numbers and not (candidate_numbers & item_numbers):
        score = min(score, 0.65)
    # Stabilize threshold comparisons such as an intended 0.88 score that
    # binary floating point otherwise represents as 0.8799999999999999.
    return round(score, 6)


def _inventory_distinctive_suffix_score(candidate_norm: str, item_norm: str) -> float:
    item_words = item_norm.split()
    if not item_words:
        return 0
    # Multi-word catalog names frequently share generic type suffixes such as
    # "Rifle" or "Multi-Tool". Those suffixes cannot identify a variant.
    if len(item_words) > 1:
        return 0
    suffix = item_words[-1]
    if len(suffix) < 5 or not suffix.isalpha():
        return 0
    candidate_words = candidate_norm.split()
    candidate_tail = candidate_words[-1] if candidate_words else candidate_norm
    compact_candidate = candidate_norm.replace(" ", "")
    trailing_scores = [
        difflib.SequenceMatcher(
            None,
            compact_candidate[-length:],
            suffix,
        ).ratio()
        for length in range(max(3, len(suffix) - 2), len(suffix) + 3)
        if len(compact_candidate) >= length
    ]
    return max(
        [difflib.SequenceMatcher(None, candidate_tail, suffix).ratio(), *trailing_scores]
    )


def _inventory_name_family(normalized_name: str) -> str | None:
    for word in normalized_name.split():
        if any(char.isalpha() for char in word) and len(word) >= 3:
            return word
    return None


def _best_inventory_item_lookup(name: str, results: list[Any]) -> Any | None:
    if not results:
        return None
    normalized = _normalize_text(name)
    for result in results:
        if _normalize_text(getattr(result, "name", "")) == normalized:
            return result
    for result in results:
        result_name = _normalize_text(getattr(result, "name", ""))
        if normalized in result_name or result_name in normalized:
            return result
    return results[0]


def _inventory_item_from_tooltip_text(
    text: str,
    default_location: str,
    default_category: str | None,
    matched_name: str | None = None,
) -> dict[str, Any] | None:
    lines = [_clean_inventory_ocr_line(line) for line in re.split(r"[\r\n]+", text)]
    lines = [line for line in lines if line]
    blocks = _inventory_tooltip_blocks(lines)
    lines = _inventory_tooltip_block_for_match(blocks, matched_name) if blocks else []
    if not lines:
        return None
    name = _inventory_tooltip_name(lines)
    if not name:
        return None
    category, item_type = _inventory_tooltip_category(lines, default_category)
    item_size = _inventory_tooltip_size(lines)
    if re.search(r"(?:^|\s)x?\s*\d+(?:\.\d+)?\s*$", lines[0], flags=re.IGNORECASE):
        stack_item = _inventory_item_from_ocr_line(lines[0], default_location, default_category)
        if stack_item:
            stack_item["notes"] = "Imported from hover scanner"
            stack_item["category"] = category or stack_item["category"]
            stack_item["item_type"] = item_type or stack_item["item_type"]
            stack_item["item_size"] = item_size
            return stack_item
    quality = _inventory_tooltip_quality(lines, name)
    volume_scu = _inventory_tooltip_volume_scu(lines)
    uses_scu = _inventory_tooltip_uses_scu(category, item_type, lines)
    if not uses_scu:
        volume_scu = None
        if not _inventory_tooltip_has_explicit_quality(lines):
            quality = None
    if quality is None and volume_scu is None:
        stack_item = _inventory_item_from_ocr_line(name, default_location, default_category)
        if stack_item:
            stack_item["notes"] = "Imported from hover scanner"
            stack_item["category"] = category or stack_item["category"]
            stack_item["item_type"] = item_type or stack_item["item_type"]
            stack_item["item_size"] = item_size
            return stack_item
    details = []
    if quality is not None:
        details.append(f"Quality: {quality:g}")
    if item_size:
        details.append(f"Size: {item_size}")
    if volume_scu is not None:
        details.append(f"Volume: {volume_scu:g} SCU")
    return {
        "name": name,
        "category": category,
        "item_type": item_type,
        "item_size": item_size,
        "location": default_location,
        "quantity": volume_scu if uses_scu and volume_scu is not None else 1.0,
        "quality": quality,
        "volume_scu": volume_scu,
        "notes": "Imported from hover scanner" + (f" ({', '.join(details)})" if details else ""),
    }


def _inventory_tooltip_block_for_match(blocks: list[list[str]], matched_name: str | None) -> list[str]:
    if not blocks:
        return []
    if not matched_name:
        return blocks[0]
    return max(
        blocks,
        key=lambda block: _inventory_match_confidence(_inventory_tooltip_name(block) or "", matched_name),
    )


def _inventory_tooltip_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        normalized = _normalize_text(line)
        if not normalized:
            continue
        if current and _inventory_line_starts_tooltip(line) and any(_inventory_line_is_tooltip_stat(item) for item in current):
            blocks.append(_inventory_tooltip_relevant_lines(current))
            current = [line]
            continue
        current.append(line)
    if current:
        blocks.append(_inventory_tooltip_relevant_lines(current))
    stat_blocks = [
        block
        for index, block in enumerate(blocks)
        if any(_inventory_line_is_tooltip_stat(line) for line in block)
        and (index == 0 or sum(1 for line in block if _inventory_line_is_tooltip_stat(line)) >= 2)
    ]
    return stat_blocks or blocks


def _inventory_line_starts_tooltip(line: str) -> bool:
    normalized = _normalize_text(line)
    if not normalized or _inventory_scanner_line_is_metadata(line):
        return False
    if _inventory_line_is_tooltip_stat(line):
        return False
    if re.search(r"\b\d{1,4}\b.*\b(?:scu|uscu|5cu)\b", normalized):
        return False
    words = normalized.split()
    if len(words) > 7:
        return False
    if sum(1 for word in words if word in {"the", "and", "to", "of", "for", "that", "with", "where", "you"}) >= 2:
        return False
    return any(char.isalpha() for char in line)


def _inventory_line_is_tooltip_stat(line: str) -> bool:
    normalized = _normalize_text(line)
    return normalized.startswith(
        (
            "volume",
            "manufacturer",
            "type",
            "item type",
            "attachment point",
            "attachmentpoint",
            "magnification",
            "zoom",
            "aim time",
            "parallax",
            "size",
            "class",
            "magazine size",
            "rate of fire",
            "fire rate",
            "effective range",
            "attachments",
            "capacity",
            "quality",
            "visual recoil",
        )
    )


def _inventory_tooltip_relevant_lines(lines: list[str]) -> list[str]:
    relevant: list[str] = []
    saw_stat = False
    after_description = False
    for line in lines:
        normalized = _normalize_text(line)
        if not normalized:
            continue
        if after_description:
            if normalized.startswith(("capacity", "quality")):
                relevant.append(line)
                continue
            if re.search(r"\b\d{1,4}\b.*\b(?:scu|uscu|5cu)\b", normalized) and not normalized.startswith(
                ("volume", "manufacturer", "type", "item type", "attachment", "magnification", "zoom", "aim", "size")
            ):
                relevant.append(line)
            continue
        if _inventory_line_is_tooltip_stat(line):
            saw_stat = True
            relevant.append(line)
            continue
        words = normalized.split()
        looks_like_description = len(words) >= 7 and sum(
            1 for word in words if word in {"the", "and", "to", "of", "for", "that", "with", "where", "you"}
        ) >= 2
        if saw_stat and looks_like_description:
            after_description = True
            continue
        relevant.append(line)
    return relevant


def _inventory_tooltip_name(lines: list[str]) -> str | None:
    blocked_prefixes = (
        "volume",
        "capacity",
        "storage",
        "quality",
        "1:",
        "2:",
        "3:",
        "4:",
        "5:",
        "featuring",
        "the ",
        "this ",
        "when ",
        "it ",
    )
    blocked_exact = {"empty", "personal", "backpack", "local", "looting view", "move all", "tart", "start"}
    for line in lines:
        lowered = line.casefold()
        if lowered in blocked_exact or lowered.startswith(blocked_prefixes):
            continue
        if _inventory_is_noisy_header(line):
            continue
        if re.search(r"\d+\s*(?:/|scu|µscu|uscu|q\b)", lowered):
            continue
        if 3 <= len(line) <= 80 and any(char.isalpha() for char in line):
            return _normalize_inventory_tooltip_name(line)
    return None


def _inventory_tooltip_quality(lines: list[str], name: str) -> float | None:
    for line in lines:
        if "quality" in line.casefold():
            match = re.search(r"(\d+(?:\.\d+)?)", line)
            if match:
                return float(match.group(1))
    label = name.split()[-1] if name else ""
    for index, line in enumerate(lines):
        if label and label.casefold() not in line.casefold():
            if re.fullmatch(r"\d{1,4}", line):
                nearby = " ".join(lines[index + 1 : index + 3]).casefold()
                if label.casefold() in nearby or "scu" in nearby:
                    return float(line)
            continue
        line_without_scu = re.sub(r"\d+(?:\.\d+)?\s*(?:scu|µscu|uscu|5cu)", " ", line, flags=re.IGNORECASE)
        numbers = [
            float(value)
            for value in re.findall(r"(?<![\d.])(\d{1,4})(?![\d.])", line_without_scu)
        ]
        if numbers:
            return numbers[-1]
    return None


def _inventory_tooltip_category(lines: list[str], default_category: str | None) -> tuple[str | None, str | None]:
    joined = " ".join(lines).casefold()
    if re.search(r"\bitem\s*type\s*[: ]\s*(?:lmg|rifle|shotgun|sniper|smg|launcher|railgun)\b", joined):
        return "Personal Weapons", "Primary"
    if re.search(r"\bitem\s*type\s*[: ]\s*(?:pistol|sidearm)\b", joined):
        return "Personal Weapons", "Sidearm"
    if "personal weapon" in joined or re.search(r"\b(pistol|rifle|shotgun|sniper|smg|lmg)\b", joined):
        return "Personal Weapons", "Primary"
    if (
        "attachmentpoint" in joined
        or "attachment point" in joined
        or "magnification" in joined
        or "optic" in joined
        or "holographic" in joined
        or "telescopic" in joined
    ):
        return "Personal Weapons", "Attachments"
    return default_category, None


def _inventory_tooltip_uses_scu(category: str | None, item_type: str | None, lines: list[str]) -> bool:
    joined = " ".join(lines).casefold()
    if category == "Personal Weapons" or item_type in {"Attachments", "Weapons"}:
        return False
    return "scu" in joined or "commodity" in joined or "material" in joined


def _inventory_tooltip_has_explicit_quality(lines: list[str]) -> bool:
    return any("quality" in line.casefold() for line in lines)


def _inventory_tooltip_volume_scu(lines: list[str]) -> float | None:
    joined = " ".join(lines)
    scu_matches = re.findall(r"(\d+(?:\.\d+)?)\s*(?:SCU|5CU)", joined, flags=re.IGNORECASE)
    if scu_matches:
        return float(scu_matches[-1])
    micro_match = re.search(r"Volume\s*[: ]\s*(\d+(?:\.\d+)?)\s*(?:µSCU|uSCU|USCU|pSCU)", joined, flags=re.IGNORECASE)
    if micro_match:
        return float(micro_match.group(1)) / 1_000_000
    return None


def _inventory_tooltip_size(lines: list[str]) -> str | None:
    for line in lines:
        match = re.search(r"^Size\s*[: ]\s*(S?\d+)\b", line, flags=re.IGNORECASE)
        if match:
            value = match.group(1).upper()
            return value if value.startswith("S") else f"Size {value}"
    return None


def _clean_inventory_ocr_line(value: str) -> str:
    value = value.replace("μ", "µ").replace("Âµ", "µ")
    value = re.sub(r"[^A-Za-z0-9'’+./():µ -]", " ", value)
    return " ".join(value.split()).strip(" -.")


def _normalize_inventory_tooltip_name(value: str) -> str:
    value = _strip_inventory_item_prefix(value)
    value = re.sub(r"([a-z])([A-Z])", r"\1 \2", value)
    value = value.replace("KopionHorn", "Kopion Horn")
    value = re.sub(r'(\w)"', r'\1 "', value)
    value = re.sub(r'"(\()', r'" \1', value)
    value = re.sub(r"\)(\w)", r") \1", value)
    value = re.sub(r"(\d+)x([A-Z])", r"\1x \2", value)
    value = " ".join(value.split())
    replacements = {
        r"\bmed\s+pen\b": "MedPen",
        r"\bchemozaly\b": "Hemozal",
        r"\bchemozan\b": "Hemozal",
        r"\bhemozan\b": "Hemozal",
        r"\bbloodino\b": "Bloodline",
        r"\bbloodlino\b": "Bloodline",
        r"\bpiconlla\b": "Piconalia",
        r"\barelight\b": "Arclight",
        r"\brangetinder\b": "Rangefinder",
        r"\bx\s*dl[- ]*mark\b": "XDL Mark",
        r"\bx\s*l[- ]*mark\b": "XDL Mark",
        r"\bpyro\s*ryt\b": "Pyro RYT",
        r"\bryt\s*(bloodline|hurston|micro\s*tech)\b": r"RYT \1",
        r"\bmulti[- ]?tooi\b": "Multi-Tool",
        r"\bmult[- ]?tooi\b": "Multi-Tool",
        r"\bmuti[- ]?tool\b": "Multi-Tool",
        r"\bmult[- ]?tol\b": "Multi-Tool",
        r"\bmut[- ]?tool\b": "Multi-Tool",
        r"\b(bloodline|hurston|micro\s*tech)[' ]+(?=multi[- ]?tool\b)": r"\1 ",
        r"\bmax\s*(?:lit|lift|ift)\b": "MaxLift",
        r"\bkilshot\b": "Killshot",
        r"\bkillshot\b": "Killshot",
        r"\brrie\b": "Rifle",
        r"\brifie\b": "Rifle",
        r"\brile\b": "Rifle",
        r"\brfie\b": "Rifle",
        r"\bparalax\b": "Parallax",
        r"\bsorguine\b": "Sanguine",
        r"\bsarguine\b": "Sanguine",
        r"\b0t([48])[- ]*rf\b": r"OT\1-RF",
        r"\bscorchecl\b": "Scorched",
        r"\bcompensatora\b": "Compensator",
        # RapidOCR commonly reads the narrow trailing numeral 1 as a lowercase
        # L. Restrict this to numbered Sion attachments so ordinary words
        # ending in L remain untouched.
        r"\bsion\s+compensatorl\b": "Sion Compensator1",
        r"^focus\s+illl\s+module$": "Focus III Module",
        # The thin "III" in the Deadbolt title commonly collapses into "i" or
        # "im" at screen-share resolution. Keep VI untouched so the two cannon
        # variants remain distinguishable.
        r"\b(?:deed|dead)bolti(?:m)?\s*cannon\b": "Deadbolt III Cannon",
        # Stable one-second screen-share distortions from the permanent Medal
        # corpus. Keep these anchored to full titles so unrelated catalog names
        # cannot be silently coerced.
        r"^csp[- ]*6a\s+bacoacx\s*epooe$": "CSP-68L Backpack Epoque",
        r"^cr\s*het\s+aa\s+support$": "Chiron Helmet AA Support",
        r"^vetse\s*heet\s+excutie$": "Venture Helmet Executive",
        r"^getrcon\s+epoe$": "Geist Armor Core Epoque",
        r"^tana\s*fot\s*heinet\s+murray\s+cup$": "Tailwind Flight Helmet Murray Cup",
        r"^exhet\s*rd\s+alert$": "Arden-SL Helmet Red Alert",
        r"^ae\s*les\s+red\s+aert$": "Arden-SL Legs Red Alert",
        r"^aop4\s*as\s*re\s*alert$": "ADP-mk4 Arms Red Alert",
        r"^eckpeck\s+red\s+alert$": "Arden-CL Backpack Red Alert",
        r"^acopo\s+mono?cte$": "Jacopo Monocle",
        r"^ploe\s+sueter\s+tannenbs$": "Piconalia Sweater Tannenbaum",
        r"^p[u]?ner\s*ma[a]?\s*aa\s*suepot$": "Purifier Mask AA Support",
        r"^teewee\s*boets\s*as[o0]\s*en$": "ThermoWeave Boots ASD Edition",
        r"^c[h]?roe\s+one\s+hend\s+gear\s+strker$": "Chrome Dome Head Gear Striker",
        r"^cser[e]?\s+acket$": "Calister Jacket",
        r"^stheorit$": "StarHeart",
        r"^oayssey\s+racg\s+heinet\s+aipha$": "Odyssey II Racing Helmet Alpha",
        r"^neloi\s+boot\s*and\s*pants\s+striker$": "Navoi Boot and Pants Striker",
        r"^bocat\s+bonber\s+cket\s+netsen$": "Bobcat Bomber Jacket Nelson",
        r"^bcat\s+boner\s+icket\s+tarne$": "Bobcat Bomber Jacket Tarmac",
        r"^deadbolt\s*m\s+cannon$": "Deadbolt III Cannon",
        r"^mil\s*1[./ ]*a\s*vk[- ]*00$": "VK-00",
        r"^lox\s*core$": "LuxCore",
        r"^lnra[- ]*flov$": "Ultra-Flow",
        r"\btetsudo\b": "Testudo",
        r"^dtune$": "Strata Legs Neptune",
        r"^restarter$": "Defiance Core Firestarter",
        r"^ituitimatun$": "Sabine Undersuit Ultimatum",
        r"^torrenti\s*module$": "Torrent II Module",
        r"^uo\s*m\s*cargo\s+pushie$": "Tumbril Cargo Plushie",
        r"^uminala\s+s5\s*coin$": "Luminalia '55 Coin",
        r"^abml\s*cargo\s+plushie$": "T.A.B.A. Cargo Plushie",
        r"^redi\s*make\s+ltem\s+fabricator\s+aa\s+support$": "RediMake Item Fabricator AA Support",
        r"\barrowh(?:e|c)ad\b": "Arrowhead",
        r"\bexecutlve\b": "Executive",
        r"\bsnlper\b": "Sniper",
    }
    for pattern, replacement in replacements.items():
        value = re.sub(pattern, replacement, value, flags=re.IGNORECASE)
    value = re.sub(r'(\w)\s+"(?=\s|$)', r'\1"', value)
    return " ".join(value.split())


def _strip_inventory_item_prefix(value: str) -> str:
    """Remove the optional in-game class/grade prefix before catalog matching."""
    return re.sub(
        r"^\s*[a-z]{2,5}\s*(?:[/|\\]\s*)?\d+\s*[/|\\]\s*[a-z]\s*",
        "",
        str(value or ""),
        count=1,
        flags=re.IGNORECASE,
    ).strip()


def _inventory_is_noisy_header(value: str) -> bool:
    normalized = re.sub(r"[^a-z]", "", value.casefold())
    if "access" in normalized or "stor" in normalized and "acce" in normalized:
        return True
    if normalized.endswith("rccese") or normalized.endswith("rccece"):
        return True
    return False


def _inventory_item_from_ocr_line(
    line: str,
    default_location: str,
    default_category: str | None,
) -> dict[str, Any] | None:
    cleaned = _clean_inventory_ocr_line(line)
    if len(cleaned) < 3:
        return None
    blocked = {
        "inventory",
        "local inventory",
        "external inventory",
        "personal inventory",
        "filter",
        "search",
        "category",
        "location",
        "station",
        "quantity",
        "qty",
        "name",
        "items",
    }
    if cleaned.casefold() in blocked:
        return None

    quantity = 1.0
    quantity_match = re.search(r"(?:^|\s)(?:x\s*)?(\d+(?:\.\d+)?)(?:\s*x)?$", cleaned, flags=re.IGNORECASE)
    if quantity_match and quantity_match.start(1) > 0:
        quantity = float(quantity_match.group(1))
        cleaned = cleaned[: quantity_match.start(0)].strip(" -.")
    prefix_match = re.match(r"^(?:x\s*)?(\d+(?:\.\d+)?)\s+(.+)$", cleaned, flags=re.IGNORECASE)
    if prefix_match:
        quantity = float(prefix_match.group(1))
        cleaned = prefix_match.group(2).strip(" -.")

    if len(cleaned) < 3 or cleaned.casefold() in blocked:
        return None
    return {
        "name": cleaned,
        "category": default_category,
        "item_type": None,
        "item_size": None,
        "location": default_location,
        "quantity": quantity,
        "quality": None,
        "volume_scu": None,
        "notes": "Imported from screen capture",
    }


def _clean_blueprint_ocr_line(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9'’+./() -]", " ", value)
    value = " ".join(value.split()).strip(" -.")
    blocked = {"owned", "blueprint", "blueprints", "craft", "category", "search", "filter"}
    if _normalize_text(value) in blocked:
        return ""
    return value


def _blueprint_match_confidence(candidate: str, blueprint_name: str) -> float:
    candidate_norm = _normalize_text(candidate)
    blueprint_norm = _normalize_text(blueprint_name)
    if not candidate_norm or not blueprint_norm:
        return 0
    if candidate_norm == blueprint_norm:
        return 1
    if blueprint_norm in candidate_norm:
        return min(0.95, len(blueprint_norm) / max(len(candidate_norm), 1) + 0.25)
    if candidate_norm in blueprint_norm:
        return min(0.88, len(candidate_norm) / max(len(blueprint_norm), 1) + 0.2)
    candidate_words = set(candidate_norm.split())
    blueprint_words = set(blueprint_norm.split())
    overlap = len(candidate_words & blueprint_words)
    return overlap / max(len(blueprint_words), 1)


@app.get("/api/items")
async def items(
    query: str | None = None,
    category: str | None = None,
    section: str | None = None,
    size: str | None = None,
    location: str | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    page: int = Query(default=1, ge=1),
) -> list[dict[str, Any]]:
    return encode(await state().sources.lookup_items(query, category, section, size, location, limit, page))


@app.get("/api/items/{item_id}")
async def item(item_id: int) -> dict[str, Any]:
    result = await state().sources.lookup_item_by_id(item_id)
    if result is None:
        not_found(f"No item found for id {item_id}.")
    return encode(result)


@app.get("/api/loot/items")
async def loot_item(query: str = Query(min_length=2, max_length=160)) -> dict[str, Any]:
    result = await state().sources.lookup_loot_item(query)
    if result is None:
        not_found(f"No lootable item found for {query}.")
    payload = encode(result)
    payload["community_sightings"] = await state().cache.loot_location_evidence(result.name)
    return payload


@app.post("/api/loot/reports")
async def report_loot_sighting(request: LootSightingRequest, user=Depends(require_user)) -> dict[str, Any]:
    item = await state().sources.lookup_loot_item(request.item_name)
    if item is None:
        not_found(f"No lootable item found for {request.item_name}.")
    report_id = await state().cache.add_loot_sighting_report(
        item_uuid=item.uuid,
        item_name=item.name,
        location=request.location.strip(),
        celestial_body=(request.celestial_body or "").strip() or None,
        location_type=(request.location_type or "").strip() or None,
        game_version=(request.game_version or item.game_version or "").strip() or None,
        notes=(request.notes or "").strip() or None,
        screenshot_url=None,
        source_url=(request.source_url or "").strip() or None,
        reporter_id=user.id,
        reporter_name=user.display_name or user.username,
        guild_id=None,
        channel_id=None,
    )
    return {"report_id": report_id, "status": "pending"}


@app.get("/api/autocomplete/loot-items")
async def autocomplete_loot_items(query: str = "") -> list[str]:
    return await state().sources.autocomplete_loot_items(query)


@app.get("/api/autocomplete/items")
async def autocomplete_items(query: str = "") -> list[str]:
    return await state().sources.autocomplete_items(query)


@app.get("/api/trade/routes")
async def trade_routes(
    starting_point: str,
    ship: str = "Ironclad Assault",
    investment: float = Query(default=1_000_000, gt=0),
    cargo_capacity_scu: float | None = Query(default=None, gt=0),
    max_stops: int = Query(default=5, ge=2, le=5),
    stay_system: str | None = None,
    circular_only: bool = True,
) -> dict[str, Any]:
    capacity = cargo_capacity_scu
    if capacity is None:
        ship_result = await state().sources.lookup_ship(ship)
        capacity = ship_result.cargo_capacity if ship_result and ship_result.cargo_capacity else None
    if capacity is None:
        raise HTTPException(status_code=422, detail="Cargo capacity is required when the ship is unknown.")
    result = await state().sources.lookup_trade_routes(
        ship,
        capacity,
        starting_point,
        investment,
        max_stops,
        stay_system,
        circular_only,
    )
    if result is None or not result.legs:
        not_found("No profitable circular route found.")
    return encode(result)


@app.get("/api/missions")
async def missions(
    query: str | None = None,
    region: str | None = None,
    contractor: str | None = None,
    reputation_level: str | None = None,
    mission_type: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    page: int = Query(default=1, ge=1),
) -> list[dict[str, Any]]:
    return encode(await state().sources.lookup_missions(
        query=query, region=region, contractor=contractor,
        reputation_level=reputation_level, mission_type=mission_type,
        limit=limit, page=page,
    ))


@app.get("/api/missions/wikelo")
async def wikelo_missions(
    query: str = Query(min_length=1, max_length=120),
    limit: int = Query(default=25, ge=1, le=25),
) -> list[dict[str, Any]]:
    return encode(await state().sources.lookup_wikelo(query, limit))


@app.get("/api/autocomplete/wikelo")
async def autocomplete_wikelo(query: str = "") -> list[str]:
    return await state().sources.autocomplete_wikelo(query)


@app.get("/api/missions/facets")
async def mission_facets() -> dict[str, list[str]]:
    contractors, reputation_levels, mission_types, systems = await asyncio.gather(
        state().sources.autocomplete_missions("contractor", "", 10000),
        state().sources.autocomplete_missions("reputation_level", "", 10000),
        state().sources.autocomplete_missions("mission_type", "", 10000),
        state().sources.autocomplete_missions("region", "", 10000),
    )
    return {
        "contractors": contractors,
        "reputation_levels": reputation_levels,
        "mission_types": mission_types,
        "systems": systems,
    }


@app.get("/api/autocomplete/missions")
async def autocomplete_missions(filter_name: str = "name", query: str = "") -> list[str]:
    return await state().sources.autocomplete_missions(filter_name, query)


@app.get("/api/autocomplete/trade-locations")
async def autocomplete_trade_locations(query: str = "") -> list[str]:
    return await state().sources.autocomplete_trade_locations(query)


@app.get("/api/exec/status")
async def exec_status() -> dict[str, Any]:
    source_cycle_start = await fetch_exec_cycle_start_unix(state().settings.http_timeout_seconds)
    source_status = calculate_exec_hangar_status(source_cycle_start)
    override = await state().cache.get(EXEC_OVERRIDE_CACHE_KEY)
    active_status = source_status
    if isinstance(override, dict) and isinstance(override.get("cycle_start_unix"), int):
        active_status = calculate_exec_hangar_status(override["cycle_start_unix"])
    return {
        "source": encode(source_status),
        "active": encode(active_status),
        "override": override,
    }


@app.post("/api/exec/override", dependencies=[Depends(require_change_admin)])
async def set_exec_override(payload_request: ExecOverrideRequest, request: Request) -> dict[str, Any]:
    cycle_start = calculate_cycle_start_from_phase(payload_request.phase, payload_request.remaining_minutes)
    payload = {
        "cycle_start_unix": cycle_start,
        "phase": payload_request.phase,
        "remaining_minutes": payload_request.remaining_minutes,
        "corrected_by": payload_request.corrected_by,
        "User": _website_audit_user(current_user_from_request(request, state().settings)),
        "created_at": int(time.time()),
    }
    await state().cache.set(EXEC_OVERRIDE_CACHE_KEY, payload, 315360000)
    await state().cache.add_audit_event("Website Executive Hangar Override Set", payload, "timers")
    return {"status": "saved", "override": payload}


@app.delete("/api/exec/override", dependencies=[Depends(require_change_admin)])
async def clear_exec_override(request: Request) -> dict[str, str]:
    await state().cache.delete(EXEC_OVERRIDE_CACHE_KEY)
    await state().cache.add_audit_event(
        "Website Executive Hangar Override Cleared",
        {"Source": "Website", "User": _website_audit_user(current_user_from_request(request, state().settings))},
        "timers",
    )
    return {"status": "cleared"}


@app.get("/api/cz/timers")
async def cz_timers() -> dict[str, Any]:
    return {
        "definitions": CZ_TIMER_DEFINITIONS,
        "timers": await get_cz_dashboard_timers(state().cache),
    }


@app.post("/api/cz/timers", dependencies=[Depends(require_change_admin)])
async def start_cz_timer(payload: CZTimerRequest, request: Request) -> dict[str, Any]:
    if payload.timer not in CZ_TIMER_DEFINITIONS:
        raise HTTPException(status_code=422, detail="Unknown timer.")
    timers = await get_cz_dashboard_timers(state().cache)
    label, duration = CZ_TIMER_DEFINITIONS[payload.timer]
    timers[payload.timer] = {
        "label": label,
        "ends_at": calculate_countdown_end_unix(duration, payload.started_minutes_ago),
        "duration_seconds": duration,
    }
    await state().cache.set(CZ_TIMERS_CACHE_KEY, timers, 315360000)
    await state().cache.add_audit_event(
        "Website CZ Timer Started",
        {"Timer": label, "User": _website_audit_user(current_user_from_request(request, state().settings))},
        "timers",
    )
    return {"status": "saved", "timers": timers}


@app.delete("/api/cz/timers/{timer}", dependencies=[Depends(require_change_admin)])
async def reset_cz_timer(timer: str, request: Request) -> dict[str, Any]:
    timers = await get_cz_dashboard_timers(state().cache)
    if timer == "all":
        timers = {}
    else:
        timers.pop(timer, None)
    await state().cache.set(CZ_TIMERS_CACHE_KEY, timers, 315360000)
    await state().cache.add_audit_event(
        "Website CZ Timer Reset",
        {"Timer": timer, "User": _website_audit_user(current_user_from_request(request, state().settings))},
        "timers",
    )
    return {"status": "saved", "timers": timers}


@app.get("/api/audit/recent")
async def audit_recent(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
    action_type: str | None = Query(default=None),
    sort: str = Query(default="newest", pattern="^(newest|oldest|action)$"),
    _: None = Depends(require_bot_admin),
) -> list[dict[str, Any]]:
    del request
    if action_type and action_type not in AUDIT_ACTION_TYPES:
        raise HTTPException(status_code=422, detail="Unknown audit action type.")
    return await state().cache.recent_audit_events(limit, action_type, sort)


@app.get("/api/audit/visitors")
async def audit_visitors(_: None = Depends(require_bot_admin)) -> dict[str, Any]:
    return await state().cache.website_visitor_analytics()


@app.get("/api/audit/rsi-import-health")
async def audit_rsi_import_health(_: None = Depends(require_bot_admin)) -> dict[str, Any]:
    health = await state().cache.get(RSI_IMPORT_HEALTH_KEY)
    if health:
        return health
    return {
        "status": "unavailable",
        "message": "No connector 0.4.9 diagnostic scan has been recorded yet.",
    }


@app.get("/api/game-data/status")
async def game_data_status() -> dict[str, Any]:
    from src.sources.game_data_status import game_data_catalog_status

    directory = Path(__file__).resolve().parents[1] / "data"
    try:
        status = game_data_catalog_status(directory)
    except (OSError, ValueError, TypeError) as error:
        raise HTTPException(status_code=503, detail="The deployed game database is unavailable.") from error
    return {
        **status,
        "message": (
            "All locally mined game catalogs on the hosted website match."
            if status["state"] == "ready" else "Game catalogs have different or missing versions."
        ),
        "updated_at": int((directory / "blueprints_snapshot.json").stat().st_mtime),
    }


app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(
        WEB_DIR / "index.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/terms")
async def terms_of_service() -> FileResponse:
    return FileResponse(
        WEB_DIR / "terms.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/privacy")
async def privacy_policy() -> FileResponse:
    return FileResponse(
        WEB_DIR / "privacy.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/rsi-hangar-importer/privacy")
async def rsi_hangar_importer_privacy() -> FileResponse:
    return FileResponse(
        WEB_DIR / "rsi-hangar-importer-privacy.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )
