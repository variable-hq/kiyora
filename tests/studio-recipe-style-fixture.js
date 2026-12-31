const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "studio.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function element(tag) {
  return {
    tagName: tag.toUpperCase(),
    children: [],
    className: "",
    id: "",
    textContent: "",
    title: "",
    value: "",
    open: false,
    disabled: false,
    classList: {
      add() {},
      remove() {},
      toggle() {},
      contains() { return false; },
    },
    dataset: {},
    appendChild(child) { this.children.push(child); return child; },
    append(...nodes) { this.children.push(...nodes); },
    addEventListener() {},
    setAttribute() {},
  };
}

const documentMock = { createElement: element };
const STUDIO = {
  project: { id: "project-1", kind: "image" },
  recipes: [{ id: "recipe-1", name: "Anime-mize", profile: "sdxl_fast" }],
};
const state = {
  profiles: [{ id: "sdxl_fast", kind: "image", utility: false }],
};
const item = {
  id: "item-1",
  recipe_id: "recipe-1",
  recipe_name: "Anime-mize",
  params: {
    style: "Restyle this image as a cel-shaded anime frame with clean line art and flat shading. {prompt}",
    style_negative: "photo, 3d render, realistic skin texture",
  },
};

const start = source.indexOf("function renderStudioRecipe(item)");
const end = source.indexOf("\nasync function applyStudioRecipe", start);
const renderStudioRecipe = new Function(
  "document",
  "STUDIO",
  "state",
  "studioTargetMedia",
  `${source.slice(start, end)}; return renderStudioRecipe;`,
)(documentMock, STUDIO, state, () => "image");

const box = renderStudioRecipe(item);
const descendants = [];
function walk(node) {
  descendants.push(node);
  for (const child of node.children || []) walk(child);
}
walk(box);

const lists = descendants.filter((node) => node.tagName === "DL");
assert(lists.length === 1, "recipe look rows were not rendered");
const cells = lists[0].children;
const styleIndex = cells.findIndex((node) => node.tagName === "DT" && node.textContent === "Style");
assert(styleIndex >= 0, "Style row missing");
const styleValue = cells[styleIndex + 1];
assert(styleValue.tagName === "DD", "Style row has no value");
assert(styleValue.title === item.params.style, "Style title is not the full text");
assert(styleValue.textContent.endsWith("…"), "long Style was not truncated");
const negativeIndex = cells.findIndex(
  (node) => node.tagName === "DT" && node.textContent === "Style negative",
);
assert(negativeIndex >= 0, "Style negative row missing");
const negativeValue = cells[negativeIndex + 1];
assert(negativeValue.title === item.params.style_negative, "Style negative title is not full text");

const texts = descendants.map((node) => node.textContent).filter(Boolean).join(" ");
assert(!/suffix/i.test(texts), "recipe help still says suffix");
assert(texts.includes("The Style is added to the scene prompt when generating."), "Style help missing");

console.log("Studio recipe style fixture: PASS");
