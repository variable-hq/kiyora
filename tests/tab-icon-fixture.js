"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "tab-icon.js"), "utf8");

function runtime({ reducedMotion = false } = {}) {
  let time = 0;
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
  const media = {
    matches: reducedMotion,
    listeners: [],
    addEventListener(name, fn) {
      if (name === "change") this.listeners.push(fn);
    },
  };
  const window = {
    matchMedia() {
      return media;
    },
    performance: {
      now() {
        return time;
      },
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
    link: () => appended.find((node) => node.rel === "icon" && typeof node.href === "string"),
    setTime(value) {
      time = value;
    },
    tick(ms = 0) {
      time += ms;
      for (const { fn } of Array.from(intervals.values())) fn();
    },
    setReduced(value) {
      media.matches = value;
      for (const fn of media.listeners) fn();
    },
  };
}

function decode(href) {
  assert.ok(href.startsWith("data:image/svg+xml,"));
  return decodeURIComponent(href.slice("data:image/svg+xml,".length));
}

function angleOf(href) {
  const match = decode(href).match(/rotate\((-?\d+) 140 140\)/);
  assert.ok(match, "frame has a sweep angle");
  return Number(match[1]);
}

function glintX(href) {
  const match = decode(href).match(/<rect x="(-?\d+)" y="-80"/);
  return match ? Number(match[1]) : null;
}

function pulseOpacity(href) {
  const match = decode(href).match(/stroke-dashoffset="[^"]+" opacity="([^"]+)"/);
  assert.ok(match, "frame has a progress opacity");
  return Number(match[1]);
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
  assert.equal(angleOf(link.href), 0);
  assert.ok(!svg.includes("radialGradient"), "no legacy halo around the emblem");
  assert.ok(!svg.includes("#6ee7b7"));
  env.api.setProgress({ phase: "run", pct: 70 });
  const repainted = decode(link.href);
  assert.ok(repainted.includes('stroke-dashoffset="30"'), "progress repaint updates pct");
  assert.equal(angleOf(link.href), 0, "progress repaint does not advance sweep on its own");
  env.tick(600);
  assert.equal(angleOf(link.href), 90, "sweep tracks elapsed time");
  env.tick(1200);
  assert.equal(angleOf(link.href), 270, "delayed callback renders elapsed time");
  env.api.setProgress(null);
  assert.equal(env.intervals.size, 0);
  assert.ok(link.removed);
  assert.equal(env.appended.length, 3);
}

{
  const env = runtime();
  env.setTime(500);
  env.api.setProgress({ phase: "wait", pct: 0 });
  assert.ok(decode(env.link().href).includes('stroke-dashoffset="18"'));
  env.tick(800);
  assert.ok(decode(env.link().href).includes('stroke-dashoffset="-32"'));
  env.tick(800);
  assert.ok(decode(env.link().href).includes('stroke-dashoffset="-82"'));
  env.api.setProgress({ phase: "run", pct: 10 });
  env.tick(300);
  env.api.setProgress({ phase: "wait", pct: 0 });
  assert.ok(
    decode(env.link().href).includes('stroke-dashoffset="18"'),
    "re-entering wait restarts the scan",
  );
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
  env.setTime(5000);
  env.api.setProgress({ phase: "final", pct: 100 });
  assert.equal(pulseOpacity(env.link().href), 1, "decode pulse starts at full opacity");
  env.tick(600);
  assert.equal(pulseOpacity(env.link().href), 0.55);
  env.api.setProgress({ phase: "run", pct: 100 });
  env.api.setProgress({ phase: "final", pct: 100 });
  assert.equal(pulseOpacity(env.link().href), 1, "re-entering final restarts the pulse");
}

{
  const env = runtime();
  env.setTime(1000);
  env.api.setProgress({ phase: "run", pct: 20 });
  env.api.glint();
  env.api.setProgress({ phase: "run", pct: 40 });
  env.api.setProgress({ phase: "run", pct: 60 });
  assert.equal(glintX(env.link().href), -140, "progress repaints do not advance the glint");
  env.tick(200);
  assert.equal(glintX(env.link().href), -15);
  assert.equal(angleOf(env.link().href), 30);
  env.tick(600);
  assert.equal(glintX(env.link().href), null, "expired glint clears while busy");
  assert.equal(env.intervals.size, 1);
}

{
  const env = runtime();
  env.setTime(1000);
  env.api.glint();
  const link = env.link();
  assert.ok(link);
  assert.equal(glintX(link.href), -140);
  env.tick(200);
  assert.equal(glintX(link.href), -15);
  env.tick(900);
  assert.equal(env.intervals.size, 0);
  assert.ok(link.removed, "expired idle glint restores the stock icons");
  assert.equal(env.appended.length, 3);
}

{
  const env = runtime();
  env.setTime(1000);
  env.api.setProgress({ phase: "run", pct: 25 });
  env.api.glint();
  env.api.setProgress(null);
  const link = env.link();
  assert.equal(env.intervals.size, 1, "progress clear waits for the glint to finish");
  assert.ok(decode(link.href).includes('mask id="gm"'));
  env.tick(800);
  assert.equal(env.intervals.size, 0);
  assert.ok(link.removed);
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

{
  const env = runtime();
  env.setTime(1000);
  env.api.glint();
  env.tick(200);
  assert.ok(decode(env.link().href).includes('mask id="gm"'));
  env.setReduced(true);
  assert.equal(env.intervals.size, 0);
  assert.ok(env.link().removed, "reduced motion stops an idle glint");
}

{
  const env = runtime();
  env.setTime(1000);
  env.api.setProgress({ phase: "run", pct: 30 });
  env.api.glint();
  env.tick(200);
  const link = env.link();
  env.setReduced(true);
  assert.ok(!link.removed);
  assert.equal(env.intervals.size, 0);
  const svg = decode(link.href);
  assert.ok(!svg.includes('mask id="gm"'));
  assert.ok(!svg.includes('mask id="s"'));
  assert.ok(svg.includes('stroke-dashoffset="70"'));
  env.api.setProgress({ phase: "run", pct: 50 });
  assert.ok(decode(link.href).includes('stroke-dashoffset="50"'));
  assert.equal(env.intervals.size, 0);
  env.setReduced(false);
  assert.equal(env.intervals.size, 1);
}

console.log("tab icon fixture: PASS");
