const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const warnStart = source.indexOf("function renderProfileWarnings(profile)");
const warnEnd = source.indexOf("\nfunction renderProfileFields", warnStart);
const warningsEl = {
  textContent: "",
  classList: { hidden: false, toggle(name, on) { if (name === "hidden") this.hidden = on; } },
};
const state = { uploads: [{ id: "staged", kind: "image" }] };
const renderProfileWarnings = new Function(
  "state",
  "$",
  "renderEngineProfileNote",
  "attachedUploads",
  `${source.slice(warnStart, warnEnd)}; return renderProfileWarnings;`,
)(
  state,
  (selector) => (selector === "#profile-warnings" ? warningsEl : null),
  () => {},
  () => state.uploads.filter((upload) => upload && !upload.missing_ref && upload.id),
);
renderProfileWarnings({
  available: true,
  max_inputs: 0,
  requires_input: null,
});
assert(
  warningsEl.textContent.includes("stays staged but is not sent with this profile"),
  "text-only profile did not explain the staged reference",
);
assert(warningsEl.classList.hidden === false, "staged reference warning stayed hidden");

class FakeClassList {
  constructor() { this.names = new Set(); }
  add(...names) { names.forEach((name) => this.names.add(name)); }
  remove(...names) { names.forEach((name) => this.names.delete(name)); }
  contains(name) { return this.names.has(name); }
  toggle(name, active) {
    if (active) this.names.add(name);
    else this.names.delete(name);
  }
}

class FakeElement {
  constructor(tag = "div") {
    this.tagName = tag;
    this.classList = new FakeClassList();
    this.children = [];
    this.attrs = {};
    this.listeners = {};
    this.textContent = "";
    this.innerHTML = "";
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }
}

function findElement(root, predicate) {
  if (predicate(root)) return root;
  for (const child of root.children || []) {
    const found = findElement(child, predicate);
    if (found) return found;
  }
  return null;
}

const previewStart = source.indexOf("function syncReferenceSurface");
const previewEnd = source.indexOf("\nasync function uploadFiles", previewStart);
const referenceDropzone = new FakeElement("div");
const referencePreview = new FakeElement("div");
const referenceInner = new FakeElement("div");
const referenceWarnings = new FakeElement("div");
referenceDropzone.classList.add("hidden");
referencePreview.classList.add("hidden");
referenceWarnings.classList.add("hidden");
const referenceState = { uploads: [] };
const textOnlyProfile = {
  id: "sdxl_fast",
  name: "SDXL Fast",
  available: true,
  max_inputs: 0,
  requires_input: null,
  kind: "image",
};
const referenceNodes = {
  "#dropzone": referenceDropzone,
  "#input-preview": referencePreview,
  "#drop-inner": referenceInner,
  "#profile-warnings": referenceWarnings,
};
const renderReferenceWarnings = new Function(
  "state",
  "$",
  "renderEngineProfileNote",
  "attachedUploads",
  `${source.slice(warnStart, warnEnd)}; return renderProfileWarnings;`,
)(
  referenceState,
  (selector) => referenceNodes[selector] || null,
  () => {},
  () => referenceState.uploads.filter((upload) => upload && !upload.missing_ref && upload.id),
);
const { renderPreview } = new Function(
  "state",
  "$",
  "selectedProfile",
  "maxUploads",
  "document",
  "renderProfileWarnings",
  "uploadUrl",
  "uiIcon",
  "updateComposerHint",
  "attachedUploads",
  "invalidateRecipeApply",
  `${source.slice(previewStart, previewEnd)}
   return { renderPreview };`,
)(
  referenceState,
  (selector) => referenceNodes[selector] || null,
  () => textOnlyProfile,
  () => Number(textOnlyProfile.max_inputs || 0),
  { createElement: (tag) => new FakeElement(tag) },
  renderReferenceWarnings,
  (upload) => "/media/inputs/" + upload.id,
  () => new FakeElement("svg"),
  () => {},
  () => referenceState.uploads.filter((upload) => upload && !upload.missing_ref && upload.id),
  () => {},
);

renderPreview();
assert(referenceDropzone.classList.contains("hidden"), "empty text-only surface should hide the drop zone");
assert(referenceWarnings.classList.contains("hidden"), "empty text-only surface should hide the warning");

referenceState.uploads = [{ id: "attached", kind: "image", original_name: "dock.png" }];
renderPreview();
assert(!referenceDropzone.classList.contains("hidden"), "attached reference left the drop zone hidden");
assert(!referencePreview.classList.contains("hidden"), "attached reference left the preview hidden");
assert(
  referenceWarnings.textContent.includes("stays staged but is not sent with this profile"),
  "attached reference under a text-only profile did not warn",
);
assert(!referenceWarnings.classList.contains("hidden"), "attached reference warning stayed hidden");
const removeButton = findElement(
  referencePreview,
  (node) => node.tagName === "button" && node.title === "Remove",
);
assert(removeButton, "attached reference has no remove button");
removeButton.listeners.click[0]({ stopPropagation() {} });
assert(referenceState.uploads.length === 0, "remove button did not clear the reference");
assert(referenceDropzone.classList.contains("hidden"), "removed reference left the drop zone visible");
assert(referenceWarnings.classList.contains("hidden"), "removed reference left the staged warning visible");
assert(referencePreview.classList.contains("hidden"), "removed reference left the preview visible");

console.log("Staged reference fixture: PASS");
