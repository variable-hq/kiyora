/* Studio view — projects, draft → lock → produce. Vanilla JS, no build step. */
const STUDIO = {
  projects: [],
  recipes: [],
  palettes: [],
  palettesLoaded: null,
  paletteProjectSaves: new Map(),
  settingsRevisions: new Map(),
  labelEdit: null,
  templates: [],
  project: null,
  selectedItemId: null,
  poll: null,
  loading: false,
  projectFormMode: "create",
  itemProfiles: {},
  continueModes: {},
  paramsOpen: {},
  draftProjectId: null,
  sheetOpen: false,
  sheetReturnFocus: null,
  sheetReturnSelector: null,
  sheetInertElements: [],
  nestedDialog: null,
  nestedReturnFocus: null,
  nestedReturnKey: null,
  batchJobs: new Map(),
  batchRequests: new Map(),
  draftRequests: new Set(),
  extractFiling: new Set(),
  projectRequest: 0,
  resume: new Map(),
  editSources: new Map(),
  editProfiles: new Map(),
  editProjectId: null,
  transfer: { projectId: null, source: null, detail: null, request: null },
};
window.STUDIO = STUDIO;

const STUDIO_TEMPLATE_GROUPS = [
  { label: "Image", ids: ["single", "series", "edit"] },
  { label: "Video", ids: ["clip", "clip_series"] },
];

const STUDIO_ACTION_ICONS = {
  rename: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>',
  delete: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/><path d="M10 11v6M14 11v6"/></svg>',
  save: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2Z"/><path d="M17 21v-8H7v8"/><path d="M7 3v5h8"/></svg>',
  pin: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 3h6l-1 6 3 3H7l3-3-1-6Z"/><path d="M12 12v9"/></svg>',
};

const STUDIO_RAIL_STORAGE = "kiyora_studio_rail";
const paletteItemSaveTimers = new Map();

function studioRailState() {
  if (!STUDIO.rail) {
    try {
      STUDIO.rail = JSON.parse(localStorage.getItem(STUDIO_RAIL_STORAGE) || "{}") || {};
    } catch {
      STUDIO.rail = {};
    }
  }
  return STUDIO.rail;
}

function studioRailOpen(key) {
  return studioRailState()[key] === true;
}

function studioRailSet(key, open) {
  studioRailState()[key] = open;
  try {
    localStorage.setItem(STUDIO_RAIL_STORAGE, JSON.stringify(STUDIO.rail));
  } catch { /* storage unavailable: the choice lasts for this page only */ }
}

function studioTemplateGroups(media = null) {
  const byId = Object.fromEntries((STUDIO.templates || []).map((item) => [item.id, item]));
  return STUDIO_TEMPLATE_GROUPS
    .map((group) => ({
      label: group.label,
      templates: group.ids
        .map((id) => byId[id])
        .filter((template) => template && (!media || template.kind === media)),
    }))
    .filter((group) => group.templates.length);
}

function studioIconButton(kind, title, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `icon-action ${kind}`;
  button.title = title;
  button.setAttribute("aria-label", title);
  button.innerHTML = STUDIO_ACTION_ICONS[kind] || "";
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    handler(event);
  });
  return button;
}

const STUDIO_STAGE_LABELS = {
  draft: "Draft",
  locked: "Locked",
  producing: "Producing",
  done: "Done",
};

function studioStageLabel(stage) {
  return STUDIO_STAGE_LABELS[stage] || stage || "Draft";
}

function studioSceneNumber(index) {
  return String(index + 1).padStart(2, "0");
}

function studioItemState(item) {
  const jobs = item?.jobs || [];
  const statuses = new Set(jobs.map((job) => job.status));
  const accepted = Boolean(item?.chosen_job_id);
  if (statuses.has("running")) {
    return {
      icon: "running",
      label: accepted ? "Accepted · Generating" : "Generating",
      tone: "running",
      accepted,
    };
  }
  if (statuses.has("queued")) {
    return {
      icon: "queued",
      label: accepted ? "Accepted · Queued" : "Queued",
      tone: "queued",
      accepted,
    };
  }
  if (accepted) {
    return { icon: "succeeded", label: "Accepted", tone: "accepted" };
  }
  if (statuses.has("succeeded")) {
    return { icon: "ready", label: "Take ready", tone: "ready" };
  }
  if (statuses.has("failed") || statuses.has("cancelled")) {
    return { icon: "failed", label: "Needs attention", tone: "failed" };
  }
  return { icon: "idle", label: "Draft", tone: "draft" };
}

function studioSelectedItem() {
  if (!STUDIO.project) return null;
  return (STUDIO.project.items || []).find(
    (item) => item.id === STUDIO.selectedItemId,
  ) || null;
}

function studioTargetMedia(project = STUDIO.project) {
  if (!project) return "image";
  return project.output_media || (project.kind === "video" ? "video" : "image");
}

function studioAnchorMedia(project = STUDIO.project) {
  const anchor = project?.anchor || {};
  return anchor.media || "image";
}

function studioContinueOptions(project) {
  const target = studioTargetMedia(project);
  if (target === "video") {
    return [
      { value: "edit", label: "Restyle the clip" },
      { value: "seed", label: "Prompt + seed" },
    ];
  }
  return [
    { value: "edit", label: "Edit reference" },
    { value: "seed", label: "Prompt + seed" },
  ];
}

function studioJobThumb(job) {
  if (!job) return "";
  const output = (job.outputs || [])[0];
  if (output) {
    return withToken(output.kind === "image"
      ? output.url
      : "/media/thumbnails/" + job.id + ".jpg");
  }
  return withToken("/media/thumbnails/" + job.id + ".jpg");
}

function studioItemCover(item) {
  const jobs = (item.jobs || []).filter((job) => job.status === "succeeded" && job.outputs?.length);
  const chosen = jobs.find((job) => job.id === item.chosen_job_id);
  const job = chosen || jobs[0];
  if (job) return studioJobThumb(job);
  // An edit item shows its source image until a take replaces it.
  const source = item.kind === "edit" && studioTargetMedia() === "image"
    ? (item.reference_ids || [])[0] : null;
  return source ? withToken("/media/inputs/" + source) : "";
}

function studioStartPolling() {
  if (STUDIO.poll) {
    clearInterval(STUDIO.poll);
    STUDIO.poll = null;
  }
  if (!STUDIO.project || !STUDIO.project.active) return;
  STUDIO.poll = setInterval(() => {
    if (!STUDIO.project || $("#view-studio").classList.contains("hidden")) {
      clearInterval(STUDIO.poll);
      STUDIO.poll = null;
      return;
    }
    refreshStudioProject({ quiet: true });
  }, 1500);
}

async function loadStudioTemplates() {
  try {
    const data = await api("/api/studio/templates");
    STUDIO.templates = data.templates || [];
  } catch (error) {
    console.warn("studio templates failed", error);
    STUDIO.templates = [];
  }
  renderStudioProjectTemplates();
}

async function loadStudioRecipes() {
  try {
    const data = await api("/api/recipes");
    STUDIO.recipes = data.recipes || [];
  } catch (error) {
    console.warn("studio recipes failed", error);
    STUDIO.recipes = [];
  }
}

async function loadStudioPalettes() {
  if (!STUDIO.palettesLoaded) {
    STUDIO.palettesLoaded = api("/api/studio/palettes")
      .then((data) => {
        STUDIO.palettes = data.presets || [];
        return STUDIO.palettes;
      })
      .catch((error) => {
        console.warn("studio palettes failed", error);
        STUDIO.palettes = [];
        return STUDIO.palettes;
      });
  }
  return STUDIO.palettesLoaded;
}

function renderStudioProjectTemplates(media = null) {
  const select = $("#studio-project-template");
  if (!select) return;
  const current = select.value;
  select.innerHTML = "";
  for (const group of studioTemplateGroups(media)) {
    for (const template of group.templates) {
      const option = document.createElement("option");
      option.value = template.id;
      option.textContent = template.name;
      select.appendChild(option);
    }
  }
  const available = [...select.options].map((option) => option.value);
  if (current && available.includes(current)) select.value = current;
  else if (available.length) select.selectedIndex = 0;
}

async function loadStudioProjects() {
  try {
    const data = await api("/api/studio/projects");
    STUDIO.projects = data.projects || [];
  } catch (error) {
    console.warn("studio projects failed", error);
    STUDIO.projects = [];
  }
  renderStudioProjects();
}

function studioNavigationFocusKey(list, active = document.activeElement) {
  if (!list?.contains(active)) return null;
  return {
    projectId: active.dataset?.projectId || null,
    itemId: active.dataset?.studioItemId || null,
  };
}

function restoreStudioNavigationFocus(list, key) {
  if (!key) return;
  const candidates = [...list.querySelectorAll(
    "[data-project-id], [data-studio-item-id]",
  )];
  const target = key.itemId
    ? candidates.find((node) => node.dataset.studioItemId === key.itemId)
    : candidates.find((node) => node.dataset.projectId === key.projectId);
  target?.focus();
}

function renderStudioProjects() {
  const list = $("#studio-project-list");
  if (!list) return;
  const focusKey = studioNavigationFocusKey(list);
  list.innerHTML = "";
  const groups = [
    { key: "image", label: "Image", projects: [] },
    { key: "video", label: "Video", projects: [] },
  ];
  for (const project of STUDIO.projects) {
    const video = project.output_media === "video" || project.kind === "video";
    groups[video ? 1 : 0].projects.push(project);
  }
  const activeKey = STUDIO.project
    ? (studioTargetMedia(STUDIO.project) === "video" ? "video" : "image")
    : null;
  for (const group of groups) {
    // A group opens by itself when it gains a project or holds the open one.
    const before = STUDIO.railCounts?.[group.key];
    if (before !== undefined && group.projects.length > before) studioRailSet(group.key, true);
    if (STUDIO.project && group.key === activeKey && STUDIO.railAutoOpen !== STUDIO.project.id) {
      studioRailSet(group.key, true);
    }
    (STUDIO.railCounts ||= {})[group.key] = group.projects.length;
    const open = studioRailOpen(group.key);
    const head = document.createElement("button");
    head.type = "button";
    head.className = "studio-subhead studio-project-group" + (open ? " open" : "");
    head.setAttribute("aria-expanded", String(open));
    const caret = document.createElement("span");
    caret.className = "studio-group-caret";
    caret.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.className = "studio-group-label";
    label.textContent = group.label;
    const count = document.createElement("span");
    count.className = "studio-group-count";
    count.textContent = String(group.projects.length);
    head.append(caret, label, count);
    head.addEventListener("click", () => {
      studioRailSet(group.key, !studioRailOpen(group.key));
      renderStudioProjects();
    });
    list.appendChild(head);
    if (!open) continue;
    if (!group.projects.length) {
      const empty = document.createElement("div");
      empty.className = "studio-empty";
      empty.textContent = `No ${group.label.toLowerCase()} projects yet.`;
      list.appendChild(empty);
      continue;
    }
    for (const project of group.projects) {
      const tile = document.createElement("div");
      tile.className = "studio-project" +
        (STUDIO.project && STUDIO.project.id === project.id ? " active" : "");
      const row = document.createElement("div");
      row.className = "studio-project-row";
      const open = document.createElement("button");
      open.type = "button";
      open.className = "studio-project-open";
      open.dataset.projectId = project.id;
      const current = STUDIO.project && STUDIO.project.id === project.id;
      open.setAttribute("aria-pressed", String(Boolean(current)));
      const heading = document.createElement("span");
      heading.className = "studio-project-heading";
      const name = document.createElement("span");
      name.className = "studio-project-name";
      name.textContent = project.name;
      heading.append(name);
      const meta = document.createElement("span");
      meta.className = "studio-project-meta";
      const stage = document.createElement("span");
      stage.className = "studio-project-stage " + (project.stage || "draft");
      setStatusLabel(
        stage,
        project.stage === "producing" ? "running"
          : project.stage === "locked" ? "ready"
            : project.stage === "done" ? "succeeded"
              : "idle",
        studioStageLabel(project.stage),
      );
      const counts = document.createElement("span");
      counts.className = "tiny muted";
      counts.textContent = [
        `${project.item_count || 0} item${project.item_count === 1 ? "" : "s"}`,
        project.job_count ? `${project.job_count} job${project.job_count === 1 ? "" : "s"}` : null,
      ].filter(Boolean).join(" · ");
      meta.append(stage, counts);
      open.append(heading, meta);
      open.addEventListener("click", () => openStudioProject(project.id));

      const actions = document.createElement("div");
      actions.className = "studio-project-actions";
      actions.append(
        studioIconButton("rename", "Rename project", async () => {
          await openStudioProject(project.id);
          if (STUDIO.project?.id === project.id) openStudioRenameModal();
        }),
        studioIconButton("refresh", "Refresh project", async () => {
          if (STUDIO.project?.id === project.id) await refreshStudioProject();
          else await loadStudioProjects();
        }),
        studioIconButton("delete", "Delete project", () => deleteStudioProject(project)),
      );
      row.append(open, actions);
      tile.appendChild(row);
      if (current && STUDIO.project?.items?.length) {
        const scenes = document.createElement("div");
        scenes.className = "studio-scene-tree";
        scenes.setAttribute("aria-label", `${project.name} scenes`);
        for (const [itemIndex, item] of STUDIO.project.items.entries()) {
          const scene = document.createElement("button");
          scene.type = "button";
          scene.className = "studio-tree-scene" +
            (item.id === STUDIO.selectedItemId ? " active" : "");
          scene.dataset.studioItemId = item.id;
          scene.setAttribute("aria-pressed", String(item.id === STUDIO.selectedItemId));
          const number = document.createElement("span");
          number.className = "studio-scene-number";
          number.textContent = studioSceneNumber(itemIndex);
          const label = document.createElement("span");
          label.className = "studio-tree-scene-label";
          label.textContent = item.label || item.prompt || "Untitled scene";
          const state = studioItemState(item);
          const stateLabel = document.createElement("span");
          stateLabel.className = "studio-state " + state.tone;
          const srState = document.createElement("span");
          srState.className = "sr-only";
          srState.textContent = state.label;
          stateLabel.replaceChildren(statusIcon(state.icon), srState);
          scene.append(number, label, stateLabel);
          scene.title = `Scene ${itemIndex + 1}: ${label.textContent} · ${state.label}`;
          scene.addEventListener("click", (event) => selectStudioItem(item.id, {
            openSheet: true,
            returnFocus: event.currentTarget,
          }));
          scenes.appendChild(scene);
        }
        tile.appendChild(scenes);
      }
      list.appendChild(tile);
    }
  }
  STUDIO.railAutoOpen = STUDIO.project?.id || null;
  restoreStudioNavigationFocus(list, focusKey);
}

function selectStudioItem(itemId, {
  openSheet = false,
  returnFocus = document.activeElement,
} = {}) {
  const returnSelector = returnFocus?.closest?.(".studio-card")
    ? ".studio-card"
    : ".studio-tree-scene";
  STUDIO.selectedItemId = itemId;
  updateUrl({ item: itemId });
  renderStudio();
  if (openSheet) openStudioInspectorSheet({ returnFocus, returnSelector });
}

async function openStudioView(projectId = null) {
  if (!state.profiles.length) {
    try {
      await loadProfiles();
    } catch (error) {
      console.warn("studio profiles failed", error);
    }
  }
  $("#view-create").classList.add("hidden");
  $("#view-studio").classList.remove("hidden");
  $("#settings-modal").classList.add("hidden");
  $("#docs-modal").classList.add("hidden");
  const requestedItem = new URLSearchParams(location.search).get("item");
  updateUrl({
    view: "studio",
    project: projectId || null,
    item: projectId ? requestedItem : null,
    panel: null,
    tab: null,
  });
  await Promise.all([
    loadStudioTemplates(),
    loadStudioProjects(),
    loadStudioRecipes(),
    loadStudioPalettes(),
  ]);
  const target = projectId || STUDIO.projects[0]?.id || null;
  if (requestedItem) STUDIO.selectedItemId = requestedItem;
  if (target) await openStudioProject(target);
  else renderStudio();
}

function closeStudioView() {
  if (STUDIO.poll) {
    clearInterval(STUDIO.poll);
    STUDIO.poll = null;
  }
  $("#view-studio").classList.add("hidden");
  $("#view-create").classList.remove("hidden");
  closeStudioInspectorSheet({ restoreFocus: false });
  closeStudioProjectModal();
  updateUrl({ view: null, project: null, item: null, panel: null, tab: null });
}

async function openStudioProject(projectId) {
  const request = ++STUDIO.projectRequest;
  try {
    const project = await api("/api/studio/projects/" + encodeURIComponent(projectId));
    if (request !== STUDIO.projectRequest) return;
    STUDIO.project = project;
    STUDIO.selectedItemId = (project.items || []).some(
      (item) => item.id === STUDIO.selectedItemId,
    )
      ? STUDIO.selectedItemId
      : (project.items || [])[0]?.id || null;
    updateUrl({
      view: "studio",
      project: projectId,
      item: STUDIO.selectedItemId || null,
      panel: null,
      tab: null,
    });
    renderStudio();
    studioStartPolling();
    const filed = await fileStudioExtractions(project);
    if (filed && STUDIO.project?.id === projectId) {
      await refreshStudioProject({ quiet: true });
    }
  } catch (error) {
    if (request !== STUDIO.projectRequest) return;
    toast(error.message, "error");
    STUDIO.project = null;
    updateUrl({ project: null, item: null });
    renderStudio();
  }
}

