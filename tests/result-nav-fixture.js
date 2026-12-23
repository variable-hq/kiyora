const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("function clearResultNav()");
const end = source.indexOf("\nfunction resultViewState", start);
const prev = {
  disabled: false,
  title: "",
  attrs: {},
  setAttribute(name, value) { this.attrs[name] = value; },
  focus() { document.activeElement = this; },
};
const next = {
  disabled: false,
  title: "",
  attrs: {},
  setAttribute(name, value) { this.attrs[name] = value; },
  focus() { document.activeElement = this; },
};
const resultSection = { focus() { document.activeElement = this; } };
const count = { textContent: "" };
const els = {
  "#btn-result-prev": prev,
  "#btn-result-next": next,
  "#result-count": count,
};
const $ = (selector) => els[selector] || null;
const document = {
  activeElement: null,
  querySelector(selector) {
    assert(selector === ".stagecol.result", `unexpected document selector ${selector}`);
    return resultSection;
  },
};
const state = {
  currentJob: { id: "job05" },
  historyJobs: [{ id: "job20" }],
  historyPage: 0,
  historyPageSize: 20,
  historyTotal: 20,
  resultNav: {
    jobId: "job05",
    newer: { id: "job06" },
    older: { id: "job04" },
    position: 20,
    total: 25,
    loaded: true,
  },
  resultNavRequest: null,
  resultNavToken: 0,
};
const requests = [];
let neighborPayload = { newer: null, older: null, position: 0, total: 0 };
const { updateResultNav, ensureResultNav, refreshResultNav } = new Function(
  "state",
  "$",
  "document",
  "api",
  "scopedPath",
  "HISTORY_PAGE_SIZES",
  "HISTORY_PAGE_SIZE",
  "markHistorySelection",
  `${source.slice(start, end)}
   return { updateResultNav, ensureResultNav, refreshResultNav };`,
)(
  state,
  $,
  document,
  async (url) => {
    requests.push(url);
    return neighborPayload;
  },
  (path) => path,
  [5, 10, 15, 20],
  5,
  () => {},
);

async function main() {
  // The result view uses its own full-history neighbors and position, not the
  // History tab's current page range or page size.
  updateResultNav();
  assert(prev.disabled === false && next.disabled === false, "neighbors across the page boundary were disabled");
  assert(count.textContent === "20 / 25", `unexpected result count ${count.textContent}`);
  assert(prev.attrs["aria-label"] === "Newer result (towards latest)", "newer arrow label was wrong");
  assert(next.attrs["aria-label"] === "Older result (towards past)", "older arrow label was wrong");

  state.historyPage = 3;
  state.historyPageSize = 5;
  state.historyJobs = [{ id: "job09" }];
  state.historyTotal = 5;
  updateResultNav();
  assert(prev.disabled === false && next.disabled === false, "History pagination changed result navigation");
  assert(count.textContent === "20 / 25", "History pagination changed the result count");

  state.resultNav = {
    jobId: "job25",
    newer: null,
    older: { id: "job24" },
    position: 1,
    total: 25,
    loaded: true,
  };
  state.currentJob = { id: "job25" };
  updateResultNav();
  assert(prev.disabled === true, "newest result still enabled the newer action");
  assert(next.disabled === false, "newest result disabled the older action");
  assert(count.textContent === "01 / 25", "newest result count was wrong");

  // Disabling a focused arrow keeps focus inside the Result section and on the
  // opposite action while it remains available.
  document.activeElement = prev;
  updateResultNav();
  assert(document.activeElement === next, "focus was dropped when the newer arrow reached the top");
  state.resultNav = {
    jobId: "job25",
    newer: { id: "job24" },
    older: null,
    position: 25,
    total: 25,
    loaded: true,
  };
  document.activeElement = next;
  updateResultNav();
  assert(document.activeElement === prev, "focus was dropped when the older arrow reached the end");
  state.resultNav = {
    jobId: "job25",
    newer: null,
    older: null,
    position: 1,
    total: 1,
    loaded: true,
  };
  document.activeElement = prev;
  updateResultNav();
  assert(document.activeElement === resultSection, "focus left the Result section with one result");

  // A forced refresh replaces stale neighbours after a delete or a new job.
  state.currentJob = { id: "job03" };
  state.resultNav = {
    jobId: "job03",
    newer: { id: "job02" },
    older: null,
    position: 3,
    total: 3,
    loaded: true,
  };
  state.resultNavToken = 0;
  state.resultNavRequest = null;
  neighborPayload = {
    newer: { id: "job01" },
    older: null,
    position: 2,
    total: 2,
  };
  const refreshed = await ensureResultNav("job03", { force: true });
  assert(requests.length === 1 && requests[0].includes("/api/jobs/job03/neighbors"), "forced refresh did not fetch neighbours");
  assert(refreshed.position === 2 && refreshed.total === 2, "forced refresh kept stale neighbours");
  assert(prev.disabled === false && next.disabled === true, "stale arrow state survived refresh");
  assert(count.textContent === "02 / 2", `stale count survived refresh: ${count.textContent}`);

  const cached = await ensureResultNav("job03");
  assert(cached === refreshed && requests.length === 1, "unchanged navigation was refetched");
  neighborPayload = { newer: null, older: { id: "job00" }, position: 1, total: 2 };
  const afterNewJob = await refreshResultNav();
  assert(requests.length === 2, "history refresh did not force new neighbours");
  assert(afterNewJob.position === 1 && afterNewJob.newer === null, "history refresh kept stale neighbours");
  assert(prev.disabled === true && next.disabled === false, "new job did not update arrow state");
  assert(count.textContent === "01 / 2", "new job did not update the count");

  state.currentJob = null;
  state.resultNav = { jobId: null, newer: null, older: null, position: 0, total: 0, loaded: false };
  updateResultNav();
  assert(prev.disabled === true && next.disabled === true, "empty result view enabled navigation");
  assert(count.textContent === "0 / 0", "empty result count was wrong");

  console.log("Result navigation fixture: PASS");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
