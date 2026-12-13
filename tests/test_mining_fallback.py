import asyncio
from unittest.mock import AsyncMock

from src.sources.uex import UEXSource


def fallback_source() -> UEXSource:
    source = UEXSource.__new__(UEXSource)
    source._mining_fallbacks = None
    source._find_mining_material = AsyncMock(
        return_value={"name": "Gold (Ore)", "code": "GOLD"}
    )
    source._fetch_mining_location_result = AsyncMock(return_value=None)
    return source


def test_exact_mining_lookup_rejects_partial_names_but_accepts_ore_and_aliases() -> None:
    source = UEXSource.__new__(UEXSource)
    gold = {"name": "Gold (Ore)", "code": "GOLD"}
    quantainium = {"name": "Quantainium (Ore)", "code": "QUAN"}
    ice = {"name": "Ice", "code": "ICEW"}
    source._get_mining_materials = AsyncMock(return_value=[gold, quantainium, ice])

    assert asyncio.run(source._find_mining_material("Gol")) == gold
    assert asyncio.run(source._find_mining_material("Gol", exact=True)) is None
    assert asyncio.run(source._find_mining_material("Gold (Raw)", exact=True)) == gold
    assert asyncio.run(source._find_mining_material("Quantanium", exact=True)) == quantainium
    assert asyncio.run(source._find_mining_material("Pressurized Ice", exact=True)) == ice


def test_mining_lookup_uses_bundled_fallback_when_live_locations_fail() -> None:
    result = asyncio.run(fallback_source().lookup_mining_material("gold"))

    assert result is not None
    assert result.material_name == "Gold"
    assert result.code == "GOLD"
    assert "Stanton" in result.systems
    assert "Pyro" in result.systems
    assert "ARC-L5" in result.lagrange_points
    assert "Terminus" in result.planets


def test_mining_fallback_applies_system_and_location_filters() -> None:
    result = asyncio.run(
        fallback_source().lookup_mining_material("gold", system="Pyro", planet="Terminus")
    )

    assert result is not None
    assert result.systems == ["Pyro"]
    assert result.planets == ["Terminus"]
    assert result.lagrange_points == []
    assert len(result.location_groups or []) == 1
    assert result.location_groups[0].system == "Pyro"


def test_ice_fallback_includes_canonical_signature() -> None:
    source = fallback_source()
    source._find_mining_material = AsyncMock(
        return_value={"name": "Ice (Raw)", "code": "ICEW"}
    )

    result = asyncio.run(source.lookup_mining_material("ice"))

    assert result is not None
    assert result.material_name == "Ice"
    assert result.rock_signatures == [4300]
