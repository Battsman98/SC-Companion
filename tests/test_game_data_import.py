import json
from pathlib import Path

from scripts import update_game_data_from_p4k as importer


def test_version_label_prefers_matching_launcher_release(tmp_path: Path, monkeypatch) -> None:
    game_dir = tmp_path / "StarCitizen" / "LIVE"
    game_dir.mkdir(parents=True)
    (game_dir / "build_manifest.id").write_text(
        json.dumps({
            "Data": {
                "Branch": "sc-alpha-4.10.0",
                "RequestedP4ChangeNum": "12660092",
            }
        }),
        encoding="utf-8",
    )
    log_dir = tmp_path / "AppData" / "rsilauncher" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "log.log").write_text(
        "[Pipeline] Installing Star Citizen LIVE 4.10.1-live.12660092 at C:\\StarCitizen\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))

    assert importer.version_label(game_dir) == "SC-ALPHA-4.10.1-12660092"


def test_version_label_ignores_launcher_release_for_another_build(tmp_path: Path, monkeypatch) -> None:
    game_dir = tmp_path / "StarCitizen" / "LIVE"
    game_dir.mkdir(parents=True)
    (game_dir / "build_manifest.id").write_text(
        json.dumps({
            "Data": {
                "Branch": "sc-alpha-4.10.0",
                "RequestedP4ChangeNum": "12660092",
            }
        }),
        encoding="utf-8",
    )
    log_dir = tmp_path / "AppData" / "rsilauncher" / "logs"
    log_dir.mkdir(parents=True)
    (log_dir / "log.log").write_text(
        "[Pipeline] Installing Star Citizen LIVE 4.11.0-live.99999999 at C:\\StarCitizen\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))

    assert importer.version_label(game_dir) == "SC-ALPHA-4.10.0-12660092"


def test_crafting_slot_scopes_and_quality_catalog(tmp_path):
    records = tmp_path / "records"
    properties = records / "crafting" / "craftedproperties"
    properties.mkdir(parents=True)
    (properties / "stat.xml").write_text(
        '<CraftingGameplayPropertyDef.Test __ref="stat" propertyName="@stat"/>',
        encoding="utf-8",
    )
    bp_dir = records / "crafting" / "blueprints" / "crafting"
    bp_dir.mkdir(parents=True)
    (bp_dir / "example.xml").write_text("""
        <Blueprint __ref="bp"><CraftingRecipe>
          <CraftingCost_Select>
            <options>
              <CraftingCost_Select>
                <nameInfo debugName="FRAME"/>
                <context><CraftingCostContext_ResultGameplayPropertyModifiers>
                  <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="stat">
                    <valueRanges>
                      <CraftingGameplayPropertyModifierValueRange_Linear
                        startQuality="0" endQuality="500" modifierAtStart="0.8" modifierAtEnd="1"/>
                      <CraftingGameplayPropertyModifierValueRange_Linear
                        startQuality="501" endQuality="1000" modifierAtStart="1" modifierAtEnd="1.2"/>
                    </valueRanges>
                  </CraftingGameplayPropertyModifierCommon>
                </CraftingCostContext_ResultGameplayPropertyModifiers></context>
                <options><CraftingCost_Resource resource="mat" minQuality="1">
                  <quantity><SStandardCargoUnit standardCargoUnits="0.25"/></quantity>
                </CraftingCost_Resource></options>
              </CraftingCost_Select>
              <CraftingCost_Select>
                <nameInfo debugName="CORE"/>
                <options><CraftingCost_Item entityClass="item" quantity="4" minQuality="27"/></options>
              </CraftingCost_Select>
            </options>
          </CraftingCost_Select>
        </CraftingRecipe></Blueprint>
        """, encoding="utf-8")
    items, _ = importer.parse_blueprints(records, {"stat": "Integrity"}, "TEST-5")
    frame, core = items[0]["ingredients"]
    assert frame["slot"] == "Frame"
    assert frame["quantity_scu"] == 0.25
    assert frame["options"][0]["min_quality"] == 1
    assert [row["modifier_at_max"] for row in frame["quality_effects"]] == [1, 1.2]
    assert core["slot"] == "Core"
    assert core["quantity_scu"] == 4
    assert core["options"][0] == {"unit": "item", "min_quality": 27}
    assert core["quality_effects"] == []
    catalog = importer.build_quality_catalog(items, "TEST-5")
    assert catalog["catalog_version"] == "TEST-5"
    assert catalog["recipes"]["example"][1] is None
    assert catalog["profiles"][catalog["recipes"]["example"][0]["profile"]] == frame["quality_effects"]


def test_inventory_builder_uses_same_localization_and_build(tmp_path):
    from tools.build_p4k_inventory_snapshot import build_inventory_snapshot
    records = tmp_path / "entities" / "scitem"
    records.mkdir(parents=True)
    (records / "component.xml").write_text(
        '<Entity><Localization Name="@example"/><AttachDef Type="Cooler" SubType="UNDEFINED" Size="2"/></Entity>',
        encoding="utf-8",
    )
    snapshot = build_inventory_snapshot(tmp_path, {"example": "Example Cooler"}, "TEST-5", 123)
    assert snapshot["source"]["version"] == "TEST-5"
    assert snapshot["source"]["p4_change"] == 123
    assert snapshot["items"][0]["name"] == "Example Cooler"
    assert snapshot["items"][0]["aliases"] == ["component", "item_Namecomponent"]
