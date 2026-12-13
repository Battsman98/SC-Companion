import aiohttp
import re

from src.cache import SQLiteCache
from src.config import Settings
from src.sources.base import (
    BlueprintResult,
    CommodityResult,
    GameInfoSource,
    ItemLocatorResult,
    LootItemResult,
    TradeItemResult,
    LookupResult,
    MissionResult,
    WikeloMissionResult,
    MiningLocationResult,
    ShipResult,
    TradeRouteResult,
)
from src.sources.sc_craft_tools import SCCraftToolsSource
from src.sources.star_citizen_wiki import StarCitizenWikiSource
from src.sources.uex import UEXSource
from src.sources.wikelo import WikeloSource


class SourceRegistry:
    def __init__(self, sources: list[GameInfoSource], session: aiohttp.ClientSession) -> None:
        self._sources = sources
        self._session = session
        self._wikelo = WikeloSource()

    async def lookup(self, query: str) -> LookupResult | None:
        for source in self._sources:
            result = await source.lookup(query)
            if result is not None:
                return result
        return None

    async def lookup_wikelo(
        self, query: str | None = None, limit: int = 25, page: int = 1,
    ) -> list[WikeloMissionResult]:
        return await self._wikelo.lookup_wikelo(query, limit, page)

    async def autocomplete_wikelo(self, query: str, limit: int = 25) -> list[str]:
        return await self._wikelo.autocomplete_wikelo(query, limit)

    async def lookup_ship(self, query: str) -> ShipResult | None:
        for source in self._sources:
            result = await source.lookup_ship(query)
            if result is not None:
                return result
        return None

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
        for source in self._sources:
            search = getattr(source, "search_ships", None)
            if search is None:
                continue
            results = await search(query, manufacturer, vehicle_type, size, role, status, min_cargo, max_cargo, limit, page)
            if results:
                return results
        return []

    async def ship_facets(self) -> dict[str, list[str]]:
        for source in self._sources:
            facets = getattr(source, "ship_facets", None)
            if facets is None:
                continue
            result = await facets()
            if result:
                return result
        return {"manufacturers": [], "types": [], "sizes": [], "roles": [], "statuses": []}

    async def autocomplete_ships(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            for name in await source.autocomplete_ships(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def lookup_commodity(
        self,
        query: str,
        system: str | None = None,
        purchase_system: str | None = None,
        sell_system: str | None = None,
    ) -> CommodityResult | None:
        for source in self._sources:
            lookup = getattr(source, "lookup_commodity", None)
            if lookup is None:
                continue
            result = await lookup(query, system, purchase_system, sell_system)
            if result is not None:
                return result
        return None

    async def autocomplete_commodities(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_commodities", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def inventory_sell_price_comparison(self, names: list[str]) -> dict[str, dict[str, object]]:
        """Return UEX terminal and player-market averages keyed by normalized item name."""
        for source in self._sources:
            lookup = getattr(source, "inventory_sell_price_comparison", None)
            if lookup is not None:
                return await lookup(names)
        return {}

    async def lookup_loot_item(self, query: str) -> LootItemResult | None:
        result = None
        for source in self._sources:
            lookup = getattr(source, "lookup_loot_item", None)
            if lookup is not None:
                result = await lookup(query)
                if result is not None:
                    break
        if result is None:
            return None
        prices = await self.inventory_sell_price_comparison([result.name])
        price_key = " ".join(re.sub(r"[^a-z0-9]+", " ", result.name.casefold()).split())
        price_key = re.sub(r"\bl6x\b", "16x", price_key)
        price = prices.get(price_key, {})
        return LootItemResult(
            **{
                **result.__dict__,
                "terminal_sell_average": price.get("terminal_average"),
                "marketplace_sell_average": price.get("player_average"),
                "uex_url": price.get("uex_url") or result.uex_url,
            }
        )

    async def lookup_trade_item(self, query: str) -> TradeItemResult | None:
        for source in self._sources:
            lookup = getattr(source, "lookup_trade_item", None)
            if lookup is not None:
                result = await lookup(query)
                if result is not None:
                    return result
        return None

    async def autocomplete_loot_items(self, query: str, limit: int = 25) -> list[str]:
        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_loot_items", None)
            if autocomplete is not None:
                return await autocomplete(query, limit)
        return []

    async def refresh_loot_data(self) -> dict:
        """Refresh Wiki loot items and UEX marketplace prices in one daily cycle."""
        status = await self.validate_item_catalog()
        marketplace_count = 0
        for source in self._sources:
            refresh = getattr(source, "refresh_marketplace_prices", None)
            if refresh is not None:
                marketplace_count = len(await refresh())
                break
        return {**status, "marketplace_price_count": marketplace_count}

    async def lookup_mining_material(
        self,
        material: str,
        system: str | None = None,
        planet: str | None = None,
        *,
        exact: bool = False,
    ) -> MiningLocationResult | None:
        for source in self._sources:
            lookup = getattr(source, "lookup_mining_material", None)
            if lookup is None:
                continue
            if exact:
                result = await lookup(material, system, planet, exact=True)
            else:
                result = await lookup(material, system, planet)
            if result is not None:
                return result
        return None

    async def autocomplete_mining_materials(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_mining_materials", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def autocomplete_mining_locations(
        self,
        query: str,
        system: str | None = None,
        limit: int = 25,
    ) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_mining_locations", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, system, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def lookup_blueprints(
        self,
        query: str | None = None,
        category: str | None = None,
        material: str | None = None,
        mission_type: str | None = None,
        contractor: str | None = None,
        location: str | None = None,
        limit: int = 3,
        page: int = 1,
    ) -> list[BlueprintResult]:
        for source in self._sources:
            lookup = getattr(source, "lookup_blueprints", None)
            if lookup is None:
                continue
            results = await lookup(query, category, material, mission_type, contractor, location, limit, page)
            if results:
                return results
        return []

    async def autocomplete_blueprints(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_blueprints", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def autocomplete_blueprint_filter(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_blueprint_filter", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(filter_name, query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def lookup_items(
        self,
        query: str | None = None,
        category: str | None = None,
        section: str | None = None,
        size: str | None = None,
        location: str | None = None,
        limit: int = 25,
        page: int = 1,
    ) -> list[ItemLocatorResult]:
        for source in self._sources:
            lookup = getattr(source, "lookup_items", None)
            if lookup is None:
                continue
            results = await lookup(query, category, section, size, location, limit, page)
            if results:
                return results
        return []

    async def lookup_missions(
        self, query: str | None = None, region: str | None = None,
        contractor: str | None = None, reputation_level: str | None = None,
        mission_type: str | None = None, limit: int = 25, page: int = 1,
    ) -> list[MissionResult]:
        for source in self._sources:
            lookup = getattr(source, "lookup_missions", None)
            if lookup is None:
                continue
            results = await lookup(query, region, contractor, reputation_level, mission_type, limit, page)
            if results:
                return results
        return []

    async def autocomplete_missions(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_missions", None)
            if autocomplete is None:
                continue
            results = await autocomplete(filter_name, query, limit)
            if results:
                return results
        return []

    async def lookup_item_by_id(self, item_id: int, location: str | None = None) -> ItemLocatorResult | None:
        for source in self._sources:
            lookup = getattr(source, "lookup_item_by_id", None)
            if lookup is None:
                continue
            result = await lookup(item_id, location)
            if result is not None:
                return result
        return None

    async def lookup_inventory_items(
        self, query: str, limit: int = 10, category: str | None = None
    ) -> list[ItemLocatorResult]:
        seen: set[str] = set()
        matches: list[ItemLocatorResult] = []
        for source in self._sources:
            lookup = getattr(source, "lookup_inventory_items", None)
            if lookup is None:
                continue
            results = await lookup(query, limit, category) if category else await lookup(query, limit)
            for result in results:
                key = result.name.casefold()
                if key in seen:
                    continue
                seen.add(key)
                matches.append(result)
                if len(matches) >= limit:
                    return matches
            catalog_ready = getattr(source, "item_catalog_ready", None)
            if catalog_ready is not None and await catalog_ready():
                return matches
        if matches:
            return matches
        return await self.lookup_items(query=query, limit=limit)

    async def validate_item_catalog(self, force_deep: bool = False) -> dict:
        for source in self._sources:
            validate = getattr(source, "validate_item_catalog", None)
            if validate is not None:
                return await validate(force_deep)
        return {"status": "unavailable", "item_count": 0}

    async def item_catalog_status(self) -> dict:
        for source in self._sources:
            status = getattr(source, "item_catalog_status", None)
            if status is not None:
                return await status()
        return {"status": "unavailable", "item_count": 0}

    async def autocomplete_items(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_items", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def autocomplete_item_filter(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_item_filter", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(filter_name, query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def lookup_trade_routes(
        self,
        ship: str,
        cargo_capacity_scu: int | float,
        starting_point: str,
        investment: int | float,
        max_stops: int = 5,
        stay_system: str | None = None,
        circular_only: bool = True,
    ) -> TradeRouteResult | None:
        for source in self._sources:
            lookup = getattr(source, "lookup_trade_routes", None)
            if lookup is None:
                continue
            result = await lookup(
                ship,
                cargo_capacity_scu,
                starting_point,
                investment,
                max_stops,
                stay_system,
                circular_only,
            )
            if result is not None:
                return result
        return None

    async def autocomplete_trade_locations(self, query: str, limit: int = 25) -> list[str]:
        seen: set[str] = set()
        matches: list[str] = []

        for source in self._sources:
            autocomplete = getattr(source, "autocomplete_trade_locations", None)
            if autocomplete is None:
                continue
            for name in await autocomplete(query, limit):
                if name in seen:
                    continue
                seen.add(name)
                matches.append(name)
                if len(matches) >= limit:
                    return matches

        return matches

    async def close(self) -> None:
        for source in self._sources:
            await source.close()
        await self._wikelo.close()
        await self._session.close()


async def build_default_registry(settings: Settings, cache: SQLiteCache) -> SourceRegistry:
    timeout = aiohttp.ClientTimeout(total=settings.http_timeout_seconds)
    session = aiohttp.ClientSession(
        timeout=timeout,
        headers={
            "User-Agent": "GameAssistBot/0.1 (Discord bot; Star Citizen lookup)",
            "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
        },
    )
    sources: list[GameInfoSource] = [
        StarCitizenWikiSource(settings, cache, session),
        UEXSource(settings, cache, session),
        SCCraftToolsSource(settings, cache, session),
    ]
    return SourceRegistry(sources, session)
