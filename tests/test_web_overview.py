import json
from pathlib import Path
import re
import shutil
import subprocess


WEB_DIR = Path(__file__).resolve().parents[1] / "web"


def _home_image_pool() -> list[dict[str, str]]:
    manifest = (WEB_DIR / "home-images.js").read_text(encoding="utf-8")
    return json.loads(manifest.split("window.homeImagePool = ", 1)[1].rsplit(";", 1)[0])


def _javascript_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    return source[start:source.index("\n}", start) + 2]


def _run_node(code: str) -> None:
    node = shutil.which("node")
    assert node, "Node.js is required for frontend behavioral tests"
    subprocess.run([node, "-e", code], check=True, cwd=WEB_DIR.parent)


def _assert_versioned_app_script(html: str) -> None:
    assert re.search(r'<script src="/assets/app\.js\?v=[^"\s]+" defer></script>', html)


def test_home_page_uses_companion_branding_and_guidance() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert '<h1 class="companion-title">' in html
    assert "Star Citizen Companion</h1>" in html
    assert 'id="discordServerCount"' in html
    assert "Game Assist Control Deck" not in html
    assert "Star Citizen Discord Companion" not in html
    assert "Your Star Citizen companion" in html
    assert "Plan your next session, organize what you own" in html
    assert "The guide below provides a complete walkthrough" in html


def test_home_page_loads_the_public_discord_server_count() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    assert 'api("/api/bot-stats")' in javascript
    assert "active_servers" in javascript
    assert ".discord-server-count" in css


def test_public_discord_install_link_targets_sc_companion() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "Add SC Companion to Discord" not in html
    assert javascript.count("Add SC Companion to Discord") == 2
    invite_url = (
        "https://discord.com/oauth2/authorize?client_id=1546598117611405384"
        "&amp;scope=bot%20applications.commands&amp;permissions=397821234192"
    )
    assert javascript.count(invite_url) == 2


def test_inventory_export_offers_categories_and_uex_selling_prices() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert "chooseInventoryExportOptions" in javascript
    assert "Prepare this Excel file for selling items" in javascript
    assert 'params.append("category", category)' in javascript
    assert 'params.set("location", options.location)' in javascript
    assert 'params.set("selling", "true")' in javascript
    assert "Station to export" in javascript
    assert "All stations" in javascript
    assert "Excel filename" in javascript
    assert 'params.set("filename", options.filename)' in javascript
    assert ".inventory-export-dialog" in css


def test_items_page_includes_lootable_finder_with_autocomplete_and_uex_links() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'data-action="lootItems"' in html
    assert 'list="lootItemSuggestions"' in html
    assert 'id="lootItemsOutput"' in html
    assert 'setupLootItemAutocomplete();' in javascript
    assert '/api/autocomplete/loot-items?query=' in javascript
    assert "community_sightings" in javascript
    assert "Approved community sightings" in javascript
    assert '/api/loot/items?query=' in javascript
    assert 'id="lootReportForm"' in html
    assert 'name="celestial_body"' in html
    assert '"/api/loot/reports"' in javascript
    assert "confidence" in javascript
    assert 'Live prices on UEX' in javascript


def test_site_uses_gunmetal_and_amber_palette() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert "--bg: #050505;" in css
    assert "--surface: #17191b;" in css
    assert "--text: #e8e9e9;" in css
    assert "--accent: #e49a18;" in css
    assert "--accent-2: #ffc247;" in css


def test_home_page_rotates_official_responsive_fankit_wallpapers() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'class="home-background"' in html
    assert 'src="/assets/media/home/made-by-community.png"' in html
    pool = _home_image_pool()
    assert html.index('src="/assets/home-images.js?') < html.index('src="/assets/app.js?')
    assert "window.homeImagePool" in javascript
    assert "background[homeBackgroundSize()] || background.wide" in javascript
    for image in pool:
        assert image.get("wide")
        assert all((WEB_DIR / "media" / "home" / path).is_file() for path in image.values())
    assert html.index('class="overview-options"') < html.index('class="home-background"')
    assert 'return "mobile"' in javascript
    assert 'return "tablet"' in javascript
    assert 'return "wide"' in javascript
    assert "prefers-reduced-motion: reduce" in javascript
    for image_id in ("25", "29", "30", "32", "34", "36"):
        assert {size: f"sc-{image_id}-{size}.jpg" for size in ("wide", "tablet", "mobile")} in pool
    wide_images = {image["wide"] for image in pool}
    for image_id in (1, 4, 5, 6, 7, 8, 9):
        assert f"user-{image_id:02}.webp" in wide_images
    for image_id in range(1, 8):
        assert f"gallery-{image_id:02}.webp" in wide_images


