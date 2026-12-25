const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const sliceStart = source.indexOf("function maxUploads()");
const sliceEnd = source.indexOf("\nfunction profileAcceptsReference", sliceStart);
assert(sliceStart > 0 && sliceEnd > sliceStart, "reference upload slice missing");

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
    this._innerHTML = "";
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) {
    this._innerHTML = value;
    if (value === "") this.children = [];
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(type, handler) {
    (this.listeners[type] ||= []).push(handler);
  }
  click() {
    for (const handler of this.listeners.click || []) {
      handler({ stopPropagation() {} });
    }
  }
}

function findAllElements(root, predicate, found = []) {
  if (predicate(root)) found.push(root);
  for (const child of root.children || []) {
    if (child && typeof child === "object") findAllElements(child, predicate, found);
  }
  return found;
}

const preview = new FakeElement("div");
const inner = new FakeElement("div");
const dropzone = new FakeElement("div");
const fileInput = new FakeElement("input");
fileInput.clicked = 0;
fileInput.click = () => { fileInput.clicked += 1; };
const nodes = {
  "#input-preview": preview,
  "#drop-inner": inner,
  "#dropzone": dropzone,
  "#file-input": fileInput,
};
const document = {
  createElement: (tag) => new FakeElement(tag),
  createTextNode: (text) => ({ nodeType: 3, textContent: text }),
};
let profile = {
  id: "flux3_edit",
  available: true,
  kind: "image",
  requires_input: "image",
  max_inputs: 3,
};
const state = {
  uploads: [],
  expectedRefs: [],
  recipeApplyToken: 0,
  referenceReplaceTarget: null,
};
const uploadRequests = [];
const toasts = [];
const api = (url, options = {}) => {
  if (url === "/api/uploads" && options.method === "POST") {
    return new Promise((resolve, reject) => {
      uploadRequests.push({ resolve, reject });
    });
  }
  return Promise.reject(new Error(`unexpected URL ${url}`));
};

const { renderPreview, uploadFiles } = new Function(
  "state",
  "$",
  "selectedProfile",
  "document",
  "renderProfileWarnings",
  "uiIcon",
  "updateComposerHint",
  "toast",
  "api",
  "withToken",
  `${source.slice(sliceStart, sliceEnd)}
   return { renderPreview, uploadFiles };`,
)(
  state,
  (selector) => nodes[selector] || null,
  () => profile,
  document,
  () => {},
  () => new FakeElement("svg"),
  () => {},
  (text, kind = "ok") => toasts.push({ text, kind }),
  api,
  (url) => url,
);

function replaceButtons() {
  return findAllElements(
    preview,
    (node) => node.tagName === "button"
      && node.title === "Attach a replacement reference",
  );
}

async function main() {
  const first = { missing_ref: true, id: "", kind: "image", original_name: "first.png" };
  const second = { missing_ref: true, id: "", kind: "image", original_name: "second.png" };
  state.uploads = [first, second];
  state.expectedRefs = [
    { kind: "image", name: "first.png" },
    { kind: "image", name: "second.png" },
  ];
  renderPreview();
  assert(replaceButtons().length === 2, "missing references did not render Replace buttons");

  // Replace Ref 2 first; Ref 1 must stay missing until it is replaced itself.
  replaceButtons()[1].click();
  assert(state.referenceReplaceTarget === second, "Replace did not target the chosen slot");
  assert(fileInput.clicked === 1, "Replace did not open the reference picker");
  const fillSecond = uploadFiles([
    new File(["second"], "second-new.png", { type: "image/png" }),
  ]);
  assert(uploadRequests.length === 1, "replacement upload did not start");
  uploadRequests.shift().resolve({
    id: "new-second",
    kind: "image",
    original_name: "second-new.png",
  });
  await fillSecond;
  assert(state.uploads[0] === first && state.uploads[0].missing_ref === true,
    "replacing Ref 2 changed Ref 1");
  assert(state.uploads[1].id === "new-second"
      && state.uploads[1].original_name === "second-new.png",
    "the replacement file did not land in Ref 2");
  assert(state.referenceReplaceTarget === null, "replacement target was not cleared");

  renderPreview();
  assert(replaceButtons().length === 1, "only the remaining missing slot should offer Replace");
  replaceButtons()[0].click();
  assert(state.referenceReplaceTarget === first, "Ref 1 Replace did not target Ref 1");
  const fillFirst = uploadFiles([
    new File(["first"], "first-new.png", { type: "image/png" }),
  ]);
  uploadRequests.shift().resolve({
    id: "new-first",
    kind: "image",
    original_name: "first-new.png",
  });
  await fillFirst;
  assert(
    state.uploads.length === 2
      && state.uploads[0].id === "new-first"
      && state.uploads[1].id === "new-second",
    "filling Ref 1 after Ref 2 did not preserve the original reference order",
  );

  console.log("Reference slot replacement fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
