/* Result comparison (strict A/B).
 *
 * Loaded after app.js and shares its globals (state, $, withToken, toast,
 * jobTitle, formatMs). No build step and no server round trip: two <img>
 * layers, a clip-path for the overlay, and mix-blend-mode for the difference.
 */

const COMPARE_ROWS = [
  "Prompt", "Profile", "Source", "Size", "Steps", "Seed", "LoRAs", "Duration", "Created",
];
const COMPARE_BASE_ZOOM = 1;
const COMPARE_ZOOM_LEVELS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 2.5, 3, 4, 5];
const COMPARE_MIN_ZOOM = COMPARE_ZOOM_LEVELS[0];
const COMPARE_MAX_ZOOM = COMPARE_ZOOM_LEVELS[COMPARE_ZOOM_LEVELS.length - 1];

function compareMeta(job) {
  const params = job.params || {};
  const loras = (job.loras || [])
    .map((item) => item.id + (item.weight != null ? " × " + item.weight : ""))
    .join(", ");
  return {
    Prompt: job.prompt || "(none)",
    Profile: job.profile,
    Source: job.source,
    Size: params.width && params.height ? params.width + " × " + params.height : null,
    Steps: params.steps,
    Seed: params.seed,
    LoRAs: loras || null,
    Duration: job.metrics?.total_ms ? formatMs(job.metrics.total_ms) : null,
    Created: job.created_at ? new Date(job.created_at).toLocaleString() : null,
  };
}

function compareItemFromJob(job, output, index = 0) {
  const thumb = "/media/thumbnails/" + job.id + ".jpg";
  return {
    jobId: job.id,
    outputIndex: index,
    url: output.url,
    thumb,
    kind: output.kind,
    label: shortText(jobTitle(job), 48),
    title: jobTitle(job),
    meta: compareMeta(job),
  };
}

function compareItemFromUpload(job, input) {
  return {
    jobId: job.id + ":input:" + input.id,
    outputIndex: 0,
    url: input.url,
    thumb: input.url,
    kind: input.kind,
    label: "Reference · " + shortText(input.original_name || input.id.slice(0, 8), 32),
    title: "Reference used by " + jobTitle(job),
    meta: {
      Profile: job.profile,
      Input: input.original_name || input.id,
      Created: job.created_at ? new Date(job.created_at).toLocaleString() : null,
    },
  };
}

function compareSlotOf(item) {
  for (const slot of ["a", "b"]) {
    const current = state.compare[slot];
    if (current && current.jobId === item.jobId && current.outputIndex === item.outputIndex) {
      return slot;
    }
  }
  return null;
}

function compareSlotEmpty(slot) {
  return !state.compare[slot];
}

function compareOffer(item) {
  if (!item) return;
  if (item.kind !== "image") {
    toast("Comparison works on images. Videos are not supported yet.", "error");
    return;
  }
  const existing = compareSlotOf(item);
  if (existing) {
    state.compare[existing] = null;
    renderCompareTray();
    return;
  }
  const slot = compareSlotEmpty("a") ? "a" : "b";
  state.compare[slot] = item;
  renderCompareTray();
  toast(
    compareSlotEmpty("b")
      ? item.label + " is A. Pick a second result to compare."
      : item.label + " is B.",
  );
}

function compareClear() {
  state.compare.a = null;
  state.compare.b = null;
  renderCompareTray();
  $("#compare-modal").classList.add("hidden");
}

function compareSwap() {
  const { a, b } = state.compare;
  state.compare.a = b;
  state.compare.b = a;
  renderCompareTray();
  if (!$("#compare-modal").classList.contains("hidden")) renderCompareView();
}

function compareChip(slot) {
  const chip = $("#compare-chip-" + slot);
  const item = state.compare[slot];
  chip.innerHTML = "";
  chip.disabled = !item;
  chip.classList.toggle("filled", Boolean(item));
  const tag = document.createElement("b");
  tag.className = "compare-tag";
  tag.textContent = slot.toUpperCase();
  chip.appendChild(tag);
  if (!item) {
    chip.appendChild(document.createTextNode("Pick a result"));
    chip.title = "Click Compare on a result to fill this slot";
    chip.setAttribute("aria-label", `Empty comparison slot ${slot.toUpperCase()}; pick a result`);
    return;
  }
  const img = document.createElement("img");
  img.src = withToken(item.thumb);
  img.alt = "";
  img.onerror = () => img.remove();
  const text = document.createElement("span");
  text.textContent = item.label;
  chip.title = item.title + " — click to remove";
  chip.setAttribute("aria-label", `Remove ${item.label} from comparison slot ${slot.toUpperCase()}`);
  chip.append(img, text);
}

