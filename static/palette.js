/* Kiyora command palette (⌘K / Ctrl+K). Loaded after app.js; calls its global helpers. */
(() => {
  const root = document.getElementById("cmdk");
  const input = document.getElementById("cmdk-input");
  const list = document.getElementById("cmdk-list");
  const trigger = document.getElementById("btn-cmdk");
  if (!root || !input || !list) return;

  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
  const hint = document.getElementById("cmdk-hint");
  if (hint) hint.textContent = isMac ? "⌘K" : "Ctrl K";

  let items = [];
  let selected = 0;
  let returnFocus = null;

  // Kira's faceted spark, cloned from the shared template in index.html.
  const kiraIcon = () => {
    const template = document.getElementById("kira-mark-template");
    const svg = template?.content.querySelector(".kira-mark");
    return svg ? svg.cloneNode(true) : document.createElement("span");
  };

  const goCreate = () => { closeStudio(); window.scrollTo({ top: 0, behavior: "smooth" }); };
  const showTab = (name) => { closeStudio(); setCreateTab(name); };

  function commands(query) {
    const out = [
      { group: "Go to", label: "Create", icon: "wand", run: goCreate },
      { group: "Go to", label: "Studio", icon: "layers", run: () => openStudio() },
      { group: "Go to", label: "History", icon: "history", run: () => showTab("history") },
      { group: "Go to", label: "Metrics", icon: "gauge", run: () => showTab("metrics") },
      { group: "Go to", label: "Recipes", icon: "bookmark", run: () => showTab("recipes") },
      {
        group: "Run",
        label: "Focus the prompt",
        icon: "edit",
        run: () => { goCreate(); document.getElementById("prompt")?.focus(); },
      },
      {
        group: "Run",
        label: "Generate",
        icon: "wand",
        keys: isMac ? "⌘↵" : "Ctrl ↵",
        run: () => { goCreate(); generate(); },
      },
      {
        group: "Run",
        label: "New Studio project",
        icon: "plus",
        run: async () => {
          await openStudio();
          document.getElementById("studio-new-project")?.click();
        },
      },
      { group: "Run", label: "Free GPU memory", icon: "gauge", run: () => freeMemory() },
      {
        group: "Run",
        label: "Switch theme (dark · light)",
        icon: "sun",
        run: () => toggleTheme(),
      },
      { group: "Open", label: "Settings", icon: "sliders", run: () => openSettings() },
      { group: "Open", label: "Settings · Models", icon: "sliders", run: () => openSettings("models") },
      { group: "Open", label: "Settings · Paid backends", icon: "coin", run: () => openSettings("paid") },
      { group: "Open", label: "Docs and paths", icon: "docs", run: () => openDocs() },
      {
        group: "Open",
        label: "All results (gallery)",
        icon: "folder",
        run: () => window.open(withToken("/outputs"), "_blank", "noopener"),
      },
    ];
    for (const job of (state.historyJobs || []).slice(0, 5)) {
      out.push({
        group: "Recent",
        label: jobTitle(job),
        icon: "image",
        run: () => { goCreate(); openHistoryJob(job, { scroll: true }); },
      });
    }
    const q = query.trim();
    const needle = q.toLowerCase();
    const filtered = needle
      ? out.filter((cmd) => `${cmd.group} ${cmd.label}`.toLowerCase().includes(needle))
      : out;
    if (q) {
      filtered.push({
        group: "Kira",
        label: `Ask Kira: “${q}”`,
        kira: true,
        run: () => {
          openChat();
          const box = document.getElementById("chat-input");
          if (box) box.value = q;
          sendChat();
        },
      });
    } else {
      filtered.push({ group: "Kira", label: "Open Kira", kira: true, run: () => openChat() });
    }
    return filtered;
  }

  function render() {
    items = commands(input.value);
    selected = Math.min(selected, Math.max(0, items.length - 1));
    list.replaceChildren();
    if (!items.length) {
      const empty = document.createElement("li");
      empty.className = "cmdk-empty";
      empty.textContent = "No matches.";
      list.appendChild(empty);
      return;
    }
    let group = "";
    items.forEach((cmd, index) => {
      if (cmd.group !== group) {
        group = cmd.group;
        const heading = document.createElement("li");
        heading.className = "cmdk-group";
        heading.setAttribute("role", "presentation");
        heading.textContent = group;
        list.appendChild(heading);
      }
      const row = document.createElement("li");
      row.className = "cmdk-item";
      row.id = "cmdk-item-" + index;
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", String(index === selected));
      row.append(cmd.kira ? kiraIcon() : uiIcon(cmd.icon));
      const label = document.createElement("span");
      label.textContent = cmd.label;
      row.appendChild(label);
      if (cmd.keys) {
        const keys = document.createElement("kbd");
        keys.className = "kbd";
        keys.textContent = cmd.keys;
        row.appendChild(keys);
      }
      row.addEventListener("mousemove", () => select(index, false));
      row.addEventListener("click", () => run(index));
      list.appendChild(row);
    });
    input.setAttribute("aria-activedescendant", "cmdk-item-" + selected);
  }

  function select(index, scroll = true) {
    if (index === selected || !items.length) return;
    selected = (index + items.length) % items.length;
    for (const row of list.querySelectorAll(".cmdk-item")) {
      row.setAttribute("aria-selected", String(row.id === "cmdk-item-" + selected));
    }
    input.setAttribute("aria-activedescendant", "cmdk-item-" + selected);
    if (scroll) document.getElementById("cmdk-item-" + selected)?.scrollIntoView({ block: "nearest" });
  }

  function open() {
    if (!root.classList.contains("hidden")) return;
    returnFocus = document.activeElement;
    root.classList.remove("hidden");
    trigger?.setAttribute("aria-expanded", "true");
    input.value = "";
    selected = 0;
    render();
    input.focus();
  }

  function close({ restore = true } = {}) {
    if (root.classList.contains("hidden")) return;
    root.classList.add("hidden");
    trigger?.setAttribute("aria-expanded", "false");
    if (restore && returnFocus && returnFocus.isConnected) returnFocus.focus();
    returnFocus = null;
  }

  function run(index) {
    const cmd = items[index];
    if (!cmd) return;
    close({ restore: false });
    Promise.resolve(cmd.run()).catch((error) => toast(error.message || String(error), "error"));
  }

  input.addEventListener("input", () => { selected = 0; render(); });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") { event.preventDefault(); select(selected + 1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); select(selected - 1); }
    else if (event.key === "Enter") { event.preventDefault(); run(selected); }
    else if (event.key === "Tab") { event.preventDefault(); }
  });
  root.addEventListener("click", (event) => { if (event.target === root) close(); });
  trigger?.addEventListener("click", open);

  document.addEventListener("keydown", (event) => {
    const key = event.key.toLowerCase();
    if ((event.metaKey || event.ctrlKey) && key === "k") {
      event.preventDefault();
      if (root.classList.contains("hidden")) open(); else close();
    } else if (event.key === "Escape" && !root.classList.contains("hidden")) {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  }, true);

  document.getElementById("prompt")?.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      generate();
    }
  });
})();