async function refreshStudioProject({ quiet = false } = {}) {
  if (!STUDIO.project || STUDIO.loading) return;
  const projectId = STUDIO.project.id;
  const startedRevision = studioSettingsRevision(projectId);
  let filed = false;
  STUDIO.loading = true;
  try {
    const project = await api("/api/studio/projects/" + encodeURIComponent(projectId));
    if (STUDIO.project?.id !== projectId) return;
    const localSettings = STUDIO.project.settings || {};
    const localPalette = Object.prototype.hasOwnProperty.call(localSettings, "palette")
      ? localSettings.palette
      : null;
    const localHasDescription = Object.prototype.hasOwnProperty.call(
      localSettings,
      "description",
    );
    const localDescription = localSettings.description;
    const pendingSave = Boolean(STUDIO.paletteProjectSaves?.has(projectId));
    const newerSettings = studioSettingsRevision(projectId) !== startedRevision;
    STUDIO.project = project;
    if (pendingSave || newerSettings) {
      reconcileStudioProjectSetting(projectId, "palette", localPalette);
      reconcileStudioProjectSetting(
        projectId,
        "description",
        localHasDescription ? localDescription : null,
      );
    }
    if (!(project.items || []).some(
      (item) => item.id === STUDIO.selectedItemId,
    )) {
      STUDIO.selectedItemId = (project.items || [])[0]?.id || null;
    }
    const active = document.activeElement;
    const tag = active?.tagName;
    const editing = Boolean(
      active
      && ["INPUT", "TEXTAREA", "SELECT"].includes(tag)
      && (active.closest("#studio-inspector-body") || active.closest("#studio-draft")),
    );
    renderStudio({ preserveEditor: editing });
    studioStartPolling();
    loadStudioProjects();
    filed = await fileStudioExtractions(project);
  } catch (error) {
    if (STUDIO.project?.id !== projectId) return;
    if (!quiet) toast(error.message, "error");
    if (STUDIO.poll) {
      clearInterval(STUDIO.poll);
      STUDIO.poll = null;
    }
  } finally {
    STUDIO.loading = false;
  }
  if (filed && STUDIO.project?.id === projectId) {
    await refreshStudioProject({ quiet: true });
  }
}

function studioSheetLayout() {
  return window.matchMedia("(max-width: 700px)").matches;
}

function setStudioSheetBackgroundInert(active) {
  if (active) {
    if (STUDIO.sheetInertElements.length) return;
    for (const element of [
      document.querySelector(".topbar"),
      $("#studio-view-bar"),
      $(".studio-rail"),
      $(".studio-main"),
    ]) {
      if (element && !element.inert) {
        element.inert = true;
        STUDIO.sheetInertElements.push(element);
      }
    }
    return;
  }
  for (const element of STUDIO.sheetInertElements) element.inert = false;
  STUDIO.sheetInertElements = [];
}

function studioSheetFocusableElements() {
  const inspector = $("#studio-inspector");
  if (!inspector) return [];
  return Array.from(inspector.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), '
      + 'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
  )).filter((element) => (
    !element.closest(".hidden, [hidden]")
      && (typeof element.getClientRects !== "function" || element.getClientRects().length > 0)
  ));
}

function syncStudioInspectorSheet() {
  const inspector = $("#studio-inspector");
  const scrim = $("#studio-inspector-scrim");
  if (!inspector || !scrim) return;
  const narrow = studioSheetLayout();
  if (!narrow) {
    STUDIO.sheetOpen = false;
    inspector.classList.remove("sheet-open");
    inspector.inert = false;
    inspector.setAttribute("aria-hidden", "false");
    inspector.setAttribute("role", "region");
    inspector.removeAttribute("aria-modal");
    scrim.classList.add("hidden");
    setStudioSheetBackgroundInert(false);
    return;
  }
  inspector.classList.toggle("sheet-open", STUDIO.sheetOpen);
  const nestedOpen = STUDIO.nestedDialog && !STUDIO.nestedDialog.classList.contains("hidden");
  inspector.inert = !STUDIO.sheetOpen || nestedOpen;
  inspector.setAttribute("aria-hidden", String(!STUDIO.sheetOpen || nestedOpen));
  inspector.setAttribute("role", "dialog");
  if (STUDIO.sheetOpen) inspector.setAttribute("aria-modal", "true");
  else inspector.removeAttribute("aria-modal");
  scrim.classList.toggle("hidden", !STUDIO.sheetOpen);
  setStudioSheetBackgroundInert(STUDIO.sheetOpen);
}

function openStudioInspectorSheet({ returnFocus = document.activeElement, returnSelector = null } = {}) {
  if (!studioSheetLayout() || !STUDIO.project) return;
  STUDIO.sheetReturnFocus = returnFocus && returnFocus !== document.body
    ? returnFocus
    : null;
  STUDIO.sheetReturnSelector = returnSelector;
  STUDIO.sheetOpen = true;
  syncStudioInspectorSheet();
  requestAnimationFrame(() => {
    const close = $("#studio-inspector-close");
    const target = $("#studio-draft:not(.hidden) summary")
      || $("#studio-item-label")
      || $("#studio-cast:not(.hidden) summary")
      || close;
    target?.focus();
  });
}

function openStudioInspector(event) {
  if (studioSheetLayout()) {
    openStudioInspectorSheet({ returnFocus: event?.currentTarget || document.activeElement });
    return;
  }
  const target = $("#studio-item-label")
    || $("#studio-draft:not(.hidden) summary")
    || $("#studio-cast:not(.hidden) summary")
    || $("#studio-inspector");
  target?.focus();
}

function closeStudioInspectorSheet({ restoreFocus = true } = {}) {
  if (!STUDIO.sheetOpen) {
    syncStudioInspectorSheet();
    return;
  }
  STUDIO.sheetOpen = false;
  syncStudioInspectorSheet();
  const previous = STUDIO.sheetReturnFocus;
  const previousSelector = STUDIO.sheetReturnSelector;
  STUDIO.sheetReturnFocus = null;
  STUDIO.sheetReturnSelector = null;
  if (!restoreFocus) return;
  const fallback = [...document.querySelectorAll("[data-studio-item-id]")]
    .filter((element) => !previousSelector || element.matches(previousSelector))
    .find((element) => element.dataset.studioItemId === STUDIO.selectedItemId);
  const target = previous?.isConnected ? previous : fallback;
  target?.focus();
}

function handleStudioSheetKeyboard(event) {
  if (
    !STUDIO.sheetOpen
    || !studioSheetLayout()
    || !$("#kiyora-stopped")?.classList.contains("hidden")
  ) return;
  if (STUDIO.nestedDialog && !STUDIO.nestedDialog.classList.contains("hidden")) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeStudioInspectorSheet();
    return;
  }
  if (event.key !== "Tab") return;
  const inspector = $("#studio-inspector");
  const focusable = studioSheetFocusableElements();
  if (!focusable.length) {
    event.preventDefault();
    inspector.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const outside = !inspector.contains(document.activeElement);
  if (event.shiftKey && (document.activeElement === first || outside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || outside)) {
    event.preventDefault();
    first.focus();
  }
}

function openStudioNestedDialog(dialog) {
  if (!STUDIO.sheetOpen || !dialog || STUDIO.nestedDialog === dialog) return false;
  STUDIO.nestedDialog = dialog;
  STUDIO.nestedReturnFocus = document.activeElement;
  STUDIO.nestedReturnKey = {
    id: document.activeElement?.id || null,
    action: document.activeElement?.dataset?.studioTakeAction || null,
    jobId: document.activeElement?.dataset?.studioJobId || null,
    castId: document.activeElement?.dataset?.studioCastId || null,
  };
  dialog.classList.add("studio-nested-dialog");
  const inspector = $("#studio-inspector");
  inspector.inert = true;
  inspector.setAttribute("aria-hidden", "true");
  return true;
}

function closeStudioNestedDialog(dialog) {
  if (!STUDIO.nestedDialog || STUDIO.nestedDialog !== dialog) return false;
  dialog.classList.remove("studio-nested-dialog");
  STUDIO.nestedDialog = null;
  const returnFocus = STUDIO.nestedReturnFocus;
  const returnKey = STUDIO.nestedReturnKey;
  STUDIO.nestedReturnFocus = null;
  STUDIO.nestedReturnKey = null;
  if (STUDIO.sheetOpen && studioSheetLayout()) {
    const inspector = $("#studio-inspector");
    inspector.inert = false;
    inspector.setAttribute("aria-hidden", "false");
    requestAnimationFrame(() => {
      if (returnFocus?.isConnected) {
        returnFocus.focus();
        return;
      }
      const replacement = returnKey?.id
        ? document.getElementById(returnKey.id)
        : returnKey?.action && returnKey?.jobId
          ? [...inspector.querySelectorAll("[data-studio-take-action]")]
              .find((node) =>
                node.dataset.studioTakeAction === returnKey.action
                  && node.dataset.studioJobId === returnKey.jobId,
              )
          : returnKey?.castId
            ? [...inspector.querySelectorAll("[data-studio-cast-id]")]
                .find((node) => node.dataset.studioCastId === returnKey.castId)
            : null;
      (replacement || $("#studio-inspector-close"))?.focus();
    });
  }
  return true;
}

function suspendStudioForStopped() {
  const nested = STUDIO.nestedDialog;
  if (nested) {
    nested.classList.remove("studio-nested-dialog");
    nested.classList.add("hidden");
  }
  STUDIO.nestedDialog = null;
  STUDIO.nestedReturnFocus = null;
  STUDIO.nestedReturnKey = null;
  STUDIO.sheetOpen = false;
  STUDIO.sheetReturnFocus = null;
  STUDIO.sheetReturnSelector = null;
  syncStudioInspectorSheet();
  setStudioSheetBackgroundInert(false);
}

function studioNestedFocusable(dialog) {
  return Array.from(dialog.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), '
      + 'textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])',
  )).filter((element) => (
    !element.closest(".hidden, [hidden]")
      && (typeof element.getClientRects !== "function" || element.getClientRects().length > 0)
  ));
}

function handleStudioNestedDialogKeyboard(event) {
  const dialog = STUDIO.nestedDialog;
  if (
    !dialog
    || dialog.classList.contains("hidden")
    || !$("#kiyora-stopped")?.classList.contains("hidden")
  ) return;
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopImmediatePropagation();
    if (dialog.id === "studio-cast-modal") closeStudioCastModal();
    else if (dialog.id === "studio-transfer-modal") closeStudioTransfer();
    else if (dialog.id === "compare-modal" && typeof closeCompare === "function") closeCompare();
    else dialog.classList.add("hidden");
    return;
  }
  if (event.key !== "Tab") return;
  event.stopImmediatePropagation();
  const focusable = studioNestedFocusable(dialog);
  if (!focusable.length) {
    event.preventDefault();
    dialog.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const outside = !dialog.contains(document.activeElement);
  if (event.shiftKey && (document.activeElement === first || outside)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && (document.activeElement === last || outside)) {
    event.preventDefault();
    first.focus();
  }
}

function renderStudio({ preserveEditor = false } = {}) {
  const project = STUDIO.project;
  $("#studio-project-name").textContent = project ? project.name : "No project selected";
  $("#studio-project-meta").textContent = project
    ? [
        studioStageLabel(project.stage),
        `${(project.items || []).length} item${(project.items || []).length === 1 ? "" : "s"}`,
        project.active ? `${project.active} running` : null,
        project.template_meta?.name || project.template,
      ].filter(Boolean).join(" · ")
    : "Pick a project or create one from a template.";
  $("#studio-status").textContent = project?.active
    ? `${project.active} job${project.active === 1 ? "" : "s"} running`
    : "";
  $("#studio-unlock").classList.toggle(
    "hidden",
    !project || !project.anchor?.upload_id,
  );
  $("#studio-inspector-open").classList.toggle("hidden", !project);
  const edit = studioIsEdit(project);
  $("#studio-batch").classList.toggle("hidden", !project || edit);
  $("#studio-edit-batch").classList.toggle("hidden", !project || !edit);
  $("#studio-batch-toggle").classList.toggle("hidden", !project);
  $("#studio-transfer-open").classList.toggle("hidden", !project);
  $("#studio-batch-toggle-label").textContent = edit ? "Add images" : "Batch add";
  if (edit && STUDIO.editProjectId !== project.id) {
    STUDIO.editProjectId = project.id;
    $("#studio-edit-batch").open = !(project.items || []).length;
  }
  renderStudioEditPanel();
  syncStudioBatchToggle();

  renderStudioAnchor();
  renderStudioBrief();
  renderStudioDraft({ preserveEditor });
  renderStudioStage();
  renderStudioBoard();
  renderStudioCast();
  renderStudioInspector({ preserveEditor });
  renderStudioStrip();
  renderStudioBatchProgress();
  syncStudioBatchControls();
  renderStudioProjects();
  syncStudioInspectorSheet();
}

function renderStudioBatchProgress() {
  const box = $("#studio-batch-progress");
  const bar = $("#studio-batch-progress-bar");
  const label = $("#studio-batch-progress-label");
  if (!box || !bar || !label || !STUDIO.project) {
    box?.classList.add("hidden");
    return;
  }
  const originJobs = STUDIO.batchJobs.get(STUDIO.project.id);
  const current = new Map(originJobs || []);
  for (const item of STUDIO.project.items || []) {
    for (const job of item.jobs || []) {
      if (current.has(job.id)) current.set(job.id, job);
    }
  }
  STUDIO.batchJobs.set(STUDIO.project.id, current);
  if (!current.size) {
    box.classList.add("hidden");
    return;
  }
  const jobs = Array.from(current.values());
  const counts = { queued: 0, running: 0, succeeded: 0, failed: 0, cancelled: 0 };
  let progress = 0;
  for (const job of jobs) {
    const status = counts[job.status] === undefined ? "failed" : job.status;
    counts[status] += 1;
    if (["succeeded", "failed", "cancelled"].includes(job.status)) progress += 100;
    else if (job.status === "running") {
      const pct = Number(job.progress_pct);
      progress += Number.isFinite(pct) ? Math.max(0, Math.min(100, pct)) : 5;
    }
  }
  const average = Math.round(progress / jobs.length);
  const active = counts.queued + counts.running;
  const paused = Boolean(STUDIO.project?.settings?.batch_paused);
  bar.style.width = average + "%";
  bar.classList.toggle("indeterminate", active > 0 && average === 0);
  label.textContent = [
    `${average}%`,
    counts.running ? `${counts.running} running` : null,
    counts.queued ? `${counts.queued} queued${paused ? " (paused)" : ""}` : null,
    counts.succeeded ? `${counts.succeeded} complete` : null,
    counts.failed + counts.cancelled
      ? `${counts.failed + counts.cancelled} need attention`
      : null,
  ].filter(Boolean).join(" · ");
  box.classList.remove("hidden");
  box.setAttribute("aria-label", `Batch progress: ${label.textContent}`);
}

function syncStudioBatchControls() {
  const projectId = STUDIO.project?.id || null;
  const busy = Boolean(projectId && STUDIO.batchRequests.has(projectId));
  const add = $("#btn-studio-batch-add");
  const generate = $("#btn-studio-batch-generate");
  if (add) {
    add.disabled = busy;
    add.textContent = "Add items";
  }
  if (generate) {
    generate.disabled = busy;
    generate.textContent = "Add & generate";
  }
}

function renderStudioAnchor() {
  const box = $("#studio-anchor");
  const project = STUDIO.project;
  const anchor = project?.anchor || {};
  if (!project || !anchor.upload_id) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  box.innerHTML = "";
  const source = withToken("/media/inputs/" + anchor.upload_id);
  if ((anchor.media || "image") === "video") {
    const clip = document.createElement("video");
    clip.className = "studio-anchor-thumb";
    clip.src = source;
    clip.muted = true;
    clip.loop = true;
    clip.playsInline = true;
    clip.controls = true;
    clip.preload = "metadata";
    box.append(clip);
  } else {
    const thumb = document.createElement("img");
    thumb.className = "studio-anchor-thumb";
    thumb.src = source;
    thumb.alt = "";
    box.append(thumb);
  }
  const body = document.createElement("div");
  body.className = "studio-anchor-body";
  const title = document.createElement("div");
  title.className = "studio-anchor-title";
  title.textContent = "Locked direction";
  const prompt = document.createElement("div");
  prompt.className = "tiny muted studio-anchor-prompt";
  prompt.textContent = anchor.prompt || "";
  const meta = document.createElement("div");
  meta.className = "tiny muted";
  const continuationLabel = anchor.continuation === "seed"
    ? "prompt + seed"
    : studioTargetMedia(project) === "video" && (anchor.media || "image") === "image"
      ? "animated still"
      : "edit reference";
  meta.textContent = [
    anchor.profile,
    anchor.media === "video" ? "clip" : "still",
    anchor.seed !== undefined && anchor.seed !== null ? `seed ${anchor.seed}` : null,
    continuationLabel,
  ].filter(Boolean).join(" · ");
  body.append(title, prompt, meta);
  const cast = document.createElement("button");
  cast.type = "button";
  cast.className = "ghost small";
  cast.textContent = "Add to cast";
  cast.title = "Save the locked direction as a named cast reference";
  cast.addEventListener("click", () => openStudioCastModal({
    jobId: anchor.job_id || null,
    uploadId: anchor.upload_id || null,
    prompt: anchor.prompt || "",
  }));
  body.appendChild(cast);
  box.append(body);
}

