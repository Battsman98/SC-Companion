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


def test_integer_additive_quality_range():
    import xml.etree.ElementTree as ET
    root = ET.fromstring("""
      <CraftingRecipe><CraftingCost_Select>
        <context><CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="power">
          <valueRanges><CraftingGameplayPropertyModifierValueRange_LinearIntegerAdditive
            startQuality="900" endQuality="1000" additiveModifierAtStart="2" additiveModifierAtEnd="2"/>
          </valueRanges></CraftingGameplayPropertyModifierCommon></context>
        <options><CraftingCost_Resource resource="test"/></options>
      </CraftingCost_Select></CraftingRecipe>
    """)
    _, effects = importer.crafting_ingredient_details(next(root.iter("CraftingCost_Resource")),
        importer.parent_map(root), {"power": "Example pips"}, {})
    assert effects == [{"quality_min": 900, "quality_max": 1000, "modifier_at_min": 2,
        "modifier_at_max": 2, "stat": "Example pips", "effect_type": "additive"}]


def test_build_wikelo_from_template_override_and_reputation(tmp_path):
    from scripts.build_wikelo_from_p4k import build_wikelo_snapshot

    def write(path, xml):
        p = tmp_path / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(xml, encoding="utf-8")

    ref_a = "11111111-1111-1111-1111-111111111111"
    ref_b = "22222222-2222-2222-2222-222222222222"
    ref_c = "33333333-3333-3333-3333-333333333333"
    write("contracts/contracttemplates/template.xml", f"""
       <ContractTemplate __ref="template"><haulingOrders>
       <HaulingOrder_EntityClass entityClass="{ref_a}" minAmount="2" maxAmount="0"/>
       <HaulingOrder_Property/>
       </haulingOrders></ContractTemplate>""")
    write("contracts/contractgenerator/thecollector.xml", f"""
      <ContractGenerator><generators><Handler><contracts>
      <Contract id="id" template="template" notForRelease="0" debugName="Trade">
      <paramOverrides><ContractStringParam param="Title" value="@trade"/>
        <HaulingOrderContent_EntityClass entityClass="{ref_a}" minAmount="2" maxAmount="0"/>
        <HaulingOrderContent_EntityClass entityClass="{ref_b}" minAmount="3" maxAmount="5"/>
      </paramOverrides>
      <ContractPrerequisite_Reputation scope="scope" minStanding="rank"/>
      <contractResults>
        <ContractResult_Item entityClass="{ref_c}" amount="1"><missionResults><Bool value="1"/></missionResults></ContractResult_Item>
        <ContractResult_Item entityClass="{ref_c}" amount="99"><missionResults><Bool value="0"/></missionResults></ContractResult_Item>
        <ContractResult_LegacyReputation><missionResults><Bool value="1"/></missionResults>
           <contractResultReputationAmounts reputationScope="scope" reward="rep"/>
        </ContractResult_LegacyReputation>
      </contractResults></Contract></contracts></Handler></generators></ContractGenerator>""")
    for ref, label in ((ref_a, "Example A"), (ref_b, "Example B"), (ref_c, "Example C")):
        write(f"entities/scitem/{ref}.xml", f'<Entity __ref="{ref}"><Localization Name="{label}"/></Entity>')
    write("reputation/scopes/scope.xml", '<Scope __ref="scope" scopeName="Wikelo"><standingMap initialReputation="0"/></Scope>')
    write("reputation/standings/rank.xml", '<Standing __ref="rank" displayName="Example Rank" minReputation="340"/>')
    write("reputation/rewards/rep.xml", '<Reward __ref="rep" reputationAmount="25"/>')
    result = build_wikelo_snapshot(tmp_path, {"trade": "Example Trade"}, "TEST", {})
    mission = result["missions"][0]
    assert mission["name"] == "Example Trade"
    assert mission["requirements"] == [{"name":"Example A","quantity":2,"unit":"item"},
        {"name":"Example B","quantity":3,"unit":"item","max_quantity":5}]
    assert mission["rewards"] == [{"name":"Example C","quantity":1,"unit":"item"}]
    assert mission["reputation_required"] == 340
    assert mission["reputation_reward"] == 25
    assert result["unresolved_references"] == {}


def test_game_catalog_status_reports_mixed_versions(tmp_path):
    from src.sources.game_data_status import game_data_catalog_status
    payloads = {
        "blueprints_snapshot.json": {"source": {"version":"TEST"}, "items":[{}], "missions":[{}]},
        "blueprint_quality_effects.json": {"catalog_version":"TEST", "recipes":{"x":[]}},
        "p4k_inventory_snapshot.json": {"source":{"version":"TEST"}, "items":[{}]},
        "wikelo_missions_snapshot.json": {"source":{"version":"OLD"}, "missions":[{}]},
    }
    for filename, data in payloads.items():
        (tmp_path / filename).write_text(json.dumps(data), encoding="utf-8")
    status = game_data_catalog_status(tmp_path)
    assert status["state"] == "mixed"
    assert status["catalogs"]["wikelo"]["version"] == "OLD"
    payloads["wikelo_missions_snapshot.json"]["source"]["version"] = "TEST"
    (tmp_path / "wikelo_missions_snapshot.json").write_text(json.dumps(payloads["wikelo_missions_snapshot.json"]), encoding="utf-8")
    assert game_data_catalog_status(tmp_path)["state"] == "ready"


