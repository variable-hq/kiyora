const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const profileHelpersStart = source.indexOf("function profileDraftSignature(profile)");
const profileHelpersEnd = source.indexOf("\nfunction renderEngineProfileNote", profileHelpersStart);
const loadStart = source.indexOf("async function loadProfiles()");
const loadEnd = source.indexOf("\nfunction renderProfileHint", loadStart);
const uploadStart = source.indexOf("function maxUploads()");
const uploadEnd = source.indexOf("\nfunction profileAcceptsReference", uploadStart);
assert(profileHelpersStart > 0 && profileHelpersEnd > profileHelpersStart,
  "profile helper slice missing");
assert(loadStart > 0 && loadEnd > loadStart, "loadProfiles slice missing");
assert(uploadStart > 0 && uploadEnd > uploadStart, "reference upload slice missing");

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
    this.disabled = false;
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
}

const select = new FakeElement("select");
const generateButton = new FakeElement("button");
const nodes = {
  "#profile": select,
  "#btn-generate": generateButton,
  "#input-preview": new FakeElement("div"),
  "#drop-inner": new FakeElement("div"),
  "#dropzone": new FakeElement("div"),
  "#file-input": new FakeElement("input"),
};
const document = {
  createElement: (tag) => new FakeElement(tag),
  createTextNode: (text) => ({ nodeType: 3, textContent: text }),
};
const oldProfile = {
  id: "edit-one",
  name: "Single Reference Edit",
  available: true,
  kind: "image",
  requires_input: "image",
  max_inputs: 1,
  fields: [],
  engines: ["comfyui"],
};
const newProfile = {
  id: "edit-three",
  name: "Three Reference Edit",
  available: true,
  kind: "image",
  requires_input: "image",
  max_inputs: 3,
  fields: [],
  engines: ["comfyui", "stable_diffusion_cpp"],
};
const state = {
  engine: "comfyui",
  hiddenEngineProfiles: [],
  profileCache: { local: [oldProfile], paid: [] },
  allProfiles: [oldProfile],
  profiles: [oldProfile],
  mode: "local",
  explicitMode: false,
  modes: { paid: false },
  activeRecipeId: null,
  uploads: [],
  expectedRefs: [],
  recipeApplyToken: 0,
  referenceReplaceTarget: null,
};
select.value = oldProfile.id;

let localResponse = { engine: "comfyui", profiles: [oldProfile] };
let paidResponse = { profiles: [] };
const uploadRequests = [];
const api = (url, options = {}) => {
  if (url === "/api/profiles?mode=local") return Promise.resolve(localResponse);
  if (url === "/api/profiles?mode=paid") return Promise.resolve(paidResponse);
  if (url === "/api/uploads" && options.method === "POST") {
    return new Promise((resolve, reject) => {
      uploadRequests.push({ resolve, reject });
    });
  }
  return Promise.reject(new Error(`unexpected URL ${url}`));
};
const localStorage = {
  getItem() { return oldProfile.id; },
  setItem() {},
};
const selectedProfile = () => state.profiles.find((profile) => profile.id === select.value) || null;
let composerUploadsOnReset = null;
let renderedFields = 0;
const renderProfileFields = () => {
  renderedFields += 1;
  if (composerUploadsOnReset) {
    state.uploads = composerUploadsOnReset.slice();
    composerUploadsOnReset = null;
  }
};

const referenceApi = new Function(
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
  `${source.slice(uploadStart, uploadEnd)}
   return { invalidateRecipeApply, uploadFiles };`,
)(
  state,
  (selector) => nodes[selector] || null,
  selectedProfile,
  document,
  () => {},
  () => new FakeElement("svg"),
  () => {},
  () => {},
  api,
  (url) => url,
);
const { invalidateRecipeApply, uploadFiles } = referenceApi;