function renderStudioBrief() {
  const box = $("#studio-brief");
  const project = STUDIO.project;
  box.classList.toggle("hidden", !project);
  if (!project) return;
  const description = $("#studio-project-description");
  if (description && document.activeElement !== description) {
    description.value = project.settings?.description ||
      project.template_meta?.description || "";
  }
  const list = $("#studio-pin-list");
  list.innerHTML = "";
  const pins = project.pins || [];
  const summary = $("#studio-brief-summary");
  if (summary) summary.textContent = studioBriefSummaryText(project);
  renderStudioBriefPalette(project);
  if (!pins.length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent = "No pinned references yet.";
    list.appendChild(empty);
    return;
  }
  for (const pin of pins) {
    const row = document.createElement("div");
    row.className = "studio-pin";
    const link = document.createElement("a");
    link.className = "studio-pin-open";
    link.href = withToken(pin.url);
    link.target = "_blank";
    link.rel = "noopener";
    if (pin.kind === "video") {
      const clip = document.createElement("video");
      clip.src = withToken(pin.url);
      clip.muted = true;
      clip.loop = true;
      clip.playsInline = true;
      clip.preload = "metadata";
      link.appendChild(clip);
    } else {
      const img = document.createElement("img");
      img.src = withToken(pin.url);
      img.alt = "";
      link.appendChild(img);
    }
    const name = document.createElement("span");
    name.className = "studio-pin-name";
    name.textContent = pin.original_name || pin.id;
    link.appendChild(name);
    row.append(link, studioIconButton("delete", "Remove pinned reference", () => removeStudioPin(pin.id)));
    list.appendChild(row);
  }
}

function studioBriefSummaryText(project = STUDIO.project) {
  if (!project) return "";
  const text = (project.settings?.description || "").trim();
  const pins = project.pins || [];
  const palette = window.KiyoraColorPalette?.summary(project.settings?.palette) || "None";
  return [
    text ? text.slice(0, 80) + (text.length > 80 ? "…" : "") : "No description",
    `${pins.length} pinned`,
    `Palette: ${palette}`,
  ].join(" · ");
}

function renderStudioBriefPalette(project) {
  const host = $("#studio-palette");
  if (!host || !project) return;
  const active = document.activeElement;
  if (
    host.dataset.paletteProject === project.id
    && active
    && host.contains(active)
  ) {
    return;
  }
  host.dataset.paletteProject = project.id;
  const paletteApi = window.KiyoraColorPalette;
  if (!paletteApi) return;
  paletteApi.render(host, {
    value: project.settings?.palette || null,
    presets: STUDIO.palettes || [],
    scope: "project",
    inherited: null,
    onChange: (palette) => saveStudioProjectPalette(palette),
  });
}

function studioSettingsRevision(projectId) {
  if (!STUDIO.settingsRevisions) STUDIO.settingsRevisions = new Map();
  return STUDIO.settingsRevisions.get(projectId) || 0;
}

function bumpStudioSettingsRevision(projectId) {
  if (!STUDIO.settingsRevisions) STUDIO.settingsRevisions = new Map();
  const next = (STUDIO.settingsRevisions.get(projectId) || 0) + 1;
  STUDIO.settingsRevisions.set(projectId, next);
  return next;
}

function reconcileStudioProjectSetting(projectId, key, value) {
  if (STUDIO.project?.id !== projectId) return;
  const settings = { ...(STUDIO.project.settings || {}) };
  if (value === null || value === undefined) delete settings[key];
  else settings[key] = value;
  STUDIO.project.settings = settings;
  const summary = $("#studio-brief-summary");
  if (summary) summary.textContent = studioBriefSummaryText(STUDIO.project);
}

function studioProjectSettingsSave(projectId) {
  if (!STUDIO.paletteProjectSaves) STUDIO.paletteProjectSaves = new Map();
  let entry = STUDIO.paletteProjectSaves.get(projectId);
  if (entry) return entry;
  const project = STUDIO.project?.id === projectId ? STUDIO.project : null;
  const initial = { ...(project?.settings || {}) };
  entry = {
    projectId,
    timer: null,
    dirty: false,
    revision: 0,
    promise: null,
    error: null,
    palette: initial.palette || null,
    settings: initial,
  };
  entry.flush = () => {
    if (entry.timer) {
      clearTimeout(entry.timer);
      entry.timer = null;
    }
    if (!entry.promise) {
      entry.promise = (async () => {
        while (entry.dirty) {
          if (entry.timer) {
            clearTimeout(entry.timer);
            entry.timer = null;
          }
          const revision = entry.revision;
          const palette = entry.palette;
          const base = STUDIO.project?.id === entry.projectId
            ? (STUDIO.project.settings || {})
            : (entry.settings || {});
          const settings = { ...base };
          if (palette) settings.palette = palette;
          else delete settings.palette;
          const hasDescription = Object.prototype.hasOwnProperty.call(
            settings,
            "description",
          );
          const description = settings.description;
          entry.settings = settings;
          entry.dirty = false;
          try {
            await api(
              "/api/studio/projects/" + encodeURIComponent(entry.projectId),
              { method: "PATCH", json: { settings } },
            );
            entry.error = null;
            bumpStudioSettingsRevision(entry.projectId);
          } catch (error) {
            entry.error = error;
            entry.dirty = true;
            throw error;
          }
          if (entry.revision === revision) {
            reconcileStudioProjectSetting(entry.projectId, "palette", palette || null);
            reconcileStudioProjectSetting(
              entry.projectId,
              "description",
              hasDescription ? description : null,
            );
          } else {
            entry.dirty = true;
          }
        }
        if (entry.timer) {
          clearTimeout(entry.timer);
          entry.timer = null;
        }
        if (STUDIO.paletteProjectSaves?.get(entry.projectId) === entry) {
          STUDIO.paletteProjectSaves.delete(entry.projectId);
        }
      })().finally(() => {
        entry.promise = null;
      });
    }
    return entry.promise;
  };
  STUDIO.paletteProjectSaves.set(projectId, entry);
  return entry;
}

function saveStudioProjectPalette(palette) {
  const project = STUDIO.project;
  if (!project) return;
  const projectId = project.id;
  const entry = studioProjectSettingsSave(projectId);
  const settings = { ...(project.settings || {}) };
  if (palette) settings.palette = palette;
  else delete settings.palette;
  project.settings = settings;
  entry.palette = palette || null;
  entry.settings = settings;
  entry.revision += 1;
  entry.dirty = true;
  entry.error = null;
  bumpStudioSettingsRevision(projectId);
  const summary = $("#studio-brief-summary");
  if (summary) summary.textContent = studioBriefSummaryText(project);
  if (entry.timer) clearTimeout(entry.timer);
  entry.timer = setTimeout(() => {
    entry.timer = null;
    entry.flush().catch((error) => {
      toast(error.message, "error");
    });
  }, 400);
}

async function saveStudioDescription() {
  const project = STUDIO.project;
  if (!project) return;
  const projectId = project.id;
  const value = $("#studio-project-description")?.value.trim() || "";
  const entry = studioProjectSettingsSave(projectId);
  const settings = { ...(project.settings || {}), description: value };
  project.settings = settings;
  entry.settings = settings;
  entry.palette = settings.palette || null;
  entry.revision += 1;
  entry.dirty = true;
  entry.error = null;
  bumpStudioSettingsRevision(projectId);
  try {
    await entry.flush();
  } catch (error) {
    if (STUDIO.project?.id === projectId) toast(error.message, "error");
  }
}

async function removeStudioPin(uploadId) {
  if (!STUDIO.project) return;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/pins/" + encodeURIComponent(uploadId),
      { method: "DELETE" },
    );
    toast("Reference removed", "ok");
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function pinStudioFiles(fileList) {
  if (!STUDIO.project) return;
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  for (const file of files) {
    const form = new FormData();
    form.append("file", file);
    try {
      const upload = await api("/api/uploads", { method: "POST", body: form });
      await api("/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) + "/pins", {
        method: "POST",
        json: { upload_id: upload.id },
      });
    } catch (error) {
      toast(error.message, "error");
      return;
    }
  }
  toast(`Pinned ${files.length} reference${files.length === 1 ? "" : "s"}`, "ok");
  await refreshStudioProject();
}

async function pinStudioTake(job) {
  if (!STUDIO.project) return;
  try {
    await api("/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) + "/pins", {
      method: "POST",
      json: { job_id: job.id },
    });
    toast("Pinned to project", "ok");
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

function studioGenerateLabel(item, profile) {
  const base = item.chosen_job_id ? "Generate next take" : "Generate";
  const paid = state.mode === "paid" || profile?.tier === "paid";
  if (!paid) return base;
  const estimate = paidEstimate(profile, currentBackend());
  return estimate > 0 ? `${base} · ≈$${estimate.toFixed(2)}` : `${base} · Paid`;
}

function renderStudioDraft({ preserveEditor = false } = {}) {
  const box = $("#studio-draft");
  const project = STUDIO.project;
  const show = Boolean(project && !project.anchor?.upload_id && !studioIsEdit(project));
  box.classList.toggle("hidden", !show);
  if (project && STUDIO.draftProjectId !== project.id) {
    STUDIO.draftProjectId = project.id;
    const prompt = $("#studio-draft-prompt");
    if (prompt) prompt.value = project.template_meta?.draft_prompt || "";
  }
  if (!show) return;
  syncStudioDraftButton();
  const target = studioTargetMedia(project);
  const select = $("#studio-draft-profile");
  if (preserveEditor && select.options.length && select.dataset.project === project.id) return;
  const wanted = project.settings?.draft_profile || "";
  const current = select.dataset.project === project.id
    ? (select.value || wanted)
    : wanted;
  select.dataset.project = project.id;
  select.innerHTML = "";
  const candidates = state.profiles.filter(
    (profile) => profile.kind === target && !profile.utility &&
      profile.available && profile.max_inputs === 0 &&
      (typeof profileModeAvailable !== "function" || profileModeAvailable(profile)),
  );
  appendProfileOptions(select, candidates, { withTier: false, hideT2V: false });
  if (candidates.some((profile) => profile.id === current)) select.value = current;
  renderStudioContinueMode(project);
}

function renderStudioContinueMode(project) {
  const mode = $("#studio-continue-mode");
  if (!mode) return;
  const options = studioContinueOptions(project);
  const signature = options.map((option) => option.value).join(",");
  if (mode.dataset.signature !== signature) {
    mode.dataset.signature = signature;
    const previous = STUDIO.continueModes[project.id];
    mode.innerHTML = "";
    for (const option of options) {
      const element = document.createElement("option");
      element.value = option.value;
      element.textContent = option.label;
      mode.appendChild(element);
    }
    const fallback = project.settings?.continue_from;
    const wanted = [previous, fallback].find((value) =>
      options.some((option) => option.value === value),
    );
    mode.value = wanted || options[0].value;
  }
  const storedMode = STUDIO.continueModes[project.id];
  if (storedMode && options.some((option) => option.value === storedMode)) {
    mode.value = storedMode;
  }
}

const STUDIO_STEPS = ["Draft", "Lock", "Produce"];
const STUDIO_EDIT_STEPS = ["Sources", "Edit", "Review"];

function studioIsEdit(project = STUDIO.project) {
  return project?.settings?.workflow === "edit";
}

function studioPendingItems(project = STUDIO.project) {
  return (project?.items || []).filter((item) => item.pending);
}

function renderStudioSteps(project) {
  const steps = $("#studio-steps");
  if (!steps) return;
  steps.classList.toggle("hidden", !project);
  steps.innerHTML = "";
  if (!project) return;
  const anchored = Boolean(project.anchor?.upload_id);
  const edit = studioIsEdit(project);
  const items = project.items || [];
  const current = edit
    ? (!items.length ? 0 : items.every((item) => item.chosen_job_id) ? 3 : 1)
    : !anchored ? 0
      : project.stage === "producing" ? 2
        : project.stage === "done" ? 3 : 1;
  for (const [index, name] of (edit ? STUDIO_EDIT_STEPS : STUDIO_STEPS).entries()) {
    const step = document.createElement("li");
    const state = index < current ? "done" : index === current ? "current" : "next";
    step.className = "studio-step " + state;
    if (state === "current") step.setAttribute("aria-current", "step");
    const mark = document.createElement("span");
    mark.className = "studio-step-mark";
    mark.textContent = state === "done" ? "✓" : String(index + 1);
    mark.setAttribute("aria-hidden", "true");
    const label = document.createElement("span");
    label.textContent = name;
    step.append(mark, label);
    steps.appendChild(step);
  }
}

function renderStudioStage() {
  const stage = $("#studio-stage");
  const project = STUDIO.project;
  renderStudioSteps(project);
  if (!project) {
    stage.classList.add("hidden");
    return;
  }
  stage.classList.remove("hidden");
  const target = studioTargetMedia(project);
  const noun = target === "video" ? "clip" : "image";
  if (studioIsEdit(project)) {
    const items = project.items || [];
    const accepted = items.filter((item) => item.chosen_job_id).length;
    stage.textContent = items.length
      ? `${accepted} of ${items.length} accepted · ${studioPendingItems(project).length} waiting. Accept one take per image to finish.`
      : "Add the images you want to edit, then describe the change once for all of them.";
    return;
  }
  if (project.anchor?.upload_id) {
    const anchorMedia = studioAnchorMedia(project);
    if (target === "video" && anchorMedia === "image") {
      stage.textContent = project.stage === "producing"
        ? "Animating the locked still. Accept a clip to keep continuity for the next shot."
        : "Still locked. Generate to animate it, then accept a clip to move on.";
    } else {
      stage.textContent = project.stage === "producing"
        ? `Producing ${noun}s from the locked direction. Accept takes to keep continuity.`
        : `Direction locked. Generate an item, then accept a take to move on.`;
    }
  } else {
    stage.textContent = target === "video"
      ? "Draft a few cheap clips, then lock the motion that feels right."
      : "Draft a few cheap takes, then lock the one that feels right.";
  }
}

function renderStudioBoard() {
  const board = $("#studio-board");
  board.innerHTML = "";
  const project = STUDIO.project;
  detachStudioLabelEditor();
  const layout = project?.template_meta?.layout || "grid";
  for (const name of ["strip", "shots"]) {
    board.classList.toggle(`layout-${name}`, layout === name);
  }
  if (!project) {
    board.innerHTML = '<div class="studio-empty">Create a project to start.</div>';
    return;
  }
  for (const [itemIndex, item] of (project.items || []).entries()) {
    const card = document.createElement("button");
    card.type = "button";
    const presentation = studioItemState(item);
    card.className = "studio-card" +
      (item.id === STUDIO.selectedItemId ? " active" : "") +
      " state-" + presentation.tone;
    card.dataset.studioItemId = item.id;
    card.setAttribute("aria-pressed", String(item.id === STUDIO.selectedItemId));
    card.setAttribute(
      "aria-label",
      `Scene ${itemIndex + 1}: ${item.label || item.prompt || "Untitled item"} · ${presentation.label}`,
    );
    const scene = document.createElement("span");
    scene.className = "studio-card-scene";
    const number = document.createElement("span");
    number.className = "studio-scene-number";
    number.textContent = studioSceneNumber(itemIndex);
    const state = document.createElement("span");
    state.className = "studio-state " + presentation.tone;
    const runningJob = (item.jobs || []).find((job) => job.status === "running");
    const flagText = presentation.tone === "running" && runningJob?.progress_max
      ? `${runningJob.progress_value || 0} / ${runningJob.progress_max}`
      : { accepted: "Accepted", running: "Running", queued: "Queued", ready: "Ready", failed: "Failed", draft: "Draft" }[presentation.tone]
        || presentation.label;
    setStatusLabel(state, presentation.icon, flagText);
    state.title = presentation.label;
    scene.append(number, state);
    const cover = studioItemCover(item);
    if (cover) {
      const img = document.createElement("img");
      img.className = "studio-card-image";
      img.src = cover;
      img.alt = "";
      img.onerror = () => img.remove();
      card.appendChild(img);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "studio-card-placeholder";
      placeholder.appendChild(uiIcon("image"));
      card.appendChild(placeholder);
    }
    const label = document.createElement("span");
    label.className = "studio-card-label";
    label.textContent = item.label || item.prompt || "Untitled item";
    label.title = "Click to rename";
    label.addEventListener("click", (event) => {
      event.stopPropagation();
      beginStudioLabelEdit(item.id);
    });
    const meta = document.createElement("span");
    meta.className = "studio-card-meta tiny muted";
    const takes = (item.jobs || []).length;
    meta.textContent = takes ? `${takes} take${takes === 1 ? "" : "s"}` : "no takes";
    card.append(scene, label, meta);
    card.addEventListener("click", (event) => selectStudioItem(item.id, {
      openSheet: true,
      returnFocus: event.currentTarget,
    }));
    board.appendChild(card);
  }
  const edit = studioIsEdit(project);
  const canAdd = edit || project.stage !== "draft" || Boolean(project.anchor?.upload_id);
  const add = document.createElement("button");
  add.type = "button";
  add.id = "studio-add-item";
  add.className = "studio-card studio-card-add";
  add.disabled = !canAdd;
  add.title = canAdd ? (edit ? "Add source images" : "Add a board item") : "Lock a direction first";
  add.innerHTML =
    '<span class="studio-card-add-icon" aria-hidden="true">+</span>' +
    `<span class="studio-card-label">${edit ? "Add images" : "Add item"}</span>` +
    `<span class="studio-card-meta tiny muted">${canAdd ? (edit ? "Each becomes an item" : "New board item") : "Lock a direction first"}</span>`;
  add.addEventListener("click", edit ? openStudioEditPanel : addStudioItem);
  board.appendChild(add);
  mountStudioLabelEditor();
}

// In-place rename of a board card's label. The card is a <button>, so the input is
// an overlay on the board rather than a child of the card.
function detachStudioLabelEditor() {
  if (STUDIO.labelEdit) STUDIO.labelEdit.input = null;
}

function beginStudioLabelEdit(itemId) {
  const item = (STUDIO.project?.items || []).find((entry) => entry.id === itemId);
  if (!item) return;
  const original = item.label || "";
  STUDIO.labelEdit = { itemId, original, value: original, input: null };
  if (STUDIO.selectedItemId !== itemId) {
    STUDIO.selectedItemId = itemId;
    updateUrl({ item: itemId });
    renderStudio();
  } else {
    mountStudioLabelEditor();
  }
}

function mountStudioLabelEditor() {
  const edit = STUDIO.labelEdit;
  if (!edit) return;
  const board = $("#studio-board");
  const card = board.querySelector(
    `.studio-card[data-studio-item-id="${CSS.escape(edit.itemId)}"]`,
  );
  const label = card?.querySelector(".studio-card-label");
  if (!label) {
    STUDIO.labelEdit = null;
    return;
  }
  const input = document.createElement("input");
  input.type = "text";
  input.className = "studio-label-edit";
  input.maxLength = 80;
  input.value = edit.value;
  input.setAttribute("aria-label", "Item label");
  input.style.left = `${card.offsetLeft + 4}px`;
  input.style.top = `${card.offsetTop + label.offsetTop}px`;
  input.style.width = `${card.offsetWidth - 8}px`;
  input.addEventListener("input", () => { edit.value = input.value; });
  input.addEventListener("click", (event) => event.stopPropagation());
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      commitStudioLabelEdit(input);
    } else if (event.key === "Escape") {
      event.preventDefault();
      cancelStudioLabelEdit(input);
    }
  });
  input.addEventListener("blur", () => commitStudioLabelEdit(input));
  edit.input = input;
  board.appendChild(input);
  input.focus();
  input.select();
}

