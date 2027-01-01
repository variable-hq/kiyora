const fs = require("fs");
const path = require("path");
const vm = require("vm");

const source = fs.readFileSync(
  path.join(__dirname, "..", "static", "studio-color-palette.js"),
  "utf8",
);

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const context = { window: {}, console };
vm.createContext(context);
vm.runInContext(source, context);
const cp = context.window.KiyoraColorPalette;
assert(cp, "KiyoraColorPalette was not exposed on window");

const presets = [
  {
    id: "nordic",
    label: "Nordic",
    include: ["#F4F6F8", "#C9D1D9", "#A7C4D9", "#5B7083", "#2E3440"],
    avoid: ["#E8772E", "#D7263D"],
  },
];

let include = [];
for (const color of ["#111111", "#222222", "#333333", "#444444", "#555555", "#666666"]) {
  include = cp.addSwatch(include, color, 5);
}
assert(include.length === 5, "addSwatch did not stop at max 5");
assert(cp.addSwatch(include, "#111111", 5).length === 5, "addSwatch added a duplicate");
assert(cp.addSwatch([], "fff", 5)[0] === "#FFFFFF", "addSwatch did not normalize input");

const single = ["#F4F6F8"];
assert(cp.removeSwatch(single, 0, { min: 1 }).length === 1, "removeSwatch dropped the last include color");
assert(cp.removeSwatch(["#111111", "#222222"], 0).length === 1, "removeSwatch did not remove");

assert(cp.summary(false) === "None", "summary(false) was not None");
assert(cp.summary(null) === "None", "summary(null) was not None");
const nordic = cp.fromPreset(presets, "nordic");
assert(cp.summary(nordic) === "Nordic · 35%", "fromPreset summary mismatch");
assert(
  cp.summary({ preset: "custom", include: ["#111111", "#222222", "#333333", "#444444", "#555555"], avoid: [], strength: 35, apply: "both" })
    === "Custom · 5 colors",
  "custom summary mismatch",
);

for (const raw of ["#A7C4D9", "a7c4d9", " #a7c4d9 ", "rgb(167,196,217)", "RGB( 167, 196, 217 )"]) {
  assert(cp.parseColor(raw) === "#A7C4D9", `parseColor failed for ${raw}`);
}
assert(cp.parseColor("#abc") === "#AABBCC", "parseColor short hex mismatch");
for (const raw of ["", "banana", "#12345", "rgb(300,0,0)", "rgb(1,2)"]) {
  assert(cp.parseColor(raw) === null, `parseColor accepted ${raw}`);
}

const parsed = cp.parseColorList(
  "#fff, banana\nrgb(0, 0, 0) #fff #111 #222 #333 #444",
  5,
);
assert(
  JSON.stringify(parsed.colors) ===
    JSON.stringify(["#FFFFFF", "#000000", "#111111", "#222222", "#333333"]),
  "parseColorList colors mismatch",
);
assert(
  JSON.stringify(parsed.rejected) === JSON.stringify(["banana", "#444"]),
  "parseColorList rejected mismatch",
);

console.log("Studio color palette fixture: PASS");
