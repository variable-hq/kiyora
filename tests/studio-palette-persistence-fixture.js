const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "studio.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function slice(startText, endText) {
  const start = source.indexOf(startText);
  assert(start >= 0, `missing studio.js marker: ${startText}`);
  const end = source.indexOf(endText, start);
  assert(end >= 0, `missing studio.js end marker: ${endText}`);
  return source.slice(start, end);
}

const paletteCode = slice(
  "function studioSettingsRevision(projectId) {",
  "async function removeStudioPin",
);
const refreshCode = slice(
  "async function refreshStudioProject({ quiet = false } = {}) {",
  "function studioSheetLayout() {",
);
const generateCode = slice(
  "function studioItemProfileChoice(item) {",
  "async function acceptStudioTake",
);
const batchCode = slice(
  "async function reconcileStudioPartial(",
  "async function addStudioItem()",
);

const runtimeSource = `
${paletteCode}
${generateCode}
${batchCode}
return {
  studioSettingsRevision,
  reconcileStudioProjectSetting,
  saveStudioProjectPalette,
  saveStudioDescription,
  generateStudioItem,
  batchStudioItems,
};
`;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function settle() {
  for (let index = 0; index < 20; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function palette(preset, strength = 35) {
  return {
    preset,
    include: ["#111111", "#222222", "#333333", "#444444", "#555555"],
    avoid: ["#AAAAAA"],
    strength,
    apply: "both",
  };
}

function createHarness() {
  const elements = {
    "#studio-brief-summary": { textContent: "" },
    "#studio-project-description": { value: "" },
    "#studio-item-prompt": null,
    "#studio-item-label": null,
    "#studio-item-profile": null,
    "#studio-item-params": null,
    "#studio-batch-prompts": { value: "", focus() {} },
    "#btn-studio-batch-add": { disabled: false, textContent: "Add items" },
    "#btn-studio-batch-generate": { disabled: false, textContent: "Add & generate" },
  };
  const STUDIO = {
    project: null,
    loading: false,
    paletteProjectSaves: new Map(),
    settingsRevisions: new Map(),
    itemProfiles: {},
    batchRequests: new Map(),
    batchJobs: new Map(),
    resume: new Map(),
    selectedItemId: null,
  };
  const state = { profiles: [] };
  const calls = [];
  const toasts = [];
  const timers = new Map();
  const refreshes = [];
  let nextTimerId = 1;
  let handleApi = () => Promise.resolve({});

  function $(selector) {
    return Object.prototype.hasOwnProperty.call(elements, selector)
      ? elements[selector]
      : null;
  }

  function toast(message, type = "") {
    toasts.push({ message, type });
  }

  function setTimeoutFn(fn, delay) {
    const id = nextTimerId;
    nextTimerId += 1;
    timers.set(id, { fn, delay });
    return id;
  }

  function clearTimeoutFn(id) {
    timers.delete(id);
  }

  async function api(url, options = {}) {
    const call = {
      url,
      method: options.method || "GET",
      body: options.json ?? null,
    };
    calls.push(call);
    return handleApi(call);
  }

  const factory = new Function(
    "$",
    "STUDIO",
    "state",
    "api",
    "toast",
    "setTimeout",
    "clearTimeout",
    "studioBriefSummaryText",
    "collectStudioParams",
    "collectStudioReferences",
    "collectStudioCast",
    "refreshStudioProject",
    "syncStudioBatchControls",
    runtimeSource,
  );
  const controls = factory(
    $,
    STUDIO,
    state,
    api,
    toast,
    setTimeoutFn,
    clearTimeoutFn,
    (project) => `brief:${project?.settings?.description || ""}`,
    (item) => ({ ...(item.params || {}) }),
    () => null,
    () => null,
    async () => {
      refreshes.push(STUDIO.project?.id || null);
    },
    () => {},
  );

  const refreshProject = new Function(
    "STUDIO",
    "api",
    "toast",
    "document",
    "renderStudio",
    "studioStartPolling",
    "loadStudioProjects",
    "fileStudioExtractions",
    "studioSettingsRevision",
    "reconcileStudioProjectSetting",
    `${refreshCode}\nreturn refreshStudioProject;`,
  )(
    STUDIO,
    api,
    toast,
    { activeElement: null },
    () => {},
    () => {},
    () => Promise.resolve(),
    () => Promise.resolve(false),
    controls.studioSettingsRevision,
    controls.reconcileStudioProjectSetting,
  );

  return {
    STUDIO,
    elements,
    calls,
    toasts,
    timers,
    refreshes,
    controls,
    refreshProject,
    setApi(handler) {
      handleApi = handler;
    },
    fireTimer(id) {
      const timer = timers.get(id);
      assert(timer, `timer ${id} is not pending`);
      timers.delete(id);
      timer.fn();
    },
    fireAllTimers() {
      for (const id of [...timers.keys()]) {
        const timer = timers.get(id);
        timers.delete(id);
        timer.fn();
      }
    },
  };
}

async function testGenerateWaitsForDelayedPaletteSave() {
  const harness = createHarness();
  const paletteA = palette("nordic");
  harness.STUDIO.project = {
    id: "project-1",
    settings: { description: "old", produce_profile: "sdxl_photo" },
    pins: [],
  };
  const pendingPatch = deferred();
  harness.setApi((call) => {
    if (call.method === "PATCH" && call.url === "/api/studio/projects/project-1") {
      return pendingPatch.promise;
    }
    return Promise.resolve({});
  });

  harness.controls.saveStudioProjectPalette(paletteA);
  const item = {
    id: "item-1",
    prompt: "a harbour",
    label: "Harbour",
    params: { palette: paletteA },
  };
  const generating = harness.controls.generateStudioItem(item);
  await settle();

  assert(harness.calls.length === 1, "Generate queueing did not start with the palette save");
  assert(harness.calls[0].method === "PATCH", "first request was not the palette PATCH");
  assert(harness.calls[0].url === "/api/studio/projects/project-1", "wrong palette PATCH URL");
  assert(harness.calls[0].body.settings.palette.preset === "nordic", "palette missing from save payload");
  assert(
    harness.calls[0].body.settings.description === "old",
    "palette save dropped other project settings",
  );
  assert(harness.timers.size === 0, "flush did not cancel the scheduled palette timer");

  pendingPatch.resolve({ id: "project-1" });
  await settle();
  await generating;

  assert(harness.calls.length === 3, "Generate did not send exactly palette PATCH, item save and generate");
  assert(harness.calls[0].method === "PATCH", "request order: first was not PATCH");
  assert(
    harness.calls[1].method === "POST"
      && harness.calls[1].url === "/api/studio/projects/project-1/items/item-1",
    "request order: item save did not follow the palette PATCH",
  );
  assert(
    harness.calls[2].method === "POST"
      && harness.calls[2].url === "/api/studio/projects/project-1/items/item-1/generate",
    "request order: generate did not follow the item save",
  );
}

async function testBatchWaitsForDelayedSaveAndFailuresBlockSubmission() {
  const harness = createHarness();
  const paletteB = palette("neon");
  harness.STUDIO.project = {
    id: "project-2",
    settings: { description: "batch old" },
    pins: [],
  };
  harness.elements["#studio-batch-prompts"].value = "a bear\na fox";
  const pendingPatch = deferred();
  harness.setApi((call) => {
    if (call.method === "PATCH" && call.url === "/api/studio/projects/project-2") {
      return pendingPatch.promise;
    }
    if (call.method === "POST" && call.url === "/api/studio/projects/project-2/batch") {
      return Promise.resolve({ items: [{ id: "item-b" }], jobs: [{ id: "job-b" }] });
    }
    return Promise.resolve({});
  });

  harness.controls.saveStudioProjectPalette(paletteB);
  const batching = harness.controls.batchStudioItems(true);
  await settle();
  assert(harness.calls.length === 1 && harness.calls[0].method === "PATCH", "batch did not wait for the palette PATCH");
  assert(
    !harness.calls.some((call) => call.url.endsWith("/batch")),
    "batch submitted before the palette save resolved",
  );

  pendingPatch.resolve({ id: "project-2" });
  await settle();
  await batching;

  assert(harness.calls.length === 2, "batch did not send palette PATCH then batch");
  assert(harness.calls[0].method === "PATCH", "batch order: first was not PATCH");
  assert(harness.calls[0].body.settings.palette.preset === "neon", "batch palette PATCH payload mismatch");
  assert(
    harness.calls[1].url === "/api/studio/projects/project-2/batch",
    "batch order: /batch did not follow the palette PATCH",
  );
  assert(harness.calls[1].body.prompts.length === 2, "batch payload lost prompts");

  const failed = createHarness();
  failed.STUDIO.project = {
    id: "project-3",
    settings: { description: "fail old" },
    pins: [],
  };
  failed.elements["#studio-batch-prompts"].value = "a bear";
  failed.setApi((call) => {
    if (call.method === "PATCH") return Promise.reject(new Error("Palette save failed"));
    return Promise.resolve({});
  });
  failed.controls.saveStudioProjectPalette(palette("pastel"));
  await failed.controls.batchStudioItems(false);

  assert(failed.calls.length === 1 && failed.calls[0].method === "PATCH", "failed save still submitted /batch");
  assert(!failed.calls.some((call) => call.url.endsWith("/batch")), "failed palette save reached /batch");
  assert(
    failed.toasts.some((entry) => entry.type === "error" && entry.message.includes("Palette save failed")),
    "failed palette save was not surfaced before batch submission",
  );
  const addButton = failed.elements["#btn-studio-batch-add"];
  assert(addButton.disabled === false, "batch button stayed disabled after failed save");
  assert(addButton.textContent === "Add items", "batch button label was not restored after failed save");

  const generateFailed = createHarness();
  generateFailed.STUDIO.project = {
    id: "project-4",
    settings: { description: "fail generate" },
    pins: [],
  };
  generateFailed.setApi((call) => {
    if (call.method === "PATCH") return Promise.reject(new Error("Palette save failed"));
    return Promise.resolve({});
  });
  generateFailed.controls.saveStudioProjectPalette(palette("rustic"));
  await generateFailed.controls.generateStudioItem({
    id: "item-f",
    prompt: "a harbour",
    label: "Harbour",
    params: {},
  });

  assert(generateFailed.calls.length === 1, "failed palette save still queued a Studio item");
  assert(generateFailed.calls[0].method === "PATCH", "failed generate did not attempt the palette save first");
  assert(
    generateFailed.toasts.some((entry) => entry.type === "error" && entry.message.includes("Palette save failed")),
    "failed palette save was not surfaced before Generate submission",
  );
}

async function testPerProjectPendingSavesPersistIndependently() {
  const harness = createHarness();
  const paletteA = palette("nordic");
  const paletteB = palette("neon");
  harness.STUDIO.project = {
    id: "project-a",
    settings: { description: "A description" },
    pins: [],
  };
  harness.setApi(() => Promise.resolve({}));

  harness.controls.saveStudioProjectPalette(paletteA);
  assert(harness.timers.size === 1, "project A did not schedule its own palette save");
  const timerA = [...harness.timers.keys()][0];

  harness.STUDIO.project = {
    id: "project-b",
    settings: { description: "B description" },
    pins: [],
  };
  harness.controls.saveStudioProjectPalette(paletteB);
  assert(harness.timers.size === 2, "project B palette save did not keep project A pending");
  const timerB = [...harness.timers.keys()].find((id) => id !== timerA);
  assert(timerB !== undefined, "project B did not schedule its own palette save");

  harness.fireTimer(timerA);
  await settle();
  assert(harness.calls.length === 1, "project A timer did not send one PATCH");
  assert(harness.calls[0].url === "/api/studio/projects/project-a", "project A PATCH went to the wrong project");
  assert(
    harness.calls[0].body.settings.description === "A description",
    "project A save used the active project's settings",
  );
  assert(harness.calls[0].body.settings.palette.preset === "nordic", "project A palette was replaced");

  harness.fireTimer(timerB);
  await settle();
  assert(harness.calls.length === 2, "project B timer did not send its PATCH");
  assert(harness.calls[1].url === "/api/studio/projects/project-b", "project B PATCH went to the wrong project");
  assert(
    harness.calls[1].body.settings.description === "B description",
    "project B save mixed in project A settings",
  );
  assert(harness.calls[1].body.settings.palette.preset === "neon", "project B palette was not saved");
  assert(harness.timers.size === 0, "per-project timers were left pending");
}

async function testRapidEditsAndInFlightFollowUpUseLatestSnapshot() {
  const rapid = createHarness();
  const paletteA = palette("nordic");
  const paletteB = palette("neon");
  rapid.STUDIO.project = {
    id: "project-r",
    settings: { description: "rapid" },
    pins: [],
  };
  rapid.setApi(() => Promise.resolve({}));

  rapid.controls.saveStudioProjectPalette(paletteA);
  const firstTimer = [...rapid.timers.keys()][0];
  rapid.controls.saveStudioProjectPalette(paletteB);
  assert(rapid.timers.size === 1, "rapid edits scheduled duplicate timers");
  assert(!rapid.timers.has(firstTimer), "older palette timer was not cleared");
  rapid.fireAllTimers();
  await settle();
  assert(rapid.calls.length === 1, "rapid edits sent more than one PATCH");
  assert(rapid.calls[0].body.settings.palette.preset === "neon", "rapid edits replayed the older palette");

  const harness = createHarness();
  harness.STUDIO.project = {
    id: "project-s",
    settings: { description: "before", produce_profile: "sdxl_photo" },
    pins: [],
  };
  const firstPatch = deferred();
  let patchCount = 0;
  harness.setApi((call) => {
    if (call.method === "PATCH" && call.url === "/api/studio/projects/project-s") {
      patchCount += 1;
      if (patchCount === 1) return firstPatch.promise;
      return Promise.resolve({});
    }
    return Promise.resolve({});
  });

  harness.controls.saveStudioProjectPalette(paletteA);
  harness.fireAllTimers();
  await settle();
  assert(patchCount === 1, "initial palette PATCH did not start");
  assert(harness.calls[0].body.settings.description === "before", "initial PATCH snapshot mismatch");
  assert(harness.calls[0].body.settings.palette.preset === "nordic", "initial PATCH palette mismatch");

  harness.controls.saveStudioProjectPalette(paletteB);
  harness.elements["#studio-project-description"].value = "after";
  const descriptionSave = harness.controls.saveStudioDescription();
  await settle();
  assert(patchCount === 1, "newer edits sent a second PATCH while the first was in flight");
  assert(harness.timers.size === 0, "newer edits left the old palette timer pending");

  firstPatch.resolve({ id: "project-s" });
  await settle();
  await descriptionSave;

  assert(patchCount === 2, "in-flight follow-up did not send exactly one newer PATCH");
  assert(harness.calls.length === 2, "unexpected extra palette PATCH requests");
  const latest = harness.calls[1].body.settings;
  assert(latest.description === "after", "follow-up PATCH replayed the older description");
  assert(latest.palette.preset === "neon", "follow-up PATCH replayed the older palette");
  assert(latest.produce_profile === "sdxl_photo", "follow-up PATCH dropped other settings");
  assert(harness.timers.size === 0, "follow-up PATCH left a timer pending");
}

async function testDescriptionSaveKeepsRefreshedPalette() {
  for (const refreshedPalette of [palette("pastel"), null]) {
    const harness = createHarness();
    harness.STUDIO.project = {
      id: "project-d",
      settings: { description: "before", produce_profile: "sdxl_photo" },
      pins: [],
    };
    const refreshedSettings = {
      description: "before",
      produce_profile: "refreshed-profile",
    };
    if (refreshedPalette) refreshedSettings.palette = refreshedPalette;
    harness.setApi((call) => {
      if (call.method === "GET" && call.url === "/api/studio/projects/project-d") {
        return Promise.resolve({
          id: "project-d",
          settings: refreshedSettings,
          pins: [],
        });
      }
      return Promise.resolve({});
    });

    harness.controls.saveStudioProjectPalette(palette("neon"));
    harness.fireAllTimers();
    await settle();
    const initialPatch = harness.calls.find((call) => call.method === "PATCH");
    assert(
      initialPatch && initialPatch.body.settings.palette.preset === "neon",
      "initial palette PATCH payload mismatch",
    );
    assert(
      harness.STUDIO.paletteProjectSaves.size === 0,
      "completed palette save entry was not retired",
    );

    await harness.refreshProject({ quiet: true });
    assert(
      harness.STUDIO.project.settings.produce_profile === "refreshed-profile",
      "refresh did not replace project settings",
    );
    if (refreshedPalette) {
      assert(
        harness.STUDIO.project.settings.palette.preset === "pastel",
        "refresh after completed save did not apply Pastel",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(harness.STUDIO.project.settings, "palette"),
        "refresh after completed save did not clear the palette",
      );
    }

    harness.elements["#studio-project-description"].value = "after";
    await harness.controls.saveStudioDescription();
    const patches = harness.calls.filter((call) => call.method === "PATCH");
    assert(patches.length === 2, "description save did not send one PATCH");
    const latest = patches[1].body.settings;
    assert(latest.description === "after", "description PATCH lost the description");
    assert(latest.produce_profile === "refreshed-profile", "description PATCH lost refreshed fields");
    if (refreshedPalette) {
      assert(
        latest.palette && latest.palette.preset === "pastel",
        "description PATCH overwrote the refreshed Pastel palette",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(latest, "palette"),
        "description PATCH recreated a cleared palette",
      );
    }
    assert(
      harness.STUDIO.paletteProjectSaves.size === 0,
      "description save left a completed palette entry",
    );
  }
}

async function testPendingPaletteSurvivesRefreshBeforeSave() {
  for (const nextPalette of [palette("neon"), null]) {
    const harness = createHarness();
    harness.STUDIO.project = {
      id: "project-refresh",
      settings: {
        description: "before",
        palette: palette("pastel"),
        produce_profile: "sdxl_photo",
        note: "keep",
      },
      pins: [],
    };
    const refreshedSettings = {
      description: "before",
      palette: palette("pastel"),
      produce_profile: "refreshed-profile",
      note: "keep",
    };
    harness.setApi((call) => {
      if (call.method === "GET" && call.url === "/api/studio/projects/project-refresh") {
        return Promise.resolve({
          id: "project-refresh",
          settings: refreshedSettings,
          pins: [],
        });
      }
      return Promise.resolve({});
    });

    harness.controls.saveStudioProjectPalette(nextPalette);
    assert(harness.timers.size === 1, "palette change did not schedule its timer");
    await harness.refreshProject({ quiet: true });
    assert(
      harness.STUDIO.project.settings.produce_profile === "refreshed-profile",
      "refresh lost unrelated settings",
    );
    if (nextPalette) {
      assert(
        harness.STUDIO.project.settings.palette.preset === "neon",
        "refresh reverted the pending palette selection",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(harness.STUDIO.project.settings, "palette"),
        "refresh reverted the pending palette clear",
      );
    }

    harness.fireAllTimers();
    await settle();
    const patches = harness.calls.filter((call) => call.method === "PATCH");
    assert(patches.length === 1, "pending palette save did not send one PATCH");
    const saved = patches[0].body.settings;
    assert(saved.produce_profile === "refreshed-profile", "palette PATCH dropped refreshed fields");
    assert(saved.note === "keep", "palette PATCH dropped unrelated fields");
    if (nextPalette) {
      assert(saved.palette.preset === "neon", "palette PATCH lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(saved, "palette"),
        "palette PATCH did not clear the palette",
      );
    }

    assert(
      harness.STUDIO.project.settings.produce_profile === "refreshed-profile",
      "reconcile dropped refreshed fields",
    );
    assert(harness.STUDIO.project.settings.note === "keep", "reconcile dropped unrelated fields");
    if (nextPalette) {
      assert(
        harness.STUDIO.project.settings.palette.preset === "neon",
        "active project did not reconcile Neon",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(harness.STUDIO.project.settings, "palette"),
        "active project did not reconcile the palette clear",
      );
    }

    harness.elements["#studio-project-description"].value = "after refresh";
    await harness.controls.saveStudioDescription();
    const allPatches = harness.calls.filter((call) => call.method === "PATCH");
    assert(allPatches.length === 2, "description edit after refresh did not send one PATCH");
    const latest = allPatches[1].body.settings;
    assert(latest.description === "after refresh", "description PATCH lost the description");
    assert(latest.produce_profile === "refreshed-profile", "description PATCH dropped refreshed fields");
    assert(latest.note === "keep", "description PATCH dropped unrelated fields");
    if (nextPalette) {
      assert(latest.palette.preset === "neon", "description PATCH sent stale Pastel after palette save");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(latest, "palette"),
        "description PATCH restored the cleared palette",
      );
    }
    assert(
      harness.STUDIO.paletteProjectSaves.size === 0,
      "palette save entry remained after completion",
    );
  }
}

async function testPendingDescriptionDoesNotUndoNewerPaletteEdit() {
  for (const nextPalette of [palette("neon"), null]) {
    const harness = createHarness();
    harness.STUDIO.project = {
      id: "project-desc",
      settings: {
        description: "before",
        palette: palette("pastel"),
        produce_profile: "sdxl_photo",
        note: "keep",
      },
      pins: [],
    };
    const descriptionPatch = deferred();
    let patchCount = 0;
    harness.setApi((call) => {
      if (call.method === "PATCH" && call.url === "/api/studio/projects/project-desc") {
        patchCount += 1;
        if (patchCount === 1) return descriptionPatch.promise;
        return Promise.resolve({});
      }
      return Promise.resolve({});
    });

    harness.elements["#studio-project-description"].value = "after";
    const descriptionSave = harness.controls.saveStudioDescription();
    await settle();
    assert(patchCount === 1, "description PATCH did not start");
    assert(
      harness.calls[0].body.settings.palette.preset === "pastel",
      "description PATCH did not start from Pastel",
    );

    harness.controls.saveStudioProjectPalette(nextPalette);
    assert(harness.timers.size === 1, "palette change did not schedule a save timer");
    descriptionPatch.resolve({});
    await settle();
    await descriptionSave;

    const active = harness.STUDIO.project.settings;
    assert(active.description === "after", "description response was not applied");
    assert(active.note === "keep", "description response dropped unrelated settings");
    if (nextPalette) {
      assert(
        active.palette.preset === "neon",
        "description response restored the older Pastel palette",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(active, "palette"),
        "description response restored a cleared palette",
      );
    }

    harness.fireAllTimers();
    await settle();
    const patches = harness.calls.filter((call) => call.method === "PATCH");
    assert(patches.length === 2, "expected a description PATCH followed by a palette PATCH");
    assert(
      patches[0].body.settings.palette.preset === "pastel",
      "first PATCH was not the old description snapshot",
    );
    const paletteSettings = patches[1].body.settings;
    assert(paletteSettings.description === "after", "palette PATCH lost the updated description");
    assert(paletteSettings.note === "keep", "palette PATCH dropped unrelated settings");
    if (nextPalette) {
      assert(paletteSettings.palette.preset === "neon", "palette PATCH lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(paletteSettings, "palette"),
        "palette PATCH did not clear the palette",
      );
    }
    assert(harness.STUDIO.paletteProjectSaves.size === 0, "palette save entry was not retired");

    harness.elements["#studio-project-description"].value = "later";
    await harness.controls.saveStudioDescription();
    const allPatches = harness.calls.filter((call) => call.method === "PATCH");
    assert(allPatches.length === 3, "second description edit did not send one PATCH");
    const nextSettings = allPatches[2].body.settings;
    assert(nextSettings.description === "later", "second description PATCH lost the description");
    assert(nextSettings.note === "keep", "second description PATCH dropped unrelated settings");
    if (nextPalette) {
      assert(
        nextSettings.palette.preset === "neon",
        "next description PATCH reverted to the older Pastel palette",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(nextSettings, "palette"),
        "next description PATCH restored the cleared palette",
      );
    }
  }
}

async function testDelayedRefreshAfterPaletteSaveKeepsSavedFields() {
  for (const nextPalette of [palette("neon"), null]) {
    const harness = createHarness();
    const initialSettings = {
      description: "old",
      palette: palette("pastel"),
      produce_profile: "sdxl_photo",
      note: "keep",
    };
    harness.STUDIO.project = {
      id: "project-refresh-late",
      settings: { ...initialSettings },
      pins: [],
    };
    const refreshResponse = deferred();
    let serverSettings = { ...initialSettings };
    harness.setApi((call) => {
      if (call.method === "GET" && call.url === "/api/studio/projects/project-refresh-late") {
        return refreshResponse.promise;
      }
      if (call.method === "PATCH" && call.url === "/api/studio/projects/project-refresh-late") {
        serverSettings = { ...call.body.settings };
        return Promise.resolve({});
      }
      return Promise.resolve({});
    });

    harness.controls.saveStudioProjectPalette(nextPalette);
    const refreshing = harness.refreshProject({ quiet: true });
    await settle();
    assert(
      harness.calls.length === 1 && harness.calls[0].method === "GET",
      "refresh did not start before the palette timer",
    );

    harness.fireAllTimers();
    await settle();
    const firstPatches = harness.calls.filter((call) => call.method === "PATCH");
    assert(firstPatches.length === 1, "palette save did not complete while refresh was pending");
    if (nextPalette) {
      assert(firstPatches[0].body.settings.palette.preset === "neon", "palette PATCH lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(firstPatches[0].body.settings, "palette"),
        "palette PATCH did not clear the palette",
      );
    }
    if (nextPalette) {
      assert(
        serverSettings.palette && serverSettings.palette.preset === "neon",
        "server did not persist Neon",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(serverSettings, "palette"),
        "server did not persist the palette clear",
      );
    }

    refreshResponse.resolve({
      id: "project-refresh-late",
      settings: {
        ...initialSettings,
        produce_profile: "refreshed-profile",
      },
      pins: [],
    });
    await settle();
    await refreshing;

    const active = harness.STUDIO.project.settings;
    assert(active.description === "old", "stale refresh changed the local description");
    assert(active.produce_profile === "refreshed-profile", "refresh lost unrelated fields");
    assert(active.note === "keep", "refresh lost unrelated note");
    if (nextPalette) {
      assert(
        active.palette && active.palette.preset === "neon",
        "stale refresh reverted Neon to Pastel",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(active, "palette"),
        "stale refresh restored the cleared palette",
      );
    }

    harness.elements["#studio-project-description"].value = "later";
    await harness.controls.saveStudioDescription();
    const patches = harness.calls.filter((call) => call.method === "PATCH");
    assert(patches.length === 2, "next description edit did not send one PATCH");
    const latest = patches[1].body.settings;
    assert(latest.description === "later", "description PATCH lost the new description");
    assert(latest.produce_profile === "refreshed-profile", "description PATCH lost refreshed fields");
    assert(latest.note === "keep", "description PATCH lost unrelated fields");
    if (nextPalette) {
      assert(
        latest.palette && latest.palette.preset === "neon",
        "description PATCH sent stale Pastel",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(latest, "palette"),
        "description PATCH restored the cleared palette",
      );
    }
    if (nextPalette) {
      assert(
        serverSettings.palette && serverSettings.palette.preset === "neon",
        "last persisted palette was not Neon",
      );
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(serverSettings, "palette"),
        "last persisted settings restored the palette",
      );
    }
    assert(serverSettings.description === "later", "last persisted settings lost the latest description");
    assert(
      serverSettings.produce_profile === "refreshed-profile",
      "last persisted settings lost refreshed fields",
    );
    assert(
      harness.STUDIO.paletteProjectSaves.size === 0,
      "palette save entry remained after refresh and edit",
    );
  }
}