def test_home_page_selects_ten_daily_images_and_compact_navigation() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    pool = _home_image_pool()
    assert len(pool) > 10
    assert len({image["wide"] for image in pool}) == len(pool)
    assert re.findall(r'data-home-slide="(\d+)"', html) == [str(index) for index in range(10)]
    assert "selectHomeBackgrounds(homeImagePool, day)" in _javascript_function(javascript, "refreshHomeDay")
    _run_node(
        'const assert = require("node:assert/strict");\n'
        + _javascript_function(javascript, "homeDayKey") + "\n"
        + _javascript_function(javascript, "selectHomeBackgrounds") + "\n"
        + "const pool = " + json.dumps(pool) + ";\n"
        + """
const original = JSON.stringify(pool);
const first = selectHomeBackgrounds(pool, "2026-12-19");
assert.equal(first.length, 10);
assert.equal(new Set(first.map(image => image.wide)).size, 10);
assert.ok(first.every(image => pool.includes(image)));
assert.deepEqual(first, selectHomeBackgrounds(pool, "2026-12-19"));
assert.notDeepEqual(first, selectHomeBackgrounds(pool, "2026-12-20"));
assert.equal(JSON.stringify(pool), original);
assert.equal(homeDayKey(Date.UTC(2026, 11, 19, 9, 59)), "2026-12-18");
assert.equal(homeDayKey(Date.UTC(2026, 11, 19, 10, 0)), "2026-12-19");
"""
    )
    assert ".app-shell.overview-mode .tabs" in css
    assert ".app-shell.overview-mode .overview-options" in css
    assert "aspect-ratio: 16 / 7;" in css


def test_primary_navigation_stays_at_the_top_on_every_page() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    tabs_css = css.split(".tabs {", 1)[1].split("}", 1)[0]
    assert "position: sticky;" in tabs_css
    assert "top: 0;" in tabs_css
    assert "justify-content: safe center;" in tabs_css
    assert "grid-template-columns: minmax(0, 1fr);" in css
    assert "align-content: start;" in css


def test_fankit_trademark_notice_is_visible_on_the_home_page() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert "This site is not endorsed by or affiliated with the Cloud Imperium or Roberts Space Industries group of companies." in html
    assert "Star Citizen®, Squadron 42®, Roberts Space Industries®, and Cloud Imperium®" in html


def test_overview_exposes_all_primary_destinations() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    for tab_id in ("lookup", "trade", "mining", "crafting", "items", "inventory", "timers", "admin"):
        assert f'data-overview-tab="{tab_id}"' in html


def test_audit_game_database_is_status_only() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="gameDataStatusOutput"' in html
    assert "The local website is not used." in html
    assert "updateGameData" not in html
    assert 'api("/api/game-data/status")' in javascript
    assert "/api/audit/game-data/update" not in javascript


def test_mission_filters_use_persistent_labels_and_database_dropdowns() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    mission_form = html.split('data-action="missions"', 1)[1].split("</form>", 1)[0]
    expected_order = ("Mission Name", "Mission Giver", "Reputation", "Type", "System")
    positions = [mission_form.index(f"<span>{label}</span>") for label in expected_order]
    assert positions == sorted(positions)
    assert mission_form.count("<select ") == 4
    assert 'input name="query"' in mission_form
    assert 'api("/api/missions/facets")' in javascript


def test_missions_include_wikelo_item_lookup_tab() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    assert 'data-action="wikelo"' in html
    assert "Wikelo Mission Lookup" in html
    assert "/api/missions/wikelo" in javascript
    assert "Turn in" in javascript
    assert "Wikelo reputation required" in javascript
    assert "Wikelo reputation awarded" in javascript
    assert "How to get Metamaterial Test #146" in javascript
    assert "current unlock mission and crafting materials" in javascript
    assert "data-wikelo-suggestion-menu" in html
    assert "Select one of ${suggestions.length} matching items or missions." in javascript


def test_mission_and_blueprint_results_do_not_display_game_file_source() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    blueprint_renderer = javascript.split("function renderBlueprint(item)", 1)[1].split(
        "function renderBlueprintImportMatches", 1
    )[0]
    mission_renderer = javascript.split("function renderMission(item)", 1)[1].split(
        "function tradeRouteLocation", 1
    )[0]

    assert '["Source"' not in blueprint_renderer
    assert '["Source"' not in mission_renderer
    _assert_versioned_app_script((WEB_DIR / "index.html").read_text(encoding="utf-8"))


def test_blueprint_missions_link_to_mission_search() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    blueprint_renderer = javascript.split("function renderBlueprint(item)", 1)[1].split(
        "function renderBlueprintImportMatches", 1
    )[0]

    assert 'href="#missions"' in blueprint_renderer
    assert 'data-mission-link=' in blueprint_renderer
    assert 'openMissionFromBlueprint(missionLink.dataset.missionLink)' in javascript
    assert 'form.querySelector(\'[name="query"]\').value = missionName' in javascript
    assert 'form.requestSubmit()' in javascript


def test_blueprint_results_include_material_quality_planner() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    assert "Material Quality Planner" in javascript
    assert "ingredient.quantity" in javascript
    assert 'data-quality-slider' in javascript
    assert 'data-quality-number' in javascript
    assert "modifier_at_min" in javascript


def test_mining_page_includes_original_industry_operation_tools_without_external_links() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'data-action="industrySplit"' in html
    assert 'data-action="refineryTimer"' in html
    assert 'data-action="operationBrief"' in html
    assert "renderCrewSplit" in javascript
    assert "renderRefineryCompletion" in javascript
    assert "renderOperationBrief" in javascript


