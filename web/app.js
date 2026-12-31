const userPanel = document.querySelector("#userPanel");
const loadingTemplate = document.querySelector("#loadingTemplate");
const discordServerCount = document.querySelector("#discordServerCount");

async function loadDiscordServerCount() {
  if (!discordServerCount) return;
  try {
    const data = await api("/api/bot-stats");
    const count = Number(data.active_servers || 0);
    discordServerCount.innerHTML = `<strong>${number(count)}</strong><span>Discord ${count === 1 ? "server" : "servers"}</span>`;
    discordServerCount.setAttribute("aria-label", `SC Companion is installed in ${count} Discord ${count === 1 ? "server" : "servers"}`);
  } catch (_error) {
    discordServerCount.innerHTML = "<span>Discord count unavailable</span>";
  }
}

const outputs = {
  lookup: document.querySelector("#lookupOutput"),
  savedShips: document.querySelector("#savedShipsOutput"),
  trade: document.querySelector("#tradeOutput"),
  mining: document.querySelector("#miningOutput"),
  industrySplit: document.querySelector("#industrySplitOutput"),
  refineryTimer: document.querySelector("#refineryTimerOutput"),
  refineryOrders: document.querySelector("#refineryOrdersOutput"),
  operationBrief: document.querySelector("#operationBriefOutput"),
  crafting: document.querySelector("#craftingOutput"),
  missions: document.querySelector("#missionsOutput"),
  wikelo: document.querySelector("#wikeloOutput"),
  blueprintImport: document.querySelector("#blueprintImportOutput"),
  savedBlueprints: document.querySelector("#savedBlueprintsOutput"),
  items: document.querySelector("#itemsOutput"),
  lootItems: document.querySelector("#lootItemsOutput"),
  inventory: document.querySelector("#inventoryOutput"),
  inventoryImport: document.querySelector("#inventoryImportOutput"),
  exec: document.querySelector("#execOutput"),
  cz: document.querySelector("#czOutput"),
  audit: document.querySelector("#auditOutput"),
  visitorAnalytics: document.querySelector("#visitorAnalyticsOutput"),
  botServiceAnalytics: document.querySelector("#botServiceAnalyticsOutput"),
  centralReviews: document.querySelector("#centralReviewsOutput"),
  gameDataStatus: document.querySelector("#gameDataStatusOutput"),
  rsiImportHealth: document.querySelector("#rsiImportHealthOutput"),
  intel: document.querySelector("#intelOutput"),
  warbonds: document.querySelector("#warbondOutput"),
  botManagement: document.querySelector("#botManagementOutput"),
};

const appShell = document.querySelector(".app-shell");
const overviewPanel = document.querySelector("#overview");
const standaloneGuide = document.querySelector("#guide");
if (overviewPanel && standaloneGuide) {
  while (standaloneGuide.firstElementChild) {
    overviewPanel.append(standaloneGuide.firstElementChild);
  }
  standaloneGuide.remove();
}

const guideTopics = Array.from(document.querySelectorAll("[data-guide-topic]"));
const guideSections = Array.from(document.querySelectorAll(".guide-section"));

function showGuideTopic(sectionId) {
  guideSections.forEach((section) => {
    section.hidden = section.id !== sectionId;
  });
  guideTopics.forEach((button) => {
    const active = button.dataset.guideTopic === sectionId;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
}

guideTopics.forEach((button) => {
  button.addEventListener("click", () => showGuideTopic(button.dataset.guideTopic));
});
if (guideTopics.length) showGuideTopic(guideTopics[0].dataset.guideTopic);

const mfdThemes = {
  overview: { theme: "overview", label: "RSI HOME SYSTEM" },
  lookup: { theme: "drake", label: "DRAKE INTERPLANETARY" },
  trade: { theme: "grey-market", label: "GREY MARKET EXCHANGE" },
  mining: { theme: "argo", label: "ARGO ASTRONAUTICS" },
  crafting: { theme: "anvil", label: "ANVIL AEROSPACE" },
  missions: { theme: "crusader-missions", label: "CRUSADER INDUSTRIES // CONTRACTS" },
  items: { theme: "origin", label: "ORIGIN JUMPWORKS" },
  inventory: { theme: "rsi", label: "ROBERTS SPACE INDUSTRIES" },
  timers: { theme: "misc", label: "MISC INDUSTRIAL" },
  intel: { theme: "aegis-intel", label: "AEGIS DYNAMICS INTELLIGENCE" },
  admin: { theme: "security", label: "SECURITY AUDIT" },
  "bot-management": { theme: "security", label: "DISCORD BOT CONTROL" },
};

function activateTab(tabId) {
  const panel = document.querySelector(`#${tabId}`);
  const tabButton = document.querySelector(`.tabs button[data-tab="${tabId}"]`);
  if (!panel || !tabButton) return;
  document.querySelectorAll(".tabs button").forEach((item) => item.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach((item) => item.classList.remove("active"));
  tabButton.classList.add("active");
  panel.classList.add("active");
  appShell.classList.toggle("overview-mode", tabId === "overview");
  const mfdTheme = mfdThemes[tabId] || mfdThemes.overview;
  document.body.dataset.mfdTheme = mfdTheme.theme;
  panel.dataset.mfdLabel = mfdTheme.label;
  if (tabId === "lookup") {
    showToolPanel(panel, "lookup-tool-0");
    void loadSavedShips({ quiet: true });
    void loadWarbonds();
  }
  if (tabId === "intel") void loadIntel();
  if (tabId === "bot-management") void loadManageableGuilds();
}

document.querySelectorAll(".tabs button").forEach((button) => {
  button.addEventListener("click", () => activateTab(button.dataset.tab));
});

document.querySelectorAll("[data-overview-tab]").forEach((button) => {
  button.addEventListener("click", () => activateTab(button.dataset.overviewTab));
});

document.addEventListener("click", (event) => {
  const missionLink = event.target.closest("[data-mission-link]");
  if (!missionLink) return;
  event.preventDefault();
  openMissionFromBlueprint(missionLink.dataset.missionLink);
});

function openMissionFromBlueprint(missionName) {
  const form = document.querySelector('form[data-action="missions"]');
  if (!form || !missionName) return;
  activateTab("missions");
  form.querySelector('[name="query"]').value = missionName;
  form.requestSubmit();
  outputs.missions.scrollIntoView({ behavior: "smooth", block: "start" });
}

// Hawaii has no daylight saving time: its calendar day starts at 10:00 UTC.
function homeDayKey(now = Date.now()) {
  return new Date(now - 10 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function selectHomeBackgrounds(pool, day) {
  let seed = 2166136261;
  for (const char of day) seed = Math.imul(seed ^ char.charCodeAt(0), 16777619) >>> 0;
  const shuffled = [...pool];
  for (let i = shuffled.length - 1; i > 0; i--) {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    const j = Math.floor((seed / 4294967296) * (i + 1));
    [shuffled[i], shuffled[j]] = [shuffled[j], shuffled[i]];
  }
  return shuffled.slice(0, 10);
}

const homeImagePool = window.homeImagePool || [{ wide: "gallery-01.webp" }];
let homeSelectionDay = homeDayKey();
let homeBackgrounds = selectHomeBackgrounds(homeImagePool, homeSelectionDay);
const homeBackgroundLayers = Array.from(document.querySelectorAll(".home-background-layer"));
const homeSlideButtons = Array.from(document.querySelectorAll("[data-home-slide]"));
const homeCarouselToggle = document.querySelector("[data-home-carousel-toggle]");
const reduceMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
let homeSlideIndex = Math.floor(Math.random() * homeBackgrounds.length);
let homeLayerIndex = 0;
let homeCarouselTimer = null;
let homeCarouselPaused = reduceMotionQuery.matches;
let homeImageRequest = 0;

function homeBackgroundSize() {
  if (window.matchMedia("(max-width: 680px)").matches) return "mobile";
  if (window.matchMedia("(max-width: 1200px)").matches) return "tablet";
  return "wide";
}

function homeBackgroundUrl(index) {
  const background = homeBackgrounds[index];
  return `/assets/media/home/${background[homeBackgroundSize()] || background.wide}`;
}

function updateHomeSlideControls() {
  homeSlideButtons.forEach((button, index) => {
    button.hidden = index >= homeBackgrounds.length;
    const active = index === homeSlideIndex;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  if (!homeCarouselToggle) return;
  homeCarouselToggle.textContent = homeCarouselPaused ? "Play" : "Pause";
  homeCarouselToggle.setAttribute("aria-label", `${homeCarouselPaused ? "Resume" : "Pause"} background rotation`);
}

function showHomeBackground(index, immediate = false) {
  if (!homeBackgroundLayers.length || !homeBackgrounds.length) return;
  const request = ++homeImageRequest;
  homeSlideIndex = (index + homeBackgrounds.length) % homeBackgrounds.length;
  const nextLayerIndex = immediate ? homeLayerIndex : 1 - homeLayerIndex;
  const nextLayer = homeBackgroundLayers[nextLayerIndex];
  const image = new Image();
  image.addEventListener("load", () => {
    if (request !== homeImageRequest) return;
    nextLayer.style.backgroundImage = `url("${image.src}")`;
    homeBackgroundLayers.forEach((layer, layerIndex) => layer.classList.toggle("active", layerIndex === nextLayerIndex));
    homeLayerIndex = nextLayerIndex;
    updateHomeSlideControls();
  }, { once: true });
  image.src = homeBackgroundUrl(homeSlideIndex);
}

function restartHomeCarousel() {
  window.clearInterval(homeCarouselTimer);
  homeCarouselTimer = null;
  if (homeCarouselPaused || reduceMotionQuery.matches) return;
  homeCarouselTimer = window.setInterval(() => showHomeBackground(homeSlideIndex + 1), 10000);
}

homeSlideButtons.forEach((button) => {
  button.addEventListener("click", () => {
    showHomeBackground(Number(button.dataset.homeSlide));
    restartHomeCarousel();
  });
});

homeCarouselToggle?.addEventListener("click", () => {
  homeCarouselPaused = !homeCarouselPaused;
  updateHomeSlideControls();
  restartHomeCarousel();
});

let homeResizeTimer = null;
window.addEventListener("resize", () => {
  window.clearTimeout(homeResizeTimer);
  homeResizeTimer = window.setTimeout(() => showHomeBackground(homeSlideIndex, true), 150);
});

function refreshHomeDay() {
  const day = homeDayKey();
  if (day === homeSelectionDay) return;
  homeSelectionDay = day;
  homeBackgrounds = selectHomeBackgrounds(homeImagePool, day);
  showHomeBackground(0, true);
  updateHomeSlideControls();
  restartHomeCarousel();
}

let homeDayTimer;
function scheduleHomeDay() {
  window.clearTimeout(homeDayTimer);
  refreshHomeDay();
  const now = Date.now();
  const dayMs = 24 * 60 * 60 * 1000;
  const nextMidnight = (Math.floor((now - 10 * 60 * 60 * 1000) / dayMs) + 1) * dayMs + 10 * 60 * 60 * 1000;
  homeDayTimer = window.setTimeout(scheduleHomeDay, nextMidnight - now + 50);
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) scheduleHomeDay();
});
scheduleHomeDay();

showHomeBackground(homeSlideIndex, true);
updateHomeSlideControls();
restartHomeCarousel();

initToolMenus();

document.querySelectorAll("form[data-action]").forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    await handleForm(form.dataset.action, form);
  });
});

document.querySelector("[data-action-button='clearExec']").addEventListener("click", async () => {
  await api("/api/exec/override", { method: "DELETE", admin: true });
  await loadTimers();
});

document.querySelector("[data-action-button='refreshAudit']").addEventListener("click", loadAudit);
document.querySelector("[data-action-button='refreshBotManagement']")?.addEventListener("click", loadManageableGuilds);
document.querySelector("#managedGuildSelect")?.addEventListener("change", (event) => loadGuildBotConfiguration(event.target.value));
document.querySelector("[data-action-button='refreshIntel']")?.addEventListener("click", () => loadIntel(true));
document.querySelector("[data-action-button='refreshWarbonds']")?.addEventListener("click", () => loadWarbonds(true));
document.querySelector("#auditActionType")?.addEventListener("change", loadAudit);
document.querySelector("#auditSort")?.addEventListener("change", loadAudit);
document.querySelector("#auditLimit")?.addEventListener("change", loadAudit);
document.querySelector("[data-action-button='refreshBlueprints']").addEventListener("click", loadSavedBlueprints);
document.querySelector("[data-action-button='refreshRefineryOrders']")?.addEventListener("click", loadRefineryOrders);
document.querySelector("[data-action-button='refreshShips']").addEventListener("click", loadSavedShips);
document.querySelector("[data-action-button='backToOverview']").addEventListener("click", () => activateTab("overview"));
document.querySelector("[data-action-button='refreshInventory']").addEventListener("click", loadInventory);
document.querySelector("[data-action-button='exportInventory']").addEventListener("click", exportInventory);
document.querySelector("[data-action-button='clearStationInventory']").addEventListener("click", clearStationInventory);
document.querySelector("[data-action-button='clearAllInventory']").addEventListener("click", clearAllInventory);
document.querySelector("[data-action-button='matchInventoryText']").addEventListener("click", importInventoryText);
document.querySelector("[data-action-button='startInventoryScanner']").addEventListener("click", startInventoryScanner);
document.querySelector("[data-action-button='stopInventoryScanner']").addEventListener("click", stopInventoryScanner);
document.querySelector("[data-action-button='importRsiPledges']").addEventListener("click", importRsiPledgesFromBrowser);
document.querySelector("#rsiPledgeImport").addEventListener("change", importRsiPledgeFiles);
document.querySelector("#blueprintImageImport").addEventListener("change", importBlueprintImages);
document.querySelector("[data-action-button='matchBlueprintText']").addEventListener("click", importBlueprintText);
document.querySelector("[data-action-button='startBlueprintScanner']").addEventListener("click", startBlueprintScanner);
document.querySelector("[data-action-button='scanBlueprintFrame']").addEventListener("click", scanBlueprintFrame);
document.querySelector("[data-action-button='stopBlueprintScanner']").addEventListener("click", stopBlueprintScanner);
window.addEventListener("beforeunload", () => { stopInventoryScanner(false); stopBlueprintScanner(); });
window.addEventListener("pagehide", () => { stopInventoryScanner(false); stopBlueprintScanner(); });

let currentUser = { authenticated: false };
let guildConfigurationRequest = 0;
let savedBlueprintNames = new Set();
let blueprintScannerStream = null;
const blueprintScannerCrop = { x: 0.1, y: 0.1, width: 0.8, height: 0.8 };
let inventoryMaterialTotals = new Map();
let inventoryTypeFilters = new Map();
let savedShipTypes = new Map();
let inventoryScannerStream = null;
let inventoryScannerCrop = null;
let inventoryScannerDrag = null;
let inventoryScannerTimer = null;
let inventoryImportItems = [];
let inventoryScannerHistory = [];
let inventoryScannerStatus = "";
let inventoryScannerInFlight = 0;
// Keep one request in flight per browser. Each ONNX OCR engine uses the
// service's CPU threads internally, so overlapping engines increase latency.
const inventoryScannerMaxInFlight = 1;
const inventoryScannerRequestTimeoutMs = 20000;
const inventoryScannerRequestAttempts = 2;
let inventoryScannerPendingHashes = new Set();
let inventoryScannerCaptureBusy = false;
let inventoryScannerQueue = [];
const inventoryScannerQueueLimit = 50;
let inventoryScannerGeneration = 0;
let inventoryScannerStopping = false;
let inventoryScannerStableCandidate = null;
let inventoryScannerLastStableCapture = null;
let inventoryScannerHoverBackups = new Map();
let inventoryScannerQueueFullCount = 0;
let inventoryScannerProgressTimer = null;
let inventoryScannerProcessingStartedAt = 0;
let inventoryScannerSessionCompleted = 0;
let inventoryScannerFailedCaptures = [];
let inventoryScannerDrainTotal = 0;
let inventoryScannerDrainCompleted = 0;
let inventoryScannerLastTiming = null;
let inventoryScannerLastHash = "";
let inventoryScannerLastContextHash = "";
let inventoryScannerLastCountedKey = "";
let inventoryScannerLastCountedCaptureToken = "";
let inventoryScannerTitleBox = "";
let inventoryScannerEmptyReadStreak = 0;
let inventoryScannerReadyToCount = true;
let inventoryScannerDiagnosticSessionId = "";
let inventoryScannerDiagnosticStartedAt = 0;
let inventoryScannerCaptureIndex = 0;
const inventoryScannerSpacingInput = document.querySelector("#inventoryScannerSpacing");
if (inventoryScannerSpacingInput?.value === "3500") inventoryScannerSpacingInput.value = "350";
if (inventoryScannerSpacingInput) inventoryScannerSpacingInput.min = "250";
const inventoryScannerCropKey = "gameAssist.inventoryScannerCrop.tooltipAnchor.v5";
const inventoryCategoryTypes = {
  Armor: ["Helmet", "Core", "Arm Armor", "Leg Armor", "Backpack", "Undersuit"],
  Clothing: ["Hat", "Jacket", "Shirt", "Pants", "Footwear", "Gloves"],
  Weapons: ["Primary", "Sidearm", "Melee", "Special", "Attachments"],
  Utility: ["Medical", "Multitool", "Tool", "Mining", "Salvage", "Container"],
  Ammunition: ["Magazine", "Battery", "Ammunition"],
  Components: [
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
  ],
  Sustenance: ["Food", "Drink"],
  Commodities: ["Harvestable", "Ore", "Refined Material", "Commodity"],
  Other: ["Paint", "Flair", "Collectible", "Container", "Other"],
  "Mission Items": ["Contract Item", "Mission Item"],
};
const inventoryCategories = Object.keys(inventoryCategoryTypes);
const shipDisplayPrefixes = [
  "Aegis ",
  "Anvil ",
  "Argo ",
  "Banu ",
  "Crusader ",
  "Drake ",
  "Esperia ",
  "Gatac ",
  "Greycat ",
  "Kruger ",
  "MISC ",
  "Mirai ",
  "Origin ",
  "RSI ",
  "Roberts Space Industries ",
  "Tumbril ",
];

setupInventoryScannerOverlay();
setupStaticInventorySelects();
setupInventoryCatalogAutocomplete();
setupInventorySearch();
setupLootItemAutocomplete();
setupWikeloAutocomplete();
setupLootReportForm();

function initToolMenus() {
  document.querySelectorAll(".tab-panel").forEach((tab) => {
    if (tab.id === "overview") return;
    const tools = Array.from(tab.querySelectorAll(":scope > .panel, :scope > form.panel, :scope > .two-column > .panel, :scope > .two-column > form.panel"));
    if (!tools.length) return;
    const menu = document.createElement("div");
    menu.className = "tool-menu";
    tools.forEach((tool, index) => {
      const title = tool.querySelector("h2")?.textContent?.trim() || `Section ${index + 1}`;
      const id = `${tab.id}-tool-${index}`;
      tool.classList.add("tool-panel");
      tool.dataset.toolId = id;
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.toolTarget = id;
      button.textContent = title;
      if (tool.matches("[data-change-admin-only]")) {
        button.dataset.changeAdminOnly = "";
        button.hidden = true;
      }
      button.addEventListener("click", async () => {
        const scannerName = tool.classList.contains("blueprint-import")
          ? "Blueprint Scanner"
          : tool.classList.contains("inventory-import")
            ? "Inventory Scanner"
            : "";
        if (scannerName && !tool.classList.contains("active")) {
          await showScannerWorkInProgressNotice(scannerName);
        }
        toggleToolPanel(tab, id);
        if (tool.classList.contains("warbond-tracker")) void loadWarbonds();
      });
      menu.append(button);
    });
    tab.prepend(menu);
    updateToolContainers(tab);
  });
}

function toggleToolPanel(tab, id) {
  const target = tab.querySelector(`[data-tool-id="${cssEscape(id)}"]`);
  const shouldOpen = target && !target.classList.contains("active");
  tab.querySelectorAll(".tool-panel").forEach((panel) => panel.classList.remove("active"));
  tab.querySelectorAll("[data-tool-target]").forEach((button) => button.classList.remove("active"));
  if (shouldOpen) {
    target.classList.add("active");
    tab.querySelector(`[data-tool-target="${cssEscape(id)}"]`)?.classList.add("active");
  }
  updateToolContainers(tab);
}

function showToolPanel(tab, id) {
  const target = tab.querySelector(`[data-tool-id="${cssEscape(id)}"]`);
  if (!target) return;
  tab.querySelectorAll(".tool-panel").forEach((panel) => panel.classList.remove("active"));
  tab.querySelectorAll("[data-tool-target]").forEach((button) => button.classList.remove("active"));
  target.classList.add("active");
  tab.querySelector(`[data-tool-target="${cssEscape(id)}"]`)?.classList.add("active");
  updateToolContainers(tab);
}

async function openLookupLink(missionFacets) {
  const hash = window.location.hash;
  const params = new URLSearchParams(hash.slice(1));
  const action = params.get("tool");
  const lookupActions = ["ship", "commodity", "trade", "mining", "blueprints", "missions", "wikelo", "items", "lootItems"];
  if (!lookupActions.includes(action)) return;

  const form = document.querySelector(`form[data-action="${action}"]`);
  const tab = form?.closest(".tab-panel");
  if (!tab) return;
  activateTab(tab.id);
  showToolPanel(tab, form.dataset.toolId);

  if (action === "missions") await missionFacets;
  if (window.location.hash !== hash) return;

  form.reset();
  let hasSearch = false;
  for (const field of form.elements) {
    const value = params.get(field.name);
    if (!value?.trim() || !field.matches("input, select")) continue;
    if (field instanceof HTMLSelectElement) {
      const option = Array.from(field.options).find((item) => item.value.toLowerCase() === value.toLowerCase());
      if (option) {
        field.value = option.value;
      } else if (field.hasAttribute("data-mission-facet") || field.name === "stay_system") {
        field.add(new Option(value, value, false, true));
      }
    } else {
      field.value = value;
    }
    hasSearch = true;
  }
  if (hasSearch) form.requestSubmit();
}

function updateToolContainers(tab) {
  tab.querySelectorAll(":scope > .two-column").forEach((container) => {
    container.classList.toggle("has-active-tool", Boolean(container.querySelector(".tool-panel.active")));
  });
}

async function handleForm(action, form) {
  const data = Object.fromEntries(new FormData(form).entries());
  try {
    if (action === "ship") {
      setLoading(outputs.lookup);
      await loadSavedShips({ quiet: true });
      const params = shipSearchParams(data);
      renderCards(outputs.lookup, await api(`/api/ships?${params}`), renderShip);
    }
    if (action === "commodity") {
      setLoading(outputs.trade);
      const params = queryParams(data, ["purchase_system", "sell_system"]);
      renderCards(outputs.trade, [await api(`/api/commodities/${encodeURIComponent(data.name)}?${params}`)], renderCommodity);
    }
    if (action === "trade") {
      setLoading(outputs.trade);
      const params = queryParams(data, ["starting_point", "ship", "investment", "max_stops", "stay_system", "circular_only"]);
      const route = await api(`/api/trade/routes?${params}`);
      renderCards(outputs.trade, [route], (item) => renderTrade(item, data));
    }
    if (action === "mining") {
      setLoading(outputs.mining);
      const params = queryParams(data, ["system", "planet"]);
      renderCards(outputs.mining, [await api(`/api/mining/${encodeURIComponent(data.material)}?${params}`)], renderMining);
    }
    if (action === "miningCommunity") {
      await api("/api/mining/community", { method: "POST", body: data, admin: true });
      outputs.mining.innerHTML = stateMessage("Community location saved.");
    }
    if (action === "industrySplit") {
      renderCrewSplit(data);
    }
    if (action === "refineryTimer") {
      await renderRefineryCompletion(data);
    }
    if (action === "operationBrief") {
      renderOperationBrief(data);
    }
    if (action === "blueprints") {
      setLoading(outputs.crafting);
      const params = queryParams(data, ["query", "category", "material", "mission_type", "contractor", "location"]);
      await loadSavedBlueprints({ quiet: true });
      renderCards(outputs.crafting, await api(`/api/blueprints?${params}`), renderBlueprint);
    }
    if (action === "missions") {
      setLoading(outputs.missions);
      await loadMissionResults(form, 1);
    }
    if (action === "wikelo") {
      setLoading(outputs.wikelo);
      const items = await api(`/api/missions/wikelo?query=${encodeURIComponent(data.query)}`);
      renderCards(outputs.wikelo, items, renderWikeloMission);
    }
    if (action === "items") {
      setLoading(outputs.items);
      const params = queryParams(data, ["query", "category", "section", "size", "location"]);
      renderCards(outputs.items, await api(`/api/items?${params}`), renderItem);
    }
    if (action === "lootItems") {
      setLoading(outputs.lootItems);
      const result = await api(`/api/loot/items?query=${encodeURIComponent(data.query)}`);
      renderCards(outputs.lootItems, [result], renderLootItem);
    }
    if (action === "inventorySearch") {
      await loadInventory();
    }
    if (action === "inventoryAdd") {
      await api("/api/me/inventory", { method: "POST", body: cleanInventoryForm(data) });
      form.reset();
      form.querySelector('[name="quantity"]').value = "1";
      await loadInventory();
    }
    if (action === "execOverride") {
      await api("/api/exec/override", { method: "POST", body: data, admin: true });
      await loadTimers();
    }
  } catch (error) {
    outputForAction(action).innerHTML = errorMessage(error.message);
  }
}

async function api(path, options = {}) {
  const headers = {};
  if (options.body) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: options.method || "GET",
    headers,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.detail || `Request failed with ${response.status}`);
  }
  return payload;
}

function queryParams(data, keys) {
  const params = new URLSearchParams();
  keys.forEach((key) => {
    const value = data[key];
    if (value !== undefined && String(value).trim()) params.set(key, value);
  });
  return params.toString();
}

function setLoading(target) {
  target.replaceChildren(loadingTemplate.content.cloneNode(true));
}

function renderCards(target, items, renderer) {
  if (!items.length) {
    target.innerHTML = stateMessage("No results found.");
    return;
  }
  target.innerHTML = items.map(renderer).join("");
  bindSectionToggles(target);
  bindBlueprintButtons(target);
  bindShipButtons(target);
  target.querySelectorAll("[data-quality-row]").forEach((row) => {
    updateBlueprintQualityRow(row);
    row.querySelector("[data-quality-slider]")?.addEventListener("input", () => updateBlueprintQualityRow(row));
    row.querySelector("[data-quality-number]")?.addEventListener("input", (event) => {
      const slider = row.querySelector("[data-quality-slider]");
      slider.value = Math.max(0, Math.min(1000, Number(event.target.value) || 0));
      updateBlueprintQualityRow(row);
    });
  });
}

function card(title, rows, footer = "") {
  const body = definitionList(rows);
  return `<article class="result-card"><h3>${escapeHtml(title)}</h3>${body}${footer}</article>`;
}

function definitionList(rows) {
  const body = rows
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([label, value]) => `<dt>${escapeHtml(label)}</dt><dd>${formatValue(value)}</dd>`)
    .join("");
  return `<dl>${body}</dl>`;
}

function renderShip(ship) {
  const displayName = shipDisplayName(ship.name);
  const ownershipType = savedShipTypes.get(displayName) || savedShipTypes.get(ship.name);
  const action = currentUser.authenticated
    ? `<div class="ship-actions" data-ship-actions="${escapeAttribute(displayName)}">
        ${shipOwnershipButton(ship, "pledged", ownershipType, displayName)}
        ${shipOwnershipButton(ship, "loaner", ownershipType, displayName)}
        ${shipOwnershipButton(ship, "in_game", ownershipType, displayName)}
      </div>`
    : `<span class="state">Log in with Discord to save this ship.</span>`;
  const summary = [
    ["Manufacturer", ship.manufacturer],
    ["Role", [ship.career, ship.role].filter(Boolean).join(" / ")],
    ["Type", ship.vehicle_type],
    ["Size", ship.size],
    ["Status", ship.status],
    ["Cargo", ship.cargo_capacity ? `${ship.cargo_capacity} SCU` : null],
  ];
  const details = [
    ["Crew", ship.crew],
    ["Dimensions", [ship.length && `${ship.length}m L`, ship.beam && `${ship.beam}m W`, ship.height && `${ship.height}m H`].filter(Boolean).join(" / ")],
    ["Description", ship.description],
  ];
  const pledge = [
    ["Availability", pledgeAvailability(ship.pledge)],
    ["Pledge price", ship.pledge?.price ? `${ship.pledge.price} ${ship.pledge.currency}` : "Not published"],
    ["Warbond", ship.pledge?.warbond_price ? `${ship.pledge.warbond_price} ${ship.pledge.currency}` : null],
    ["Package", ship.pledge?.package_price ? `${ship.pledge.package_price} ${ship.pledge.currency}` : null],
    ["Ship page", ship.pledge?.pledge_url ? link(ship.pledge.pledge_url, "Open official RSI ship page") : null],
    ["Availability check", "Updates daily from RSI and UEX pledge-store data"],
  ];
  const purchases = [
    ["In-game purchase", ship.purchases?.map((item) => `${number(item.price)} aUEC at ${escapeHtml(item.terminal_name)}`).join("<br>") || (ship.purchase_data_available === false ? "Purchase data temporarily unavailable" : "No purchase locations found")],
    ["Source", link(ship.source_url, ship.source_name)],
  ];
  return `<article class="result-card" data-ship-card="${escapeAttribute(displayName)}">
    <div class="ship-card-layout">
      <div class="ship-card-main">
        <h3>${escapeHtml(displayName)}</h3>
        ${definitionList(summary)}
        <div class="section-toggle">
          <button type="button" data-section-target="details">Details</button>
          <button type="button" data-section-target="pledge">Pledge</button>
          <button type="button" data-section-target="purchase">In-game</button>
          <button type="button" data-section-target="ownership">Ownership</button>
        </div>
        <div class="detail-section" data-section="details">${definitionList(details)}</div>
        <div class="detail-section" data-section="pledge">${definitionList(pledge)}</div>
        <div class="detail-section" data-section="purchase">${definitionList(purchases)}</div>
        <div class="detail-section" data-section="ownership"><div class="card-actions">${action}</div></div>
      </div>
      <div class="ship-image-frame">
        ${ship.image_url ? `<img src="${escapeAttribute(ship.image_url)}" alt="${escapeAttribute(displayName)}">` : `<span class="ship-image-placeholder">No image</span>`}
      </div>
    </div>
  </article>`;
}

function shipOwnershipButton(ship, type, currentType, displayName = shipDisplayName(ship.name)) {
  const label = {
    pledged: "Pledged",
    loaner: "Loaner",
    in_game: "In-game",
  }[type];
  const prefix = currentType === type ? "Add another: " : "";
  return `<button type="button" data-ship-save="${escapeAttribute(type)}" data-ship='${escapeAttribute(JSON.stringify({
    name: displayName,
    ownership_type: type,
    manufacturer: ship.manufacturer,
    role: [ship.career, ship.role].filter(Boolean).join(" / "),
    vehicle_type: ship.vehicle_type,
    size: ship.size,
    status: ship.status,
    cargo_capacity: ship.cargo_capacity,
    source_name: ship.source_name,
    source_url: ship.source_url,
    image_url: ship.image_url,
    increment: true,
  }))}'>${prefix}${label}</button>`;
}

function shipDisplayName(name) {
  const value = String(name || "").replace(/\s+/g, " ").trim();
  const prefix = shipDisplayPrefixes.find((item) => value.startsWith(item));
  return prefix ? value.slice(prefix.length).trim() : value;
}

function renderCommodity(item) {
  return card(item.name, [
    ["Code", item.code],
    ["Type", item.kind],
    ["Average buy", money(item.average_buy_price)],
    ["Average sell", money(item.average_sell_price)],
    ["Flags", ["illegal", "mineral", "raw", "refined", "harvestable"].filter((key) => item[`is_${key}`]).join(", ")],
    ["Buy from", marketList(item.buy_from)],
    ["Sell to", marketList(item.sell_to)],
  ]);
}

function renderMining(item) {
  if (item.result_type === "multi_mining_signatures") {
    return renderMiningSignatureMatch(item);
  }
  return card(item.material_name, [
    ["Code", item.code],
    ["Type", item.kind],
    ["Refined sell", money(item.refined_sell_price)],
    ["Raw sell", money(item.raw_sell_price)],
    ["Flags", [
      item.is_harvestable && "Harvestable",
      item.is_volatile_qt && "QT sensitive",
      item.is_volatile_time && "Time sensitive",
      item.is_explosive && "Explosive",
    ].filter(Boolean).join(", ")],
    ["Rock signatures", rockSignatureClusters(item.rock_signatures)],
    ["Locations", locationGroups(item.location_groups)],
    ["Source", link(item.source_url, item.source_name)],
  ]);
}

function renderMiningSignatureMatch(item) {
  return card(item.material_name, [
    ["Search", escapeHtml(item.query)],
    ["Materials", item.materials?.join(", ")],
    ["Best location matches", item.ranked_locations?.slice(0, 12).map((entry) => `${escapeHtml([entry.system, entry.location].filter(Boolean).join(" / "))}: ${escapeHtml(entry.materials.join(", "))}`).join("<br>")],
    ["Rock signatures", rockSignatureClusters(item.rock_signatures)],
    ["Not found", item.missing?.map(escapeHtml).join(", ")],
    ["Source", item.source_name],
  ]);
}

function rockSignatureClusters(signatures) {
  if (!signatures?.length) return "";
  return signatures.slice(0, 10).map((signature) => {
    const clusters = [1, 2, 3, 4, 5, 6].map((count) => `${count}x ${number(signature * count)}`);
    return `${number(signature)}: ${clusters.join(" | ")}`;
  }).join("<br>");
}

