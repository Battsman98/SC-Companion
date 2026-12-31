import asyncio
from types import SimpleNamespace

from src.sources.base import ShipResult
from src.sources.star_citizen_wiki import StarCitizenWikiSource


def test_parse_result_uses_metadata() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    html = """
    <html>
      <head>
        <title>Carrack by Anvil Aerospace - Star Citizen</title>
        <meta name="description" content="The Anvil Carrack is an expedition ship.">
        <link rel="canonical" href="https://api.star-citizen.wiki/vehicles/anvl-carrack">
      </head>
      <body>Carrack</body>
    </html>
    """

    result = source._parse_result(html, "Carrack", "https://api.star-citizen.wiki/search/Carrack")

    assert result is not None
    assert result.title == "Carrack by Anvil Aerospace - Star Citizen"
    assert result.summary == "The Anvil Carrack is an expedition ship."
    assert result.url == "https://api.star-citizen.wiki/vehicles/anvl-carrack"


def test_parse_result_returns_none_for_no_results() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    result = source._parse_result("<html><body>No results found</body></html>", "nope", "https://example.com")

    assert result is None


def test_lookup_loot_item_requires_lootable_flag_and_builds_links() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    async def fetch_json(url: str) -> dict:
        assert "ADP-mk4%20Arms%20Justified" in url
        return {"data": [{
            "uuid": "e0d55691-c8cf-4865-9003-b6f69c81278c",
            "slug": "adp-mk4-arms-justified",
            "name": "ADP-mk4 Arms Justified",
            "is_lootable": True,
            "classification_label": "Arms",
            "sub_type_label": "Heavy",
            "manufacturer": {"name": "Clark Defense Systems"},
            "size": 1,
            "rarity": "Common",
            "version": "4.9.0-LIVE.12232306",
            "description": {"en_EN": "Heavy combat armor."},
            "images": [{"thumbnail_url": "https://example.test/armor.png"}],
            "web_url": "https://api.star-citizen.wiki/items/adp-mk4-arms-justified",
        }]}

    source._fetch_json = fetch_json
    result = asyncio.run(source.lookup_loot_item("ADP-mk4 Arms Justified"))

    assert result is not None
    assert result.name == "ADP-mk4 Arms Justified"
    assert result.manufacturer == "Clark Defense Systems"
    assert result.uex_url.endswith("/items/info/name/adp-mk4-arms-justified/")


def test_loot_autocomplete_handles_word_order_and_compact_model_names() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._cache = SimpleNamespace(
        item_catalog_rows=lambda: None,
    )

    async def rows() -> list[dict]:
        return [
            {"item_name": 'FS-9 "Blacklist" LMG', "is_lootable": 1},
            {"item_name": "FS-9 Evergreen LMG", "is_lootable": 0},
            {"item_name": "ADP-mk4 Arms Justified", "is_lootable": 1},
        ]

    source._cache.item_catalog_rows = rows

    assert asyncio.run(source.autocomplete_loot_items("blacklist fs9")) == ['FS-9 "Blacklist" LMG']
    assert asyncio.run(source.autocomplete_loot_items("mk4 justified")) == ["ADP-mk4 Arms Justified"]


def test_parse_item_result_maps_fs9_to_personal_weapon_primary() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    result = source._parse_item_result(
        {
            "uuid": "6f1674b1-fb58-4661-9114-f418862751d2",
            "slug": "fs-9-lmg",
            "name": "FS-9 LMG",
            "classification": "FPS.Weapon.Medium",
            "type": "WeaponPersonal",
            "type_label": "FPS Weapon",
            "sub_type": "Medium",
            "sub_type_label": "Medium",
            "size": 4,
            "description_data": [
                {"name": "Item Type", "value": "LMG"},
                {"name": "Manufacturer", "value": "Behring"},
            ],
            "manufacturer": {"name": "Behring Applied Technology"},
            "web_url": "https://api.star-citizen.wiki/items/fs-9-lmg",
        }
    )

    assert result is not None
    assert result.name == "FS-9 LMG"
    assert result.category == "Weapons"
    assert result.section == "Primary"
    assert result.size == "4"
    assert result.company_name == "Behring Applied Technology"


