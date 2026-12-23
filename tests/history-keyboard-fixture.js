const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const keyStart = source.indexOf("function handleHistoryKeydown(event)");
const keyEnd = source.indexOf("\nfunction setCreateTab", keyStart);
const historyState = {
  historyJobs: [{ id: "newest" }, { id: "middle" }, { id: "oldest" }],
  currentJob: { id: "middle" },
};
const opened = [];
const focused = [];
const rows = historyState.historyJobs.map((job) => ({
  dataset: { jobId: job.id },
  querySelector(selector) {
    if (selector !== ".history-open") return null;
    return {
      focus() { focused.push(job.id); },
    };
  },
}));
const $$ = (selector) => (selector === "#history-list .history-item" ? rows : []);
const handleHistoryKeydown = new Function(
  "state",
  "openHistoryJob",
  "$$",
  `${source.slice(keyStart, keyEnd)}; return handleHistoryKeydown;`,
)(historyState, (job) => opened.push(job.id), $$);

function press(key, { target = { closest: (selector) => (selector === "#history-list" ? {} : null) } } = {}) {
  let prevented = false;
  handleHistoryKeydown({
    key,
    target,
    defaultPrevented: false,
    preventDefault() { prevented = true; },
  });
  return prevented;
}

assert(press("ArrowDown") === true, "ArrowDown was not handled");
assert(opened.at(-1) === "oldest", "ArrowDown did not open the next older row");
assert(focused.at(-1) === "oldest", "ArrowDown did not move focus with the selection");
historyState.currentJob = { id: "middle" };
assert(press("ArrowUp") === true, "ArrowUp was not handled");
assert(opened.at(-1) === "newest", "ArrowUp did not open the next newer row");
assert(focused.at(-1) === "newest", "ArrowUp did not move focus with the selection");

historyState.currentJob = null;
assert(press("ArrowDown") === true && opened.at(-1) === "newest", "ArrowDown from no selection should start at the newest row");
historyState.currentJob = null;
assert(press("ArrowUp") === true && opened.at(-1) === "oldest", "ArrowUp from no selection should start at the oldest row");

const before = opened.length;
historyState.currentJob = { id: "newest" };
assert(press("ArrowUp") === false && opened.length === before, "ArrowUp at the top row should not move");
historyState.currentJob = { id: "oldest" };
assert(press("ArrowDown") === false && opened.length === before, "ArrowDown at the bottom row should not move");
historyState.currentJob = { id: "middle" };
assert(
  press("ArrowUp", {
    target: {
      closest: (selector) => (selector.includes("input") ? {} : null),
    },
  }) === false && opened.length === before,
  "ArrowUp inside a form control should stay native",
);
assert(
  press("ArrowLeft") === false && opened.length === before,
  "unrelated keys should not browse history",
);

console.log("History keyboard fixture: PASS");
