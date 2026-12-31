from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LookupResult:
    title: str
    summary: str
    url: str
    source_name: str


@dataclass(frozen=True)
class ShipPurchase:
    price: int | float
    terminal_name: str
    location: str | None
    uex_link: str | None


@dataclass(frozen=True)
class ShipPledge:
    price: int | float | None
    currency: str
    is_on_sale: bool | None
    pledge_url: str | None
    warbond_price: int | float | None = None
    package_price: int | float | None = None


@dataclass(frozen=True)
class ShipResult:
    name: str
    manufacturer: str | None
    career: str | None
    role: str | None
    vehicle_type: str | None
    size: str | None
    status: str | None
    cargo_capacity: int | float | None
    crew: int | str | None
    length: int | float | None
    beam: int | float | None
    height: int | float | None
    description: str | None
    pledge: ShipPledge | None
    purchases: list[ShipPurchase]
    source_url: str
    source_name: str
    image_url: str | None = None
    purchase_data_available: bool = True


@dataclass(frozen=True)
class CommodityMarket:
    terminal_name: str
    system: str | None
    planet: str | None
    location: str | None
    price: int | float
    demand: int | float | None
    game_version: str | None
    updated_at: int | None = None


@dataclass(frozen=True)
class CommodityResult:
    name: str
    code: str | None
    kind: str | None
    average_buy_price: int | float | None
    average_sell_price: int | float | None
    is_illegal: bool
    is_mineral: bool
    is_raw: bool
    is_refined: bool
    is_harvestable: bool
    wiki_url: str | None
    buy_from: list[CommodityMarket]
    sell_to: list[CommodityMarket]
    source_name: str


@dataclass(frozen=True)
class MiningSystemLocations:
    system: str
    lagrange_points: list[str]
    planets: list[str]
    moons: list[str]
    points_of_interest: list[str]


@dataclass(frozen=True)
class MiningLocationResult:
    material_name: str
    code: str | None
    kind: str | None
    refined_sell_price: int | float | None
    raw_sell_price: int | float | None
    is_harvestable: bool
    is_volatile_qt: bool
    is_volatile_time: bool
    is_explosive: bool
    systems: list[str]
    lagrange_points: list[str]
    planets: list[str]
    moons: list[str]
    points_of_interest: list[str]
    source_url: str
    source_name: str
    location_basis: str | None = None
    rock_signatures: list[int] | None = None
    location_groups: list[MiningSystemLocations] | None = None


@dataclass(frozen=True)
class BlueprintQualityEffect:
    stat: str
    quality_min: int | float
    quality_max: int | float
    modifier_at_min: int | float
    modifier_at_max: int | float
    effect_type: str | None = None


@dataclass(frozen=True)
class BlueprintIngredient:
    name: str
    quantity: int | float | None
    unit: str | None
    slot: str | None
    min_quality: int | float | None = None
    quality_effects: list[BlueprintQualityEffect] | None = None


@dataclass(frozen=True)
class BlueprintMission:
    name: str
    contractor: str | None
    mission_type: str | None
    locations: str | None
    min_standing_name: str | None
    min_standing_reputation: int | float | None
    drop_chance: int | float | None


@dataclass(frozen=True)
class BlueprintResult:
    name: str
    category: str | None
    craft_time_seconds: int | None
    tiers: int | None
    version: str | None
    ingredients: list[BlueprintIngredient]
    missions: list[BlueprintMission]
    source_name: str
    source_url: str
    component_size: str | None = None
    blueprint_id: str | None = None


@dataclass(frozen=True)
class MissionBlueprintReward:
    name: str
    drop_chance: int | float | None


@dataclass(frozen=True)
class MissionResult:
    mission_id: str | None
    name: str
    contractor: str | None
    mission_type: str | None
    region: str | None
    min_standing_name: str | None
    min_standing_reputation: int | float | None
    version: str | None
    blueprint_rewards: list[MissionBlueprintReward]
    source_name: str
    source_url: str


@dataclass(frozen=True)
class WikeloRequirement:
    name: str
    quantity: int | float
    unit: str
    note: str | None = None
    max_quantity: int | float | None = None


