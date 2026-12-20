"""Create a small, read-only diagnostics ZIP from the existing extraction cache."""
from __future__ import annotations
import argparse
import collections
import json
import os
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

CACHE = Path(os.environ.get("LOCALAPPDATA", ".")) / "StarCitizenCompanion" / "dataforge"
UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.I)
ROOT_REF = re.compile(rb'\b__ref="([0-9a-fA-F-]{36})"')
REF_ATTRIBUTES = {
    "template", "awardsRecord", "reward", "minStanding", "maxStanding",
    "reputationScope", "factionReputation", "scope", "resource", "entityClass",
    "blueprintPool", "missionTemplate",
}
MAX_TOTAL = 24_000_000


def references(root: ET.Element) -> set[str]:
    return {
        value.lower() for node in root.iter() for key, value in node.attrib.items()
        if key in REF_ATTRIBUTES and UUID.fullmatch(value) and value.strip("0-")
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, default=CACHE)
    p.add_argument("--output", type=Path, default=Path.home() / "Downloads" / "SC-5.0-Wikelo-References.zip")
    args = p.parse_args()
    records = args.cache / "libs" / "foundry" / "records"
    loc_path = args.cache / "Localization" / "english" / "global.ini"
    generator = records / "contracts" / "contractgenerator" / "thecollector.xml"
    if not generator.is_file() or not loc_path.is_file():
        raise SystemExit("Expected game extraction cache not found. Run the normal updater first.")

    print("Indexing DataForge record IDs (read-only)...", flush=True)
    index = {}
    for path in records.rglob("*.xml"):
        try:
            with path.open("rb") as handle:
                header = handle.read(8192)
            match = ROOT_REF.search(header)
            if match:
                index[match.group(1).decode().lower()] = path
        except OSError:
            continue

    root = ET.parse(generator).getroot()
    direct = references(root)
    selected = {generator}
    missing = set()
    pending = direct
    # Only follow the relevant contract/award/reputation/blueprint references,
    # never arbitrary item or world content graphs.
    for _ in range(3):
        next_refs = set()
        for ref in sorted(pending):
            path = index.get(ref)
            if not path:
                missing.add(ref)
                continue
            if path in selected:
                continue
            selected.add(path)
            if path.is_relative_to(records / "entities"):
                continue
            try:
                next_refs.update(references(ET.parse(path).getroot()))
            except (OSError, ET.ParseError):
                pass
        pending = next_refs
    # Full blueprint schema census, with one record of each modifier form.
    forms = {}
    counts = collections.Counter()
    for path in sorted((records / "crafting" / "blueprints" / "crafting").rglob("*.xml")):
        try:
            tree = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        for node in tree.iter():
            if node.tag.startswith(("CraftingGameplayPropertyModifier", "CraftingCost_")):
                form = f"{node.tag} {','.join(sorted(node.attrib))}"
                counts[form] += 1
                forms.setdefault(form, path)
    selected.update(forms.values())
    selected.update((records / "crafting" / "craftedproperties").glob("*.xml"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    keys = set()
    total = 0
    skipped = []
    included = []
    def priority(path):
        rel = path.relative_to(records).as_posix()
        return (0 if path == generator else 1 if rel.startswith(("contracts/", "missionbroker/", "reputation/")) else 2, rel)
    with zipfile.ZipFile(args.output, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(selected, key=priority):
            try:
                data = path.read_bytes()
            except OSError:
                skipped.append(str(path.relative_to(records)))
                continue
            rel = path.relative_to(records).as_posix()
            if total + len(data) > MAX_TOTAL:
                skipped.append(rel)
                continue
            out.writestr("records/" + rel, data)
            total += len(data)
            included.append(rel)
            keys.update(k.decode().lower() for k in re.findall(rb"@([A-Za-z0-9_]+)", data))
        # No full localization dump: include only keys linked by selected records.
        lines = []
        for line in loc_path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if "=" in line and line.split("=", 1)[0].removesuffix(",P").strip().lower() in keys:
                lines.append(line)
        out.writestr("localization_subset.ini", "\n".join(lines))
        out.writestr("manifest.json", json.dumps({
            "direct_references": len(direct), "referenced_records": len(selected),
            "included": included, "skipped": skipped, "missing_record_ids": sorted(missing),
            "crafting_forms": dict(counts),
        }, indent=2))
    print(f"Created {args.output}: {len(included)} records, {len(skipped)} skipped.")
    print("Attach the ZIP. No production, game installation, or Git data changed.")


if __name__ == "__main__":
    main()