function renderBlueprint(item) {
  const isOwned = savedBlueprintNames.has(item.name);
  const craftability = blueprintCraftability(item);
  const action = currentUser.authenticated
    ? `<button type="button" data-blueprint-toggle="${escapeAttribute(item.name)}" data-blueprint='${escapeAttribute(JSON.stringify({
      name: item.name,
      category: item.category,
      source_name: item.source_name,
      source_url: item.source_url,
    }))}'>${isOwned ? "Remove from Mine" : "Save to Mine"}</button>`
    : `<span class="state">Log in with Discord to save this blueprint.</span>`;
  return card(item.name, [
    ["Inventory", craftability],
    ["Category", item.category],
    ["Size", item.component_size],
    ["Craft time", item.craft_time_seconds ? `${Math.round(item.craft_time_seconds / 60)} min` : null],
    ["Tiers", item.tiers],
    ["Ingredients", item.ingredients?.map((ing) => escapeHtml(`${ing.quantity || ""} ${ing.unit || ""} ${ing.name}`.trim())).join("<br>")],
    ["Missions", item.missions?.slice(0, 8).map((mission) => {
      const missionName = escapeHtml(mission.name);
      return `${escapeHtml(mission.contractor || "Unknown")}: <a href="#missions" data-mission-link="${escapeAttribute(mission.name)}">${missionName}</a>`;
    }).join("<br>")],
  ], `${blueprintQualityPlanner(item)}<div class="card-actions">${action}</div>`);
}

function blueprintQualityPlanner(item) {
  const ingredients = (item.ingredients || []).filter((ingredient) => ingredient.quality_effects?.length);
  if (!ingredients.length) return "";
  return `<section class="blueprint-quality-planner">
    <h4>Material Quality Planner</h4>
    <p>Adjust each material quality to preview its finished-item stat.</p>
    ${ingredients.map((ingredient) => {
      const quality = Math.max(Number(ingredient.min_quality || 0), 500);
      const amount = `${ingredient.quantity ?? "?"} ${ingredient.unit || "SCU"}`;
      return `<div class="blueprint-quality-row" data-quality-row>
        <div><strong>${escapeHtml(ingredient.slot || ingredient.name)}</strong><span>${escapeHtml(ingredient.name)} · ${escapeHtml(amount)}</span></div>
        <label>Quality <input type="range" min="0" max="1000" step="1" value="${quality}" data-quality-slider><input class="blueprint-quality-number" type="number" min="0" max="1000" step="1" value="${quality}" data-quality-number aria-label="${escapeAttribute(ingredient.name)} quality"></label>
        <div class="blueprint-quality-effects" data-quality-effects='${escapeAttribute(JSON.stringify(ingredient.quality_effects))}'></div>
      </div>`;
    }).join("")}
  </section>`;
}

function updateBlueprintQualityRow(row) {
  const slider = row.querySelector("[data-quality-slider]");
  const numberInput = row.querySelector("[data-quality-number]");
  const target = row.querySelector("[data-quality-effects]");
  if (!slider || !target) return;
  const quality = Number(slider.value);
  numberInput.value = quality;
  const effects = JSON.parse(target.dataset.qualityEffects || "[]");
  const byStat = new Map();
  for (const effect of effects) {
    const distance = effect.effect_type === "unquantified"
      ? Infinity
      : Math.max(0, Number(effect.quality_min) - quality, quality - Number(effect.quality_max));
    if (!byStat.has(effect.stat) || distance < byStat.get(effect.stat).distance) {
      byStat.set(effect.stat, { effect, distance });
    }
  }
  target.innerHTML = [...byStat.values()].map(({effect}) => {
    if (effect.effect_type === "unquantified") {
      return `<span>${escapeHtml(effect.stat)} <strong>Numerical range unavailable</strong></span>`;
    }
    const min = Number(effect.quality_min);
    const max = Number(effect.quality_max);
    const progress = max === min ? 1 : Math.max(0, Math.min(1, (quality - min) / (max - min)));
    const modifier = Number(effect.modifier_at_min) + progress * (Number(effect.modifier_at_max) - Number(effect.modifier_at_min));
    const value = effect.effect_type === "additive"
      ? `${modifier >= 0 ? "+" : ""}${Math.round(modifier)}`
      : `×${modifier.toFixed(3)} (${((modifier - 1) * 100).toFixed(1)}%)`;
    return `<span>${escapeHtml(effect.stat)} <strong>${value}</strong></span>`;
  }).join("");
}

function renderBlueprintImportMatches(payload) {
  const matches = payload.matches || [];
  const ocrWarning = payload.ocr_available === false
    ? `<div class="error">${escapeHtml(payload.ocr_error || "OCR is not available.")}</div>`
    : "";
  const textPreview = payload.ocr_text
    ? `<details class="ocr-preview"><summary>Recognized text</summary><pre>${escapeHtml(payload.ocr_text.slice(0, 4000))}</pre></details>`
    : "";
  if (!matches.length) {
    outputs.blueprintImport.innerHTML = `${ocrWarning}${stateMessage("No blueprint matches found. Try a clearer screenshot or paste copied text.")}${textPreview}`;
    return;
  }
  outputs.blueprintImport.innerHTML = `${ocrWarning}<div class="import-review">
    <div class="panel-heading">
      <h3>${matches.length} possible blueprint${matches.length === 1 ? "" : "s"}</h3>
      <button type="button" data-blueprint-save-all>Save All</button>
    </div>
    ${matches.map((item) => `<article class="import-match">
      <div>
        <strong>${escapeHtml(item.name)}</strong>
        <span>${escapeHtml([item.category, item.component_size, `${Math.round(Number(item.confidence || 0) * 100)}% match`].filter(Boolean).join(" | "))}</span>
        <small>Matched: ${escapeHtml(item.matched_text || "")}</small>
      </div>
      <button type="button" data-blueprint-import-save='${escapeAttribute(JSON.stringify({
        name: item.name,
        category: item.category,
        source_name: item.source_name,
        source_url: item.source_url,
      }))}'>Save</button>
    </article>`).join("")}
  </div>${textPreview}`;
  bindBlueprintImportButtons(outputs.blueprintImport);
}

function renderItem(item) {
  return card(item.name, [
    ["Section", item.section],
    ["Category", item.category],
    ["Company", item.company_name],
    ["Size", item.size],
    ["Purchases", item.purchases?.map((purchase) => `${money(purchase.price)} at ${escapeHtml(purchase.terminal_name)}`).join("<br>")],
    ["Source", link(item.source_url, item.source_name)],
  ]);
}

function renderLootItem(item) {
  const pricing = [
    item.marketplace_sell_average !== null && item.marketplace_sell_average !== undefined
      ? `Player marketplace average: ${money(item.marketplace_sell_average)}`
      : null,
    item.terminal_sell_average !== null && item.terminal_sell_average !== undefined
      ? `Terminal sell average: ${money(item.terminal_sell_average)}`
      : null,
  ].filter(Boolean).join("<br>") || "No current UEX price average found.";
  const sightings = (item.community_sightings || []).slice(0, 5).map((sighting) => {
    sighting.location_type = sighting.location_type || sighting.celestial_body;
    sighting.reviewed_at = sighting.latest_confirmed_at || sighting.reviewed_at;
    const details = [sighting.location_type, sighting.game_version].filter(Boolean).join(" Â· ");
    const approved = sighting.reviewed_at
      ? ` Â· approved ${new Date(Number(sighting.reviewed_at) * 1000).toLocaleDateString()}`
      : "";
    return `<strong>${escapeHtml(sighting.location)}</strong>${details ? ` â€” ${escapeHtml(details)}` : ""}${escapeHtml(approved)}`;
  }).join("<br>") || "No community sighting has been approved for this item yet.";
  return card(item.name, [
    ["Lootable", "Yes — game catalog flag"],
    ["Type", item.classification],
    ["Category", item.category],
    ["Manufacturer", item.manufacturer],
    ["Size", item.size],
    ["Rarity", item.rarity],
    ["Game version", item.game_version],
    ["UEX pricing", pricing],
    ["Approved community sightings", sightings],
    ["Links", `${link(item.wiki_url, "Star Citizen Wiki")} · ${link(item.uex_url, "Live prices on UEX")}`],
  ], item.description ? `<p class="result-source">${escapeHtml(item.description)}</p>` : "");
}

function setupLootItemAutocomplete() {
  const form = document.querySelector('form[data-action="lootItems"]');
  const input = form?.querySelector('[name="query"]');
  const datalist = document.querySelector("#lootItemSuggestions");
  const status = form?.querySelector("[data-loot-autocomplete-status]");
  if (!form || !input || !datalist) return;
  let timer = null;
  let requestNumber = 0;
  const load = async () => {
    const query = input.value.trim();
    if (query.length < 2) {
      datalist.replaceChildren();
      if (status) status.textContent = "Type at least two characters for suggestions.";
      return;
    }
    const currentRequest = ++requestNumber;
    try {
      const names = await api(`/api/autocomplete/loot-items?query=${encodeURIComponent(query)}`);
      if (currentRequest !== requestNumber) return;
      datalist.replaceChildren(...names.map((name) => {
        const option = document.createElement("option");
        option.value = name;
        return option;
      }));
      if (status) status.textContent = names.length
        ? `${names.length} lootable match${names.length === 1 ? "" : "es"}. Select one or keep typing.`
        : "No lootable matches yet.";
    } catch (error) {
      if (status) status.textContent = `Suggestions unavailable: ${error.message}`;
    }
  };
  input.addEventListener("input", () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(load, 180);
  });
}

function setupLootReportForm() {
  const form = document.querySelector("#lootReportForm");
  const status = document.querySelector("#lootReportStatus");
  if (!form) return;
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector('button[type="submit"]');
    const values = Object.fromEntries(new FormData(form).entries());
    button.disabled = true;
    if (status) status.textContent = "Submitting report…";
    try {
      const result = await api("/api/loot/reports", { method: "POST", body: values });
      form.reset();
      if (status) status.textContent = `Report #${result.report_id} is waiting for moderator review. Thank you.`;
    } catch (error) {
      if (status) status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

function renderTrade(route, request = {}) {
  const profit = route.legs.reduce((sum, leg) => sum + Number(leg.profit || 0), 0);
  const endingCash = Number(route.investment || 0) + profit;
  const loopDescription = route.requires_empty_return_to_start
    ? "Trade legs are chained, then return empty to the starting point because UEX does not list it as a buyer."
    : "Each sell stop is the next buy stop, and the final sell stop returns to the start.";
  const legs = route.legs.map((leg, index) => {
    const buyLocation = tradeRouteLocation(leg.buy_system, leg.buy_planet, leg.buy_location, leg.buy_terminal);
    const sellLocation = tradeRouteLocation(leg.sell_system, leg.sell_planet, leg.sell_location, leg.sell_terminal);
    return `<div class="trade-leg"><strong>Leg ${index + 1}: ${escapeHtml(leg.commodity_name)} — ${money(leg.profit)} profit</strong><span>Buy: ${money(leg.buy_price)}/SCU at ${buyLocation}</span><span>Sell: ${money(leg.sell_price)}/SCU at ${sellLocation}</span><span>Quantity: ${number(leg.quantity_scu)} SCU | Cost: ${money(leg.investment_used)}</span></div>`;
  }).join("");
  const returnLine = route.requires_empty_return_to_start && route.legs.length
    ? `<div class="trade-leg"><strong>Return</strong><span>Fly empty from ${tradeRouteLocation(route.legs.at(-1).sell_system, route.legs.at(-1).sell_planet, route.legs.at(-1).sell_location, route.legs.at(-1).sell_terminal)} back to ${escapeHtml(request.starting_point)}.</span></div>`
    : "";
  return card(request.circular_only === "false" ? "Flexible Route" : "Circular Route", [
    ["Ship", route.ship],
    ["Starting Point", escapeHtml(request.starting_point)],
    ["Cargo", `${route.cargo_capacity_scu} SCU`],
    ["Starting Cash", money(route.investment)],
    ["Max Stops", request.max_stops],
    ["Estimated Loop Profit", money(profit)],
    ["Estimated Ending Cash", money(endingCash)],
    ["Stay In System", request.stay_system === "yes" ? "Yes" : escapeHtml(request.stay_system || "No")],
    ["Loop", loopDescription],
    ["Route Legs", `${legs}${returnLine}`],
  ], `<p class="result-source">Source: ${escapeHtml(route.source_name)} average prices, stock, and demand</p>`);
}

function renderMission(item) {
  const standing = [
    item.min_standing_name,
    item.min_standing_reputation !== null && item.min_standing_reputation !== undefined
      ? `${number(item.min_standing_reputation)} rep`
      : null,
  ].filter(Boolean).join(" · ");
  const rewards = item.blueprint_rewards?.map((reward) => {
    const chance = reward.drop_chance === null || reward.drop_chance === undefined
      ? ""
      : ` (${number(Number(reward.drop_chance) * 100)}%)`;
    return `${escapeHtml(reward.name)}${chance}`;
  }).join("<br>");
  return card(item.name, [
    ["Reputation giver", item.contractor],
    ["Region", item.region],
    ["Mission type", item.mission_type],
    ["Required reputation", standing],
    ["Blueprint rewards", rewards || "No blueprint reward in the current dataset"],
    ["Game version", item.version],
  ]);
}

function renderWikeloMission(item) {
  const formatItems = (items) => items?.map((entry) => {
    const quantity = number(entry.quantity) + (entry.max_quantity > entry.quantity ? `–${number(entry.max_quantity)}` : "");
    const unit = entry.unit === "SCU" ? " SCU" : "×";
    const note = entry.note ? ` (${escapeHtml(entry.note)})` : "";
    return `${quantity}${unit} ${escapeHtml(entry.name)}${note}`;
  }).join("<br>");
  const needsMetamaterial146 = item.requirements?.some(
    (entry) => entry.name === "Metamaterial Test #146",
  );
  return card(item.name, [
    ["Reward", formatItems(item.rewards) || "Reward details unavailable"],
    ["Turn in", formatItems(item.requirements) || "No turn-in items listed"],
    ["How to get Metamaterial Test #146", needsMetamaterial146
      ? "Search Blueprints for <strong>Metamaterial Test #146</strong> to see the current unlock mission and crafting materials."
      : null],
    ["Wikelo reputation required", `${escapeHtml(item.reputation_required_name)} (${number(item.reputation_required)} rep)`],
    ["Wikelo reputation awarded", item.reputation_reward === null || item.reputation_reward === undefined
      ? "No Wikelo reputation awarded"
      : `+${number(item.reputation_reward)} rep`],
    ["Availability", item.released ? "Released" : "Unreleased / verify in game"],
    ["Game version", item.version],
    ["Mission details", item.source_url ? `<a href="${escapeAttribute(item.source_url)}" target="_blank" rel="noopener">View mission data</a>` : null],
  ]);
}

function setupWikeloAutocomplete() {
  const form = document.querySelector('form[data-action="wikelo"]');
  const input = form?.querySelector('[name="query"]');
  const datalist = document.querySelector("#wikeloSuggestions");
  const menu = form?.querySelector("[data-wikelo-suggestion-menu]");
  const status = form?.querySelector("[data-wikelo-autocomplete-status]");
  if (!form || !input || !datalist || !menu) return;
  let timer = null;
  let suggestions = [];
  let requestNumber = 0;

  const clearSuggestions = (message = "") => {
    suggestions = [];
    requestNumber += 1;
    datalist.replaceChildren();
    menu.replaceChildren();
    menu.hidden = true;
    if (status) status.textContent = message;
  };

  const selectSuggestion = (name) => {
    input.value = name;
    menu.hidden = true;
    if (status) status.textContent = `Selected ${name}. Click Find Wikelo Mission to search.`;
  };

  const renderMenu = () => {
    menu.replaceChildren(...suggestions.slice(0, 8).map((name) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "inventory-catalog-option";
      button.textContent = name;
      button.addEventListener("click", () => selectSuggestion(name));
      return button;
    }));
    menu.hidden = !suggestions.length;
  };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const query = input.value.trim();
      if (query.length < 2) {
        clearSuggestions("Type at least two characters, then select an item or mission.");
        return;
      }
      const currentRequest = ++requestNumber;
      try {
        const names = await api(`/api/autocomplete/wikelo?query=${encodeURIComponent(query)}`);
        if (currentRequest !== requestNumber) return;
        suggestions = names;
        datalist.replaceChildren(...suggestions.map((name) => {
          const option = document.createElement("option");
          option.value = name;
          return option;
        }));
        renderMenu();
        if (status) status.textContent = suggestions.length
          ? `Select one of ${suggestions.length} matching items or missions.`
          : "No matching Wikelo items or missions.";
      } catch (error) {
        clearSuggestions(`Could not load suggestions: ${error.message}`);
      }
    }, 180);
  });

  input.addEventListener("focus", () => {
    if (suggestions.length) menu.hidden = false;
  });

  form.addEventListener("submit", () => {
    menu.hidden = true;
  });
}

function tradeRouteLocation(system, planet, location, terminal) {
  return [system, planet, location || terminal].filter(Boolean).map(escapeHtml).join(" / ");
}

async function loadMe() {
  try {
    currentUser = await api("/api/me");
    setAdminVisibility(Boolean(currentUser.authenticated && currentUser.can_manage_admin));
    setChangeAdminVisibility(Boolean(currentUser.authenticated && currentUser.can_manage_changes));
    setBotManagementVisibility(Boolean(currentUser.authenticated && currentUser.can_manage_bot));
    if (!currentUser.authenticated) {
      userPanel.innerHTML = `<div class="user-row">
        <span>${currentUser.discord_auth_enabled ? "Not signed in" : "Discord OAuth needs setup"}</span>
                <a class="button-link" href="/auth/discord/login">Log in with Discord</a>
        <a class="button-link add-discord-button" href="https://discord.com/oauth2/authorize?client_id=1546598117611405384&amp;scope=bot%20applications.commands&amp;permissions=397821234192" target="_blank" rel="noopener noreferrer">Add SC Companion to Discord</a>
      </div>`;
      outputs.savedShips.innerHTML = stateMessage("Log in with Discord to save ships to your account.");
      outputs.savedBlueprints.innerHTML = stateMessage("Log in with Discord to save blueprints to your account.");
      outputs.inventory.innerHTML = stateMessage("Log in with Discord to track station inventory.");
      outputs.refineryOrders.innerHTML = stateMessage("Log in with Discord to save refinery work orders.");
      return;
    }
    const badges = [
      currentUser.can_manage_changes && "Change admin",
      currentUser.can_manage_admin && "Bot admin",
    ].filter(Boolean).join(" / ") || "Viewer";
    userPanel.innerHTML = `<div class="user-row">
      ${currentUser.avatar_url ? `<img src="${escapeAttribute(currentUser.avatar_url)}" alt="">` : ""}
      <span><strong>${escapeHtml(currentUser.display_name || currentUser.username)}</strong><br>${escapeHtml(badges)}</span>
      <a class="button-link add-discord-button" href="https://discord.com/oauth2/authorize?client_id=1546598117611405384&amp;scope=bot%20applications.commands&amp;permissions=397821234192" target="_blank" rel="noopener noreferrer">Add SC Companion to Discord</a>
      ${currentUser.can_connect_peep ? '<a class="button-link" href="/auth/peep/login">Connect Peep</a>' : ''}
      <form method="post" action="/auth/logout"><button type="submit">Log out</button></form>
      <button type="button" data-feedback-open>Feedback / Report Issue</button>
      ${currentUser.can_manage_admin ? '<button type="button" data-discord-console-open>Discord Inbox</button>' : ''}
    </div>`;
    await loadSavedShips();
    await loadSavedBlueprints();
    await loadInventory();
    await loadRefineryOrders();
    if (currentUser.can_manage_admin) await loadAudit();
  } catch (error) {
    setAdminVisibility(false);
    setChangeAdminVisibility(false);
    setBotManagementVisibility(false);
    userPanel.innerHTML = `<span>${escapeHtml(error.message)}</span>`;
  }
}

function setBotManagementVisibility(canManageGuilds) {
  document.querySelectorAll("[data-bot-management-only]").forEach((element) => element.remove());
  if (!canManageGuilds) {
    if (document.querySelector("#bot-management.tab-panel.active")) activateTab("overview");
    return;
  }
  const tabButton = document.querySelector("#botManagementTabTemplate")?.content.firstElementChild.cloneNode(true);
  const overviewButton = document.querySelector("#botManagementOverviewTemplate")?.content.firstElementChild.cloneNode(true);
  if (tabButton) {
    tabButton.addEventListener("click", () => activateTab("bot-management"));
    document.querySelector(".tabs")?.append(tabButton);
  }
  if (overviewButton) {
    overviewButton.addEventListener("click", () => activateTab("bot-management"));
    document.querySelector(".overview-options")?.append(overviewButton);
  }
}

async function loadManageableGuilds() {
  const select = document.querySelector("#managedGuildSelect");
  if (!select || !currentUser.authenticated || !currentUser.can_manage_bot) return;
  const selected = select.value;
  ++guildConfigurationRequest;
  outputs.botManagement.innerHTML = stateMessage("Loading Discord servers...");
  try {
    const guilds = await api("/api/bot-management/guilds");
    select.innerHTML = '<option value="">Choose a server...</option>';
    guilds.forEach((guild) => {
      const option = document.createElement("option");
      option.value = String(guild.id);
      option.textContent = guild.name;
      select.append(option);
    });
    if (!guilds.length) {
      outputs.botManagement.innerHTML = stateMessage("The bot is not installed in a Discord server you manage.");
      return;
    }
    const next = guilds.some((guild) => String(guild.id) === selected) ? selected : String(guilds[0].id);
    select.value = next;
    await loadGuildBotConfiguration(next);
  } catch (error) {
    outputs.botManagement.innerHTML = errorMessage(error.message);
  }
}

function renderDiscordChannelPicker(channels, selected, { forum = false, attribute = "" } = {}) {
  const allowedTypes = forum ? new Set([15, 16]) : new Set([0, 5]);
  const emptyLabel = forum ? "Marketplace disabled" : "Any channel";
  const categories = channels
    .filter((channel) => channel.type === 4)
    .sort((left, right) => (left.position ?? 0) - (right.position ?? 0));
  const selectable = channels
    .filter((channel) => allowedTypes.has(channel.type))
    .sort((left, right) => (left.position ?? 0) - (right.position ?? 0));
  const selectedChannel = selectable.find((channel) => String(channel.id) === String(selected || ""));
  const optionMarkup = [
    `<option value="">${emptyLabel}</option>`,
    ...selectable.map((channel) => `<option value="${escapeAttribute(channel.id)}" ${String(selected || "") === String(channel.id) ? "selected" : ""}>${escapeHtml(channel.name)}</option>`),
  ].join("");
  const categoryMarkup = categories.map((category) => {
    const children = selectable.filter((channel) => String(channel.parent_id || "") === String(category.id));
    return `<details class="discord-channel-category" ${children.some((channel) => String(channel.id) === String(selected || "")) ? "open" : ""}>
      <summary><span>${escapeHtml(category.name)}</span><small>${children.length}</small></summary>
      <div class="discord-channel-category-items">${children.length
        ? children.map((channel) => `<button type="button" data-channel-choice="${escapeAttribute(channel.id)}" class="discord-channel-choice ${String(channel.id) === String(selected || "") ? "selected" : ""}"><span aria-hidden="true">#</span>${escapeHtml(channel.name)}</button>`).join("")
        : '<span class="discord-channel-empty">No compatible channels</span>'}</div>
    </details>`;
  }).join("");
  const uncategorized = selectable.filter((channel) => !channel.parent_id);
  const uncategorizedMarkup = uncategorized.length ? `<details class="discord-channel-category" ${uncategorized.some((channel) => String(channel.id) === String(selected || "")) ? "open" : ""}>
    <summary><span>Uncategorized</span><small>${uncategorized.length}</small></summary>
    <div class="discord-channel-category-items">${uncategorized.map((channel) => `<button type="button" data-channel-choice="${escapeAttribute(channel.id)}" class="discord-channel-choice ${String(channel.id) === String(selected || "") ? "selected" : ""}"><span aria-hidden="true">#</span>${escapeHtml(channel.name)}</button>`).join("")}</div>
  </details>` : "";
  return `<details class="discord-channel-picker">
    <summary data-channel-picker-label>${selectedChannel ? `#${escapeHtml(selectedChannel.name)}` : emptyLabel}</summary>
    <div class="discord-channel-menu">
      <button type="button" class="discord-channel-choice ${selectedChannel ? "" : "selected"}" data-channel-choice="">${emptyLabel}</button>
      ${categoryMarkup}${uncategorizedMarkup}
    </div>
    <select class="discord-channel-native" ${attribute || (forum ? "data-module-resource-channel" : "data-module-channel")} tabindex="-1" aria-hidden="true">${optionMarkup}</select>
  </details>`;
}

function bindDiscordChannelPickers(container) {
  container.querySelectorAll(".discord-channel-picker").forEach((picker) => {
    const select = picker.querySelector("select");
    const label = picker.querySelector("[data-channel-picker-label]");
    picker.querySelectorAll("[data-channel-choice]").forEach((button) => button.addEventListener("click", () => {
      select.value = button.dataset.channelChoice;
      label.textContent = button.dataset.channelChoice ? `#${button.textContent.replace(/^#/, "").trim()}` : button.textContent.trim();
      picker.querySelectorAll("[data-channel-choice]").forEach((choice) => choice.classList.toggle("selected", choice === button));
      picker.open = false;
    }));
  });
}

function renderFeatureAssignmentsByCategory(config) {
  const { channels, modules } = config;
  const categories = channels.filter((channel) => channel.type === 4).sort((left, right) => (left.position ?? 0) - (right.position ?? 0));
  const channelById = new Map(channels.map((channel) => [String(channel.id), channel]));
  const assignmentRow = (module) => `<div class="bot-module-row" data-module-channel-key="${escapeAttribute(module.key)}"><div class="bot-module-copy"><span><strong>${escapeHtml(module.label)}</strong><small>${escapeHtml(module.description)}</small></span></div><div><label>Command channel${renderDiscordChannelPicker(channels, module.channel_id)}</label>${module.key === "trade_tools" ? `<label>Marketplace forum${renderDiscordChannelPicker(channels, module.resource_channel_id, { forum: true })}</label>` : ""}</div></div>`;
  const assignedCategoryId = (module) => {
    const channel = channelById.get(String(module.channel_id || ""));
    return channel?.parent_id ? String(channel.parent_id) : null;
  };
  const awardSettings = config.awards_available ? (config.awards?.settings || {}) : null;
  const reputationSettings = config.awards_available ? (config.reputation || {}) : null;
  const specialCategoryId = (channelId) => channelById.get(String(channelId || ""))?.parent_id;
  const namedCategoryId = (name) => categories.find((category) => category.name.toLowerCase().includes(name))?.id;
  const awardCategoryId = awardSettings ? (specialCategoryId(awardSettings.panel_channel_id) || specialCategoryId(awardSettings.announcement_channel_id) || namedCategoryId("awards")) : null;
  const reputationCategoryId = reputationSettings ? (specialCategoryId(reputationSettings.application_channel_id) || namedCategoryId("reputation progress")) : null;
  const awardRow = () => `<div class="bot-module-row special-feature-assignment" data-award-channel-assignment><div class="bot-module-copy"><span><strong>Awards</strong><small>Panel access and recipient announcements.</small></span></div><div><label>Award panel${renderDiscordChannelPicker(channels, awardSettings?.panel_channel_id, { attribute: "data-award-panel-channel" })}</label><label>Announcement channel${renderDiscordChannelPicker(channels, awardSettings?.announcement_channel_id, { attribute: "data-award-assignment-channel" })}</label></div></div>`;
  const reputationRow = () => `<div class="bot-module-row special-feature-assignment" data-reputation-channel-assignment><div class="bot-module-copy"><span><strong>Reputation Progress</strong><small>Applications, private review, and activity/progress cards.</small></span></div><div><label>Application channel${renderDiscordChannelPicker(channels, reputationSettings?.application_channel_id, { attribute: "data-reputation-application-channel" })}</label><label>Private review queue${renderDiscordChannelPicker(channels, reputationSettings?.submission_channel_id, { attribute: "data-reputation-submission-channel" })}</label><label>Activity channel${renderDiscordChannelPicker(channels, reputationSettings?.activity_channel_id, { attribute: "data-reputation-activity-channel" })}</label></div></div>`;
  const categoryRows = categories.map((category) => {
    const assignments = modules.filter((module) => assignedCategoryId(module) === String(category.id));
    const specials = [];
    if (awardSettings && String(awardCategoryId || "") === String(category.id)) specials.push(awardRow());
    if (reputationSettings && String(reputationCategoryId || "") === String(category.id)) specials.push(reputationRow());
    const featureCount = assignments.length + specials.length;
    return `<details class="discord-server-category feature-assignment-category"><summary><span>${escapeHtml(category.name)}</span><small>${featureCount} ${featureCount === 1 ? "feature" : "features"}</small></summary><div class="feature-assignment-category-items">${featureCount ? assignments.map(assignmentRow).join("") + specials.join("") : '<p class="discord-channel-empty">No SC Companion features are currently assigned to this category.</p>'}</div></details>`;
  }).join("");
  const unassigned = modules.filter((module) => !assignedCategoryId(module));
  const unassignedSpecials = [];
  if (awardSettings && !awardCategoryId) unassignedSpecials.push(awardRow());
  if (reputationSettings && !reputationCategoryId) unassignedSpecials.push(reputationRow());
  const unassignedCount = unassigned.length + unassignedSpecials.length;
  const unassignedRow = `<details class="discord-server-category feature-assignment-category"><summary><span>Any Channel / Unassigned</span><small>${unassignedCount} ${unassignedCount === 1 ? "feature" : "features"}</small></summary><div class="feature-assignment-category-items">${unassignedCount ? unassigned.map(assignmentRow).join("") + unassignedSpecials.join("") : '<p class="discord-channel-empty">No unassigned features.</p>'}</div></details>`;
  return `<div class="feature-assignment-directory">${categoryRows}${unassignedRow}</div>`;
}

function renderDevelopmentAnnouncements(config) {
  const settings = config.development_announcements;
  if (!settings) return "";
  const channel = (config.channels || []).find((item) => String(item.id) === String(settings.channel_id));
  return `<article class="bot-feature-row" data-development-setup><div class="bot-module-copy"><span><strong>Development Announcements</strong><small>Testing Discord only. Project starts and completions require explicit approval.</small><small>${channel ? `Channel: #${escapeHtml(channel.name)}` : "No channel configured yet."}</small><small>${settings.panel_message_id ? "Setup panel saved." : "Setup panel not created yet."}</small><small>Draft and approve updates with <code>/announcement</code> in Discord.</small></span></div><button type="button" data-development-create data-guild-id="${escapeAttribute(config.guild.id)}" ${settings.can_manage && !settings.requested ? "" : "disabled"}>Create or Repair Channel &amp; Panel</button><span role="status" data-development-status>${escapeHtml(settings.error || (settings.requested ? "Setup queued. Refresh in about one minute." : settings.can_manage ? "" : "Only the server owner or a configured bot admin can set this up."))}</span></article>`;
}

async function setupDevelopmentAnnouncements(event) {
  const button = event.currentTarget;
  const status = button.closest("[data-development-setup]").querySelector("[data-development-status]");
  button.disabled = true;
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(button.dataset.guildId)}/development-announcements/setup`, { method: "POST" });
    status.textContent = "Setup queued. Refresh in about one minute to see the channel and panel.";
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
}

function renderGuildAdminAccess(config) {
  const access = config.admin_access;
  if (!access) return "";
  const roles = [...access.roles].sort((left, right) => left.name.localeCompare(right.name));
  const selected = new Set(access.role_ids);
  const missingCount = access.role_ids.filter((id) => !roles.some((role) => role.id === id)).length;
  const selectedNames = roles.filter((role) => selected.has(role.id)).map((role) => escapeHtml(role.name));
  return `<section id="bot-management-access" class="bot-management-panel" data-bot-management-panel="access" role="tabpanel">
    <div class="section-heading"><h3>Bot administrator access</h3><p>Choose the Discord roles allowed to modify SC Companion in Discord and on this website. The server owner always retains access.</p></div>
    ${access.can_edit ? `<form data-bot-admin-access-form data-guild-id="${escapeAttribute(config.guild.id)}" data-revision="${escapeAttribute(access.revision || "")}">
      <fieldset class="bot-admin-role-fieldset"><legend>Administrator roles</legend>
        <label class="bot-role-search">Find a role<input type="search" data-bot-role-search placeholder="Search Discord roles"></label>
        <div class="bot-admin-role-list">${roles.map((role) => `<label class="bot-admin-role" data-bot-role-row><input type="checkbox" name="role_ids" value="${escapeAttribute(role.id)}" ${selected.has(role.id) ? "checked" : ""}><span>${escapeHtml(role.name)}${role.id === access.created_role_id ? " (bot-created)" : ""}</span></label>`).join("") || '<p class="form-note">No eligible server roles found.</p>'}</div>
        <small data-bot-role-count></small>
        ${missingCount ? '<p class="form-note">Some previously selected roles no longer exist or are managed by Discord. Saving will remove them from the access list.</p>' : ""}
        <p class="form-note">Select up to 25 existing roles. Leaving all roles unchecked means owner-only access. Managed integration roles and @everyone cannot be selected.</p>
      </fieldset>
      <div class="bot-management-actions"><button type="submit">${access.configured ? "Save Administrator Access" : "Save Access &amp; Continue"}</button><span data-bot-access-status role="status"></span></div>
    </form>` : `<p><strong>Current administrator roles:</strong> ${selectedNames.length ? selectedNames.join(", ") : "Owner only"}</p><p class="form-note">Only the server owner can change saved administrator access.</p>`}
    ${access.can_remove ? `<section class="bot-removal-zone" aria-labelledby="botRemovalHeading">
      <h3 id="botRemovalHeading">Remove SC Companion</h3>
      <p>Remove the bot from ${escapeHtml(config.guild.name)}. This clears its saved server configuration and server-owned bot data, including awards and progress. Existing Discord channels and roles remain.</p>
      <button type="button" class="danger-button" data-remove-bot data-guild-id="${escapeAttribute(config.guild.id)}" data-guild-name="${escapeAttribute(config.guild.name)}">Remove Bot from Server</button>
      <p data-bot-removal-status role="status"></p>
    </section>` : ""}
  </section>`;
}

function bindGuildAdminAccess() {
  const form = outputs.botManagement.querySelector("[data-bot-admin-access-form]");
  if (form) {
    const count = form.querySelector("[data-bot-role-count]");
    const submit = form.querySelector('button[type="submit"]');
    const updateCount = () => {
      const selected = form.querySelectorAll('input[name="role_ids"]:checked').length;
      count.textContent = `${selected} of 25 roles selected`;
      submit.disabled = selected > 25;
    };
    form.addEventListener("change", updateCount);
    form.querySelector("[data-bot-role-search]").addEventListener("input", (event) => {
      const term = event.target.value.trim().toLowerCase();
      form.querySelectorAll("[data-bot-role-row]").forEach((row) => {
        row.hidden = !row.textContent.toLowerCase().includes(term);
      });
    });
    updateCount();
    form.addEventListener("submit", saveBotAdminAccess);
  }
  outputs.botManagement.querySelector("[data-remove-bot]")?.addEventListener("click", removeBotInstallation);
}

async function saveBotAdminAccess(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const status = form.querySelector("[data-bot-access-status]");
  const button = form.querySelector('button[type="submit"]');
  const roleIds = [...form.querySelectorAll('input[name="role_ids"]:checked')].map((input) => input.value);
  if (roleIds.length > 25) return;
  button.disabled = true;
  status.textContent = "Saving administrator access...";
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/admin-access`, {
      method: "PUT", body: { role_ids: roleIds, revision: form.dataset.revision || null },
    });
    document.querySelector("#botManagementNotice").textContent = "Administrator access saved.";
    activeBotManagementSection = "setup";
    await loadManageableGuilds();
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
}

