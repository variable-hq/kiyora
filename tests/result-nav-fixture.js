const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("function clearResultNav()");
const end = source.indexOf("\nfunction resultViewState", start);
const prev = { disabled: false, title: "" };
const next = { disabled: false, title: "" };
const count = { textContent: "" };
const els = {
  "#btn-result-prev": prev,
  "#btn-result-next": next,
  "#result-count": count,
};
const $ = (selector) => els[selector] || null;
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
};
const { updateResultNav } = new Function(
  "state",
  "$",
  "api",
  "scopedPath",
  "HISTORY_PAGE_SIZES",
  "HISTORY_PAGE_SIZE",
  "markHistorySelection",
  `${source.slice(start, end)}
   return { updateResultNav };`,
)(state, $, async () => null, (path) => path, [5, 10, 15, 20], 5, () => {});

// The result view uses its own full-history neighbors and position, not the
// History tab's current page range or page size.
updateResultNav();
assert(prev.disabled === false && next.disabled === false, "neighbors across the page boundary were disabled");
assert(count.textContent === "20 / 25", `unexpected result count ${count.textContent}`);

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

state.currentJob = null;
state.resultNav = { jobId: null, newer: null, older: null, position: 0, total: 0, loaded: false };
updateResultNav();
assert(prev.disabled === true && next.disabled === true, "empty result view enabled navigation");
assert(count.textContent === "0 / 0", "empty result count was wrong");

console.log("Result navigation fixture: PASS");
