"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const appPath = path.resolve(process.argv[2]);

class ClassList {
  constructor() {
    this.values = new Set();
  }
  add(...names) {
    for (const name of names) this.values.add(name);
  }
  remove(...names) {
    for (const name of names) this.values.delete(name);
  }
  toggle(name, force) {
    const on = force === undefined ? !this.values.has(name) : Boolean(force);
    if (on) this.values.add(name);
    else this.values.delete(name);
    return on;
  }
  contains(name) {
    return this.values.has(name);
  }
}

class Element {
  constructor(id = "") {
    this.id = id;
    this.value = "";
    this._text = "";
    this.innerHTML = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.className = "";
    this.title = "";
    this.type = "";
    this.placeholder = "";
    this.children = [];
    this.dataset = {};
    this.listeners = {};
    this.attributes = {};
    this.style = {};
    this.options = [];
    this.files = [];
    this.isConnected = true;
    this.classList = new ClassList();
  }
  get textContent() {
    if (!this.children.length) return this._text;
    return this._text + this.children.map((child) => child.textContent || "").join("");
  }
  set textContent(value) {
    this._text = value === null || value === undefined ? "" : String(value);
    this.children = [];
  }
  append(...children) {
    for (const child of children) this.appendChild(child);
  }
  appendChild(child) {
    if (typeof child === "string") {
      return this.appendChild({ nodeType: 3, textContent: child });
    }
    this.children.push(child);
    return child;
  }
  replaceChildren(...children) {
    this._text = "";
    this.children = [];
    this.append(...children);
  }
  addEventListener(name, handler) {
    if (!this.listeners[name]) this.listeners[name] = [];
    this.listeners[name].push(handler);
  }
  async click(event = {}) {
    const detail = {
      target: this,
      currentTarget: this,
      preventDefault() {},
      stopPropagation() {},
      ...event,
    };
    for (const handler of this.listeners.click || []) {
      await handler(detail);
    }
  }
  dispatch(name, event = {}) {
    for (const handler of this.listeners[name] || []) {
      handler({
        target: this,
        currentTarget: this,
        preventDefault() {},
        stopPropagation() {},
        ...event,
      });
    }
  }
  remove() {
    this.isConnected = false;
  }
  querySelector() {
    return null;
  }
  querySelectorAll() {
    return [];
  }
  closest() {
    return null;
  }
  contains() {
    return false;
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === "title") this.title = String(value);
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name)
      ? this.attributes[name]
      : null;
  }
  removeAttribute(name) {
    delete this.attributes[name];
  }
  focus() {
    document.activeElement = this;
  }
  select() {}
  scrollIntoView() {}
  getClientRects() {
    return [];
  }
}

const elements = new Map();
const bySelector = (selector) => {
  if (!elements.has(selector)) elements.set(selector, new Element(selector));
  return elements.get(selector);
};
const document = {
  body: new Element("body"),
  activeElement: new Element("body"),
  addEventListener() {},
  querySelector: bySelector,
  querySelectorAll(selector) {
    if (selector === "[data-settings-tab]") {
      return ["services", "models", "assistant", "paid"].map((name) => {
        const tab = bySelector(`#settings-tab-${name}`);
        tab.dataset.settingsTab = name;
        tab.setAttribute("aria-controls", `settings-panel-${name}`);
        return tab;
      });
    }
    return [];
  },
  getElementById(id) {
    return bySelector("#" + id);
  },
  createElement() {
    return new Element();
  },
  createElementNS() {
    return new Element();
  },
  createTextNode(value) {
    return { nodeType: 3, textContent: String(value) };
  },
};

const storage = new Map();
const localStorage = {
  getItem(key) {
    return storage.has(key) ? storage.get(key) : null;
  },
  setItem(key, value) {
    storage.set(key, String(value));
  },
  removeItem(key) {
    storage.delete(key);
  },
};

const location = { search: "", pathname: "/" };
const historyUrls = [];
const history = {
  replaceState(_state, _title, url) {
    historyUrls.push(url);
    const parsed = new URL(url, "http://localhost");
    location.pathname = parsed.pathname;
    location.search = parsed.search;
  },
};

const clipboardWrites = [];
const navigator = {
  clipboard: {
    async writeText(text) {
      clipboardWrites.push(String(text));
    },
  },
};
const windowListeners = {};
const context = {
  AbortController,
  Headers,
  TextDecoder,
  URL,
  URLSearchParams,
  console,
  crypto: require("node:crypto").webcrypto,
  document,
  localStorage,
  location,
  history,
  navigator,
  setInterval() {
    return 1;
  },
  clearInterval() {},
  setTimeout() {
    return 0;
  },
  window: null,
};
context.window = context;
context.addEventListener = (name, handler) => {
  if (!windowListeners[name]) windowListeners[name] = [];
  windowListeners[name].push(handler);
};
context.dispatchEvent = (name, event = {}) => {
  for (const handler of windowListeners[name] || []) handler(event);
};

const clone = (value) => JSON.parse(JSON.stringify(value));