async function removeBotInstallation(event) {
  const button = event.currentTarget;
  const accepted = await confirmDestructiveAction({
    title: "Remove SC Companion?",
    message: `Remove SC Companion from "${button.dataset.guildName}"? The bot will leave and its saved server configuration, awards, and progress will be cleared. Existing channels and roles will remain. Invite it again to reinstall.`,
    confirmLabel: "Remove Bot",
  });
  if (!accepted || !button.isConnected) return;
  const status = outputs.botManagement.querySelector("[data-bot-removal-status]");
  button.disabled = true;
  status.textContent = "Removing SC Companion...";
  try {
    const response = await api(`/api/bot-management/guilds/${encodeURIComponent(button.dataset.guildId)}/installation`, {
      method: "DELETE", body: { confirm_guild_id: button.dataset.guildId },
    });
    document.querySelector("#botManagementNotice").textContent = response.cleanup_pending
      ? `SC Companion was removed from ${button.dataset.guildName}, but saved data cleanup could not be verified.`
      : `SC Companion was removed from ${button.dataset.guildName}.`;
    await loadManageableGuilds();
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
}

async function loadGuildBotConfiguration(guildId) {
  const request = ++guildConfigurationRequest;
  if (!guildId) {
    outputs.botManagement.innerHTML = stateMessage("Choose a Discord server to configure.");
    return;
  }
  outputs.botManagement.innerHTML = stateMessage("Loading bot settings...");
  try {
    const config = await api(`/api/bot-management/guilds/${encodeURIComponent(guildId)}`);
    if (request !== guildConfigurationRequest) return;
    if (!config.bot_installed) {
      outputs.botManagement.innerHTML = `<div class="state"><strong>SC Companion is not in ${escapeHtml(config.guild.name)} yet.</strong><p>Invite the bot, approve the requested permissions, then return here and choose Refresh.</p>${config.invite_url ? `<a class="button-link" href="${escapeAttribute(config.invite_url)}" target="_blank" rel="noopener">Invite Bot</a>` : ""}</div>`;
      return;
    }
    if (config.configuration_allowed === false) {
      outputs.botManagement.innerHTML = renderGuildAdminAccess(config);
      bindGuildAdminAccess();
      return;
    }
    const setupMode = config.channel_setup_mode || "";
    const managementSections = [
      ["setup", "Setup"],
      ["access", "Administrator Access"],
      ["features", "Features"],
      ["channels", "Channel Management"],
      ...(config.awards_available ? [["awards", "Awards"]] : []),
      ...(config.awards_available ? [["progress", "Progress Tracker"]] : []),
    ];
    outputs.botManagement.innerHTML = `<nav class="bot-management-tabs" role="tablist" aria-label="Bot management sections">
      ${managementSections.map(([key, label]) => `<button type="button" role="tab" data-bot-management-tab="${key}" aria-controls="bot-management-${key}">${label}</button>`).join("")}
    </nav>
    <form data-bot-management-form data-guild-id="${config.guild.id}">
      <section id="bot-management-setup" class="bot-management-panel" data-bot-management-panel="setup" role="tabpanel">
        <article class="bot-setup-guide" aria-labelledby="botSetupGuideTitle">
          <p class="guide-kicker">START HERE</p><h3 id="botSetupGuideTitle">How to set up the bot</h3>
          <p>Only the server owner and approved bot administrator roles can modify SC Companion after administrator access has been configured.</p>
          <ol><li>Choose whether SC Companion should create its channels automatically.</li><li>Open <strong>Features</strong> and enable the tools your server will use.</li><li>For manual setup, open <strong>Channel Management</strong> and assign each feature.</li><li>Save the settings, then test the bot with <strong>/admin health</strong> in Discord.</li></ol>
          <p class="form-note">Your choices apply only to ${escapeHtml(config.guild.name)}.</p>
        </article>
        <fieldset class="bot-setup-choice"><legend>How should channels be set up?</legend>
        <label><input type="radio" name="channel_setup_mode" value="automatic" ${setupMode === "automatic" ? "checked" : ""} required><span><strong>Let the bot set up channels</strong><small>The bot makes a channel for each feature you turn on. It also adds command examples.</small></span></label>
        <label><input type="radio" name="channel_setup_mode" value="manual" ${setupMode === "manual" ? "checked" : ""} required><span><strong>I will set up channels</strong><small>You choose the channel for each feature. Choose Any channel if it may work everywhere.</small></span></label>
        </fieldset>
        <div class="bot-management-actions"><button type="submit">Save Setup</button><span data-bot-management-status>${config.setup_source === "detected" ? "Existing Discord setup found. Review it before saving changes." : config.configured ? "Saved settings loaded." : "Choose a setup mode, then continue to Features."}</span></div>
      </section>
      <section id="bot-management-features" class="bot-management-panel" data-bot-management-panel="features" role="tabpanel" hidden>
        <div class="section-heading"><h3>Features</h3><p>Choose which SC Companion tools members can use in this server.</p></div>
        <div class="bot-module-list">
        ${config.modules.map((module) => `<div class="bot-feature-row" data-module-feature-key="${escapeAttribute(module.key)}">
          <label class="bot-module-copy"><input type="checkbox" data-module-enabled ${module.enabled ? "checked" : ""}><span><strong>${escapeHtml(module.label)}</strong><small>${escapeHtml(module.description)}</small><small class="bot-module-commands">Commands: ${(module.commands || []).map((command) => `<code>/${escapeHtml(command)}</code>`).join(" ")}</small>${module.detected_routes?.length ? `<small class="bot-detected-routes"><strong>Current Discord setup</strong>${module.detected_routes.map((route) => `<span><code>/${escapeHtml(route.command)}</code> → #${escapeHtml(route.channel_name)}</span>`).join("")}</small>` : ""}</span></label>
        </div>`).join("")}
        ${renderDevelopmentAnnouncements(config)}
        ${config.awards_available ? renderAwardChannelFeature(config) : ""}
        ${config.awards_available ? renderReputationFeature(config) : ""}
        </div><div class="bot-management-actions"><button type="submit">Save Features</button><button type="button" data-update-feature-channels>Create or Repair All Feature Channels</button><span data-bot-management-status></span></div>
      </section>
      <section id="bot-management-channels" class="bot-management-panel" data-bot-management-panel="channels" role="tabpanel" hidden>
        <div class="section-heading"><h3>Feature Assignments by Category</h3><p>Open a Discord category to change the SC Companion features assigned there. Moving a feature to a channel in another category takes effect after you save.</p></div>
        ${renderDevelopmentAnnouncements(config)}
        ${renderFeatureAssignmentsByCategory(config)}
        <div class="bot-management-actions"><button type="submit">Save Channels</button><span data-bot-management-status></span></div>
      </section>
    </form>
    ${renderGuildAdminAccess(config)}
    ${config.awards_available ? `<section id="bot-management-awards" class="bot-management-panel" data-bot-management-panel="awards" role="tabpanel" hidden>${renderAwardManagement(config)}</section>` : ""}`;
    if (config.awards_available) outputs.botManagement.insertAdjacentHTML("beforeend", `<section id="bot-management-progress" class="bot-management-panel" data-bot-management-panel="progress" role="tabpanel" hidden>${renderReputationManagement(config)}</section>`);
    outputs.botManagement.querySelectorAll("[data-development-create]").forEach((button) => button.addEventListener("click", setupDevelopmentAnnouncements));
    initializeBotManagementTabs();
    bindGuildAdminAccess();
    outputs.botManagement.querySelector("[data-bot-management-form]")?.addEventListener("submit", saveGuildBotConfiguration);
    const managementForm = outputs.botManagement.querySelector("[data-bot-management-form]");
    bindDiscordChannelPickers(managementForm);
    const updateChannelMode = () => {
      const automatic = managementForm.querySelector('[name="channel_setup_mode"]:checked')?.value === "automatic";
      managementForm.querySelectorAll("[data-module-channel], [data-module-resource-channel]").forEach((select) => {
        select.disabled = automatic;
        select.closest("label")?.classList.toggle("control-disabled", automatic);
      });
    };
    managementForm.querySelectorAll('[name="channel_setup_mode"]').forEach((radio) => radio.addEventListener("change", updateChannelMode));
    updateChannelMode();
    outputs.botManagement.querySelector("[data-award-settings-form]")?.addEventListener("submit", saveAwardSettings);
    outputs.botManagement.querySelector("[data-reputation-settings-form]")?.addEventListener("submit", saveReputationSettings);
    outputs.botManagement.querySelector("[data-update-feature-channels]")?.addEventListener("click", updateAllFeatureChannels);
    const awardCreateForm = outputs.botManagement.querySelector("[data-award-create-form]");
    awardCreateForm?.addEventListener("submit", createDashboardAward);
    if (awardCreateForm) {
      const titleCount = awardCreateForm.querySelector("[data-award-title-count]");
      const descriptionCount = awardCreateForm.querySelector("[data-award-description-count]");
      const requirementCount = awardCreateForm.querySelector("[data-award-requirement-count]");
      const updateAwardCounts = () => {
        titleCount.textContent = `${awardCreateForm.elements.title.value.length}/80 characters`;
        descriptionCount.textContent = `${awardCreateForm.elements.description.value.length}/500 characters`;
        const total = awardRequirements(awardCreateForm.elements.requirements.value).length;
        requirementCount.textContent = `${total}/20 requirements`;
      };
      awardCreateForm.addEventListener("input", updateAwardCounts);
      awardCreateForm.querySelector("[data-award-create-cancel]")?.addEventListener("click", () => {
        awardCreateForm.reset();
        updateAwardCounts();
        awardCreateForm.elements.title.focus();
      });
      updateAwardCounts();
    }
    outputs.botManagement.querySelector("[data-award-grant-form]")?.addEventListener("submit", grantDashboardAward);
    outputs.botManagement.querySelectorAll("[data-award-edit-form]").forEach((form) => form.addEventListener("submit", editDashboardAward));
    outputs.botManagement.querySelectorAll("[data-award-delete]").forEach((button) => button.addEventListener("click", deleteDashboardAward));
    outputs.botManagement.querySelectorAll("[data-award-review]").forEach((button) => button.addEventListener("click", reviewDashboardAward));
  } catch (error) {
    if (request === guildConfigurationRequest) outputs.botManagement.innerHTML = errorMessage(error.message);
  }
}

function renderAwardChannelFeature(config) {
  const settings = config.awards?.settings || {};
  const channelId = String(config.awards?.settings?.announcement_channel_id || "");
  const channel = config.channels.find((item) => String(item.id) === channelId);
  return `<div class="bot-feature-row award-channel-feature" data-award-feature data-manager-role-id="${escapeAttribute(settings.manager_role_id || "")}" data-announcement-channel-id="${escapeAttribute(settings.announcement_channel_id || "")}">
    <label class="bot-module-copy"><input type="checkbox" data-award-feature-enabled ${settings.enabled ? "checked" : ""}><span><strong>Awards</strong><small>Contract-based and custom recognition with manager review and Discord announcements.</small><small data-award-channel-current>${channel ? `Current announcement channel: #${escapeHtml(channel.name)}` : "No awards category is associated yet."}</small>${settings.setup_error ? `<small role="status">${escapeHtml(settings.setup_error)}</small>` : ""}</span></label>
  </div>`;
}

function renderReputationFeature(config) {
  const settings = config.reputation || {};
  return `<div class="bot-feature-row" data-reputation-feature data-reviewer-role-id="${escapeAttribute(settings.reviewer_role_id || "")}">
    <label class="bot-module-copy"><input type="checkbox" data-reputation-feature-enabled ${settings.enabled ? "checked" : ""}><span><strong>Reputation Progress Tracker</strong><small><code>/activity</code> shows server membership time and the current month's messages, voice time, and active days when tracking is enabled. <code>/rep</code> adds all approved reputation ladders in the matching SC Companion embed layout.</small><small>Screenshot applications stay private for reviewers. ${settings.submission_channel_id ? "Private application queue configured." : "No private application queue is associated yet."}</small>${settings.setup_error ? `<small role="status">${escapeHtml(settings.setup_error)}</small>` : ""}</span></label>
  </div>`;
}

function renderReputationManagement(config) {
  const settings = config.reputation || {};
  const roles = config.awards?.roles || [];
  const options = ['<option value="">Choose a reviewer role...</option>', ...roles.map((role) => `<option value="${role.id}" ${String(settings.reviewer_role_id || "") === String(role.id) ? "selected" : ""}>${escapeHtml(role.name)}</option>`)].join("");
  return `<section class="bot-award-management" data-reputation-management data-guild-id="${config.guild.id}" data-enabled="${settings.enabled ? "true" : "false"}">
    <div class="section-heading"><h3>Reputation Progress Tracker</h3><p><code>/activity</code> works without approved reputation ranks and shows how long a member has been in the Discord plus the current month's message count, voice time, and active days. SC Companion also stores approved ranks for all 32 current reputation ladders without consuming Discord role slots. Members submit proof through the application panel or <code>/rep-submit</code>, and <code>/rep</code> generates the combined activity and reputation embed on demand.</p></div>
    <form data-reputation-settings-form class="tool-card award-form reputation-settings-form">
      <div class="reputation-reviewer-row">
        <label class="award-toggle reputation-role-toggle"><input type="checkbox" name="auto_create_role"><span><strong>Create reviewer role</strong><small>SC Companion creates or reuses the Reputation Reviewer role.</small></span></label>
        <label class="reputation-role-field"><span>Or choose an existing role</span><select name="reviewer_role_id">${options}</select><small>Only this role, server administrators, and SC Companion can see applications.</small></label>
      </div>
      <p class="form-note">Every screenshot is sent privately to the configured reviewer role for approval or denial.</p>
      <div class="award-form-actions"><button type="submit">Save Progress Tracker</button><span class="form-note" data-reputation-status></span></div>
    </form>
  </section>`;
}

function guildBotConfigurationPayload(form) {
  const modules = {};
  form.querySelectorAll("[data-module-feature-key]").forEach((row) => {
    const key = row.dataset.moduleFeatureKey;
    const channelRow = form.querySelector(`[data-module-channel-key="${CSS.escape(key)}"]`);
    modules[key] = {
      enabled: row.querySelector("[data-module-enabled]").checked,
      channel_id: channelRow?.querySelector("[data-module-channel]")?.value || null,
      resource_channel_id: channelRow?.querySelector("[data-module-resource-channel]")?.value || null,
    };
  });
  return { modules, channel_setup_mode: form.querySelector('[name="channel_setup_mode"]:checked')?.value };
}

async function updateAllFeatureChannels(event) {
  const button = event.currentTarget;
  const form = button.closest("[data-bot-management-form]");
  const status = button.parentElement.querySelector("[data-bot-management-status]");
  const payload = guildBotConfigurationPayload(form);
  if (payload.channel_setup_mode !== "automatic") {
    status.textContent = "Choose “Let the bot set up channels” on the Setup tab first.";
    return;
  }
  status.textContent = "Saving features and repairing all enabled channels...";
  button.disabled = true;
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}`, { method: "PUT", body: payload });
    const awardFeature = form.querySelector("[data-award-feature]");
    if (awardFeature) {
      const awardsEnabled = awardFeature.querySelector("[data-award-feature-enabled]").checked;
      await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/awards/settings`, {
        method: "PUT",
        body: {
          enabled: awardsEnabled,
          manager_role_id: awardFeature.dataset.managerRoleId || null,
          panel_channel_id: form.querySelector("[data-award-panel-channel]")?.value || null,
          announcement_channel_id: form.querySelector("[data-award-assignment-channel]")?.value || null,
        },
      });
      if (awardsEnabled) {
        await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/awards/channel`, { method: "POST" });
      }
    }
    const reputationFeature = form.querySelector("[data-reputation-feature]");
    if (reputationFeature) {
      const enabled = reputationFeature.querySelector("[data-reputation-feature-enabled]").checked;
      await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/reputation/settings`, { method: "PUT", body: { enabled, reviewer_role_id: reputationFeature.dataset.reviewerRoleId || null,
        application_channel_id: form.querySelector("[data-reputation-application-channel]")?.value || null,
        submission_channel_id: form.querySelector("[data-reputation-submission-channel]")?.value || null,
        activity_channel_id: form.querySelector("[data-reputation-activity-channel]")?.value || null, auto_create_role: false } });
      if (enabled && reputationFeature.dataset.reviewerRoleId) await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/reputation/channels`, { method: "POST" });
    }
    const needsReviewer = reputationFeature?.querySelector("[data-reputation-feature-enabled]").checked && !reputationFeature.dataset.reviewerRoleId;
    await loadGuildBotConfiguration(form.dataset.guildId);
    const updatedStatus = outputs.botManagement.querySelector('#bot-management-features [data-bot-management-status]');
    if (updatedStatus) updatedStatus.textContent = needsReviewer
      ? "Enabled channels are queued. Choose a reviewer role in Progress Tracker to finish Reputation setup."
      : "Enabled channels are queued. Discord may take up to one minute to finish.";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function saveGuildBotConfiguration(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const status = event.submitter?.closest("[data-bot-management-panel]")?.querySelector("[data-bot-management-status]")
    || form.querySelector("[data-bot-management-status]");
  const payload = guildBotConfigurationPayload(form);
  const channelSetupMode = payload.channel_setup_mode;
  if (!channelSetupMode) {
    status.textContent = "Choose how you want to set up channels first.";
    return;
  }
  status.textContent = "Saving...";
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}`, { method: "PUT", body: payload });
    const awardFeature = form.querySelector("[data-award-feature]");
    if (awardFeature) {
      const assignmentChannel = form.querySelector("[data-award-assignment-channel]");
      await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/awards/settings`, {
        method: "PUT",
        body: {
          enabled: awardFeature.querySelector("[data-award-feature-enabled]").checked,
          manager_role_id: awardFeature.dataset.managerRoleId || null,
          panel_channel_id: form.querySelector("[data-award-panel-channel]")?.value || null,
          announcement_channel_id: assignmentChannel?.value || awardFeature.dataset.announcementChannelId || null,
        },
      });
    }
    const reputationFeature = form.querySelector("[data-reputation-feature]");
    if (reputationFeature) {
      await api(`/api/bot-management/guilds/${encodeURIComponent(form.dataset.guildId)}/reputation/settings`, {
        method: "PUT",
        body: { enabled: reputationFeature.querySelector("[data-reputation-feature-enabled]").checked,
          reviewer_role_id: reputationFeature.dataset.reviewerRoleId || null,
          application_channel_id: form.querySelector("[data-reputation-application-channel]")?.value || null,
          submission_channel_id: form.querySelector("[data-reputation-submission-channel]")?.value || null,
          activity_channel_id: form.querySelector("[data-reputation-activity-channel]")?.value || null,
          auto_create_role: false },
      });
    }
    status.textContent = channelSetupMode === "automatic" ? "Settings saved. The bot will make the channels shortly." : "Bot settings saved.";
  } catch (error) {
    status.textContent = error.message;
  }
}

let activeBotManagementSection = "setup";

function initializeBotManagementTabs() {
  const root = outputs.botManagement;
  const available = [...root.querySelectorAll("[data-bot-management-tab]")].map((button) => button.dataset.botManagementTab);
  if (!available.includes(activeBotManagementSection)) activeBotManagementSection = "setup";
  const activate = (section) => {
    activeBotManagementSection = section;
    root.querySelectorAll("[data-bot-management-tab]").forEach((button) => {
      const selected = button.dataset.botManagementTab === section;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-selected", String(selected));
      button.tabIndex = selected ? 0 : -1;
    });
    root.querySelectorAll("[data-bot-management-panel]").forEach((panel) => {
      panel.hidden = panel.dataset.botManagementPanel !== section;
    });
  };
  root.querySelectorAll("[data-bot-management-tab]").forEach((button) => button.addEventListener("click", () => activate(button.dataset.botManagementTab)));
  activate(activeBotManagementSection);
}

function setAdminVisibility(canManageAdmin) {
  document.querySelectorAll("[data-admin-only]").forEach((element) => element.remove());
  document.querySelector(".tabs")?.classList.toggle("without-audit", !canManageAdmin);
  if (!canManageAdmin) {
    if (document.querySelector("#admin.tab-panel.active")) activateTab("overview");
    return;
  }

  const scannerActions = document.querySelector(".inventory-import .import-actions");
  if (scannerActions && !scannerActions.querySelector("[data-download-latest-scan]")) {
    const downloadButton = document.createElement("button");
    downloadButton.type = "button";
    downloadButton.dataset.adminOnly = "";
    downloadButton.dataset.downloadLatestScan = "";
    downloadButton.textContent = "Download Latest Diagnostics";
    downloadButton.addEventListener("click", downloadNewestScannerExport);
    scannerActions.append(downloadButton);
  }

  const tabButton = document.querySelector("#auditTabTemplate")?.content.firstElementChild.cloneNode(true);
  const overviewButton = document.querySelector("#auditOverviewTemplate")?.content.firstElementChild.cloneNode(true);
  if (tabButton) {
    tabButton.addEventListener("click", () => activateTab("admin"));
    document.querySelector(".tabs")?.append(tabButton);
  }
  if (overviewButton) {
    overviewButton.addEventListener("click", () => activateTab("admin"));
    document.querySelector(".overview-options")?.append(overviewButton);
  }
}

async function downloadNewestScannerExport(event) {
  const button = event?.currentTarget;
  if (!currentUser.can_manage_admin || !button) return;
  const originalText = button.textContent;
  button.disabled = true;
  button.textContent = "Preparing Download...";
  try {
    const response = await fetch("/api/admin/inventory/scans/latest/download");
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.detail || `Download failed (${response.status})`);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") || "";
    const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || "inventory-scan-diagnostics.json";
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  } catch (error) {
    outputs.inventoryImport.innerHTML = errorMessage(error.message);
  } finally {
    button.disabled = false;
    button.textContent = originalText;
  }
}

async function loadSavedShips(options = {}) {
  void refreshRsiImporterUpdate();
  closeHangarModal();
  if (!currentUser.authenticated) {
    savedShipTypes = new Map();
    outputs.savedShips.innerHTML = stateMessage("Log in with Discord to save ships to your account.");
    return;
  }
  if (!options.quiet) outputs.savedShips.innerHTML = stateMessage("Loading saved ships...");
  try {
    const ships = await api("/api/me/ships");
    savedShipTypes = new Map(ships.map((item) => [item.name, item.ownership_type]));
    if (!ships.length) {
      outputs.savedShips.innerHTML = stateMessage("No saved ships yet.");
      return;
    }
    outputs.savedShips.innerHTML = ships.map((item) => {
      const displayName = shipDisplayName(item.name);
      const displayLoanerFor = item.loaner_for ? shipDisplayName(item.loaner_for) : "";
      const specs = hangarSpecs(item);
      const ownership = `${shipOwnershipLabel(item.ownership_type)}${displayLoanerFor ? ` for ${displayLoanerFor}` : ""}`;
      const quantity = Math.max(1, Number(item.quantity) || 1);
      return `<article class="hangar-card" data-hangar-card="${escapeAttribute(item.name)}">
      <button type="button" class="hangar-image-button" data-hangar-expand="${escapeAttribute(item.name)}" aria-expanded="false" aria-label="Show details for ${escapeAttribute(displayName)}">
      <div class="ship-image-frame">
        ${item.image_url ? `<img src="${escapeAttribute(item.image_url)}" alt="${escapeAttribute(displayName)}">` : `<span class="ship-image-placeholder">No image</span>`}
      </div>
      </button>
      <div class="hangar-name">
        <strong>${escapeHtml(displayName)}${quantity > 1 ? ` x${quantity}` : ""}</strong>
        <span>${escapeHtml(ownership)}</span>
      </div>
      <div class="hangar-card-details">
        <div class="hangar-detail-heading">
          <div><strong>${escapeHtml(displayName)}${quantity > 1 ? ` x${quantity}` : ""}</strong><span>${escapeHtml(ownership)}</span></div>
          <button type="button" data-hangar-collapse="${escapeAttribute(item.name)}">Back</button>
        </div>
        <div class="hangar-card-body">
        ${specs.length ? `<dl class="hangar-specs">${specs.map(([label, value]) => `<dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd>`).join("")}</dl>` : ""}
        ${item.notes ? `<p class="hangar-notes">${escapeHtml(item.notes)}</p>` : ""}
        </div>
        <div class="hangar-actions">
          <button type="button" data-ship-manage="${escapeAttribute(item.name)}">Manage</button>
        </div>
        <div class="ship-manage-menu" data-ship-menu="${escapeAttribute(item.name)}">
        <label class="manage-ownership">
          <span>Ownership</span>
          <select data-ship-update-type="${escapeAttribute(item.name)}">
            <option value="pledged" ${item.ownership_type === "pledged" ? "selected" : ""}>Pledged</option>
            <option value="loaner" ${item.ownership_type === "loaner" ? "selected" : ""}>Loaner</option>
            <option value="in_game" ${item.ownership_type === "in_game" ? "selected" : ""}>In-game</option>
          </select>
        </label>
        <label class="manage-quantity">
          <span>Quantity</span>
          <input type="number" min="1" max="999" step="1" value="${quantity}" data-ship-quantity="${escapeAttribute(item.name)}">
        </label>
        <label class="manage-notes">
          <span>Info / comments</span>
          <textarea data-ship-notes="${escapeAttribute(item.name)}" placeholder="Loadout notes, insurance, paints, pledge details, or anything else you want attached to this ship">${escapeHtml(item.notes || "")}</textarea>
        </label>
        <div class="manage-actions">
          <button type="button" data-ship-update="${escapeAttribute(item.name)}">Update</button>
          <button type="button" data-ship-remove="${escapeAttribute(item.name)}">Remove</button>
        </div>
        </div>
      </div>
    </article>`;
    }).join("");
    bindShipManageButtons(outputs.savedShips, ships);
  } catch (error) {
    outputs.savedShips.innerHTML = errorMessage(error.message);
  }
}

async function importRsiPledgeFiles(event) {
  const files = Array.from(event.target.files || []);
  event.target.value = "";
  if (!files.length) return;
  if (!currentUser.authenticated) {
    outputs.savedShips.innerHTML = stateMessage("Log in with Discord before updating pledged ships.");
    return;
  }
  outputs.savedShips.innerHTML = stateMessage("Reading RSI pledge pages...");
  try {
    const pages = await Promise.all(files.map((file) => file.text()));
    outputs.savedShips.innerHTML = stateMessage("Updating pledged ships...");
    const result = await api("/api/me/ships/import/rsi", { method: "POST", body: { pages } });
    await loadSavedShips({ quiet: true });
    showRsiImportResult(result);
  } catch (error) {
    outputs.savedShips.innerHTML = errorMessage(error.message);
  }
}

async function importRsiPledgesFromBrowser() {
  if (!currentUser.authenticated) {
    outputs.savedShips.innerHTML = stateMessage("Log in with Discord before updating pledged ships.");
    return;
  }
  outputs.savedShips.innerHTML = stateMessage("Connecting to RSI through your browser...");
  let connectorCompleted = false;
  try {
    const connected = await rsiConnect({ action: "connect" }, 1200);
    if (connected.code !== 200) throw new Error("RSI browser connector is not available.");
    outputs.savedShips.innerHTML = stateMessage("Reading ships and vehicles from RSI...");
    const response = await rsiConnect({ action: "importHangar" }, 120000, showRsiImportProgress);
    if (response.code !== 200) {
      if (response.diagnostics) {
        await api("/api/me/ships/import/rsi/diagnostics", {
          method: "POST",
          body: { diagnostics: response.diagnostics, outcome: `connector_error_${response.code}` },
        }).catch(() => {});
      }
      throw new Error(response.error || "RSI hangar import failed.");
    }
    const candidates = Array.isArray(response.candidates) ? response.candidates : [];
    if (!candidates.length) throw new Error("No ships or vehicles were found. Make sure you are signed into RSI in this browser.");
    connectorCompleted = true;
    outputs.savedShips.innerHTML = stateMessage("Updating pledged ships...");
    const result = await api("/api/me/ships/import/rsi", {
      method: "POST",
      body: { candidates, authoritative: true, diagnostics: response.diagnostics || null },
    });
    await loadSavedShips({ quiet: true });
    showRsiImportResult(result);
  } catch (error) {
    if (connectorCompleted) {
      outputs.savedShips.innerHTML = errorMessage(error.message);
    } else {
      notifyPotentialHotfix();
      outputs.savedShips.innerHTML = connectorInstallPrompt(error.message);
      bindConnectorPromptButtons(outputs.savedShips);
    }
  }
}

async function loadMissionResults(form, page) {
  const data = Object.fromEntries(new FormData(form).entries());
  const params = queryParams(data, ["query", "region", "contractor", "reputation_level", "mission_type"]);
  const pageSize = 25;
  const items = await api(`/api/missions?${params}&limit=${pageSize}&page=${page}`);
  renderCards(outputs.missions, items, renderMission);
  if (!items.length) return;
  const navigation = document.createElement("div");
  navigation.className = "card-actions mission-pagination";
  navigation.innerHTML = `${page > 1 ? '<button type="button" data-mission-page="previous">Previous</button>' : ""}<span>Page ${page}</span>${items.length === pageSize ? '<button type="button" data-mission-page="next">Next</button>' : ""}`;
  navigation.dataset.currentPage = String(page);
  outputs.missions.append(navigation);
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-mission-page]");
  if (!button) return;
  const navigation = button.closest(".mission-pagination");
  const currentPage = Number(navigation?.dataset.currentPage || 1);
  const page = button.dataset.missionPage === "next" ? currentPage + 1 : Math.max(1, currentPage - 1);
  const form = document.querySelector('form[data-action="missions"]');
  if (!form) return;
  setLoading(outputs.missions);
  await loadMissionResults(form, page);
  outputs.missions.scrollIntoView({ behavior: "smooth", block: "start" });
});

function rsiImporterUpdateLabel(connected, latestVersion) {
  if (!/^\d+(?:\.\d+){1,3}$/.test(latestVersion || "")) return null;
  if (connected?.code !== 200) return `Install importer — version ${latestVersion}`;
  const version = String(connected.version || "");
  if (!/^\d+(?:\.\d+){1,3}$/.test(version)) return "Check importer installation";
  const installed = version.split(".").map(Number), latest = latestVersion.split(".").map(Number);
  for (let i = 0; i < 4; i++) {
    if ((installed[i] || 0) < (latest[i] || 0)) return `Update importer — ${version} installed; ${latestVersion} available`;
    if ((installed[i] || 0) > (latest[i] || 0)) return null;
  }
  return null;
}

let rsiImporterCheck = 0;
async function refreshRsiImporterUpdate() {
  const panel = document.querySelector("#rsiImporterUpdate");
  if (!panel) return;
  const check = ++rsiImporterCheck;
  let release;
  try {
    const response = await fetch("/assets/rsi-connector-release.json", { cache: "no-store" });
    if (!response.ok) throw new Error("Release metadata unavailable");
    release = await response.json();
    if (!/^\d+(?:\.\d+){1,3}$/.test(release.version || "") ||
        release.chrome !== `/assets/rsi-connector-extension-v${release.version}.zip` ||
        release.firefox !== `/assets/rsi-connector-extension-firefox-v${release.version}.zip`) throw new Error("Invalid release metadata");
  } catch (_) { if (check === rsiImporterCheck) panel.hidden = true; return; }
  let connected = null;
  try { connected = await rsiConnect({ action: "connect" }, 2000); } catch (_) {}
  if (check !== rsiImporterCheck) return;
  const label = rsiImporterUpdateLabel(connected, release.version);
  for (const link of document.querySelectorAll("a[data-rsi-download]")) link.href = release[link.dataset.rsiDownload];
  panel.hidden = !label;
  if (label) panel.querySelector("[data-importer-update-label]").textContent = label;
  else panel.open = false;
}
window.addEventListener("focus", () => { void refreshRsiImporterUpdate(); });

