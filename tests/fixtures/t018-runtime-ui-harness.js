"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const appPath = path.resolve(process.argv[2]);
const studioPath = path.resolve(process.argv[3]);

class Element {
  constructor(id = "") {
    this.id = id;
    this.value = "";
    this.textContent = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.open = false;
    this.dataset = {};
    this.listeners = {};
    this.style = {
      setProperty(name, value) {
        this[name] = value;
      },
    };
    this.children = [];
    this.parent = null;
    this._classes = new Set();
    this._innerHTML = "";
    this.classList = {
      add: (...names) => names.forEach((name) => this._classes.add(name)),
      remove: (...names) => names.forEach((name) => this._classes.delete(name)),
      toggle: (name, force) => {
        const next = force ?? !this._classes.has(name);
        if (next) this._classes.add(name);
        else this._classes.delete(name);
        return next;
      },
      contains: (name) => this._classes.has(name),
    };
  }
  set className(value) {
    this._classes = new Set(String(value || "").split(/\s+/).filter(Boolean));
  }
  get className() {
    return Array.from(this._classes).join(" ");
  }
  set innerHTML(value) {
    this._innerHTML = String(value || "");
    this.children = [];
  }
  get innerHTML() {
    return this._innerHTML;
  }
  get options() {
    return this.children;
  }
  append(...children) {
    for (const child of children) {
      this.children.push(child);
      if (child && typeof child === "object") child.parent = this;
    }
  }
  appendChild(child) {
    this.append(child);
    return child;
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
  }
  addEventListener(name, handler) {
    this.listeners[name] = handler;
  }
  removeEventListener() {}
  setAttribute(name, value) {
    if (name === "class") this.className = value;
    else this[name] = value;
  }
  getAttribute(name) {
    return this[name] ?? null;
  }
  removeAttribute(name) {
    delete this[name];
  }
  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter((child) => child !== this);
    this.parent = null;
  }
  focus() {
    document.activeElement = this;
  }
  contains(target) {
    let node = target;
    while (node) {
      if (node === this) return true;
      node = node.parent;
    }
    return false;
  }
  closest(selector) {
    let node = this;
    while (node) {
      if (
        selector.includes(".hidden")
        && node.classList.contains("hidden")
      ) return node;
      if (selector.includes("[hidden]") && node.hidden) return node;
      node = node.parent;
    }
    return null;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  querySelectorAll() {
    const selectors = String(arguments[0] || "")
      .split(",")
      .map((part) => part.trim());
    const matches = (node) => selectors.some((selector) => {
      if (selector.startsWith(".")) return node.classList.contains(selector.slice(1));
      return node.tagName === selector || node.id === selector.replace(/^#/, "");
    });
    const found = [];
    const visit = (node) => {
      for (const child of node.children || []) {
        if (matches(child)) found.push(child);
        visit(child);
      }
    };
    visit(this);
    return found;
  }
  getClientRects() {
    return [{}];
  }
}

const elements = new Map();
const bySelector = (selector) => {
  if (!elements.has(selector)) elements.set(selector, new Element(selector));
  return elements.get(selector);
};
const document = {
  body: new Element("body"),
  activeElement: null,
  addEventListener() {},
  querySelector: bySelector,
  querySelectorAll(selector) {
    if (selector === "[data-resource-grid]") {
      return [
        bySelector("#metrics-resources"),
        bySelector("#metrics-panel-resources"),
      ];
    }
    return [];
  },
  getElementById(id) {
    return bySelector("#" + id);
  },
  createElement(tag) {
    const element = new Element(tag);
    element.tagName = tag;
    return element;
  },
  createElementNS() {
    return new Element();
  },
  createTextNode(value) {
    return { textContent: String(value) };
  },
  contains(node) {
    return Boolean(node);
  },
};
const localStorage = {
  getItem() { return null; },
  setItem() {},
  removeItem() {},
};
const eventSources = [];
class EventSource {
  constructor(url) {
    this.url = url;
    this.closed = false;
    eventSources.push(this);
  }
  close() {
    this.closed = true;
  }
}
const jsonResponse = (data, status = 200) => ({
  status,
  ok: status >= 200 && status < 300,
  headers: { get: () => "application/json" },
  json: async () => data,
  text: async () => JSON.stringify(data),
});
const requests = [];
let workflowFailure = false;
let workflowDeferred = false;
let resolveWorkflow;
let workflowStringDetail = false;
let batchDeferred = false;
let batchPartialMode = false;
let draftMode = "partial";
let resolveDraft;
let resolveBatch;
let recoveryDeferred = false;
let resolveRecovery;
let cancelDeferred = false;
let resolveCancel;
let editDeferred = false;
let resolveEdit;
let resolveBundle;
const lookups = {};
const fetch = async (url, options = {}) => {
  requests.push({ url, options });
  if (url === "/api/workflows/import") {
    if (workflowFailure) {
      return jsonResponse({
        detail: workflowStringDetail
          ? "Configured renderer node definitions are unavailable."
          : {
              code: "COMFY_NODE_INFO_UNAVAILABLE",
              message: "Configured renderer node definitions are unavailable.",
            },
      }, 503);
    }
    const response = jsonResponse({
      format: "api",
      graph: { "1": { class_type: "CheckpointLoaderSimple" } },
      inputs: [{ id: "1:image", node_id: "1", name: "image", kind: "image" }],
      node_count: 1,
      nodes: ["CheckpointLoaderSimple"],
      diagnostics: [{
        code: "NODE_WIDGET_VALUE_UNSUPPORTED",
        severity: "warning",
        node_id: "1",
        message: "Choose a renderer-compatible sampler value.",
      }],
      candidate: {
        profile: {
          id: "reviewed-import",
          name: "Reviewed import",
        },
        workflow: { "1": { class_type: "CheckpointLoaderSimple" } },
        validation: {
          blocked: false,
          blockers: [],
          models: {
            references: [{
              node_id: "1",
              input: "ckpt_name",
              kind: "checkpoint",
              value: "model.safetensors",
              resolution: "path",
              requirement: "checkpoints/model.safetensors",
            }],
          },
        },
        enabled: false,
        executable: false,
        install_requested: false,
      },
    });
    if (workflowDeferred) {
      return new Promise((resolve) => {
        resolveWorkflow = () => resolve(response);
      });
    }
    return response;
  }
  if (url.endsWith("/runtime/recovery")) {
    const response = jsonResponse({
      recovery_started: true,
      job: {
        id: "job-recovery",
        status: "cancelled",
        profile: "sdxl_fast",
        outputs: [],
        cancellation: {
          state: "recovering",
          recovering: true,
          confirmed: false,
          can_retry: false,
          attempts: 2,
        },
      },
    });
    if (recoveryDeferred) {
      return new Promise((resolve) => {
        resolveRecovery = () => resolve(response);
      });
    }
    return response;
  }
  if (url.endsWith("/cancel")) {
    const response = jsonResponse({
      id: url.split("/").slice(-2, -1)[0],
      status: "cancelled",
      profile: "sdxl_fast",
      outputs: [],
      cancellation: {
        state: "recovering",
        recovering: true,
        confirmed: false,
        can_retry: false,
      },
    });
    if (cancelDeferred) {
      return new Promise((resolve) => {
        resolveCancel = () => resolve(response);
      });
    }
    return response;
  }
  if (url.endsWith("/api/studio/projects/draft-a/draft")) {
    const response = draftMode === "partial"
      ? jsonResponse({
          detail: "Renderer lost (1 of 2 takes queued; the draft item and its queued takes stay on the board)",
          partial: true, item: { id: "a-item" }, jobs: [{ id: "a-job" }], remaining: 1,
        }, 502)
      : jsonResponse({ item: { id: "a-item" }, jobs: [{ id: "a-job" }, { id: "a-job-2" }] });
    return new Promise((resolve) => {
      resolveDraft = () => resolve(response);
    });
  }
  if (url.endsWith("/api/studio/projects/project-1/run-pending")) {
    return jsonResponse({ jobs: [{ id: "resumed", status: "queued" }], project: {} });
  }
  if (url.endsWith("/api/studio/projects/project-1/batch")) {
    if (batchPartialMode) {
      return jsonResponse({
        detail: "Renderer is no longer ready (1 of 2 queued; the items stay on the board)",
        partial: true,
        items: [{ id: "item-1", pending: false }, { id: "item-2", pending: true }],
        jobs: [{ id: "batch-job-1", status: "queued" }],
        options: { profile: "flux3_klein", params: { seed: 7 } },
        project: { id: "project-1", items: [] },
      }, 400);
    }
    const response = jsonResponse({
      items: [{ id: "item-1" }],
      jobs: [{
        id: "batch-job-1",
        status: "queued",
        progress_pct: null,
      }],
      project: { id: "project-1", items: [] },
    });
    if (batchDeferred) {
      return new Promise((resolve) => {
        resolveBatch = () => resolve(response);
      });
    }
    return response;
  }
  if (url.endsWith("/api/studio/projects/edit-a/batch-edit")) {
    const response = jsonResponse({ items: [{ id: "edit-item" }], jobs: [], project: {} });
    if (editDeferred) {
      return new Promise((resolve) => {
        resolveEdit = () => resolve(response);
      });
    }
    return response;
  }
  if (url.endsWith("/api/studio/projects/proj-a/import-bundle")) {
    const response = jsonResponse({
      counts: { assets: 1, pins: 0, look: 0, skipped: 0 },
      project: { id: "proj-a", items: [] },
    });
    return new Promise((resolve) => {
      resolveBundle = () => resolve(response);
    });
  }
  if (url.startsWith("/api/studio/projects/lookup-")) {
    return new Promise((resolve) => {
      lookups[url] = () => resolve(
        url.endsWith("fail")
          ? jsonResponse({ detail: "lookup A failed" }, 500)
          : jsonResponse({
              id: "lookup-ok",
              assets: [{ id: "asset-1", name: "Lantern", role: "prop" }],
              pins: [],
              settings: {},
            }),
      );
    });
  }
  if (url.includes("/neighbors")) {
    return jsonResponse({ newer: null, older: null, position: 0, total: 0 });
  }
  if (url === "/api/jobs/deep-recovery") {
    return jsonResponse({
      id: "deep-recovery",
      status: "cancelled",
      profile: "sdxl_fast",
      mode: "local",
      outputs: [],
      cancellation: {
        state: "recovering",
        recovering: true,
        confirmed: false,
        can_retry: false,
      },
    });
  }
  throw new Error(`unexpected fetch ${url}`);
};

const context = {
  AbortController,
  EventSource,
  Headers,
  FormData,
  TextDecoder,
  URL,
  URLSearchParams,
  clearInterval() {},
  console,
  crypto: require("node:crypto").webcrypto,
  document,
  fetch,
  localStorage,
  navigator: {},
  location: { search: "", pathname: "/" },
  history: { replaceState() {} },
  setInterval() {},
  setTimeout(callback) {
    callback();
    return 1;
  },
  window: null,
};
context.window = context;
context.globalThis = context;
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(appPath, "utf8")
    + "\n"
    + fs.readFileSync(studioPath, "utf8")
    + `
const t018RealRenderJob = renderJob;
const t018RealUpdateResultNav = updateResultNav;
renderJobDetails = () => {};
ensureRevise = () => {};
updateReviseButton = () => {};
updateResultNav = () => {};
renderKiyoraStatus = () => {};
refreshResources = async () => {};
loadHistory = async () => {};
loadMetrics = async () => {};
refreshPaidStatus = async () => {};
refreshStudioProject = async () => {};
toast = () => {};
renderJob = (job) => { globalThis.__watchedJob = job; state.currentJob = job; };
globalThis.t018UiHarness = {
  state,
  realRenderJob: t018RealRenderJob,
  realUpdateResultNav: t018RealUpdateResultNav,
  renderResources,
  watchJob,
  openHistoryJob,
  applyDeepLink,
  retryRuntimeRecovery,
  cancelJob,
  openWorkflowImport,
  closeWorkflowImport,
  reviewWorkflowImport,
  loadWorkflowImportFile,
  handleWorkflowImportKeyboard,
  workflowImportFocusedControls,
  stopWatching,
  STUDIO,
  batchStudioItems,
  renderStudioBatchProgress,
  syncStudioBatchControls,
  submitStudioBatchEdit,
  studioResumeItems,
  draftStudioTakes,
  runStudioPending,
  importStudioBundle,
  loadStudioTransferSource,
  studioEditSources,
  setStudioEditSources,
  populateChatModels,
  selectChatModel,
  closeChat,
  chatCaution,
  compactChat,
};`,
  context,
  { filename: appPath },
);

