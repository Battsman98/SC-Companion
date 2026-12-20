import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

import discord

from src.bot import (
    BlueprintDetailView,
    GameAssistBot,
    _blueprint_mining_embeds,
    _blueprint_stat_ingredients,
    build_blueprint_embed,
    _blueprint_mission_page_count,
    _blueprint_result_label,
    _exact_choice_match,
    add_community_mining_location,
    apply_community_mining_locations,
    build_multi_mining_signature_embed,
    _format_blueprint_missions,
    _format_blueprint_quality_calculation,
    _parse_blueprint_qualities,
    _format_mining_location_page,
    _mining_multi_search_terms,
    _mining_space_search_terms,
    _mining_location_page_count,
    _mining_result_for_system,
    _format_rock_signatures,
    build_mining_embed,
    mining_command,
)
from src.cache import SQLiteCache
from src.sources.base import (
    BlueprintIngredient, BlueprintMission, BlueprintQualityEffect, BlueprintResult,
    MiningLocationResult, MiningSystemLocations,
)


def test_blueprint_quality_input_parses_shared_and_per_material_values() -> None:
    assert _parse_blueprint_qualities("750") == {"*": 750}
    assert _parse_blueprint_qualities("Titanium=750, Gold=800") == {
        "titanium": 750,
        "gold": 800,
    }


def test_blueprint_quality_calculation_includes_amount_and_modifier() -> None:
    ingredient = BlueprintIngredient(
        name="Titanium", quantity=0.64, unit="SCU", slot="Reinforced Frame",
        quality_effects=[BlueprintQualityEffect(
            stat="Integrity", quality_min=0, quality_max=1000,
            modifier_at_min=0.9, modifier_at_max=1.1,
        )],
    )
    text = _format_blueprint_quality_calculation([ingredient], {"titanium": 750})
    assert "Titanium - 0.64 SCU - Q750" in text
    assert "Integrity: x1.050 (+5.0%)" in text


class FakeMiningSources:
    def __init__(self, results: dict[str, MiningLocationResult]) -> None:
        self.results = results

    async def lookup_mining_material(
        self,
        material: str,
        system: str | None = None,
        planet: str | None = None,
    ) -> MiningLocationResult | None:
        del system, planet
        return self.results.get(material.lower())


def test_format_rock_signatures_shows_clusters_to_six() -> None:
    text = _format_rock_signatures([3185])

    assert text == "3,185: 1x 3,185 | 2x 6,370 | 3x 9,555 | 4x 12,740 | 5x 15,925 | 6x 19,110"


def test_mining_multi_search_terms_accept_simple_separators() -> None:
    assert _mining_multi_search_terms("gold, borase + bexalite") == ["gold", "borase", "bexalite"]
    assert _mining_space_search_terms("gold borase") == ["gold", "borase"]


def test_build_multi_mining_signature_embed_shows_shared_signatures_only() -> None:
    gold = MiningLocationResult(
        material_name="Gold",
        code="GOLD",
        kind=None,
        refined_sell_price=None,
        raw_sell_price=None,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=[],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/commodity/gold-ore/",
        source_name="UEX",
        rock_signatures=[3200, 3570, 3585, 3600],
        location_groups=[],
    )
    borase = MiningLocationResult(
        material_name="Borase",
        code="BORA",
        kind=None,
        refined_sell_price=None,
        raw_sell_price=None,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=[],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/commodity/borase-ore/",
        source_name="UEX",
        rock_signatures=[3570, 3585, 3600],
        location_groups=[],
    )

    embed = asyncio.run(
        build_multi_mining_signature_embed(
            FakeMiningSources({"gold": gold, "borase": borase}),
            "gold, borase",
            ["gold", "borase"],
        )
    )

    assert embed.title == "Mining Signature Match"
    assert "Materials: Gold, Borase" in embed.description
    assert "https://sccompanion.org/#tool=mining&material=gold%2C+borase" in embed.fields[-1].value
    assert "3,570:" in embed.fields[0].value
    assert "3,585:" in embed.fields[0].value
    assert "3,600:" in embed.fields[0].value
    assert "3,200:" not in embed.fields[0].value


