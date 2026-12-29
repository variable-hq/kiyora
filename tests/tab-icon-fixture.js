"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "tab-icon.js"), "utf8");

function runtime({ reducedMotion = false } = {}) {
  const stockNodes = ["svg", "png"].map((name) => ({
    name,
    removed: false,
    remove() {
      this.removed = true;
    },
  }));
  const appended = [];
  const head = {
    appendChild(node) {
      appended.push(node);
      return node;
    },
  };
  let intervalId = 0;
  const intervals = new Map();
  const media = { matches: reducedMotion };
  const window = {
    matchMedia() {
      return media;
    },
    setInterval(fn, ms) {
      intervalId += 1;
      intervals.set(intervalId, { fn, ms });
      return intervalId;
    },
    clearInterval(id) {
      intervals.delete(id);
    },
  };
  const document = {
    querySelectorAll(selector) {
      assert.equal(selector, 'link[rel~="icon"]');
      return stockNodes;
    },
    createElement(tag) {
      assert.equal(tag, "link");
      return {
        rel: "",
        type: "",
        href: "",
        removed: false,
        remove() {
          this.removed = true;
        },
      };
    },
    head,
  };
  vm.runInNewContext(source, { window, document });
  return {
    api: window.KiyoraTabIcon,
    stockNodes,
    appended,
    intervals,
    media,
    link: () => appended.find((node) => node.rel === "icon" && typeof node.href === "string"),
    tick() {
      for (const { fn } of Array.from(intervals.values())) fn();
    },
  };
}

function decode(href) {
  assert.ok(href.startsWith("data:image/svg+xml,"));
  return decodeURIComponent(href.slice("data:image/svg+xml,".length));
}

{
  const env = runtime();
  env.api.setProgress({ phase: "run", pct: 50 });
  const link = env.link();
  assert.ok(link);
  assert.equal(env.intervals.size, 1);
  assert.equal([...env.intervals.values()][0].ms, 200);
  assert.ok(env.stockNodes.every((node) => node.removed));
  const svg = decode(link.href);
  assert.ok(svg.includes("M 32.80 68.24"), "uses the current emblem geometry");
  assert.ok(svg.includes('stroke-dashoffset="50"'));
  assert.ok(svg.includes('mask id="s"'));
  assert.ok(svg.includes("rotate(0 140 140)"));
  assert.ok(!svg.includes("radialGradient"), "no legacy halo around the emblem");
  assert.ok(!svg.includes("#6ee7b7"));
  env.tick();
  env.tick();
  env.tick();
  assert.ok(decode(link.href).includes("rotate(90 140 140)"), "sweep advances every 200 ms");
  env.api.setProgress(null);
  assert.equal(env.intervals.size, 0);
  assert.ok(link.removed);
  assert.equal(env.appended.length, 3);
}

{
  const env = runtime();
  env.api.setProgress({ phase: "wait", pct: 0 });
  const svg = decode(env.link().href);
  assert.ok(svg.includes('stroke-dasharray="18 200"'));
  assert.ok(svg.includes('stroke-dashoffset="18"'));
}

{
  const env = runtime();
  env.api.setProgress({ phase: "fail", pct: 40 });
  const svg = decode(env.link().href);
  assert.ok(svg.includes("#fb7185"));
  assert.ok(svg.includes('stroke-dashoffset="60"'));
  assert.ok(!svg.includes('mask id="s"'), "failure stops the sweep");
}

{
  const env = runtime();
  env.api.setProgress({ phase: "final", pct: 100 });
  assert.ok(decode(env.link().href).includes('opacity="1"'));
  env.tick();
  env.tick();
  env.tick();
  assert.ok(decode(env.link().href).includes('opacity="0.55"'));
}

{
  const env = runtime();
  env.api.glint();
  const link = env.link();
  assert.ok(link);
  assert.ok(decode(link.href).includes('mask id="gm"'));
  assert.ok(decode(link.href).includes('x="-140"'));
  env.tick();
  env.tick();
  env.tick();
  assert.equal(env.intervals.size, 1, "glint holds the tab icon while it plays");
  env.tick();
  assert.equal(env.intervals.size, 0);
  assert.ok(link.removed);
  assert.equal(env.appended.length, 3);
}

{
  const env = runtime();
  env.api.setProgress({ phase: "run", pct: 25 });
  env.api.glint();
  env.api.setProgress(null);
  assert.equal(env.intervals.size, 1, "progress clear waits for the glint to finish");
  env.tick();
  env.tick();
  env.tick();
  env.tick();
  assert.equal(env.intervals.size, 0);
}

{
  const env = runtime({ reducedMotion: true });
  env.api.setProgress({ phase: "run", pct: 50 });
  assert.equal(env.intervals.size, 0);
  assert.ok(!decode(env.link().href).includes('mask id="s"'));
  env.api.setProgress(null);
  env.api.glint();
  assert.equal(env.intervals.size, 0);
  assert.equal(
    env.appended.filter((node) => node.rel === "icon").length,
    1,
    "reduced motion does not start a glint",
  );
}

console.log("tab icon fixture: PASS");