const harness = context.t018UiHarness;
const text = (node) => [
  node?.textContent || "",
  ...((node?.children || []).map(text)),
].join(" ");
const tooltips = (node) => [
  ...(node?.dataset?.tooltip ? [node.dataset.tooltip] : []),
  ...((node?.children || []).flatMap(tooltips)),
].join(" | ");
const jobBase = () => ({
  id: "job-preview",
  status: "running",
  profile: "sdxl_fast",
  prompt: "preview prompt",
  negative: "",
  params: {},
  outputs: [],
  inputs: [],
  loras: [],
  backend: "local",
  mode: "local",
  metrics: {},
  runtime: {},
  cancellation: null,
  preview: null,
  progress_value: 1,
  progress_max: 10,
});

async function main() {
  bySelector("#metrics-resources");
  bySelector("#metrics-panel-resources");
  bySelector("#progress-resources");
  harness.renderResources({
    gpu: null,
    ram: {},
    sampled_at: Date.now() / 1000,
  });
  assert.match(tooltips(bySelector("#metrics-resources")), /Unavailable/);
  assert.match(tooltips(bySelector("#metrics-panel-resources")), /Unavailable/);
  assert.match(tooltips(bySelector("#progress-resources")), /VRAM unavailable/);
  assert.doesNotMatch(text(bySelector("#metrics-resources")), /Unavailable/);
  assert.doesNotMatch(text(bySelector("#metrics-resources")), /0\.0 GB/);
  assert.equal(
    text(bySelector("#metrics-panel-resources")),
    text(bySelector("#metrics-resources")),
  );

  harness.renderResources({
    gpu: {
      name: "Fixture GPU",
      util_pct: null,
      vram_used_mb: 0,
      vram_total_mb: 8192,
    },
    ram: { used_mb: 0, total_mb: 16384, used_pct: 0 },
    sampled_at: null,
  });
  assert.match(text(bySelector("#metrics-resources")), /available/);
  assert.match(text(bySelector("#metrics-panel-resources")), /available/);
  assert.doesNotMatch(text(bySelector("#metrics-resources")), /null%/);
  assert.doesNotMatch(text(bySelector("#progress-resources")), /stale \d+s/);
  assert.match(text(bySelector("#progress-resources")), /VRAM 0\.0 GB/);
  assert.equal(
    bySelector("#metrics-resources").children[0].children[1]
      .children[0].style.width,
    "",
  );

  harness.renderResources({
    gpu: {
      name: "Fixture GPU",
      util_pct: 50,
      vram_used_mb: 2048,
      vram_total_mb: 8192,
    },
    ram: { used_mb: 4096, total_mb: 16384, used_pct: 25 },
    sampled_at: Date.now() / 1000 - 30,
  });
  assert.match(tooltips(bySelector("#metrics-resources")), /stale · sampled 30s ago/);
  assert.match(tooltips(bySelector("#metrics-panel-resources")), /stale · sampled 30s ago/);
  assert.match(tooltips(bySelector("#progress-resources")), /stale · sampled 30s ago/);
  assert.doesNotMatch(text(bySelector("#metrics-resources")), /stale/i);

  const meters = () => bySelector("#metrics-resources").children;
  const tips = (selector) => tooltips(bySelector(selector)).split(" | ").filter(Boolean);
  harness.renderResources({
    gpu: {
      name: "Fixture GPU",
      util_pct: 40,
      vram_used_mb: 8110,
      vram_total_mb: 8192,
      temp_c: 60,
    },
    ram: { used_mb: 4096, total_mb: 16384, used_pct: 25 },
    sampled_at: Date.now() / 1000,
  });
  assert.deepEqual(
    [...meters()].map((meter) => meter.className),
    ["resource live", "resource live hot", "resource live"],
  );
  assert.match(text(meters()[1]), /VRAM .*7\.9 \/ 8\.0 GB/);
  assert.deepEqual(
    tips("#metrics-resources"),
    ["VRAM: nearly full · 7.9 GB of 8.0 GB used"],
  );
  assert.equal(meters()[1]["aria-label"], "VRAM");
  assert.match(meters()[0]["aria-label"], /^GPU: 40% utilization/);

  const gpuSample = (util_pct, temp_c, vram_used_mb = 8110) => ({
    gpu: { name: "Fixture GPU", util_pct, vram_used_mb, vram_total_mb: 8192, temp_c },
    ram: { used_mb: 4096, total_mb: 16384, used_pct: 25 },
    sampled_at: Date.now() / 1000,
  });
  const vramTip = meters()[1].querySelector(".hover-tip");
  vramTip.focus();
  harness.renderResources(gpuSample(40, 60, 8150));
  assert.equal(meters()[1].querySelector(".hover-tip"), vramTip);
  assert.equal(document.activeElement, vramTip);
  assert.match(vramTip["aria-label"], /8\.0 GB of 8\.0 GB/);
  const panelMeters = bySelector("#metrics-panel-resources").children;
  const panelVramTip = panelMeters[1].querySelector(".hover-tip");
  panelVramTip.focus();
  harness.renderResources(gpuSample(40, 70, 8160));
  assert.equal(
    bySelector("#metrics-panel-resources").children[1].querySelector(".hover-tip"),
    panelVramTip,
  );
  assert.equal(document.activeElement, panelVramTip);
  assert.match(panelVramTip["aria-label"], /8\.0 GB of 8\.0 GB/);

  harness.renderResources({
    gpu: null,
    gpu_status: "absent",
    ram: { used_mb: 4096, total_mb: 16384, used_pct: 25 },
    sampled_at: Date.now() / 1000,
  });
  assert.equal(meters().length, 2);
  assert.match(text(meters()[0]), /not available/);
  assert.deepEqual(tips("#metrics-resources"), []);
  assert.deepEqual(tips("#progress-resources"), []);

  bySelector("#result-count");
  harness.state.historyTotal = 0;
  harness.realUpdateResultNav();
  assert.equal(bySelector("#result-count").textContent, "0 / 0");

  bySelector("#result-media");
  bySelector("#result-empty");
  bySelector("#result-actions");
  bySelector("#result-error");
  const previewJob = jobBase();
  previewJob.preview = {
    url: "/media/outputs/job-preview/preview.png",
    kind: "image",
  };
  harness.realRenderJob(previewJob);
  assert.match(text(bySelector("#result-media")), /Live preview/);
  const previewNode = bySelector("#result-media").children[0].children[0];
  assert.equal(
    previewNode.src,
    "/media/outputs/job-preview/preview.png",
  );
  harness.realRenderJob({
    ...previewJob,
    elapsed_ms: 250,
  });
  assert.equal(
    bySelector("#result-media").children[0].children[0],
    previewNode,
  );
  harness.realRenderJob({
    ...previewJob,
    preview: null,
  });
  assert.equal(bySelector("#result-media").children.length, 0);

  const recovering = {
    ...jobBase(),
    id: "job-recovery",
    status: "cancelled",
    cancellation: {
      state: "recovering",
      recovering: true,
      confirmed: false,
      can_retry: false,
      attempts: 3,
      reason: "Still owned.",
    },
  };
  harness.realRenderJob(recovering);
  assert.equal(
    bySelector("#job-recovery-notice").classList.contains("hidden"),
    false,
  );
  assert.match(bySelector("#progress-label").textContent, /confirming/);
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").classList.contains("hidden"),
    true,
  );

  const retryable = {
    ...recovering,
    cancellation: {
      ...recovering.cancellation,
      state: "unconfirmed",
      recovering: false,
      can_retry: true,
    },
  };
  harness.realRenderJob(retryable);
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").classList.contains("hidden"),
    false,
  );
  await harness.retryRuntimeRecovery();
  assert.equal(
    requests.some((request) => request.url.endsWith(
      "/api/jobs/job-recovery/runtime/recovery",
    )),
    true,
  );

  const watchedRecovering = { ...recovering, id: "job-watch" };
  harness.state.currentJob = watchedRecovering;
  harness.watchJob("job-watch");
  const source = eventSources[eventSources.length - 1];
  source.onmessage({ data: JSON.stringify(watchedRecovering) });
  assert.equal(source.closed, false);
  source.onmessage({
    data: JSON.stringify({
      ...watchedRecovering,
      cancellation: {
        state: "confirmed",
        recovering: false,
        confirmed: true,
        can_retry: false,
      },
    }),
  });
  assert.equal(source.closed, true);

  const historyRecovering = { ...recovering, id: "history-recovery" };
  harness.openHistoryJob(historyRecovering);
  const historySource = eventSources[eventSources.length - 1];
  assert.match(historySource.url, /history-recovery/);
  historySource.onmessage({
    data: JSON.stringify({
      ...historyRecovering,
      cancellation: {
        state: "confirmed",
        recovering: false,
        confirmed: true,
        can_retry: false,
      },
    }),
  });
  assert.equal(historySource.closed, true);

  harness.openHistoryJob({
    ...historyRecovering,
    id: "history-no-owner",
    cancellation: {
      state: "unconfirmed",
      recovering: false,
      confirmed: false,
      can_retry: false,
    },
  });
  assert.equal(harness.state.eventSource, null);

  context.location.search = "?job=deep-recovery";
  await harness.applyDeepLink();
  const deepSource = eventSources[eventSources.length - 1];
  assert.match(deepSource.url, /deep-recovery/);
  context.location.search = "";

  harness.state.currentJob = { id: "obsolete" };
  harness.watchJob("obsolete");
  const obsolete = eventSources[eventSources.length - 1];
  harness.state.currentJob = { id: "new-selection" };
  context.__watchedJob = null;
  obsolete.onmessage({
    data: JSON.stringify({ ...jobBase(), id: "obsolete", status: "succeeded" }),
  });
  assert.equal(context.__watchedJob, null);
  assert.equal(harness.state.currentJob.id, "new-selection");
  obsolete.onmessage({
    data: JSON.stringify({
      ...jobBase(),
      id: "obsolete",
      status: "cancelled",
      cancellation: {
        state: "confirmed",
        recovering: false,
        confirmed: true,
        can_retry: false,
      },
    }),
  });
  assert.equal(harness.state.currentJob.id, "new-selection");
  harness.stopWatching();

  harness.STUDIO.project = { id: "project-1", items: [] };
  bySelector("#studio-batch-prompts").value = "Batch prompt";
  await harness.batchStudioItems(true);
  harness.renderStudioBatchProgress();
  assert.match(
    bySelector("#studio-batch-progress-label").textContent,
    /1 queued/,
  );
  harness.STUDIO.project.items = [{
    id: "item-1",
    jobs: [{
      id: "batch-job-1",
      status: "running",
      progress_pct: 40,
    }],
  }];
  harness.renderStudioBatchProgress();
  assert.match(
    bySelector("#studio-batch-progress-label").textContent,
    /40% · 1 running/,
  );

  harness.STUDIO.project = { id: "project-2", items: [] };
  harness.renderStudioBatchProgress();
  assert.equal(
    bySelector("#studio-batch-progress").classList.contains("hidden"),
    true,
  );

  harness.STUDIO.project = { id: "project-1", items: [] };
  bySelector("#studio-batch-prompts").value = "A delayed prompt";
  batchDeferred = true;
  const delayedBatch = harness.batchStudioItems(true);
  while (!resolveBatch) await new Promise((resolve) => setImmediate(resolve));
  harness.STUDIO.project = { id: "project-2", items: [] };
  harness.STUDIO.selectedItemId = "project-b-item";
  bySelector("#studio-batch-prompts").value = "Project B draft";
  harness.renderStudioBatchProgress();
  harness.syncStudioBatchControls();
  resolveBatch();
  await delayedBatch;
  batchDeferred = false;
  resolveBatch = null;
  assert.equal(
    bySelector("#studio-batch-prompts").value,
    "Project B draft",
  );
  assert.equal(harness.STUDIO.selectedItemId, "project-b-item");
  assert.equal(harness.STUDIO.project.id, "project-2");
  assert.equal(
    bySelector("#studio-batch-progress").classList.contains("hidden"),
    true,
  );

  // A draft finishing for A, success or partial, must not touch B's unsaved prompt or selection.
  for (const mode of ["partial", "success"]) {
    draftMode = mode;
    resolveDraft = null;
    harness.STUDIO.project = { id: "draft-a", items: [] };
    bySelector("#studio-draft-prompt").value = "A prompt";
    bySelector("#studio-draft-count").value = "2";
    bySelector("#studio-draft-profile").value = "";
    const delayedDraft = harness.draftStudioTakes();
    while (!resolveDraft) await new Promise((resolve) => setImmediate(resolve));
    harness.STUDIO.project = { id: "draft-b", items: [] };
    harness.STUDIO.selectedItemId = "b-item";
    bySelector("#studio-draft-prompt").value = "B unsaved prompt";
    resolveDraft();
    await delayedDraft;
    assert.equal(bySelector("#studio-draft-prompt").value, "B unsaved prompt", mode);
    assert.equal(harness.STUDIO.selectedItemId, "b-item", mode);
    assert.equal(bySelector("#btn-studio-draft").disabled, false, mode);
    assert.equal(harness.STUDIO.draftRequests.size, 0);
  }

  // The same board still reconciles: prompt cleared when unchanged, new item selected.
  draftMode = "partial";
  resolveDraft = null;
  harness.STUDIO.project = { id: "draft-a", items: [] };
  bySelector("#studio-draft-prompt").value = "A prompt";
  const sameBoard = harness.draftStudioTakes();
  while (!resolveDraft) await new Promise((resolve) => setImmediate(resolve));
  resolveDraft();
  await sameBoard;
  assert.equal(bySelector("#studio-draft-prompt").value, "");
  assert.equal(harness.STUDIO.selectedItemId, "a-item");

  // A batch that fails part-way keeps nothing to resubmit and offers to resume its items.
  harness.STUDIO.project = { id: "project-1", items: [] };
  bySelector("#studio-batch-prompts").value = "one\ntwo";
  batchPartialMode = true;
  await harness.batchStudioItems(true);
  batchPartialMode = false;
  assert.equal(bySelector("#studio-batch-prompts").value, "");
  assert.deepEqual(harness.STUDIO.resume.get("project-1").ids, ["item-2"]);
  harness.STUDIO.project = {
    id: "project-1",
    items: [
      { id: "item-1", pending: false },
      { id: "item-2", pending: true },
      { id: "template-item", pending: true },
    ],
  };
  assert.deepEqual(
    harness.studioResumeItems(harness.STUDIO.project).map((item) => item.id),
    ["item-2"],
  );
  // Resuming runs with the profile and params the failed request used, not the board's default.
  await harness.runStudioPending();
  const resumeRequest = requests.filter((entry) => entry.url.endsWith("/run-pending")).pop();
  assert.deepEqual(JSON.parse(resumeRequest.options.body), {
    profile: "flux3_klein", params: { seed: 7 }, item_ids: ["item-2"],
  });
  assert.equal(harness.STUDIO.resume.has("project-1"), false);
  harness.STUDIO.resume.clear();

  // A batch edit finishing for project A must not clear what is staged for B.
  const staged = (id) => ({ id, name: id, url: `/media/inputs/${id}` });
  harness.STUDIO.project = { id: "edit-a", settings: { workflow: "edit" }, items: [] };
  harness.setStudioEditSources("edit-a", [staged("src-a")]);
  bySelector("#studio-edit-prompt").value = "cooler tones";
  editDeferred = true;
  const delayedEdit = harness.submitStudioBatchEdit(false);
  while (!resolveEdit) await new Promise((resolve) => setImmediate(resolve));
  harness.STUDIO.project = { id: "edit-b", settings: { workflow: "edit" }, items: [] };
  harness.setStudioEditSources("edit-b", [staged("src-b")]);
  resolveEdit();
  await delayedEdit;
  editDeferred = false;
  assert.deepEqual(harness.studioEditSources("edit-b").map((entry) => entry.id), ["src-b"]);
  assert.equal(harness.studioEditSources("edit-a").length, 0);
  assert.equal(harness.STUDIO.project.id, "edit-b");

  // A bundle import finishing for A must not swap the open project or close B's dialog.
  const dialogA = Symbol("dialog-a");
  harness.STUDIO.project = { id: "proj-a", items: [] };
  harness.STUDIO.transfer = {
    dialog: dialogA, projectId: "proj-a", source: null, detail: null, request: null,
  };
  bySelector("#studio-transfer-bundle-look").checked = false;
  const delayedBundle = harness.importStudioBundle({ name: "a.zip" });
  while (!resolveBundle) await new Promise((resolve) => setImmediate(resolve));
  const dialogB = Symbol("dialog-b");
  harness.STUDIO.project = { id: "proj-b", items: [] };
  harness.STUDIO.transfer = {
    dialog: dialogB, projectId: "proj-b", source: null, detail: null, request: null,
  };
  resolveBundle();
  await delayedBundle;
  resolveBundle = null;
  assert.equal(harness.STUDIO.project.id, "proj-b");
  assert.equal(harness.STUDIO.transfer.dialog, dialogB);
  assert.equal(harness.STUDIO.transfer.projectId, "proj-b");

  // A source lookup from a closed dialog must not show its error or rows in the next one.
  const lookupDialog = () => ({
    dialog: Symbol("dialog"), projectId: "proj-b", source: null, detail: null, request: null,
  });
  for (const [id, expectsError] of [["lookup-fail", true], ["lookup-ok", false]]) {
    harness.STUDIO.transfer = lookupDialog();
    const staleLookup = harness.loadStudioTransferSource(id);
    while (!lookups["/api/studio/projects/" + id]) {
      await new Promise((resolve) => setImmediate(resolve));
    }
    const reopened = lookupDialog();
    harness.STUDIO.transfer = reopened;
    bySelector("#studio-transfer-error").textContent = "";
    bySelector("#studio-transfer-pick").innerHTML = "";
    lookups["/api/studio/projects/" + id]();
    await staleLookup;
    assert.equal(bySelector("#studio-transfer-error").textContent, "", expectsError ? "error" : "rows");
    assert.equal(bySelector("#studio-transfer-pick").children.length, 0);
    assert.equal(harness.STUDIO.transfer.detail, null);
  }

  // The current lookup still renders.
  harness.STUDIO.transfer = lookupDialog();
  const liveLookup = harness.loadStudioTransferSource("lookup-ok");
  while (!lookups["/api/studio/projects/lookup-ok"]) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  lookups["/api/studio/projects/lookup-ok"]();
  await liveLookup;
  assert.equal(harness.STUDIO.transfer.detail.id, "lookup-ok");
  assert.equal(bySelector("#studio-transfer-pick").children.length, 1);

  harness.state.currentJob = {
    ...retryable,
    id: "recovery-a",
  };
  recoveryDeferred = true;
  const delayedRecovery = harness.retryRuntimeRecovery();
  while (!resolveRecovery) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  const recoveryB = {
    ...retryable,
    id: "history-b",
    status: "cancelled",
  };
  harness.openHistoryJob(recoveryB);
  harness.realRenderJob(recoveryB);
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").classList.contains("hidden"),
    false,
  );
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").disabled,
    false,
  );
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").textContent,
    "Retry cleanup",
  );
  resolveRecovery();
  await delayedRecovery;
  recoveryDeferred = false;
  resolveRecovery = null;
  assert.equal(harness.state.currentJob.id, "history-b");
  assert.equal(harness.state.eventSource, null);
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").disabled,
    false,
  );
  assert.equal(
    bySelector("#btn-retry-runtime-recovery").textContent,
    "Retry cleanup",
  );

  harness.state.currentJob = {
    ...jobBase(),
    id: "cancel-a",
    status: "running",
  };
  cancelDeferred = true;
  const delayedCancel = harness.cancelJob();
  while (!resolveCancel) await new Promise((resolve) => setImmediate(resolve));
  harness.openHistoryJob({
    ...jobBase(),
    id: "history-c",
    status: "running",
  });
  const cWatcher = eventSources[eventSources.length - 1];
  resolveCancel();
  await delayedCancel;
  cancelDeferred = false;
  resolveCancel = null;
  assert.equal(harness.state.currentJob.id, "history-c");
  assert.equal(harness.state.eventSource, cWatcher);

  harness.state.backends = [
    { id: "local", name: "Local ComfyUI", enabled: true },
  ];
  harness.state.defaultBackend = "local";
  bySelector("#settings-modal").classList.remove("hidden");
  document.activeElement = bySelector("#btn-import-workflow");
  harness.openWorkflowImport();
  assert.equal(document.activeElement.id, "#workflow-import-json");
  assert.equal(
    bySelector("#workflow-import-modal").classList.contains("hidden"),
    false,
  );
  bySelector("#workflow-import-json").value = JSON.stringify({
    "1": { class_type: "CheckpointLoaderSimple", inputs: {} },
  });
  bySelector("#workflow-import-profile-id").value = "reviewed-import";
  bySelector("#workflow-import-name").value = "Reviewed import";
  await harness.reviewWorkflowImport();
  const request = requests.find((entry) => entry.url === "/api/workflows/import");
  assert.equal(JSON.parse(request.options.body).backend, "local");
  assert.equal("runtime_url" in JSON.parse(request.options.body), false);
  assert.match(text(bySelector("#workflow-import-result")), /disabled/);
  assert.match(text(bySelector("#workflow-import-result")), /NODE_WIDGET_VALUE_UNSUPPORTED/);
  assert.match(text(bySelector("#workflow-import-result")), /checkpoints\/model\.safetensors/);

  workflowDeferred = true;
  const staleReview = harness.reviewWorkflowImport();
  while (!resolveWorkflow) await new Promise((resolve) => setImmediate(resolve));
  harness.closeWorkflowImport();
  harness.openWorkflowImport();
  resolveWorkflow();
  await staleReview;
  workflowDeferred = false;
  resolveWorkflow = null;
  assert.equal(
    bySelector("#workflow-import-result").classList.contains("hidden"),
    true,
  );
  assert.equal(bySelector("#workflow-import-json").value, "");

  const modal = bySelector("#workflow-import-modal");
  const first = bySelector("#btn-close-workflow-import");
  const last = bySelector("#btn-review-workflow-import");
  first.parent = modal;
  last.parent = modal;
  modal.querySelectorAll = () => [first, last];
  document.activeElement = last;
  const event = {
    key: "Tab",
    shiftKey: false,
    preventDefault() {},
  };
  harness.handleWorkflowImportKeyboard(event);
  assert.equal(document.activeElement, first);

  bySelector("#workflow-import-json").value = JSON.stringify({
    "1": { class_type: "CheckpointLoaderSimple", inputs: {} },
  });
  workflowFailure = true;
  workflowStringDetail = true;
  await harness.reviewWorkflowImport();
  assert.match(
    bySelector("#workflow-import-error").textContent,
    /node definitions are unavailable/,
  );
  assert.equal(
    bySelector("#workflow-import-result").classList.contains("hidden"),
    true,
  );
  workflowFailure = false;
  workflowStringDetail = false;

  let finishFileRead;
  const fileSnapshot = { name: "old.json", text: () => new Promise((resolve) => {
    finishFileRead = resolve;
  }) };
  bySelector("#workflow-import-file").files = [fileSnapshot];
  const staleFileRead = harness.loadWorkflowImportFile();
  while (!finishFileRead) await new Promise((resolve) => setImmediate(resolve));
  harness.closeWorkflowImport();
  harness.openWorkflowImport();
  finishFileRead('{"old":true}');
  await staleFileRead;
  assert.equal(bySelector("#workflow-import-json").value, "");

  let rejectFileRead;
  bySelector("#workflow-import-file").files = [{
    name: "broken.json",
    text: () => new Promise((resolve, reject) => {
      rejectFileRead = reject;
    }),
  }];
  const rejectedFileRead = harness.loadWorkflowImportFile();
  while (!rejectFileRead) await new Promise((resolve) => setImmediate(resolve));
  bySelector("#workflow-import-json").value = JSON.stringify({
    "1": { class_type: "CheckpointLoaderSimple", inputs: {} },
  });
  await harness.reviewWorkflowImport();
  assert.match(text(bySelector("#workflow-import-result")), /disabled/);
  rejectFileRead(new Error("late disk read failure"));
  await rejectedFileRead;
  assert.match(text(bySelector("#workflow-import-result")), /disabled/);
  assert.doesNotMatch(
    bySelector("#workflow-import-error").textContent,
    /late disk read failure/,
  );

  harness.closeWorkflowImport();
  assert.equal(document.activeElement.id, "#btn-import-workflow");
  assert.equal(
    bySelector("#settings-modal").classList.contains("hidden"),
    false,
  );

  const storedModels = {};
  localStorage.getItem = (key) => storedModels[key] ?? null;
  localStorage.setItem = (key, value) => { storedModels[key] = String(value); };
  const chatModels = {
    models: [{ id: "alpha", name: "Alpha" }, { id: "beta", name: "Beta" }],
    defaults: { local: "alpha", paid: "alpha" },
  };
  const modelKey = "kiyora_chat_model";
  storedModels[modelKey] = "gone-model";
  harness.populateChatModels(chatModels);
  assert.match(harness.chatCaution()?.text || "", /gone-model/);
  bySelector("#chat-model").value = "beta";
  await harness.selectChatModel();
  assert.equal(harness.chatCaution(), null, "picking a model clears the model caution at once");

  storedModels[modelKey] = "gone-model";
  harness.populateChatModels(chatModels);
  assert.match(harness.chatCaution()?.text || "", /gone-model/);
  bySelector("#chat-drawer").classList.remove("hidden");
  harness.closeChat({ restoreFocus: false });
  harness.populateChatModels(chatModels);
  assert.equal(harness.chatCaution(), null, "a dismissed model caution stays dismissed");
  storedModels[modelKey] = "other-gone";
  harness.populateChatModels(chatModels);
  assert.match(harness.chatCaution()?.text || "", /other-gone/, "a different missing model warns again");
  harness.state.chat.modelFallback = null;

  harness.state.chat.sessionId = "chat-1";
  harness.state.chat.busy = false;
  bySelector("#btn-chat-compact").disabled = false;
  bySelector("#btn-chat-caution-compact").disabled = false;
  let compactCalls = 0;
  let finishCompact;
  const realFetch = context.fetch;
  context.fetch = async (url, options) => {
    if (String(url).includes("/api/chat/compact")) {
      compactCalls += 1;
      await new Promise((resolve) => { finishCompact = resolve; });
      return jsonResponse({ compacted: true, context: null });
    }
    return realFetch(url, options);
  };
  const firstCompact = harness.compactChat();
  assert.equal(bySelector("#btn-chat-caution-compact").disabled, true);
  const secondCompact = harness.compactChat();
  while (!finishCompact) await new Promise((resolve) => setImmediate(resolve));
  finishCompact();
  await Promise.all([firstCompact, secondCompact]);
  context.fetch = realFetch;
  assert.equal(compactCalls, 1, "compact runs once while a request is pending");
  assert.equal(bySelector("#btn-chat-compact").disabled, false);
  assert.equal(bySelector("#btn-chat-caution-compact").disabled, false);

  process.stdout.write("t018 runtime UI harness passed\n");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