def test_nested_value_range_wrappers_and_unquantified_stat():
    import xml.etree.ElementTree as ET
    root = ET.fromstring("""
      <CraftingRecipe><CraftingCost_Select><context>
        <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="unknown">
          <valueRanges><valueRanges /></valueRanges>
        </CraftingGameplayPropertyModifierCommon>
        <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="known">
          <valueRanges><valueRanges>
            <CraftingGameplayPropertyModifierValueRange_Linear
              startQuality="0" endQuality="1000" modifierAtStart="0.9" modifierAtEnd="1.1"/>
          </valueRanges></valueRanges>
        </CraftingGameplayPropertyModifierCommon>
      </context><options><CraftingCost_Resource resource="test"/></options>
      </CraftingCost_Select></CraftingRecipe>
    """)
    _, effects = importer.crafting_ingredient_details(next(root.iter("CraftingCost_Resource")),
        importer.parent_map(root), {"unknown": "Unspecified", "known": "Specified"}, {})
    assert effects == [
        {"stat": "Unspecified", "quality_min": 0, "quality_max": 1000,
         "modifier_at_min": 0, "modifier_at_max": 0, "effect_type": "unquantified"},
        {"stat": "Specified", "quality_min": 0, "quality_max": 1000,
         "modifier_at_min": 0.9, "modifier_at_max": 1.1, "effect_type": "multiplicative"},
    ]


def test_unknown_range_leaf_is_rejected():
    import xml.etree.ElementTree as ET
    root = ET.fromstring("""
      <CraftingRecipe><CraftingCost_Select><context>
        <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="test">
          <valueRanges><valueRanges><UnknownNewCurve /></valueRanges></valueRanges>
        </CraftingGameplayPropertyModifierCommon>
      </context><options><CraftingCost_Resource resource="test"/></options>
      </CraftingCost_Select></CraftingRecipe>
    """)
    try:
        importer.crafting_ingredient_details(next(root.iter("CraftingCost_Resource")),
            importer.parent_map(root), {"test": "Test"}, {})
    except ValueError as error:
        assert "UnknownNewCurve" in str(error)
    else:
        raise AssertionError("Unknown numeric curve was silently ignored")


def test_unforge_decoder_failure_preserves_unquantified_stat_and_catalog_warning():
    import xml.etree.ElementTree as ET
    root = ET.fromstring("""
      <CraftingRecipe><CraftingCost_Select><context>
        <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="test">
          <valueRanges><valueRanges value="Error reading array property valueRanges of type varStrongPointer: System.IndexOutOfRangeException: Index was outside the bounds of the array."/></valueRanges>
        </CraftingGameplayPropertyModifierCommon>
      </context><options><CraftingCost_Resource resource="test"/></options>
      </CraftingCost_Select></CraftingRecipe>
    """)
    unavailable = []
    _, effects = importer.crafting_ingredient_details(next(root.iter("CraftingCost_Resource")),
            importer.parent_map(root), {"test": "Example stat"}, {}, unavailable)
    assert unavailable == ["Example stat"]
    assert len(effects) == 1 and effects[0]["effect_type"] == "unquantified"
    catalog = importer.build_quality_catalog([{
        "blueprint_id": "example", "ingredients": [{
            "name": "Example", "quantity_scu": 1, "slot": "Example",
            "options": [{"min_quality": 1}], "quality_effects": effects,
            "quality_unavailable_stats": unavailable,
        }],
    }], "TEST")
    assert catalog["unavailable_numeric_ranges"]["blueprint_count"] == 1
    assert catalog["unavailable_numeric_ranges"]["recipes"] == {"example": ["Example stat"]}


def test_other_unforge_errors_still_fail():
    import xml.etree.ElementTree as ET
    root = ET.fromstring("""
      <CraftingRecipe><CraftingCost_Select><context>
        <CraftingGameplayPropertyModifierCommon gameplayPropertyRecord="test">
          <valueRanges><valueRanges value="Error reading unknown array"/></valueRanges>
        </CraftingGameplayPropertyModifierCommon>
      </context><options><CraftingCost_Resource resource="test"/></options>
      </CraftingCost_Select></CraftingRecipe>
    """)
    try:
        importer.crafting_ingredient_details(next(root.iter("CraftingCost_Resource")),
            importer.parent_map(root), {"test": "Test"}, {})
    except ValueError as error:
        assert "Unsupported crafting range list" in str(error)
    else:
        raise AssertionError("Unexpected decoder failure was ignored")