def test_parse_item_result_uses_displayed_medical_type_before_generic_weapon_type() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    result = source._parse_item_result(
        {
            "uuid": "paramed",
            "slug": "paramed-medical-device",
            "name": "ParaMed Medical Device",
            "classification": "FPS.Weapon.Small",
            "type": "WeaponPersonal",
            "type_label": "FPS Weapon",
            "sub_type": "Small",
            "sub_type_label": "Small",
            "description_data": [{"name": "Item Type", "value": "Medical Device"}],
        }
    )

    assert result is not None
    assert result.category == "Utility"
    assert result.section == "Medical"


def test_parse_item_result_uses_displayed_tractor_beam_as_utility() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    result = source._parse_item_result(
        {
            "uuid": "maxlift",
            "slug": "maxlift-aa-transport-tractor-beam",
            "name": "MaxLift AA Transport Tractor Beam",
            "classification": "FPS.Weapon.Small",
            "type": "WeaponPersonal",
            "type_label": "FPS Weapon",
            "description_data": [{"name": "Item Type", "value": "Tractor Beam"}],
        }
    )

    assert result is not None
    assert result.category == "Utility"
    assert result.section == "Tractor Beam"


def test_parse_ship_result_includes_pledge_and_purchase_data() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    ship = source._parse_ship_result(
        {
            "game_name": "Drake Cutlass Black",
            "manufacturer": {"name": "Drake Interplanetary"},
            "career": "Transporter",
            "role": "Medium Freight",
            "type": {"en_EN": "multi"},
            "size": {"en_EN": "medium"},
            "production_status": {"en_EN": "flight-ready"},
            "cargo_capacity": 46,
            "crew": {"min": 1, "max": 3},
            "dimension": {"length": 37.5, "width": 26.5, "height": 14},
            "description": {"en_EN": "A rugged Drake ship."},
            "msrp": 110,
            "pledge_url": "https://robertsspaceindustries.com/pledge/ships/drake-cutlass/Cutlass-Black",
            "web_url": "https://api.star-citizen.wiki/vehicles/drak-cutlass-black",
            "uex_prices": {
                "purchase": [
                    {
                        "price_buy": 2010960,
                        "terminal_name": "New Deal - Lorville",
                        "starmap_location": {
                            "name": "Lorville",
                            "parent_name": "Hurston",
                            "star_system_name": "Stanton",
                        },
                        "uex_link": "https://uexcorp.space/example",
                    }
                ]
            },
        },
        {
            "price": 110,
            "price_warbond": 100,
            "price_package": 125,
            "on_sale": 1,
            "currency": "USD",
        },
    )

    assert ship.name == "Drake Cutlass Black"
    assert ship.pledge is not None
    assert ship.pledge.is_on_sale is True
    assert ship.pledge.price == 110
    assert ship.pledge.warbond_price == 100
    assert ship.purchases[0].price == 2010960
    assert ship.purchases[0].location == "Lorville / Hurston / Stanton"


def test_autocomplete_ships_prefers_starts_with_matches() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._ship_names = [
        "Aegis Avenger Titan",
        "Anvil Carrack",
        "Drake Cutlass Black",
        "Origin 600i Executive Edition",
        "MISC Freelancer",
    ]

    matches = asyncio.run(source.autocomplete_ships("cut", limit=2))

    assert matches == ["Drake Cutlass Black", "Origin 600i Executive Edition"]


class ShipCache:
    def __init__(self, values=None):
        self.values = values or {}
        self.ttls = {}

    async def get(self, key):
        return self.values.get(key)

    async def set(self, key, value, ttl):
        self.values[key] = value
        self.ttls[key] = ttl