function connectorInstallPrompt(message) {
  return `<div class="connector-prompt">
    <div>
      <strong>RSI Hangar Importer needed</strong>
      <p>${escapeHtml(message)} Install the local importer once, then click Import RSI Hangar again.</p>
    </div>
    <div class="connector-actions">
      <button type="button" data-open-extension-downloads aria-expanded="false">Choose browser &amp; download</button>
      <button type="button" data-import-rsi-files>Use saved HTML</button>
    </div>
    <div class="connector-browser-chooser" data-extension-downloads hidden>
      <p class="connector-browser-intro"><strong>Select your browser</strong> and follow its installation steps.</p>
      <div class="connector-browser-grid">
        <section class="connector-browser-card">
          <h4>Google Chrome</h4>
          <a class="button-link" data-rsi-download="chrome" href="/assets/rsi-connector-extension-latest.zip">Download for Chrome</a>
          <ol class="connector-steps">
            <li>Unzip the downloaded file.</li>
            <li>Copy <code>chrome://extensions</code> into the address bar.</li>
            <li>Turn on <strong>Developer mode</strong>.</li>
            <li>Choose <strong>Load unpacked</strong> and select the unzipped folder.</li>
            <li>Sign into RSI in Chrome, then try the import again.</li>
          </ol>
        </section>
        <section class="connector-browser-card">
          <h4>Microsoft Edge</h4>
          <a class="button-link" data-rsi-download="chrome" href="/assets/rsi-connector-extension-latest.zip">Download for Edge</a>
          <ol class="connector-steps">
            <li>Unzip the downloaded file.</li>
            <li>Copy <code>edge://extensions</code> into the address bar.</li>
            <li>Turn on <strong>Developer mode</strong>.</li>
            <li>Choose <strong>Load unpacked</strong> and select the unzipped folder.</li>
            <li>Sign into RSI in Edge, then try the import again.</li>
          </ol>
        </section>
        <section class="connector-browser-card">
          <h4>Mozilla Firefox</h4>
          <a class="button-link" data-rsi-download="firefox" href="/assets/rsi-connector-extension-firefox-latest.zip">Download for Firefox</a>
          <ol class="connector-steps">
            <li>Keep the downloaded ZIP file; do not unzip it.</li>
            <li>Copy <code>about:debugging#/runtime/this-firefox</code> into the address bar.</li>
            <li>Choose <strong>Load Temporary Add-on</strong> and select the ZIP.</li>
            <li>Sign into RSI in Firefox, then try the import again.</li>
            <li>Firefox removes temporary add-ons when the browser closes, so repeat these steps after restarting Firefox.</li>
          </ol>
        </section>
      </div>
    </div>
  </div>`;
}

function showRsiImportResult(result) {
  const details = [
    `${result.imported.length} pledged ship${result.imported.length === 1 ? "" : "s"} updated`,
    result.candidates?.length ? `${result.candidates.length} candidate${result.candidates.length === 1 ? "" : "s"} found` : "No ship candidates found",
    result.skipped.length ? `${result.skipped.length} item${result.skipped.length === 1 ? "" : "s"} skipped` : "",
    result.removed?.length ? `${result.removed.length} stale pledged ship${result.removed.length === 1 ? "" : "s"} removed` : "",
  ].filter(Boolean).join(". ");
  const summaryClass = result.imported.length ? "state" : "error";
  const summary = `<div class="${summaryClass} rsi-import-summary">
    <strong>${escapeHtml(details || "Pledged ship update complete.")}</strong>
    ${result.imported.length ? "" : "<p>No recognized ships were saved, and the existing hangar was left unchanged.</p>"}
    ${result.imported.length ? `<p>Updated: ${escapeHtml(result.imported.join(", "))}</p>` : ""}
    ${result.skipped.length ? `<p>Skipped: ${escapeHtml(result.skipped.slice(0, 20).join(", "))}</p>` : ""}
    ${result.removed?.length ? `<p>Removed because no longer present in RSI: ${escapeHtml(result.removed.join(", "))}</p>` : ""}
  </div>`;
  outputs.savedShips.insertAdjacentHTML("afterbegin", summary);
}

function showRsiImportProgress(progress) {
  const page = Math.max(1, Number(progress?.page) || 1);
  const totalPages = Math.max(page, Number(progress?.totalPages) || page);
  const percent = Math.min(100, Math.round((page / totalPages) * 100));
  const candidates = Math.max(0, Number(progress?.candidates) || 0);
  outputs.savedShips.innerHTML = `<div class="rsi-import-progress" role="status" aria-live="polite">
    <div><strong>Scanning RSI hangar</strong><span>Page ${page} of ${totalPages}</span></div>
    <div class="rsi-import-progress-track" role="progressbar" aria-label="RSI hangar pages scanned" aria-valuemin="0" aria-valuemax="${totalPages}" aria-valuenow="${page}">
      <span style="width: ${percent}%"></span>
    </div>
    <small>${candidates} ship or vehicle candidate${candidates === 1 ? "" : "s"} found</small>
  </div>`;
}

function rsiConnect(message, timeoutMs, onProgress) {
  return new Promise((resolve, reject) => {
    const requestId = Math.random().toString(36).slice(2);
    const timer = setTimeout(() => {
      window.removeEventListener("message", onMessage);
      reject(new Error("RSI browser connector did not respond."));
    }, timeoutMs);
    function onMessage(event) {
      if (event.source !== window) return;
      if (event.data.requestId !== requestId) return;
      if (event.data?.direction === "from-game-assist-rsi-progress") {
        onProgress?.(event.data.progress || {});
        return;
      }
      if (event.data?.direction !== "from-game-assist-rsi-connect") return;
      clearTimeout(timer);
      window.removeEventListener("message", onMessage);
      try {
        resolve(JSON.parse(event.data.message || "{}"));
      } catch {
        reject(new Error("RSI browser connector returned an unreadable response."));
      }
    }
    window.addEventListener("message", onMessage);
    window.postMessage({
      direction: "from-game-assist-rsi",
      requestId,
      message: JSON.stringify(message),
    }, window.location.origin);
  });
}

function rsiPledgePageHasNext(pageHtml, page) {
  const marker = `page=${page + 1}`;
  return String(pageHtml || "").includes(marker) || String(pageHtml || "").includes(`>${page + 1}<`);
}

function hangarSpecs(item) {
  const specs = [];
  if (item.manufacturer) specs.push(["Maker", item.manufacturer]);
  String(item.role || "")
    .split("|")
    .map((value) => value.trim())
    .filter(Boolean)
    .slice(0, 5)
    .forEach((value, index) => {
      const labels = ["Role", "Type", "Size", "Status", "Cargo"];
      specs.push([labels[index] || "Spec", value]);
    });
  return specs;
}

async function loadSavedBlueprints(options = {}) {
  if (!currentUser.authenticated) {
    savedBlueprintNames = new Set();
    outputs.savedBlueprints.innerHTML = stateMessage("Log in with Discord to save blueprints to your account.");
    return;
  }
  if (!options.quiet) outputs.savedBlueprints.innerHTML = stateMessage("Loading saved blueprints...");
  try {
    const blueprints = await api("/api/me/blueprints");
    savedBlueprintNames = new Set(blueprints.map((item) => item.name));
    if (!blueprints.length) {
      outputs.savedBlueprints.innerHTML = stateMessage("No saved blueprints yet.");
      return;
    }
    outputs.savedBlueprints.innerHTML = blueprints.map((item) => `<span class="saved-pill">
      <span>${escapeHtml(item.name)}</span>
      <button type="button" data-blueprint-remove="${escapeAttribute(item.name)}">Remove</button>
    </span>`).join("");
    outputs.savedBlueprints.querySelectorAll("[data-blueprint-remove]").forEach((button) => {
      button.addEventListener("click", async () => {
        await removeBlueprint(button.dataset.blueprintRemove);
      });
    });
  } catch (error) {
    outputs.savedBlueprints.innerHTML = errorMessage(error.message);
  }
}

async function loadInventory() {
  if (!currentUser.authenticated) {
    inventoryMaterialTotals = new Map();
    inventoryTypeFilters = new Map();
    syncInventoryTypeFilter();
    outputs.inventory.innerHTML = stateMessage("Log in with Discord to track station inventory.");
    return;
  }
  outputs.inventory.innerHTML = stateMessage("Loading inventory...");
  try {
    await api("/api/me/inventory/merge-duplicates", { method: "POST" });
    const [facets, allItems] = await Promise.all([
      loadInventoryFacets(),
      api("/api/me/inventory?sort_by=name"),
    ]);
    inventoryTypeFilters = inventoryTypesByCategory(allItems, facets.item_types || []);
    syncInventoryTypeFilter();
    const params = inventoryFilterParams();
    const items = params && params !== "sort_by=name" ? await api(`/api/me/inventory?${params}`) : allItems;
    inventoryMaterialTotals = inventoryTotals(allItems);
    if (!items.length) {
      outputs.inventory.innerHTML = stateMessage("No inventory items found.");
      return;
    }
    outputs.inventory.innerHTML = `<div class="inventory-table">
      ${items.map(renderInventoryItem).join("")}
    </div>`;
    bindInventoryButtons(outputs.inventory);
  } catch (error) {
    outputs.inventory.innerHTML = errorMessage(error.message);
  }
}

async function loadInventoryFacets() {
  const facets = await api("/api/me/inventory/facets");
  syncSelectOptions(document.querySelector("#inventoryLocationFilter"), facets.locations || []);
  syncSelectOptions(document.querySelector("#inventoryCategoryFilter"), facets.categories || []);
  return facets;
}

function inventoryTypesByCategory(items, allTypes) {
  const byCategory = new Map([["", new Set(allTypes)]]);
  for (const item of items) {
    const type = String(item.item_type || "").trim();
    if (!type) continue;
    const category = normalizeInventoryMergeKey(item.category);
    if (!byCategory.has(category)) byCategory.set(category, new Set());
    byCategory.get(category).add(type);
    byCategory.get("").add(type);
  }
  return byCategory;
}

function syncInventoryTypeFilter() {
  const selected = normalizeInventoryMergeKey(document.querySelector("#inventoryCategoryFilter")?.value);
  const knownTypes = inventoryTypesForCategory(selected);
  const savedTypes = inventoryTypeFilters.get(selected) || [];
  const types = new Map();
  for (const type of [...savedTypes, ...knownTypes]) types.set(type.toLowerCase(), type);
  syncSelectOptions(
    document.querySelector("#inventoryTypeFilter"),
    [...types.values()].sort((a, b) => a.localeCompare(b)),
  );
}

function inventoryTypesForCategory(category) {
  const normalized = normalizeInventoryMergeKey(category);
  const taxonomyKey = normalized === "personal weapons" ? "weapons" : normalized;
  const name = inventoryCategories.find((value) => normalizeInventoryMergeKey(value) === taxonomyKey);
  return name ? inventoryCategoryTypes[name] : [];
}

function syncSelectOptions(select, values) {
  if (!select) return;
  const current = select.value;
  const first = select.querySelector("option");
  select.innerHTML = "";
  if (first) select.append(first);
  values.forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    select.append(option);
  });
  select.value = values.includes(current) ? current : "";
}

function setupStaticInventorySelects() {
  document.querySelectorAll("[data-inventory-category-select]").forEach((select) => {
    populateInventoryCategorySelect(select, select.value);
    select.addEventListener("change", () => syncInventoryTypeSelectForCategory(select));
    syncInventoryTypeSelectForCategory(select);
  });
}

function inventoryCategorySelect(attribute, value, placeholder = "Category") {
  return `<select ${attribute} data-inventory-category-select>
    ${inventoryCategoryOptions(value, placeholder)}
  </select>`;
}

function inventoryTypeSelect(attribute, category, value, placeholder = "Item type") {
  return `<select ${attribute} data-inventory-type-select data-category="${escapeAttribute(category || "")}" data-placeholder="${escapeAttribute(placeholder)}">
    ${inventoryTypeOptions(category, value, placeholder)}
  </select>`;
}

function populateInventoryCategorySelect(select, selectedValue = "") {
  if (!select) return;
  select.innerHTML = inventoryCategoryOptions(selectedValue, select.dataset.placeholder || "Category");
  select.value = selectedValue && inventoryCategories.includes(selectedValue) ? selectedValue : "";
}

function syncInventoryTypeSelectForCategory(categorySelect) {
  const category = categorySelect.value;
  const container = categorySelect.closest(".inventory-row, .inventory-import-row, .field-row, .panel") || document;
  const typeSelect = container.querySelector("[data-inventory-type-select]");
  if (!typeSelect) return;
  const current = typeSelect.value;
  const allowed = inventoryTypesForCategory(category);
  const validCurrent = current && (allowed.includes(current) || !allowed.length) ? current : "";
  typeSelect.innerHTML = inventoryTypeOptions(category, validCurrent, typeSelect.dataset.placeholder || "Item type");
  typeSelect.value = validCurrent;
}

function setupInventoryCatalogAutocomplete() {
  const form = document.querySelector('form[data-action="inventoryAdd"]');
  const nameInput = form?.querySelector('[name="name"]');
  const categorySelect = form?.querySelector('[name="category"]');
  const typeSelect = form?.querySelector('[name="item_type"]');
  const sizeInput = form?.querySelector('[name="item_size"]');
  const datalist = document.querySelector("#inventoryCatalogSuggestions");
  const menu = form?.querySelector("[data-inventory-catalog-menu]");
  const status = form?.querySelector("[data-inventory-catalog-status]");
  if (!form || !nameInput || !categorySelect || !typeSelect || !sizeInput || !datalist || !menu) return;
  let suggestions = [];
  let requestNumber = 0;
  let timer = null;

  const clearSuggestions = (message = "") => {
    suggestions = [];
    requestNumber += 1;
    datalist.replaceChildren();
    menu.replaceChildren();
    menu.hidden = true;
    if (status) status.textContent = message;
  };

  const syncCategoryRequirement = () => {
    const hasCategory = Boolean(categorySelect.value);
    nameInput.disabled = !hasCategory;
    nameInput.placeholder = hasCategory
      ? `Start typing a ${categorySelect.value.toLowerCase()} item name`
      : "Select a category first";
    if (!hasCategory) clearSuggestions("Select a category before searching the game catalog.");
  };

  const applySuggestion = (selectedSuggestion = null) => {
    const normalized = normalizeInventoryMergeKey(nameInput.value);
    const suggestion = selectedSuggestion
      || suggestions.find((item) => normalizeInventoryMergeKey(item.name) === normalized);
    if (!suggestion) return;
    nameInput.value = suggestion.name;
    const category = categorySelect.value;
    typeSelect.innerHTML = inventoryTypeOptions(
      category,
      suggestion.item_type || "",
      typeSelect.dataset.placeholder || "Item type",
    );
    typeSelect.value = suggestion.item_type || "";
    sizeInput.value = suggestion.item_size || "";
    menu.hidden = true;
    if (status) status.textContent = `Matched ${suggestion.source_name || "game catalog"}; type and size filled automatically.`;
  };

  const renderSuggestionMenu = () => {
    menu.replaceChildren(...suggestions.slice(0, 8).map((item) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "inventory-catalog-option";
      const name = document.createElement("strong");
      name.textContent = item.name;
      const details = document.createElement("small");
      details.textContent = [item.category, item.item_type, item.item_size].filter(Boolean).join(" / ");
      button.append(name, details);
      button.addEventListener("click", () => applySuggestion(item));
      return button;
    }));
    menu.hidden = !suggestions.length;
  };

  const loadSuggestions = async () => {
    const query = nameInput.value.trim();
    if (!categorySelect.value) {
      clearSuggestions("Select a category before searching the game catalog.");
      return;
    }
    if (query.length < 2) {
      clearSuggestions();
      return;
    }
    const currentRequest = ++requestNumber;
    const params = new URLSearchParams({ query, limit: "12" });
    if (categorySelect.value) params.set("category", categorySelect.value);
    try {
      const payload = await api(`/api/me/inventory/catalog?${params}`);
      if (currentRequest !== requestNumber) return;
      suggestions = payload || [];
      datalist.replaceChildren(...suggestions.map((item) => {
        const option = document.createElement("option");
        option.value = item.name;
        option.label = [item.category, item.item_type, item.item_size].filter(Boolean).join(" / ");
        return option;
      }));
      renderSuggestionMenu();
      if (status) status.textContent = suggestions.length
        ? `${suggestions.length} game-catalog match${suggestions.length === 1 ? "" : "es"}. Select one to autofill details.`
        : "No catalog match yet; keep typing or enter the item manually.";
      applySuggestion();
    } catch (error) {
      if (status) status.textContent = `Catalog suggestions unavailable: ${error.message}`;
    }
  };

  nameInput.addEventListener("input", () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(loadSuggestions, 180);
  });
  nameInput.addEventListener("change", () => applySuggestion());
  nameInput.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !suggestions.length) return;
    event.preventDefault();
    applySuggestion(suggestions[0]);
  });
  nameInput.addEventListener("focus", () => {
    if (suggestions.length) menu.hidden = false;
  });
  categorySelect.addEventListener("change", () => {
    clearSuggestions();
    syncCategoryRequirement();
    loadSuggestions();
  });
  syncCategoryRequirement();
}

function setupInventorySearch() {
  const form = document.querySelector('form[data-action="inventorySearch"]');
  form?.querySelector("#inventoryCategoryFilter")?.addEventListener("change", syncInventoryTypeFilter);
  const query = form?.querySelector('[name="query"]');
  if (!form || !query) return;
  query.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    form.requestSubmit();
  });
}

const feedbackModal = document.querySelector("[data-feedback-modal]");
const feedbackForm = document.querySelector("[data-feedback-form]");
const feedbackImages = document.querySelector("[data-feedback-images]");
const feedbackPreviews = document.querySelector("[data-feedback-previews]");
const feedbackStatus = document.querySelector("[data-feedback-status]");
const feedbackSubmit = document.querySelector("[data-feedback-submit]");
const feedbackSuccessModal = document.querySelector("[data-feedback-success-modal]");
let feedbackPreviewUrls = [];

function closeFeedbackModal() {
  if (!feedbackModal) return;
  feedbackModal.hidden = true;
  document.body.classList.remove("feedback-modal-open");
  document.querySelector("[data-feedback-open]")?.focus();
}

async function openFeedbackModal() {
  if (!feedbackModal) return;
  feedbackModal.hidden = false;
  document.body.classList.add("feedback-modal-open");
  setFeedbackStatus("Submit here to create a new Discord forum post. You will receive a direct link to continue the conversation.");
  const guildSelect = feedbackModal.querySelector("[data-feedback-guild]");
  if (guildSelect && currentUser?.can_manage_guilds) {
    try {
      const guilds = await api("/api/bot-management/guilds");
      guildSelect.innerHTML = '<option value="">Primary SC Companion Discord only</option>' + guilds
        .filter((guild) => guild.bot_installed)
        .map((guild) => `<option value="${guild.id}">${escapeHtml(guild.name)}</option>`).join("");
    } catch (_) { /* The primary support destination remains available. */ }
  }
  feedbackModal.querySelector('[name="report_type"]')?.focus();
}

function closeFeedbackSuccess() {
  if (!feedbackSuccessModal) return;
  feedbackSuccessModal.hidden = true;
  document.body.classList.remove("feedback-modal-open");
  document.querySelector("[data-feedback-open]")?.focus();
}

function openFeedbackSuccess() {
  if (!feedbackSuccessModal) return;
  feedbackSuccessModal.hidden = false;
  document.body.classList.add("feedback-modal-open");
  feedbackSuccessModal.querySelector("[data-feedback-success-close]")?.focus();
}

const discordConsole = document.querySelector("[data-discord-console]");
const ticketList = document.querySelector("[data-ticket-list]");
const ticketMessages = document.querySelector("[data-ticket-messages]");
const ticketReplyForm = document.querySelector("[data-ticket-reply]");
let selectedTicket = null;
let allTickets = [];
let allApprovals = [];
let currentTicketTab = "open";
let ticketRefreshTimer = null;
let ticketRefreshInFlight = false;

async function jsonRequest(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.detail || "The request could not be completed.");
  return payload;
}

async function openDiscordConsole() {
  if (!discordConsole) return;
  discordConsole.hidden = false;
  document.body.classList.add("feedback-modal-open");
  try {
    await loadTickets();
    if (!ticketRefreshTimer) ticketRefreshTimer = window.setInterval(refreshDiscordConsole, 60_000);
  } catch (error) {
    if (ticketList) ticketList.textContent = error.message;
  }
}

function closeDiscordConsole() {
  if (!discordConsole) return;
  discordConsole.hidden = true;
  if (ticketRefreshTimer) window.clearInterval(ticketRefreshTimer);
  ticketRefreshTimer = null;
  document.body.classList.remove("feedback-modal-open");
}

function renderAwardManagement(config) {
  const awards = config.awards || { settings: {}, definitions: [], pending_reports: [], grants: [], roles: [] };
  const settings = awards.settings || {};
  const roleOptions = ['<option value="">Server owner only</option>', ...(awards.roles || []).map((role) => `<option value="${role.id}" ${String(settings.manager_role_id || "") === String(role.id) ? "selected" : ""}>${escapeHtml(role.name)}</option>`)].join("");
  const channelOptions = ['<option value="">No Discord announcements</option>', ...config.channels.filter((channel) => [0, 5].includes(channel.type)).map((channel) => `<option value="${channel.id}" ${String(settings.announcement_channel_id || "") === String(channel.id) ? "selected" : ""}>#${escapeHtml(channel.name)}</option>`)].join("");
  const definitions = awards.definitions || [];
  const activeAwards = definitions.filter((award) => award.active);
  return `<section class="bot-award-management" data-award-management data-guild-id="${config.guild.id}" data-enabled="${settings.enabled ? "true" : "false"}">
    <div class="section-heading"><h3>Awards</h3><p>Create contract trackers and custom awards, review reports, and announce recipients in Discord.</p></div>
    <form data-award-settings-form class="tool-card award-form"><div class="award-card-heading"><div><h4>Award settings</h4><p>Control who manages awards and where earned awards are announced.</p></div></div>
      <div class="reputation-reviewer-row">
        <label class="award-toggle reputation-role-toggle"><input type="checkbox" name="auto_create_role"><span><strong>Create manager role</strong><small>SC Companion creates or reuses the Award Manager role.</small></span></label>
        <label class="reputation-role-field"><span>Or choose an existing role</span><select name="manager_role_id">${roleOptions}</select><small>The server owner always has access.</small></label>
      </div>
      <label><span>Where should awards be announced?</span><select name="announcement_channel_id">${channelOptions}</select><small>Create or repair the Awards category from the Features tab if needed.</small></label>
      <div class="award-form-actions"><button type="submit">Save Award Settings</button><span class="form-note" data-award-status></span></div>
    </form>
    <details class="tool-card award-create-section award-create-disclosure">
      <summary><span class="award-create-summary"><span class="award-create-emblem" aria-hidden="true">🏅</span><span><span class="guide-kicker">AWARDS / NEW</span><strong>Create New Award</strong><small>Create an award as a custom recognition or requirement-based achievement.</small></span></span><span class="award-disclosure-chevron" aria-hidden="true">⌄</span></summary>
      <div class="award-create-layout">
        <form data-award-create-form class="tool-card award-form award-create-card">
          <label><span>Award title <b aria-hidden="true">*</b></span><input name="title" maxlength="80" placeholder="Example: Outstanding Service" required><small data-award-title-count>0/80 characters</small></label>
          <label><span>Discord role color</span><input name="role_color" type="color" value="#d5a94e"><small>This color is used for the award's Discord role.</small></label>
          <div class="award-create-divider"></div>
          <label><span>Description <b aria-hidden="true">*</b></span><textarea name="description" maxlength="500" rows="5" placeholder="What this award represents and why it matters..." required></textarea><small data-award-description-count>0/500 characters</small></label>
          <label><span>Requirements</span><textarea name="requirements" rows="6" placeholder="Enter one task or achievement per line\nExample: Complete a community event\nExample: Assist another member"></textarea><small><span data-award-requirement-count>0/20 requirements</span> · Leave blank when the award does not require tracked progress.</small></label>
          <div class="award-create-divider"></div>
          <div class="award-form-actions award-create-actions"><button type="submit" class="award-create-primary"><span aria-hidden="true">✓</span> Create Award</button><button type="button" class="award-create-cancel" data-award-create-cancel>Cancel</button><span class="form-note" data-award-status></span></div>
        </form>
        <aside class="tool-card award-create-info"><h4><span aria-hidden="true">ⓘ</span> Award creation</h4><p><strong>Custom award</strong><br>Leave requirements blank and grant it manually with a short citation.</p><p><strong>Tracked award</strong><br>Add one task or achievement per line. Members report each item through Discord for manager review.</p><p><strong>Manager granted</strong><br>Completing every requirement makes a member eligible. A manager still decides when to grant the award.</p></aside>
      </div>
    </details>
    <section class="award-existing-section"><div class="award-existing-heading"><div><p class="guide-kicker">AWARDS / MANAGE</p><h4>Existing Awards</h4><p>Edit award details, requirements, and availability using the same layout as award creation.</p></div><span class="award-count-badge">${definitions.length}</span></div>
      <div class="award-existing-list">${definitions.length ? definitions.map((award) => `<details class="tool-card award-edit-disclosure"><summary><span class="award-summary-title"><span class="award-summary-medal" aria-hidden="true">🏅</span><span>${escapeHtml(award.name)}</span></span><span class="award-summary-action"><span>${award.active ? "Active" : "Inactive"}</span><span class="award-disclosure-chevron" aria-hidden="true">⌄</span></span></summary><form data-award-edit-form data-award-id="${award.id}" class="award-form award-create-card award-edit-card">
        <div class="award-edit-heading"><div><span class="award-type-badge">${escapeHtml(award.award_type === "tracker" ? "Tracked award" : "Custom award")}</span><h5>${escapeHtml(award.name)}</h5></div><span class="award-status-badge ${award.active ? "is-active" : "is-inactive"}">${award.active ? "Active" : "Inactive"}</span></div>
        <label><span>Award title <b aria-hidden="true">*</b></span><input name="name" maxlength="80" value="${escapeAttribute(award.name)}" required><small>${award.name.length}/80 characters</small></label>
        <label><span>Discord role color</span><input name="role_color" type="color" value="#${Number(award.role_color ?? 14002510).toString(16).padStart(6, "0")}"><small>Saving updates the matching Discord role color.</small></label>
        <div class="award-create-divider"></div>
        <label><span>Description <b aria-hidden="true">*</b></span><textarea name="description" maxlength="500" rows="5" required>${escapeHtml(award.description)}</textarea><small>${award.description.length}/500 characters</small></label>
        <label><span>Requirements</span><textarea name="requirements" rows="6" ${award.award_type === "custom" ? "disabled" : ""}>${escapeHtml((award.requirements || []).join("\n"))}</textarea><small>${award.requirements?.length || 0}/20 requirements${award.award_type === "custom" ? " · Custom awards do not track requirements." : ""}</small></label>
        <label class="award-toggle award-active-toggle"><input type="checkbox" name="active" ${award.active ? "checked" : ""}><span><strong>Available to members</strong><small>Inactive awards remain saved but cannot receive new submissions or grants.</small></span></label>
        <div class="award-create-divider"></div>
        <div class="award-form-actions award-create-actions"><button type="submit" class="award-create-primary">Save Award</button><button type="button" class="award-delete-button" data-award-delete data-award-id="${award.id}" data-award-name="${escapeAttribute(award.name)}">Delete Award</button><span class="form-note" data-award-status></span></div>
      </form></details>`).join("") : '<div class="state">No awards created yet.</div>'}</div>
    </section>
    <div class="tool-card award-card award-review-card"><div class="award-card-heading"><div><p class="guide-kicker">AWARDS / REVIEW</p><h4>Completion reports</h4><p>Members submit award requests from the Discord Award Panel. Review them here.</p></div><span class="award-count-badge">${(awards.pending_reports || []).length}</span></div>${(awards.pending_reports || []).length ? awards.pending_reports.map((report) => `<div class="bot-management-actions"><span><strong>${escapeHtml(report.award_name)}</strong><br>${escapeHtml(report.user_name)} — ${escapeHtml(report.task_name)}<br><small>${escapeHtml(report.citation)}</small></span><button type="button" data-award-review data-report-id="${report.id}" data-decision="approved">Approve</button><button type="button" data-award-review data-report-id="${report.id}" data-decision="rejected">Reject</button></div>`).join("") : '<div class="state award-empty-state">No reports are waiting.</div>'}</div>
    <details class="tool-card award-log-card"><summary><span><span class="guide-kicker">AWARDS / HISTORY</span><strong>Award Log</strong><small>Issued awards and recipients</small></span><span class="award-summary-action"><span>${(awards.grants || []).length} issued</span><span class="award-disclosure-chevron" aria-hidden="true">⌄</span></span></summary><div class="award-log-list">${(awards.grants || []).length ? awards.grants.map((grant) => `<article class="award-log-entry"><div><strong>${escapeHtml(grant.award_name)}</strong><span>${escapeHtml(grant.recipient_name)} · <code>${escapeHtml(String(grant.recipient_id))}</code></span></div><p>${escapeHtml(grant.citation)}</p><small>Issued ${escapeHtml(dateTime(grant.granted_at))} · Manager <code>${escapeHtml(String(grant.granted_by))}</code></small></article>`).join("") : '<div class="state award-empty-state">No awards have been issued yet.</div>'}</div></details>
    <form data-award-grant-form class="tool-card award-form award-grant-card"><div class="award-card-heading"><div><p class="guide-kicker">AWARDS / GRANT</p><h4>Grant an award</h4><p>Assign an active award directly to a Discord member.</p></div></div>
      <div class="award-field-grid"><label><span>Award</span><select name="award_id" required><option value="">Choose an award...</option>${activeAwards.map((award) => `<option value="${award.id}">${escapeHtml(award.name)}${award.requirements?.length ? " (requirements tracked)" : ""}</option>`).join("")}</select></label><label><span>Discord member ID</span><input name="member_id" inputmode="numeric" pattern="[0-9]+" placeholder="Example: 123456789012345678" required><small>Enable Developer Mode in Discord to copy an ID.</small></label></div>
      <label><span>Citation</span><textarea name="citation" maxlength="280" rows="3" placeholder="Briefly explain why this member earned the award." required></textarea><small>Up to 280 characters. This appears in the Discord announcement.</small></label>
      <div class="award-form-actions"><button type="submit" ${activeAwards.length ? "" : "disabled"}>Grant and Announce</button><span class="form-note" data-award-status>${activeAwards.length ? "" : "Create an active award first."}</span></div>
    </form>
  </section>`;
}

function awardRequirements(value) {
  return [...new Set(String(value || "").split(/[;|\n]+/).map((item) => item.trim()).filter(Boolean))];
}

async function awardDashboardRequest(form, path, method, body) {
  const section = form.closest("[data-award-management]");
  const status = form.querySelector("[data-award-status]");
  if (status) status.textContent = "Saving...";
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(section.dataset.guildId)}/awards${path}`, { method, body });
    await loadGuildBotConfiguration(section.dataset.guildId);
  } catch (error) {
    if (status) status.textContent = error.message;
  }
}

async function saveAwardSettings(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const section = form.closest("[data-award-management]");
  await awardDashboardRequest(form, "/settings", "PUT", { enabled: section.dataset.enabled === "true", manager_role_id: form.elements.manager_role_id.value || null, announcement_channel_id: form.elements.announcement_channel_id.value || null, auto_create_role: form.elements.auto_create_role.checked });
}

async function createDashboardAward(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const requirements = awardRequirements(form.elements.requirements.value);
  await awardDashboardRequest(form, "", "POST", { name: form.elements.title.value, description: form.elements.description.value, award_type: requirements.length ? "tracker" : "custom", requirements, role_color: form.elements.role_color.value });
}

async function saveReputationSettings(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const section = form.closest("[data-reputation-management]");
  const status = form.querySelector("[data-reputation-status]");
  status.textContent = "Saving...";
  try {
    const enabled = section.dataset.enabled === "true";
    const result = await api(`/api/bot-management/guilds/${encodeURIComponent(section.dataset.guildId)}/reputation/settings`, { method: "PUT", body: { enabled, reviewer_role_id: form.elements.reviewer_role_id.value || null, auto_create_role: form.elements.auto_create_role.checked } });
    const provisioning = enabled && result.reviewer_role_id
      ? await api(`/api/bot-management/guilds/${encodeURIComponent(section.dataset.guildId)}/reputation/channels`, { method: "POST" })
      : null;
    const message = provisioning?.status === "pending" ? provisioning.message
      : result.reviewer_role_id ? "Progress Tracker settings saved." : "Choose a reviewer role or let SC Companion create one.";
    await loadGuildBotConfiguration(section.dataset.guildId);
    const updated = outputs.botManagement.querySelector("[data-reputation-status]");
    if (updated) updated.textContent = message;
  } catch (error) { status.textContent = error.message; }
}

async function editDashboardAward(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const requirements = awardRequirements(form.elements.requirements.value);
  await awardDashboardRequest(form, `/${form.dataset.awardId}`, "PUT", { name: form.elements.name.value, description: form.elements.description.value, requirements, active: form.elements.active.checked, role_color: form.elements.role_color.value });
}

async function deleteDashboardAward(event) {
  const button = event.currentTarget;
  const section = button.closest("[data-award-management]");
  const awardName = button.dataset.awardName || "this award";
  const accepted = await confirmDestructiveAction({
    title: `Delete ${awardName}?`,
    message: "This removes the award, its Discord role, reports, and grant history. This cannot be undone.",
    confirmLabel: "Delete Award",
  });
  if (!accepted) return;
  button.disabled = true;
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(section.dataset.guildId)}/awards/${encodeURIComponent(button.dataset.awardId)}`, { method: "DELETE" });
    await loadGuildBotConfiguration(section.dataset.guildId);
  } catch (error) {
    button.disabled = false;
    window.alert(error.message);
  }
}

async function reviewDashboardAward(event) {
  const button = event.currentTarget;
  const section = button.closest("[data-award-management]");
  button.disabled = true;
  try {
    await api(`/api/bot-management/guilds/${encodeURIComponent(section.dataset.guildId)}/awards/reports/${button.dataset.reportId}`, { method: "POST", body: { decision: button.dataset.decision } });
    await loadGuildBotConfiguration(section.dataset.guildId);
  } catch (error) {
    button.disabled = false;
    window.alert(error.message);
  }
}

async function grantDashboardAward(event) {
  event.preventDefault();
  const form = event.currentTarget;
  await awardDashboardRequest(form, "/grants", "POST", { award_id: Number(form.elements.award_id.value), member_id: form.elements.member_id.value, citation: form.elements.citation.value });
}

