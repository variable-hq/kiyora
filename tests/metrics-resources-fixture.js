const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

class FakeElement {
  constructor(tag = "div") {
    this.tagName = tag;
    this.className = "";
    this.textContent = "";
    this.children = [];
    this.attrs = {};
    this.style = {};
    this.title = "";
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  setAttribute(name, value) { this.attrs[name] = value; }
  replaceChildren(...nodes) { this.children = [...nodes]; }
}

const statusGrid = new FakeElement();
const metricsGrid = new FakeElement();
const grids = [statusGrid, metricsGrid];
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
  { createElement: (tag) => new FakeElement(tag) },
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
    tip.textContent = message;
    return tip;
  },
);

const sampledAt = Date.now() / 1000;
renderResourceGrid(
  {
    name: "RTX 4060",
    util_pct: 42,
    vram_used_mb: 4096,
    vram_total_mb: 8192,
    temp_c: 61,
  },
  {
    used_mb: 8192,
    total_mb: 16384,
    used_pct: 50,
  },
  sampledAt,
);

for (const grid of grids) {
  assert(grid.children.length === 2, "resource grid should contain GPU and RAM meters");
  const gpu = grid.children[0];
  const ram = grid.children[1];
  assert(gpu.className.includes("live") && ram.className.includes("live"), "meter should be live");
  assert(gpu.children[0].children[0].textContent === "GPU", "GPU label missing");
  assert(gpu.children[0].children[1].children[0].textContent === "42%", "GPU utilization missing");
  assert(gpu.children[1].children[0].style.width === "42%", "GPU meter width missing");
  assert(ram.children[0].children[0].textContent === "RAM", "RAM label missing");
  assert(ram.children[0].children[1].children[0].textContent === "50%", "RAM percentage missing");
  assert(ram.children[1].children[0].style.width === "50%", "RAM meter width missing");
}
assert(statusGrid.children[0] !== metricsGrid.children[0], "grids should not share DOM nodes");

console.log("Metrics resource meters fixture: PASS");