def test_build_mining_embed_groups_locations_and_omits_kind() -> None:
    result = MiningLocationResult(
        material_name="Borase",
        code="BORA",
        kind="Metal",
        refined_sell_price=None,
        raw_sell_price=None,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=["Pyro", "Stanton"],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/commodity/borase-ore/",
        source_name="UEX",
        rock_signatures=[3570],
        location_groups=[
            MiningSystemLocations(
                system="Stanton",
                lagrange_points=["HUR-L1"],
                planets=[],
                moons=[],
                points_of_interest=[],
            ),
            MiningSystemLocations(
                system="Pyro",
                lagrange_points=[],
                planets=["Bloom"],
                moons=["Fuego"],
                points_of_interest=["Pyro Clusters"],
            ),
        ],
    )

    embed = build_mining_embed(result, "Stanton", "HUR-L1", material="3570")
    locations = _format_mining_location_page(result)

    assert "Code: BORA" in embed.description
    assert "Rock Signatures:\n3,570:" in embed.description
    assert "Kind" not in embed.description
    assert "https://sccompanion.org/#tool=mining&material=3570&system=Stanton&planet=HUR-L1" in embed.description
    assert embed.url == result.source_url
    assert "**Stanton**" in locations
    assert "Lagrange Points: HUR-L1" in locations
    assert "**Pyro**" in locations
    assert "Planets: Bloom" in locations
    assert len(embed.fields) == 1
    assert embed.fields[0].name == "Mining Locations"
    assert _mining_location_page_count(result) == 1


def test_mining_embed_prompts_system_filter_for_long_results() -> None:
    result = MiningLocationResult(
        material_name="Iron",
        code="IRONO",
        kind=None,
        refined_sell_price=None,
        raw_sell_price=1000,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=["Stanton", "Pyro", "Nyx"],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/commodity/iron-ore/",
        source_name="UEX",
        rock_signatures=[4270],
        location_groups=[
            MiningSystemLocations(
                system=f"System {index}",
                lagrange_points=[],
                planets=[f"Planet {index}"],
                moons=[],
                points_of_interest=[],
            )
            for index in range(13)
        ],
    )

    embed = build_mining_embed(result)

    assert _mining_location_page_count(result) > 1
    assert "Tip: Use the system selector or optional `system` field to narrow results." in embed.description


def test_mining_prioritizes_celestial_locations_without_hiding_later_systems() -> None:
    pyro_sites = [f"Pyro-Site-{index:03d}" for index in range(102)]
    stanton_sites = [f"Stanton-Site-{index:03d}" for index in range(50)]
    result = MiningLocationResult(
        material_name="Copper",
        code="COPP",
        kind=None,
        refined_sell_price=None,
        raw_sell_price=None,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=["Pyro", "Stanton", "Nyx"],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/",
        source_name="UEX",
        location_groups=[
            MiningSystemLocations("Pyro", [], ["Monox"], ["Ignis"], pyro_sites),
            MiningSystemLocations(
                "Stanton", ["ARC L3", "ARC L5", "CRU L1", "CRU L2"], ["Hurston"], ["Arial"], stanton_sites,
            ),
            MiningSystemLocations("Nyx", [], [], [], ["Nyx-Site-001", "Nyx-Site-002", "Nyx-Site-003", "Nyx-Site-004"]),
        ],
    )

    embed = build_mining_embed(result)
    locations = embed.fields[0].value

    assert _mining_location_page_count(result) == 1
    assert "View on SC Companion" in embed.description
    assert "**Pyro**\nPlanets: Monox\nMoons: Ignis" in locations
    assert "**Stanton**\nPlanets: Hurston\nMoons: Arial" in locations
    assert "Lagrange Points: ARC L3, ARC L5, CRU L1 (+1 more on the website)" in locations
    assert "CRU L2" not in locations
    assert all(site not in locations for site in [*pyro_sites, *stanton_sites])
    assert "Points of Interest: Nyx-Site-001, Nyx-Site-002, Nyx-Site-003 (+1 more on the website)" in locations


def test_mining_result_for_system_keeps_selected_group_only() -> None:
    result = MiningLocationResult(
        material_name="Iron",
        code="IRONO",
        kind=None,
        refined_sell_price=None,
        raw_sell_price=1000,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=["Stanton", "Nyx"],
        lagrange_points=[],
        planets=[],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/mining/locations/commodity/iron-ore/",
        source_name="UEX",
        rock_signatures=[4270],
        location_groups=[
            MiningSystemLocations(
                system="Stanton",
                lagrange_points=["ARC-L3"],
                planets=[],
                moons=[],
                points_of_interest=[],
            ),
            MiningSystemLocations(
                system="Nyx",
                lagrange_points=[],
                planets=[],
                moons=[],
                points_of_interest=["Glaciem Ring", "Keeger Belt"],
            ),
        ],
    )

    filtered = _mining_result_for_system(result, "Nyx")

    assert filtered.systems == ["Nyx"]
    assert filtered.lagrange_points == []
    assert filtered.points_of_interest == ["Glaciem Ring", "Keeger Belt"]
    assert [group.system for group in filtered.location_groups] == ["Nyx"]