async function refreshDiscordConsole() {
  if (!discordConsole || discordConsole.hidden || ticketRefreshInFlight) return;
  ticketRefreshInFlight = true;
  const selectedId = selectedTicket?.id;
  try {
    await loadTickets();
    if (selectedId) {
      const selectedButton = document.querySelector(`[data-ticket-id="${CSS.escape(String(selectedId))}"]`);
      if (selectedButton) await selectTicket(selectedButton);
    }
  } catch (_) {
    // Keep the current inbox visible and try again on the next interval.
  } finally {
    ticketRefreshInFlight = false;
  }
}

async function loadTickets() {
  if (!ticketList) return;
  ticketList.textContent = "Loading tickets...";
  [allTickets, allApprovals] = await Promise.all([
    jsonRequest("/api/admin/feedback/tickets"),
    jsonRequest("/api/reviews/pending"),
  ]);
  renderTicketList();
}

function isArchivedTicket(ticket) {
  return Boolean(ticket.archived || ticket.status === "resolved");
}

function renderTicketList() {
  const openTickets = allTickets.filter((ticket) => !isArchivedTicket(ticket));
  const archivedTickets = allTickets.filter(isArchivedTicket);
  document.querySelector('[data-ticket-count="open"]').textContent = openTickets.length;
  document.querySelector('[data-ticket-count="archived"]').textContent = archivedTickets.length;
  document.querySelector('[data-ticket-count="approvals"]').textContent = allApprovals.length;
  if (currentTicketTab === "approvals") {
    ticketList.innerHTML = allApprovals.length ? allApprovals.map((review) => `<button type="button" data-approval-id="${review.id}" data-approval-queue="${escapeAttribute(review.queue)}"><strong>#${review.id} — ${escapeHtml(review.review_type)}</strong><span><span class="ticket-status">waiting approval</span>${escapeHtml(review.submitted_by_name || "SC Companion user")}</span></button>`).join("") : '<p class="ticket-empty">No pending approvals.</p>';
    return;
  }
  const tickets = currentTicketTab === "archived" ? archivedTickets : openTickets;
  ticketList.innerHTML = tickets.length ? tickets.map((ticket) => `<button type="button" data-ticket-id="${escapeAttribute(ticket.id)}" data-ticket-name="${escapeAttribute(ticket.name)}" data-ticket-status="${escapeAttribute(ticket.status)}"><strong>${escapeHtml(ticket.name)}</strong><span><span class="ticket-status">${escapeHtml(ticket.status.replaceAll("_", " "))}</span>${ticket.message_count} messages</span></button>`).join("") : `<p class="ticket-empty">No ${currentTicketTab} tickets.</p>`;
}

function selectApproval(button) {
  const review = allApprovals.find((item) => String(item.id) === button.dataset.approvalId && item.queue === button.dataset.approvalQueue);
  if (!review) return;
  selectedTicket = null;
  ticketReplyForm.hidden = true;
  document.querySelector("[data-ticket-title]").textContent = `Approval #${review.id} — ${review.review_type}`;
  const details = Object.entries(review.payload || {}).map(([key, value]) => `<article><strong>${escapeHtml(key.replaceAll("_", " "))}</strong><p>${escapeHtml(String(value ?? ""))}</p></article>`).join("");
  ticketMessages.innerHTML = `${details}<div class="feedback-actions"><button type="button" data-approval-decision="approved" data-approval-id="${review.id}" data-approval-queue="${escapeAttribute(review.queue)}">Approve</button><button type="button" data-approval-decision="rejected" data-approval-id="${review.id}" data-approval-queue="${escapeAttribute(review.queue)}">Reject</button></div>`;
}