const baseInventory = {
  schema_version: 1,
  generated_at: "2026-12-21T12:00:00Z",
  models_root: {
    path: "/mnt/ai/models",
    exists: true,
    writable: true,
    source: "configured",
  },
  folders: [
    {
      name: "checkpoints",
      path: "/mnt/ai/models/checkpoints",
      sources: ["configured"],
      authority: "verified_local",
      exists: true,
      writable: true,
      file_count: 3,
      truncated: false,
    },
    {
      name: "diffusion_models",
      path: "/srv/comfy/models/diffusion_models",
      sources: ["reported"],
      authority: "unknown",
      exists: null,
      writable: null,
      file_count: null,
      truncated: false,
    },
  ],
  profiles: [
    {
      id: "sdxl_photo",
      name: "SDXL (Juggernaut)",
      kind: "image",
      available: false,
      requires_models: ["checkpoints/juggernaut.safetensors"],
      missing_models: ["checkpoints/juggernaut.safetensors"],
    },
    {
      id: "sdxl_fast",
      name: "SDXL (Fast)",
      kind: "image",
      available: true,
      requires_models: ["checkpoints/sdxl.safetensors"],
      missing_models: [],
    },
  ],
  files: [
    {
      folder: "checkpoints",
      name: "foo.safetensors",
      relative_path: "checkpoints/foo.safetensors",
      path: "/mnt/ai/models/checkpoints/foo.safetensors",
      source: "configured",
      size_bytes: 123456,
      mtime: 1760000000,
      referenced_by: ["my_profile"],
      orphan: false,
      partial: false,
      broken_symlink: false,
    },
    {
      folder: "checkpoints",
      name: "download.part",
      relative_path: "checkpoints/download.part",
      path: "/mnt/ai/models/checkpoints/download.part",
      source: "configured",
      size_bytes: 100,
      mtime: 1760000000,
      referenced_by: [],
      orphan: true,
      partial: true,
      broken_symlink: false,
    },
  ],
  near_misses: [
    {
      expected: "checkpoints/juggernaut.safetensors",
      found: "diffusion_models/juggernaut.safetensors",
      reason: "wrong_folder",
      suggestion: "Move or symlink it to models/checkpoints/juggernaut.safetensors.",
    },
  ],
  warnings: [
    {
      code: "partial_file",
      message: "A partial download file is present.",
      path: "checkpoints/download.part",
    },
  ],
  operations: [
    {
      operation_id: "op-1",
      kind: "model",
      variant_id: "starter-image",
      state: "failed",
      action: "install",
      error_code: "DESTINATION_CONFLICT",
      error_message: "A different file already exists.",
    },
  ],
  limits: { max_files: 2000, max_folders: 32, max_entries: 10000, truncated: false },
};

const missingProfile = {
  id: "sdxl_photo",
  name: "SDXL (Juggernaut)",
  description: "Standard photoreal still profile",
  kind: "image",
  tier: "local",
  modes: ["local"],
  order: 2,
  available: false,
  requires_models: ["checkpoints/juggernaut.safetensors"],
  missing_models: ["checkpoints/juggernaut.safetensors"],
  fields: [],
  presets: {},
};
const readyProfile = {
  id: "sdxl_fast",
  name: "SDXL (Fast)",
  description: "",
  kind: "image",
  tier: "local",
  modes: ["local"],
  order: 1,
  available: true,
  requires_models: [],
  missing_models: [],
  fields: [],
  presets: {},
};

const mock = {
  inventory: clone(baseInventory),
  localProfiles: [missingProfile],
  paidProfiles: [],
  inventoryHandler: null,
  openHandler: null,
  detectHandler: null,
  previewHandler: null,
  addSourceHandler: null,
  rescanHandler: null,
  deleteHandler: null,
  cancelScanHandler: null,
  scanCanceled: false,
  fetchCalls: [],
  inventoryGets: 0,
  profileReloads: 0,
  modelOpens: [],
  chatPosts: 0,
  docsRequests: [],
  loras: [],
};

const jsonResponse = (data, status = 200) => ({
  status,
  ok: status >= 200 && status < 300,
  headers: { get: () => "application/json" },
  json: async () => data,
  text: async () => JSON.stringify(data),
});

