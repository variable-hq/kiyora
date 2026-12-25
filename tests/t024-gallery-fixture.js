const fs = require("fs");
const path = require("path");

const outputsSource = fs.readFileSync(
  path.join(__dirname, "..", "static", "outputs.js"),
  "utf8",
);
const appSource = fs.readFileSync(
  path.join(__dirname, "..", "static", "app.js"),
  "utf8",
);

function extract(source, startMarker, endMarker) {
  const start = source.indexOf(startMarker);
  const end = source.indexOf(endMarker, start);
  if (start < 0 || end < 0) throw new Error(`could not extract ${startMarker}`);
  return source.slice(start, end);
}

const outputHelpers = new Function(
  `${extract(
    outputsSource,
    "  function outcomeGroups(body)",
    "  function showOutcomes(body, action)",
  )}
   ${extract(
     outputsSource,
     "  function tagsFromInput(value)",
     "  function openOrganize(ids, opener)",
   )}
   return { outcomeGroups, tagsFromInput };`,
)();

const viewState = { actionable: true, view: 7, data: null };
const viewOwnership = new Function(
  "state",
  "currentItems",
  `${extract(
    outputsSource,
    "  function viewOwns(ids, view = state.view)",
    "  function visibleItems()",
  )}
   return viewOwns;`,
)(
  viewState,
  () => [{ id: "current-item" }],
);

{
  if (!viewOwnership(["current-item"], 7)) {
    throw new Error("current actionable view did not own its item");
  }
  if (viewOwnership(["old-item"], 7) || viewOwnership(["current-item"], 6)) {
    throw new Error("stale item or view generation remained actionable");
  }
  viewState.actionable = false;
  if (viewOwnership(["current-item"], 7)) {
    throw new Error("failed or pending reload left stale actions actionable");
  }
}