function renderCompareTray() {
  const tray = $("#compare-tray");
  if (!tray) return;
  const count = Number(Boolean(state.compare.a)) + Number(Boolean(state.compare.b));
  tray.classList.toggle("hidden", count === 0);
  compareChip("a");
  compareChip("b");
  $("#btn-compare-open").disabled = count < 2;
  $("#btn-compare-open").textContent = count < 2 ? "Compare (pick 2)" : "Compare A/B";
  renderCompareActions();
}

function compareViewState() {
  const view = state.compare;
  const zoom = Number(view.zoom);
  if (!Number.isFinite(zoom) || zoom <= 0) {
    view.zoom = COMPARE_BASE_ZOOM;
  } else {
    view.zoom = Math.max(COMPARE_MIN_ZOOM, Math.min(COMPARE_MAX_ZOOM, zoom));
  }
  view.panX = Number(view.panX) || 0;
  view.panY = Number(view.panY) || 0;
  return view;
}

function compareClampPan(stage = $("#compare-stage")) {
  const view = compareViewState();
  if (!stage) return;
  if (view.zoom <= COMPARE_BASE_ZOOM) {
    view.panX = 0;
    view.panY = 0;
    return;
  }
  const width = stage.dataset.mode === "side"
    ? Number(stage.clientWidth || 0) / 2
    : Number(stage.clientWidth || 0);
  const height = Number(stage.clientHeight || 0);
  const maxX = Math.max(0, (width * (view.zoom - 1)) / 2);
  const maxY = Math.max(0, (height * (view.zoom - 1)) / 2);
  view.panX = Math.max(-maxX, Math.min(maxX, view.panX));
  view.panY = Math.max(-maxY, Math.min(maxY, view.panY));
}

function compareApplyView() {
  const stage = $("#compare-stage");
  if (!stage) return;
  const view = compareViewState();
  compareClampPan(stage);
  stage.style.setProperty("--compare-zoom", String(view.zoom));
  stage.style.setProperty("--compare-pan-x", view.panX + "px");
  stage.style.setProperty("--compare-pan-y", view.panY + "px");
  stage.classList.toggle("is-zoomed", view.zoom > COMPARE_BASE_ZOOM);
  const zoomOut = $("#btn-compare-zoom-out");
  const zoomIn = $("#btn-compare-zoom-in");
  const reset = $("#btn-compare-zoom-reset");
  if (zoomOut) zoomOut.disabled = view.zoom <= COMPARE_MIN_ZOOM;
  if (zoomIn) zoomIn.disabled = view.zoom >= COMPARE_MAX_ZOOM;
  if (reset) {
    reset.disabled =
      Math.abs(view.zoom - COMPARE_BASE_ZOOM) < 0.001 &&
      view.panX === 0 &&
      view.panY === 0;
    reset.textContent = Math.round(view.zoom * 100) + "%";
  }
}

function compareSetZoom(value) {
  const view = compareViewState();
  const next = Math.max(
    COMPARE_MIN_ZOOM,
    Math.min(COMPARE_MAX_ZOOM, Number(value) || COMPARE_MIN_ZOOM),
  );
  view.zoom = next;
  if (next <= COMPARE_BASE_ZOOM) {
    view.panX = 0;
    view.panY = 0;
  }
  compareApplyView();
}

function compareStepZoom(direction) {
  const current = compareViewState().zoom;
  const next = direction > 0
    ? COMPARE_ZOOM_LEVELS.find((level) => level > current + 0.001) ?? COMPARE_MAX_ZOOM
    : [...COMPARE_ZOOM_LEVELS].reverse().find((level) => level < current - 0.001) ?? COMPARE_MIN_ZOOM;
  compareSetZoom(next);
}