def test_community_mining_locations_merge_into_grouped_output(tmp_path) -> None:
    async def run() -> str:
        cache = await SQLiteCache.create(str(tmp_path / "cache.sqlite"))
        result = MiningLocationResult(
            material_name="Borase",
            code="BORA",
            kind=None,
            refined_sell_price=None,
            raw_sell_price=None,
            is_harvestable=False,
            is_volatile_qt=False,
            is_volatile_time=False,
            is_explosive=False,
            systems=["Stanton"],
            lagrange_points=[],
            planets=[],
            moons=[],
            points_of_interest=[],
            source_url="https://uexcorp.space/mining/locations/commodity/borase-ore/",
            source_name="UEX",
            rock_signatures=[3570],
            location_groups=[
                MiningSystemLocations(
                    system="Stanton",
                    lagrange_points=[],
                    planets=[],
                    moons=[],
                    points_of_interest=[],
                )
            ],
        )
        await add_community_mining_location(
            cache,
            {
                "material": "Borase",
                "system": "Stanton",
                "location_type": "moons",
                "location": "Aberdeen",
                "reported_by": "Tester",
            },
        )
        merged = await apply_community_mining_locations(cache, result)
        await cache.close()
        return _format_mining_location_page(merged)

    text = asyncio.run(run())

    assert "**Stanton**" in text
    assert "Moons: Aberdeen (Community)" in text


def test_format_blueprint_missions_uses_simple_ordered_fields() -> None:
    text = _format_blueprint_missions(
        [
            BlueprintMission(
                name="Adagio Holdings in Need of Salvagers",
                contractor="Adagio Holdings",
                mission_type="Salvage",
                locations="Stanton",
                min_standing_name="Jr. Contractor",
                min_standing_reputation=800,
                drop_chance=1,
            )
        ]
    )

    assert text == (
        "- Contractor: Adagio Holdings | Minimum Rep: Jr. Contractor (800 rep) | Drop Rate: 100%\n"
        "  - Adagio Holdings in Need of Salvagers"
    )


def test_format_blueprint_missions_groups_shared_reward_paths() -> None:
    text = _format_blueprint_missions(
        [
            BlueprintMission(
                name="Rank - Cargo Haul",
                contractor="Covalex Independent Contractors",
                mission_type="Hauling - Interstellar",
                locations="Stanton",
                min_standing_name="Master",
                min_standing_reputation=237750,
                drop_chance=1,
            ),
            BlueprintMission(
                name="Rank - Direct Cargo Haul",
                contractor="Covalex Independent Contractors",
                mission_type="Hauling - Interstellar",
                locations="Stanton",
                min_standing_name="Master",
                min_standing_reputation=237750,
                drop_chance=1,
            ),
        ]
    )

    assert text == (
        "- Contractor: Covalex Independent Contractors | Minimum Rep: Master (237,750 rep) | Drop Rate: 100%\n"
        "  - Rank - Cargo Haul\n"
        "  - Rank - Direct Cargo Haul"
    )
    assert "Rank - Cargo Haul" in text
    assert "Rank - Direct Cargo Haul" in text


def test_format_blueprint_missions_keeps_lowest_rep_for_same_contractor_drop() -> None:
    text = _format_blueprint_missions(
        [
            BlueprintMission(
                name="Senior Cargo Haul",
                contractor="Covalex Independent Contractors",
                mission_type="Hauling - Interstellar",
                locations="Stanton",
                min_standing_name="Master",
                min_standing_reputation=237750,
                drop_chance=1,
            ),
            BlueprintMission(
                name="Junior Cargo Haul",
                contractor="Covalex Independent Contractors",
                mission_type="Hauling - Interstellar",
                locations="Stanton",
                min_standing_name="Junior",
                min_standing_reputation=800,
                drop_chance=1,
            ),
        ]
    )

    assert "Minimum Rep: Junior (800 rep)" in text
    assert "Minimum Rep: Master" not in text
    assert "Senior Cargo Haul" in text
    assert "Junior Cargo Haul" in text


