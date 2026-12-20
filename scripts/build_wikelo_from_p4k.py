"""Resolve the Collector's contract generator from local DataForge records."""
from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET
from collections import defaultdict

from scripts.update_game_data_from_p4k import (
    ZERO_UUID, contract_text, localized, number, resolve_material_names, root_of, tracked, xml_files,
)


def index_records(records: Path, families: tuple[str, ...]) -> dict[str, ET.Element]:
    result = {}
    for family in families:
        for path in sorted(xml_files(records / family)):
            root = root_of(path)
            if root is not None and root.get("__ref"):
                result[root.get("__ref")] = root
    return result


def successful(result: ET.Element) -> bool:
    outcomes = result.findall("missionResults/Bool")
    return bool(outcomes and outcomes[0].get("value") == "1")


def positive(value: str | None, context: str) -> int | float:
    amount = number(value)
    if amount is None or amount <= 0:
        raise ValueError(f"Missing or invalid Wikelo quantity: {context}")
    return amount


def item_names(records: Path, loc: dict[str, str], wanted: set[str]) -> dict[str, str]:
    names = {}
    paths = [path for family in ("entities/scitem", "entities/spaceships", "entities/groundvehicles", "actor/actors")
             for path in xml_files(records / family)]
    # Read only the XML header for non-matching records.
    import re
    pattern = re.compile(rb'\b__ref="([0-9a-fA-F-]{36})"')
    for path in tracked(paths, "Resolving Wikelo item and vehicle names"):
        with path.open("rb") as handle:
            match = pattern.search(handle.read(8192))
        if not match:
            continue
        ref = match.group(1).decode()
        if ref not in wanted:
            continue
        root = root_of(path)
        if root is None:
            continue
        for elem in root.iter("Localization"):
            raw = elem.get("Name")
            name = localized(raw, loc)
            if name and (not raw.startswith("@") or raw[1:].lower() in loc):
                names[ref] = name
                break
    return names