def ship_source(values=None):
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._cache = ShipCache(values)
    source._settings = SimpleNamespace(cache_ttl_seconds=86400)
    return source


def test_ship_lookup_prefers_base_and_exact_variant():
    source = ship_source()
    rows = [
        {"name": "RAFT Wikelo Work Special", "game_name": "Argo RAFT Wikelo Work Special"},
        {"name": "RAFT", "game_name": "Argo RAFT"},
        {"name": "Valkyrie Liberator Edition", "game_name": "Anvil Valkyrie Liberator Edition"},
        {"name": "Liberator", "game_name": "Anvil Liberator"},
        {"name": "Pulse LX", "game_name": "Mirai Pulse LX"},
        {"name": "Pulse", "game_name": "Mirai Pulse"},
    ]
    assert source._match_ship("argo raft", rows) == rows[1]
    assert source._match_ship("Liberator", rows) == rows[3]
    assert source._match_ship("Pulse", rows) == rows[5]


def test_taurus_lookup_uses_current_catalog_and_ignores_old_cache():
    source = ship_source({"star-citizen-wiki:ship:v6:taurus": {"name": "bad old result"},
                          "star-citizen-wiki:ship-names:v1": []})
    base = {
        "uuid": "d1c3fa10-b2d9-421e-8301-97dbf4d0c115",
        "slug": "rsi-constellation-taurus",
        "name": "Constellation Mk IV Taurus",
        "game_name": "RSI Constellation Mk IV Taurus",
        "cargo_capacity": 174,
        "dimension": {"length": 70, "width": 27.75, "height": 15.25},
        "uex_prices": {"purchase": [
            {"price_buy": 7000000, "terminal_name": "New Deal - Lorville"},
            {"price_buy": 7000000, "terminal_name": "Teach's Ship Shop - Levski"},
        ]},
        "images": [{"original_url": "https://example.test/taurus.png"}],
    }
    duplicate = {**base, "uuid": "gs", "slug": "rsi-constellation-taurus-gs",
                 "uex_prices": {"purchase": []}}
    special = {**duplicate, "uuid": "special", "slug": "rsi-constellation-taurus-gs-military",
               "name": "Constellation Mk IV Taurus Wikelo War Special",
               "game_name": "RSI Constellation Mk IV Taurus Wikelo War Special"}

    async def fetch(url):
        assert "/api/v2/" not in url
        if "/api/vehicles?" in url:
            return {"data": [duplicate, special, base],
                    "meta": {"last_page": 1, "total": 3}}
        if url.endswith("/vehicles"):
            return {"data": [{"id": 49, "uuid": base["uuid"], "name": base["name"],
                              "name_full": base["game_name"]}]}
        if url.endswith("/vehicles_purchases_prices"):
            return {"data": [{"id_vehicle": 49, "price_buy": 7641650, "terminal_name": "New Deal"},
                             {"id_vehicle": 49, "price_buy": 7641650, "terminal_name": "Teach's Ship Shop"}]}
        if url.endswith("/vehicles_prices"):
            return {"data": [{"id_vehicle": 49, "vehicle_name": base["name"],
                              "price": 200, "currency": "USD", "on_sale": 1}]}
        raise AssertionError(url)

    source._fetch_json = fetch

    async def run():
        for query in ("taurus", "RSI Constellation Mk IV Taurus", "Constellation Taurus"):
            result = await source.lookup_ship(query)
            assert result.name == base["game_name"]
            assert result.cargo_capacity == 174
            assert result.pledge.price == 200
            assert [p.price for p in result.purchases] == [7641650, 7641650]
            assert result.purchase_data_available
        assert "RSI Constellation Mk IV Taurus" in await source.autocomplete_ships("taurus")

    asyncio.run(run())