def test_format_blueprint_missions_pages_after_25_lines() -> None:
    missions = [
        BlueprintMission(
            name=f"Mission {index}",
            contractor=f"Contractor {index}",
            mission_type="Hauling",
            locations="Stanton",
            min_standing_name="Neutral",
            min_standing_reputation=0,
            drop_chance=1,
        )
        for index in range(13)
    ]

    assert _blueprint_mission_page_count(missions) == 2
    assert "Mission 0" in _format_blueprint_missions(missions, page=1)
    assert "Mission 12" not in _format_blueprint_missions(missions, page=1)
    assert "Mission 12" in _format_blueprint_missions(missions, page=2)


def test_blueprint_result_label_includes_component_size() -> None:
    result = BlueprintResult(
        name="Atlas",
        category="Quantum Drive",
        craft_time_seconds=None,
        tiers=None,
        version=None,
        ingredients=[],
        missions=[],
        source_name="SC Craft Tools",
        source_url="https://sc-craft.tools",
        component_size="Size 1",
    )

    assert _blueprint_result_label(result) == "Quantum Drive | Size 1"


def test_exact_choice_match_requires_full_normalized_match() -> None:
    assert _exact_choice_match("iron", ["Iron"]) == "Iron"
    assert _exact_choice_match("iron", ["Chiron Arms"]) is None


def _formatting_quality_catalog(blueprint: BlueprintResult, slots_and_stats: list[tuple[str, str]]) -> dict:
    """Synthetic fixed test data; never depend on the deployed game build."""
    assert len(blueprint.ingredients) == len(slots_and_stats)
    return {
        "catalog_version": blueprint.version,
        "profiles": [[{
            "stat": stat, "quality_min": 0, "quality_max": 1000,
            "modifier_at_min": 0.9, "modifier_at_max": 1.1,
            "effect_type": "multiplicative",
        }] for _, stat in slots_and_stats],
        "recipes": {blueprint.blueprint_id: [{
            "name": ingredient.name, "quantity": ingredient.quantity,
            "slot": slot, "min_quality": 1, "profile": index,
        } for index, (ingredient, (slot, _)) in enumerate(zip(blueprint.ingredients, slots_and_stats))]},
    }


def test_blueprint_search_shows_the_stat_each_cooler_material_changes() -> None:
    blueprint = BlueprintResult(
        name="Glacier",
        category="Cooler",
        craft_time_seconds=660,
        tiers=1,
        version="TEST-CRAFTING-BUILD",
        ingredients=[
            BlueprintIngredient("Stileron", 0.16, "SCU", None),
            BlueprintIngredient("Pressurized Ice", 0.16, "SCU", None),
            BlueprintIngredient("Borase", 0.1, "SCU", None),
        ],
        missions=[],
        source_name="",
        source_url="",
        blueprint_id="bp_craft_cool_aegs_s01_glacier_scitem",
    )

    catalog = _formatting_quality_catalog(blueprint, [
        ("Shell", "Integrity"), ("Coolant", "Coolant Rating"), ("Pump Impeller", "Coolant Rating"),
    ])
    with patch("src.bot._blueprint_stat_catalog", return_value=catalog):
        embed = build_blueprint_embed(blueprint, quality_values={"*": 750})
    materials, calculation = [field.value for field in embed.fields[:2]]
    assert "**Stileron**: 0.16 SCU (Shell)\n  ↳ **Integrity**" in materials
    assert "**Borase**: 0.10 SCU (Pump Impeller)\n  ↳ **Coolant Rating**" in materials
    assert calculation.count("Coolant Rating:") == 2

    with patch("src.bot._blueprint_stat_catalog", return_value=catalog):
        wrong_version = replace(blueprint, version="DIFFERENT-BUILD")
        assert _blueprint_stat_ingredients(wrong_version) == wrong_version.ingredients
        direct = replace(wrong_version, ingredients=[
            replace(wrong_version.ingredients[0], slot="Direct Slot", quality_effects=[
                BlueprintQualityEffect("Current stat", 0, 1000, 0.8, 1.2, "multiplicative"),
            ]),
        ])
        assert _blueprint_stat_ingredients(direct) == direct.ingredients
        direct_embed = build_blueprint_embed(direct, quality_values={"*": 750})
    assert "Current stat" in direct_embed.fields[0].value
    assert "Integrity" not in direct_embed.fields[0].value