def build_wikelo_snapshot(
    records: Path, loc: dict[str, str], version: str, blueprint_records: dict[str, dict],
) -> dict:
    generator = root_of(records / "contracts" / "contractgenerator" / "thecollector.xml")
    if generator is None:
        raise ValueError("Wikelo contract generator not found; refusing an empty catalog.")
    templates = index_records(records, ("contracts/contracttemplates",))
    award_records = index_records(records, ("contracts/contractrewards",))
    rep_records = index_records(records, ("reputation/standings", "reputation/rewards", "reputation/scopes"))
    pools = index_records(records, ("crafting/blueprintrewards",))
    groups = [(group, contract) for group in generator.findall("./generators/*")
              for contract in group.findall("./contracts/Contract")]
    required_items, required_resources = set(), set()

    def required_nodes(contract: ET.Element, template: ET.Element) -> list[ET.Element]:
        fixed = list(template.findall(".//haulingOrders/*"))
        overrides = [node for node in contract.iter() if node.tag.startswith("HaulingOrderContent_")]
        # Property-based orders receive the override content. Fixed entries remain
        # unless the same exact requirement is already supplied in the override.
        result = [node for node in fixed if node.tag != "HaulingOrder_Property"]
        identities = {(node.get("entityClass") or node.get("resource"),
                       node.get("minAmount") or node.get("minSCU"),
                       node.get("maxAmount") or node.get("maxSCU")) for node in result}
        result.extend(node for node in overrides if (
            node.get("entityClass") or node.get("resource"),
            node.get("minAmount") or node.get("minSCU"),
            node.get("maxAmount") or node.get("maxSCU")) not in identities)
        return result

    required_by_contract = {}
    for group, contract in groups:
        template = templates.get(contract.get("template"))
        if template is None:
            raise ValueError(f"Missing Wikelo template: {contract.get('debugName')}")
        nodes = required_nodes(contract, template)
        required_by_contract[contract] = nodes
        for node in nodes:
            if node.get("entityClass"):
                required_items.add(node.get("entityClass"))
            elif node.get("resource"):
                required_resources.add(node.get("resource"))
        for result in contract.iter():
            if result.tag in {"ContractResult_Item", "ItemAwardEntityClass"} and result.get("entityClass"):
                required_items.add(result.get("entityClass"))
            if result.tag == "ItemAwardWeightingsParams":
                referenced = award_records.get(result.get("awardsRecord"))
                if referenced is None:
                    raise ValueError("Missing Wikelo reward definition.")
                required_items.update(x.get("entityClass") for x in referenced.iter("ItemAwardEntityClass"))
    required_items.discard(None)
    names = item_names(records, loc, required_items)
    resources = resolve_material_names(records, required_resources, loc, names)
    # Resource IDs may reference dedicated definitions rather than entity IDs.
    unresolved_resources = required_resources - resources.keys()
    if unresolved_resources:
        for path in tracked(xml_files(records), "Resolving Wikelo resource definitions"):
            if not unresolved_resources:
                break
            with path.open("rb") as handle:
                header = handle.read(8192)
            matches = [ref for ref in unresolved_resources if ref.encode() in header]
            if not matches:
                continue
            root = root_of(path)
            if root is None or root.get("__ref") not in matches:
                continue
            for node in root.iter():
                raw = next((node.get(key) for key in ("displayName", "Name", "name", "localizedName")
                            if (node.get(key) or "").startswith("@")), None)
                if raw and raw[1:].lower() in loc:
                    ref = root.get("__ref")
                    resources[ref] = localized(raw, loc)
                    unresolved_resources.discard(ref)
                    break
    rows, unresolved = [], defaultdict(set)

    def row_item(ref, qty, unit, mission, *, note=None, maximum=None):
        lookup = resources if unit == "SCU" else names
        label = lookup.get(ref)
        if label is None:
            unresolved[mission].add(str(ref))
            label = f"Unresolved {'resource' if unit == 'SCU' else 'item'} ({ref})"
        row = {"name": label, "quantity": qty, "unit": unit}
        if note:
            row["note"] = note
        if maximum is not None and maximum > qty:
            row["max_quantity"] = maximum
        return row

    # The starting rank is held in the same reputation scope. Some samples omit
    # the rank-zero record, so use the scope's documented initial reputation.
    start_name, start_rep = "No minimum standing", 0
    for scope in rep_records.values():
        if scope.get("scopeName") == "Wikelo":
            mapping = scope.find("standingMap")
            if mapping is not None:
                start_rep = number(mapping.get("initialReputation")) or 0
                for reference in mapping.findall("standings/Reference"):
                    standing = rep_records.get(reference.get("value"))
                    if standing is not None and number(standing.get("minReputation")) == start_rep:
                        start_name = localized(standing.get("displayName"), loc) or start_name

    for group, contract in groups:
        mission_id = contract.get("id")
        if not mission_id:
            raise ValueError("Wikelo contract without an ID.")
        template = templates[contract.get("template")]
        title = contract_text(contract, "Title", loc) or contract.get("debugName") or mission_id
        requirements, rewards = [], []
        for node in required_by_contract[contract]:
            item = node.get("entityClass")
            resource = node.get("resource")
            if item:
                qty = positive(node.get("minAmount"), title)
                requirements.append(row_item(item, qty, "item", mission_id, maximum=number(node.get("maxAmount"))))
            elif resource:
                qty = positive(node.get("minSCU"), title)
                requirements.append(row_item(resource, qty, "SCU", mission_id, maximum=number(node.get("maxSCU"))))
            else:
                raise ValueError(f"Unsupported Wikelo order: {node.tag}")
        rep_award = None
        for result in contract.iter():
            if not successful(result):
                continue
            if result.tag == "ContractResult_Item":
                rewards.append(row_item(result.get("entityClass"), positive(result.get("amount"), title), "item", mission_id))
            elif result.tag == "ContractResult_ItemsWeighting":
                structure = result.find("itemAwardStructure")
                if structure is None:
                    raise ValueError(f"Missing reward structure: {title}")
                weighted = list(structure.findall("ItemAwardWeightings"))
                for ref in structure.findall("ItemAwardWeightingsParams"):
                    weighted.extend(award_records[ref.get("awardsRecord")].findall("itemAwardStructure/ItemAwardWeightings"))
                for index, option in enumerate(weighted, 1):
                    if number(option.get("weighting")) == 0:
                        continue
                    note = f"Possible reward set {index} of {len(weighted)}" if len(weighted) > 1 else None
                    for award in option.iter("ItemAwardEntityClass"):
                        rewards.append(row_item(award.get("entityClass"), positive(award.get("amountToAward"), title), "item", mission_id, note=note))
            elif result.tag == "ContractResult_LegacyReputation":
                reward = result.find("contractResultReputationAmounts")
                if reward is not None:
                    scope = rep_records.get(reward.get("reputationScope"))
                    if scope is not None and scope.get("scopeName") == "Wikelo":
                        rep = rep_records.get(reward.get("reward"))
                        if rep is None or number(rep.get("reputationAmount")) is None:
                            raise ValueError(f"Unresolved Wikelo reputation award: {title}")
                        rep_award = (rep_award or 0) + number(rep.get("reputationAmount"))
            elif result.tag == "BlueprintRewards":
                pool = pools.get(result.get("blueprintPool"))
                if pool is None:
                    raise ValueError(f"Missing Wikelo blueprint pool: {title}")
                options = list(pool.iter("BlueprintReward"))
                for option in options:
                    ref = option.get("blueprintRecord")
                    bp = blueprint_records.get(ref)
                    # The record ID remains visible if the blueprint is outside
                    # the normal crafting tree; it is never given a guessed name.
                    if bp is None:
                        unresolved[mission_id].add(str(ref))
                    note = "Possible blueprint reward" if len(options) > 1 or number(result.get("chance")) != 1 else "Blueprint reward"
                    rewards.append({"name": bp["name"] if bp else f"Unresolved blueprint ({ref})", "quantity": 1, "unit": "blueprint", "note": note})
        reputation_name, reputation_required = start_name, start_rep
        for prereq in [*group.findall("./defaultAvailability/prerequisites/ContractPrerequisite_Reputation"),
                       *contract.iter("ContractPrerequisite_Reputation")]:
            if prereq.get("exclude") == "1" or prereq.get("minStanding") in (None, ZERO_UUID):
                continue
            scope = rep_records.get(prereq.get("scope"))
            if scope is None or scope.get("scopeName") != "Wikelo":
                continue
            standing = rep_records.get(prereq.get("minStanding"))
            if standing is None:
                raise ValueError(f"Missing Wikelo reputation standing: {title}")
            threshold = number(standing.get("minReputation"))
            if threshold is not None and threshold >= reputation_required:
                reputation_required = threshold
                reputation_name = localized(standing.get("displayName"), loc) or standing.get("name")
        released = all(node.get("notForRelease") != "1" and node.get("workInProgress") != "1"
                       for node in (generator, group, contract, template))
        rows.append({
            "mission_id": mission_id, "name": title, "requirements": requirements, "rewards": rewards,
            "reputation_required_name": reputation_name, "reputation_required": reputation_required,
            "reputation_reward": rep_award, "version": version, "released": released, "source_url": "",
        })
    if not rows:
        raise ValueError("No Wikelo contracts found; refusing an empty catalog.")
    diagnostics = {key: sorted(value) for key, value in sorted(unresolved.items())}
    if diagnostics:
        print(f"Wikelo references not resolved: {len(diagnostics)} contracts. Explicit IDs are retained.")
    return {"source": {"kind": "local_data_p4k", "version": version},
            "missions": sorted(rows, key=lambda row: (row["name"].casefold(), row["mission_id"])),
            "unresolved_references": diagnostics}