def test_uex_fallback_uses_exact_vehicle_id_not_shared_uuid():
    source = ship_source()
    vehicles = [
        {"id": 239, "uuid": "shared", "name": "Guardian QI", "name_full": "Mirai Guardian QI"},
        {"id": 257, "uuid": "shared", "name": "Guardian MX", "name_full": "Mirai Guardian MX", "scu": 2},
    ]
    async def fetch(url):
        if url.endswith("/vehicles"):
            return {"data": vehicles}
        if url.endswith("/vehicles_purchases_prices"):
            return {"data": [{"id_vehicle": 257, "price_buy": 123, "terminal_name": "Shop"}]}
        raise AssertionError(url)
    source._fetch_json = fetch

    async def run():
        mx = await source._lookup_uex_vehicle("Mirai Guardian MX", "shared")
        qi = await source._lookup_uex_vehicle("Mirai Guardian QI", "shared")
        assert mx["id"] == 257 and qi["id"] == 239
        assert (await source._enrich_uex_ship(source._parse_uex_ship(mx), mx)).purchases[0].price == 123
        no_location = await source._enrich_uex_ship(source._parse_uex_ship(qi), qi)
        assert no_location.purchases == []
        assert no_location.purchase_data_available

    asyncio.run(run())


def test_lookup_recovers_specs_and_locations_from_uex_during_wiki_outage():
    source = ship_source()
    vehicle = {"id": 49, "uuid": "wiki-taurus", "name": "Constellation Mk IV Taurus",
               "name_full": "RSI Constellation Mk IV Taurus", "scu": 174, "length": 70}
    async def fetch(url):
        if url.endswith("/vehicles"):
            return {"data": [vehicle]}
        if url.endswith("/vehicles_purchases_prices"):
            return {"data": [{"id_vehicle": 49, "price_buy": 7641650, "terminal_name": "New Deal"}]}
        return None
    source._fetch_json = fetch
    result = asyncio.run(source.lookup_ship("taurus"))
    assert result.name == vehicle["name_full"]
    assert result.cargo_capacity == 174
    assert result.purchases[0].price == 7641650
    assert source._cache.ttls["star-citizen-wiki:ship:v7:taurus"] == 120
    assert result.purchase_data_available


def test_purchase_source_failure_preserves_unknown_state():
    source = ship_source()
    vehicle = {"id": 49, "name": "Constellation Mk IV Taurus"}
    async def fetch(url):
        return None
    source._fetch_json = fetch
    result = asyncio.run(source._enrich_uex_ship(source._parse_uex_ship(vehicle), vehicle))
    assert result.purchases == []
    assert result.purchase_data_available is False


def test_failed_or_partial_wiki_catalog_is_not_cached():
    source = ship_source()
    async def fetch(url):
        if "number]=1" in url:
            return {"data": [{"uuid": "one", "name": "One"}], "meta": {"last_page": 2, "total": 2}}
        return None
    source._fetch_json = fetch
    assert asyncio.run(source._get_ship_catalog()) == []
    assert "star-citizen-wiki:ship-catalog:v1" not in source._cache.values


def test_rsi_store_wrong_variant_is_not_selected():
    source = ship_source()
    async def search(query, limit=24):
        return [SimpleNamespace(name="Valkyrie Liberator Edition"),
                SimpleNamespace(name="Liberator")]
    source._search_rsi_ships = search
    assert asyncio.run(source._lookup_rsi_ship("Liberator")).name == "Liberator"
    assert source._preferred_rsi_ship_resource([{"title": "Pulse LX"}], "Pulse") is None


def test_fetch_pledge_price_caches_daily_vehicle_prices() -> None:
    class FakeCache:
        def __init__(self) -> None:
            self.values = {}
            self.ttls = {}

        async def get(self, key: str):
            return self.values.get(key)

        async def set(self, key: str, value, ttl: int) -> None:
            self.values[key] = value
            self.ttls[key] = ttl

    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._cache = FakeCache()
    calls = []

    async def fake_fetch_json(url: str):
        calls.append(url)
        return {
            "data": [
                {
                    "vehicle_name": "Drake Cutlass Black",
                    "price": 110,
                    "on_sale": 1,
                    "currency": "USD",
                }
            ]
        }

    source._fetch_json = fake_fetch_json

    result = asyncio.run(source._fetch_pledge_price({"game_name": "Drake Cutlass Black"}))

    assert result is not None
    assert result["price"] == 110
    assert source._cache.ttls["uex:vehicles-prices:v1"] == 86400
    assert len(calls) == 1

    result = asyncio.run(source._fetch_pledge_price({"game_name": "Drake Cutlass Black"}))

    assert result is not None
    assert len(calls) == 1


