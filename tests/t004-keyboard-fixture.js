const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

class ClassList {
  constructor(...names) { this.names = new Set(names); }
  add(...names) { names.forEach((name) => this.names.add(name)); }
  remove(...names) { names.forEach((name) => this.names.delete(name)); }
  contains(name) { return this.names.has(name); }
  toggle(name, active) {
    if (active) this.names.add(name);
    else this.names.delete(name);
  }
}

function element(id, active = null) {
  return {
    id,
    classList: new ClassList(...(active === null ? [] : [active])),
    inert: false,
    hidden: false,
    isConnected: true,
    attrs: {},
    children: [],
    parentElement: null,
    focusable: true,
    getClientRects() { return this.hidden || this.classList.contains("hidden") ? [] : [{}]; },
    closest(selector) {
      if (selector.includes(".hidden") && this.classList.contains("hidden")) return this;
      if (selector.includes("[hidden]") && this.hidden) return this;
      return this.parentElement ? this.parentElement.closest(selector) : null;
    },
    contains(target) {
      return target === this || this.children.some((child) => child.contains(target));
    },
    focus() { document.activeElement = this; },
    setAttribute(name, value) { this.attrs[name] = value; },
    querySelectorAll() { return this.children.filter((child) => child.focusable !== false); },
    appendChild(child) {
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    replaceChildren() { this.children = []; },
  };
}

const body = element("body");
const header = element("header");
const view = element("view-create");
const toast = element("toasts");
const stopped = element("kiyora-stopped", "hidden");
const stoppedMessage = element("kiyora-stopped-message");
const announcer = element("chat-announcer");
announcer.focusable = false;
const scrim = element("chat-scrim", "hidden");
const drawer = element("chat-drawer", "hidden");
const opener = element("btn-chat");
const input = element("chat-input");
const close = element("btn-chat-close");
const send = element("btn-chat-send");
drawer.children = [close, input, send, announcer];
for (const child of drawer.children) child.parentElement = drawer;
body.children = [header, view, stopped, toast, scrim, drawer];
for (const child of body.children) child.parentElement = body;

const nodes = new Map([
  ["#chat-drawer", drawer],
  ["#chat-scrim", scrim],
  ["#btn-chat", opener],
  ["#chat-input", input],
  ["#chat-announcer", announcer],
  ["#kiyora-stopped", stopped],
  ["#kiyora-stopped-message", stoppedMessage],
]);

const document = {
  body,
  activeElement: opener,
  getElementById() { return null; },
  createElement(tag) { return element(tag); },
};

const state = {
  chat: { unread: true, errorNotice: true },
};
const $ = (selector) => nodes.get(selector);
const updateChatIndicator = () => {};
const syncPhoneTabs = () => {};
const updateUrl = () => {};
const scrollChat = () => {};
const refreshChatContext = () => {};
const loadChatSuggestions = () => {};

const captureStart = source.indexOf("function kiyoraViewStripAssistant");
const captureEnd = source.indexOf("\nasync function shareKiyoraView", captureStart);
const stripCaptureOverlay = new Function(
  `${source.slice(captureStart, captureEnd)}; return kiyoraViewStripAssistant;`,
)();
function removable(id, markup) {
  return {
    id,
    removed: false,
    markup,
    remove() { this.removed = true; },
  };
}
const captureCopy = {
  overlay: [removable("chat-drawer", "<aside>drawer</aside>"), removable("chat-scrim", "<button>scrim</button>")],
  querySelectorAll(selector) {
    if (selector !== "#chat-drawer, #chat-scrim") throw new Error("unexpected capture selector");
    return this.overlay;
  },
};
stripCaptureOverlay(captureCopy);
const serializedCapture = [
  "<body><main id=\"view-create\">workspace</main>",
  ...captureCopy.overlay.filter((node) => !node.removed).map((node) => node.markup),
  "</body>",
].join("");
if (!serializedCapture.includes("view-create") || serializedCapture.includes("chat-")) {
  throw new Error("serialized capture did not preserve workspace and remove Kira overlays");
}

const tabStart = source.indexOf("function setCreateTab");
const tabEnd = source.indexOf("\n/* ---------- history / metrics / health ----------", tabStart);
const tabPanels = {
  "create-panel-history": element("create-panel-history"),
  "create-panel-metrics": element("create-panel-metrics"),
  "create-panel-recipes": element("create-panel-recipes"),
};
const tabs = ["history", "metrics", "recipes"].map((name) => ({
  dataset: { createTab: name },
  classList: new ClassList(),
  tabIndex: -1,
  attrs: {},
  setAttribute(key, value) { this.attrs[key] = value; },
  getAttribute(key) {
    if (key !== "aria-controls") return null;
    return `create-panel-${name}`;
  },
  focus() { this.focused = true; },
}));
const tabDocument = { getElementById: (id) => tabPanels[id] };
const tabState = { createTab: "history" };
const $$ = (selector) => selector === "[data-create-tab]" ? tabs : [];
const tray = element("recipes-tray");
const tabQuery = (selector) => selector === "#recipes-tray" ? tray : null;
const loadTabFunctions = new Function(
  "state", "$$", "$", "document", "loadMetrics", "refreshResources", "loadRecipes",
  `${source.slice(tabStart, tabEnd)}
   return { setCreateTab, handleCreateTabKeydown };`,
);
const tabFunctions = loadTabFunctions(
  tabState, $$, tabQuery, tabDocument, () => {}, () => {}, () => {},
);
tabFunctions.setCreateTab("history");
for (const panel of [tabPanels["create-panel-metrics"], tabPanels["create-panel-recipes"]]) {
  if (!panel.hidden || !panel.classList.contains("hidden")) {
    throw new Error("inactive tab panel remains focusable");
  }
}
let tabPrevented = false;
tabFunctions.handleCreateTabKeydown({
  key: "ArrowRight",
  currentTarget: tabs[0],
  preventDefault() { tabPrevented = true; },
});
if (!tabPrevented || tabState.createTab !== "metrics" || !tabs[1].focused) {
  throw new Error("ArrowRight did not activate and focus Metrics");
}
if (tabPanels["create-panel-metrics"].hidden || tabPanels["create-panel-metrics"].classList.contains("hidden")) {
  throw new Error("selected Metrics panel is not focusable");
}
if (!tabPanels["create-panel-history"].hidden) throw new Error("History remained active");

const start = source.indexOf("let chatReturnFocus");
const end = source.indexOf("\n/* ---------- wiring ----------", start);
const load = new Function(
  "state", "$", "document", "updateChatIndicator", "updateUrl", "scrollChat",
  "refreshChatContext", "loadChatSuggestions", "syncPhoneTabs",
  `${source.slice(start, end)}
   return { openChat, closeChat, handleChatKeyboard };`,
);
const { openChat, closeChat, handleChatKeyboard } = load(
  state, $, document, updateChatIndicator, updateUrl, scrollChat,
  refreshChatContext, loadChatSuggestions, syncPhoneTabs,
);

openChat();
if (header.inert || view.inert || stopped.inert || toast.inert) {
  throw new Error("assistant open should not inert background controls");
}
if (document.activeElement !== input) throw new Error("drawer did not focus its input");
if (drawer.classList.contains("hidden")) throw new Error("drawer did not open");
const announceStart = source.indexOf("function announceChat");
const announceEnd = source.indexOf("\nfunction formatMs", announceStart);
const announceChat = new Function(
  "$", "document", `${source.slice(announceStart, announceEnd)}; return announceChat;`,
)($, document);
announceChat("Image attached");
if (announcer.children.length !== 1 || announcer.children[0].textContent !== "Image attached") {
  throw new Error("Kira announcement did not stay in the active modal");
}

send.focus();
handleChatKeyboard({ key: "Tab", shiftKey: false, preventDefault() {} });
if (document.activeElement !== close) throw new Error("Tab did not wrap to the first control");
close.focus();
handleChatKeyboard({ key: "Tab", shiftKey: true, preventDefault() {} });
if (document.activeElement !== send) throw new Error("Shift+Tab did not wrap to the last control");

let escapePrevented = false;
handleChatKeyboard({
  key: "Escape",
  shiftKey: false,
  preventDefault() { escapePrevented = true; },
});
if (!escapePrevented) throw new Error("Escape was not prevented");
if (!drawer.classList.contains("hidden")) throw new Error("Escape did not close drawer");
if (document.activeElement !== opener) throw new Error("focus did not return to opener");
if (header.inert || view.inert || stopped.inert || toast.inert) {
  throw new Error("background should stay clickable");
}

openChat();
close.focus();
closeChat();
if (document.activeElement !== opener) throw new Error("close did not restore opener focus");

openChat();
const stoppedStart = source.indexOf("let kiyoraStoppedInertElements");
const stoppedEnd = source.indexOf("\nasync function stopKiyora", stoppedStart);
const stoppedFunctions = new Function(
  "$", "document", "closeChat",
  `${source.slice(stoppedStart, stoppedEnd)}
   return { showKiyoraStopped, hideKiyoraStopped };`,
)($, document, closeChat);
stoppedFunctions.showKiyoraStopped("Service stopped");
if (!drawer.classList.contains("hidden") || !scrim.classList.contains("hidden")) {
  throw new Error("stopped overlay did not close Kira");
}
if (stopped.classList.contains("hidden") || document.activeElement !== stopped) {
  throw new Error("stopped overlay did not take focus");
}
if (!header.inert || !view.inert || !toast.inert || !drawer.inert || !scrim.inert) {
  throw new Error("covered controls remain active under stopped overlay");
}
if (stopped.inert) throw new Error("stopped overlay is inert");
stoppedFunctions.hideKiyoraStopped();
if (header.inert || view.inert || toast.inert || drawer.inert || scrim.inert) {
  throw new Error("stopped overlay did not release inert background");
}
console.log("chat overlay keyboard fixture: PASS");
