const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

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
  const styles = new Map();
  return {
    id,
    classList: new ClassList(...(options.classes || [])),
    style: {
      setProperty(name, value) { styles.set(name, String(value)); },
      getPropertyValue(name) { return styles.get(name) || ""; },
    },
    clientWidth: options.clientWidth || 1000,
    clientHeight: options.clientHeight || 500,
    disabled: false,
    textContent: "",
    listeners,
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(listener);
    },
    fire(type, event = {}) {
      for (const listener of listeners.get(type) || []) listener(event);
    },
    querySelector(selector) {
      if (selector === "img, video" && options.media) return options.media;
      return null;
    },
    closest(selector) {
      if (selector.includes("button") && id === "button") return this;
      return null;
    },
    setPointerCapture() {},
  };
}

const media = { clientWidth: 800, clientHeight: 600 };
const monitor = element("monitor");
const surface = element("result-media", { media });
const zoomOut = element("btn-result-zoom-out");
const zoomReset = element("btn-result-zoom-reset");
const zoomIn = element("btn-result-zoom-in");
const nodes = new Map([
  ["#monitor", monitor],
  ["#result-media", surface],
  ["#btn-result-zoom-out", zoomOut],
  ["#btn-result-zoom-reset", zoomReset],
  ["#btn-result-zoom-in", zoomIn],
]);
const sliceStart = source.indexOf("function resultViewState()");
const sliceEnd = source.indexOf("\nfunction renderTransportMeta(job)", sliceStart);
const constantsStart = source.indexOf("const RESULT_ZOOM_LEVELS =");
const constantsEnd = source.indexOf("const RESULT_MAX_ZOOM", constantsStart) + "const RESULT_MAX_ZOOM = RESULT_ZOOM_LEVELS[RESULT_ZOOM_LEVELS.length - 1];".length;
const state = {};
const resizeListeners = [];
const window = {
  addEventListener(type, listener) {
    if (type === "resize") resizeListeners.push(listener);
  },
};
const load = new Function(
  "$", "state", "window",
  `${source.slice(constantsStart, constantsEnd)}
   ${source.slice(sliceStart, sliceEnd)}
   return { resultViewState, resultApplyView, resultStepZoom, resultResetView, bindResultView };`,
);
const api = load((selector) => nodes.get(selector) || null, state, window);
api.bindResultView();

assert(zoomReset.disabled && zoomReset.textContent === "100%", "reset should start disabled at 100%");
assert(!zoomOut.disabled, "zoom out should be available at 100%");

zoomOut.fire("click");
assert(state.resultView.zoom === 0.75, "zoom out did not step to 75%");
assert(surface.style.getPropertyValue("--result-zoom") === "0.75", "zoom-out transform was not applied");
assert(!monitor.classList.contains("is-zoomed"), "zoomed-out output should not enable panning");
assert(!zoomReset.disabled && zoomReset.textContent === "75%", "zoom-out controls did not update");
zoomOut.fire("click");
zoomOut.fire("click");
assert(state.resultView.zoom === 0.25 && zoomOut.disabled, "minimum zoom did not stop at 25%");
zoomReset.fire("click");
assert(state.resultView.zoom === 1 && zoomReset.disabled, "reset did not restore 100%");

zoomIn.fire("click");
assert(state.resultView.zoom === 1.25, "zoom in did not step to 125%");
assert(surface.style.getPropertyValue("--result-zoom") === "1.25", "zoom transform was not applied");
assert(monitor.classList.contains("is-zoomed"), "zoomed output was not marked");

let prevented = false;
monitor.fire("pointerdown", {
  button: 0,
  pointerId: 1,
  clientX: 500,
  clientY: 250,
  target: media,
  preventDefault() { prevented = true; },
});
assert(prevented, "pan drag did not capture the pointer gesture");
monitor.fire("pointermove", { pointerId: 1, clientX: 700, clientY: 300 });
assert(monitor.classList.contains("is-panning"), "panning class was not applied");
assert(surface.style.getPropertyValue("--result-pan-x") === "100px", "pan X was not clamped to the image edge");
assert(surface.style.getPropertyValue("--result-pan-y") === "50px", "pan Y did not follow the drag");
monitor.fire("pointerup", { pointerId: 1 });
assert(!monitor.classList.contains("is-panning"), "panning class was not cleared");

zoomOut.fire("click");
assert(state.resultView.zoom === 1, "zoom out did not return to 100%");
assert(state.resultView.panX === 0 && state.resultView.panY === 0, "zoom out did not reset pan");
assert(surface.style.getPropertyValue("--result-pan-x") === "0px", "reset pan was not rendered");

let ignored = false;
monitor.fire("pointerdown", {
  button: 0,
  pointerId: 2,
  clientX: 500,
  clientY: 250,
  target: { closest: (selector) => (selector.includes("button") ? {} : null) },
  preventDefault() { ignored = true; },
});
assert(!ignored, "pan gesture intercepted an interactive control");

for (let index = 0; index < 20; index += 1) zoomIn.fire("click");
assert(state.resultView.zoom === 5 && zoomIn.disabled, "zoom did not clamp at maximum");

api.resultResetView();
assert(state.resultView.zoom === 1, "reset did not restore 100%");
assert(!zoomOut.disabled && zoomReset.disabled, "reset did not update the controls");
assert(resizeListeners.length === 1, "resize handling was not bound");

// Zoomed videos pan from the picture, but the native control strip still takes clicks.
zoomIn.fire("click");
zoomIn.fire("click");
const videoTarget = {
  tagName: "VIDEO",
  getBoundingClientRect: () => ({ top: 0, bottom: 600, height: 600 }),
};
let videoPrevented = false;
monitor.fire("pointerdown", {
  button: 0,
  pointerId: 3,
  clientX: 500,
  clientY: 250,
  target: videoTarget,
  preventDefault() { videoPrevented = true; },
});
assert(videoPrevented, "zoomed video did not start a pan gesture");
monitor.fire("pointermove", { pointerId: 3, clientX: 550, clientY: 250 });
assert(surface.style.getPropertyValue("--result-pan-x") !== "0px", "zoomed video did not pan");
monitor.fire("pointerup", { pointerId: 3 });
api.resultResetView();
zoomIn.fire("click");
let controlsPrevented = false;
monitor.fire("pointerdown", {
  button: 0,
  pointerId: 4,
  clientX: 500,
  clientY: 580,
  target: videoTarget,
  preventDefault() { controlsPrevented = true; },
});
assert(!controlsPrevented, "pan gesture intercepted the video controls");

console.log("Result zoom and pan fixture: PASS");