async function testDelayedDescriptionSaveSerializesWithPalette() {
  for (const nextPalette of [palette("neon"), null]) {
    const harness = createHarness();
    const initialSettings = {
      description: "old",
      palette: palette("pastel"),
      produce_profile: "sdxl_photo",
      note: "keep",
    };
    harness.STUDIO.project = {
      id: "project-desc-late",
      settings: { ...initialSettings },
      pins: [],
    };
    const firstPatch = deferred();
    let patchCount = 0;
    let serverSettings = { ...initialSettings };
    harness.setApi((call) => {
      if (call.method === "PATCH" && call.url === "/api/studio/projects/project-desc-late") {
        patchCount += 1;
        serverSettings = { ...call.body.settings };
        if (patchCount === 1) return firstPatch.promise;
        return Promise.resolve({});
      }
      return Promise.resolve({});
    });

    harness.elements["#studio-project-description"].value = "new";
    const descriptionSave = harness.controls.saveStudioDescription();
    await settle();
    assert(patchCount === 1, "description PATCH did not start");
    const firstSettings = harness.calls[0].body.settings;
    assert(firstSettings.description === "new", "first PATCH did not carry the new description");
    assert(firstSettings.palette.preset === "pastel", "first PATCH did not start from Pastel");
    assert(firstSettings.note === "keep", "first PATCH dropped unrelated fields");

    harness.controls.saveStudioProjectPalette(nextPalette);
    assert(harness.timers.size === 1, "palette selection did not schedule the timer");
    harness.fireAllTimers();
    await settle();
    assert(patchCount === 1, "palette PATCH overlapped the delayed description response");

    firstPatch.resolve({});
    await settle();
    await descriptionSave;
    const patchesAfter = harness.calls.filter((call) => call.method === "PATCH");
    assert(patchesAfter.length === 2, "queued palette PATCH did not follow the description PATCH");
    const secondSettings = patchesAfter[1].body.settings;
    assert(secondSettings.description === "new", "palette PATCH restored the older description");
    assert(secondSettings.note === "keep", "palette PATCH dropped unrelated fields");
    if (nextPalette) {
      assert(secondSettings.palette.preset === "neon", "palette PATCH lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(secondSettings, "palette"),
        "palette PATCH did not clear the palette",
      );
    }
    const active = harness.STUDIO.project.settings;
    assert(active.description === "new", "active project lost the new description");
    if (nextPalette) {
      assert(active.palette.preset === "neon", "active project lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(active, "palette"),
        "active project restored the cleared palette",
      );
    }
    assert(serverSettings.description === "new", "last persisted settings lost the new description");
    if (nextPalette) {
      assert(serverSettings.palette.preset === "neon", "last persisted settings lost Neon");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(serverSettings, "palette"),
        "last persisted settings restored the palette",
      );
    }
    assert(
      harness.STUDIO.paletteProjectSaves.size === 0,
      "palette save entry remained after completion",
    );

    harness.elements["#studio-project-description"].value = "later";
    await harness.controls.saveStudioDescription();
    const patches = harness.calls.filter((call) => call.method === "PATCH");
    assert(patches.length === 3, "next description edit did not send one PATCH");
    const latest = patches[2].body.settings;
    assert(latest.description === "later", "next description PATCH lost the latest description");
    assert(latest.note === "keep", "next description PATCH dropped unrelated fields");
    if (nextPalette) {
      assert(latest.palette.preset === "neon", "next description PATCH reverted to Pastel");
      assert(serverSettings.palette.preset === "neon", "last persisted palette reverted");
    } else {
      assert(
        !Object.prototype.hasOwnProperty.call(latest, "palette"),
        "next description PATCH restored the cleared palette",
      );
      assert(
        !Object.prototype.hasOwnProperty.call(serverSettings, "palette"),
        "last persisted settings restored the palette",
      );
    }
    assert(
      serverSettings.description === "later",
      "last persisted settings lost the latest description",
    );
  }
}

