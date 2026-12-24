const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
  path.join(__dirname, "..", "static", "compare.js"),
  "utf8",
);

class ClassList {
  constructor(...names) { this.names = new Set(names); }
  add(...names) { names.forEach((name) => this.names.add(name)); }
  remove(...names) { names.forEach((name) => this.names.delete(name)); }
  contains(name) { return this.names.has(name); }
  toggle(name, active) {
    const next = active === undefined ? !this.names.has(name) : Boolean(active);
    if (next) this.names.add(name);
    else this.names.delete(name);
    return next;
  }
}

function element(id, options = {}) {
  const listeners = new Map();
  const styleValues = new Map();
  return {
    id,
    dataset: { ...(options.dataset || {}) },
    classList: new ClassList(...(options.classes || [])),
    style: {
      clipPath: "",
      left: "",
      setProperty(name, value) { styleValues.set(name, String(value)); },
      getPropertyValue(name) { return styleValues.get(name) || ""; },
    },
    clientWidth: options.clientWidth || 1000,
    clientHeight: options.clientHeight || 500,
    disabled: false,
    textContent: options.textContent || "",
    innerHTML: "",
    children: [],
    listeners,
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(listener);
    },
    fire(type, event = {}) {
      for (const listener of listeners.get(type) || []) listener(event);
    },
    closest(selector) {
      if (selector === "#compare-divider" && id === "compare-divider") return this;
      return null;
    },
    getBoundingClientRect() {
      return { left: 100, top: 0, width: 1000, height: 500 };
    },
    setPointerCapture() {},
    releasePointerCapture() {},
    focus() {},
    appendChild() {},
    replaceChildren() {},
    setAttribute(name, value) { this[name] = value; },
  };
}

const nodes = new Map([
  ["#compare-modal", element("compare-modal", { classes: ["hidden"] })],
  ["#compare-stage", element("compare-stage", { dataset: { mode: "overlay" } })],
  ["#compare-media-b", element("compare-media-b")],
  ["#compare-img-a", element("compare-img-a")],
  ["#compare-img-b", element("compare-img-b")],
  ["#compare-pane-b", element("compare-pane-b")],
  ["#compare-range", element("compare-range")],
  ["#compare-divider", element("compare-divider")],
  ["#compare-label-a", element("compare-label-a")],
  ["#compare-label-b", element("compare-label-b")],
  ["#compare-meta", element("compare-meta")],
  ["#compare-actions", element("compare-actions", { classes: ["hidden"] })],
  ["#btn-compare-zoom-out", element("btn-compare-zoom-out")],
  ["#btn-compare-zoom-reset", element("btn-compare-zoom-reset")],
  ["#btn-compare-zoom-in", element("btn-compare-zoom-in")],
  ["#btn-compare-swap", element("btn-compare-swap")],
  ["#btn-compare-clear", element("btn-compare-clear")],
  ["#btn-close-compare", element("btn-close-compare")],
  ["#compare-chip-a", element("compare-chip-a")],
  ["#compare-chip-b", element("compare-chip-b")],
  ["#btn-compare-open", element("btn-compare-open")],
  ["#compare-tray", element("compare-tray", { classes: ["hidden"] })],
]);
nodes.get("#compare-range").value = "50";

const modeButtons = ["overlay", "side", "diff"].map((mode) =>
  element("compare-mode-" + mode, { dataset: { compareMode: mode } }),
);
const ready = [];
let resizeListener = null;
const document = {
  createElement(tag) { return element(tag); },
  createTextNode(text) { return { textContent: text }; },
  querySelector(selector) { return nodes.get(selector) || null; },
  querySelectorAll(selector) {
    return selector === "#compare-modal [data-compare-mode]" ? modeButtons : [];
  },
  addEventListener(type, listener) {
    if (type === "DOMContentLoaded") ready.push(listener);
  },
};
const window = {
  addEventListener(type, listener) {
    if (type === "resize") resizeListener = listener;
  },
};
const state = {
  compare: { a: null, b: null, zoom: 1, panX: 0, panY: 0 },
};
const $ = (selector) => nodes.get(selector) || null;
const $$ = (selector) => document.querySelectorAll(selector);

vm.runInNewContext(source, {
  state,
  $,
  $$,
  document,
  window,
  withToken: (value) => value,
  toast() {},
  shortText: (value) => value,
  jobTitle: () => "Job",
  formatMs: (value) => String(value),
  console,
});
for (const listener of ready) listener();

