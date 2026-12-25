const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("async function navigateResult(direction)");
const end = source.indexOf("\nfunction setCreateTab", start);
const state = {
  // Only the current History page is loaded here; result navigation must not
  // be limited to it.
  historyJobs: [{ id: "latest" }, { id: "middle" }],
  currentJob: { id: "middle" },
};
const navs = {
  middle: {
    jobId: "middle",
    loaded: true,
    newer: { id: "latest" },
    older: { id: "past-page" },
  },
  latest: {
    jobId: "latest",
    loaded: true,
    newer: null,
    older: { id: "middle" },
  },
  "past-page": {
    jobId: "past-page",
    loaded: true,
    newer: { id: "middle" },
    older: { id: "end" },
  },
  end: {
    jobId: "end",
    loaded: true,
    newer: { id: "past-page" },
    older: null,
  },
};
const opened = [];
let activeClasses = new Set(["is-active"]);
let overlayOpen = false;
const body = { tagName: "BODY" };
const resultSection = {
  tagName: "SECTION",
  classList: {
    contains: (name) => activeClasses.has(name),
    add: (name) => activeClasses.add(name),
    remove: (name) => activeClasses.delete(name),
  },
  contains(node) {
    return node === resultSection;
  },
};
const fakeDocument = {
  activeElement: resultSection,
  body,
  querySelector(selector) {
    if (selector === ".stagecol.result") return resultSection;
    if (selector === "#view-create") {
      return { classList: { contains: () => false } };
    }
    if (selector.includes("dialog[open]")) return overlayOpen ? {} : null;
    return null;
  },
};
const load = new Function(
  "state",
  "openHistoryJob",
  "ensureResultNav",
  "document",
  `${source.slice(start, end)}
   return { navigateResult, handleResultKeydown, handleResultSectionKeydown, handleResultDocumentKeydown };`,
);
const {
  navigateResult,
  handleResultKeydown,
  handleResultSectionKeydown,
  handleResultDocumentKeydown,
} = load(
  state,
  (job) => {
    opened.push(job.id);
    state.currentJob = job;
  },
  async (jobId) => navs[jobId] || null,
  fakeDocument,
);

async function main() {
  assert(
    (await navigateResult(1)) === true && opened.at(-1) === "latest",
    "positive direction did not move toward latest",
  );
  state.currentJob = { id: "middle" };
  assert(
    (await navigateResult(-1)) === true && opened.at(-1) === "past-page",
    "negative direction did not cross the History page boundary",
  );
  state.currentJob = { id: "middle" };
  assert(
    (await navigateResult(1)) === true && opened.at(-1) === "latest",
    "latest was not reachable from the middle result",
  );
  state.currentJob = { id: "latest" };
  assert((await navigateResult(1)) === false, "latest should not move beyond the top");
  state.currentJob = { id: "end" };
  assert((await navigateResult(-1)) === false, "past should not move beyond the bottom");

  function press(key, { target = { closest: () => null }, ...extra } = {}) {
    let prevented = false;
    handleResultKeydown({
      key,
      target,
      defaultPrevented: false,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      preventDefault() { prevented = true; },
      ...extra,
    });
    return prevented;
  }

  state.currentJob = { id: "middle" };
  assert(press("ArrowLeft") === true, "ArrowLeft was not handled");
  await Promise.resolve();
  await Promise.resolve();
  assert(opened.at(-1) === "latest", "ArrowLeft did not move toward latest");
  state.currentJob = { id: "middle" };
  assert(press("ArrowRight") === true, "ArrowRight was not handled");
  await Promise.resolve();
  await Promise.resolve();
  assert(opened.at(-1) === "past-page", "ArrowRight did not cross into the next History page");

  state.currentJob = { id: "middle" };
  const beforeIgnored = opened.length;
  const inputTarget = { closest: (selector) => (selector.includes("input") ? {} : null) };
  assert(press("ArrowLeft", { target: inputTarget }) === false, "ArrowLeft intercepted a form field");
  const videoTarget = { closest: (selector) => (selector.includes("video") ? {} : null) };
  assert(press("ArrowRight", { target: videoTarget }) === false, "ArrowRight intercepted a focused video");
  assert(press("ArrowLeft", { altKey: true }) === false, "modified ArrowRight was handled");
  assert(press("ArrowUp") === false, "unrelated keys were handled");
  assert(opened.length === beforeIgnored, "ignored keys changed the open result");

  function pressDocument(key, {
    target = { closest: () => null },
    activeElement = resultSection,
    sectionActive = true,
    overlay = false,
  } = {}) {
    fakeDocument.activeElement = activeElement;
    activeClasses = new Set(sectionActive ? ["is-active"] : []);
    overlayOpen = overlay;
    let prevented = false;
    handleResultDocumentKeydown({
      key,
      target,
      defaultPrevented: false,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      preventDefault() { prevented = true; },
    });
    return prevented;
  }

  state.currentJob = { id: "middle" };
  assert(pressDocument("ArrowLeft") === true, "document handler ignored the active Result view");
  await Promise.resolve();
  await Promise.resolve();
  assert(opened.at(-1) === "latest", "document ArrowLeft did not move toward latest");

  state.currentJob = { id: "middle" };
  assert(
    pressDocument("ArrowRight", { activeElement: body, sectionActive: false }) === true,
    "document handler ignored a focused-less Result page",
  );
  await Promise.resolve();
  await Promise.resolve();
  assert(opened.at(-1) === "past-page", "document ArrowRight did not move toward past");

  state.currentJob = { id: "middle" };
  const beforeInactive = opened.length;
  assert(
    pressDocument("ArrowLeft", { activeElement: { tagName: "BUTTON" }, sectionActive: false }) === false,
    "document handler intercepted an inactive Result view",
  );
  assert(
    pressDocument("ArrowLeft", { target: { closest: (selector) => (selector.includes(".stagecol.result") ? {} : null) } }) === false,
    "document handler duplicated the Result section keydown",
  );
  assert(
    pressDocument("ArrowLeft", { target: { closest: (selector) => (selector.includes("input") ? {} : null) } }) === false,
    "document handler intercepted a form field",
  );
  assert(
    pressDocument("ArrowLeft", { overlay: true }) === false,
    "document handler navigated behind an open dialog",
  );
  assert(opened.length === beforeInactive, "inactive Result view keys changed the open result");

  function pressSection(key, {
    target = { closest: () => null },
    activeElement = resultSection,
    sectionActive = true,
    overlay = false,
  } = {}) {
    fakeDocument.activeElement = activeElement;
    activeClasses = new Set(sectionActive ? ["is-active"] : []);
    overlayOpen = overlay;
    let prevented = false;
    handleResultSectionKeydown({
      key,
      target,
      defaultPrevented: false,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      preventDefault() { prevented = true; },
    });
    return prevented;
  }

  state.currentJob = { id: "middle" };
  assert(pressSection("ArrowLeft") === true, "section handler ignored the active Result view");
  await Promise.resolve();
  await Promise.resolve();
  assert(opened.at(-1) === "latest", "section ArrowLeft did not move toward latest");

  state.currentJob = { id: "middle" };
  const beforeOverlay = opened.length;
  assert(
    pressSection("ArrowLeft", { overlay: true }) === false,
    "section handler navigated behind an open dialog",
  );
  assert(
    pressSection("ArrowRight", { overlay: true, activeElement: body, sectionActive: true }) === false,
    "section handler navigated behind a dialog with body focus",
  );
  assert(opened.length === beforeOverlay, "section keys changed the result behind a dialog");

  console.log("Result keyboard navigation fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
