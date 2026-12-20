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
    return this.listeners.click?.({ target: this });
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
  if (url === "/api/setup/preview") {
    const body = JSON.parse(options.body);
    return jsonResponse({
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
    if (body.variant_id === "starter-heavy" && body.action === "verify") {
      return jsonResponse({
        detail: {
          code: "FOLDER_FILESYSTEM_AUTHORITY_UNKNOWN",
          message: "The selected ComfyUI model folder is not safely writable.",
        },
      }, 409);
    }
    throw new Error(`unexpected model operation ${options.body}`);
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
    + "controlModelOperation, renderModelOperations, createModelOperation};",
  context,
  { filename: appPath },
);

const harness = context.modelManagerHarness;

async function main() {
  await harness.loadModels();
  assert.equal(harness.state.modelManager.selected.has("starter-image"), true);
  assert.equal(bySelector("#model-manager-list").children.length, 3);
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[0].children[1].children.map((button) => button.textContent),
    ["Verify", "Install", "Repair"],
  );
  assert.deepEqual(
    bySelector("#model-manager-list")
      .children[1].children[1].children.map((button) => button.textContent),
    ["Verify", "Repair", "Install"],
  );
  const unsupportedButtons = bySelector("#model-manager-list")
    .children[2].children[1].children;
  assert.deepEqual(
    unsupportedButtons.map((button) => button.textContent),
    ["Verify", "Install", "Repair"],
  );
  assert.deepEqual(
    unsupportedButtons.map((button) => button.disabled),
    [false, true, true],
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
  process.stdout.write("model manager harness passed\n");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