const fetch = async (url, options = {}) => {
  const parsed = new URL(url, "http://localhost");
  const pathname = parsed.pathname;
  const method = (options.method || "GET").toUpperCase();
  const body = options.body ? JSON.parse(options.body) : null;
  mock.fetchCalls.push({ url, pathname, method, body });
  if (pathname === "/api/models/inventory") {
    mock.inventoryGets += 1;
    if (mock.inventoryHandler) {
      const response = mock.inventoryHandler(mock.inventoryGets, parsed);
      if (response) return response;
    }
    return jsonResponse(clone(mock.inventory));
  }
  if (pathname === "/api/models/detect" && method === "POST") {
    if (mock.detectHandler) {
      const response = mock.detectHandler(body || {});
      if (response) return response;
    }
    return jsonResponse({
      state: "ok",
      detail: null,
      candidates: [],
      skipped: [],
      checked_paths: [],
      reason: "no_candidates",
    });
  }
  if (pathname === "/api/models/sources/preview" && method === "POST") {
    if (mock.previewHandler) {
      const response = mock.previewHandler(body || {});
      if (response) return response;
    }
    return jsonResponse({
      path: body?.path || "/mnt/extra",
      mode: "read_only",
      origin: "manual",
      categories: {"checkpoints": `${body?.path || "/mnt/extra"}/checkpoints`},
      warnings: [],
    });
  }
  if (pathname === "/api/models/sources" && method === "POST") {
    if (mock.addSourceHandler) {
      const response = mock.addSourceHandler(body || {});
      if (response) return response;
    }
    const sourceId = `src-${mock.fetchCalls.length}`;
    const source = {
      id: sourceId,
      path: body?.path || "/mnt/extra",
      mode: "read_only",
      origin: body?.origin || "manual",
      read_only: true,
      categories: body?.categories || {},
      status: "ready",
      visibility: "visible",
      visible: true,
      visible_categories: Object.keys(body?.categories || {}),
      warnings: [],
    };
    return jsonResponse({
      source,
      sources: [source],
      scan: {
        scan_id: "scan-1",
        state: "complete",
        total_files: 0,
        scanned_entries: 0,
      },
    });
  }
  if (/^\/api\/models\/sources\/[^/]+\/rescan$/.test(pathname) && method === "POST") {
    if (mock.rescanHandler) {
      const response = mock.rescanHandler(pathname);
      if (response) return response;
    }
    return jsonResponse({
      scan: {
        scan_id: "scan-2",
        state: "running",
        total_files: 0,
        scanned_entries: 0,
      },
      sources: [],
    });
  }
  if (/^\/api\/models\/sources\/[^/]+$/.test(pathname) && method === "DELETE") {
    if (mock.deleteHandler) {
      const response = mock.deleteHandler(pathname);
      if (response) return response;
    }
    return jsonResponse({ removed: true });
  }
  if (/^\/api\/models\/scans\/[^/]+\/cancel$/.test(pathname) && method === "POST") {
    if (mock.cancelScanHandler) {
      const response = mock.cancelScanHandler(pathname);
      if (response) return response;
    }
    return jsonResponse({
      scan_id: "scan-1",
      state: "cancelled",
      total_files: 0,
      scanned_entries: 0,
    });
  }
  if (pathname === "/api/models") {
    return jsonResponse({
      hardware: {},
      runtime: { ready: true, blocked: false },
      llm: null,
      variants: [],
      recommended: [],
    });
  }
  if (url === "/api/models/open") {
    mock.modelOpens.push(body || {});
    if (mock.openHandler) return mock.openHandler(body || {});
    const root = mock.inventory.models_root.path;
    const folder = body && body.folder ? `${root}/${body.folder}` : null;
    return jsonResponse({
      opened: true,
      path: folder || root,
      requested_path: body && body.folder ? root : null,
    });
  }
  if (url === "/api/profiles/reload" && method === "POST") {
    mock.profileReloads += 1;
    return jsonResponse({ profiles: clone(mock.localProfiles) });
  }
  if (url === "/api/profiles?mode=local" || url === "/api/profiles?mode=paid") {
    return jsonResponse({
      profiles: clone(
        url.includes("paid") ? mock.paidProfiles : mock.localProfiles,
      ),
    });
  }
  if (/^\/api\/profiles\/[^/]+\/resolve$/.test(pathname) && method === "POST") {
    return jsonResponse({ params: {}, presets: {} });
  }
  if (pathname === "/api/loras") {
    return jsonResponse({ loras: clone(mock.loras) });
  }
  if (pathname === "/api/docs") {
    const doc = parsed.searchParams.get("doc") || "README.md";
    mock.docsRequests.push(doc);
    if (doc === "docs/guides/custom-models.md") {
      return jsonResponse({
        doc,
        readme: "# Custom models\n\nThree paths to add your own model files.",
        paths: { "Models root": mock.inventory.models_root.path },
      });
    }
    return jsonResponse({
      doc,
      readme: "# Kiyora\n\nThe handbook.",
      paths: {},
    });
  }
  if (pathname === "/api/chat/context") {
    return jsonResponse({ context: null });
  }
  if (url === "/api/chat/suggestions") {
    return jsonResponse({ suggestions: [] });
  }
  if (pathname === "/api/chat" && method === "POST") {
    mock.chatPosts += 1;
    return jsonResponse({ detail: "chat should not auto-send" }, 500);
  }
  throw new Error(`unexpected fetch ${url}`);
};
context.fetch = fetch;

vm.createContext(context);
vm.runInContext(
  fs.readFileSync(appPath, "utf8")
    + "\nglobalThis.customModelsHarness = "
    + "{state, bind, setSettingsTab, applyDeepLink, openChat, closeChat, "
    + "askKira, askKiraWithContext, buildAskKiraContext, "
    + "loadModelInventory, renderCustomModels, loadModels, loadProfiles, "
    + "renderProfileFields, reloadModelProfiles, openModelsFolder, "
    + "openModelGuide, renderModelOperations, customModelsRootPath, "
    + "detectModelSources, openModelSourceManual, closeModelSourceManual, "
    + "previewModelSource, saveModelSource, addDetectedModelSources, "
    + "rescanModelSource, removeModelSource, cancelModelScan};",
  context,
  { filename: appPath },
);
const harness = context.customModelsHarness;

// Give the simulated document the same initial hidden state as the template.
for (const selector of [
  "#chat-drawer",
  "#chat-scrim",
  "#settings-modal",
  "#docs-modal",
  "#workflow-import-modal",
  "#profile-warnings",
]) {
  bySelector(selector).classList.add("hidden");
}

const textOf = (node) => {
  if (!node) return "";
  if (typeof node === "string") return node;
  let text = node._text || "";
  for (const child of node.children || []) text += textOf(child);
  if (node.textContent && !node.children?.length && !node._text) {
    text += node.textContent;
  }
  if (node.childNodes) {
    for (const child of node.childNodes) text += textOf(child);
  }
  return text;
};

