const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const helperStart = source.indexOf("function nextRecipeApplyToken");
const helperEnd = source.indexOf("\nfunction uploadUrl", helperStart);
const moveStart = source.indexOf("function moveUpload(index, delta)");
const moveEnd = source.indexOf("\nfunction syncReferenceSurface", moveStart);
const recipeStart = source.indexOf("function deselectRecipe(recipe)");
const recipeEnd = source.indexOf("\nfunction currentRecipePayload", recipeStart);
const uploadStart = source.indexOf("async function uploadFiles(fileList)");
const uploadEnd = source.indexOf("\nfunction profileAcceptsReference", uploadStart);
assert(helperStart > 0 && helperEnd > helperStart, "recipe helper slice missing");
assert(moveStart > 0 && moveEnd > moveStart, "moveUpload slice missing");
assert(recipeStart > 0 && recipeEnd > recipeStart, "recipe apply slice missing");
assert(uploadStart > 0 && uploadEnd > uploadStart, "uploadFiles slice missing");

const elements = {
  "#profile": {
    value: "",
    options: [{ value: "flux3_edit", disabled: false }],
  },
  "#negative": { value: "" },
  "#lora-mode": { value: "off" },
  "#prompt": { value: "" },
  "#recipes-tray": { open: true },
  "#file-input": { click() {} },
  "#btn-generate": { disabled: false, textContent: "" },
  "#notify-discord": { checked: false },
  "#notify-telegram": { checked: false },
};
const $ = (selector) => elements[selector] || null;
const document = {
  getElementById() {
    return null;
  },
};
const localStorage = { setItem() {} };
const state = {
  activeRecipeId: null,
  recipeApplyToken: 0,
  expectedRefs: [],
  uploads: [],
  recipeFormSubmit: null,
  allProfiles: [{ id: "flux3_edit", name: "FLUX 3 Edit" }],
  modes: { paid: false },
  fields: [],
  presetPicks: {},
  sizeManual: false,
  dimsRequest: 0,
  loraPicks: {},
  loraReasons: {},
  recipes: [],
};
const toasts = [];
const uploads = {
  a: { id: "a", original_name: "a.png", kind: "image" },
  b: { id: "b", original_name: "b.png", kind: "image" },
  c: { id: "c", original_name: "c.png", kind: "image" },
  d: { id: "d", original_name: "d.png", kind: "image" },
  ok: { id: "ok", original_name: "pose.png", kind: "image" },
  u1: { id: "u1", original_name: "first.png", kind: "image" },
  u3: { id: "u3", original_name: "third.png", kind: "image" },
  pooled: { id: "pooled", original_name: "lighting.png", kind: "image" },
};
const pending = {};
const immediate = {};
const uploadRequests = [];
const jobRequests = [];
let profileMax = 3;

function api(url, options = {}) {
  if (url === "/api/jobs" && options.method === "POST") {
    jobRequests.push(options.json || null);
    return Promise.resolve({ id: "job123", status: "queued", outputs: [] });
  }
  if (url === "/api/uploads" && options.method === "POST") {
    return new Promise((resolve, reject) => {
      uploadRequests.push({ resolve, reject });
    });
  }
  if (!url.startsWith("/api/uploads/")) {
    return Promise.reject(new Error(`unexpected URL ${url}`));
  }
  const id = decodeURIComponent(url.slice("/api/uploads/".length));
  if (id in immediate) {
    const result = immediate[id];
    return result instanceof Error ? Promise.reject(result) : Promise.resolve(result);
  }
  return new Promise((resolve, reject) => {
    pending[id] = { resolve, reject };
  });
}