@dataclass(frozen=True)
class WikeloMissionResult:
    mission_id: str
    name: str
    rewards: list[WikeloRequirement]
    requirements: list[WikeloRequirement]
    reputation_required_name: str
    reputation_required: int | float
    reputation_reward: int | float | None
    version: str | None
    released: bool
    source_url: str


@dataclass(frozen=True)
class ItemPurchaseLocation:
    terminal_name: str
    system: str | None
    planet: str | None
    location: str | None
    price: int | float
    game_version: str | None


@dataclass(frozen=True)
class ItemLocatorResult:
    id: int
    name: str
    section: str | None
    category: str | None
    company_name: str | None
    size: str | None
    wiki_url: str | None
    source_url: str
    source_name: str
    purchases: list[ItemPurchaseLocation]
    catalog_aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class LootItemResult:
    uuid: str
    name: str
    classification: str | None
    category: str | None
    manufacturer: str | None
    size: str | None
    rarity: str | None
    game_version: str | None
    description: str | None
    image_url: str | None
    wiki_url: str
    uex_url: str
    terminal_sell_average: float | None = None
    marketplace_sell_average: float | None = None


@dataclass(frozen=True)
class TradeItemResult:
    uuid: str
    name: str
    category: str | None
    manufacturer: str | None
    size: str | None
    description: str | None
    image_url: str | None
    wiki_url: str
    uex_url: str


@dataclass(frozen=True)
class TradeRouteLeg:
    commodity_name: str
    buy_price: int | float
    sell_price: int | float
    quantity_scu: int | float
    investment_used: int | float
    profit: int | float
    buy_system: str | None
    buy_planet: str | None
    buy_location: str | None
    buy_terminal: str
    sell_system: str | None
    sell_planet: str | None
    sell_location: str | None
    sell_terminal: str


@dataclass(frozen=True)
class TradeRouteResult:
    ship: str
    cargo_capacity_scu: int | float
    investment: int | float
    legs: list[TradeRouteLeg]
    source_name: str
    requires_empty_return_to_start: bool = False


class GameInfoSource(Protocol):
    name: str

    async def lookup(self, query: str) -> LookupResult | None:
        ...

    async def lookup_ship(self, query: str) -> ShipResult | None:
        ...

    async def autocomplete_ships(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def lookup_commodity(
        self,
        query: str,
        system: str | None = None,
        purchase_system: str | None = None,
        sell_system: str | None = None,
    ) -> CommodityResult | None:
        ...

    async def autocomplete_commodities(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def lookup_mining_material(
        self,
        material: str,
        system: str | None = None,
        planet: str | None = None,
        *,
        exact: bool = False,
    ) -> MiningLocationResult | None:
        ...

    async def autocomplete_mining_materials(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def autocomplete_mining_locations(
        self,
        query: str,
        system: str | None = None,
        limit: int = 25,
    ) -> list[str]:
        ...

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
        ...

    async def autocomplete_blueprints(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def autocomplete_blueprint_filter(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        ...

    async def lookup_missions(
        self,
        query: str | None = None,
        region: str | None = None,
        contractor: str | None = None,
        reputation_level: str | None = None,
        mission_type: str | None = None,
        limit: int = 25,
        page: int = 1,
    ) -> list[MissionResult]:
        ...

    async def autocomplete_missions(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        ...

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
        ...

    async def lookup_item_by_id(self, item_id: int, location: str | None = None) -> ItemLocatorResult | None:
        ...

    async def autocomplete_items(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def autocomplete_item_filter(self, filter_name: str, query: str, limit: int = 25) -> list[str]:
        ...

    async def lookup_trade_routes(
        self,
        ship: str,
        cargo_capacity_scu: int | float,
        starting_point: str,
        investment: int | float,
        max_stops: int = 5,
        stay_system: str | None = None,
    ) -> TradeRouteResult | None:
        ...

    async def autocomplete_trade_locations(self, query: str, limit: int = 25) -> list[str]:
        ...

    async def close(self) -> None:
        ...
