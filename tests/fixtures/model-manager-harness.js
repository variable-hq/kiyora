"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const appPath = path.resolve(process.argv[2]);

class Element {
  constructor(id = "") {
    this.id = id;
    this.value = "";
    this.textContent = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.className = "";
    this.children = [];
    this.dataset = {};
    this.listeners = {};
    this.classList = {
      add: () => {},
      remove: () => {},
      toggle: (name, force) => {
        this.classList[name] = force ?? !this.classList[name];
      },
      contains: () => false,
    };
  }
  append(...children) {
    this.children.push(...children);
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  replaceChildren(...children) {
    this.children = children;
  }
  addEventListener(name, handler) {
    this.listeners[name] = handler;
  }
  remove() {}
  async click() {
    return this.listeners.click?.({
      target: this,
      preventDefault() {},
      stopPropagation() {},
    });
  }
  querySelector() {
    return null;
  }
  querySelectorAll() {
    return [];
  }
  setAttribute(name, value) {
    this[name] = value;
  }
  getAttribute() {
    return null;
  }
  removeAttribute() {}
  focus() {}
}

const elements = new Map();
const bySelector = (selector) => {
  if (!elements.has(selector)) elements.set(selector, new Element(selector));
  return elements.get(selector);
};
const document = {
  body: new Element("body"),
  activeElement: new Element(),
  addEventListener() {},
  querySelector: bySelector,
  querySelectorAll() {
    return [];
  },
  createElement() {
    return new Element();
  },
  createElementNS() {
    return new Element();
  },
  createTextNode(value) {
    return { textContent: value };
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
let stale = false;
let transientRecovers = false;
let llmState = "running";
let installRequiresReview = false;
let setupRepairPlanGets = 0;
let setupRepairPostMode = "conflict";
let setupRepairPlanNeeded = true;
let healthComfy = "running";
let healthLlm = "running";
let healthUnavailable = false;
let stackComfy = null;
let stackLlm = null;
let stackUnavailable = false;
let setupRepairPlanFail = false;
let raceGetStarted = null;
let releaseRaceGet = null;
let manualRaceGetStarted = null;
let releaseManualRaceGet = null;
let controlRacePostStarted = null;
let releaseControlRacePost = null;
let doubleResumePostStarted = null;
let releaseDoubleResumePost = null;
let doubleResumePosts = 0;
let holdPreview = false;
let heldPreview = null;
let profilesUnavailable = false;
const operationPosts = [];
const posted = [];
const apiData = {
  catalog: {
    hardware: { os: "linux", arch: "x86_64", ram_total_mib: 32768, disk: { destination_free_bytes: 1e9 } },
    runtime: { ready: true, blocked: false, kind: "managed" },
    llm: {
      ready: false,
      blocked: false,
      action: "provision_managed",
      kind: "managed",
      provider_id: "qwen-local",
      wire_model_id: "qwen3",
      source_bytes: 2104932768,
      disk_bytes: 2629222768,
    },
    recommended: ["starter-image"],
    variants: [{
      bundle_id: "starter",
      variant_id: "starter-image",
      name: "Starter image",
      verdict: "recommended",
      fit_label: "Recommended",
      selectable: true,
      fit: { reasons: [] },
    }, {
      bundle_id: "starter",
      variant_id: "starter-heavy",
      name: "Heavy image",
      verdict: "exceeds_specs",
      fit_label: "Exceeds detected specs",
      selectable: true,
      installed: true,
      fit: { reasons: [] },
    }, {
      bundle_id: "starter",
      variant_id: "starter-unsupported",
      name: "Unsupported image",
      verdict: "unsupported",
      fit_label: "Unsupported",
      selectable: false,
      fit: { reasons: [] },
    }, {
      bundle_id: "starter",
      variant_id: "starter-partial",
      name: "Partial image",
      verdict: "recommended",
      fit_label: "Recommended",
      selectable: true,
      partially_installed: true,
      fit: { reasons: [] },
    }, {
      bundle_id: "starter",
      variant_id: "starter-fallback",
      name: "Fallback image",
      verdict: "recommended",
      fit_label: "Recommended",
      selectable: true,
      fit: { selected_variant_id: "starter-image", reasons: [] },
    }, {
      bundle_id: "starter",
      variant_id: "starter-heavy-new",
      name: "New heavy image",
      verdict: "exceeds_specs",
      fit_label: "Exceeds detected specs",
      selectable: true,
      fit: { reasons: [] },
    }],
  },
};
const jsonResponse = (data, status = 200) => ({
  status,
  ok: status >= 200 && status < 300,
  headers: { get: () => "application/json" },
  json: async () => data,
  text: async () => JSON.stringify(data),
});
const fetch = async (url, options = {}) => {
  if (url === "/api/models") return jsonResponse(apiData.catalog);
  if (url === "/api/profiles?mode=local" || url === "/api/profiles?mode=paid") {
    if (profilesUnavailable) {
      return jsonResponse({ detail: "temporary profile failure" }, 503);
    }
    return jsonResponse({ profiles: [] });
  }
  if (url === "/api/stack") {
    if (stackUnavailable) {
      return jsonResponse({ detail: "temporary stack failure" }, 503);
    }
    const comfy = stackComfy ?? healthComfy;
    const llm = stackLlm ?? healthLlm;
    return jsonResponse({
      services: {
        comfy: { id: "comfy", state: comfy, ok: comfy === "running" },
        llm: { id: "llm", state: llm, ok: llm === "running" },
      },
      on: comfy !== "stopped" || llm !== "stopped",
      ready: comfy === "running" && llm === "running",
      summary: "ready",
    });
  }
  if (url === "/api/health") {
    if (healthUnavailable) {
      return jsonResponse({ detail: "temporary health failure" }, 503);
    }
    return jsonResponse({
      comfy: { state: healthComfy, ok: healthComfy === "running" },
      llm: { state: healthLlm, ok: healthLlm === "running" },
      stack: {
        on: healthComfy !== "stopped" || healthLlm !== "stopped",
        ready: healthComfy === "running" && healthLlm === "running",
      },
      queue: { queued: 0, running: 0, succeeded: 0 },
      queue_modes: {
        local: { queued: 0, running: 0 },
        paid: { queued: 0, running: 0 },
      },
      backends: [],
    });
  }
  if (url === "/api/setup/repair") {
    if (options.method === "POST") {
      if (setupRepairPostMode === "success") {
        return jsonResponse({
          ok: true,
          summary: "ComfyUI is starting. LLM is starting.",
          results: [
            {
              id: "start_comfy",
              title: "Start ComfyUI",
              ok: true,
              message: "ComfyUI is starting.",
              operations: [],
            },
            {
              id: "start_llm",
              title: "Start LLM",
              ok: true,
              message: "LLM is starting.",
              operations: [],
            },
          ],
          plan: {
            needed: false,
            label: "Repair",
            summary: "Kiyora setup looks complete.",
            token: "plan-done",
            issues: [],
            actions: [],
          },
        });
      }
      return jsonResponse({
        detail: {
          code: "SETUP_REPAIR_PLAN_CHANGED",
          message: "The setup plan changed. Review it again.",
        },
      }, 409);
    }
    setupRepairPlanGets += 1;
    if (setupRepairPlanFail) {
      return jsonResponse({ detail: "temporary setup failure" }, 503);
    }
    return jsonResponse({
      needed: setupRepairPlanNeeded,
      label: "Repair",
      summary: setupRepairPlanNeeded
        ? "Updated plan"
        : "Kiyora setup looks complete.",
      token: "plan-2",
      issues: [],
      actions: setupRepairPlanNeeded
        ? [{
          id: "refresh",
          title: "Refresh",
          description: "Updated action",
        }]
        : [],
    });
  }
  if (url === "/api/setup/preview") {
    const body = JSON.parse(options.body);
    const response = () => jsonResponse({
      ...apiData.catalog,
      runtime: {
        ...apiData.catalog.runtime,
        install: true,
        action: "install_managed",
        contract: "kiyora-comfy-runtime-plan-v1",
        runtime_id: "macos-arm64-mps",
        state: "provisionable",
      },
      input_variant_ids: body.variant_ids,
      requested_variant_ids: body.variant_ids.map((id) =>
        id === "starter-heavy" ? "starter-small" : id
      ),
      requested: body.variant_ids.map((variant_id) => ({
        bundle_id: "starter",
        variant_id: variant_id === "starter-heavy"
          ? "starter-small"
          : variant_id,
        name: variant_id === "starter-heavy"
          ? "Small fallback"
          : "Starter image",
        fit: { verdict: variant_id.endsWith("heavy") ? "exceeds_specs" : "recommended" },
      })),
      override_exceeds_specs: body.override_exceeds_specs,
      token: "preview-token",
    });
    if (holdPreview) {
      holdPreview = false;
      return new Promise((resolve) => {
        heldPreview = {
          body,
          release: () => resolve(response()),
        };
      });
    }
    return response();
  }
  if (url === "/api/setup") {
    const body = JSON.parse(options.body);
    posted.push(body);
    if (stale) {
      return jsonResponse({
        detail: {
          code: "SETUP_PREVIEW_CHANGED",
          message: "Review again.",
        },
      }, 409);
    }
    return jsonResponse({
      confirmed: true,
      llm: {
        operation: {
          operation_id: "llm-op-1",
          kind: "llm_setup",
          action: "provision_managed",
          state: "running",
          logs: [],
          allowed_actions: ["cancel"],
        },
      },
      operations: [{
        operation_id: "op-1",
        bundle_id: "starter",
        variant_id: "starter-image",
        state: "downloading",
        bytes_total: 10,
        bytes_done: 1,
        allowed_actions: ["pause", "cancel"],
      }],
    });
  }
  if (url === "/api/models/operations") {
    const body = JSON.parse(options.body);
    operationPosts.push(body);
    if (body.variant_id === "starter-heavy" && body.action === "verify") {
      return jsonResponse({
        detail: {
          code: "FOLDER_FILESYSTEM_AUTHORITY_UNKNOWN",
          message: "The selected ComfyUI model folder is not safely writable.",
        },
      }, 409);
    }
    if (
      installRequiresReview
      && body.variant_id === "starter-image"
      && body.action === "install"
    ) {
      return jsonResponse({
        detail: {
          code: "RENDERER_NOT_READY",
          message: "Use the confirmed setup flow for this Mac model.",
        },
      }, 409);
    }
    throw new Error(`unexpected model operation ${options.body}`);
  }
  if (url === "/api/models/operations/op-ready") {
    return jsonResponse({
      operation_id: "op-ready",
      bundle_id: "starter",
      variant_id: "starter-image",
      action: "install",
      state: "ready",
      allowed_actions: [],
    });
  }
  if (url === "/api/models/operations/op-race") {
    if (raceGetStarted) raceGetStarted();
    return new Promise((resolve) => {
      releaseRaceGet = () => resolve(jsonResponse({
        operation_id: "op-race",
        bundle_id: "starter",
        variant_id: "starter-image",
        action: "install",
        state: "downloading",
        bytes_total: 10,
        bytes_done: 1,
        allowed_actions: ["pause", "cancel"],
      }));
    });
  }
  if (url === "/api/models/operations/op-manual-race") {
    if (manualRaceGetStarted) manualRaceGetStarted();
    return new Promise((resolve) => {
      releaseManualRaceGet = () => resolve(jsonResponse({
        operation_id: "op-manual-race",
        bundle_id: "starter",
        variant_id: "starter-image",
        action: "install",
        state: "downloading",
        bytes_total: 10,
        bytes_done: 1,
        allowed_actions: ["pause", "cancel"],
      }));
    });
  }
  if (url === "/api/models/operations/op-manual-race/pause") {
    return jsonResponse({
      operation_id: "op-manual-race",
      bundle_id: "starter",
      variant_id: "starter-image",
      action: "install",
      state: "paused",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["resume", "cancel"],
    });
  }
  if (url === "/api/models/operations/op-control-race") {
    return jsonResponse({
      operation_id: "op-control-race",
      bundle_id: "starter",
      variant_id: "starter-image",
      action: "install",
      state: "paused",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["resume", "cancel"],
    });
  }
  if (url === "/api/models/operations/op-control-race/resume") {
    if (controlRacePostStarted) controlRacePostStarted();
    return new Promise((resolve) => {
      releaseControlRacePost = () => resolve(jsonResponse({
        operation_id: "op-control-race",
        bundle_id: "starter",
        variant_id: "starter-image",
        action: "install",
        state: "downloading",
        bytes_total: 10,
        bytes_done: 1,
        allowed_actions: ["pause", "cancel"],
      }));
    });
  }
  if (url === "/api/models/operations/op-double-resume") {
    return jsonResponse({
      operation_id: "op-double-resume",
      bundle_id: "starter",
      variant_id: "starter-image",
      action: "install",
      state: "paused",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["resume", "cancel"],
    });
  }
  if (url === "/api/models/operations/op-double-resume/resume") {
    doubleResumePosts += 1;
    if (doubleResumePosts === 1) {
      if (doubleResumePostStarted) doubleResumePostStarted();
      return new Promise((resolve) => {
        releaseDoubleResumePost = () => resolve(jsonResponse({
          operation_id: "op-double-resume",
          bundle_id: "starter",
          variant_id: "starter-image",
          action: "install",
          state: "downloading",
          bytes_total: 10,
          bytes_done: 1,
          allowed_actions: ["pause", "cancel"],
        }));
      });
    }
    return jsonResponse({
      detail: {
        code: "ACTION_NOT_ALLOWED",
        message: "The operation has already been resumed.",
      },
    }, 409);
  }
  if (url === "/api/models/operations/op-race/pause") {
    return jsonResponse({
      operation_id: "op-race",
      bundle_id: "starter",
      variant_id: "starter-image",
      action: "install",
      state: "paused",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["resume", "cancel"],
    });
  }
  if (url === "/api/models/operations/op-1/pause") {
    return jsonResponse({
      operation_id: "op-1",
      bundle_id: "starter",
      variant_id: "starter-image",
      state: "paused",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["resume", "cancel"],
    });
  }
  if (url === "/api/setup/llm/operations/llm-op-1/cancel") {
    llmState = "cancelled";
    return jsonResponse({
      operation_id: "llm-op-1",
      kind: "llm_setup",
      action: "provision_managed",
      state: "cancelled",
      cancel_requested: true,
      allowed_actions: ["retry"],
    });
  }
  if (url === "/api/setup/llm/operations/llm-op-1/retry") {
    llmState = "running";
    return jsonResponse({
      operation_id: "llm-op-1",
      kind: "llm_setup",
      action: "provision_managed",
      state: "running",
      allowed_actions: ["cancel"],
    });
  }
  if (url === "/api/setup/llm/operations/llm-op-1") {
    return jsonResponse({
      operation_id: "llm-op-1",
      kind: "llm_setup",
      action: "provision_managed",
      state: llmState,
      allowed_actions: llmState === "cancelled" ? ["retry"] : ["cancel"],
    });
  }
  if (url === "/api/models/operations/llm-op-1") {
    return jsonResponse({
      detail: {
        code: "OPERATION_NOT_FOUND",
        message: "not a model operation",
      },
    }, 404);
  }
  if (url === "/api/models/operations/op-1") {
    return jsonResponse({
      operation_id: "op-1",
      bundle_id: "starter",
      variant_id: "starter-image",
      state: "downloading",
      bytes_total: 10,
      bytes_done: 1,
      allowed_actions: ["pause", "cancel"],
    });
  }
  if (url.includes("/models/operations/missing")) {
    return jsonResponse({
      detail: {
        code: "OPERATION_NOT_FOUND",
        message: "missing",
      },
    }, 404);
  }
  if (url.includes("/setup/llm/operations/missing")) {
    return jsonResponse({
      detail: {
        code: "OPERATION_NOT_FOUND",
        message: "missing",
      },
    }, 404);
  }
  if (url.includes("/models/operations/transient")) {
    if (transientRecovers) {
      return jsonResponse({
        operation_id: "transient",
        variant_id: "starter-image",
        state: "downloading",
        allowed_actions: ["pause", "cancel"],
      });
    }
    return jsonResponse({ detail: "temporary failure" }, 503);
  }
  throw new Error(`unexpected fetch ${url}`);
};
const context = {
  AbortController,
  Headers,
  TextDecoder,
  URL,
  URLSearchParams,
  console,
  crypto: require("node:crypto").webcrypto,
  document,
  fetch,
  localStorage,
  navigator: {},
  setInterval() { return 1; },
  clearInterval() {},
  setTimeout,
  window: null,
};
context.window = context;
context.globalThis = context;
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(appPath, "utf8")
    + "\nglobalThis.modelManagerHarness = "
    + "{state, loadModels, reviewModelSetup, confirmModelSetup, "
    + "controlModelOperation, renderModelOperations, createModelOperation, "
    + "pollModelOperations, refreshModelOperation, runSetupRepair, "
    + "refreshSetupRepair, retrySetupRepairRefresh, renderSetupRepairModal, "
    + "pollSetupRepairProgress, openSetupRepairModal};",
  context,
  { filename: appPath },
);

const harness = context.modelManagerHarness;

async function main() {
  await harness.loadModels();
  assert.equal(harness.state.modelManager.selected.has("starter-image"), true);
  assert.equal(bySelector("#model-manager-list").children.length, 6);
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[0].children[1].children.map((button) => button.textContent),
    ["Verify", "Install"],
  );
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[1].children[1].children.map((button) => button.textContent),
    ["Verify", "Repair"],
  );
  const unsupportedButtons = bySelector("#model-manager-list")
    .children[2].children[1].children;
  assert.deepEqual(
    unsupportedButtons.map((button) => button.textContent),
    ["Verify", "Install"],
  );
  assert.deepEqual(
    unsupportedButtons.map((button) => button.disabled),
    [false, true],
  );
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[3].children[1].children.map((button) => button.textContent),
    ["Verify", "Repair"],
  );
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[4].children[1].children.map((button) => button.textContent),
    ["Verify", "Install"],
  );
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[5].children[1].children.map((button) => button.textContent),
    ["Verify", "Install"],
  );
  assert.equal(
    bySelector("#model-manager-list").children.slice(0, 2).every(
      (row) => row.children[0].children[0].disabled === false,
    ),
    true,
  );
  assert.equal(
    bySelector("#model-manager-list").children[2].children[0].children[0].disabled,
    true,
  );
  const firstCheckbox = bySelector("#model-manager-list")
    .children[0]
    .children[0]
    .children[0];
  firstCheckbox.checked = false;
  await firstCheckbox.listeners.change?.({ target: firstCheckbox });
  assert.equal(bySelector("#btn-review-model-setup").disabled, true);
  firstCheckbox.checked = true;
  await firstCheckbox.listeners.change?.({ target: firstCheckbox });
  const reviewButton = bySelector("#btn-review-model-setup");
  assert.equal(reviewButton.disabled, false);

  await harness.reviewModelSetup();
  assert.equal(
    harness.state.modelManager.preview.token,
    "preview-token",
  );
  assert.equal(bySelector("#btn-confirm-model-setup").disabled, false);
  assert.equal(
    bySelector("#model-manager-list").children.slice(0, 2).every(
      (row) => row.children[0].children[0].disabled === false,
    ),
    true,
  );
  assert.equal(
    bySelector("#model-manager-list").children[2].children[0].children[0].disabled,
    true,
  );
  assert.match(
    bySelector("#model-runtime").textContent,
    /install/,
  );
  assert.match(
    bySelector("#model-llm").textContent,
    /install \+ start required/,
  );
  assert.match(
    bySelector("#model-selection-summary").textContent,
    /Local Qwen/,
  );

  await harness.confirmModelSetup();
  assert.deepEqual(posted[0].variant_ids, ["starter-image"]);
  assert.equal(posted[0].preview_token, "preview-token");
  assert.equal(
    harness.state.modelManager.operations.get("op-1").state,
    "downloading",
  );
  assert.equal(
    harness.state.modelManager.operations.get("llm-op-1").kind,
    "llm_setup",
  );
  assert.deepEqual(
    JSON.parse(localStorage.getItem("kiyora_model_operations_v1")).find(
      (entry) => entry.operation_id === "llm-op-1",
    ),
    { operation_id: "llm-op-1", kind: "llm_setup" },
  );
  const llmCancel = bySelector("#model-operation-list")
    .children[1]
    .children[2]
    .children[0];
  assert.equal(llmCancel.textContent, "Cancel");
  await llmCancel.click();
  assert.equal(
    harness.state.modelManager.operations.get("llm-op-1").state,
    "cancelled",
  );
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.rememberedOperations.clear();
  await harness.loadModels();
  assert.equal(
    harness.state.modelManager.operations.get("llm-op-1").state,
    "cancelled",
  );
  assert.equal(
    harness.state.modelManager.operations.get("llm-op-1").allowed_actions[0],
    "retry",
  );
  const pauseButton = bySelector("#model-operation-list")
    .children[0]
    .children[2]
    .children[0];
  assert.equal(pauseButton.textContent, "Pause");
  await pauseButton.click();
  assert.equal(
    harness.state.modelManager.operations.get("op-1").state,
    "paused",
  );

  const heavy = bySelector("#model-manager-list")
    .children[1]
    .children[0]
    .children[0];
  heavy.checked = true;
  await heavy.listeners.change?.({ target: heavy });
  bySelector("#model-over-spec").checked = true;
  await harness.reviewModelSetup();
  assert.equal(
    harness.state.modelManager.preview.override_exceeds_specs,
    true,
  );
  stale = true;
  await harness.confirmModelSetup();
  assert.equal(harness.state.modelManager.preview, null);
  assert.equal(bySelector("#btn-confirm-model-setup").disabled, true);
  assert.match(
    bySelector("#model-manager-error").textContent,
    /Review and confirm/,
  );
  await harness.createModelOperation(
    { bundle_id: "starter", variant_id: "starter-heavy" },
    "verify",
  );
  assert.equal(
    bySelector("#model-manager-error").textContent,
    "The selected ComfyUI model folder is not safely writable.",
  );
  assert.doesNotMatch(
    bySelector("#model-manager-error").textContent,
    /FOLDER_|\{/,
  );
  assert.equal(posted.length, 2);
  harness.state.modelManager.operations.set(
    "missing",
    {
      operation_id: "missing",
      variant_id: "starter-image",
      state: "downloading",
    },
  );
  await harness.controlModelOperation("missing", "pause");
  assert.equal(
    bySelector("#model-operation-list").children.length,
    2,
  );
  harness.state.modelManager.operations.set(
    "transient",
    {
      operation_id: "transient",
      variant_id: "starter-image",
      state: "downloading",
    },
  );
  await harness.controlModelOperation("transient", "pause");
  assert.equal(
    harness.state.modelManager.operations.has("transient"),
    true,
  );
  localStorage.setItem(
    "kiyora_model_operations_v1",
    JSON.stringify(["transient", "missing"]),
  );
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.rememberedOperations.clear();
  await harness.loadModels();
  assert.deepEqual(
    JSON.parse(localStorage.getItem("kiyora_model_operations_v1")).map(
      (entry) => typeof entry === "string" ? entry : entry.operation_id,
    ),
    ["transient"],
  );
  assert.equal(
    harness.state.modelManager.rememberedOperations.has("transient"),
    true,
  );
  transientRecovers = true;
  await harness.controlModelOperation("transient", "pause");
  assert.equal(
    harness.state.modelManager.operations.get("transient").state,
    "downloading",
  );

  // Over-spec row Install clears any earlier preview before changing selection.
  harness.state.modelManager.selected.clear();
  harness.state.modelManager.selected.add("starter-image");
  harness.state.modelManager.preview = null;
  bySelector("#model-over-spec").checked = false;
  await harness.reviewModelSetup();
  assert.equal(harness.state.modelManager.preview.token, "preview-token");
  const heavyNewInstall = bySelector("#model-manager-list")
    .children[5].children[1].children[1];
  await heavyNewInstall.click();
  assert.equal(harness.state.modelManager.preview, null);
  assert.equal(harness.state.modelManager.selected.has("starter-heavy-new"), true);
  assert.equal(harness.state.modelManager.selected.has("starter-image"), false);
  assert.equal(bySelector("#btn-confirm-model-setup").disabled, true);
  assert.match(bySelector("#model-manager-error").textContent, /exceeds detected specs/);

  // An in-flight preview is discarded when the selection changes mid-request.
  harness.state.modelManager.selected.clear();
  harness.state.modelManager.selected.add("starter-image");
  harness.state.modelManager.preview = null;
  bySelector("#model-over-spec").checked = false;
  holdPreview = true;
  const heldPreviewPromise = harness.reviewModelSetup();
  assert.ok(heldPreview);
  assert.deepEqual(heldPreview.body.variant_ids, ["starter-image"]);
  await heavyNewInstall.click();
  assert.equal(harness.state.modelManager.selected.has("starter-heavy-new"), true);
  assert.equal(harness.state.modelManager.selected.has("starter-image"), false);
  heldPreview.release();
  await heldPreviewPromise;
  assert.equal(harness.state.modelManager.preview, null);
  assert.equal(bySelector("#btn-confirm-model-setup").disabled, true);

  // A fallback selection routes through the reviewed setup preview.
  const fallbackInstall = bySelector("#model-manager-list")
    .children[4].children[1].children[1];
  const beforeFallbackPosts = operationPosts.length;
  await fallbackInstall.click();
  assert.equal(operationPosts.length, beforeFallbackPosts);
  assert.equal(harness.state.modelManager.selected.has("starter-fallback"), true);
  assert.equal(harness.state.modelManager.preview.token, "preview-token");
  assert.match(bySelector("#model-manager-error").textContent, /different variant/);

  // A renderer gate error from direct Install also opens the reviewed path.
  installRequiresReview = true;
  harness.state.modelManager.preview = null;
  const starterInstall = bySelector("#model-manager-list")
    .children[0].children[1].children[1];
  await starterInstall.click();
  installRequiresReview = false;
  assert.equal(harness.state.modelManager.selected.has("starter-image"), true);
  assert.equal(harness.state.modelManager.preview.token, "preview-token");
  assert.match(bySelector("#model-manager-error").textContent, /Review and confirm/);

  // A failed conflict install operation offers Repair.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("conflict", {
    operation_id: "conflict",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "failed",
    error: {
      code: "DESTINATION_CONFLICT",
      message: "A different file already exists at the catalog destination.",
    },
    allowed_actions: ["retry"],
  });
  harness.renderModelOperations();
  const conflictButtons = bySelector("#model-operation-list")
    .children[0].children[2].children.map((button) => button.textContent);
  assert.deepEqual(conflictButtons, ["Retry", "Repair", "Refresh status"]);
  assert.equal(
    bySelector("#model-operation-list").children[0].children[2].children[1].disabled,
    false,
  );
  harness.state.modelManager.operations.get("conflict").variant_id = "starter-unsupported";
  harness.renderModelOperations();
  const unsupportedConflictButtons = bySelector("#model-operation-list")
    .children[0].children[2].children;
  assert.equal(unsupportedConflictButtons[1].textContent, "Repair");
  assert.equal(unsupportedConflictButtons[1].disabled, true);
  assert.equal(unsupportedConflictButtons[1].title, "Unsupported on this machine");
  harness.state.modelManager.operations.clear();

  // Setup Repair refreshes a stale plan when the error code arrives on error.code.
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "Stale plan",
    token: "plan-1",
    issues: [],
    actions: [{ id: "refresh", title: "Refresh" }],
  };
  harness.state.setupRepair.checkedAt = Date.now();
  await harness.runSetupRepair();
  assert.equal(setupRepairPlanGets, 1);
  assert.equal(harness.state.setupRepair.plan.token, "plan-2");

  // A conflict caused by services becoming ready resolves as success once the
  // refreshed plan no longer needs setup, without showing a raw error.
  setupRepairPlanNeeded = false;
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "ComfyUI is still starting",
    token: "plan-conflict",
    issues: [],
    actions: [{ id: "start_comfy", title: "Start ComfyUI", service: "comfy" }],
  };
  await harness.runSetupRepair();
  assert.equal(harness.state.setupRepair.plan.needed, false);
  assert.equal(harness.state.setupRepair.result.ok, true);
  assert.equal(
    harness.state.setupRepair.result.summary,
    "Kiyora setup is now complete.",
  );
  assert.equal(bySelector("#setup-repair-error").textContent, "");
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;

  // A conflict plan that no longer needs setup still waits for a starting
  // service from the reviewed plan before reporting completion.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.awaitedServices = [];
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "LLM is starting",
    token: "plan-conflict-llm",
    issues: [],
    actions: [{ id: "start_llm", title: "Start LLM", service: "llm" }],
  };
  healthComfy = "running";
  healthLlm = "starting";
  await harness.runSetupRepair();
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.equal(harness.state.setupRepair.result.ok, true);
  assert.match(harness.state.setupRepair.result.summary, /Waiting/);
  assert.deepEqual(
    Array.from(harness.state.setupRepair.awaitedServices),
    ["llm"],
  );
  assert.notEqual(harness.state.setupRepair.pollTimer, null);
  healthLlm = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.match(
    harness.state.setupRepair.result.summary,
    /Repair complete — LLM is ready/,
  );
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;
  setupRepairPlanNeeded = true;

  // A service repair shows per-service progress and completes once both
  // services report ready.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "Services are stopped",
    token: "plan-services",
    issues: [{
      code: "comfy_not_running",
      message: "ComfyUI is not running.",
      severity: "error",
      fixable: true,
    }],
    actions: [
      { id: "start_comfy", title: "Start ComfyUI", service: "comfy", steps: [] },
      { id: "start_llm", title: "Start LLM", service: "llm", steps: [] },
    ],
  };
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.awaitedServices = [];
  harness.state.setupRepair.executedActions = [];
  harness.state.services = {};
  setupRepairPostMode = "success";
  healthComfy = "starting";
  healthLlm = "starting";
  await harness.runSetupRepair();
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.equal(harness.state.setupRepair.result.ok, true);
  assert.equal(harness.state.setupRepair.plan.token, "plan-done");
  assert.deepEqual(
    Array.from(harness.state.setupRepair.awaitedServices),
    ["comfy", "llm"],
  );
  assert.equal(harness.state.setupRepair.pollTimer, 1);
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  const startingLines = bySelector("#setup-repair-result").children;
  assert.match(startingLines[1].textContent, /ComfyUI is starting/);
  assert.match(startingLines[2].textContent, /LLM is starting/);
  healthComfy = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, true);
  healthLlm = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.match(
    harness.state.setupRepair.result.summary,
    /Repair complete — ComfyUI and LLM are ready/,
  );
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  const readyLines = bySelector("#setup-repair-result").children;
  assert.match(readyLines[1].textContent, /✓ ComfyUI is ready/);
  assert.match(readyLines[2].textContent, /✓ LLM is ready/);
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;

  // A transient health request failure keeps repair monitoring alive.
  harness.state.setupRepair.waiting = true;
  harness.state.setupRepair.awaitedServices = ["comfy", "llm"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
    { id: "start_llm", title: "Start LLM", service: "llm" },
  ];
  harness.state.setupRepair.result = {
    ok: true,
    summary: "Services are starting.",
    results: [
      { id: "start_comfy", title: "Start ComfyUI", ok: true, message: "starting" },
      { id: "start_llm", title: "Start LLM", ok: true, message: "starting" },
    ],
  };
  harness.state.setupRepair.pollTimer = 1;
  harness.state.setupRepair.healthUnavailable = false;
  stackUnavailable = true;
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.equal(harness.state.setupRepair.pollTimer, 1);
  assert.equal(harness.state.setupRepair.healthUnavailable, true);
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  assert.match(
    bySelector("#setup-repair-result").children.at(-1).textContent,
    /Stack status unavailable/,
  );
  stackUnavailable = false;
  healthComfy = "running";
  healthLlm = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.healthUnavailable, false);
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;

  // A failed started service forces a fresh plan so retry/remediation reappears.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.plan = {
    needed: false,
    label: "Repair",
    summary: "Kiyora setup looks complete.",
    token: "plan-complete",
    issues: [],
    actions: [],
  };
  harness.state.setupRepair.result = {
    ok: true,
    summary: "Services are starting.",
    results: [
      { id: "start_comfy", title: "Start ComfyUI", ok: true, message: "starting" },
    ],
  };
  harness.state.setupRepair.waiting = true;
  harness.state.setupRepair.awaitedServices = ["comfy"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
  ];
  harness.state.setupRepair.pollTimer = 1;
  setupRepairPlanNeeded = true;
  healthComfy = "stopped";
  healthLlm = "running";
  const planGetsBefore = setupRepairPlanGets;
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.equal(setupRepairPlanGets, planGetsBefore + 1);
  assert.equal(harness.state.setupRepair.plan.token, "plan-2");
  assert.equal(harness.state.setupRepair.plan.needed, true);
  assert.equal(bySelector("#btn-setup-repair").classList.hidden, false);
  assert.equal(harness.state.setupRepair.result.ok, false);
  assert.match(
    harness.state.setupRepair.result.summary,
    /could not start ComfyUI/,
  );
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  assert.match(
    bySelector("#setup-repair-result").children[1].textContent,
    /ComfyUI is not running/,
  );
  healthComfy = "running";
  setupRepairPlanNeeded = false;

  // Repair polling follows the local /api/stack services rather than /api/health.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "ComfyUI is starting",
    token: "plan-stack",
    issues: [],
    actions: [{ id: "start_comfy", title: "Start ComfyUI", service: "comfy" }],
  };
  harness.state.setupRepair.result = {
    ok: true,
    summary: "ComfyUI is starting.",
    results: [
      { id: "start_comfy", title: "Start ComfyUI", ok: true, message: "starting" },
    ],
  };
  harness.state.setupRepair.waiting = true;
  harness.state.setupRepair.awaitedServices = ["comfy"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
  ];
  harness.state.setupRepair.pollTimer = 1;
  harness.state.setupRepair.healthUnavailable = false;
  healthComfy = "running";
  stackComfy = "starting";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, true);
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  assert.match(
    bySelector("#setup-repair-result").children[1].textContent,
    /ComfyUI is starting/,
  );
  stackComfy = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.match(
    harness.state.setupRepair.result.summary,
    /ComfyUI is ready/,
  );
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;
  stackComfy = null;

  // A failed forced plan refresh keeps retry refresh available and hides stale actions.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.plan = {
    needed: false,
    label: "Repair",
    summary: "Kiyora setup looks complete.",
    token: "plan-stale",
    issues: [],
    actions: [],
  };
  harness.state.setupRepair.result = {
    ok: true,
    summary: "ComfyUI is starting.",
    results: [
      { id: "start_comfy", title: "Start ComfyUI", ok: true, message: "starting" },
    ],
  };
  harness.state.setupRepair.waiting = true;
  harness.state.setupRepair.awaitedServices = ["comfy"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
  ];
  harness.state.setupRepair.pollTimer = 1;
  harness.state.setupRepair.healthUnavailable = false;
  harness.state.setupRepair.refreshError = null;
  healthComfy = "stopped";
  setupRepairPlanNeeded = true;
  setupRepairPlanFail = true;
  const failedRefreshGets = setupRepairPlanGets;
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.equal(setupRepairPlanGets, failedRefreshGets + 1);
  assert.equal(harness.state.setupRepair.plan.needed, false);
  assert.ok(harness.state.setupRepair.refreshError);
  assert.equal(bySelector("#btn-setup-repair").classList.hidden, false);
  harness.renderSetupRepairModal(
    harness.state.setupRepair.plan,
    harness.state.setupRepair.result,
  );
  assert.match(bySelector("#setup-repair-error").textContent, /Could not refresh/);
  assert.equal(bySelector("#btn-refresh-setup-repair").classList.hidden, false);
  assert.equal(bySelector("#btn-run-setup-repair").classList.hidden, true);
  assert.match(bySelector("#setup-repair-note").textContent, /Retry refresh/);
  setupRepairPlanFail = false;
  assert.equal(await harness.retrySetupRepairRefresh(), true);
  assert.equal(harness.state.setupRepair.refreshError, null);
  assert.equal(harness.state.setupRepair.plan.token, "plan-2");
  assert.equal(harness.state.setupRepair.plan.needed, true);
  assert.equal(bySelector("#btn-refresh-setup-repair").classList.hidden, true);
  assert.equal(bySelector("#setup-repair-error").textContent, "");
  healthComfy = "running";
  setupRepairPlanNeeded = false;

  // A failed refresh in the stale-token path does not reoffer rejected actions.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.refreshError = null;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "Stale token plan",
    token: "old-token",
    issues: [],
    actions: [{ id: "refresh", title: "Refresh" }],
  };
  harness.state.setupRepair.result = null;
  setupRepairPostMode = "conflict";
  setupRepairPlanFail = true;
  await harness.runSetupRepair();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.ok(harness.state.setupRepair.refreshError);
  assert.equal(harness.state.setupRepair.plan.token, "old-token");
  assert.match(
    bySelector("#setup-repair-error").textContent,
    /could not be loaded/,
  );
  harness.renderSetupRepairModal(harness.state.setupRepair.plan, null);
  assert.equal(bySelector("#btn-run-setup-repair").classList.hidden, true);
  assert.equal(bySelector("#btn-refresh-setup-repair").classList.hidden, false);
  assert.match(
    bySelector("#setup-repair-actions").children[0].textContent,
    /hidden/i,
  );
  setupRepairPlanFail = false;
  setupRepairPlanNeeded = true;
  assert.equal(await harness.retrySetupRepairRefresh(), true);
  assert.equal(harness.state.setupRepair.plan.token, "plan-2");
  assert.equal(harness.state.setupRepair.refreshError, null);

  // A failed initial plan refresh exposes the retry entry and refreshes an
  // already-open dialog so stale actions are hidden.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.refreshError = null;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "Old plan",
    token: "plan-old",
    issues: [],
    actions: [{ id: "refresh", title: "Refresh" }],
  };
  harness.state.setupRepair.result = null;
  setupRepairPlanFail = true;
  const failedInitial = await harness.refreshSetupRepair({ force: true });
  assert.equal(failedInitial, null);
  assert.ok(harness.state.setupRepair.refreshError);
  assert.equal(bySelector("#btn-setup-repair").classList.hidden, false);
  assert.equal(bySelector("#btn-refresh-setup-repair").classList.hidden, false);
  assert.equal(bySelector("#btn-run-setup-repair").classList.hidden, true);
  assert.match(
    bySelector("#setup-repair-actions").children[0].textContent,
    /hidden/i,
  );
  setupRepairPlanFail = false;
  const recoveredInitial = await harness.refreshSetupRepair({ force: true });
  assert.equal(recoveredInitial.token, "plan-2");
  assert.equal(harness.state.setupRepair.refreshError, null);
  assert.equal(bySelector("#btn-setup-repair").classList.hidden, false);

  // A stale-token conflict retry that returns needed:false still checks and
  // polls the affected service through /api/stack before reporting completion.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.refreshError = null;
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.plan = {
    needed: true,
    label: "Repair",
    summary: "ComfyUI start",
    token: "plan-conflict-retry",
    issues: [],
    actions: [{ id: "start_comfy", title: "Start ComfyUI", service: "comfy" }],
  };
  setupRepairPostMode = "conflict";
  setupRepairPlanNeeded = false;
  setupRepairPlanFail = true;
  await harness.runSetupRepair();
  assert.equal(harness.state.setupRepair.conflictPending, true);
  assert.deepEqual(
    Array.from(harness.state.setupRepair.conflictServices),
    ["comfy"],
  );
  assert.ok(harness.state.setupRepair.refreshError);
  setupRepairPlanFail = false;
  stackComfy = "starting";
  healthComfy = "running";
  assert.equal(await harness.retrySetupRepairRefresh(), true);
  assert.equal(harness.state.setupRepair.conflictPending, false);
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.deepEqual(
    Array.from(harness.state.setupRepair.awaitedServices),
    ["comfy"],
  );
  assert.notEqual(harness.state.setupRepair.pollTimer, null);
  stackComfy = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.match(
    harness.state.setupRepair.result.summary,
    /Repair complete — ComfyUI is ready/,
  );
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;
  stackComfy = null;
  setupRepairPlanNeeded = true;

  // A background plan refresh consumes a pending conflict and resumes polling.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.refreshError = "temporary setup failure";
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.plan = {
    needed: false,
    label: "Repair",
    summary: "Kiyora setup looks complete.",
    token: "plan-stale-conflict",
    issues: [],
    actions: [],
  };
  harness.state.setupRepair.conflictPending = true;
  harness.state.setupRepair.conflictServices = ["comfy"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
  ];
  harness.state.setupRepair.checkedAt = Date.now();
  bySelector("#setup-repair-error").textContent = "Old conflict error";
  bySelector("#setup-repair-error").classList.remove("hidden");
  setupRepairPlanNeeded = false;
  setupRepairPlanFail = false;
  stackComfy = "starting";
  healthComfy = "running";
  const backgroundPlan = await harness.refreshSetupRepair();
  assert.equal(backgroundPlan.needed, false);
  assert.equal(harness.state.setupRepair.conflictPending, false);
  assert.equal(harness.state.setupRepair.refreshError, null);
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.deepEqual(
    Array.from(harness.state.setupRepair.awaitedServices),
    ["comfy"],
  );
  assert.notEqual(harness.state.setupRepair.pollTimer, null);
  assert.equal(bySelector("#setup-repair-error").textContent, "");
  assert.equal(bySelector("#setup-repair-error").classList.hidden, true);
  stackComfy = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.match(
    harness.state.setupRepair.result.summary,
    /Repair complete — ComfyUI is ready/,
  );
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;
  stackComfy = null;
  setupRepairPlanNeeded = true;

  // Reopening repair during a conflict continuation shows the waiting dialog
  // instead of reporting completion while readiness polling is active.
  harness.state.setupRepair.executing = false;
  harness.state.setupRepair.waiting = false;
  harness.state.setupRepair.refreshError = "temporary setup failure";
  harness.state.setupRepair.result = null;
  harness.state.setupRepair.awaitedServices = [];
  harness.state.setupRepair.plan = {
    needed: false,
    label: "Repair",
    summary: "Kiyora setup looks complete.",
    token: "plan-reopen",
    issues: [],
    actions: [],
  };
  harness.state.setupRepair.conflictPending = true;
  harness.state.setupRepair.conflictServices = ["comfy"];
  harness.state.setupRepair.executedActions = [
    { id: "start_comfy", title: "Start ComfyUI", service: "comfy" },
  ];
  delete bySelector("#btn-setup-repair")["aria-expanded"];
  setupRepairPlanNeeded = false;
  setupRepairPlanFail = false;
  stackComfy = "starting";
  healthComfy = "running";
  const toastsBeforeReopen = bySelector("#toasts").children.length;
  await harness.openSetupRepairModal();
  assert.equal(harness.state.setupRepair.conflictPending, false);
  assert.equal(harness.state.setupRepair.waiting, true);
  assert.deepEqual(
    Array.from(harness.state.setupRepair.awaitedServices),
    ["comfy"],
  );
  assert.notEqual(harness.state.setupRepair.pollTimer, null);
  assert.equal(bySelector("#toasts").children.length, toastsBeforeReopen);
  assert.match(bySelector("#setup-repair-summary").textContent, /waiting/i);
  assert.equal(bySelector("#btn-run-setup-repair").classList.hidden, true);
  assert.equal(bySelector("#btn-setup-repair")["aria-expanded"], "true");
  stackComfy = "running";
  await harness.pollSetupRepairProgress();
  assert.equal(harness.state.setupRepair.waiting, false);
  assert.equal(harness.state.setupRepair.pollTimer, null);
  assert.match(
    harness.state.setupRepair.result.summary,
    /Repair complete — ComfyUI is ready/,
  );
  clearTimeout(harness.state.setupRepair.closeTimer);
  harness.state.setupRepair.closeTimer = null;
  stackComfy = null;
  setupRepairPlanNeeded = true;

  // Polling refreshes the catalog row when an install finishes.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-ready", {
    operation_id: "op-ready",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "downloading",
    allowed_actions: ["pause", "cancel"],
  });
  harness.state.modelManager.catalog.variants[0].installed = false;
  await harness.pollModelOperations();
  assert.equal(harness.state.modelManager.operations.get("op-ready").state, "ready");
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[0].children[1].children.map((button) => button.textContent),
    ["Verify", "Repair"],
  );

  // A delayed poll response cannot overwrite a newer control action.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-race", {
    operation_id: "op-race",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "downloading",
    allowed_actions: ["pause", "cancel"],
  });
  const raceStarted = new Promise((resolve) => {
    raceGetStarted = resolve;
  });
  const pollPromise = harness.pollModelOperations();
  await raceStarted;
  await harness.controlModelOperation("op-race", "pause");
  assert.equal(harness.state.modelManager.operations.get("op-race").state, "paused");
  releaseRaceGet();
  await pollPromise;
  assert.equal(harness.state.modelManager.operations.get("op-race").state, "paused");

  // A delayed manual refresh cannot overwrite a newer control action.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-manual-race", {
    operation_id: "op-manual-race",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "downloading",
    allowed_actions: ["pause", "cancel"],
  });
  const manualRaceStarted = new Promise((resolve) => {
    manualRaceGetStarted = resolve;
  });
  const refreshPromise = harness.refreshModelOperation("op-manual-race");
  await manualRaceStarted;
  await harness.controlModelOperation("op-manual-race", "pause");
  assert.equal(
    harness.state.modelManager.operations.get("op-manual-race").state,
    "paused",
  );
  releaseManualRaceGet();
  await refreshPromise;
  assert.equal(
    harness.state.modelManager.operations.get("op-manual-race").state,
    "paused",
  );

  // A refresh started during a control POST cannot drop the control result.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-control-race", {
    operation_id: "op-control-race",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "paused",
    allowed_actions: ["resume", "cancel"],
  });
  const controlRaceStarted = new Promise((resolve) => {
    controlRacePostStarted = resolve;
  });
  const resumePromise = harness.controlModelOperation("op-control-race", "resume");
  await controlRaceStarted;
  await harness.refreshModelOperation("op-control-race");
  assert.equal(
    harness.state.modelManager.operations.get("op-control-race").state,
    "paused",
  );
  releaseControlRacePost();
  await resumePromise;
  assert.equal(
    harness.state.modelManager.operations.get("op-control-race").state,
    "downloading",
  );
  assert.equal(
    bySelector("#model-operation-list").children[0].children[0].children[1].textContent,
    "downloading",
  );
  assert.notEqual(harness.state.modelManager.pollTimer, null);

  // Two quick Resume clicks send one control POST and keep the result.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-double-resume", {
    operation_id: "op-double-resume",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "paused",
    allowed_actions: ["resume", "cancel"],
  });
  harness.renderModelOperations();
  const doubleResumeButton = bySelector("#model-operation-list")
    .children[0]
    .children[2]
    .children[0];
  assert.equal(doubleResumeButton.textContent, "Resume");
  const doubleResumeStarted = new Promise((resolve) => {
    doubleResumePostStarted = resolve;
  });
  const firstResume = doubleResumeButton.click();
  await doubleResumeStarted;
  assert.equal(
    bySelector("#model-operation-list").children[0].children[2].children[0].disabled,
    true,
  );
  await doubleResumeButton.click();
  assert.equal(doubleResumePosts, 1);
  releaseDoubleResumePost();
  await firstResume;
  assert.equal(
    harness.state.modelManager.operations.get("op-double-resume").state,
    "downloading",
  );
  assert.equal(
    bySelector("#model-operation-list").children[0].children[2].children[0].disabled,
    false,
  );
  assert.notEqual(harness.state.modelManager.pollTimer, null);

  // Polling still renders operation and catalog state when profile reload fails.
  harness.state.modelManager.operations.clear();
  harness.state.modelManager.operations.set("op-ready", {
    operation_id: "op-ready",
    kind: "model",
    bundle_id: "starter",
    variant_id: "starter-image",
    action: "install",
    state: "downloading",
    allowed_actions: ["pause", "cancel"],
  });
  harness.state.modelManager.catalog.variants[0].installed = false;
  profilesUnavailable = true;
  await harness.pollModelOperations();
  profilesUnavailable = false;
  assert.equal(harness.state.modelManager.operations.get("op-ready").state, "ready");
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[0].children[1].children.map((button) => button.textContent),
    ["Verify", "Repair"],
  );
  assert.equal(
    bySelector("#model-operation-list").children[0].children[0].children[1].textContent,
    "ready",
  );

  process.stdout.write("model manager harness passed\n");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
