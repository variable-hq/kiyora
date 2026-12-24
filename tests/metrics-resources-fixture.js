const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

class FakeElement {
  constructor(tag = "div") {
    this.tagName = tag;
    this._classes = new Set();
    this.dataset = {};
    this.attrs = {};
    this.children = [];
    this.style = {};
    this.textContent = "";
    this.title = "";
    this.hidden = false;
    this.parent = null;
    this.classList = {
      add: (...names) => names.forEach((name) => this._classes.add(name)),
      remove: (...names) => names.forEach((name) => this._classes.delete(name)),
      contains: (name) => this._classes.has(name),
      toggle: (name, active) => {
        const next = active ?? !this._classes.has(name);
        if (next) this._classes.add(name);
        else this._classes.delete(name);
        return next;
      },
    };
  }
  set className(value) {
    this._classes = new Set(String(value || "").split(/\s+/).filter(Boolean));
  }
  get className() {
    return [...this._classes].join(" ");
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parent = this;
      this.children.push(node);
    }
  }
  appendChild(node) { this.append(node); return node; }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() {
    if (!this.parent) return;
    this.parent.children = this.parent.children.filter((node) => node !== this);
    this.parent = null;
  }
  focus() { fakeDocument.activeElement = this; }
  setAttribute(name, value) {
    if (name === "class") this.className = value;
    else this.attrs[name] = value;
  }
  removeAttribute(name) { delete this.attrs[name]; }
  querySelector(selector) {
    if (!selector.startsWith(".")) return null;
    const name = selector.slice(1);
    for (const child of this.children) {
      if (child?._classes?.has(name)) return child;
      const nested = child?.querySelector?.(selector);
      if (nested) return nested;
    }
    return null;
  }
}

const statusGrid = new FakeElement();
const metricsGrid = new FakeElement();
const grids = [statusGrid, metricsGrid];
const fakeDocument = {
  activeElement: null,
  createElement: (tag) => new FakeElement(tag),
};
const start = source.indexOf("function renderResourceGrid(");
const end = source.indexOf("\nfunction renderResourceLine", start);
const renderResourceGrid = new Function(
  "$$",
  "document",
  "resourceSampleAge",
  "resourceNumber",
  "RESOURCE_STALE_MS",
  "formatGB",
  "hoverTip",
  `${source.slice(start, end)}; return renderResourceGrid;`,
)(
  (selector) => {
    assert(selector === "[data-resource-grid]", `unexpected grid selector: ${selector}`);
    return grids;
  },
  fakeDocument,
  (sampledAt) => Math.max(0, Math.round(Date.now() / 1000 - Number(sampledAt))),
  (value) => {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  },
  10000,
  (mb) => (Number(mb) / 1024).toFixed(1) + " GB",
  (kind, message) => {
    const tip = new FakeElement("span");
    tip.className = "hover-tip";
    tip.textContent = message;
    return tip;
  },
);

const sampledAt = Date.now() / 1000;
const sample = {
  name: "RTX 4060",
  util_pct: 42,
  vram_used_mb: 4096,
  vram_total_mb: 8192,
  temp_c: 61,
};
const ram = { used_mb: 8192, total_mb: 16384, used_pct: 50 };
renderResourceGrid(sample, ram, sampledAt);

for (const grid of grids) {
  assert(grid.children.length === 3, "resource grid should contain GPU, VRAM and RAM meters");
  const [gpu, vram, hostRam] = grid.children;
  assert(gpu.className.includes("live") && vram.className.includes("live") && hostRam.className.includes("live"), "meter should be live");
  assert(gpu.children[0].children[0].textContent === "GPU", "GPU label missing");
  assert(gpu.children[0].children[1].children[0].textContent === "42%", "GPU utilization missing");
  assert(gpu.children[1].children[0].style.width === "42%", "GPU meter width missing");
  assert(vram.children[0].children[0].textContent === "VRAM", "VRAM label missing");
  assert(vram.children[0].children[1].children[0].textContent === "4.0 / 8.0 GB", "VRAM value missing");
  assert(vram.children[1].children[0].style.width === "50%", "VRAM meter width missing");
  assert(hostRam.children[0].children[0].textContent === "RAM", "RAM label missing");
  assert(hostRam.children[0].children[1].children[0].textContent === "50%", "RAM percentage missing");
  assert(hostRam.children[1].children[0].style.width === "50%", "RAM meter width missing");
}
assert(statusGrid.children[0] !== metricsGrid.children[0], "grids should not share DOM nodes");

const firstGpu = statusGrid.children[0];
renderResourceGrid({ ...sample, util_pct: 30 }, ram, sampledAt);
assert(statusGrid.children[0] === firstGpu, "refresh should update meters in place");
assert(firstGpu.children[0].children[1].children[0].textContent === "30%", "in-place GPU update missing");
assert(firstGpu.children[1].children[0].style.width === "30%", "in-place GPU meter width missing");
assert(metricsGrid.children[0].children[0].children[1].children[0].textContent === "30%", "second grid did not update in place");

const hotSample = { ...sample, temp_c: 85 };
renderResourceGrid(hotSample, ram, sampledAt);
for (const grid of grids) {
  assert(grid.children[0].querySelector(".hover-tip"), "hot GPU warning missing");
}
const panelTip = metricsGrid.children[0].querySelector(".hover-tip");
const statusTip = statusGrid.children[0].querySelector(".hover-tip");
assert(panelTip !== statusTip, "grids should have independent warning tips");
panelTip.focus();
assert(fakeDocument.activeElement === panelTip, "warning tip did not take focus");
renderResourceGrid({ ...hotSample, util_pct: 25 }, ram, sampledAt);
assert(metricsGrid.children[0].querySelector(".hover-tip") === panelTip, "warning tip was rebuilt on refresh");
assert(statusGrid.children[0].querySelector(".hover-tip") === statusTip, "status warning tip was rebuilt on refresh");
assert(fakeDocument.activeElement === panelTip, "focused Metrics warning tip lost focus on refresh");
assert(metricsGrid.children[0].className.includes("hot"), "second grid lost its warning state");
assert(statusGrid.children[0].className.includes("hot"), "status grid lost its warning state");

console.log("Metrics resource meters fixture: PASS");
