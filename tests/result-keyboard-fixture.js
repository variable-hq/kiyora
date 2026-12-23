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
const load = new Function(
  "state",
  "openHistoryJob",
  "ensureResultNav",
  `${source.slice(start, end)}
   return { navigateResult, handleResultKeydown };`,
);
const { navigateResult, handleResultKeydown } = load(
  state,
  (job) => {
    opened.push(job.id);
    state.currentJob = job;
  },
  async (jobId) => navs[jobId] || null,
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

  console.log("Result keyboard navigation fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
