const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(
  path.join(__dirname, "..", "static", "studio-region.js"),
  "utf8",
);

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("const MIN = 0.02;");
const end = source.indexOf("let dialog = null;", start);
assert(start > 0 && end > start, "plain helper slice missing");
const { thinLassoPoints, lassoResult, describe } = new Function(
  `${source.slice(start, end)}; return { thinLassoPoints, lassoResult, describe };`,
)();

const dense = [];
for (let i = 0; i <= 40; i += 1) dense.push({ x: 0.01 + i * 0.001, y: 0.5 });
const thinned = thinLassoPoints(dense);
assert(thinned.length === 9, `expected 9 kept points, got ${thinned.length}`);
assert(thinned[0].x === dense[0].x, "first point was dropped");
for (let i = 1; i < thinned.length; i += 1) {
  const gap = Math.hypot(thinned[i].x - thinned[i - 1].x, thinned[i].y - thinned[i - 1].y);
  assert(gap >= 0.004999, `kept points closer than 0.005: ${gap}`);
}

const spread = [];
for (let i = 0; i < 1000; i += 1) {
  spread.push({ x: (i % 50) / 50, y: Math.floor(i / 50) / 20 });
}
const capped = thinLassoPoints(spread);
assert(capped.length === 200, `expected 200 capped points, got ${capped.length}`);
assert(capped[0].x === spread[0].x && capped[0].y === spread[0].y, "cap dropped the first point");

assert(lassoResult([{ x: 0.2, y: 0.2 }], "job:a") === null, "one point should be null");
assert(
  lassoResult([{ x: 0.2, y: 0.2 }, { x: 0.6, y: 0.6 }], "job:a") === null,
  "two points should be null",
);
const scribble = [
  { x: 0.2, y: 0.2 },
  { x: 0.21, y: 0.2 },
  { x: 0.2, y: 0.6 },
];
assert(lassoResult(scribble, "job:a") === null, "a 0.01-wide scribble should be null");

const triangle = [
  { x: 0.2, y: 0.3 },
  { x: 0.6, y: 0.3 },
  { x: 0.2, y: 0.7 },
];
const region = lassoResult(triangle, "job:a");
assert(region.shape === "lasso", "triangle did not produce a lasso region");
assert(
  region.x === 0.2 && region.y === 0.3 && region.w === 0.4 && region.h === 0.4,
  "triangle bbox was wrong",
);
assert(
  JSON.stringify(region.points) === JSON.stringify([[0.2, 0.3], [0.6, 0.3], [0.2, 0.7]]),
  "triangle points were not rounded arrays",
);

const label = describe(region, { width: 1000, height: 500 });
assert(label.startsWith("Free-drawn · "), `lasso description was wrong: ${label}`);

console.log("Studio area lasso fixture: PASS");