const findButtons = (node, label = null) => {
  const found = [];
  if (!node || typeof node === "string") return found;
  if (node.tagName === "button" || node.type === "button" || node.listeners?.click) {
    if (!label || textOf(node).trim() === label) found.push(node);
  }
  for (const child of node.children || []) {
    found.push(...findButtons(child, label));
  }
  return found;
};

const findButton = (node, label) => {
  const buttons = findButtons(node, label);
  assert.ok(
    buttons.length > 0,
    `expected button ${JSON.stringify(label)} in: ${textOf(node)}`,
  );
  return buttons[0];
};

const findById = (node, id) => {
  if (!node || typeof node === "string") return null;
  if (node.id === id) return node;
  for (const child of node.children || []) {
    const found = findById(child, id);
    if (found) return found;
  }
  return null;
};

const resetUi = () => {
  storage.clear();
  clipboardWrites.length = 0;
  mock.modelOpens.length = 0;
  mock.profileReloads = 0;
  mock.chatPosts = 0;
  mock.docsRequests.length = 0;
  mock.inventoryGets = 0;
  mock.inventoryHandler = null;
  mock.openHandler = null;
  mock.detectHandler = null;
  mock.previewHandler = null;
  mock.addSourceHandler = null;
  mock.rescanHandler = null;
  mock.deleteHandler = null;
  mock.cancelScanHandler = null;
  mock.fetchCalls.length = 0;
  mock.inventory = clone(baseInventory);
  mock.localProfiles = [clone(missingProfile)];
  mock.paidProfiles = [];
  mock.loras = [];
  mock.fetchCalls.length = 0;
  location.search = "";
  historyUrls.length = 0;
  for (const element of elements.values()) {
    element.listeners = {};
  }
  windowListeners.focus = [];
  bySelector("#toasts").replaceChildren();
  for (const selector of [
    "#chat-drawer",
    "#chat-scrim",
    "#settings-modal",
    "#docs-modal",
    "#workflow-import-modal",
  ]) {
    bySelector(selector).classList.add("hidden");
  }
  bySelector("#chat-input").value = "";
  harness.state.customModels.inventory = null;
  harness.state.customModels.error = "";
  harness.state.customModels.version = 0;
  harness.state.customModels.loading = false;
  harness.state.customModels.reloading = false;
  harness.state.customModels.status = "";
  harness.state.customModels.sources = [];
  harness.state.customModels.detectCandidates = [];
  harness.state.customModels.detectLoading = false;
  harness.state.customModels.detectReason = "";
  harness.state.customModels.detectDetail = "";
  harness.state.customModels.detectChecked = [];
  harness.state.customModels.manualOpen = false;
  harness.state.customModels.sourceBusy = false;
  harness.state.customModels.sourceError = "";
  harness.state.customModels.sourcePreview = null;
  harness.state.customModels.scanRunning = false;
  harness.state.customModels.scanPolling = false;
  bySelector("#models-source-path").value = "";
  bySelector("#models-source-category").value = "";
  bySelector("#models-source-confirm-slow").checked = false;
  bySelector("#models-source-slow-wrap").classList.add("hidden");
  bySelector("#models-source-manual-form").classList.add("hidden");
  bySelector("#models-detect-candidates").replaceChildren();
  harness.state.modelManager.operations.clear();
  harness.state.profiles = [];
  harness.state.allProfiles = [];
  harness.state.profileCache = { local: [], paid: [] };
  harness.state.fields = [];
  harness.state.expectedRefs = [];
  harness.state.presetPicks = {};
  harness.state.loraPicks = {};
  harness.state.loraReasons = {};
  harness.state.loras = [];
  harness.state.sizeManual = false;
  harness.state.activeRecipeId = null;
  harness.state.uploads = [];
  harness.state.mode = "local";
  harness.state.explicitMode = false;
  bySelector("#profile").value = "";
  bySelector("#advanced-fields").replaceChildren();
  bySelector("#presets-row").replaceChildren();
  bySelector("#lora-panel").replaceChildren();
  bySelector("#profile-warnings").replaceChildren();
};