const stage = nodes.get("#compare-stage");
const zoomIn = nodes.get("#btn-compare-zoom-in");
const zoomOut = nodes.get("#btn-compare-zoom-out");
const zoomReset = nodes.get("#btn-compare-zoom-reset");
const divider = nodes.get("#compare-divider");
const mediaB = nodes.get("#compare-media-b");

const assert = (condition, message) => {
  if (!condition) throw new Error(message);
};

assert(!zoomOut.disabled, "zoom out should be available at 100%");
assert(zoomReset.disabled, "reset should start disabled at 100%");
assert(zoomReset.textContent === "100%", "zoom reset should show 100%");

zoomOut.fire("click");
assert(state.compare.zoom === 0.75, "zoom out did not step to 75%");
assert(stage.style.getPropertyValue("--compare-zoom") === "0.75", "zoom-out transform was not applied");
assert(!stage.classList.contains("is-zoomed"), "zoomed-out stage should not enable panning");
assert(!zoomReset.disabled && zoomReset.textContent === "75%", "zoom-out controls did not update");
zoomOut.fire("click");
assert(state.compare.zoom === 0.5, "zoom out did not step to 50%");
zoomOut.fire("click");
assert(state.compare.zoom === 0.25, "zoom out did not reach 25%");
assert(zoomOut.disabled, "minimum zoom did not disable zoom out");
assert(!zoomReset.disabled && zoomReset.textContent === "25%", "reset should remain available at minimum zoom");
zoomReset.fire("click");
assert(state.compare.zoom === 1, "reset did not restore 100% from zoomed-out state");
assert(zoomReset.disabled && zoomReset.textContent === "100%", "reset did not settle at 100%");

zoomIn.fire("click");
assert(state.compare.zoom === 1.25, "zoom in did not step to 125%");
assert(stage.style.getPropertyValue("--compare-zoom") === "1.25", "zoom transform was not applied");
assert(stage.classList.contains("is-zoomed"), "zoomed stage was not marked");
assert(!zoomOut.disabled && zoomReset.textContent === "125%", "zoom controls did not update");

let prevented = false;
stage.fire("pointerdown", {
  button: 0,
  pointerId: 1,
  clientX: 500,
  clientY: 250,
  target: stage,
  preventDefault() { prevented = true; },
});
assert(prevented, "pan drag did not capture the pointer gesture");
stage.fire("pointermove", { pointerId: 1, clientX: 700, clientY: 300 });
assert(stage.classList.contains("is-panning"), "panning class was not applied");
assert(stage.style.getPropertyValue("--compare-pan-x") === "125px", "pan X was not clamped to the image edge");
assert(stage.style.getPropertyValue("--compare-pan-y") === "50px", "pan Y did not follow the drag");
stage.fire("pointerup", { pointerId: 1 });
assert(!stage.classList.contains("is-panning"), "panning class was not cleared");

zoomOut.fire("click");
assert(state.compare.zoom === 1, "zoom out did not return to 100%");
assert(state.compare.panX === 0 && state.compare.panY === 0, "zoom out did not reset pan");
assert(stage.style.getPropertyValue("--compare-pan-x") === "0px", "reset pan was not rendered");
assert(!zoomOut.disabled && zoomReset.disabled, "returning to 100% should keep zoom out available and disable reset");

for (let index = 0; index < 20; index += 1) zoomIn.fire("click");
assert(state.compare.zoom === 5, "zoom did not clamp at maximum");
assert(zoomIn.disabled, "maximum zoom did not disable zoom in");

stage.fire("pointerdown", {
  button: 0,
  pointerId: 2,
  clientX: 500,
  clientY: 250,
  target: divider,
});
stage.fire("pointermove", { pointerId: 2, clientX: 350, clientY: 250 });
assert(mediaB.style.clipPath === "inset(0 0 0 25%)", "overlay divider did not clip pane B");
assert(stage.style.getPropertyValue("--compare-pan-x") === "0px", "divider drag panned the image");
stage.fire("pointerup", { pointerId: 2 });

zoomReset.fire("click");
assert(state.compare.zoom === 1, "reset did not restore 100%");
assert(!zoomOut.disabled && zoomReset.disabled, "reset did not update the controls");
assert(typeof resizeListener === "function", "resize handling was not bound");

console.log("Compare zoom and pan fixture: PASS");