{
  const groups = outputHelpers.outcomeGroups({
    updated: ["ok"],
    unchanged: ["same"],
    failed: [{ id: "missing", code: "NOT_FOUND", detail: "not found" }],
  });
  if (![...groups.updated].includes("ok") ||
      ![...groups.unchanged].includes("same") ||
      groups.failed.get("missing").code !== "NOT_FOUND") {
    throw new Error("207 outcomes were not kept distinct");
  }
  const tags = outputHelpers.tagsFromInput(" hero, portrait ,,hero ");
  if (tags.join("|") !== "hero|portrait|hero") {
    throw new Error("tag parsing changed the submitted values unexpectedly");
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

async function runBulkTransitionRegression() {
  const pending = deferred();
  const state = {
    selected: new Set(["old-item"]),
    actionable: true,
    view: 1,
    data: { items: [{ id: "old-item" }] },
  };
  const statusWrites = [];
  const focusWrites = [];
  const buttons = [{ disabled: false }];
  const factory = new Function(
    "state",
    "viewOwns",
    "bulkBar",
    "request",
    "showOutcomes",
    "outcomeGroups",
    "renderSelection",
    "loadGallery",
    "toast",
    "result",
    "status",
    "setStatus",
    "updateSelectionControls",
    "mode",
    "renderResultFocus",
    `${extract(
      outputsSource,
      "  async function bulk(action)",
      "  async function reveal(id, button)",
    )}
     return bulk;`,
  );
  const bulk = factory(
    state,
    (ids, view) => state.actionable &&
      view === state.view &&
      ids.every((id) => state.data.items.some((item) => item.id === id)),
    { querySelectorAll: () => buttons },
    () => pending.promise,
    () => { throw new Error("stale bulk rendered outcomes"); },
    () => { throw new Error("stale bulk parsed outcomes"); },
    () => {},
    async () => { throw new Error("stale bulk refreshed the new view"); },
    () => {},
    { focus: () => focusWrites.push("result") },
    { focus: () => focusWrites.push("status") },
    (message) => statusWrites.push(message),
    () => {},
    "local",
    () => {},
  );

  const running = bulk("trash");
  state.view = 2;
  state.data = { items: [{ id: "new-item" }] };
  state.selected = new Set(["new-item"]);
  pending.resolve({
    updated: ["old-item"],
    unchanged: [],
    failed: [],
  });
  await running;

  if (![...state.selected].includes("new-item") || state.selected.has("old-item")) {
    throw new Error("late old bulk completion changed the new selection");
  }
  if (statusWrites.length || focusWrites.length) {
    throw new Error("late old bulk completion wrote status or stole focus");
  }
}

async function runSupersededMutationRefreshRegressions() {
  const state = {
    selected: new Set(["old-item"]),
    actionable: true,
    view: 1,
    data: { items: [{ id: "old-item" }] },
  };
  const refresh = deferred();
  const writes = [];
  const buttons = [{ disabled: false }];
  const bulkFactory = new Function(
    "state",
    "viewOwns",
    "bulkBar",
    "request",
    "showOutcomes",
    "outcomeGroups",
    "renderSelection",
    "loadGallery",
    "toast",
    "result",
    "status",
    "setStatus",
    "updateSelectionControls",
    "mode",
    "renderResultFocus",
    `${extract(
      outputsSource,
      "  async function bulk(action)",
      "  async function reveal(id, button)",
    )}
     return bulk;`,
  );
  const bulk = bulkFactory(
    state,
    (ids, view) => state.actionable &&
      view === state.view &&
      ids.every((id) => state.data.items.some((item) => item.id === id)),
    { querySelectorAll: () => buttons },
    async () => ({ updated: ["old-item"], unchanged: [], failed: [] }),
    () => ({ updated: new Set(["old-item"]), unchanged: new Set(), failed: new Map() }),
    () => {},
    () => {},
    () => refresh.promise,
    () => writes.push("toast"),
    { focus: () => writes.push("result-focus") },
    { focus: () => writes.push("status-focus") },
    () => writes.push("status"),
    () => {},
    "local",
    () => {},
  );
  const bulkRun = bulk("trash");
  await Promise.resolve();
  await Promise.resolve();
  state.view = 2;
  state.data = { items: [{ id: "new-item" }] };
  state.selected = new Set(["new-item"]);
  state.request = 2;
  refresh.resolve(1);
  await bulkRun;
  if (writes.length) {
    throw new Error(`superseded bulk refresh wrote feedback: ${writes.join(",")}`);
  }
  if (!state.selected.has("new-item")) {
    throw new Error("superseded bulk refresh changed new selection");
  }

  const moveState = {
    selected: new Set(["old-item"]),
    actionable: true,
    view: 1,
    request: 1,
    data: { items: [{ id: "old-item" }] },
  };
  const moveRefresh = deferred();
  const moveWrites = [];
  const moveFactory = new Function(
    "state",
    "viewOwns",
    "request",
    "escapeId",
    "showOutcomes",
    "loadGallery",
    "toast",
    "mode",
    `${extract(
      outputsSource,
      "  async function moveItem(id, action, button)",
      "  async function bulk(action)",
    )}
     return moveItem;`,
  );
  const move = moveFactory(
    moveState,
    (ids, view) => moveState.actionable &&
      view === moveState.view &&
      ids.every((id) => moveState.data.items.some((item) => item.id === id)),
    async () => ({ changed: true }),
    encodeURIComponent,
    () => {},
    () => moveRefresh.promise,
    () => moveWrites.push("toast"),
    "local",
  );
  const moving = move("old-item", "trash", { disabled: false, focus() {} });
  await Promise.resolve();
  await Promise.resolve();
  moveState.view = 2;
  moveState.request = 2;
  moveState.data = { items: [{ id: "new-item" }] };
  moveState.selected = new Set(["new-item"]);
  moveRefresh.resolve(1);
  await moving;
  if (moveWrites.length || !moveState.selected.has("new-item")) {
    throw new Error("superseded single-move refresh wrote feedback or changed new selection");
  }
}

async function runOrganizeTransitionRegressions() {
  const pending = deferred();
  const state = {
    actionable: true,
    view: 3,
    data: { items: [{ id: "old-item" }] },
    selected: new Set(),
    organizeToken: 4,
    organizeView: 3,
    organizeIds: ["old-item"],
  };
  let requests = 0;
  let closes = 0;
  const error = {
    textContent: "",
    classList: {
      add() {},
      remove() {},
    },
    focus() {},
  };
  const submit = { disabled: false };
  const dialog = { open: true };
  const form = {
    querySelector() { return submit; },
  };
  const folder = { value: "Folder" };
  const tags = { value: "hero" };
  const viewOwns = (ids, view) =>
    state.actionable &&
    view === state.view &&
    ids.every((id) => state.data.items.some((item) => item.id === id));
  const factory = new Function(
    "state",
    "viewOwns",
    "dialog",
    "organizeForm",
    "organizeFolder",
    "organizeTags",
    "organizeError",
    "tagsFromInput",
    "request",
    "escapeId",
    "closeOrganize",
    "currentResultIds",
    "showOutcomes",
    "loadGallery",
    "toast",
    "result",
    "status",
    "mode",
    `${extract(
      outputsSource,
      "  async function organizeSubmit(event)",
      "  async function moveItem(id, action, button)",
    )}
     return organizeSubmit;`,
  );
  const organizeSubmit = factory(
    state,
    viewOwns,
    dialog,
    form,
    folder,
    tags,
    error,
    (value) => value.split(",").map((item) => item.trim()).filter(Boolean),
    () => {
      requests += 1;
      return pending.promise;
    },
    encodeURIComponent,
    () => { closes += 1; dialog.open = false; },
    (body) => body.ids || [],
    () => { throw new Error("stale organize rendered outcomes"); },
    async () => { throw new Error("stale organize refreshed the new view"); },
    () => {},
    { focus() {} },
    { focus() {} },
    "local",
  );

  state.view = 4;
  state.data = { items: [{ id: "new-item" }] };
  await organizeSubmit({ preventDefault() {} });
  if (requests !== 0 || !submit.disabled ||
      !error.textContent.includes("gallery view changed")) {
    throw new Error("stale organize submitted before validating its opening view");
  }

  state.view = 3;
  state.data = { items: [{ id: "old-item" }] };
  submit.disabled = false;
  error.textContent = "";
  const running = organizeSubmit({ preventDefault() {} });
  state.view = 4;
  state.data = { items: [{ id: "new-item" }] };
  state.organizeToken = 5;
  pending.resolve({ changed: true });
  await running;
  if (closes !== 0) {
    throw new Error("late organize completion closed a reopened dialog");
  }

  const feedbackRefresh = deferred();
  const feedbackWrites = [];
  const feedbackState = {
    actionable: true,
    view: 1,
    request: 1,
    data: { items: [{ id: "old-item" }] },
    selected: new Set(["old-item"]),
    organizeToken: 10,
    organizeView: 1,
    organizeIds: ["old-item"],
  };
  dialog.open = true;
  let feedbackCloseToken = feedbackState.organizeToken;
  const closeFeedbackDialog = (token) => {
    if (token !== feedbackState.organizeToken) return feedbackState.organizeToken;
    feedbackState.organizeToken += 1;
    feedbackState.organizeView = null;
    feedbackState.organizeIds = [];
    dialog.open = false;
    feedbackCloseToken = feedbackState.organizeToken;
    return feedbackCloseToken;
  };
  const feedbackSubmit = new Function(
    "state",
    "viewOwns",
    "dialog",
    "organizeForm",
    "organizeFolder",
    "organizeTags",
    "organizeError",
    "tagsFromInput",
    "request",
    "escapeId",
    "closeOrganize",
    "currentResultIds",
    "showOutcomes",
    "loadGallery",
    "toast",
    "result",
    "status",
    "mode",
    `${extract(
      outputsSource,
      "  async function organizeSubmit(event)",
      "  async function moveItem(id, action, button)",
    )}
     return organizeSubmit;`,
  )(
    feedbackState,
    (ids, view) => feedbackState.actionable &&
      view === feedbackState.view &&
      ids.every((id) => feedbackState.data.items.some((item) => item.id === id)),
    dialog,
    form,
    folder,
    tags,
    error,
    (value) => [value],
    async () => ({ changed: true }),
    encodeURIComponent,
    closeFeedbackDialog,
    (body) => body.ids || ["old-item"],
    () => ({
      updated: new Set(["old-item"]),
      unchanged: new Set(),
      failed: new Map(),
    }),
    () => feedbackRefresh.promise,
    () => feedbackWrites.push("toast"),
    { focus: () => feedbackWrites.push("result-focus") },
    { focus: () => feedbackWrites.push("status-focus") },
    "local",
  );
  const feedbackRun = feedbackSubmit({ preventDefault() {} });
  await Promise.resolve();
  await Promise.resolve();
  feedbackState.view = 2;
  feedbackState.request = 2;
  feedbackState.data = { items: [{ id: "new-item" }] };
  feedbackState.selected = new Set(["new-item"]);
  feedbackRefresh.resolve(1);
  await feedbackRun;
  if (feedbackWrites.length || !feedbackState.selected.has("new-item")) {
    throw new Error("superseded organize refresh wrote feedback or changed new selection");
  }
}

function runOrganizeDialogResetRegression() {
  const state = {
    actionable: true,
    view: 1,
    data: { items: [{ id: "item", gallery_folder: "Old", gallery_tags: ["hero"] }] },
    organizeToken: 0,
    organizeView: null,
    organizeIds: [],
    organizeReturnFocus: null,
  };
  const submit = { disabled: true };
  const folder = { value: "", focus() {} };
  const tags = { value: "" };
  const error = {
    textContent: "stale",
    classList: { add() {}, remove() {} },
  };
  const dialog = {
    open: false,
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
  const form = { querySelector() { return submit; } };
  const factory = new Function(
    "state",
    "viewOwns",
    "currentItems",
    "organizeForm",
    "organizeFolder",
    "organizeTags",
    "organizeError",
    "dialog",
    `${extract(
      outputsSource,
      "  function openOrganize(ids, opener)",
      "  async function organizeSubmit(event)",
    )}
     return { openOrganize, closeOrganize };`,
  );
  const controls = factory(
    state,
    (ids, view) => view === state.view && ids.every((id) => id === "item"),
    () => state.data.items,
    form,
    folder,
    tags,
    error,
    dialog,
  );
  controls.openOrganize(["item"], { focus() {} });
  if (!dialog.open || submit.disabled) {
    throw new Error("fresh Organize dialog did not reset Save");
  }
  const actualCancelHandler = () => controls.closeOrganize();
  actualCancelHandler({ type: "click" });
  if (dialog.open) throw new Error("actual Cancel handler did not close Organize");

  submit.disabled = true;
  controls.openOrganize(["item"], { focus() {} });
  if (!dialog.open || submit.disabled || error.textContent !== "") {
    throw new Error("Cancel then reopen did not reset Organize controls");
  }
  submit.disabled = true;
  controls.closeOrganize();
  controls.openOrganize(["item"], { focus() {} });
  if (!dialog.open || submit.disabled) {
    throw new Error("successful-save then reopen did not reset Save");
  }
}

const transitionRegressions = Promise.all([
  runBulkTransitionRegression(),
  runSupersededMutationRefreshRegressions(),
  runOrganizeTransitionRegressions(),
]);
runOrganizeDialogResetRegression();

const handoffFunctions = extract(
  appSource,
  "function profileAcceptsReference",
  "\n/* ---------- jobs ---------- */",
);

function handoffRun({
  mode = "local",
  storedMode = mode,
  kind = "image",
  currentProfile = null,
  profiles = [],
  uploads = [],
} = {}) {
  const state = {
    mode,
    uploads: [...uploads],
    activeRecipeId: null,
    profiles,
  };
  const select = { value: currentProfile?.id || "" };
  const notices = [];
  let removedUrlMarker = false;
  let renderedFields = 0;
  let renderedPreview = 0;
  const stored = {
    mode: storedMode,
    upload: {
      id: "registered-upload",
      kind,
      original_name: `${kind}-reference.png`,
    },
  };
  const storage = new Map([["kiyora_gallery_reference", JSON.stringify(stored)]]);
  const factory = new Function(
    "state",
    "selectedProfile",
    "location",
    "sessionStorage",
    "URLSearchParams",
    "updateUrl",
    "toast",
    "$",
    "activeRecipe",
    "renderRecipes",
    "renderProfileFields",
    "renderPreview",
    "GALLERY_HANDOFF_KEY",
    "attachedUploads",
    "invalidateRecipeApply",
    "placeReferenceUpload",
    `${handoffFunctions}
     return { profileAcceptsReference, consumeGalleryReference };`,
  );
  const helpers = factory(
    state,
    () => profiles.find((profile) => profile.id === select.value) || null,
    { search: "?reference=gallery" },
    {
      getItem(key) { return storage.has(key) ? storage.get(key) : null; },
      removeItem(key) { storage.delete(key); },
    },
    URLSearchParams,
    (patch) => { removedUrlMarker = patch.reference === null; },
    (message, type) => notices.push({ message, type }),
    (selector) => selector === "#profile" ? select : null,
    () => null,
    () => {},
    () => { renderedFields += 1; },
    () => { renderedPreview += 1; },
    "kiyora_gallery_reference",
    () => state.uploads.filter((upload) => upload && !upload.missing_ref && upload.id),
    () => {},
    (upload) => {
      const slot = state.uploads.findIndex((item) => item?.missing_ref);
      if (slot >= 0) {
        state.uploads[slot] = upload;
        return slot + 1;
      }
      state.uploads.push(upload);
      return state.uploads.length;
    },
  );
  helpers.consumeGalleryReference();
  return {
    state,
    select,
    notices,
    removedUrlMarker,
    renderedFields,
    renderedPreview,
    storage,
  };
}

{
  const current = {
    id: "text-only",
    available: true,
    utility: false,
    kind: "image",
    requires_input: null,
    max_inputs: 0,
  };
  const edit = {
    id: "image-edit",
    available: true,
    utility: false,
    kind: "image",
    requires_input: "image",
    max_inputs: 4,
  };
  const result = handoffRun({ currentProfile: current, profiles: [current, edit] });
  if (result.select.value !== current.id ||
      result.state.uploads.length !== 1 ||
      result.state.uploads[0].id !== "registered-upload") {
    throw new Error("image handoff did not stage the reference without switching profile");
  }
  if (!result.removedUrlMarker || result.renderedFields !== 0 ||
      result.renderedPreview !== 1 || result.storage.size !== 0) {
    throw new Error("handoff did not clear transient state and rerender preview");
  }
  if (result.notices.at(-1)?.type !== "ok" ||
      !result.notices.at(-1).message.includes("Choose a profile")) {
    throw new Error("text-only handoff did not explain choosing a reference profile");
  }
}

{
  const result = handoffRun({ mode: "paid", storedMode: "local" });
  if (result.state.uploads.length ||
      result.notices.at(-1)?.type !== "error" ||
      !result.notices.at(-1).message.includes("scope changed")) {
    throw new Error("cross-scope handoff was not rejected");
  }
}

{
  const incompatible = {
    id: "video-edit",
    available: true,
    utility: false,
    kind: "video",
    requires_input: "video",
    max_inputs: 2,
  };
  const result = handoffRun({
    currentProfile: incompatible,
    profiles: [incompatible],
    kind: "image",
  });
  if (result.select.value !== incompatible.id ||
      result.state.uploads.length !== 1 ||
      result.state.uploads[0].kind !== "image" ||
      result.notices.at(-1)?.type !== "ok" ||
      !result.notices.at(-1).message.includes("Choose a profile")) {
    throw new Error("incompatible handoff did not stage the reference without switching");
  }
}

{
  const i2v = {
    id: "wan_i2v",
    available: true,
    utility: false,
    kind: "image",
    requires_input: "image",
    max_inputs: 1,
  };
  const vace = {
    id: "vace_edit",
    available: true,
    utility: false,
    kind: "video",
    requires_input: "video",
    max_inputs: 4,
  };
  const result = handoffRun({
    kind: "video",
    currentProfile: i2v,
    profiles: [i2v, vace],
  });
  if (result.select.value !== i2v.id ||
      result.state.uploads.length !== 1 ||
      result.state.uploads[0].kind !== "video" ||
      !result.notices.at(-1)?.message.includes("Choose a profile")) {
    throw new Error("video handoff switched a compatible image profile");
  }
}

{
  const i2v = {
    id: "wan_i2v",
    available: true,
    utility: false,
    kind: "image",
    requires_input: "image",
    max_inputs: 1,
  };
  const result = handoffRun({
    kind: "video",
    currentProfile: i2v,
    profiles: [i2v],
  });
  if (result.select.value !== i2v.id ||
      result.state.uploads.length !== 1 ||
      result.state.uploads[0].kind !== "video" ||
      result.notices.at(-1)?.type !== "ok" ||
      !result.notices.at(-1).message.includes("Choose a profile")) {
    throw new Error("video handoff with only Wan I2V did not stage the reference");
  }
}

{
  const full = {
    id: "single-edit",
    available: true,
    utility: false,
    kind: "image",
    requires_input: "image",
    max_inputs: 1,
  };
  const existing = { id: "existing", kind: "image" };
  const result = handoffRun({
    currentProfile: full,
    profiles: [full],
    uploads: [existing],
  });
  if (result.select.value !== full.id ||
      result.state.uploads.length !== 1 ||
      result.state.uploads[0].id !== "registered-upload") {
    throw new Error("single-reference capacity did not replace the draft reference");
  }
}

transitionRegressions
  .then(() => {
    console.log("gallery 207 outcomes and Create reference handoff fixture: PASS");
  })
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