def test_warbonds_load_on_first_ship_view_and_refresh_live_data_regularly() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    source = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")

    lookup_activation = javascript.split('if (tabId === "lookup") {', 1)[1].split('if (tabId === "intel")', 1)[0]
    assert "void loadWarbonds();" in lookup_activation
    assert 'refresh=true&t=${Date.now()}' in javascript
    assert "10 * 60 * 1000" in javascript
    assert "_warbond_maintenance_loop" in source
    assert "15 * 60" in source
    assert "force_refresh=refresh" in source


def test_material_location_editor_is_hidden_until_change_permission_is_confirmed() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'data-action="miningCommunity" data-change-admin-only hidden' in html
    assert "setChangeAdminVisibility(Boolean(currentUser.authenticated && currentUser.can_manage_changes))" in javascript
    assert 'button.dataset.changeAdminOnly = ""' in javascript
    assert "button.hidden = true" in javascript


def test_industry_tools_support_crew_count_and_all_refining_methods() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'name="member_count"' in html
    assert 'class="field-row crew-payout-inputs"' in html
    assert 'aria-label="Gross profit in aUEC"' in html
    assert 'aria-label="Total expenses in aUEC"' in html
    assert 'aria-label="Number of crew"' in html
    assert 'name="crew_mode"' not in html
    assert 'placeholder="Crew names, separated by commas"' not in html
    assert "setupCrewPayoutMode" not in javascript
    assert "Number(data.member_count || 0)" in javascript
    assert 'class="payout-primary"' in javascript
    assert "Payout per member" in javascript
    assert 'class="metric-grid payout-secondary"' in javascript
    for method in (
        "Cormack Method",
        "Dinyx Solventation",
        "Electrostarolysis",
        "Ferron Exchange",
        "Gaskin Process",
        "Kazen Winnowing",
        "Pyrometric Chromalysis",
        "Thermonatic Deposition",
        "XCR Reaction",
    ):
        assert f"<option>{method}</option>" in html
    assert "cryon.rocks" not in html
    assert "regolith.rocks" not in html

def test_guide_is_embedded_on_overview_without_a_separate_tab() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert '<section id="guide" hidden>' in html
    assert "Website Guide" in html
    assert 'data-tab="guide"' not in html
    assert 'data-overview-tab="guide"' not in html
    assert 'overviewPanel.append(standaloneGuide.firstElementChild)' in javascript


def test_blueprint_guide_explains_per_material_quality_calculation() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert "Material Quality Planner" in html
    assert "Every material can use a different quality" in html
    assert "Titanium 750, Gold 820, and Lindinium 910" in html
    assert "0 to 1000" in html
    assert 'data-tab="commands"' not in html
    assert 'data-overview-tab="commands"' not in html
    assert '<section id="commands"' not in html


def test_audit_navigation_is_revealed_only_for_authorized_users() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    tabs_markup = html.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
    overview_markup = html.split('<nav class="overview-options"', 1)[1].split("</nav>", 1)[0]
    assert 'data-tab="admin"' not in tabs_markup
    assert 'data-overview-tab="admin"' not in overview_markup
    assert html.count("data-admin-only") == 2
    assert "setAdminVisibility(Boolean(currentUser.authenticated && currentUser.can_manage_admin))" in javascript
    assert "if (currentUser.can_manage_admin) await loadAudit();" in javascript
    assert '\nloadAudit();\n' not in javascript
    assert 'document.querySelectorAll("[data-admin-only]").forEach((element) => element.remove())' in javascript
    assert 'classList.toggle("without-audit", !canManageAdmin)' in javascript
    assert ".app-shell.overview-mode .tabs.without-audit" in css
    assert css.count("justify-content: safe center;") >= 2


def test_overview_does_not_expose_internal_system_information() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert "System and shared logic" not in html
    assert 'id="healthOutput"' not in html


def test_ship_search_results_are_contained_inside_ship_search_panel() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    ship_form_start = html.index('data-action="ship"')
    ship_form_end = html.index("</form>", ship_form_start)
    lookup_output = html.index('id="lookupOutput"')

    assert ship_form_start < lookup_output < ship_form_end


def test_trade_route_form_has_six_fields_and_discord_style_results() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert "<span>Starting location</span>" in html
    assert "<span>Ship</span>" in html
    assert "<span>Initial investment</span>" in html
    assert "<span>How many stops</span>" in html
    assert '<select name="stay_system"' in html
    assert '<option value="">No</option>' in html
    assert '<option value="yes">Yes</option>' in html
    assert '<select name="circular_only"' in html
    assert '<option value="true">Circular</option>' in html
    assert '<option value="false">Flexible</option>' in html
    assert 'class="trade-route-fields"' in html
    assert "grid-template-columns: repeat(3, minmax(0, 1fr));" in css
    _assert_versioned_app_script(html)
    assert "Estimated Loop Profit" in javascript
    assert "Estimated Ending Cash" in javascript
    assert "Starting Point" in javascript
    assert "Quantity:" in javascript
    assert "Source:" in javascript


def test_hangar_modal_keeps_other_ships_visible() -> None:
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    for state in (".hangar-modal-backdrop:hover", ".hangar-modal-backdrop:focus-visible", ".hangar-modal-backdrop:active"):
        assert state in css
    assert "background: transparent !important;" in css
    assert "backdrop-filter: none;" in css