def test_blueprint_material_button_and_mining_report_work_without_missions(tmp_path) -> None:
    blueprint = BlueprintResult(
        name="NDB-30 Repeater",
        category=None,
        craft_time_seconds=1680,
        tiers=1,
        version="TEST-CRAFTING-BUILD",
        ingredients=[
            BlueprintIngredient("Titanium", 1.16, "SCU", None),
            BlueprintIngredient("Gold", 0.4, "SCU", None),
            BlueprintIngredient("Lindinium", 0.23, "SCU", None),
        ],
        missions=[],
        source_name="",
        source_url="",
        blueprint_id="bp_craft_mxox_neutronrepeater_s3",
    )
    gold = MiningLocationResult(
        material_name="Gold",
        code="GOLD",
        kind="Metal",
        refined_sell_price=None,
        raw_sell_price=None,
        is_harvestable=False,
        is_volatile_qt=False,
        is_volatile_time=False,
        is_explosive=False,
        systems=["Stanton"],
        lagrange_points=[],
        planets=["Hurston"],
        moons=[],
        points_of_interest=[],
        source_url="https://uexcorp.space/",
        source_name="UEX",
        rock_signatures=[3200],
    )

    async def check() -> None:
        lookup = AsyncMock(side_effect=[None, gold, None])
        cache = await SQLiteCache.create(str(tmp_path / "blueprint-mining.db"))
        bot = SimpleNamespace(sources=SimpleNamespace(lookup_mining_material=lookup), cache=cache)
        try:
            view = BlueprintDetailView(blueprint)
            assert [item.label for item in view.children] == ["Show Material Info"]
            catalog = _formatting_quality_catalog(blueprint, [
                ("Reinforced Frame", "Integrity"), ("Wiring", "Impact Force"), ("Core", "Impact Force"),
            ])
            with patch("src.bot._blueprint_stat_catalog", return_value=catalog):
                summary, mining = await _blueprint_mining_embeds(bot, blueprint)
        finally:
            await cache.close()

        assert lookup.await_args_list == [
            call("Titanium", exact=True), call("Gold", exact=True), call("Lindinium", exact=True),
        ]
        assert "**Titanium**: 1.16 SCU (Reinforced Frame)\n  ↳ **Integrity**" in summary.fields[0].value
        assert "**Gold**: 0.40 SCU (Wiring)\n  ↳ **Impact Force**" in summary.fields[0].value
        assert summary.fields[1].value == "Titanium\nLindinium"
        assert "3,200" in mining.description
        assert "Hurston" in mining.fields[0].value

    asyncio.run(check())


def test_blueprint_and_mining_both_send_private_embeds_within_message_limits() -> None:
    blueprint = BlueprintResult(
        name="Helix II Mining Laser",
        category=None,
        craft_time_seconds=None,
        tiers=None,
        version=None,
        ingredients=[],
        missions=[],
        source_name="",
        source_url="",
    )
    embeds = [discord.Embed(description="x" * 3100) for _ in range(2)]
    embeds.extend(discord.Embed(title=f"Mining result {index}") for index in range(10))

    async def check() -> None:
        bot = Mock(spec=GameAssistBot)
        bot.command_limiter = SimpleNamespace(allow=Mock(return_value=(True, 0)))
        bot.cache = SimpleNamespace(guild_bot_settings=AsyncMock(return_value={
            "modules": {"mining_tools": {"enabled": True, "channel_id": 300}},
        }))
        bot.sources = SimpleNamespace(lookup_blueprints=AsyncMock(return_value=[blueprint]))
        blueprint_interaction = SimpleNamespace(
            client=bot,
            guild_id=100,
            channel_id=250,
            user=SimpleNamespace(id=200),
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        mining_interaction = SimpleNamespace(
            client=bot,
            channel_id=300,
            response=SimpleNamespace(defer=AsyncMock()),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        view = BlueprintDetailView(blueprint)
        with patch("src.bot._blueprint_mining_embeds", new_callable=AsyncMock, return_value=embeds) as report:
            await view.show_material_info.callback(blueprint_interaction)
            await mining_command.callback(mining_interaction, blueprint=blueprint.name)

        assert report.await_args_list == [call(bot, blueprint), call(bot, blueprint)]
        bot.sources.lookup_blueprints.assert_awaited_once_with(query=blueprint.name, limit=25)
        for interaction in (blueprint_interaction, mining_interaction):
            interaction.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            batches = []
            for reply in interaction.followup.send.await_args_list:
                assert reply.kwargs["ephemeral"] is True
                batch = reply.kwargs["embeds"]
                assert 1 <= len(batch) <= 10
                assert sum(map(len, batch)) <= 6000
                batches.extend(batch)
            assert batches == embeds

    asyncio.run(check())