async function testFailedPaletteSaveRetriesOnNextGenerate() {
  const harness = createHarness();
  const neon = palette("neon");
  harness.STUDIO.project = {
    id: "project-r",
    settings: { description: "retry" },
    pins: [],
  };
  harness.setApi((call) => {
    if (call.method === "PATCH") {
      return Promise.reject(new Error("Palette save failed"));
    }
    return Promise.resolve({});
  });

  harness.controls.saveStudioProjectPalette(neon);
  const item = {
    id: "item-r",
    prompt: "a harbour",
    label: "Harbour",
    params: { palette: neon },
  };
  await harness.controls.generateStudioItem(item);
  assert(
    harness.calls.length === 1 && harness.calls[0].method === "PATCH",
    "first failed save did not attempt one PATCH",
  );
  assert(
    !harness.calls.some((call) => call.method === "POST"),
    "failed palette save still queued the item",
  );
  assert(
    harness.toasts.filter((entry) => entry.type === "error").length === 1,
    "failed palette save did not surface one error",
  );
  assert(harness.timers.size === 0, "failed save scheduled an unbounded retry");
  assert(
    harness.STUDIO.paletteProjectSaves.size === 1,
    "failed pending palette save was dropped",
  );

  harness.setApi(() => Promise.resolve({}));
  await harness.controls.generateStudioItem(item);
  await settle();

  assert(
    harness.calls.length === 4,
    "explicit retry did not send one PATCH then item save and Generate",
  );
  assert(harness.calls[1].method === "PATCH", "retry: second call was not the palette PATCH");
  assert(
    harness.calls[1].body.settings.palette.preset === "neon",
    "retry PATCH lost the pending palette",
  );
  assert(
    harness.calls[2].method === "POST"
      && harness.calls[2].url === "/api/studio/projects/project-r/items/item-r",
    "retry: item save order or URL mismatch",
  );
  assert(
    harness.calls[3].method === "POST"
      && harness.calls[3].url === "/api/studio/projects/project-r/items/item-r/generate",
    "retry: Generate was not sent after item save",
  );
  assert(
    harness.toasts.filter((entry) => entry.type === "error").length === 1,
    "successful retry surfaced another save error",
  );
  assert(
    harness.toasts.some((entry) => entry.type === "ok" && entry.message === "Queued"),
    "successful retry did not confirm queueing",
  );
  assert(
    harness.STUDIO.paletteProjectSaves.size === 0,
    "successful retry did not retire the palette entry",
  );
}