def test_home_page_starts_on_a_random_background() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "Math.floor(Math.random() * homeBackgrounds.length)" in javascript
    assert "showHomeBackground(homeSlideIndex, true)" in javascript


def test_destination_selection_reveals_full_navigation() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'appShell.classList.toggle("overview-mode", tabId === "overview")' in javascript
    assert 'document.querySelectorAll("[data-overview-tab]")' in javascript


def test_each_tool_page_has_a_manufacturer_mfd_theme() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert 'data-mfd-theme="overview"' in html
    expected = {
        "lookup": ("drake", "DRAKE INTERPLANETARY"),
        "trade": ("grey-market", "GREY MARKET EXCHANGE"),
        "mining": ("argo", "ARGO ASTRONAUTICS"),
        "crafting": ("anvil", "ANVIL AEROSPACE"),
        "missions": ("crusader-missions", "CRUSADER INDUSTRIES // CONTRACTS"),
        "items": ("origin", "ORIGIN JUMPWORKS"),
        "inventory": ("rsi", "ROBERTS SPACE INDUSTRIES"),
        "timers": ("misc", "MISC INDUSTRIAL"),
        "admin": ("security", "SECURITY AUDIT"),
    }
    for tab_id, (theme, label) in expected.items():
        assert f'{tab_id}: {{ theme: "{theme}", label: "{label}" }}' in javascript
        assert f'body[data-mfd-theme="{theme}"]' in css
    assert "document.body.dataset.mfdTheme = mfdTheme.theme" in javascript
    assert "panel.dataset.mfdLabel = mfdTheme.label" in javascript


def test_selecting_ships_opens_and_refreshes_the_hangar() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'if (tabId === "lookup")' in javascript
    assert 'showToolPanel(panel, "lookup-tool-0")' in javascript
    assert 'void loadSavedShips({ quiet: true })' in javascript
    assert "function showToolPanel(tab, id)" in javascript


def test_ship_search_filters_stay_compact_at_partial_desktop_widths() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert 'class="panel form wide ship-search-form"' in html
    assert ".ship-search-form .field-row {\n    grid-template-columns: repeat(3, minmax(0, 1fr));" in css
    assert "@media (max-width: 680px) {\n  .ship-search-form .field-row {\n    grid-template-columns: 1fr;" in css