const profileDraftSignature = new Function(
  `${source.slice(profileHelpersStart, profileHelpersEnd)}
   return { profileDraftSignature, profileSupportsEngine };`,
)().profileDraftSignature;
const profileSupportsEngine = new Function(
  `${source.slice(profileHelpersStart, profileHelpersEnd)}
   return { profileDraftSignature, profileSupportsEngine };`,
)().profileSupportsEngine;

const loadProfiles = new Function(
  "api",
  "state",
  "profileSupportsEngine",
  "profileDraftSignature",
  "document",
  "$",
  "localStorage",
  "PROFILE_STORAGE",
  "selectedProfile",
  "profileModeAvailable",
  "isT2VProfile",
  "appendProfileOptions",
  "profileScope",
  "updateProfileMode",
  "activeRecipe",
  "renderRecipes",
  "invalidateRecipeApply",
  "renderProfileFields",
  "renderProfileHint",
  "renderProfileWarnings",
  "loadLoras",
  "updateComposerHint",
  "renderEngineProfileNote",
  "populateTelegramProfiles",
  `${source.slice(loadStart, loadEnd)}
   return loadProfiles;`,
)(
  api,
  state,
  profileSupportsEngine,
  profileDraftSignature,
  document,
  (selector) => nodes[selector] || null,
  localStorage,
  "kiyora.profile",
  selectedProfile,
  () => true,
  () => false,
  () => {},
  (profile) => profile.tier || "local",
  () => false,
  () => null,
  () => {},
  invalidateRecipeApply,
  renderProfileFields,
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
);

async function main() {
  // A delayed upload for the old profile must not attach to a refreshed composer
  // or slice its new references to the old profile's limit.
  const pendingUpload = uploadFiles([
    new File(["old"], "old-upload.png", { type: "image/png" }),
  ]);
  assert(uploadRequests.length === 1, "upload did not start");
  localResponse = { engine: "stable_diffusion_cpp", profiles: [oldProfile, newProfile] };
  state.modes = { paid: false };
  localStorage.getItem = () => newProfile.id;
  composerUploadsOnReset = [
    { id: "new-1", kind: "image", original_name: "one.png" },
    { id: "new-2", kind: "image", original_name: "two.png" },
    { id: "new-3", kind: "image", original_name: "three.png" },
  ];
  const beforeReload = renderedFields;
  await loadProfiles();
  assert(renderedFields > beforeReload, "profile reload did not rebuild the composer");
  assert(select.value === newProfile.id, "profile reload did not select the new profile");
  assert(state.uploads.length === 3, "reload did not stage the new composer references");

  uploadRequests.shift().resolve({
    id: "stale-upload",
    kind: "image",
    original_name: "old-upload.png",
  });
  await pendingUpload;
  assert(
    state.uploads.length === 3
      && state.uploads[0].id === "new-1"
      && state.uploads[1].id === "new-2"
      && state.uploads[2].id === "new-3",
    "delayed upload changed the refreshed composer's references",
  );

  // The same profile rebuilt with changed draft fields also owns the composer.
  state.uploads = [];
  state.expectedRefs = [];
  const secondUpload = uploadFiles([
    new File(["old"], "old-upload-2.png", { type: "image/png" }),
  ]);
  assert(uploadRequests.length === 1, "second upload did not start");
  const revisedProfile = { ...newProfile, fields: [{ key: "steps" }] };
  localResponse = {
    engine: "stable_diffusion_cpp",
    profiles: [oldProfile, revisedProfile],
  };
  composerUploadsOnReset = [
    { id: "revised-1", kind: "image", original_name: "revised.png" },
  ];
  await loadProfiles();
  assert(state.uploads.length === 1 && state.uploads[0].id === "revised-1",
    "draft change did not rebuild the composer");
  uploadRequests.shift().resolve({
    id: "stale-upload-2",
    kind: "image",
    original_name: "old-upload-2.png",
  });
  await secondUpload;
  assert(
    state.uploads.length === 1 && state.uploads[0].id === "revised-1",
    "delayed upload changed references after a profile draft change",
  );

  console.log("Profile reload upload fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
