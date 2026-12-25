/* Output gallery: organization, trash, reuse, reveal and download actions. */
(() => {
  const PAGE_SIZE = 48;
  const HANDOFF_KEY = "kiyora_gallery_reference";
  const input = document.querySelector("#outputs-filter");
  const count = document.querySelector("#outputs-count");
  const summary = document.querySelector("#outputs-summary");
  const tabAll = document.querySelector("#outputs-tab-all");
  const tabFavorites = document.querySelector("#outputs-tab-favorites");
  const favoritesCount = document.querySelector("#outputs-favorites-count");
  const grid = document.querySelector("#outputs-grid");
  const empty = document.querySelector("#outputs-empty");
  const fallback = document.querySelector("#outputs-empty-fallback");
  const status = document.querySelector("#outputs-results-status");
  const folder = document.querySelector("#outputs-folder");
  const tag = document.querySelector("#outputs-tag");
  const trashToggle = document.querySelector("#outputs-trash-toggle");
  const selectPage = document.querySelector("#outputs-select-page");
  const bulkBar = document.querySelector("#outputs-bulk");
  const bulkCount = document.querySelector("#outputs-selected-count");
  const result = document.querySelector("#outputs-bulk-result");
  const previous = document.querySelector("#outputs-page-previous");
  const next = document.querySelector("#outputs-page-next");
  const pageLabel = document.querySelector("#outputs-page-label");
  const dialog = document.querySelector("#outputs-organize-dialog");
  const organizeForm = document.querySelector("#outputs-organize-form");
  const organizeFolder = document.querySelector("#outputs-organize-folder");
  const organizeTags = document.querySelector("#outputs-organize-tags");
  const organizeError = document.querySelector("#outputs-organize-error");
  const body = document.body;
  const mode = ["paid", "local"].includes(body.dataset.mode) ? body.dataset.mode : "all";
  const homeUrl = body.dataset.homeUrl || `/?mode=${mode}`;
  const params = new URLSearchParams(location.search);
  const token = params.get("token") || localStorage.getItem("kiyora_token") || "";
  const auth = token ? { "X-API-Token": token } : {};
  const state = {
    data: null,
    loading: false,
    folder: params.has("folder") ? params.get("folder") || "" : null,
    tag: params.get("tag") || "",
    trashed: params.get("trashed") === "true",
    favorites: params.get("favorites") === "1" || params.get("favorites") === "true",
    favoritePending: new Set(),
    offset: Math.max(0, Number(params.get("offset")) || 0),
    selected: new Set(),
    organizeIds: [],
    organizeReturnFocus: null,
    organizeToken: 0,
    organizeView: null,
    request: 0,
    view: 0,
    actionable: false,
  };

  const toasts = document.createElement("div");
  toasts.className = "toasts";
  toasts.setAttribute("role", "status");
  toasts.setAttribute("aria-live", "polite");
  body.appendChild(toasts);

  function toast(message, type = "") {
    const item = document.createElement("div");
    item.className = "toast" + (type ? " " + type : "");
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.classList.add("status-icon");
    icon.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    const statusName = type === "error" ? "error" : type === "warn" ? "warn" : "ok";
    use.setAttribute("href", `/static/icons.svg#status-${statusName}`);
    icon.appendChild(use);
    const text = document.createElement("span");
    text.textContent = message;
    item.append(icon, text);
    toasts.appendChild(item);
    setTimeout(() => item.remove(), 4200);
  }

  function withToken(url) {
    if (!token) return url;
    const separator = url.includes("?") ? "&" : "?";
    return `${url}${separator}token=${encodeURIComponent(token)}`;
  }

  async function request(url, options = {}) {
    const headers = { ...auth, ...(options.headers || {}) };
    if (options.json !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(url, {
      ...options,
      headers,
      body: options.json !== undefined
        ? JSON.stringify(options.json)
        : options.body,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      /* An empty or non-JSON error uses the status text below. */
    }
    if (!response.ok) {
      const detail = data?.detail || response.statusText || "Request failed";
      const error = new Error(detail);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function plural(value, word) {
    return `${value} ${word}${value === 1 ? "" : "s"}`;
  }

  function escapeId(value) {
    return encodeURIComponent(String(value || ""));
  }

  function itemTitle(item) {
    return item.title || item.prompt || item.id;
  }

  function currentItems() {
    return state.data?.items || [];
  }

  function viewOwns(ids, view = state.view) {
    if (!state.actionable || view !== state.view) return false;
    const current = new Set(currentItems().map((item) => item.id));
    return ids.every((id) => current.has(id));
  }

  function visibleItems() {
    const query = input.value.trim().toLocaleLowerCase();
    if (!query) return currentItems();
    return currentItems().filter((item) => {
      const haystack = [
        itemTitle(item),
        item.profile,
        item.prompt,
        item.gallery_folder,
        ...(item.gallery_tags || []),
        ...(item.outputs || []).map((output) => output.name),
      ].filter(Boolean).join(" ").toLocaleLowerCase();
      return haystack.includes(query);
    });
  }

  function updateUrl() {
    const next = new URL(location.href);
    if (state.folder === null) next.searchParams.delete("folder");
    else next.searchParams.set("folder", state.folder);
    if (state.tag) next.searchParams.set("tag", state.tag);
    else next.searchParams.delete("tag");
    if (state.trashed) next.searchParams.set("trashed", "true");
    else next.searchParams.delete("trashed");
    if (state.favorites) next.searchParams.set("favorites", "1");
    else next.searchParams.delete("favorites");
    if (state.offset) next.searchParams.set("offset", String(state.offset));
    else next.searchParams.delete("offset");
    const query = input.value.trim();
    if (query) next.searchParams.set("q", query);
    else next.searchParams.delete("q");
    history.replaceState({}, "", next.pathname + next.search);
    updateScopeLinks();
  }

  function updateScopeLinks() {
    for (const link of document.querySelectorAll("[data-scope-mode]")) {
      const nextMode = link.dataset.scopeMode;
      const next = new URL(link.href, location.origin);
      next.searchParams.set("mode", nextMode);
      for (const name of ["folder", "tag", "trashed", "favorites", "q"]) {
        if (!next.searchParams.has(name)) continue;
        next.searchParams.delete(name);
      }
      if (state.folder !== null) next.searchParams.set("folder", state.folder);
      if (state.tag) next.searchParams.set("tag", state.tag);
      if (state.trashed) next.searchParams.set("trashed", "true");
      if (state.favorites) next.searchParams.set("favorites", "1");
      if (input.value.trim()) next.searchParams.set("q", input.value.trim());
      next.searchParams.delete("offset");
      link.href = next.pathname + next.search;
    }
  }

  function setStatus(message, type = "") {
    status.textContent = message;
    status.className = "tiny muted outputs-results-status" + (type ? ` ${type}` : "");
  }

  function renderFilters() {
    const selectedFolder = state.folder;
    const selectedTag = state.tag;
    folder.replaceChildren();
    const all = document.createElement("option");
    all.value = "__all__";
    all.textContent = "All folders";
    folder.appendChild(all);
    for (const entry of state.data?.folders || []) {
      const option = document.createElement("option");
      option.value = entry.name === null ? "__unfiled__" : `folder:${entry.name}`;
      option.textContent =
        `${entry.name === null ? "Unfiled" : entry.name} · ${entry.count}`;
      folder.appendChild(option);
    }
    if (
      selectedFolder !== null &&
      selectedFolder !== "" &&
      !Array.from(folder.options).some(
        (option) => option.value === `folder:${selectedFolder}`,
      )
    ) {
      const option = document.createElement("option");
      option.value = `folder:${selectedFolder}`;
      option.textContent = `${selectedFolder} · 0`;
      folder.appendChild(option);
    }
    folder.value = selectedFolder === null
      ? "__all__"
      : selectedFolder === ""
        ? "__unfiled__"
        : `folder:${selectedFolder}`;
    tag.replaceChildren();
    const allTags = document.createElement("option");
    allTags.value = "";
    allTags.textContent = "All tags";
    tag.appendChild(allTags);
    for (const entry of state.data?.tags || []) {
      const option = document.createElement("option");
      option.value = entry.name;
      option.textContent = `${entry.name} · ${entry.count}`;
      tag.appendChild(option);
    }
    if (
      selectedTag &&
      !Array.from(tag.options).some((option) => option.value === selectedTag)
    ) {
      const option = document.createElement("option");
      option.value = selectedTag;
      option.textContent = `${selectedTag} · 0`;
      tag.appendChild(option);
    }
    tag.value = selectedTag;
    trashToggle.setAttribute("aria-pressed", String(state.trashed));
    trashToggle.textContent = state.trashed ? "Trash view" : "Show trash";
    renderTabs();
  }

  function renderTabs() {
    if (!tabAll || !tabFavorites) return;
    const favorites = state.favorites;
    tabAll.classList.toggle("active", !favorites);
    tabFavorites.classList.toggle("active", favorites);
    tabAll.setAttribute("aria-selected", String(!favorites));
    tabFavorites.setAttribute("aria-selected", String(favorites));
    tabAll.tabIndex = favorites ? -1 : 0;
    tabFavorites.tabIndex = favorites ? 0 : -1;
    if (favoritesCount) {
      favoritesCount.textContent = String(Number(state.data?.favorite_count || 0));
    }
  }

  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.classList.add("status-icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", `/static/icons.svg#icon-${name}`);
    svg.appendChild(use);
    return svg;
  }

  function actionButton(name, label, className = "") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "output-action" + (className ? ` ${className}` : "");
    button.title = label;
    button.setAttribute("aria-label", label);
    button.appendChild(icon(name));
    return button;
  }

  function actionLink(url, name, label) {
    const link = document.createElement("a");
    link.className = "output-action";
    link.href = withToken(url);
    link.title = label;
    link.setAttribute("aria-label", label);
    link.appendChild(icon(name));
    return link;
  }

  function setFavoriteButtonState(button, favorite, title) {
    button.classList.toggle("on", favorite);
    button.setAttribute("aria-pressed", String(favorite));
    button.title = favorite ? "Remove from favorites" : "Favorite result";
    button.setAttribute("aria-label", `Favorite ${title}`);
  }

  function referenceLabel(item) {
    if (item.reference?.eligible) return `Use ${itemTitle(item)} in Create`;
    const code = item.reference?.code;
    if (code === "OUTPUT_KIND_UNSUPPORTED") return "This output kind cannot be used as a reference";
    return "This output is unavailable as a reference";
  }

  function renderCard(item) {
    const outputs = item.outputs || [];
    const first = outputs[0];
    const card = document.createElement("article");
    card.className = "output-card";
    card.dataset.id = item.id;
    card.dataset.files = String(outputs.length);
    card.classList.toggle("selected", state.selected.has(item.id));

    const select = document.createElement("input");
    select.type = "checkbox";
    select.className = "output-select";
    select.checked = state.selected.has(item.id);
    select.dataset.select = item.id;
    select.setAttribute("aria-label", `Select ${itemTitle(item)}`);
    card.appendChild(select);

    const mediaLink = document.createElement("a");
    mediaLink.className = "output-media";
    mediaLink.href = withToken(`/?mode=${mode}&job=${encodeURIComponent(item.id)}`);
    mediaLink.title = `Open “${itemTitle(item)}” in the Kiyora result pane`;
    if (first?.kind === "image" || first?.kind === "video") {
      const image = document.createElement("img");
      image.src = withToken(`/media/thumbnails/${escapeId(item.id)}.jpg`);
      image.alt = "";
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove(), { once: true });
      mediaLink.appendChild(image);
    }
    if (!mediaLink.querySelector("img")) {
      const fallback = document.createElement("span");
      fallback.className = "output-fallback";
      fallback.appendChild(icon("image"));
      mediaLink.appendChild(fallback);
    }
    if (outputs.some((output) => output.kind === "video")) {
      const play = document.createElement("span");
      play.className = "output-play";
      play.setAttribute("aria-hidden", "true");
      play.appendChild(icon("play"));
      mediaLink.appendChild(play);
    }
    const kind = document.createElement("span");
    kind.className = "output-kind";
    kind.textContent = item.profile || "output";
    mediaLink.appendChild(kind);
    card.appendChild(mediaLink);

    const actions = document.createElement("div");
    actions.className = "output-actions";
    if (first) {
      const download = actionLink(first.download_url, "download", "Download");
      download.download = "";
      actions.appendChild(download);
    }
    const reveal = actionButton("folder", "Open output folder");
    reveal.dataset.open = item.id;
    actions.appendChild(reveal);
    const reuse = actionButton("image", "Use as Create reference");
    reuse.dataset.reference = item.id;
    reuse.disabled = !item.reference?.eligible;
    reuse.title = referenceLabel(item);
    reuse.setAttribute("aria-label", reuse.title);
    actions.appendChild(reuse);
    const organize = actionButton("file", "Organize folder and tags");
    organize.dataset.organize = item.id;
    actions.appendChild(organize);
    const trash = actionButton(
      state.trashed ? "prev" : "close",
      state.trashed ? "Restore result" : "Move result to trash",
    );
    trash.dataset.trash = item.id;
    trash.dataset.action = state.trashed ? "restore" : "trash";
    if (!state.trashed) trash.classList.add("output-action-danger");
    actions.appendChild(trash);

    const cardBody = document.createElement("div");
    cardBody.className = "output-body";
    const titleRow = document.createElement("div");
    titleRow.className = "output-title-row";
    const title = document.createElement("a");
    title.className = "output-title";
    title.href = mediaLink.href;
    title.title = item.prompt || itemTitle(item);
    title.textContent = itemTitle(item);
    titleRow.appendChild(title);
    const favorite = document.createElement("button");
    favorite.type = "button";
    favorite.className = "output-favorite";
    favorite.dataset.favorite = item.id;
    setFavoriteButtonState(favorite, Boolean(item.favorite), itemTitle(item));
    favorite.appendChild(icon("star"));
    titleRow.appendChild(favorite);
    cardBody.appendChild(titleRow);
    const meta = document.createElement("div");
    meta.className = "output-meta tiny muted";
    const created = item.created_at ? new Date(item.created_at).toLocaleString() : "";
    meta.textContent = [
      created,
      outputs.length > 1 ? plural(outputs.length, "file") : "",
    ].filter(Boolean).join(" · ");
    cardBody.appendChild(meta);

    const taxonomy = document.createElement("div");
    taxonomy.className = "output-taxonomy";
    const folderChip = document.createElement("span");
    folderChip.className = "output-chip";
    folderChip.textContent = item.gallery_folder || "Unfiled";
    taxonomy.appendChild(folderChip);
    for (const value of item.gallery_tags || []) {
      const chip = document.createElement("span");
      chip.className = "output-chip output-tag";
      chip.textContent = value;
      taxonomy.appendChild(chip);
    }
    cardBody.appendChild(taxonomy);
    if (outputs.length > 1) {
      const files = document.createElement("div");
      files.className = "output-files";
      for (const output of outputs) {
        const file = document.createElement("a");
        file.href = withToken(output.url);
        file.target = "_blank";
        file.rel = "noopener";
        file.title = output.name;
        file.textContent = output.label || output.name;
        files.appendChild(file);
      }
      cardBody.appendChild(files);
    }
    card.appendChild(cardBody);
    card.appendChild(actions);
    return card;
  }

  function renderGrid() {
    const items = visibleItems();
    grid.replaceChildren(...items.map(renderCard));
    const hasItems = items.length > 0;
    grid.classList.toggle("hidden", !hasItems);
    empty.classList.toggle("hidden", hasItems);
    fallback?.classList.add("hidden");
    if (!hasItems) {
      empty.textContent = input.value.trim()
        ? "No outputs match this search."
        : state.favorites
          ? state.trashed ? "No trashed favorites." : "No favorites yet."
          : state.trashed
            ? "Trash is empty."
            : "No outputs yet.";
    }
    count.textContent = input.value.trim() ? `${items.length} of ${currentItems().length} on this page` : "";
    selectPage.checked = items.length > 0 && items.every((item) => state.selected.has(item.id));
    selectPage.indeterminate = items.some((item) => state.selected.has(item.id)) && !selectPage.checked;
    selectPage.disabled = !items.length || state.loading;
    renderSelection();
  }

  function renderSelection() {
    const size = state.selected.size;
    bulkCount.textContent = `${size} selected`;
    bulkBar.classList.toggle("hidden", size === 0);
    for (const checkbox of document.querySelectorAll("[data-select]")) {
      const checked = state.selected.has(checkbox.dataset.select);
      checkbox.checked = checked;
      checkbox.closest(".output-card")?.classList.toggle("selected", checked);
    }
    const visible = visibleItems();
    selectPage.checked = visible.length > 0
      && visible.every((item) => state.selected.has(item.id));
    selectPage.indeterminate = visible.some((item) => state.selected.has(item.id))
      && !selectPage.checked;
  }

  function renderPaging() {
    const total = Number(state.data?.total || 0);
    previous.disabled = state.offset <= 0 || state.loading;
    next.disabled = state.offset + PAGE_SIZE >= total || state.loading;
    const first = total ? state.offset + 1 : 0;
    const last = Math.min(state.offset + PAGE_SIZE, total);
    pageLabel.textContent = `${first}–${last} of ${total}`;
  }

  function renderSummary() {
    const total = Number(state.data?.total || 0);
    const files = currentItems().reduce(
      (value, item) => value + Number((item.outputs || []).length),
      0,
    );
    summary.textContent =
      `${plural(total, state.trashed ? "trashed job" : state.favorites ? "favorite" : "job")} · ` +
      plural(files, "file") +
      (state.data?.offset ? ` · offset ${state.data.offset}` : "");
  }

  function clearSelection() {
    state.selected.clear();
    renderSelection();
  }

  function outcomeGroups(body) {
    const updated = new Set(body.updated || []);
    const unchanged = new Set(body.unchanged || []);
    const failed = new Map((body.failed || []).map((item) => [item.id, item]));
    return { updated, unchanged, failed };
  }

  function showOutcomes(body, action) {
    const groups = outcomeGroups(body);
    result.replaceChildren();
    result.classList.remove("hidden");
    const heading = document.createElement("strong");
    heading.textContent =
      `${action}: ${groups.updated.size} updated · ` +
      `${groups.unchanged.size} unchanged · ${groups.failed.size} failed`;
    result.appendChild(heading);
    const list = document.createElement("ul");
    for (const id of body.ids || [...groups.updated, ...groups.unchanged, ...groups.failed.keys()]) {
      const row = document.createElement("li");
      const label = itemTitle(currentItems().find((item) => item.id === id) || { id });
      if (groups.updated.has(id)) {
        row.className = "success-item";
        row.textContent = `${label}: updated`;
      } else if (groups.unchanged.has(id)) {
        row.className = "unchanged-item";
        row.textContent = `${label}: already ${action === "restore" ? "active" : "in the requested state"}`;
      } else if (groups.failed.has(id)) {
        row.className = "error-item";
        const failure = groups.failed.get(id);
        row.textContent = `${label}: ${failure.detail || failure.code}`;
        document.querySelector(`[data-id="${CSS.escape(id)}"]`)?.classList.add("failed");
      } else {
        row.className = "unchanged-item";
        row.textContent = `${label}: no change reported`;
      }
      list.appendChild(row);
    }
    result.appendChild(list);
    return groups;
  }

  function currentResultIds(body) {
    return body.ids || [
      ...(body.updated || []),
      ...(body.unchanged || []),
      ...(body.failed || []).map((item) => item.id),
    ];
  }

  async function loadGallery({ focus = false, keepSelection = false } = {}) {
    const requestId = ++state.request;
    state.view += 1;
    state.actionable = false;
    if (dialog.open) {
      const submit = organizeForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      organizeError.textContent =
        "The gallery view changed. Close and reopen Organize before submitting.";
      organizeError.classList.remove("hidden");
    }
    if (!keepSelection) state.selected.clear();
    renderSelection();
    state.loading = true;
    state.data = null;
    setStatus("Loading outputs…");
    grid.setAttribute("aria-busy", "true");
    grid.inert = true;
    updateSelectionControls();
    const apiParams = new URLSearchParams({
      mode,
      trashed: String(state.trashed),
      limit: String(PAGE_SIZE),
      offset: String(state.offset),
    });
    if (state.folder !== null) apiParams.set("folder", state.folder);
    if (state.tag) apiParams.set("tag", state.tag);
    if (state.favorites) apiParams.set("favorites", "true");
    try {
      const data = await request(`/api/gallery?${apiParams}`);
      if (requestId !== state.request) return null;
      if (data.contract !== "kiyora-gallery-v1") {
        throw new Error("The gallery contract changed; reload Kiyora.");
      }
      state.data = data;
      state.actionable = true;
      if (keepSelection) {
        const current = new Set(data.items.map((item) => item.id));
        state.selected = new Set([...state.selected].filter((id) => current.has(id)));
      }
      if (state.offset > 0 && !data.items.length && data.total > 0) {
        state.offset = Math.max(0, Math.floor((data.total - 1) / PAGE_SIZE) * PAGE_SIZE);
        return loadGallery({ focus, keepSelection });
      }
      renderFilters();
      renderGrid();
      renderPaging();
      renderSummary();
      grid.inert = false;
      setStatus(
        `Loaded ${plural(data.items.length, "output")} in ` +
          `${state.trashed ? "Trash" : state.favorites ? "Favorites" : "active gallery"}.`,
      );
      updateUrl();
      if (focus) status.focus();
      return requestId;
    } catch (error) {
      if (requestId !== state.request) return null;
      state.selected.clear();
      state.data = null;
      state.actionable = false;
      grid.inert = true;
      renderSelection();
      setStatus(`Could not load outputs: ${error.message}`, "error");
      toast(error.message || "Could not load outputs.", "error");
      return null;
    } finally {
      if (requestId === state.request) {
        state.loading = false;
        grid.setAttribute("aria-busy", "false");
        updateSelectionControls();
      }
    }
  }

  function updateSelectionControls() {
    for (const control of document.querySelectorAll("#outputs-bulk button")) {
      control.disabled = state.loading;
    }
    if (state.loading) {
      selectPage.disabled = true;
      previous.disabled = true;
      next.disabled = true;
      return;
    }
    if (!state.actionable) {
      selectPage.disabled = true;
      previous.disabled = true;
      next.disabled = true;
      return;
    }
    selectPage.disabled = visibleItems().length === 0;
    const total = Number(state.data?.total || 0);
    previous.disabled = state.offset <= 0;
    next.disabled = state.offset + PAGE_SIZE >= total;
  }

  function tagsFromInput(value) {
    return value.split(",").map((entry) => entry.trim()).filter(Boolean);
  }

  function openOrganize(ids, opener) {
    const actionView = state.view;
    const actionIds = [...ids];
    if (!actionIds.length || !viewOwns(actionIds, actionView)) return;
    state.organizeToken += 1;
    state.organizeView = actionView;
    state.organizeIds = actionIds;
    state.organizeReturnFocus = opener || null;
    const first = currentItems().find((item) => item.id === state.organizeIds[0]);
    const submit = organizeForm.querySelector('button[type="submit"]');
    submit.disabled = false;
    organizeFolder.value = state.organizeIds.length === 1 ? first?.gallery_folder || "" : "";
    organizeTags.value = state.organizeIds.length === 1
      ? (first?.gallery_tags || []).join(", ")
      : "";
    organizeError.textContent = "";
    organizeError.classList.add("hidden");
    dialog.showModal();
    organizeFolder.focus();
  }

  function closeOrganize(token = state.organizeToken) {
    if (token !== state.organizeToken || !dialog.open) return state.organizeToken;
    state.organizeToken += 1;
    state.organizeView = null;
    state.organizeIds = [];
    dialog.close();
    return state.organizeToken;
  }

  async function organizeSubmit(event) {
    event.preventDefault();
    const actionToken = state.organizeToken;
    const actionView = state.organizeView;
    const actionIds = [...state.organizeIds];
    const payload = {
      gallery_folder: organizeFolder.value.trim() || null,
      gallery_tags: tagsFromInput(organizeTags.value),
    };
    const submit = organizeForm.querySelector('button[type="submit"]');
    if (
      actionView !== state.view ||
      !actionIds.length ||
      !viewOwns(actionIds, actionView)
    ) {
      submit.disabled = true;
      organizeError.textContent =
        "The gallery view changed. Close and reopen Organize before submitting.";
      organizeError.classList.remove("hidden");
      organizeError.focus();
      return;
    }
    submit.disabled = true;
    organizeError.textContent = "";
    organizeError.classList.add("hidden");
    try {
      let response;
      if (actionIds.length === 1) {
        response = await request(
          `/api/gallery/${escapeId(actionIds[0])}?mode=${mode}`,
          { method: "PATCH", json: payload },
        );
        response = {
          ids: actionIds,
          updated: response.changed ? actionIds : [],
          unchanged: response.changed ? [] : actionIds,
          failed: [],
        };
      } else {
        response = await request(`/api/gallery/bulk?mode=${mode}`, {
          method: "POST",
          json: {
            action: "organize",
            ids: actionIds,
            ...payload,
          },
        });
      }
      if (
        actionToken !== state.organizeToken ||
        actionView !== state.view ||
        !viewOwns(actionIds, actionView)
      ) {
        return;
      }
      const feedbackToken = closeOrganize(actionToken);
      response.ids = currentResultIds(response);
      const groups = showOutcomes(response, "organize");
      state.selected = new Set([...groups.unchanged, ...groups.failed.keys()]);
      const refreshId = await loadGallery({ keepSelection: true });
      if (
        refreshId !== state.request ||
        feedbackToken !== state.organizeToken
      ) {
        return;
      }
      if (!groups.failed.size) toast("Gallery organization saved.", "ok");
      else toast(`Organized with ${plural(groups.failed.size, "error")}.`, "warn");
      if (groups.failed.size) result.focus();
      else status.focus();
    } catch (error) {
      if (
        actionToken !== state.organizeToken ||
        actionView !== state.view ||
        !viewOwns(actionIds, actionView)
      ) {
        return;
      }
      organizeError.textContent = error.message || "Could not organize outputs.";
      organizeError.classList.remove("hidden");
      organizeError.focus();
    } finally {
      if (
        actionToken === state.organizeToken &&
        actionView === state.view &&
        dialog.open
      ) {
        submit.disabled = false;
      }
    }
  }

  async function moveItem(id, action, button) {
    const actionView = state.view;
    if (!viewOwns([id], actionView)) return;
    button.disabled = true;
    try {
      const response = await request(
        `/api/gallery/${escapeId(id)}/${action}?mode=${mode}`,
        { method: "POST" },
      );
      if (!viewOwns([id], actionView)) return;
      const outcome = {
        ids: [id],
        updated: response.changed ? [id] : [],
        unchanged: response.changed ? [] : [id],
        failed: [],
      };
      showOutcomes(outcome, action);
      state.selected.delete(id);
      const refreshId = await loadGallery({ focus: true, keepSelection: true });
      if (refreshId !== state.request) return;
      toast(response.changed
        ? action === "trash" ? "Result moved to trash." : "Result restored."
        : "Result was already in that state.", "ok");
    } catch (error) {
      if (!viewOwns([id], actionView)) return;
      button.disabled = false;
      button.focus();
      toast(error.message || `Could not ${action} the result.`, "error");
    }
  }

  async function bulk(action) {
    const actionView = state.view;
    const ids = [...state.selected].filter((id) => viewOwns([id], actionView));
    if (!ids.length) return;
    for (const button of bulkBar.querySelectorAll("button")) button.disabled = true;
    try {
      const response = await request(`/api/gallery/bulk?mode=${mode}`, {
        method: "POST",
        json: { action, ids },
      });
      if (!viewOwns(ids, actionView)) {
        return;
      }
      response.ids = ids;
      const groups = showOutcomes(response, action);
      state.selected = new Set([...groups.unchanged, ...groups.failed.keys()]);
      const refreshId = await loadGallery({ keepSelection: true });
      if (refreshId !== state.request) return;
      if (groups.failed.size) {
        toast(
          `${groups.updated.size} updated, ${groups.unchanged.size} unchanged, ` +
            `${groups.failed.size} failed.`,
          "warn",
        );
        result.focus();
      } else {
        toast(
          `${groups.updated.size} updated · ${groups.unchanged.size} unchanged.`,
          "ok",
        );
        status.focus();
      }
    } catch (error) {
      if (!viewOwns(ids, actionView)) return;
      toast(error.message || `Bulk ${action} failed.`, "error");
      result.focus();
    } finally {
      updateSelectionControls();
    }
  }

  async function reveal(id, button) {
    const actionView = state.view;
    if (!viewOwns([id], actionView)) return;
    button.disabled = true;
    try {
      const response = await request(
        `/api/outputs/${escapeId(id)}/open`,
        { method: "POST" },
      );
      if (!viewOwns([id], actionView)) return;
      toast(`Opened ${response.path}`, "ok");
    } catch (error) {
      if (!viewOwns([id], actionView)) return;
      toast(error.message || "Could not open the output folder.", "error");
    } finally {
      if (viewOwns([id], actionView)) {
        button.disabled = false;
        button.focus();
      }
    }
  }

  async function useReference(id, button) {
    const actionView = state.view;
    if (!viewOwns([id], actionView)) return;
    const item = currentItems().find((entry) => entry.id === id);
    if (!item?.reference?.eligible) {
      toast(referenceLabel(item || {}), "error");
      return;
    }
    button.disabled = true;
    try {
      const upload = await request(item.reference.url, {
        method: item.reference.method || "POST",
      });
      if (!viewOwns([id], actionView)) return;
      try {
        sessionStorage.setItem(HANDOFF_KEY, JSON.stringify({
          mode,
          upload,
          source_job_id: item.id,
          reference_kind: item.reference.kind,
        }));
      } catch {
        throw new Error("The browser could not carry this reference back to Create.");
      }
      const separator = homeUrl.includes("?") ? "&" : "?";
      location.assign(`${homeUrl}${separator}reference=gallery`);
    } catch (error) {
      if (viewOwns([id], actionView)) {
        button.disabled = false;
        button.focus();
        toast(error.message || "Could not prepare this reference.", "error");
      }
    }
  }

  async function toggleFavorite(id, button) {
    const actionView = state.view;
    if (!viewOwns([id], actionView)) return;
    if (state.favoritePending.has(id)) return;
    const item = currentItems().find((entry) => entry.id === id);
    if (!item) return;
    const previous = Boolean(item.favorite);
    const target = !previous;
    state.favoritePending.add(id);
    button.setAttribute("aria-disabled", "true");
    button.setAttribute("aria-busy", "true");
    try {
      const response = await request(
        `/api/jobs/${escapeId(id)}/favorite?mode=${mode}`,
        { method: "POST", json: { favorite: target } },
      );
      if (!viewOwns([id], actionView)) return;
      const favorite = Boolean(response?.item?.favorite ?? response?.favorite ?? target);
      const delta = favorite === previous ? 0 : favorite ? 1 : -1;
      if (state.data && Number.isFinite(Number(state.data.favorite_count))) {
        state.data.favorite_count = Math.max(0, Number(state.data.favorite_count) + delta);
      }
      item.favorite = favorite;
      if (state.favorites && !favorite) {
        state.selected.delete(id);
        const refreshId = await loadGallery({ focus: true, keepSelection: true });
        if (refreshId !== state.request) return;
        toast("Removed from favorites.", "ok");
        return;
      }
      setFavoriteButtonState(button, favorite, itemTitle(item));
      renderTabs();
      toast(favorite ? "Added to favorites." : "Removed from favorites.", "ok");
    } catch (error) {
      if (!viewOwns([id], actionView)) return;
      button.focus();
      toast(error.message || "Could not update favorite.", "error");
    } finally {
      state.favoritePending.delete(id);
      button.removeAttribute("aria-disabled");
      button.removeAttribute("aria-busy");
    }
  }

  function selectTab(favorites) {
    if (state.favorites === favorites) return;
    state.favorites = favorites;
    state.offset = 0;
    result.classList.add("hidden");
    loadGallery({ keepSelection: false });
  }

  folder.addEventListener("change", () => {
    state.folder = folder.value === "__all__"
      ? null
      : folder.value === "__unfiled__"
        ? ""
        : folder.value.replace(/^folder:/, "");
    state.offset = 0;
    result.classList.add("hidden");
    loadGallery({ keepSelection: false });
  });
  tag.addEventListener("change", () => {
    state.tag = tag.value;
    state.offset = 0;
    result.classList.add("hidden");
    loadGallery({ keepSelection: false });
  });
  tabAll?.addEventListener("click", () => selectTab(false));
  tabFavorites?.addEventListener("click", () => selectTab(true));
  const tabs = [tabAll, tabFavorites].filter(Boolean);
  for (const tab of tabs) {
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      event.preventDefault();
      const nextTab = tab === tabAll ? tabFavorites : tabAll;
      if (!nextTab) return;
      selectTab(nextTab === tabFavorites);
      nextTab.focus();
    });
  }
  trashToggle.addEventListener("click", () => {
    state.trashed = !state.trashed;
    state.offset = 0;
    result.classList.add("hidden");
    document.querySelector("#outputs-bulk-trash").textContent =
      state.trashed ? "Restore selected" : "Move selected to trash";
    loadGallery({ keepSelection: false });
  });
  input.addEventListener("input", () => {
    renderGrid();
    updateUrl();
    updateScopeLinks();
  });
  selectPage.addEventListener("change", () => {
    if (!state.actionable) return;
    for (const item of visibleItems()) {
      if (selectPage.checked) state.selected.add(item.id);
      else state.selected.delete(item.id);
    }
    renderSelection();
  });
  grid.addEventListener("change", (event) => {
    if (!state.actionable) return;
    const checkbox = event.target.closest("[data-select]");
    if (!checkbox) return;
    if (checkbox.checked) state.selected.add(checkbox.dataset.select);
    else state.selected.delete(checkbox.dataset.select);
    renderSelection();
  });
  grid.addEventListener("click", (event) => {
    if (!state.actionable) return;
    const open = event.target.closest("[data-open], [data-folder]");
    const organize = event.target.closest("[data-organize]");
    const trash = event.target.closest("[data-trash]");
    const reference = event.target.closest("[data-reference]");
    const favorite = event.target.closest("[data-favorite]");
    if (open) reveal(open.dataset.open || open.dataset.folder, open);
    else if (organize) openOrganize([organize.dataset.organize], organize);
    else if (trash) moveItem(trash.dataset.trash, trash.dataset.action, trash);
    else if (reference) useReference(reference.dataset.reference, reference);
    else if (favorite) toggleFavorite(favorite.dataset.favorite, favorite);
  });
  document.querySelector("#outputs-bulk-organize").addEventListener(
    "click",
    (event) => openOrganize([...state.selected], event.currentTarget),
  );
  document.querySelector("#outputs-bulk-favorite").addEventListener(
    "click",
    () => bulk("favorite"),
  );
  document.querySelector("#outputs-bulk-unfavorite").addEventListener(
    "click",
    () => bulk("unfavorite"),
  );
  document.querySelector("#outputs-bulk-trash").addEventListener(
    "click",
    () => bulk(state.trashed ? "restore" : "trash"),
  );
  document.querySelector("#outputs-clear-selection").addEventListener(
    "click",
    () => clearSelection(),
  );
  previous.addEventListener("click", () => {
    state.offset = Math.max(0, state.offset - PAGE_SIZE);
    loadGallery({ focus: true });
  });
  next.addEventListener("click", () => {
    state.offset += PAGE_SIZE;
    loadGallery({ focus: true });
  });
  organizeForm.addEventListener("submit", organizeSubmit);
  document.querySelector("#outputs-organize-cancel").addEventListener(
    "click",
    () => closeOrganize(),
  );
  dialog.addEventListener("close", () => {
    if (state.organizeView !== null) {
      state.organizeToken += 1;
      state.organizeView = null;
      state.organizeIds = [];
    }
    const target = state.organizeReturnFocus;
    if (target?.isConnected) target.focus();
    else status.focus();
  });

  input.value = params.get("q") || "";
  trashToggle.textContent = state.trashed ? "Trash view" : "Show trash";
  document.querySelector("#outputs-bulk-trash").textContent =
    state.trashed ? "Restore selected" : "Move selected to trash";
  loadGallery();
})();