def test_rsi_hangar_import_shows_page_scan_progress() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert "function showRsiImportProgress(progress)" in javascript
    assert "Page ${page} of ${totalPages}" in javascript
    assert 'role="progressbar"' in javascript
    assert 'direction === "from-game-assist-rsi-progress"' in javascript
    assert ".rsi-import-progress-track" in css
    release = json.loads((WEB_DIR / "rsi-connector-release.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"\d+(?:\.\d+){1,3}", release["version"])
    assert release["chrome"] == f"/assets/rsi-connector-extension-v{release['version']}.zip"
    assert release["firefox"] == f"/assets/rsi-connector-extension-firefox-v{release['version']}.zip"
    for browser in ("chrome", "firefox"):
        assert (WEB_DIR / Path(release[browser]).name).is_file()
    assert 'release.chrome !== `/assets/rsi-connector-extension-v${release.version}.zip`' in javascript
    assert 'release.firefox !== `/assets/rsi-connector-extension-firefox-v${release.version}.zip`' in javascript
    assert "link.href = release[link.dataset.rsiDownload]" in javascript
    assert 'href="/assets/rsi-connector-extension-latest.zip"' in javascript
    assert 'href="/assets/rsi-connector-extension-firefox-latest.zip"' in javascript
    assert (WEB_DIR / "rsi-connector-extension-latest.zip").is_file()
    assert (WEB_DIR / "rsi-connector-extension-firefox-latest.zip").is_file()
    assert "Download for Chrome" in javascript
    assert "Download for Edge" in javascript
    assert "Download for Firefox" in javascript
    assert "data-open-extension-downloads" in javascript
    assert "about:debugging#/runtime/this-firefox" in javascript
    assert ".connector-browser-grid" in css
    assert 'outputs.savedShips.insertAdjacentHTML("afterbegin", summary)' in javascript
    assert 'outputs.lookup.innerHTML = `<div class="state">' not in javascript.split("function showRsiImportResult", 1)[1].split("function showRsiImportProgress", 1)[0]
    assert "No recognized ships were saved, and the existing hangar was left unchanged." in javascript
    assert "body: { candidates, authoritative: true, diagnostics: response.diagnostics || null }" in javascript
    assert 'api("/api/me/ships/import/rsi/diagnostics"' in javascript
    assert 'api("/api/audit/rsi-import-health")' in javascript
    assert 'id="rsiImportHealthOutput"' in (WEB_DIR / "index.html").read_text(encoding="utf-8")


def test_live_inventory_scans_use_the_low_overhead_request_path() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'canvas.toBlob(resolve, "image/png")' in javascript
    assert 'params.set("live_scan", "true")' in javascript
    assert "requestTitleBox = options.titleBox !== undefined" in javascript
    assert 'params.set("title_box", requestTitleBox)' in javascript
    assert 'id="inventoryScannerTextHeight" type="number" min="30" max="100" step="5" value="65"' in (
        WEB_DIR / "index.html"
    ).read_text(encoding="utf-8")


def test_component_type_filter_includes_current_ship_component_groups() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    component_types = (
        "Ordnance",
        "Coolers",
        "EMP",
        "Mining",
        "Missile Racks",
        "Power Plants",
        "Quantum Drives",
        "Shields",
        "Turrets",
        "Weapons",
        "CM Launchers",
        "Liveries",
        "Jump Modules",
        "Radar",
    )
    for item_type in component_types:
        assert f'"{item_type}"' in javascript


def test_form_controls_receive_persistent_labels_above_their_blocks() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    stylesheet = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert "function applyPersistentFieldLabels(root = document)" in javascript
    assert 'wrapper.className = "form-field persistent-form-field"' in javascript
    assert "persistentFieldObserver.observe(document.body" in javascript
    assert 'data-field-label="Station / Location"' in html
    assert 'data-field-label="Category"' in html
    assert 'data-field-label="Type"' in html
    assert ".persistent-form-field > input" in stylesheet
    assert 'id="inventoryImportType"' in (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert 'params.set("default_item_type", itemType)' in javascript
    assert 'default_item_type: document.querySelector("#inventoryImportType")?.value || null' in javascript
    _assert_versioned_app_script(html)
    assert "inventoryTypeOptions(category, validCurrent" in javascript


def test_live_inventory_scanner_retries_missed_reads_without_collapsing_adjacent_items() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'frameRate: { ideal: 5, max: 8 }' in javascript
    assert "const samePendingTile = capture.tileToken" not in javascript
    assert "const sameQueuedTile = capture.tileToken" not in javascript
    assert "const sameCountedTile = capture.tileToken" not in javascript
    assert "let sh = Math.max(1, fullCropHeight)" in javascript
    assert "&& (!capture.tileToken" not in javascript
    assert 'if (payload?.items?.length)' in javascript
    assert 'inventoryScannerLastHash = ""' in javascript
    assert 'Math.max(250' in javascript
    assert 'id="inventoryScannerSpacing" type="number" min="250" step="50" value="350"' in html
    assert 'inventoryScannerSpacingInput.value = "350"' in javascript


def test_live_inventory_scanner_keeps_fast_calibration_and_places_confirmed_results_last() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    history_renderer = _javascript_function(javascript, "renderInventoryScanProgress")
    assert 'entry.status !== "accepted"' in history_renderer
    assert 'entry.status === "accepted"' in history_renderer
    assert "orderedHistory.map" in history_renderer
    assert "inventoryScannerHistory.slice(" not in javascript
    assert "inventoryScannerEmptyReadStreak >= 8" in javascript
    assert "requestTitleBox = inventoryScannerTitleBox" in javascript
    assert 'requestTitleBox = "0,0,1,1"' not in javascript
    assert 'addInventoryScannerHistory(payload, countedScannerItems, options.historyToken || options.captureToken || "")' in javascript
    assert "captureToken: capture.tileToken || capture.contextHash" in javascript
    assert "historyToken: capture.captureToken" in javascript
    assert "betterInventoryScannerReview(existing, reviewEntry)" in javascript
    assert 'text: reviewText' in javascript
    assert '"Unread tooltip"' not in javascript
    assert "titleBox: capture.requestTitleBox" in javascript
    assert "payload.calibration?.title_box && options.titleBox === undefined" in javascript


def test_scanner_history_keeps_all_results_and_merges_repeated_review_frames() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    functions = (
        "inventoryImportKey", "normalizeInventoryMergeKey", "escapeHtml",
        "escapeAttribute", "firstInventoryOcrLine", "betterInventoryScannerReview",
        "addInventoryScannerHistory", "renderInventoryScanProgress",
    )
    _run_node(
        'const assert = require("node:assert/strict");\n'
        + "\n".join(_javascript_function(javascript, name) for name in functions)
        + """
let inventoryScannerHistory = [];
const inventoryScannerStream = null;
const inventoryScannerStopping = false;
const inventoryScannerQueue = [];
const inventoryScannerInFlight = 0;
const inventoryScannerDrainTotal = 0;
const inventoryScannerDrainCompleted = 0;
const inventoryScannerSessionCompleted = 0;
const inventoryScannerProcessingStartedAt = 0;
const inventoryScannerLastTiming = null;
const inventoryScannerFailedCaptures = [];
const inventoryScannerQueueFullCount = 0;

for (let index = 0; index < 125; index++) {
  addInventoryScannerHistory({items: [{name: `Accepted item ${index}`, location: "Station"}]});
}
const low = {items: [], diagnostics: {candidates: [
  {text: "Needs review", matches: [{name: "First suggestion", score: 0.3}]}
]}};
const high = {items: [], diagnostics: {candidates: [
  {text: "Needs review", matches: [{name: "Better suggestion", score: 0.9}]}
]}};
addInventoryScannerHistory(low, [], "capture-1");
addInventoryScannerHistory(high, [], "capture-1");
assert.equal(inventoryScannerHistory.length, 126);
assert.equal(inventoryScannerHistory[0].suggestedName, "Better suggestion");
assert.equal(inventoryScannerHistory.filter(entry => entry.status === "accepted").length, 125);
const rendered = renderInventoryScanProgress();
assert.equal((rendered.match(/<li class="accepted">/g) || []).length, 125);
assert.equal((rendered.match(/<li class="review">/g) || []).length, 1);
assert.ok(rendered.indexOf("Needs review") < rendered.indexOf("Accepted item 124"));
assert.ok(rendered.includes("125 found / 1 needs review"));
"""
    )


def test_window_share_auto_starts_scanning_and_stop_ignores_late_results() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "Start Scan" not in html
    assert "beginInventoryAutoScan();" in javascript
    assert "inventoryScannerGeneration += 1" in javascript
    assert "options.scannerGeneration !== inventoryScannerGeneration" in javascript
    assert "Scanner stopped. Review questionable reads below" in javascript


def test_live_scanner_uses_preloaded_threaded_ocr_and_reduced_catalog_work() -> None:
    python = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "scanner_warmup_task = asyncio.create_task(" in python
    assert "_warm_inventory_scanner(sources)" in python
    assert "await app.state.game_assist.scanner_warmup_task" in python
    assert "inventory scanner warm" in python
    assert "await asyncio.to_thread(_initialize_rapid_ocr_pool)" in python
    assert "await asyncio.to_thread(_read_image_text, data)" in python
    assert "candidate_limit=1," in python
    assert "candidate_boxes = _inventory_title_boxes(title_box)" in python
    assert "candidate_texts = await asyncio.gather" in python
    assert "if candidate_items:" in python
    assert "attempts=%r" in python
    assert "effective_min_score = max(min_score, 0.88) if live_scan else min_score" in python
    assert "candidate_boxes = _inventory_title_boxes(title_box)" in python


def test_live_scanner_preserves_screen_resolution_and_lossless_titles() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "width: { ideal: 1920, max: 2560 }" in javascript
    assert "height: { ideal: 1080, max: 1440 }" in javascript
    assert "const maxWidth = 1920" in javascript
    assert 'canvas.toBlob(resolve, "image/png")' in javascript
    assert 'new File([blob], "inventory-tooltip.png", { type: "image/png" })' in javascript


def test_live_scanner_uses_provisioned_ocr_workers_and_reports_stage_timings() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    python = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")

    assert "inventoryScannerMaxInFlight = 1" in javascript
    assert "overlapping engines increase latency" in javascript
    assert "inventoryScannerPendingHashes" in javascript
    assert '"ocr_ms": ocr_ms' in python
    assert '"match_ms": match_ms' in python
    assert '"server_ms":' in python
    assert "background_tasks.add_task(" in python
    assert '"diagnostic_write_deferred": bool(background_tasks and diagnostic_id)' in python
    assert "multi-megabyte database write" in python
    assert "worker_count=1," in python
    assert "_RAPID_TITLE_OCR_POOL_SIZE = 1" in python
    assert 'value: "1"' in (WEB_DIR.parent / "render.yaml").read_text(encoding="utf-8")
    assert "_RAPID_OCR_POOL_SIZE = 1" in python
    assert '"queue_ms": queue_ms' in python
    assert "result_groups = await asyncio.gather" in python
    assert "candidate_texts = await asyncio.gather" in python
    assert "lookup_groups = await asyncio.gather" in python


def test_scanner_tool_panels_show_work_in_progress_notice() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    stylesheet = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert 'tool.classList.contains("blueprint-import")' in javascript
    assert 'tool.classList.contains("inventory-import")' in javascript
    assert "This scanner is a work in progress" in javascript
    assert "may not currently be fully functional" in javascript
    assert "showScannerWorkInProgressNotice(scannerName)" in javascript
    assert ".scanner-notice-backdrop" in stylesheet
    assert 'role="dialog"' in javascript


def test_live_scanner_captures_into_a_bounded_queue_while_ocr_is_busy() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "inventoryScannerQueueLimit = 50" in javascript
    assert "inventoryScannerCaptureBusy" in javascript
    assert "drainInventoryScannerQueue()" in javascript
    assert "processInventoryScannerCapture(capture)" in javascript
    assert "inventoryScannerPendingMatchCount >= requiredConfirmations" not in javascript
    assert "deferRender: true" in javascript
    assert "Recognized: ${names.join" in javascript
    assert "inventoryScannerQueue.length >= inventoryScannerQueueLimit" in javascript
    assert "pause briefly before moving on" in javascript
    assert "inventoryScannerQueue.length > inventoryScannerQueueLimit" not in javascript


def test_live_scanner_times_out_and_continues_after_one_retry() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "const inventoryScannerRequestTimeoutMs = 20000" in javascript
    assert "const inventoryScannerRequestAttempts = 2" in javascript
    assert "requestController.abort()" in javascript
    assert "inventoryScannerFailedCaptures.push(capture)" in javascript
    assert "data-scanner-retry-failed" in javascript
    assert '["Armor", "Components"].includes' in javascript
    assert "backup.titleQuality >= capture.titleQuality * 0.96" in javascript
    assert "missedCapture = backup" in javascript


def test_live_scanner_retains_distinct_one_second_hovers_and_deduplicates_frames() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "inventoryScannerStableCandidate" in javascript
    assert "inventoryScannerLastStableCapture" in javascript
    assert "candidateIsSameHover" in javascript
    assert "repeatsLastStableCapture" in javascript
    assert "following frame to agree" in javascript
    assert "const hash = imageAverageHash(canvas)" in javascript
    assert "inventoryScannerStrongTitleTransition(inventoryScannerStableCandidate, capture)" in javascript
    assert "inventoryScannerPendingHashes.has(captureToken)" in javascript
    assert "inventoryScannerQueue.some((queued) => queued.captureToken === captureToken)" in javascript
    assert "inventoryScannerLastQueuedAt" not in javascript
    assert "end of a scan must never evict earlier hovered items" in javascript


def test_live_scanner_retries_one_saved_frame_only_after_blank_ocr() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "inventoryScannerHoverBackups = new Map()" in javascript
    assert "inventoryScannerHoverBackups.set(backupKey" in javascript
    assert "isBlankRetry: true" in javascript
    assert "!payload?.ocr_text?.trim()" in javascript
    assert "&& backupLooksImproved" in javascript
    assert "imageHashDistance(capture.titleHash, backup.titleHash) >= 12" in javascript
    assert "inventoryScannerQueue.unshift(backup)" in javascript
    assert "Blank read detected. Retrying the saved stable frame." in javascript


def test_scanner_review_queue_has_individual_and_bulk_remove_actions() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert "data-scanner-dismiss-text" in javascript
    assert "data-scanner-dismiss-all" in javascript
    assert "Scanning timing:" in html


def test_stopping_scanner_drains_queued_captures_before_review() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "inventoryScannerStopping = true" in javascript
    assert "Processing ${remaining} remaining capture" in javascript
    assert "finishInventoryScannerReview()" in javascript
    assert "inventoryScannerStopping && inventoryScannerInFlight === 0" in javascript


def test_inventory_scanner_shows_progress_without_exposing_retained_diagnostics() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert "Recent scan diagnostics" not in html
    assert "inventoryScanDiagnosticsOutput" not in html
    assert 'data-action-button="loadInventoryScanDiagnostics"' not in html
    assert "data-scanner-progress-percent" in javascript
    assert "data-scanner-progress-time" in javascript
    assert "data-scanner-progress-bar" in javascript
    assert "inventoryScannerDrainTotal = inventoryScannerSessionCompleted + remaining" in javascript
    assert "inventoryScannerDrainCompleted = inventoryScannerSessionCompleted" in javascript
    assert "captures processed · ${remaining} remaining" in javascript


def test_scanner_uses_inventory_tile_context_to_count_duplicate_titles() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert "inventoryScannerLastContextHash" in javascript
    assert "inventoryScannerLastCountedCaptureToken" in javascript
    assert "contextHash = imageAverageHash(contextCanvas, 24)" in javascript
    assert "titleHash = imageAverageHash(titleCanvas, 32)" in javascript
    assert "inventoryScannerStrongTitleTransition(inventoryScannerStableCandidate, capture)" in javascript
    assert "inventoryScannerSameHover(inventoryScannerLastStableCapture, capture)" in javascript
    assert "return titleDistance < 25 && contextDistance <= 30" in javascript
    assert "return titleDistance < 40 || contextDistance <= 20" in javascript
    assert "imageHashDistance(left.titleHash, right.titleHash) >= 48" in javascript
    assert "imageHashDistance(left.contextHash, right.contextHash) > 40" in javascript
    assert 'document.querySelector("#inventoryImportCategory")?.value !== "Components"' in javascript


def test_manual_inventory_entry_uses_hybrid_catalog_autocomplete() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert 'list="inventoryCatalogSuggestions"' in html
    assert 'id="inventoryCatalogSuggestions"' in html
    assert "data-inventory-catalog-menu" in html
    assert "setupInventoryCatalogAutocomplete()" in javascript
    assert "/api/me/inventory/catalog?" in javascript
    assert "suggestion.item_type" in javascript
    assert "suggestion.item_size" in javascript
    assert "renderSuggestionMenu()" in javascript
    assert "setupInventorySearch();" in javascript
    search_setup = _javascript_function(javascript, "setupInventorySearch")
    assert 'form[data-action="inventorySearch"]' in search_setup
    assert 'addEventListener("keydown"' in search_setup
    assert 'event.key !== "Enter"' in search_setup
    assert "event.preventDefault()" in search_setup
    assert "form.requestSubmit()" in search_setup
    assert 'placeholder="Select a category first" required disabled' in html
    assert 'data-placeholder="Select category first (required)" required' in html
    assert "Select a category before searching the game catalog." in javascript
    assert "nameInput.disabled = !hasCategory" in javascript
    assert "Suggestions use the live Data.p4k and Wiki catalogs." not in html


def test_scanner_review_rows_use_compact_inventory_density() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert 'class="import-name-field"><span>Name</span>' in javascript
    assert 'class="import-type-field"><span>Type</span>' in javascript
    assert 'class="import-quantity-field"><span>Quantity</span>' in javascript
    assert 'class="import-quality-field"><span>Quality</span>' in javascript
    assert 'class="import-scu-field"><span>SCU</span>' in javascript
    assert 'class="import-notes-field"><span>Scanner notes</span>' in javascript
    assert 'class="import-review-list"' in javascript
    assert "<h3>Scanned Items (${items.length})</h3>" in javascript
    assert "existing.item_type = item.item_type || existing.item_type" in javascript
    assert ".inventory-import-row {" in css
    assert ".import-review-list {" in css
    assert "overflow-y: auto" in css
    assert "grid-template-columns: repeat(12, minmax(0, 1fr))" in css
    assert ".import-notes-field { grid-column: span 6; }" in css


def test_missed_scans_can_be_opened_for_manual_review() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    python = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")

    assert "diagnostic_details = await _inventory_scanner_diagnostics(" in python
    assert "data-scanner-review-text" in javascript
    assert "name: ocrText" in javascript
    assert "name: button.dataset.scannerReviewName || ocrText" not in javascript
    assert "Needs review from scanner OCR" in javascript
    assert "stopInventoryScanner(false)" in javascript


def test_retained_scanner_diagnostics_stay_backend_only() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")

    assert "Recent scan diagnostics" not in html
    assert "inventoryScanDiagnosticsOutput" not in html
    assert "loadLatestInventoryScanDiagnostics" not in javascript
    assert 'api("/api/me/inventory/scans/recent")' not in javascript


def test_admin_can_download_latest_scanner_diagnostics_without_exposing_viewer() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    python = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")

    assert 'downloadButton.dataset.adminOnly = ""' in javascript
    assert 'downloadButton.dataset.downloadLatestScan = ""' in javascript
    assert 'if (!currentUser.can_manage_admin || !button) return' in javascript
    assert 'fetch("/api/admin/inventory/scans/latest/download")' in javascript
    assert 'Depends(require_bot_admin)' in python
    assert 'headers={"Content-Disposition": f\'attachment; filename="{filename}"\'}' in python


def test_scanner_diagnostic_retention_is_6_hours() -> None:
    python = (WEB_DIR.parent / "src" / "web.py").read_text(encoding="utf-8")
    cache_python = (WEB_DIR.parent / "src" / "cache.py").read_text(encoding="utf-8")

    assert "SCANNER_DIAGNOSTIC_RETENTION_SECONDS = 6 * 60 * 60" in cache_python
    assert '"retention_hours": SCANNER_DIAGNOSTIC_RETENTION_SECONDS // 3600' in python


def test_save_all_returns_to_station_inventory_after_one_refresh() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'saveImportedInventoryRow(button.closest(".inventory-import-row"), { refresh: false })' in javascript
    assert 'showToolPanel(inventoryTab, "inventory-tool-0")' in javascript
    assert "outputs.inventoryImport.replaceChildren()" in javascript
    assert 'inventoryTab.querySelector(\'[data-tool-id="inventory-tool-0"]\')?.scrollIntoView' in javascript


def test_inventory_clear_actions_use_centered_confirmation_dialog() -> None:
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")

    assert 'title: "Clear station inventory?"' in javascript
    assert 'title: "Clear all inventory?"' in javascript
    assert 'className = "inventory-confirm-backdrop"' in javascript
    assert "window.confirm" not in javascript
    assert ".inventory-confirm-backdrop" in css
    assert "place-items: center" in css


def test_audit_tab_displays_first_party_visitor_analytics() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    assert 'id="visitorAnalyticsOutput"' in html
    assert 'api("/api/audit/visitors")' in javascript
    assert "function renderVisitorAnalytics(data)" in javascript
    assert "Active now" in javascript
    assert "active browsers" in javascript


def test_station_inventory_is_compact_at_partial_desktop_widths() -> None:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    javascript = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    _assert_versioned_app_script(html)
    assert "@media (min-width: 761px) and (max-width: 1200px)" in css
    assert "grid-template-columns: repeat(12, minmax(0, 1fr))" in css
    compact_rules = css.split("@media (min-width: 761px) and (max-width: 1200px)", 1)[1].split("@media", 1)[0]
    primary_columns = re.search(
        r"\.inventory-card-primary\s*\{\s*grid-template-columns:\s*([^;]+);",
        compact_rules,
    )
    assert primary_columns
    assert len(re.findall(r"minmax\(0,\s*[\d.]+fr\)", primary_columns.group(1))) == 5
    assert re.search(
        r"\.inventory-card-secondary\s*\{\s*grid-template-columns:\s*repeat\(3, minmax\(0, 1fr\)\);",
        compact_rules,
    )
    assert 'class="inventory-card-main inventory-card-primary"' in javascript
    assert 'class="inventory-card-main inventory-card-secondary"' in javascript
    assert "min-height: 34px" in css
    assert "min-height: 52px" in css
    assert 'class="inventory-size-field"' in javascript
    assert 'class="inventory-location-field"' in javascript
    assert 'class="inventory-quantity-field"' in javascript
    assert 'class="inventory-quality-field"' in javascript
    assert 'class="inventory-scu-field"' in javascript
    assert 'name="quantity" type="number" min="0" step="1"' in html
    assert 'data-import-quantity type="number" min="0" step="1"' in javascript
    assert "max-height: 520px" in css
    assert "max-height: 440px" in css
    assert "max-height: 360px" in css