function cancelStudioLabelEdit(input) {
  if (STUDIO.labelEdit?.input !== input) return;
  STUDIO.labelEdit = null;
  input.remove();
  const card = $("#studio-board")?.querySelector(".studio-card.active");
  card?.focus();
}

async function commitStudioLabelEdit(input) {
  const edit = STUDIO.labelEdit;
  if (!edit || edit.input !== input) return;
  STUDIO.labelEdit = null;
  input.remove();
  const label = input.value.trim();
  if (!label || label === edit.original || !STUDIO.project) return;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(edit.itemId),
      { method: "POST", json: { label } },
    );
    const field = $("#studio-item-label");
    if (field && STUDIO.selectedItemId === edit.itemId && field.value === edit.original) {
      field.value = label;
    }
    await refreshStudioProject({ quiet: true });
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderStudioRecipe(item) {
  const box = document.createElement("details");
  box.className = "studio-params studio-recipe";
  box.id = "studio-item-recipe";
  box.open = Boolean(item.recipe_id);
  const summary = document.createElement("summary");
  summary.textContent = item.recipe_name
    ? `Recipe · ${item.recipe_name}`
    : "Recipe";
  box.appendChild(summary);

  const params = item.params || {};
  const style = typeof params.style === "string" ? params.style.trim() : "";
  const styleNegative =
    typeof params.style_negative === "string" ? params.style_negative.trim() : "";
  let look = null;
  if (style || styleNegative) {
    look = document.createElement("dl");
    look.className = "recipe-view-grid studio-recipe-look";
    for (const [labelText, value] of [["Style", style], ["Style negative", styleNegative]]) {
      if (!value) continue;
      const term = document.createElement("dt");
      term.textContent = labelText;
      const detail = document.createElement("dd");
      detail.textContent = value.length > 80 ? value.slice(0, 80) + "…" : value;
      detail.title = value;
      look.append(term, detail);
    }
  }

  const target = studioTargetMedia(STUDIO.project);
  const recipes = (STUDIO.recipes || []).filter((recipe) => {
    const profile = state.profiles.find((entry) => entry.id === recipe.profile);
    return Boolean(
      profile
      && profile.kind === target
      && !profile.utility
      && (typeof profileModeAvailable !== "function" || profileModeAvailable(profile)),
    );
  });
  if (!recipes.length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent = "No recipes yet. Save one from Create → Recipes first.";
    box.appendChild(empty);
    if (look) box.appendChild(look);
    return box;
  }

  const field = document.createElement("label");
  field.className = "field";
  const label = document.createElement("span");
  label.textContent = "Apply a recipe";
  const select = document.createElement("select");
  select.id = "studio-item-recipe-select";
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Choose a recipe…";
  select.appendChild(placeholder);
  for (const recipe of recipes) {
    const option = document.createElement("option");
    option.value = recipe.id;
    option.textContent = recipe.name;
    select.appendChild(option);
  }
  if (recipes.some((recipe) => recipe.id === item.recipe_id)) {
    select.value = item.recipe_id;
  }
  field.append(label, select);

  const row = document.createElement("div");
  row.className = "row wrap";
  const apply = document.createElement("button");
  apply.type = "button";
  apply.id = "btn-studio-apply-recipe";
  apply.className = "ghost small";
  apply.textContent = "Apply recipe";
  apply.disabled = !select.value;
  select.addEventListener("change", () => {
    apply.disabled = !select.value;
  });
  apply.addEventListener("click", () => applyStudioRecipe(item, select.value));
  row.appendChild(apply);
  const note = document.createElement("p");
  note.className = "tiny muted";
  note.textContent =
    "Copies the recipe's prompt, profile, presets, parameters, LoRAs and negative to this scene. The Style is added to the scene prompt when generating. References stay Studio-managed.";
  box.append(field, row);
  if (look) box.appendChild(look);
  box.appendChild(note);
  return box;
}

async function applyStudioRecipe(item, recipeId) {
  if (!STUDIO.project || !item) return;
  if (!recipeId) {
    toast("Choose a recipe first.", "error");
    return;
  }
  const button = $("#btn-studio-apply-recipe");
  if (button) {
    button.disabled = true;
    button.textContent = "Applying…";
  }
  const recipe = (STUDIO.recipes || []).find((entry) => entry.id === recipeId);
  try {
    const updated = await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id) + "/recipe",
      { method: "POST", json: { recipe_id: recipeId } },
    );
    delete STUDIO.itemProfiles[item.id];
    toast(`Recipe applied: ${recipe?.name || updated.recipe_name || recipeId}`, "ok");
    await refreshStudioProject({ quiet: true });
  } catch (error) {
    toast(error.message, "error");
    if (button) {
      button.disabled = false;
      button.textContent = "Apply recipe";
    }
  }
}

async function saveStudioItemPalette(item, override) {
  if (!STUDIO.project) return;
  const projectId = STUDIO.project.id;
  const params = { ...(item.params || {}) };
  if (override === undefined) delete params.palette;
  else params.palette = override;
  const key = String(item.id || "");
  const timer = paletteItemSaveTimers.get(key);
  if (timer) clearTimeout(timer);
  paletteItemSaveTimers.delete(key);
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) +
      "/items/" + encodeURIComponent(item.id),
      { method: "POST", json: { params } },
    );
    item.params = params;
    await refreshStudioProject({ quiet: true });
  } catch (error) {
    toast(error.message, "error");
  }
}

function scheduleStudioItemPaletteSave(item, palette) {
  if (!STUDIO.project) return;
  const projectId = STUDIO.project.id;
  const key = String(item.id || "");
  const existing = paletteItemSaveTimers.get(key);
  if (existing) clearTimeout(existing);
  paletteItemSaveTimers.set(key, setTimeout(async () => {
    paletteItemSaveTimers.delete(key);
    const params = { ...(item.params || {}), palette };
    try {
      await api(
        "/api/studio/projects/" + encodeURIComponent(projectId) +
        "/items/" + encodeURIComponent(item.id),
        { method: "POST", json: { params } },
      );
      item.params = params;
    } catch (error) {
      toast(error.message, "error");
    }
  }, 400));
}

function renderStudioPalette(item) {
  const paletteApi = window.KiyoraColorPalette;
  const projectPalette = STUDIO.project?.settings?.palette || null;
  const params = item.params || {};
  const hasOverride = Object.prototype.hasOwnProperty.call(params, "palette");
  const raw = hasOverride ? params.palette : undefined;
  const mode = raw === false
    ? "off"
    : (raw && typeof raw === "object" ? "custom" : "inherit");
  const box = document.createElement("details");
  box.className = "studio-params studio-palette-item";
  box.id = "studio-item-palette";
  box.open = mode !== "inherit";
  const summary = document.createElement("summary");
  const projectLabel = paletteApi ? paletteApi.summary(projectPalette) : "None";
  const sceneLabel = mode === "off"
    ? "None"
    : mode === "custom"
      ? (paletteApi ? paletteApi.summary(raw) : "Custom")
      : `Project · ${projectLabel}`;
  summary.textContent = `Color palette · ${sceneLabel}`;
  box.appendChild(summary);

  const field = document.createElement("label");
  field.className = "field";
  const label = document.createElement("span");
  label.textContent = "This scene";
  const select = document.createElement("select");
  select.id = "studio-item-palette-mode";
  for (const [value, text] of [
    ["inherit", `Project (${projectLabel})`],
    ["off", "None"],
    ["custom", "Custom"],
  ]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    select.appendChild(option);
  }
  select.value = mode;
  select.addEventListener("change", () => {
    if (select.value === "inherit") {
      box.open = false;
      saveStudioItemPalette(item, undefined);
      return;
    }
    if (select.value === "off") {
      box.open = true;
      saveStudioItemPalette(item, false);
      return;
    }
    box.open = true;
    const seed = raw && typeof raw === "object"
      ? raw
      : projectPalette && typeof projectPalette === "object"
        ? { ...projectPalette, preset: "custom" }
        : {
          preset: "custom",
          include: ["#F4F6F8"],
          avoid: [],
          strength: 35,
          apply: "both",
        };
    saveStudioItemPalette(item, seed);
  });
  field.append(label, select);
  box.appendChild(field);

  if (mode === "custom" && paletteApi) {
    const editor = document.createElement("div");
    editor.className = "palette-editor-host";
    box.appendChild(editor);
    paletteApi.render(editor, {
      value: raw,
      presets: STUDIO.palettes || [],
      scope: "item",
      inherited: projectPalette,
      onChange: (palette) => {
        item.params = { ...(item.params || {}), palette };
        scheduleStudioItemPaletteSave(item, palette);
      },
    });
  }
  return box;
}

function renderStudioInspector({ preserveEditor = false } = {}) {
  const headBox = $("#studio-inspector-head");
  const body = $("#studio-inspector-body");
  if (preserveEditor && studioSelectedItem() && $("#studio-item-prompt")) return;
  headBox.innerHTML = "";
  body.innerHTML = "";
  const item = studioSelectedItem();
  const inspectorTitle = $("#studio-inspector-title");
  const inspectorContext = $("#studio-inspector-context");
  if (!item) {
    if (inspectorTitle) inspectorTitle.textContent = "Inspector";
    if (inspectorContext) inspectorContext.textContent = "Select a scene";
    const hint = document.createElement("p");
    hint.className = "tiny muted";
    hint.textContent = "Select an item to edit its prompt and direct a generation.";
    headBox.appendChild(hint);
    return;
  }

  const itemIndex = (STUDIO.project?.items || []).findIndex((entry) => entry.id === item.id);
  const presentation = studioItemState(item);
  if (inspectorTitle) inspectorTitle.textContent = `Scene ${studioSceneNumber(itemIndex)}`;
  if (inspectorContext) {
    inspectorContext.textContent = `${item.label || "Untitled scene"} · ${presentation.label}`;
  }
  const head = document.createElement("div");
  head.className = "studio-inspector-head studio-property-state";
  const scene = document.createElement("span");
  scene.className = "studio-scene-number";
  scene.textContent = studioSceneNumber(itemIndex);
  const kind = document.createElement("span");
  kind.className = "badge";
  kind.textContent = item.kind;
  const stateBadge = document.createElement("span");
  stateBadge.className = "studio-state " + presentation.tone;
  setStatusLabel(stateBadge, presentation.icon, presentation.label);
  head.append(scene, kind, stateBadge);

  const labelField = document.createElement("label");
  labelField.className = "field";
  const labelText = document.createElement("span");
  labelText.textContent = "Label";
  const labelInput = document.createElement("input");
  labelInput.id = "studio-item-label";
  labelInput.maxLength = 80;
  labelInput.value = item.label || "";
  labelField.append(labelText, labelInput);

  const promptField = document.createElement("label");
  promptField.className = "field";
  const promptText = document.createElement("span");
  promptText.textContent = "Prompt";
  const promptInput = document.createElement("textarea");
  promptInput.id = "studio-item-prompt";
  promptInput.rows = 4;
  promptInput.value = item.prompt || "";
  promptInput.placeholder =
    "Leave empty to inherit the locked direction.";
  promptField.append(promptText, promptInput);

  const target = studioTargetMedia(STUDIO.project);
  const anchor = STUDIO.project?.anchor || {};
  const edit = studioIsEdit(STUDIO.project);
  const hasItemRefs = Boolean((item.reference_ids || []).length);
  const profileField = document.createElement("label");
  profileField.className = "field";
  const profileText = document.createElement("span");
  profileText.textContent = "Generate with";
  const profileSelect = document.createElement("select");
  profileSelect.id = "studio-item-profile";
  const anchorKind = studioAnchorMedia(STUDIO.project);
  const candidates = state.profiles.filter((profile) => {
    const matches = profile.kind === target && !profile.utility && profile.available &&
      (typeof profileModeAvailable !== "function" || profileModeAvailable(profile));
    if (!matches) return false;
    if (edit || hasItemRefs) {
      return Number(profile.max_inputs) >= 1 && profile.requires_input === target;
    }
    return profile.max_inputs === 0 || !anchor.upload_id ||
      profile.requires_input === anchorKind;
  });
  appendProfileOptions(profileSelect, candidates, { withTier: false });
  const settings = STUDIO.project?.settings || {};
  const storedProfile = STUDIO.itemProfiles[item.id] || item.profile;
  let preferred = storedProfile;
  if (!preferred) {
    if (edit) {
      preferred = studioSelectedEditProfile(STUDIO.project)?.id
        || settings.produce_profile
        || settings.draft_profile;
    } else {
      preferred = anchor.upload_id
        ? (settings.continue_from === "seed" ? settings.draft_profile : settings.produce_profile)
        : settings.draft_profile;
    }
  }
  if (candidates.some((profile) => profile.id === preferred)) {
    profileSelect.value = preferred;
  }
  profileSelect.addEventListener("change", () => {
    STUDIO.itemProfiles[item.id] = profileSelect.value;
    renderStudioInspector();
  });
  profileField.append(profileText, profileSelect);

  const selectedProfile = candidates.find(
    (profile) => profile.id === profileSelect.value,
  ) || null;
  const paramsBox = renderStudioParams(item, selectedProfile);
  const refsBox = renderStudioReferences(item, selectedProfile);
  const castBox = renderStudioCastPicker(item);

  const actions = document.createElement("div");
  actions.className = "row wrap studio-inspector-actions";
  const generate = document.createElement("button");
  generate.type = "button";
  generate.className = "primary big studio-generate";
  const paidGenerate = state.mode === "paid" || selectedProfile?.tier === "paid";
  if (paidGenerate) {
    setStatusButtonLabel(generate, "paid", studioGenerateLabel(item, selectedProfile));
  } else {
    setButtonLabel(generate, studioGenerateLabel(item, selectedProfile));
  }
  generate.addEventListener("click", () => generateStudioItem(item));
  if (candidates.length) actions.appendChild(generate);

  const takes = document.createElement("details");
  takes.className = "studio-params studio-takes";
  takes.open = true;
  const takesHead = document.createElement("summary");
  takesHead.textContent = `Takes · ${(item.jobs || []).length}`;
  takes.appendChild(takesHead);
  const takesNote = document.createElement("p");
  takesNote.className = "tiny muted studio-takes-note";
  takesNote.textContent = "Accept one take to make it this item's continuity reference.";
  takes.appendChild(takesNote);
  const takeList = document.createElement("div");
  takeList.className = "studio-take-list";
  if (!(item.jobs || []).length) {
    const empty = document.createElement("p");
    empty.className = "tiny muted";
    empty.textContent = "No takes yet.";
    takeList.appendChild(empty);
  }
  for (const job of item.jobs || []) {
    takeList.appendChild(renderStudioTake(job, item));
  }
  takes.appendChild(takeList);

  headBox.classList.add("studio-property-list");
  headBox.append(head, labelField, promptField);
  if (candidates.length) headBox.appendChild(profileField);
  const castSlot = $("#studio-item-cast-slot");
  if (castSlot) {
    castSlot.innerHTML = "";
    if (castBox) castSlot.appendChild(castBox);
  }
  const recipeBox = renderStudioRecipe(item);
  body.append(
    recipeBox,
    renderStudioPalette(item),
    paramsBox,
    refsBox,
    renderStudioRegion(item, selectedProfile),
  );
  if (candidates.length) body.appendChild(actions);
  body.appendChild(takes);
}