def test_fetch_rsi_pledge_status_uses_graphql_stock() -> None:
    class FakeCache:
        def __init__(self) -> None:
            self.values = {}
            self.ttls = {}

        async def get(self, key: str):
            return self.values.get(key)

        async def set(self, key: str, value, ttl: int) -> None:
            self.values[key] = value
            self.ttls[key] = ttl

    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._cache = FakeCache()
    calls = []

    async def fake_post_graphql(query: str, variables: dict):
        calls.append(variables)
        return {
            "data": {
                "store": {
                    "search": {
                        "resources": [
                            {
                                "title": "Cutlass Black",
                                "url": "/pledge/ships/drake-cutlass/Cutlass-Black",
                                "msrp": 11000,
                                "upgrades": [
                                    {"stock": {"available": True, "backOrder": False}},
                                ],
                            }
                        ]
                    }
                }
            }
        }

    source._post_rsi_graphql = fake_post_graphql

    result = asyncio.run(source._fetch_rsi_pledge_status({"name": "Cutlass Black"}))

    assert result is not None
    assert result["on_sale"] is True
    assert result["price"] == 110
    assert result["pledge_url"] == "https://robertsspaceindustries.com/pledge/ships/drake-cutlass/Cutlass-Black"
    assert source._cache.ttls["rsi:pledge-status:v2:cutlass black"] == 86400
    assert calls == [{"query": {"ships": {"name": "Cutlass Black"}}}]


def test_fetch_rsi_pledge_status_marks_no_stock_unavailable() -> None:
    class FakeCache:
        async def get(self, key: str):
            return None

        async def set(self, key: str, value, ttl: int) -> None:
            return None

    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._cache = FakeCache()

    async def fake_post_graphql(query: str, variables: dict):
        return {
            "data": {
                "store": {
                    "search": {
                        "resources": [
                            {
                                "title": "Galaxy",
                                "msrp": 38000,
                                "upgrades": None,
                            }
                        ]
                    }
                }
            }
        }

    source._post_rsi_graphql = fake_post_graphql

    result = asyncio.run(source._fetch_rsi_pledge_status({"name": "Galaxy"}))

    assert result is not None
    assert result["on_sale"] is False
    assert result["price"] == 380


def test_parse_ship_result_uses_rsi_url_when_wiki_pledge_link_is_missing() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    ship = source._parse_ship_result(
        {
            "game_name": "Aegis Javelin",
            "manufacturer": {"name": "Aegis Dynamics"},
            "msrp": 3000,
        },
        {
            "price": 3000,
            "on_sale": False,
            "pledge_url": "https://robertsspaceindustries.com/pledge/ships/aegis-javelin/Javelin",
        },
    )

    assert ship.pledge is not None
    assert ship.pledge.is_on_sale is False
    assert ship.pledge.pledge_url == "https://robertsspaceindustries.com/pledge/ships/aegis-javelin/Javelin"