async function decideApproval(button) {
  button.disabled = true;
  await jsonRequest(`/api/reviews/${button.dataset.approvalId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision: button.dataset.approvalDecision, queue: button.dataset.approvalQueue }),
  });
  await loadTickets();
  document.querySelector("[data-ticket-title]").textContent = "Approval requests";
  ticketMessages.innerHTML = "<p>The request was updated successfully.</p>";
}

async function selectTicket(button) {
  selectedTicket = { id: button.dataset.ticketId, name: button.dataset.ticketName };
  document.querySelectorAll("[data-ticket-id]").forEach((item) => item.classList.toggle("selected", item === button));
  document.querySelector("[data-ticket-title]").textContent = selectedTicket.name;
  ticketMessages.textContent = "Loading conversation...";
  const messages = await jsonRequest(`/api/admin/feedback/tickets/${selectedTicket.id}/messages`);
  ticketMessages.innerHTML = messages.map(renderTicketMessage).join("");
  ticketReplyForm.hidden = false;
  ticketReplyForm.elements.status.value = button.dataset.ticketStatus || "open";
  ticketMessages.scrollTop = ticketMessages.scrollHeight;
}

function renderTicketMessage(message) {
  const attachmentImages = (message.attachments || []).filter((item) => String(item.content_type || "").startsWith("image/") || /\.(png|jpe?g|gif|webp)$/i.test(item.filename || "")).map((item) => item.url);
  const embedImages = (message.embeds || []).flatMap((embed) => [embed.image?.url, embed.thumbnail?.url]).filter(Boolean);
  const images = [...new Set([...attachmentImages, ...embedImages])].filter((url) => /^https?:\/\//i.test(url));
  const files = (message.attachments || []).filter((item) => item.url && !attachmentImages.includes(item.url));
  const media = images.map((url) => `<a class="ticket-image" href="${escapeAttribute(url)}" target="_blank" rel="noopener"><img src="${escapeAttribute(url)}" alt="Ticket attachment"></a>`).join("");
  const fileLinks = files.map((item) => `<a class="ticket-file" href="${escapeAttribute(item.url)}" target="_blank" rel="noopener">${escapeHtml(item.filename || "Open attachment")}</a>`).join("");
  const embedText = (message.embeds || []).flatMap((embed) => [
    embed.description,
    ...(embed.fields || []).map((field) => `${field.name || "Details"}\n${field.value || ""}`),
    (!embed.description && !(embed.fields || []).length) ? embed.title : "",
  ]).filter(Boolean).join("\n\n");
  const body = message.content || embedText || (media ? "Image attached" : "Discord embed or attachment");
  return `<article><div class="ticket-message-heading"><strong>${escapeHtml(message.author)}</strong><time>${escapeHtml(message.timestamp ? new Date(message.timestamp).toLocaleString() : "")}</time></div><p>${escapeHtml(body)}</p>${media}${fileLinks}</article>`;
}

function clearFeedbackPreviews() {
  feedbackPreviewUrls.forEach((url) => URL.revokeObjectURL(url));
  feedbackPreviewUrls = [];
  if (feedbackPreviews) feedbackPreviews.innerHTML = "";
}

function renderFeedbackPreviews() {
  clearFeedbackPreviews();
  if (!feedbackImages || !feedbackPreviews) return;
  const files = Array.from(feedbackImages.files || []);
  const validFiles = files.filter((file) => file.type.startsWith("image/") && file.size <= 8 * 1024 * 1024).slice(0, 4);
  if (files.length !== validFiles.length && feedbackStatus) {
    feedbackStatus.textContent = "Use up to 4 supported images, with a maximum size of 8 MB each.";
  }
  validFiles.forEach((file) => {
    const url = URL.createObjectURL(file);
    feedbackPreviewUrls.push(url);
    const figure = document.createElement("figure");
    figure.className = "feedback-preview";
    const image = document.createElement("img");
    image.src = url;
    image.alt = "Attachment preview";
    const caption = document.createElement("figcaption");
    caption.textContent = file.name;
    figure.append(image, caption);
    feedbackPreviews.append(figure);
  });
}

function setFeedbackStatus(message) {
  if (!feedbackStatus) return;
  feedbackStatus.textContent = message;
}

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-feedback-open]")) openFeedbackModal();
  if (event.target.closest("[data-feedback-close]")) closeFeedbackModal();
  if (event.target === feedbackModal) closeFeedbackModal();
  if (event.target.closest("[data-feedback-success-close]")) closeFeedbackSuccess();
  if (event.target === feedbackSuccessModal) closeFeedbackSuccess();
  if (event.target.closest("[data-discord-console-open]")) openDiscordConsole();
  if (event.target.closest("[data-discord-console-close]") || event.target === discordConsole) closeDiscordConsole();
  if (event.target.closest("[data-ticket-refresh]")) loadTickets().catch((error) => { ticketList.textContent = error.message; });
  const tab = event.target.closest("[data-ticket-tab]");
  if (tab) {
    currentTicketTab = tab.dataset.ticketTab;
    document.querySelectorAll("[data-ticket-tab]").forEach((button) => {
      const active = button === tab;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", String(active));
    });
    selectedTicket = null;
    ticketReplyForm.hidden = true;
    document.querySelector("[data-ticket-title]").textContent = "Ticket conversation";
    ticketMessages.innerHTML = "<p>Select a ticket on the left to read and respond.</p>";
    renderTicketList();
  }
  const ticketButton = event.target.closest("[data-ticket-id]");
  if (ticketButton) selectTicket(ticketButton).catch((error) => { ticketMessages.textContent = error.message; });
  const approvalButton = event.target.closest("[data-approval-id]:not([data-approval-decision])");
  if (approvalButton) selectApproval(approvalButton);
  const approvalDecision = event.target.closest("[data-approval-decision]");
  if (approvalDecision) decideApproval(approvalDecision).catch((error) => { ticketMessages.textContent = error.message; });
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && feedbackModal && !feedbackModal.hidden) closeFeedbackModal();
  else if (event.key === "Escape" && feedbackSuccessModal && !feedbackSuccessModal.hidden) closeFeedbackSuccess();
});

feedbackImages?.addEventListener("change", renderFeedbackPreviews);
feedbackForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!feedbackForm.reportValidity()) return;
  if (feedbackSubmit) {
    feedbackSubmit.disabled = true;
    feedbackSubmit.textContent = "Submitting...";
  }
  setFeedbackStatus("Creating your Discord forum post...");
  try {
    const formData = new FormData(feedbackForm);
    if (!feedbackImages?.files?.length) formData.delete("images");
    const response = await fetch("/api/me/feedback", {
      method: "POST",
      credentials: "same-origin",
      body: formData,
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.detail || "The report could not be submitted.");
    feedbackForm.reset();
    clearFeedbackPreviews();
    closeFeedbackModal();
    const successMessage = document.querySelector("#feedbackSuccessMessage");
    const ticketLink = document.querySelector("[data-feedback-ticket-link]");
    if (successMessage) successMessage.textContent = "Your report is now in the Discord feedback forum. You can continue the conversation there and receive status updates.";
    if (ticketLink) { ticketLink.href = payload.ticket_url || "#"; ticketLink.hidden = !payload.ticket_url; }
    openFeedbackSuccess();
  } catch (error) {
    setFeedbackStatus(error.message);
  } finally {
    if (feedbackSubmit) {
      feedbackSubmit.disabled = false;
      feedbackSubmit.textContent = "Submit to Discord";
    }
  }
});

ticketReplyForm?.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedTicket) return;
  const content = ticketReplyForm.elements.content.value.trim();
  const status = ticketReplyForm.elements.status.value;
  try {
    if (content) await jsonRequest(`/api/admin/feedback/tickets/${selectedTicket.id}/reply`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ content }) });
    await jsonRequest(`/api/admin/feedback/tickets/${selectedTicket.id}/status`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status }) });
    ticketReplyForm.elements.content.value = "";
    await loadTickets();
    const selectedButton = document.querySelector(`[data-ticket-id="${selectedTicket.id}"]`);
    if (selectedButton) await selectTicket(selectedButton);
    else {
      selectedTicket = null;
      ticketReplyForm.hidden = true;
      document.querySelector("[data-ticket-title]").textContent = "Ticket conversation";
      ticketMessages.innerHTML = "<p>The ticket moved to the Archived tab.</p>";
    }
  } catch (error) { ticketMessages.insertAdjacentHTML("beforeend", `<p>${escapeHtml(error.message)}</p>`); }
});

function setChangeAdminVisibility(canManageChanges) {
  document.querySelectorAll("[data-change-admin-only]").forEach((element) => {
    element.hidden = !canManageChanges;
    if (!canManageChanges && element.classList.contains("tool-panel")) element.classList.remove("active");
  });
  document.querySelectorAll("[data-change-admin-only][data-tool-target]").forEach((button) => {
    button.hidden = !canManageChanges;
    if (!canManageChanges) button.classList.remove("active");
  });
  const miningPanel = document.querySelector("#mining");
  if (miningPanel) updateToolContainers(miningPanel);
}

function inventoryTotals(items) {
  const totals = new Map();
  items.forEach((item) => {
    const key = normalizeInventoryMergeKey(item.name);
    totals.set(key, (totals.get(key) || 0) + Number(item.quantity || 0));
  });
  return totals;
}

function blueprintCraftability(item) {
  if (!currentUser.authenticated) return "Log in to compare materials";
  if (!item.ingredients?.length) return "No ingredient data";
  const missing = item.ingredients.filter((ingredient) => {
    const required = Number(ingredient.quantity || 0);
    return required > (inventoryMaterialTotals.get(normalizeInventoryMergeKey(ingredient.name)) || 0);
  });
  if (!missing.length) return "Ready with saved inventory";
  return `Missing ${missing.slice(0, 3).map((ingredient) => {
    const owned = inventoryMaterialTotals.get(normalizeInventoryMergeKey(ingredient.name)) || 0;
    return `${Math.max(0, Number(ingredient.quantity || 0) - owned)} ${ingredient.name}`;
  }).join(", ")}${missing.length > 3 ? ` +${missing.length - 3} more` : ""}`;
}

function showScannerWorkInProgressNotice(scannerName) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "scanner-notice-backdrop";
    backdrop.innerHTML = `<section class="scanner-notice-dialog" role="dialog" aria-modal="true" aria-labelledby="scannerNoticeTitle" aria-describedby="scannerNoticeMessage">
      <p class="scanner-notice-kicker">WORK IN PROGRESS</p>
      <h2 id="scannerNoticeTitle">${escapeHtml(scannerName)}</h2>
      <p id="scannerNoticeMessage">This scanner is a work in progress and may not currently be fully functional. Results can be incomplete or inaccurate, so please review all matches before saving them.</p>
      <button type="button" data-scanner-notice-accept>I Understand</button>
    </section>`;
    const finish = () => {
      document.removeEventListener("keydown", onKeyDown);
      backdrop.remove();
      resolve();
    };
    const onKeyDown = (event) => {
      if (event.key === "Escape" || event.key === "Enter") finish();
    };
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) finish();
    });
    backdrop.querySelector("[data-scanner-notice-accept]").addEventListener("click", finish);
    document.addEventListener("keydown", onKeyDown);
    document.body.append(backdrop);
    backdrop.querySelector("[data-scanner-notice-accept]").focus();
  });
}

function bindInventoryCategoryMenus(target) {
  target.querySelectorAll("[data-inventory-category-select]").forEach((select) => {
    select.addEventListener("change", () => syncInventoryTypeSelectForCategory(select));
  });
}

function inventoryCategoryOptions(selectedValue = "", placeholder = "Category") {
  const values = selectedValue && !inventoryCategories.includes(selectedValue)
    ? [selectedValue, ...inventoryCategories]
    : inventoryCategories;
  return [
    `<option value="">${escapeHtml(placeholder)}</option>`,
    ...values.map((value) => `<option value="${escapeAttribute(value)}" ${value === selectedValue ? "selected" : ""}>${escapeHtml(value)}</option>`),
  ].join("");
}

function inventoryTypeOptions(category, selectedValue = "", placeholder = "Item type") {
  const baseValues = inventoryTypesForCategory(category);
  const values = selectedValue && !baseValues.includes(selectedValue)
    ? [selectedValue, ...baseValues]
    : baseValues;
  return [
    `<option value="">${escapeHtml(placeholder)}</option>`,
    ...values.map((value) => `<option value="${escapeAttribute(value)}" ${value === selectedValue ? "selected" : ""}>${escapeHtml(value)}</option>`),
  ].join("");
}

function renderInventoryItem(item) {
  const id = String(item.id);
  return `<article class="inventory-row" data-inventory-id="${escapeAttribute(id)}">
    <div class="inventory-card-main inventory-card-primary">
      <label class="inventory-name-field">
      <span>Name</span>
      <input data-inventory-name="${escapeAttribute(id)}" value="${escapeAttribute(item.name)}">
      </label>
      <label class="inventory-category-field">
      <span>Category</span>
      ${inventoryCategorySelect(`data-inventory-category="${escapeAttribute(id)}"`, item.category || "")}
      </label>
      <label class="inventory-type-field">
      <span>Item Type</span>
      ${inventoryTypeSelect(`data-inventory-type="${escapeAttribute(id)}"`, item.category || "", item.item_type || "", "No type set")}
      </label>
      <label class="inventory-location-field">
      <span>Station / location</span>
      <input data-inventory-location="${escapeAttribute(id)}" value="${escapeAttribute(item.location)}">
      </label>
      <label class="inventory-quantity-field">
      <span>Found/Crafted Qty</span>
      <input data-inventory-quantity="${escapeAttribute(id)}" type="number" min="0" step="1" value="${escapeAttribute(Math.round(Number(item.quantity) || 0))}">
      </label>
    </div>
    <details class="inventory-more">
      <summary>Notes</summary>
      <div class="inventory-card-main inventory-card-secondary">
        <label class="inventory-size-field">
        <span>Size</span>
        <input data-inventory-size="${escapeAttribute(id)}" value="${escapeAttribute(item.item_size || "")}">
        </label>
        <label class="inventory-quality-field">
        <span>Quality</span>
        <input data-inventory-quality="${escapeAttribute(id)}" type="number" min="0" step="0.01" value="${escapeAttribute(item.quality ?? "")}">
        </label>
        <label class="inventory-scu-field">
        <span>SCU</span>
        <input data-inventory-volume="${escapeAttribute(id)}" type="number" min="0" step="0.000001" value="${escapeAttribute(item.volume_scu ?? "")}">
        </label>
      </div>
      <label class="inventory-notes-field">
        <span>Notes</span>
        <textarea data-inventory-notes="${escapeAttribute(id)}">${escapeHtml(item.notes || "")}</textarea>
      </label>
    </details>
    <div class="inventory-actions">
      <input data-inventory-transfer-location="${escapeAttribute(id)}" placeholder="Move to station">
      <button type="button" data-inventory-transfer="${escapeAttribute(id)}">Transfer</button>
      <button type="button" data-inventory-update="${escapeAttribute(id)}">Update</button>
      <button type="button" data-inventory-remove="${escapeAttribute(id)}">Remove</button>
    </div>
  </article>`;
}

function bindInventoryButtons(target) {
  bindInventoryCategoryMenus(target);
  target.querySelectorAll("[data-inventory-update]").forEach((button) => {
    button.addEventListener("click", async () => {
      const original = button.textContent;
      button.disabled = true;
      button.textContent = "Saving...";
      try {
        await updateInventoryItem(button.dataset.inventoryUpdate);
        button.textContent = "Saved";
      } catch (error) {
        outputs.inventory.innerHTML = errorMessage(error.message);
      } finally {
        button.disabled = false;
        setTimeout(() => {
          if (button.isConnected) button.textContent = original;
        }, 1200);
      }
    });
  });
  target.querySelectorAll("[data-inventory-transfer]").forEach((button) => {
    button.addEventListener("click", async () => {
      const id = button.dataset.inventoryTransfer;
      const location = target.querySelector(`[data-inventory-transfer-location="${cssEscape(id)}"]`)?.value.trim();
      if (!location) return;
      await api(`/api/me/inventory/${encodeURIComponent(id)}/transfer`, { method: "POST", body: { location } });
      await loadInventory();
    });
  });
  target.querySelectorAll("[data-inventory-remove]").forEach((button) => {
    button.addEventListener("click", async () => {
      button.disabled = true;
      button.textContent = "Removing...";
      try {
        await api(`/api/me/inventory/${encodeURIComponent(button.dataset.inventoryRemove)}`, { method: "DELETE" });
        await loadInventory();
      } catch (error) {
        outputs.inventory.innerHTML = errorMessage(error.message);
      }
    });
  });
}

async function updateInventoryItem(id) {
  const row = document.querySelector(`[data-inventory-id="${cssEscape(id)}"]`);
  if (!row) throw new Error("Inventory row was not found.");
  await api(`/api/me/inventory/${encodeURIComponent(id)}`, {
    method: "PUT",
    body: {
      name: row.querySelector(`[data-inventory-name="${cssEscape(id)}"]`)?.value || "",
      category: row.querySelector(`[data-inventory-category="${cssEscape(id)}"]`)?.value || "",
      item_type: row.querySelector(`[data-inventory-type="${cssEscape(id)}"]`)?.value || "",
      item_size: row.querySelector(`[data-inventory-size="${cssEscape(id)}"]`)?.value || "",
      location: row.querySelector(`[data-inventory-location="${cssEscape(id)}"]`)?.value || "",
      quantity: Math.round(Number(row.querySelector(`[data-inventory-quantity="${cssEscape(id)}"]`)?.value || 0)),
      quality: nullableNumber(row.querySelector(`[data-inventory-quality="${cssEscape(id)}"]`)?.value),
      volume_scu: nullableNumber(row.querySelector(`[data-inventory-volume="${cssEscape(id)}"]`)?.value),
      notes: row.querySelector(`[data-inventory-notes="${cssEscape(id)}"]`)?.value || "",
    },
  });
  await loadInventory();
}

function cleanInventoryForm(data) {
  return {
    name: data.name,
    category: data.category || null,
    location: data.location,
    quantity: Math.max(0, Math.round(Number(data.quantity || 1))),
    quality: nullableNumber(data.quality),
    item_type: data.item_type || null,
    item_size: data.item_size || null,
    volume_scu: nullableNumber(data.volume_scu),
    notes: data.notes || null,
  };
}

function nullableNumber(value) {
  return value === undefined || value === null || String(value).trim() === "" ? null : Number(value);
}

function inventoryFilterParams() {
  const form = document.querySelector('form[data-action="inventorySearch"]');
  return form ? queryParams(Object.fromEntries(new FormData(form).entries()), ["query", "location", "category", "item_type", "sort_by"]) : "";
}

async function exportInventory() {
  if (!currentUser.authenticated) {
    outputs.inventory.innerHTML = stateMessage("Log in with Discord before exporting inventory.");
    return;
  }
  try {
    const facets = await api("/api/me/inventory/facets");
    const params = new URLSearchParams(inventoryFilterParams());
    const hasSearchFilters = params.has("query") || params.has("item_type");
    const options = await chooseInventoryExportOptions(facets, hasSearchFilters);
    if (!options) return;
    if (!options.useSearchFilters) {
      params.delete("query");
      params.delete("item_type");
    }
    params.delete("category");
    params.delete("location");
    options.categories.forEach((category) => params.append("category", category));
    if (options.location) params.set("location", options.location);
    if (options.filename) params.set("filename", options.filename);
    if (options.selling) {
      params.set("selling", "true");
      if (options.sellerDiscount !== "") params.set("seller_discount", options.sellerDiscount);
    }
    window.location.href = `/api/me/inventory/export?${params.toString()}`;
  } catch (error) {
    outputs.inventory.innerHTML = errorMessage(error.message);
  }
}

function chooseInventoryExportOptions(facets, hasSearchFilters) {
  return new Promise((resolve) => {
    const categories = facets.categories || [];
    const locations = facets.locations || [];
    const backdrop = document.createElement("div");
    backdrop.className = "inventory-export-backdrop";
    const categoryOptions = categories.length
      ? categories.map((category) => `<label><input type="checkbox" value="${escapeAttribute(category)}" checked> <span>${escapeHtml(category)}</span></label>`).join("")
      : `<p class="inventory-export-empty">No categorized inventory items are available.</p>`;
    backdrop.innerHTML = `<section class="inventory-export-dialog" role="dialog" aria-modal="true" aria-labelledby="inventoryExportTitle">
      <h2 id="inventoryExportTitle">Export Inventory</h2>
      <label class="inventory-export-selling"><input type="checkbox" data-inventory-export-selling> <span>Prepare this Excel file for selling items</span></label>
      <div data-inventory-export-discount-field hidden>
        <label class="inventory-export-station"><span>Seller discount (%)</span>
          <input type="number" min="0" max="100" step="any" placeholder="Optional, e.g. 50" data-inventory-export-discount>
        </label>
      </div>
      <p class="inventory-export-help">My price uses the UEX player-seller average when available, or the terminal buyback average. Selling exports include a buyer cart.</p>
      ${hasSearchFilters ? `<label class="inventory-export-selling"><input type="checkbox" data-inventory-export-search> <span>Include current search and item type filters</span></label>` : ""}
      <label class="inventory-export-station"><span>Station to export</span>
        <select data-inventory-export-location>
          <option value="">All stations</option>
          ${locations.map((location) => `<option value="${escapeAttribute(location)}">${escapeHtml(location)}</option>`).join("")}
        </select>
      </label>
      <label class="inventory-export-station"><span>Excel filename</span>
        <input type="text" value="station-inventory.xlsx" maxlength="80" autocomplete="off" data-inventory-export-filename>
      </label>
      <fieldset>
        <legend>Categories to include</legend>
        <div class="inventory-export-category-actions"><button type="button" data-inventory-export-all>Select all</button><button type="button" data-inventory-export-none>Clear all</button></div>
        <div class="inventory-export-categories">${categoryOptions}</div>
      </fieldset>
      <div class="inventory-export-actions"><button type="button" data-inventory-export-cancel>Cancel</button><button type="button" data-inventory-export-accept>Export Excel</button></div>
    </section>`;
    const finish = (value) => {
      document.removeEventListener("keydown", onKeyDown);
      backdrop.remove();
      resolve(value);
    };
    const onKeyDown = (event) => { if (event.key === "Escape") finish(null); };
    const selling = backdrop.querySelector("[data-inventory-export-selling]");
    const discountField = backdrop.querySelector("[data-inventory-export-discount-field]");
    const discount = backdrop.querySelector("[data-inventory-export-discount]");
    selling.addEventListener("change", () => { discountField.hidden = !selling.checked; });
    backdrop.addEventListener("click", (event) => { if (event.target === backdrop) finish(null); });
    backdrop.querySelector("[data-inventory-export-cancel]").addEventListener("click", () => finish(null));
    backdrop.querySelector("[data-inventory-export-all]").addEventListener("click", () => backdrop.querySelectorAll('.inventory-export-categories input').forEach((input) => { input.checked = true; }));
    backdrop.querySelector("[data-inventory-export-none]").addEventListener("click", () => backdrop.querySelectorAll('.inventory-export-categories input').forEach((input) => { input.checked = false; }));
    backdrop.querySelector("[data-inventory-export-accept]").addEventListener("click", () => {
      if (selling.checked && !discount.reportValidity()) return;
      const selected = [...backdrop.querySelectorAll('.inventory-export-categories input:checked')].map((input) => input.value);
      if (categories.length && !selected.length) {
        backdrop.querySelector("fieldset").classList.add("inventory-export-selection-error");
        return;
      }
      finish({
        selling: selling.checked,
        sellerDiscount: discount.value,
        useSearchFilters: backdrop.querySelector("[data-inventory-export-search]")?.checked || false,
        location: backdrop.querySelector("[data-inventory-export-location]").value,
        filename: backdrop.querySelector("[data-inventory-export-filename]").value.trim(),
        categories: selected,
      });
    });
    document.addEventListener("keydown", onKeyDown);
    document.body.append(backdrop);
    backdrop.querySelector("[data-inventory-export-selling]").focus();
  });
}

async function clearStationInventory() {
  if (!currentUser.authenticated) {
    outputs.inventory.innerHTML = stateMessage("Log in with Discord before clearing inventory.");
    return;
  }
  const location = document.querySelector("#inventoryLocationFilter")?.value.trim();
  if (!location) {
    outputs.inventory.innerHTML = stateMessage("Choose a station/location filter first, then press Clear Station.");
    return;
  }
  const accepted = await confirmDestructiveAction({
    title: "Clear station inventory?",
    message: `Clear all inventory items stored at "${location}"? This cannot be undone.`,
    confirmLabel: "Clear Station",
  });
  if (!accepted) return;
  await clearInventory({ location, label: `"${location}"` });
}

async function clearAllInventory() {
  if (!currentUser.authenticated) {
    outputs.inventory.innerHTML = stateMessage("Log in with Discord before clearing inventory.");
    return;
  }
  const accepted = await confirmDestructiveAction({
    title: "Clear all inventory?",
    message: "Clear every inventory item across all stations and locations? This cannot be undone.",
    confirmLabel: "Clear All",
  });
  if (!accepted) return;
  await clearInventory({ location: null, label: "your full inventory" });
}

function confirmDestructiveAction({ title, message, confirmLabel }) {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "inventory-confirm-backdrop";
    backdrop.innerHTML = `<section class="inventory-confirm-dialog" role="dialog" aria-modal="true" aria-labelledby="inventoryConfirmTitle" aria-describedby="inventoryConfirmMessage">
      <h2 id="inventoryConfirmTitle">${escapeHtml(title)}</h2>
      <p id="inventoryConfirmMessage">${escapeHtml(message)}</p>
      <div class="inventory-confirm-actions">
        <button type="button" data-inventory-confirm-cancel>Cancel</button>
        <button type="button" class="danger-button" data-inventory-confirm-accept>${escapeHtml(confirmLabel)}</button>
      </div>
    </section>`;
    const finish = (accepted) => {
      document.removeEventListener("keydown", onKeyDown);
      backdrop.remove();
      resolve(accepted);
    };
    const onKeyDown = (event) => {
      if (event.key === "Escape") finish(false);
    };
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) finish(false);
    });
    backdrop.querySelector("[data-inventory-confirm-cancel]").addEventListener("click", () => finish(false));
    backdrop.querySelector("[data-inventory-confirm-accept]").addEventListener("click", () => finish(true));
    document.addEventListener("keydown", onKeyDown);
    document.body.append(backdrop);
    backdrop.querySelector("[data-inventory-confirm-cancel]").focus();
  });
}

async function clearInventory({ location, label }) {
  outputs.inventory.innerHTML = stateMessage(`Clearing ${label}...`);
  try {
    const payload = await api("/api/me/inventory/clear", { method: "POST", body: { location } });
    await loadInventory();
    outputs.inventory.insertAdjacentHTML(
      "afterbegin",
      stateMessage(`Cleared ${payload.removed || 0} item${payload.removed === 1 ? "" : "s"} from ${label}.`)
    );
  } catch (error) {
    outputs.inventory.innerHTML = errorMessage(error.message);
  }
}

function renderInventoryImportItems(payload, options = {}) {
  const incomingItems = payload.items || [];
  const countedScannerItems = [];
  if (options.append) {
    incomingItems.forEach((item) => {
      const key = inventoryImportKey(item);
      const existing = inventoryImportItems.find((candidate) => inventoryImportKey(candidate) === key);
      const shouldCount = !options.scannerMode
        || inventoryScannerReadyToCount
        || inventoryScannerLastCountedKey !== key
        || (options.captureToken
          && inventoryScannerCaptureChanged(inventoryScannerLastCountedCaptureToken, options.captureToken));
      if (!existing) {
        inventoryImportItems.push(item);
        countedScannerItems.push(item);
      } else if (shouldCount) {
        existing.quantity = Number(existing.quantity || 1) + Number(item.quantity || 1);
        existing.category = item.category || existing.category;
        existing.item_type = item.item_type || existing.item_type;
        existing.item_size = item.item_size || existing.item_size;
        existing.source_name = item.source_name || existing.source_name;
        existing.source_url = item.source_url || existing.source_url;
        countedScannerItems.push(existing);
      }
      if (options.scannerMode && shouldCount) {
        inventoryScannerLastCountedKey = key;
        inventoryScannerLastCountedCaptureToken = options.captureToken || "";
        inventoryScannerReadyToCount = false;
        inventoryScannerEmptyReadStreak = 0;
      }
    });
  } else {
    inventoryImportItems = incomingItems;
  }
  const items = inventoryImportItems;
  if (options.scannerMode) {
    inventoryScannerStatus = payload.scan_status || inventoryScannerStatus || "Scanning hover tooltip.";
    if (options.recordHistory !== false) {
      addInventoryScannerHistory(payload, countedScannerItems, options.historyToken || options.captureToken || "");
    }
  }
  const ocrWarning = payload.ocr_available === false
    ? `<div class="state warning">${escapeHtml(payload.ocr_error || "OCR was not available.")}</div>`
    : "";
  const scanProgress = renderInventoryScanProgress();
  const diagnostics = renderInventoryScannerDiagnostics(payload.diagnostics);
  const textPreview = options.scannerMode ? "" : renderOcrTextPreview(payload.ocr_text);
  const totalQuantity = items.reduce((sum, item) => sum + Number(item.quantity || 1), 0);
  if (options.liveScan || (options.scannerMode && (inventoryScannerStream || inventoryScannerStopping))) {
    const liveMessage = inventoryScannerStopping
      ? stateMessage("Finishing queued captures. Review and save will open when processing completes.")
      : items.length
        ? stateMessage(`${totalQuantity} scanned across ${items.length} unique item${items.length === 1 ? "" : "s"}. Keep scanning, then Stop to review and save.`)
        : stateMessage("Scanning. Hover the next item and wait a few seconds.");
    outputs.inventoryImport.innerHTML = `${ocrWarning}${liveMessage}${scanProgress}${diagnostics}`;
    return;
  }
  if (!items.length) {
    const emptyMessage = options.reviewMode || inventoryScannerStatus === "Scanner stopped."
      ? stateMessage("Scanner stopped. Review questionable reads below or share the window to scan again.")
      : options.scannerMode && inventoryScannerHistory.length
        ? stateMessage("Still scanning. Hover the next item and wait a few seconds.")
        : stateMessage("No inventory items found. Try a clearer screenshot or paste copied rows.");
    outputs.inventoryImport.innerHTML = `${ocrWarning}${emptyMessage}${scanProgress}${diagnostics}${textPreview}`;
    return;
  }
  outputs.inventoryImport.innerHTML = `${ocrWarning}<div class="import-review">
    <div class="import-review-heading">
      <h3>Scanned Items (${items.length})</h3>
      <button type="button" data-inventory-save-all>Save All</button>
    </div>
    <div class="import-review-list" tabindex="0" aria-label="Scanned items to review">
    ${items.map((item) => `<div class="inventory-import-row">
      <label class="import-name-field"><span>Name</span><input data-import-name value="${escapeAttribute(item.name)}"></label>
      <label class="import-category-field"><span>Category</span>${inventoryCategorySelect("data-import-category", item.category || "")}</label>
      <label class="import-type-field"><span>Type</span>${inventoryTypeSelect("data-import-type", item.category || "", item.item_type || "")}</label>
      <label class="import-size-field"><span>Size</span><input data-import-size value="${escapeAttribute(item.item_size || "")}" placeholder="-"></label>
      <label class="import-quantity-field"><span>Quantity</span><input data-import-quantity type="number" min="0" step="1" value="${escapeAttribute(Math.max(0, Math.round(Number(item.quantity) || 1)))}"></label>
      <label class="import-quality-field"><span>Quality</span><input data-import-quality type="number" min="0" step="0.01" value="${escapeAttribute(item.quality ?? "")}" placeholder="-"></label>
      <label class="import-scu-field"><span>SCU</span><input data-import-volume type="number" min="0" step="0.000001" value="${escapeAttribute(item.volume_scu ?? "")}" placeholder="-"></label>
      <label class="import-location-field"><span>Station / location</span><input data-import-location value="${escapeAttribute(item.location)}"></label>
      <label class="import-notes-field"><span>Scanner notes</span><textarea data-import-notes>${escapeHtml(scannerCandidateNotes(item))}</textarea></label>
      <div class="import-row-actions">
        <small data-import-existing-status>Checking station...</small>
        <button type="button" data-inventory-import-save>Save</button>
        <button type="button" data-inventory-import-remove>Remove</button>
      </div>
    </div>`).join("")}
    </div>
  </div>${scanProgress}${diagnostics}${textPreview}`;
  bindInventoryCategoryMenus(outputs.inventoryImport);
  bindInventoryImportButtons(outputs.inventoryImport);
  annotateImportedInventoryRows(outputs.inventoryImport);
}

function addInventoryScannerHistory(payload, countedItems = payload.items || [], captureToken = "") {
  const timestamp = new Date().toLocaleTimeString();
  const items = countedItems;
  if ((payload.items || []).length && !items.length) return;
  if (items.length) {
    items.forEach((item) => {
      const itemKey = inventoryImportKey(item);
      const existingIndex = inventoryScannerHistory.findIndex((entry) =>
        entry.status === "accepted" && entry.itemKey === itemKey
      );
      const entry = {
        timestamp,
        status: "accepted",
        itemKey,
        text: item.name,
        detail: [
          Number(item.quantity || 1) > 1 ? `Quantity ${Number(item.quantity)}` : "",
          item.category,
          item.item_type,
          item.item_size,
        ].filter(Boolean).join(" / "),
      };
      if (existingIndex >= 0) {
        inventoryScannerHistory.splice(existingIndex, 1);
      }
      inventoryScannerHistory.unshift(entry);
    });
  } else {
    const candidates = payload.diagnostics?.candidates || [];
    const best = candidates.find((candidate) => candidate.matches?.length) || candidates[0];
    const suggested = best?.matches?.[0];
    const reviewText = best?.text || (payload.diagnostics ? "" : firstInventoryOcrLine(payload.ocr_text));
    if (!reviewText) return;
    const reviewEntry = {
      timestamp,
      status: "review",
      text: reviewText,
      captureToken,
      suggestedName: suggested?.name || "",
      category: suggested?.category || "",
      itemType: suggested?.item_type || "",
      itemSize: suggested?.size || "",
      detail: suggested
        ? `Suggested: ${suggested.name} (${Math.round(Number(suggested.score || 0) * 100)}%)`
        : "OCR text needs manual correction",
    };
    const existingIndex = inventoryScannerHistory.findIndex((entry) =>
      entry.status === "review" && (
        (captureToken && entry.captureToken === captureToken)
        || normalizeInventoryMergeKey(entry.text) === normalizeInventoryMergeKey(reviewText)
      )
    );
    if (existingIndex >= 0) {
      const existing = inventoryScannerHistory.splice(existingIndex, 1)[0];
      inventoryScannerHistory.unshift(betterInventoryScannerReview(existing, reviewEntry));
    } else {
      inventoryScannerHistory.unshift(reviewEntry);
    }
  }
}

function betterInventoryScannerReview(left, right) {
  const score = (entry) => Number(String(entry?.detail || "").match(/\((\d+)%\)/)?.[1] || 0);
  const best = score(right) > score(left) ? right : left;
  return { ...best, timestamp: right.timestamp, captureToken: right.captureToken };
}

function renderInventoryScanProgress() {
  const canReview = !inventoryScannerStream && !inventoryScannerStopping;
  const remaining = inventoryScannerQueue.length + inventoryScannerInFlight;
  const drainMode = inventoryScannerStopping || inventoryScannerDrainTotal > 0;
  const completed = drainMode ? inventoryScannerDrainCompleted : inventoryScannerSessionCompleted;
  const total = drainMode ? inventoryScannerDrainTotal : completed + remaining;
  const percent = total ? Math.min(100, Math.round((completed / total) * 100)) : 0;
  const elapsedSeconds = inventoryScannerProcessingStartedAt
    ? Math.max(0, Math.floor((performance.now() - inventoryScannerProcessingStartedAt) / 1000))
    : 0;
  const elapsed = `${String(Math.floor(elapsedSeconds / 60)).padStart(2, "0")}:${String(elapsedSeconds % 60).padStart(2, "0")}`;
  const activity = inventoryScannerProcessingStartedAt
    ? `<section class="scanner-work-progress" aria-live="polite">
        <div class="scanner-work-progress-heading">
          <strong data-scanner-progress-percent>${percent}% processed</strong>
          <span data-scanner-progress-time>Elapsed ${elapsed}</span>
        </div>
        <progress data-scanner-progress-bar max="100" value="${percent}">${percent}%</progress>
        <small data-scanner-progress-counts>${completed} of ${total} captures processed · ${remaining} remaining${inventoryScannerFailedCaptures.length ? ` · ${inventoryScannerFailedCaptures.length} missed` : ""}</small>
        ${canReview && inventoryScannerQueueFullCount ? `<small>The capture queue filled during this scan. Check for items you hovered while it was full.</small>` : ""}
        ${canReview && inventoryScannerFailedCaptures.length ? `<button type="button" data-scanner-retry-failed>Retry ${inventoryScannerFailedCaptures.length} missed capture${inventoryScannerFailedCaptures.length === 1 ? "" : "s"}</button>` : ""}
      </section>`
    : "";
  const timing = inventoryScannerLastTiming
    ? `<small class="scanner-timing">Last scan: ${Number(inventoryScannerLastTiming.request_ms || 0).toLocaleString()} ms total · ${Number(inventoryScannerLastTiming.ocr_ms || 0).toLocaleString()} ms OCR · ${Number(inventoryScannerLastTiming.match_ms || 0).toLocaleString()} ms matching</small>`
    : "";
  if (!inventoryScannerHistory.length) return `${activity}${timing}`;
  const acceptedCount = inventoryScannerHistory.filter((entry) => entry.status === "accepted").length;
  const reviewCount = inventoryScannerHistory.filter((entry) => entry.status === "review").length;
  const orderedHistory = [
    ...inventoryScannerHistory.filter((entry) => entry.status !== "accepted"),
    ...inventoryScannerHistory.filter((entry) => entry.status === "accepted"),
  ];
  return `${activity}<section class="scanner-progress">
    <div class="scanner-progress-heading">
      <h3>Scanner Results</h3>
      <span>${acceptedCount} found${reviewCount ? ` / ${reviewCount} needs review` : ""}</span>
      ${canReview && reviewCount ? `<button type="button" data-scanner-dismiss-all>Remove all waiting</button>` : ""}
      ${timing}
    </div>
    <ul tabindex="0" aria-label="Scanner results">
      ${orderedHistory.map((entry) => `<li class="${entry.status}">
        <span>${escapeHtml(entry.timestamp)}</span>
        <strong>${escapeHtml(entry.text)}</strong>
        <small>${escapeHtml(entry.detail || entry.status)}</small>
        ${canReview && entry.status === "review" ? `<span class="scanner-review-actions">
          <button type="button"
            data-scanner-review-text="${escapeAttribute(entry.text)}"
            data-scanner-review-name="${escapeAttribute(entry.suggestedName || "")}"
            data-scanner-review-category="${escapeAttribute(entry.category || "")}"
            data-scanner-review-type="${escapeAttribute(entry.itemType || "")}"
            data-scanner-review-size="${escapeAttribute(entry.itemSize || "")}">Review</button>
          <button type="button" data-scanner-dismiss-text="${escapeAttribute(entry.text)}">Remove</button>
        </span>` : ""}
      </li>`).join("") || `<li class="waiting"><strong>No scanner results yet</strong><small>Keep hovering items while frames are captured.</small></li>`}
    </ul>
  </section>`;
}

function refreshInventoryScannerProgress() {
  if (!inventoryScannerProcessingStartedAt) return;
  const remaining = inventoryScannerQueue.length + inventoryScannerInFlight;
  const drainMode = inventoryScannerStopping || inventoryScannerDrainTotal > 0;
  const completed = drainMode ? inventoryScannerDrainCompleted : inventoryScannerSessionCompleted;
  const total = drainMode ? inventoryScannerDrainTotal : completed + remaining;
  const percent = total ? Math.min(100, Math.round((completed / total) * 100)) : 0;
  const elapsedSeconds = Math.max(0, Math.floor((performance.now() - inventoryScannerProcessingStartedAt) / 1000));
  const elapsed = `${String(Math.floor(elapsedSeconds / 60)).padStart(2, "0")}:${String(elapsedSeconds % 60).padStart(2, "0")}`;
  const percentElement = document.querySelector("[data-scanner-progress-percent]");
  const timeElement = document.querySelector("[data-scanner-progress-time]");
  const bar = document.querySelector("[data-scanner-progress-bar]");
  const counts = document.querySelector("[data-scanner-progress-counts]");
  if (percentElement) percentElement.textContent = `${percent}% processed`;
  if (timeElement) timeElement.textContent = `Elapsed ${elapsed}`;
  if (bar) bar.value = percent;
  if (counts) counts.textContent = `${completed} of ${total} captures processed · ${remaining} remaining${inventoryScannerFailedCaptures.length ? ` · ${inventoryScannerFailedCaptures.length} missed` : ""}`;
}

function firstInventoryOcrLine(text) {
  return String(text || "").split(/\r?\n/).map((line) => line.trim()).find(Boolean) || "";
}

document.addEventListener("click", (event) => {
  const retryFailed = event.target.closest("[data-scanner-retry-failed]");
  if (retryFailed) {
    const failed = inventoryScannerFailedCaptures.splice(0);
    if (!inventoryScannerStream) {
      inventoryScannerStopping = true;
      inventoryScannerDrainTotal = inventoryScannerDrainCompleted + failed.length;
    }
    failed.forEach((capture) => {
      capture.generation = inventoryScannerGeneration;
      capture.captureIndex = inventoryScannerCaptureIndex++;
      capture.clientQueueDepth = inventoryScannerQueue.length + inventoryScannerInFlight;
      inventoryScannerQueue.push(capture);
    });
    inventoryScannerStatus = `Retrying ${failed.length} failed capture${failed.length === 1 ? "" : "s"}.`;
    renderInventoryImportItems(
      { items: inventoryImportItems, scan_status: inventoryScannerStatus },
      { scannerMode: true, recordHistory: false, reviewMode: inventoryScannerStopping },
    );
    drainInventoryScannerQueue();
    return;
  }
  const dismissAll = event.target.closest("[data-scanner-dismiss-all]");
  if (dismissAll) {
    inventoryScannerHistory = inventoryScannerHistory.filter((entry) => entry.status !== "review");
    renderInventoryImportItems(
      { items: inventoryImportItems },
      { scannerMode: true, recordHistory: false, liveScan: Boolean(inventoryScannerStream) },
    );
    return;
  }
  const dismiss = event.target.closest("[data-scanner-dismiss-text]");
  if (dismiss) {
    const text = dismiss.dataset.scannerDismissText || "";
    inventoryScannerHistory = inventoryScannerHistory.filter(
      (entry) => !(entry.status === "review" && entry.text === text),
    );
    renderInventoryImportItems(
      { items: inventoryImportItems },
      { scannerMode: true, recordHistory: false, liveScan: Boolean(inventoryScannerStream) },
    );
    return;
  }
  const button = event.target.closest("[data-scanner-review-text]");
  if (!button || inventoryScannerStream || inventoryScannerStopping) return;
  const ocrText = button.dataset.scannerReviewText || "Unidentified item";
  const item = {
    name: ocrText,
    category: document.querySelector("#inventoryImportCategory")?.value || button.dataset.scannerReviewCategory || null,
    item_type: document.querySelector("#inventoryImportType")?.value || button.dataset.scannerReviewType || null,
    item_size: button.dataset.scannerReviewSize || null,
    location: document.querySelector("#inventoryImportLocation")?.value.trim() || "Unknown location",
    quantity: 1,
    quality: null,
    volume_scu: null,
    notes: `Needs review from scanner OCR: '${ocrText}'`,
  };
  const key = inventoryImportKey(item);
  if (!inventoryImportItems.some((existing) => inventoryImportKey(existing) === key)) {
    inventoryImportItems.push(item);
  }
  inventoryScannerHistory = inventoryScannerHistory.filter((entry) =>
    !(entry.status === "review" && entry.text === ocrText)
  );
  renderInventoryImportItems(
    { items: inventoryImportItems, scan_status: "Reviewing scanner result." },
    { scannerMode: true, recordHistory: false },
  );
});

function renderInventoryScannerDiagnostics(diagnostics) {
  if (!diagnostics) return "";
  const candidates = diagnostics.candidates || [];
  const rejectedLines = diagnostics.rejected_lines || [];
  const candidateRows = candidates.length
    ? candidates.map((candidate) => {
        const matches = (candidate.matches || []).slice(0, 3);
        const matchMarkup = matches.length
          ? matches.map((match) => `<li class="${match.accepted ? "accepted" : "rejected"}">
              <strong>${escapeHtml(match.name)}</strong>
              <span>${Math.round(Number(match.score || 0) * 100)}%</span>
              <small>${escapeHtml([match.category, match.item_type, match.size].filter(Boolean).join(" / ") || "No category")}</small>
            </li>`).join("")
          : `<li class="rejected"><strong>No catalog hits</strong><span>0%</span><small>Not available in the item lookup</small></li>`;
        return `<article class="scanner-diagnostic-row ${candidate.status === "accepted" ? "accepted" : "rejected"}">
          <div>
            <strong>${escapeHtml(candidate.text)}</strong>
            <span>${escapeHtml(candidate.status || "checked")}</span>
            <small>${escapeHtml(candidate.reason || "")}</small>
          </div>
          <ul>${matchMarkup}</ul>
        </article>`;
      }).join("")
    : `<div class="state">No OCR candidates were selected.</div>`;
  const rejectedMarkup = rejectedLines.length
    ? `<details class="scanner-rejected-lines"><summary>Ignored OCR lines (${rejectedLines.length})</summary>
        <ul>${rejectedLines.map((line) => `<li><span>${escapeHtml(line.text)}</span><small>${escapeHtml(line.reason)}</small></li>`).join("")}</ul>
      </details>`
    : "";
  return `<details class="scanner-diagnostics">
    <summary>Scanner diagnostics (${candidates.length} OCR candidate${candidates.length === 1 ? "" : "s"})</summary>
    <div class="scanner-diagnostic-list">${candidateRows}</div>
    ${rejectedMarkup}
  </details>`;
}

function renderOcrTextPreview(text) {
  return text
    ? `<details class="ocr-preview"><summary>Raw OCR text</summary><pre>${escapeHtml(text)}</pre></details>`
    : "";
}

function inventoryImportKey(item) {
  return `${item.name}|${item.location}|${item.category || ""}|${item.item_size || ""}|${item.quality ?? ""}|${item.volume_scu ?? ""}`.toLowerCase();
}

function scannerCandidateNotes(item) {
  const notes = item.notes || "";
  if (notes.includes("Match:")) return notes;
  const match = item.confidence
    ? `Matched ${Math.round(Number(item.confidence) * 100)}%${item.matched_text ? ` from "${item.matched_text}"` : ""}`
    : "";
  return [notes, match].filter(Boolean).join("\n");
}

function setupInventoryScannerOverlay() {
  const overlay = document.querySelector("#inventoryScannerOverlay");
  if (!overlay) return;
  overlay.addEventListener("pointerdown", (event) => {
    const rect = overlay.getBoundingClientRect();
    inventoryScannerDrag = {
      startX: event.clientX - rect.left,
      startY: event.clientY - rect.top,
      currentX: event.clientX - rect.left,
      currentY: event.clientY - rect.top,
    };
    overlay.setPointerCapture(event.pointerId);
    drawInventoryScannerOverlay();
  });
  overlay.addEventListener("pointermove", (event) => {
    if (!inventoryScannerDrag) return;
    const rect = overlay.getBoundingClientRect();
    inventoryScannerDrag.currentX = event.clientX - rect.left;
    inventoryScannerDrag.currentY = event.clientY - rect.top;
    drawInventoryScannerOverlay();
  });
  overlay.addEventListener("pointerup", (event) => {
    if (!inventoryScannerDrag) return;
    const rect = overlay.getBoundingClientRect();
    const x = Math.min(inventoryScannerDrag.startX, inventoryScannerDrag.currentX);
    const y = Math.min(inventoryScannerDrag.startY, inventoryScannerDrag.currentY);
    const width = Math.abs(inventoryScannerDrag.currentX - inventoryScannerDrag.startX);
    const height = Math.abs(inventoryScannerDrag.currentY - inventoryScannerDrag.startY);
    inventoryScannerCrop = width > 20 && height > 20 ? { x: x / rect.width, y: y / rect.height, width: width / rect.width, height: height / rect.height } : null;
    saveInventoryScannerCrop();
    inventoryScannerDrag = null;
    overlay.releasePointerCapture(event.pointerId);
    drawInventoryScannerOverlay();
  });
}

async function startInventoryScanner() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    outputs.inventoryImport.innerHTML = errorMessage("Screen sharing is not available in this browser.");
    return;
  }
  const category = document.querySelector("#inventoryImportCategory")?.value.trim();
  if (!category) {
    outputs.inventoryImport.innerHTML = errorMessage("Select the same inventory category that is active in Star Citizen before sharing the window.");
    document.querySelector("#inventoryImportCategory")?.focus();
    return;
  }
  stopInventoryScanner(false);
  inventoryImportItems = [];
  inventoryScannerHistory = [];
  inventoryScannerStatus = "Scanner ready.";
  inventoryScannerInFlight = 0;
  inventoryScannerPendingHashes.clear();
  inventoryScannerCaptureBusy = false;
  inventoryScannerQueue = [];
  inventoryScannerStopping = false;
  inventoryScannerStableCandidate = null;
  inventoryScannerLastStableCapture = null;
  inventoryScannerHoverBackups.clear();
  inventoryScannerQueueFullCount = 0;
  inventoryScannerSessionCompleted = 0;
  inventoryScannerFailedCaptures = [];
  inventoryScannerDrainTotal = 0;
  inventoryScannerDrainCompleted = 0;
  inventoryScannerLastTiming = null;
  inventoryScannerLastHash = "";
  inventoryScannerLastContextHash = "";
  inventoryScannerLastCountedKey = "";
  inventoryScannerLastCountedCaptureToken = "";
  inventoryScannerTitleBox = "";
  inventoryScannerEmptyReadStreak = 0;
  inventoryScannerReadyToCount = true;
  inventoryScannerDiagnosticSessionId = globalThis.crypto?.randomUUID?.().replaceAll("-", "")
    || `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  inventoryScannerDiagnosticStartedAt = performance.now();
  inventoryScannerCaptureIndex = 0;
  inventoryScannerStream = await navigator.mediaDevices.getDisplayMedia({
    video: {
      frameRate: { ideal: 5, max: 8 },
      width: { ideal: 1920, max: 2560 },
      height: { ideal: 1080, max: 1440 },
    },
    audio: false,
  });
  inventoryScannerProcessingStartedAt = performance.now();
  if (inventoryScannerProgressTimer) clearInterval(inventoryScannerProgressTimer);
  inventoryScannerProgressTimer = setInterval(refreshInventoryScannerProgress, 1000);
  inventoryScannerStream.getTracks().forEach((track) => {
    track.addEventListener("ended", () => stopInventoryScanner(true), { once: true });
  });
  const video = document.querySelector("#inventoryScannerVideo");
  video.srcObject = inventoryScannerStream;
  await new Promise((resolve) => {
    video.onloadedmetadata = resolve;
  });
  await video.play();
  document.querySelector(".scanner-preview")?.classList.add("active");
  inventoryScannerCrop = loadInventoryScannerCrop() || defaultInventoryTooltipCrop();
  sizeInventoryScannerOverlay();
  drawInventoryScannerOverlay();
  const empty = document.querySelector(".scanner-empty");
  if (empty) empty.textContent = "Scanning titles only. Hover one item at a time.";
  beginInventoryAutoScan();
}

function stopInventoryScanner(clearOutput = true) {
  if (inventoryScannerTimer) {
    clearInterval(inventoryScannerTimer);
    inventoryScannerTimer = null;
  }
  inventoryScannerStream?.getTracks().forEach((track) => {
    if (track.readyState !== "ended") track.stop();
  });
  inventoryScannerStream = null;
  const video = document.querySelector("#inventoryScannerVideo");
  if (video) {
    video.pause();
    video.srcObject = null;
  }
  document.querySelector(".scanner-preview")?.classList.remove("active");
  const empty = document.querySelector(".scanner-empty");
  if (empty) empty.textContent = "Scanner stopped. Share the Star Citizen window to scan again.";
  if (!clearOutput) {
    inventoryScannerGeneration += 1;
    inventoryScannerStopping = false;
    inventoryScannerQueue = [];
    inventoryScannerStableCandidate = null;
    inventoryScannerLastStableCapture = null;
    inventoryScannerHoverBackups.clear();
    inventoryScannerPendingHashes.clear();
    if (inventoryScannerProgressTimer) clearInterval(inventoryScannerProgressTimer);
    inventoryScannerProgressTimer = null;
    inventoryScannerProcessingStartedAt = 0;
    return;
  }
  inventoryScannerStopping = true;
  const remaining = inventoryScannerQueue.length + inventoryScannerInFlight;
  // Freeze the full session total when capture stops. Do not make the visible
  // count jump backward by replacing it with only the unfinished queue.
  inventoryScannerDrainTotal = inventoryScannerSessionCompleted + remaining;
  inventoryScannerDrainCompleted = inventoryScannerSessionCompleted;
  inventoryScannerProcessingStartedAt = performance.now();
  if (!remaining) {
    finishInventoryScannerReview();
    return;
  }
  inventoryScannerStatus = `Scanner stopped. Processing ${remaining} remaining capture${remaining === 1 ? "" : "s"}...`;
  renderInventoryImportItems(
    { items: inventoryImportItems, scan_status: inventoryScannerStatus },
    { scannerMode: true, recordHistory: false, reviewMode: true },
  );
  drainInventoryScannerQueue();
}

function finishInventoryScannerReview() {
  inventoryScannerStopping = false;
  inventoryScannerDrainCompleted = inventoryScannerDrainTotal;
  inventoryScannerStatus = "Scanner stopped.";
  renderInventoryImportItems(
    { items: inventoryImportItems, scan_status: inventoryScannerStatus },
    { scannerMode: true, recordHistory: false, reviewMode: true },
  );
  refreshInventoryScannerProgress();
  if (inventoryScannerProgressTimer) clearInterval(inventoryScannerProgressTimer);
  inventoryScannerProgressTimer = null;
  inventoryScannerHoverBackups.clear();
}

async function scanInventoryHover() {
  if (inventoryScannerCaptureBusy) return;
  if (!inventoryScannerStream) {
    outputs.inventoryImport.innerHTML = stateMessage("Share the Star Citizen window first.");
    return;
  }
  if (!inventoryScannerCrop) {
    inventoryScannerCrop = defaultInventoryTooltipCrop();
    drawInventoryScannerOverlay();
  }
  const captureStartedAt = performance.now();
  const generation = inventoryScannerGeneration;
  inventoryScannerCaptureBusy = true;
  try {
    const capture = await captureInventoryScannerCrop();
    if (!inventoryScannerStream || generation !== inventoryScannerGeneration) return;
    const captureMs = Math.round(performance.now() - captureStartedAt);
    const contextToken = capture.tileToken || capture.contextHash;
    const captureToken = `${capture.hash}:${contextToken}`;
    const candidateIsSameHover = inventoryScannerStableCandidate
      && (inventoryScannerSameHover(inventoryScannerStableCandidate, capture)
        || inventoryScannerStrongTitleTransition(inventoryScannerStableCandidate, capture));
    if (!candidateIsSameHover) {
      // The first frame after moving to an item often contains a half-drawn
      // tooltip. Hold it locally and require the following frame to agree.
      inventoryScannerStableCandidate = capture;
      return;
    }
    inventoryScannerStableCandidate = capture;
    const repeatsLastStableCapture = inventoryScannerLastStableCapture
      && inventoryScannerSameHover(inventoryScannerLastStableCapture, capture);
    if (repeatsLastStableCapture) {
      const backupKey = inventoryScannerLastStableCapture.backupKey;
      if (backupKey) {
        // Retain only the newest stable repeat locally. It is never sent unless
        // the primary OCR response is blank, so successful hovers cost exactly
        // one server request.
        const existingBackup = inventoryScannerHoverBackups.get(backupKey);
        if (!existingBackup || capture.titleQuality > existingBackup.titleQuality) inventoryScannerHoverBackups.set(backupKey, {
          ...capture,
          captureToken: `retry:${captureToken}`,
          captureMs,
          clientElapsedMs: Math.round(performance.now() - inventoryScannerDiagnosticStartedAt),
          generation: inventoryScannerGeneration,
          isBlankRetry: true,
        });
      }
      return;
    }
    if (inventoryScannerPendingHashes.has(captureToken)
      || inventoryScannerQueue.some((queued) => queued.captureToken === captureToken)) return;
    if (inventoryScannerQueue.length >= inventoryScannerQueueLimit) {
      // Preserve the distinct items already waiting. Repeated frames near the
      // end of a scan must never evict earlier hovered items.
      inventoryScannerQueueFullCount += 1;
      inventoryScannerStatus = `Scanner queue full. Processing ${inventoryScannerQueue.length + inventoryScannerInFlight} captures; pause briefly before moving on.`;
      const empty = document.querySelector(".scanner-empty");
      if (empty) empty.textContent = inventoryScannerStatus;
      refreshInventoryScannerProgress();
      return;
    }
    const queuedCapture = {
      ...capture,
      captureToken,
      backupKey: captureToken,
      captureMs,
      captureIndex: inventoryScannerCaptureIndex++,
      clientElapsedMs: Math.round(performance.now() - inventoryScannerDiagnosticStartedAt),
      clientQueueDepth: inventoryScannerQueue.length + inventoryScannerInFlight,
      generation: inventoryScannerGeneration,
    };
    inventoryScannerLastStableCapture = queuedCapture;
    inventoryScannerQueue.push(queuedCapture);
    drainInventoryScannerQueue();
  } finally {
    inventoryScannerCaptureBusy = false;
  }
}

function drainInventoryScannerQueue() {
  while (inventoryScannerInFlight < inventoryScannerMaxInFlight && inventoryScannerQueue.length) {
    const capture = inventoryScannerQueue.shift();
    inventoryScannerInFlight += 1;
    inventoryScannerPendingHashes.add(capture.captureToken);
    processInventoryScannerCapture(capture)
      .catch((error) => {
        if (capture.generation === inventoryScannerGeneration) {
          outputs.inventoryImport.innerHTML = errorMessage(error.message);
        }
      })
      .finally(() => {
        inventoryScannerPendingHashes.delete(capture.captureToken);
        inventoryScannerInFlight = Math.max(0, inventoryScannerInFlight - 1);
        inventoryScannerSessionCompleted += 1;
        if (inventoryScannerStopping) inventoryScannerDrainCompleted += 1;
        refreshInventoryScannerProgress();
        drainInventoryScannerQueue();
        if (inventoryScannerStopping && inventoryScannerInFlight === 0 && inventoryScannerQueue.length === 0) {
          finishInventoryScannerReview();
        }
      });
  }
}

async function processInventoryScannerCapture(capture) {
  let payload = null;
  for (let attempt = 1; attempt <= inventoryScannerRequestAttempts; attempt += 1) {
    try {
      payload = await submitInventoryImages([capture.file], {
        scannerMode: true,
        append: true,
        liveScan: true,
        captureMs: capture.captureMs,
        captureToken: capture.captureToken,
        scannerGeneration: capture.generation,
        diagnosticSessionId: inventoryScannerDiagnosticSessionId,
        captureIndex: capture.captureIndex,
        clientElapsedMs: capture.clientElapsedMs,
        clientQueueDepth: capture.clientQueueDepth,
        deferRender: true,
        titleBox: capture.requestTitleBox,
        requestTimeoutMs: inventoryScannerRequestTimeoutMs,
        throwOnError: true,
      });
      break;
    } catch (error) {
      if (capture.generation !== inventoryScannerGeneration) return;
      if (attempt < inventoryScannerRequestAttempts) {
        inventoryScannerStatus = `Capture timed out after 20 seconds. Retrying once (${inventoryScannerQueue.length} still queued).`;
        renderInventoryImportItems(
          { items: inventoryImportItems, scan_status: inventoryScannerStatus },
          { scannerMode: true, recordHistory: false, reviewMode: inventoryScannerStopping },
        );
        continue;
      }
      inventoryScannerFailedCaptures.push(capture);
      inventoryScannerStatus = `Capture failed twice and was skipped. Continuing with ${inventoryScannerQueue.length} queued capture${inventoryScannerQueue.length === 1 ? "" : "s"}.`;
      renderInventoryImportItems(
        { items: inventoryImportItems, scan_status: inventoryScannerStatus },
        { scannerMode: true, recordHistory: false, reviewMode: inventoryScannerStopping },
      );
      return;
    }
  }
  if (capture.generation !== inventoryScannerGeneration) return;
  const backup = capture.backupKey
    ? inventoryScannerHoverBackups.get(capture.backupKey)
    : null;
  if (capture.backupKey) inventoryScannerHoverBackups.delete(capture.backupKey);
  const backupLooksImproved = backup
    && imageHashDistance(capture.titleHash, backup.titleHash) >= 12
    // A changed hash alone often reflects tooltip animation. Retry only when
    // the later title band also contains materially stronger, sharper text.
    && (["Armor", "Components"].includes(document.querySelector("#inventoryImportCategory")?.value)
      ? backup.titleQuality >= capture.titleQuality * 0.96
      : backup.titleQuality >= Math.max(capture.titleQuality + 6, capture.titleQuality * 1.08));
  const blankRetryQueued = !payload?.ocr_text?.trim()
    && backupLooksImproved
    && backup.generation === inventoryScannerGeneration;
  if (blankRetryQueued) {
    backup.captureIndex = inventoryScannerCaptureIndex++;
    backup.clientQueueDepth = inventoryScannerQueue.length + inventoryScannerInFlight;
    inventoryScannerQueue.unshift(backup);
    inventoryScannerStatus = "Blank read detected. Retrying the saved stable frame.";
  }
  if (!payload?.ocr_text?.trim() && !blankRetryQueued) {
    const missedCapture = backup && backup.generation === inventoryScannerGeneration ? backup : capture;
    if (!inventoryScannerFailedCaptures.some((item) => item.captureToken === missedCapture.captureToken)) {
      inventoryScannerFailedCaptures.push(missedCapture);
    }
  }
  if (payload?.items?.length) {
    inventoryScannerLastHash = capture.hash;
    inventoryScannerLastContextHash = capture.contextHash;
    inventoryScannerEmptyReadStreak = 0;
    const names = payload.items.map((item) => item.name).filter(Boolean);
    inventoryScannerStatus = names.length
      ? `Recognized: ${names.join(", ")}. Move to the next item.`
      : "Item recognized. Move to the next item.";
  } else {
    inventoryScannerEmptyReadStreak += 1;
    if (inventoryScannerEmptyReadStreak >= 3) {
      inventoryScannerReadyToCount = true;
    }
    if (payload?.calibration?.fast_title && inventoryScannerEmptyReadStreak >= 8) {
      inventoryScannerTitleBox = "";
    }
    inventoryScannerStatus = "No confident read yet. Processing the next captured tooltip.";
  }
  if (payload) {
    payload.scan_status = inventoryScannerStatus;
    renderInventoryImportItems(payload, {
      append: true,
      scannerMode: true,
      liveScan: true,
      captureToken: capture.tileToken || capture.contextHash,
      historyToken: capture.captureToken,
    });
  }
}

function beginInventoryAutoScan() {
  if (!inventoryScannerStream) return;
  if (!inventoryScannerCrop) {
    inventoryScannerCrop = defaultInventoryTooltipCrop();
    drawInventoryScannerOverlay();
  }
  inventoryScannerStatus = "Scanning item titles only. Hover one item at a time and wait for it to appear below.";
  const empty = document.querySelector(".scanner-empty");
  if (empty) empty.textContent = inventoryScannerStatus;
  outputs.inventoryImport.innerHTML = `${stateMessage(inventoryScannerStatus)}${renderInventoryScanProgress()}`;
  scanInventoryHover().catch((error) => {
    outputs.inventoryImport.innerHTML = errorMessage(error.message);
  });
  const spacing = Math.max(250, Number(document.querySelector("#inventoryScannerSpacing")?.value || 350));
  if (inventoryScannerTimer) clearInterval(inventoryScannerTimer);
  inventoryScannerTimer = setInterval(() => {
    scanInventoryHover().catch((error) => {
      outputs.inventoryImport.innerHTML = errorMessage(error.message);
    });
  }, spacing);
}

function defaultInventoryTooltipCrop() {
  return { x: 0, y: 0, width: 1, height: 1 };
}

function loadInventoryScannerCrop() {
  try {
    const crop = JSON.parse(localStorage.getItem(inventoryScannerCropKey) || "null");
    if (!crop || typeof crop !== "object") return null;
    const values = ["x", "y", "width", "height"].map((key) => Number(crop[key]));
    if (values.some((value) => !Number.isFinite(value))) return null;
    if (values[2] <= 0 || values[3] <= 0) return null;
    return { x: values[0], y: values[1], width: values[2], height: values[3] };
  } catch {
    return null;
  }
}

function saveInventoryScannerCrop() {
  if (!inventoryScannerCrop) {
    localStorage.removeItem(inventoryScannerCropKey);
    return;
  }
  localStorage.setItem(inventoryScannerCropKey, JSON.stringify(inventoryScannerCrop));
}

function sizeInventoryScannerOverlay() {
  const video = document.querySelector("#inventoryScannerVideo");
  const overlay = document.querySelector("#inventoryScannerOverlay");
  const rect = video.getBoundingClientRect();
  overlay.width = Math.max(1, Math.round(rect.width));
  overlay.height = Math.max(1, Math.round(rect.height));
}

function drawInventoryScannerOverlay() {
  const overlay = document.querySelector("#inventoryScannerOverlay");
  if (!overlay) return;
  sizeInventoryScannerOverlay();
  const context = overlay.getContext("2d");
  context.clearRect(0, 0, overlay.width, overlay.height);
  const box = inventoryScannerDrag
    ? {
        x: Math.min(inventoryScannerDrag.startX, inventoryScannerDrag.currentX),
        y: Math.min(inventoryScannerDrag.startY, inventoryScannerDrag.currentY),
        width: Math.abs(inventoryScannerDrag.currentX - inventoryScannerDrag.startX),
        height: Math.abs(inventoryScannerDrag.currentY - inventoryScannerDrag.startY),
      }
    : inventoryScannerCrop && {
        x: inventoryScannerCrop.x * overlay.width,
        y: inventoryScannerCrop.y * overlay.height,
        width: inventoryScannerCrop.width * overlay.width,
        height: inventoryScannerCrop.height * overlay.height,
      };
  if (!box) return;
  context.strokeStyle = "#43d2b5";
  context.lineWidth = 2;
  context.fillStyle = "rgba(67, 210, 181, 0.14)";
  context.fillRect(box.x, box.y, box.width, box.height);
  context.strokeRect(box.x, box.y, box.width, box.height);
  const textHeightRatio = inventoryScannerTextHeightRatio();
  const dividerY = box.y + (box.height * textHeightRatio);
  context.setLineDash([8, 6]);
  context.strokeStyle = "#ffd166";
  context.beginPath();
  context.moveTo(box.x, dividerY);
  context.lineTo(box.x + box.width, dividerY);
  context.stroke();
  context.setLineDash([]);
}

document.querySelector("#inventoryScannerTextHeight")?.addEventListener("input", drawInventoryScannerOverlay);

async function captureInventoryScannerCrop() {
  const video = document.querySelector("#inventoryScannerVideo");
  const sourceWidth = video.videoWidth;
  const sourceHeight = video.videoHeight;
  const crop = inventoryScannerCrop || { x: 0, y: 0, width: 1, height: 1 };
  let sx = Math.round(crop.x * sourceWidth);
  let sy = Math.round(crop.y * sourceHeight);
  let sw = Math.round(crop.width * sourceWidth);
  const fullCropHeight = Math.round(crop.height * sourceHeight);
  let sh = Math.max(1, fullCropHeight);
  let requestTitleBox;
  const calibratedValues = inventoryScannerTitleBox
    ? inventoryScannerTitleBox.split(",").map((value) => Number(value))
    : [];
  if (calibratedValues.length === 4
    && calibratedValues.every((value) => Number.isFinite(value) && value >= 0 && value <= 1)
    && calibratedValues[2] > 0
    && calibratedValues[3] > 0) {
    requestTitleBox = inventoryScannerTitleBox;
  }
  const maxWidth = 1920;
  const scale = Math.min(1, maxWidth / Math.max(1, sw));
  const targetWidth = Math.max(1, Math.round(sw * scale));
  const targetHeight = Math.max(1, Math.round(sh * scale));
  const canvas = document.createElement("canvas");
  canvas.width = targetWidth;
  canvas.height = targetHeight;
  const context = canvas.getContext("2d");
  context.drawImage(video, sx, sy, sw, sh, 0, 0, canvas.width, canvas.height);
  const hash = imageAverageHash(canvas);
  // The tooltip body animates and its stat values can change while the same
  // item remains hovered. Hash only the calibrated title band for admission
  // deduplication; tile context still keeps identical items separate.
  const titleCanvas = document.createElement("canvas");
  titleCanvas.width = 512;
  titleCanvas.height = 48;
  const defaultTitleBox = [0.30, 0.245, 0.38, 0.0275];
  const titleValues = requestTitleBox
    ? requestTitleBox.split(",").map((value) => Number(value))
    : defaultTitleBox;
  titleCanvas.getContext("2d").drawImage(
    canvas,
    Math.round(canvas.width * titleValues[0]),
    Math.round(canvas.height * titleValues[1]),
    Math.max(1, Math.round(canvas.width * titleValues[2])),
    Math.max(1, Math.round(canvas.height * titleValues[3])),
    0,
    0,
    titleCanvas.width,
    titleCanvas.height,
  );
  const titleHash = imageAverageHash(titleCanvas, 32);
  const titleQuality = inventoryScannerTitleQuality(titleCanvas);
  const contextCanvas = document.createElement("canvas");
  contextCanvas.width = 360;
  contextCanvas.height = 540;
  contextCanvas.getContext("2d").drawImage(
    video,
    Math.round(sourceWidth * 0.70),
    Math.round(sourceHeight * 0.08),
    Math.round(sourceWidth * 0.29),
    Math.round(sourceHeight * 0.84),
    0,
    0,
    contextCanvas.width,
    contextCanvas.height,
  );
  const contextHash = imageAverageHash(contextCanvas, 24);
  const tileToken = detectInventoryScannerTileToken(contextCanvas);
  // Inventory titles are small, thin, low-contrast text. PNG avoids the extra
  // ringing and blur that WebP introduces before server-side OCR.
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) throw new Error("Could not encode the inventory capture.");
  return {
    file: new File([blob], "inventory-tooltip.png", { type: "image/png" }),
    hash,
    titleHash,
    titleQuality,
    contextHash,
    tileToken,
    requestTitleBox,
  };
}