function compareResetView() {
  const view = compareViewState();
  view.zoom = COMPARE_BASE_ZOOM;
  view.panX = 0;
  view.panY = 0;
  compareApplyView();
}

function compareSetSplit(value) {
  const split = Math.max(0, Math.min(100, Number(value) || 0));
  const stage = $("#compare-stage");
  const mediaB = $("#compare-media-b");
  if (mediaB) {
    mediaB.style.clipPath = stage?.dataset.mode === "overlay"
      ? "inset(0 0 0 " + split + "%)"
      : "none";
  }
  const divider = $("#compare-divider");
  if (divider) divider.style.left = split + "%";
  const range = $("#compare-range");
  if (range) range.value = String(Math.round(split));
}

function renderCompareMeta() {
  const body = $("#compare-meta");
  if (!body) return;
  body.innerHTML = "";
  const { a, b } = state.compare;
  if (!a || !b) return;
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const text of ["", "A", "B"]) {
    const cell = document.createElement("th");
    cell.textContent = text;
    headRow.appendChild(cell);
  }
  head.appendChild(headRow);
  table.appendChild(head);
  const tbody = document.createElement("tbody");
  for (const key of COMPARE_ROWS) {
    const av = a.meta[key];
    const bv = b.meta[key];
    if (!av && !bv) continue;
    const row = document.createElement("tr");
    const label = document.createElement("th");
    label.textContent = key;
    const left = document.createElement("td");
    left.textContent = av || "—";
    const right = document.createElement("td");
    right.textContent = bv || "—";
    if (av && bv && String(av) !== String(bv)) {
      left.classList.add("changed");
      right.classList.add("changed");
    }
    row.append(label, left, right);
    tbody.appendChild(row);
  }
  table.appendChild(tbody);
  body.appendChild(table);
}

function compareMode(mode) {
  const stage = $("#compare-stage");
  if (!stage) return;
  stage.dataset.mode = mode;
  for (const button of $$("#compare-modal [data-compare-mode]")) {
    button.setAttribute("aria-pressed", String(button.dataset.compareMode === mode));
  }
  $("#compare-range").classList.toggle("hidden", mode !== "overlay");
  $("#compare-divider").classList.toggle("hidden", mode !== "overlay");
  compareSetSplit($("#compare-range")?.value || 50);
  compareApplyView();
}

function renderCompareActions() {
  const box = $("#compare-actions");
  if (!box) return;
  box.innerHTML = "";
  for (const slot of ["a", "b"]) {
    const item = state.compare[slot];
    if (!item?.accept) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "primary small";
    button.textContent = `Accept ${slot.toUpperCase()}`;
    button.title = `Accept ${item.title} for its Studio item`;
    button.addEventListener("click", () => acceptCompareSlot(slot));
    box.appendChild(button);
  }
  box.classList.toggle("hidden", !box.children.length);
}

async function acceptCompareSlot(slot) {
  const item = state.compare[slot];
  if (!item?.accept) return;
  try {
    const detail = await api(
      "/api/studio/projects/" + encodeURIComponent(item.accept.projectId) +
        "/items/" + encodeURIComponent(item.accept.itemId) + "/accept",
      { method: "POST", json: { job_id: item.jobId } },
    );
    if (window.STUDIO) {
      if (STUDIO.project?.id === item.accept.projectId) {
        STUDIO.project = detail;
        STUDIO.selectedItemId = item.accept.itemId;
        renderStudio();
      }
      loadStudioProjects();
    }
    renderCompareActions();
    toast(`Accepted ${slot.toUpperCase()}`, "ok");
  } catch (error) {
    toast(error.message, "error");
  }
}

function renderCompareView() {
  const { a, b } = state.compare;
  if (!a || !b) return;
  const imgA = $("#compare-img-a");
  const imgB = $("#compare-img-b");
  imgA.src = withToken(a.url);
  imgB.src = withToken(b.url);
  imgA.alt = "A: " + a.title;
  imgB.alt = "B: " + b.title;
  $("#compare-label-a").textContent = a.label;
  $("#compare-label-b").textContent = b.label;
  compareMode($("#compare-stage").dataset.mode || "overlay");
  renderCompareMeta();
  renderCompareActions();
}

