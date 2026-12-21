"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const scopePath = path.resolve(process.argv[2]);
const appPath = path.resolve(process.argv[3]);

class ClassList {
  toggle(name, force) {
    this[name] = force ?? !this[name];
  }
  add() {}
  remove() {}
  contains() {
    return false;
  }
}

class Element {
  constructor() {
    this.value = "";
    this.textContent = "";
    this.innerHTML = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.title = "";
    this.classList = new ClassList();
    this.dataset = {};
    this.children = [];
  }
  appendChild(child) {
    this.children.push(child);
    return child;
  }
  append(...children) {
    this.children.push(...children);
  }
  remove() {}
  replaceChildren(...children) {
    this.children = children;
  }
  removeAttribute() {}
  setAttribute() {}
  getAttribute() {
    return null;
  }
  addEventListener() {}
  querySelector() {
    return null;
  }
  querySelectorAll() {
    return [];
  }
  contains() {
    return false;
  }
  focus() {}
  scrollTo() {}
}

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
const elements = new Map();
const getElement = (selector) => {
  if (!elements.has(selector)) elements.set(selector, new Element());
  return elements.get(selector);
};
const document = {
  body: new Element(),
  activeElement: new Element(),
  addEventListener() {},
  querySelector: getElement,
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
const toasts = [];
let status = {
  available: true,
  boot_id: "boot-a",
  provider: { id: "openai-compatible", name: "Endpoint A" },
  provider_scope: "scope-a",
  models: [{
    id: "model-a",
    name: "Model A",
    context: 32000,
    capabilities: {
      chat_stream: true,
      rewrite: true,
      vision: false,
      session_context: false,
      repository_tools: false,
    },
  }],
  defaults: { guide: "model-a", admin: "model-a" },
  capabilities: {
    chat_stream: true,
    rewrite: true,
    vision: false,
    session_context: false,
    repository_tools: false,
  },
  admin_enabled: false,
  admin: false,
  workspace: false,
  sandbox: { enabled: true },
  identity: { name: "Kira" },
  suggestions: [],
};
let chatPosts = 0;
const jsonResponse = (data) => ({
  ok: true,
  headers: { get: () => "application/json" },
  json: async () => data,
  text: async () => JSON.stringify(data),
});
const context = {
  AbortController,
  Headers,
  TextDecoder,
  URL,
  URLSearchParams,
  console,
  crypto: require("node:crypto").webcrypto,
  document,
  fetch: async (url, options) => {
    if (url === "/api/chat/status") return jsonResponse(status);
    if (url.startsWith("/api/chat/context")) {
      return jsonResponse({ context: null });
    }
    if (url === "/api/chat") {
      chatPosts += 1;
      return { ok: true, body: null, text: async () => "" };
    }
    throw new Error(`unexpected API request: ${url}`);
  },
  localStorage,
  navigator: {},
  setInterval() {},
  setTimeout,
  toast: (message, kind) => toasts.push({ message, kind }),
  window: null,
};
context.window = context;
context.globalThis = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(scopePath, "utf8"), context, {
  filename: scopePath,
});
vm.runInContext(
  fs.readFileSync(appPath, "utf8")
    + "\nglobalThis.chatCallerHarness = "
    + "{ state, loadChatStatus, ensureChatBoot, sendChat, "
    + "applySelectedModelCapabilities, updateChatCapabilities, updateChatMode };",
  context,
  { filename: appPath },
);

const harness = context.chatCallerHarness;

