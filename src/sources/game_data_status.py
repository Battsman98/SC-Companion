"""Read and validate the versioned game snapshots without starting the app."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SNAPSHOTS = {
    "blueprints": ("blueprints_snapshot.json", "items"),
    "missions": ("blueprints_snapshot.json", "missions"),
    "quality": ("blueprint_quality_effects.json", "recipes"),
    "inventory": ("p4k_inventory_snapshot.json", "items"),
    "wikelo": ("wikelo_missions_snapshot.json", "missions"),
}


def game_data_catalog_status(directory: Path) -> dict:
    files = {}
    catalogs = {}
    for name, (filename, key) in SNAPSHOTS.items():
        if filename not in files:
            data = (directory / filename).read_bytes()
            files[filename] = (json.loads(data), hashlib.sha256(data).hexdigest())
        payload, digest = files[filename]
        source = payload.get("source")
        version = payload.get("catalog_version") or (source.get("version") if isinstance(source, dict) else None)
        if name == "wikelo" and not version:
            versions = {row.get("version") for row in payload.get("missions", [])}
            version = versions.pop() if len(versions) == 1 else None
        catalogs[name] = {"version": version, "count": len(payload.get(key) or []), "sha256": digest}
        if name == "quality":
            catalogs[name]["unavailable_numeric_blueprints"] = (
                payload.get("unavailable_numeric_ranges", {}).get("blueprint_count", 0)
            )
    versions = {x["version"] for x in catalogs.values()}
    ready = len(versions) == 1 and bool(next(iter(versions))) and all(x["count"] for x in catalogs.values())
    return {"state": "ready" if ready else "mixed",
            "version": catalogs["blueprints"]["version"],
            "blueprints": catalogs["blueprints"]["count"], "missions": catalogs["missions"]["count"],
            "catalogs": catalogs}


def validate_local_refresh(directory: Path) -> dict:
    status = game_data_catalog_status(directory)
    if status["state"] != "ready" or not str(status["version"]).startswith("SC-ALPHA-"):
        raise ValueError("Game catalogs are empty, mixed-version, or missing a verified build label.")
    bp = json.loads((directory / "blueprints_snapshot.json").read_text(encoding="utf-8"))
    quality = json.loads((directory / "blueprint_quality_effects.json").read_text(encoding="utf-8"))
    wikelo = json.loads((directory / "wikelo_missions_snapshot.json").read_text(encoding="utf-8"))
    version = status["version"]
    if any(row.get("version") != version for row in bp["items"] + bp["missions"] + wikelo["missions"]):
        raise ValueError("An individual game record has the wrong build version.")
    recipes = {item["blueprint_id"].casefold(): item["ingredients"] for item in bp["items"]}
    for key, rows in quality["recipes"].items():
        ingredients = recipes.get(key)
        if ingredients is None or len(rows) != len(ingredients):
            raise ValueError(f"Quality recipe does not match blueprint: {key}")
        for row, ingredient in zip(rows, ingredients):
            effects = ingredient.get("quality_effects", [])
            if row is None:
                if effects:
                    raise ValueError(f"Missing quality profile: {key}")
                continue
            if (row["name"] != ingredient["name"] or row["quantity"] != ingredient["quantity_scu"]
                or row["slot"] != ingredient["slot"] or quality["profiles"][row["profile"]] != effects):
                raise ValueError(f"Quality ingredient mismatch: {key}")
    unavailable = {
        key: sorted({stat for ingredient in ingredients for stat in ingredient.get("quality_unavailable_stats", [])})
        for key, ingredients in recipes.items()
        if any(ingredient.get("quality_unavailable_stats") for ingredient in ingredients)
    }
    range_diagnostics = quality.get("unavailable_numeric_ranges", {})
    if (range_diagnostics.get("blueprint_count", 0) != len(unavailable)
            or range_diagnostics.get("recipes", {}) != unavailable):
        raise ValueError("Quality range diagnostics do not match the affected blueprints.")
    unresolved = wikelo.get("unresolved_references", {})
    released_missing = [row for row in wikelo["missions"] if row["released"] and row["mission_id"] in unresolved]
    if released_missing:
        details = "; ".join(f"{row['name']}: {', '.join(unresolved[row['mission_id']])}" for row in released_missing)
        raise ValueError(f"Unresolved references in {len(released_missing)} released Wikelo contracts: {details}")
    return status