def test_search_ships_filters_by_type_size_and_cargo() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._ship_summaries = [
        ShipResult(
            name="Drake Cutlass Black",
            manufacturer="Drake Interplanetary",
            career="Transporter",
            role="Medium Freight",
            vehicle_type="multi",
            size="medium",
            status="flight-ready",
            cargo_capacity=46,
            crew="1-3",
            length=None,
            beam=None,
            height=None,
            description=None,
            pledge=None,
            purchases=[],
            source_url="https://example.test/cutlass",
            source_name="Star Citizen Wiki",
        ),
        ShipResult(
            name="Anvil Arrow",
            manufacturer="Anvil Aerospace",
            career="Combat",
            role="Light Fighter",
            vehicle_type="fighter",
            size="small",
            status="flight-ready",
            cargo_capacity=0,
            crew="1",
            length=None,
            beam=None,
            height=None,
            description=None,
            pledge=None,
            purchases=[],
            source_url="https://example.test/arrow",
            source_name="Star Citizen Wiki",
        ),
    ]

    matches = asyncio.run(
        source.search_ships(
            query="freight",
            manufacturer="drake",
            vehicle_type="multi",
            size="medium",
            role=None,
            status="flight",
            min_cargo=40,
            max_cargo=50,
        )
    )

    assert [ship.name for ship in matches] == ["Drake Cutlass Black"]


def test_ship_facets_collects_dropdown_options() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._ship_summaries = [
        ShipResult(
            name="Drake Cutlass Black",
            manufacturer="Drake Interplanetary",
            career="Transporter",
            role="Medium Freight",
            vehicle_type="multi",
            size="medium",
            status="flight-ready",
            cargo_capacity=46,
            crew="1-3",
            length=None,
            beam=None,
            height=None,
            description=None,
            pledge=None,
            purchases=[],
            source_url="https://example.test/cutlass",
            source_name="Star Citizen Wiki",
        )
    ]

    facets = asyncio.run(source.ship_facets())

    assert facets["manufacturers"] == ["Drake Interplanetary"]
    assert facets["types"] == ["multi"]
    assert facets["sizes"] == ["medium"]
    assert facets["roles"] == ["Transporter / Medium Freight"]
    assert facets["statuses"] == ["flight-ready"]


def test_rsi_ship_search_candidates_strip_manufacturer_prefixes() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)

    assert source._rsi_ship_search_candidates("RSI Galaxy") == ["RSI Galaxy", "Galaxy"]
    assert source._rsi_ship_search_candidates("Anvil Arrow") == ["Anvil Arrow", "Arrow"]


def test_ship_image_prefers_high_resolution_original() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    assert source._ship_image_url({
        "images": [{
            "thumbnail_url": "https://example.test/thumb/600px-ship.webp",
            "original_url": "https://example.test/ship-4k.png",
        }]
    }) == "https://example.test/ship-4k.png"


def test_search_ships_falls_back_to_rsi_store() -> None:
    source = StarCitizenWikiSource.__new__(StarCitizenWikiSource)
    source._ship_summaries = []
    calls = []

    async def fake_post_graphql(query: str, variables: dict):
        calls.append(variables)
        if variables == {"query": {"ships": {"name": "Galaxy"}}}:
            return {
                "data": {
                    "store": {
                        "search": {
                            "resources": [
                                {
                                    "title": "Galaxy",
                                    "url": "/pledge/ships/galaxy/Galaxy",
                                    "msrp": 38000,
                                    "focus": "Modular",
                                    "productionStatus": "in-concept",
                                    "type": "multi",
                                    "manufacturer": {"name": "Roberts Space Industries"},
                                    "media": {
                                        "thumbnail": {
                                            "storeSmall": "https://example.test/galaxy.jpg",
                                        }
                                    },
                                    "upgrades": None,
                                }
                            ]
                        }
                    }
                }
            }
        return {"data": {"store": {"search": {"resources": []}}}}

    source._post_rsi_graphql = fake_post_graphql

    matches = asyncio.run(source.search_ships(query="RSI Galaxy"))

    assert [ship.name for ship in matches] == ["Galaxy"]
    assert matches[0].manufacturer == "Roberts Space Industries"
    assert matches[0].image_url == "https://example.test/galaxy.jpg"
    assert matches[0].pledge is not None
    assert matches[0].pledge.is_on_sale is False
    assert calls == [
        {"query": {"ships": {"name": "RSI Galaxy"}}},
        {"query": {"ships": {"name": "Galaxy"}}},
    ]