function openCompare() {
  if (!state.compare.a || !state.compare.b) {
    toast("Pick two results first.", "error");
    return;
  }
  $("#compare-modal").classList.remove("hidden");
  compareResetView();
  if (typeof openStudioNestedDialog === "function") {
    const nested = openStudioNestedDialog($("#compare-modal"));
    if (nested) {
      renderCompareView();
      $("#btn-close-compare").focus();
      return;
    }
  }
  renderCompareView();
}

function closeCompare() {
  const dialog = $("#compare-modal");
  dialog.classList.add("hidden");
  if (typeof closeStudioNestedDialog === "function") {
    closeStudioNestedDialog(dialog);
  }
}

function compareSplitFromEvent(event) {
  const stage = $("#compare-stage");
  const rect = stage.getBoundingClientRect();
  if (!rect.width) return;
  compareSetSplit((100 * (event.clientX - rect.left)) / rect.width);
}

function bindCompareDrag() {
  const stage = $("#compare-stage");
  let dragging = null;
  const start = (event) => {
    if (event.button != null && event.button !== 0) return;
    const mode = stage.dataset.mode;
    const zoom = compareViewState().zoom;
    const onDivider = Boolean(event.target?.closest?.("#compare-divider"));
    const canPan = zoom > COMPARE_BASE_ZOOM;
    if (mode === "overlay" && (onDivider || !canPan)) {
      dragging = { kind: "split", pointerId: event.pointerId };
      stage.setPointerCapture?.(event.pointerId);
      compareSplitFromEvent(event);
      return;
    }
    if (!canPan) return;
    dragging = {
      kind: "pan",
      pointerId: event.pointerId,
      x: event.clientX,
      y: event.clientY,
    };
    stage.setPointerCapture?.(event.pointerId);
    stage.classList.add("is-panning");
    event.preventDefault?.();
  };
  const move = (event) => {
    if (!dragging) return;
    if (dragging.kind === "split") {
      compareSplitFromEvent(event);
      return;
    }
    const dx = event.clientX - dragging.x;
    const dy = event.clientY - dragging.y;
    dragging.x = event.clientX;
    dragging.y = event.clientY;
    const view = compareViewState();
    view.panX += dx;
    view.panY += dy;
    compareApplyView();
  };
  const end = () => {
    if (!dragging) return;
    stage.classList.remove("is-panning");
    dragging = null;
  };
  stage.addEventListener("pointerdown", start);
  stage.addEventListener("pointermove", move);
  stage.addEventListener("pointerup", end);
  stage.addEventListener("pointercancel", end);

  $("#compare-range").addEventListener("input", (event) => compareSetSplit(event.target.value));
  for (const button of $$("#compare-modal [data-compare-mode]")) {
    button.addEventListener("click", () => compareMode(button.dataset.compareMode));
  }
  $("#btn-compare-zoom-out").addEventListener("click", () => compareStepZoom(-1));
  $("#btn-compare-zoom-reset").addEventListener("click", compareResetView);
  $("#btn-compare-zoom-in").addEventListener("click", () => compareStepZoom(1));
  window.addEventListener("resize", () => {
    if (!$("#compare-modal").classList.contains("hidden")) compareApplyView();
  });
  $("#btn-compare-swap").addEventListener("click", compareSwap);
  $("#btn-compare-clear").addEventListener("click", compareClear);
  $("#btn-close-compare").addEventListener("click", closeCompare);
  $("#compare-modal").addEventListener("click", (event) => {
    if (event.target === $("#compare-modal")) closeCompare();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("#compare-modal").classList.contains("hidden")) {
      if (window.STUDIO?.nestedDialog === $("#compare-modal")) return;
      closeCompare();
    }
  });
  for (const slot of ["a", "b"]) {
    $("#compare-chip-" + slot).addEventListener("click", () => {
      state.compare[slot] = null;
      renderCompareTray();
    });
  }
  $("#btn-compare-open").addEventListener("click", openCompare);
}

function initCompare() {
  if (!$("#compare-modal")) return;
  bindCompareDrag();
  renderCompareTray();
  compareApplyView();
}

document.addEventListener("DOMContentLoaded", initCompare);
