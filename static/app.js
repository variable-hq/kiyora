/* Kiyora frontend — vanilla JS, no build step. */

const state = {
  historySelecting: false,
  historySelected: new Map(),
  mode: "local",
  explicitMode: false,
  modes: { local: true, paid: false, paid_backends: [] },
  modeSwitching: 0,
  profiles: [],
  allProfiles: [],
  profileCache: { local: [], paid: [] },
  scopeBackends: [],
  paid: {},
  settings: null,
  modelManager: {
    catalog: null,
    preview: null,
    selected: new Set(),
    operations: new Map(),
    rememberedOperations: new Set(),
    busy: false,
    pollTimer: null,
    polling: false,
    operationVersions: new Map(),
    activeControls: new Map(),
    previewVersion: 0,
    previewPending: 0,
  },
  engines: {
    data: null,
    loading: false,
    error: "",
    checkedPath: "",
    checkedEngine: "",
    probeResult: null,
    busy: false,
  },
  customModels: {
    inventory: null,
    error: "",
    loading: false,
    version: 0,
    reloading: false,
    lastLoadedAt: 0,
    status: "",
    sources: [],
    detectCandidates: [],
    detectLoading: false,
    detectReason: "",
    detectChecked: [],
    manualOpen: false,
    sourceBusy: false,
    sourceError: "",
    sourcePreview: null,
    scanRunning: false,
    scanPolling: false,
  },
  setupRepair: {
    plan: null,
    loading: false,
    executing: false,
    checkedAt: 0,
    result: null,
    waiting: false,
    awaitedServices: [],
    executedActions: [],
    pollTimer: null,
    closeTimer: null,
    healthUnavailable: false,
    services: null,
    refreshPromise: null,
    refreshError: null,
    conflictPending: false,
    conflictServices: [],
  },
  backends: [],
  backendHealth: {},
  defaultBackend: null,
  loras: [],
  loraPicks: {},
  loraReasons: {},
  presetPicks: {},
  sizeManual: false,
  dimsRequest: 0,
  recipes: [],
  activeRecipeId: null,
  recipeFormSubmit: null,
  createTab: "history",
  uploads: [],
  expectedRefs: [],
  recipeApplyToken: 0,
  referenceReplaceTarget: null,
  currentJob: null,
  historyJobs: [],
  historyPage: 0,
  historyTotal: 0,
  historyPageSize: 5,
  latestJobId: null,
  latestJob: null,
  latestStatus: "idle",
  queue: {},
  queueModes: {},
  compare: { a: null, b: null, zoom: 1, panX: 0, panY: 0 },
  resultView: { zoom: 1, panX: 0, panY: 0 },
  resultNav: { jobId: null, newer: null, older: null, position: 0, total: 0, loaded: false },
  resultNavRequest: null,
  resultNavToken: 0,
  pendingCompareA: null,
  pendingCompareJobId: null,
  reviseRefs: [],
  reviseJobId: null,
  reviseKey: null,
  eventSource: null,
  poller: null,
  watchedJobId: null,
  runtimeRecoveryActionId: null,
  favoritePending: new Set(),
  kiyoraStopping: false,
  kiyoraOffline: 0,
  restarting: false,
  fields: [],
  token: "",
  stack: null,
  engine: "comfyui",
  services: {},
  resources: null,
  chat: {
    name: "Kira",
    sessionId: null,
    admin: false,
    workspace: false,
    sandbox: null,
    image: null,
    imageLabel: null,
    imageMime: null,
    maxImageBytes: 10 * 1024 * 1024,
    busy: false,
    enabled: true,
    adminAllowed: true,
    messages: [],
    provider: null,
    providerName: null,
    providerScope: null,
    capabilities: {},
    model: null,
    models: [],
    defaults: { guide: null, admin: null },
    context: null,
    jobSuggestions: [],
    bootId: null,
    requestId: null,
    controller: null,
    starting: false,
    stopping: false,
    active: null,
    unread: false,
    errorNotice: false,
    contextCaution: null,
    modelFallback: null,
    dismissedFallback: null,
    statusLoaded: false,
  },
};

const HISTORY_PAGE_SIZES = [5, 10, 15, 20];
const HISTORY_PAGE_SIZE = 5;
const HISTORY_PAGE_STORAGE = "kiyora_history_page_size";
const PROFILE_STORAGE = "kiyora_profile";
const MODE_STORAGE = "kiyora_mode";
const GALLERY_HANDOFF_KEY = "kiyora_gallery_reference";
const RESOURCE_STALE_MS = 10000;
const RESULT_ZOOM_LEVELS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 4, 5];
const RESULT_BASE_ZOOM = 1;
const RESULT_MIN_ZOOM = RESULT_ZOOM_LEVELS[0];
const RESULT_MAX_ZOOM = RESULT_ZOOM_LEVELS[RESULT_ZOOM_LEVELS.length - 1];

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const STATUS_ICON_NAMES = new Set([
  "idle",
  "ready",
  "starting",
  "partial",
  "offline",
  "error",
  "generating",
  "running",
  "queued",
  "succeeded",
  "failed",
  "cancelled",
  "ok",
  "warn",
  "paid",
]);

function statusIcon(status) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("status-icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  setStatusIcon({ svg, use }, status);
  svg.appendChild(use);
  return svg;
}

function saveModelOperationIds() {
  localStorage.setItem(
    MODEL_OPERATIONS_STORAGE,
    JSON.stringify(
      Array.from(state.modelManager.rememberedOperations).map(
        (operationId) => ({
          operation_id: operationId,
          kind: state.modelManager.operations.get(operationId)?.kind || "model",
        }),
      ),
    ),
  );
}

async function restoreModelOperation(entry) {
  const operationId = typeof entry === "string"
    ? entry
    : entry?.operation_id;
  if (!operationId) return null;
  const savedKind = typeof entry === "object" ? entry.kind : null;
  const routes = savedKind === "llm_setup"
    ? ["llm_setup"]
    : savedKind === "model"
      ? ["model"]
      : ["model", "llm_setup"];
  for (const kind of routes) {
    try {
      const operation = await api(
        kind === "llm_setup"
          ? `/api/setup/llm/operations/${encodeURIComponent(operationId)}`
          : `/api/models/operations/${encodeURIComponent(operationId)}`,
      );
      return operation;
    } catch (error) {
      if (
        !apiErrorCode(error, "OPERATION_NOT_FOUND")
        || kind === routes[routes.length - 1]
      ) {
        throw error;
      }
    }
  }
  return null;
}

function modelOperationVersion(operationId) {
  return state.modelManager.operationVersions.get(operationId) || 0;
}

function bumpModelOperationVersion(operationId) {
  const version = modelOperationVersion(operationId) + 1;
  state.modelManager.operationVersions.set(operationId, version);
  return version;
}

function recordModelOperation(operation, { bump = false } = {}) {
  if (!operation?.operation_id) return;
  if (bump) bumpModelOperationVersion(operation.operation_id);
  state.modelManager.operations.set(operation.operation_id, operation);
  state.modelManager.rememberedOperations.add(operation.operation_id);
  if (operation.kind !== "llm_setup" && operation.state === "ready") {
    const variant = modelVariant(operation.variant_id);
    if (variant) {
      variant.installed = true;
      variant.partially_installed = false;
    }
  }
}

async function refreshModelCatalogState() {
  try {
    state.modelManager.catalog = await api("/api/models");
  } catch (error) {
    console.warn("model catalog refresh failed", error);
  }
}

function selectVariantForSetup(variant, message = "") {
  state.modelManager.selected.clear();
  state.modelManager.selected.add(variant.variant_id);
  state.modelManager.selectionInitialized = true;
  invalidateModelPreview();
  renderModelSetup();
  updateModelConfirm();
  modelError(message);
}

function invalidateModelPreview() {
  state.modelManager.previewVersion += 1;
  state.modelManager.preview = null;
}

function modelPreviewInputs() {
  return {
    variantIds: Array.from(state.modelManager.selected),
    overrideExceedsSpecs: Boolean($("#model-over-spec")?.checked),
  };
}

function modelPreviewMatchesInputs(preview) {
  if (!preview?.token) return false;
  const inputIds = Array.isArray(preview.input_variant_ids)
    ? preview.input_variant_ids
    : preview.requested_variant_ids;
  if (!Array.isArray(inputIds)) return false;
  const current = modelPreviewInputs();
  const previewIds = inputIds.map(String).sort();
  const currentIds = [...current.variantIds].sort();
  if (
    previewIds.length !== currentIds.length
    || previewIds.some((id, index) => id !== currentIds[index])
  ) {
    return false;
  }
  return Boolean(preview.override_exceeds_specs) === current.overrideExceedsSpecs;
}

function currentModelPreview() {
  const preview = state.modelManager.preview;
  return preview && modelPreviewMatchesInputs(preview) ? preview : null;
}

function setStatusIcon(target, status) {
  const svg = target && "svg" in target ? target.svg : target;
  const use = target && "use" in target ? target.use : svg?.querySelector("use");
  if (!svg || !use) return;
  const name = STATUS_ICON_NAMES.has(status) ? status : "idle";
  use.setAttribute("href", `/static/icons.svg#status-${name}`);
}

function setStatusLabel(element, status, label) {
  const text = document.createElement("span");
  text.textContent = label;
  element.replaceChildren(statusIcon(status), text);
}

function hoverTip(status, message, { tone = "warn" } = {}) {
  const wrap = document.createElement("span");
  wrap.className = "hover-tip" + (tone === "error" ? " hover-tip-danger" : "");
  wrap.dataset.tooltip = message;
  wrap.setAttribute("data-tooltip", message);
  wrap.setAttribute("aria-label", message);
  wrap.setAttribute("role", "img");
  wrap.setAttribute("tabindex", "0");
  wrap.appendChild(statusIcon(status));
  return wrap;
}

function uiIcon(name, className = "ui-icon") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add(className);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `/static/icons.svg#icon-${name}`);
  svg.appendChild(use);
  return svg;
}

function setButtonLabel(button, label, iconName = "") {
  const text = document.createElement("span");
  text.textContent = label;
  button.replaceChildren(...(iconName ? [uiIcon(iconName), text] : [text]));
}

function setStatusButtonLabel(button, status, label) {
  const text = document.createElement("span");
  text.textContent = label;
  button.replaceChildren(statusIcon(status), text);
}

/* Decode has no progress events; warn when it runs much longer than usual. */
const POST_SAMPLING_WARN_MS = 5 * 60 * 1000;

function initToken() {
  const params = new URLSearchParams(location.search);
  const urlToken = params.get("token");
  if (urlToken) {
    localStorage.setItem("kiyora_token", urlToken);
    params.delete("token");
    const qs = params.toString();
    history.replaceState({}, "", location.pathname + (qs ? "?" + qs : ""));
  }
  state.token = localStorage.getItem("kiyora_token") || "";
}

function updateUrl(patch) {
  const params = new URLSearchParams(location.search);
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === undefined || value === "") params.delete(key);
    else params.set(key, String(value));
  }
  const qs = params.toString();
  history.replaceState({}, "", location.pathname + (qs ? "?" + qs : ""));
}

/* ---------- Local / Paid scope ---------- */

function modeLabel(mode) {
  return mode === "paid" ? "Paid" : "Local";
}

function initMode() {
  const params = new URLSearchParams(location.search);
  const param = params.get("mode");
  const saved = localStorage.getItem(MODE_STORAGE);
  const explicit = param === "paid" || param === "local";
  const wanted = explicit ? param : saved;
  state.explicitMode = explicit;
  state.mode = wanted === "paid" ? "paid" : "local";
}

function profileScope(profile) {
  if (!profile) return "local";
  const modes = Array.isArray(profile.modes) ? profile.modes : [];
  if (modes.length && !modes.includes("local") && modes.includes("paid")) {
    return "paid";
  }
  return profile.tier === "paid" ? "paid" : "local";
}

function profileModeAvailable(profile) {
  return profileScope(profile) !== "paid" || Boolean(state.modes?.paid);
}

function scopedPath(path, mode = state.mode) {
  const separator = path.includes("?") ? "&" : "?";
  return path + separator + "mode=" + encodeURIComponent(mode);
}

function currentBackend() {
  const id = $("#backend")?.value;
  return (state.scopeBackends || []).find((backend) => backend.id === id)
    || (state.scopeBackends || [])[0]
    || null;
}

function modeActive(mode) {
  const counts = (state.queueModes || {})[mode] || {};
  return Number(counts.queued || 0) + Number(counts.running || 0);
}

function updateScopedLinks() {
  for (const link of $$("[data-token-link]")) {
    const path = link.dataset.tokenLink;
    if (path) link.href = withToken(scopedPath(path, "all"));
  }
}

function renderSettingsSections() {
  // The Paid block is global: budget, backend health and the confirm setting
  // stay reachable from Local, and the setup CTA can explain backends.json.
  for (const el of $$(".settings-paid")) el.classList.remove("hidden");
}

function syncThemePreference() {
  const button = $("#btn-theme");
  if (!button || !window.KiyoraTheme) return;
  const dark = window.KiyoraTheme.resolved !== "light";
  const label = dark ? "Switch to light theme (Mist)" : "Switch to dark theme (Tide)";
  button.dataset.theme = dark ? "dark" : "light";
  button.setAttribute("aria-label", label);
  button.title = label;
}

function setThemePreference(next) {
  if (!window.KiyoraTheme) return;
  const root = document.documentElement;
  root.classList.add("theme-shift");
  window.setTimeout(() => root.classList.remove("theme-shift"), 450);
  const result = window.KiyoraTheme.setPreference(next);
  const label = next === "light" ? "Light · Mist" : "Dark · Tide";
  if (!result.persisted) {
    toast(`Theme: ${label} for this page only. The browser could not save this preference.`, "warn");
  }
  return result;
}

function toggleTheme() {
  if (!window.KiyoraTheme) return;
  return setThemePreference(window.KiyoraTheme.resolved === "light" ? "dark" : "light");
}

function modelFitLabel(variant) {
  return variant.fit_label || variant.verdict || "Unknown";
}

function modelRuntimeStatus(runtime, engine) {
  if (engine === "stable_diffusion_cpp") {
    return "stable-diffusion.cpp: setup installs the pinned build if it is missing";
  }
  if (!runtime) return "ComfyUI: unknown";
  if (runtime.completion_ready) return "ComfyUI: verified MPS";
  if (runtime.action === "install_managed") return "ComfyUI: install + start required";
  if (runtime.action === "start_managed") return "ComfyUI: managed start required";
  if (runtime.action === "reuse_managed") return "ComfyUI: managed reuse";
  if (runtime.start) {
    return runtime.install
      ? "ComfyUI: install + start required"
      : "ComfyUI: start required";
  }
  if (runtime.install) return "ComfyUI: managed install required";
  if (runtime.ready) return "ComfyUI: Ready";
  if (runtime.blocked) return "ComfyUI: blocked";
  return "ComfyUI: unavailable";
}

function modelLlmStatus(llm) {
  if (!llm) return "Local Qwen: not part of this setup path";
  if (llm.ready) return `Local Qwen: ready (${llm.kind || "verified"})`;
  if (llm.action === "provision_managed") {
    return "Local Qwen: install + start required";
  }
  if (llm.action === "start_managed") return "Local Qwen: managed start required";
  if (llm.action === "reuse_managed") return "Local Qwen: managed reuse";
  if (llm.action === "reuse_external") return "Local Qwen: configured endpoint";
  if (llm.blocked) return "Local Qwen: unavailable (renderer can continue)";
  return "Local Qwen: unavailable";
}

function modelError(detail) {
  const box = $("#model-manager-error");
  if (!box) return;
  box.textContent = detail || "";
  box.classList.toggle("hidden", !detail);
}

function renderModelSetup() {
  const catalog = state.modelManager.catalog;
  const list = $("#model-manager-list");
  const preview = currentModelPreview();
  if (!catalog || !list) return;
  list.replaceChildren();
  const runtime = preview?.runtime || catalog.runtime || {};
  const engine = preview?.selected_engine
    || catalog.selected_engine
    || catalog.active_engine
    || catalog.suggested_engine;
  $("#model-runtime").textContent = modelRuntimeStatus(runtime, engine);
  $("#model-llm").textContent = modelLlmStatus(preview?.llm || catalog.llm);
  const blockerBox = $("#model-runtime-reasons");
  if (blockerBox) {
    // Runtime reasons describe ComfyUI, which stable-diffusion.cpp does not need.
    const notices = engine === "stable_diffusion_cpp"
      ? []
      : (runtime.reasons || []).filter((reason) =>
        reason && (
          reason.blocking
          || reason.code === "mps_python_uv_download_planned"
        )
      );
    blockerBox.replaceChildren();
    blockerBox.classList.toggle("hidden", notices.length === 0);
    for (const reason of notices) {
      const line = document.createElement("p");
      line.textContent = [
        reason.message || reason.code || "Setup requirement not met.",
        reason.remediation ? `Fix: ${reason.remediation}` : "",
      ].filter(Boolean).join(" ");
      blockerBox.appendChild(line);
    }
  }
  const hardware = catalog.hardware || {};
  const disk = hardware.disk || {};
  $("#model-hardware").textContent = [
    hardware.os,
    hardware.arch,
    hardware.ram_total_mib
      ? `${formatTokens(hardware.ram_total_mib)} MiB ${hardware.unified_memory_total_mib ? "unified" : "RAM"}`
      : hardware.unified_memory_total_mib
        ? `${formatTokens(hardware.unified_memory_total_mib)} MiB unified`
        : "RAM unknown",
    disk.destination_free_bytes != null
      ? `${formatBytes(disk.destination_free_bytes)} free`
      : "disk unknown",
  ].filter(Boolean).join(" · ");
  const variants = Array.isArray(catalog.variants) ? catalog.variants : [];
  const previewRequested = new Map(
    (preview?.requested || []).map((item) => [
      item.fit?.evaluated_variant_id || item.variant_id,
      item,
    ]),
  );
  const recommended = new Set(catalog.recommended || []);
  if (
    !state.modelManager.selected.size
    && !state.modelManager.selectionInitialized
  ) {
    for (const id of recommended) state.modelManager.selected.add(id);
    state.modelManager.selectionInitialized = true;
  }
  for (const variant of variants) {
    const row = document.createElement("div");
    row.className = "model-manager-row";
    const selector = document.createElement("label");
    selector.className = "model-manager-selector";
    const check = document.createElement("input");
    check.type = "checkbox";
    check.value = variant.variant_id;
    check.checked = state.modelManager.selected.has(variant.variant_id);
    check.disabled = !variant.selectable || state.modelManager.busy;
    check.addEventListener("change", () => {
      if (check.checked) {
        state.modelManager.selected.add(variant.variant_id);
      } else {
        state.modelManager.selected.delete(variant.variant_id);
      }
      invalidateModelPreview();
      updateModelConfirm();
    });
    const main = document.createElement("span");
    main.className = "model-manager-main";
    const name = document.createElement("strong");
    name.textContent = variant.name;
    const fit = document.createElement("span");
    fit.className = "state";
    fit.dataset.verdict = variant.verdict || "";
    fit.textContent = modelFitLabel(variant);
    const note = document.createElement("span");
    note.className = "tiny muted";
    const fitReasons = ((variant.fit || {}).reasons || [])
      .filter((reason) => reason.message)
      .slice(0, 2)
      .map((reason) => reason.message);
    const offload = (variant.fit || {}).cpu_offload;
    if (offload?.message) fitReasons.push(offload.message);
    const resolved = previewRequested.get(variant.variant_id);
    note.textContent = resolved
      ? `Will resolve to ${resolved.name || resolved.variant_id}. ${fitReasons.join(" ")}`
      : fitReasons.join(" ");
    main.append(name, fit, note);
    selector.append(check, main);
    row.appendChild(selector);
    const maintenance = document.createElement("div");
    maintenance.className = "row";
    const maintenanceActions = (
      variant.installed || variant.partially_installed
    )
      ? ["verify", "repair"]
      : ["verify", "install"];
    for (const action of maintenanceActions) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "ghost small";
      button.textContent = action[0].toUpperCase() + action.slice(1);
      const unsupportedAction = action !== "verify" && !variant.selectable;
      button.disabled = state.modelManager.busy || unsupportedAction;
      if (unsupportedAction) button.title = "Unsupported on this machine";
      button.setAttribute(
        "aria-label",
        `${button.textContent} ${variant.name}`,
      );
      button.addEventListener("click", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (
          action === "install"
          && variant.verdict === "exceeds_specs"
          && !$("#model-over-spec")?.checked
        ) {
          selectVariantForSetup(
            variant,
            "This model exceeds detected specs. Tick “I understand this "
            + "selection exceeds detected specs”, then click Install again.",
          );
          return;
        }
        if (
          action === "install"
          && variant.fit?.selected_variant_id
          && variant.fit.selected_variant_id !== variant.variant_id
        ) {
          selectVariantForSetup(variant);
          await reviewModelSetup();
          if (state.modelManager.preview) {
            modelError(
              "This model resolves to a different variant on this machine. "
              + "Review and confirm the resolved selection below.",
            );
          }
          return;
        }
        await createModelOperation(variant, action);
      });
      maintenance.appendChild(button);
    }
    row.appendChild(maintenance);
    list.appendChild(row);
  }
  updateModelConfirm();
}

function updateModelConfirm() {
  const summary = $("#model-selection-summary");
  const confirm = $("#btn-confirm-model-setup");
  if (!summary || !confirm) return;
  const ids = Array.from(state.modelManager.selected);
  const overSpec = state.modelManager.catalog?.variants?.some((item) =>
    state.modelManager.selected.has(item.variant_id)
    && item.verdict === "exceeds_specs"
  ) || false;
  const overSpecWrap = $("#model-over-spec-wrap");
  const overSpecCheck = $("#model-over-spec");
  if (overSpecWrap) overSpecWrap.classList.toggle("hidden", !overSpec);
  if (!overSpec && overSpecCheck) overSpecCheck.checked = false;
  const preview = currentModelPreview();
  const review = $("#btn-review-model-setup");
  if (review) {
    review.disabled = state.modelManager.busy || ids.length === 0;
  }
  if (preview) {
    const requested = preview.requested || [];
    const selectedSummary = requested.length
      ? requested.map((item) => `${item.name || item.variant_id} · ${modelFitLabel(item.fit)}`).join(" · ")
      : "No fit model selected.";
    const llm = preview.llm;
    summary.textContent = llm
      ? `${selectedSummary} · Local Qwen ${formatBytes(llm.transfer_bytes ?? llm.source_bytes)} new transfer / ${formatBytes(llm.required_disk_bytes ?? llm.disk_bytes)} disk (${formatBytes(llm.total_source_bytes)} pinned artifacts) · ${modelLlmStatus(llm)}`
      : selectedSummary;
    confirm.disabled = state.modelManager.busy
      || requested.length === 0
      || ids.length === 0;
  } else {
    summary.textContent = ids.length
      ? `${ids.length} selected · review required before confirmation`
      : "Review the resolved models before confirming.";
    confirm.disabled = true;
  }
}

async function loadModels() {
  state.modelManager.busy = true;
  modelError("");
  try {
    state.modelManager.catalog = await api("/api/models");
    invalidateModelPreview();
    renderModelSetup();
    let savedIds = [];
    try {
      savedIds = JSON.parse(
        localStorage.getItem(MODEL_OPERATIONS_STORAGE) || "[]",
      );
    } catch {
      localStorage.removeItem(MODEL_OPERATIONS_STORAGE);
    }
    let profilesChanged = false;
    if (Array.isArray(savedIds)) {
      const entries = savedIds.slice(-12);
      for (const entry of entries) {
        const operationId = typeof entry === "string"
          ? entry
          : entry?.operation_id;
        if (!operationId) continue;
        state.modelManager.rememberedOperations.add(operationId);
      }
      for (const entry of entries) {
        const operationId = typeof entry === "string"
          ? entry
          : entry?.operation_id;
        if (!operationId) continue;
        try {
          const operation = await restoreModelOperation(entry);
          if (!operation) continue;
          recordModelOperation(operation, { bump: true });
          profilesChanged = operation.state === "ready" || profilesChanged;
        } catch (error) {
          if (apiErrorCode(error, "OPERATION_NOT_FOUND")) {
            state.modelManager.operations.delete(operationId);
            state.modelManager.rememberedOperations.delete(operationId);
          } else {
            modelError(`Could not restore operation ${operationId}: ${error.message}`);
          }
        }
      }
      saveModelOperationIds();
    }
    if (profilesChanged) await loadProfiles();
    renderModelOperations();
  } catch (error) {
    modelError(error.message);
  } finally {
    state.modelManager.busy = false;
    renderModelSetup();
    updateModelConfirm();
  }
}

async function reviewModelSetup() {
  const button = $("#btn-review-model-setup");
  const inputs = modelPreviewInputs();
  const requestVersion = ++state.modelManager.previewVersion;
  state.modelManager.previewPending = requestVersion;
  button.disabled = true;
  state.modelManager.busy = true;
  modelError("");
  try {
    const preview = await api("/api/setup/preview", {
      method: "POST",
      json: {
        variant_ids: inputs.variantIds,
        override_exceeds_specs: inputs.overrideExceedsSpecs,
      },
    });
    if (state.modelManager.previewVersion !== requestVersion) return;
    if (!modelPreviewMatchesInputs(preview)) return;
    state.modelManager.preview = preview;
  } catch (error) {
    if (state.modelManager.previewVersion !== requestVersion) return;
    state.modelManager.preview = null;
    modelError(error.message);
  } finally {
    if (state.modelManager.previewPending === requestVersion) {
      state.modelManager.previewPending = 0;
      state.modelManager.busy = false;
      button.disabled = false;
    }
    renderModelSetup();
    updateModelConfirm();
  }
}

async function confirmModelSetup() {
  const preview = currentModelPreview();
  if (!preview?.token) return;
  state.modelManager.busy = true;
  modelError("");
  const button = $("#btn-confirm-model-setup");
  button.disabled = true;
  try {
    const result = await api("/api/setup", {
      method: "POST",
      json: {
        variant_ids: preview.input_variant_ids || preview.requested_variant_ids,
        override_exceeds_specs: Boolean(preview.override_exceeds_specs),
        preview_token: preview.token,
      },
    });
    for (const operation of result.operations || []) {
      recordModelOperation(operation, { bump: true });
    }
    if (result.llm?.operation) {
      recordModelOperation(result.llm.operation, { bump: true });
    }
    saveModelOperationIds();
    state.modelManager.preview = null;
    renderModelOperations();
    await loadModels();
    const llmPartial = result.llm?.partial === true;
    toast(
      llmPartial
        ? "Image setup started; Local Qwen remains unavailable."
        : "Model setup started.",
      llmPartial ? "warn" : "ok",
    );
  } catch (error) {
    if (apiErrorCode(error, "SETUP_PREVIEW_CHANGED")) {
      state.modelManager.preview = null;
      updateModelConfirm();
      modelError("The model plan changed. Review and confirm it again.");
    } else {
      modelError(error.message);
    }
  } finally {
    state.modelManager.busy = false;
    button.disabled = true;
    renderModelSetup();
    updateModelConfirm();
  }
}

function setupRepairModalOpen() {
  const modal = $("#setup-repair-modal");
  return Boolean(modal && !modal.classList.contains("hidden"));
}

function clearSetupRepairTimers() {
  const repair = state.setupRepair;
  if (repair.pollTimer) {
    clearInterval(repair.pollTimer);
    repair.pollTimer = null;
  }
  if (repair.closeTimer) {
    clearTimeout(repair.closeTimer);
    repair.closeTimer = null;
  }
}

function scheduleSetupRepairClose(delay = 1500) {
  const repair = state.setupRepair;
  if (repair.closeTimer) clearTimeout(repair.closeTimer);
  if (!setupRepairModalOpen()) return;
  repair.closeTimer = setTimeout(() => {
    repair.closeTimer = null;
    if (!repair.executing && !repair.waiting) closeSetupRepairModal();
  }, delay);
}

async function refreshSetupRepair({ force = false } = {}) {
  const repair = state.setupRepair;
  if (repair.executing) return null;
  if (repair.refreshPromise) {
    const existing = await repair.refreshPromise;
    if (existing || !force) return existing;
  }
  if (repair.executing) return null;
  if (!force && repair.waiting) return null;
  if (
    !force
    && !repair.conflictPending
    && Date.now() - repair.checkedAt < 30000
  ) {
    return null;
  }
  repair.loading = true;
  let request = null;
  request = (async () => {
    try {
      const plan = await api("/api/setup/repair");
      repair.plan = plan;
      repair.checkedAt = Date.now();
      repair.refreshError = null;
      const errorBox = $("#setup-repair-error");
      if (errorBox) {
        errorBox.textContent = "";
        errorBox.classList.toggle("hidden", true);
      }
      const conflictPending = Boolean(repair.conflictPending);
      const conflictServices = repair.conflictServices || [];
      const conflictActions = repair.executedActions || [];
      repair.conflictPending = false;
      repair.conflictServices = [];
      if (conflictPending && !plan.needed) {
        await settleSetupRepairReadyServices(
          plan,
          conflictServices,
          conflictActions,
        );
      }
      return plan;
    } catch (error) {
      console.warn("setup repair detection failed", error);
      repair.refreshError = error?.message || "request failed";
      return null;
    } finally {
      repair.loading = false;
      if (repair.refreshPromise === request) repair.refreshPromise = null;
    }
  })();
  repair.refreshPromise = request;
  const plan = await request;
  renderSetupRepairButton();
  if (setupRepairModalOpen()) {
    renderSetupRepairModal(repair.plan, repair.result);
  }
  return plan;
}

async function refreshSetupRepairServices() {
  try {
    const data = await api("/api/stack");
    const services = data?.services;
    if (!services || typeof services !== "object") {
      throw new Error("stack status is unavailable");
    }
    state.setupRepair.services = services;
    return services;
  } catch (error) {
    console.warn("setup repair stack status failed", error);
    return null;
  }
}

function renderSetupRepairButton() {
  const repair = state.setupRepair;
  const button = $("#btn-setup-repair");
  const label = $("#setup-repair-label");
  if (!button) return;
  const plan = repair.plan;
  const refreshError = Boolean(repair.refreshError);
  const needed = Boolean(plan && plan.needed) || refreshError;
  button.classList.toggle("hidden", !needed);
  if (!needed) return;
  if (label) label.textContent = plan?.label || "Setup";
  if (refreshError) {
    button.title = "Setup state could not be refreshed. Open to retry.";
    button.setAttribute(
      "aria-label",
      `${plan?.label || "Setup"} — setup state could not be refreshed; retry refresh`,
    );
    return;
  }
  const actionCount = (plan.actions || []).length;
  button.title = plan.summary
    + (actionCount ? " Open to review fixes." : " Open for guidance.");
  button.setAttribute(
    "aria-label",
    `${plan.label || "Setup"} — ${plan.summary || "review setup issues"}`,
  );
}

function setupRepairServiceForAction(actionId) {
  const action = (state.setupRepair.executedActions || []).find(
    (item) => item.id === actionId,
  );
  if (action?.service) return action.service;
  if (actionId === "start_comfy") return "comfy";
  if (actionId === "start_stable_diffusion_cpp") return "stable_diffusion_cpp";
  if (actionId === "start_llm" || actionId === "llm_setup") return "llm";
  return null;
}

function setupRepairServiceLabel(service) {
  if (service === "comfy") return activeEngineName();
  if (service === "stable_diffusion_cpp") return "stable-diffusion.cpp";
  if (service === "llm") return "LLM";
  return service || "Service";
}

function setupRepairServiceForActionDefinition(action) {
  if (action?.service) return action.service;
  if (action?.id === "start_comfy") return "comfy";
  if (action?.id === "start_stable_diffusion_cpp") return "stable_diffusion_cpp";
  if (action?.id === "start_llm" || action?.id === "llm_setup") return "llm";
  return null;
}

function setupRepairServicesFromActions(actions) {
  const services = new Set();
  for (const action of actions || []) {
    const service = setupRepairServiceForActionDefinition(action);
    if (service) services.add(service);
  }
  return Array.from(services);
}

function setupRepairAwaitedServices(actions, result) {
  const services = new Set();
  for (const action of actions || []) {
    const service = setupRepairServiceForActionDefinition(action);
    if (!service) continue;
    const outcome = (result?.results || []).find(
      (item) => item.id === action.id,
    );
    if (!outcome || outcome.ok) services.add(service);
  }
  return Array.from(services);
}

function setupRepairReadySummary(services) {
  const labels = services.map(setupRepairServiceLabel);
  if (labels.length === 1) return `Repair complete — ${labels[0]} is ready.`;
  return `Repair complete — ${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]} are ready.`;
}

async function settleSetupRepairReadyServices(fresh, services, executedActions) {
  const repair = state.setupRepair;
  let servicesReady = true;
  if (services.length) {
    const snapshot = await refreshSetupRepairServices();
    servicesReady = Boolean(snapshot) && services.every(
      (name) => serviceState(snapshot[name]) === "running",
    );
    repair.healthUnavailable = !snapshot;
  } else {
    repair.healthUnavailable = false;
  }
  if (!servicesReady) {
    repair.waiting = true;
    repair.awaitedServices = services;
    repair.result = {
      ok: true,
      summary: "Waiting for started services to become ready.",
      results: (executedActions || [])
        .filter((action) => setupRepairServiceForActionDefinition(action))
        .map((action) => {
          const service = setupRepairServiceForActionDefinition(action);
          return {
            id: action.id,
            title: action.title || action.id,
            ok: true,
            message: `${setupRepairServiceLabel(service)} is starting.`,
          };
        }),
    };
    renderSetupRepairButton();
    if (setupRepairModalOpen()) {
      renderSetupRepairModal(fresh, repair.result);
    }
    if (repair.pollTimer) clearInterval(repair.pollTimer);
    repair.pollTimer = setInterval(pollSetupRepairProgress, 1500);
    return false;
  }
  const result = {
    ok: true,
    summary: "Kiyora setup is now complete.",
    results: [],
  };
  repair.result = result;
  repair.waiting = false;
  repair.healthUnavailable = false;
  renderSetupRepairButton();
  if (setupRepairModalOpen()) {
    renderSetupRepairModal(fresh, result);
  }
  toast("Kiyora setup is complete.", "ok");
  scheduleSetupRepairClose(1200);
  return true;
}

function renderSetupRepairModal(plan, result = state.setupRepair.result) {
  const repair = state.setupRepair;
  const refreshError = repair.refreshError || "";
  if (!plan && !refreshError) return;
  const displayPlan = plan || {
    label: "Repair",
    summary: "",
    issues: [],
    actions: [],
  };
  const waiting = repair.waiting;
  const serviceSource = repair.services || state.services || {};
  $("#setup-repair-title").textContent = displayPlan.label === "Repair"
    ? "Repair Kiyora"
    : "Set up Kiyora";
  $("#setup-repair-summary").textContent = refreshError
    ? "Could not refresh setup state."
    : waiting
      ? "Repair started — waiting for services to become ready…"
      : (displayPlan.summary || "");
  const engineLine = $("#setup-repair-engine");
  if (engineLine) {
    const engines = displayPlan.engines || {};
    const active = displayPlan.active_engine || displayPlan.engine || "";
    const selected = displayPlan.selected_engine || "";
    const suggested = displayPlan.suggested_engine || "";
    const engineLabel = (id) => (
      (engines[id] || {}).label
      || (id === "stable_diffusion_cpp" ? "stable-diffusion.cpp" : "ComfyUI")
    );
    const parts = [];
    if (active) parts.push(`Active engine: ${engineLabel(active)}`);
    if (selected && selected !== active) {
      parts.push(`Setup engine: ${engineLabel(selected)}`);
    }
    if (suggested && suggested !== selected) {
      parts.push(`Suggested engine: ${engineLabel(suggested)}`);
    }
    const warning = displayPlan.no_default_warning || "";
    engineLine.textContent = parts.join(" · ") + (warning ? ` ${warning}` : "");
    engineLine.classList.toggle("warn", Boolean(warning));
  }
  const issueBox = $("#setup-repair-issues");
  issueBox.replaceChildren();
  const issues = !refreshError && Array.isArray(displayPlan.issues)
    ? displayPlan.issues
    : [];
  if (refreshError) {
    const warning = document.createElement("p");
    warning.className = "tiny muted";
    warning.textContent = "The previous plan may be out of date. Retry refresh to load the current setup state.";
    issueBox.appendChild(warning);
  } else if (!issues.length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent = "No setup issues were detected.";
    issueBox.appendChild(empty);
  }
  if (!refreshError) {
    for (const issue of issues) {
      const card = document.createElement("div");
      card.className = "setup-repair-issue" + (issue.severity === "error" ? " error" : "");
      const head = document.createElement("div");
      head.className = "row wrap";
      const message = document.createElement("strong");
      message.textContent = issue.message || issue.code || "Setup issue";
      const status = document.createElement("span");
      status.className = "tiny muted";
      status.textContent = issue.fixable ? "automatic fix" : "manual step";
      head.append(message, status);
      card.appendChild(head);
      if (issue.remediation) {
        const fix = document.createElement("p");
        fix.className = "tiny muted";
        fix.textContent = issue.remediation;
        card.appendChild(fix);
      }
      issueBox.appendChild(card);
    }
  }
  const actionList = $("#setup-repair-actions");
  actionList.replaceChildren();
  const actions = !refreshError && Array.isArray(displayPlan.actions)
    ? displayPlan.actions
    : [];
  if (refreshError) {
    const empty = document.createElement("li");
    empty.textContent = "Actions are hidden until the current setup state is loaded.";
    actionList.appendChild(empty);
  } else if (!actions.length) {
    const empty = document.createElement("li");
    empty.textContent = "No automatic fix is available. Follow the guidance above, then reopen setup.";
    actionList.appendChild(empty);
  }
  if (!refreshError) {
    for (const action of actions) {
      const item = document.createElement("li");
      const title = document.createElement("strong");
      title.textContent = action.title || action.id || "Setup action";
      item.appendChild(title);
      if (action.description) {
        const description = document.createElement("span");
        description.className = "tiny muted";
        description.textContent = action.description;
        item.appendChild(description);
      }
      const steps = Array.isArray(action.steps) ? action.steps : [];
      if (steps.length) {
        const stepList = document.createElement("ul");
        for (const step of steps) {
          const line = document.createElement("li");
          line.className = "tiny";
          line.textContent = step;
          stepList.appendChild(line);
        }
        item.appendChild(stepList);
      }
      if (action.command_hint) {
        const hint = document.createElement("span");
        hint.className = "tiny faint mono";
        hint.textContent = `Equivalent command: ${action.command_hint}`;
        item.appendChild(hint);
      }
      actionList.appendChild(item);
    }
  }
  $("#setup-repair-note").textContent = waiting
    ? "Kiyora is waiting for the started services to report ready."
    : refreshError
      ? `Could not refresh setup state (${refreshError}). Retry refresh to load the current plan.`
      : actions.length
        ? "Nothing runs until you confirm. Kiyora will use its existing setup routines for these steps."
        : "No automatic action is available; apply the manual steps above, then refresh Kiyora.";
  const refreshButton = $("#btn-refresh-setup-repair");
  if (refreshButton) {
    refreshButton.classList.toggle("hidden", !refreshError);
    refreshButton.disabled = repair.executing || repair.loading;
    refreshButton.textContent = repair.loading ? "Refreshing…" : "Retry refresh";
  }
  const runButton = $("#btn-run-setup-repair");
  const cancelButton = $("#btn-cancel-setup-repair");
  if (runButton) {
    runButton.classList.toggle(
      "hidden",
      actions.length === 0 || waiting || Boolean(refreshError),
    );
    runButton.disabled = repair.executing;
    runButton.textContent = repair.executing
      ? "Running…"
      : (displayPlan.confirm_label || "Run setup");
  }
  if (cancelButton) {
    cancelButton.textContent = actions.length && !waiting && !refreshError
      ? "Cancel"
      : "Close";
    cancelButton.disabled = repair.executing;
  }
  const resultBox = $("#setup-repair-result");
  if (resultBox) {
    const showExecution = repair.executing && !result;
    resultBox.replaceChildren();
    resultBox.classList.toggle("hidden", !result && !showExecution);
    resultBox.classList.toggle("error", Boolean(result && !result.ok));
    if (showExecution) {
      const summary = document.createElement("p");
      summary.textContent = "Running setup actions…";
      resultBox.appendChild(summary);
      for (const action of actions) {
        const line = document.createElement("p");
        line.className = "setup-repair-line";
        line.dataset.state = "running";
        line.textContent = `… ${action.title || action.id || "Setup action"}`;
        resultBox.appendChild(line);
      }
    } else if (result) {
      const summary = document.createElement("p");
      summary.textContent = result.summary || (result.ok ? "Setup action completed." : "Setup action failed.");
      resultBox.appendChild(summary);
      for (const item of result.results || []) {
        const line = document.createElement("p");
        line.className = "setup-repair-line";
        let stateTag = item.ok ? "ready" : "error";
        let text = item.ok
          ? (item.message || `${item.title || item.id || "Action"} completed.`)
          : `${item.title || item.id || "Action"}: ${item.message || "failed"}`;
        if (item.ok) {
          const service = setupRepairServiceForAction(item.id);
          if (service) {
            const current = serviceState(serviceSource[service]);
            const label = setupRepairServiceLabel(service);
            if (current === "running") {
              stateTag = "ready";
              text = `${label} is ready.`;
            } else if (waiting && current === "starting") {
              stateTag = "starting";
              text = `${label} is starting…`;
            } else if (waiting) {
              stateTag = "pending";
              text = `${label}: ${item.message || "start requested"}`;
            } else if (current === "error" || current === "stopped") {
              stateTag = "error";
              text = `${label} is not running (${current}).`;
            }
          }
        }
        line.dataset.state = stateTag;
        const icon = stateTag === "error" ? "✕" : stateTag === "ready" ? "✓" : "…";
        line.textContent = `${icon} ${text}`;
        resultBox.appendChild(line);
      }
      if (waiting) {
        const note = document.createElement("p");
        note.className = "tiny muted";
        note.textContent = repair.healthUnavailable
          ? "Stack status unavailable — retrying…"
          : "Waiting for services to become ready…";
        resultBox.appendChild(note);
      }
    }
  }
}

async function openSetupRepairModal() {
  const repair = state.setupRepair;
  if (repair.executing) return;
  clearSetupRepairTimers();
  repair.result = null;
  repair.waiting = false;
  repair.awaitedServices = [];
  if (!repair.conflictPending) {
    repair.executedActions = [];
    repair.conflictServices = [];
  }
  repair.healthUnavailable = false;
  repair.services = null;
  repair.refreshError = null;
  const plan = await refreshSetupRepair({ force: true });
  if (!plan) {
    const error = $("#setup-repair-error");
    if (error) {
      error.textContent = `Could not refresh setup state: ${repair.refreshError || "request failed"}. Retry refresh.`;
      error.classList.remove("hidden");
    }
    renderSetupRepairButton();
    renderSetupRepairModal(repair.plan, null);
    $("#setup-repair-modal").classList.remove("hidden");
    $("#btn-setup-repair")?.setAttribute("aria-expanded", "true");
    const refreshButton = $("#btn-refresh-setup-repair");
    if (refreshButton && !refreshButton.classList.contains("hidden")) refreshButton.focus();
    return;
  }
  if (!plan.needed && !repair.waiting) {
    toast("Kiyora setup looks complete.", "ok");
    return;
  }
  const error = $("#setup-repair-error");
  if (error) {
    error.textContent = "";
    error.classList.add("hidden");
  }
  renderSetupRepairModal(plan);
  $("#setup-repair-modal").classList.remove("hidden");
  $("#btn-setup-repair")?.setAttribute("aria-expanded", "true");
  const runButton = $("#btn-run-setup-repair");
  if (runButton && !runButton.classList.contains("hidden")) runButton.focus();
}

function closeSetupRepairModal() {
  const repair = state.setupRepair;
  if (repair.executing) return;
  clearSetupRepairTimers();
  repair.waiting = false;
  repair.awaitedServices = [];
  repair.healthUnavailable = false;
  repair.services = null;
  $("#setup-repair-modal")?.classList.add("hidden");
  $("#btn-setup-repair")?.setAttribute("aria-expanded", "false");
}

async function retrySetupRepairRefresh() {
  const repair = state.setupRepair;
  if (repair.loading || repair.executing) return false;
  const refreshButton = $("#btn-refresh-setup-repair");
  if (refreshButton) {
    refreshButton.disabled = true;
    refreshButton.textContent = "Refreshing…";
  }
  const plan = await refreshSetupRepair({ force: true });
  const box = $("#setup-repair-error");
  if (!plan) {
    if (box) {
      box.textContent = `Could not refresh setup state: ${repair.refreshError || "request failed"}. Retry refresh.`;
      box.classList.remove("hidden");
    }
    renderSetupRepairButton();
    if (setupRepairModalOpen()) renderSetupRepairModal(repair.plan, repair.result);
    return false;
  }
  if (box) {
    box.textContent = "";
    box.classList.add("hidden");
  }
  renderSetupRepairButton();
  if (setupRepairModalOpen()) renderSetupRepairModal(plan, repair.result);
  return true;
}

function rememberSetupRepairOperations(operations) {
  let changed = false;
  for (const operation of operations || []) {
    if (!operation?.operation_id) continue;
    const kind = operation.kind || "model";
    recordModelOperation({
      kind,
      operation_id: operation.operation_id,
      variant_id: operation.variant_id,
      state: "pending",
      allowed_actions: [],
    }, { bump: true });
    changed = true;
  }
  if (changed) saveModelOperationIds();
}

async function pollSetupRepairProgress() {
  const repair = state.setupRepair;
  if (!repair.waiting || repair.executing) return;
  const snapshot = await refreshSetupRepairServices();
  if (!repair.waiting) return;
  if (!snapshot) {
    repair.healthUnavailable = true;
    if (setupRepairModalOpen()) {
      renderSetupRepairModal(repair.plan, repair.result);
    }
    return;
  }
  repair.healthUnavailable = false;
  const services = repair.awaitedServices || [];
  const states = services.map(
    (name) => serviceState(snapshot[name]),
  );
  const failed = services.filter(
    (_name, index) => ["error", "stopped"].includes(states[index]),
  );
  if (failed.length) {
    repair.waiting = false;
    if (repair.pollTimer) {
      clearInterval(repair.pollTimer);
      repair.pollTimer = null;
    }
    repair.result = {
      ...(repair.result || {}),
      ok: false,
      summary: `Repair could not start ${failed.map(setupRepairServiceLabel).join(" and ")}.`,
    };
    const fresh = await refreshSetupRepair({ force: true });
    const box = $("#setup-repair-error");
    if (fresh && box) {
      box.textContent = "";
      box.classList.add("hidden");
    } else if (!fresh && box) {
      box.textContent = `Could not refresh the setup state: ${repair.refreshError || "request failed"}. Retry refresh.`;
      box.classList.remove("hidden");
    }
    renderSetupRepairButton();
    if (setupRepairModalOpen()) {
      renderSetupRepairModal(fresh || repair.plan, repair.result);
    }
    toast(
      fresh
        ? repair.result.summary
        : `${repair.result.summary} Could not refresh setup state.`,
      "error",
    );
    return;
  }
  if (services.length && states.every((state) => state === "running")) {
    repair.waiting = false;
    if (repair.pollTimer) {
      clearInterval(repair.pollTimer);
      repair.pollTimer = null;
    }
    repair.result = {
      ...(repair.result || {}),
      ok: true,
      summary: setupRepairReadySummary(services),
    };
    renderSetupRepairButton();
    if (setupRepairModalOpen()) {
      renderSetupRepairModal(repair.plan, repair.result);
    }
    toast(repair.result.summary, "ok");
    scheduleSetupRepairClose();
    return;
  }
  if (setupRepairModalOpen()) {
    renderSetupRepairModal(repair.plan, repair.result);
  }
}

async function runSetupRepair() {
  const repair = state.setupRepair;
  const plan = repair.plan;
  if (!plan || !(plan.actions || []).length || repair.executing) return;
  const executedActions = Array.isArray(plan.actions) ? [...plan.actions] : [];
  clearSetupRepairTimers();
  repair.executing = true;
  repair.waiting = false;
  repair.awaitedServices = [];
  repair.executedActions = executedActions;
  repair.result = null;
  repair.healthUnavailable = false;
  repair.services = null;
  repair.refreshError = null;
  repair.conflictPending = false;
  repair.conflictServices = [];
  let outcome = null;
  const error = $("#setup-repair-error");
  if (error) {
    error.textContent = "";
    error.classList.add("hidden");
  }
  renderSetupRepairModal(plan);
  try {
    const result = await api("/api/setup/repair", {
      method: "POST",
      json: {
        confirmed: true,
        plan_token: plan.token,
      },
    });
    outcome = result;
    repair.plan = result.plan || null;
    repair.checkedAt = Date.now();
    repair.result = result;
    const operations = [];
    for (const item of result.results || []) {
      operations.push(...(item.operations || []));
    }
    rememberSetupRepairOperations(operations);
    repair.executing = false;
    renderSetupRepairButton();
    if (result.ok && operations.length) {
      closeSetupRepairModal();
      toast(result.summary || "Kiyora setup started.", "ok");
      await Promise.all([checkHealth(), loadProfiles()]);
      openSettings("models");
      return;
    }
    const awaited = result.ok
      ? setupRepairAwaitedServices(executedActions, result)
      : [];
    if (result.ok && awaited.length) {
      repair.waiting = true;
      repair.awaitedServices = awaited;
      renderSetupRepairButton();
      if (setupRepairModalOpen()) {
        renderSetupRepairModal(repair.plan || plan, result);
      }
      repair.pollTimer = setInterval(pollSetupRepairProgress, 1500);
      await pollSetupRepairProgress();
      return;
    }
    if (result.ok) {
      closeSetupRepairModal();
      toast(result.summary || "Kiyora setup complete.", "ok");
      await Promise.all([checkHealth(), loadProfiles()]);
      return;
    }
    if (setupRepairModalOpen()) {
      renderSetupRepairModal(repair.plan || plan, result);
    }
    toast(result.summary || "Setup action failed.", "error");
  } catch (error) {
    repair.executing = false;
    if (apiErrorCode(error, "SETUP_REPAIR_PLAN_CHANGED")) {
      const services = setupRepairServicesFromActions(executedActions);
      const fresh = await refreshSetupRepair({ force: true });
      if (!fresh) {
        repair.result = null;
        repair.waiting = false;
        repair.conflictPending = true;
        repair.conflictServices = services;
        const box = $("#setup-repair-error");
        if (box) {
          box.textContent = "The setup state changed while starting, but the refreshed plan could not be loaded: "
            + `${repair.refreshError || "request failed"}. Retry refresh.`;
          box.classList.remove("hidden");
        }
        renderSetupRepairButton();
        if (setupRepairModalOpen()) renderSetupRepairModal(repair.plan, null);
        toast("Could not refresh the setup plan. Retry refresh.", "error");
        return;
      }
      repair.conflictPending = false;
      repair.conflictServices = [];
      if (!fresh.needed) {
        await settleSetupRepairReadyServices(fresh, services, executedActions);
      } else {
        repair.result = null;
        const box = $("#setup-repair-error");
        if (box) {
          box.textContent = "The setup state changed while starting. "
            + "The plan below has been refreshed — review and run the "
            + "available actions again.";
          box.classList.remove("hidden");
        }
        renderSetupRepairButton();
        if (setupRepairModalOpen()) renderSetupRepairModal(fresh);
      }

    } else {
      const box = $("#setup-repair-error");
      if (box) {
        box.textContent = error.message;
        box.classList.remove("hidden");
      }
      toast("Setup failed: " + error.message, "error");
    }
  } finally {
    repair.executing = false;
    renderSetupRepairButton();
    if (setupRepairModalOpen() && !repair.waiting) {
      renderSetupRepairModal(
        repair.plan || plan,
        repair.result || outcome,
      );
    }
  }
}

function modelVariant(variantId) {
  return (state.modelManager.catalog?.variants || []).find(
    (item) => item.variant_id === variantId,
  ) || null;
}

function renderModelOperations() {
  const box = $("#model-operation-list");
  if (!box) return;
  box.replaceChildren();
  box.classList.toggle("hidden", state.modelManager.operations.size === 0);
  for (const operation of state.modelManager.operations.values()) {
    const card = document.createElement("div");
    card.className = "model-operation";
    const head = document.createElement("div");
    head.className = "model-operation-head";
    const title = document.createElement("strong");
    title.textContent = operation.kind === "llm_setup"
      ? "Local Qwen setup"
      : operation.variant_id || operation.operation_id;
    const stateLabel = document.createElement("span");
    stateLabel.className = "state";
    stateLabel.textContent = operation.state || "pending";
    head.append(title, stateLabel);
    const detail = document.createElement("p");
    detail.className = "tiny muted";
    const progress = operation.action === "verify"
      ? "Checking installed files…"
      : operation.bytes_total
        ? `${formatBytes(operation.bytes_done)} / ${formatBytes(operation.bytes_total)}`
        : "Waiting for I/O.";
    detail.textContent = operation.error?.message || progress;
    const actions = document.createElement("div");
    actions.className = "row wrap";
    const controlActive = state.modelManager.activeControls.has(
      operation.operation_id,
    );
    for (const action of operation.allowed_actions || []) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "ghost small";
      button.textContent = action[0].toUpperCase() + action.slice(1);
      button.disabled = controlActive;
      if (controlActive) button.title = "Operation in progress";
      button.setAttribute(
        "aria-label",
        `${button.textContent} ${operation.variant_id || operation.operation_id}`,
      );
      button.addEventListener("click", () => controlModelOperation(
        operation.operation_id,
        action,
      ));
      actions.appendChild(button);
    }
    if (
      operation.kind !== "llm_setup"
      && operation.state === "failed"
      && operation.action === "install"
      && apiErrorCode(operation.error || {}, "DESTINATION_CONFLICT")
    ) {
      const repair = document.createElement("button");
      repair.type = "button";
      repair.className = "ghost small";
      repair.textContent = "Repair";
      const variant = modelVariant(operation.variant_id);
      const unsupportedAction = Boolean(variant && !variant.selectable);
      repair.disabled = unsupportedAction || controlActive;
      if (unsupportedAction) repair.title = "Unsupported on this machine";
      else if (controlActive) repair.title = "Operation in progress";
      repair.setAttribute(
        "aria-label",
        `Repair ${operation.variant_id || operation.operation_id}`,
      );
      repair.addEventListener("click", () => createModelOperation(
        operation,
        "repair",
      ));
      actions.appendChild(repair);
    }
    if (operation.state === "ready") {
      const variant = modelVariant(operation.variant_id);
      for (const action of ["verify", "repair"]) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ghost small";
        button.textContent = action[0].toUpperCase() + action.slice(1);
        const unsupportedAction = (
          action === "repair" && variant && !variant.selectable
        );
        button.disabled = Boolean(unsupportedAction) || controlActive;
        if (unsupportedAction) button.title = "Unsupported on this machine";
        else if (controlActive) button.title = "Operation in progress";
        button.setAttribute(
          "aria-label",
          `${button.textContent} ${operation.variant_id}`,
        );
        button.addEventListener("click", () => createModelOperation(
          operation,
          action,
        ));
        actions.appendChild(button);
      }
    }
    const refresh = document.createElement("button");
    refresh.type = "button";
    refresh.className = "ghost small";
    refresh.textContent = "Refresh status";
    refresh.setAttribute(
      "aria-label",
      `Refresh status for ${operation.variant_id || operation.operation_id}`,
    );
    refresh.addEventListener("click", () => refreshModelOperation(
      operation.operation_id,
    ));
    actions.appendChild(refresh);
    card.append(head, detail, actions);
    if (operation.state === "failed") {
      const askRow = document.createElement("div");
      askRow.className = "row wrap model-operation-ask";
      const ask = document.createElement("button");
      ask.type = "button";
      ask.className = "ghost small";
      ask.textContent = "Ask Kira";
      ask.setAttribute(
        "aria-label",
        `Ask Kira about ${operation.variant_id || operation.operation_id}`,
      );
      ask.addEventListener("click", () => askKiraWithContext({
        profileId: operation.variant_id || operation.operation_id,
        operationId: operation.operation_id || "",
        modelsRoot: customModelsRootPath(),
        operationError: [
          operation.error?.code,
          operation.error?.message,
        ].filter(Boolean).join(": ") || operation.state,
        question: "Why did this model operation fail, and what should I do next?",
      }));
      askRow.appendChild(ask);
      card.appendChild(askRow);
    }
    box.appendChild(card);
  }
  syncModelOperationPolling();
}

const MODEL_ACTIVE_STATES = new Set([
  "pending",
  "downloading",
  "verifying",
  "running",
]);

function modelOperationsActive() {
  return Array.from(state.modelManager.operations.values()).some(
    (operation) => MODEL_ACTIVE_STATES.has(operation.state),
  );
}

function stopModelOperationPolling() {
  if (state.modelManager.pollTimer) {
    clearInterval(state.modelManager.pollTimer);
    state.modelManager.pollTimer = null;
  }
}

function syncModelOperationPolling() {
  if (!modelOperationsActive()) {
    stopModelOperationPolling();
    return;
  }
  if (!state.modelManager.pollTimer) {
    state.modelManager.pollTimer = setInterval(pollModelOperations, 1200);
  }
}

async function pollModelOperations() {
  if (!modelOperationsActive()) {
    stopModelOperationPolling();
    return;
  }
  if (state.modelManager.polling) return;
  state.modelManager.polling = true;
  let profilesChanged = false;
  let catalogChanged = false;
  let refreshCatalog = false;
  try {
    for (const [operationId, existing] of Array.from(
      state.modelManager.operations.entries(),
    )) {
      if (!MODEL_ACTIVE_STATES.has(existing.state)) continue;
      const version = modelOperationVersion(operationId);
      try {
        const operation = await api(
          existing?.kind === "llm_setup"
            ? `/api/setup/llm/operations/${encodeURIComponent(operationId)}`
            : `/api/models/operations/${encodeURIComponent(operationId)}`,
        );
        if (modelOperationVersion(operationId) !== version) continue;
        const current = state.modelManager.operations.get(operationId);
        if (!current || !MODEL_ACTIVE_STATES.has(current.state)) continue;
        const previousState = current.state;
        recordModelOperation(operation);
        if (operation.state !== previousState) {
          if (operation.state === "ready") {
            profilesChanged = true;
            catalogChanged = true;
          } else if (
            operation.state === "failed"
            || operation.state === "cancelled"
          ) {
            refreshCatalog = true;
          }
        }
      } catch (error) {
        if (modelOperationVersion(operationId) !== version) continue;
        if (apiErrorCode(error, "OPERATION_NOT_FOUND")) {
          state.modelManager.operations.delete(operationId);
          state.modelManager.rememberedOperations.delete(operationId);
          saveModelOperationIds();
        }
      }
    }
    if (refreshCatalog) {
      await refreshModelCatalogState();
      catalogChanged = true;
    }
    if (catalogChanged) renderModelSetup();
    renderModelOperations();
    if (profilesChanged) await refreshModelProfiles();
  } finally {
    state.modelManager.polling = false;
  }
}

async function refreshModelProfiles() {
  try {
    await loadProfiles();
  } catch (error) {
    console.warn("profile refresh after model change failed", error);
  }
}

async function refreshModelOperation(operationId) {
  const version = bumpModelOperationVersion(operationId);
  try {
    const existing = state.modelManager.operations.get(operationId);
    const operation = await api(
      existing?.kind === "llm_setup"
        ? `/api/setup/llm/operations/${encodeURIComponent(operationId)}`
        : `/api/models/operations/${encodeURIComponent(operationId)}`
    );
    if (modelOperationVersion(operationId) !== version) return;
    const previousState = existing?.state;
    recordModelOperation(operation);
    saveModelOperationIds();
    const ready = operation.state === "ready";
    const refreshCatalog = ready
      || (
        previousState !== operation.state
        && (operation.state === "failed" || operation.state === "cancelled")
      );
    if (refreshCatalog) {
      await refreshModelCatalogState();
      renderModelSetup();
    }
    renderModelOperations();
    if (ready) await refreshModelProfiles();
  } catch (error) {
    if (modelOperationVersion(operationId) !== version) return;
    if (apiErrorCode(error, "OPERATION_NOT_FOUND")) {
      state.modelManager.operations.delete(operationId);
      state.modelManager.rememberedOperations.delete(operationId);
      saveModelOperationIds();
      renderModelOperations();
      modelError("That remembered operation expired. Use the model row to verify or repair.");
    } else {
      modelError(`Could not refresh operation: ${error.message}`);
    }
  }
}

async function controlModelOperation(operationId, action) {
  if (state.modelManager.activeControls.has(operationId)) return;
  modelError("");
  const version = bumpModelOperationVersion(operationId);
  state.modelManager.activeControls.set(operationId, version);
  renderModelOperations();
  try {
    const existing = state.modelManager.operations.get(operationId);
    const operation = await api(
      existing?.kind === "llm_setup"
        ? `/api/setup/llm/operations/${encodeURIComponent(operationId)}/${action}`
        : `/api/models/operations/${encodeURIComponent(operationId)}/${action}`,
      { method: "POST" },
    );
    if (state.modelManager.activeControls.get(operationId) !== version) return;
    state.modelManager.activeControls.delete(operationId);
    bumpModelOperationVersion(operationId);
    recordModelOperation(operation);
    saveModelOperationIds();
    const ready = operation.state === "ready";
    if (
      ready
      || operation.state === "failed"
      || operation.state === "cancelled"
    ) {
      await refreshModelCatalogState();
      renderModelSetup();
    }
    renderModelOperations();
    if (ready) await refreshModelProfiles();
  } catch (error) {
    if (state.modelManager.activeControls.get(operationId) !== version) return;
    state.modelManager.activeControls.delete(operationId);
    if (apiErrorCode(error, "OPERATION_NOT_FOUND")) {
      state.modelManager.operations.delete(operationId);
      state.modelManager.rememberedOperations.delete(operationId);
      saveModelOperationIds();
      renderModelOperations();
      modelError("That remembered operation expired. Refresh the model row and retry.");
    } else {
      renderModelOperations();
      modelError(error.message);
    }
  }
}

async function createModelOperation(operation, action, options = {}) {
  modelError("");
  try {
    const created = await api("/api/models/operations", {
      method: "POST",
      json: {
        action,
        bundle_id: operation.bundle_id,
        variant_id: operation.variant_id,
        override_exceeds_specs: action === "install"
          && Boolean(options.overrideExceedsSpecs || $("#model-over-spec")?.checked),
      },
    });
    recordModelOperation(created, { bump: true });
    saveModelOperationIds();
    renderModelOperations();
  } catch (error) {
    if (
      action === "install"
      && (
        apiErrorCode(error, "SETUP_REVIEW_REQUIRED")
        || apiErrorCode(error, "RENDERER_NOT_READY")
      )
    ) {
      const variant = modelVariant(operation.variant_id);
      if (variant) {
        selectVariantForSetup(variant);
        await reviewModelSetup();
        if (state.modelManager.preview) {
          modelError(
            `${error.message} Review and confirm the resolved selection below.`,
          );
        }
        return;
      }
    }
    modelError(error.message);
  }
}

/* ---------- Local engines ---------- */

function engineInfo(engineId) {
  const engines = state.engines.data?.engines || {};
  return engines[engineId] || {};
}

function engineChoiceLabel(engineId) {
  return engineInfo(engineId).label || (engineId === "stable_diffusion_cpp"
    ? "stable-diffusion.cpp"
    : "ComfyUI");
}

function renderEngines() {
  const box = $("#engine-cards");
  if (!box) return;
  const data = state.engines.data;
  const warning = $("#engine-no-default-warning");
  const suggestedEl = $("#engine-suggested");
  const err = state.engines.error || "";
  if (suggestedEl) {
    if (data) {
      const suggested = data.suggested || data.default_engine;
      const active = data.active_engine || data.engine || "";
      const parts = [];
      parts.push(
        suggested
          ? `Suggested engine: ${engineChoiceLabel(suggested)}`
          : "Suggested engine: none",
      );
      if (active) parts.push(`Active engine: ${engineChoiceLabel(active)}`);
      suggestedEl.textContent = state.engines.loading
        ? "Checking local engines…"
        : parts.join(" · ");
    } else {
      suggestedEl.textContent = state.engines.loading
        ? "Checking local engines…"
        : err;
    }
  }
  if (warning) {
    const text = data?.no_default_warning || data?.warning || "";
    warning.textContent = text;
    warning.classList.toggle("hidden", !text);
  }
  box.replaceChildren();
  if (!data) {
    if (state.engines.loading) {
      box.appendChild(customModelsEl("p", "tiny muted", "Checking engines…"));
    }
    return;
  }
  const entries = Object.entries(data.engines || {});
  for (const [engineId, info] of entries) {
    const card = customModelsEl("div", "engine-card");
    card.id = `engine-card-${engineId}`;
    card.dataset.engine = engineId;
    const head = customModelsEl("div", "engine-card-head");
    const nameWrap = customModelsEl("label", "engine-card-name");
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "engine-choice";
    radio.value = engineId;
    radio.checked = info.active === true || info.id === (state.engines.data?.active_engine || "");
    radio.disabled = info.selectable === false || state.engines.busy;
    radio.setAttribute("aria-label", `Use ${info.label || engineId}`);
    radio.addEventListener("change", () => selectEngine(engineId));
    nameWrap.append(radio, customModelsEl("strong", "", info.label || engineId));
    head.appendChild(nameWrap);
    const badge = customModelsEl(
      "span",
      "engine-badge verdict-" + String(info.verdict || "unknown"),
      info.fit_label || info.verdict || "Unknown",
    );
    head.appendChild(badge);
    const tooltipId = `engine-tooltip-${engineId}`;
    const tooltipWrap = customModelsEl("span", "engine-tooltip-wrap");
    const infoButton = customModelsEl("button", "engine-info", "i");
    infoButton.type = "button";
    infoButton.setAttribute("aria-label", `About ${info.label || engineId}`);
    infoButton.setAttribute("aria-describedby", tooltipId);
    const tooltip = customModelsEl(
      "span",
      "engine-tooltip",
      info.tooltip || "",
    );
    tooltip.id = tooltipId;
    tooltip.setAttribute("role", "tooltip");
    tooltipWrap.append(infoButton, tooltip);
    head.appendChild(tooltipWrap);
    card.appendChild(head);
    const detected = info.detected || {};
    const detectedParts = [];
    if (detected.os) detectedParts.push(`${detected.os}${detected.os_version ? " " + detected.os_version : ""} / ${detected.arch || "unknown"}`);
    if (detected.unified_memory_total_mib) {
      detectedParts.push(`${detected.unified_memory_total_mib} MiB unified`);
    } else if (detected.ram_total_mib) {
      detectedParts.push(`${detected.ram_total_mib} MiB RAM`);
    }
    if (detected.runtime) detectedParts.push(detected.runtime);
    if (detectedParts.length) {
      card.appendChild(customModelsEl("p", "tiny muted", "Detected: " + detectedParts.join(" · ")));
    }
    const reasons = (info.reasons || []).filter((reason) => reason && (reason.message || reason.code));
    if (reasons.length) {
      const list = customModelsEl("ul", "engine-reasons");
      for (const reason of reasons) {
        const item = customModelsEl("li", "tiny", reason.message || reason.code);
        list.appendChild(item);
      }
      card.appendChild(list);
    }
    const requirements = info.requirements?.rows || [];
    if (requirements.length) {
      const table = customModelsEl("dl", "engine-requirements");
      for (const row of requirements) {
        const term = customModelsEl("dt", "micro", row.label || row.id || "");
        const detail = customModelsEl("dd", "tiny");
        const bits = [`minimum ${row.minimum || "unknown"}`];
        if (row.comfortable) bits.push(`comfortable ${row.comfortable}`);
        if (row.detected !== undefined && row.detected !== null) {
          bits.push(`detected ${row.detected}`);
        }
        detail.textContent = bits.join(" · ");
        table.append(term, detail);
      }
      card.appendChild(table);
    }
    if (info.requires_override) {
      const overrideWrap = customModelsEl("label", "check engine-override");
      const override = document.createElement("input");
      override.type = "checkbox";
      override.id = `engine-override-${engineId}`;
      const overrideText = customModelsEl(
        "span",
        "",
        info.override_acknowledgment
          || "I understand this selection exceeds or could not be verified against detected specs",
      );
      overrideWrap.append(override, overrideText);
      card.appendChild(overrideWrap);
    }
    box.appendChild(card);
  }
}

async function loadEngines() {
  state.engines.loading = true;
  state.engines.error = "";
  renderEngines();
  try {
    state.engines.data = await api("/api/engines");
  } catch (error) {
    state.engines.error = error.message || "Could not load local engines.";
  } finally {
    state.engines.loading = false;
    renderEngines();
  }
  return state.engines.data;
}

// The recommended starter depends on the engine, so drop the old preselection.
async function reloadModelRecommendation() {
  state.modelManager.selected.clear();
  state.modelManager.selectionInitialized = false;
  await loadModels();
}

async function selectEngine(engineId) {
  const info = engineInfo(engineId);
  if (!info || info.selectable === false) return;
  if (info.requires_override) {
    const checkbox = $(`#engine-override-${engineId}`);
    if (!checkbox?.checked) {
      toast("Review the requirements and tick the acknowledgment first.", "warn");
      renderEngines();
      return;
    }
  }
  state.engines.busy = true;
  renderEngines();
  try {
    await api("/api/settings", {
      method: "PUT",
      json: { engine: engineId },
    });
    state.engines.busy = false;
    await loadEngines();
    await loadProfiles();
    await checkHealth();
    await reloadModelRecommendation();
    toast(`${engineChoiceLabel(engineId)} selected.`, "ok");
  } catch (error) {
    state.engines.busy = false;
    state.engines.error = error.message;
    renderEngines();
  }
}

async function probeEnginePath() {
  const statusEl = $("#engine-probe-status");
  const errorEl = $("#engine-probe-error");
  const useButton = $("#btn-engine-use");
  const engineId = $("#engine-probe-select")?.value || "stable_diffusion_cpp";
  const path = ($("#engine-path")?.value || "").trim();
  if (statusEl) statusEl.textContent = "";
  if (errorEl) {
    errorEl.textContent = "";
    errorEl.classList.add("hidden");
  }
  state.engines.probeResult = null;
  state.engines.checkedPath = "";
  state.engines.checkedEngine = "";
  if (useButton) useButton.classList.add("hidden");
  if (!path) {
    if (errorEl) {
      errorEl.textContent = "Enter a binary or install directory path first.";
      errorEl.classList.remove("hidden");
    }
    return;
  }
  state.engines.busy = true;
  renderEngines();
  try {
    const result = await api("/api/engines/probe", {
      method: "POST",
      json: { engine: engineId, path, confirmed: true },
    });
    state.engines.probeResult = result;
    state.engines.checkedPath = result.ok === true ? (result.path || path) : "";
    state.engines.checkedEngine = result.ok === true ? engineId : "";
    if (statusEl) {
      const parts = [
        result.ok ? "Probe passed" : "Probe needs review",
        result.version ? `version ${result.version}` : "",
        result.backend ? `backend ${result.backend}` : "",
        result.contract_compatible === false ? "contract incompatible" : "",
      ].filter(Boolean);
      statusEl.textContent = parts.join(" · ");
    }
    if (useButton) {
      if (result.ok === true) useButton.classList.remove("hidden");
      else useButton.classList.add("hidden");
    }
    const errors = Array.isArray(result.errors) ? result.errors : [];
    if (errors.length && errorEl) {
      errorEl.textContent = errors.map((item) => item.message || item.code).join("; ");
      errorEl.classList.remove("hidden");
    }
  } catch (error) {
    state.engines.error = "";
    if (errorEl) {
      errorEl.textContent = error.message || "The engine probe failed.";
      errorEl.classList.remove("hidden");
    }
  } finally {
    state.engines.busy = false;
    renderEngines();
  }
}

async function useCheckedEnginePath() {
  const engineId = state.engines.checkedEngine;
  const path = state.engines.checkedPath;
  if (!engineId || !path) return;
  state.engines.busy = true;
  renderEngines();
  try {
    const result = state.engines.probeResult || {};
    await api("/api/settings", {
      method: "PUT",
      json: {
        engine: engineId,
        engine_path: path,
        ...(result.backend ? { engine_backend: result.backend } : {}),
      },
    });
    const useButton = $("#btn-engine-use");
    if (useButton) useButton.classList.add("hidden");
    state.engines.busy = false;
    await loadEngines();
    await loadProfiles();
    await checkHealth();
    await reloadModelRecommendation();
    toast(`${engineChoiceLabel(engineId)} will use the checked path.`, "ok");
  } catch (error) {
    state.engines.busy = false;
    const errorEl = $("#engine-probe-error");
    if (errorEl) {
      errorEl.textContent = error.message;
      errorEl.classList.remove("hidden");
    }
    renderEngines();
  }
}

/* ---------- Custom models (read-only onboarding) ---------- */

function customModelsRootPath() {
  return state.customModels.inventory?.models_root?.path || "";
}

function customModelsEl(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function customModelsButton(label, onClick, className = "ghost small") {
  const button = customModelsEl("button", className, label);
  button.type = "button";
  button.addEventListener("click", onClick);
  return button;
}

async function writeClipboardText(text) {
  try {
    if (
      navigator.clipboard
      && typeof navigator.clipboard.writeText === "function"
    ) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (error) {
    // Fall back to the selection-based copy path below.
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    if (area.style) {
      area.style.position = "fixed";
      area.style.top = "-1000px";
    }
    document.body.appendChild(area);
    if (typeof area.select === "function") area.select();
    const ok = typeof document.execCommand === "function"
      ? document.execCommand("copy")
      : false;
    if (typeof area.remove === "function") area.remove();
    return Boolean(ok);
  } catch (error) {
    return false;
  }
}

async function copyCustomModelsText(text, successMessage) {
  if (!text) {
    toast("Nothing to copy yet.", "warn");
    return false;
  }
  const ok = await writeClipboardText(text);
  toast(
    ok ? successMessage : "Copy failed; select the text and copy manually.",
    ok ? "ok" : "error",
  );
  return ok;
}

function renderCustomModelsFolders(inventory) {
  const box = $("#custom-models-folders");
  if (!box) return;
  box.replaceChildren();
  const folders = Array.isArray(inventory?.folders) ? inventory.folders : [];
  if (!folders.length) {
    box.appendChild(customModelsEl(
      "p",
      "tiny muted",
      inventory
        ? "No model folders reported yet."
        : state.customModels.loading ? "Loading folders…" : "Refresh inventory to list model folders.",
    ));
    return;
  }
  for (const folder of folders) {
    const row = customModelsEl("div", "custom-models-folder");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl(
      "code",
      "custom-models-folder-name",
      folder.name || folder.path || "folder",
    ));
    const authority = folder.authority || "unknown";
    const verified = authority === "verified_local";
    const badge = customModelsEl(
      "span",
      "custom-models-badge" + (verified ? "" : " warn"),
      verified ? "verified local" : "reported · unverified",
    );
    badge.title = verified
      ? "Verified local folder under the models root"
      : "ComfyUI-reported folder; display context only, not a write target";
    head.appendChild(badge);
    row.appendChild(head);
    const details = [];
    if (folder.path) details.push(folder.path);
    if (Array.isArray(folder.sources) && folder.sources.length) {
      details.push("sources: " + folder.sources.join(", "));
    }
    if (folder.exists === false) details.push("missing");
    else if (folder.exists === null || folder.exists === undefined) details.push("status unknown");
    if (folder.writable === false) details.push("not writable");
    if (folder.file_count !== undefined && folder.file_count !== null) {
      const count = Number(folder.file_count) || 0;
      details.push(`${count} file${count === 1 ? "" : "s"}`);
    }
    if (folder.truncated) details.push("truncated");
    row.appendChild(customModelsEl("p", "tiny muted", details.join(" · ")));
    if (!verified && (folder.sources || []).includes("reported")) {
      row.appendChild(customModelsEl(
        "p",
        "tiny muted",
        "Reported by ComfyUI — shown for context only.",
      ));
    }
    box.appendChild(row);
  }
}

function renderCustomModelsWarnings(inventory) {
  const wrap = $("#custom-models-warnings-wrap");
  const box = $("#custom-models-warnings");
  if (!wrap || !box) return;
  const warnings = Array.isArray(inventory?.warnings) ? inventory.warnings : [];
  box.replaceChildren();
  wrap.classList.toggle("hidden", !warnings.length);
  for (const warning of warnings) {
    const row = customModelsEl("div", "custom-models-warning");
    const body = customModelsEl("div", "custom-models-warning-text");
    body.appendChild(customModelsEl("strong", "", warning.code || "warning"));
    if (warning.message) {
      body.appendChild(customModelsEl("span", "", " " + warning.message));
    }
    if (warning.path) {
      body.appendChild(customModelsEl("code", "custom-models-inline-path", warning.path));
    }
    row.appendChild(body);
    const code = warning.code || "warning";
    row.appendChild(customModelsButton("Ask Kira", () => askKiraWithContext({
      modelsRoot: customModelsRootPath(),
      warnings: [
        `${code}: ${warning.message || ""}${warning.path ? ` (${warning.path})` : ""}`,
      ],
      question: "What should I do about this model folder warning?",
    })));
    box.appendChild(row);
  }
}

function renderCustomModelsMissing(inventory) {
  const wrap = $("#custom-models-missing-wrap");
  const box = $("#custom-models-missing");
  if (!wrap || !box) return;
  const profiles = (Array.isArray(inventory?.profiles) ? inventory.profiles : [])
    .filter((profile) => (
      (Array.isArray(profile.missing_models) && profile.missing_models.length > 0)
      || profile.available === false
    ));
  box.replaceChildren();
  wrap.classList.toggle("hidden", !profiles.length);
  if (!profiles.length) return;
  for (const profile of profiles) {
    const missing = Array.isArray(profile.missing_models)
      ? profile.missing_models.filter(Boolean)
      : [];
    const row = customModelsEl("div", "custom-models-missing-row");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl(
      "strong",
      "",
      profile.name && profile.name !== profile.id
        ? `${profile.name} (${profile.id})`
        : profile.id || "profile",
    ));
    if (profile.kind) {
      head.appendChild(customModelsEl("span", "custom-models-badge", profile.kind));
    }
    row.appendChild(head);
    if (missing.length) {
      const list = customModelsEl("ul", "missing-model-list");
      for (const path of missing) {
        const item = document.createElement("li");
        item.appendChild(customModelsEl("code", "custom-models-missing-file", path));
        list.appendChild(item);
      }
      row.appendChild(list);
    } else {
      row.appendChild(customModelsEl("p", "tiny muted", "Unavailable; no missing paths reported."));
    }
    row.appendChild(customModelsButton("Ask Kira", () => askKiraWithContext({
      profileId: profile.id || "",
      missingModels: missing,
      modelsRoot: customModelsRootPath(),
      question: `Why is the profile "${profile.id || profile.name || "selected"}" unavailable, and where should these model files go?`,
    })));
    box.appendChild(row);
  }
}

function renderCustomModelsInventoryFiles(inventory) {
  const box = $("#custom-models-inventory");
  const summary = $("#custom-models-inventory-summary");
  if (!box) return;
  const files = Array.isArray(inventory?.files) ? inventory.files : [];
  const capped = Boolean(inventory?.limits?.truncated);
  const pagination = inventory?.pagination;
  if (summary) {
    if (!inventory) {
      summary.textContent = "";
    } else if (inventory.full_listing && pagination?.complete) {
      summary.textContent = `${pagination.total_files ?? files.length} files`;
    } else if (inventory.full_listing) {
      summary.textContent = `${files.length} files loaded…`;
    } else {
      summary.textContent = `${files.length}${capped ? " shown; scan capped" : ""}`;
    }
  }
  box.replaceChildren();
  if (!inventory) {
    box.appendChild(customModelsEl(
      "p",
      "tiny muted",
      state.customModels.loading ? "Loading model files…" : "No inventory loaded yet.",
    ));
    return;
  }
  if (!files.length) {
    box.appendChild(customModelsEl("p", "tiny muted", "No model files found under the models root yet."));
    return;
  }
  for (const file of files) {
    const row = customModelsEl("div", "custom-models-file");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl(
      "code",
      "custom-models-file-name",
      file.relative_path || [file.folder, file.name].filter(Boolean).join("/") || "file",
    ));
    const badges = customModelsEl("span", "custom-models-file-badges");
    if (file.orphan) badges.appendChild(customModelsEl("span", "custom-models-badge warn", "orphan"));
    if (file.partial) badges.appendChild(customModelsEl("span", "custom-models-badge warn", "partial"));
    if (file.broken_symlink) badges.appendChild(customModelsEl("span", "custom-models-badge warn", "broken symlink"));
    if (file.shadowed) badges.appendChild(customModelsEl("span", "custom-models-badge warn", "shadowed"));
    else if (file.visibility === "unresolved_shadow_risk") {
      badges.appendChild(customModelsEl("span", "custom-models-badge warn", "shadow risk"));
    } else if (file.visibility === "not_visible") {
      badges.appendChild(customModelsEl("span", "custom-models-badge warn", "not visible"));
    } else if (file.visibility === "effective") {
      badges.appendChild(customModelsEl("span", "custom-models-badge", "effective"));
    }
    if (badges.children.length) head.appendChild(badges);
    row.appendChild(head);
    const details = [];
    if (file.size_bytes !== undefined && file.size_bytes !== null) {
      details.push(formatBytes(file.size_bytes));
    }
    if (Array.isArray(file.referenced_by) && file.referenced_by.length) {
      details.push("referenced by " + file.referenced_by.join(", "));
    } else if (!file.orphan) {
      details.push("not referenced by a profile");
    }
    if (file.origin) details.push(`source: ${file.origin}`);
    if (file.path) details.push(file.path);
    row.appendChild(customModelsEl("p", "tiny muted", details.join(" · ")));
    box.appendChild(row);
  }
}

function renderCustomModelsNearMisses(inventory) {
  const wrap = $("#custom-models-near-misses-wrap");
  const box = $("#custom-models-near-misses");
  if (!wrap || !box) return;
  const entries = Array.isArray(inventory?.near_misses) ? inventory.near_misses : [];
  box.replaceChildren();
  wrap.classList.toggle("hidden", !entries.length);
  for (const entry of entries) {
    const row = customModelsEl("div", "custom-models-near-miss");
    const text = customModelsEl("div");
    text.appendChild(customModelsEl("code", "custom-models-inline-path", entry.expected || "expected"));
    if (entry.found) {
      text.appendChild(customModelsEl("span", "", ` found as `));
      text.appendChild(customModelsEl("code", "custom-models-inline-path", entry.found));
    } else {
      text.appendChild(customModelsEl("span", "", " not found"));
    }
    if (entry.reason) text.appendChild(customModelsEl("span", "tiny muted", ` · ${entry.reason}`));
    if (entry.suggestion) text.appendChild(customModelsEl("p", "tiny muted", entry.suggestion));
    row.appendChild(text);
    if (entry.expected) {
      row.appendChild(customModelsButton("Ask Kira", () => askKiraWithContext({
        missingModels: [entry.expected],
        modelsRoot: customModelsRootPath(),
        warnings: [
          `near miss: expected ${entry.expected}${entry.found ? `, found ${entry.found}` : ""}`
          + `${entry.reason ? ` (${entry.reason})` : ""}`,
        ],
        question: "Where should this model file go, and is it safe to move or symlink?",
      })));
    }
    box.appendChild(row);
  }
}

function renderCustomModelsOperations(inventory) {
  const wrap = $("#custom-models-operations-wrap");
  const box = $("#custom-models-operations");
  if (!wrap || !box) return;
  const operations = Array.isArray(inventory?.operations) ? inventory.operations : [];
  box.replaceChildren();
  wrap.classList.toggle("hidden", !operations.length);
  for (const operation of operations) {
    const row = customModelsEl("div", "custom-models-operation");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl(
      "strong",
      "",
      operation.variant_id || operation.operation_id || operation.kind || "model operation",
    ));
    head.appendChild(customModelsEl(
      "span",
      "custom-models-badge" + (operation.state === "failed" ? " warn" : ""),
      [operation.state, operation.action].filter(Boolean).join(" · ") || "operation",
    ));
    row.appendChild(head);
    const error = [
      operation.error_code,
      operation.error_message,
    ].filter(Boolean).join(": ");
    if (error) row.appendChild(customModelsEl("p", "tiny muted", error));
    if (operation.operation_id) {
      row.appendChild(customModelsEl("p", "tiny muted", `Operation: ${operation.operation_id}`));
    }
    if (operation.state === "failed" || error) {
      row.appendChild(customModelsButton("Ask Kira", () => askKiraWithContext({
        profileId: operation.variant_id || operation.operation_id || "",
        operationId: operation.operation_id || "",
        modelsRoot: customModelsRootPath(),
        operationError: error || operation.state || "failed",
        question: "Why did this model operation fail, and what should I do next?",
      })));
    }
    box.appendChild(row);
  }
}

function modelSourceOriginLabel(origin) {
  if (origin === "config") return "configured";
  if (origin === "detected") return "ComfyUI runtime";
  return "manual";
}

function modelSourceVisibilityLabel(source) {
  if (source.visibility === "visible") return "visible to ComfyUI";
  if (source.visibility === "partial") return "partially visible";
  if (source.visibility === "not_visible") return "not visible to ComfyUI";
  return "visibility unknown";
}

function renderModelSources() {
  const box = $("#models-source-list");
  if (!box) return;
  const sources = Array.isArray(state.customModels.sources)
    ? state.customModels.sources
    : (Array.isArray(state.customModels.inventory?.sources)
      ? state.customModels.inventory.sources
      : []);
  box.replaceChildren();
  if (!sources.length) {
    box.appendChild(customModelsEl(
      "p",
      "tiny muted",
      "No extra model folders yet. Find existing models or add one manually.",
    ));
    return;
  }
  for (const source of sources) {
    const row = customModelsEl("div", "custom-models-source");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl(
      "code",
      "custom-models-folder-name",
      source.path || "model folder",
    ));
    const badges = customModelsEl("span", "custom-models-file-badges");
    badges.appendChild(customModelsEl("span", "custom-models-badge", "read-only"));
    badges.appendChild(customModelsEl(
      "span",
      "custom-models-badge",
      modelSourceOriginLabel(source.origin),
    ));
    const visibility = source.visibility || "unknown";
    const visibleBadge = customModelsEl(
      "span",
      "custom-models-badge" + (visibility === "visible" ? "" : " warn"),
      modelSourceVisibilityLabel(source),
    );
    visibleBadge.title = source.reason
      ? `Renderer: ${source.reason}`
      : "Visibility for the selected ComfyUI renderer";
    badges.appendChild(visibleBadge);
    if (source.status && source.status !== "ready") {
      badges.appendChild(customModelsEl(
        "span",
        "custom-models-badge warn",
        source.status,
      ));
    }
    head.appendChild(badges);
    row.appendChild(head);
    const categories = Object.keys(source.categories || {});
    const details = [];
    if (categories.length) details.push("categories: " + categories.join(", "));
    if (source.status === "ready") details.push("ready");
    row.appendChild(customModelsEl("p", "tiny muted", details.join(" · ")));
    for (const warning of source.warnings || []) {
      if (warning?.message) {
        row.appendChild(customModelsEl(
          "p",
          "tiny muted",
          `${warning.code || "warning"}: ${warning.message}`,
        ));
      }
    }
    const actions = customModelsEl("div", "row wrap custom-models-actions");
    actions.appendChild(customModelsButton(
      "Open",
      () => openModelSource(source),
    ));
    actions.appendChild(customModelsButton(
      "Rescan",
      () => rescanModelSource(source.id),
    ));
    if (!String(source.id || "").startsWith("config-")) {
      actions.appendChild(customModelsButton(
        "Remove",
        () => removeModelSource(source.id),
      ));
    }
    row.appendChild(actions);
    box.appendChild(row);
  }
}

function modelDetectReasonText(reason, detail = "") {
  if (reason === "renderer_unavailable") {
    return "ComfyUI could not be reached to read its model folders. Add a model folder manually, or retry."
      + (detail ? ` (${detail})` : "");
  }
  if (reason === "renderer_unsupported") {
    return "This ComfyUI endpoint does not report its model folders. Add a model folder manually.";
  }
  if (reason === "no_candidates") {
    return "No existing model folders were found in ComfyUI or common locations. Add a model folder manually.";
  }
  return reason ? `Could not find existing models (${reason}). Add a model folder manually.` : "";
}

function renderModelDetectCandidates() {
  const box = $("#models-detect-candidates");
  if (!box) return;
  box.replaceChildren();
  const loading = state.customModels.detectLoading;
  const candidates = state.customModels.detectCandidates || [];
  box.classList.toggle("hidden", !loading && !candidates.length);
  if (loading) {
    box.appendChild(customModelsEl("p", "tiny muted", "Looking for model folders…"));
    return;
  }
  if (!candidates.length) return;
  let usable = 0;
  for (const candidate of candidates) {
    const row = customModelsEl("div", "custom-models-candidate");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.checked = candidate.usable && candidate.selected !== false;
    checkbox.disabled = !candidate.usable;
    checkbox.addEventListener("change", () => {
      candidate.selected = Boolean(checkbox.checked);
    });
    row.appendChild(checkbox);
    const body = customModelsEl("div", "custom-models-candidate-body");
    const head = customModelsEl("div", "custom-models-row-head");
    head.appendChild(customModelsEl("code", "custom-models-folder-name", candidate.path));
    const badges = customModelsEl("span", "custom-models-file-badges");
    badges.appendChild(customModelsEl(
      "span",
      "custom-models-badge",
      candidate.origin || "detected",
    ));
    const status = candidate.status || (candidate.usable ? "available" : "rejected");
    badges.appendChild(customModelsEl(
      "span",
      "custom-models-badge" + (candidate.usable ? "" : " warn"),
      status,
    ));
    head.appendChild(badges);
    body.appendChild(head);
    const categories = Object.keys(candidate.categories || {});
    const details = [];
    if (categories.length) details.push("categories: " + categories.join(", "));
    if (candidate.reason) details.push(candidate.reason);
    if (candidate.message) details.push(candidate.message);
    body.appendChild(customModelsEl("p", "tiny muted", details.join(" · ")));
    row.appendChild(body);
    box.appendChild(row);
    if (candidate.usable) usable += 1;
  }
  if (usable) {
    const actions = customModelsEl("div", "row wrap custom-models-actions");
    const addButton = customModelsButton(
      "Add selected",
      addDetectedModelSources,
      "primary small",
    );
    addButton.id = "btn-models-detect-add";
    actions.appendChild(addButton);
    actions.appendChild(customModelsButton(
      "Clear candidates",
      () => {
        state.customModels.detectCandidates = [];
        renderCustomModels();
      },
    ));
    box.appendChild(actions);
  }
}

function renderModelSourceManual() {
  const form = $("#models-source-manual-form");
  if (!form) return;
  form.classList.toggle("hidden", !state.customModels.manualOpen);
  const errorBox = $("#models-source-error");
  if (errorBox) {
    errorBox.textContent = state.customModels.sourceError || "";
    errorBox.classList.toggle("hidden", !state.customModels.sourceError);
  }
  const previewBox = $("#models-source-preview");
  if (previewBox) {
    previewBox.textContent = "";
    const preview = state.customModels.sourcePreview;
    if (preview) {
      const categories = Object.entries(preview.categories || {})
        .map(([name, path]) => `${name}: ${path}`)
        .join(" · ");
      previewBox.textContent = `Read-only source: ${preview.path}`
        + (categories ? ` — ${categories}` : "");
    }
  }
  const detectStatus = $("#models-detect-status");
  if (detectStatus) {
    detectStatus.textContent = state.customModels.detectLoading
      ? "Searching ComfyUI and common model locations…"
      : modelDetectReasonText(
        state.customModels.detectReason,
        state.customModels.detectDetail || "",
      );
  }
}

function renderModelScanStatus() {
  const scan = state.customModels.inventory?.scan || null;
  const status = $("#models-source-scan-status");
  const cancel = $("#btn-models-scan-cancel");
  const progress = $("#models-inventory-progress");
  const pager = $("#models-inventory-pager");
  const running = scan?.state === "running" || state.customModels.scanRunning;
  if (status) {
    if (running) {
      const seen = Number(scan?.scanned_entries) || 0;
      status.textContent = seen
        ? `Scanning model folders… ${seen} entries visited`
        : "Scanning model folders…";
    } else if (scan?.state === "complete") {
      status.textContent = `Model scan complete: ${scan.total_files || 0} files.`;
    } else if (scan?.state === "cancelled") {
      status.textContent = "Model scan cancelled. Refresh inventory to scan again.";
    } else if (scan?.state === "failed") {
      status.textContent = `Model scan failed: ${scan.error || "unknown error"}`;
    } else {
      status.textContent = "";
    }
  }
  if (cancel) cancel.classList.toggle("hidden", !running);
  if (progress) {
    progress.textContent = running
      ? "Scanning every approved model folder to build the complete list…"
      : "";
  }
  if (pager) {
    const pagination = state.customModels.inventory?.pagination;
    if (state.customModels.inventory?.full_listing && pagination?.complete) {
      pager.textContent = `Showing all ${pagination.total_files ?? (state.customModels.inventory.files || []).length} files.`;
    } else if (state.customModels.inventory?.full_listing) {
      pager.textContent = "Loading all inventory pages…";
    } else {
      pager.textContent = "";
    }
  }
}

function openModelSourceManual({ focus = false } = {}) {
  state.customModels.manualOpen = true;
  renderModelSourceManual();
  if (focus && typeof $("#models-source-path")?.focus === "function") {
    $("#models-source-path").focus();
  }
}

function closeModelSourceManual() {
  state.customModels.manualOpen = false;
  state.customModels.sourceError = "";
  state.customModels.sourcePreview = null;
  const slowWrap = $("#models-source-slow-wrap");
  if (slowWrap) slowWrap.classList.add("hidden");
  const slow = $("#models-source-confirm-slow");
  if (slow) slow.checked = false;
  renderCustomModels();
}

function modelSourceManualPayload() {
  const payload = {
    path: $("#models-source-path")?.value || "",
    confirm_slow_mount: Boolean($("#models-source-confirm-slow")?.checked),
  };
  const category = $("#models-source-category")?.value || "";
  if (category) payload.category = category;
  return payload;
}

function handleModelSourceError(error) {
  const code = error?.code || apiErrorDetail(error?.data).code;
  const message = error?.message || "Could not validate the model folder.";
  state.customModels.sourceError = message;
  state.customModels.sourcePreview = null;
  if (code === "SLOW_MOUNT_CONFIRM_REQUIRED") {
    const slowWrap = $("#models-source-slow-wrap");
    if (slowWrap) slowWrap.classList.remove("hidden");
  }
  renderCustomModels();
}

async function previewModelSource() {
  if (state.customModels.sourceBusy) return null;
  state.customModels.sourceBusy = true;
  state.customModels.sourceError = "";
  renderCustomModels();
  try {
    const preview = await api("/api/models/sources/preview", {
      method: "POST",
      json: modelSourceManualPayload(),
    });
    state.customModels.sourcePreview = preview;
    const slowWrap = $("#models-source-slow-wrap");
    if (slowWrap && (preview.warnings || []).some((item) => item.code === "slow_mount")) {
      slowWrap.classList.remove("hidden");
    }
    return preview;
  } catch (error) {
    handleModelSourceError(error);
    return null;
  } finally {
    state.customModels.sourceBusy = false;
    renderCustomModels();
  }
}

async function saveModelSource() {
  if (state.customModels.sourceBusy) return null;
  state.customModels.sourceBusy = true;
  state.customModels.sourceError = "";
  renderCustomModels();
  try {
    const result = await api("/api/models/sources", {
      method: "POST",
      json: modelSourceManualPayload(),
    });
    state.customModels.manualOpen = false;
    state.customModels.sourcePreview = null;
    state.customModels.sourceError = "";
    state.customModels.status = "Model folder added as read-only; scanning files…";
    if (Array.isArray(result?.sources)) {
      state.customModels.sources = result.sources;
    }
    const pathInput = $("#models-source-path");
    if (pathInput) pathInput.value = "";
    toast("Model folder added (read-only).", "ok");
    await loadModelInventory();
    return result;
  } catch (error) {
    handleModelSourceError(error);
    return null;
  } finally {
    state.customModels.sourceBusy = false;
    renderCustomModels();
  }
}

async function detectModelSources() {
  if (state.customModels.detectLoading) return null;
  state.customModels.detectLoading = true;
  state.customModels.detectCandidates = [];
  state.customModels.detectReason = "";
  state.customModels.detectDetail = "";
  renderCustomModels();
  try {
    const result = await api("/api/models/detect", { method: "POST", json: {} });
    const candidates = Array.isArray(result?.candidates) ? result.candidates : [];
    state.customModels.detectCandidates = candidates.map((item) => ({
      ...item,
      selected: Boolean(item.usable),
    }));
    state.customModels.detectReason = result?.reason || "";
    state.customModels.detectDetail = result?.detail || "";
    state.customModels.detectChecked = Array.isArray(result?.checked_paths)
      ? result.checked_paths
      : [];
    const usable = candidates.some((item) => item.usable);
    if (!usable) {
      openModelSourceManual({ focus: true });
    }
    return result;
  } catch (error) {
    state.customModels.detectReason = "detect_failed";
    state.customModels.detectDetail = error?.message || "";
    openModelSourceManual({ focus: true });
    return null;
  } finally {
    state.customModels.detectLoading = false;
    renderCustomModels();
  }
}

async function addDetectedModelSources() {
  if (state.customModels.sourceBusy) return;
  const selected = (state.customModels.detectCandidates || []).filter(
    (item) => item.usable && item.selected !== false,
  );
  if (!selected.length) {
    toast("Select at least one detected model folder.", "warn");
    return;
  }
  state.customModels.sourceBusy = true;
  state.customModels.status = "Adding detected model folders…";
  renderCustomModels();
  const failures = [];
  let added = 0;
  try {
    for (const candidate of selected) {
      try {
        const result = await api("/api/models/sources", {
          method: "POST",
          json: {
            path: candidate.path,
            categories: candidate.categories,
            origin: "detected",
          },
        });
        added += 1;
        if (Array.isArray(result?.sources)) {
          state.customModels.sources = result.sources;
        }
      } catch (error) {
        failures.push(`${candidate.path}: ${error?.message || "failed"}`);
      }
    }
    if (added) {
      state.customModels.detectCandidates = [];
      state.customModels.status = added === 1
        ? "Detected model folder added as read-only; scanning files…"
        : `${added} detected model folders added as read-only; scanning files…`;
      await loadModelInventory();
    }
    if (failures.length) {
      state.customModels.detectReason = "add_failed";
      state.customModels.detectDetail = failures.join("; ");
      state.customModels.status = failures.join("; ");
    }
    toast(
      added
        ? `Added ${added} model folder${added === 1 ? "" : "s"}.`
        : failures[0] || "No model folders were added.",
      added ? "ok" : "error",
    );
  } finally {
    state.customModels.sourceBusy = false;
    renderCustomModels();
  }
}

async function openModelSource(source) {
  try {
    const result = await api("/api/models/open", {
      method: "POST",
      json: { source_id: source?.id },
    });
    toast(`Opened model folder: ${result?.path || source?.path || "source"}`, "ok");
    return result;
  } catch (error) {
    toast(error?.message || "Could not open the model folder.", "error");
    return null;
  }
}

async function rescanModelSource(sourceId) {
  if (state.customModels.sourceBusy) return null;
  state.customModels.sourceBusy = true;
  state.customModels.status = "Starting model folder scan…";
  renderCustomModels();
  try {
    const result = await api(
      `/api/models/sources/${encodeURIComponent(sourceId)}/rescan`,
      { method: "POST" },
    );
    if (Array.isArray(result?.sources)) {
      state.customModels.sources = result.sources;
    }
    await loadModelInventory();
    return result;
  } catch (error) {
    state.customModels.status = error?.message || "Could not rescan the model folder.";
    toast(state.customModels.status, "error");
    return null;
  } finally {
    state.customModels.sourceBusy = false;
    renderCustomModels();
  }
}

async function removeModelSource(sourceId) {
  if (state.customModels.sourceBusy) return null;
  state.customModels.sourceBusy = true;
  state.customModels.status = "Removing model folder source…";
  renderCustomModels();
  try {
    await api(`/api/models/sources/${encodeURIComponent(sourceId)}`, {
      method: "DELETE",
    });
    state.customModels.sources = (state.customModels.sources || []).filter(
      (item) => item.id !== sourceId,
    );
    state.customModels.status = "Model folder source removed; rescanning inventory…";
    await loadModelInventory();
    return true;
  } catch (error) {
    state.customModels.status = error?.message || "Could not remove the model folder.";
    toast(state.customModels.status, "error");
    return null;
  } finally {
    state.customModels.sourceBusy = false;
    renderCustomModels();
  }
}

async function cancelModelScan() {
  const scan = state.customModels.inventory?.scan || null;
  if (!scan?.scan_id) return null;
  try {
    const result = await api(
      `/api/models/scans/${encodeURIComponent(scan.scan_id)}/cancel`,
      { method: "POST" },
    );
    state.customModels.scanRunning = false;
    if (state.customModels.inventory) {
      state.customModels.inventory = {
        ...state.customModels.inventory,
        scan: result,
      };
    }
    state.customModels.status = "Model scan cancelled.";
    renderCustomModels();
    return result;
  } catch (error) {
    toast(error?.message || "Could not cancel the model scan.", "error");
    return null;
  }
}

function renderCustomModels() {
  const card = $("#custom-models-card");
  if (!card) return;
  const inventory = state.customModels.inventory;
  const loading = state.customModels.loading;
  const root = inventory?.models_root || {};
  const rootPath = root.path || "";
  const rootEl = $("#custom-models-root");
  if (rootEl) {
    rootEl.textContent = rootPath || (loading ? "Loading…" : "Not reported");
  }
  const rootState = $("#custom-models-root-state");
  if (rootState) {
    rootState.className = "custom-models-badge";
    if (inventory) {
      const labels = [];
      if (root.exists === false) {
        labels.push("missing");
        rootState.classList.add("warn");
      } else if (root.exists === true) {
        labels.push("exists");
      }
      if (root.exists !== false) {
        if (root.writable === false) {
          labels.push("not writable");
          rootState.classList.add("warn");
        } else if (root.writable === true) {
          labels.push("writable");
        }
      }
      rootState.textContent = labels.join(" · ") || "state unknown";
    } else {
      rootState.textContent = "";
    }
  }
  const meta = [];
  if (root.source) meta.push(`source: ${root.source}`);
  if (inventory?.generated_at) meta.push(`scanned ${inventory.generated_at}`);
  if (inventory?.limits?.truncated) meta.push("inventory truncated");
  const metaEl = $("#custom-models-root-meta");
  if (metaEl) metaEl.textContent = meta.join(" · ");
  const errorBox = $("#custom-models-error");
  if (errorBox) {
    errorBox.textContent = state.customModels.error || "";
    errorBox.classList.toggle("hidden", !state.customModels.error);
  }
  const statusEl = $("#custom-models-status");
  if (statusEl) {
    statusEl.textContent = state.customModels.status
      || (loading ? "Refreshing model inventory…" : "");
  }
  renderModelSources();
  renderModelDetectCandidates();
  renderModelSourceManual();
  renderModelScanStatus();
  renderCustomModelsFolders(inventory);
  renderCustomModelsWarnings(inventory);
  renderCustomModelsMissing(inventory);
  renderCustomModelsInventoryFiles(inventory);
  renderCustomModelsNearMisses(inventory);
  renderCustomModelsOperations(inventory);
}

const CUSTOM_MODELS_INVENTORY_URL = "/api/models/inventory";

function scheduleModelScanPolling() {
  if (state.customModels.scanPolling) return;
  state.customModels.scanPolling = true;
  const timer = setTimeout(() => {
    state.customModels.scanPolling = false;
    if (state.customModels.scanRunning) loadModelInventory();
  }, 300);
  if (timer && typeof timer.unref === "function") timer.unref();
}

async function loadModelInventory({ rescan = false } = {}) {
  const version = ++state.customModels.version;
  state.customModels.loading = true;
  state.customModels.error = "";
  renderCustomModels();
  try {
    let cursor = null;
    let firstRequest = true;
    let collected = [];
    for (let pageIndex = 0; pageIndex < 10000; pageIndex += 1) {
      let url = `${CUSTOM_MODELS_INVENTORY_URL}?full=1`;
      if (cursor) url += `&cursor=${encodeURIComponent(cursor)}`;
      if (rescan && firstRequest) url += "&rescan=1";
      firstRequest = false;
      const page = await api(url);
      if (version !== state.customModels.version) return null;
      if (Array.isArray(page?.sources)) {
        state.customModels.sources = page.sources;
      }
      if (page?.scan?.state === "running") {
        state.customModels.inventory = page;
        state.customModels.scanRunning = true;
        state.customModels.loading = false;
        state.customModels.status = "Scanning model folders…";
        renderCustomModels();
        scheduleModelScanPolling();
        return page;
      }
      if (page?.scan && ["cancelled", "failed"].includes(page.scan.state)) {
        state.customModels.scanRunning = false;
        state.customModels.loading = false;
        state.customModels.inventory = page;
        state.customModels.status = page.scan.state === "failed"
          ? `Model scan failed: ${page.scan.error || "unknown error"}`
          : "Model scan cancelled.";
        renderCustomModels();
        return page;
      }
      state.customModels.scanRunning = false;
      const pageFiles = Array.isArray(page?.files) ? page.files : [];
      if (page?.full_listing) collected = collected.concat(pageFiles);
      const next = page?.pagination?.next_cursor;
      if (next) {
        cursor = next;
        continue;
      }
      if (page?.full_listing) page.files = collected;
      state.customModels.inventory = page;
      state.customModels.loading = false;
      state.customModels.status = "";
      state.customModels.lastLoadedAt = Date.now();
      renderCustomModels();
      return page;
    }
    throw new Error("The model inventory returned too many pages.");
  } catch (error) {
    if (version !== state.customModels.version) return null;
    state.customModels.loading = false;
    state.customModels.error = error.message || "Could not load the model inventory.";
    renderCustomModels();
    return null;
  }
}

function refreshCustomModels({ profiles = true, rescan = false } = {}) {
  const tasks = [loadModelInventory({ rescan })];
  if (profiles) tasks.push(refreshModelProfiles());
  return Promise.all(tasks);
}

async function openModelsFolder(folder = null) {
  const payload = folder ? { folder } : {};
  try {
    const result = await api("/api/models/open", {
      method: "POST",
      json: payload,
    });
    const requested = result?.requested_path;
    const opened = result?.path || customModelsRootPath() || "models folder";
    const note = requested && requested !== result?.path
      ? ` (${requested} was not available, so the models root opened)`
      : "";
    toast(`Opened models folder: ${opened}${note}`, "ok");
    return result;
  } catch (error) {
    if (apiErrorCode(error, "MODELS_ROOT_MISSING")) {
      toast(error.message || "The models folder does not exist.", "error");
      loadModelInventory();
    } else {
      toast(error.message || "Could not open the models folder.", "error");
    }
    return null;
  }
}

async function reloadModelProfiles() {
  if (state.customModels.reloading) return null;
  state.customModels.reloading = true;
  state.customModels.status = "Reloading profiles…";
  const button = $("#btn-custom-models-reload");
  if (button) button.disabled = true;
  renderCustomModels();
  try {
    const result = await api("/api/profiles/reload", { method: "POST" });
    await Promise.all([
      refreshModelProfiles(),
      loadModelInventory(),
      refreshModelCatalogState(),
    ]);
    renderModelSetup();
    const count = Array.isArray(result?.profiles) ? result.profiles.length : null;
    state.customModels.status = count !== null
      ? `Reloaded ${count} profile${count === 1 ? "" : "s"} and refreshed inventory.`
      : "Profiles reloaded and inventory refreshed.";
    toast(
      count !== null ? `Profiles reloaded (${count}).` : "Profiles reloaded.",
      "ok",
    );
    return result;
  } catch (error) {
    state.customModels.status = "";
    toast(
      "Could not reload profiles: " + (error.message || "unknown error"),
      "error",
    );
    return null;
  } finally {
    state.customModels.reloading = false;
    if (button) button.disabled = false;
    renderCustomModels();
  }
}

async function openModelGuide() {
  await openDocs("guide", "docs/guides/custom-models.md");
}

function buildAskKiraContext({
  profileId = "",
  operationId = "",
  missingModels = [],
  modelsRoot = "",
  operationError = "",
  warnings = [],
  question = "",
} = {}) {
  const lines = [];
  lines.push(
    question
      ? String(question).trim()
      : "Help me with model availability in Kiyora.",
  );
  if (profileId) lines.push(`Profile: ${profileId}`);
  if (operationId) lines.push(`Operation: ${operationId}`);
  const missingList = Array.isArray(missingModels)
    ? missingModels.filter(Boolean)
    : missingModels ? [missingModels] : [];
  if (missingList.length) lines.push(`Missing models: ${missingList.join(", ")}`);
  const root = modelsRoot || customModelsRootPath();
  if (root) lines.push(`Models root: ${root}`);
  if (operationError) lines.push(`Operation error: ${operationError}`);
  const warningList = Array.isArray(warnings)
    ? warnings.filter(Boolean)
    : warnings ? [warnings] : [];
  if (warningList.length) lines.push(`Warnings: ${warningList.join("; ")}`);
  return lines.join("\n");
}

function askKiraWithContext(context = {}) {
  const text = buildAskKiraContext(context);
  askKira(text);
  return text;
}

function askKira(text) {
  const prompt = String(text ?? "").trim();
  if (!prompt) return "";
  if ($("#settings-modal") && !$("#settings-modal").classList.contains("hidden")) {
    closeSettings();
  }
  if ($("#docs-modal") && !$("#docs-modal").classList.contains("hidden")) {
    closeDocs();
  }
  if (
    $("#workflow-import-modal")
    && !$("#workflow-import-modal").classList.contains("hidden")
  ) {
    workflowImportReturnToSettings = false;
    closeWorkflowImport();
  }
  openChat({ ask: prompt });
  return prompt;
}

function renderMissingModelWarning(
  warningsEl,
  profile,
  missingModels,
  otherWarnings = [],
) {
  const intro = customModelsEl("p", "missing-models-intro");
  const strong = customModelsEl("strong", "", "Missing models");
  const name = profile.name && profile.name !== profile.id
    ? `${profile.name} (${profile.id})`
    : profile.name || profile.id || "this profile";
  intro.append(
    strong,
    document.createTextNode(
      ` for ${name} — ${missingModels.length === 1 ? "1 file" : `${missingModels.length} files`} required:`,
    ),
  );
  const list = customModelsEl("ul", "missing-model-list");
  for (const path of missingModels) {
    const item = document.createElement("li");
    item.appendChild(customModelsEl("code", "custom-models-missing-file", path));
    list.appendChild(item);
  }
  const children = [intro, list];
  if (otherWarnings.length) {
    children.push(customModelsEl("p", "tiny", otherWarnings.join(" ")));
  }
  const actions = customModelsEl("div", "row wrap missing-model-actions");
  actions.append(
    customModelsButton(
      "Copy required filenames",
      () => copyCustomModelsText(missingModels.join("\n"), "Required filenames copied."),
    ),
    customModelsButton("Open models folder", () => openModelsFolder()),
    customModelsButton("Reload profiles", () => reloadModelProfiles()),
    customModelsButton("Ask Kira", () => askKiraWithContext({
      profileId: profile.id || "",
      missingModels,
      modelsRoot: customModelsRootPath(),
      question: `Why is the profile "${profile.id || profile.name || "selected"}" unavailable, and where should these required model files go?`,
    })),
  );
  children.push(actions);
  warningsEl.replaceChildren(...children);
  warningsEl.classList.remove("hidden");
}

function formatBytes(value) {
  const amount = Number(value) || 0;
  if (amount < 1024) return `${amount} B`;
  if (amount < 1024 * 1024) return `${(amount / 1024).toFixed(1)} KiB`;
  if (amount < 1024 * 1024 * 1024) {
    return `${(amount / (1024 * 1024)).toFixed(1)} MiB`;
  }
  return `${(amount / (1024 * 1024 * 1024)).toFixed(1)} GiB`;
}

function renderModeSwitch() {
  document.body.dataset.mode = state.mode;
  renderSettingsSections();
  updateScopedLinks();
  updateComposerHint();
}

async function loadModes() {
  const requestedPaid = state.mode === "paid";
  try {
    state.modes = await api("/api/modes");
  } catch (error) {
    state.modes = { local: true, paid: false, paid_backends: [] };
    console.warn("modes failed", error);
  }
  if (state.mode === "paid" && !state.modes.paid) {
    state.mode = "local";
    localStorage.setItem(MODE_STORAGE, "local");
    if (requestedPaid) {
      toast("Paid needs a remote backend. Add one to backends.json first.", "error");
    }
  }
  renderModeSwitch();
  updateUrl({ mode: state.mode });
}

function updateProfileMode(profile, { persist = true } = {}) {
  const next = profileScope(profile);
  if (next === state.mode) return false;
  state.mode = next;
  if (persist) localStorage.setItem(MODE_STORAGE, next);
  renderModeSwitch();
  applyScopeBackends();
  updateUrl({ mode: next });
  return true;
}

function selectProfileForMode(mode) {
  invalidateRecipeApply();
  const candidates = (state.profiles || []).filter(
    (profile) => profile.available && profileScope(profile) === mode && !isT2VProfile(profile),
  );
  const preferred = candidates.find((profile) => profile.kind === "image")
    || candidates[0]
    || null;
  const select = $("#profile");
  if (!preferred || !select) return false;
  select.value = preferred.id;
  localStorage.setItem(PROFILE_STORAGE, preferred.id);
  renderProfileFields();
  if (state.activeRecipeId && activeRecipe()?.profile !== select.value) {
    state.activeRecipeId = null;
    renderRecipes();
  }
  return true;
}

async function refreshScopeData() {
  state.modeSwitching += 1;
  try {
    await loadBackends(false);
    await Promise.all([loadHistory(0), loadMetrics(), refreshPaidStatus()]);
    checkHealth();
  } catch (error) {
    toast("Could not refresh scope: " + error.message, "error");
  } finally {
    state.modeSwitching -= 1;
  }
}

async function setMode(next, { reload = true, keepJob = false, announce = true } = {}) {
  const value = next === "paid" ? "paid" : "local";
  if (value === state.mode) return;
  if (value === "paid" && !state.modes.paid) {
    toast("Paid needs a remote backend. Add one to backends.json first.", "error");
    openSettings("paid");
    return;
  }
  state.mode = value;
  localStorage.setItem(MODE_STORAGE, value);
  renderModeSwitch();
  applyScopeBackends();
  if (!keepJob) resetResult();
  updateUrl(keepJob ? { mode: value } : { mode: value, job: null });
  if (announce) {
    toast(
      "Switched to " + modeLabel(value) + " scope.",
      value === "paid" ? "paid" : "ok",
    );
  }
  if (!reload) return;
  state.modeSwitching += 1;
  try {
    const current = selectedProfile();
    if (!current || profileScope(current) !== value) {
      selectProfileForMode(value);
    }
    await loadBackends(false);
    await Promise.all([loadHistory(0), loadMetrics(), refreshPaidStatus()]);
    checkHealth();
  } catch (error) {
    toast("Could not switch scope: " + error.message, "error");
  } finally {
    state.modeSwitching -= 1;
  }
}

function adoptJobMode(job) {
  // A result kept open across a switch can spawn work in its real scope.
  if (!job?.mode || job.mode === state.mode) return;
  setMode(job.mode, { reload: true, keepJob: true, announce: true })
    .catch((error) => console.warn("mode switch failed", error));
}

function apiErrorDetail(data) {
  if (typeof data === "string") return { message: data, code: "" };
  const detail = data && data.detail;
  if (typeof detail === "string") return { message: detail, code: "" };
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const message = typeof detail.message === "string" ? detail.message : "";
    const code = typeof detail.code === "string" ? detail.code : "";
    return { message: message || JSON.stringify(detail), code };
  }
  if (
    data
    && typeof data === "object"
    && typeof data.message === "string"
  ) {
    return {
      message: data.message,
      code: typeof data.code === "string" ? data.code : "",
    };
  }
  return { message: JSON.stringify(detail || data), code: "" };
}

function apiErrorCode(error, code) {
  return error?.code === code || (error?.message || "").includes(code);
}

async function api(path, opts = {}) {
  const headers = new Headers(opts.headers || {});
  if (state.token) headers.set("X-API-Token", state.token);
  let body = opts.body;
  if (opts.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(opts.json);
  }
  const response = await fetch(path, { ...opts, headers, body });
  const type = response.headers.get("content-type") || "";
  let data;
  if (type.includes("application/json")) data = await response.json();
  else data = await response.text();
  if (!response.ok) {
    const { message, code } = apiErrorDetail(data);
    const error = new Error(message);
    error.status = response.status;
    error.code = code;
    error.data = data;
    throw error;
  }
  return data;
}

function toast(message, type = "") {
  const el = document.createElement("div");
  el.className = "toast " + type;
  const text = document.createElement("span");
  text.textContent = message;
  const icon = type === "error" ? "error" : type === "warn" ? "warn" : type === "paid" ? "paid" : type === "ok" ? "ok" : "idle";
  el.append(statusIcon(icon), text);
  $("#toasts").appendChild(el);
  announceChat(message);
  setTimeout(() => el.remove(), 5200);
}

function announceChat(message) {
  const drawer = $("#chat-drawer");
  const announcer = $("#chat-announcer");
  if (!drawer || drawer.classList.contains("hidden") || !announcer) return;
  const item = document.createElement("span");
  item.textContent = message;
  announcer.replaceChildren();
  announcer.appendChild(item);
}

function formatMs(ms) {
  if (ms === null || ms === undefined) return "—";
  if (ms < 1000) return Math.round(ms) + " ms";
  const s = ms / 1000;
  if (s < 60) return s.toFixed(1) + " s";
  return Math.floor(s / 60) + "m " + Math.round(s % 60) + "s";
}

function timeAgo(iso) {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  const diff = Math.max(0, Date.now() - then) / 1000;
  if (diff < 60) return Math.round(diff) + "s ago";
  if (diff < 3600) return Math.round(diff / 60) + "m ago";
  if (diff < 86400) return Math.round(diff / 3600) + "h ago";
  return Math.round(diff / 86400) + "d ago";
}

function selectedProfile() {
  return state.profiles.find((p) => p.id === $("#profile").value) || null;
}

function isTerminal(status) {
  return ["succeeded", "failed", "cancelled"].includes(status);
}

function jobSettlementPending(job) {
  return Boolean(
    job
    && isTerminal(job.status)
    && job.cancellation?.state === "recovering"
  );
}

function jobCanFinishWatch(job) {
  return Boolean(job && isTerminal(job.status) && !jobSettlementPending(job));
}

function withToken(url) {
  if (!state.token) return url;
  return url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(state.token);
}

/* ---------- backends ---------- */

function scopeBackends() {
  if (state.mode === "paid") {
    const ids = new Set(state.modes.paid_backends || []);
    return (state.backends || []).filter((backend) => ids.has(backend.id));
  }
  return (state.backends || []).filter((backend) => backend.kind === "local");
}

function applyScopeBackends() {
  state.scopeBackends = scopeBackends();
  const select = $("#backend");
  if (!select) return;
  select.innerHTML = "";
  for (const backend of state.scopeBackends) {
    const option = document.createElement("option");
    option.value = backend.id;
    const paid = backend.tier === "paid" ? " · paid" : "";
    const offline = backend.ok === false ? " · offline" : "";
    option.textContent = backend.label + paid + offline;
    select.appendChild(option);
  }
  if (state.scopeBackends.length > 1) {
    select.value = state.scopeBackends.some((b) => b.id === state.defaultBackend)
      ? state.defaultBackend
      : state.scopeBackends[0].id;
    $("#backend-field").classList.remove("hidden");
  } else {
    if (state.scopeBackends.length === 1) select.value = state.scopeBackends[0].id;
    $("#backend-field").classList.add("hidden");
  }
  const profile = selectedProfile();
  if (profile?.default_backend && select.querySelector(`option[value="${profile.default_backend}"]`)) {
    select.value = profile.default_backend;
  }
  updateComposerHint();
}

async function loadBackends(probe = true) {
  try {
    const data = await api("/api/backends" + (probe ? "?probe=true" : ""));
    state.backends = data.backends || [];
    state.defaultBackend = data.default;
    for (const backend of state.backends) {
      if (backend.ok !== undefined) {
        state.backendHealth[backend.id] = {
          ok: Boolean(backend.ok),
          version: backend.version,
          device: backend.device,
          vram_total: backend.vram_total,
          vram_free: backend.vram_free,
          error: backend.error,
          checked_at: new Date().toISOString(),
        };
      }
    }
    applyScopeBackends();
    populateWorkflowImportBackends();
    renderPaidBackends();
    updateComposerHint();
  } catch (error) {
    console.warn("backends failed", error);
  }
}

/* ---------- profiles ---------- */

const PROFILE_GROUPS = ["Image", "Edit", "Video", "Utility"];
const PAID_PROFILE_GROUP_LABELS = {
  Image: "Image · Paid",
  Edit: "Edit · Paid",
  Video: "Video · Paid",
  Utility: "Utility · Paid",
};

// Model filenames are only meaningful to someone swapping weights on a remote
// host, so they hide behind a Default/Custom switch instead of sitting in the
// Advanced list. Custom values are sent explicitly; Default sends nothing.
const WEIGHT_KEYS = new Set([
  "unet_name", "unet_high", "unet_low",
  "clip_name", "vae_name", "lora_name", "lora_high", "lora_low",
]);

function profileGroup(profile) {
  if (PROFILE_GROUPS.includes(profile.category)) return profile.category;
  if (profile.utility) return "Utility";
  if (profile.kind === "video") return "Video";
  if (profile.requires_input) return "Edit";
  return "Image";
}

function isT2VProfile(profile) {
  const id = String(profile?.id || "");
  const name = String(profile?.name || "");
  return /(^|[_-])t2v([_-]|$)/i.test(id) || /\bT2V\b/i.test(name);
}

function profileOptionName(profile) {
  let label = String(profile?.name || profile?.id || "");
  if (profileGroup(profile) === "Edit") {
    label = label.replace(/\s*\(Edit\)\s*/gi, " ").trim();
  }
  label = label.replace(/\bI2V\b/gi, "Image to Video");
  label = label.replace(/\(Image to Video Fast\)/gi, "(Image to Video · Fast)");
  return label;
}

function appendProfileOptions(select, profiles, { withTier = true, hideT2V = true } = {}) {
  const localBuckets = new Map(PROFILE_GROUPS.map((label) => [label, []]));
  const paidBuckets = new Map(PROFILE_GROUPS.map((label) => [label, []]));
  for (const profile of profiles) {
    if (hideT2V && isT2VProfile(profile)) continue;
    const group = profileGroup(profile);
    const bucket = profileScope(profile) === "paid" ? paidBuckets : localBuckets;
    if (!bucket.has(group)) bucket.set(group, []);
    bucket.get(group).push(profile);
  }
  for (const [label, items] of localBuckets) {
    if (!items.length) continue;
    const optgroup = document.createElement("optgroup");
    optgroup.label = label;
    for (const profile of items) {
      const option = document.createElement("option");
      option.value = profile.id;
      const unavailable = !profile.available;
      const paid = withTier && profile.tier === "paid" ? " · paid" : "";
      const experimental = profile.experimental ? " · experimental" : "";
      option.textContent = profileOptionName(profile) + paid + experimental + (unavailable ? " · unavailable" : "");
      option.disabled = unavailable;
      optgroup.appendChild(option);
    }
    select.appendChild(optgroup);
  }
  for (const [label, items] of paidBuckets) {
    if (!items.length) continue;
    const optgroup = document.createElement("optgroup");
    optgroup.label = PAID_PROFILE_GROUP_LABELS[label] || `${label} · Paid`;
    for (const profile of items) {
      const option = document.createElement("option");
      option.value = profile.id;
      const unavailable = !profile.available;
      const noPaidBackend = !state.modes?.paid;
      let suffix = "";
      if (unavailable) suffix = " · unavailable";
      else if (noPaidBackend) suffix = " · no paid backend";
      const experimental = profile.experimental ? " · experimental" : "";
      option.textContent = profileOptionName(profile) + experimental + suffix;
      option.disabled = unavailable || noPaidBackend;
      optgroup.appendChild(option);
    }
    select.appendChild(optgroup);
  }
}

function profileDraftSignature(profile) {
  if (!profile) return "";
  const { available, missing_models, ...rest } = profile;
  return JSON.stringify(rest);
}

function profileSupportsEngine(profile, engineId) {
  if (!profile) return false;
  if (profile.supported === true || profile.supported === false) {
    return profile.supported !== false;
  }
  if (Array.isArray(profile.engines)) return profile.engines.includes(engineId);
  return true;
}

function renderEngineProfileNote() {
  const note = $("#engine-profile-note");
  if (!note) return;
  const hidden = state.hiddenEngineProfiles || [];
  if (!hidden.length || activeEngineId() !== "stable_diffusion_cpp") {
    note.textContent = "";
    note.classList.add("hidden");
    return;
  }
  const names = hidden.slice(0, 4).map((profile) => profile.name || profile.id);
  const more = hidden.length > names.length ? ` and ${hidden.length - names.length} more` : "";
  note.textContent = `${names.join(", ")}${more} require${hidden.length === 1 ? "s" : ""} ComfyUI. Switch Local engine in Settings → Models to use ${hidden.length === 1 ? "it" : "them"}.`;
  note.classList.remove("hidden");
}

async function loadProfiles() {
  // Fetch both scopes so the unified profile picker can show local models
  // first and the paid sections beneath them.
  const [local, paid] = await Promise.all([
    api("/api/profiles?mode=local"),
    api("/api/profiles?mode=paid"),
  ]);
  const localEngine = local.engine || state.engine || "comfyui";
  state.engine = localEngine;
  const localProfiles = local.profiles || [];
  const hiddenLocal = localProfiles.filter(
    (profile) => !profileSupportsEngine(profile, localEngine),
  );
  state.hiddenEngineProfiles = hiddenLocal;
  state.profileCache = {
    local: localProfiles.filter((profile) => profileSupportsEngine(profile, localEngine)),
    paid: paid.profiles || [],
  };
  const merged = new Map();
  for (const profile of [...state.profileCache.local, ...state.profileCache.paid]) {
    if (!merged.has(profile.id)) merged.set(profile.id, profile);
  }
  state.allProfiles = Array.from(merged.values());
  const previousProfiles = state.profiles || [];
  const select = $("#profile");
  const previous = (select.value || localStorage.getItem(PROFILE_STORAGE) || "").trim();
  const previousProfile = previousProfiles.find((profile) => profile.id === previous) || null;
  state.profiles = state.allProfiles;
  const explicitMode = Boolean(state.explicitMode);
  select.innerHTML = "";
  $("#btn-generate").disabled = false;
  if (!state.profiles.length) {
    invalidateRecipeApply();
    const opt = document.createElement("option");
    opt.textContent = hiddenLocal.length
      ? "No profiles for this engine"
      : "No profiles found";
    select.appendChild(opt);
    $("#btn-generate").disabled = true;
    renderProfileFields();
    renderEngineProfileNote();
    populateTelegramProfiles();
    return;
  }
  appendProfileOptions(select, state.profiles, { withTier: true });
  const usable = state.profiles.filter(
    (profile) => profile.available && profileModeAvailable(profile) && !isT2VProfile(profile),
  );
  let preferred = !explicitMode
    ? (usable.find((profile) => profile.id === previous) || null)
    : (usable.find(
        (profile) => profile.id === previous && profileScope(profile) === state.mode,
      ) || null);
  if (!preferred && state.mode === "paid") {
    preferred = usable.find((profile) => profileScope(profile) === "paid" && profile.kind === "image")
      || usable.find((profile) => profileScope(profile) === "paid")
      || null;
  }
  if (!preferred) {
    preferred = usable.find((profile) => profileScope(profile) === "local" && profile.kind === "image")
      || usable.find((profile) => profileScope(profile) === "local")
      || usable[0]
      || null;
  }
  select.value = preferred ? preferred.id : state.profiles[0].id;
  localStorage.setItem(PROFILE_STORAGE, select.value);
  const selected = selectedProfile();
  const draftUnchanged = Boolean(
    previousProfile
    && previousProfile.id === selected?.id
    && profileDraftSignature(previousProfile) === profileDraftSignature(selected)
  );
  updateProfileMode(selected, { persist: true });
  if (state.activeRecipeId && activeRecipe()?.profile !== select.value) {
    state.activeRecipeId = null;
    renderRecipes();
  }
  if (draftUnchanged) {
    renderProfileHint(selected);
    renderProfileWarnings(selected);
    if (selected?.supports_loras) loadLoras();
    updateComposerHint();
  } else {
    invalidateRecipeApply();
    renderProfileFields();
  }
  renderEngineProfileNote();
  populateTelegramProfiles();
}

function renderProfileHint(profile) {
  const hint = $("#profile-hint");
  if (!hint) return;
  const kind = document.createElement("span");
  kind.className = "chip sq neutral";
  kind.textContent = String(profile.kind || "").replace(/_/g, " ");
  const chips = [kind];
  if (profile.tier === "paid") {
    const paid = document.createElement("span");
    paid.className = "chip sq paid";
    paid.title = "Runs on a paid backend";
    paid.append(uiIcon("coin"), document.createTextNode("Paid"));
    chips.push(paid);
  }
  hint.replaceChildren(...chips);
  hint.title = profile.description || "";
}

function renderProfileWarnings(profile) {
  const warningsEl = $("#profile-warnings");
  const missingModels = !profile.available && Array.isArray(profile.missing_models)
    ? profile.missing_models.filter(Boolean)
    : [];
  const warnings = [];
  if (profile.supported === false && profile.requires_comfyui) {
    warnings.push(
      "This profile requires ComfyUI. Switch Local engine in Settings → Models.",
    );
  } else if (!profile.available && !missingModels.length) {
    warnings.push("Missing models: ");
  }
  if (profile.experimental) {
    warnings.push(
      "Experimental on stable-diffusion.cpp: not yet live-qualified on the pinned build.",
    );
  }
  if (profile.requires_input && !attachedUploads().length) {
    warnings.push(
      Number(profile.max_inputs) > 1
        ? `This profile needs 1–${profile.max_inputs} image references.`
        : "This profile needs an image input.",
    );
  } else if (!profile.requires_input && attachedUploads().length) {
    warnings.push(
      "The attached reference stays staged but is not sent with this profile. " +
      "Choose a profile that accepts a reference, or remove it.",
    );
  }
  if (!warningsEl) return;
  renderEngineProfileNote();
  if (missingModels.length && profile.supported !== false) {
    renderMissingModelWarning(warningsEl, profile, missingModels, warnings);
  } else {
    warningsEl.textContent = warnings.join(" ");
    warningsEl.classList.toggle("hidden", !warnings.length);
  }
}

function renderProfileFields() {
  const profile = selectedProfile();
  const container = $("#advanced-fields");
  container.innerHTML = "";
  state.fields = [];
  state.expectedRefs = [];
  state.uploads = state.uploads.filter((upload) => !upload?.missing_ref);
  const weightWraps = [];
  if (!profile) {
    $("#profile-hint").replaceChildren();
    const warnings = $("#profile-warnings");
    if (warnings) {
      warnings.textContent = "";
      warnings.classList.add("hidden");
    }
    const notes = $("#profile-notes");
    for (const id of ["#profile-description", "#profile-tip"]) {
      const el = $(id);
      if (el) el.textContent = "";
    }
    notes.classList.add("hidden");
    $("#presets-row").innerHTML = "";
    $("#lora-field").classList.add("hidden");
    $("#dropzone").classList.add("hidden");
    updateComposerHint();
    return;
  }

  renderProfileHint(profile);
  renderProfileWarnings(profile);
  const notes = $("#profile-notes");
  const description = (profile.description || "").trim();
  const helper = (profile.notes || "").trim();
  const descriptionEl = $("#profile-description");
  const tipEl = $("#profile-tip");
  if (descriptionEl) descriptionEl.textContent = description;
  if (tipEl) tipEl.textContent = helper;
  notes.classList.toggle("hidden", !description && !helper);

  for (const field of profile.fields || []) {
    state.fields.push(field);
    const wrap = document.createElement("label");
    wrap.className = "field";
    const label = document.createElement("span");
    label.textContent = field.label;
    wrap.appendChild(label);

    let input;
    if (field.type === "select") {
      input = document.createElement("select");
      for (const option of field.options || []) {
        const opt = document.createElement("option");
        opt.value = String(option);
        opt.textContent = String(option);
        input.appendChild(opt);
      }
    } else if (field.type === "bool") {
      input = document.createElement("input");
      input.type = "checkbox";
    } else {
      input = document.createElement("input");
      input.type = field.type === "int" || field.type === "float" ? "number" : "text";
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
      if (field.step !== undefined) input.step = field.step;
      if (field.key === "seed") input.placeholder = "random (-1)";
    }
    input.id = "param-" + field.key;
    input.dataset.key = field.key;
    if (field.type === "bool") input.checked = Boolean(profile.defaults[field.key]);
    else input.value = profile.defaults[field.key] ?? field.default ?? "";
    if (field.key === "width" || field.key === "height") {
      input.addEventListener("input", onManualSize);
    }
    wrap.appendChild(input);
    if (field.help) {
      const help = document.createElement("span");
      help.className = "tiny muted";
      help.textContent = field.help;
      wrap.appendChild(help);
    }
    if (WEIGHT_KEYS.has(field.key)) {
      weightWraps.push(wrap);
      continue;
    }
    container.appendChild(wrap);
  }
  if (weightWraps.length) {
    container.appendChild(buildWeightsBlock(weightWraps));
  }

  if (profile.default_backend && $("#backend option[value='" + profile.default_backend + "']")) {
    $("#backend").value = profile.default_backend;
  }
  const needsInput = Boolean(profile.requires_input);
  const maxInputs = Number(profile.max_inputs || 0);
  $("#btn-use-input").textContent = maxInputs > 1 ? "Add as reference" : "Use as input";
  syncReferenceSurface(profile);
  const inputKind = profile.requires_input;
  const fileInput = $("#file-input");
  fileInput.multiple = maxInputs > 1;
  if (inputKind === "image") {
    fileInput.accept = "image/*";
    $("#drop-title").textContent = maxInputs > 1
      ? `Drop up to ${maxInputs} images`
      : "Drop an image";
    $("#drop-help").textContent = maxInputs > 1
      ? `${maxInputs} references max, in order. Reference 1 drives the composition. Max 500 MB each.`
      : "This profile uses an image input. Max 500 MB.";
  } else if (inputKind === "video") {
    fileInput.accept = "video/*";
    $("#drop-title").textContent = "Drop a video";
    $("#drop-help").textContent = "This profile uses a video input. Max 500 MB.";
  } else {
    fileInput.accept = "image/*,video/*,.pdf,.txt";
  }
  if (needsInput) {
    const incompatible = state.uploads.some((upload) => upload.kind !== inputKind);
    state.uploads = state.uploads
      .filter((upload) => upload.kind === inputKind)
      .slice(0, maxInputs);
    if (incompatible) {
      toast("Input cleared — this profile needs a " + inputKind + ".", "error");
    }
  }
  renderPreview();
  $("#drop-inner").classList.toggle("muted-strong", needsInput);
  $("#lora-field").classList.toggle("hidden", !profile.supports_loras);
  state.loraPicks = {};
  state.loraReasons = {};
  renderPresets(profile);
  state.sizeManual = false;
  syncPresetDims({ force: true });
  loadLoras();
  updateComposerHint();
}

function weightsMode() {
  const select = $("#weights-mode");
  return select ? select.value : "default";
}

function setWeightsMode(mode) {
  const value = mode === "custom" ? "custom" : "default";
  const select = $("#weights-mode");
  if (select) select.value = value;
  $("#weights-inputs")?.classList.toggle("hidden", value !== "custom");
  $("#weights-summary")?.classList.toggle("hidden", value === "custom");
  if (value === "custom") $("#weights-inputs input")?.focus();
}

function buildWeightsBlock(wraps) {
  const block = document.createElement("div");
  block.className = "field weights-field";

  const head = document.createElement("div");
  head.className = "weights-head";
  const label = document.createElement("span");
  label.textContent = "Weights";
  const select = document.createElement("select");
  select.id = "weights-mode";
  select.setAttribute("aria-label", "Weights source");
  for (const [value, text] of [["default", "Default"], ["custom", "Custom"]]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    select.appendChild(option);
  }
  select.addEventListener("change", () => setWeightsMode(select.value));
  head.append(label, select);

  const summary = document.createElement("span");
  summary.className = "tiny muted";
  summary.id = "weights-summary";
  summary.textContent = "Profile defaults — switch to Custom to edit filenames.";
  summary.title = wraps
    .map((wrap) => {
      const name = wrap.querySelector("span")?.textContent || "file";
      const value = wrap.querySelector("input")?.value || "";
      return `${name}: ${value}`;
    })
    .join("\n");

  const inputs = document.createElement("div");
  inputs.id = "weights-inputs";
  inputs.className = "weights-inputs hidden";
  for (const wrap of wraps) inputs.appendChild(wrap);

  block.append(head, summary, inputs);
  return block;
}

function paidEstimate(profile, backend) {
  // Mirrors paid.estimate_for: profile -> backend -> 15 min at the hourly
  // rate -> the default reserve, but only for a run the ledger will bill.
  const explicit = Number(profile?.estimate_usd || backend?.estimate_usd || 0);
  if (explicit > 0) return explicit;
  const hourly = Number(backend?.hourly_usd || 0);
  if (hourly > 0) return Math.round(hourly * 0.25 * 10000) / 10000;
  return profile?.tier === "paid" || backend?.tier === "paid" ? 0.5 : 0;
}

function confirmPaidRun(profile, backend, label) {
  const paidRun = profile?.tier === "paid" || backend?.tier === "paid";
  if (!paidRun) return true;
  const paid = state.settings?.paid || state.paid || {};
  const estimate = paidEstimate(profile, backend);
  const cap = Number(paid.job_cap_usd ?? 1);
  const remaining = Number(paid.remaining_usd ?? paid.monthly_usd ?? 10);
  const rated = profile?.rating === "nsfw" || backend?.rating === "nsfw";
  if (rated && (profile?.nsfw_allowed === false || backend?.nsfw_allowed === false)) {
    toast("This paid backend is not advanced-content capable.", "error");
    return false;
  }
  if (estimate > cap + 0.001) {
    toast(`Estimate $${estimate.toFixed(2)} is above the $${cap.toFixed(2)} per-job cap.`, "error");
    return false;
  }
  if (estimate > remaining + 0.001) {
    toast(`Paid pool has $${remaining.toFixed(2)} left; this run needs ~$${estimate.toFixed(2)}.`, "error");
    return false;
  }
  const target = backend?.label || profile?.name || label || "Paid";
  if (state.settings?.paid_confirm !== false) {
    return confirm(
      `Paid run on ${target}.\n\n` +
      `Estimated cost: $${estimate.toFixed(2)} of your $${remaining.toFixed(2)} remaining pool. Continue?`
    );
  }
  toast(`Paid run · ≈$${estimate.toFixed(2)} on ${target}.`, "paid");
  return true;
}

function paidHint(profile) {
  if (state.mode !== "paid") return "";
  const paid = state.settings?.paid || state.paid || {};
  const backend = currentBackend();
  const estimate = paidEstimate(profile, backend);
  const monthly = Number(paid.monthly_usd ?? 10);
  const remaining = Number(paid.remaining_usd ?? monthly);
  const cap = Number(paid.job_cap_usd ?? 1);
  const cost = estimate > 0 ? `≈$${estimate.toFixed(2)} this run` : "unmetered";
  const health = backend ? state.backendHealth[backend.id] : null;
  const offline = health && !health.ok ? " · backend offline" : "";
  return `${cost} · $${remaining.toFixed(2)} of $${monthly.toFixed(2)} pool · cap $${cap.toFixed(2)}${offline}`;
}

function renderGenerateLabel() {
  const button = $("#btn-generate");
  if (!button) return;
  const profile = selectedProfile();
  const backend = currentBackend();
  const estimate = paidEstimate(profile, backend);
  const paidRun = profile?.tier === "paid" || backend?.tier === "paid";
  if (paidRun && estimate > 0) {
    const label = document.createElement("span");
    label.textContent = "Generate";
    const chip = document.createElement("span");
    chip.className = "est-chip";
    chip.title = "Estimated paid cost for this run";
    chip.append(uiIcon("coin"), document.createTextNode(`≈$${estimate.toFixed(2)}`));
    button.replaceChildren(label, chip);
  } else {
    setButtonLabel(button, "Generate");
  }
}

function updateComposerHint() {
  const profile = selectedProfile();
  const hint = $("#composer-hint");
  const count = $("#prompt-count");
  if (count) count.textContent = String($("#prompt").value.length);
  if (!hint) return;
  if (!profile) {
    hint.textContent = "";
    renderGenerateLabel();
    return;
  }
  const expected = state.expectedRefs.length;
  const attached = attachedUploads();
  let text;
  if (expected) {
    const missing = missingRecipeRefLabels();
    if (missing.length) {
      text = `${attached.length} of ${expected} recipe reference${expected === 1 ? "" : "s"} attached — replace ${missing.join(", ")}.`;
    } else if (attached.length < expected) {
      text = `${attached.length} of ${expected} recipe references attached — attach them in order, Ref 1 first.`;
    } else if (!uploadsMatchRecipe(state.expectedRefs)) {
      text = `Attached files differ from the recipe (${recipeRefLabels()}). Replace them or generate anyway.`;
    } else {
      text = `${expected} recipe reference${expected === 1 ? "" : "s"} attached. Ready to generate.`;
    }
  } else if (profile.requires_input && !attached.length) {
    text = Number(profile.max_inputs) > 1
      ? `Attach 1–${profile.max_inputs} images above to use this profile.`
      : "Attach an image or video above to use this profile.";
  } else if (profile.requires_input && attached.length) {
    text = Number(profile.max_inputs) > 1
      ? `${attached.length} of ${profile.max_inputs} references attached. Ready to generate.`
      : "Input attached. Ready to generate.";
  } else {
    text = "Tip: open Advanced to control size, steps, or seed.";
  }
  const paid = paidHint(profile);
  hint.textContent = paid ? `${text} · ${paid}` : text;
  renderGenerateLabel();
}

function collectParams() {
  const params = {};
  const skipWeights = weightsMode() === "default";
  for (const field of state.fields) {
    if (skipWeights && WEIGHT_KEYS.has(field.key)) continue;
    const el = document.getElementById("param-" + field.key);
    if (!el) continue;
    if (field.type === "bool") params[field.key] = el.checked;
    else if (field.type === "int") params[field.key] = el.value === "" ? field.default : parseInt(el.value, 10);
    else if (field.type === "float") params[field.key] = el.value === "" ? field.default : parseFloat(el.value);
    else params[field.key] = el.value;
  }
  return params;
}

function populateTelegramProfiles() {
  const select = $("#telegram-profile");
  if (!select) return;
  const current = state.settings?.telegram_default_profile || "sdxl_fast";
  // Telegram intake runs without a spend confirmation, so keep it on Local
  // profiles even while the studio is scoped to Paid.
  const localProfiles = state.profileCache.local || [];
  select.innerHTML = "";
  appendProfileOptions(select, localProfiles, { withTier: false });
  if (localProfiles.some((p) => p.id === current)) select.value = current;
}

/* ---------- output presets ---------- */

function renderPresets(profile) {
  const row = $("#presets-row");
  row.innerHTML = "";
  state.presetPicks = {};
  const axes = profile?.presets || {};
  const order = ["quality", "aspect", "creativity"];
  for (const axis of order) {
    const spec = axes[axis];
    if (!spec) continue;
    const wrap = document.createElement("div");
    wrap.className = "field preset-field";
    const label = document.createElement("span");
    label.className = "lbl";
    label.id = "preset-label-" + axis;
    label.textContent = spec.label || axis;
    const select = document.createElement("select");
    select.id = "preset-" + axis;
    select.className = "preset-native";
    select.setAttribute("aria-labelledby", label.id);
    for (const option of spec.options) {
      const opt = document.createElement("option");
      opt.value = option.value;
      opt.textContent = option.label;
      select.appendChild(opt);
    }
    select.value = spec.default || spec.options[0]?.value;
    state.presetPicks[axis] = select.value;
    select.addEventListener("change", () => {
      syncPresetSegment(axis);
      onPresetChange(axis, select.value);
    });
    wrap.append(label, select);
    // Few options read best as a segmented control; the select stays the source of truth.
    if (spec.options.length <= 5) {
      const seg = document.createElement("div");
      seg.className = "seg fill preset-seg";
      seg.id = "preset-seg-" + axis;
      seg.setAttribute("role", "group");
      seg.setAttribute("aria-labelledby", label.id);
      for (const option of spec.options) {
        const button = document.createElement("button");
        button.type = "button";
        button.dataset.value = option.value;
        button.textContent = String(option.label).split(" · ")[0];
        button.title = option.label;
        button.addEventListener("click", () => {
          if (select.value === option.value) return;
          select.value = option.value;
          select.dispatchEvent(new Event("change", { bubbles: true }));
        });
        seg.appendChild(button);
      }
      wrap.appendChild(seg);
    } else {
      select.classList.remove("preset-native");
    }
    row.appendChild(wrap);
    syncPresetSegment(axis);
  }
}

function syncPresetSegment(axis) {
  const select = document.getElementById("preset-" + axis);
  const seg = document.getElementById("preset-seg-" + axis);
  if (!select || !seg) return;
  for (const button of seg.querySelectorAll("button")) {
    const on = button.dataset.value === select.value;
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", String(on));
  }
}

function setParamValue(key, value) {
  const el = document.getElementById("param-" + key);
  if (el && value !== undefined && value !== null) el.value = value;
}

async function syncPresetDims({ force = false, keys = null } = {}) {
  const profile = selectedProfile();
  if (!profile) return;
  if (state.sizeManual && !force) return;
  const requestId = ++state.dimsRequest;
  try {
    const data = await api("/api/profiles/" + encodeURIComponent(profile.id) + "/resolve", {
      method: "POST",
      json: { presets: state.presetPicks, params: {} },
    });
    if (requestId !== state.dimsRequest) return;
    if (selectedProfile()?.id !== profile.id) return;
    const params = data.params || {};
    // Width/height mirror the size presets. On a preset change the caller also
    // names the sampler keys that axis owns (steps, frames, CFG), so a recipe
    // or an edited Advanced value is not flattened back to the default.
    for (const [key, value] of Object.entries(params)) {
      if (keys ? !keys.has(key) : key !== "width" && key !== "height") continue;
      setParamValue(key, value);
    }
  } catch (error) {
    console.warn("preset dims failed", error);
  }
}

function onPresetChange(axis, value) {
  state.presetPicks[axis] = value;
  state.sizeManual = false;
  const option = selectedProfile()?.presets?.[axis]?.options
    ?.find((item) => item.value === value);
  const keys = new Set(axis === "creativity" ? [] : ["width", "height"]);
  for (const key of Object.keys(option?.params || {})) keys.add(key);
  syncPresetDims({ force: true, keys });
}

/* Width/height are a second view of the aspect/size presets. Editing them
   switches the relevant pickers to Custom so the labels stay honest. */
function onManualSize() {
  state.sizeManual = true;
  state.dimsRequest += 1;
  const profile = selectedProfile();
  if (!profile) return;
  for (const axis of ["aspect", "quality"]) {
    const spec = profile.presets?.[axis];
    if (!spec) continue;
    const options = spec.options || [];
    const custom = options.find((option) => option.free || option.value === "custom");
    if (!custom) continue;
    if (axis === "quality" && !options.some((option) => option.size !== undefined)) {
      continue;
    }
    const select = document.getElementById("preset-" + axis);
    if (select && select.value !== custom.value) {
      select.value = custom.value;
      state.presetPicks[axis] = custom.value;
      syncPresetSegment(axis);
    }
  }
}

/* ---------- LoRAs ---------- */

async function loadLoras() {
  const profile = selectedProfile();
  if (!profile) return;
  try {
    const data = await api("/api/loras?profile=" + encodeURIComponent(profile.id));
    state.loras = (data.loras || []).filter((l) => !l.builtin && l.installed);
  } catch (error) {
    state.loras = [];
  }
  renderLoraPanel();
}

function renderLoraPanel() {
  const panel = $("#lora-panel");
  const mode = $("#lora-mode").value;
  const profile = selectedProfile();
  if (!profile || !profile.supports_loras || mode === "off" || mode === "auto") {
    panel.classList.add("hidden");
    panel.innerHTML = "";
    return;
  }
  panel.classList.remove("hidden");
  panel.innerHTML = "";
  if (!state.loras.length) {
    const empty = document.createElement("div");
    empty.className = "lora-empty";
    empty.textContent = "Catalogue is empty for this profile. Add one with: kiyora lora add …";
    panel.appendChild(empty);
    return;
  }
  for (const lora of state.loras) {
    const row = document.createElement("label");
    row.className = "lora-row";

    const check = document.createElement("input");
    check.type = "checkbox";
    check.dataset.loraId = lora.id;
    check.checked = Boolean(state.loraPicks[lora.id]?.checked);
    check.addEventListener("change", () => {
      state.loraPicks[lora.id] = {
        checked: check.checked,
        weight: state.loraPicks[lora.id]?.weight ?? lora.weight_default,
      };
    });

    const text = document.createElement("div");
    const name = document.createElement("span");
    name.textContent = lora.id;
    const sub = document.createElement("small");
    const reason = state.loraReasons[lora.id];
    sub.textContent = [lora.kind, lora.tags.join(", "), reason ? "· " + reason : null]
      .filter(Boolean).join(" ");
    text.append(name, sub);

    const weight = document.createElement("input");
    weight.type = "number";
    weight.min = lora.weight_range?.[0] ?? 0;
    weight.max = lora.weight_range?.[1] ?? 1;
    weight.step = "0.05";
    weight.value = state.loraPicks[lora.id]?.weight ?? lora.weight_default;
    weight.title = "weight";
    weight.addEventListener("change", () => {
      state.loraPicks[lora.id] = {
        checked: state.loraPicks[lora.id]?.checked ?? false,
        weight: parseFloat(weight.value),
      };
    });

    row.append(check, text, weight);
    panel.appendChild(row);
  }
}

async function refreshLoraSuggestions() {
  const profile = selectedProfile();
  const prompt = $("#prompt").value.trim();
  if (!profile || !prompt) return;
  try {
    const data = await api(
      "/api/loras/suggest?profile=" + encodeURIComponent(profile.id) +
      "&prompt=" + encodeURIComponent(prompt)
    );
    state.loraReasons = {};
    state.loraPicks = {};
    for (const s of data.suggestions || []) {
      state.loraReasons[s.id] = s.reason;
      state.loraPicks[s.id] = { checked: true, weight: s.weight };
    }
    renderLoraPanel();
  } catch (error) {
    console.warn("lora suggest failed", error);
  }
}

function selectedLoras() {
  return Object.entries(state.loraPicks)
    .filter(([, value]) => value?.checked)
    .map(([id, value]) => ({ id, weight: value.weight }));
}

/* ---------- uploads ---------- */

function maxUploads() {
  const profile = selectedProfile();
  return profile ? Number(profile.max_inputs || 0) : 0;
}

function nextRecipeApplyToken() {
  state.recipeApplyToken = (Number(state.recipeApplyToken) || 0) + 1;
  return state.recipeApplyToken;
}

function invalidateRecipeApply() {
  state.referenceReplaceTarget = null;
  nextRecipeApplyToken();
}

function isAttachedUpload(upload) {
  return Boolean(upload && !upload.missing_ref && upload.id);
}

function attachedUploads() {
  return (state.uploads || []).filter(isAttachedUpload);
}

function recipePlaceholder(ref) {
  return {
    missing_ref: true,
    id: "",
    kind: ref?.kind || "unknown",
    original_name: ref?.name || "",
  };
}

function placeReferenceUpload(upload, target = null) {
  if (target) {
    const chosen = state.uploads.findIndex(
      (item) => item === target && item?.missing_ref,
    );
    if (chosen >= 0) {
      state.uploads[chosen] = upload;
      return chosen + 1;
    }
  }
  const slot = state.uploads.findIndex((item) => item?.missing_ref);
  if (slot >= 0) {
    state.uploads[slot] = upload;
    return slot + 1;
  }
  state.uploads.push(upload);
  return state.uploads.length;
}

function uploadUrl(upload) {
  return withToken("/media/inputs/" + upload.id);
}

function moveUpload(index, delta) {
  const target = index + delta;
  if (target < 0 || target >= state.uploads.length) return;
  invalidateRecipeApply();
  const [item] = state.uploads.splice(index, 1);
  state.uploads.splice(target, 0, item);
  renderPreview();
}

function syncReferenceSurface(profile = selectedProfile()) {
  const dropzone = $("#dropzone");
  const needsInput = Boolean(profile?.requires_input);
  if (dropzone) {
    dropzone.classList.toggle("hidden", !needsInput && !state.uploads.length);
  }
  if (profile) renderProfileWarnings(profile);
}

function renderPreview() {
  const preview = $("#input-preview");
  const inner = $("#drop-inner");
  if (!preview || !inner) return;
  syncReferenceSurface();
  preview.innerHTML = "";
  const uploads = state.uploads;
  const attached = attachedUploads();
  if (!uploads.length) {
    preview.classList.add("hidden");
    inner.classList.remove("hidden");
    updateComposerHint();
    return;
  }
  inner.classList.add("hidden");
  preview.classList.remove("hidden");
  preview.classList.add("preview-strip");
  const max = maxUploads();
  if (max > 1) {
    const count = document.createElement("p");
    count.className = "tiny muted preview-count";
    count.textContent = `${attached.length} / ${max} references`;
    preview.appendChild(count);
  }
  const grid = document.createElement("div");
  grid.className = "preview-grid";
  uploads.forEach((upload, index) => {
    const card = document.createElement("figure");
    card.className = "preview-item";
    if (upload.missing_ref) {
      card.classList.add("missing");
      const placeholder = document.createElement("div");
      placeholder.className = "file-chip preview-missing";
      placeholder.append(uiIcon("file"), document.createTextNode("Needs replacement"));
      card.appendChild(placeholder);
    } else if (upload.kind === "image") {
      const img = document.createElement("img");
      img.src = uploadUrl(upload);
      img.alt = upload.original_name || "reference";
      card.appendChild(img);
    } else if (upload.kind === "video") {
      const video = document.createElement("video");
      video.src = uploadUrl(upload);
      video.muted = true;
      video.controls = true;
      card.appendChild(video);
    } else {
      const chip = document.createElement("div");
      chip.className = "file-chip";
      const fileName = document.createElement("span");
      fileName.textContent = upload.original_name || upload.id;
      chip.append(uiIcon("file"), fileName);
      card.appendChild(chip);
    }
    if (max > 1) {
      const tag = document.createElement("b");
      tag.className = "preview-tag";
      tag.textContent = "Ref " + (index + 1);
      card.appendChild(tag);
    }
    const name = document.createElement("figcaption");
    name.textContent = upload.original_name || upload.id || "Missing reference";
    name.title = upload.original_name || upload.id || "Missing reference";
    card.appendChild(name);

    const actions = document.createElement("div");
    actions.className = "preview-actions";
    if (upload.missing_ref) {
      const replace = document.createElement("button");
      replace.type = "button";
      replace.className = "ghost small";
      replace.textContent = "Replace";
      replace.title = "Attach a replacement reference";
      replace.setAttribute("aria-label", replace.title);
      replace.addEventListener("click", (event) => {
        event.stopPropagation();
        state.referenceReplaceTarget = upload;
        $("#file-input").click();
      });
      actions.appendChild(replace);
      card.appendChild(actions);
      grid.appendChild(card);
      return;
    }
    if (uploads.length > 1) {
      const earlier = document.createElement("button");
      earlier.type = "button";
      earlier.className = "ghost small";
      earlier.appendChild(uiIcon("prev"));
      earlier.title = "Move earlier";
      earlier.setAttribute("aria-label", earlier.title);
      earlier.disabled = index === 0;
      earlier.addEventListener("click", (event) => {
        event.stopPropagation();
        moveUpload(index, -1);
      });
      const later = document.createElement("button");
      later.type = "button";
      later.className = "ghost small";
      later.appendChild(uiIcon("next"));
      later.title = "Move later";
      later.setAttribute("aria-label", later.title);
      later.disabled = index === uploads.length - 1;
      later.addEventListener("click", (event) => {
        event.stopPropagation();
        moveUpload(index, 1);
      });
      actions.append(earlier, later);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost small";
    remove.appendChild(uiIcon("close"));
    remove.title = "Remove";
    remove.setAttribute("aria-label", remove.title);
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      invalidateRecipeApply();
      state.uploads.splice(index, 1);
      renderPreview();
    });
    actions.appendChild(remove);
    card.appendChild(actions);
    grid.appendChild(card);
  });
  if (max > 1 && (attached.length < max || uploads.some((upload) => upload.missing_ref))) {
    const add = document.createElement("button");
    add.type = "button";
    add.className = "preview-add";
    add.textContent = "+";
    add.title = "Add a reference";
    add.addEventListener("click", (event) => {
      event.stopPropagation();
      state.referenceReplaceTarget = null;
      $("#file-input").click();
    });
    grid.appendChild(add);
  }
  preview.appendChild(grid);
  updateComposerHint();
}

async function uploadFiles(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  const profile = selectedProfile();
  const kind = profile?.requires_input;
  const max = Number(profile?.max_inputs || 0);
  if (!max) return toast("Choose a profile that takes an input first.", "error");
  if (kind && files.some((file) => file.type && !file.type.startsWith(kind + "/"))) {
    return toast("This profile needs " + (kind === "video" ? "a video" : "an image") + ".", "error");
  }
  const requestedTarget = state.referenceReplaceTarget || null;
  state.referenceReplaceTarget = null;
  if (
    requestedTarget
    && !state.uploads.some(
      (item) => item === requestedTarget && item?.missing_ref,
    )
  ) {
    return toast("That reference slot changed. Choose Replace again.", "error");
  }
  const target = requestedTarget;
  const room = Math.max(0, max - (max === 1 ? 0 : attachedUploads().length));
  if (room <= 0) {
    return toast(
      `This profile takes up to ${max} ${kind}${max === 1 ? "" : "s"}.`,
      "error",
    );
  }
  invalidateRecipeApply();
  const uploadToken = state.recipeApplyToken;
  if (max === 1 && !target) state.uploads = [];
  const accepted = files.slice(0, room);
  if (accepted.length < files.length) {
    toast(`Only ${room} more ${room === 1 ? "file fits" : "files fit"} here; extras were skipped.`, "error");
  }
  for (const file of accepted) {
    const form = new FormData();
    form.append("file", file);
    toast("Uploading " + file.name + "…");
    try {
      const upload = await api("/api/uploads", { method: "POST", body: form });
      if (uploadToken !== state.recipeApplyToken) return;
      placeReferenceUpload(upload, target);
    } catch (error) {
      if (uploadToken !== state.recipeApplyToken) return;
      toast("Upload failed: " + error.message, "error");
      break;
    }
  }
  if (uploadToken !== state.recipeApplyToken) return;
  state.uploads = state.uploads.slice(0, max);
  renderPreview();
  const attached = attachedUploads().length;
  if (attached) {
    toast(`${attached} reference${attached === 1 ? "" : "s"} attached`, "ok");
  }
}

function profileAcceptsReference(profile, kind) {
  return Boolean(
    profile?.available
    && !profile.utility
    && profile.kind === kind
    && profile.requires_input === kind
    && Number(profile.max_inputs) >= 1
  );
}

function consumeGalleryReference() {
  const marker = new URLSearchParams(location.search).get("reference");
  if (marker !== "gallery") return;
  updateUrl({ reference: null });
  let handoff = null;
  try {
    const raw = sessionStorage.getItem(GALLERY_HANDOFF_KEY);
    sessionStorage.removeItem(GALLERY_HANDOFF_KEY);
    handoff = raw ? JSON.parse(raw) : null;
  } catch {
    toast("Could not read the gallery reference. Return to Outputs and try again.", "error");
    return;
  }
  if (!handoff || handoff.mode !== state.mode) {
    toast("Gallery reference scope changed. Return to Outputs and try again.", "error");
    return;
  }
  const upload = handoff.upload;
  const kind = upload?.kind;
  if (!upload?.id || !["image", "video"].includes(kind)) {
    toast("The gallery reference is missing or unsupported. Nothing was attached.", "error");
    return;
  }
  const profile = selectedProfile();
  const name = upload.original_name || kind;
  if (!profileAcceptsReference(profile, kind)) {
    // Keep the selected profile and stage the reference so a compatible
    // profile can pick it up when the user chooses one.
    invalidateRecipeApply();
    state.uploads = [upload];
    renderPreview();
    toast(
      `${name} attached as Ref 1. Choose a profile that accepts this ` +
        `${kind} reference to use it.`,
      "ok",
    );
    return;
  }
  const max = Number(profile.max_inputs || 0);
  if (max > 1 && attachedUploads().length >= max) {
    toast(
      `The selected profile accepts at most ${max} ${kind} reference` +
        (max === 1 ? "" : "s") + ". Nothing was attached.",
      "error",
    );
    return;
  }
  invalidateRecipeApply();
  if (max === 1) state.uploads = [];
  const slot = placeReferenceUpload(upload);
  renderPreview();
  toast(
    `${name} attached as Ref ${slot}. ` +
      "Review the prompt, then Generate.",
    "ok",
  );
}

/* ---------- jobs ---------- */

function styleHasOwnText(style) {
  return /[\p{L}\p{N}]/u.test(String(style || "").replace(/\{prompt\}/g, ""));
}

async function generate() {
  if (state.modeSwitching > 0) {
    return toast("Switching scope — try again in a moment.", "error");
  }
  const profile = selectedProfile();
  const prompt = $("#prompt").value.trim();
  const recipe = activeRecipe();
  const style = String(recipe?.style || "");
  const styleNegative = String(recipe?.style_negative || "");
  if (!profile) return toast("Choose a profile first.", "error");
  if (!prompt && !profile.prompt_optional && !styleHasOwnText(style)) {
    return toast("Write a prompt first.", "error");
  }
  if (profile.requires_input && !attachedUploads().length) {
    return toast("This profile needs an image or video input.", "error");
  }
  if (
    state.expectedRefs.length
    && !uploadsMatchRecipe(state.expectedRefs)
    && !confirm(
      `This recipe expects ${recipeRefLabels()}, but the attached references differ.\n\n` +
      "Generate with the attached files anyway?"
    )
  ) {
    return;
  }
  const backend = currentBackend();
  if (!backend) {
    return toast(
      state.backends.length
        ? `No ${modeLabel(state.mode).toLowerCase()} backend is configured.`
        : "Backends are still loading — try again in a moment.",
      "error",
    );
  }
  const backendId = backend.id;
  if (!confirmPaidRun(profile, backend, "this run")) return;
  const button = $("#btn-generate");
  button.disabled = true;
  button.textContent = "Queuing…";
  const inputIds = Number(profile.max_inputs || 0) > 0
    ? attachedUploads().map((upload) => upload.id)
    : [];
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      json: {
        profile: profile.id,
        prompt: prompt || (recipe?.style ? "" : profile.name),
        style,
        style_negative: styleNegative,
        negative: $("#negative").value,
        params: collectParams(),
        presets: state.presetPicks,
        session: null,
        input_id: inputIds[0] || null,
        inputs: inputIds,
        backend: backendId,
        lora_mode: $("#lora-mode").value,
        loras: ["suggest", "manual"].includes($("#lora-mode").value) ? selectedLoras() : [],
        notify_discord: $("#notify-discord").checked,
        notify_telegram: $("#notify-telegram").checked,
        recipe_id: recipe?.id || null,
        recipe_name: recipe?.name || null,
      },
    });
    trackLatestJob(job);
    renderJob(job);
    watchJob(job.id);
    updateUrl({ job: job.id });
    loadHistory();
    refreshPaidStatus();
    toast("Queued " + job.id.slice(0, 8), "ok");
  } catch (error) {
    toast("Could not queue: " + error.message, "error");
  } finally {
    button.disabled = false;
    renderGenerateLabel();
  }
}

function stopWatching() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  if (state.poller) {
    clearInterval(state.poller);
    state.poller = null;
  }
  state.watchedJobId = null;
}

function watchJob(id) {
  stopWatching();
  state.watchedJobId = id;
  const url = "/api/jobs/" + id + "/events" + (state.token ? "?token=" + encodeURIComponent(state.token) : "");
  let finished = false;
  const finish = () => {
    if (finished || state.watchedJobId !== id) return;
    finished = true;
    stopWatching();
    loadHistory();
    loadMetrics();
    refreshPaidStatus();
  };

  if ("EventSource" in window) {
    const source = new EventSource(url);
    state.eventSource = source;
    source.onmessage = (event) => {
      if (finished || state.eventSource !== source || state.watchedJobId !== id) return;
      try {
        const job = JSON.parse(event.data);
        if (job.id !== id || state.currentJob?.id !== id) return;
        renderJob(job);
        if (jobCanFinishWatch(job)) finish();
      } catch (error) {
        console.warn("bad SSE payload", error);
      }
    };
    source.onerror = () => {
      if (state.eventSource !== source || state.watchedJobId !== id) return;
      source.close();
      if (state.eventSource === source) state.eventSource = null;
      if (!finished) pollJob(id, finish);
    };
  } else {
    pollJob(id, finish);
  }
}

function pollJob(id, finish) {
  if (state.poller) clearInterval(state.poller);
  state.poller = setInterval(async () => {
    if (state.watchedJobId !== id) return;
    try {
      const job = await api("/api/jobs/" + id);
      if (state.watchedJobId !== id || state.currentJob?.id !== id) return;
      renderJob(job);
      if (jobCanFinishWatch(job)) finish();
    } catch (error) {
      console.warn("poll failed", error);
    }
  }, 1200);
}

function addSetting(container, label, value) {
  if (value === null || value === undefined || value === "") return;
  const row = document.createElement("div");
  row.className = "result-setting";
  const key = document.createElement("span");
  key.textContent = label;
  const val = document.createElement("b");
  val.textContent = String(value);
  row.append(key, val);
  container.appendChild(row);
}

function presetText(profile, axis, value) {
  const spec = profile && profile.presets && profile.presets[axis];
  const option = (spec?.options || []).find((item) => item.value === value);
  return option ? option.label : value;
}

function renderJobDetails(job) {
  const details = $("#result-details");
  if (!details) return;
  details.classList.remove("hidden");

  $("#result-prompt").textContent = job.prompt || "(no prompt)";
  const negative = $("#result-negative");
  const negativeText = $("#result-negative-text");
  const neg = String(job.negative || "").trim();
  negative.classList.toggle("hidden", !neg);
  negativeText.innerHTML = "";
  if (neg) {
    const label = document.createElement("b");
    label.textContent = "Negative: ";
    negativeText.append(label, document.createTextNode(neg));
  }

  const settings = $("#result-settings");
  settings.innerHTML = "";
  const profile = state.allProfiles.find((item) => item.id === job.profile);
  addSetting(settings, "Profile", profile ? `${profile.name} (${job.profile})` : job.profile);
  const recipeName = job.recipe_name
    || (job.recipe_id ? state.recipes.find((item) => item.id === job.recipe_id)?.name : null);
  if (recipeName) addSetting(settings, "Recipe", recipeName);

  const params = job.params || {};
  const presets = params.presets || {};
  for (const [axis, value] of Object.entries(presets)) {
    const spec = profile?.presets?.[axis];
    addSetting(settings, spec?.label || axis, presetText(profile, axis, value));
  }

  if (params.width && params.height) {
    addSetting(settings, "Size", `${params.width} × ${params.height}`);
  }
  const skip = new Set([
    "loras", "lora_mode", "presets", "trigger_injected", "prompt", "negative",
    "width", "height", "filename_prefix",
  ]);
  const labels = {
    steps: "Steps", cfg: "CFG", guidance: "Guidance", length: "Frames",
    strength: "Strength", seed: "Seed", upscale_model: "Upscale model",
    checkpoint: "Checkpoint", fps: "FPS",
  };
  for (const [key, value] of Object.entries(params)) {
    if (skip.has(key) || value === null || value === undefined || value === "") continue;
    if (typeof value === "object") continue;
    let display = value;
    if (key === "seed" && Number(value) === -1) display = "random";
    addSetting(settings, labels[key] || key.replace(/_/g, " "), display);
  }
  if (params.lora_mode && params.lora_mode !== "off") {
    addSetting(settings, "LoRA mode", params.lora_mode);
  }
  if (job.loras && job.loras.length) {
    addSetting(settings, "LoRA", job.loras
      .map((item) => `${item.id} × ${item.weight ?? "?"}`)
      .join(", "));
  }
  if (params.trigger_injected && params.trigger_injected.length) {
    addSetting(settings, "Trigger added", params.trigger_injected.join(", "));
  }
  addSetting(settings, "Backend", job.backend || "local");
  if (job.paid) {
    const cost = job.paid.actual_usd ?? job.paid.estimated_usd;
    addSetting(settings, "Paid", `$${Number(cost).toFixed(2)} · ${job.paid.state}`);
  }
  if (job.session) addSetting(settings, "Session", job.session);
  addSetting(settings, "Source", job.source);
  if (job.metrics?.total_ms) addSetting(settings, "Duration", formatMs(job.metrics.total_ms));
  if (job.created_at) addSetting(settings, "Created", new Date(job.created_at).toLocaleString());
}

function renderFavoriteButton(job) {
  const button = $("#btn-favorite");
  if (!button) return;
  const hasOutput = Boolean(job && job.outputs && job.outputs.length);
  button.classList.toggle("hidden", !hasOutput);
  const favorite = Boolean(job && job.favorite);
  button.classList.toggle("on", favorite);
  button.setAttribute("aria-pressed", String(favorite));
  button.title = favorite ? "Remove from favorites" : "Favorite result";
  button.setAttribute("aria-label", `Favorite ${job ? jobTitle(job) : "result"}`);
  const pending = Boolean(job && state.favoritePending?.has(job.id));
  if (pending) {
    button.setAttribute("aria-disabled", "true");
    button.setAttribute("aria-busy", "true");
  } else {
    button.removeAttribute("aria-disabled");
    button.removeAttribute("aria-busy");
  }
}

function renderJob(job) {
  const previousId = state.currentJob && state.currentJob.id;
  state.currentJob = job;
  if (!isTerminal(job.status)) kickBrandProgress(true);
  if (previousId !== job.id) {
    resultResetView();
    clearResultNav(job.id);
    document.querySelector(".stagecol.result")?.classList.add("is-active");
  }
  if (job.id === state.latestJobId) {
    state.latestJob = job;
    state.latestStatus = job.status;
    renderLatestStatus();
    if (chatDrawerOpen() && isTerminal(job.status)) loadChatSuggestions();
  }

  const progressWrap = $("#progress-wrap");
  const bar = $("#progress-bar");
  const terminal = isTerminal(job.status);
  const cancellation = job.cancellation || {};
  const recoveryState = cancellation.state || null;
  const recoveryVisible = terminal && Boolean(recoveryState);
  if (recoveryVisible) {
    progressWrap.classList.remove("hidden");
    if (recoveryState === "recovering") {
      bar.classList.add("indeterminate");
      bar.style.width = "35%";
      $("#progress-label").textContent = "confirming runtime cleanup…";
      $("#progress-eta").textContent = cancellation.attempts
        ? `attempt ${cancellation.attempts}`
        : "server still owns recovery";
    } else {
      bar.classList.remove("indeterminate");
      bar.style.width = "100%";
      $("#progress-label").textContent = recoveryState === "confirmed"
        ? "cancelled · cleanup confirmed"
        : "cancelled · cleanup unconfirmed";
      $("#progress-eta").textContent = cancellation.reason || "";
    }
    $("#progress-warning").classList.add("hidden");
    $("#progress-resources").classList.toggle(
      "hidden",
      recoveryState !== "recovering",
    );
    if (recoveryState === "recovering") refreshResources();
  } else if (!terminal && ["queued", "running"].includes(job.status)) {
    progressWrap.classList.remove("hidden");
    const post = Boolean(job.progress_max && job.progress_value >= job.progress_max);
    if (post) {
      bar.classList.remove("indeterminate");
      bar.style.width = "100%";
      $("#progress-label").textContent = "decoding / finalizing…";
    } else if (job.progress_max && job.progress_value !== undefined) {
      bar.classList.remove("indeterminate");
      bar.style.width = Math.min(100, Math.round((100 * job.progress_value) / job.progress_max)) + "%";
      $("#progress-label").textContent = `step ${job.progress_value} / ${job.progress_max}`;
    } else {
      bar.classList.add("indeterminate");
      $("#progress-label").textContent =
        job.status === "queued"
          ? `queued${job.queue_position ? " · position " + job.queue_position : ""}`
          : "starting…";
    }
    const bits = [];
    if (job.elapsed_ms) bits.push("elapsed " + formatMs(job.elapsed_ms));
    if (post) bits.push("post-sampling");
    else if (job.eta_s) bits.push("ETA ~" + formatMs(job.eta_s * 1000));
    else if (job.status === "running" && job.progress_value > 0) bits.push("estimating…");
    $("#progress-eta").textContent = bits.join(" · ");

    const decodeMs = Number(job.post_sampling_ms) || 0;
    const longDecode = post && decodeMs >= POST_SAMPLING_WARN_MS;
    $("#progress-warning").classList.toggle("hidden", !longDecode);
    if (longDecode) {
      $("#progress-warning-text").textContent =
        `Decoding for ${formatMs(decodeMs)} — longer than usual. Stop and rerun as a draft if it is not moving.`;
    }
    $("#progress-resources").classList.remove("hidden");
    refreshResources();
  } else if (job.status === "succeeded") {
    // The transport bar carries the duration; the overlay is for live work only.
    progressWrap.classList.add("hidden");
    bar.classList.remove("indeterminate");
    bar.style.width = "100%";
    $("#progress-label").textContent = "complete";
    $("#progress-eta").textContent = job.metrics?.total_ms ? formatMs(job.metrics.total_ms) : "";
  } else {
    progressWrap.classList.add("hidden");
  }

  if (!["queued", "running"].includes(job.status)) {
    $("#progress-warning").classList.add("hidden");
    if (recoveryState !== "recovering") {
      $("#progress-resources").classList.add("hidden");
    }
  }

  const recoveryNotice = $("#job-recovery-notice");
  const recoveryText = $("#job-recovery-text");
  const recoveryButton = $("#btn-retry-runtime-recovery");
  const releaseButton = $("#btn-release-runtime-recovery");
  recoveryNotice.classList.toggle("hidden", !recoveryVisible);
  recoveryNotice.dataset.state = recoveryState || "";
  const recoveryActionVisible = Boolean(
    recoveryState === "unconfirmed" && cancellation.can_retry
  );
  const recoveryReleaseVisible = Boolean(
    recoveryState === "recovering" && job.engine === "stable_diffusion_cpp"
  );
  const recoveryActionBusy = Boolean(
    state.runtimeRecoveryActionId === job.id
    && (recoveryActionVisible || recoveryReleaseVisible)
  );
  recoveryButton.classList.toggle("hidden", !recoveryActionVisible);
  recoveryButton.disabled = recoveryActionBusy;
  recoveryButton.textContent = recoveryActionBusy
    ? "Retrying…"
    : "Retry cleanup";
  if (releaseButton) {
    releaseButton.classList.toggle("hidden", !recoveryReleaseVisible);
    releaseButton.disabled = recoveryActionBusy;
    releaseButton.textContent = recoveryActionBusy
      ? "Freeing…"
      : "Free the queue";
  }
  if (recoveryState === "recovering") {
    recoveryText.textContent = recoveryReleaseVisible
      ? "The job stopped. Runtime cleanup is still being confirmed by the server, or free the queue if the server is unreachable. The server may still be rendering."
      : "The job stopped. Runtime cleanup is still being confirmed by the server.";
  } else if (recoveryState === "confirmed") {
    recoveryText.textContent = "The job stopped and runtime cleanup was confirmed.";
  } else if (recoveryState === "unconfirmed" && cancellation.can_retry) {
    recoveryText.textContent =
      "The job stopped, but runtime cleanup was not confirmed. Retry while this server still owns it.";
  } else if (recoveryState === "unconfirmed") {
    recoveryText.textContent =
      "The saved job records unconfirmed cleanup, but this server no longer owns a recovery operation.";
  }

  const media = $("#result-media");
  const empty = $("#result-empty");
  const actions = $("#result-actions");
  const errorBox = $("#result-error");

  if (job.outputs && job.outputs.length) {
    media.innerHTML = "";
    empty.classList.add("hidden");
    media.classList.remove("hidden");
    actions.classList.remove("hidden");
    for (const [index, output] of job.outputs.entries()) {
      if (output.kind === "video") {
        const video = document.createElement("video");
        video.src = withToken(output.url);
        video.controls = true;
        video.autoplay = true;
        video.muted = true;
        video.loop = true;
        media.appendChild(video);
      } else if (output.kind === "image") {
        const figure = document.createElement("figure");
        figure.className = "result-output";
        const img = document.createElement("img");
        img.src = withToken(output.url);
        img.alt = job.prompt || "output";
        const bar = document.createElement("div");
        bar.className = "result-output-actions";
        const cmp = document.createElement("button");
        cmp.type = "button";
        cmp.className = "ghost small";
        cmp.textContent = "Compare";
        cmp.title = "Add this result to the A/B comparison";
        cmp.addEventListener("click", () => {
          compareOffer(compareItemFromJob(job, output, index));
        });
        bar.appendChild(cmp);
        figure.append(img, bar);
        media.appendChild(figure);
      } else {
        const link = document.createElement("a");
        link.href = withToken(output.url + "?download=1");
        link.className = "ghost";
        link.textContent = "Download " + output.path.split("/").pop();
        link.download = "";
        media.appendChild(link);
      }
    }
    const first = job.outputs[0];
    const download = $("#btn-download");
    download.href = withToken(first.url + "?download=1");
    download.setAttribute(
      "download",
      first.download_name || first.path.split("/").pop()
    );
  } else if (job.preview?.url) {
    empty.classList.add("hidden");
    media.classList.remove("hidden");
    const previewKey = `${job.id}:${job.preview.kind || "image"}:${job.preview.url}`;
    const existing = media.querySelector(".job-preview");
    if (!existing || existing.dataset.previewKey !== previewKey) {
      media.innerHTML = "";
      const figure = document.createElement("figure");
      figure.className = "job-preview";
      figure.dataset.previewKey = previewKey;
      let preview;
      if (job.preview.kind === "video") {
        preview = document.createElement("video");
        preview.src = withToken(job.preview.url);
        preview.controls = true;
        preview.autoplay = true;
        preview.muted = true;
        preview.loop = true;
        preview.playsInline = true;
      } else {
        preview = document.createElement("img");
        preview.src = withToken(job.preview.url);
      }
      preview.alt = `Live preview for ${job.prompt || "job"}`;
      const caption = document.createElement("figcaption");
      caption.textContent = "Live preview · final output is still pending";
      figure.append(preview, caption);
      media.appendChild(figure);
    } else {
      existing.querySelector("img, video").alt =
        `Live preview for ${job.prompt || "job"}`;
    }
    actions.classList.remove("hidden");
  } else {
    media.innerHTML = "";
    empty.classList.toggle(
      "hidden",
      job.status === "running"
        || job.status === "queued"
        || (job.status === "failed" && Boolean(job.error))
        || recoveryState === "recovering",
    );
    media.classList.add("hidden");
    actions.classList.remove("hidden");
  }
  const hasMedia = Boolean(media.querySelector?.("img, video"));
  $("#result-zoom")?.classList.toggle("hidden", !hasMedia);
  resultApplyView();

  if (job.status === "failed" && job.error) {
    errorBox.classList.remove("hidden");
    errorBox.innerHTML = "";
    errorBox.append(document.createTextNode(job.error + "\n"));
    const link = document.createElement("a");
    link.href = "/api/jobs/" + job.id + "/error" + (state.token ? "?token=" + encodeURIComponent(state.token) : "");
    link.target = "_blank";
    link.textContent = "Open full error log";
    errorBox.appendChild(link);
  } else {
    errorBox.classList.add("hidden");
    errorBox.textContent = "";
  }

  const cancelButton = $("#btn-cancel");
  cancelButton.classList.toggle("hidden", !["queued", "running"].includes(job.status));
  cancelButton.textContent = job.status === "queued" ? "Remove from queue" : "Stop";
  const deleteButton = $("#btn-delete");
  deleteButton.classList.toggle("hidden", !terminal);
  const hasOutput = Boolean(job.outputs && job.outputs.length);
  for (const id of [
    "btn-download",
    "btn-open-folder",
    "btn-use-input",
    "btn-upscale-2",
    "btn-describe-prompt",
  ]) {
    $("#" + id).classList.toggle("hidden", !hasOutput);
  }
  renderFavoriteButton(job);
  const recipeName = job.recipe_name
    || (job.recipe_id ? state.recipes.find((item) => item.id === job.recipe_id)?.name : null);
  const recipeBadge = $("#result-recipe-badge");
  recipeBadge.textContent = recipeName ? "Recipe · " + recipeName : "";
  recipeBadge.title = recipeName ? `Generated with recipe: ${recipeName}` : "";
  recipeBadge.classList.toggle("hidden", !recipeName);
  const recipeButton = $("#btn-save-result-recipe");
  const canSaveRecipe = hasOutput && job.status === "succeeded";
  recipeButton.classList.toggle("hidden", !canSaveRecipe);
  if (canSaveRecipe) {
    const updating = Boolean(job.recipe_id);
    recipeButton.textContent = updating ? "Update recipe" : "Save as recipe";
    recipeButton.title = updating
      ? `Update ${recipeName || "recipe"} with this result's setup`
      : "Save this result's setup as a recipe";
  }
  $("#result-icon-group").classList.toggle("hidden", !(hasOutput || terminal));
  const firstOutput = hasOutput ? job.outputs[0] : null;
  const revisable = terminal && firstOutput && ["image", "video"].includes(firstOutput.kind);
  $("#btn-describe-prompt").classList.toggle(
    "hidden",
    !(firstOutput && firstOutput.kind === "image"),
  );
  updateReviseButton();
  $("#btn-compare-parent").classList.toggle(
    "hidden",
    !(job.parent_id && firstOutput?.kind === "image"),
  );
  const reference = (job.inputs || []).find((item) => item.kind === "image");
  $("#btn-compare-reference").classList.toggle(
    "hidden",
    !(reference && firstOutput?.kind === "image"),
  );
  $("#revise-block").classList.toggle("hidden", !revisable);
  if (previousId !== job.id) {
    $("#revise-input").value = "";
  }
  $("#btn-retry").classList.toggle("hidden", !terminal);
  renderJobDetails(job);
  renderTransportMeta(job);
  ensureRevise(job);
  if (state.pendingCompareA && state.pendingCompareJobId === job.id) {
    if (job.status === "succeeded" && job.outputs?.length) {
      state.compare.a = state.pendingCompareA;
      state.compare.b = compareItemFromJob(job, job.outputs[0], 0);
      state.pendingCompareA = null;
      state.pendingCompareJobId = null;
      renderCompareTray();
      openCompare();
    } else if (terminal) {
      state.pendingCompareA = null;
      state.pendingCompareJobId = null;
    }
  }
  updateResultNav();
  if (previousId !== job.id) ensureResultNav(job.id);
  renderLatestStatus();
  renderKiyoraStatus();
}

// A `stale` nav only feeds the count and arrow state until the reply arrives;
// its neighbours may have been deleted, so ensureResultNav never returns it.
function clearResultNav(nextId = null) {
  const nav = state.resultNav;
  let step = 0;
  if (nextId && nav?.loaded && !nav.stale) {
    if (nav.newer?.id === nextId) step = -1;
    else if (nav.older?.id === nextId) step = 1;
  }
  state.resultNavToken = (Number(state.resultNavToken) || 0) + 1;
  state.resultNav = step
    ? {
        jobId: nextId,
        newer: null,
        older: null,
        position: nav.position + step,
        total: nav.total,
        limited: Boolean(nav.limited),
        loaded: true,
        stale: true,
      }
    : { jobId: null, newer: null, older: null, position: 0, total: 0, loaded: false };
  state.resultNavRequest = null;
}

function currentResultNav(jobId = state.currentJob?.id) {
  const nav = state.resultNav;
  if (!jobId || !nav || nav.jobId !== jobId || !nav.loaded) return null;
  return nav;
}

function ensureResultNav(jobId = state.currentJob?.id, { force = false } = {}) {
  if (!jobId) return Promise.resolve(null);
  if (!force) {
    const loaded = currentResultNav(jobId);
    if (loaded && !loaded.stale) return Promise.resolve(loaded);
    if (state.resultNavRequest?.jobId === jobId) {
      return state.resultNavRequest.promise;
    }
  }
  if (state.resultNav?.jobId !== jobId) {
    state.resultNav = { jobId, newer: null, older: null, position: 0, total: 0, loaded: false };
  } else if (force) {
    state.resultNav = { ...state.resultNav, stale: true };
  }
  const token = (Number(state.resultNavToken) || 0) + 1;
  state.resultNavToken = token;
  let request;
  const promise = api(scopedPath(`/api/jobs/${encodeURIComponent(jobId)}/neighbors`, "all"))
    .then((data) => {
      if (token !== state.resultNavToken || state.currentJob?.id !== jobId) return null;
      const nav = {
        jobId,
        newer: data?.newer || null,
        older: data?.older || null,
        position: Math.max(0, Number(data?.position) || 0),
        total: Math.max(0, Number(data?.total) || 0),
        limited: false,
        loaded: true,
      };
      state.resultNav = nav;
      updateResultNav();
      return nav;
    })
    .catch(async (error) => {
      if (token !== state.resultNavToken || state.currentJob?.id !== jobId) return null;
      const missing = error?.status === 404 || /404|not found/i.test(String(error?.message || ""));
      if (!missing) {
        console.warn("result navigation failed", error);
        return null;
      }
      try {
        const nav = await fallbackResultNav(jobId, token);
        if (nav && token === state.resultNavToken && state.currentJob?.id === jobId) {
          state.resultNav = nav;
          updateResultNav();
          return nav;
        }
      } catch (fallbackError) {
        console.warn("result navigation fallback failed", fallbackError);
      }
      return null;
    })
    .finally(() => {
      if (state.resultNavRequest === request) state.resultNavRequest = null;
    });
  request = { jobId, promise };
  state.resultNavRequest = request;
  updateResultNav();
  return promise;
}

async function fallbackResultNav(jobId, token) {
  const limit = 200;
  let offset = 0;
  let total = 0;
  let seen = 0;
  let position = 0;
  let newer = null;
  let older = null;
  let found = false;
  let complete = false;
  while (true) {
    const data = await api(
      scopedPath(`/api/jobs?limit=${limit}&offset=${offset}`, "all"),
    );
    if (token !== state.resultNavToken || state.currentJob?.id !== jobId) return null;
    const jobs = Array.isArray(data?.jobs) ? data.jobs : [];
    const reported = Number(data?.total);
    const responseComplete = data?.complete === true;
    if (responseComplete) {
      complete = true;
      if (Number.isFinite(reported) && reported >= 0) total = reported;
    } else if (Number.isFinite(reported) && reported >= 0) {
      total = Math.max(total, reported);
    }
    for (let index = 0; index < jobs.length; index += 1) {
      const job = jobs[index];
      seen += 1;
      if (!found) {
        if (job.id === jobId) {
          found = true;
          position = seen;
          older = jobs[index + 1] || null;
        } else {
          newer = job;
        }
      } else if (!older) {
        older = job;
      }
    }
    if (!jobs.length) break;
    const pageEnd = offset + jobs.length;
    if (responseComplete) {
      if (pageEnd >= total) break;
      if (found && older) break;
    } else if (jobs.length < limit) {
      break;
    }
    offset = pageEnd;
  }
  if (!found) return null;
  const limited = !complete && seen >= 1000;
  return {
    jobId,
    newer,
    older,
    position,
    total: total || seen,
    limited,
    loaded: true,
  };
}

function refreshResultNav() {
  const jobId = state.currentJob?.id;
  if (jobId) return ensureResultNav(jobId, { force: true });
  updateResultNav();
  return Promise.resolve(null);
}

function keepResultNavFocus(prev, next, prevDisabled, nextDisabled) {
  const active = document.activeElement;
  if (!active) return;
  if (active === prev && prevDisabled) {
    if (!nextDisabled) next.focus?.();
    else document.querySelector?.(".stagecol.result")?.focus?.();
  } else if (active === next && nextDisabled) {
    if (!prevDisabled) prev.focus?.();
    else document.querySelector?.(".stagecol.result")?.focus?.();
  }
}

function updateResultNav() {
  const prev = $("#btn-result-prev");
  const next = $("#btn-result-next");
  if (!prev || !next) return;
  const job = state.currentJob;
  const nav = currentResultNav(job?.id);
  const jobs = state.historyJobs || [];
  const fallbackIndex = job ? jobs.findIndex((entry) => entry.id === job.id) : -1;
  const size = HISTORY_PAGE_SIZES.includes(Number(state.historyPageSize))
    ? Number(state.historyPageSize)
    : HISTORY_PAGE_SIZE;
  let position = 0;
  let total = 0;
  let prevDisabled = true;
  let nextDisabled = true;
  if (nav) {
    position = nav.position;
    total = nav.total;
    prevDisabled = position <= 1;
    nextDisabled = position >= total;
  } else if (job && fallbackIndex >= 0) {
    const page = Math.max(0, Number(state.historyPage) || 0);
    total = Number(state.historyTotal) || 0;
    position = page * size + fallbackIndex + 1;
    const newerPage = page > 0 && fallbackIndex === 0;
    const olderPage = (page + 1) * size < total && fallbackIndex === jobs.length - 1;
    prevDisabled = !(fallbackIndex > 0 || newerPage);
    nextDisabled = !(fallbackIndex < jobs.length - 1 || olderPage);
  } else {
    total = job ? (Number(state.historyTotal) || 0) : 0;
    prevDisabled = !job;
    nextDisabled = !job;
  }
  const count = $("#result-count");
  if (count) {
    let shown = "0";
    if (total) shown = position ? String(position).padStart(2, "0") : "–";
    count.textContent = `${shown} / ${total}${nav?.limited ? "+" : ""}`;
  }
  keepResultNavFocus(prev, next, prevDisabled, nextDisabled);
  prev.disabled = prevDisabled;
  next.disabled = nextDisabled;
  prev.title = prevDisabled ? "No newer result in this view" : "Newer result (towards latest)";
  next.title = nextDisabled
    ? (nav?.limited && position >= total
        ? "Older results are unavailable from this Kiyora backend"
        : "No older result in this view")
    : "Older result (towards past)";
  prev.setAttribute?.("aria-label", prev.title);
  next.setAttribute?.("aria-label", next.title);
  markHistorySelection();
}

function resultViewState() {
  if (!state.resultView || typeof state.resultView !== "object") {
    state.resultView = { zoom: RESULT_BASE_ZOOM, panX: 0, panY: 0 };
  }
  const view = state.resultView;
  const zoom = Number(view.zoom);
  if (!Number.isFinite(zoom) || zoom <= 0) {
    view.zoom = RESULT_BASE_ZOOM;
  } else {
    view.zoom = Math.max(RESULT_MIN_ZOOM, Math.min(RESULT_MAX_ZOOM, zoom));
  }
  view.panX = Number(view.panX) || 0;
  view.panY = Number(view.panY) || 0;
  return view;
}

function resultClampPan() {
  const view = resultViewState();
  const surface = $("#result-media");
  if (!surface) return;
  if (view.zoom <= RESULT_BASE_ZOOM) {
    view.panX = 0;
    view.panY = 0;
    return;
  }
  const media = surface.querySelector?.("img, video");
  const width = Number(media?.clientWidth || surface.clientWidth || 0);
  const height = Number(media?.clientHeight || surface.clientHeight || 0);
  const maxX = Math.max(0, (width * (view.zoom - 1)) / 2);
  const maxY = Math.max(0, (height * (view.zoom - 1)) / 2);
  view.panX = Math.max(-maxX, Math.min(maxX, view.panX));
  view.panY = Math.max(-maxY, Math.min(maxY, view.panY));
}

function resultApplyView() {
  const surface = $("#result-media");
  if (!surface) return;
  const view = resultViewState();
  resultClampPan();
  surface.style?.setProperty?.("--result-zoom", String(view.zoom));
  surface.style?.setProperty?.("--result-pan-x", view.panX + "px");
  surface.style?.setProperty?.("--result-pan-y", view.panY + "px");
  const stage = $("#monitor");
  if (stage) {
    stage.classList.toggle("is-zoomed", view.zoom > RESULT_BASE_ZOOM);
    if (view.zoom <= RESULT_BASE_ZOOM) stage.classList.remove("is-panning");
  }
  const zoomOut = $("#btn-result-zoom-out");
  const zoomIn = $("#btn-result-zoom-in");
  const reset = $("#btn-result-zoom-reset");
  if (zoomOut) zoomOut.disabled = view.zoom <= RESULT_MIN_ZOOM;
  if (zoomIn) zoomIn.disabled = view.zoom >= RESULT_MAX_ZOOM;
  if (reset) {
    reset.disabled =
      Math.abs(view.zoom - RESULT_BASE_ZOOM) < 0.001 &&
      view.panX === 0 &&
      view.panY === 0;
    reset.textContent = Math.round(view.zoom * 100) + "%";
  }
}

function resultSetZoom(value) {
  const view = resultViewState();
  const next = Math.max(
    RESULT_MIN_ZOOM,
    Math.min(RESULT_MAX_ZOOM, Number(value) || RESULT_MIN_ZOOM),
  );
  view.zoom = next;
  if (next <= RESULT_BASE_ZOOM) {
    view.panX = 0;
    view.panY = 0;
  }
  resultApplyView();
}

function resultStepZoom(direction) {
  const current = resultViewState().zoom;
  const next = direction > 0
    ? RESULT_ZOOM_LEVELS.find((level) => level > current + 0.001) ?? RESULT_MAX_ZOOM
    : [...RESULT_ZOOM_LEVELS].reverse().find((level) => level < current - 0.001) ?? RESULT_MIN_ZOOM;
  resultSetZoom(next);
}

function resultResetView() {
  const view = resultViewState();
  view.zoom = RESULT_BASE_ZOOM;
  view.panX = 0;
  view.panY = 0;
  resultApplyView();
}

function bindResultView() {
  const stage = $("#monitor");
  const surface = $("#result-media");
  if (!stage || !surface) return;
  let dragging = null;
  const start = (event) => {
    if (event.button != null && event.button !== 0) return;
    const view = resultViewState();
    if (view.zoom <= RESULT_BASE_ZOOM) return;
    if (event.target?.closest?.("button, a, input, select, textarea")) return;
    const onVideo = event.target?.tagName === "VIDEO" || event.target?.matches?.("video");
    if (onVideo) {
      const rect = event.target.getBoundingClientRect?.();
      if (rect && rect.height > 0) {
        const controlsHeight = Math.min(56, rect.height * 0.3);
        if (event.clientY >= rect.bottom - controlsHeight) return;
      }
    }
    dragging = {
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
    stage.setPointerCapture?.(event.pointerId);
    stage.classList.add("is-panning");
    event.preventDefault?.();
  };
  const move = (event) => {
    if (!dragging) return;
    const dx = event.clientX - dragging.x;
    const dy = event.clientY - dragging.y;
    dragging.x = event.clientX;
    dragging.y = event.clientY;
    const view = resultViewState();
    view.panX += dx;
    view.panY += dy;
    resultApplyView();
  };
  const end = () => {
    if (!dragging) return;
    stage.classList.remove("is-panning");
    dragging = null;
  };
  stage.addEventListener("pointerdown", start);
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerup", end);
  stage.addEventListener("pointercancel", end);
  $("#btn-result-zoom-out")?.addEventListener("click", () => resultStepZoom(-1));
  $("#btn-result-zoom-reset")?.addEventListener("click", resultResetView);
  $("#btn-result-zoom-in")?.addEventListener("click", () => resultStepZoom(1));
  window.addEventListener("resize", () => {
    if (!$("#result-media")?.classList.contains("hidden")) resultApplyView();
  });
  resultApplyView();
}

function renderTransportMeta(job) {
  const meta = $("#transport-meta");
  const chip = $("#monitor-profile");
  if (!meta) return;
  if (!job) {
    meta.textContent = "No result selected";
    if (chip) chip.classList.add("hidden");
    return;
  }
  const params = job.params || {};
  const parts = [];
  const add = (label, value) => {
    if (value === null || value === undefined || value === "") return;
    const key = document.createElement("b");
    key.textContent = label;
    parts.push(key, document.createTextNode(" " + value));
  };
  const seed = params.seed;
  add("seed", seed === undefined ? "" : Number(seed) === -1 ? "random" : seed);
  if (job.progress_max && !isTerminal(job.status)) {
    add("steps", `${job.progress_value || 0}/${job.progress_max}`);
  } else {
    add("steps", params.steps);
  }
  if (params.width && params.height) add("size", `${params.width}×${params.height}`);
  if (job.loras && job.loras.length) {
    add("lora", job.loras.map((item) => `${item.id} ${item.weight ?? ""}`.trim()).join(", "));
  }
  if (job.metrics?.total_ms) add("time", formatMs(job.metrics.total_ms));
  const nodes = [];
  parts.forEach((node, index) => {
    if (index > 0 && index % 2 === 0) nodes.push(document.createTextNode(" · "));
    nodes.push(node);
  });
  meta.replaceChildren(...(nodes.length ? nodes : [document.createTextNode(job.profile || "")]));
  if (chip) {
    const profile = state.allProfiles.find((item) => item.id === job.profile);
    chip.textContent = profile ? profile.name : job.profile || "";
    chip.classList.toggle("hidden", !chip.textContent);
  }
}

function openHistoryJob(job, { scroll = false } = {}) {
  renderJob(job);
  if (!jobCanFinishWatch(job)) watchJob(job.id);
  else stopWatching();
  updateUrl({ job: job.id });
  if (scroll) {
    document.querySelector(".result").scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

async function navigateResult(direction) {
  // direction: +1 toward latest/newer, -1 toward past/older.
  const jobId = state.currentJob?.id;
  if (!jobId) return false;
  const nav = await ensureResultNav(jobId);
  if (!nav || state.currentJob?.id !== jobId) return false;
  const target = direction > 0 ? nav.newer : nav.older;
  if (!target) return false;
  openHistoryJob(target);
  return true;
}

function handleResultKeydown(event) {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  const target = event.target;
  if (target?.closest?.("input, select, textarea, [contenteditable='true'], video")) return;
  const direction = event.key === "ArrowLeft" ? 1 : -1;
  event.preventDefault();
  navigateResult(direction);
}

function resultViewIsActive(target) {
  const section = document.querySelector?.(".stagecol.result");
  if (!section) return false;
  const create = document.querySelector?.("#view-create");
  if (create?.classList?.contains("hidden")) return false;
  if (document.querySelector?.(
    ".modal:not(.hidden), dialog[open], #cmdk:not(.hidden), #chat-drawer:not(.hidden)",
  )) return false;
  if (target?.closest?.("input, select, textarea, [contenteditable='true'], video")) return false;
  const active = document.activeElement;
  if (active && active !== document.body && (active === section || section.contains?.(active))) {
    return true;
  }
  return !active || active === document.body || section.classList?.contains?.("is-active");
}

function handleResultSectionKeydown(event) {
  if (!resultViewIsActive(event.target)) return;
  handleResultKeydown(event);
}

function handleResultDocumentKeydown(event) {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  if (event.target?.closest?.(".stagecol.result")) return;
  if (!resultViewIsActive(event.target)) return;
  handleResultKeydown(event);
}

function handleHistoryKeydown(event) {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
  if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
  const target = event.target;
  if (target?.closest?.("input, select, textarea, [contenteditable='true']")) return;
  const jobs = state.historyJobs || [];
  if (!jobs.length) return;
  const index = state.currentJob
    ? jobs.findIndex((job) => job.id === state.currentJob.id)
    : -1;
  const next = event.key === "ArrowDown"
    ? (index < 0 ? 0 : Math.min(jobs.length - 1, index + 1))
    : (index < 0 ? jobs.length - 1 : Math.max(0, index - 1));
  if (next === index) return;
  event.preventDefault();
  const job = jobs[next];
  openHistoryJob(job);
  if (target?.closest?.("#history-list")) {
    const row = $$("#history-list .history-item")
      .find((entry) => entry.dataset.jobId === job.id);
    row?.querySelector(".history-open")?.focus();
  }
}

function setCreateTab(name, { focus = false } = {}) {
  const tabs = $$("[data-create-tab]");
  const names = tabs.map((tab) => tab.dataset.createTab);
  if (!names.includes(name)) return;
  state.createTab = name;
  for (const tab of tabs) {
    const active = tab.dataset.createTab === name;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    if (panel) {
      panel.classList.toggle("hidden", !active);
      panel.hidden = !active;
    }
    if (active && focus) tab.focus();
  }
  if (name === "metrics") loadMetrics();
  if (name === "recipes") {
    const tray = $("#recipes-tray");
    if (tray) tray.open = true;
    loadRecipes();
  }
}

function handleCreateTabKeydown(event) {
  const tabs = $$("[data-create-tab]");
  const current = tabs.indexOf(event.currentTarget);
  let target = null;
  if (event.key === "ArrowRight") target = (current + 1) % tabs.length;
  else if (event.key === "ArrowLeft") target = (current - 1 + tabs.length) % tabs.length;
  else if (event.key === "Home") target = 0;
  else if (event.key === "End") target = tabs.length - 1;
  if (target === null) return;
  event.preventDefault();
  setCreateTab(tabs[target].dataset.createTab, { focus: true });
}

/* ---------- history / metrics / health ---------- */

async function loadHistory(page = state.historyPage) {
  try {
    const size = HISTORY_PAGE_SIZES.includes(Number(state.historyPageSize))
      ? Number(state.historyPageSize)
      : HISTORY_PAGE_SIZE;
    const wanted = Math.max(0, Number(page) || 0);
    const data = await api(scopedPath(`/api/jobs?limit=${size}&offset=${wanted * size}`, "all"));
    const total = Number(data.total ?? data.jobs.length);
    const lastPage = Math.max(0, Math.ceil(total / size) - 1);
    if (wanted > lastPage) return loadHistory(lastPage);
    state.historyPage = wanted;
    state.historyTotal = total;
    state.historyJobs = data.jobs;
    const list = $("#history-list");
    list.innerHTML = "";
    if (!data.jobs.length) {
      const p = document.createElement("p");
      p.className = "muted tiny history-empty";
      p.textContent = "No jobs yet.";
      list.appendChild(p);
      renderHistoryPager();
      refreshResultNav();
      return;
    }
    for (const job of data.jobs) {
      const item = document.createElement("div");
      item.className = "history-item" + (state.currentJob?.id === job.id ? " sel" : "");
      item.dataset.jobId = job.id;
      const check = document.createElement("input");
      check.type = "checkbox";
      check.className = "history-check";
      check.checked = state.historySelected.has(job.id);
      check.setAttribute("aria-label", "Select " + jobTitle(job));
      check.addEventListener("change", () => toggleHistorySelected(job, check.checked));
      item.appendChild(check);
      const open = document.createElement("button");
      open.type = "button";
      open.className = "history-open";
      open.title = "Open result: " + jobTitle(job);
      open.setAttribute("aria-label", open.title);

      const thumb = document.createElement(job.outputs?.length ? "img" : "div");
      thumb.className = "history-thumb" + (job.outputs?.length ? "" : " placeholder");
      if (job.outputs?.length) {
        thumb.src = withToken("/media/thumbnails/" + job.id + ".jpg");
        thumb.loading = "lazy";
        thumb.alt = "";
        thumb.onerror = () => { thumb.replaceWith(placeholderThumb()); };
      } else {
        thumb.appendChild(uiIcon("image"));
      }

      const main = document.createElement("div");
      main.className = "history-main";
      const title = document.createElement("div");
      title.className = "history-title";
      title.textContent = jobTitle(job);
      title.title = job.prompt || "";
      const sub = document.createElement("div");
      sub.className = "history-sub";
      sub.textContent = [
        job.profile,
        job.backend && job.backend !== "local" ? "on " + job.backend : null,
        job.loras && job.loras.length ? job.loras.map((l) => l.id).join("+") : null,
        timeAgo(job.created_at),
        job.metrics?.total_ms ? formatMs(job.metrics.total_ms) : null,
      ].filter(Boolean).join(" · ");
      main.appendChild(title);
      main.appendChild(sub);
      open.append(thumb, main);
      open.addEventListener("click", () => openHistoryJob(job, { scroll: true }));
      item.appendChild(open);

      const status = document.createElement("div");
      status.className = "history-status " + job.status;
      setStatusLabel(status, job.status, job.status);

      const tail = document.createElement("div");
      tail.className = "history-tail";
      const actions = document.createElement("div");
      actions.className = "history-actions";
      if (job.outputs?.length && job.outputs[0].kind === "image") {
        const compare = document.createElement("button");
        compare.type = "button";
        compare.className = "history-action";
        compare.appendChild(uiIcon("compare"));
        compare.title = "Add this result to the A/B comparison";
        compare.setAttribute("aria-label", compare.title);
        compare.addEventListener("click", (event) => {
          event.stopPropagation();
          compareOffer(compareItemFromJob(job, job.outputs[0], 0));
        });
        actions.appendChild(compare);
      }
      if (job.outputs?.length) {
        const first = job.outputs[0];
        const download = document.createElement("a");
        download.className = "history-action";
        download.href = withToken(first.url + "?download=1");
        download.download = first.download_name || first.path?.split("/").pop() || "";
        download.appendChild(uiIcon("download"));
        download.title = "Download result";
        download.setAttribute("aria-label", download.title);
        download.addEventListener("click", (event) => event.stopPropagation());
        actions.appendChild(download);
      }
      const action = document.createElement("button");
      action.type = "button";
      action.className = "history-action danger";
      action.appendChild(uiIcon(job.status === "running" ? "stop" : "trash"));
      action.title = job.status === "queued"
        ? "Delete this queued job"
        : job.status === "running"
          ? "Stop this job"
          : "Delete this result and its output files";
      action.setAttribute("aria-label", action.title);
      action.addEventListener("click", async (event) => {
        event.stopPropagation();
        await jobAction(job);
      });
      actions.appendChild(action);
      tail.append(status, actions);
      item.appendChild(tail);

      list.appendChild(item);
      if (state.historySelected.has(job.id)) state.historySelected.set(job.id, job);
    }
    renderHistoryPager();
    renderHistorySelection();
    refreshResultNav();
  } catch (error) {
    console.warn("history failed", error);
  }
}

function renderHistoryPager() {
  const label = $("#history-page");
  if (!label) return;
  const size = HISTORY_PAGE_SIZES.includes(Number(state.historyPageSize))
    ? Number(state.historyPageSize)
    : HISTORY_PAGE_SIZE;
  const pages = Math.max(1, Math.ceil(state.historyTotal / size));
  const first = state.historyTotal ? state.historyPage * size + 1 : 0;
  const last = Math.min(state.historyTotal, (state.historyPage + 1) * size);
  label.textContent = `${first}–${last} of ${state.historyTotal}`;
  $("#btn-history-first").disabled = state.historyPage <= 0;
  $("#btn-history-prev").disabled = state.historyPage <= 0;
  $("#btn-history-next").disabled = state.historyPage >= pages - 1;
}

/* ---------- history: select + batch actions ---------- */

function historySelectedJobs() {
  return [...state.historySelected.values()];
}

function setHistorySelecting(on) {
  state.historySelecting = Boolean(on);
  if (!on) state.historySelected.clear();
  renderHistorySelection();
}

function toggleHistorySelected(job, on) {
  if (on) state.historySelected.set(job.id, job);
  else state.historySelected.delete(job.id);
  renderHistorySelection();
}

function historyCompareItems() {
  const picked = historySelectedJobs().filter(
    (job) => job.status === "succeeded" && job.outputs?.[0]?.kind === "image",
  );
  return picked.length === 2 && state.historySelected.size === 2 ? picked : null;
}

function renderHistorySelection() {
  const selecting = state.historySelecting;
  const list = $("#history-list");
  if (!list) return;
  list.classList.toggle("selecting", selecting);
  $("#history-bar").classList.toggle("hidden", selecting);
  $("#history-select-bar").classList.toggle("hidden", !selecting);
  $("#btn-history-select").setAttribute("aria-pressed", String(selecting));
  const count = state.historySelected.size;
  $("#history-selected-count").textContent = count ? `${count} selected` : "Select results";
  const rows = $$("#history-list .history-item");
  for (const row of rows) {
    const on = state.historySelected.has(row.dataset.jobId);
    row.classList.toggle("picked", on);
    const box = row.querySelector(".history-check");
    if (box) box.checked = on;
  }
  const all = $("#history-select-all");
  const onPage = rows.filter((row) => state.historySelected.has(row.dataset.jobId)).length;
  all.checked = rows.length > 0 && onPage === rows.length;
  all.indeterminate = onPage > 0 && onPage < rows.length;
  const withFiles = historySelectedJobs().some((job) => job.outputs?.length);
  $("#btn-history-download").disabled = !withFiles;
  $("#btn-history-compare").disabled = !historyCompareItems();
  $("#btn-history-delete").disabled = count === 0;
}

function toggleHistoryPage(on) {
  for (const job of state.historyJobs || []) {
    if (on) state.historySelected.set(job.id, job);
    else state.historySelected.delete(job.id);
  }
  renderHistorySelection();
}

async function downloadHistorySelection() {
  const jobs = historySelectedJobs().filter((job) => job.outputs?.length);
  if (!jobs.length) return;
  const button = $("#btn-history-download");
  button.disabled = true;
  try {
    const headers = new Headers({ "Content-Type": "application/json" });
    if (state.token) headers.set("X-API-Token", state.token);
    const response = await fetch("/api/jobs/archive", {
      method: "POST",
      headers,
      body: JSON.stringify({ ids: jobs.map((job) => job.id) }),
    });
    if (!response.ok) {
      let detail = response.statusText;
      try { detail = (await response.json()).detail || detail; } catch { /* not json */ }
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    const match = /filename="([^"]+)"/.exec(response.headers.get("content-disposition") || "");
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = match ? match[1] : "kiyora_selection.zip";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    toast(`Downloaded ${response.headers.get("x-kiyora-files") || jobs.length} file(s)`, "ok");
  } catch (error) {
    toast("Download failed: " + error.message, "error");
  } finally {
    renderHistorySelection();
  }
}

function compareHistorySelection() {
  const pair = historyCompareItems();
  if (!pair) return;
  state.compare.a = compareItemFromJob(pair[0], pair[0].outputs[0], 0);
  state.compare.b = compareItemFromJob(pair[1], pair[1].outputs[0], 0);
  renderCompareTray();
  openCompare();
}

async function deleteHistorySelection() {
  const jobs = historySelectedJobs();
  const running = jobs.filter((job) => job.status === "running");
  const doomed = jobs.filter((job) => job.status !== "running");
  if (!doomed.length) {
    toast("Running jobs must be stopped before they can be deleted.", "error");
    return;
  }
  const skipped = running.length ? ` ${running.length} running job(s) will be skipped.` : "";
  if (!confirm(`Delete ${doomed.length} result(s) and their output files?${skipped}`)) return;
  const currentId = state.currentJob?.id;
  const currentNav = currentId && doomed.some((job) => job.id === currentId)
    ? await ensureResultNav(currentId, { force: true })
    : null;
  const failed = [];
  for (const job of doomed) {
    try {
      await api("/api/jobs/" + job.id, { method: "DELETE" });
      state.historySelected.delete(job.id);
    } catch (error) {
      failed.push(job.id);
    }
  }
  const removed = doomed.length - failed.length;
  toast(
    failed.length ? `Deleted ${removed}; ${failed.length} could not be deleted` : `Deleted ${removed}`,
    failed.length ? "error" : "ok",
  );
  await Promise.all([loadHistory(), loadMetrics()]);
  if (currentId && !doomed.some((job) => job.id === currentId && !failed.includes(job.id))) return;
  const deletedIds = new Set(
    doomed.filter((job) => !failed.includes(job.id)).map((job) => job.id),
  );
  const neighbor = [currentNav?.newer, currentNav?.older]
    .find((entry) => entry && !deletedIds.has(entry.id));
  if (neighbor) {
    openHistoryJob(neighbor);
    return;
  }
  const next = (state.historyJobs || [])[0] || null;
  if (next) openHistoryJob(next);
  else resetResult();
}

function markHistorySelection() {
  const id = state.currentJob?.id;
  for (const item of $$(".history-item")) {
    item.classList.toggle("sel", Boolean(id) && item.dataset.jobId === id);
  }
}

function placeholderThumb() {
  const div = document.createElement("div");
  div.className = "history-thumb placeholder";
  div.appendChild(uiIcon("image"));
  return div;
}

function shortText(text, max = 72) {
  const value = String(text || "").replace(/\s+/g, " ").trim();
  if (value.length <= max) return value;
  const cut = value.slice(0, max - 1).replace(/\s+\S*$/, "");
  return (cut || value.slice(0, max - 1)) + "…";
}

const SOURCE_TITLE_LABELS = {
  retry: "Rerun",
  revise: "Revised",
  "revise-image": "Revised image",
  "revise-video": "Revised video",
};

function jobTitle(job) {
  let title = job.title || shortText(job.prompt) || "(no prompt)";
  const label = SOURCE_TITLE_LABELS[job.source];
  if (label && !title.startsWith(label + " · ")) {
    title = label + " · " + title;
  }
  return title;
}

function metricCard(label, value, title) {
  const card = document.createElement("div");
  card.className = "metric-card";
  if (title) card.title = title;
  const val = document.createElement("div");
  val.className = "metric-value";
  val.textContent = value;
  const lab = document.createElement("div");
  lab.className = "metric-label";
  lab.textContent = label;
  card.append(val, lab);
  return card;
}

async function loadMetrics() {
  const mode = state.mode;
  try {
    const [data, paid] = await Promise.all([
      api(scopedPath("/api/metrics", "all")),
      mode === "paid"
        ? (state.paid?.monthly_usd !== undefined ? state.paid : refreshPaidStatus())
        : null,
    ]);
    if (mode !== state.mode) return;
    const cards = $("#metrics-cards");
    if (!cards) return;
    cards.innerHTML = "";
    const today = data.today ?? 0;
    const todayRate = data.today_success_rate;
    const todayValue = todayRate === null || todayRate === undefined
      ? String(today)
      : `${today} · ${Math.round(todayRate)}%`;
    const entries = [
      ["Today", todayValue],
      ["Avg", data.avg_duration_ms ? formatMs(data.avg_duration_ms) : "—"],
      ["Queue", data.queue_depth ?? 0],
    ];
    if (mode === "paid") {
      const spent = Number(paid?.spent_usd ?? 0);
      entries.push(["Spend", `$${spent.toFixed(2)}`, "Settled paid spend this month"]);
    } else {
      entries.push(["P95", data.p95_duration_ms ? formatMs(data.p95_duration_ms) : "—"]);
    }
    for (const [label, value, title] of entries) {
      cards.appendChild(metricCard(label, value, title));
    }
    state.metricsSummary = {
      today,
      avg: data.avg_duration_ms ? formatMs(data.avg_duration_ms) : "—",
      success: todayRate === null || todayRate === undefined ? "—" : `${Math.round(todayRate)}%`,
    };
    renderCreateStatusBar();
    const latest = (data.recent || [])[0];
    state.latestJob = latest || null;
    state.latestJobId = latest ? latest.id : null;
    state.latestStatus = latest ? latest.status : "idle";
    renderLatestStatus();
    if (chatDrawerOpen()) loadChatSuggestions();
  } catch (error) {
    console.warn("metrics failed", error);
  }
}

function formatGB(mb) {
  if (mb === null || mb === undefined || mb === "") return "unavailable";
  const value = Number(mb);
  if (!Number.isFinite(value) || value < 0) return "unavailable";
  return (value / 1024).toFixed(1) + " GB";
}

function resourceNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function resourceSampleAge(sampledAt) {
  const sampled = resourceNumber(sampledAt);
  if (sampled === null) return null;
  return Math.max(0, Math.round(Date.now() / 1000 - sampled));
}

function renderResourceGrid(gpu, ram, sampledAt, { unavailable = false, gpuAbsent = false } = {}) {
  const grids = $$("[data-resource-grid]");
  if (!grids.length) return;
  const age = resourceSampleAge(sampledAt);
  const stale = age !== null
    && (unavailable || age * 1000 > RESOURCE_STALE_MS);
  const staleMessage = age !== null
    ? `stale · sampled ${age}s ago`
    : "stale";
  const rows = [];
  // One sentence per meter, used for both the warning tip and the accessible label.
  const liveRow = (label, util, head, summary, hot) => {
    const text = `${label}: ${[stale && staleMessage, hot, summary].filter(Boolean).join(" · ")}`;
    rows.push({
      label,
      util: util === null ? null : Math.max(0, Math.min(100, util)),
      head,
      text,
      warning: stale || hot ? text : null,
      hot: Boolean(hot),
      state: stale ? "stale" : "live",
    });
  };
  const unavailableRow = (label, detail) => {
    const text = `${label}: Unavailable · ${detail}`;
    rows.push({ label, util: null, head: "", text, warning: text, state: "unavailable" });
  };
  const gpuTotal = resourceNumber(gpu?.vram_total_mb);
  const gpuUsed = resourceNumber(gpu?.vram_used_mb);
  const gpuUtil = resourceNumber(gpu?.util_pct);
  if (gpu && gpuTotal !== null && gpuTotal > 0 && gpuUsed !== null) {
    const temp = resourceNumber(gpu.temp_c);
    liveRow(
      "GPU",
      gpuUtil,
      gpuUtil !== null ? `${gpuUtil}%` : "available",
      [
        gpuUtil !== null ? `${gpuUtil}% utilization` : "utilization not reported",
        gpu.name,
        temp !== null ? `${temp} °C` : "",
      ].filter(Boolean).join(" · "),
      (temp ?? 0) >= 80 ? "running hot" : (gpuUtil ?? 0) >= 100 ? "fully busy" : "",
    );
    const vramPct = 100 * gpuUsed / gpuTotal;
    liveRow(
      "VRAM",
      vramPct,
      `${(gpuUsed / 1024).toFixed(1)} / ${formatGB(gpuTotal)}`,
      `${formatGB(gpuUsed)} of ${formatGB(gpuTotal)} used`,
      vramPct >= 90 ? "nearly full" : "",
    );
  } else if (gpuAbsent) {
    rows.push({
      label: "GPU",
      util: null,
      head: "not available",
      text: "GPU: not available on this machine",
      state: "absent",
    });
  } else {
    unavailableRow("GPU", "No readable GPU sample");
    unavailableRow("VRAM", "No readable VRAM sample");
  }
  const ramTotal = resourceNumber(ram?.total_mb);
  const ramUsed = resourceNumber(ram?.used_mb);
  const ramPct = resourceNumber(ram?.used_pct);
  if (ram && ramTotal !== null && ramTotal > 0 && ramUsed !== null) {
    liveRow(
      "RAM",
      ramPct,
      ramPct !== null ? `${ramPct}%` : "available",
      `${formatGB(ramUsed)} of ${formatGB(ramTotal)} used` +
        (ramPct !== null ? ` (${ramPct}%)` : "") +
        (ram.swap_used_mb ? ` · swap ${formatGB(ram.swap_used_mb)}` : ""),
      (ramPct ?? 0) >= 90 ? "nearly full" : "",
    );
  } else {
    unavailableRow("RAM", "No readable host RAM sample");
  }

  // Update meters in place in every grid: rebuilding them would drop focus from a warning icon.
  const labels = rows.map((row) => row.label).join();
  for (const grid of grids) {
    if ([...grid.children].map((meter) => meter.dataset.meter).join() !== labels) {
      grid.replaceChildren(...rows.map((row) => resourceMeter(row.label)));
    }
    rows.forEach((row, index) => updateResourceMeter(grid.children[index], row));
  }
}

function resourceMeter(label) {
  const wrap = document.createElement("div");
  wrap.dataset.meter = label;
  wrap.setAttribute("role", "group");
  const head = document.createElement("div");
  head.className = "resource-head";
  const name = document.createElement("span");
  name.textContent = label;
  const valueWrap = document.createElement("span");
  valueWrap.className = "resource-value";
  valueWrap.appendChild(document.createElement("b"));
  head.append(name, valueWrap);
  const track = document.createElement("div");
  track.className = "resource-track";
  const fill = document.createElement("div");
  fill.className = "resource-fill";
  track.appendChild(fill);
  wrap.append(head, track);
  return wrap;
}

function updateResourceMeter(wrap, row) {
  wrap.className = `resource ${row.state}${row.hot ? " hot" : ""}`;
  // A warning icon already reads the sentence, so the group only names the meter.
  wrap.setAttribute("aria-label", row.warning ? row.label : row.text);
  if (row.warning) wrap.removeAttribute("title");
  else wrap.setAttribute("title", row.text);
  const valueWrap = wrap.querySelector(".resource-value");
  const value = valueWrap.children[0];
  value.textContent = row.head;
  value.hidden = !row.head;
  const tip = valueWrap.querySelector(".hover-tip");
  if (!row.warning) {
    tip?.remove();
  } else if (tip) {
    tip.dataset.tooltip = row.warning;
    tip.setAttribute("aria-label", row.warning);
  } else {
    valueWrap.appendChild(hoverTip("warn", row.warning));
  }
  wrap.querySelector(".resource-track").hidden = row.state === "absent";
  const fill = wrap.querySelector(".resource-fill");
  fill.className = "resource-fill" + (row.hot ? " warm" : "");
  fill.style.width = row.util === null ? "" : row.util + "%";
}

function renderResourceLine(gpu, ram, sampledAt, { unavailable = false, gpuAbsent = false } = {}) {
  const line = $("#progress-resources");
  if (!line) return;
  const bits = [];
  const warnings = [];
  const age = resourceSampleAge(sampledAt);
  const stale = age !== null
    && (unavailable || age * 1000 > RESOURCE_STALE_MS);
  const gpuUtil = resourceNumber(gpu?.util_pct);
  const validGpu = gpu
    && (resourceNumber(gpu.vram_total_mb) ?? 0) > 0
    && resourceNumber(gpu.vram_used_mb) !== null;
  const validRam = ram
    && (resourceNumber(ram.total_mb) ?? 0) > 0
    && resourceNumber(ram.used_mb) !== null;
  if (validGpu) {
    bits.push(`GPU ${gpuUtil === null ? "utilization unavailable" : gpuUtil + "%"}`);
    bits.push(`VRAM ${formatGB(gpu.vram_used_mb)} / ${formatGB(gpu.vram_total_mb)}`);
    if (gpu.temp_c != null) bits.push(`${gpu.temp_c} °C`);
  } else if (!gpuAbsent) {
    warnings.push("GPU unavailable", "VRAM unavailable");
  }
  if (validRam) {
    bits.push(`RAM ${formatGB(ram.used_mb)} / ${formatGB(ram.total_mb)}`);
  } else {
    warnings.push("RAM unavailable");
  }
  if (stale) {
    warnings.push(
      age === null
        ? "readings stale"
        : `readings stale · sampled ${age}s ago`,
    );
  }
  const text = document.createElement("span");
  text.textContent = bits.join(" · ");
  line.replaceChildren(text);
  if (warnings.length) {
    line.appendChild(hoverTip("warn", warnings.join(" · ")));
  }
}

function renderResources(data, { unavailable = false } = {}) {
  state.resources = data;
  const ram = data.ram || {};
  const options = { unavailable, gpuAbsent: data.gpu_status === "absent" };
  renderResourceGrid(data.gpu, ram, data.sampled_at, options);
  renderResourceLine(data.gpu, ram, data.sampled_at, options);
}

let lastResourcesAt = 0;
async function refreshResources(force = false) {
  const settingsOpen = !$("#settings-modal").classList.contains("hidden");
  const running = state.currentJob && ["queued", "running"].includes(state.currentJob.status);
  const metricsVisible = Boolean($("#metrics-resources"));
  if (!settingsOpen && !running && !metricsVisible) return;
  if (!force && Date.now() - lastResourcesAt < 4000) return;
  lastResourcesAt = Date.now();
  try {
    renderResources(await api("/api/system"));
  } catch (error) {
    console.warn("resources failed", error);
    if (state.resources) {
      renderResources(state.resources, { unavailable: true });
    } else {
      renderResources({ gpu: null, ram: {}, sampled_at: null }, {
        unavailable: true,
      });
    }
  }
}

async function checkHealth() {
  let healthy = true;
  try {
    const data = await api("/api/health");
    state.kiyoraOffline = 0;
    if (!state.kiyoraStopping) hideKiyoraStopped();
    state.stack = data.stack || null;
    state.engine = data.engine || state.engine || "comfyui";
    state.queue = data.queue || {};
    state.queueModes = data.queue_modes || {};
    state.services = {
      comfy: data.comfy || {},
      stable_diffusion_cpp: data.stable_diffusion_cpp || {},
      llm: data.llm || {},
    };
    renderService("comfy", activeEngineService());
    renderService("llm", state.services.llm);
  } catch (error) {
    healthy = false;
    state.kiyoraOffline = (Number(state.kiyoraOffline) || 0) + 1;
    if (!state.restarting && !state.kiyoraStopping) {
      if (state.kiyoraOffline >= 2) {
        showKiyoraStopped(
          "Kiyora is not responding. If you stopped it, you can close this browser tab now.",
        );
      } else {
        setTimeout(() => {
          if (state.kiyoraOffline > 0) checkHealth();
        }, 1200);
      }
    }
    state.stack = { on: false, ready: false };
    state.queue = {};
    state.queueModes = {};
    state.services = {
      comfy: { state: "error", detail: error.message },
      stable_diffusion_cpp: { state: "error", detail: error.message },
      llm: { state: "error", detail: error.message },
    };
    renderService("comfy", activeEngineService());
    renderService("llm", state.services.llm);
  }
  renderStack();
  renderChatSuggestions();
  if (
    !state.setupRepair.waiting
    && Date.now() - (state.setupRepair.checkedAt || 0) > 30000
  ) {
    refreshSetupRepair();
  }
  return healthy;
}

function serviceState(info) {
  if (info && info.state) return info.state;
  return info && info.ok ? "running" : "stopped";
}

function activeEngineId() {
  return state.engine === "stable_diffusion_cpp" ? "stable_diffusion_cpp" : "comfyui";
}

function activeEngineKey() {
  return activeEngineId() === "stable_diffusion_cpp" ? "stable_diffusion_cpp" : "comfy";
}

function activeEngineName() {
  if (activeEngineId() === "stable_diffusion_cpp") return "stable-diffusion.cpp";
  return "ComfyUI";
}

function activeEngineService() {
  return (state.services && state.services[activeEngineKey()]) || {};
}

function serviceLabel(name) {
  if (name === "llm") return "LLM";
  if (name === "stable_diffusion_cpp") return "stable-diffusion.cpp";
  return activeEngineName();
}

function renderService(name, info) {
  const button = $("#" + name + "-svc");
  const label = $("#" + name + "-label");
  if (!button || !label) return;
  const st = serviceState(info);
  const base = name === "comfy" ? activeEngineName() : serviceLabel(name);
  button.classList.toggle("on", st === "running");
  button.classList.toggle("starting", st === "starting");
  button.classList.toggle("error", st === "error");
  button.setAttribute("aria-pressed", String(st === "running" || st === "starting"));
  label.textContent = base;
  const detail = info && (info.detail || info.error);
  button.title = base + ": " + st + (detail ? " — " + detail : "") + " · click to toggle";
}

/* ---------- emblem progress ----------
 * While the queue runs, the header emblem's white arc shows progress across the
 * whole run (finished jobs + the running job's fraction, over every job seen),
 * a sweep circles the ring, each finished job glints the diamond and a failed
 * job turns the arc red for 1.5 s. The tab icon mirrors the same state. */
const BRAND_PROGRESS_MS = 1500;
const BRAND_FAIL_MS = 1500;
const BRAND_GLINT_GAP_MS = 900;
const brandProgress = {
  timer: 0,
  polling: false,
  run: null,
  failUntil: 0,
  failPct: 0,
  lastGlint: 0,
};

function brandMark() {
  return document.querySelector("#brand-home .mk");
}

function brandReducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function brandGlint() {
  const now = Date.now();
  if (now - brandProgress.lastGlint < BRAND_GLINT_GAP_MS || brandReducedMotion()) return;
  brandProgress.lastGlint = now;
  brandMark()?.querySelector(".mk-glint-anim")?.beginElement?.();
  window.KiyoraTabIcon?.glint();
}

function renderBrandProgress(phase, pct) {
  const mark = brandMark();
  if (mark) {
    const busy = phase !== "idle";
    const sweep = mark.querySelector(".mk-sweep-anim");
    const sweeping = busy && phase !== "fail" && !brandReducedMotion();
    if (sweep && sweeping !== mark.classList.contains("mk-sweeping")) {
      if (sweeping) sweep.beginElement?.();
      else sweep.endElement?.();
    }
    mark.classList.toggle("mk-sweeping", sweeping);
    mark.classList.toggle("mk-busy", busy);
    mark.classList.toggle("mk-wait", phase === "wait");
    mark.classList.toggle("mk-final", phase === "final");
    mark.classList.toggle("mk-fail", phase === "fail");
    mark.style.setProperty("--mk-p", String(Math.round(pct * 10) / 10));
  }
  window.KiyoraTabIcon?.setProgress(phase === "idle" ? null : { phase, pct });
}

async function settleBrandJob(id) {
  try {
    const job = await api("/api/jobs/" + id);
    if (job.status === "succeeded") brandGlint();
    else if (job.status === "failed") {
      brandProgress.failUntil = Date.now() + BRAND_FAIL_MS;
      brandProgress.failPct = brandProgress.run ? brandProgress.run.lastPct : 0;
      // The interval poll can land just before failUntil; this one ends the red arc on time.
      setTimeout(pollBrandProgress, BRAND_FAIL_MS + 50);
    }
  } catch (error) {
    console.warn("brand progress settle failed", error);
  }
}

async function pollBrandProgress() {
  if (brandProgress.polling) return;
  brandProgress.polling = true;
  try {
    const [running, queued] = await Promise.all([
      api(scopedPath("/api/jobs?status=running&limit=1", "all")),
      api(scopedPath("/api/jobs?status=queued&limit=1", "all")),
    ]);
    const job = (running.jobs || [])[0] || null;
    const active = Number(running.total || 0) + Number(queued.total || 0);
    let run = brandProgress.run;
    if (!run && active) run = brandProgress.run = { done: 0, current: null, lastPct: 0 };
    if (run && run.current && run.current !== job?.id) {
      run.done += 1;
      await settleBrandJob(run.current);
    }
    if (run) run.current = job ? job.id : null;
    const failing = Date.now() < brandProgress.failUntil;
    if (!active) {
      brandProgress.run = null;
      if (failing) {
        renderBrandProgress("fail", brandProgress.failPct);
        return;
      }
      renderBrandProgress("idle", 0);
      stopBrandProgress();
      return;
    }
    const max = Number(job?.progress_max || 0);
    const value = Number(job?.progress_value || 0);
    const fraction = max > 0 ? Math.min(1, value / max) : 0;
    const total = run.done + active;
    const pct = total > 0 ? Math.min(100, ((run.done + fraction) / total) * 100) : 0;
    run.lastPct = pct;
    let phase = "run";
    if (failing) phase = "fail";
    else if (!job || !max) phase = run.done ? "run" : "wait";
    else if (value >= max) phase = "final";
    renderBrandProgress(phase, failing ? brandProgress.failPct : pct);
  } catch (error) {
    // The health check restarts polling while the queue is still active.
    console.warn("brand progress poll failed", error);
    brandProgress.run = null;
    renderBrandProgress("idle", 0);
    stopBrandProgress();
  } finally {
    brandProgress.polling = false;
  }
}

function stopBrandProgress() {
  if (brandProgress.timer) clearInterval(brandProgress.timer);
  brandProgress.timer = 0;
}

function kickBrandProgress(active) {
  if (!active || brandProgress.timer) return;
  pollBrandProgress();
  brandProgress.timer = setInterval(pollBrandProgress, BRAND_PROGRESS_MS);
}

function playBrandIntro() {
  const mark = brandMark();
  if (!mark || brandReducedMotion()) return;
  try {
    if (sessionStorage.getItem("kiyora_brand_intro")) return;
    sessionStorage.setItem("kiyora_brand_intro", "1");
  } catch (error) {
    return;
  }
  mark.classList.add("mk-intro");
  mark.addEventListener("animationend", (event) => {
    if (event.target.classList.contains("r6")) mark.classList.remove("mk-intro");
  });
}

function renderKiyoraStatus() {
  const pill = $("#kiyora-status");
  if (!pill) return;
  for (const className of ["ready", "starting", "partial", "offline", "error", "generating"]) {
    pill.classList.remove(className);
  }
  const engineState = serviceState(activeEngineService());
  const llm = serviceState(state.services && state.services.llm);
  const states = [engineState, llm];
  const queued = Number((state.queue && state.queue.queued) || 0);
  const running = Number((state.queue && state.queue.running) || 0);
  const active = Math.max(
    queued + running,
    state.currentJob && ["queued", "running"].includes(state.currentJob.status) ? 1 : 0,
  );
  const dot = $("#kiyora-dot");
  const text = $("#kiyora-label");
  kickBrandProgress(active > 0);
  if (active > 0) {
    pill.classList.add("generating");
    if (dot) setStatusIcon(dot, "generating");
    if (text) text.textContent = "Generating";
    pill.title = `Queue busy · ${active} job${active === 1 ? "" : "s"}`;
    renderCreateStatusBar();
    return;
  }
  const ready = states.every((state) => state === "running");
  const starting = states.some((state) => state === "starting");
  const error = states.some((state) => state === "error");
  const anyOn = states.some((state) => state === "running" || state === "starting");
  let label = "Offline";
  let tone = "offline";
  if (ready) {
    label = "Ready";
    tone = "ready";
  } else if (starting) {
    label = "Starting…";
    tone = "starting";
  } else if (error) {
    label = "Error";
    tone = "error";
  } else if (anyOn) {
    label = "Partial";
    tone = "partial";
  }
  pill.classList.add(tone);
  if (dot) setStatusIcon(dot, tone);
  if (text) text.textContent = label;
  pill.title = `${activeEngineName()}: ${engineState} · LLM: ${llm}`;
  renderCreateStatusBar();
}

function statusChipPresentation(job, status) {
  let label = "Idle";
  let title = "No results yet";
  if (job) {
    const when = status === "running"
      ? job.started_at || job.created_at
      : job.completed_at || job.created_at;
    const age = timeAgo(when);
    if (status === "running") {
      const max = Number(job.progress_max || 0);
      const value = Number(job.progress_value || 0);
      const pct = max > 0 ? Math.max(0, Math.min(100, Math.round((100 * value) / max))) : null;
      label = "Running" + (pct === null ? "" : ` · ${pct}%`);
      title = "Open the running job";
    } else if (status === "queued") {
      label = "Queued" + (age ? ` · ${age}` : "");
      title = "Open the queued job";
    } else {
      label = status.charAt(0).toUpperCase() + status.slice(1) + (age ? ` · ${age}` : "");
      title = status === "failed" ? "Open the last error log" : "Open the last result";
    }
  }
  return { label, title };
}

function renderLatestStatus() {
  const metricsChip = $("#job-status");
  const monitorChip = $("#monitor-job-status");
  if (!metricsChip && !monitorChip) return;
  const latest = state.latestJob;
  const latestStatus = state.latestStatus || "idle";
  // The monitor describes the result on screen; the Metrics tab describes the latest job.
  const shown = state.currentJob || null;
  const targets = [
    [metricsChip, latest, latestStatus],
    [monitorChip, shown || latest, shown ? shown.status || "idle" : latestStatus],
  ];
  for (const [chip, job, status] of targets) {
    if (!chip) continue;
    const { label, title } = statusChipPresentation(job, status);
    setStatusLabel(chip, status, label);
    chip.className = "badge status-chip" + (status === "idle" ? "" : " " + status);
    chip.disabled = !job;
    chip.title = title;
    chip.setAttribute("aria-label", title);
  }
  renderCreateStatusBar();
}

function renderCreateStatusBar() {
  const stats = $("#statusbar-stats");
  if (!stats) return;
  const summary = state.metricsSummary || {};
  const queued = Number((state.queue && state.queue.queued) || 0)
    + Number((state.queue && state.queue.running) || 0);
  const entries = [
    ["jobs today", summary.today ?? "—"],
    ["avg", summary.avg ?? "—"],
    ["queued", queued],
    ["success", summary.success ?? "—"],
  ];
  stats.replaceChildren(...entries.map(([label, value]) => {
    const item = document.createElement("span");
    item.className = "sb";
    const strong = document.createElement("b");
    strong.textContent = String(value);
    item.append(document.createTextNode(label + " "), strong);
    return item;
  }));
}

async function openLatestJob() {
  const latest = state.latestJob;
  if (!latest) return;
  if (latest.status === "failed") {
    const query = state.token ? "?token=" + encodeURIComponent(state.token) : "";
    window.open(
      "/api/jobs/" + encodeURIComponent(latest.id) + "/error" + query,
      "_blank",
      "noopener",
    );
    return;
  }
  if (state.currentJob && state.currentJob.id === latest.id) {
    const result = document.querySelector(".result");
    if (result) result.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  try {
    const job = await api("/api/jobs/" + encodeURIComponent(latest.id));
    openHistoryJob(job, { scroll: true });
  } catch (error) {
    toast("Could not open the last result: " + error.message, "error");
  }
}

function trackLatestJob(job) {
  state.latestJob = job;
  state.latestJobId = job.id;
  state.latestStatus = job.status || "idle";
  renderLatestStatus();
  if (chatDrawerOpen()) loadChatSuggestions();
}

function renderStack() {
  const toggle = $("#stack-toggle");
  const label = $("#stack-label");
  if (!toggle) return;
  const engineName = activeEngineName();
  const engineState = serviceState(activeEngineService());
  const llm = serviceState(state.services && state.services.llm);
  const states = [engineState, llm];
  const anyOn = states.some((s) => s === "running" || s === "starting");
  const anyStarting = states.some((s) => s === "starting");
  const ready = states.every((s) => s === "running");
  toggle.classList.toggle("on", ready);
  toggle.classList.toggle("starting", anyStarting || (anyOn && !ready));
  toggle.setAttribute("aria-pressed", String(anyOn));
  label.textContent = ready
    ? "Stack ready"
    : anyStarting
      ? "Starting…"
      : anyOn
        ? "Partially on"
        : "Stack off";
  toggle.title =
    `${engineName}: ${engineState} · LLM: ${llm}` +
    (anyOn ? " · click to stop both" : " · click to start both");
  const detail = $("#settings-service-status");
  if (detail) detail.textContent = `${engineName}: ${engineState} · LLM: ${llm}`;
  const freeBtn = $("#btn-free-memory");
  if (freeBtn) freeBtn.disabled = engineState !== "running";
  renderService("comfy", activeEngineService());
  renderKiyoraStatus();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function pollStack(action, serviceName = null) {
  const limit = action === "start" ? 110 : 40;
  for (let i = 0; i < limit; i += 1) {
    await checkHealth();
    const stack = state.stack || {};
    if (serviceName) {
      const svc = serviceState(state.services && state.services[serviceName]);
      if (action === "start" && svc === "running") {
        toast(serviceLabel(serviceName) + " is ready.", "ok");
        return;
      }
      if (action === "stop" && svc === "stopped") {
        toast(serviceLabel(serviceName) + " stopped.", "ok");
        return;
      }
    } else {
      if (action === "start" && stack.ready) {
        toast(`Stack ready — ${activeEngineName()} and the LLM are up.`, "ok");
        return;
      }
      if (action === "stop" && !stack.on) {
        toast("Stack stopped.", "ok");
        return;
      }
    }
    await sleep(2000);
  }
}

async function stackRequest(payload) {
  try {
    return await api("/api/stack", { method: "POST", json: payload });
  } catch (error) {
    const active = /queued or running/i.test(error.message);
    if (payload.action !== "start" && active) {
      if (!confirm(error.message + "\n\nStopping now will fail the active job. Continue?")) {
        throw new Error("cancelled");
      }
      return await api("/api/stack", { method: "POST", json: { ...payload, force: true } });
    }
    throw error;
  }
}

async function toggleStack() {
  const toggle = $("#stack-toggle");
  if (toggle.disabled) return;
  const action = state.stack && state.stack.on ? "stop" : "start";
  if (action === "stop" && state.currentJob && ["queued", "running"].includes(state.currentJob.status)) {
    if (!confirm("A job is still running. Stopping the stack will fail it. Continue?")) return;
  }
  toggle.disabled = true;
  toggle.classList.add("starting");
  $("#stack-label").textContent = action === "start" ? "Starting…" : "Stopping…";
  try {
    await stackRequest({ action });
    toast(
      action === "start"
        ? `Starting ${activeEngineName()} and the LLM in parallel…`
        : "Stopping services…",
    );
    await pollStack(action);
  } catch (error) {
    if (error.message !== "cancelled") {
      toast("Could not " + action + " the stack: " + error.message, "error");
    }
  } finally {
    toggle.disabled = false;
    await checkHealth();
  }
}

async function toggleService(name) {
  const info = state.services && state.services[name];
  const running = ["running", "starting"].includes(serviceState(info));
  const action = running ? "stop" : "start";
  try {
    await stackRequest({ action, service: name });
    toast(serviceLabel(name) + ": " + action + "ing…");
    await pollStack(action, name);
  } catch (error) {
    if (error.message !== "cancelled") {
      toast("Service action failed: " + error.message, "error");
    }
  }
}

async function freeMemory() {
  const button = $("#btn-free-memory");
  const label = button ? button.textContent : "";
  if (button) {
    button.disabled = true;
    button.textContent = "Freeing…";
  }
  try {
    const result = await api("/api/stack", { method: "POST", json: { action: "free" } });
    if (result.deferred) {
      toast("Queued — ComfyUI unloads cached models when its current queue drains.", "ok");
      return;
    }
    if (result.engine === "stable_diffusion_cpp") {
      toast(
        result.message || result.reason
          || "stable-diffusion.cpp has no free endpoint; owned servers use TTL or restart.",
        result.ok ? "ok" : "warn",
      );
      return;
    }
    const bits = [];
    const vram = Number(result.vram_freed_mb);
    const ram = Number(result.ram_freed_mb);
    if (Number.isFinite(vram) && vram > 0) bits.push(formatGB(vram) + " VRAM");
    if (Number.isFinite(ram) && ram > 0) bits.push(formatGB(ram) + " RAM");
    toast(
      bits.length
        ? "Freed " + bits.join(" · ") + ". The next job reloads models from disk."
        : "ComfyUI cache cleared.",
      "ok",
    );
  } catch (error) {
    toast("Could not free memory: " + error.message, "error");
  } finally {
    if (button) {
      button.textContent = label || "Free memory";
      button.disabled = serviceState(activeEngineService()) !== "running";
    }
    await checkHealth();
  }
}

async function waitForKiyoraRestart(previousBootId = null) {
  await sleep(1200);
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const response = await fetch("/api/health", { cache: "no-store" });
      if (response.ok) {
        const data = await response.json();
        if (!previousBootId || data.boot_id !== previousBootId) return;
      }
    } catch (error) {
      /* connection refused while the process restarts */
    }
    await sleep(750);
  }
  throw new Error("Kiyora did not come back in time.");
}

async function restartKiyora() {
  if (!window.confirm(
    "Restart Kiyora?\n\nComfyUI and the LLM keep running. "
    + "Any queued or running job will be interrupted.",
  )) return;
  let bootId = null;
  try {
    const before = await fetch("/api/health", { cache: "no-store" });
    if (before.ok) bootId = (await before.json()).boot_id || null;
  } catch (error) {
    /* best effort; the POST still restarts Kiyora */
  }
  const button = $("#btn-restart-kiyora");
  const label = button ? button.textContent : "";
  state.restarting = true;
  if (button) {
    button.disabled = true;
    button.textContent = "Restarting…";
  }
  try {
    await api("/api/restart", { method: "POST", json: { force: true } });
    toast("Kiyora is restarting. This page reloads when it is back.", "ok");
    await waitForKiyoraRestart(bootId);
    location.reload();
  } catch (error) {
    state.restarting = false;
    if (button) {
      button.disabled = false;
      button.textContent = label || "Restart Kiyora";
    }
    toast("Restart failed: " + error.message, "error");
  }
}

let kiyoraStoppedInertElements = [];

function setKiyoraStoppedBackgroundInert(active) {
  if (active) {
    if (kiyoraStoppedInertElements.length) return;
    for (const element of Array.from(document.body.children)) {
      if (element.id === "kiyora-stopped" || element.inert) continue;
      element.inert = true;
      kiyoraStoppedInertElements.push(element);
    }
    return;
  }
  for (const element of kiyoraStoppedInertElements) element.inert = false;
  kiyoraStoppedInertElements = [];
}

function showKiyoraStopped(message = "") {
  const overlay = $("#kiyora-stopped");
  if (!overlay) return;
  closeChat({ restoreFocus: false });
  if (typeof suspendStudioForStopped === "function") {
    suspendStudioForStopped();
  }
  const copy = $("#kiyora-stopped-message");
  if (message && copy) copy.textContent = message;
  overlay.classList.remove("hidden");
  setKiyoraStoppedBackgroundInert(true);
  overlay.focus();
}

function hideKiyoraStopped() {
  $("#kiyora-stopped")?.classList.add("hidden");
  setKiyoraStoppedBackgroundInert(false);
}

async function stopKiyora() {
  if (!window.confirm(
    "Stop Kiyora?\n\nComfyUI and the LLM keep running. "
    + "Any queued or running job will be interrupted.",
  )) return;
  const button = $("#btn-stop-kiyora");
  const label = button ? button.textContent : "";
  if (button) {
    button.disabled = true;
    button.textContent = "Stopping…";
  }
  try {
    await api("/api/stop", { method: "POST", json: { force: true } });
    state.kiyoraStopping = true;
    toast("Kiyora stopped. You can close this tab.", "ok");
    showKiyoraStopped("Kiyora has stopped. You can close this browser tab now.");
  } catch (error) {
    if (button) {
      button.disabled = false;
      button.textContent = label || "Stop Kiyora";
    }
    toast("Stop failed: " + error.message, "error");
  }
}

/* ---------- settings ---------- */

function updateNsfwWarning() {
  const on = $("#nsfw-enabled").checked;
  $("#nsfw-warning").classList.toggle("hidden", !on);
}

function backendHealthText(health) {
  if (!health) return "Not checked";
  const checked = health.checked_at
    ? " · checked " + timeAgo(health.checked_at)
    : "";
  if (!health.ok) {
    return "Unreachable · " + (health.error || "no response") + checked;
  }
  const bits = [];
  if (health.version) bits.push("ComfyUI " + health.version);
  if (health.device) bits.push(health.device);
  if (health.vram_total) bits.push(Math.round(Number(health.vram_total) / 1024 ** 3) + " GB VRAM");
  if (health.latency_ms !== undefined) bits.push(health.latency_ms + " ms");
  const text = bits.join(" · ") || "Reachable";
  return text + checked;
}

function backendDisplayUrl(url) {
  try {
    const parsed = new URL(url);
    // Drop userinfo and query strings; a token in either must not be on screen.
    return parsed.origin + parsed.pathname;
  } catch {
    return url;
  }
}

function renderPaidBackends() {
  const list = $("#paid-backend-list");
  if (!list) return;
  const paidBackends = (state.backends || []).filter(
    (b) => b.tier === "paid" || b.kind === "remote",
  );
  list.innerHTML = "";
  if (!paidBackends.length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent =
      "No paid backend is enabled. Turn on the paid-gpu entry in backends.json, then restart Kiyora.";
    list.appendChild(empty);
    return;
  }
  for (const backend of paidBackends) {
    const health = state.backendHealth[backend.id];
    const row = document.createElement("div");
    row.className = "paid-backend";

    const dot = document.createElement("span");
    dot.className = "dot" + (health ? (health.ok ? " ok" : " bad") : "");

    const grow = document.createElement("div");
    grow.className = "grow";
    const name = document.createElement("strong");
    name.textContent = backend.label;
    const meta = document.createElement("div");
    meta.className = "tiny muted";
    meta.textContent = [
      backendDisplayUrl(backend.url),
      backend.tier === "paid" ? "metered" : "unmetered",
      backend.nsfw_allowed ? "advanced capable" : "standard only",
      backend.has_token ? "token" : null,
    ].filter(Boolean).join(" · ");
    const line = document.createElement("div");
    line.className = "tiny";
    line.id = "paid-health-" + backend.id;
    line.setAttribute("role", "status");
    line.textContent = backendHealthText(health);
    grow.append(name, meta, line);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost small";
    button.dataset.probe = backend.id;
    button.setAttribute("aria-label", "Test " + backend.label);
    button.textContent = "Test";

    row.append(dot, grow, button);
    list.appendChild(row);
  }
}

async function probePaidBackend(id) {
  const line = document.getElementById("paid-health-" + id);
  if (line) line.textContent = "Testing…";
  try {
    const health = await api("/api/backends/" + encodeURIComponent(id) + "/probe");
    health.checked_at = new Date().toISOString();
    state.backendHealth[id] = health;
    renderPaidBackends();
    updateComposerHint();
    toast(
      health.ok
        ? "Backend reachable · " + backendHealthText(health)
        : "Backend unreachable: " + (health.error || "no response"),
      health.ok ? "ok" : "error",
    );
  } catch (error) {
    state.backendHealth[id] = {
      ok: false,
      error: error.message,
      checked_at: new Date().toISOString(),
    };
    renderPaidBackends();
    updateComposerHint();
    toast("Probe failed: " + error.message, "error");
  }
}

function renderPaidLedger(paid) {
  const box = $("#paid-ledger");
  if (!box) return;
  const rows = (paid && paid.recent) || [];
  box.innerHTML = "";
  if (!rows.length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent = "No paid runs yet.";
    box.appendChild(empty);
    return;
  }
  for (const row of rows.slice(0, 5)) {
    const line = document.createElement("div");
    line.className = "paid-ledger-row";

    const left = document.createElement("span");
    const link = document.createElement("a");
    link.href = withToken(
      "/?mode=paid&job=" + encodeURIComponent(row.job_id || ""),
    );
    link.textContent = row.profile || row.job_id || "job";
    left.appendChild(link);

    const cost = document.createElement("span");
    if (row.state === "released") {
      cost.textContent = "—";
    } else if (row.state === "reserved") {
      cost.textContent = "~$" + Number(row.estimated_usd || 0).toFixed(2);
    } else {
      const actual = row.actual_usd ?? row.estimated_usd ?? 0;
      cost.textContent = "$" + Number(actual).toFixed(2);
    }

    const stateLabel = document.createElement("span");
    stateLabel.className = "state";
    stateLabel.textContent = row.state || "";

    line.append(left, cost, stateLabel);
    box.appendChild(line);
  }
}

function renderPaidStatus(paid) {
  const data = paid || {};
  const monthly = Number(data.monthly_usd ?? 10);
  const cap = Number(data.job_cap_usd ?? 1);
  const spent = Number(data.spent_usd ?? 0);
  const reserved = Number(data.reserved_usd ?? 0);
  const remaining = Number(data.remaining_usd ?? monthly);
  const money = (value) => "$" + Number(value).toFixed(2);
  setStatusLabel(
    $("#paid-status"),
    "paid",
    `Spent ${money(spent)} · reserved ${money(reserved)} · ` +
      `${money(remaining)} remaining of ${money(monthly)} · cap ${money(cap)}/job`,
  );
  renderPaidBackends();
  renderPaidLedger(data);
}

async function refreshPaidStatus() {
  try {
    const data = await api("/api/paid");
    state.paid = data;
    if (state.settings) state.settings.paid = data;
    renderPaidStatus(data);
    updateComposerHint();
    return data;
  } catch (error) {
    console.warn("paid status failed", error);
    return state.paid || {};
  }
}

async function loadSettings() {
  state.settings = await api("/api/settings");
  const settings = state.settings;
  const paid = settings.paid || {};
  state.paid = paid;
  $("#paid-monthly").value = paid.monthly_usd ?? 10;
  $("#paid-cap").value = paid.job_cap_usd ?? 1;
  $("#paid-confirm").checked = settings.paid_confirm !== false;
  renderPaidStatus(paid);
  $("#nsfw-enabled").checked = Boolean(settings.nsfw_enabled);
  updateNsfwWarning();
  $("#discord-hint").textContent = settings.discord_webhook_set ? "saved " + settings.discord_webhook_hint : "not set";
  $("#telegram-hint").textContent = settings.telegram_bot_token_set ? "saved " + settings.telegram_bot_token_hint : "not set";
  $("#telegram-chat").value = settings.telegram_chat_id || "";
  $("#default-discord").checked = settings.default_notify_discord;
  $("#default-telegram").checked = settings.default_notify_telegram;
  $("#default-enhance").checked = settings.prompt_enhance_default;
  const assistant = settings.assistant || {};
  const providerSelect = $("#assistant-provider");
  if (providerSelect) {
    providerSelect.value = assistant.provider_explicit ? assistant.provider : "";
  }
  $("#assistant-model").value = assistant.model || "";
  $("#assistant-endpoint").value = assistant.endpoint || "";
  $("#assistant-api-key-env").value = assistant.api_key_env || "";
  updateAssistantFields();
  setAssistantStatus(assistant.api_key_configured
    ? "API key environment variable is configured."
    : assistant.api_key_env
      ? "API key environment variable is missing."
      : "Connection not tested.");
  const notes = $("#studio-notes");
  if (notes) notes.value = settings.studio_notes || "";
  populateTelegramProfiles();
  if (settings.telegram_default_profile) $("#telegram-profile").value = settings.telegram_default_profile;

  $("#notify-discord").checked = settings.default_notify_discord;
  $("#notify-telegram").checked = settings.default_notify_telegram;
  updateComposerHint();
}

async function saveSettings() {
  const nsfw = $("#nsfw-enabled").checked;
  if (nsfw && !state.settings?.nsfw_enabled) {
    const ok = confirm(
      "Enable advanced overlay policy?\n\nOnly explicitly supplied rated overlay entries can become available. " +
      "This does not unlock core or setup entries and is not an output filter."
    );
    if (!ok) {
      $("#nsfw-enabled").checked = false;
      updateNsfwWarning();
      return;
    }
  }
  const payload = {
    telegram_chat_id: $("#telegram-chat").value.trim(),
    default_notify_discord: $("#default-discord").checked,
    default_notify_telegram: $("#default-telegram").checked,
    prompt_enhance_default: $("#default-enhance").checked,
    ...assistantSettingsPayload(),
    studio_notes: ($("#studio-notes")?.value || "").slice(0, 4000),
    telegram_default_profile: $("#telegram-profile").value,
    rated_overlay_consent: nsfw,
    paid_confirm: $("#paid-confirm").checked,
    paid_monthly_usd: Math.max(0, Number($("#paid-monthly").value) || 0),
    paid_job_cap_usd: Math.max(0, Number($("#paid-cap").value) || 0),
  };
  const discord = $("#discord-webhook").value.trim();
  const telegram = $("#telegram-token").value.trim();
  if (discord) payload.discord_webhook = discord;
  if (telegram) payload.telegram_bot_token = telegram;
  try {
    state.settings = await api("/api/settings", { method: "PUT", json: payload });
    $("#discord-webhook").value = "";
    $("#telegram-token").value = "";
    await loadSettings();
    await loadChatStatus();
    toast("Settings saved", "ok");
  } catch (error) {
    toast("Save failed: " + error.message, "error");
  }
}

function setAssistantStatus(message, status = "idle") {
  const target = $("#assistant-status");
  if (!target) return;
  setStatusLabel(target, status, message);
}

function assistantCapabilityLabels(capabilities) {
  const values = capabilities || {};
  const labels = [];
  if (values.chat_stream) labels.push("Chat");
  if (values.rewrite) labels.push("Enhance");
  if (values.vision) labels.push("Vision");
  if (values.repository_tools) labels.push("Admin / Workspace");
  if (values.session_context) labels.push("Session context");
  if (values.local_lifecycle) labels.push("Local runtime coordination");
  return labels;
}

function chatModeCapabilityLabels(workspace) {
  const values = state.chat.capabilities || {};
  const labels = [];
  if (values.chat_stream) labels.push("Chat");
  if (values.rewrite) labels.push("Enhance");
  if (values.vision) labels.push("Vision");
  if (values.repository_tools && state.chat.admin) {
    labels.push(workspace ? "Edit" : "Inspect");
  }
  return labels;
}

function chatModeSubText() {
  const workspace = state.chat.admin && state.chat.workspace;
  const labels = chatModeCapabilityLabels(workspace);
  return labels.join(" · ") || "Limited";
}

function assistantSettingsPayload() {
  const provider = $("#assistant-provider").value;
  return {
    assistant_provider: provider,
    assistant_model: $("#assistant-model").value.trim(),
    assistant_endpoint: provider === "openai-compatible"
      ? $("#assistant-endpoint").value.trim()
      : "",
    assistant_api_key_env: provider === "openai-compatible"
      ? $("#assistant-api-key-env").value.trim()
      : "",
  };
}

function updateAssistantFields() {
  const provider = $("#assistant-provider")?.value || "qwen-local";
  const remote = provider === "openai-compatible";
  const endpoint = $("#assistant-endpoint");
  const env = $("#assistant-api-key-env");
  if (endpoint) {
    endpoint.disabled = !remote;
    endpoint.placeholder = remote
      ? "https://example.test/v1"
      : "Used only by an OpenAI-compatible endpoint";
  }
  if (env) env.disabled = !remote;
}

async function testAssistantProvider() {
  const button = $("#btn-test-assistant");
  if (button) button.disabled = true;
  setAssistantStatus("Saving and testing…", "starting");
  try {
    state.settings = await api("/api/settings", {
      method: "PUT",
      json: assistantSettingsPayload(),
    });
    const probe = await api("/api/chat/provider/probe", {
      method: "POST",
      json: { use: "chat" },
    });
    const labels = assistantCapabilityLabels(probe.capabilities);
    $("#assistant-capabilities").textContent = labels.length
      ? `Capabilities: ${labels.join(" · ")}`
      : "No usable capabilities reported.";
    if (probe.available) {
      setAssistantStatus(
        `Ready · ${probe.provider?.name || probe.provider?.id || "provider"}`,
        "ready",
      );
      toast("Assistant connection ready.", "ok");
    } else {
      setAssistantStatus(probe.error || "Provider unavailable.", "warn");
      toast(probe.error || "Assistant provider unavailable.", "warn");
    }
    await loadChatStatus();
  } catch (error) {
    setAssistantStatus(error.message, "error");
    toast("Assistant test failed: " + error.message, "error");
  } finally {
    if (button) button.disabled = false;
  }
}

async function testDiscord() {
  try {
    const value = $("#discord-webhook").value.trim();
    await api("/api/settings/test/discord", { method: "POST", json: value ? { discord_webhook: value } : {} });
    toast("Discord test sent", "ok");
  } catch (error) {
    toast("Discord test failed: " + error.message, "error");
  }
}

async function testTelegram() {
  try {
    const token = $("#telegram-token").value.trim();
    const chat = $("#telegram-chat").value.trim();
    const payload = {};
    if (token) payload.telegram_bot_token = token;
    if (chat) payload.telegram_chat_id = chat;
    await api("/api/settings/test/telegram", { method: "POST", json: payload });
    toast("Telegram test sent", "ok");
  } catch (error) {
    toast("Telegram test failed: " + error.message, "error");
  }
}

async function clearSetting(key, label) {
  try {
    await api("/api/settings/" + key, { method: "DELETE" });
    await loadSettings();
    toast(label + " cleared", "ok");
  } catch (error) {
    toast("Could not clear: " + error.message, "error");
  }
}

/* ---------- studio: recipes + sessions ---------- */

const RECIPE_ICONS = {
  apply: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M5 12l4.5 4.5L19 6.5"/></svg>',
  more: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">'
    + '<circle cx="12" cy="5" r="1.6"/><circle cx="12" cy="12" r="1.6"/>'
    + '<circle cx="12" cy="19" r="1.6"/></svg>',
  update: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/></svg>',
  edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M4 20h4l10-10-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
  duplicate: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<rect x="9" y="9" width="11" height="11" rx="2"/>'
    + '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  delete: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M5 7h14M9 7V5h6v2m-8 0 1 12h8l1-12M10 11v5m4-5v5"/></svg>',
  view: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
    + 'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + '<path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6Z"/>'
    + '<circle cx="12" cy="12" r="2.7"/></svg>',
};

function activeRecipe() {
  if (!state.activeRecipeId) return null;
  return state.recipes.find((recipe) => recipe.id === state.activeRecipeId) || null;
}

async function loadRecipes() {
  try {
    const data = await api("/api/recipes");
    state.recipes = data.recipes || [];
    if (state.activeRecipeId && !activeRecipe()) state.activeRecipeId = null;
    renderRecipes();
  } catch (error) {
    console.warn("recipes failed", error);
  }
}

function placeRecipeMenu(summary, pop) {
  const margin = 8;
  const gap = 4;
  const trigger = summary.getBoundingClientRect();
  pop.style.visibility = "hidden";
  const menu = pop.getBoundingClientRect();
  const height = Math.min(menu.height, window.innerHeight - margin * 2);
  const width = menu.width;
  const left = Math.max(
    margin,
    Math.min(trigger.right - width, window.innerWidth - width - margin),
  );
  let top = trigger.bottom + gap;
  if (top + height > window.innerHeight - margin && trigger.top - height - gap >= margin) {
    top = trigger.top - height - gap;
  } else if (top + height > window.innerHeight - margin) {
    top = Math.max(margin, window.innerHeight - margin - height);
  }
  pop.style.left = `${left}px`;
  pop.style.top = `${top}px`;
  pop.style.visibility = "";
}

function closeRecipeMenus() {
  for (const menu of $$(".recipe-menu[open]")) menu.open = false;
}

function buildRecipeTile(recipe) {
  const isActive = state.activeRecipeId === recipe.id;
  const item = document.createElement("div");
  item.className = "studio-item" + (isActive ? " active" : "");
  const head = document.createElement("div");
  head.className = "studio-item-head";

  const left = document.createElement("div");
  const name = document.createElement("div");
  name.className = "studio-item-name";
  if (isActive) {
    const dot = document.createElement("span");
    dot.className = "recipe-active-dot";
    dot.title = "Selected recipe";
    name.appendChild(dot);
  }
  name.appendChild(document.createTextNode(recipe.name));
  const meta = document.createElement("div");
  meta.className = "studio-item-meta";
  const loras = (recipe.loras || []).map((l) => l.id).join(", ");
  const refs = Array.isArray(recipe.references) ? recipe.references : [];
  const recipeProfile = state.allProfiles.find((profile) => profile.id === recipe.profile);
  const paidOnly = recipeProfile?.modes?.includes("paid")
    && !recipeProfile.modes.includes("local");
  const profileLabel = recipeProfile
    ? recipeProfile.name + (paidOnly ? " (Paid)" : "")
    : recipe.profile;
  meta.textContent = [
    profileLabel,
    Object.entries(recipe.presets || {}).map(([k, v]) => `${k}:${v}`).join(" "),
    loras ? "LoRA: " + loras : null,
    refs.length ? `ref: ${refs.length}` : null,
  ].filter(Boolean).join(" · ");
  left.append(name, meta);

  const actions = document.createElement("div");
  actions.className = "recipe-item-actions";
  const applyButton = document.createElement("button");
  applyButton.type = "button";
  applyButton.className = "icon-action recipe-apply" + (isActive ? " is-active" : "");
  applyButton.innerHTML = RECIPE_ICONS.apply;
  applyButton.title = isActive ? `Unselect recipe: ${recipe.name}` : `Apply recipe: ${recipe.name}`;
  applyButton.setAttribute(
    "aria-label",
    isActive ? `Unselect recipe: ${recipe.name}` : `Apply recipe: ${recipe.name}`,
  );
  applyButton.addEventListener("click", () => {
    if (state.activeRecipeId === recipe.id) deselectRecipe(recipe);
    else applyRecipe(recipe);
  });

  const menu = document.createElement("details");
  menu.className = "recipe-menu";
  const summary = document.createElement("summary");
  summary.className = "icon-action";
  summary.title = "Recipe actions";
  summary.setAttribute("aria-label", `Actions for ${recipe.name}`);
  summary.innerHTML = RECIPE_ICONS.more;
  const pop = document.createElement("div");
  pop.className = "recipe-menu-pop";
  pop.setAttribute("role", "menu");
  const addMenuItem = (label, icon, handler, variant = "") => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "recipe-menu-item" + (variant ? " " + variant : "");
    button.setAttribute("role", "menuitem");
    button.innerHTML = RECIPE_ICONS[icon] + "<span></span>";
    button.querySelector("span").textContent = label;
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      menu.open = false;
      handler();
    });
    pop.appendChild(button);
  };
  addMenuItem("View", "view", () => openRecipeView(recipe));
  addMenuItem("Update from current", "update", () => updateRecipeFromCurrent(recipe));
  addMenuItem("Duplicate", "duplicate", () => duplicateRecipe(recipe));
  addMenuItem("Delete", "delete", async () => {
    await api("/api/recipes/" + encodeURIComponent(recipe.id), { method: "DELETE" });
    if (state.activeRecipeId === recipe.id) state.activeRecipeId = null;
    loadRecipes();
  }, "danger");
  menu.append(summary, pop);
  menu.addEventListener("toggle", () => {
    if (!menu.open) return;
    for (const other of document.querySelectorAll(".recipe-menu[open]")) {
      if (other !== menu) other.open = false;
    }
    placeRecipeMenu(summary, pop);
  });

  actions.append(applyButton, menu);
  head.append(left, actions);
  item.appendChild(head);
  return item;
}

function renderRecipes() {
  const list = $("#recipe-list");
  if (!list) return;
  closeRecipeMenus();
  const activeSlot = $("#recipe-active");
  const stylePreview = $("#recipe-style-preview");
  const active = activeRecipe();
  if (activeSlot) {
    activeSlot.replaceChildren();
    activeSlot.classList.toggle("hidden", !active);
    if (active) {
      const chip = document.createElement("span");
      chip.className = "chip studio recipe-chip";
      chip.append(uiIcon("check"), document.createTextNode(active.name));
      const clear = document.createElement("button");
      clear.type = "button";
      clear.className = "recipe-chip-clear";
      clear.title = `Unselect recipe: ${active.name}`;
      clear.setAttribute("aria-label", clear.title);
      clear.appendChild(uiIcon("close", "status-icon"));
      clear.addEventListener("click", () => deselectRecipe(active));
      activeSlot.append(chip, clear);
    }
  }
  if (stylePreview) {
    const style = String(active?.style || "").trim();
    stylePreview.replaceChildren();
    stylePreview.classList.toggle("hidden", !style);
    if (style) {
      const label = style.length > 80 ? style.slice(0, 80) + "…" : style;
      const prefix = document.createElement("b");
      prefix.textContent = "Style · ";
      stylePreview.append(prefix, document.createTextNode(label));
      stylePreview.title = style;
    } else {
      stylePreview.removeAttribute("title");
    }
  }
  const pick = $("#recipe-pick-label");
  if (pick) pick.textContent = active ? "Change" : "Browse recipes";
  list.innerHTML = "";
  if (!state.recipes.length) {
    const empty = document.createElement("div");
    empty.className = "studio-empty";
    empty.textContent = "No recipes yet. Configure a profile, then save it as a recipe.";
    list.appendChild(empty);
    return;
  }
  for (const recipe of state.recipes) {
    list.appendChild(buildRecipeTile(recipe));
  }
}

function deselectRecipe(recipe) {
  if (state.activeRecipeId !== recipe.id) return;
  invalidateRecipeApply();
  state.activeRecipeId = null;
  state.expectedRefs = [];
  const box = $("#prompt");
  const savedPrompt = String(recipe.prompt || "").trim();
  if (savedPrompt && box.value.trim() === savedPrompt) {
    box.value = "";
  }
  renderProfileFields();
  $("#negative").value = "";
  $("#lora-mode").value = "off";
  setWeightsMode("default");
  state.loraPicks = {};
  renderLoraPanel();
  updateComposerHint();
  renderRecipes();
  toast("Recipe unselected — inputs cleared", "ok");
}

function recipeRefLabel(ref, index) {
  return `Ref ${index + 1}${ref?.name ? " " + ref.name : ""}`;
}

function recipeRefLabels() {
  return state.expectedRefs
    .map((ref, index) => recipeRefLabel(ref, index))
    .join(", ");
}

function missingRecipeRefLabels() {
  return state.uploads
    .map((upload, index) => (
      upload?.missing_ref ? recipeRefLabel(state.expectedRefs[index], index) : null
    ))
    .filter(Boolean);
}

function uploadMatchesRecipeRef(upload, ref) {
  if (!isAttachedUpload(upload)) return false;
  if (ref?.kind && ref.kind !== "unknown" && upload.kind !== ref.kind) return false;
  if (ref?.upload_id && upload.id === ref.upload_id) return true;
  const expected = String(ref?.name || "").toLowerCase();
  return !expected || String(upload.original_name || "").toLowerCase() === expected;
}

function uploadsMatchRecipe(refs) {
  const attached = attachedUploads();
  if (attached.length !== refs.length) return false;
  return refs.every((ref, index) => uploadMatchesRecipeRef(attached[index], ref));
}

async function resolveRecipeUploads(refs, currentUploads = []) {
  if (!refs.length) return [];
  const fetched = await Promise.all(refs.map(async (ref) => {
    if (!ref?.upload_id) return null;
    try {
      const upload = await api("/api/uploads/" + encodeURIComponent(ref.upload_id));
      if (upload?.id !== ref.upload_id) return null;
      if (ref.kind && ref.kind !== "unknown" && upload.kind !== ref.kind) return null;
      return upload;
    } catch {
      return null;
    }
  }));
  const pool = currentUploads.filter(isAttachedUpload);
  const used = new Set(fetched.filter(Boolean).map((upload) => upload.id));
  return refs.map((ref, index) => {
    if (fetched[index]) return fetched[index];
    const nameOnly = ref?.upload_id ? { ...ref, upload_id: undefined } : ref;
    const match = pool.find((upload) => (
      !used.has(upload.id)
      && upload.id !== ref?.upload_id
      && uploadMatchesRecipeRef(upload, nameOnly)
    ));
    if (match) {
      used.add(match.id);
      return match;
    }
    return null;
  });
}

async function applyRecipe(recipe, { quiet = false } = {}) {
  const select = $("#profile");
  const option = [...select.options].find((o) => o.value === recipe.profile);
  if (!option) {
    return toast("Profile for this recipe is not available", "error");
  }
  if (option.disabled) {
    const known = state.allProfiles.find((profile) => profile.id === recipe.profile);
    if (known && profileScope(known) === "paid" && !state.modes.paid) {
      return toast(
        `${known.name} needs a remote paid backend. Add one to backends.json first.`,
        "error",
      );
    }
    return toast("Profile for this recipe is not available", "error");
  }
  const applyToken = nextRecipeApplyToken();
  state.activeRecipeId = recipe.id || null;
  select.value = recipe.profile;
  localStorage.setItem(PROFILE_STORAGE, recipe.profile);
  const changed = updateProfileMode(selectedProfile());
  renderProfileFields();
  if (changed) await refreshScopeData();
  if (applyToken !== state.recipeApplyToken) return null;
  if (Object.keys(recipe.params || {}).some((key) => WEIGHT_KEYS.has(key))) {
    setWeightsMode("custom");
  }
  for (const [axis, value] of Object.entries(recipe.presets || {})) {
    const el = document.getElementById("preset-" + axis);
    if (el) { el.value = value; state.presetPicks[axis] = value; syncPresetSegment(axis); }
  }
  for (const [key, value] of Object.entries(recipe.params || {})) {
    const el = document.getElementById("param-" + key);
    if (!el) continue;
    if (el.type === "checkbox") {
      el.checked = Boolean(value);
    } else if (el.tagName === "SELECT") {
      const next = value === undefined || value === null ? "" : String(value);
      // Keep the current engine's default when a saved pick belongs to the
      // other engine and is not offered here.
      if (Array.from(el.options).some((option) => option.value === next)) {
        el.value = next;
      }
    } else {
      el.value = value;
    }
  }
  state.dimsRequest += 1;
  if ("width" in (recipe.params || {}) || "height" in (recipe.params || {})) {
    state.sizeManual = true;
  } else {
    state.sizeManual = false;
    syncPresetDims({ force: true });
  }
  $("#negative").value = recipe.negative || "";
  $("#lora-mode").value = recipe.lora_mode || "off";
  state.loraPicks = {};
  state.loraReasons = {};
  for (const item of recipe.loras || []) {
    state.loraPicks[item.id] = { checked: true, weight: item.weight };
  }
  renderLoraPanel();
  const box = $("#prompt");
  if (recipe.prompt) box.value = recipe.prompt;
  const refs = Array.isArray(recipe.references) ? recipe.references : [];
  const maxRefs = Number(selectedProfile()?.max_inputs || 0);
  state.expectedRefs = maxRefs > 0 ? refs.slice(0, maxRefs) : [];
  renderRecipes();
  const tray = $("#recipes-tray");
  if (tray) tray.open = false;
  const previousUploads = attachedUploads();
  const resolvedUploads = await resolveRecipeUploads(state.expectedRefs, previousUploads);
  if (applyToken !== state.recipeApplyToken) return null;
  if (state.expectedRefs.length) {
    state.uploads = resolvedUploads.map((upload, index) => (
      upload || recipePlaceholder(state.expectedRefs[index])
    ));
    renderPreview();
  }
  const missing = missingRecipeRefLabels();
  const mismatch = state.expectedRefs.length > 0
    && attachedUploads().length > 0
    && !uploadsMatchRecipe(state.expectedRefs);
  updateComposerHint();
  if (missing.length) {
    toast(`Recipe applied: ${recipe.name} — replace ${missing.join(", ")}.`, "error");
  } else if (mismatch) {
    toast(`Recipe applied: ${recipe.name} — attach ${recipeRefLabels()} in order, or keep the current files.`, "error");
  } else if (!quiet) {
    toast("Recipe applied: " + recipe.name, "ok");
  }
}

function currentRecipePayload(extra = {}) {
  const profile = selectedProfile();
  if (!profile) return null;
  return {
    profile: profile.id,
    prompt: $("#prompt").value.trim(),
    presets: state.presetPicks,
    params: collectParams(),
    loras: selectedLoras(),
    references: Number(profile.max_inputs || 0) > 0
      ? attachedUploads().map((upload) => ({
          kind: upload.kind,
          name: upload.original_name || "",
          upload_id: upload.id,
        }))
      : [],
    lora_mode: $("#lora-mode").value,
    negative: $("#negative").value,
    ...extra,
  };
}

function saveCurrentRecipe() {
  const profile = selectedProfile();
  if (!profile) return toast("Choose a profile first", "error");
  openRecipeForm({
    title: "Save current as recipe",
    submitLabel: "Save recipe",
    name: profile.name,
    prompt: $("#prompt").value.trim(),
    style: activeRecipe()?.style || "",
    style_negative: activeRecipe()?.style_negative || "",
    note: "Captures the current prompt, profile, style, presets, advanced values, LoRAs, references and negative prompt.",
    onSubmit: async (values) => {
      const payload = currentRecipePayload(values);
      const entry = await api("/api/recipes", { method: "POST", json: payload });
      state.activeRecipeId = entry.id || null;
      await loadRecipes();
      const tray = $("#recipes-tray");
      if (tray) tray.open = false;
      renderRecipes();
      toast("Recipe saved", "ok");
    },
  });
}

async function saveResultAsRecipe() {
  const job = state.currentJob;
  if (!job || job.status !== "succeeded" || !job.outputs?.length) return;
  if (job.recipe_id) {
    try {
      const entry = await api("/api/recipes/from-job/" + job.id, {
        method: "POST",
        json: { id: job.recipe_id },
      });
      await loadRecipes();
      toast("Recipe updated: " + entry.name, "ok");
    } catch (error) {
      toast("Could not update recipe: " + error.message, "error");
    }
    return;
  }
  openRecipeForm({
    title: "Save result as recipe",
    submitLabel: "Save recipe",
    name: job.title || "Saved result",
    prompt: job.params?.style?.user_prompt ?? job.prompt ?? "",
    simple: true,
    note: "Captures this result's prompt, profile, seed, parameters and LoRA weights.",
    onSubmit: async (values) => {
      await api("/api/recipes/from-job/" + job.id, {
        method: "POST",
        json: { name: values.name, prompt: values.prompt },
      });
      toast("Recipe saved from result", "ok");
      await loadRecipes();
    },
  });
}

async function updateRecipeFromCurrent(recipe) {
  const payload = currentRecipePayload({
    id: recipe.id,
    name: recipe.name,
    description: recipe.description || "",
    style: recipe.style || "",
    style_negative: recipe.style_negative || "",
  });
  if (!payload) return toast("Choose a profile first", "error");
  try {
    await api("/api/recipes", { method: "POST", json: payload });
    await loadRecipes();
    toast("Recipe updated from current setup", "ok");
  } catch (error) {
    toast(error.message, "error");
  }
}

let recipeViewRecipeId = null;

function appendRecipeViewRow(grid, label, value) {
  if (!value) return;
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = String(value);
  grid.append(dt, dd);
}

function formatRecipeParams(values) {
  if (!values || typeof values !== "object") return "";
  return Object.entries(values)
    .map(([key, value]) => `${key}: ${value}`)
    .join(" · ");
}

function openRecipeView(recipe) {
  recipeViewRecipeId = recipe.id;
  $("#recipe-view-title").textContent = recipe.name || "Recipe";
  const body = $("#recipe-view-body");
  body.innerHTML = "";
  if (recipe.description) {
    const description = document.createElement("p");
    description.className = "recipe-view-description";
    description.textContent = recipe.description;
    body.appendChild(description);
  }
  const grid = document.createElement("dl");
  grid.className = "recipe-view-grid";
  const profile = state.allProfiles.find((item) => item.id === recipe.profile);
  const paidOnly = profile?.modes?.includes("paid") && !profile.modes.includes("local");
  appendRecipeViewRow(
    grid,
    "Profile",
    profile ? profile.name + (paidOnly ? " (Paid)" : "") : recipe.profile,
  );
  appendRecipeViewRow(grid, "Starter prompt", recipe.prompt);
  appendRecipeViewRow(grid, "Style", recipe.style);
  appendRecipeViewRow(grid, "Style negative", recipe.style_negative);
  appendRecipeViewRow(grid, "Lora mode", recipe.lora_mode);
  appendRecipeViewRow(grid, "Negative prompt", recipe.negative);
  appendRecipeViewRow(grid, "Presets", formatRecipeParams(recipe.presets));
  appendRecipeViewRow(grid, "Advanced", formatRecipeParams(recipe.params));
  const loras = (recipe.loras || [])
    .map((item) => `${item.id}${item.weight != null ? ` @ ${item.weight}` : ""}`)
    .join(", ");
  appendRecipeViewRow(grid, "LoRAs", loras);
  const refs = Array.isArray(recipe.references) ? recipe.references : [];
  appendRecipeViewRow(
    grid,
    "References",
    refs.map((ref, index) =>
      `Ref ${index + 1}${ref.kind ? " · " + ref.kind : ""}${ref.name ? " · " + ref.name : ""}`
    ).join(", "),
  );
  body.appendChild(grid);
  $("#recipe-view-modal").classList.remove("hidden");
  setTimeout(() => $("#btn-close-recipe-view").focus(), 0);
}

function closeRecipeView() {
  recipeViewRecipeId = null;
  $("#recipe-view-modal").classList.add("hidden");
}

function editRecipe(recipe) {
  openRecipeForm({
    title: "Edit recipe",
    submitLabel: "Save changes",
    name: recipe.name,
    description: recipe.description || "",
    prompt: recipe.prompt || "",
    style: recipe.style || "",
    style_negative: recipe.style_negative || "",
    note: "Edits the recipe's saved fields. Use Update from current to capture the composer setup.",
    onSubmit: async (values) => {
      const payload = { ...recipe, ...values };
      delete payload.created_at;
      delete payload.updated_at;
      await api("/api/recipes", { method: "POST", json: payload });
      await loadRecipes();
      toast("Recipe updated", "ok");
    },
  });
}

function duplicateRecipe(recipe) {
  openRecipeForm({
    title: "Duplicate recipe",
    submitLabel: "Create copy",
    name: recipe.name + " copy",
    description: recipe.description || "",
    prompt: recipe.prompt || "",
    style: recipe.style || "",
    style_negative: recipe.style_negative || "",
    note: "Copies every saved setting; the copy gets its own id.",
    onSubmit: async (values) => {
      const payload = { ...recipe, ...values };
      delete payload.id;
      delete payload.created_at;
      delete payload.updated_at;
      await api("/api/recipes", { method: "POST", json: payload });
      await loadRecipes();
      toast("Recipe duplicated", "ok");
    },
  });
}

let workflowImportReturnFocus = null;
let workflowImportReturnToSettings = false;
let workflowImportGeneration = 0;
let workflowImportRequest = 0;
let workflowImportFileRequest = 0;

function populateWorkflowImportBackends() {
  const select = $("#workflow-import-backend");
  if (!select) return;
  const selected = select.value || state.defaultBackend || "";
  select.innerHTML = "";
  for (const backend of state.backends || []) {
    if (backend.enabled === false) continue;
    const option = document.createElement("option");
    option.value = backend.id;
    option.textContent = `${backend.name || backend.id}${
      backend.origin === "overlay" ? " · overlay" : ""
    }`;
    select.appendChild(option);
  }
  if (!select.options.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No configured renderer";
    select.appendChild(option);
    select.disabled = true;
  } else {
    select.disabled = false;
    if ([...select.options].some((option) => option.value === selected)) {
      select.value = selected;
    }
  }
}

function setWorkflowImportError(message) {
  const box = $("#workflow-import-error");
  if (!box) return;
  box.textContent = message || "";
  box.classList.toggle("hidden", !message);
}

function workflowImportErrorMessage(error) {
  if (error?.detail?.message) return error.detail.message;
  if (typeof error?.message === "string") {
    try {
      const parsed = JSON.parse(error.message);
      if (typeof parsed?.message === "string") return parsed.message;
    } catch {
      // The API also uses ordinary string details.
    }
  }
  return error?.message || "Workflow import failed.";
}

function clearWorkflowImportResult() {
  $("#workflow-import-result").replaceChildren();
  $("#workflow-import-result").classList.add("hidden");
}

function invalidateWorkflowImportRequests() {
  workflowImportGeneration += 1;
  workflowImportRequest += 1;
  workflowImportFileRequest += 1;
  const button = $("#btn-review-workflow-import");
  if (button) {
    button.disabled = false;
    button.textContent = "Review with renderer";
  }
}

function workflowImportInputsChanged() {
  workflowImportRequest += 1;
  workflowImportFileRequest += 1;
  clearWorkflowImportResult();
  setWorkflowImportError("");
  $("#workflow-import-summary").textContent =
    "Ready for configured-renderer review.";
  $("#btn-review-workflow-import").disabled = false;
  $("#btn-review-workflow-import").textContent = "Review with renderer";
}

function workflowImportSnapshot() {
  return JSON.stringify({
    backend: $("#workflow-import-backend").value,
    raw: $("#workflow-import-json").value.trim(),
    profileId: $("#workflow-import-profile-id").value.trim(),
    name: $("#workflow-import-name").value.trim(),
    kind: $("#workflow-import-kind").value,
  });
}

function workflowImportContextCurrent(generation, fingerprint = null) {
  return generation === workflowImportGeneration
    && !$("#workflow-import-modal").classList.contains("hidden")
    && (fingerprint === null || fingerprint === workflowImportSnapshot());
}

function openWorkflowImport() {
  invalidateWorkflowImportRequests();
  workflowImportReturnFocus = document.activeElement;
  workflowImportReturnToSettings = !$("#settings-modal").classList.contains("hidden");
  $("#settings-modal").classList.add("hidden");
  populateWorkflowImportBackends();
  $("#workflow-import-json").value = "";
  $("#workflow-import-file").value = "";
  $("#workflow-import-profile-id").value = "imported-workflow";
  $("#workflow-import-name").value = "Imported workflow";
  $("#workflow-import-kind").value = "image";
  $("#workflow-import-summary").textContent = "No import requested.";
  clearWorkflowImportResult();
  setWorkflowImportError("");
  $("#workflow-import-modal").classList.remove("hidden");
  setTimeout(() => $("#workflow-import-json").focus(), 0);
}

function closeWorkflowImport() {
  invalidateWorkflowImportRequests();
  $("#workflow-import-modal").classList.add("hidden");
  if (workflowImportReturnToSettings) {
    $("#settings-modal").classList.remove("hidden");
  }
  const target = workflowImportReturnFocus
    && document.contains(workflowImportReturnFocus)
    ? workflowImportReturnFocus
    : $("#btn-import-workflow");
  target?.focus();
  workflowImportReturnFocus = null;
  workflowImportReturnToSettings = false;
}

function workflowImportFocusedControls() {
  return Array.from($("#workflow-import-modal").querySelectorAll(
    'button:not([disabled]), input:not([disabled]), '
      + 'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )).filter((element) => !element.closest(".hidden, [hidden]"));
}

function handleWorkflowImportKeyboard(event) {
  const modal = $("#workflow-import-modal");
  if (!modal || modal.classList.contains("hidden")) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeWorkflowImport();
    return;
  }
  if (event.key !== "Tab") return;
  const controls = workflowImportFocusedControls();
  if (!controls.length) {
    event.preventDefault();
    modal.focus();
    return;
  }
  const first = controls[0];
  const last = controls[controls.length - 1];
  const outside = !modal.contains(document.activeElement);
  if (event.shiftKey && (document.activeElement === first || outside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || outside)) {
    event.preventDefault();
    first.focus();
  }
}

function appendWorkflowImportSection(box, title, items, { empty = null } = {}) {
  if (!items?.length && !empty) return;
  const heading = document.createElement("h3");
  heading.textContent = title;
  const list = document.createElement("ul");
  for (const item of items || []) {
    const row = document.createElement("li");
    row.className = item.className || "";
    row.textContent = item.text;
    list.appendChild(row);
  }
  if (!items?.length) {
    const row = document.createElement("li");
    row.className = "success-item";
    row.textContent = empty;
    list.appendChild(row);
  }
  box.append(heading, list);
}

function renderWorkflowImportResult(result) {
  const box = $("#workflow-import-result");
  box.replaceChildren();
  box.classList.remove("hidden");
  const candidate = result.candidate;
  const validation = candidate?.validation || {};
  const title = document.createElement("h3");
  title.textContent = candidate
    ? `${candidate.profile.name} · review only`
    : "Import needs attention";
  const inert = document.createElement("p");
  inert.className = "tiny";
  inert.textContent = candidate
    ? "Candidate is disabled. No profile, model or runnable workflow was changed."
    : "No runnable candidate was created.";
  inert.classList.add("inert-label");
  const summary = document.createElement("div");
  summary.className = "workflow-import-summary-grid";
  for (const [label, value] of [
    ["Nodes", result.node_count ?? result.nodes?.length ?? 0],
    ["Detected inputs", result.inputs?.length || 0],
    ["Dependencies", validation.models?.references?.length || 0],
  ]) {
    const cell = document.createElement("div");
    const valueNode = document.createElement("b");
    valueNode.textContent = String(value);
    const labelNode = document.createElement("span");
    labelNode.className = "tiny muted";
    labelNode.textContent = label;
    cell.append(valueNode, labelNode);
    summary.appendChild(cell);
  }
  box.append(title, inert, summary);

  const diagnostics = [
    ...(result.diagnostics || []),
    ...(validation.blockers || []),
  ];
  const seen = new Set();
  appendWorkflowImportSection(
    box,
    "Renderer diagnostics",
    diagnostics
      .filter((item) => {
        const key = `${item.code}:${item.node_id || ""}:${item.message}`;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
      })
      .map((item) => ({
        text: `${item.code}${item.node_id ? ` · node ${item.node_id}` : ""}: ${item.message}`,
        className: item.severity === "warning"
          ? "warning-item"
          : "error-item",
      })),
    { empty: "No missing or unsupported nodes reported." },
  );
  appendWorkflowImportSection(
    box,
    "Detected inputs",
    (result.inputs || []).map((item) => ({
      text: `${item.kind} · ${item.name} · node ${item.node_id}`,
      className: "success-item",
    })),
    { empty: "No supported input loader was detected." },
  );
  appendWorkflowImportSection(
    box,
    "Model dependencies",
    (validation.models?.references || []).map((item) => ({
      text: `${item.kind} · ${item.value} — ${
        item.resolution === "path"
          ? `validate ${item.requirement}`
          : item.resolution_reason || "server model validation required"
      }`,
      className: item.resolution === "path" ? "warning-item" : "error-item",
    })),
    { empty: "No loader model dependencies were detected." },
  );
  $("#workflow-import-summary").textContent = candidate
    ? validation.blocked
      ? "Review complete · candidate blocked"
      : "Review complete · candidate remains inert"
    : "Review complete · no candidate";
}

async function loadWorkflowImportFile() {
  const file = $("#workflow-import-file").files?.[0];
  if (!file) return;
  const generation = workflowImportGeneration;
  const request = ++workflowImportFileRequest;
  workflowImportRequest += 1;
  const fingerprint = workflowImportSnapshot();
  clearWorkflowImportResult();
  setWorkflowImportError("");
  $("#workflow-import-summary").textContent = `Reading ${file.name}…`;
  $("#btn-review-workflow-import").disabled = false;
  $("#btn-review-workflow-import").textContent = "Review with renderer";
  try {
    const text = await file.text();
    if (
      !workflowImportContextCurrent(generation, fingerprint)
      || request !== workflowImportFileRequest
    ) return;
    workflowImportRequest += 1;
    $("#workflow-import-json").value = text;
    clearWorkflowImportResult();
    setWorkflowImportError("");
    $("#workflow-import-summary").textContent = `Loaded ${file.name}`;
  } catch (error) {
    if (
      !workflowImportContextCurrent(generation, fingerprint)
      || request !== workflowImportFileRequest
    ) return;
    clearWorkflowImportResult();
    setWorkflowImportError(`Could not read ${file.name}: ${error.message}`);
    $("#workflow-import-summary").textContent =
      "File read failed; no candidate was created.";
  }
}

async function reviewWorkflowImport() {
  const button = $("#btn-review-workflow-import");
  const raw = $("#workflow-import-json").value.trim();
  let workflow;
  setWorkflowImportError("");
  try {
    if (!raw) throw new Error("Paste a workflow or choose a JSON file.");
    workflow = JSON.parse(raw);
    if (!workflow || typeof workflow !== "object" || Array.isArray(workflow)) {
      throw new Error("Expected a workflow object, not an array.");
    }
    if (!$("#workflow-import-backend").value) {
      throw new Error("Select a configured renderer first.");
    }
  } catch (error) {
    setWorkflowImportError(error.message);
    return;
  }
  const generation = workflowImportGeneration;
  const request = ++workflowImportRequest;
  const fingerprint = workflowImportSnapshot();
  workflowImportFileRequest += 1;
  clearWorkflowImportResult();
  button.disabled = true;
  button.textContent = "Reviewing…";
  $("#workflow-import-summary").textContent = "Reading configured renderer nodes…";
  try {
    const result = await api("/api/workflows/import", {
      method: "POST",
      json: {
        workflow,
        backend: $("#workflow-import-backend").value,
        profile_id: $("#workflow-import-profile-id").value.trim(),
        name: $("#workflow-import-name").value.trim(),
        kind: $("#workflow-import-kind").value,
        rating: "public",
      },
    });
    if (
      !workflowImportContextCurrent(generation, fingerprint)
      || request !== workflowImportRequest
    ) return;
    renderWorkflowImportResult(result);
  } catch (error) {
    if (
      !workflowImportContextCurrent(generation, fingerprint)
      || request !== workflowImportRequest
    ) return;
    clearWorkflowImportResult();
    setWorkflowImportError(workflowImportErrorMessage(error));
    $("#workflow-import-summary").textContent = "Review failed; no candidate was created.";
  } finally {
    if (
      workflowImportContextCurrent(generation)
      && request === workflowImportRequest
    ) {
      button.disabled = false;
      button.textContent = "Review with renderer";
    }
  }
}

const RECIPE_IMPORT_KEYS = [
  "id", "name", "description", "profile", "presets", "params", "loras",
  "references", "lora_mode", "negative", "prompt", "style", "style_negative",
];

function recipeImportExample() {
  return {
    name: "Moody portrait",
    description: "Late-afternoon window light, muted palette.",
    profile: "sdxl_fast",
    presets: { quality: "standard", aspect: "2:3" },
    params: { width: 832, height: 1216, steps: 8, cfg: 2, seed: 42 },
    loras: [],
    references: [],
    lora_mode: "off",
    negative: "blurry, watermark, extra fingers",
    prompt: "A moody portrait by a rain-streaked window, soft afternoon light",
    style: "",
    style_negative: "",
  };
}

function setRecipeImportError(message) {
  const box = $("#recipe-import-error");
  if (!box) return;
  box.textContent = message || "";
  box.classList.toggle("hidden", !message);
}

function updateRecipeImportSummary() {
  const summary = $("#recipe-import-summary");
  if (!summary) return;
  const parsed = parseRecipeImport($("#recipe-import-json").value, { quiet: true });
  summary.textContent = parsed
    ? `Ready: ${parsed.name || "Untitled"} · ${parsed.profile}` +
      `${state.recipes.some((r) => r.id === parsed.id) ? " · updates existing" : ""}`
    : "";
}

function parseRecipeImport(text, { quiet = false } = {}) {
  if (!String(text || "").trim()) {
    if (!quiet) throw new Error("Paste a recipe object or choose a JSON file.");
    return null;
  }
  let data;
  try {
    data = JSON.parse(text);
  } catch (error) {
    if (quiet) return null;
    throw new Error("Not valid JSON: " + error.message);
  }
  const fail = (message) => {
    if (quiet) return null;
    throw new Error(message);
  };
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    return fail("Expected a single recipe object, not an array.");
  }
  const payload = {};
  for (const key of RECIPE_IMPORT_KEYS) {
    if (key in data) payload[key] = data[key];
  }
  if (!("style" in payload) && data.prompt_suffix !== undefined) {
    if (typeof data.prompt_suffix !== "string") {
      return fail("`prompt_suffix` must be a string.");
    }
    payload.style = data.prompt_suffix;
  }
  if (payload.id !== undefined && (typeof payload.id !== "string" || !payload.id.trim())) {
    return fail("`id` must be a non-empty string when present.");
  }
  if (typeof payload.profile !== "string" || !payload.profile.trim()) {
    return fail("`profile` is required, for example \"sdxl_fast\".");
  }
  for (const key of [
    "name", "description", "lora_mode", "negative", "prompt", "style", "style_negative",
  ]) {
    if (payload[key] !== undefined && typeof payload[key] !== "string") {
      return fail("`" + key + "` must be a string.");
    }
  }
  for (const key of ["presets", "params"]) {
    if (payload[key] === undefined) continue;
    if (!payload[key] || typeof payload[key] !== "object" || Array.isArray(payload[key])) {
      return fail("`" + key + "` must be an object.");
    }
  }
  if (payload.loras !== undefined) {
    if (!Array.isArray(payload.loras)) return fail("`loras` must be an array.");
    for (const [index, item] of payload.loras.entries()) {
      if (!item || typeof item !== "object" || Array.isArray(item) || !item.id) {
        return fail("`loras[" + index + "]` needs an `id`.");
      }
    }
  }
  if (payload.references !== undefined) {
    if (!Array.isArray(payload.references)) return fail("`references` must be an array.");
    for (const [index, item] of payload.references.entries()) {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        return fail("`references[" + index + "]` must be an object with `kind` and `name`.");
      }
      if (item.upload_id !== undefined && typeof item.upload_id !== "string") {
        return fail("`references[" + index + "].upload_id` must be a string.");
      }
    }
  }
  return payload;
}

function openRecipeImport() {
  $("#recipe-import-json").value = "";
  $("#recipe-import-file").value = "";
  $("#recipe-import-summary").textContent = "";
  setRecipeImportError("");
  $("#recipe-import-modal").classList.remove("hidden");
  setTimeout(() => $("#recipe-import-json").focus(), 0);
}

function closeRecipeImport() {
  $("#recipe-import-modal").classList.add("hidden");
}

async function importRecipe() {
  const button = $("#btn-submit-recipe-import");
  let payload;
  try {
    payload = parseRecipeImport($("#recipe-import-json").value);
  } catch (error) {
    setRecipeImportError(error.message);
    return;
  }
  setRecipeImportError("");
  const existing = payload.id && state.recipes.some((recipe) => recipe.id === payload.id);
  button.disabled = true;
  button.textContent = "Importing…";
  try {
    const entry = await api("/api/recipes", { method: "POST", json: payload });
    closeRecipeImport();
    await loadRecipes();
    toast(
      (existing ? "Recipe updated: " : "Recipe imported: ") + entry.name,
      "ok",
    );
  } catch (error) {
    setRecipeImportError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Import recipe";
  }
}

async function loadRecipeImportFile(event) {
  const file = event.target.files && event.target.files[0];
  if (!file) return;
  try {
    $("#recipe-import-json").value = await file.text();
    setRecipeImportError("");
    updateRecipeImportSummary();
  } catch (error) {
    setRecipeImportError("Could not read " + file.name + ": " + error.message);
  }
}

function openRecipeForm(options) {
  state.recipeFormSubmit = options.onSubmit;
  $("#recipe-form-title").textContent = options.title || "Recipe";
  $("#btn-submit-recipe-form").textContent = options.submitLabel || "Save recipe";
  $("#recipe-name").value = options.name || "";
  $("#recipe-description").value = options.description || "";
  $("#recipe-prompt").value = options.prompt || "";
  $("#recipe-style").value = options.style || "";
  $("#recipe-style-negative").value = options.style_negative || "";
  const styleField = $("#recipe-style");
  if (styleField) {
    const editProfile = (selectedProfile()?.input_kind || selectedProfile()?.requires_input) === "image";
    styleField.placeholder = editProfile
      ? "Restyle this image as a cel-shaded anime frame. {prompt}"
      : "anime key visual of {prompt}, cel shading, vibrant";
  }
  document.querySelectorAll("#recipe-form .recipe-form-advanced").forEach((field) => {
    field.classList.toggle("hidden", Boolean(options.simple));
  });
  const note = $("#recipe-form-note");
  note.textContent = options.note || "";
  note.classList.toggle("hidden", !options.note);
  const error = $("#recipe-form-error");
  error.textContent = "";
  error.classList.add("hidden");
  $("#recipe-form-modal").classList.remove("hidden");
  setTimeout(() => {
    $("#recipe-name").focus();
    $("#recipe-name").select();
  }, 0);
}

function closeRecipeForm() {
  state.recipeFormSubmit = null;
  $("#recipe-form-modal").classList.add("hidden");
}

async function submitRecipeForm(event) {
  event.preventDefault();
  const name = $("#recipe-name").value.trim();
  const error = $("#recipe-form-error");
  if (!name) {
    error.textContent = "Give the recipe a name.";
    error.classList.remove("hidden");
    $("#recipe-name").focus();
    return;
  }
  const values = {
    name,
    description: $("#recipe-description").value.trim(),
    prompt: $("#recipe-prompt").value.trim(),
    style: $("#recipe-style").value.trim(),
    style_negative: $("#recipe-style-negative").value.trim(),
  };
  const handler = state.recipeFormSubmit;
  if (!handler) return;
  const button = $("#btn-submit-recipe-form");
  button.disabled = true;
  error.classList.add("hidden");
  try {
    await handler(values);
    closeRecipeForm();
  } catch (err) {
    error.textContent = err.message;
    error.classList.remove("hidden");
  } finally {
    button.disabled = false;
  }
}

/* ---------- actions ---------- */

async function enhancePrompt() {
  const prompt = $("#prompt").value.trim();
  if (!prompt) return toast("Write a prompt first.", "error");
  const button = $("#btn-enhance");
  button.disabled = true;
  setButtonLabel(button, "Thinking…", "spark");
  try {
    const data = await api("/api/prompt/enhance", { method: "POST", json: { prompt } });
    $("#prompt").value = data.prompt;
    if (data.fallback) {
      toast(data.reason || "Enhancer refused; kept your prompt.", "warn");
    } else {
      const providerNames = {
        "qwen-local": "Qwen Local",
        "openai-compatible": "the configured endpoint",
        opencode: "OpenCode",
      };
      const engine = providerNames[data.provider || data.engine] || "the selected provider";
      toast(`Prompt enhanced with ${engine}`, "ok");
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    setButtonLabel(button, "Enhance prompt", "spark");
  }
}

async function describeAsPrompt() {
  const job = state.currentJob;
  const output = (job?.outputs || []).find((item) => item.kind === "image");
  if (!output) return;
  try {
    const response = await fetch(withToken(output.url));
    if (!response.ok) throw new Error("HTTP " + response.status);
    const blob = await response.blob();
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(reader.error || new Error("could not read the image"));
      reader.readAsDataURL(blob);
    });
    setChatAttachment(dataUrl, "Result image", blob.type || "image/jpeg");
    openChat();
    const input = $("#chat-input");
    input.value =
      "Turn this result into a reusable prompt. Name the profile and aspect ratio, and put the prompt in a fenced code block.";
    input.focus();
  } catch (error) {
    toast("Could not attach the result: " + error.message, "error");
  }
}

async function reuseJob() {
  const job = state.currentJob;
  if (!job) return;
  if (job.mode && job.mode !== state.mode) {
    await setMode(job.mode, { reload: true, keepJob: true, announce: false });
  }
  const params = job.params || {};
  await applyRecipe({
    name: "this result",
    profile: job.profile,
    presets: params.presets || {},
    params,
    negative: job.negative || "",
    lora_mode: job.lora_mode || params.lora_mode || "off",
    loras: job.loras || params.loras || [],
    references: [],
  }, { quiet: true });
  if ($("#profile").value !== job.profile) return;
  if (job.recipe_id && state.recipes.some((recipe) => recipe.id === job.recipe_id)) {
    state.activeRecipeId = job.recipe_id;
    renderRecipes();
  }
  $("#prompt").value = job.params?.style?.user_prompt ?? job.prompt ?? "";
  $("#negative").value = job.params?.style?.user_negative ?? job.negative ?? "";
  $("#notify-discord").checked = Boolean(job.notify_discord);
  $("#notify-telegram").checked = Boolean(job.notify_telegram);
  const backend = Array.from($("#backend").options || []).find(
    (option) => option.value === job.backend,
  );
  if (backend) $("#backend").value = job.backend;
  state.uploads = [];
  renderPreview();
  updateComposerHint();
  const composer = document.querySelector(".composer");
  if (composer) composer.scrollIntoView({ behavior: "smooth", block: "start" });
  toast("Re-used this result in the Create pane.", "ok");
}

function updateReviseButton() {
  const button = $("#btn-revise-submit");
  if (!button) return;
  const hasText = Boolean($("#revise-input").value.trim());
  const hasProfile = Boolean(selectedReviseProfile());
  button.disabled = !hasText || !hasProfile;
  button.title = !hasProfile
    ? "No edit profile is available for this result"
    : hasText
      ? "Use this result as input and apply the revision text"
      : "Type a revision first";
}

const SETTINGS_TAB_ALIASES = {
  general: "services",
  generation: "services",
  notifications: "services",
  workflows: "services",
  workflow: "services",
  policy: "services",
  content: "services",
  nsfw: "services",
};
const SETTINGS_SECTION_SCROLL = new Set([
  "generation",
  "notifications",
  "workflows",
  "policy",
]);

function setSettingsTab(name, { focus = false, scrollTo = null } = {}) {
  const tabs = $$("[data-settings-tab]");
  const names = tabs.map((tab) => tab.dataset.settingsTab);
  let target = String(name || "services").trim().toLowerCase();
  target = SETTINGS_TAB_ALIASES[target] || target;
  if (!names.includes(target)) target = "services";
  for (const tab of tabs) {
    const active = tab.dataset.settingsTab === target;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    if (panel) {
      panel.classList.toggle("hidden", !active);
      panel.hidden = !active;
    }
    if (active && focus) tab.focus();
  }
  if (target === "models") {
    loadModels();
    loadEngines();
    refreshCustomModels({ profiles: true });
  }
  if (target === "paid") {
    // A direct link to the budget section should open it even in Local scope.
    for (const el of $$(".settings-paid")) el.classList.remove("hidden");
    loadBackends(true);
    refreshPaidStatus();
  }
  const body = $("#settings-modal .modal-body");
  if (body) body.scrollTop = 0;
  if (scrollTo) {
    const heading = Array.from(
      document.querySelectorAll("#settings-panel-" + target + " h3"),
    ).find((item) => item.textContent.trim().toLowerCase() === scrollTo);
    if (heading) {
      setTimeout(() => heading.scrollIntoView({ block: "start", behavior: "smooth" }), 40);
    }
  }
  return target;
}

function openSettings(tab = null) {
  $("#docs-modal").classList.add("hidden");
  $("#settings-modal").classList.remove("hidden");
  const requested = tab ? String(tab).trim().toLowerCase() : "services";
  const scrollTo = SETTINGS_SECTION_SCROLL.has(requested) ? requested : null;
  const target = setSettingsTab(requested, { scrollTo });
  updateUrl({ panel: "settings", tab: tab ? target : null });
  checkHealth();
  refreshResources(true);
  loadModels();
}

function closeSettings() {
  $("#settings-modal").classList.add("hidden");
  renderSettingsSections();
  updateUrl({ panel: null, tab: null });
}

function docsSlug(text) {
  return String(text)
    .toLowerCase()
    .replace(/[`*_]/g, "")
    .replace(/[^a-z0-9\s-]/g, "")
    .trim()
    .replace(/\s+/g, "-");
}

// The page being rendered; relative guide links resolve against its folder.
let docsBase = "README.md";
let docsRequest = 0;

function resolveDocsLink(href) {
  const [file, anchor = ""] = href.split("#");
  if (!/\.md$/.test(file) || /^[a-z]+:/i.test(file) || file.startsWith("/")) return null;
  const parts = docsBase.split("/").slice(0, -1);
  for (const part of file.split("/")) {
    if (part === "..") parts.pop();
    else if (part && part !== ".") parts.push(part);
  }
  const target = parts.join("/");
  if (target !== "README.md" && !target.startsWith("docs/")) return null;
  return { target, anchor };
}

function renderDocsInline(text) {
  let html = String(text);
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/!\[([^\]]*)\]\([^)\s]+\)/g, "$1");
  html = html.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
    if (/^https?:\/\//.test(href)) {
      return `<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    }
    if (href.startsWith("#")) return `<a href="${href}">${label}</a>`;
    const page = resolveDocsLink(href);
    if (page) {
      return `<a href="#" data-doc="${page.target}" data-anchor="${page.anchor}">${label}</a>`;
    }
    return label;
  });
  html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  return html;
}

function renderDocsMarkdown(text) {
  const source = escapeHtml(text || "");
  const blocks = [];
  const stashed = source.replace(/```[a-zA-Z0-9_-]*\n?([\s\S]*?)```/g, (_, code) => {
    blocks.push(
      '<pre class="docs-code"><code>' + code.replace(/\n$/, "") + "</code></pre>"
    );
    return "\u0000" + (blocks.length - 1) + "\u0000";
  });
  const lines = stashed.split("\n");
  const out = [];
  const paragraph = [];
  let list = null;
  let itemText = "";
  let index = 0;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    out.push("<p>" + renderDocsInline(paragraph.join(" ")) + "</p>");
    paragraph.length = 0;
  };
  const closeList = () => {
    if (!list) return;
    out.push("</" + list + ">");
    list = null;
  };
  const tableCells = (row) =>
    row
      .trim()
      .replace(/^\|/, "")
      .replace(/(?<!\\)\|$/, "")
      .split(/(?<!\\)\|/)
      .map((cell) => cell.replace(/\\\|/g, "|").trim());

  while (index < lines.length) {
    const raw = lines[index];
    const line = raw.trim();
    const codeMatch = line.match(/^\u0000(\d+)\u0000$/);
    if (codeMatch) {
      flushParagraph();
      closeList();
      out.push(blocks[Number(codeMatch[1])]);
      index += 1;
      continue;
    }
    if (!line) {
      flushParagraph();
      closeList();
      index += 1;
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      closeList();
      const level = heading[1].length;
      out.push(
        `<h${level} id="${docsSlug(heading[2])}">${renderDocsInline(heading[2])}</h${level}>`
      );
      index += 1;
      continue;
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) {
      flushParagraph();
      closeList();
      out.push("<hr>");
      index += 1;
      continue;
    }
    if (line.startsWith(">")) {
      flushParagraph();
      closeList();
      const quote = [];
      while (index < lines.length && lines[index].trim().startsWith(">")) {
        quote.push(lines[index].trim().replace(/^>\s?/, ""));
        index += 1;
      }
      out.push("<blockquote>" + renderDocsInline(quote.join(" ")) + "</blockquote>");
      continue;
    }
    if (
      line.startsWith("|") &&
      index + 1 < lines.length &&
      /^\|?[\s:|-]+\|[\s:|-]*$/.test(lines[index + 1].trim())
    ) {
      flushParagraph();
      closeList();
      const header = tableCells(line);
      index += 2;
      const rows = [];
      while (index < lines.length && lines[index].trim().startsWith("|")) {
        rows.push(tableCells(lines[index]));
        index += 1;
      }
      let table = "<table><thead><tr>";
      for (const cell of header) table += "<th>" + renderDocsInline(cell) + "</th>";
      table += "</tr></thead><tbody>";
      for (const row of rows) {
        table += "<tr>";
        for (const cell of row) table += "<td>" + renderDocsInline(cell) + "</td>";
        table += "</tr>";
      }
      out.push(table + "</tbody></table>");
      continue;
    }
    const bullet = line.match(/^[-*+]\s+(.*)$/);
    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    if (bullet || numbered) {
      flushParagraph();
      const kind = numbered ? "ol" : "ul";
      if (list !== kind) {
        closeList();
        out.push("<" + kind + ">");
        list = kind;
      }
      itemText = (bullet || numbered)[1];
      out.push("<li>" + renderDocsInline(itemText) + "</li>");
      index += 1;
      continue;
    }
    if (list && /^\s+\S/.test(raw)) {
      // An indented line continues the previous list item.
      itemText += " " + line;
      out[out.length - 1] = "<li>" + renderDocsInline(itemText) + "</li>";
      index += 1;
      continue;
    }
    paragraph.push(line);
    index += 1;
  }
  flushParagraph();
  closeList();
  return out.join("\n");
}

function renderDocsPaths(paths) {
  const list = $("#docs-path-list");
  if (!list) return;
  list.innerHTML = "";
  for (const [key, value] of Object.entries(paths || {})) {
    const row = document.createElement("div");
    const label = document.createElement("b");
    label.textContent = key;
    const code = document.createElement("span");
    code.textContent = value;
    row.append(label, code);
    list.appendChild(row);
  }
}

async function loadDocs(doc = "README.md", anchor = "") {
  const ticket = ++docsRequest;
  let data;
  try {
    data = await api(
      "/api/docs" + (doc === "README.md" ? "" : "?doc=" + encodeURIComponent(doc))
    );
  } catch (error) {
    if (ticket !== docsRequest) return;
    throw error;
  }
  // A newer selection owns the panel; drop this response.
  if (ticket !== docsRequest) return;
  const guide = $("#docs-guide");
  if (guide) {
    docsBase = doc;
    const back = doc === "README.md"
      ? ""
      : '<p><a href="#" data-doc="README.md" data-anchor="">← Handbook</a></p>';
    guide.innerHTML = back + renderDocsMarkdown(data.readme || "");
    const body = $("#docs-modal .modal-body");
    const heading = anchor ? document.getElementById(anchor) : null;
    if (heading) heading.scrollIntoView();
    else if (body) body.scrollTop = 0;
  }
  renderDocsPaths(data.paths);
}

async function openDocPage(link) {
  try {
    await loadDocs(link.dataset.doc, link.dataset.anchor || "");
  } catch (error) {
    toast("Could not load that page: " + error.message, "error");
  }
}

function setDocsTab(name) {
  const tab = name === "paths" ? "paths" : "guide";
  for (const item of $$("[data-docs-tab]")) {
    item.classList.toggle("active", item.dataset.docsTab === tab);
  }
  $("#docs-guide").classList.toggle("hidden", tab !== "guide");
  $("#docs-paths").classList.toggle("hidden", tab !== "paths");
  const body = $("#docs-modal .modal-body");
  if (body) body.scrollTop = 0;
}

async function openDocs(tab = null, doc = "README.md") {
  setDocsTab(tab === "paths" ? "paths" : "guide");
  $("#settings-modal").classList.add("hidden");
  $("#docs-modal").classList.remove("hidden");
  updateUrl({ panel: "docs", tab: tab === "paths" ? "paths" : "guide" });
  try {
    await loadDocs(doc || "README.md");
  } catch (error) {
    toast("Could not load the docs: " + error.message, "error");
  }
}

function closeDocs() {
  $("#docs-modal").classList.add("hidden");
  updateUrl({ panel: null, tab: null });
}

async function revealOutputs() {
  try {
    const result = await api("/api/outputs/open", { method: "POST" });
    toast("Opened the output folder on the Kiyora machine: " + result.path, "ok");
  } catch (error) {
    toast(error.message || "Could not open the output folder.", "error");
  }
}

async function toggleFavorite() {
  const job = state.currentJob;
  if (!job || !job.outputs?.length) return;
  if (state.favoritePending?.has(job.id)) return;
  const id = job.id;
  const previous = Boolean(job.favorite);
  const target = !previous;
  state.favoritePending.add(id);
  job.favorite = target;
  renderFavoriteButton(job);
  try {
    const data = await api(
      scopedPath(
        "/api/jobs/" + encodeURIComponent(id) + "/favorite",
        job.mode || state.mode,
      ),
      { method: "POST", json: { favorite: target } },
    );
    const favorite = Boolean(data?.item?.favorite ?? data?.favorite ?? target);
    if (state.currentJob?.id === id) state.currentJob.favorite = favorite;
    const historyJob = (state.historyJobs || []).find((item) => item.id === id);
    if (historyJob) historyJob.favorite = favorite;
    if (state.latestJob?.id === id) state.latestJob.favorite = favorite;
    toast(favorite ? "Added to favorites" : "Removed from favorites", "ok");
  } catch (error) {
    if (state.currentJob?.id === id) state.currentJob.favorite = previous;
    toast(error.message || "Could not update favorite.", "error");
  } finally {
    state.favoritePending.delete(id);
    if (state.currentJob?.id === id) renderFavoriteButton(state.currentJob);
  }
}

async function openResultFolder() {
  const job = state.currentJob;
  if (!job) return;
  try {
    const result = await api(
      "/api/outputs/" + encodeURIComponent(job.id) + "/open",
      { method: "POST" },
    );
    toast("Opened " + result.path, "ok");
  } catch (error) {
    toast(error.message || "Could not open the output folder.", "error");
  }
}

function syncViewSwitch() {
  const studio = !$("#view-studio").classList.contains("hidden");
  document.body.dataset.view = studio ? "studio" : "create";
  syncPhoneTabs();
  const create = $("#view-create-btn");
  const studioButton = $("#view-studio-btn");
  if (!create || !studioButton) return;
  create.classList.toggle("active", !studio);
  studioButton.classList.toggle("active", studio);
  create.setAttribute("aria-pressed", String(!studio));
  studioButton.setAttribute("aria-pressed", String(studio));
}

function syncPhoneTabs() {
  const studio = document.body.dataset.view === "studio";
  const chatOpen = chatDrawerOpen();
  for (const tab of $$("[data-phone-tab]")) {
    const name = tab.dataset.phoneTab;
    const current = name === "kira"
      ? chatOpen
      : name === "studio" ? studio : !studio && name === "create" && !chatOpen;
    if (current) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
}

function bindPhoneTabs() {
  for (const tab of $$("[data-phone-tab]")) {
    tab.addEventListener("click", async () => {
      const name = tab.dataset.phoneTab;
      if (name === "kira") {
        if (chatDrawerOpen()) closeChat(); else openChat();
      } else {
        closeChat({ restoreFocus: false });
        if (name === "studio") {
          await openStudio();
        } else {
          closeStudio();
          if (name === "history") {
            setCreateTab("history");
            document.querySelector(".pane.r")?.scrollIntoView({ behavior: "smooth", block: "start" });
          } else {
            window.scrollTo({ top: 0, behavior: "smooth" });
          }
        }
      }
      syncPhoneTabs();
    });
  }
}

async function openStudio(projectId = null) {
  $("#settings-modal").classList.add("hidden");
  $("#docs-modal").classList.add("hidden");
  await openStudioView(projectId);
  syncViewSwitch();
}

function closeStudio() {
  closeStudioView();
  syncViewSwitch();
}

async function applyDeepLink() {
  const params = new URLSearchParams(location.search);
  const jobId = params.get("job");
  if (jobId) {
    try {
      const job = await api("/api/jobs/" + encodeURIComponent(jobId));
      if (job.mode && job.mode !== state.mode) {
        if (job.mode === "paid" && !state.modes.paid) {
          toast("That job is Paid; add a remote backend to switch scope.", "error");
        } else {
          await setMode(job.mode, { reload: true, keepJob: true, announce: false });
          toast(
            `Switched to ${modeLabel(job.mode)} to open that job.`,
            job.mode === "paid" ? "paid" : "ok",
          );
        }
      }
      renderJob(job);
      if (jobCanFinishWatch(job)) stopWatching();
      else watchJob(job.id);
      const result = document.querySelector(".result");
      if (result) result.scrollIntoView({ block: "start" });
    } catch (error) {
      updateUrl({ job: null });
      toast("That job could not be opened.", "error");
    }
  }
  const panel = params.get("panel");
  const tab = params.get("tab");
  const view = params.get("view");
  if (view === "studio") {
    await openStudio(params.get("project"));
  } else if (panel === "studio" && tab !== "recipes") {
    await openStudio(params.get("project"));
  }
  if (panel === "studio" && tab === "recipes") {
    setCreateTab("recipes");
    const tray = $("#recipes-tray");
    if (tray) tray.open = true;
    loadRecipes();
    updateUrl({ panel: null, tab: null });
  } else if (panel === "settings") {
    openSettings(tab);
  } else if (panel === "docs") {
    await openDocs(tab);
  }
  const ask = params.get("ask");
  if (params.get("chat") === "1" || ask !== null) {
    if (ask !== null) openChat({ ask });
    else openChat();
  }
}

function goHome() {
  closeSettings();
  closeStudio();
  closeDocs();
  closeChat();
  resetResult();
  history.replaceState({}, "", "/?mode=" + encodeURIComponent(state.mode));
  window.scrollTo({ top: 0, behavior: "smooth" });
  loadHistory();
}

function resetResult() {
  state.currentJob = null;
  clearResultNav();
  document.querySelector(".stagecol.result")?.classList.remove("is-active");
  stopWatching();
  updateUrl({ job: null });
  $("#progress-wrap").classList.add("hidden");
  $("#result-media").innerHTML = "";
  $("#result-media").classList.add("hidden");
  $("#result-zoom")?.classList.add("hidden");
  resultResetView();
  $("#result-actions").classList.add("hidden");
  $("#result-error").classList.add("hidden");
  $("#result-error").textContent = "";
  $("#result-empty").classList.remove("hidden");
  $("#result-details").classList.add("hidden");
  $("#result-prompt").textContent = "";
  $("#result-negative").classList.add("hidden");
  $("#result-negative-text").textContent = "";
  $("#result-recipe-badge").classList.add("hidden");
  $("#result-recipe-badge").textContent = "";
  $("#btn-save-result-recipe").textContent = "Save as recipe";
  $("#result-settings").innerHTML = "";
  $("#revise-block").classList.add("hidden");
  $("#revise-input").value = "";
  for (const id of ["btn-download", "btn-open-folder", "btn-delete", "btn-retry"]) {
    $("#" + id).classList.add("hidden");
  }
  renderFavoriteButton(null);
  $("#result-icon-group").classList.add("hidden");
  renderTransportMeta(null);
  updateReviseButton();
  updateResultNav();
  renderLatestStatus();
}

async function jobAction(job) {
  const targetId = job.id;
  const wasCurrent = Boolean(state.currentJob && state.currentJob.id === targetId);
  let replacement = null;
  const rememberReplacement = async () => {
    if (!wasCurrent || job.status === "running") return;
    const nav = await ensureResultNav(targetId, { force: true });
    replacement = nav ? (nav.newer || nav.older) : null;
  };
  try {
    if (job.status === "running") {
      if (!confirm("Stop this job?")) return;
      await api("/api/jobs/" + job.id + "/cancel", { method: "POST" });
      toast("Stopped", "ok");
    } else if (job.status === "queued") {
      await rememberReplacement();
      await api("/api/jobs/" + job.id, { method: "DELETE" });
      toast("Deleted from queue", "ok");
    } else {
      const message = job.outputs && job.outputs.length
        ? "Delete this result and its output files?"
        : "Delete this result?";
      if (!confirm(message)) return;
      await rememberReplacement();
      await api("/api/jobs/" + job.id, { method: "DELETE" });
      toast("Deleted", "ok");
    }
    if (wasCurrent && job.status === "running") {
      const updated = await api("/api/jobs/" + job.id);
      if (state.currentJob?.id === targetId) renderJob(updated);
    }
    await Promise.all([loadHistory(), loadMetrics()]);
    if (
      wasCurrent
      && job.status !== "running"
      && state.currentJob?.id === targetId
    ) {
      const fallback = (state.historyJobs || [])[0] || null;
      const next = replacement || (fallback && fallback.id !== targetId ? fallback : null);
      if (next) openHistoryJob(next);
      else resetResult();
    }
  } catch (error) {
    if (state.currentJob?.id === targetId) {
      toast("Action failed: " + error.message, "error");
    }
  }
}

async function cancelJob() {
  if (!state.currentJob) return;
  const target = state.currentJob;
  if (target.status === "queued") {
    await jobAction(target);
    return;
  }
  try {
    const job = await api("/api/jobs/" + target.id + "/cancel", { method: "POST" });
    if (state.currentJob?.id === target.id) renderJob(job);
    toast("Stopped", "ok");
    await Promise.all([loadHistory(), loadMetrics()]);
    if (state.currentJob?.id !== target.id) return;
  } catch (error) {
    toast("Stop failed: " + error.message, "error");
  }
}

async function retryRuntimeRecovery() {
  if (!state.currentJob) return;
  const targetId = state.currentJob.id;
  state.runtimeRecoveryActionId = targetId;
  const button = $("#btn-retry-runtime-recovery");
  button.disabled = true;
  button.textContent = "Retrying…";
  try {
    const result = await api(
      `/api/jobs/${encodeURIComponent(targetId)}/runtime/recovery`,
      { method: "POST" },
    );
    const job = result.job || await api(
      `/api/jobs/${encodeURIComponent(targetId)}`,
    );
    if (state.currentJob?.id === targetId) {
      renderJob(job);
      watchJob(targetId);
      toast("Runtime cleanup retry started.", "ok");
    }
  } catch (error) {
    if (state.currentJob?.id === targetId) {
      toast("Cleanup retry failed: " + error.message, "error");
    }
  } finally {
    if (state.runtimeRecoveryActionId === targetId) {
      state.runtimeRecoveryActionId = null;
      if (state.currentJob?.id === targetId) {
        button.disabled = false;
        button.textContent = "Retry cleanup";
      }
    }
  }
}

async function releaseRuntimeRecovery() {
  if (!state.currentJob) return;
  const targetId = state.currentJob.id;
  const confirmed = window.confirm(
    "Free the queue even though stable-diffusion.cpp has not confirmed the job stopped?\n\nThe server may still be rendering, so only do this if the native server is stopped or unreachable.",
  );
  if (!confirmed) return;
  state.runtimeRecoveryActionId = targetId;
  const button = $("#btn-release-runtime-recovery");
  if (button) {
    button.disabled = true;
    button.textContent = "Freeing…";
  }
  try {
    const result = await api(
      `/api/jobs/${encodeURIComponent(targetId)}/runtime/release`,
      { method: "POST", json: { confirmed: true } },
    );
    const job = result.job || await api(
      `/api/jobs/${encodeURIComponent(targetId)}`,
    );
    if (state.currentJob?.id === targetId) {
      renderJob(job);
      toast("Queue freed.", "ok");
    }
  } catch (error) {
    if (state.currentJob?.id === targetId) {
      toast("Could not free the queue: " + error.message, "error");
    }
  } finally {
    if (state.runtimeRecoveryActionId === targetId) {
      state.runtimeRecoveryActionId = null;
      if (state.currentJob?.id === targetId && button) {
        button.disabled = false;
        button.textContent = "Free the queue";
      }
    }
  }
}

async function retryJob() {
  if (!state.currentJob) return;
  const profile = state.allProfiles.find(
    (item) => item.id === state.currentJob.profile,
  );
  const backend = (state.backends || []).find(
    (item) => item.id === state.currentJob.backend,
  );
  if (!confirmPaidRun(profile, backend, "this rerun")) return;
  const revision = $("#revise-input").value.trim();
  try {
    const job = await api("/api/jobs/" + state.currentJob.id + "/retry", {
      method: "POST",
      json: revision ? { revision } : {},
    });
    $("#revise-input").value = "";
    trackLatestJob(job);
    renderJob(job);
    watchJob(job.id);
    updateUrl({ job: job.id });
    adoptJobMode(job);
    toast(revision ? "Revised and queued " + job.id.slice(0, 8) : "Re-queued " + job.id.slice(0, 8), "ok");
    loadHistory();
  } catch (error) {
    toast("Re-run failed: " + error.message, "error");
  }
}

function reviseCandidates(kind) {
  return state.profiles.filter((profile) =>
    profile.available && !profile.utility && profile.kind === kind &&
    profile.requires_input === kind && Number(profile.max_inputs) >= 1
  );
}

function selectedReviseProfile() {
  const select = $("#revise-profile");
  const id = select ? select.value : "";
  return state.profiles.find((profile) => profile.id === id) || null;
}

function renderRevise(job) {
  const select = $("#revise-profile");
  if (!select) return;
  const kind = job.outputs?.[0]?.kind;
  const candidates = kind ? reviseCandidates(kind) : [];
  select.innerHTML = "";
  appendProfileOptions(select, candidates, { withTier: false });
  for (const option of select.options) {
    const profile = candidates.find((item) => item.id === option.value);
    const cap = Number(profile?.max_inputs || 0);
    if (cap > 1) option.textContent += ` · up to ${cap}`;
  }
  const preferred = kind === "video" ? "vace_edit" : "flux3_edit";
  select.value = candidates.some((profile) => profile.id === preferred)
    ? preferred
    : (candidates[0]?.id || "");
  renderReviseRefs();
  updateReviseButton();
}

function renderReviseRefs() {
  const container = $("#revise-refs");
  const job = state.currentJob;
  if (!container || !job) return;
  const output = job.outputs?.[0];
  const add = $("#btn-add-revise-ref");
  container.innerHTML = "";
  if (!output) {
    if (add) add.classList.add("hidden");
    return;
  }
  const kind = output.kind;
  const profile = selectedReviseProfile();
  const max = Number(profile?.max_inputs || 0);
  if (max > 0) {
    state.reviseRefs = state.reviseRefs.slice(0, Math.max(0, max - 1));
  }
  const grid = document.createElement("div");
  grid.className = "preview-grid revise-grid";

  const original = document.createElement("figure");
  original.className = "preview-item locked";
  if (kind === "video") {
    const video = document.createElement("video");
    video.src = withToken(output.url);
    video.muted = true;
    video.controls = true;
    original.appendChild(video);
  } else {
    const img = document.createElement("img");
    img.src = withToken(output.url);
    img.alt = "Original result";
    original.appendChild(img);
  }
  const tag = document.createElement("b");
  tag.className = "preview-tag";
  tag.textContent = "Ref 1";
  const caption = document.createElement("figcaption");
  caption.textContent = "Original";
  original.append(tag, caption);
  grid.appendChild(original);

  state.reviseRefs.forEach((upload, index) => {
    const card = document.createElement("figure");
    card.className = "preview-item";
    if (kind === "video") {
      const video = document.createElement("video");
      video.src = uploadUrl(upload);
      video.muted = true;
      video.controls = true;
      card.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = uploadUrl(upload);
      img.alt = upload.original_name || "reference";
      card.appendChild(img);
    }
    const extraTag = document.createElement("b");
    extraTag.className = "preview-tag";
    extraTag.textContent = "Ref " + (index + 2);
    const name = document.createElement("figcaption");
    name.textContent = upload.original_name || upload.id;
    name.title = name.textContent;
    const actions = document.createElement("div");
    actions.className = "preview-actions";
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost small";
    remove.appendChild(uiIcon("close"));
    remove.title = "Remove reference";
    remove.setAttribute("aria-label", remove.title);
    remove.addEventListener("click", () => {
      state.reviseRefs.splice(index, 1);
      renderReviseRefs();
    });
    actions.appendChild(remove);
    card.append(extraTag, name, actions);
    grid.appendChild(card);
  });
  container.appendChild(grid);

  const count = document.createElement("p");
  count.className = "tiny muted preview-count";
  count.textContent = max
    ? `${1 + state.reviseRefs.length} / ${max} references`
    : "No edit profile is available for this result.";
  container.prepend(count);

  if (add) {
    const full = max > 0 && 1 + state.reviseRefs.length >= max;
    add.classList.toggle("hidden", max <= 1);
    add.disabled = full;
    add.textContent = full ? "Reference limit reached" : "Add reference";
  }
  const fileInput = $("#revise-file-input");
  if (fileInput) {
    fileInput.accept = kind === "video" ? "video/*" : "image/*";
    fileInput.multiple = max > 2;
  }
}

function ensureRevise(job) {
  const kind = job.outputs?.[0]?.kind;
  if (!kind) return;
  if (state.reviseJobId !== job.id) {
    state.reviseJobId = job.id;
    state.reviseRefs = [];
    state.reviseKey = null;
  }
  const key = job.id + ":" + kind;
  if (state.reviseKey === key) return;
  state.reviseKey = key;
  renderRevise(job);
}

async function addReviseRefs(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  const job = state.currentJob;
  const output = job?.outputs?.[0];
  if (!files.length || !output) return;
  const kind = output.kind;
  const profile = selectedReviseProfile();
  const max = Number(profile?.max_inputs || 0);
  const room = Math.max(0, max - 1 - state.reviseRefs.length);
  if (room <= 0) {
    return toast(`This revision takes ${max} ${kind}${max === 1 ? "" : "s"} in total.`, "error");
  }
  if (files.some((file) => file.type && !file.type.startsWith(kind + "/"))) {
    return toast(
      "This revision needs " + (kind === "video" ? "video" : "image") + " references.",
      "error",
    );
  }
  const accepted = files.slice(0, room);
  if (accepted.length < files.length) {
    toast(`Only ${room} more ${room === 1 ? "reference fits" : "references fit"}.`, "error");
  }
  for (const file of accepted) {
    if (1 + state.reviseRefs.length >= max) break;
    const form = new FormData();
    form.append("file", file);
    toast("Uploading " + file.name + "…");
    try {
      const upload = await api("/api/uploads", { method: "POST", body: form });
      state.reviseRefs.push(upload);
    } catch (error) {
      toast("Upload failed: " + error.message, "error");
      break;
    }
  }
  renderReviseRefs();
}

async function reviseImage() {
  const parent = state.currentJob;
  if (!parent) return;
  const revision = $("#revise-input").value.trim();
  if (!revision) {
    toast("Type what to change first.", "error");
    $("#revise-input").focus();
    return;
  }
  const output = parent.outputs?.[0];
  const profileId = $("#revise-profile").value || null;
  if (!profileId) {
    return toast("No edit profile is available for this result.", "error");
  }
  const profile = selectedReviseProfile();
  const backend = (state.backends || []).find(
    (item) => item.id === profile?.default_backend,
  ) || currentBackend();
  if (!confirmPaidRun(profile, backend, "this revision")) return;
  const referenceIds = state.reviseRefs.map((upload) => upload.id);
  const compare = Boolean($("#revise-compare")?.checked);
  const parentItem = compare && output ? compareItemFromJob(parent, output, 0) : null;
  const button = $("#btn-revise-submit");
  button.disabled = true;
  button.textContent = "Queuing…";
  try {
    const job = await api("/api/jobs/" + parent.id + "/revise", {
      method: "POST",
      json: { revision, profile: profileId, reference_ids: referenceIds },
    });
    $("#revise-input").value = "";
    state.pendingCompareA = parentItem;
    state.pendingCompareJobId = parentItem ? job.id : null;
    trackLatestJob(job);
    renderJob(job);
    watchJob(job.id);
    updateUrl({ job: job.id });
    adoptJobMode(job);
    loadHistory();
    toast("Revision queued " + job.id.slice(0, 8), "ok");
  } catch (error) {
    toast("Revise failed: " + error.message, "error");
  } finally {
    button.textContent = "Submit";
    updateReviseButton();
  }
}

async function upscale(factor) {
  if (!state.currentJob) return;
  try {
    const job = await api("/api/jobs/" + state.currentJob.id + "/upscale", {
      method: "POST", json: { factor },
    });
    trackLatestJob(job);
    renderJob(job);
    watchJob(job.id);
    updateUrl({ job: job.id });
    adoptJobMode(job);
    loadHistory();
    toast("Upscaling ×" + factor + " queued", "ok");
  } catch (error) {
    toast(error.message, "error");
  }
}

async function useAsInput() {
  if (!state.currentJob) return;
  try {
    const upload = await api("/api/jobs/" + state.currentJob.id + "/use-as-input", { method: "POST" });
    const profile = selectedProfile();
    const max = Number(profile?.max_inputs || 0);
    if (!profileAcceptsReference(profile, upload.kind)) {
      invalidateRecipeApply();
      state.uploads = [upload];
      renderPreview();
      toast(
        `Output attached as Ref 1. Choose a profile that accepts this ` +
          `${upload.kind} reference to use it.`,
        "ok",
      );
      return;
    }
    if (max > 1 && attachedUploads().length >= max) {
      toast(
        `The selected profile accepts at most ${max} ${upload.kind} reference` +
          (max === 1 ? "" : "s") + ". Nothing was attached.",
        "error",
      );
      return;
    }
    invalidateRecipeApply();
    if (max === 1) state.uploads = [];
    placeReferenceUpload(upload);
    renderPreview();
    toast(max > 1 ? "Output added as a reference" : "Output attached as input", "ok");
  } catch (error) {
    toast("Could not attach: " + error.message, "error");
  }
}

async function compareWithParent() {
  const job = state.currentJob;
  if (!job?.parent_id) return;
  if (!job.outputs?.length || job.outputs[0].kind !== "image") return;
  try {
    const parent = await api("/api/jobs/" + job.parent_id);
    const source = (parent.outputs || []).find((item) => item.kind === "image");
    if (!source) {
      toast("The original result has no image left to compare.", "error");
      return;
    }
    state.compare.a = compareItemFromJob(parent, source, parent.outputs.indexOf(source));
    state.compare.b = compareItemFromJob(job, job.outputs[0], 0);
    renderCompareTray();
    openCompare();
  } catch (error) {
    toast("Could not load the original: " + error.message, "error");
  }
}

function compareWithReference() {
  const job = state.currentJob;
  const input = (job?.inputs || []).find((item) => item.kind === "image");
  if (!job?.outputs?.length || !input) return;
  state.compare.a = compareItemFromUpload(job, input);
  state.compare.b = compareItemFromJob(job, job.outputs[0], 0);
  renderCompareTray();
  openCompare();
}

/* ---------- assistant ---------- */

const CHAT_STORAGE = "kiyora_chat_v1";
const MODEL_OPERATIONS_STORAGE = "kiyora_model_operations_v1";
const CHAT_ADMIN_STORAGE = "kiyora_chat_admin";
const CHAT_WORKSPACE_STORAGE = "kiyora_chat_workspace";
const CHAT_MODEL_STORAGE = "kiyora_chat_model";
const CHAT_BOOT_STORAGE = "kiyora_chat_boot";
const CHAT_PROVIDER_STORAGE = "kiyora_chat_provider";
const CHAT_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp"];
const CHAT_IMAGE_MAX_BYTES = 10 * 1024 * 1024;

function escapeHtml(text) {
  return String(text)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderMarkdown(text) {
  const blocks = [];
  let html = escapeHtml(text || "");
  html = html.replace(/```[a-zA-Z0-9_-]*\n?([\s\S]*?)```/g, (_, code) => {
    blocks.push(
      '<div class="chat-code"><button class="chat-copy" type="button">Copy</button>' +
      "<pre><code>" + code.replace(/\n$/, "") + "</code></pre></div>"
    );
    return "\u0000" + (blocks.length - 1) + "\u0000";
  });
  html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(
    /\[([^\]]+)\]\(((?:https?:\/\/|\/(?!\/))[^)\s]+)\)/g,
    (_, label, url) => {
      const external = /^https?:\/\//.test(url);
      const attrs = external
        ? ' target="_blank" rel="noopener noreferrer"'
        : "";
      return '<a href="' + url + '"' + attrs + ">" + label + "</a>";
    }
  );

  const out = [];
  let list = null;
  const closeList = () => {
    if (list) { out.push("</" + list + ">"); list = null; }
  };
  for (const raw of html.split("\n")) {
    const line = raw.trimEnd();
    const codeMatch = line.trim().match(/^\u0000(\d+)\u0000$/);
    if (codeMatch) {
      closeList();
      out.push(blocks[Number(codeMatch[1])]);
      continue;
    }
    if (!line.trim()) { closeList(); continue; }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      closeList();
      out.push("<strong>" + heading[2] + "</strong>");
      continue;
    }
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    if (bullet) {
      if (list !== "ul") { closeList(); out.push("<ul>"); list = "ul"; }
      out.push("<li>" + bullet[1] + "</li>");
      continue;
    }
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (numbered) {
      if (list !== "ol") { closeList(); out.push("<ol>"); list = "ol"; }
      out.push("<li>" + numbered[1] + "</li>");
      continue;
    }
    closeList();
    out.push("<p>" + line + "</p>");
  }
  closeList();
  return out.join("");
}

function chatLog() {
  return $("#chat-log");
}

function scrollChat(force = false) {
  const log = chatLog();
  if (!log) return;
  const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 140;
  if (force || nearBottom) log.scrollTop = log.scrollHeight;
}

function kiraMark() {
  const svg = $("#kira-mark-template")?.content.querySelector(".kira-mark");
  return svg ? svg.cloneNode(true) : document.createElement("span");
}

function addChatMessage(role, content = "", { error = false } = {}) {
  const empty = $("#chat-empty");
  if (empty) empty.remove();
  const wrap = document.createElement("div");
  wrap.className = "chat-msg " + role + (error ? " error" : "");
  const roleEl = document.createElement("div");
  roleEl.className = "chat-role";
  roleEl.textContent = role === "user" ? "You" : (state.chat.name || "Kira");
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";
  const tools = document.createElement("div");
  tools.className = "chat-tools hidden";
  const body = document.createElement("div");
  body.className = "chat-body";
  if (role === "user" || error) body.textContent = content;
  else if (content) body.innerHTML = renderMarkdown(content);
  bubble.append(tools, body);
  if (role === "assistant") {
    const row = document.createElement("div");
    row.className = "chat-msg-row";
    row.append(kiraMark(), bubble);
    wrap.append(roleEl, row);
  } else {
    wrap.append(roleEl, bubble);
  }
  chatLog().appendChild(wrap);
  scrollChat(true);
  return { wrap, body, tools };
}

function showThinking(body) {
  body.innerHTML = `
    <div class="chat-spinner" role="status" aria-label="Kira is thinking">
      <span class="chat-spinner-dots" aria-hidden="true"><i></i><i></i><i></i></span>
      <span class="chat-spinner-label">Thinking…</span>
    </div>`;
}

function addToolLine(tools, tool, detail, status) {
  tools.classList.remove("hidden");
  const line = document.createElement("div");
  line.className = "chat-tool" + (status === "error" ? " error" : "");
  line.innerHTML = "<b>" + escapeHtml(tool) + "</b> " + escapeHtml(detail || "");
  tools.appendChild(line);
  while (tools.children.length > 6) tools.firstElementChild.remove();
  scrollChat();
}

function saveChat() {
  try {
    localStorage.setItem(CHAT_STORAGE, JSON.stringify({
      provider: state.chat.provider,
      providerScope: state.chat.providerScope,
      sessionId: state.chat.sessionId,
      messages: state.chat.messages.slice(-40),
    }));
  } catch (error) {
    console.warn("chat save failed", error);
  }
}

function chatEmptyMarkup() {
  const name = escapeHtml(state.chat.name || "Kira");
  return `
    <div class="chat-empty" id="chat-empty">
      <p><strong>Ask ${name} about Kiyora.</strong></p>
      <p class="tiny muted">Bring a prompt, a failed job, or a rough idea. I can see the live UI, diagnose the stack and start services.</p>
    </div>`;
}

function applyAssistantIdentity(identity) {
  const name = (identity && identity.name) || "Kira";
  state.chat.name = name;
  const title = $("#chat-name");
  if (title) title.textContent = name;
  const input = $("#chat-input");
  if (input) input.placeholder = `Ask ${name} for a prompt, a fix, or a fresh idea…`;
  if ($("#chat-empty") && chatLog()) chatLog().innerHTML = chatEmptyMarkup();
}

function resetChatSession() {
  if (state.chat.controller && !state.chat.controller.signal.aborted) {
    state.chat.controller.abort();
  }
  state.chat.sessionId = null;
  state.chat.messages = [];
  state.chat.requestId = null;
  state.chat.stopping = false;
  state.chat.active = null;
  state.chat.unread = false;
  state.chat.errorNotice = false;
  state.chat.controller = null;
  updateChatIndicator();
  applyChatContext(null);
  localStorage.removeItem(CHAT_STORAGE);
  const log = chatLog();
  if (log) log.innerHTML = chatEmptyMarkup();
}

function loadChat() {
  state.chat.admin = localStorage.getItem(CHAT_ADMIN_STORAGE) === "1";
  state.chat.workspace = localStorage.getItem(CHAT_WORKSPACE_STORAGE) === "1";
  state.chat.model = localStorage.getItem(CHAT_MODEL_STORAGE) || null;
  $("#chat-admin").checked = state.chat.admin;
  $("#chat-workspace").checked = state.chat.workspace;
  try {
    const saved = JSON.parse(localStorage.getItem(CHAT_STORAGE) || "{}");
    state.chat.provider = saved.provider
      || localStorage.getItem(CHAT_PROVIDER_STORAGE)
      || null;
    state.chat.providerScope = saved.providerScope || null;
    state.chat.sessionId = saved.sessionId || null;
    state.chat.messages = Array.isArray(saved.messages) ? saved.messages : [];
  } catch (error) {
    state.chat.sessionId = null;
    state.chat.messages = [];
  }
  for (const message of state.chat.messages) {
    const item = addChatMessage(message.role, message.content, {
      error: Boolean(message.error),
    });
    if (
      message.role === "assistant"
      && message.content === ""
      && !message.error
    ) item.body.textContent = "";
    if (message.stopped) markStopped(item);
  }
  updateChatMode();
}

function defaultModelForMode() {
  const defaults = state.chat.defaults || {};
  return (state.chat.admin ? defaults.admin : defaults.guide)
    || (state.chat.models[0] && state.chat.models[0].id) || null;
}

function formatTokens(value) {
  const tokens = Number(value) || 0;
  if (tokens >= 1_000_000) {
    const millions = tokens / 1_000_000;
    const text = millions >= 10 || Number.isInteger(millions)
      ? millions.toFixed(0)
      : millions.toFixed(1);
    return text + "M";
  }
  if (tokens >= 1000) return Math.round(tokens / 1000) + "k";
  return String(tokens);
}

function formatContext(tokens) {
  return tokens ? " · " + formatTokens(tokens) : "";
}

function updateAssistantModelSource(info) {
  const source = $("#assistant-model-source");
  if (!source) return;
  const providerId = info.provider?.id || "";
  if (providerId !== "opencode") {
    source.textContent = "";
    return;
  }
  if (info.models_source === "opencode") {
    source.textContent =
      `Models come from OpenCode (${(info.models || []).length} available). ` +
      "Add providers with `opencode auth login` or `/connect`, then refresh.";
  } else {
    const detail = info.models_error ? ` (${info.models_error})` : "";
    source.textContent =
      "Using built-in fallback models" + detail + ". " +
      "Add providers with `opencode auth login` or `/connect`, then refresh.";
  }
}

function populateChatModels(info) {
  state.chat.models = Array.isArray(info.models) ? info.models : [];
  state.chat.defaults = info.defaults || state.chat.defaults;
  const select = $("#chat-model");
  if (!select) return;
  select.innerHTML = "";
  const datalist = $("#assistant-model-options");
  if (datalist) datalist.innerHTML = "";
  for (const item of state.chat.models) {
    const option = document.createElement("option");
    option.value = item.id;
    option.textContent = `${item.name}${item.free ? " · free" : ""}${formatContext(item.context)}`;
    option.title = item.id;
    select.appendChild(option);
    if (datalist) {
      const suggestion = document.createElement("option");
      suggestion.value = item.id;
      suggestion.label = `${item.name}${item.free ? " · free" : ""}`;
      datalist.appendChild(suggestion);
    }
  }
  const stored = localStorage.getItem(CHAT_MODEL_STORAGE);
  const valid = state.chat.models.some((item) => item.id === stored);
  state.chat.model = valid ? stored : defaultModelForMode();
  state.chat.modelFallback = stored && !valid && state.chat.model
    && stored !== state.chat.dismissedFallback
    ? { from: stored, to: state.chat.model }
    : null;
  if (state.chat.model) select.value = state.chat.model;
  select.disabled = state.chat.models.length < 2 || state.chat.busy;
  const source = info.models_source === "opencode"
    ? "Models from OpenCode"
    : info.provider?.id === "opencode"
      ? "Built-in fallback models"
      : "";
  select.title = source
    ? `${source} · choose the model powering Kira`
    : "Model powering Kira";
  updateAssistantModelSource(info);
  applySelectedModelCapabilities();
  updateChatCapabilities();
}

function selectedModelCapabilities() {
  const selected = state.chat.models.find(
    (item) => item.id === state.chat.model,
  );
  return selected?.capabilities || state.chat.capabilities || {};
}

function applySelectedModelCapabilities() {
  const selected = state.chat.models.find(
    (item) => item.id === state.chat.model,
  );
  if (selected?.capabilities) {
    state.chat.capabilities = selected.capabilities;
  }
}

function selectedModelSupportsAdmin() {
  if (!state.chat.enabled || !state.chat.adminAllowed) return false;
  return Boolean(selectedModelCapabilities().repository_tools);
}

function updateChatCapabilities() {
  const capabilities = state.chat.capabilities || {};
  const supportsVision = Boolean(capabilities.vision);
  const supportsContext = Boolean(capabilities.session_context);
  $("#btn-chat-attach").disabled = state.chat.busy || !supportsVision;
  $("#btn-chat-screen").disabled = state.chat.busy || !supportsVision;
  $("#btn-chat-send").disabled = (
    state.chat.busy
    || !state.chat.enabled
    || capabilities.chat_stream === false
  );
  const compact = $("#btn-chat-compact");
  if (compact) {
    compact.disabled = (
      state.chat.busy
      || !supportsContext
      || !state.chat.sessionId
    );
    compact.classList.toggle(
      "hidden",
      !supportsContext || !state.chat.sessionId,
    );
  }
}

function updateChatMode() {
  const capabilitiesKnown = Boolean(
    state.chat.statusLoaded && state.chat.models.length,
  );
  const canAdmin = capabilitiesKnown && selectedModelSupportsAdmin();
  if (capabilitiesKnown && !canAdmin) {
    state.chat.admin = false;
  }
  const admin = state.chat.admin;
  const workspace = admin && state.chat.workspace;
  $("#chat-mode-badge").textContent = admin
    ? (workspace ? "admin · clone" : "admin · read-only")
    : "guide";
  const adminToggle = $("#chat-admin");
  if (adminToggle) {
    adminToggle.checked = admin;
    adminToggle.disabled = capabilitiesKnown ? !canAdmin : true;
    adminToggle.title = !capabilitiesKnown
      ? "Loading assistant capabilities…"
      : canAdmin
        ? ""
        : "The selected model does not support Admin / Workspace.";
  }
  const box = $("#chat-workspace");
  if (box) {
    const blocked = !state.chat.sandbox || !state.chat.sandbox.enabled;
    box.checked = workspace;
    box.disabled = !admin || blocked;
    box.title = blocked
      ? "Workspace mode needs bubblewrap, which is unavailable on this machine."
      : "Work on a throwaway clone of the repo. Destructive edits stay in the clone; the real repo is read-only.";
  }
  const warning = $("#chat-warning");
  const warningVisible = admin && Boolean(state.chat.capabilities.repository_tools);
  if (warning) {
    warning.classList.toggle("hidden", !warningVisible);
    warning.replaceChildren();
    if (warningVisible) {
      const message = workspace
        ? "Admin · workspace clone: edits and commits stay in a throwaway copy; the real repo and data stay read-only."
        : "Admin · read-only: inspect the repo and diagnose the stack; file edits are blocked. Enable Workspace for a writable clone.";
      warning.appendChild(hoverTip("warn", message));
    }
  }
  $("#chat-foot").textContent = workspace
    ? "Workspace: land this branch with kiyora kira land <session>. The real repo, data and models stay read-only."
    : admin
      ? "Admin · read-only: repo, data and models are readable; writes fail. Guide sees the live UI and stack only."
      : "Guide: live UI and stack only.";
  if (state.chat.statusLoaded && state.chat.enabled) {
    $("#chat-sub").textContent = chatModeSubText();
  }
  if (capabilitiesKnown) {
    localStorage.setItem(CHAT_ADMIN_STORAGE, admin ? "1" : "0");
  }
  // Until the user picks a model explicitly, follow the mode default.
  if (!localStorage.getItem(CHAT_MODEL_STORAGE) && state.chat.models.length) {
    state.chat.model = defaultModelForMode();
    const select = $("#chat-model");
    if (select && state.chat.model) select.value = state.chat.model;
    applySelectedModelCapabilities();
  }
  updateChatCapabilities();
}

function applyChatContext(context) {
  state.chat.context = context || null;
  const meter = $("#chat-context");
  const button = $("#btn-chat-compact");
  if (!meter) return;
  meter.classList.remove("warn", "bad");
  state.chat.contextCaution = null;
  if (!context || !context.limit) {
    updateChatIndicator();
    meter.textContent = "";
    meter.removeAttribute("title");
    if (button) button.classList.add("hidden");
    return;
  }
  const pct = Math.min(100, Math.round((100 * (context.tokens || 0)) / context.limit));
  meter.classList.toggle("warn", pct >= 60 && pct < 85);
  meter.classList.toggle("bad", pct >= 85);
  state.chat.contextCaution = pct >= 85 ? pct : null;
  meter.textContent =
    `context ${formatTokens(context.tokens)} / ${formatTokens(context.limit)} · ${pct}%`;
  meter.title = context.compact_at
    ? `Auto-compacts at ${formatTokens(context.compact_at)}`
    : "";
  if (button) {
    const hasSession = Boolean(state.chat.sessionId);
    button.classList.toggle(
      "hidden",
      !hasSession || !state.chat.capabilities?.session_context,
    );
    button.disabled = (
      !hasSession
      || !state.chat.capabilities?.session_context
      || state.chat.busy
    );
    button.title = hasSession
      ? "Summarise older context now"
      : "Send a message first";
  }
  updateChatIndicator();
}

const CHAT_SUGGESTIONS = [
  { label: "Choose a profile", q: "Which profile should I use for this idea?" },
  { label: "Explain the presets", q: "What do the quality, aspect and creativity presets actually change?" },
  { label: "Improve my prompt", q: "Help me write a stronger prompt for a poster with legible text." },
];

function chatContextSuggestions() {
  const suggestions = [];
  const jobItems = state.chat.jobSuggestions || [];
  const failure = jobItems.find((item) => item.kind === "job_failed");
  const rerun = jobItems.find((item) => item.kind === "rerun_streak");
  if (failure) suggestions.push(failure);
  const engineName = activeEngineName();
  const engine = activeEngineService();
  const llm = state.services && state.services.llm;
  if (engine && serviceState(engine) !== "running") {
    suggestions.push({
      label: "Fix " + engineName,
      q: `${engineName} is not ready. Check the stack and tell me how to start or repair it.`,
    });
  }
  if (llm && serviceState(llm) !== "running") {
    suggestions.push({
      label: "Fix the prompt LLM",
      q: "The prompt LLM is not ready. Check it and tell me how to start it.",
    });
  }
  if (rerun && suggestions.length < 3) suggestions.push(rerun);
  return suggestions.slice(0, 3);
}

function renderChatSuggestions() {
  const box = $("#chat-suggest");
  if (!box) return;
  const derived = chatContextSuggestions();
  const items = (derived.length ? derived : CHAT_SUGGESTIONS).slice(0, 3);
  const key = items.map((item) => item.label).join("|");
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.innerHTML = "";
  for (const item of items) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.q = item.q;
    button.textContent = item.label;
    button.title = item.q;
    box.appendChild(button);
  }
}

async function loadChatSuggestions() {
  try {
    const data = await api("/api/chat/suggestions");
    state.chat.jobSuggestions = Array.isArray(data.suggestions) ? data.suggestions : [];
    renderChatSuggestions();
  } catch (error) {
    console.warn("chat suggestions failed", error);
  }
}

async function refreshChatContext() {
  try {
    const params = new URLSearchParams();
    if (state.chat.sessionId) params.set("session_id", state.chat.sessionId);
    if (state.chat.model) params.set("model", state.chat.model);
    const query = params.toString();
    const data = await api("/api/chat/context" + (query ? "?" + query : ""));
    applyChatContext(data.context);
  } catch (error) {
    console.warn("chat context failed", error);
    applyChatContext(null);
  }
}

async function selectChatModel() {
  state.chat.model = $("#chat-model").value;
  localStorage.setItem(CHAT_MODEL_STORAGE, state.chat.model);
  state.chat.modelFallback = null;
  updateChatIndicator();
  applySelectedModelCapabilities();
  updateChatCapabilities();
  updateChatMode();
  refreshChatContext();
  try {
    await api("/api/chat/model", {
      method: "POST",
      json: { model: state.chat.model },
    });
  } catch (error) {
    console.warn("chat model default save failed", error);
  }
}

async function compactChat() {
  if (!state.chat.sessionId || state.chat.busy) return;
  const buttons = [$("#btn-chat-compact"), $("#btn-chat-caution-compact")].filter(Boolean);
  if (buttons.some((button) => button.disabled)) return;
  for (const button of buttons) button.disabled = true;
  try {
    const data = await api("/api/chat/compact", {
      method: "POST",
      json: { session_id: state.chat.sessionId, model: state.chat.model },
    });
    applyChatContext(data.context);
    toast(
      data.compacted
        ? "Context compacted."
        : "Compaction queued; the next reply will use the summary.",
      "ok"
    );
  } catch (error) {
    toast("Compact failed: " + error.message, "error");
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}

async function loadChatStatus() {
  try {
    const info = await api("/api/chat/status");
    applyChatStatus(info);
    await refreshChatContext();
  } catch (error) {
    console.warn("chat status failed", error);
    state.chat.statusLoaded = true;
    state.chat.enabled = false;
    $("#chat-sub").textContent = `${state.chat.name} status unavailable.`;
    updateChatIndicator();
  }
}

async function ensureChatBoot() {
  try {
    const info = await api("/api/chat/status");
    applyChatStatus(info);
    return Boolean(state.chat.enabled);
  } catch (error) {
    console.warn("chat boot check failed", error);
    return false;
  }
}

function applyChatStatus(info) {
  const oldModel = localStorage.getItem(CHAT_MODEL_STORAGE) || "";
  const reconciliation = KiyoraChatScope.reconcile(
    state.chat,
    info,
    oldModel,
  );
  const previousBoot = (
    state.chat.bootId
    || localStorage.getItem(CHAT_BOOT_STORAGE)
    || ""
  );
  const bootChanged = Boolean(
    info.boot_id
    && previousBoot
    && info.boot_id !== previousBoot
  );
  if (
    reconciliation.reset
    || reconciliation.clearMessages
    || bootChanged
  ) {
    resetChatSession();
    if (
      reconciliation.preserveLegacySession
      && !bootChanged
    ) {
      state.chat.sessionId = reconciliation.sessionId;
    }
  }
  state.chat.provider = reconciliation.provider;
  state.chat.providerScope = reconciliation.providerScope;
  state.chat.providerName = info.provider?.name || state.chat.provider;
  state.chat.capabilities = info.capabilities || {};
  state.chat.enabled = Boolean(info.available);
  const adminPolicy = typeof info.admin_policy_enabled === "boolean"
    ? info.admin_policy_enabled
    : typeof info.admin_enabled === "boolean"
      ? (
        info.admin_enabled
        || (info.models || []).some(
          (item) => item?.capabilities?.repository_tools,
        )
      )
      : true;
  state.chat.adminAllowed = Boolean(info.available && adminPolicy);
  state.chat.statusLoaded = true;
  state.chat.bootId = info.boot_id || null;
  state.chat.sandbox = info.sandbox || null;
  if (info.max_image_bytes) {
    state.chat.maxImageBytes = Number(info.max_image_bytes);
  }
  localStorage.setItem(CHAT_PROVIDER_STORAGE, state.chat.provider);
  if (info.boot_id) {
    localStorage.setItem(CHAT_BOOT_STORAGE, info.boot_id);
  }
  applyAssistantIdentity(info.identity);
  populateChatModels(info);
  if (!state.chat.adminAllowed) {
    state.chat.admin = false;
  } else if (localStorage.getItem(CHAT_ADMIN_STORAGE) === null) {
    state.chat.admin = Boolean(info.admin);
  }
  if (localStorage.getItem(CHAT_WORKSPACE_STORAGE) === null) {
    state.chat.workspace = Boolean(info.workspace);
  }
  if (!info.sandbox || !info.sandbox.enabled) {
    state.chat.workspace = false;
  }
  updateChatMode();
  $("#chat-sub").textContent = info.available
    ? chatModeSubText()
    : `${state.chat.providerName} unavailable. ${info.provider_configure || "Open Settings to configure it."}`;
  state.chat.jobSuggestions = Array.isArray(info.suggestions)
    ? info.suggestions
    : [];
  renderChatSuggestions();
  updateChatCapabilities();
  updateChatIndicator();
  if (reconciliation.reset || reconciliation.clearMessages || bootChanged) {
    saveChat();
  }
  if (bootChanged) {
    toast(`Kiyora restarted — ${state.chat.name} started a fresh session.`, "ok");
  }
  return reconciliation;
}

const CHAT_BUTTON_TITLE = "Open Kira, the Kiyora assistant";

function chatDrawerOpen() {
  return !$("#chat-drawer").classList.contains("hidden");
}

/* A fixable problem worth a look: amber Kira on the button, reason on hover and in the drawer. */
function chatCaution() {
  if (state.chat.contextCaution) {
    return {
      kind: "context",
      text: `Context ${state.chat.contextCaution}% full. Compact to keep earlier turns.`,
    };
  }
  if (state.chat.modelFallback) {
    const { from, to } = state.chat.modelFallback;
    return { kind: "model", text: `${from} isn't available; Kira is using ${to}.` };
  }
  return null;
}

function renderChatCaution(caution) {
  const tip = $("#chat-caution-tip");
  const tipText = $("#chat-caution-tip-text");
  if (tip && tipText) {
    tip.classList.toggle("hidden", !caution);
    tipText.textContent = caution ? caution.text : "";
  }
  const notice = $("#chat-caution");
  const noticeText = $("#chat-caution-text");
  if (notice && noticeText) {
    notice.classList.toggle("hidden", !caution);
    noticeText.textContent = caution ? caution.text : "";
  }
  const compact = $("#btn-chat-caution-compact");
  if (compact) {
    const source = $("#btn-chat-compact");
    compact.classList.toggle(
      "hidden",
      caution?.kind !== "context" || !source || source.classList.contains("hidden"),
    );
    compact.disabled = Boolean(source?.disabled);
  }
}

function updateChatIndicator() {
  const button = $("#btn-chat");
  if (!button) return;
  const replying = Boolean(state.chat.busy && state.chat.active && state.chat.active.content);
  const unavailable = Boolean(
    state.chat.statusLoaded
    && (!state.chat.enabled || !(state.chat.models || []).length)
  );
  const caution = chatCaution();
  const mode = state.chat.busy
    ? (replying ? "speaking" : "working")
    : unavailable
      ? "unavailable"
      : state.chat.errorNotice
        ? "error"
        : caution
          ? "caution"
          : state.chat.unread
            ? "done"
            : "";
  renderChatCaution(caution);
  const drawer = $("#chat-drawer");
  if (drawer) {
    drawer.classList.toggle("kira-working", mode === "working");
    drawer.classList.toggle("kira-speaking", mode === "speaking");
  }
  button.classList.toggle("chat-caution", mode === "caution");
  button.classList.toggle("chat-working", mode === "working");
  button.classList.toggle("chat-speaking", mode === "speaking");
  button.classList.toggle("chat-done", mode === "done");
  button.classList.toggle("chat-error", mode === "error");
  button.classList.toggle("chat-unavailable", mode === "unavailable");
  const stateLabel = $("#chat-state-label");
  const visibleState = mode === "working"
    ? "Thinking…"
    : mode === "speaking"
      ? "Replying…"
      : "";
  if (stateLabel && stateLabel.textContent !== visibleState) {
    stateLabel.textContent = visibleState;
  }
  const accessibleName = mode === "working"
    ? "Kira is thinking…"
    : mode === "speaking"
      ? "Kira is replying…"
    : mode === "unavailable"
      ? "Kira is unavailable — no model is reachable"
    : mode === "error"
      ? "Kira hit an error — open to read it"
    : mode === "caution"
      ? `Open Kira, the Kiyora assistant. ${caution.text}`
      : mode === "done"
        ? "Kira replied — open to read it"
        : CHAT_BUTTON_TITLE;
  // The caution tooltip replaces the native title so the reason is not shown twice.
  if (mode === "caution") button.removeAttribute("title");
  else if (button.title !== accessibleName) button.title = accessibleName;
  if (button.getAttribute("aria-label") !== accessibleName) {
    button.setAttribute("aria-label", accessibleName);
  }
}

function setChatBusy(busy) {
  state.chat.busy = busy;
  $("#btn-chat-send").disabled = (
    busy
    || !state.chat.enabled
    || state.chat.capabilities?.chat_stream === false
  );
  $("#btn-chat-stop").classList.toggle("hidden", !busy);
  $("#btn-chat-clear").disabled = busy;
  $("#btn-chat-attach").disabled = busy || !state.chat.capabilities?.vision;
  $("#btn-chat-screen").disabled = busy || !state.chat.capabilities?.vision;
  $("#btn-chat-compact").disabled = (
    busy
    || !state.chat.sessionId
    || !state.chat.capabilities?.session_context
  );
  const select = $("#chat-model");
  if (select) select.disabled = busy || state.chat.models.length < 2;
  updateChatIndicator();
}

function markStopped(item) {
  if (!item) return;
  if (item.wrap.querySelector(".chat-stopped")) return;
  if (!item.body.innerHTML.trim() || item.body.querySelector(".chat-spinner")) {
    item.body.innerHTML = renderMarkdown("*Stopped before any text.*");
  }
  const note = document.createElement("div");
  note.className = "chat-stopped";
  note.textContent = "Stopped — ready for your next prompt.";
  item.wrap.appendChild(note);
}

function finalizeActiveStopped() {
  const active = state.chat.active;
  if (!active) return;
  state.chat.active = null;
  state.chat.unread = false;
  state.chat.errorNotice = false;
  markStopped(active.assistant);
  if (state.chat.requestId === active.requestId) {
    state.chat.messages.push({
      role: "assistant",
      content: active.content,
      stopped: true,
    });
    saveChat();
  }
}

async function stopChat() {
  if (!state.chat.busy || state.chat.stopping) return;
  state.chat.stopping = true;
  const requestId = state.chat.requestId;
  // Free the composer immediately; the cancel call is only an extra guarantee.
  if (state.chat.controller) state.chat.controller.abort();
  finalizeActiveStopped();
  setChatBusy(false);
  if (!requestId) return;
  try {
    await api("/api/chat/cancel", { method: "POST", json: { request_id: requestId } });
  } catch (error) {
    console.warn("chat cancel failed", error);
  }
}

const CHAT_CONTROL_SELECTOR =
  "button, a[href], input, select, textarea, [role='button']";
const CHAT_SENSITIVE = /token|secret|webhook|password|api[-_]?key/i;

function chatControlLabel(el) {
  const clean = (value) => String(value || "").trim().replace(/\s+/g, " ").slice(0, 80);
  const aria = el.getAttribute("aria-label");
  if (aria) return clean(aria);
  const title = el.getAttribute("title");
  if (title) return clean(title);
  if (el.id) {
    const label = Array.from(document.querySelectorAll("label")).find(
      (item) => item.htmlFor === el.id
    );
    if (label) return clean(label.innerText);
  }
  // Field controls wrap a caption in a <span>; use that rather than option
  // text or a textarea's contents.
  const wrap = el.closest("label");
  if (wrap) {
    const caption = wrap.querySelector("span");
    return clean((caption || wrap).innerText);
  }
  if (el.tagName === "BUTTON" || el.tagName === "A") {
    const text = clean(el.innerText);
    if (text) return text;
  }
  return clean(
    el.getAttribute("placeholder") || el.name || el.id || el.tagName.toLowerCase()
  );
}

function chatControlValue(el) {
  if (el.type === "checkbox" || el.type === "radio") return el.checked;
  if (el.tagName === "SELECT") {
    const option = el.options[el.selectedIndex];
    return option ? option.textContent.trim().slice(0, 60) : "";
  }
  if (el.type === "password" || el.type === "file") return null;
  if (CHAT_SENSITIVE.test(`${el.id} ${el.name || ""}`)) return null;
  if (el.type === "number" || el.type === "range") return el.value;
  // Free-text values are already summarised and may hold secrets.
  return null;
}

function chatUiElements() {
  const items = [];
  for (const el of document.querySelectorAll(CHAT_CONTROL_SELECTOR)) {
    if (items.length >= 120) break;
    if (!el.getClientRects().length) continue;
    if (el.closest("#chat-log, [aria-hidden='true'], .hidden")) continue;
    const modal = el.closest(".modal");
    items.push({
      id: el.id || null,
      tag: el.tagName.toLowerCase(),
      type: el.type || null,
      label: chatControlLabel(el),
      value: chatControlValue(el),
      disabled: Boolean(el.disabled),
      panel: modal
        ? modal.id.replace(/-modal$/, "")
        : el.closest("#chat-drawer") ? "assistant" : "main",
    });
  }
  return items;
}

function chatUiSnapshot() {
  const job = state.currentJob;
  const visibleModal = $$(".modal").find((el) => !el.classList.contains("hidden"));
  const view = $("#view-studio").classList.contains("hidden") ? "create" : "studio";
  const advanced = {};
  const skipWeights = weightsMode() === "default";
  for (const field of state.fields) {
    if (skipWeights && WEIGHT_KEYS.has(field.key)) continue;
    const el = $("#param-" + field.key);
    if (el) advanced[field.key] = field.type === "bool" ? el.checked : el.value;
  }
  return {
    open_panel: visibleModal
      ? visibleModal.id.replace(/-modal$/, "")
      : ($("#chat-drawer").classList.contains("hidden") ? "main" : "assistant"),
    view,
    project: view === "studio" ? (window.STUDIO?.project?.name || null) : null,
    open_tab: null,
    chat_open: !$("#chat-drawer").classList.contains("hidden"),
    mode: state.mode,
    recipe_id: state.activeRecipeId || null,
    project_id: view === "studio" ? (window.STUDIO?.project?.id || null) : null,
    item_id: view === "studio" ? (window.STUDIO?.selectedItemId || null) : null,
    profile: $("#profile").value,
    profile_name: selectedProfile()?.name || null,
    prompt: $("#prompt").value.slice(0, 500),
    negative: $("#negative").value.slice(0, 200),
    lora_mode: $("#lora-mode").value,
    presets: state.presetPicks,
    advanced,
    viewport: {
      width: window.innerWidth,
      height: window.innerHeight,
      dpr: Math.round((window.devicePixelRatio || 1) * 100) / 100,
    },
    current_job: job ? {
      id: job.id,
      status: job.status,
      profile: job.profile,
      progress_pct: job.progress_pct,
      error: job.error,
      outputs: (job.outputs || []).length,
      loras: job.loras,
    } : null,
    elements: chatUiElements(),
    visible_text: (Array.from(document.querySelectorAll("main"))
      .find((el) => !el.classList.contains("hidden"))?.innerText || "").slice(0, 4000),
  };
}

// Share Kiyora view draws the page itself instead of asking the browser for a
// screen surface. The DOM is the page's own source of truth, so this needs no
// permission prompt, no picker and no add-on, and behaves the same in every
// browser. A cross-origin frame or a remote stylesheet cannot be serialised and
// is left blank; Kiyora is same-origin and self-contained, so nothing is lost.
const KIYORA_VIEW_MAX_WIDTH = 1400;
const KIYORA_VIEW_MEDIA_MAX = 800;

async function kiyoraViewStyles() {
  const parts = [];
  for (const node of document.querySelectorAll('link[rel="stylesheet"], style')) {
    if (node.tagName === "STYLE") {
      parts.push(node.textContent || "");
      continue;
    }
    try {
      const response = await fetch(node.href);
      if (response.ok) parts.push(await response.text());
    } catch {
      // A stylesheet the page cannot read is one the copy goes without.
    }
  }
  return parts.join("\n");
}

function kiyoraViewThumbnail(source) {
  const width = source.naturalWidth || source.videoWidth || source.width || 0;
  const height = source.naturalHeight || source.videoHeight || source.height || 0;
  if (!width || !height) return "";
  const scale = Math.min(1, KIYORA_VIEW_MEDIA_MAX / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext("2d").drawImage(source, 0, 0, canvas.width, canvas.height);
  try {
    return canvas.toDataURL("image/jpeg", 0.82);
  } catch {
    return ""; // A tainted frame stays blank rather than failing the capture.
  }
}

function kiyoraViewSwap(target, data, rect) {
  // Video and canvas frames become images so the copy is pure markup.
  const replacement = target.ownerDocument.createElement("img");
  replacement.className = target.className;
  const width = Math.max(1, Math.round(rect.width));
  const height = Math.max(1, Math.round(rect.height));
  replacement.setAttribute(
    "style",
    `display:block;width:${width}px;height:${height}px;object-fit:cover;` +
      (data ? "" : "background:rgba(0,0,0,0.5);")
  );
  if (data) replacement.setAttribute("src", data);
  target.replaceWith(replacement);
}

function kiyoraViewInlineMedia(original, copy) {
  const images = original.querySelectorAll("img");
  const imageCopies = copy.querySelectorAll("img");
  images.forEach((image, index) => {
    const target = imageCopies[index];
    if (!target) return;
    target.removeAttribute("srcset");
    target.removeAttribute("loading");
    const data =
      image.complete && image.naturalWidth ? kiyoraViewThumbnail(image) : "";
    if (!data) {
      target.removeAttribute("src");
      target.style.visibility = "hidden";
      return;
    }
    target.setAttribute("src", data);
  });

  const videos = [...original.querySelectorAll("video")];
  [...copy.querySelectorAll("video")].forEach((target, index) => {
    const video = videos[index];
    if (!video) return;
    const data = video.readyState >= 2 ? kiyoraViewThumbnail(video) : "";
    kiyoraViewSwap(target, data, video.getBoundingClientRect());
  });

  const canvases = [...original.querySelectorAll("canvas")];
  [...copy.querySelectorAll("canvas")].forEach((target, index) => {
    const canvas = canvases[index];
    if (!canvas) return;
    let data = "";
    try {
      data = canvas.toDataURL("image/png");
    } catch {
      data = "";
    }
    kiyoraViewSwap(target, data, canvas.getBoundingClientRect());
  });
}

function kiyoraViewFreezeFields(original, copy) {
  // Typed text lives in the property, not the markup, so the copy would show
  // empty inputs without this.
  const fields = original.querySelectorAll("input, textarea, select");
  const copies = copy.querySelectorAll("input, textarea, select");
  fields.forEach((field, index) => {
    const target = copies[index];
    if (!target) return;
    if (field.tagName === "SELECT") {
      target.selectedIndex = field.selectedIndex;
      return;
    }
    if (field.type === "password" || field.type === "file") return;
    if (field.tagName === "TEXTAREA") {
      target.textContent = field.value;
      return;
    }
    target.setAttribute("value", field.value);
    if (field.checked) target.setAttribute("checked", "checked");
    else target.removeAttribute("checked");
  });
}

function kiyoraViewFreezeScroll(original, copy) {
  const nodes = [original, ...original.querySelectorAll("*")];
  const copies = [copy, ...copy.querySelectorAll("*")];
  if (nodes.length !== copies.length) return;
  nodes.forEach((node, index) => {
    if (node === original) return; // page scroll is handled on the copy itself
    const left = Math.round(node.scrollLeft || 0);
    const top = Math.round(node.scrollTop || 0);
    if (!left && !top) return;
    const target = copies[index];
    if (!target || !target.firstChild) return;
    const { display } = getComputedStyle(node);
    // Wrapping keeps the layout only for block containers; a flex or grid
    // scroller would reflow, so it stays at its scroll origin.
    if (!["block", "flow-root", "list-item"].includes(display)) return;
    const shifter = copy.ownerDocument.createElement("div");
    shifter.style.transform = `translate(${-left}px, ${-top}px)`;
    while (target.firstChild) shifter.appendChild(target.firstChild);
    target.appendChild(shifter);
    target.style.overflow = "hidden";
  });
}

function kiyoraViewRaster(markup, width, height, background) {
  const blob = new Blob([markup], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const image = new Image();
  const loaded = new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = () => reject(new Error("the browser could not draw the view"));
  });
  image.src = url;
  return loaded
    .then(() => {
      const scale = Math.min(1, KIYORA_VIEW_MAX_WIDTH / width);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const context = canvas.getContext("2d");
      context.fillStyle = background;
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL("image/jpeg", 0.85);
    })
    .finally(() => URL.revokeObjectURL(url));
}

async function renderKiyoraView() {
  const width = Math.max(1, window.innerWidth);
  const height = Math.max(1, window.innerHeight);
  const background = getComputedStyle(document.body).backgroundColor || "#ffffff";
  const styles = await kiyoraViewStyles();
  const copy = document.body.cloneNode(true);
  copy.removeAttribute("style");
  copy.style.margin = "0";
  copy.style.width = `${width}px`;
  copy.style.height = `${height}px`;
  copy.style.overflow = "hidden";
  copy.style.background = background;
  copy.querySelectorAll("script").forEach((node) => node.remove());
  kiyoraViewFreezeFields(document.body, copy);
  kiyoraViewFreezeScroll(document.body, copy);
  kiyoraViewInlineMedia(document.body, copy);
  kiyoraViewStripAssistant(copy);
  const scrolledX = Math.round(window.scrollX || 0);
  const scrolledY = Math.round(window.scrollY || 0);
  if (scrolledX || scrolledY) {
    copy.style.transform = `translate(${-scrolledX}px, ${-scrolledY}px)`;
  }

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));
  const foreign = document.createElementNS("http://www.w3.org/2000/svg", "foreignObject");
  foreign.setAttribute("width", String(width));
  foreign.setAttribute("height", String(height));
  const host = document.createElement("div");
  host.setAttribute(
    "style",
    `width:${width}px;height:${height}px;overflow:hidden;background:${background};`
  );
  const sheet = document.createElement("style");
  // The image renders an <svg> root, so the sheet's :root tokens are moved
  // onto the body copy where the var() lookups will resolve.
  sheet.textContent = styles.replaceAll(":root", "body");
  host.appendChild(sheet);
  host.appendChild(copy);
  foreign.appendChild(host);
  svg.appendChild(foreign);
  return kiyoraViewRaster(new XMLSerializer().serializeToString(svg), width, height, background);
}

function kiyoraViewStripAssistant(copy) {
  copy.querySelectorAll("#chat-drawer, #chat-scrim").forEach((node) => node.remove());
}

async function shareKiyoraView() {
  if (!state.chat.capabilities?.vision) {
    toast("The selected assistant model does not accept images.", "warn");
    return;
  }
  const button = $("#btn-chat-screen");
  button.disabled = true;
  try {
    setChatAttachment(await renderKiyoraView(), "Kiyora view", "image/jpeg");
    toast("Kiyora view attached. It will be sent with your next message.", "ok");
  } catch (error) {
    toast("Kiyora view failed: " + ((error && error.message) || error), "error");
  } finally {
    button.disabled = state.chat.busy || !state.chat.capabilities?.vision;
  }
}

function setChatAttachment(dataUrl, label, mime) {
  state.chat.image = dataUrl;
  state.chat.imageLabel = label || "Image attached";
  state.chat.imageMime = mime || "image/jpeg";
  const image = $("#chat-attach-img");
  if (image) image.src = dataUrl;
  const name = $("#chat-attach-name");
  if (name) name.textContent = state.chat.imageLabel;
  $("#chat-attach").classList.remove("hidden", "expanded");
}

async function attachImageFile(file) {
  if (!file || state.chat.busy) return;
  if (!state.chat.capabilities?.vision) {
    toast("The selected assistant model does not accept images.", "warn");
    return;
  }
  const type = (file.type || "").toLowerCase();
  const extension = (file.name || "").toLowerCase().split(".").pop();
  if (!CHAT_IMAGE_TYPES.includes(type) && !["jpg", "jpeg", "png", "webp"].includes(extension)) {
    toast("Attach a JPEG, PNG or WebP image.", "error");
    return;
  }
  const limit = state.chat.maxImageBytes || CHAT_IMAGE_MAX_BYTES;
  if (file.size > limit) {
    const mb = Math.round(limit / (1024 * 1024));
    toast(`That image is over ${mb} MB. Use a smaller file.`, "error");
    return;
  }
  try {
    const dataUrl = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(reader.error || new Error("could not read the file"));
      reader.readAsDataURL(file);
    });
    if (!dataUrl) throw new Error("empty image");
    const mime = CHAT_IMAGE_TYPES.includes(type) ? type : "image/jpeg";
    setChatAttachment(dataUrl, file.name || "Image attached", mime);
    toast("Image attached. It will be sent with your next message.", "ok");
  } catch (error) {
    toast("Could not attach that image: " + error.message, "error");
  }
}

async function copyToClipboard(text, button) {
  let ok = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      ok = true;
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.top = "-1000px";
      document.body.appendChild(area);
      area.select();
      ok = document.execCommand("copy");
      area.remove();
    }
  } catch (error) {
    ok = false;
  }
  button.textContent = ok ? "Copied" : "Copy failed";
  button.classList.toggle("copied", ok);
  setTimeout(() => {
    button.textContent = "Copy";
    button.classList.remove("copied");
  }, 1400);
  if (!ok) toast("Copy failed; select the text and copy manually.", "error");
}

function clearAttachment() {
  state.chat.image = null;
  state.chat.imageLabel = null;
  state.chat.imageMime = null;
  $("#chat-attach").classList.add("hidden");
  $("#chat-attach").classList.remove("expanded");
  $("#chat-attach-img").removeAttribute("src");
  const name = $("#chat-attach-name");
  if (name) name.textContent = "Image attached";
}

function newRequestId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
  return "req_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
}

async function sendChat() {
  if (state.chat.busy || state.chat.starting) return;
  if (!state.chat.enabled) {
    toast(`${state.chat.name} is unavailable.`, "error");
    return;
  }
  const input = $("#chat-input");
  const text = input.value.trim();
  if (!text) { input.focus(); return; }

  // A restart while this tab stayed open invalidates the stored session. Claim
  // the composer before awaiting so a second click cannot race this check.
  state.chat.starting = true;
  try {
    const ready = await ensureChatBoot();
    if (!ready) {
      toast("The assistant provider is unavailable. Your input was kept.", "warn");
      input.focus();
      return;
    }
  } finally {
    state.chat.starting = false;
  }

  const image = state.chat.image;
  const imageLabel = state.chat.imageLabel || "Image attached";
  const imageMime = state.chat.imageMime || "image/jpeg";
  const requestId = newRequestId();
  const requestScope = state.chat.providerScope;
  let turnId = requestId;
  state.chat.requestId = turnId;
  state.chat.stopping = false;
  state.chat.controller = new AbortController();
  state.chat.unread = false;
  state.chat.errorNotice = false;
  setChatBusy(true);
  const history = KiyoraChatScope.snapshotHistory(state.chat, requestScope);
  input.value = "";
  clearAttachment();
  state.chat.messages.push({ role: "user", content: text });
  addChatMessage("user", text);
  if (image) {
    const last = chatLog().lastElementChild;
    const note = document.createElement("div");
    note.className = "tiny muted";
    note.textContent = imageLabel;
    last.appendChild(note);
  }

  const assistant = addChatMessage("assistant", "");
  const active = { requestId: turnId, assistant, content: "" };
  state.chat.active = active;
  showThinking(assistant.body);
  let content = "";
  let errorText = "";
  let hadError = false;
  let stopped = false;

  try {
    const headers = new Headers({ "Content-Type": "application/json" });
    if (state.token) headers.set("X-API-Token", state.token);
    const response = await fetch("/api/chat", {
      method: "POST",
      headers,
      signal: state.chat.controller.signal,
      body: JSON.stringify({
        message: text,
        session_id: state.chat.sessionId,
        provider_scope: requestScope,
        history,
        model: state.chat.model,
        request_id: requestId,
        admin: state.chat.admin,
        workspace: state.chat.admin ? state.chat.workspace : null,
        image: image ? { data: image, mime: imageMime } : null,
        ui: chatUiSnapshot(),
      }),
    });
    if (!response.ok || !response.body) {
      const detail = await response.text();
      let message = detail || ("HTTP " + response.status);
      try {
        const parsed = JSON.parse(detail);
        if (typeof parsed?.detail === "string") message = parsed.detail;
      } catch {
        /* Non-JSON error bodies stay as plain text. */
      }
      throw new Error(message);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finished = false;
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split;
      while ((split = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        for (const line of frame.split("\n")) {
          if (!line.startsWith("data:")) continue;
          let event;
          try { event = JSON.parse(line.slice(5).trim()); } catch { continue; }
          if (
            !KiyoraChatScope.ownsTurn(state.chat, requestScope, turnId)
          ) {
            continue;
          }
          if (event.type === "mode") {
            state.chat.admin = Boolean(event.admin);
            updateChatMode();
          } else if (event.type === "start") {
            turnId = event.request_id || turnId;
            state.chat.requestId = turnId;
            active.requestId = turnId;
          } else if (event.type === "session") {
            state.chat.sessionId = event.session_id;
          } else if (event.type === "delta") {
            if (hadError) continue;
            if (!content) assistant.body.innerHTML = "";
            content += event.text;
            active.content = content;
            assistant.body.innerHTML = renderMarkdown(content);
            scrollChat();
            updateChatIndicator();
          } else if (event.type === "tool") {
            addToolLine(assistant.tools, event.tool, event.detail, event.status);
          } else if (event.type === "compacting") {
            addToolLine(
              assistant.tools,
              "compact",
              `summarising ${formatTokens(event.tokens)} of context…`,
              "running"
            );
          } else if (event.type === "compact_failed") {
            addToolLine(assistant.tools, "compact", event.error || "compaction failed", "error");
          } else if (event.type === "error") {
            hadError = true;
            if (!errorText) errorText = String(event.error || "The assistant failed.");
            content = "";
            active.content = "";
            assistant.wrap.classList.add("error");
            assistant.tools.innerHTML = "";
            assistant.tools.classList.add("hidden");
            assistant.body.textContent = errorText;
            scrollChat();
          } else if (event.type === "stopped") {
            state.chat.sessionId = event.session_id || state.chat.sessionId;
            stopped = true;
            finished = true;
          } else if (event.type === "done") {
            state.chat.sessionId = event.session_id || state.chat.sessionId;
            if (event.context) applyChatContext(event.context);
            finished = true;
          }
        }
      }
    }
    if (stopped || state.chat.stopping) {
      stopped = true;
      if (state.chat.active === active) finalizeActiveStopped();
    } else if (state.chat.active === active) {
      // Stop already finalized this turn if it owns a newer one now.
      state.chat.active = null;
      if (hadError) {
        assistant.wrap.classList.add("error");
        assistant.tools.innerHTML = "";
        assistant.tools.classList.add("hidden");
        assistant.body.textContent = errorText || "The assistant failed.";
        state.chat.messages.push({
          role: "assistant",
          content: errorText || "The assistant failed.",
          error: true,
        });
        state.chat.unread = false;
        state.chat.errorNotice = true;
      } else {
        if (!content) {
          assistant.body.innerHTML = renderMarkdown("*(no response)*");
        }
        state.chat.messages.push({
          role: "assistant",
          content: content || "(no response)",
        });
        state.chat.errorNotice = false;
        state.chat.unread = !chatDrawerOpen();
      }
      saveChat();
    }
  } catch (error) {
    if (state.chat.stopping || error.name === "AbortError") {
      if (state.chat.active === active) finalizeActiveStopped();
    } else if (state.chat.active === active) {
      state.chat.active = null;
      hadError = true;
      errorText = String(error.message || "The assistant failed.");
      state.chat.unread = false;
      state.chat.errorNotice = true;
      assistant.wrap.classList.add("error");
      assistant.tools.innerHTML = "";
      assistant.tools.classList.add("hidden");
      assistant.body.textContent = errorText;
      state.chat.messages.push({
        role: "assistant",
        content: errorText,
        error: true,
      });
      saveChat();
      toast(`${state.chat.name} error: ` + errorText, "error");
    }
  } finally {
    if (state.chat.active === active) state.chat.active = null;
    // Stop already freed the composer; a newer request may own the state now.
    if (state.chat.requestId === turnId) {
      state.chat.requestId = null;
      state.chat.stopping = false;
      setChatBusy(false);
    }
    scrollChat(true);
  }
}

function clearChat() {
  resetChatSession();
  clearAttachment();
  refreshChatContext();
  toast("Conversation cleared.", "ok");
}

let chatReturnFocus = null;

function chatFocusableElements() {
  const drawer = $("#chat-drawer");
  if (!drawer) return [];
  return Array.from(drawer.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), '
      + 'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
  )).filter((element) => (
    !element.closest(".hidden, [hidden]")
      && (typeof element.getClientRects !== "function" || element.getClientRects().length > 0)
  ));
}

function handleChatKeyboard(event) {
  const drawer = $("#chat-drawer");
  if (!drawer || drawer.classList.contains("hidden")) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeChat();
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = chatFocusableElements();
  if (!focusable.length) {
    event.preventDefault();
    drawer.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const outside = !drawer.contains(document.activeElement);
  if (event.shiftKey && (document.activeElement === first || outside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || outside)) {
    event.preventDefault();
    first.focus();
  }
}

function setChatInputPrefill(text) {
  const input = $("#chat-input");
  if (!input) return;
  input.value = String(text ?? "");
  input.focus();
}

function openChat(options = {}) {
  const hasAsk = typeof options === "string"
    || (options && typeof options === "object" && "ask" in options);
  const ask = typeof options === "string"
    ? options
    : hasAsk ? String(options.ask ?? "") : "";
  const drawer = $("#chat-drawer");
  const opened = drawer.classList.contains("hidden");
  if (!opened && !hasAsk) return;
  if (opened) {
    chatReturnFocus = document.activeElement && document.activeElement !== document.body
      ? document.activeElement
      : $("#btn-chat");
    drawer.classList.remove("hidden");
    $("#chat-scrim").classList.remove("hidden");
    $("#btn-chat").classList.add("active");
    $("#btn-chat").setAttribute("aria-expanded", "true");
    state.chat.unread = false;
    state.chat.errorNotice = false;
    updateChatIndicator();
    syncPhoneTabs();
  }
  if (hasAsk && ask) {
    setChatInputPrefill(ask);
    updateUrl({ chat: "1", ask });
  } else {
    updateUrl({ chat: "1" });
  }
  if (opened) {
    $("#chat-input").focus();
    scrollChat(true);
    refreshChatContext();
    loadChatSuggestions();
  } else if (hasAsk) {
    $("#chat-input").focus();
  }
}

function closeChat({ restoreFocus = true } = {}) {
  if ($("#chat-drawer").classList.contains("hidden")) return;
  $("#chat-drawer").classList.add("hidden");
  $("#chat-scrim").classList.add("hidden");
  $("#btn-chat").classList.remove("active");
  $("#btn-chat").setAttribute("aria-expanded", "false");
  if (state.chat.modelFallback) state.chat.dismissedFallback = state.chat.modelFallback.from;
  state.chat.modelFallback = null;
  updateChatIndicator();
  syncPhoneTabs();
  updateUrl({ chat: null, ask: null });
  const returnTarget = chatReturnFocus && chatReturnFocus.isConnected
    ? chatReturnFocus
    : $("#btn-chat");
  chatReturnFocus = null;
  if (restoreFocus) returnTarget?.focus();
}

/* ---------- wiring ---------- */

function bind() {
  $("#brand-home").addEventListener("click", (event) => {
    event.preventDefault();
    goHome();
  });
  $("#backend").addEventListener("change", updateComposerHint);
  $("#btn-generate").addEventListener("click", generate);
  $("#btn-enhance").addEventListener("click", enhancePrompt);
  $("#btn-cancel").addEventListener("click", cancelJob);
  $("#btn-stop-decode").addEventListener("click", cancelJob);
  $("#btn-retry-runtime-recovery").addEventListener(
    "click",
    retryRuntimeRecovery,
  );
  $("#btn-release-runtime-recovery").addEventListener(
    "click",
    releaseRuntimeRecovery,
  );
  $("#btn-delete").addEventListener("click", () => { if (state.currentJob) jobAction(state.currentJob); });
  $("#btn-copy-prompt").addEventListener("click", async () => {
    if (!state.currentJob) return;
    try {
      await navigator.clipboard.writeText(state.currentJob.prompt || "");
      toast("Prompt copied", "ok");
    } catch (error) {
      toast("Could not copy prompt", "error");
    }
  });
  $("#btn-copy-negative").addEventListener("click", async () => {
    const text = state.currentJob ? state.currentJob.negative || "" : "";
    if (!text.trim()) return;
    try {
      await navigator.clipboard.writeText(text);
      toast("Negative prompt copied", "ok");
    } catch (error) {
      toast("Could not copy the negative prompt", "error");
    }
  });
  $("#btn-reuse").addEventListener("click", reuseJob);
  $("#job-status").addEventListener("click", openLatestJob);
  $("#monitor-job-status").addEventListener("click", openLatestJob);
  $("#btn-retry").addEventListener("click", retryJob);
  $("#btn-favorite").addEventListener("click", toggleFavorite);
  $("#btn-open-folder").addEventListener("click", openResultFolder);
  $("#btn-revise-submit").addEventListener("click", reviseImage);
  $("#btn-describe-prompt").addEventListener("click", describeAsPrompt);
  $("#btn-result-prev").addEventListener("click", () => navigateResult(1));
  $("#btn-result-next").addEventListener("click", () => navigateResult(-1));
  const resultView = $(".stagecol.result");
  resultView?.addEventListener("keydown", handleResultSectionKeydown);
  resultView?.addEventListener("focusin", () => resultView.classList.add("is-active"));
  document.addEventListener("keydown", handleResultDocumentKeydown);
  document.addEventListener("pointerdown", (event) => {
    const section = $(".stagecol.result");
    if (section) section.classList.toggle("is-active", section.contains(event.target));
  }, true);
  bindResultView();
  $("#btn-compare-parent").addEventListener("click", compareWithParent);
  $("#btn-compare-reference").addEventListener("click", compareWithReference);
  $("#btn-use-input").addEventListener("click", useAsInput);
  $("#btn-upscale-2").addEventListener("click", () => upscale(2));
  $("#btn-refresh").addEventListener("click", loadHistory);
  $("#create-panel-history").addEventListener("keydown", handleHistoryKeydown);
  // In select mode a row click toggles the row instead of opening it.
  $("#history-list").addEventListener("click", (event) => {
    if (!state.historySelecting || event.target.closest(".history-check")) return;
    const row = event.target.closest(".history-item");
    if (!row) return;
    event.stopPropagation();
    event.preventDefault();
    const job = (state.historyJobs || []).find((entry) => entry.id === row.dataset.jobId);
    if (job) toggleHistorySelected(job, !state.historySelected.has(job.id));
  }, true);
  $("#btn-history-select").addEventListener("click", () => setHistorySelecting(true));
  $("#btn-history-select-done").addEventListener("click", () => setHistorySelecting(false));
  $("#history-select-all").addEventListener("change", (event) => toggleHistoryPage(event.target.checked));
  $("#btn-history-download").addEventListener("click", downloadHistorySelection);
  $("#btn-history-compare").addEventListener("click", compareHistorySelection);
  $("#btn-history-delete").addEventListener("click", deleteHistorySelection);
  $("#btn-history-first").addEventListener("click", () => loadHistory(0));
  $("#btn-history-prev").addEventListener("click", () => loadHistory(state.historyPage - 1));
  $("#btn-history-next").addEventListener("click", () => loadHistory(state.historyPage + 1));
  $("#history-page-size").addEventListener("change", (event) => {
    const size = Number(event.target.value);
    state.historyPageSize = HISTORY_PAGE_SIZES.includes(size) ? size : HISTORY_PAGE_SIZE;
    localStorage.setItem(HISTORY_PAGE_STORAGE, String(state.historyPageSize));
    loadHistory(0);
  });
  for (const tab of $$("[data-create-tab]")) {
    tab.addEventListener("click", () => setCreateTab(tab.dataset.createTab));
    tab.addEventListener("keydown", handleCreateTabKeydown);
  }
  $("#btn-recipes-tab").addEventListener("click", () => {
    setCreateTab("recipes");
    document.querySelector(".pane.r")?.scrollIntoView({ behavior: "smooth", block: "start" });
  });
  const promptBox = $("#prompt");
  const updatePromptCount = () => {
    $("#prompt-count").textContent = String(promptBox.value.length);
  };
  promptBox.addEventListener("input", updatePromptCount);
  updatePromptCount();
  bindPhoneTabs();
  $("#stack-toggle").addEventListener("click", toggleStack);
  $("#btn-free-memory").addEventListener("click", freeMemory);
  $("#btn-restart-kiyora").addEventListener("click", restartKiyora);
  $("#btn-stop-kiyora").addEventListener("click", stopKiyora);
  $("#comfy-svc").addEventListener("click", () => toggleService(activeEngineKey()));
  $("#llm-svc").addEventListener("click", () => toggleService("llm"));
  $("#profile").addEventListener("change", async () => {
    invalidateRecipeApply();
    localStorage.setItem(PROFILE_STORAGE, $("#profile").value);
    const changed = updateProfileMode(selectedProfile());
    if (state.activeRecipeId && activeRecipe()?.profile !== $("#profile").value) {
      state.activeRecipeId = null;
    }
    renderProfileFields();
    renderRecipes();
    if (changed) await refreshScopeData();
  });
  document.addEventListener("click", (event) => {
    for (const menu of $$(".recipe-menu[open]")) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  window.addEventListener("resize", closeRecipeMenus);
  document.addEventListener("scroll", (event) => {
    if (event.target?.closest?.(".recipe-menu-pop")) return;
    closeRecipeMenus();
  }, true);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeRecipeMenus();
  });
  $("#lora-mode").addEventListener("change", async () => {
    if ($("#lora-mode").value === "suggest") await refreshLoraSuggestions();
    else { state.loraPicks = {}; state.loraReasons = {}; renderLoraPanel(); }
  });
  $("#advanced").addEventListener("toggle", () => {});

  const dropzone = $("#dropzone");
  const fileInput = $("#file-input");
  dropzone.addEventListener("click", () => {
    state.referenceReplaceTarget = null;
    fileInput.click();
  });
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      state.referenceReplaceTarget = null;
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", () => {
    uploadFiles(fileInput.files);
    fileInput.value = "";
  });
  $("#input-preview").addEventListener("click", (event) => event.stopPropagation());
  $("#input-preview").addEventListener("mousedown", (event) => event.stopPropagation());
  for (const eventName of ["dragenter", "dragover"]) {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      state.referenceReplaceTarget = null;
      dropzone.classList.add("dragover");
    });
  }
  for (const eventName of ["dragleave", "drop"]) {
    dropzone.addEventListener(eventName, (event) => {
      event.preventDefault();
      dropzone.classList.remove("dragover");
    });
  }
  dropzone.addEventListener("drop", (event) => {
    state.referenceReplaceTarget = null;
    uploadFiles(event.dataTransfer.files);
  });

  $("#btn-settings").addEventListener("click", () => openSettings());
  $("#btn-setup-repair").addEventListener("click", openSetupRepairModal);
  $("#btn-close-setup-repair").addEventListener("click", closeSetupRepairModal);
  $("#btn-cancel-setup-repair").addEventListener("click", closeSetupRepairModal);
  $("#btn-refresh-setup-repair").addEventListener("click", retrySetupRepairRefresh);
  $("#btn-run-setup-repair").addEventListener("click", runSetupRepair);
  $("#setup-repair-modal").addEventListener("click", (event) => {
    if (event.target === $("#setup-repair-modal")) closeSetupRepairModal();
  });
  $("#btn-theme").addEventListener("click", toggleTheme);
  window.addEventListener?.("focus", () => {
    refreshCustomModels({ profiles: true });
  });
  window.addEventListener("kiyora:themechange", syncThemePreference);
  syncThemePreference();
  for (const tab of $$("[data-settings-tab]")) {
    tab.addEventListener("click", () => {
      const target = setSettingsTab(tab.dataset.settingsTab, { focus: true });
      updateUrl({ panel: "settings", tab: target });
    });
    tab.addEventListener("keydown", (event) => {
      const tabs = $$("[data-settings-tab]");
      const index = tabs.indexOf(tab);
      let next = null;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      else if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
      else if (event.key === "Home") next = 0;
      else if (event.key === "End") next = tabs.length - 1;
      if (next === null) return;
      event.preventDefault();
      const target = setSettingsTab(tabs[next].dataset.settingsTab, { focus: true });
      updateUrl({ panel: "settings", tab: target });
    });
  }
  $("#paid-backend-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-probe]");
    if (button) probePaidBackend(button.dataset.probe);
  });
  $("#view-create-btn").addEventListener("click", closeStudio);
  $("#view-studio-btn").addEventListener("click", () => openStudio(window.STUDIO?.project?.id || null));
  $("#btn-docs").addEventListener("click", () => openDocs());
  $("#btn-reveal-outputs").addEventListener("click", revealOutputs);
  $("#btn-close-docs").addEventListener("click", closeDocs);
  for (const tab of $$("[data-docs-tab]")) {
    tab.addEventListener("click", () => {
      setDocsTab(tab.dataset.docsTab);
      updateUrl({ panel: "docs", tab: tab.dataset.docsTab });
    });
  }
  $("#docs-guide").addEventListener("click", (event) => {
    const link = event.target.closest("a[data-doc]");
    if (!link) return;
    event.preventDefault();
    openDocPage(link);
  });
  $("#docs-modal").addEventListener("click", (event) => {
    if (event.target === $("#docs-modal")) closeDocs();
  });
  $("#btn-save-recipe").addEventListener("click", saveCurrentRecipe);
  $("#btn-save-result-recipe").addEventListener("click", saveResultAsRecipe);
  $("#btn-refresh-recipes").addEventListener("click", loadRecipes);
  $("#btn-import-recipe").addEventListener("click", openRecipeImport);
  $("#btn-close-recipe-import").addEventListener("click", closeRecipeImport);
  $("#btn-cancel-recipe-import").addEventListener("click", closeRecipeImport);
  $("#btn-submit-recipe-import").addEventListener("click", importRecipe);
  $("#recipe-import-file").addEventListener("change", loadRecipeImportFile);
  $("#recipe-import-json").addEventListener("input", () => {
    setRecipeImportError("");
    updateRecipeImportSummary();
  });
  $("#btn-recipe-import-example").addEventListener("click", () => {
    $("#recipe-import-json").value = JSON.stringify(recipeImportExample(), null, 2);
    setRecipeImportError("");
    updateRecipeImportSummary();
  });
  $("#recipe-import-modal").addEventListener("click", (event) => {
    if (event.target === $("#recipe-import-modal")) closeRecipeImport();
  });
  $("#recipe-form").addEventListener("submit", submitRecipeForm);
  $("#btn-close-recipe-form").addEventListener("click", closeRecipeForm);
  $("#btn-cancel-recipe-form").addEventListener("click", closeRecipeForm);
  $("#recipe-form-modal").addEventListener("click", (event) => {
    if (event.target === $("#recipe-form-modal")) closeRecipeForm();
  });
  $("#btn-close-recipe-view").addEventListener("click", closeRecipeView);
  $("#btn-cancel-recipe-view").addEventListener("click", closeRecipeView);
  $("#btn-edit-recipe-view").addEventListener("click", () => {
    const recipe = state.recipes.find((item) => item.id === recipeViewRecipeId);
    closeRecipeView();
    if (recipe) editRecipe(recipe);
  });
  $("#recipe-view-modal").addEventListener("click", (event) => {
    if (event.target === $("#recipe-view-modal")) closeRecipeView();
  });
  $("#btn-close-settings").addEventListener("click", closeSettings);
  $("#btn-cancel-settings").addEventListener("click", closeSettings);
  $("#btn-save-settings").addEventListener("click", saveSettings);
  $("#btn-refresh-models").addEventListener("click", loadModels);
  $("#btn-custom-models-refresh").addEventListener(
    "click",
    () => refreshCustomModels({ profiles: true, rescan: true }),
  );
  $("#btn-engine-refresh")?.addEventListener("click", loadEngines);
  $("#btn-engine-check")?.addEventListener("click", probeEnginePath);
  $("#btn-engine-use")?.addEventListener("click", useCheckedEnginePath);
  $("#btn-models-detect").addEventListener("click", detectModelSources);
  $("#btn-models-source-manual").addEventListener(
    "click",
    () => openModelSourceManual({ focus: true }),
  );
  $("#btn-models-source-save").addEventListener("click", saveModelSource);
  $("#btn-models-source-preview").addEventListener("click", previewModelSource);
  $("#btn-models-source-cancel").addEventListener("click", closeModelSourceManual);
  $("#btn-models-scan-cancel").addEventListener("click", cancelModelScan);
  $("#btn-custom-models-copy").addEventListener("click", () => {
    const root = customModelsRootPath();
    if (!root) {
      toast("The models root is not available yet.", "warn");
      return;
    }
    copyCustomModelsText(root, "Models path copied.");
  });
  $("#btn-custom-models-open").addEventListener(
    "click",
    () => openModelsFolder(),
  );
  $("#btn-custom-models-reload").addEventListener(
    "click",
    reloadModelProfiles,
  );
  $("#btn-custom-models-guide").addEventListener("click", openModelGuide);
  $("#btn-custom-models-import").addEventListener(
    "click",
    openWorkflowImport,
  );
  $("#btn-review-model-setup").addEventListener("click", reviewModelSetup);
  $("#btn-confirm-model-setup").addEventListener("click", confirmModelSetup);
  $("#btn-import-workflow").addEventListener("click", openWorkflowImport);
  $("#btn-close-workflow-import").addEventListener(
    "click",
    closeWorkflowImport,
  );
  $("#btn-cancel-workflow-import").addEventListener(
    "click",
    closeWorkflowImport,
  );
  $("#btn-review-workflow-import").addEventListener(
    "click",
    reviewWorkflowImport,
  );
  $("#workflow-import-file").addEventListener("change", loadWorkflowImportFile);
  $("#workflow-import-modal").addEventListener("click", (event) => {
    if (event.target === $("#workflow-import-modal")) closeWorkflowImport();
  });
  for (const selector of [
    "#workflow-import-json",
    "#workflow-import-profile-id",
    "#workflow-import-name",
  ]) {
    $(selector).addEventListener("input", workflowImportInputsChanged);
  }
  for (const selector of [
    "#workflow-import-backend",
    "#workflow-import-kind",
  ]) {
    $(selector).addEventListener("change", workflowImportInputsChanged);
  }
  $("#model-over-spec").addEventListener("change", () => {
    invalidateModelPreview();
    updateModelConfirm();
  });
  $("#btn-test-assistant").addEventListener("click", testAssistantProvider);
  $("#assistant-provider").addEventListener("change", () => {
    updateAssistantFields();
    if ($("#assistant-provider").value !== "openai-compatible") {
      $("#assistant-endpoint").value = "";
      $("#assistant-api-key-env").value = "";
    }
    setAssistantStatus("Save and test after changing the provider.", "idle");
  });
  $("#nsfw-enabled").addEventListener("change", updateNsfwWarning);
  $("#btn-test-discord").addEventListener("click", testDiscord);
  $("#btn-test-telegram").addEventListener("click", testTelegram);
  $("#btn-clear-discord").addEventListener("click", () => clearSetting("discord_webhook", "Discord webhook"));
  $("#btn-clear-telegram").addEventListener("click", () => clearSetting("telegram_bot_token", "Telegram token"));
  $("#settings-modal").addEventListener("click", (event) => {
    if (event.target === $("#settings-modal")) closeSettings();
  });

  $("#prompt").addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") generate();
  });

  // Assistant
  $("#btn-chat").addEventListener("click", () => {
    if ($("#chat-drawer").classList.contains("hidden")) openChat();
    else closeChat();
  });
  document.addEventListener("click", (event) => {
    if (!chatDrawerOpen()) return;
    const drawer = $("#chat-drawer");
    if (drawer.contains(event.target)) return;
    if (event.target.closest?.("#btn-chat")) return;
    closeChat({ restoreFocus: false });
  }, true);
  $("#chat-scrim").addEventListener("click", closeChat);
  $("#btn-chat-close").addEventListener("click", closeChat);
  document.addEventListener("keydown", handleChatKeyboard);
  document.addEventListener("keydown", handleWorkflowImportKeyboard);
  $("#btn-chat-send").addEventListener("click", sendChat);
  $("#btn-chat-stop").addEventListener("click", stopChat);
  $("#btn-chat-compact").addEventListener("click", compactChat);
  $("#btn-chat-caution-compact").addEventListener("click", compactChat);
  $("#btn-chat-clear").addEventListener("click", clearChat);
  $("#chat-model").addEventListener("change", selectChatModel);
  $("#btn-chat-screen").addEventListener("click", shareKiyoraView);
  $("#btn-chat-attach-remove").addEventListener("click", clearAttachment);
  $("#chat-attach-img").addEventListener("click", (event) => {
    event.stopPropagation();
    $("#chat-attach").classList.toggle("expanded");
  });
  $("#btn-chat-attach").addEventListener("click", () => $("#chat-file").click());
  $("#chat-file").addEventListener("change", () => {
    const file = $("#chat-file").files?.[0];
    if (file) attachImageFile(file);
    $("#chat-file").value = "";
  });
  $("#chat-input").addEventListener("paste", (event) => {
    for (const item of event.clipboardData?.items || []) {
      if (item.type && item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) {
          event.preventDefault();
          attachImageFile(file);
          return;
        }
      }
    }
  });
  $("#chat-log").addEventListener("click", (event) => {
    const button = event.target.closest(".chat-copy");
    if (!button) return;
    const code = button.closest(".chat-code")?.querySelector("pre code");
    if (code) copyToClipboard(code.textContent, button);
  });
  const drawer = $("#chat-drawer");
  const hasFiles = (event) =>
    Array.from(event.dataTransfer?.types || []).includes("Files");
  for (const type of ["dragenter", "dragover"]) {
    drawer.addEventListener(type, (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      drawer.classList.add("drag-over");
    });
  }
  for (const type of ["dragleave", "dragend"]) {
    drawer.addEventListener(type, () => drawer.classList.remove("drag-over"));
  }
  drawer.addEventListener("drop", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    drawer.classList.remove("drag-over");
    const file = event.dataTransfer?.files?.[0];
    if (file) attachImageFile(file);
  });
  $("#chat-admin").addEventListener("change", async () => {
    state.chat.admin = $("#chat-admin").checked;
    updateChatMode();
    try {
      const info = await api("/api/chat/mode", {
        method: "POST",
        json: { admin: state.chat.admin },
      });
      state.chat.admin = Boolean(info.admin);
      updateChatMode();
      refreshChatContext();
    } catch (error) {
      console.warn("chat mode save failed", error);
      state.chat.admin = false;
      updateChatMode();
    }
  });
  $("#chat-workspace").addEventListener("change", () => {
    state.chat.workspace = $("#chat-workspace").checked;
    localStorage.setItem(CHAT_WORKSPACE_STORAGE, state.chat.workspace ? "1" : "0");
    updateChatMode();
  });
  $("#chat-suggest").addEventListener("click", (event) => {
    const chip = event.target.closest("button[data-q]");
    if (!chip) return;
    $("#chat-input").value = chip.dataset.q;
    $("#chat-input").focus();
  });
  renderChatSuggestions();
  $("#chat-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendChat();
    }
  });
  $("#revise-input").addEventListener("input", updateReviseButton);
  $("#revise-profile").addEventListener("change", renderReviseRefs);
  $("#btn-add-revise-ref").addEventListener("click", () => $("#revise-file-input").click());
  $("#revise-file-input").addEventListener("change", () => {
    addReviseRefs($("#revise-file-input").files);
    $("#revise-file-input").value = "";
  });
  updateScopedLinks();
}

async function init() {
  initToken();
  initMode();
  const savedHistorySize = Number(localStorage.getItem(HISTORY_PAGE_STORAGE));
  if (HISTORY_PAGE_SIZES.includes(savedHistorySize)) {
    state.historyPageSize = savedHistorySize;
  }
  const historySize = $("#history-page-size");
  if (historySize) historySize.value = String(state.historyPageSize);
  bind();
  playBrandIntro();
  setCreateTab(state.createTab);
  loadChat();
  try {
    await loadModes();
    await loadProfiles();
    consumeGalleryReference();
    await loadRecipes();
    await loadBackends();
    await loadSettings();
    await Promise.all([
      loadHistory(0),
      loadMetrics(),
      checkHealth(),
      loadChatStatus(),
      refreshSetupRepair({ force: true }),
    ]);
    renderRecipes();
    await applyDeepLink();
    syncViewSwitch();
  } catch (error) {
    toast("Startup error: " + error.message, "error");
  }
  setInterval(checkHealth, 6000);
  setInterval(loadMetrics, 15000);
  setInterval(refreshResources, 5000);
  setInterval(loadChatStatus, 30000);
  setInterval(() => {
    if (!state.currentJob || isTerminal(state.currentJob.status)) loadHistory();
  }, 20000);
}

document.addEventListener("DOMContentLoaded", init);
