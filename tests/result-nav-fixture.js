const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const start = source.indexOf("function clearResultNav(");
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
let neighborError = null;
let jobsPages = {};
let jobsPage = null;
const { clearResultNav, updateResultNav, ensureResultNav, refreshResultNav } = new Function(
  "state",
  "$",
  "document",
  "api",
  "scopedPath",
  "HISTORY_PAGE_SIZES",
  "HISTORY_PAGE_SIZE",
  "markHistorySelection",
  `${source.slice(start, end)}
   return { clearResultNav, updateResultNav, ensureResultNav, refreshResultNav };`,
)(
  state,
  $,
  document,
  async (url) => {
    requests.push(url);
    if (url.includes("/neighbors")) {
      if (neighborError) throw neighborError;
      return neighborPayload;
    }
    if (url.includes("/api/jobs?")) {
      const match = /[?&]offset=(\d+)/.exec(url);
      const pageOffset = Number(match?.[1] || 0);
      if (typeof jobsPage === "function") return jobsPage(pageOffset);
      return jobsPages[pageOffset] || { jobs: [], total: 0 };
    }
    throw new Error(`unexpected URL ${url}`);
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

  const delayedReply = () => {
    let resolve;
    let reject;
    neighborPayload = new Promise((done, fail) => { resolve = done; reject = fail; });
    return { resolve, reject };
  };
  const open = (id) => {
    state.currentJob = { id };
    clearResultNav(id);
    updateResultNav();
  };

  // While a refresh is pending, an open result outside the History page keeps
  // its count and arrows, but its old neighbours are not handed out.
  state.historyPage = 0;
  state.historyJobs = [{ id: "job99" }];
  state.historyTotal = 25;
  state.currentJob = { id: "job02" };
  state.resultNav = {
    jobId: "job02",
    newer: { id: "job03" },
    older: { id: "job01" },
    position: 24,
    total: 25,
    loaded: true,
  };
  let reply = delayedReply();
  let pending = refreshResultNav();
  assert(count.textContent === "24 / 25", `refresh flashed ${count.textContent}`);
  assert(prev.disabled === false && next.disabled === false, "refresh changed the arrows");
  assert(ensureResultNav("job02") === pending, "navigation did not wait for the refresh");
  reply.reject(new Error("offline"));
  assert(await pending === null, "failed refresh returned neighbours");
  assert(count.textContent === "24 / 25", `failed refresh showed ${count.textContent}`);
  reply = delayedReply();
  pending = ensureResultNav("job02");
  reply.resolve({ newer: { id: "job03" }, older: { id: "job01" }, position: 24, total: 25 });
  assert((await pending).older.id === "job01", "stale neighbours were not refetched");

  // Stepping to a neighbour shows its position before the reply.
  reply = delayedReply();
  open("job01");
  pending = ensureResultNav("job01");
  assert(count.textContent === "25 / 25", `step flashed ${count.textContent}`);
  assert(prev.disabled === false && next.disabled === true, "step showed the wrong arrows");
  reply.resolve({ newer: { id: "job02" }, older: null, position: 25, total: 25 });
  await pending;

  // A result with no known position never reads as number zero.
  reply = delayedReply();
  open("job50");
  pending = ensureResultNav("job50");
  assert(count.textContent === "– / 25", `unknown position showed ${count.textContent}`);
  reply.resolve({ newer: null, older: null, position: 1, total: 1 });
  await pending;

  // An older backend without /neighbors still navigates by scanning the paged
  // jobs listing for the same full-history position.
  neighborError = Object.assign(new Error("Not Found"), { status: 404 });
  state.currentJob = { id: "job02" };
  state.resultNav = {
    jobId: "job02",
    newer: { id: "job03" },
    older: { id: "job01" },
    position: 2,
    total: 3,
    loaded: true,
  };
  jobsPages = {
    0: {
      jobs: [{ id: "job03" }, { id: "job02" }, { id: "job01" }],
      total: 3,
    },
  };
  const fallback = await ensureResultNav("job02", { force: true });
  assert(fallback?.newer?.id === "job03" && fallback?.older?.id === "job01", "fallback neighbours were wrong");
  assert(fallback.position === 2 && fallback.total === 3, "fallback position was wrong");
  assert(requests.some((url) => url.includes("/api/jobs?limit=200&offset=0")), "fallback did not scan jobs");
  assert(count.textContent === "02 / 3", `fallback count was wrong: ${count.textContent}`);

  // A complete listing reports the real total and pages beyond the old 1,000
  // row cap; the latest result keeps that total without scanning every page.
  const allJobs = Array.from({ length: 1002 }, (_, index) => ({
    id: `capjob${String(1001 - index).padStart(4, "0")}`,
  }));
  jobsPage = (pageOffset, pageLimit = 200) => ({
    jobs: allJobs.slice(pageOffset, pageOffset + pageLimit),
    total: allJobs.length,
    complete: true,
  });
  state.currentJob = { id: allJobs[0].id };
  clearResultNav(allJobs[0].id);
  updateResultNav();
  const latestCap = await ensureResultNav(allJobs[0].id, { force: true });
  assert(latestCap.position === 1 && latestCap.total === 1002, "complete listing returned a truncated total");
  assert(latestCap.older?.id === allJobs[1].id, "latest result lost its older neighbour");
  assert(count.textContent === "01 / 1002", `complete count was wrong: ${count.textContent}`);

  const capTarget = allJobs[1000];
  state.currentJob = { id: capTarget.id };
  clearResultNav(capTarget.id);
  updateResultNav();
  const acrossCap = await ensureResultNav(capTarget.id, { force: true });
  assert(acrossCap.position === 1001 && acrossCap.total === 1002, "result past the cap had the wrong position");
  assert(acrossCap.newer?.id === allJobs[999].id, "newer neighbour across the cap was wrong");
  assert(acrossCap.older?.id === allJobs[1001].id, "older neighbour across the cap was wrong");
  assert(requests.some((url) => url.includes("offset=1000")), "fallback did not page past the cap");
  assert(count.textContent === "1001 / 1002", `cross-cap count was wrong: ${count.textContent}`);

  // An older backend that caps its listing cannot prove history is complete;
  // report the known boundary explicitly instead of a false final count.
  jobsPage = (pageOffset, pageLimit = 200) => {
    const fetched = allJobs.slice(0, Math.min(pageOffset + pageLimit + 200, 1000));
    return {
      jobs: fetched.slice(pageOffset, pageOffset + pageLimit),
      total: fetched.length,
    };
  };
  state.currentJob = { id: allJobs[0].id };
  clearResultNav(allJobs[0].id);
  updateResultNav();
  const capped = await ensureResultNav(allJobs[0].id, { force: true });
  assert(capped.limited === true, "capped listing was reported as complete");
  assert(capped.total === 1000, `capped listing total was wrong: ${capped.total}`);
  assert(count.textContent === "01 / 1000+", `capped count was wrong: ${count.textContent}`);
  assert(jobsPage !== null, "legacy listing fixture missing");
  jobsPage = null;
  neighborError = null;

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