const load = new Function(
  "state",
  "$",
  "document",
  "localStorage",
  "api",
  "toast",
  "selectedProfile",
  "profileScope",
  "updateProfileMode",
  "renderProfileFields",
  "refreshScopeData",
  "setWeightsMode",
  "syncPresetSegment",
  "syncPresetDims",
  "renderLoraPanel",
  "renderPreview",
  "updateComposerHint",
  "renderRecipes",
  "WEIGHT_KEYS",
  "PROFILE_STORAGE",
  `${source.slice(helperStart, helperEnd)}
   ${source.slice(moveStart, moveEnd)}
   ${source.slice(recipeStart, recipeEnd)}
   ${source.slice(uploadStart, uploadEnd)}
   return {
     applyRecipe,
     deselectRecipe,
     moveUpload,
     resolveRecipeUploads,
     missingRecipeRefLabels,
     recipeRefLabels,
     invalidateRecipeApply,
     uploadFiles,
   };`,
);
const {
  applyRecipe,
  deselectRecipe,
  moveUpload,
  missingRecipeRefLabels,
  recipeRefLabels,
  invalidateRecipeApply,
  uploadFiles,
} = load(
  state,
  $,
  document,
  localStorage,
  api,
  (text, kind = "ok") => toasts.push({ text, kind }),
  () => ({ id: elements["#profile"].value, max_inputs: profileMax, requires_input: "image" }),
  () => "local",
  () => false,
  () => {
    state.expectedRefs = [];
    state.uploads = state.uploads.filter((upload) => !upload?.missing_ref);
  },
  async () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  new Set(["checkpoint", "unet", "clip"]),
  "kiyora.profile",
);

const genStart = source.indexOf("function styleHasOwnText");
const genEnd = source.indexOf("\nfunction stopWatching", genStart);
assert(genStart > 0 && genEnd > genStart, "generate slice missing");
const generateToasts = [];
const generateLoad = new Function(
  "state",
  "$",
  "document",
  "toast",
  "selectedProfile",
  "activeRecipe",
  "confirm",
  "attachedUploads",
  "uploadsMatchRecipe",
  "recipeRefLabels",
  "currentBackend",
  "modeLabel",
  "confirmPaidRun",
  "api",
  "collectParams",
  "selectedLoras",
  "trackLatestJob",
  "renderJob",
  "watchJob",
  "updateUrl",
  "loadHistory",
  "refreshPaidStatus",
  "renderGenerateLabel",
  `${source.slice(genStart, genEnd)}
   return { generate, styleHasOwnText };`,
);
const { generate, styleHasOwnText } = generateLoad(
  state,
  $,
  document,
  (text, kind = "ok") => generateToasts.push({ text, kind }),
  () => ({
    id: "flux3_edit",
    name: "FLUX 3 Edit",
    max_inputs: 0,
    requires_input: null,
    prompt_optional: false,
    tier: "standard",
  }),
  () => state.recipes.find((entry) => entry.id === state.activeRecipeId) || null,
  () => true,
  () => [],
  () => true,
  () => "Ref 1",
  () => ({ id: "local" }),
  () => "Local",
  () => true,
  api,
  () => ({}),
  () => [],
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
  () => {},
);

function recipe(id, prompt, references = [], style = "") {
  return { id, name: id, profile: "flux3_edit", prompt, references, style };
}

