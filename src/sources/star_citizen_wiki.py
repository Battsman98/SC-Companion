import asyncio
from dataclasses import replace
import re
import time
from urllib.parse import quote

import aiohttp
from bs4 import BeautifulSoup

from src.cache import SQLiteCache
from src.config import Settings
from src.sources.base import ItemLocatorResult, LootItemResult, LookupResult, ShipPledge, ShipPurchase, ShipResult, TradeItemResult


class StarCitizenWikiSource:
    name = "Star Citizen Wiki"
    base_url = "https://api.star-citizen.wiki"
    item_catalog_page_delay_seconds = 3.1
    item_catalog_schema_version = 5

    def __init__(self, settings: Settings, cache: SQLiteCache, session: aiohttp.ClientSession) -> None:
        self._settings = settings
        self._cache = cache
        self._session = session
        self._ship_names: list[str] | None = None
        self._ship_names_loaded_at = 0.0
        self._ship_catalog_lock = asyncio.Lock()
        self._ship_summaries: list[ShipResult] | None = None
        self._local_items: list[ItemLocatorResult] | None = None
        self._local_item_exact: dict[str, list[int]] = {}
        self._local_item_trigrams: dict[str, set[int]] = {}
        self._local_item_categories: dict[str, set[int]] = {}
        self._catalog_sync_lock = asyncio.Lock()

    async def lookup_inventory_items(
        self, query: str, limit: int = 10, category: str | None = None
    ) -> list[ItemLocatorResult]:
        normalized_query = " ".join(str(query or "").strip().split())
        if not normalized_query:
            return []
        await self._load_local_item_catalog()
        if self._local_items:
            return self._search_local_item_catalog(normalized_query, limit, category)

        cache_key = f"star-citizen-wiki:inventory-items:v1:{normalized_query.lower()}"
        cached = await self._cache.get(cache_key)
        if isinstance(cached, list):
            return [self._item_from_cache(row) for row in cached if isinstance(row, dict)]

        payload = await self._fetch_json(f"{self.base_url}/api/v2/items?filter[name]={quote(normalized_query)}")
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return []

        results = [
            self._parse_item_result(row)
            for row in rows
            if isinstance(row, dict) and row.get("name")
        ]
        results = [result for result in results if result is not None]
        results.sort(key=lambda item: self._inventory_item_match_rank(normalized_query, item.name))
        results = results[:limit]
        await self._cache.set(cache_key, [self._item_to_cache(item) for item in results], 86400)
        return results

    async def item_catalog_status(self) -> dict:
        metadata = await self._cache.item_catalog_metadata()
        metadata.setdefault("item_count", len(self._local_items or []))
        metadata.setdefault("status", "empty" if not metadata["item_count"] else "ready")
        return metadata

    async def item_catalog_ready(self) -> bool:
        await self._load_local_item_catalog()
        return bool(self._local_items)

    async def validate_item_catalog(self, force_deep: bool = False) -> dict:
        async with self._catalog_sync_lock:
            now = int(time.time())
            metadata = await self._cache.item_catalog_metadata()
            existing_count = int(metadata.get("item_count") or 0)
            last_deep = int(metadata.get("last_deep_validation_at") or 0)
            try:
                summary = await self._fetch_item_catalog_summary()
                stored_schema_version = metadata.get("schema_version")
                schema_outdated = (
                    int(stored_schema_version) != self.item_catalog_schema_version
                    if stored_schema_version is not None
                    else existing_count >= 1000
                )
                deep_due = (
                    force_deep
                    or existing_count == 0
                    or last_deep <= now - (7 * 86400)
                    or schema_outdated
                )
                changed = (
                    int(summary["item_count"]) != existing_count
                    or str(summary.get("game_version") or "") != str(metadata.get("game_version") or "")
                )
                if deep_due or changed:
                    return await self._replace_with_downloaded_item_catalog(summary, now)
                await self._cache.set_item_catalog_metadata(
                    {
                        "status": "ready",
                        "last_daily_validation_at": now,
                        "last_validation_error": None,
                        "source_item_count": summary["item_count"],
                    }
                )
            except Exception as exc:
                await self._cache.set_item_catalog_metadata(
                    {
                        "status": "stale" if existing_count else "unavailable",
                        "last_validation_attempt_at": now,
                        "last_validation_error": f"{type(exc).__name__}: {exc}"[:500],
                    }
                )
            return await self.item_catalog_status()

    async def _fetch_item_catalog_summary(self) -> dict:
        payload = await self._fetch_json(f"{self.base_url}/api/items?page[size]=1&page[number]=1")
        rows = payload.get("data") if isinstance(payload, dict) else None
        meta = payload.get("meta") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows or not isinstance(meta, dict):
            raise RuntimeError("Item catalog source did not return a valid summary.")
        return {
            "item_count": int(meta.get("total") or 0),
            "last_page": int(meta.get("last_page") or 0),
            "game_version": self._string_or_none(rows[0].get("version")),
        }

    async def _replace_with_downloaded_item_catalog(self, summary: dict, now: int) -> dict:
        page_size = 200
        total = int(summary["item_count"])
        last_page = max(1, (total + page_size - 1) // page_size)
        rows_by_uuid: dict[str, dict] = {}
        versions: set[str] = set()
        for page in range(1, last_page + 1):
            payload = await self._fetch_item_catalog_page(page, page_size)
            source_rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(source_rows, list):
                raise RuntimeError(f"Item catalog page {page} was unavailable.")
            for source_row in source_rows:
                if not isinstance(source_row, dict):
                    continue
                item_uuid = self._string_or_none(source_row.get("uuid"))
                parsed = self._parse_item_result(source_row)
                if not item_uuid or parsed is None:
                    continue
                version = self._string_or_none(source_row.get("version"))
                if version:
                    versions.add(version)
                rows_by_uuid[item_uuid] = {
                    "item_uuid": item_uuid,
                    "stable_id": parsed.id,
                    "item_name": parsed.name,
                    "normalized_name": self._normalize_name(parsed.name),
                    "category": parsed.category,
                    "item_type": parsed.section,
                    "company_name": parsed.company_name,
                    "item_size": parsed.size,
                    "source_url": parsed.source_url,
                    "source_name": parsed.source_name,
                    "game_version": version,
                    "source_updated_at": self._string_or_none(source_row.get("updated_at")),
                    "class_name": self._string_or_none(source_row.get("class_name")),
                    "is_lootable": bool(source_row.get("is_lootable")),
                }
            if page < last_page:
                await asyncio.sleep(self.item_catalog_page_delay_seconds)
        rows = list(rows_by_uuid.values())
        existing = await self._cache.item_catalog_metadata()
        existing_count = int(existing.get("item_count") or 0)
        minimum_count = max(1000, int(total * 0.98), int(existing_count * 0.9))
        if len(rows) < minimum_count:
            raise RuntimeError(
                f"Item catalog validation rejected {len(rows)} rows; expected at least {minimum_count}."
            )
        game_version = str(summary.get("game_version") or (sorted(versions)[-1] if versions else ""))
        metadata = {
            "status": "ready",
            "item_count": len(rows),
            "source_item_count": total,
            "game_version": game_version,
            "last_daily_validation_at": now,
            "last_deep_validation_at": now,
            "last_successful_sync_at": now,
            "last_validation_error": None,
            "source_name": self.name,
            "source_url": f"{self.base_url}/api/items",
            "schema_version": self.item_catalog_schema_version,
        }
        await self._cache.replace_item_catalog(rows, metadata)
        self._local_items = None
        await self._load_local_item_catalog()
        return metadata

    async def _fetch_item_catalog_page(self, page: int, page_size: int) -> dict:
        url = f"{self.base_url}/api/items?page[size]={page_size}&page[number]={page}"
        last_error = "unknown source failure"
        for attempt in range(4):
            try:
                if getattr(self, "_session", None) is None:
                    payload = await self._fetch_json(url)
                else:
                    async with self._session.get(
                        url,
                        headers={"Accept": "application/json"},
                        timeout=aiohttp.ClientTimeout(total=60),
                    ) as response:
                        response.raise_for_status()
                        payload = await response.json()
                if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                    return payload
                last_error = "source returned malformed JSON"
            except aiohttp.ClientResponseError as exc:
                last_error = f"HTTP {exc.status}"
                if exc.status == 429 and attempt < 3:
                    await asyncio.sleep(30)
                    continue
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            if attempt < 3:
                await asyncio.sleep(2 ** attempt)
        raise RuntimeError(f"Item catalog page {page} failed after four attempts ({last_error}).")

    async def _load_local_item_catalog(self) -> None:
        if self._local_items is not None:
            return
        rows = await self._cache.item_catalog_rows()
        items: list[ItemLocatorResult] = []
        exact: dict[str, list[int]] = {}
        trigrams: dict[str, set[int]] = {}
        categories: dict[str, set[int]] = {}
        for row in rows:
            item = ItemLocatorResult(
                id=int(row["stable_id"]),
                name=str(row["item_name"]),
                section=row.get("item_type"),
                category=row.get("category"),
                company_name=row.get("company_name"),
                size=row.get("item_size"),
                wiki_url=str(row["source_url"]),
                source_url=str(row["source_url"]),
                source_name=str(row.get("source_name") or self.name),
                purchases=[],
                catalog_aliases=self._inventory_item_catalog_aliases(row.get("class_name")),
            )
            index = len(items)
            items.append(item)
            normalized = str(row["normalized_name"])
            exact.setdefault(normalized, []).append(index)
            aliases = tuple(self._normalize_name(alias) for alias in item.catalog_aliases if alias)
            for alias in aliases:
                exact.setdefault(alias, []).append(index)
            category = self._normalize_name(row.get("category"))
            if category:
                categories.setdefault(category, set()).add(index)
            for trigram in self._item_name_trigrams(normalized):
                trigrams.setdefault(trigram, set()).add(index)
            for alias in aliases:
                for trigram in self._item_name_trigrams(alias):
                    trigrams.setdefault(trigram, set()).add(index)
        self._local_items = items
        self._local_item_exact = exact
        self._local_item_trigrams = trigrams
        self._local_item_categories = categories

    def _search_local_item_catalog(
        self, query: str, limit: int, category: str | None = None
    ) -> list[ItemLocatorResult]:
        normalized = self._normalize_name(query)
        if not normalized or not self._local_items:
            return []
        allowed_indices = self._local_item_categories.get(self._normalize_name(category)) if category else None
        exact_indices = self._local_item_exact.get(normalized, [])
        if allowed_indices is not None:
            exact_indices = [index for index in exact_indices if index in allowed_indices]
        if exact_indices:
            return [self._local_items[index] for index in exact_indices[:limit]]
        query_trigrams = self._item_name_trigrams(normalized)
        candidate_indices: set[int] = set()
        for trigram in query_trigrams:
            candidate_indices.update(self._local_item_trigrams.get(trigram, set()))
        if allowed_indices is not None:
            candidate_indices.intersection_update(allowed_indices)
        ranked = sorted(
            candidate_indices,
            key=lambda index: min(
                self._local_item_rank(normalized, query_trigrams, candidate)
                for candidate in (
                    self._local_items[index].name,
                    *self._local_items[index].catalog_aliases,
                )
            ),
        )
        return [self._local_items[index] for index in ranked[:limit]]

    async def lookup_loot_item(self, query: str) -> LootItemResult | None:
        normalized = " ".join(str(query or "").strip().split())
        if not normalized:
            return None
        payload = await self._fetch_json(
            f"{self.base_url}/api/items?filter[name]={quote(normalized)}&page[size]=25"
        )
        rows = payload.get("data") if isinstance(payload, dict) else None
        candidates = [row for row in (rows or []) if isinstance(row, dict) and row.get("is_lootable")]
        if not candidates:
            return None
        candidates.sort(key=lambda row: self._inventory_item_match_rank(normalized, str(row.get("name") or "")))
        row = candidates[0]
        manufacturer = row.get("manufacturer") if isinstance(row.get("manufacturer"), dict) else {}
        descriptions = row.get("description") if isinstance(row.get("description"), dict) else {}
        images = row.get("images") if isinstance(row.get("images"), list) else []
        image = images[0] if images and isinstance(images[0], dict) else {}
        slug = str(row.get("slug") or "").strip()
        name = str(row.get("name") or normalized)
        return LootItemResult(
            uuid=str(row.get("uuid") or ""),
            name=name,
            classification=self._string_or_none(row.get("classification_label") or row.get("classification")),
            category=self._string_or_none(row.get("sub_type_label") or row.get("type_label")),
            manufacturer=self._string_or_none(manufacturer.get("name")),
            size=self._string_or_none(row.get("size")),
            rarity=self._string_or_none(row.get("rarity")),
            game_version=self._string_or_none(row.get("version")),
            description=self._string_or_none(descriptions.get("en_EN") or descriptions.get("en_US")),
            image_url=self._string_or_none(image.get("thumbnail_url") or image.get("original_url")),
            wiki_url=str(row.get("web_url") or f"https://starcitizen.tools/{quote(name.replace(' ', '_'))}"),
            uex_url=f"https://uexcorp.space/items/info/name/{slug}/" if slug else "https://uexcorp.space/items",
        )

    async def lookup_trade_item(self, query: str) -> TradeItemResult | None:
        """Resolve any catalog item to the metadata used by Discord trade listings."""
        normalized = " ".join(str(query or "").strip().split())
        if not normalized:
            return None
        payload = await self._fetch_json(
            f"{self.base_url}/api/items?filter[name]={quote(normalized)}&page[size]=25"
        )
        rows = payload.get("data") if isinstance(payload, dict) else None
        candidates = [row for row in (rows or []) if isinstance(row, dict) and row.get("name")]
        if not candidates:
            return None
        candidates.sort(key=lambda row: self._inventory_item_match_rank(normalized, str(row.get("name") or "")))
        row = candidates[0]
        manufacturer = row.get("manufacturer") if isinstance(row.get("manufacturer"), dict) else {}
        descriptions = row.get("description") if isinstance(row.get("description"), dict) else {}
        images = row.get("images") if isinstance(row.get("images"), list) else []
        image = images[0] if images and isinstance(images[0], dict) else {}
        name = str(row.get("name") or normalized)
        slug = str(row.get("slug") or "").strip()
        return TradeItemResult(
            uuid=str(row.get("uuid") or ""),
            name=name,
            category=self._string_or_none(row.get("sub_type_label") or row.get("type_label")),
            manufacturer=self._string_or_none(manufacturer.get("name")),
            size=self._string_or_none(row.get("size")),
            description=self._string_or_none(descriptions.get("en_EN") or descriptions.get("en_US")),
            image_url=self._string_or_none(image.get("original_url") or image.get("thumbnail_url")),
            wiki_url=str(row.get("web_url") or f"https://starcitizen.tools/{quote(name.replace(' ', '_'))}"),
            uex_url=f"https://uexcorp.space/items/info/name/{slug}/" if slug else "https://uexcorp.space/items",
        )

    async def autocomplete_loot_items(self, query: str, limit: int = 25) -> list[str]:
        rows = await self._cache.item_catalog_rows()
        normalized = self._loot_autocomplete_text(query)
        query_tokens = set(normalized.split())
        matches: list[tuple[tuple, str]] = []
        for row in rows:
            if not row.get("is_lootable"):
                continue
            name = str(row["item_name"])
            normalized_name = self._loot_autocomplete_text(name)
            name_tokens = set(normalized_name.split())
            if normalized and normalized not in normalized_name and not query_tokens.issubset(name_tokens):
                continue
            rank = (
                0 if normalized_name.startswith(normalized) else 1,
                0 if normalized and normalized in normalized_name else 1,
                len(name_tokens - query_tokens),
                normalized_name,
            )
            matches.append((rank, name))
        matches.sort(key=lambda item: item[0])
        return [name for _, name in matches[:limit]]

    def _loot_autocomplete_text(self, value: object) -> str:
        normalized = self._normalize_name(value)
        normalized = " ".join(re.sub(r"[^a-z0-9]+", " ", normalized).split())
        return re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", normalized)

    def _local_item_rank(self, query: str, query_trigrams: set[str], name: str) -> tuple:
        normalized_name = self._normalize_name(name)
        name_trigrams = self._item_name_trigrams(normalized_name)
        overlap = len(query_trigrams & name_trigrams)
        union = max(1, len(query_trigrams | name_trigrams))
        similarity = overlap / union
        return (
            0 if normalized_name.startswith(query) else 1,
            0 if query in normalized_name else 1,
            -similarity,
            abs(len(normalized_name) - len(query)),
            normalized_name,
        )

    @staticmethod
    def _item_name_trigrams(value: str) -> set[str]:
        compact = f"  {value}  "
        return {compact[index:index + 3] for index in range(max(1, len(compact) - 2))}

    @staticmethod
    def _inventory_item_catalog_aliases(class_name: object) -> tuple[str, ...]:
        value = str(class_name or "").strip()
        if not value:
            return ()
        return (value, f"item_name{value}")

    async def lookup(self, query: str) -> LookupResult | None:
        normalized_query = " ".join(query.strip().split())
        if not normalized_query:
            return None

        cache_key = f"star-citizen-wiki:{normalized_query.lower()}"
        cached = await self._cache.get(cache_key)
        if cached:
            return LookupResult(**cached)

        search_url = f"{self.base_url}/search/{quote(normalized_query)}"
        html = await self._fetch_text(search_url)
        if not html:
            return None

        result = self._parse_result(html, normalized_query, search_url)
        if result is not None:
            await self._cache.set(cache_key, result.__dict__, self._settings.cache_ttl_seconds)
        return result

    async def lookup_ship(self, query: str) -> ShipResult | None:
        normalized_query = " ".join(query.strip().split())
        if not normalized_query:
            return None

        cache_key = f"star-citizen-wiki:ship:v7:{normalized_query.lower()}"
        cached = await self._cache.get(cache_key)
        if cached:
            return self._ship_from_cache(cached)

        catalog = await self._get_ship_catalog()
        data = self._match_ship(normalized_query, catalog)
        if data is None:
            # Independently resolve UEX's stable identifier when Wiki is unavailable
            # or its catalog lacks a new ship.
            vehicle = await self._lookup_uex_vehicle(normalized_query, allow_partial=True)
            if vehicle:
                for identifier in (vehicle.get("uuid"), vehicle.get("slug")):
                    if not identifier:
                        continue
                    payload = await self._fetch_json(f"{self.base_url}/api/vehicles/{quote(identifier)}")
                    detail = payload.get("data") if isinstance(payload, dict) else None
                    if isinstance(detail, dict) and self._ship_aliases(vehicle.get("name_full") or vehicle.get("name")) & (self._primary_ship_aliases(detail) | self._ship_aliases(detail.get("shipmatrix_name"))):
                        data = detail
                        break
            if data is None:
                result = await self._lookup_rsi_ship(vehicle.get("name") if vehicle else normalized_query)
                if vehicle and result and not (self._ship_aliases(result.name) & self._primary_ship_aliases(vehicle)):
                    result = None
                if result is None and vehicle:
                    result = self._parse_uex_ship(vehicle)
                if result is not None:
                    if not vehicle or not (self._ship_aliases(result.name) & self._primary_ship_aliases(vehicle)):
                        vehicle = await self._lookup_uex_vehicle(result.name)
                    result = await self._enrich_uex_ship(result, vehicle)
                    # A source outage must not poison the full-detail cache for a day.
                    await self._cache.set(cache_key, self._ship_to_cache(result), 120)
                return result

        pledge_data = await self._fetch_pledge_price(data)
        rsi_pledge_status = await self._fetch_rsi_pledge_status(data)
        if rsi_pledge_status is not None:
            pledge_data = {**(pledge_data or {}), **rsi_pledge_status}
        result = self._parse_ship_result(data, pledge_data)
        vehicle = await self._lookup_uex_vehicle(result.name, data.get("uuid"),
                                                 alternate_name=data.get("shipmatrix_name"))
        result = await self._enrich_uex_ship(result, vehicle)
        if not result.image_url:
            rsi_result = await self._lookup_rsi_ship(result.name)
            if rsi_result and rsi_result.image_url:
                result = replace(result, image_url=rsi_result.image_url)
        ttl = self._settings.cache_ttl_seconds if result.purchase_data_available else 120
        await self._cache.set(cache_key, self._ship_to_cache(result), ttl)
        return result

    async def autocomplete_ships(self, query: str, limit: int = 25) -> list[str]:
        ship_names = await self._get_ship_names()
        normalized_query = self._normalize_name(query)

        if not normalized_query:
            return ship_names[:limit]

        whole_name_starts = []
        word_starts = []
        contains = []

        for name in ship_names:
            normalized_name = self._normalize_name(name)
            words = normalized_name.split()
            if normalized_name.startswith(normalized_query):
                whole_name_starts.append(name)
            elif any(word.startswith(normalized_query) for word in words):
                word_starts.append(name)
            elif normalized_query in normalized_name or any(
                normalized_query in alias for alias in self._ship_aliases(name)
            ):
                contains.append(name)

        return (whole_name_starts + word_starts + contains)[:limit]

    async def search_ships(
        self,
        query: str | None = None,
        manufacturer: str | None = None,
        vehicle_type: str | None = None,
        size: str | None = None,
        role: str | None = None,
        status: str | None = None,
        min_cargo: int | float | None = None,
        max_cargo: int | float | None = None,
        limit: int = 24,
        page: int = 1,
    ) -> list[ShipResult]:
        ships = await self._get_ship_summaries()
        filters = {
            "query": self._normalize_name(query),
            "manufacturer": self._normalize_name(manufacturer),
            "vehicle_type": self._normalize_name(vehicle_type),
            "size": self._normalize_name(size),
            "role": self._normalize_name(role),
            "status": self._normalize_name(status),
        }

        matches = []
        for ship in ships:
            if not self._ship_matches(ship, filters, min_cargo, max_cargo):
                continue
            matches.append(ship)

        if not matches and filters["query"] and not any(
            filters[key] for key in ("manufacturer", "vehicle_type", "size", "role", "status")
        ) and min_cargo is None and max_cargo is None:
            matches = await self._search_rsi_ships(str(query or ""))

        start = max(0, (page - 1) * limit)
        return await self._enrich_ship_results(
            matches[start : start + limit],
            include_pledge=bool(filters["query"]),
        )

    async def _enrich_ship_results(
        self,
        ships: list[ShipResult],
        include_pledge: bool = False,
    ) -> list[ShipResult]:
        if not hasattr(self, "_cache"):
            return ships
        enriched = []
        for ship in ships:
            pledge_needs_detail = include_pledge and (
                ship.pledge is None
                or ship.pledge.is_on_sale is None
                or not ship.pledge.pledge_url
            )
            if ship.image_url and not pledge_needs_detail:
                enriched.append(ship)
                continue
            detail = await self.lookup_ship(ship.name)
            enriched.append(detail or ship)
        return enriched

    async def ship_facets(self) -> dict[str, list[str]]:
        ships = await self._get_ship_summaries()
        return {
            "manufacturers": self._facet_values(ship.manufacturer for ship in ships),
            "types": self._facet_values(ship.vehicle_type for ship in ships),
            "sizes": self._facet_values(ship.size for ship in ships),
            "roles": self._facet_values(
                " / ".join(value for value in [ship.career, ship.role] if value)
                for ship in ships
            ),
            "statuses": self._facet_values(ship.status for ship in ships),
        }

    def _facet_values(self, values) -> list[str]:
        unique = {str(value).strip() for value in values if value}
        return sorted(unique, key=lambda value: value.lower())

    def _ship_matches(
        self,
        ship: ShipResult,
        filters: dict[str, str],
        min_cargo: int | float | None,
        max_cargo: int | float | None,
    ) -> bool:
        query = filters["query"]
        if query:
            haystack = self._normalize_name(
                " ".join(
                    value
                    for value in [
                        ship.name,
                        ship.manufacturer,
                        ship.career,
                        ship.role,
                        ship.vehicle_type,
                        ship.size,
                        ship.status,
                    ]
                    if value
                )
            )
            if query not in haystack and not (self._ship_aliases(query) & self._ship_aliases(ship.name)):
                return False

        field_values = {
            "manufacturer": ship.manufacturer,
            "vehicle_type": ship.vehicle_type,
            "size": ship.size,
            "status": ship.status,
        }
        for key, value in field_values.items():
            if filters[key] and filters[key] not in self._normalize_name(value):
                return False

        if filters["role"]:
            role_text = self._normalize_name(" ".join(value for value in [ship.career, ship.role] if value))
            if filters["role"] not in role_text:
                return False

        cargo = ship.cargo_capacity
        if min_cargo is not None and (cargo is None or float(cargo) < float(min_cargo)):
            return False
        if max_cargo is not None and (cargo is None or float(cargo) > float(max_cargo)):
            return False

        return True

    async def _lookup_rsi_ship(self, query: str) -> ShipResult | None:
        results = await self._search_rsi_ships(query)
        rows = [{"name": ship.name, "ship": ship} for ship in results]
        aliases = self._ship_aliases(query)
        # Pledge search can return special editions before the requested ship.
        exact = [row for row in rows if aliases & self._primary_ship_aliases(row)]
        matched = self._match_ship(query, exact)
        return matched["ship"] if matched else None

    async def _search_rsi_ships(self, query: str, limit: int = 24) -> list[ShipResult]:
        seen: set[str] = set()
        results: list[ShipResult] = []
        for candidate in self._rsi_ship_search_candidates(query):
            if not candidate:
                continue
            payload = await self._post_rsi_graphql(
                self._rsi_ship_search_query(),
                {"query": {"ships": {"name": candidate}}},
            )
            resources = (
                payload.get("data", {})
                .get("store", {})
                .get("search", {})
                .get("resources")
                if isinstance(payload, dict)
                else None
            )
            if not isinstance(resources, list):
                continue
            for resource in resources:
                if not isinstance(resource, dict):
                    continue
                ship = self._parse_rsi_ship_result(resource)
                if ship is None or self._normalize_name(ship.name) in seen:
                    continue
                seen.add(self._normalize_name(ship.name))
                results.append(ship)
                if len(results) >= limit:
                    return results
            if results:
                return results
        return results

    def _rsi_ship_search_candidates(self, query: str) -> list[str]:
        normalized = " ".join(str(query or "").strip().split())
        candidates = [normalized]
        manufacturer_prefixes = [
            "aegis",
            "anvil",
            "argo",
            "banu",
            "cnou",
            "consolidated outland",
            "crusader",
            "drake",
            "esperia",
            "gatac",
            "greycat",
            "kruger",
            "misc",
            "mirai",
            "origin",
            "rsi",
            "roberts space industries",
            "tumbril",
        ]
        normalized_lower = normalized.lower()
        for prefix in manufacturer_prefixes:
            if normalized_lower.startswith(f"{prefix} "):
                candidates.append(normalized[len(prefix):].strip())
        return [candidate for index, candidate in enumerate(candidates) if candidate and candidate not in candidates[:index]]

    def _rsi_ship_search_query(self) -> str:
        return """
        query ShipSearch($query: SearchQuery) {
          store(name: "pledge", browse: true) {
            search(query: $query) {
              resources {
                ... on RSIShip {
                  title
                  name
                  url
                  msrp
                  focus
                  productionStatus
                  type
                  media {
                    thumbnail {
                      wallpaperMedium
                      storeSmall
                      slideshow
                    }
                  }
                  manufacturer {
                    name
                  }
                  upgrades {
                    stock {
                      available
                      backOrder
                    }
                  }
                }
              }
            }
          }
        }
        """

    def _parse_rsi_ship_result(self, resource: dict) -> ShipResult | None:
        name = resource.get("title") or resource.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        manufacturer = resource.get("manufacturer")
        media = resource.get("media") if isinstance(resource.get("media"), dict) else {}
        thumbnail = media.get("thumbnail") if isinstance(media.get("thumbnail"), dict) else {}
        upgrades = resource.get("upgrades")
        stocks = [
            upgrade.get("stock")
            for upgrade in upgrades
            if isinstance(upgrade, dict) and isinstance(upgrade.get("stock"), dict)
        ] if isinstance(upgrades, list) else []
        is_on_sale = any(bool(stock.get("available")) or bool(stock.get("backOrder")) for stock in stocks)
        msrp = resource.get("msrp")
        relative_url = resource.get("url")
        source_url = (
            f"https://robertsspaceindustries.com{relative_url}"
            if isinstance(relative_url, str) and relative_url.startswith("/")
            else str(relative_url or "https://robertsspaceindustries.com/en/pledge")
        )
        return ShipResult(
            name=name.strip(),
            manufacturer=manufacturer.get("name") if isinstance(manufacturer, dict) else None,
            career=None,
            role=self._string_or_none(resource.get("focus")),
            vehicle_type=self._string_or_none(resource.get("type")),
            size=None,
            status=self._string_or_none(resource.get("productionStatus")),
            cargo_capacity=None,
            crew=None,
            length=None,
            beam=None,
            height=None,
            description=None,
            pledge=ShipPledge(
                price=float(msrp) / 100 if msrp is not None else None,
                currency="USD",
                is_on_sale=is_on_sale,
                pledge_url=source_url,
            ),
            purchases=[],
            purchase_data_available=False,
            source_url=source_url,
            source_name="Roberts Space Industries",
            image_url=next(
                (
                    thumbnail.get(key)
                    for key in ("wallpaperMedium", "slideshow", "storeSmall")
                    if isinstance(thumbnail.get(key), str) and thumbnail.get(key)
                ),
                None,
            ),
        )

    @staticmethod
    def _ship_name_key(value: object) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).split())

    def _ship_aliases(self, value: object) -> set[str]:
        key = self._ship_name_key(value)
        aliases = {key}
        for variant in self._rsi_ship_search_candidates(key):
            aliases.add(self._ship_name_key(variant))
        # The Mk IV name was added to the existing Constellation variants.
        # Do not strip mark numbers from other families or from the Mk V.
        aliases.update(x.replace("constellation mk iv ", "constellation ") for x in list(aliases))
        # Verified catalog naming differences (not fuzzy variant matches).
        for alias in list(aliases):
            if alias in {"nova tank", "tumbril nova tank"}:
                aliases.add("nova")
            if alias.startswith("grey s market "):
                aliases.add(alias.replace("grey s market ", "grey s ", 1))
                aliases.add(alias.removeprefix("grey s market "))
        return aliases - {""}

    def _primary_ship_aliases(self, row: dict) -> set[str]:
        return set().union(*(self._ship_aliases(row.get(key)) for key in
            ("game_name", "name", "name_full")))

    def _row_ship_aliases(self, row: dict) -> set[str]:
        return self._primary_ship_aliases(row) | set().union(*(self._ship_aliases(row.get(key)) for key in
            ("shipmatrix_name", "slug", "class_name", "uuid")))

    def _match_ship(self, query: str, rows: list[dict]) -> dict | None:
        key = self._ship_name_key(query)
        if not key:
            return None
        # Explicit game identifiers must take precedence over aliases.
        exact_id = [row for row in rows if any(
            key == self._ship_name_key(row.get(field)) for field in ("uuid", "slug", "class_name")
        )]
        if len(exact_id) == 1:
            return exact_id[0]
        aliases = self._ship_aliases(query)
        primary = [row for row in rows if aliases & self._primary_ship_aliases(row)]
        exact = primary or [row for row in rows if aliases & self._row_ship_aliases(row)]
        suffix = [row for row in rows if any(
            name.endswith(" " + alias) for alias in aliases for name in self._primary_ship_aliases(row)
        )]
        matches = exact or suffix or [row for row in rows if any(
            f" {alias} " in f" {name} " for alias in aliases for name in self._primary_ship_aliases(row)
        )]
        # A base ship and a gold-standard record can share the same displayed name.
        # Otherwise never choose arbitrarily between different variants.
        groups = {self._ship_name_key(row.get("game_name") or row.get("name_full") or row.get("name"))
                  for row in matches}
        if len(groups) != 1:
            return None
        return min(matches, key=lambda row: (
            not bool((row.get("uex_prices") or {}).get("purchase")),
            len(str(row.get("slug") or "")),
            str(row.get("slug") or ""),
        ))

    async def _get_ship_catalog(self) -> list[dict]:
        # Coalesce same-process requests; share only a complete compact catalog
        # across the website and Discord workers through Postgres.
        if not hasattr(self, "_ship_catalog_lock"):
            self._ship_catalog_lock = asyncio.Lock()
        async with self._ship_catalog_lock:
            key = "star-citizen-wiki:ship-catalog:v1"
            now = time.monotonic()
            current = getattr(self, "_ship_catalog", None)
            if current and now - self._ship_catalog_loaded_at < 86400:
                return current
            if now < getattr(self, "_ship_catalog_retry_at", 0):
                return []
            cached = await self._cache.get(key)
            if isinstance(cached, list) and cached:
                self._ship_catalog, self._ship_catalog_loaded_at = cached, now
                return cached
            # Avoid repeated upstream page requests if a catalog refresh fails.
            self._ship_catalog_retry_at = now + 60
            rows = []
            page = 1
            fields = ("uuid", "slug", "class_name", "game_name", "name", "shipmatrix_name",
                      "manufacturer", "career", "role", "type", "size", "production_status",
                      "cargo_capacity", "crew", "dimension", "description", "game_description",
                      "msrp", "pledge_url", "web_url", "images", "uex_prices")
            while True:
                payload = await self._fetch_json(
                    f"{self.base_url}/api/vehicles?page[size]=50&page[number]={page}"
                )
                entries = payload.get("data") if isinstance(payload, dict) else None
                meta = payload.get("meta") if isinstance(payload, dict) else None
                if not isinstance(entries, list) or not entries or not isinstance(meta, dict):
                    return []
                rows.extend({field: row.get(field) for field in fields}
                            for row in entries if isinstance(row, dict))
                if page >= int(meta.get("last_page") or 1):
                    break
                page += 1
            if (len(rows) != int(meta.get("total") or len(rows))
                    or any(not row["uuid"] or not (row["name"] or row["game_name"]) for row in rows)
                    or len({row["uuid"] for row in rows}) != len(rows)):
                return []
            await self._cache.set(key, rows, 86400)
            self._ship_catalog, self._ship_catalog_loaded_at = rows, now
            return rows

    async def _get_ship_names(self) -> list[str]:
        if getattr(self, "_ship_names", None) and (
            time.monotonic() - getattr(self, "_ship_names_loaded_at", time.monotonic()) < 86400
        ):
            return self._ship_names
        catalog = await self._get_ship_catalog()
        if not catalog:
            catalog = await self._get_uex_rows("vehicles")
        names = sorted({str(row.get("game_name") or row.get("name_full") or row.get("name"))
                        for row in catalog if row.get("game_name") or row.get("name_full") or row.get("name")},
                       key=str.lower)
        if names and any(row.get("game_name") for row in catalog):
            self._ship_names = names
            self._ship_names_loaded_at = time.monotonic()
        return names

    async def _get_ship_summaries(self) -> list[ShipResult]:
        if getattr(self, "_ship_summaries", None) is not None and (
            time.monotonic() - getattr(self, "_ship_summaries_loaded_at", time.monotonic()) < 86400
        ):
            return self._ship_summaries
        catalog = await self._get_ship_catalog()
        groups: dict[str, list[dict]] = {}
        for row in catalog:
            name = row.get("game_name") or row.get("name")
            if name:
                groups.setdefault(name, []).append(row)
        summaries = []
        for name, rows in groups.items():
            row = self._match_ship(name, rows) or rows[0]
            ship = self._parse_ship_result(row, None)
            vehicle = await self._lookup_uex_vehicle(name, row.get("uuid"),
                                                     alternate_name=row.get("shipmatrix_name"))
            ship = await self._enrich_uex_ship(ship, vehicle)
            summaries.append(ship)
        if not summaries:
            fallback = [await self._enrich_uex_ship(self._parse_uex_ship(row), row)
                        for row in await self._get_uex_rows("vehicles")]
            return sorted(fallback, key=lambda ship: ship.name.lower())
        if summaries:
            self._ship_summaries = sorted(summaries, key=lambda ship: ship.name.lower())
            self._ship_summaries_loaded_at = time.monotonic()
            return self._ship_summaries
        return []

    async def _get_uex_rows(self, endpoint: str) -> list[dict]:
        key = f"uex:{endpoint}:ship-lookup:v1"
        if not hasattr(self, "_uex_ship_rows"):
            self._uex_ship_rows = {}
        now = time.monotonic()
        memory = self._uex_ship_rows.get(endpoint)
        if memory and now < memory[0]:
            return memory[1]
        cached = await self._cache.get(key)
        if isinstance(cached, list) and cached:
            self._uex_ship_rows[endpoint] = (now + 86400, cached)
            return cached
        payload = await self._fetch_json(f"https://api.uexcorp.uk/2.0/{endpoint}")
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows:
            self._uex_ship_rows[endpoint] = (now + 60, [])
            return []
        rows = [row for row in rows if isinstance(row, dict)]
        if rows:
            await self._cache.set(key, rows, 86400)
            self._uex_ship_rows[endpoint] = (now + 86400, rows)
        return rows

    async def _lookup_uex_vehicle(self, name: str, uuid: str | None = None,
                                  allow_partial: bool = False,
                                  alternate_name: str | None = None) -> dict | None:
        rows = await self._get_uex_rows("vehicles")
        aliases = self._ship_aliases(name)
        exact = [row for row in rows if aliases & self._primary_ship_aliases(row)]
        if not exact and alternate_name:
            aliases = self._ship_aliases(alternate_name)
            exact = [row for row in rows if aliases & self._primary_ship_aliases(row)]
        # UEX sometimes reuses a UUID across variants (Guardian QI/MX and
        # Prowler/Utility). Only accept it when the names also agree.
        if uuid:
            matched = [row for row in exact if row.get("uuid") == uuid]
            if len(matched) == 1:
                return matched[0]
        if len(exact) == 1:
            return exact[0]
        return self._match_ship(name, exact or (rows if allow_partial else []))

    def _parse_uex_ship(self, vehicle: dict) -> ShipResult:
        return ShipResult(
            name=vehicle.get("name_full") or vehicle.get("name"),
            manufacturer=None, career=None, role=None, vehicle_type=None, size=None,
            status="in-concept" if vehicle.get("is_concept") else None,
            cargo_capacity=vehicle.get("scu"), crew=vehicle.get("crew"),
            length=vehicle.get("length"), beam=vehicle.get("width"), height=vehicle.get("height"),
            description=None, pledge=None, purchases=[],
            source_url="https://uexcorp.space/vehicles/", source_name="UEX",
            image_url=vehicle.get("url_photo"), purchase_data_available=False,
        )

    async def _enrich_uex_ship(self, result: ShipResult, vehicle: dict | None) -> ShipResult:
        if not vehicle:
            return result
        rows = await self._get_uex_rows("vehicles_purchases_prices")
        purchases = []
        for row in rows:
            if row.get("id_vehicle") != vehicle.get("id") or not isinstance(row.get("price_buy"), (int, float)) or row["price_buy"] <= 0:
                continue
            parts = dict.fromkeys(row.get(key) for key in (
                "city_name", "space_station_name", "outpost_name", "moon_name", "planet_name", "star_system_name"
            ) if row.get(key))
            purchases.append(ShipPurchase(
                price=row["price_buy"], terminal_name=row.get("terminal_name") or "Unknown terminal",
                location=" / ".join(parts) or None,
                uex_link=f"https://uexcorp.space/vehicles/home/list/in_game_sell/?id_terminal={row['id_terminal']}"
                    if row.get("id_terminal") else None,
            ))
        return replace(result,
            cargo_capacity=result.cargo_capacity if result.cargo_capacity is not None else vehicle.get("scu"),
            crew=result.crew if result.crew is not None else vehicle.get("crew"),
            length=result.length if result.length is not None else vehicle.get("length"),
            beam=result.beam if result.beam is not None else vehicle.get("width"),
            height=result.height if result.height is not None else vehicle.get("height"),
            purchases=sorted(purchases, key=lambda item: item.price)[:5] if rows else result.purchases,
            purchase_data_available=bool(rows) or result.purchase_data_available,
        )

    async def _fetch_text(self, url: str) -> str | None:
        try:
            async with self._session.get(url) as response:
                response.raise_for_status()
                return await response.text()
        except aiohttp.ClientError:
            return None

    async def _fetch_json(self, url: str) -> dict | None:
        try:
            async with self._session.get(url, headers={"Accept": "application/json"}) as response:
                response.raise_for_status()
                payload = await response.json()
                return payload if isinstance(payload, dict) else None
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return None

    async def _fetch_pledge_price(self, data: dict) -> dict | None:
        cache_key = "uex:vehicles-prices:v1"
        cached_prices = await self._cache.get(cache_key)
        if isinstance(cached_prices, list):
            prices = cached_prices
        else:
            url = "https://api.uexcorp.uk/2.0/vehicles_prices"
            payload = await self._fetch_json(url)
            prices = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(prices, list):
                return None
            await self._cache.set(cache_key, prices, 86400)

        names = self._primary_ship_aliases(data)
        exact_matches = [price for price in prices if isinstance(price, dict)
                         and names & self._ship_aliases(price.get("vehicle_name"))]
        if not exact_matches:
            matrix_aliases = self._ship_aliases(data.get("shipmatrix_name"))
            exact_matches = [price for price in prices if isinstance(price, dict)
                             and matrix_aliases & self._ship_aliases(price.get("vehicle_name"))]
        if len({price.get("id_vehicle") for price in exact_matches}) > 1:
            return None
        return self._preferred_pledge_price(exact_matches)

    async def _fetch_rsi_pledge_status(self, data: dict) -> dict | None:
        ship_name = self._rsi_store_ship_name(data)
        if not ship_name:
            return None

        cache_key = f"rsi:pledge-status:v2:{self._normalize_name(ship_name)}"
        cached = await self._cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

        query = """
        query ShipPledgeAvailability($query: SearchQuery) {
          store(name: "pledge", browse: true) {
            search(query: $query) {
              resources {
                ... on RSIShip {
                  title
                  url
                  msrp
                  productionStatus
                  upgrades {
                    stock {
                      unlimited
                      show
                      available
                      backOrder
                      qty
                      backOrderQty
                      level
                    }
                  }
                }
              }
            }
          }
        }
        """
        payload = await self._post_rsi_graphql(
            query,
            {"query": {"ships": {"name": ship_name}}},
        )
        resources = (
            payload.get("data", {})
            .get("store", {})
            .get("search", {})
            .get("resources")
            if isinstance(payload, dict)
            else None
        )
        if not isinstance(resources, list) or not resources:
            return None

        preferred = self._preferred_rsi_ship_resource(resources, ship_name)
        if not isinstance(preferred, dict):
            return None

        upgrades = preferred.get("upgrades")
        stocks = [
            upgrade.get("stock")
            for upgrade in upgrades
            if isinstance(upgrade, dict) and isinstance(upgrade.get("stock"), dict)
        ] if isinstance(upgrades, list) else []
        is_on_sale = any(bool(stock.get("available")) or bool(stock.get("backOrder")) for stock in stocks)
        msrp = preferred.get("msrp")
        status = {
            "on_sale": is_on_sale,
            "rsi_checked": True,
            "rsi_stock": stocks,
        }
        relative_url = preferred.get("url")
        if isinstance(relative_url, str) and relative_url.strip():
            status["pledge_url"] = (
                f"https://robertsspaceindustries.com{relative_url}"
                if relative_url.startswith("/")
                else relative_url
            )
        if msrp is not None:
            status["price"] = float(msrp) / 100

        await self._cache.set(cache_key, status, 86400)
        return status

    async def _post_rsi_graphql(self, query: str, variables: dict) -> dict | None:
        if not hasattr(self, "_session"):
            return None
        try:
            async with self._session.post(
                "https://robertsspaceindustries.com/graphql",
                json={"query": query, "variables": variables},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Referer": "https://robertsspaceindustries.com/en/pledge",
                },
            ) as response:
                response.raise_for_status()
                payload = await response.json()
                return payload if isinstance(payload, dict) else None
        except (aiohttp.ClientError, ValueError):
            return None

    def _rsi_store_ship_name(self, data: dict) -> str | None:
        for key in ("name", "shipmatrix_name", "game_name"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        pledge_url = data.get("pledge_url")
        if isinstance(pledge_url, str) and pledge_url.strip():
            return pledge_url.rstrip("/").split("/")[-1].replace("-", " ")
        return None

    def _preferred_rsi_ship_resource(self, resources: list, ship_name: str) -> dict | None:
        rows = [{"name": resource.get("title"), "resource": resource}
                for resource in resources if isinstance(resource, dict) and resource.get("title")]
        aliases = self._ship_aliases(ship_name)
        exact = [row for row in rows if aliases & self._row_ship_aliases(row)]
        match = self._match_ship(ship_name, exact)
        return match["resource"] if match else None

    def _parse_result(self, html: str, query: str, fallback_url: str) -> LookupResult | None:
        soup = BeautifulSoup(html, "html.parser")

        title = self._meta_content(soup, "og:title")
        description = self._meta_content(soup, "description") or self._meta_content(soup, "og:description")
        canonical = self._canonical_url(soup) or fallback_url

        if not title:
            page_title = soup.title.get_text(strip=True) if soup.title else ""
            title = page_title or query

        if "No results found" in soup.get_text(" ", strip=True):
            return None

        summary = description or f"Found Star Citizen information for {query}."
        if len(summary) > 350:
            summary = f"{summary[:347].rstrip()}..."

        return LookupResult(
            title=title,
            summary=summary,
            url=canonical,
            source_name=self.name,
        )

    def _meta_content(self, soup: BeautifulSoup, name: str) -> str | None:
        tag = soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"property": name})
        if tag is None:
            return None
        content = tag.get("content")
        return str(content).strip() if content else None

    def _canonical_url(self, soup: BeautifulSoup) -> str | None:
        tag = soup.find("link", attrs={"rel": "canonical"})
        if tag is None:
            return None
        href = tag.get("href")
        return str(href).strip() if href else None

    def _parse_ship_result(self, data: dict, pledge_data: dict | None) -> ShipResult:
        dimensions = data.get("dimension") if isinstance(data.get("dimension"), dict) else {}
        description = self._localized(data.get("description")) or self._localized(data.get("game_description"))
        if description and len(description) > 700:
            description = f"{description[:697].rstrip()}..."

        pledge_url = data.get("pledge_url")
        pledge = self._parse_pledge(data, pledge_data, pledge_url if isinstance(pledge_url, str) else None)
        uex_prices = data.get("uex_prices") if isinstance(data.get("uex_prices"), dict) else {}
        purchases = self._parse_purchases(uex_prices.get("purchase") if isinstance(uex_prices, dict) else None)

        manufacturer = data.get("manufacturer")
        manufacturer_name = manufacturer.get("name") if isinstance(manufacturer, dict) else None

        return ShipResult(
            name=str(data.get("game_name") or data.get("name") or "Unknown ship"),
            manufacturer=manufacturer_name,
            career=self._string_or_none(data.get("career")),
            role=self._string_or_none(data.get("role")),
            vehicle_type=self._localized(data.get("type")),
            size=self._localized(data.get("size")),
            status=self._localized(data.get("production_status")),
            cargo_capacity=data.get("cargo_capacity"),
            crew=self._format_crew(data.get("crew")),
            length=dimensions.get("length"),
            beam=dimensions.get("width") or dimensions.get("beam"),
            height=dimensions.get("height"),
            description=description,
            pledge=pledge,
            purchases=purchases,
            purchase_data_available=isinstance(uex_prices.get("purchase"), list),
            source_url=str(data.get("web_url") or f"{self.base_url}/vehicles/{data.get('slug', '')}"),
            source_name=self.name,
            image_url=self._ship_image_url(data),
        )

    def _parse_pledge(self, data: dict, pledge_data: dict | None, pledge_url: str | None) -> ShipPledge | None:
        if pledge_data:
            return ShipPledge(
                price=pledge_data.get("price") or data.get("msrp"),
                currency=str(pledge_data.get("currency") or "USD"),
                is_on_sale=bool(pledge_data.get("on_sale")) or bool(pledge_data.get("on_sale_package")),
                pledge_url=pledge_data.get("pledge_url") or pledge_url,
                warbond_price=pledge_data.get("price_warbond") or None,
                package_price=pledge_data.get("price_package") or None,
            )

        msrp = data.get("msrp")
        if msrp is None and pledge_url is None:
            return None

        return ShipPledge(
            price=msrp,
            currency="USD",
            is_on_sale=None,
            pledge_url=pledge_url,
        )

    def _parse_purchases(self, purchase_rows: object) -> list[ShipPurchase]:
        if not isinstance(purchase_rows, list):
            return []

        purchases: list[ShipPurchase] = []
        for row in purchase_rows:
            if not isinstance(row, dict) or row.get("price_buy") is None:
                continue

            location = row.get("starmap_location")
            location_name = None
            if isinstance(location, dict):
                parts = [
                    location.get("name"),
                    location.get("parent_name"),
                    location.get("star_system_name"),
                ]
                location_name = " / ".join(str(part) for part in parts if part)

            purchases.append(
                ShipPurchase(
                    price=row["price_buy"],
                    terminal_name=str(row.get("terminal_name") or "Unknown terminal"),
                    location=location_name,
                    uex_link=row.get("uex_link") if isinstance(row.get("uex_link"), str) else None,
                )
            )

        return sorted(purchases, key=lambda purchase: float(purchase.price))[:5]

    def _parse_item_result(self, data: dict) -> ItemLocatorResult | None:
        name = self._string_or_none(data.get("name"))
        if not name:
            return None

        category, item_type = self._inventory_item_category_type(data)
        source_url = self._string_or_none(data.get("web_url")) or f"{self.base_url}/items/{data.get('slug', '')}"
        uuid = self._string_or_none(data.get("uuid")) or self._string_or_none(data.get("slug")) or name
        manufacturer = data.get("manufacturer") if isinstance(data.get("manufacturer"), dict) else {}

        return ItemLocatorResult(
            id=self._stable_item_id(uuid),
            name=name,
            section=item_type,
            category=category,
            company_name=self._string_or_none(manufacturer.get("name")) if isinstance(manufacturer, dict) else None,
            size=self._string_or_none(data.get("size")),
            wiki_url=source_url,
            source_url=source_url,
            source_name=self.name,
            purchases=[],
        )

    def _inventory_item_category_type(self, data: dict) -> tuple[str | None, str | None]:
        type_code = self._string_or_none(data.get("type")) or ""
        type_label = self._string_or_none(data.get("type_label")) or ""
        sub_type = self._string_or_none(data.get("sub_type")) or ""
        sub_type_label = self._string_or_none(data.get("sub_type_label")) or ""
        classification = self._string_or_none(data.get("classification")) or ""
        item_type_value = self._description_data_value(data, "Item Type") or sub_type_label or sub_type

        haystack = self._normalize_name(
            " ".join(
                [
                    self._string_or_none(data.get("name")) or "",
                    type_code,
                    type_label,
                    sub_type,
                    sub_type_label,
                    classification,
                    item_type_value or "",
                ]
            )
        )
        if "med" in haystack.split() or "medical" in haystack:
            return "Utility", "Medical"
        if any(term in haystack for term in ("tractor beam", "multitool", "multi tool", "gadget")):
            return "Utility", item_type_value or sub_type_label or "Tool"
        if any(term in haystack for term in ("ammunition", " ammo", "magazine", "battery")):
            return "Ammunition", sub_type_label or item_type_value or None
        if "weaponpersonal" in haystack or "fps weapon" in haystack or "fps weapon" in self._normalize_name(type_label):
            return "Weapons", self._personal_weapon_type(item_type_value, classification)
        if "attachment" in haystack or type_code in {"FPSAttachment", "WeaponAttachment"}:
            return "Weapons", "Attachments"
        if "armor" in haystack or "armour" in haystack:
            return "Armor", sub_type_label or item_type_value or None
        if "clothing" in haystack:
            return "Clothing", sub_type_label or item_type_value or None
        if "food" in haystack or "drink" in haystack:
            return "Sustenance", sub_type_label or type_label or None
        if "harvestable" in haystack:
            return "Commodities", "Harvestable"
        if any(
            term in haystack
            for term in (
                "power plant", "powerplant", "cooler", "shield generator", "quantum drive",
                "jump drive", "jump module", "life support", "radar", "computer",
                "flight blade", "battery", "fuel intake", "fuel tank", "thruster",
                "vehicle component",
            )
        ):
            return "Components", sub_type_label or item_type_value or None
        if any(term in haystack for term in ("mission item", "contract item")):
            return "Mission Items", sub_type_label or item_type_value or None
        if any(term in haystack for term in ("paint", "flair", "collectible")):
            return "Other", sub_type_label or item_type_value or None
        if type_label:
            return type_label, sub_type_label or item_type_value or None
        return None, None

    def _personal_weapon_type(self, item_type_value: str | None, classification: str) -> str:
        normalized = self._normalize_name(" ".join(value for value in [item_type_value, classification] if value))
        sidearm_terms = {"pistol", "sidearm"}
        primary_terms = {"lmg", "rifle", "shotgun", "sniper", "smg", "launcher", "railgun"}
        if any(term in normalized.split() or term in normalized for term in sidearm_terms):
            return "Sidearm"
        if any(term in normalized.split() or term in normalized for term in primary_terms):
            return "Primary"
        if "melee" in normalized or "knife" in normalized:
            return "Melee"
        return "Primary"

    def _description_data_value(self, data: dict, name: str) -> str | None:
        rows = data.get("description_data")
        if not isinstance(rows, list):
            return None
        normalized_name = self._normalize_name(name)
        for row in rows:
            if not isinstance(row, dict):
                continue
            if self._normalize_name(row.get("name")) == normalized_name:
                return self._string_or_none(row.get("value") or row.get("type"))
        return None

    def _inventory_item_match_rank(self, query: str, name: str) -> tuple[int, int, str]:
        normalized_query = self._normalize_name(query)
        normalized_name = self._normalize_name(name)
        if normalized_name == normalized_query:
            return (0, len(name), name.lower())
        if normalized_name.startswith(normalized_query):
            return (1, len(name), name.lower())
        if normalized_query in normalized_name:
            return (2, len(name), name.lower())
        return (3, len(name), name.lower())

    def _stable_item_id(self, value: str) -> int:
        total = 0
        for char in value:
            total = ((total * 31) + ord(char)) % 2_000_000_000
        return total

    def _item_to_cache(self, result: ItemLocatorResult) -> dict:
        return result.__dict__.copy()

    def _item_from_cache(self, data: dict) -> ItemLocatorResult:
        cached = data.copy()
        cached.setdefault("purchases", [])
        return ItemLocatorResult(**cached)

    def _localized(self, value: object) -> str | None:
        if isinstance(value, dict):
            localized = value.get("en_EN") or next((item for item in value.values() if item), None)
            return str(localized) if localized else None
        return self._string_or_none(value)

    def _string_or_none(self, value: object) -> str | None:
        return str(value) if value not in (None, "") else None

    def _format_crew(self, value: object) -> str | None:
        if isinstance(value, dict):
            minimum = value.get("min")
            maximum = value.get("max")
            if minimum is not None and maximum is not None:
                return f"{minimum}-{maximum}"
            return self._string_or_none(minimum or maximum)
        return self._string_or_none(value)

    def _ship_image_url(self, data: dict) -> str | None:
        images = data.get("images")
        if not isinstance(images, list):
            return None
        for image in images:
            if not isinstance(image, dict):
                continue
            original = image.get("original_url")
            if isinstance(original, str) and original:
                return original
            thumbnail = image.get("thumbnail_url")
            if isinstance(thumbnail, str) and thumbnail:
                return thumbnail
        return None

    def _normalize_name(self, value: object) -> str:
        return " ".join(str(value or "").lower().replace("-", " ").split())

    def _preferred_pledge_price(self, prices: list[dict]) -> dict | None:
        if not prices:
            return None
        for price in prices:
            if price.get("currency") == "USD":
                return price
        return prices[0]

    def _ship_to_cache(self, result: ShipResult) -> dict:
        data = result.__dict__.copy()
        data["pledge"] = result.pledge.__dict__ if result.pledge else None
        data["purchases"] = [purchase.__dict__ for purchase in result.purchases]
        return data

    def _ship_from_cache(self, data: dict) -> ShipResult:
        cached = data.copy()
        cached["pledge"] = ShipPledge(**cached["pledge"]) if cached.get("pledge") else None
        cached["purchases"] = [ShipPurchase(**purchase) for purchase in cached.get("purchases", [])]
        return ShipResult(**cached)

    async def close(self) -> None:
        return None