function studioRegionSource(item) {
  return item?.area_source || null;
}

async function saveStudioRegion(item, region) {
  const params = { ...(item.params || {}) };
  if (region) params.region = region;
  else delete params.region;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id),
      { method: "POST", json: { params } },
    );
    toast(region ? "Area saved" : "Area cleared", "ok");
    item.params = params;
    await refreshStudioProject({ quiet: false });
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderStudioExtract(item, profile = null) {
  const project = STUDIO.project;
  const wrap = document.createElement("div");
  wrap.className = "studio-extract";
  const label = document.createElement("label");
  label.className = "lbl";
  const inputId = "studio-extract-target-" + item.id;
  label.htmlFor = inputId;
  label.textContent = "Extract to cast";
  const row = document.createElement("div");
  row.className = "row wrap";
  const input = document.createElement("input");
  input.type = "text";
  input.id = inputId;
  input.className = "studio-extract-target";
  input.placeholder = "the red chair";
  input.maxLength = 200;
  input.autocomplete = "off";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "primary small";
  button.setAttribute("data-studio-extract", "");
  button.textContent = "Extract to cast";
  const region = item.params?.region || null;
  const canEdit = profile && profile.max_inputs > 0 && profile.requires_input === "image";
  const syncButton = () => {
    button.disabled = !input.value.trim() || !region || !canEdit;
  };
  syncButton();
  input.addEventListener("input", syncButton);
  button.addEventListener("click", () => runStudioExtract(item, input.value));
  row.append(input, button);
  const note = document.createElement("p");
  note.className = "tiny muted";
  note.textContent = "Saves a transparent cut-out to Cast. Best on solid objects.";
  const status = document.createElement("ul");
  status.className = "studio-extract-status";
  const entries = (project?.extractions || []).filter(
    (entry) => entry.item_id === item.id,
  );
  for (const entry of entries) {
    const state = entry.status;
    if (state === "queued" || state === "running") {
      const line = document.createElement("li");
      line.className = "run";
      const spin = document.createElement("span");
      spin.className = "spin";
      spin.setAttribute("aria-hidden", "true");
      line.append(spin, document.createTextNode(`Extracting ${entry.target}…`));
      status.appendChild(line);
    } else if (state === "succeeded" && entry.filed) {
      if (entry.asset_id) {
        const line = document.createElement("li");
        line.className = "ok";
        line.textContent = `In cast · ${entry.name}`;
        status.appendChild(line);
      } else {
        const line = document.createElement("li");
        line.className = "muted";
        line.textContent = "Removed from cast";
        status.appendChild(line);
      }
    } else if (state === "succeeded") {
      const line = document.createElement("li");
      line.className = "warn";
      line.append(document.createTextNode("Not in cast yet"));
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "ghost small";
      retry.setAttribute("data-studio-extract-file", entry.job_id);
      retry.textContent = "Retry";
      retry.addEventListener("click", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        retry.disabled = true;
        try {
          await api(
            "/api/studio/projects/" + encodeURIComponent(project.id) + "/assets",
            { method: "POST", json: { job_id: entry.job_id } },
          );
          await refreshStudioProject({ quiet: false });
        } catch (error) {
          toast(error.message, "error");
          retry.disabled = false;
        }
      });
      line.appendChild(retry);
      status.appendChild(line);
    } else if (state === "failed" || state === "cancelled" || state === "interrupted") {
      const line = document.createElement("li");
      line.className = "bad";
      line.textContent = `Extract failed · ${entry.error || state}`;
      status.appendChild(line);
    }
  }
  wrap.append(label, row, note, status);
  return wrap;
}

async function runStudioExtract(item, target) {
  const value = String(target || "").trim();
  if (!value || !STUDIO.project) return;
  const body = { target: value };
  const profile = $("#studio-item-profile")?.value || "";
  if (profile) body.profile = profile;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id) + "/extract",
      { method: "POST", json: body },
    );
    toast("Extracting… it joins the cast when done.", "ok");
    await refreshStudioProject({ quiet: false });
  } catch (error) {
    toast(error.message, "error");
  }
}

async function fileStudioExtractions(project = STUDIO.project) {
  if (!project) return false;
  const pending = (project.extractions || []).filter(
    (entry) => entry.status === "succeeded" && !entry.filed && entry.job_id,
  );
  if (!pending.length) return false;
  const results = await Promise.all(pending.map(async (entry) => {
    if (STUDIO.extractFiling.has(entry.job_id)) return false;
    STUDIO.extractFiling.add(entry.job_id);
    try {
      await api(
        "/api/studio/projects/" + encodeURIComponent(project.id) + "/assets",
        { method: "POST", json: { job_id: entry.job_id } },
      );
      return true;
    } catch (error) {
      console.warn("studio extraction filing failed", error);
      return false;
    } finally {
      STUDIO.extractFiling.delete(entry.job_id);
    }
  }));
  return results.some(Boolean);
}

function renderStudioRegion(item, profile = null) {
  const box = document.createElement("details");
  box.className = "studio-params studio-region";
  box.open = Boolean(item.params?.region);
  const summary = document.createElement("summary");
  const region = item.params?.region || null;
  const source = studioRegionSource(item);
  summary.textContent = region
    ? `Area · ${StudioRegion.describe(region)}`
    : "Area · whole image";
  box.appendChild(summary);
  const note = document.createElement("p");
  note.className = "tiny muted";
  note.textContent = source
    ? "Only the marked shape changes."
    : "Generate a take or add a reference image to mark an area on it.";
  box.appendChild(note);
  if (!source) return box;

  const preview = document.createElement("div");
  preview.className = "region-preview";
  const image = document.createElement("img");
  image.src = withToken(source.url);
  image.alt = "";
  image.loading = "lazy";
  preview.appendChild(image);
  const stale = region && region.source && region.source !== source.key;
  if (region) {
    preview.appendChild(StudioRegion.mark(region, stale));
  }
  box.appendChild(preview);
  const canEdit = profile && profile.max_inputs > 0 && profile.requires_input === "image";
  if (region && profile && !canEdit) {
    const warn = document.createElement("p");
    warn.className = "tiny studio-region-warn";
    warn.textContent = "This profile cannot take an image. Choose an image-edit profile, or clear the area.";
    box.appendChild(warn);
  }
  if (stale) {
    const warn = document.createElement("p");
    warn.className = "tiny studio-region-warn";
    warn.textContent = "This area was marked on a different image. Re-select it on the current one.";
    box.appendChild(warn);
  }
  const row = document.createElement("div");
  row.className = "row wrap";
  const pick = document.createElement("button");
  pick.type = "button";
  pick.className = "ghost small";
  pick.dataset.studioRegion = "select";
  pick.textContent = region ? "Edit area…" : "Select area…";
  pick.addEventListener("click", () => StudioRegion.open({
    url: withToken(source.url),
    source: source.key,
    region,
    onApply: (next) => saveStudioRegion(item, next),
  }));
  row.appendChild(pick);
  if (region) {
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "ghost small";
    clear.textContent = "Clear";
    clear.addEventListener("click", () => saveStudioRegion(item, null));
    row.appendChild(clear);
  }
  box.appendChild(row);
  if (region) box.appendChild(renderStudioExtract(item, profile));
  return box;
}

function renderStudioParams(item, profile) {
  const box = document.createElement("details");
  box.className = "studio-params";
  box.id = "studio-item-params";
  if (profile) box.dataset.profile = profile.id;
  box.open = Boolean(STUDIO.paramsOpen[item.id]);
  box.addEventListener("toggle", () => {
    STUDIO.paramsOpen[item.id] = box.open;
  });
  const summary = document.createElement("summary");
  summary.textContent = "Parameters";
  box.appendChild(summary);
  if (!profile) return box;

  const current = item.params || {};
  const chosenPresets = current.presets || {};
  const grid = document.createElement("div");
  grid.className = "studio-params-grid";
  let rendered = 0;

  for (const field of profile.fields || []) {
    if (!field?.key || field.key === "seed") continue;
    if (!["int", "float", "select"].includes(field.type)) continue;
    const label = document.createElement("label");
    label.className = "field";
    const span = document.createElement("span");
    span.textContent = field.label || field.key;
    let input;
    if (field.type === "select") {
      input = document.createElement("select");
      const auto = document.createElement("option");
      auto.value = "";
      auto.textContent = "Default";
      input.appendChild(auto);
      for (const option of field.options || []) {
        const element = document.createElement("option");
        element.value = option;
        element.textContent = option;
        input.appendChild(element);
      }
      const selected = current[field.key] ?? "";
      input.value = Array.from(input.options).some(
        (option) => option.value === String(selected),
      )
        ? String(selected)
        : "";
    } else {
      input = document.createElement("input");
      input.type = "number";
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
      if (field.step !== undefined) input.step = field.step;
      input.placeholder = field.default !== undefined ? String(field.default) : "";
      input.value = current[field.key] ?? "";
    }
    input.dataset.param = field.key;
    label.append(span, input);
    grid.appendChild(label);
    rendered += 1;
  }

  for (const [axis, spec] of Object.entries(profile.presets || {})) {
    if (!spec?.options?.length) continue;
    const label = document.createElement("label");
    label.className = "field";
    const span = document.createElement("span");
    span.textContent = spec.label || axis;
    const select = document.createElement("select");
    select.dataset.preset = axis;
    const auto = document.createElement("option");
    auto.value = "";
    auto.textContent = "Default";
    select.appendChild(auto);
    for (const option of spec.options) {
      const element = document.createElement("option");
      element.value = option.value;
      element.textContent = option.label || option.value;
      select.appendChild(element);
    }
    select.value = chosenPresets[axis] ?? "";
    label.append(span, select);
    grid.appendChild(label);
    rendered += 1;
  }

  if (!rendered) {
    const note = document.createElement("p");
    note.className = "tiny muted";
    note.textContent = "This profile has no extra parameters.";
    box.appendChild(note);
    return box;
  }
  box.appendChild(grid);
  return box;
}

function collectStudioParams(item, profile) {
  const box = $("#studio-item-params");
  const base = { ...(item.params || {}) };
  delete base.presets;
  const presets = {};
  if (!box) {
    if (item.params?.presets) Object.assign(presets, item.params.presets);
  } else {
    for (const input of box.querySelectorAll("[data-param]")) {
      const key = input.dataset.param;
      const raw = String(input.value ?? "").trim();
      if (!raw) {
        delete base[key];
        continue;
      }
      const number = Number(raw);
      base[key] = input.type === "number" && Number.isFinite(number) ? number : raw;
    }
    for (const select of box.querySelectorAll("[data-preset]")) {
      if (select.value) presets[select.dataset.preset] = select.value;
    }
  }
  // Drop overrides that belong to a profile this item is no longer using, but
  // keep look/control keys that recipes and Advanced store outside profile fields.
  if (profile) {
    const allowed = new Set((profile.fields || []).map((field) => field.key));
    const preserved = new Set([
      "seed", "region", "palette", "negative", "prompt_suffix", "style",
      "style_negative", "loras", "lora_mode",
    ]);
    for (const key of Object.keys(base)) {
      if (!preserved.has(key) && !allowed.has(key)) delete base[key];
    }
  }
  if (Object.keys(presets).length) base.presets = presets;
  return base;
}

function studioReferenceCandidates(item, profile) {
  const project = STUDIO.project;
  if (!project || !profile || !profile.max_inputs) return [];
  const kind = profile.requires_input || null;
  const anchor = project.anchor || {};
  const candidates = [];
  if (anchor.upload_id && (!kind || (anchor.media || "image") === kind)) {
    candidates.push({
      id: anchor.upload_id,
      label: "Locked direction",
      kind: anchor.media || "image",
    });
  }
  for (const other of project.items || []) {
    if (!other.chosen_upload_id) continue;
    const job = (other.jobs || []).find((entry) => entry.id === other.chosen_job_id);
    const outputKind = (job?.outputs || [])[0]?.kind;
    if (kind && outputKind !== kind) continue;
    candidates.push({
      id: other.chosen_upload_id,
      label: `${other.label || other.prompt || "Item"} (accepted)`,
      kind: outputKind || kind || "image",
    });
  }
  const seen = new Set();
  return candidates.filter((candidate) => {
    if (seen.has(candidate.id)) return false;
    seen.add(candidate.id);
    return true;
  });
}

function renderStudioReferences(item, profile) {
  const wrap = document.createElement("details");
  wrap.className = "studio-params";
  wrap.id = "studio-item-refs";
  const title = document.createElement("summary");
  title.textContent = "References";
  wrap.appendChild(title);
  const candidates = studioReferenceCandidates(item, profile);
  if (!candidates.length) {
    const note = document.createElement("p");
    note.className = "tiny muted";
    note.textContent = profile?.max_inputs
      ? "Nothing to reference yet. Lock a direction or accept a take."
      : "This profile takes no references.";
    wrap.appendChild(note);
    return wrap;
  }
  const max = Math.max(1, Number(profile.max_inputs) || 1);
  const selected = new Set(item.reference_ids || []);
  const list = document.createElement("div");
  list.className = "studio-ref-list";
  for (const candidate of candidates) {
    const label = document.createElement("label");
    label.className = "studio-ref";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.dataset.ref = candidate.id;
    input.checked = selected.has(candidate.id);
    input.addEventListener("change", () => {
      const checked = [...list.querySelectorAll("input[data-ref]:checked")];
      if (checked.length > max) {
        input.checked = false;
        toast(
          `This profile takes up to ${max} reference${max === 1 ? "" : "s"}.`,
          "warn",
        );
      }
    });
    const text = document.createElement("span");
    text.textContent = `${candidate.label} · ${candidate.kind}`;
    label.append(input, text);
    list.appendChild(label);
  }
  const note = document.createElement("p");
  note.className = "tiny muted";
  note.textContent = "Empty uses the project order: this item, the previous accepted take, then the lock.";
  wrap.append(list, note);
  return wrap;
}

function collectStudioReferences() {
  const wrap = $("#studio-item-refs");
  if (!wrap) return null;
  const boxes = [...wrap.querySelectorAll("input[data-ref]")];
  if (!boxes.length) return null;
  return boxes.filter((box) => box.checked).map((box) => box.dataset.ref);
}

/* ---------- cast ---------- */

function renderStudioCast() {
  const box = $("#studio-cast");
  if (!box) return;
  const project = STUDIO.project;
  box.classList.toggle("hidden", !project);
  if (!project) return;
  const castSlot = $("#studio-item-cast-slot");
  if (castSlot) castSlot.innerHTML = "";
  const assets = project.assets || [];
  box.querySelector("summary").textContent = `Cast · ${assets.length}`;
  const list = $("#studio-cast-list");
  list.innerHTML = "";
  if (!assets.length) {
    const note = document.createElement("p");
    note.className = "tiny muted";
    note.textContent = "No cast yet. Save a take or the locked direction.";
    list.appendChild(note);
    return;
  }
  for (const asset of assets) {
    const row = document.createElement("div");
    row.className = "studio-cast-row";
    const open = document.createElement("button");
    open.type = "button";
    open.className = "studio-cast-open";
    open.dataset.studioCastId = asset.id;
    open.title = "Edit this cast member";
    const name = document.createElement("span");
    name.className = "studio-cast-name";
    name.textContent = asset.name;
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = asset.role;
    name.appendChild(badge);
    const detail = document.createElement("span");
    detail.className = "tiny muted";
    detail.textContent = [
      asset.prompt,
      asset.upload_id ? "reference" : null,
    ].filter(Boolean).join(" · ") || "No prompt yet";
    const text = document.createElement("span");
    text.className = "studio-cast-text";
    text.append(name, detail);
    if (asset.upload_id) {
      const thumb = document.createElement("img");
      thumb.className = "studio-cast-thumb";
      thumb.src = withToken(`/media/inputs/${asset.upload_id}`);
      thumb.alt = "";
      thumb.loading = "lazy";
      open.append(thumb, text);
    } else {
      open.append(text);
    }
    open.addEventListener("click", () => openStudioCastModal({ asset }));
    row.appendChild(open);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "icon-btn";
    remove.appendChild(uiIcon("close"));
    remove.title = "Remove from cast";
    remove.setAttribute("aria-label", remove.title);
    remove.addEventListener("click", async () => {
      if (!confirm(`Remove "${asset.name}" from the cast?`)) return;
      await removeStudioCast(asset.id);
    });
    row.appendChild(remove);
    list.appendChild(row);
  }
}

function openStudioCastModal({ jobId = null, uploadId = null, asset = null, prompt = "" } = {}) {
  if (!STUDIO.project) return;
  $("#studio-cast-id").value = asset?.id || "";
  $("#studio-cast-job").value = jobId || "";
  $("#studio-cast-upload").value = uploadId || "";
  $("#studio-cast-name").value = asset?.name || "";
  $("#studio-cast-role").value = asset?.role || "character";
  $("#studio-cast-prompt").value = asset?.prompt || prompt;
  $("#studio-cast-negative").value = asset?.negative || "";
  $("#studio-cast-title").textContent = asset ? "Edit cast member" : "New cast member";
  $("#studio-cast-delete").classList.toggle("hidden", !asset);
  $("#studio-cast-source").textContent = asset
    ? (asset.upload_id ? "Keeps its reference media." : "Prompt only — no reference media.")
    : jobId
      ? "Uses this finished take as the reference media."
      : uploadId
        ? "Uses the locked direction as the reference media."
        : "Prompt only — no reference media.";
  $("#studio-cast-error").classList.add("hidden");
  $("#studio-cast-modal").classList.remove("hidden");
  openStudioNestedDialog($("#studio-cast-modal"));
  $("#studio-cast-name").focus();
}