const flush = async (turns = 8) => {
  for (let index = 0; index < turns; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
};

async function main() {
  resetUi();
  harness.bind();

  // --- Custom models card rendering, bounds and actions ---
  await harness.loadModelInventory();
  assert.equal(harness.state.customModels.inventory.models_root.path, "/mnt/ai/models");
  const cardText = [
    "#custom-models-root",
    "#custom-models-root-state",
    "#custom-models-root-meta",
    "#custom-models-folders",
    "#custom-models-warnings",
    "#custom-models-missing",
    "#custom-models-inventory",
    "#custom-models-near-misses",
    "#custom-models-operations",
  ].map((selector) => textOf(bySelector(selector))).join("\n");
  assert.match(cardText, /\/mnt\/ai\/models/);
  assert.match(cardText, /checkpoints/);
  assert.match(cardText, /verified local/);
  assert.match(cardText, /reported · unverified/);
  assert.match(cardText, /status unknown/);
  assert.match(cardText, /Reported by ComfyUI/);
  assert.match(cardText, /partial_file/);
  assert.match(cardText, /A partial download file is present\./);
  assert.match(cardText, /sdxl_photo/);
  assert.match(cardText, /checkpoints\/juggernaut\.safetensors/);
  assert.match(cardText, /checkpoints\/foo\.safetensors/);
  assert.match(cardText, /orphan/);
  assert.match(cardText, /partial/);
  assert.match(cardText, /wrong_folder/);
  assert.match(cardText, /Move or symlink it/);
  assert.match(cardText, /DESTINATION_CONFLICT/);
  assert.match(cardText, /A different file already exists\./);
  assert.equal(bySelector("#custom-models-root").textContent, "/mnt/ai/models");
  assert.equal(
    textOf(bySelector("#custom-models-root-state")),
    "exists · writable",
  );
  assert.match(textOf(bySelector("#custom-models-root-meta")), /configured/);
  assert.equal(
    bySelector("#custom-models-inventory").children.length,
    2,
  );

  await bySelector("#btn-custom-models-copy").click();
  assert.deepEqual(clipboardWrites, ["/mnt/ai/models"]);

  await bySelector("#btn-custom-models-open").click();
  assert.deepEqual(mock.modelOpens[0], {});
  assert.equal(
    mock.fetchCalls.filter(
      (call) => call.url === "/api/models/open" && call.method === "POST",
    ).length,
    1,
  );

  const inventoryGetsBeforeReload = mock.inventoryGets;
  await bySelector("#btn-custom-models-reload").click();
  assert.equal(mock.profileReloads, 1);
  assert.ok(mock.inventoryGets > inventoryGetsBeforeReload);
  assert.match(textOf(bySelector("#custom-models-status")), /Reloaded 1 profile/);

  await bySelector("#btn-custom-models-guide").click();
  assert.ok(mock.docsRequests.includes("docs/guides/custom-models.md"));
  assert.equal(bySelector("#docs-modal").classList.contains("hidden"), false);
  assert.ok(bySelector("#docs-guide").innerHTML.includes("Three paths"));
  bySelector("#docs-modal").classList.add("hidden");

  await bySelector("#btn-custom-models-import").click();
  assert.equal(
    bySelector("#workflow-import-modal").classList.contains("hidden"),
    false,
  );
  bySelector("#workflow-import-modal").classList.add("hidden");

  // --- Missing-model warning: structured warning and actions ---
  resetUi();
  harness.bind();
  harness.state.customModels.inventory = clone(baseInventory);
  harness.renderCustomModels();
  await harness.loadProfiles();
  assert.equal(bySelector("#profile").value, "sdxl_photo");
  const warning = bySelector("#profile-warnings");
  assert.equal(warning.classList.contains("hidden"), false);
  const warningText = textOf(warning);
  assert.match(warningText, /Missing models/);
  assert.match(warningText, /SDXL \(Juggernaut\)/);
  assert.match(warningText, /checkpoints\/juggernaut\.safetensors/);
  for (const label of [
    "Copy required filenames",
    "Open models folder",
    "Reload profiles",
    "Ask Kira",
  ]) {
    assert.ok(findButton(warning, label), `missing warning button ${label}`);
  }

  await findButton(warning, "Copy required filenames").click();
  assert.deepEqual(clipboardWrites, ["checkpoints/juggernaut.safetensors"]);

  await findButton(warning, "Open models folder").click();
  assert.deepEqual(mock.modelOpens[mock.modelOpens.length - 1], {});

  await findButton(warning, "Reload profiles").click();
  assert.equal(mock.profileReloads, 1);

  await findButton(warning, "Ask Kira").click();
  assert.equal(bySelector("#chat-drawer").classList.contains("hidden"), false);
  const missingAsk = bySelector("#chat-input").value;
  assert.match(missingAsk, /sdxl_photo/);
  assert.match(missingAsk, /checkpoints\/juggernaut\.safetensors/);
  assert.match(missingAsk, /\/mnt\/ai\/models/);
  assert.equal(mock.chatPosts, 0);
  assert.match(location.search, /chat=1/);
  assert.ok(location.search.includes("ask="));
  harness.closeChat();

  // Still keeps existing behavior when nothing is missing.
  mock.localProfiles = [readyProfile];
  await harness.loadProfiles();
  assert.equal(bySelector("#profile").value, "sdxl_fast");
  assert.equal(warning.classList.contains("hidden"), true);
  assert.equal(textOf(warning).includes("Missing models"), false);

  // --- Ask Kira deep link keeps other parameters and never auto-sends ---
  resetUi();
  harness.bind();
  bySelector("#chat-drawer").classList.add("hidden");
  location.search = "?mode=local&chat=1&ask=Where%20does%20the%20file%20go%3F";
  await harness.applyDeepLink();
  assert.equal(bySelector("#chat-drawer").classList.contains("hidden"), false);
  assert.equal(bySelector("#chat-scrim").classList.contains("hidden"), false);
  assert.equal(
    bySelector("#chat-input").value,
    "Where does the file go?",
  );
  assert.equal(mock.chatPosts, 0);
  assert.match(location.search, /chat=1/);
  assert.match(location.search, /ask=Where/);
  assert.match(location.search, /mode=local/);
  harness.closeChat();
  assert.equal(bySelector("#chat-drawer").classList.contains("hidden"), true);
  assert.doesNotMatch(location.search, /chat=1/);
  assert.doesNotMatch(location.search, /ask=/);
  assert.match(location.search, /mode=local/);

  // The shared helper is used outside deep links too, preserving the URL.
  resetUi();
  harness.bind();
  location.search = "?mode=local";
  const prefilled = harness.askKiraWithContext({
    profileId: "sdxl_photo",
    missingModels: ["checkpoints/juggernaut.safetensors"],
    modelsRoot: "/mnt/ai/models",
    question: "Why is this profile unavailable?",
  });
  assert.match(prefilled, /Profile: sdxl_photo/);
  assert.match(prefilled, /Missing models: checkpoints\/juggernaut\.safetensors/);
  assert.match(prefilled, /Models root: \/mnt\/ai\/models/);
  assert.equal(bySelector("#chat-input").value, prefilled);
  assert.equal(mock.chatPosts, 0);
  assert.match(location.search, /chat=1/);
  assert.match(location.search, /mode=local/);
  harness.closeChat();

  // --- Stale inventory responses cannot overwrite a newer refresh ---
  resetUi();
  harness.bind();
  let releaseOld = null;
  const oldInventory = clone(baseInventory);
  oldInventory.models_root.path = "/old/models";
  const newInventory = clone(baseInventory);
  newInventory.models_root.path = "/new/models";
  mock.inventoryHandler = (call) => {
    if (call === 1) {
      return new Promise((resolve) => {
        releaseOld = () => resolve(jsonResponse(oldInventory));
      });
    }
    return responseFrom(newInventory);
  };
  const oldRequest = harness.loadModelInventory();
  await new Promise((resolve) => setImmediate(resolve));
  const newRequest = harness.loadModelInventory();
  await newRequest;
  assert.equal(harness.state.customModels.inventory.models_root.path, "/new/models");
  assert.equal(bySelector("#custom-models-root").textContent, "/new/models");
  releaseOld();
  await oldRequest;
  assert.equal(harness.state.customModels.inventory.models_root.path, "/new/models");
  assert.equal(bySelector("#custom-models-root").textContent, "/new/models");
  assert.doesNotMatch(
    [
      "#custom-models-root",
      "#custom-models-root-meta",
      "#custom-models-folders",
    ].map((selector) => textOf(bySelector(selector))).join("\n"),
    /\/old\/models/,
  );

  // --- Focus and Settings -> Models refresh inventory/profiles ---
  resetUi();
  harness.bind();
  await harness.loadProfiles();
  const beforeSettings = mock.inventoryGets;
  harness.setSettingsTab("models");
  await flush();
  assert.ok(mock.inventoryGets > beforeSettings, "opening Models refreshes inventory");
  const beforeFocus = mock.inventoryGets;
  const beforeProfileGets = mock.fetchCalls.filter(
    (call) => call.url === "/api/profiles?mode=local",
  ).length;
  mock.inventory = clone(baseInventory);
  mock.inventory.models_root.path = "/refreshed/models";
  await Promise.all((windowListeners.focus || []).map((handler) => handler()));
  await flush();
  assert.ok(mock.inventoryGets > beforeFocus, "focus refreshes inventory");
  assert.ok(
    mock.fetchCalls.filter((call) => call.url === "/api/profiles?mode=local").length
      > beforeProfileGets,
    "focus refreshes profiles",
  );
  assert.equal(harness.state.customModels.inventory.models_root.path, "/refreshed/models");

  // --- Focus refresh preserves an unchanged Create draft ---
  resetUi();
  harness.bind();
  const draftProfile = {
    id: "sdxl_draft",
    name: "SDXL Draft",
    description: "",
    kind: "image",
    tier: "local",
    modes: ["local"],
    order: 1,
    available: true,
    requires_models: [],
    missing_models: [],
    supports_loras: true,
    fields: [
      { key: "width", label: "Width", type: "int", default: 1024 },
      { key: "height", label: "Height", type: "int", default: 1024 },
    ],
    defaults: { width: 1024, height: 1024 },
    presets: {
      aspect: {
        label: "Aspect",
        default: "square",
        options: [
          { value: "square", label: "1:1", params: { width: 1024, height: 1024 } },
          { value: "custom", label: "Custom", free: true },
        ],
      },
    },
  };
  mock.localProfiles = [clone(draftProfile)];
  mock.loras = [{
    id: "style",
    kind: "style",
    tags: [],
    installed: true,
    builtin: false,
    weight_default: 0.8,
    weight_range: [0, 1],
  }];
  await harness.loadProfiles();
  await flush();
  const widthInput = findById(bySelector("#advanced-fields"), "param-width");
  assert.ok(widthInput, "width input rendered");
  widthInput.value = "1280";
  widthInput.dispatch("input");
  const loraRow = bySelector("#lora-panel").children[0];
  const loraBox = loraRow?.children?.[0];
  assert.ok(loraBox, "lora checkbox rendered");
  loraBox.checked = true;
  loraBox.dispatch("change");
  assert.equal(harness.state.sizeManual, true);
  assert.equal(harness.state.presetPicks.aspect, "custom");
  assert.equal(harness.state.loraPicks.style.checked, true);
  mock.inventory = clone(baseInventory);
  mock.inventory.models_root.path = "/refreshed/models";
  await Promise.all((windowListeners.focus || []).map((handler) => handler()));
  await flush();
  assert.equal(harness.state.customModels.inventory.models_root.path, "/refreshed/models");
  assert.equal(harness.state.sizeManual, true);
  assert.equal(harness.state.presetPicks.aspect, "custom");
  assert.equal(harness.state.loraPicks.style.checked, true);
  assert.equal(harness.state.loraPicks.style.weight, 0.8);
  assert.equal(findById(bySelector("#advanced-fields"), "param-width"), widthInput);
  assert.equal(widthInput.value, "1280");
  const refreshedRow = bySelector("#lora-panel").children[0];
  assert.equal(refreshedRow.children[0].checked, true);

  // --- Model folders: auto-detect, manual fallback, preview, save, pagination ---
  resetUi();
  harness.bind();
  mock.detectHandler = () => jsonResponse({
    state: "unavailable",
    detail: "ConnectError",
    candidates: [],
    skipped: [],
    checked_paths: ["/opt/ComfyUI/models"],
    reason: "renderer_unavailable",
  });
  await harness.detectModelSources();
  assert.equal(harness.state.customModels.manualOpen, true);
  assert.equal(
    bySelector("#models-source-manual-form").classList.contains("hidden"),
    false,
  );
  assert.equal(document.activeElement, bySelector("#models-source-path"));
  assert.match(textOf(bySelector("#models-detect-status")), /could not be reached/i);
  assert.match(textOf(bySelector("#models-detect-status")), /ConnectError/);

  bySelector("#models-source-path").value = "/mnt/extra";
  bySelector("#models-source-category").value = "checkpoints";
  mock.previewHandler = () => jsonResponse({
    detail: {
      code: "SLOW_MOUNT_CONFIRM_REQUIRED",
      message: "Confirm before reading this slow mount.",
    },
  }, 409);
  await harness.previewModelSource();
  assert.match(textOf(bySelector("#models-source-error")), /slow mount/i);
  assert.equal(
    bySelector("#models-source-slow-wrap").classList.contains("hidden"),
    false,
  );
  bySelector("#models-source-confirm-slow").checked = true;
  mock.previewHandler = () => jsonResponse({
    path: "/mnt/extra",
    mode: "read_only",
    origin: "manual",
    categories: {checkpoints: "/mnt/extra"},
    warnings: [{code: "slow_mount", message: "slow"}],
  });
  await harness.previewModelSource();
  assert.match(textOf(bySelector("#models-source-preview")), /Read-only source: \/mnt\/extra/);
  assert.match(textOf(bySelector("#models-source-preview")), /checkpoints/);
  assert.deepEqual(
    mock.fetchCalls.filter((call) => call.pathname === "/api/models/sources/preview").at(-1).body,
    {
      path: "/mnt/extra",
      category: "checkpoints",
      confirm_slow_mount: true,
    },
  );

  let savedPayload = null;
  mock.addSourceHandler = (payload) => {
    savedPayload = payload;
    const source = {
      id: "src-manual",
      path: payload.path,
      mode: "read_only",
      origin: "manual",
      read_only: true,
      categories: {checkpoints: payload.path},
      status: "ready",
      visibility: "visible",
      visible: true,
      visible_categories: ["checkpoints"],
      warnings: [],
    };
    return jsonResponse({
      source,
      sources: [source],
      scan: {scan_id: "scan-manual", state: "complete", total_files: 0, scanned_entries: 0},
    });
  };
  await harness.saveModelSource();
  assert.deepEqual(savedPayload, {
    path: "/mnt/extra",
    category: "checkpoints",
    confirm_slow_mount: true,
  });
  assert.equal(harness.state.customModels.manualOpen, false);
  assert.match(textOf(bySelector("#toasts")), /read-only/i);
  assert.ok(
    mock.fetchCalls.some(
      (call) => call.pathname === "/api/models/inventory"
        && call.url.includes("full=1"),
    ),
  );

  // Auto-detect success: candidate rendered, selected and added as detected.
  resetUi();
  harness.bind();
  mock.detectHandler = () => jsonResponse({
    state: "ok",
    detail: null,
    candidates: [{
      path: "/mnt/ai/ComfyUI/models",
      origin: "ComfyUI runtime",
      status: "available",
      reason: null,
      message: null,
      categories: {
        checkpoints: "/mnt/ai/ComfyUI/models/checkpoints",
        vae: "/mnt/ai/ComfyUI/models/vae",
      },
      warnings: [],
      usable: true,
    }],
    skipped: [],
    checked_paths: [],
    reason: null,
  });
  await harness.detectModelSources();
  const candidateBox = bySelector("#models-detect-candidates");
  assert.match(textOf(candidateBox), /\/mnt\/ai\/ComfyUI\/models/);
  assert.match(textOf(candidateBox), /ComfyUI runtime/);
  assert.match(textOf(candidateBox), /checkpoints/);
  const addSelected = findButton(candidateBox, "Add selected");
  await addSelected.click();
  const addedCall = mock.fetchCalls.find(
    (call) => call.pathname === "/api/models/sources" && call.method === "POST",
  );
  assert.equal(addedCall.body.origin, "detected");
  assert.deepEqual(addedCall.body.categories, {
    checkpoints: "/mnt/ai/ComfyUI/models/checkpoints",
    vae: "/mnt/ai/ComfyUI/models/vae",
  });

  // Source rows expose read-only, visibility and action controls.
  resetUi();
  harness.bind();
  harness.state.customModels.sources = [{
    id: "src-1",
    path: "/data/old-models",
    mode: "read_only",
    origin: "manual",
    categories: {checkpoints: "/data/old-models/checkpoints"},
    status: "ready",
    visibility: "not_visible",
    visible: false,
    visible_categories: [],
    warnings: [],
  }];
  harness.renderCustomModels();
  const sourceList = bySelector("#models-source-list");
  assert.match(textOf(sourceList), /\/data\/old-models/);
  assert.match(textOf(sourceList), /read-only/);
  assert.match(textOf(sourceList), /not visible to ComfyUI/);
  for (const label of ["Open", "Rescan", "Remove"]) {
    assert.ok(findButton(sourceList, label), `source button ${label}`);
  }
  mock.deleteHandler = () => jsonResponse({ removed: true });
  await harness.removeModelSource("src-1");
  assert.ok(
    mock.fetchCalls.some(
      (call) => call.method === "DELETE"
        && call.pathname === "/api/models/sources/src-1",
    ),
  );

  // Full pagination follows every page and renders the complete list.
  resetUi();
  harness.bind();
  mock.inventoryHandler = (_gets, parsed) => {
    const cursor = parsed.searchParams.get("cursor");
    if (!cursor) {
      return jsonResponse({
        ...clone(baseInventory),
        full_listing: true,
        files: [clone(baseInventory.files[0])],
        pagination: {
          next_cursor: "1",
          complete: false,
          total_files: 2,
          full_listing: true,
        },
        scan: {scan_id: "scan-page", state: "complete", total_files: 2},
      });
    }
    return jsonResponse({
      ...clone(baseInventory),
      full_listing: true,
      files: [clone(baseInventory.files[1])],
      pagination: {
        next_cursor: null,
        complete: true,
        total_files: 2,
        full_listing: true,
      },
      scan: {scan_id: "scan-page", state: "complete", total_files: 2},
    });
  };
  const paged = await harness.loadModelInventory();
  assert.equal(paged.files.length, 2);
  assert.equal(bySelector("#custom-models-inventory").children.length, 2);
  assert.match(textOf(bySelector("#models-inventory-pager")), /Showing all 2 files/);
  assert.equal(mock.inventoryGets, 2);

  // Running scan status exposes cancel.
  harness.state.customModels.inventory = {
    ...clone(baseInventory),
    full_listing: true,
    files: [],
    scan: {scan_id: "scan-running", state: "running", scanned_entries: 12},
  };
  harness.state.customModels.scanRunning = true;
  harness.renderCustomModels();
  assert.match(textOf(bySelector("#models-source-scan-status")), /Scanning model folders/);
  assert.equal(
    bySelector("#btn-models-scan-cancel").classList.contains("hidden"),
    false,
  );
  await harness.cancelModelScan();
  assert.match(textOf(bySelector("#models-source-scan-status")), /cancelled/i);
  assert.ok(
    mock.fetchCalls.some(
      (call) => call.pathname === "/api/models/scans/scan-running/cancel"
        && call.method === "POST",
    ),
  );

  // --- Failed model-operation cards offer Ask Kira with error context ---
  resetUi();
  harness.bind();
  harness.state.customModels.inventory = clone(baseInventory);
  harness.state.modelManager.operations.set("op-failed", {
    operation_id: "op-failed",
    kind: "model",
    variant_id: "starter-image",
    action: "install",
    state: "failed",
    error: {
      code: "DESTINATION_CONFLICT",
      message: "A different file already exists.",
    },
    allowed_actions: ["retry"],
  });
  harness.renderModelOperations();
  const operationCard = bySelector("#model-operation-list").children[0];
  assert.deepEqual(
    operationCard.children[2].children.map((button) => textOf(button)),
    ["Retry", "Repair", "Refresh status"],
  );
  const operationAsk = findButton(operationCard, "Ask Kira");
  await operationAsk.click();
  const operationPrefill = bySelector("#chat-input").value;
  assert.match(operationPrefill, /starter-image/);
  assert.match(operationPrefill, /DESTINATION_CONFLICT/);
  assert.match(operationPrefill, /A different file already exists\./);
  assert.match(operationPrefill, /\/mnt\/ai\/models/);
  assert.equal(mock.chatPosts, 0);
  assert.ok(location.search.includes("chat=1"));
  harness.closeChat();

  // Inventory operation rows also offer Ask Kira.
  harness.state.customModels.inventory.operations[0].operation_id = "op-inventory";
  harness.renderCustomModels();
  const inventoryOps = bySelector("#custom-models-operations");
  const inventoryAsk = findButton(inventoryOps, "Ask Kira");
  await inventoryAsk.click();
  const inventoryPrefill = bySelector("#chat-input").value;
  assert.match(inventoryPrefill, /op-inventory/);
  assert.match(inventoryPrefill, /starter-image/);
  assert.match(inventoryPrefill, /DESTINATION_CONFLICT/);
  assert.match(inventoryPrefill, /\/mnt\/ai\/models/);
  assert.equal(mock.chatPosts, 0);

  // Missing models root error is surfaced without crashing.
  resetUi();
  harness.bind();
  mock.openHandler = () => jsonResponse({
    detail: {
      code: "MODELS_ROOT_MISSING",
      message: "The models root does not exist.",
      path: "/mnt/ai/models",
    },
  }, 409);
  await harness.openModelsFolder();
  assert.match(textOf(bySelector("#toasts")), /models root does not exist/i);

  process.stdout.write("custom models harness passed\n");
}

function responseFrom(data) {
  return Promise.resolve(jsonResponse(clone(data)));
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