async function testGenerateStaysBoundToInitiatingProject() {
  const harness = createHarness();
  const pendingPatch = deferred();
  harness.STUDIO.project = {
    id: "project-a",
    settings: { description: "A starts" },
    pins: [],
  };
  harness.setApi((call) => {
    if (call.method === "PATCH" && call.url === "/api/studio/projects/project-a") {
      return pendingPatch.promise;
    }
    return Promise.resolve({});
  });

  harness.controls.saveStudioProjectPalette(palette("nordic"));
  const generating = harness.controls.generateStudioItem({
    id: "item-a",
    prompt: "A item",
    label: "A",
    params: {},
  });
  await settle();
  assert(
    harness.calls.length === 1
      && harness.calls[0].method === "PATCH"
      && harness.calls[0].url === "/api/studio/projects/project-a",
    "project A palette save did not start before Generate",
  );

  const projectB = {
    id: "project-b",
    settings: { description: "B stays", palette: palette("pastel") },
    pins: [],
  };
  harness.STUDIO.project = projectB;
  const beforeB = JSON.stringify(projectB.settings);
  pendingPatch.resolve({});
  await settle();
  await generating;

  assert(harness.calls.length === 1, "switching projects still sent item requests");
  assert(
    harness.calls.every((call) => !call.url.includes("/project-b/")),
    "item A request went to project B",
  );
  assert(harness.toasts.length === 0, "switching projects changed project B UI with a toast");
  assert(harness.refreshes.length === 0, "switching projects refreshed project B");
  assert(
    JSON.stringify(harness.STUDIO.project.settings) === beforeB,
    "project B settings were modified",
  );
  assert(harness.STUDIO.project.id === "project-b", "active project did not stay on B");
  assert(
    harness.STUDIO.paletteProjectSaves.size === 0,
    "project A palette entry was not retired",
  );
}

(async () => {
  await testGenerateWaitsForDelayedPaletteSave();
  await testBatchWaitsForDelayedSaveAndFailuresBlockSubmission();
  await testPerProjectPendingSavesPersistIndependently();
  await testRapidEditsAndInFlightFollowUpUseLatestSnapshot();
  await testDescriptionSaveKeepsRefreshedPalette();
  await testPendingPaletteSurvivesRefreshBeforeSave();
  await testPendingDescriptionDoesNotUndoNewerPaletteEdit();
  await testDelayedRefreshAfterPaletteSaveKeepsSavedFields();
  await testDelayedDescriptionSaveSerializesWithPalette();
  await testFailedPaletteSaveRetriesOnNextGenerate();
  await testGenerateStaysBoundToInitiatingProject();
  console.log("Studio palette persistence fixture: PASS");
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