function closeStudioCastModal() {
  const dialog = $("#studio-cast-modal");
  dialog.classList.add("hidden");
  closeStudioNestedDialog(dialog);
}

function studioCastError(message) {
  const box = $("#studio-cast-error");
  box.textContent = message;
  box.classList.toggle("hidden", !message);
}

async function submitStudioCast(event) {
  event.preventDefault();
  const project = STUDIO.project;
  if (!project) return;
  const assetId = $("#studio-cast-id").value;
  const name = $("#studio-cast-name").value.trim();
  if (!name) {
    studioCastError("Give the cast member a name.");
    return;
  }
  const body = {
    name,
    role: $("#studio-cast-role").value,
    prompt: $("#studio-cast-prompt").value.trim(),
    negative: $("#studio-cast-negative").value.trim(),
  };
  if (!assetId) {
    const jobId = $("#studio-cast-job").value;
    const uploadId = $("#studio-cast-upload").value;
    if (jobId) body.job_id = jobId;
    else if (uploadId) body.upload_id = uploadId;
  }
  const button = $("#btn-submit-studio-cast");
  button.disabled = true;
  button.textContent = "Saving…";
  try {
    const detail = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) + "/assets" +
        (assetId ? "/" + encodeURIComponent(assetId) : ""),
      { method: "POST", json: body },
    );
    STUDIO.project = detail;
    closeStudioCastModal();
    renderStudio();
    toast(assetId ? "Cast member updated" : "Cast member added", "ok");
  } catch (error) {
    studioCastError(error.message);
  } finally {
    button.disabled = false;
    button.textContent = "Save";
  }
}

async function removeStudioCast(assetId) {
  const project = STUDIO.project;
  if (!project) return;
  try {
    const detail = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) +
        "/assets/" + encodeURIComponent(assetId),
      { method: "DELETE" },
    );
    STUDIO.project = detail;
    closeStudioCastModal();
    renderStudio();
    toast("Removed from cast", "ok");
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderStudioCastPicker(item) {
  const wrap = document.createElement("div");
  wrap.className = "field";
  wrap.id = "studio-item-cast";
  const title = document.createElement("span");
  title.textContent = "Cast";
  wrap.appendChild(title);
  const assets = STUDIO.project?.assets || [];
  if (!assets.length) {
    const note = document.createElement("p");
    note.className = "tiny muted";
    note.textContent = "No cast yet. Add one in the Cast panel above.";
    wrap.appendChild(note);
    return wrap;
  }
  const selected = new Set(item.asset_ids || []);
  const list = document.createElement("div");
  list.className = "studio-ref-list";
  for (const asset of assets) {
    const label = document.createElement("label");
    label.className = "studio-ref";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.dataset.cast = asset.id;
    input.checked = selected.has(asset.id);
    const text = document.createElement("span");
    text.textContent = `${asset.name} · ${asset.role}` +
      (asset.upload_id ? " · ref" : "");
    label.append(input, text);
    list.appendChild(label);
  }
  const note = document.createElement("p");
  note.className = "tiny muted";
  note.textContent = "Prompts join this item; references fill free slots.";
  wrap.append(list, note);
  return wrap;
}

function collectStudioCast() {
  const wrap = $("#studio-item-cast");
  if (!wrap) return null;
  const boxes = [...wrap.querySelectorAll("input[data-cast]")];
  if (!boxes.length) return [];
  return boxes.filter((box) => box.checked).map((box) => box.dataset.cast);
}

function studioCompareTake(job, item) {
  const output = (job.outputs || [])[0];
  if (!output || output.kind !== "image") {
    toast("Comparison works on stills. Pick two image takes.", "warn");
    return;
  }
  const entry = compareItemFromJob(job, output, 0);
  entry.accept = { projectId: STUDIO.project.id, itemId: item.id };
  const already = [state.compare.a, state.compare.b].some(
    (pick) => pick && pick.jobId === entry.jobId,
  );
  compareOffer(entry);
  if (!already && state.compare.a && state.compare.b) openCompare();
}

function renderStudioTake(job, item) {
  const row = document.createElement("div");
  row.className = "studio-take" + (job.id === item.chosen_job_id ? " chosen" : "");
  const activeOutput = item.chosen_job_id || (item.jobs || []).find(
    (entry) => entry.status === "succeeded" && (entry.outputs || []).length,
  )?.id;
  const clip = (job.outputs || [])[0]?.kind === "video";
  const thumb = document.createElement(clip ? "video" : "img");
  thumb.className = "studio-take-thumb";
  if (clip) {
    thumb.src = withToken((job.outputs || [])[0].url);
    thumb.muted = true;
    thumb.loop = true;
    thumb.playsInline = true;
    thumb.preload = "metadata";
  } else {
    thumb.src = studioJobThumb(job);
    thumb.alt = "";
    thumb.onerror = () => thumb.remove();
  }
  const info = document.createElement("div");
  info.className = "studio-take-info";
  const status = document.createElement("div");
  status.className = "studio-take-status tiny status-inline";
  const statusLabel = [
    job.status,
    job.status === "running" && job.progress_pct != null ? `${job.progress_pct}%` : null,
    job.profile,
    clip ? "clip" : null,
    job.params?.region_edit ? "area" : null,
    job.params?.seed !== undefined && job.params?.seed !== null
      ? `seed ${job.params.seed}`
      : null,
    job.id === item.chosen_job_id ? "accepted" : null,
  ].filter(Boolean).join(" · ");
  setStatusLabel(status, job.status, statusLabel);
  const prompt = document.createElement("div");
  prompt.className = "tiny muted studio-take-prompt";
  prompt.textContent = (job.prompt || "").slice(0, 140);
  info.append(status, prompt);

  const gradedOutput = (job.outputs || [])[0];
  const originalOutput = (job.original_outputs || [])[0];
  if (gradedOutput && originalOutput && job.status === "succeeded") {
    const toggle = document.createElement("div");
    toggle.className = "seg studio-take-grade";
    const gradedButton = document.createElement("button");
    gradedButton.type = "button";
    gradedButton.textContent = "Graded";
    const originalButton = document.createElement("button");
    originalButton.type = "button";
    originalButton.textContent = "Original";
    const showGrade = (graded) => {
      const output = graded ? gradedOutput : originalOutput;
      const src = withToken(output.url);
      if (clip) {
        thumb.src = src;
        if (typeof thumb.load === "function") thumb.load();
      } else {
        thumb.src = src;
      }
      gradedButton.classList.toggle("on", graded);
      gradedButton.setAttribute("aria-pressed", String(graded));
      originalButton.classList.toggle("on", !graded);
      originalButton.setAttribute("aria-pressed", String(!graded));
    };
    gradedButton.addEventListener("click", () => showGrade(true));
    originalButton.addEventListener("click", () => showGrade(false));
    toggle.append(gradedButton, originalButton);
    info.appendChild(toggle);
    showGrade(true);
  }
  if (job.palette_grade_error) {
    const skipped = document.createElement("span");
    skipped.className = "chip warn studio-take-grade-error";
    skipped.textContent = "Grade skipped";
    skipped.title = String(job.palette_grade_error);
    info.appendChild(skipped);
  }

  const actions = document.createElement("div");
  actions.className = "studio-take-actions";
  const done = job.status === "succeeded" && (job.outputs || []).length;
  if (done && job.id !== item.chosen_job_id) {
    const accept = document.createElement("button");
    accept.type = "button";
    accept.className = "accept small";
    accept.textContent = "Accept";
    accept.addEventListener("click", () => acceptStudioTake(item, job));
    actions.appendChild(accept);
  }
  if (done) {
    const cast = document.createElement("button");
    cast.type = "button";
    cast.className = "ghost small";
    cast.textContent = "To cast";
    cast.dataset.studioTakeAction = "cast";
    cast.dataset.studioJobId = job.id;
    cast.title = "Save this take as a named cast reference";
    cast.addEventListener("click", () => openStudioCastModal({
      jobId: job.id,
      prompt: job.prompt || "",
    }));
    actions.appendChild(cast);
    if (!clip) {
      const compare = document.createElement("button");
      compare.type = "button";
      compare.className = "ghost small";
      compare.textContent = "Compare";
      compare.dataset.studioTakeAction = "compare";
      compare.dataset.studioJobId = job.id;
      compare.title = "Compare this take against another (A/B)";
      compare.addEventListener("click", () => studioCompareTake(job, item));
      actions.appendChild(compare);
    }
  }
  const outputKind = (job.outputs || [])[0]?.kind;
  const canLock = studioTargetMedia() === "video"
    ? outputKind === "video"
    : outputKind === "image";
  if (done && canLock && !STUDIO.project?.anchor?.upload_id) {
    const lock = document.createElement("button");
    lock.type = "button";
    lock.className = "primary small";
    lock.textContent = "Lock this";
    lock.addEventListener("click", () => lockStudioTake(job));
    actions.appendChild(lock);
  }
  if (job.status === "running" || job.status === "queued") {
    const stop = document.createElement("button");
    stop.type = "button";
    stop.className = "ghost small danger";
    stop.textContent = "Stop";
    stop.addEventListener("click", () => cancelStudioJob(job));
    actions.appendChild(stop);
  }
  if (done) {
    const icons = document.createElement("span");
    icons.className = "studio-take-icons";
    icons.append(
      studioIconButton("pin", "Pin as project reference", () => pinStudioTake(job)),
    );
    if (job.id === activeOutput) {
      icons.append(
        studioIconButton("save", "Save item details", () => saveStudioItem(item)),
        studioIconButton("delete", "Delete item and its takes", () => deleteStudioItem(item)),
      );
    }
    actions.appendChild(icons);
  }
  row.append(thumb, info, actions);
  return row;
}

function renderStudioStrip() {
  const strip = $("#studio-strip");
  const project = STUDIO.project;
  if (!project) {
    strip.classList.add("hidden");
    return;
  }
  strip.classList.remove("hidden");
  const items = project.items || [];
  const accepted = items.filter((item) => item.chosen_job_id).length;
  const running = items.filter((item) => item.active_job_id).length;
  const target = studioTargetMedia(project);
  strip.textContent = [
    `${items.length} item${items.length === 1 ? "" : "s"}`,
    `${accepted} accepted`,
    running ? `${running} generating` : null,
    target === "video"
      ? "Accepted clips stitch in board order."
      : "Accepted takes feed continuity for the next item.",
  ].filter(Boolean).join(" · ");
  renderStudioExport();
}

function studioAccepted(project) {
  const items = project?.items || [];
  const accepted = [];
  for (const item of items) {
    if (!item.chosen_job_id) continue;
    const job = (item.jobs || []).find((entry) => entry.id === item.chosen_job_id);
    if (job) accepted.push(job);
  }
  return accepted;
}

function renderStudioExport() {
  const box = $("#studio-export");
  if (!box) return;
  const project = STUDIO.project;
  if (!project) {
    box.classList.add("hidden");
    return;
  }
  const video = studioTargetMedia(project) === "video";
  const ready = Number(project.stitch_ready || 0);
  const last = project.settings?.last_stitch || null;
  const button = $("#studio-stitch");
  button.classList.toggle("hidden", !video);
  button.disabled = ready < 2 || Boolean(project.active);
  button.textContent = ready >= 2 ? `Stitch ${ready} clips` : "Stitch clips";
  const link = $("#studio-stitch-link");
  const showLink = video && Boolean(last?.url);
  link.classList.toggle("hidden", !showLink);
  if (showLink) link.href = withToken(last.url);
  const note = $("#studio-stitch-note");
  note.classList.toggle("hidden", !video);
  note.textContent = [
    project.active ? "Wait for the running clip." : null,
    ready >= 2 ? null : "Accept two or more clips to stitch.",
    last ? `last stitch ${last.clips} clips · ${last.duration_s}s` : null,
  ].filter(Boolean).join(" · ");

  const accepted = studioAccepted(project);
  const stills = accepted.filter((job) => (job.outputs || [])[0]?.kind === "image").length;
  box.classList.toggle("hidden", !video && !accepted.length);
  const actions = $("#studio-export-actions");
  actions.classList.toggle("hidden", !accepted.length);
  $("#studio-export-sheet").disabled = !stills;
  $("#studio-export-sheet").title = stills ? "Every accepted still in one grid" : "Accept a still first";
  $("#studio-export-mp4").disabled = stills < 2;
  $("#studio-export-mp4").title = stills < 2 ? "Accept two stills first" : "Accepted stills as a short clip";
  $("#studio-export-zip").disabled = !accepted.length;

  const exported = Object.values(project.settings?.exports || {})
    .filter((entry) => entry?.url)
    .sort((a, b) => String(b.at).localeCompare(String(a.at)))[0] || null;
  const exportLink = $("#studio-export-link");
  exportLink.classList.toggle("hidden", !exported);
  if (exported) {
    exportLink.href = withToken(exported.url);
    exportLink.textContent = `Open last ${exported.format}`;
  }
}

async function exportStudioProject(format) {
  const project = STUDIO.project;
  if (!project) return;
  const buttons = {
    sheet: $("#studio-export-sheet"),
    zip: $("#studio-export-zip"),
    mp4: $("#studio-export-mp4"),
  };
  const button = buttons[format];
  const label = button?.textContent;
  if (button) {
    button.disabled = true;
    button.textContent = "Exporting…";
  }
  try {
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) + "/export",
      { method: "POST", json: { format } },
    );
    const link = document.createElement("a");
    link.href = withToken(result.url);
    link.download = "";
    link.target = "_blank";
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast(
      `Exported ${result.format} · ${result.items} item${result.items === 1 ? "" : "s"}`,
      "ok",
    );
    if (result.project) {
      STUDIO.project = result.project;
      renderStudio();
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    if (button) {
      button.textContent = label;
      renderStudioExport();
    }
  }
}

function updateStudioProjectNote() {
  const id = $("#studio-project-template")?.value;
  const template = STUDIO.templates.find((item) => item.id === id);
  const count = (template?.items || []).length;
  $("#studio-project-note").textContent = template
    ? `${template.description || ""} ${count ? `Starts with ${count} board items.` : "Starts with an empty board."}`.trim()
    : "";
  renderStudioTemplateSamples(template);
}

function renderStudioTemplateSamples(template = null) {
  const box = $("#studio-template-samples");
  if (!box) return;
  box.innerHTML = "";
  const samples = template?.samples || [];
  box.classList.toggle("hidden", !samples.length);
  for (const sample of samples) {
    const figure = document.createElement("figure");
    figure.className = "studio-template-sample";
    if (sample.media === "video") {
      const video = document.createElement("video");
      video.src = withToken(sample.url);
      video.muted = true;
      video.loop = true;
      video.playsInline = true;
      video.preload = "metadata";
      if (sample.poster_url) video.poster = withToken(sample.poster_url);
      video.addEventListener("mouseenter", () => video.play().catch(() => {}));
      video.addEventListener("mouseleave", () => video.pause());
      figure.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = withToken(sample.url);
      img.alt = sample.label || template.name;
      img.loading = "lazy";
      figure.appendChild(img);
    }
    const caption = document.createElement("figcaption");
    caption.textContent = sample.label;
    figure.appendChild(caption);
    box.appendChild(figure);
  }
}

function openStudioProjectModal(templateId = "") {
  STUDIO.projectFormMode = "create";
  const template = STUDIO.templates.find((item) => item.id === templateId);
  const media = template?.kind === "video" ? "video" : "image";
  $("#studio-project-title").textContent = "New Project";
  $("#btn-submit-studio-project").textContent = "Create project";
  $("#studio-project-media-field").classList.remove("hidden");
  $("#studio-project-template-field").classList.remove("hidden");
  $("#studio-project-name-input").value = "";
  $("#studio-project-media").value = media;
  renderStudioProjectTemplates(media);
  if ([...$("#studio-project-template").options].some(
    (option) => option.value === templateId,
  )) {
    $("#studio-project-template").value = templateId;
  }
  $("#studio-project-error").classList.add("hidden");
  updateStudioProjectNote();
  $("#studio-project-modal").classList.remove("hidden");
  setTimeout(() => $("#studio-project-name-input").focus(), 0);
}

function openStudioRenameModal() {
  if (!STUDIO.project) return;
  STUDIO.projectFormMode = "rename";
  $("#studio-project-title").textContent = "Rename project";
  $("#btn-submit-studio-project").textContent = "Save name";
  $("#studio-project-media-field").classList.add("hidden");
  $("#studio-project-template-field").classList.add("hidden");
  $("#studio-project-name-input").value = STUDIO.project.name;
  $("#studio-project-error").classList.add("hidden");
  $("#studio-project-note").textContent = "The project id and its jobs do not change.";
  $("#studio-project-modal").classList.remove("hidden");
  setTimeout(() => {
    $("#studio-project-name-input").focus();
    $("#studio-project-name-input").select();
  }, 0);
}