async function main() {
  // A slower apply must not overwrite references staged by the newer recipe.
  const applyA = applyRecipe(recipe("A", "Prompt A", [
    { kind: "image", name: "a.png", upload_id: "a" },
  ]));
  const applyB = applyRecipe(recipe("B", "Prompt B", [
    { kind: "image", name: "b.png", upload_id: "b" },
  ]));
  pending.b.resolve(uploads.b);
  await applyB;
  assert(state.uploads.length === 1 && state.uploads[0].id === "b", "recipe B did not stage its upload");
  pending.a.resolve(uploads.a);
  await applyA;
  assert(state.activeRecipeId === "B", "delayed recipe A changed the active recipe");
  assert(elements["#prompt"].value === "Prompt B", "delayed recipe A changed the prompt");
  assert(state.uploads.length === 1 && state.uploads[0].id === "b", "delayed recipe A overwrote B's references");

  // Deselecting while a lookup is in flight cancels the stale reference commit.
  const recipeC = recipe("C", "Prompt C", [
    { kind: "image", name: "c.png", upload_id: "c" },
  ]);
  const applyC = applyRecipe(recipeC);
  deselectRecipe(recipeC);
  pending.c.resolve(uploads.c);
  await applyC;
  assert(state.activeRecipeId === null, "deselected recipe became active after its lookup resolved");
  assert(state.uploads.length === 1 && state.uploads[0].id === "b", "delayed apply overwrote references after deselection");
  assert(elements["#prompt"].value === "", "deselect did not clear the prompt after a delayed apply");

  // Manual reference edits keep ownership while the recipe lookup is pending.
  state.uploads = [uploads.b, uploads.a];
  state.expectedRefs = [];
  const applyD = applyRecipe(recipe("D", "Prompt D", [
    { kind: "image", name: "d.png", upload_id: "d" },
  ]));
  moveUpload(0, 1);
  assert(state.uploads[0].id === "a" && state.uploads[1].id === "b", "manual reference move failed");
  pending.d.resolve(uploads.d);
  await applyD;
  assert(state.uploads.length === 2 && state.uploads[0].id === "a" && state.uploads[1].id === "b",
    "delayed apply overwrote manually edited references");

  // Partially available recipes restore each usable pointer in saved order and
  // leave explicit replacement slots for the rest.
  state.uploads = [];
  state.expectedRefs = [];
  immediate.ok = uploads.ok;
  await applyRecipe(recipe("mixed", "Mixed", [
    { kind: "image", name: "pose.png", upload_id: "ok" },
    { kind: "image", name: "lighting.png" },
  ]));
  assert(state.uploads.length === 2, "mixed recipe did not create both reference slots");
  assert(state.uploads[0].id === "ok", "mixed recipe did not restore the usable pointer");
  assert(state.uploads[1].missing_ref === true && state.uploads[1].original_name === "lighting.png",
    "mixed recipe did not mark the name-only reference for replacement");
  assert(
    missingRecipeRefLabels().join(",") === "Ref 2 lighting.png",
    `mixed recipe missing labels were wrong: ${missingRecipeRefLabels().join(",")}`,
  );
  assert(
    toasts.at(-1).text.includes("replace Ref 2 lighting.png"),
    `mixed recipe toast did not name the replacement: ${toasts.at(-1).text}`,
  );

  // Multiple usable pointers stay aligned around a missing middle slot.
  state.uploads = [];
  state.expectedRefs = [];
  immediate.u1 = uploads.u1;
  immediate.u3 = uploads.u3;
  await applyRecipe(recipe("ordered", "Ordered", [
    { kind: "image", name: "first.png", upload_id: "u1" },
    { kind: "image", name: "second.png" },
    { kind: "image", name: "third.png", upload_id: "u3" },
  ]));
  assert(
    state.uploads[0].id === "u1"
      && state.uploads[1].missing_ref === true
      && state.uploads[1].original_name === "second.png"
      && state.uploads[2].id === "u3",
    "partially restored references lost their saved order",
  );
  assert(
    recipeRefLabels() === "Ref 1 first.png, Ref 2 second.png, Ref 3 third.png",
    "recipe labels did not preserve saved order",
  );

  // A missing upload record (404) becomes a replacement slot instead of resolving.
  state.uploads = [];
  state.expectedRefs = [];
  immediate.gone = Object.assign(new Error("Not Found"), { status: 404 });
  await applyRecipe(recipe("gone", "Gone", [
    { kind: "image", name: "gone.png", upload_id: "gone" },
  ]));
  assert(state.uploads.length === 1 && state.uploads[0].missing_ref === true,
    "missing upload record still resolved as a usable reference");
  assert(state.uploads[0].original_name === "gone.png", "missing record lost its saved name");
  assert(missingRecipeRefLabels().join(",") === "Ref 1 gone.png", "missing record label was wrong");

  // A name-only reference can still reuse a matching attached upload in order.
  state.uploads = [uploads.pooled];
  state.expectedRefs = [];
  await applyRecipe(recipe("pool", "Pool", [
    { kind: "image", name: "pose.png", upload_id: "ok" },
    { kind: "image", name: "lighting.png" },
  ]));
  assert(
    state.uploads[0].id === "ok" && state.uploads[1].id === "pooled" && !state.uploads[1].missing_ref,
    "name-only reference did not reuse the matching attached upload",
  );
  assert(missingRecipeRefLabels().length === 0, "reused recipe references still reported missing");

  // A delayed upload must not fill a replacement slot on a newer recipe.
  state.uploads = [];
  state.expectedRefs = [];
  profileMax = 3;
  const delayedUpload = uploadFiles([
    new File(["late"], "late.png", { type: "image/png" }),
  ]);
  assert(uploadRequests.length === 1, "manual upload did not start");
  await applyRecipe(recipe("later", "Later", [
    { kind: "image", name: "first.png" },
    { kind: "image", name: "second.png" },
  ]));
  assert(
    state.uploads.length === 2
      && state.uploads.every((upload) => upload.missing_ref)
      && state.uploads[0].original_name === "first.png"
      && state.uploads[1].original_name === "second.png",
    "later recipe did not stage its replacement slots",
  );
  uploadRequests.shift().resolve(uploads.late);
  await delayedUpload;
  assert(
    state.uploads.length === 2
      && state.uploads.every((upload) => upload.missing_ref)
      && state.uploads[0].original_name === "first.png"
      && state.uploads[1].original_name === "second.png",
    "delayed upload filled a newer recipe's replacement slot",
  );

  // A delayed upload must not overwrite references after recipe unselect.
  state.uploads = [];
  state.expectedRefs = [];
  const unselectRecipe = recipe("unselect", "Unselect", [
    { kind: "image", name: "pose.png", upload_id: "ok" },
    { kind: "image", name: "lighting.png" },
  ]);
  await applyRecipe(unselectRecipe);
  assert(state.uploads.length === 2 && state.uploads[1].missing_ref === true,
    "unselect recipe did not stage its mixed references");
  const delayedAfterUnselect = uploadFiles([
    new File(["late"], "late-unselect.png", { type: "image/png" }),
  ]);
  deselectRecipe(unselectRecipe);
  uploadRequests.shift().resolve(uploads.late);
  await delayedAfterUnselect;
  assert(
    state.uploads.length === 1
      && state.uploads[0].id === "ok"
      && state.expectedRefs.length === 0,
    "delayed upload changed references after recipe unselect",
  );

  // A delayed upload under a narrower profile must not trim a newer profile's references.
  state.uploads = [];
  state.expectedRefs = [];
  profileMax = 1;
  const narrowUpload = uploadFiles([
    new File(["late"], "late-narrow.png", { type: "image/png" }),
  ]);
  profileMax = 3;
  state.uploads = [uploads.a, uploads.b, uploads.c];
  state.expectedRefs = [];
  invalidateRecipeApply();
  uploadRequests.shift().resolve(uploads.late);
  await narrowUpload;
  assert(
    state.uploads.length === 3
      && state.uploads[0].id === "a"
      && state.uploads[1].id === "b"
      && state.uploads[2].id === "c",
    "delayed upload trimmed newer profile references with the old limit",
  );

  // A style-only recipe leaves the prompt box empty and sends the style separately.
  state.activeRecipeId = null;
  state.recipes = [];
  state.uploads = [];
  state.expectedRefs = [];
  elements["#prompt"].value = "";
  const styled = recipe("styled", "", [], "anime {prompt}");
  state.recipes.push(styled);
  await applyRecipe(styled);
  assert(state.activeRecipeId === "styled", "style-only recipe did not become active");
  assert(elements["#prompt"].value === "", "style-only recipe changed the prompt box");
  assert(styleHasOwnText("anime {prompt}"), "style text was not recognised");
  assert(!styleHasOwnText("{prompt}"), "placeholder-only style counted as text");
  jobRequests.length = 0;
  await generate();
  assert(jobRequests.length === 1, "style-only generate did not post a job");
  assert(jobRequests[0].style === "anime {prompt}", "generate did not send the recipe style");
  assert(jobRequests[0].prompt === "", "generate did not keep the empty user prompt");

  // A placeholder-only style with an empty box is rejected before posting.
  const placeholderOnly = recipe("placeholder-only", "", [], "{prompt}");
  state.recipes.push(placeholderOnly);
  state.activeRecipeId = placeholderOnly.id;
  elements["#prompt"].value = "";
  jobRequests.length = 0;
  generateToasts.length = 0;
  await generate();
  assert(jobRequests.length === 0, "placeholder-only style still posted a job");
  assert(
    generateToasts.some((entry) => entry.text === "Write a prompt first."),
    "placeholder-only style did not show the prompt toast",
  );

  // Deselecting a recipe with user-typed text leaves that text alone.
  const textRecipe = recipe("deselect-text", "Starter prompt");
  state.recipes.push(textRecipe);
  await applyRecipe(textRecipe);
  elements["#prompt"].value = "my own words";
  deselectRecipe(textRecipe);
  assert(elements["#prompt"].value === "my own words", "deselect cleared user-typed text");
  assert(state.activeRecipeId === null, "deselect did not clear the active recipe");

  console.log("Recipe apply fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