function detectInventoryScannerTileToken(canvas) {
  const context = canvas.getContext("2d");
  const { width, height } = canvas;
  const pixels = context.getImageData(0, 0, width, height).data;
  const columns = 4;
  const rows = 6;
  const startX = Math.round(width * 0.095);
  const startY = Math.round(height * 0.177);
  const columnStep = width * 0.198;
  const rowStep = height * 0.121;
  const cellWidth = Math.round(width * 0.19);
  const cellHeight = Math.round(height * 0.116);
  const border = 6;
  let best = { score: 0, row: -1, column: -1 };
  const isBrightBorder = (x, y) => {
    if (x < 0 || y < 0 || x >= width || y >= height) return false;
    const index = ((y * width) + x) * 4;
    const red = pixels[index];
    const green = pixels[index + 1];
    const blue = pixels[index + 2];
    const luminance = (red * 0.299) + (green * 0.587) + (blue * 0.114);
    return luminance > 120 && Math.max(red, green, blue) - Math.min(red, green, blue) < 180;
  };
  for (let row = 0; row < rows; row += 1) {
    for (let column = 0; column < columns; column += 1) {
      const left = Math.round(startX + (column * columnStep));
      const top = Math.round(startY + (row * rowStep));
      let score = 0;
      for (let y = top; y < top + cellHeight; y += 1) {
        for (let x = left; x < left + cellWidth; x += 1) {
          const edgeX = x - left < border || (left + cellWidth) - x <= border;
          const edgeY = y - top < border || (top + cellHeight) - y <= border;
          if ((edgeX || edgeY) && isBrightBorder(x, y)) score += 1;
        }
      }
      if (score > best.score) best = { score, row, column };
    }
  }
  return best.score >= 50 ? `tile:${best.row + 1}:${best.column + 1}` : "";
}

function inventoryScannerTextHeightRatio() {
  const value = Number(document.querySelector("#inventoryScannerTextHeight")?.value || 50);
  return Math.min(1, Math.max(0.3, value / 100));
}

function imageAverageHash(sourceCanvas, size = 16) {
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  context.drawImage(sourceCanvas, 0, 0, size, size);
  const data = context.getImageData(0, 0, size, size).data;
  const values = [];
  for (let index = 0; index < data.length; index += 4) {
    values.push((data[index] * 0.299) + (data[index + 1] * 0.587) + (data[index + 2] * 0.114));
  }
  const average = values.reduce((sum, value) => sum + value, 0) / values.length;
  return values.map((value) => (value >= average ? "1" : "0")).join("");
}

function inventoryScannerTitleQuality(sourceCanvas) {
  const context = sourceCanvas.getContext("2d");
  const { width, height } = sourceCanvas;
  const data = context.getImageData(0, 0, width, height).data;
  const luminance = new Float32Array(width * height);
  let minimum = 255;
  let maximum = 0;
  for (let pixel = 0, index = 0; index < data.length; index += 4, pixel += 1) {
    const value = (data[index] * 0.299) + (data[index + 1] * 0.587) + (data[index + 2] * 0.114);
    luminance[pixel] = value;
    minimum = Math.min(minimum, value);
    maximum = Math.max(maximum, value);
  }
  let edgeEnergy = 0;
  for (let y = 1; y < height; y += 1) {
    for (let x = 1; x < width; x += 1) {
      const index = (y * width) + x;
      edgeEnergy += Math.abs(luminance[index] - luminance[index - 1]);
      edgeEnergy += Math.abs(luminance[index] - luminance[index - width]);
    }
  }
  const samples = Math.max(1, ((width - 1) * (height - 1)) * 2);
  return ((maximum - minimum) * 0.35) + ((edgeEnergy / samples) * 0.65);
}

function imageHashDistance(left, right) {
  if (!left || !right || left.length !== right.length) return Number.POSITIVE_INFINITY;
  let distance = 0;
  for (let index = 0; index < left.length; index += 1) {
    if (left[index] !== right[index]) distance += 1;
  }
  return distance;
}

function inventoryScannerCaptureChanged(left, right) {
  if (!left || !right) return true;
  const leftIsTile = left.startsWith("tile:");
  const rightIsTile = right.startsWith("tile:");
  if (leftIsTile || rightIsTile) return left !== right;
  return imageHashDistance(left, right) > 4;
}

function inventoryScannerSameHover(left, right) {
  if (!left || !right) return false;
  const titleDistance = imageHashDistance(left.titleHash, right.titleHash);
  const contextDistance = imageHashDistance(left.contextHash, right.contextHash);
  if (left.tileToken && right.tileToken) {
    if (left.tileToken !== right.tileToken) {
      // Selection-border detection can jump to a neighboring cell while the
      // tooltip itself remains stationary. Collapse only exceptionally close
      // jumps so identical items on genuinely different tiles still count.
      return titleDistance < 25 && contextDistance <= 30;
    }
    // A stable title or stable surrounding inventory grid identifies another
    // frame of the same hovered tile. Requiring both to change preserves a new
    // item that occupies the same screen position after scrolling.
    return titleDistance < 40 || contextDistance <= 20;
  }
  // Tile detection can briefly fail during motion. In that case require both
  // visual signatures to agree before discarding a capture.
  return titleDistance < 40 && contextDistance <= 30;
}

function inventoryScannerStrongTitleTransition(left, right) {
  if (!left || !right) return false;
  if (document.querySelector("#inventoryImportCategory")?.value !== "Components") return false;
  if (!left.tileToken || left.tileToken !== right.tileToken) return false;
  // A short hover can disappear before two fully stable frames arrive. Treat a
  // large, simultaneous title-and-tooltip change on the same tile as the
  // confirmation frame, while ordinary animation remains deduplicated.
  return imageHashDistance(left.titleHash, right.titleHash) >= 48
    && imageHashDistance(left.contextHash, right.contextHash) > 40;
}

async function importInventoryText() {
  const text = document.querySelector("#inventoryOcrText").value.trim();
  if (!text) {
    outputs.inventoryImport.innerHTML = stateMessage("Paste inventory text first, or upload/capture a screenshot.");
    return;
  }
  outputs.inventoryImport.innerHTML = stateMessage("Reading inventory text...");
  try {
    renderInventoryImportItems(await api("/api/me/inventory/import/text", {
      method: "POST",
      body: {
        text,
        default_location: document.querySelector("#inventoryImportLocation").value,
        default_category: document.querySelector("#inventoryImportCategory").value,
        default_item_type: document.querySelector("#inventoryImportType")?.value || null,
        scanner_mode: true,
        min_score: Number(document.querySelector("#inventoryScannerMinScore")?.value || 0.72),
        exclude_words: document.querySelector("#inventoryScannerExcludeWords")?.value || null,
      },
    }), { scannerMode: true });
  } catch (error) {
    outputs.inventoryImport.innerHTML = errorMessage(error.message);
  }
}

async function importInventoryImages(event) {
  const files = Array.from(event.target.files || []);
  event.target.value = "";
  if (!files.length) return;
  await submitInventoryImages(files);
}

async function captureInventoryScreen() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    outputs.inventoryImport.innerHTML = errorMessage("Screen capture is not available in this browser.");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    const video = document.createElement("video");
    video.srcObject = stream;
    await new Promise((resolve) => {
      video.onloadedmetadata = resolve;
    });
    await video.play();
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    await submitInventoryImages([new File([blob], "inventory-screen.png", { type: "image/png" })]);
  } catch (error) {
    outputs.inventoryImport.innerHTML = errorMessage(error.message);
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}

async function submitInventoryImages(files, options = {}) {
  if (options.scannerMode) {
    outputs.inventoryImport.innerHTML = `${stateMessage("Running OCR and reading inventory...")}${renderInventoryScanProgress()}`;
  } else {
    outputs.inventoryImport.innerHTML = stateMessage("Running OCR and reading inventory...");
  }
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  const params = new URLSearchParams();
  const location = document.querySelector("#inventoryImportLocation").value.trim();
  const category = document.querySelector("#inventoryImportCategory").value.trim();
  const itemType = document.querySelector("#inventoryImportType")?.value.trim();
  if (location) params.set("default_location", location);
  if (category) params.set("default_category", category);
  if (itemType) params.set("default_item_type", itemType);
  if (options.scannerMode) {
    params.set("scanner_mode", "true");
    if (options.liveScan) {
      params.set("live_scan", "true");
      const requestTitleBox = options.titleBox !== undefined
        ? options.titleBox
        : inventoryScannerTitleBox;
      if (requestTitleBox) params.set("title_box", requestTitleBox);
      if (options.diagnosticSessionId) params.set("diagnostic_session_id", options.diagnosticSessionId);
      if (options.captureIndex !== undefined) params.set("capture_index", String(options.captureIndex));
      if (options.captureToken) params.set("capture_token", options.captureToken);
      if (options.clientElapsedMs !== undefined) params.set("client_elapsed_ms", String(options.clientElapsedMs));
      if (options.clientQueueDepth !== undefined) params.set("client_queue_depth", String(options.clientQueueDepth));
    }
    params.set("min_score", String(Number(document.querySelector("#inventoryScannerMinScore")?.value || 0.72)));
    const excludeWords = document.querySelector("#inventoryScannerExcludeWords")?.value.trim();
    if (excludeWords) params.set("exclude_words", excludeWords);
  }
  let requestTimeout = null;
  const requestController = options.requestTimeoutMs ? new AbortController() : null;
  if (requestController) {
    requestTimeout = setTimeout(() => requestController.abort(), options.requestTimeoutMs);
  }
  try {
    const requestStartedAt = performance.now();
    const response = await fetch(`/api/me/inventory/import/images?${params}`, {
      method: "POST",
      body: formData,
      signal: requestController?.signal,
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || `Request failed with ${response.status}`);
    if (options.scannerGeneration !== undefined
      && options.scannerGeneration !== inventoryScannerGeneration) return null;
    if (options.scannerMode) {
      inventoryScannerLastTiming = {
        capture_ms: Number(options.captureMs || 0),
        request_ms: Math.round(performance.now() - requestStartedAt),
        ...(payload.performance || {}),
      };
      if (payload.calibration?.title_box && options.titleBox === undefined) {
        inventoryScannerTitleBox = payload.calibration.title_box;
      }
    }
    if (payload.ocr_text && document.querySelector(".scanner-manual")?.open) {
      document.querySelector("#inventoryOcrText").value = payload.ocr_text;
    }
    if (!options.deferRender) {
      renderInventoryImportItems(payload, {
        append: Boolean(options.append),
        scannerMode: Boolean(options.scannerMode),
        liveScan: Boolean(options.liveScan),
        captureToken: options.captureToken || "",
      });
    }
    return payload;
  } catch (error) {
    if (options.scannerGeneration !== undefined
      && options.scannerGeneration !== inventoryScannerGeneration) return null;
    const displayError = error?.name === "AbortError"
      ? new Error(`Scanner request timed out after ${Math.round(Number(options.requestTimeoutMs || 0) / 1000)} seconds.`)
      : error;
    if (options.throwOnError) throw displayError;
    outputs.inventoryImport.innerHTML = errorMessage(displayError.message);
    return null;
  } finally {
    if (requestTimeout) clearTimeout(requestTimeout);
  }
}

function bindInventoryImportButtons(target) {
  target.querySelectorAll("[data-inventory-import-remove]").forEach((button) => {
    button.addEventListener("click", () => {
      const row = button.closest(".inventory-import-row");
      if (!row) return;
      const index = Array.from(target.querySelectorAll(".inventory-import-row")).indexOf(row);
      if (index >= 0) inventoryImportItems.splice(index, 1);
      renderInventoryImportItems({ items: inventoryImportItems });
    });
  });
  target.querySelectorAll("[data-inventory-import-save]").forEach((button) => {
    button.addEventListener("click", async () => {
      await saveImportedInventoryRow(button.closest(".inventory-import-row"));
      button.textContent = "Saved";
      button.disabled = true;
    });
  });
  target.querySelector("[data-inventory-save-all]")?.addEventListener("click", async () => {
    const saveAllButton = target.querySelector("[data-inventory-save-all]");
    const buttons = Array.from(target.querySelectorAll("[data-inventory-import-save]"));
    if (saveAllButton) {
      saveAllButton.disabled = true;
      saveAllButton.textContent = "Saving...";
    }
    for (const button of buttons) {
      if (button.disabled) continue;
      await saveImportedInventoryRow(button.closest(".inventory-import-row"), { refresh: false });
      button.textContent = "Saved";
      button.disabled = true;
    }
    stopInventoryScanner(false);
    inventoryImportItems = [];
    inventoryScannerHistory = [];
    outputs.inventoryImport.replaceChildren();
    await loadInventory();
    const inventoryTab = document.querySelector("#inventory");
    showToolPanel(inventoryTab, "inventory-tool-0");
    inventoryTab.querySelector('[data-tool-id="inventory-tool-0"]')?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  });
}

async function annotateImportedInventoryRows(target) {
  if (!currentUser.authenticated) return;
  const rows = Array.from(target.querySelectorAll(".inventory-import-row"));
  for (const row of rows) {
    const status = row.querySelector("[data-import-existing-status]");
    if (!status) continue;
    try {
      const item = inventoryItemFromImportRow(row);
      const existing = await findExistingInventoryItem(item);
      if (existing) {
        status.textContent = `Existing at station: ${existing.quantity ?? 0}. Scanned quantity will be added.`;
        status.className = "merge";
      } else {
        status.textContent = "New at this station";
        status.className = "new";
      }
    } catch {
      status.textContent = "Could not compare station";
      status.className = "warning";
    }
  }
}

async function saveImportedInventoryRow(row, options = {}) {
  if (!row) return;
  const item = inventoryItemFromImportRow(row);
  const existing = await findExistingInventoryItem(item);
  if (existing) {
    await api(`/api/me/inventory/${encodeURIComponent(existing.id)}`, {
      method: "PUT",
      body: {
        ...existing,
        name: existing.name,
        category: item.category || existing.category,
        item_type: item.item_type || existing.item_type,
        item_size: item.item_size || existing.item_size,
        location: existing.location,
        quantity: Number(existing.quantity || 0) + Number(item.quantity || 0),
        quality: item.quality ?? existing.quality,
        volume_scu: item.volume_scu ?? existing.volume_scu,
        notes: mergeInventoryNotes(existing.notes, item.notes),
      },
    });
  } else {
    await api("/api/me/inventory", { method: "POST", body: item });
  }
  if (options.refresh !== false) await loadInventory();
}

function inventoryItemFromImportRow(row) {
  return {
    name: row.querySelector("[data-import-name]")?.value || "",
    category: row.querySelector("[data-import-category]")?.value || null,
    item_type: row.querySelector("[data-import-type]")?.value || null,
    item_size: row.querySelector("[data-import-size]")?.value || null,
    location: row.querySelector("[data-import-location]")?.value || "",
    quantity: Math.max(0, Math.round(Number(row.querySelector("[data-import-quantity]")?.value || 1))),
    quality: nullableNumber(row.querySelector("[data-import-quality]")?.value),
    volume_scu: nullableNumber(row.querySelector("[data-import-volume]")?.value),
    notes: row.querySelector("[data-import-notes]")?.value || null,
  };
}

async function findExistingInventoryItem(item) {
  const params = new URLSearchParams();
  if (item.location) params.set("location", item.location);
  if (item.name) params.set("query", item.name);
  const items = await api(`/api/me/inventory?${params}`);
  const targetName = normalizeInventoryMergeKey(item.name);
  const targetLocation = normalizeInventoryMergeKey(item.location);
  return (items || []).find((existing) =>
    normalizeInventoryMergeKey(existing.name) === targetName
    && normalizeInventoryMergeKey(existing.location) === targetLocation
  );
}

function normalizeInventoryMergeKey(value) {
  return String(value || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function mergeInventoryNotes(existing, incoming) {
  const existingText = String(existing || "").trim();
  const incomingText = String(incoming || "").trim();
  if (!incomingText) return existingText || null;
  if (!existingText || existingText.includes(incomingText)) return existingText || incomingText;
  return `${existingText}\n${incomingText}`;
}

async function importBlueprintText() {
  const text = document.querySelector("#blueprintOcrText").value.trim();
  if (!text) {
    outputs.blueprintImport.innerHTML = stateMessage("Paste blueprint text first, or upload/capture a screenshot.");
    return;
  }
  outputs.blueprintImport.innerHTML = stateMessage("Matching blueprints...");
  try {
    renderBlueprintImportMatches(await api("/api/blueprints/import/text", { method: "POST", body: { text } }));
  } catch (error) {
    outputs.blueprintImport.innerHTML = errorMessage(error.message);
  }
}

async function importBlueprintImages(event) {
  const files = Array.from(event.target.files || []);
  event.target.value = "";
  if (!files.length) return;
  await submitBlueprintImages(files);
}

async function startBlueprintScanner() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    outputs.blueprintImport.innerHTML = errorMessage("Screen sharing is not available in this browser.");
    return;
  }
  stopBlueprintScanner();
  try {
    blueprintScannerStream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    const video = document.querySelector("#blueprintScannerVideo");
    video.srcObject = blueprintScannerStream;
    await new Promise((resolve) => { video.onloadedmetadata = resolve; });
    await video.play();
    blueprintScannerStream.getTracks().forEach((track) => {
      track.addEventListener("ended", stopBlueprintScanner, { once: true });
    });
    document.querySelector("#blueprintScannerPreview")?.classList.add("active");
    setBlueprintScannerControls(true);
    drawBlueprintScannerOverlay();
    setBlueprintScannerStatus("Window shared. Open your blueprint list, align it inside the highlighted area, then choose Scan Frame.");
  } catch (error) {
    setBlueprintScannerStatus(error.message || "Window sharing was cancelled.");
    stopBlueprintScanner();
  }
}

function stopBlueprintScanner() {
  blueprintScannerStream?.getTracks().forEach((track) => track.stop());
  blueprintScannerStream = null;
  const video = document.querySelector("#blueprintScannerVideo");
  if (video) video.srcObject = null;
  document.querySelector("#blueprintScannerPreview")?.classList.remove("active");
  setBlueprintScannerControls(false);
}

function setBlueprintScannerControls(active) {
  const scan = document.querySelector("[data-action-button='scanBlueprintFrame']");
  const stop = document.querySelector("[data-action-button='stopBlueprintScanner']");
  if (scan) scan.disabled = !active;
  if (stop) stop.disabled = !active;
}

function setBlueprintScannerStatus(message) {
  const status = document.querySelector("#blueprintScannerStatus");
  if (status) status.textContent = message;
}

function drawBlueprintScannerOverlay() {
  const video = document.querySelector("#blueprintScannerVideo");
  const canvas = document.querySelector("#blueprintScannerOverlay");
  if (!video || !canvas) return;
  const rect = video.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(rect.width));
  canvas.height = Math.max(1, Math.round(rect.height));
  const context = canvas.getContext("2d");
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.fillStyle = "rgba(2, 8, 16, 0.55)";
  context.fillRect(0, 0, canvas.width, canvas.height);
  const box = {
    x: blueprintScannerCrop.x * canvas.width,
    y: blueprintScannerCrop.y * canvas.height,
    width: blueprintScannerCrop.width * canvas.width,
    height: blueprintScannerCrop.height * canvas.height,
  };
  context.clearRect(box.x, box.y, box.width, box.height);
  context.strokeStyle = "#65e6ff";
  context.lineWidth = 3;
  context.strokeRect(box.x, box.y, box.width, box.height);
}

async function scanBlueprintFrame() {
  if (!blueprintScannerStream) {
    setBlueprintScannerStatus("Share the Star Citizen window first.");
    return;
  }
  const video = document.querySelector("#blueprintScannerVideo");
  if (!video?.videoWidth || !video.videoHeight) return;
  setBlueprintScannerStatus("Reading the highlighted blueprint area...");
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(video.videoWidth * blueprintScannerCrop.width);
  canvas.height = Math.round(video.videoHeight * blueprintScannerCrop.height);
  canvas.getContext("2d").drawImage(
    video,
    video.videoWidth * blueprintScannerCrop.x,
    video.videoHeight * blueprintScannerCrop.y,
    canvas.width,
    canvas.height,
    0,
    0,
    canvas.width,
    canvas.height,
  );
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  if (!blob) {
    setBlueprintScannerStatus("Could not capture this frame. Try sharing the window again.");
    return;
  }
  const payload = await submitBlueprintImages([new File([blob], "blueprint-scan.png", { type: "image/png" })]);
  const count = payload?.matches?.length || 0;
  setBlueprintScannerStatus(count
    ? `Found ${count} possible blueprint${count === 1 ? "" : "s"}. Review and save the matches below.`
    : "No confident blueprint match yet. Adjust the game list and scan another frame.");
}

async function captureBlueprintScreen() {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    outputs.blueprintImport.innerHTML = errorMessage("Screen capture is not available in this browser.");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    const video = document.createElement("video");
    video.srcObject = stream;
    await new Promise((resolve) => {
      video.onloadedmetadata = resolve;
    });
    await video.play();
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    await submitBlueprintImages([new File([blob], "blueprint-screen.png", { type: "image/png" })]);
  } catch (error) {
    outputs.blueprintImport.innerHTML = errorMessage(error.message);
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
  }
}

async function submitBlueprintImages(files) {
  outputs.blueprintImport.innerHTML = stateMessage("Running OCR and matching blueprints...");
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  try {
    const response = await fetch("/api/blueprints/import/images", { method: "POST", body: formData });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || `Request failed with ${response.status}`);
    if (payload.ocr_text) document.querySelector("#blueprintOcrText").value = payload.ocr_text;
    renderBlueprintImportMatches(payload);
    return payload;
  } catch (error) {
    outputs.blueprintImport.innerHTML = errorMessage(error.message);
    return null;
  }
}

function bindBlueprintImportButtons(target) {
  target.querySelectorAll("[data-blueprint-import-save]").forEach((button) => {
    button.addEventListener("click", async () => {
      await saveImportedBlueprint(JSON.parse(button.dataset.blueprintImportSave));
      button.textContent = "Saved";
      button.disabled = true;
    });
  });
  target.querySelector("[data-blueprint-save-all]")?.addEventListener("click", async () => {
    const buttons = Array.from(target.querySelectorAll("[data-blueprint-import-save]"));
    for (const button of buttons) {
      if (button.disabled) continue;
      await saveImportedBlueprint(JSON.parse(button.dataset.blueprintImportSave));
      button.textContent = "Saved";
      button.disabled = true;
    }
  });
}

async function saveImportedBlueprint(blueprint) {
  if (!currentUser.authenticated) throw new Error("Log in with Discord before saving blueprints.");
  await api("/api/me/blueprints", { method: "PUT", body: blueprint });
  await loadSavedBlueprints({ quiet: true });
}

function bindBlueprintButtons(target) {
  target.querySelectorAll("[data-blueprint-toggle]").forEach((button) => {
    button.addEventListener("click", async () => {
      const blueprint = JSON.parse(button.dataset.blueprint);
      if (savedBlueprintNames.has(blueprint.name)) {
        await removeBlueprint(blueprint.name);
      } else {
        await api("/api/me/blueprints", { method: "PUT", body: blueprint });
        await loadSavedBlueprints();
      }
      const searchForm = document.querySelector('form[data-action="blueprints"]');
      if (searchForm) {
        const data = Object.fromEntries(new FormData(searchForm).entries());
        const params = queryParams(data, ["query", "category", "material", "mission_type", "contractor", "location"]);
        renderCards(outputs.crafting, await api(`/api/blueprints?${params}`), renderBlueprint);
      }
    });
  });
}

function bindShipButtons(target) {
  bindConnectorPromptButtons(target);
  target.querySelectorAll("[data-ship-save]").forEach((button) => {
    button.addEventListener("click", async () => {
      const ship = JSON.parse(button.dataset.ship);
      await api("/api/me/ships", { method: "PUT", body: ship });
      await loadSavedShips();
      const searchForm = document.querySelector('form[data-action="ship"]');
      if (searchForm) {
        const data = Object.fromEntries(new FormData(searchForm).entries());
        const params = shipSearchParams(data);
        renderCards(outputs.lookup, await api(`/api/ships?${params}`), renderShip);
      }
    });
  });
  bindShipRemoveButtons(target);
}

function bindConnectorPromptButtons(target) {
  target.querySelectorAll("[data-import-rsi-files]").forEach((button) => {
    button.addEventListener("click", () => document.querySelector("#rsiPledgeImport").click());
  });
  target.querySelectorAll("[data-open-extension-downloads]").forEach((button) => {
    button.addEventListener("click", () => {
      const chooser = button.closest(".connector-prompt")?.querySelector("[data-extension-downloads]");
      if (!chooser) return;
      chooser.hidden = !chooser.hidden;
      button.setAttribute("aria-expanded", String(!chooser.hidden));
    });
  });
}

function bindSectionToggles(target) {
  target.querySelectorAll("[data-section-target]").forEach((button) => {
    button.addEventListener("click", () => {
      const card = button.closest("[data-ship-card]");
      if (!card) return;
      const section = card.querySelector(`[data-section="${button.dataset.sectionTarget}"]`);
      if (!section) return;
      const wasActive = section.classList.contains("active");
      card.querySelectorAll(".detail-section").forEach((item) => item.classList.remove("active"));
      if (!wasActive) section.classList.add("active");
    });
  });
}

function bindShipManageButtons(target, ships) {
  const shipByName = new Map(ships.map((ship) => [ship.name, ship]));
  target.querySelectorAll("[data-hangar-expand]").forEach((button) => {
    button.addEventListener("click", () => toggleHangarCard(target, button.dataset.hangarExpand));
  });
  target.querySelectorAll("[data-hangar-collapse]").forEach((button) => {
    button.addEventListener("click", () => collapseHangarCard(target, button.dataset.hangarCollapse));
  });
  target.querySelectorAll("[data-ship-manage]").forEach((button) => {
    button.addEventListener("click", () => {
      const menu = target.querySelector(`[data-ship-menu="${cssEscape(button.dataset.shipManage)}"]`);
      if (menu) menu.classList.toggle("active");
    });
  });
  target.querySelectorAll("[data-ship-update]").forEach((button) => {
    button.addEventListener("click", async () => {
      const name = button.dataset.shipUpdate;
      const existing = shipByName.get(name) || { name };
      await api("/api/me/ships", {
        method: "PUT",
        body: {
          name,
          ownership_type: target.querySelector(`[data-ship-update-type="${cssEscape(name)}"]`)?.value || existing.ownership_type,
          manufacturer: existing.manufacturer,
          role: existing.role,
          source_name: existing.source_name,
          source_url: existing.source_url,
          image_url: existing.image_url,
          quantity: Math.max(1, Number(target.querySelector(`[data-ship-quantity="${cssEscape(name)}"]`)?.value) || 1),
          notes: target.querySelector(`[data-ship-notes="${cssEscape(name)}"]`)?.value || "",
        },
      });
      await loadSavedShips();
    });
  });
  bindShipRemoveButtons(target);
}

function toggleHangarCard(target, name) {
  const card = target.querySelector(`[data-hangar-card="${cssEscape(name)}"]`);
  if (!card) return;
  const willExpand = !card.classList.contains("expanded");
  closeHangarModal();
  setHangarCardExpanded(card, willExpand);
  if (willExpand) {
    const backdrop = document.createElement("button");
    backdrop.type = "button";
    backdrop.className = "hangar-modal-backdrop";
    backdrop.setAttribute("aria-label", "Close ship details");
    backdrop.addEventListener("click", closeHangarModal);
    document.body.append(backdrop);
    document.body.classList.add("hangar-modal-open");
  }
}

