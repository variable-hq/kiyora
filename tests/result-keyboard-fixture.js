const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("function navigateResult(direction)");
const end = source.indexOf("\nfunction setCreateTab", start);
const state = {
  historyJobs: [{ id: "latest" }, { id: "middle" }, { id: "older" }],
  currentJob: { id: "middle" },
};
const opened = [];
const load = new Function(
  "state",
  "openHistoryJob",
  `${source.slice(start, end)}
   return { navigateResult, handleResultKeydown };`,
);
const { navigateResult, handleResultKeydown } = load(state, (job) => {
  opened.push(job.id);
  state.currentJob = job;
});

assert(navigateResult(1) === true && opened.at(-1) === "latest", "positive direction did not move toward latest");
state.currentJob = { id: "middle" };
assert(navigateResult(-1) === true && opened.at(-1) === "older", "negative direction did not move toward past");
state.currentJob = { id: "latest" };
assert(navigateResult(1) === false, "latest should not move beyond the top");
state.currentJob = { id: "older" };
assert(navigateResult(-1) === false, "past should not move beyond the bottom");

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
assert(opened.at(-1) === "latest", "ArrowLeft did not move toward latest");
state.currentJob = { id: "middle" };
assert(press("ArrowRight") === true, "ArrowRight was not handled");
assert(opened.at(-1) === "older", "ArrowRight did not move toward past");

state.currentJob = { id: "latest" };
const beforeTop = opened.length;
assert(press("ArrowLeft") === false && opened.length === beforeTop, "ArrowLeft moved past the latest result");
state.currentJob = { id: "older" };
assert(press("ArrowRight") === false && opened.length === beforeTop, "ArrowRight moved past the oldest result");

state.currentJob = { id: "middle" };
const beforeIgnored = opened.length;
const inputTarget = { closest: (selector) => (selector.includes("input") ? {} : null) };
assert(press("ArrowLeft", { target: inputTarget }) === false && opened.length === beforeIgnored, "ArrowLeft intercepted a form field");
assert(press("ArrowRight", { altKey: true }) === false && opened.length === beforeIgnored, "modified ArrowRight was handled");
assert(press("ArrowUp") === false && opened.length === beforeIgnored, "unrelated keys were handled");

console.log("Result keyboard navigation fixture: PASS");