function closeStudioProjectModal() {
  $("#studio-project-modal").classList.add("hidden");
}

async function submitStudioProject(event) {
  event.preventDefault();
  const name = $("#studio-project-name-input").value.trim();
  if (!name) {
    $("#studio-project-error").textContent = "Give the project a name.";
    $("#studio-project-error").classList.remove("hidden");
    return;
  }
  const button = $("#btn-submit-studio-project");
  button.disabled = true;
  try {
    if (STUDIO.projectFormMode === "rename" && STUDIO.project) {
      const project = await api(
        "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id),
        { method: "PATCH", json: { name } },
      );
      closeStudioProjectModal();
      STUDIO.project = project;
      renderStudio();
      await loadStudioProjects();
      return;
    }
    const project = await api("/api/studio/projects", {
      method: "POST",
      json: { name, template: $("#studio-project-template").value || "single" },
    });
    closeStudioProjectModal();
    await loadStudioProjects();
    await openStudioProject(project.id);
  } catch (error) {
    $("#studio-project-error").textContent = error.message;
    $("#studio-project-error").classList.remove("hidden");
  } finally {
    button.disabled = false;
  }
}

async function deleteStudioProject(project = STUDIO.project) {
  if (!project) return;
  if (!confirm(
    `Delete the project "${project.name}"? Jobs and outputs stay in History.`,
  )) return;
  const current = STUDIO.project?.id === project.id;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(project.id),
      { method: "DELETE" },
    );
    delete STUDIO.continueModes[project.id];
    if (!current) {
      await loadStudioProjects();
      return;
    }
    STUDIO.project = null;
    STUDIO.selectedItemId = null;
    if (STUDIO.poll) {
      clearInterval(STUDIO.poll);
      STUDIO.poll = null;
    }
    await loadStudioProjects();
    const next = STUDIO.projects[0]?.id || null;
    if (next) await openStudioProject(next);
    else {
      updateUrl({ view: "studio", project: null, item: null });
      renderStudio();
    }
  } catch (error) {
    toast(error.message, "error");
  }
}

function syncStudioDraftButton() {
  const button = $("#btn-studio-draft");
  if (!button) return;
  const busy = Boolean(STUDIO.project && STUDIO.draftRequests.has(STUDIO.project.id));
  button.disabled = busy;
  button.textContent = busy ? "Drafting…" : "Draft";
}

// A draft response only touches the open board and the prompt box if they are still
// the ones it was started from, and only clears text the user has not changed since.
function settleStudioDraft(projectId, submittedText, itemId) {
  if (STUDIO.project?.id !== projectId) return false;
  if (itemId) STUDIO.selectedItemId = itemId;
  const field = $("#studio-draft-prompt");
  if (field.value === submittedText) field.value = "";
  return true;
}

async function draftStudioTakes() {
  const project = STUDIO.project;
  if (!project) return;
  const projectId = project.id;
  const submitted = $("#studio-draft-prompt").value;
  const prompt = submitted.trim();
  if (!prompt) {
    toast("Write the direction to explore first.", "error");
    $("#studio-draft-prompt").focus();
    return;
  }
  if (STUDIO.draftRequests.has(projectId)) return;
  STUDIO.draftRequests.add(projectId);
  syncStudioDraftButton();
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(projectId);
    if (pendingPalette) await pendingPalette.flush();
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) + "/draft",
      {
        method: "POST",
        json: {
          prompt,
          count: Math.max(1, Math.min(8, Number($("#studio-draft-count").value) || 4)),
          profile: $("#studio-draft-profile").value || null,
        },
      },
    );
    toast(`Queued ${result.jobs?.length || 0} draft takes`, "ok");
    if (settleStudioDraft(projectId, submitted, result.item?.id)) await refreshStudioProject();
  } catch (error) {
    if (error.data?.partial) {
      // The draft item and its accepted takes exist; don't prompt a full repeat.
      toast(`${error.message} Draft again only for the missing takes.`, "error");
      if (settleStudioDraft(projectId, submitted, error.data.item?.id)) {
        await refreshStudioProject();
      }
    } else {
      toast(error.message, "error");
    }
  } finally {
    STUDIO.draftRequests.delete(projectId);
    syncStudioDraftButton();
  }
}

async function stitchStudioProject() {
  const project = STUDIO.project;
  if (!project) return;
  const button = $("#studio-stitch");
  button.disabled = true;
  button.textContent = "Stitching…";
  try {
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) + "/stitch",
      { method: "POST" },
    );
    STUDIO.project = result.project;
    toast(`Stitched ${result.stitch?.clips || 0} clips`, "ok");
    renderStudio();
    loadStudioProjects();
  } catch (error) {
    toast(error.message, "error");
    renderStudioExport();
  }
}

function studioItemProfileChoice(item) {
  return Object.prototype.hasOwnProperty.call(STUDIO.itemProfiles, item.id)
    ? STUDIO.itemProfiles[item.id] || null
    : null;
}

async function saveStudioItem(item) {
  const prompt = $("#studio-item-prompt")?.value ?? item.prompt;
  const label = $("#studio-item-label")?.value ?? item.label;
  const profile = $("#studio-item-profile")?.value || null;
  const chosenProfile = studioItemProfileChoice(item);
  const params = collectStudioParams(item, profile ? studioProfile(profile) : null);
  const references = collectStudioReferences();
  const assets = collectStudioCast();
  try {
    const body = { prompt, label, params };
    if (chosenProfile) body.profile = chosenProfile;
    if (references) body.reference_ids = references;
    if (assets) body.asset_ids = assets;
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id),
      { method: "POST", json: body },
    );
    delete STUDIO.itemProfiles[item.id];
    toast("Item saved", "ok");
    await refreshStudioProject({ quiet: true });
  } catch (error) {
    toast(error.message, "error");
  }
}

function studioProfile(profileId) {
  return state.profiles.find((profile) => profile.id === profileId) || null;
}

async function generateStudioItem(item) {
  if (!STUDIO.project) return;
  const projectId = STUDIO.project.id;
  const prompt = $("#studio-item-prompt")?.value ?? item.prompt;
  const label = $("#studio-item-label")?.value ?? item.label;
  const profile = $("#studio-item-profile")?.value || null;
  const chosenProfile = studioItemProfileChoice(item);
  const params = collectStudioParams(item, profile ? studioProfile(profile) : null);
  const references = collectStudioReferences();
  const assets = collectStudioCast();
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(projectId);
    if (pendingPalette) await pendingPalette.flush();
    if (STUDIO.project?.id !== projectId) return;
    const body = { prompt, label, params };
    if (chosenProfile) body.profile = chosenProfile;
    if (references) body.reference_ids = references;
    if (assets) body.asset_ids = assets;
    await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) +
      "/items/" + encodeURIComponent(item.id),
      { method: "POST", json: body },
    );
    if (STUDIO.project?.id !== projectId) return;
    await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) +
      "/items/" + encodeURIComponent(item.id) + "/generate",
      { method: "POST", json: chosenProfile ? { profile: chosenProfile } : {} },
    );
    if (STUDIO.project?.id !== projectId) return;
    delete STUDIO.itemProfiles[item.id];
    toast("Queued", "ok");
    await refreshStudioProject();
  } catch (error) {
    if (STUDIO.project?.id === projectId) toast(error.message, "error");
  }
}

async function acceptStudioTake(item, job) {
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id) + "/accept",
      { method: "POST", json: { job_id: job.id } },
    );
    toast("Take accepted", "ok");
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function lockStudioTake(job) {
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) + "/lock",
      {
        method: "POST",
        json: {
          job_id: job.id,
          continue_from: $("#studio-continue-mode")?.value || null,
        },
      },
    );
    toast("Direction locked", "ok");
    STUDIO.itemProfiles = {};
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function unlockStudio() {
  if (!STUDIO.project) return;
  if (!confirm("Unlock the direction? The anchor is cleared; existing jobs stay.")) return;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) + "/unlock",
      { method: "POST" },
    );
    toast("Unlocked", "ok");
    STUDIO.itemProfiles = {};
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

// A bulk request that failed part-way has already written its items and queued some
// takes. Show what exists and let the user resume it (Run pending), never resubmit it.
async function reconcileStudioPartial(projectId, error, onCommitted) {
  const data = error.data;
  if (!data?.partial) return false;
  STUDIO.batchJobs.set(projectId, new Map((data.jobs || []).map((job) => [job.id, job])));
  STUDIO.resume.set(projectId, {
    ids: (data.items || []).filter((item) => item.pending).map((item) => item.id),
    // The profile and params the failed request ran with, so the resume cannot switch them.
    options: data.options || {},
  });
  if (onCommitted) onCommitted(data);
  toast(`${error.message} Use Run pending to queue the rest.`, "error");
  if (STUDIO.project?.id === projectId) await refreshStudioProject();
  return true;
}

async function batchStudioItems(generate) {
  const project = STUDIO.project;
  if (!project) return;
  const projectId = project.id;
  const field = $("#studio-batch-prompts");
  const prompts = field.value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  if (!prompts.length) {
    toast("Write one prompt per line.", "error");
    field.focus();
    return;
  }
  if (STUDIO.batchRequests.has(projectId)) return;
  const request = { token: Symbol("studio-batch") };
  STUDIO.batchRequests.set(projectId, request);
  const submittedText = field.value;
  const button = $(generate ? "#btn-studio-batch-generate" : "#btn-studio-batch-add");
  const label = button.textContent;
  syncStudioBatchControls();
  button.textContent = generate ? "Queuing…" : "Adding…";
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(projectId);
    if (pendingPalette) await pendingPalette.flush();
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) + "/batch",
      {
        method: "POST",
        json: {
          prompts,
          generate: Boolean(generate),
          profile: $("#studio-item-profile")?.value || null,
        },
      },
    );
    const created = result.items || [];
    if (generate) {
      STUDIO.batchJobs.set(
        projectId,
        new Map((result.jobs || []).map((job) => [job.id, job])),
      );
    } else {
      STUDIO.batchJobs.delete(projectId);
    }
    if (
      STUDIO.project?.id === projectId
      && STUDIO.batchRequests.get(projectId)?.token === request.token
    ) {
      if (field.value === submittedText) field.value = "";
      if (created.length) STUDIO.selectedItemId = created[created.length - 1].id;
      toast(
        generate
          ? `Added ${created.length} items and queued ${result.jobs?.length || 0} takes`
          : `Added ${created.length} items`,
        "ok",
      );
      await refreshStudioProject();
    }
  } catch (error) {
    const handled = await reconcileStudioPartial(projectId, error, () => {
      if (field.value === submittedText) field.value = "";
    });
    if (!handled && STUDIO.project?.id === projectId) toast(error.message, "error");
  } finally {
    if (STUDIO.batchRequests.get(projectId)?.token === request.token) {
      STUDIO.batchRequests.delete(projectId);
      if (STUDIO.project?.id === projectId) {
        button.disabled = false;
        button.textContent = label;
        syncStudioBatchControls();
      }
    }
  }
}

async function addStudioItem() {
  if (!STUDIO.project) return;
  const position = (STUDIO.project.items || []).length;
  try {
    const project = await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) + "/items",
      {
        method: "POST",
        json: {
          items: [{
            kind: "item",
            label: `Item ${position + 1}`,
            prompt: "",
          }],
        },
      },
    );
    STUDIO.project = project;
    STUDIO.selectedItemId = project.items[project.items.length - 1]?.id || STUDIO.selectedItemId;
    updateUrl({ item: STUDIO.selectedItemId || null });
    renderStudio();
    loadStudioProjects();
    $("#studio-item-prompt")?.focus();
  } catch (error) {
    toast(error.message, "error");
  }
}

async function deleteStudioItem(item) {
  if (!confirm("Delete this item? Its jobs and outputs stay in history.")) return;
  try {
    await api(
      "/api/studio/projects/" + encodeURIComponent(STUDIO.project.id) +
      "/items/" + encodeURIComponent(item.id),
      { method: "DELETE" },
    );
    if (STUDIO.selectedItemId === item.id) STUDIO.selectedItemId = null;
    delete STUDIO.itemProfiles[item.id];
    await refreshStudioProject();
    updateUrl({ item: STUDIO.selectedItemId || null });
  } catch (error) {
    toast(error.message, "error");
  }
}

async function cancelStudioJob(job) {
  try {
    await api("/api/jobs/" + encodeURIComponent(job.id) + "/cancel", { method: "POST" });
    toast("Stopped", "ok");
    await refreshStudioProject();
  } catch (error) {
    toast(error.message, "error");
  }
}

function studioBatchPanel() {
  return studioIsEdit() ? $("#studio-edit-batch") : $("#studio-batch");
}

function syncStudioBatchToggle() {
  const toggle = $("#studio-batch-toggle");
  const batch = studioBatchPanel();
  if (!toggle || !batch) return;
  toggle.setAttribute("aria-expanded", String(batch.open));
  toggle.setAttribute("aria-controls", batch.id);
}

function openStudioEditPanel() {
  const panel = $("#studio-edit-batch");
  panel.open = true;
  syncStudioBatchToggle();
  $("#studio-edit-file").click();
}

function studioEditSources(projectId = STUDIO.project?.id) {
  return STUDIO.editSources.get(projectId) || [];
}

function studioEditProfileCandidates(project = STUDIO.project) {
  if (!project) return [];
  const target = studioTargetMedia(project);
  return state.profiles.filter(
    (profile) => profile.kind === target && !profile.utility && profile.available &&
      Number(profile.max_inputs) >= 1 && profile.requires_input === target &&
      (typeof profileModeAvailable !== "function" || profileModeAvailable(profile)),
  );
}

function studioSelectedEditProfile(project = STUDIO.project) {
  if (!project) return null;
  const candidates = studioEditProfileCandidates(project);
  const select = $("#studio-edit-profile");
  const wanted = select?.value || STUDIO.editProfiles.get(project.id) ||
    project.settings?.produce_profile || "";
  return candidates.find((profile) => profile.id === wanted) || candidates[0] || null;
}

function renderStudioEditProfile(project) {
  const select = $("#studio-edit-profile");
  if (!select || !project) return;
  const candidates = studioEditProfileCandidates(project);
  select.innerHTML = "";
  if (!candidates.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No available edit profile";
    select.appendChild(option);
    select.disabled = true;
    return;
  }
  select.disabled = false;
  appendProfileOptions(select, candidates, { withTier: false });
  const wanted = STUDIO.editProfiles.get(project.id) ||
    project.settings?.produce_profile || "";
  const selected = candidates.some((profile) => profile.id === wanted)
    ? wanted
    : candidates[0].id;
  select.value = selected;
  STUDIO.editProfiles.set(project.id, selected);
}

// Staged sources belong to the project they were uploaded for, so a response for
// one project never touches another's.
function setStudioEditSources(projectId, sources) {
  if (sources.length) STUDIO.editSources.set(projectId, sources);
  else STUDIO.editSources.delete(projectId);
}

function renderStudioEditPanel() {
  const project = STUDIO.project;
  renderStudioRunPending(project);
  renderStudioBatchPause(project);
  const edit = studioIsEdit(project);
  if (edit) renderStudioEditProfile(project);
  const list = $("#studio-edit-sources");
  if (!list) return;
  list.innerHTML = "";
  if (!edit) return;
  const sources = studioEditSources(project.id);
  for (const source of sources) {
    const chip = document.createElement("div");
    chip.className = "studio-pin";
    const img = document.createElement("img");
    img.src = withToken(source.url);
    img.alt = "";
    const name = document.createElement("span");
    name.className = "studio-pin-name";
    name.textContent = source.name;
    chip.append(img, name, studioIconButton("delete", "Remove source image", () => {
      setStudioEditSources(
        project.id,
        studioEditSources(project.id).filter((entry) => entry.id !== source.id),
      );
      renderStudioEditPanel();
    }));
    list.appendChild(chip);
  }
  const busy = STUDIO.batchRequests.has(project.id);
  const ready = sources.length > 0 && !busy;
  $("#btn-studio-edit-add").disabled = !ready;
  $("#btn-studio-edit-run").disabled = !ready;
}

// Edit boards always offer to run what is waiting; other boards only after a bulk
// request failed part-way, and then only for the items that request created.
function studioResumeItems(project) {
  if (!project) return [];
  const resume = STUDIO.resume.get(project.id);
  const pending = studioPendingItems(project);
  if (resume) return pending.filter((item) => resume.ids.includes(item.id));
  return studioIsEdit(project) ? pending : [];
}

function renderStudioRunPending(project) {
  const run = $("#btn-studio-run-pending");
  if (!run) return;
  const count = studioResumeItems(project).length;
  run.classList.toggle("hidden", !count);
  run.disabled = Boolean(project && STUDIO.batchRequests.has(project.id));
  run.textContent = `Run pending (${count})`;
}

function studioQueuedBatchJobs(project) {
  let count = 0;
  for (const item of project?.items || []) {
    for (const job of item.jobs || []) {
      if (job.status === "queued") count += 1;
    }
  }
  return count;
}

function renderStudioBatchPause(project) {
  const button = $("#btn-studio-batch-pause");
  if (!button) return;
  const edit = studioIsEdit(project);
  const paused = Boolean(project?.settings?.batch_paused);
  const queued = studioQueuedBatchJobs(project);
  const pending = studioResumeItems(project).length;
  const show = Boolean(
    project && edit && (paused || queued > 0 || pending > 0),
  );
  button.classList.toggle("hidden", !show);
  button.disabled = Boolean(project && STUDIO.batchRequests.has(project.id));
  button.textContent = paused ? "Resume pending" : "Pause pending";
  button.title = paused
    ? "Resume queued batch edits"
    : "Pause queued batch edits; the active item keeps running";
  button.setAttribute("aria-label", button.title);
}