async function main() {
  storage.clear();
  await harness.loadChatStatus();
  assert.equal(harness.state.chat.providerScope, "scope-a");
  assert.equal(harness.state.chat.model, "model-a");
  assert.equal(harness.state.chat.capabilities.vision, false);

  getElement("#chat-input").value = "keep this input";
  harness.state.chat.messages = [{
    role: "user",
    content: "old endpoint prompt",
  }];
  harness.state.chat.sessionId = "session-a";
  status = {
    ...status,
    boot_id: "boot-a",
    provider: { id: "openai-compatible", name: "Endpoint B" },
    provider_scope: "scope-b",
    models: [{
      id: "model-b",
      name: "Model B",
      context: 64000,
      capabilities: {
        chat_stream: true,
        rewrite: true,
        vision: true,
        session_context: true,
        repository_tools: true,
      },
    }],
    defaults: { guide: "model-b", admin: "model-b" },
    capabilities: {
      chat_stream: true,
      rewrite: true,
      vision: true,
      session_context: true,
      repository_tools: true,
    },
  };

  const ready = await harness.ensureChatBoot();
  assert.equal(ready, true);
  assert.equal(harness.state.chat.providerScope, "scope-b");
  assert.equal(harness.state.chat.model, "model-b");
  assert.equal(harness.state.chat.capabilities.vision, true);
  assert.deepEqual(
    Array.from(harness.state.chat.messages),
    [],
  );
  assert.equal(harness.state.chat.sessionId, null);
  assert.equal(getElement("#chat-input").value, "keep this input");

  status = {
    ...status,
    available: false,
    provider_configure: "Open Settings to configure the endpoint.",
  };
  await harness.sendChat();
  assert.equal(chatPosts, 0);
  assert.equal(getElement("#chat-input").value, "keep this input");
  assert.equal(harness.state.chat.busy, false);

  // Model pricing and tool capability follow the selected live catalog entry.
  storage.clear();
  status = {
    available: true,
    boot_id: "boot-a",
    provider: { id: "opencode", name: "OpenCode CLI" },
    provider_scope: "scope-opencode",
    models: [
      {
        id: "tool-model",
        name: "Tool Model",
        context: 200000,
        free: true,
        capabilities: {
          chat_stream: true,
          rewrite: true,
          vision: false,
          session_context: true,
          repository_tools: true,
        },
      },
      {
        id: "text-model",
        name: "Text Model",
        context: 100000,
        free: false,
        capabilities: {
          chat_stream: true,
          rewrite: true,
          vision: false,
          session_context: true,
          repository_tools: false,
        },
      },
    ],
    defaults: { guide: "tool-model", admin: "tool-model" },
    capabilities: {
      chat_stream: true,
      rewrite: true,
      vision: false,
      session_context: true,
      repository_tools: true,
    },
    admin_enabled: true,
    admin_policy_enabled: true,
    admin: true,
    workspace: true,
    sandbox: { enabled: true },
    identity: { name: "Kira" },
    suggestions: [],
  };
  const modelSelect = getElement("#chat-model");
  modelSelect.children = [];
  await harness.loadChatStatus();
  assert.equal(modelSelect.children.length, 2);
  assert.match(modelSelect.children[0].textContent, /free/);
  assert.doesNotMatch(modelSelect.children[1].textContent, /free/);
  assert.equal(harness.state.chat.admin, true);
  assert.equal(getElement("#chat-admin").disabled, false);
  assert.equal(getElement("#chat-admin").checked, true);

  harness.state.chat.model = "text-model";
  storage.set("kiyora_chat_model", "text-model");
  harness.applySelectedModelCapabilities();
  harness.updateChatCapabilities();
  harness.updateChatMode();
  assert.equal(harness.state.chat.capabilities.repository_tools, false);
  assert.equal(harness.state.chat.admin, false);
  assert.equal(getElement("#chat-admin").disabled, true);
  assert.equal(getElement("#chat-admin").checked, false);
  assert.equal(getElement("#chat-workspace").disabled, true);
  assert.equal(getElement("#chat-workspace").checked, false);

  harness.state.chat.model = "tool-model";
  storage.set("kiyora_chat_model", "tool-model");
  harness.applySelectedModelCapabilities();
  harness.updateChatCapabilities();
  harness.updateChatMode();
  assert.equal(harness.state.chat.capabilities.repository_tools, true);
  assert.equal(getElement("#chat-admin").disabled, false);

  // Saved Admin survives before status capabilities load.
  harness.state.chat.statusLoaded = false;
  harness.state.chat.models = [];
  harness.state.chat.capabilities = {};
  harness.state.chat.admin = true;
  storage.set("kiyora_chat_admin", "1");
  harness.updateChatMode();
  assert.equal(harness.state.chat.admin, true);
  assert.equal(storage.get("kiyora_chat_admin"), "1");
  assert.equal(getElement("#chat-admin").disabled, true);

  // Admin policy stays usable when status was computed for a text-only model.
  storage.clear();
  harness.state.chat.admin = false;
  harness.state.chat.model = null;
  status = {
    available: true,
    boot_id: "boot-a",
    provider: { id: "opencode", name: "OpenCode CLI" },
    provider_scope: "scope-opencode-text",
    models: [
      {
        id: "text-model",
        name: "Text Model",
        context: 100000,
        free: true,
        capabilities: {
          chat_stream: true,
          rewrite: true,
          vision: false,
          session_context: true,
          repository_tools: false,
        },
      },
      {
        id: "tool-model",
        name: "Tool Model",
        context: 200000,
        free: false,
        capabilities: {
          chat_stream: true,
          rewrite: true,
          vision: false,
          session_context: true,
          repository_tools: true,
        },
      },
    ],
    defaults: { guide: "text-model", admin: "text-model" },
    capabilities: {
      chat_stream: true,
      rewrite: true,
      vision: false,
      session_context: true,
      repository_tools: false,
    },
    admin_enabled: false,
    admin_policy_enabled: true,
    admin: false,
    workspace: false,
    sandbox: { enabled: true },
    identity: { name: "Kira" },
    suggestions: [],
  };
  modelSelect.children = [];
  await harness.loadChatStatus();
  assert.equal(harness.state.chat.model, "text-model");
  assert.equal(getElement("#chat-admin").disabled, true);
  harness.state.chat.model = "tool-model";
  storage.set("kiyora_chat_model", "tool-model");
  harness.applySelectedModelCapabilities();
  harness.updateChatCapabilities();
  harness.updateChatMode();
  assert.equal(getElement("#chat-admin").disabled, false);

  process.stdout.write("chat caller harness passed\n");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