function collapseHangarCard(target, name) {
  const card = target.querySelector(`[data-hangar-card="${cssEscape(name)}"]`);
  if (card) setHangarCardExpanded(card, false);
  closeHangarModal();
}

function closeHangarModal() {
  document.querySelectorAll(".hangar-card.expanded").forEach((card) => setHangarCardExpanded(card, false));
  document.querySelectorAll(".hangar-modal-backdrop").forEach((backdrop) => backdrop.remove());
  document.body.classList.remove("hangar-modal-open");
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.querySelector(".hangar-card.expanded")) closeHangarModal();
});

function setHangarCardExpanded(card, expanded) {
  card.classList.toggle("expanded", expanded);
  if (expanded) {
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-modal", "true");
  } else {
    card.removeAttribute("role");
    card.removeAttribute("aria-modal");
  }
  card.querySelector("[data-hangar-expand]")?.setAttribute("aria-expanded", String(expanded));
  if (!expanded) card.querySelector(".ship-manage-menu")?.classList.remove("active");
}

function bindShipRemoveButtons(target) {
  target.querySelectorAll("[data-ship-remove]").forEach((button) => {
    button.addEventListener("click", async () => {
      await removeShip(button.dataset.shipRemove);
    });
  });
}

async function removeShip(name) {
  await api(`/api/me/ships/${encodeURIComponent(name)}`, { method: "DELETE" });
  await loadSavedShips();
  const searchForm = document.querySelector('form[data-action="ship"]');
  if (searchForm) {
    const data = Object.fromEntries(new FormData(searchForm).entries());
    const params = shipSearchParams(data);
    renderCards(outputs.lookup, await api(`/api/ships?${params}`), renderShip);
  }
}

function shipSearchParams(data) {
  return queryParams(data, [
    "query",
    "manufacturer",
    "vehicle_type",
    "size",
    "status",
    "sort_by",
  ]);
}

function shipOwnershipLabel(type) {
  return {
    pledged: "Pledged",
    loaner: "Loaner",
    in_game: "In-game",
  }[type] || type;
}

function pledgeAvailability(pledge) {
  if (!pledge) return "Unknown";
  if (pledge.is_on_sale === true) return "Available on pledge store";
  if (pledge.is_on_sale === false) return "Not currently available on pledge store";
  return "Unknown";
}

async function removeBlueprint(name) {
  await api(`/api/me/blueprints/${encodeURIComponent(name)}`, { method: "DELETE" });
  await loadSavedBlueprints();
}

let intelLoaded = false;

async function loadIntel(force = false, quiet = false) {
  if (!outputs.intel || (intelLoaded && !force)) return;
  if (!quiet) outputs.intel.innerHTML = stateMessage("Contacting direct Star Citizen sources...");
  try {
    const payload = await api("/api/updates");
    const previewsAndLeaks = [...(payload.sneak_peeks || []), ...(payload.leaks || [])]
      .sort((left, right) => intelPublishedTime(right.published) - intelPublishedTime(left.published));
    const groups = [
      ["Patch Notes", "Official LIVE release notes", payload.patch_notes || [], "patch"],
      ["CIG Developer Updates", "Official Spectrum announcements and developer tracker posts", payload.cig_updates || [], "developer"],
      ["PU Server Updates", "Maintenance, deployments, and service incidents", payload.pu_updates || [], "status"],
      ["Sneak Peeks & Leaks", "Official previews and clearly marked unverified community reports", previewsAndLeaks, "preview-leaks"],
    ];
    outputs.intel.innerHTML = groups.map(([title, description, items, kind]) => intelGroup(title, description, items, kind)).join("");
    intelLoaded = true;
    const updatedAt = document.querySelector("#intelUpdatedAt");
    const sourceUpdatedAt = payload.updated_at ? new Date(payload.updated_at) : new Date();
    if (updatedAt) updatedAt.textContent = `Sources checked automatically at ${sourceUpdatedAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.`;
  } catch (error) {
    if (!quiet) outputs.intel.innerHTML = errorMessage(`Could not load direct-source updates: ${error.message}`);
  }
}

function intelPublishedTime(value) {
  const text = String(value || "").trim().toLowerCase();
  const absolute = Date.parse(text);
  if (Number.isFinite(absolute)) return absolute;
  if (text === "today") return Date.now();
  if (text === "yesterday") return Date.now() - 24 * 60 * 60 * 1000;
  const relative = text.match(/^(\d+|a|an|one)\s+(minute|hour|day|week|month|year)s?\s+ago$/);
  if (!relative) return 0;
  const amount = ["a", "an", "one"].includes(relative[1]) ? 1 : Number(relative[1]);
  const unitMilliseconds = {
    minute: 60 * 1000,
    hour: 60 * 60 * 1000,
    day: 24 * 60 * 60 * 1000,
    week: 7 * 24 * 60 * 60 * 1000,
    month: 30 * 24 * 60 * 60 * 1000,
    year: 365 * 24 * 60 * 60 * 1000,
  };
  return Date.now() - amount * unitMilliseconds[relative[2]];
}

let warbondsLoaded = false;

async function loadWarbonds(force = false, options = {}) {
  if (!outputs.warbonds || (warbondsLoaded && !force)) return;
  if (!options.background) outputs.warbonds.innerHTML = stateMessage("Checking active warbond offers...");
  try {
    const path = force ? `/api/ships/warbonds?refresh=true&t=${Date.now()}` : "/api/ships/warbonds";
    const payload = await api(path);
    const offers = payload.offers || [];
    const cards = offers.length
      ? offers.map(renderWarbond).join("")
      : stateMessage("No active USD warbond CCUs were reported.");
    const checkedAt = payload.checked_at ? new Date(payload.checked_at).toLocaleString() : "Unavailable";
    const freshness = payload.stale
      ? `Last verified with RSI ${checkedAt} — live refresh unavailable`
      : `Verified with RSI ${checkedAt}`;
    outputs.warbonds.innerHTML = `${cards}<p class="warbond-freshness">${escapeHtml(freshness)}</p>`;
    warbondsLoaded = true;
  } catch (error) {
    outputs.warbonds.innerHTML = errorMessage(`Could not load active warbonds: ${error.message}`);
  }
}

function renderWarbond(offer) {
  const source = (label, item) => `<div><dt>${label}</dt><dd>${item ? `${escapeHtml(item.name)} <strong>${pledgeMoney(item.price, offer.currency)}</strong>` : "None found"}</dd></div>`;
  return `<article class="warbond-card">
    ${offer.image_url ? `<img src="${escapeAttribute(offer.image_url)}" alt="${escapeAttribute(offer.name)}">` : ""}
    <div class="warbond-card-body">
      <h3>${escapeHtml(offer.title)}</h3>
      <a href="${escapeAttribute(offer.store_url)}" target="_blank" rel="noreferrer">View in RSI Ship Upgrades</a>
      <dl class="warbond-prices">
        <div><dt>WB Price</dt><dd>${pledgeMoney(offer.warbond_price, offer.currency)}</dd></div>
        <div><dt>Standard Price</dt><dd>${pledgeMoney(offer.standard_price, offer.currency)}</dd></div>
        <div><dt>Saving</dt><dd>${pledgeMoney(offer.saving, offer.currency)}</dd></div>
      </dl>
      <dl class="warbond-sources">
        ${source("Cheapest Src", offer.cheapest_source)}
        ${source("FlightReady Src", offer.flight_ready_source)}
        ${source("Unlimited Src", offer.unlimited_source)}
      </dl>
    </div>
  </article>`;
}

function intelGroup(title, description, items, kind) {
  const cards = items.length
    ? items.map((item) => intelCard(item, kind)).join("")
    : stateMessage("No current items were returned by this source.");
  return `<section class="intel-group intel-${escapeAttribute(kind)}">
    <div class="intel-group-heading"><div><h2>${escapeHtml(title)}</h2><p>${escapeHtml(description)}</p></div><span>${items.length}</span></div>
    <div class="intel-grid" role="region" aria-label="${escapeAttribute(title)} — scroll through the past three months" tabindex="0">${cards}</div>
  </section>`;
}

function intelCard(item, kind) {
  const confidence = item.confirmed ? "Confirmed" : "Unverified";
  return `<article class="intel-card ${item.confirmed ? "confirmed" : "unverified"}">
    <div class="intel-card-meta"><span>${escapeHtml(item.status || confidence)}</span><time>${escapeHtml(item.published || "Latest")}</time></div>
    <h3>${escapeHtml(item.title || "Star Citizen update")}</h3>
    ${item.summary ? `<p>${escapeHtml(item.summary)}</p>` : ""}
    <div class="intel-card-source"><small>${escapeHtml(item.source || "Direct source")}</small>${item.url ? `<a href="${escapeAttribute(item.url)}" target="_blank" rel="noreferrer">Open source</a>` : ""}</div>
  </article>`;
}

async function loadTimers() {
  try {
    const exec = await api("/api/exec/status");
    outputs.exec.innerHTML = card(exec.active.status, [
      ["Detail", exec.active.status_detail],
      ["Lights", exec.active.lights],
      ["Remaining", seconds(exec.active.phase_remaining_seconds)],
      ["Next change", dateTime(exec.active.next_change_unix)],
      ["Override", exec.override ? `Set by ${exec.override.corrected_by || "unknown"}` : "None"],
    ]);
  } catch (error) {
    outputs.exec.innerHTML = errorMessage(error.message);
  }

  try {
    const cz = await api("/api/cz/timers");
    outputs.cz.innerHTML = Object.entries(cz.definitions).map(([id, definition]) => {
      const timer = cz.timers[id];
      const label = definition[0];
      return `<div class="timer-row">
        <strong>${escapeHtml(label)}</strong>
        <span>${timer ? dateTime(timer.ends_at) : "Idle"}</span>
        <button data-start-cz="${id}">Start</button>
        <button data-reset-cz="${id}">Reset</button>
      </div>`;
    }).join("") + `<button data-reset-cz="all">Reset All</button>`;
    outputs.cz.querySelectorAll("[data-start-cz]").forEach((button) => {
      button.addEventListener("click", async () => {
        await api("/api/cz/timers", { method: "POST", admin: true, body: { timer: button.dataset.startCz } });
        await loadTimers();
      });
    });
    outputs.cz.querySelectorAll("[data-reset-cz]").forEach((button) => {
      button.addEventListener("click", async () => {
        await api(`/api/cz/timers/${button.dataset.resetCz}`, { method: "DELETE", admin: true });
        await loadTimers();
      });
    });
  } catch (error) {
    outputs.cz.innerHTML = errorMessage(error.message);
  }
}

async function loadAudit() {
  try {
    const params = new URLSearchParams({
      limit: document.querySelector("#auditLimit")?.value || "25",
      sort: document.querySelector("#auditSort")?.value || "newest",
    });
    const actionType = document.querySelector("#auditActionType")?.value;
    if (actionType) params.set("action_type", actionType);
    const [analytics, events] = await Promise.all([
      api("/api/audit/visitors"),
      api(`/api/audit/recent?${params}`),
    ]);
    renderVisitorAnalytics(analytics);
    await Promise.all([loadBotServiceAnalytics(), loadCentralReviews()]);
    await loadGameDataStatus();
    await loadRsiImportHealth();
    renderCards(outputs.audit, events, (event) => card(event.title, [
      ["Action type", auditActionLabel(event.action_type)],
      ["When", dateTime(event.created_at)],
      ["Fields", Object.entries(event.fields || {}).map(([key, value]) => `${key}: ${value}`).join("<br>")],
    ]));
  } catch (error) {
    outputs.audit.innerHTML = errorMessage(error.message);
    if (outputs.visitorAnalytics) outputs.visitorAnalytics.innerHTML = errorMessage(error.message);
  }
}

async function loadBotServiceAnalytics() {
  if (!outputs.botServiceAnalytics) return;
  const [data, weekly, monthly] = await Promise.all([
    api("/api/bot-management/analytics"),
    api("/api/bot-management/usage?days=7"),
    api("/api/bot-management/usage?days=30"),
  ]);
  outputs.botServiceAnalytics.innerHTML = `<p class="state"><strong>${number(data.active_servers)}</strong> active servers · <strong>${number(data.configured_servers)}</strong> configured · <strong>${number(data.visible_members)}</strong> combined visible members</p>
    <div class="usage-report-grid">${renderDiscordUsageReport(weekly, "Last 7 days")}${renderDiscordUsageReport(monthly, "Last 30 days")}</div>
    <p class="form-note">Counts include accepted feature commands only. SC Companion does not store command options, message content, or user IDs for this report. Reporting begins with this deployment.</p>`;
}

const discordUsageLabels = {
  ship_search: "Ships",
  mining_tools: "Mining & Industry",
  blueprints: "Blueprints",
  missions_wikelo: "Missions & Wikelo",
  item_locator: "Items & Loot",
  inventory_search: "Inventory",
  trade_tools: "Commodities & Trade",
  timers: "Timers",
};

function renderDiscordUsageReport(report, title) {
  const categories = report.categories.length
    ? report.categories.map((item) => `<div class="visitor-day"><span>${escapeHtml(discordUsageLabels[item.category] || item.category)}</span><strong>${number(item.count)}</strong></div>`).join("")
    : '<p class="state">No tracked feature commands yet.</p>';
  const guilds = report.guilds.length
    ? report.guilds.slice(0, 10).map((item) => `<div class="visitor-day"><span>${escapeHtml(item.guild_name)}</span><strong>${number(item.count)}</strong></div>`).join("")
    : '<p class="state">No active servers in this period.</p>';
  return `<section class="discord-usage-report"><h3>${escapeHtml(title)}</h3>
    <p class="usage-report-total"><strong>${number(report.total_commands)}</strong> feature commands across <strong>${number(report.active_servers)}</strong> servers</p>
    <h4>Categories</h4>${categories}<h4>Servers</h4>${guilds}</section>`;
}

async function loadCentralReviews() {
  if (!outputs.centralReviews) return;
  const reviews = await api("/api/reviews/pending");
  if (!reviews.length) {
    outputs.centralReviews.innerHTML = stateMessage("No pending reviews.");
    return;
  }
  outputs.centralReviews.innerHTML = reviews.map((review) => `<article class="result-card">
    <h3>#${number(review.id)} · ${escapeHtml(review.review_type)}</h3>
    <p>${escapeHtml(Object.entries(review.payload || {}).map(([key, value]) => `${key}: ${value}`).join(" · "))}</p>
    <small>${review.origin_guild_id ? `Origin server: ${escapeHtml(String(review.origin_guild_id))}` : "Website submission"} · ${dateTime(review.created_at)}</small>
    <div class="inline-actions"><button data-review-id="${review.id}" data-review-queue="${escapeAttribute(review.queue)}" data-review-decision="approved">Approve</button><button data-review-id="${review.id}" data-review-queue="${escapeAttribute(review.queue)}" data-review-decision="rejected">Reject</button></div>
  </article>`).join("");
  outputs.centralReviews.querySelectorAll("[data-review-id]").forEach((button) => button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await api(`/api/reviews/${button.dataset.reviewId}`, { method: "POST", body: { decision: button.dataset.reviewDecision, queue: button.dataset.reviewQueue } });
      await loadCentralReviews();
    } catch (error) {
      outputs.centralReviews.prepend(Object.assign(document.createElement("p"), { className: "state error", textContent: error.message }));
    }
  }));
}

async function loadGameDataStatus() {
  if (!currentUser.can_manage_admin || !outputs.gameDataStatus) return;
  try {
    const status = await api("/api/game-data/status");
    renderGameDataStatus(status);
  } catch (error) {
    outputs.gameDataStatus.innerHTML = errorMessage(error.message);
  }
}

function renderGameDataStatus(status) {
  if (!outputs.gameDataStatus) return;
  const details = [
    status.version && `Version: ${status.version}`,
    status.blueprints !== undefined && `Blueprints: ${number(status.blueprints)}`,
    status.missions !== undefined && `Missions: ${number(status.missions)}`,
    status.catalogs?.quality?.unavailable_numeric_blueprints
      && `Numerical quality ranges unavailable for ${number(status.catalogs.quality.unavailable_numeric_blueprints)} blueprints`,
    ...Object.entries(status.catalogs || {}).map(([name, catalog]) =>
      `${name}: ${number(catalog.count)} (${catalog.version || "Unknown"})`),
  ].filter(Boolean).join(" · ");
  outputs.gameDataStatus.innerHTML = `<p class="state">${escapeHtml(status.message || "Ready.")}</p>${details ? `<small>${escapeHtml(details)}</small>` : ""}`;
}

function renderVisitorAnalytics(data) {
  if (!outputs.visitorAnalytics) return;
  const periods = [
    ["Today", data.today],
    ["Last 7 days", data.last_7_days],
    ["Last 30 days", data.last_30_days],
  ];
  const active = data.active_now || {};
  outputs.visitorAnalytics.innerHTML = `<div class="active-visitor-stat">
    <div>
      <span class="active-visitor-indicator" aria-hidden="true"></span>
      <h3>Active now</h3>
      <small>Seen within the last ${Number(active.window_minutes || 5)} minutes</small>
    </div>
    <strong>${Number(active.unique_visitors || 0).toLocaleString()}</strong>
    <span>active browsers</span>
    <small>${Number(active.signed_in_users || 0).toLocaleString()} signed-in users</small>
  </div>
  <div class="visitor-summary">
    ${periods.map(([label, values]) => `<section class="visitor-stat">
      <h3>${escapeHtml(label)}</h3>
      <strong>${Number(values?.unique_visitors || 0).toLocaleString()}</strong>
      <span>unique browsers</span>
      <small>${Number(values?.page_views || 0).toLocaleString()} page views · ${Number(values?.signed_in_users || 0).toLocaleString()} signed-in users</small>
    </section>`).join("")}
  </div>
  <div class="visitor-daily">
    <h3>Daily activity <small>(${escapeHtml(data.timezone || "UTC")})</small></h3>
    ${(data.daily || []).map((day) => `<div class="visitor-day">
      <time>${escapeHtml(day.date)}</time>
      <span>${Number(day.unique_visitors || 0).toLocaleString()} visitors</span>
      <span>${Number(day.page_views || 0).toLocaleString()} views</span>
      <span>${Number(day.signed_in_users || 0).toLocaleString()} signed in</span>
    </div>`).join("") || `<p class="state">Analytics begin collecting after this deployment.</p>`}
  </div>
  <div class="visitor-daily">
    <h3>Browser languages <small>(weekly samples, last 30 days)</small></h3>
    ${(data.languages_last_30_days || []).map((item) => `<div class="visitor-day">
      <span>${escapeHtml(String(item.language || "unknown").toUpperCase())}</span>
      <span>${Number(item.samples || 0).toLocaleString()} samples</span>
    </div>`).join("") || `<p class="state">Language measurements begin collecting after this deployment.</p>`}
  </div>`;
}

function sendActivityHeartbeat() {
  if (document.visibilityState !== "visible") return;
  void fetch("/api/activity", {
    method: "POST",
    credentials: "same-origin",
    keepalive: true,
  }).catch(() => {});
}

const languageMeasurementStorageKey = "sc-language-measured-at";
const languageMeasurementIntervalMs = 7 * 24 * 60 * 60 * 1000;

async function measureBrowserLanguage() {
  let lastMeasured = 0;
  try {
    lastMeasured = Number(localStorage.getItem(languageMeasurementStorageKey) || 0);
  } catch (_) {
    return;
  }
  if (Date.now() - lastMeasured < languageMeasurementIntervalMs) return;
  const language = String(navigator.languages?.[0] || navigator.language || "")
    .split(/[-_]/, 1)[0]
    .toLowerCase();
  if (!/^[a-z]{2,3}$/.test(language)) return;
  try {
    const response = await fetch("/api/analytics/language", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ language }),
    });
    if (response.ok) localStorage.setItem(languageMeasurementStorageKey, String(Date.now()));
  } catch (_) {
    // A future visit can retry without affecting the rest of the application.
  }
}

function renderCrewSplit(data) {
  const gross = Number(data.gross);
  const expenses = Number(data.expenses || 0);
  const memberCount = Number(data.member_count || 0);
  if (!Number.isFinite(gross) || gross < 0 || !Number.isFinite(expenses) || expenses < 0) {
    throw new Error("Gross payout and expenses must be positive numbers.");
  }
  if (!Number.isInteger(memberCount) || memberCount < 1 || memberCount > 999) {
    throw new Error("Enter a whole-number member count from 1 to 999.");
  }
  if (expenses > gross) throw new Error("Expenses cannot exceed the gross payout.");
  const net = gross - expenses;
  const baseShare = Math.floor(net / memberCount);
  const remainder = Math.round(net - (baseShare * memberCount));
  const roundingNote = remainder ? `<p class="payout-rounding">${remainder} member(s) receive 1 extra aUEC to account for rounding.</p>` : "";
  outputs.industrySplit.innerHTML = `<div class="payout-result">
    <div class="payout-primary"><span>Payout per member</span><strong>${number(baseShare)} aUEC</strong></div>
    <div class="metric-grid payout-secondary">${metric("Net payout", money(net))}${metric("Crew", memberCount)}</div>
    ${roundingNote}
  </div>`;
}

window.setInterval(() => {
  if (!document.hidden) void loadWarbonds(true, { background: true });
}, 10 * 60 * 1000);

async function renderRefineryCompletion(data) {
  const hours = Number(data.hours || 0);
  const minutes = Number(data.minutes || 0);
  if (!Number.isInteger(hours) || hours < 0 || !Number.isInteger(minutes) || minutes < 0 || minutes > 59) {
    throw new Error("Enter whole hours and 0–59 minutes.");
  }
  if (hours === 0 && minutes === 0) throw new Error("The refinery duration must be longer than zero.");
  const completionUnix = Math.floor(Date.now() / 1000) + ((hours * 60 + minutes) * 60);
  const discordTime = `<t:${completionUnix}:F> (<t:${completionUnix}:R>)`;
  if (!currentUser.authenticated) throw new Error("Log in with Discord to save refinery work orders.");
  await api("/api/me/refinery-orders", { method: "POST", body: {
    label: data.job,
    material: data.material || null,
    quantity: data.quantity ? Number(data.quantity) : null,
    refinery: data.refinery || null,
    method: data.method || null,
    location: data.location || null,
    crew: data.crew || null,
    notes: data.notes || null,
    completes_at: completionUnix,
  } });
  outputs.refineryTimer.innerHTML = `<div class="metric-grid">${metric("Saved", data.job)}${metric("Completes", new Date(completionUnix * 1000).toLocaleString())}</div><p><code>${escapeHtml(discordTime)}</code></p><button type="button" data-copy-text="${escapeAttribute(discordTime)}">Copy Discord Time</button>`;
  await loadRefineryOrders();
}

async function loadRefineryOrders() {
  if (!currentUser.authenticated) {
    outputs.refineryOrders.innerHTML = stateMessage("Log in with Discord to save refinery work orders.");
    return;
  }
  outputs.refineryOrders.innerHTML = stateMessage("Loading refinery orders...");
  try {
    const orders = await api("/api/me/refinery-orders");
    if (!orders.length) {
      outputs.refineryOrders.innerHTML = stateMessage("No refinery work orders yet.");
      return;
    }
    outputs.refineryOrders.innerHTML = orders.map(renderRefineryOrder).join("");
  } catch (error) {
    outputs.refineryOrders.innerHTML = errorMessage(error.message);
  }
}

function renderRefineryOrder(order) {
  const completion = new Date(Number(order.completes_at) * 1000);
  const details = [order.material, order.quantity != null && `${number(order.quantity)} units`, order.refinery, order.method, order.location].filter(Boolean).join(" · ");
  const nextStatus = order.status === "refining" ? "ready" : order.status === "ready" ? "collected" : order.status === "collected" ? "sold" : "archived";
  return `<article class="refinery-order" data-refinery-order="${order.id}">
    <div><strong>${escapeHtml(order.label)}</strong><span class="refinery-status">${escapeHtml(order.status)}</span></div>
    ${details ? `<p>${escapeHtml(details)}</p>` : ""}
    <p>Completes ${escapeHtml(completion.toLocaleString())}${order.crew ? ` · Crew: ${escapeHtml(order.crew)}` : ""}</p>
    ${order.notes ? `<small>${escapeHtml(order.notes)}</small>` : ""}
    <div class="card-actions"><button type="button" data-refinery-status="${nextStatus}" data-refinery-id="${order.id}">Mark ${escapeHtml(nextStatus)}</button><button type="button" data-refinery-delete="${order.id}">Remove</button></div>
  </article>`;
}

function renderOperationBrief(data) {
  const brief = [
    `**${data.operation}**`,
    `Rally point: ${data.location}`,
    `Objective: ${data.objective}`,
    data.crew && `Crew / open roles: ${data.crew}`,
    data.notes && `Notes: ${data.notes}`,
  ].filter(Boolean).join("\n");
  outputs.operationBrief.innerHTML = `<div class="operation-brief">${escapeHtml(brief)}</div><button type="button" data-copy-text="${escapeAttribute(brief)}">Copy for Discord</button>`;
}

document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy-text]");
  if (!button) return;
  await navigator.clipboard.writeText(button.dataset.copyText);
  const original = button.textContent;
  button.textContent = "Copied";
  window.setTimeout(() => { button.textContent = original; }, 1200);
});

function auditActionLabel(value) {
  return String(value || "other").replace(/(^|\s)\S/g, (letter) => letter.toUpperCase());
}

function outputForAction(action) {
  if (action === "ship") return outputs.lookup;
  if (action === "commodity") return outputs.trade;
  if (action === "trade") return outputs.trade;
  if (action.startsWith("mining")) return outputs.mining;
  if (action === "industrySplit") return outputs.industrySplit;
  if (action === "refineryTimer") return outputs.refineryTimer;
  if (action === "operationBrief") return outputs.operationBrief;
  if (action === "blueprints") return outputs.crafting;
  if (action === "missions") return outputs.missions;
  if (action === "wikelo") return outputs.wikelo;
  if (action === "items") return outputs.items;
  if (action === "lootItems") return outputs.lootItems;
  if (action.startsWith("inventory")) return outputs.inventory;
  return outputs.exec;
}

function marketList(markets = []) {
  return markets.slice(0, 8).map((market) => `${money(market.price)}/SCU at ${escapeHtml([market.system, market.planet, market.location || market.terminal_name].filter(Boolean).join(" / "))}`).join("<br>");
}

function locationGroups(groups = []) {
  return groups.map((group) => {
    const details = [
      group.lagrange_points?.length && `L-points: ${group.lagrange_points.join(", ")}`,
      group.planets?.length && `Planets: ${group.planets.join(", ")}`,
      group.moons?.length && `Moons: ${group.moons.join(", ")}`,
      group.points_of_interest?.length && `POIs: ${group.points_of_interest.join(", ")}`,
    ].filter(Boolean).join("<br>");
    return `<strong>${escapeHtml(group.system)}</strong><br>${escapeHtml(details).replaceAll("&lt;br&gt;", "<br>")}`;
  }).join("<br><br>");
}

function metric(label, value) {
  return `<div class="metric"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
}

function money(value) {
  return value === null || value === undefined ? "" : `${number(value)} aUEC`;
}

function pledgeMoney(value, currency = "USD") {
  if (value === null || value === undefined) return "";
  return new Intl.NumberFormat(navigator.language || undefined, {
    style: "currency",
    currency,
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function number(value) {
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function seconds(value) {
  if (value === null || value === undefined) return "";
  const minutes = Math.floor(value / 60);
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return hours ? `${hours} hr ${remainder} min` : `${minutes} min`;
}

function dateTime(unix) {
  return unix ? new Date(unix * 1000).toLocaleString() : "";
}

function link(url, text) {
  return url ? `<a href="${escapeAttribute(url)}" target="_blank" rel="noreferrer">${escapeHtml(text || url)}</a>` : text;
}

function formatValue(value) {
  if (Array.isArray(value)) return value.map(formatValue).join("<br>");
  return String(value);
}

function markdownLite(markdown) {
  return escapeHtml(markdown)
    .replace(/^# (.*)$/gm, "<h2>$1</h2>")
    .replace(/^## (.*)$/gm, "<h3>$1</h3>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\n\n/g, "</p><p>")
    .replace(/\n/g, "<br>")
    .replace(/^/, "<p>")
    .replace(/$/, "</p>");
}

function stateMessage(message) {
  return `<div class="state">${escapeHtml(message)}</div>`;
}

function errorMessage(message) {
  return `<div class="error">${escapeHtml(message)}</div>`;
}

async function loadRsiImportHealth() {
  if (!currentUser.can_manage_admin || !outputs.rsiImportHealth) return;
  try {
    const health = await api("/api/audit/rsi-import-health");
    const details = [
      health.connector_version && `Connector ${health.connector_version}`,
      health.parser_version && `Parser ${health.parser_version}`,
      health.page_count !== undefined && `Pages ${health.scanned_pages}/${health.page_count}`,
      health.pledge_count !== undefined && `${health.pledge_count} pledges`,
      health.typed_candidates !== undefined && `${health.typed_candidates} candidates`,
      health.imported !== undefined && `${health.imported} imported`,
      health.fingerprint_changed && "RSI structure changed",
    ].filter(Boolean).join(" · ");
    const checked = health.checked_at ? `Checked ${dateTime(health.checked_at)}` : "Waiting for the first diagnostic scan";
    const className = health.status === "healthy" ? "state" : "error";
    outputs.rsiImportHealth.innerHTML = `<div class="${className}"><strong>${escapeHtml(String(health.status || "unavailable").toUpperCase())}</strong><p>${escapeHtml(details || health.message || checked)}</p><small>${escapeHtml(checked)}</small></div>`;
  } catch (error) {
    outputs.rsiImportHealth.innerHTML = errorMessage(error.message);
  }
}

function notifyPotentialHotfix() {
  document.dispatchEvent(new CustomEvent("hotfix:show"));
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#039;",
  }[char]));
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll("`", "&#096;");
}

function cssEscape(value) {
  if (window.CSS?.escape) return CSS.escape(value);
  return String(value).replace(/["\\]/g, "\\$&");
}

function persistentFieldLabel(control) {
  const explicit = control.dataset.fieldLabel || control.getAttribute("aria-label");
  if (explicit?.trim()) return explicit.trim();
  const source = control.getAttribute("name") || control.id;
  if (source) {
    return source
      .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, (character) => character.toUpperCase())
      .trim();
  }
  const placeholder = control.getAttribute("data-placeholder") || control.getAttribute("placeholder");
  return placeholder?.trim() || "";
}

function applyPersistentFieldLabels(root = document) {
  const selector = "input, select, textarea";
  const controls = [];
  if (root instanceof Element && root.matches(selector)) controls.push(root);
  root.querySelectorAll?.(selector).forEach((control) => controls.push(control));
  controls.forEach((control) => {
    const type = String(control.getAttribute("type") || "").toLowerCase();
    if (control.hidden
      || ["hidden", "file", "checkbox", "radio", "button", "submit", "reset", "range", "color"].includes(type)
      || control.closest("label")
      || control.dataset.persistentLabel === "off") return;
    const text = persistentFieldLabel(control);
    if (!text) return;
    const wrapper = document.createElement("label");
    wrapper.className = "form-field persistent-form-field";
    const caption = document.createElement("span");
    caption.textContent = text;
    control.parentNode.insertBefore(wrapper, control);
    wrapper.append(caption, control);
  });
}

applyPersistentFieldLabels();
const persistentFieldObserver = new MutationObserver((records) => {
  records.forEach((record) => {
    record.addedNodes.forEach((node) => {
      if (node instanceof Element) applyPersistentFieldLabels(node);
    });
  });
});

document.addEventListener("click", async (event) => {
  const statusButton = event.target.closest("[data-refinery-status]");
  const deleteButton = event.target.closest("[data-refinery-delete]");
  if (!statusButton && !deleteButton) return;
  try {
    if (statusButton) {
      await api(`/api/me/refinery-orders/${statusButton.dataset.refineryId}/status`, { method: "PUT", body: { status: statusButton.dataset.refineryStatus } });
    } else if (deleteButton) {
      const accepted = await confirmDestructiveAction({
        title: "Remove refinery work order?",
        message: "This removes the saved order and cannot be undone.",
        confirmLabel: "Remove order",
      });
      if (!accepted) return;
      await api(`/api/me/refinery-orders/${deleteButton.dataset.refineryDelete}`, { method: "DELETE" });
    } else {
      return;
    }
    await loadRefineryOrders();
  } catch (error) {
    outputs.refineryOrders.innerHTML = errorMessage(error.message);
  }
});
persistentFieldObserver.observe(document.body, { childList: true, subtree: true });

loadMe();
void loadDiscordServerCount();
sendActivityHeartbeat();
void measureBrowserLanguage();
setInterval(sendActivityHeartbeat, 60_000);
document.addEventListener("visibilitychange", sendActivityHeartbeat);
loadShipFacets();
const missionFacetsReady = loadMissionFacets();
void openLookupLink(missionFacetsReady);
window.addEventListener("hashchange", () => void openLookupLink(missionFacetsReady));
loadTimers();
setInterval(loadTimers, 60_000);
setInterval(() => {
  if (document.querySelector("#intel.tab-panel.active")) void loadIntel(true, true);
}, 5 * 60_000);

async function loadShipFacets() {
  try {
    const facets = await api("/api/ships/facets");
    document.querySelectorAll("[data-ship-facet]").forEach((select) => {
      const key = select.dataset.shipFacet;
      const firstOption = select.querySelector("option");
      select.innerHTML = "";
      if (firstOption) select.append(firstOption);
      (facets[key] || []).forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        select.append(option);
      });
    });
  } catch (error) {
    outputs.lookup.innerHTML = errorMessage(`Could not load ship filters: ${error.message}`);
  }
}

async function loadMissionFacets() {
  try {
    const facets = await api("/api/missions/facets");
    document.querySelectorAll("[data-mission-facet]").forEach((select) => {
      const firstOption = select.querySelector("option");
      const values = facets[select.dataset.missionFacet] || [];
      select.innerHTML = "";
      if (firstOption) select.append(firstOption);
      values.forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        select.append(option);
      });
    });
  } catch (error) {
    outputs.missions.innerHTML = errorMessage(`Could not load mission filters: ${error.message}`);
  }
}