async function toggleStudioBatchPause() {
  const project = STUDIO.project;
  if (!project || STUDIO.batchRequests.has(project.id)) return;
  const paused = !project.settings?.batch_paused;
  STUDIO.batchRequests.set(project.id, { token: Symbol("studio-pause") });
  renderStudioEditPanel();
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(project.id);
    if (pendingPalette) await pendingPalette.flush();
    const updated = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) + "/batch-pause",
      { method: "POST", json: { paused } },
    );
    if (STUDIO.project?.id === project.id) {
      STUDIO.project = updated;
      toast(
        paused
          ? "Paused pending batch edits; the active item continues"
          : "Resumed pending batch edits",
        "ok",
      );
      renderStudio();
      loadStudioProjects();
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    STUDIO.batchRequests.delete(project.id);
    if (STUDIO.project?.id === project.id) renderStudioEditPanel();
  }
}

async function stageStudioEditFiles(fileList) {
  const project = STUDIO.project;
  if (!project) return;
  const files = Array.from(fileList || []).filter((file) =>
    file && (file.type.startsWith("image/") || /\.(png|jpe?g|webp|gif)$/i.test(file.name)),
  );
  if (!files.length) {
    toast("Choose image files to edit.", "error");
    return;
  }
  for (const file of files) {
    const form = new FormData();
    form.append("file", file);
    try {
      const upload = await api("/api/uploads", { method: "POST", body: form });
      setStudioEditSources(project.id, [...studioEditSources(project.id), {
        id: upload.id,
        name: upload.original_name || file.name,
        url: `/media/inputs/${upload.id}`,
      }]);
      if (STUDIO.project?.id === project.id) renderStudioEditPanel();
    } catch (error) {
      toast(error.message, "error");
      return;
    }
  }
}

async function submitStudioBatchEdit(generate) {
  const project = STUDIO.project;
  if (!project || !studioEditSources(project.id).length) return;
  const projectId = project.id;
  const sent = studioEditSources(projectId).map((source) => source.id);
  const prompt = $("#studio-edit-prompt").value.trim();
  if (generate && !prompt) {
    toast("Describe the edit first.", "error");
    $("#studio-edit-prompt").focus();
    return;
  }
  if (STUDIO.batchRequests.has(projectId)) return;
  const profile = studioSelectedEditProfile(project)?.id || null;
  STUDIO.batchRequests.set(projectId, { token: Symbol("studio-edit") });
  renderStudioEditPanel();
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(projectId);
    if (pendingPalette) await pendingPalette.flush();
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) + "/batch-edit",
      {
        method: "POST",
        json: {
          upload_ids: sent,
          prompt,
          generate: Boolean(generate),
          profile,
        },
      },
    );
    setStudioEditSources(
      projectId,
      studioEditSources(projectId).filter((source) => !sent.includes(source.id)),
    );
    if (generate) {
      STUDIO.batchJobs.set(
        projectId,
        new Map((result.jobs || []).map((job) => [job.id, job])),
      );
    }
    toast(
      generate
        ? `Added ${result.items.length} images and queued ${result.jobs.length} edits`
        : `Added ${result.items.length} images to the board`,
      "ok",
    );
    if (STUDIO.project?.id === projectId) await refreshStudioProject();
  } catch (error) {
    const handled = await reconcileStudioPartial(projectId, error, () => {
      setStudioEditSources(
        projectId,
        studioEditSources(projectId).filter((source) => !sent.includes(source.id)),
      );
    });
    if (!handled) toast(error.message, "error");
  } finally {
    STUDIO.batchRequests.delete(projectId);
    if (STUDIO.project?.id === projectId) renderStudioEditPanel();
  }
}

async function runStudioPending() {
  const project = STUDIO.project;
  if (!project || STUDIO.batchRequests.has(project.id)) return;
  STUDIO.batchRequests.set(project.id, { token: Symbol("studio-run") });
  renderStudioEditPanel();
  try {
    const pendingPalette = STUDIO.paletteProjectSaves?.get(project.id);
    if (pendingPalette) await pendingPalette.flush();
    const resume = STUDIO.resume.get(project.id);
    const body = resume ? { ...resume.options, item_ids: resume.ids } : {};
    if (!resume && studioIsEdit(project)) {
      const profile = studioSelectedEditProfile(project)?.id;
      if (profile) body.profile = profile;
    }
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(project.id) + "/run-pending",
      { method: "POST", json: body },
    );
    STUDIO.resume.delete(project.id);
    STUDIO.batchJobs.set(
      project.id,
      new Map((result.jobs || []).map((job) => [job.id, job])),
    );
    toast(`Queued ${result.jobs.length} takes`, "ok");
    if (STUDIO.project?.id === project.id) await refreshStudioProject();
  } catch (error) {
    const handled = await reconcileStudioPartial(project.id, error);
    if (!handled) toast(error.message, "error");
  } finally {
    STUDIO.batchRequests.delete(project.id);
    if (STUDIO.project?.id === project.id) renderStudioEditPanel();
  }
}

function studioTransferError(message) {
  const box = $("#studio-transfer-error");
  box.textContent = message || "";
  box.classList.toggle("hidden", !message);
}

function openStudioTransfer() {
  if (!STUDIO.project) return;
  const dialog = $("#studio-transfer-modal");
  const select = $("#studio-transfer-source");
  select.innerHTML = "";
  const others = STUDIO.projects.filter((entry) => entry.id !== STUDIO.project.id);
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = others.length ? "Choose a project…" : "No other projects yet";
  select.appendChild(placeholder);
  for (const entry of others) {
    const option = document.createElement("option");
    option.value = entry.id;
    option.textContent = entry.name;
    select.appendChild(option);
  }
  select.disabled = !others.length;
  STUDIO.transfer = {
    dialog: Symbol("studio-transfer"),
    projectId: STUDIO.project.id,
    source: null,
    detail: null,
    request: null,
  };
  $("#studio-transfer-pick").innerHTML = "";
  $("#btn-studio-transfer-import").disabled = true;
  studioTransferError("");
  $("#studio-transfer-export").href = withToken(
    `/api/studio/projects/${encodeURIComponent(STUDIO.project.id)}/bundle`,
  );
  dialog.classList.remove("hidden");
  openStudioNestedDialog(dialog);
  setTimeout(() => select.focus(), 0);
}

function closeStudioTransfer() {
  const dialog = $("#studio-transfer-modal");
  dialog.classList.add("hidden");
  closeStudioNestedDialog(dialog);
  STUDIO.transfer = { dialog: null, projectId: null, source: null, detail: null, request: null };
}

function studioTransferRow(id, text, note, checked = true) {
  const row = document.createElement("label");
  row.className = "check studio-transfer-row";
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = checked;
  box.dataset.transferId = id;
  const label = document.createElement("span");
  label.textContent = text;
  const meta = document.createElement("span");
  meta.className = "tiny muted";
  meta.textContent = note;
  row.append(box, label, meta);
  return row;
}

async function loadStudioTransferSource(projectId) {
  const pick = $("#studio-transfer-pick");
  pick.innerHTML = "";
  $("#btn-studio-transfer-import").disabled = true;
  studioTransferError("");
  const { dialog } = STUDIO.transfer;
  const lookup = Symbol("studio-transfer-lookup");
  STUDIO.transfer = { ...STUDIO.transfer, source: projectId || null, detail: null, lookup };
  if (!projectId) return;
  // Only the latest lookup of this dialog may touch it, on success or failure.
  const current = () => STUDIO.transfer.dialog === dialog && STUDIO.transfer.lookup === lookup;
  try {
    const detail = await api("/api/studio/projects/" + encodeURIComponent(projectId));
    if (!current()) return;
    STUDIO.transfer.detail = detail;
    const assets = detail.assets || [];
    const pins = detail.pins || [];
    const settings = detail.settings || {};
    const hasLook = ["negative", "prompt_suffix", "lora_mode", "palette"].some(
      (key) => settings[key],
    ) || (settings.loras || []).length > 0;
    if (!assets.length && !pins.length && !hasLook) {
      const empty = document.createElement("p");
      empty.className = "tiny muted";
      empty.textContent = "That project has no cast, pinned references or look to import.";
      pick.appendChild(empty);
      return;
    }
    for (const asset of assets) {
      pick.appendChild(studioTransferRow(`asset:${asset.id}`, asset.name, asset.role));
    }
    if (pins.length) {
      pick.appendChild(studioTransferRow(
        "pins", `Pinned references (${pins.length})`, "reference images",
      ));
    }
    if (hasLook) {
      pick.appendChild(studioTransferRow(
        "look", "Look", "negative, suffix, palette, LoRAs, presets", false,
      ));
    }
    $("#btn-studio-transfer-import").disabled = false;
  } catch (error) {
    if (current()) studioTransferError(error.message);
  }
}

// One request at a time owns the dialog it was started from. A response that lands
// after the dialog was closed or reopened for another project still updates its own
// project (if open) but never closes, errors or reuses the newer dialog.
async function runStudioTransfer(path, options) {
  const { dialog, projectId } = STUDIO.transfer;
  if (!dialog || STUDIO.transfer.request) return "busy";
  STUDIO.transfer.request = Symbol("studio-transfer-request");
  studioTransferError("");
  const owns = () => STUDIO.transfer.dialog === dialog;
  try {
    const result = await api(
      "/api/studio/projects/" + encodeURIComponent(projectId) + "/" + path,
      options,
    );
    announceStudioTransfer(result.counts);
    if (owns()) closeStudioTransfer();
    if (STUDIO.project?.id === projectId) {
      STUDIO.project = result.project;
      renderStudio();
    }
    return "ok";
  } catch (error) {
    if (!owns()) return "stale";
    studioTransferError(error.message);
    STUDIO.transfer.request = null;
    return "failed";
  }
}

async function importStudioAssets() {
  const detail = STUDIO.transfer.detail;
  if (!STUDIO.transfer.projectId || !detail) return;
  const picked = [...$("#studio-transfer-pick").querySelectorAll("input[data-transfer-id]")]
    .filter((box) => box.checked)
    .map((box) => box.dataset.transferId);
  if (!picked.length) {
    studioTransferError("Tick at least one thing to import.");
    return;
  }
  const button = $("#btn-studio-transfer-import");
  button.disabled = true;
  const status = await runStudioTransfer("import", {
    method: "POST",
    json: {
      source_project_id: detail.id,
      asset_ids: picked.filter((id) => id.startsWith("asset:")).map((id) => id.slice(6)),
      pins: picked.includes("pins"),
      look: picked.includes("look"),
    },
  });
  if (status === "failed") button.disabled = false;
}

async function importStudioBundle(file) {
  if (!STUDIO.transfer.projectId || !file) return;
  const form = new FormData();
  form.append("file", file);
  form.append("look", $("#studio-transfer-bundle-look").checked ? "true" : "false");
  await runStudioTransfer("import-bundle", { method: "POST", body: form });
}

function announceStudioTransfer(counts) {
  const parts = [
    counts.assets ? `${counts.assets} cast` : null,
    counts.pins ? `${counts.pins} reference${counts.pins === 1 ? "" : "s"}` : null,
    counts.look ? "look" : null,
  ].filter(Boolean);
  toast(
    parts.length
      ? `Imported ${parts.join(", ")}${counts.skipped ? ` · ${counts.skipped} already here` : ""}`
      : "Nothing new to import",
    parts.length ? "ok" : "warn",
  );
}

function bindStudio() {
  $("#studio-batch-toggle").addEventListener("click", () => {
    const batch = studioBatchPanel();
    batch.open = !batch.open;
    syncStudioBatchToggle();
  });
  $("#studio-edit-batch").addEventListener("toggle", syncStudioBatchToggle);
  $("#studio-batch").addEventListener("toggle", syncStudioBatchToggle);
  $("#studio-edit-pick").addEventListener("click", () => $("#studio-edit-file").click());
  $("#studio-edit-file").addEventListener("change", () => {
    stageStudioEditFiles($("#studio-edit-file").files);
    $("#studio-edit-file").value = "";
  });
  const editDrop = $("#studio-edit-batch");
  editDrop.addEventListener("dragover", (event) => {
    event.preventDefault();
    editDrop.classList.add("dragover");
  });
  editDrop.addEventListener("dragleave", () => editDrop.classList.remove("dragover"));
  editDrop.addEventListener("drop", (event) => {
    event.preventDefault();
    editDrop.classList.remove("dragover");
    stageStudioEditFiles(event.dataTransfer?.files);
  });
  $("#btn-studio-edit-add").addEventListener("click", () => submitStudioBatchEdit(false));
  $("#btn-studio-edit-run").addEventListener("click", () => submitStudioBatchEdit(true));
  $("#studio-edit-profile").addEventListener("change", (event) => {
    if (STUDIO.project) STUDIO.editProfiles.set(STUDIO.project.id, event.target.value);
  });
  $("#btn-studio-run-pending").addEventListener("click", runStudioPending);
  $("#btn-studio-batch-pause").addEventListener("click", toggleStudioBatchPause);
  $("#studio-transfer-open").addEventListener("click", openStudioTransfer);
  $("#btn-close-studio-transfer").addEventListener("click", closeStudioTransfer);
  $("#studio-transfer-modal").addEventListener("click", (event) => {
    if (event.target === $("#studio-transfer-modal")) closeStudioTransfer();
  });
  $("#studio-transfer-source").addEventListener("change", (event) => {
    loadStudioTransferSource(event.target.value);
  });
  $("#btn-studio-transfer-import").addEventListener("click", importStudioAssets);
  $("#studio-transfer-bundle-pick").addEventListener("click", () => $("#studio-transfer-bundle").click());
  $("#studio-transfer-bundle").addEventListener("change", () => {
    importStudioBundle($("#studio-transfer-bundle").files[0]);
    $("#studio-transfer-bundle").value = "";
  });
  $("#studio-new-project").addEventListener("click", () => openStudioProjectModal());
  $("#studio-project-description").addEventListener("blur", saveStudioDescription);
  $("#studio-add-pin").addEventListener("click", () => $("#studio-pin-file").click());
  $("#studio-pin-file").addEventListener("change", () => {
    pinStudioFiles($("#studio-pin-file").files);
    $("#studio-pin-file").value = "";
  });
  $("#btn-studio-batch-add").addEventListener("click", () => batchStudioItems(false));
  $("#btn-studio-batch-generate").addEventListener("click", () => batchStudioItems(true));
  $("#studio-stitch").addEventListener("click", stitchStudioProject);
  $("#studio-export-sheet").addEventListener("click", () => exportStudioProject("sheet"));
  $("#studio-export-zip").addEventListener("click", () => exportStudioProject("zip"));
  $("#studio-export-mp4").addEventListener("click", () => exportStudioProject("mp4"));
  $("#studio-unlock").addEventListener("click", unlockStudio);
  $("#btn-studio-draft").addEventListener("click", draftStudioTakes);
  $("#studio-inspector-open").addEventListener("click", openStudioInspector);
  $("#studio-inspector-close").addEventListener("click", () => closeStudioInspectorSheet());
  $("#studio-inspector-scrim").addEventListener("click", () => closeStudioInspectorSheet());
  document.addEventListener("keydown", handleStudioNestedDialogKeyboard);
  document.addEventListener("keydown", handleStudioSheetKeyboard);
  window.matchMedia("(max-width: 700px)").addEventListener("change", syncStudioInspectorSheet);
  $("#studio-project-media").addEventListener("change", () => {
    renderStudioProjectTemplates($("#studio-project-media").value);
    updateStudioProjectNote();
  });
  $("#studio-project-template").addEventListener("change", updateStudioProjectNote);
  $("#studio-project-form").addEventListener("submit", submitStudioProject);
  $("#btn-cancel-studio-project").addEventListener("click", closeStudioProjectModal);
  $("#btn-close-studio-project").addEventListener("click", closeStudioProjectModal);
  $("#studio-project-modal").addEventListener("click", (event) => {
    if (event.target === $("#studio-project-modal")) closeStudioProjectModal();
  });
  $("#studio-cast-new").addEventListener("click", () => openStudioCastModal());
  $("#studio-cast-form").addEventListener("submit", submitStudioCast);
  $("#btn-cancel-studio-cast").addEventListener("click", closeStudioCastModal);
  $("#btn-close-studio-cast").addEventListener("click", closeStudioCastModal);
  $("#studio-cast-modal").addEventListener("click", (event) => {
    if (event.target === $("#studio-cast-modal")) closeStudioCastModal();
  });
  $("#studio-cast-delete").addEventListener("click", async () => {
    const assetId = $("#studio-cast-id").value;
    const name = $("#studio-cast-name").value.trim() || "this cast member";
    if (!assetId || !confirm(`Remove "${name}" from the cast?`)) return;
    await removeStudioCast(assetId);
  });
  $("#studio-draft-prompt").addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") draftStudioTakes();
  });
  $("#studio-continue-mode").addEventListener("change", () => {
    if (STUDIO.project) {
      STUDIO.continueModes[STUDIO.project.id] = $("#studio-continue-mode").value;
    }
  });
}

document.addEventListener("DOMContentLoaded", bindStudio);
