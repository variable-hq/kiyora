/* Studio color palette editor: preset chips, swatch lists and typed/pasted
 * color input. The server re-validates every palette; this module mirrors its
 * parser and keeps the brief and scene editor in sync. */
(() => {
  "use strict";

  const MAX_INCLUDE = 5;
  const MAX_AVOID = 3;
  const DEFAULT_STRENGTH = 35;
  const DEFAULT_INCLUDE = ["#F4F6F8", "#C9D1D9", "#A7C4D9", "#5B7083", "#2E3440"];
  const PRESET_LABELS = {
    nordic: "Nordic",
    rustic: "Rustic",
    neon: "Neon",
    pastel: "Pastel",
  };
  const FALLBACK_PRESETS = [
    {
      id: "nordic",
      label: "Nordic",
      include: DEFAULT_INCLUDE,
      avoid: ["#E8772E", "#D7263D"],
    },
    {
      id: "rustic",
      label: "Rustic",
      include: ["#F2E6D0", "#C66B3D", "#D98E32", "#6B4226", "#7A7A3A"],
      avoid: ["#00C2D1", "#39FF14"],
    },
    {
      id: "neon",
      label: "Neon",
      include: ["#FF2E88", "#00E5FF", "#7B2FF7", "#2F6BFF", "#0B0B1A"],
      avoid: ["#8B5A2B", "#D8C3A5"],
    },
    {
      id: "pastel",
      label: "Pastel",
      include: ["#F7C6D0", "#BDE7D2", "#D6C8F0", "#F8E7A1", "#BFDDF5"],
      avoid: ["#000000", "#5A0F2E"],
    },
  ];
  const ADD_CANDIDATES = [
    "#F4F6F8", "#C9D1D9", "#A7C4D9", "#5B7083", "#2E3440",
    "#E8772E", "#D7263D", "#F7C6D0", "#BDE7D2", "#D6C8F0",
    "#F8E7A1", "#BFDDF5", "#FF2E88", "#00E5FF", "#7B2FF7",
  ];
  const APPLY_OPTIONS = [
    { id: "prompt", label: "Prompt" },
    { id: "grade", label: "Grade" },
    { id: "both", label: "Both" },
  ];

  function parseColor(value) {
    if (typeof value !== "string") return null;
    const text = value.trim();
    const hex = /^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/.exec(text);
    if (hex) {
      let digits = hex[1].toUpperCase();
      if (digits.length === 3) {
        digits = digits.split("").map((ch) => ch + ch).join("");
      }
      return "#" + digits;
    }
    const rgb = /^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$/i.exec(text);
    if (rgb) {
      const channels = [Number(rgb[1]), Number(rgb[2]), Number(rgb[3])];
      if (channels.every((channel) => channel >= 0 && channel <= 255)) {
        return "#" + channels.map((channel) => channel.toString(16).padStart(2, "0")).join("").toUpperCase();
      }
    }
    return null;
  }

  function parseColorList(text, limit) {
    const colors = [];
    const rejected = [];
    const seen = new Set();
    const source = String(text ?? "");
    const tokenPattern = /rgb\s*\([^)]*\)|[^,\s]+/gi;
    const max = Math.max(0, Number(limit) || 0);
    let match;
    while ((match = tokenPattern.exec(source)) !== null) {
      const token = match[0].trim();
      if (!token) continue;
      const color = parseColor(token);
      if (!color) {
        rejected.push(token);
        continue;
      }
      if (seen.has(color)) continue;
      seen.add(color);
      if (colors.length < max) colors.push(color);
      else rejected.push(token);
    }
    return { colors, rejected };
  }

  function addSwatch(list, hex, max) {
    const colors = Array.isArray(list) ? [...list] : [];
    const color = parseColor(hex);
    if (!color || colors.length >= max || colors.includes(color)) return colors;
    return [...colors, color];
  }

  function removeSwatch(list, index, options = {}) {
    const colors = Array.isArray(list) ? [...list] : [];
    const min = Number.isFinite(options?.min) ? options.min : 0;
    if (colors.length <= min || index < 0 || index >= colors.length) return colors;
    colors.splice(index, 1);
    return colors;
  }

  function presetList(presets) {
    if (Array.isArray(presets) && presets.length) return presets;
    if (presets && typeof presets === "object") {
      const entries = Object.entries(presets).map(([id, value]) => ({ id, ...value }));
      if (entries.length) return entries;
    }
    return FALLBACK_PRESETS;
  }

  function fromPreset(presets, id) {
    const match = presetList(presets).find((preset) => preset && preset.id === id);
    if (!match) return null;
    return {
      preset: id,
      include: [...(match.include || [])],
      avoid: [...(match.avoid || [])],
      strength: DEFAULT_STRENGTH,
      apply: "both",
    };
  }

  function summary(palette) {
    if (palette === null || palette === undefined || palette === false) return "None";
    const preset = palette.preset || "custom";
    const strength = Number.isFinite(Number(palette.strength))
      ? Number(palette.strength)
      : DEFAULT_STRENGTH;
    if (preset !== "custom" && PRESET_LABELS[preset]) {
      return `${PRESET_LABELS[preset]} · ${strength}%`;
    }
    const count = Array.isArray(palette.include) ? palette.include.length : 0;
    return `Custom · ${count} color${count === 1 ? "" : "s"}`;
  }

  function clonePalette(palette) {
    if (!palette || typeof palette !== "object") return palette;
    return {
      preset: palette.preset,
      include: [...(palette.include || [])],
      avoid: [...(palette.avoid || [])],
      strength: Number(palette.strength),
      apply: palette.apply,
    };
  }

  function normalizePalette(raw) {
    const include = [];
    for (const entry of Array.isArray(raw?.include) ? raw.include : []) {
      const color = parseColor(entry);
      if (color && !include.includes(color) && include.length < MAX_INCLUDE) {
        include.push(color);
      }
    }
    if (!include.length) include.push(DEFAULT_INCLUDE[0]);
    const avoid = [];
    for (const entry of Array.isArray(raw?.avoid) ? raw.avoid : []) {
      const color = parseColor(entry);
      if (color && !avoid.includes(color) && avoid.length < MAX_AVOID) {
        avoid.push(color);
      }
    }
    let strength = Number(raw?.strength ?? DEFAULT_STRENGTH);
    if (!Number.isFinite(strength)) strength = DEFAULT_STRENGTH;
    strength = Math.max(0, Math.min(100, Math.round(strength)));
    const applyValue = ["prompt", "grade", "both"].includes(raw?.apply)
      ? raw.apply
      : "both";
    const preset = raw?.preset === "custom" || PRESET_LABELS[raw?.preset]
      ? raw.preset
      : "custom";
    return { preset, include, avoid, strength, apply: applyValue };
  }

  function render(container, options = {}) {
    if (!container) return;
    const doc = container.ownerDocument || (typeof document !== "undefined" ? document : null);
    if (!doc) return;
    const scope = options.scope === "item" ? "item" : "project";
    const presets = presetList(options.presets);
    const onChange = typeof options.onChange === "function" ? options.onChange : () => {};
    const inherited = options.inherited || null;
    let state = options.value && typeof options.value === "object"
      ? normalizePalette(options.value)
      : null;

    const make = (tag, className, text) => {
      const node = doc.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    };

    container.innerHTML = "";
    const root = make("div", "palette-editor");
    root.dataset.scope = scope;
    container.appendChild(root);

    const head = make("div", "palette-head");
    head.append(
      make("span", "studio-subhead", "Color palette"),
      make(
        "span",
        "tiny muted",
        scope === "item"
          ? "Only this scene"
          : "Applies to all scenes unless overridden",
      ),
    );
    root.appendChild(head);

    const chipRow = make("div", "palette-presets");
    const chips = new Map();
    for (const preset of presets) {
      const id = preset.id;
      const button = make("button", "chip palette-preset");
      button.type = "button";
      button.dataset.preset = id;
      const dots = make("span", "palette-dots");
      for (const color of (preset.include || []).slice(0, 3)) {
        const dot = make("i");
        dot.style.background = color;
        dots.appendChild(dot);
      }
      button.append(dots, doc.createTextNode(preset.label || PRESET_LABELS[id] || id));
      button.addEventListener("click", () => {
        const picked = fromPreset(presets, id);
        if (!picked) return;
        state = normalizePalette(picked);
        paintChips();
        paintLists();
        paintControls();
        emit();
      });
      chips.set(id, button);
      chipRow.appendChild(button);
    }
    const customChip = make("button", "chip palette-preset", "Custom");
    customChip.type = "button";
    customChip.dataset.preset = "custom";
    customChip.addEventListener("click", () => {
      state = normalizePalette({ ...draft(), preset: "custom" });
      paintChips();
      paintControls();
      emit();
    });
    chips.set("custom", customChip);
    chipRow.appendChild(customChip);
    if (scope === "project") {
      const noneChip = make("button", "chip palette-preset", "None (Default)");
      noneChip.type = "button";
      noneChip.dataset.preset = "none";
      noneChip.addEventListener("click", () => {
        state = null;
        paintChips();
        paintControls();
        emit();
      });
      chips.set("none", noneChip);
      chipRow.appendChild(noneChip);
    }
    root.appendChild(chipRow);

    const editor = make("div", "palette-controls");
    root.appendChild(editor);

    const listState = {
      include: { colors: [], row: null, swatchesBox: null, addButton: null, note: null },
      avoid: { colors: [], row: null, swatchesBox: null, addButton: null, note: null },
    };

    function draft() {
      if (state) return clonePalette(state);
      return {
        preset: "custom",
        include: [DEFAULT_INCLUDE[0]],
        avoid: [],
        strength: DEFAULT_STRENGTH,
        apply: "both",
      };
    }

    function emit() {
      onChange(state ? clonePalette(state) : null);
    }

    function paintChips() {
      for (const [id, button] of chips.entries()) {
        const active = id === "none"
          ? state === null
          : Boolean(state && state.preset === id);
        button.classList.toggle("on", active);
        button.setAttribute("aria-pressed", String(active));
      }
    }

    function nextCandidate(colors) {
      const unused = ADD_CANDIDATES.find((color) => !colors.includes(color));
      if (unused) return unused;
      const used = new Set(colors.map((color) => color.toUpperCase()));
      for (let index = 0; index < 256; index += 1) {
        const candidate = "#" + index.toString(16).padStart(2, "0").repeat(3).toUpperCase();
        if (!used.has(candidate)) return candidate;
      }
      return "#FFFFFF";
    }

    function applyList(kind, colors, noteText = "") {
      const base = draft();
      base[kind] = colors;
      base.preset = "custom";
      state = normalizePalette(base);
      paintChips();
      paintLists();
      if (noteText) listState[kind].note.textContent = noteText;
      else listState[kind].note.textContent = "";
      emit();
    }

    function buildList(kind) {
      const isInclude = kind === "include";
      const row = make("div", `palette-row palette-row-${kind}`);
      const label = make("span", "palette-label", isInclude ? "Use" : "Avoid");
      const swatchesBox = make("div", "palette-swatches");
      const addButton = make("button", "palette-add", "+");
      addButton.type = "button";
      addButton.title = isInclude ? "Add color (max 5)" : "Add color to avoid (max 3)";
      addButton.setAttribute("aria-label", addButton.title);
      addButton.addEventListener("click", () => {
        const base = draft();
        const colors = base[kind] || [];
        const max = isInclude ? MAX_INCLUDE : MAX_AVOID;
        if (colors.length >= max) return;
        applyList(kind, addSwatch(colors, nextCandidate(colors), max));
      });
      row.append(label, swatchesBox, addButton);
      const pasteRow = make("div", `palette-row palette-row-${kind}-paste`);
      pasteRow.append(make("span", "palette-label"));
      const pasteInput = make("input", "palette-paste");
      pasteInput.type = "text";
      pasteInput.maxLength = 500;
      pasteInput.placeholder = isInclude
        ? "Paste #F4F6F8, #C9D1D9, …"
        : "Paste #E8772E, rgb(215,38,61)";
      pasteInput.setAttribute(
        "aria-label",
        isInclude ? "Paste colors to use" : "Paste colors to avoid",
      );
      const pasteButton = make("button", "ghost small", "Paste");
      pasteButton.type = "button";
      const note = make("span", "palette-paste-note tiny muted");
      pasteButton.addEventListener("click", () => {
        const limit = isInclude ? MAX_INCLUDE : MAX_AVOID;
        const { colors, rejected } = parseColorList(pasteInput.value, limit);
        const noteText = rejected.length ? `Skipped: ${rejected.join(", ")}` : "";
        if (!colors.length) {
          note.textContent = noteText || "No colors found";
          return;
        }
        const minimum = isInclude ? 1 : 0;
        applyList(kind, colors.slice(0, Math.max(minimum, limit)), noteText);
      });
      pasteRow.append(pasteInput, pasteButton, note);
      listState[kind] = {
        colors: [],
        row,
        swatchesBox,
        addButton,
        note,
      };
      editor.append(row, pasteRow);
    }

    function paintList(kind) {
      const isInclude = kind === "include";
      const max = isInclude ? MAX_INCLUDE : MAX_AVOID;
      const min = isInclude ? 1 : 0;
      const entry = listState[kind];
      const colors = [...(draft()[kind] || [])];
      entry.colors = colors;
      entry.swatchesBox.innerHTML = "";
      for (let index = 0; index < colors.length; index += 1) {
        const color = colors[index];
        const cell = make("div", "palette-swatch-cell");
        const tile = make("input", "palette-swatch" + (isInclude ? "" : " avoid"));
        tile.type = "color";
        tile.value = color.toLowerCase();
        tile.setAttribute("aria-label", `${isInclude ? "Use" : "Avoid"} color ${index + 1}`);
        const remove = make("button", "palette-remove", "×");
        remove.type = "button";
        remove.title = "Remove color";
        remove.setAttribute("aria-label", "Remove color");
        remove.disabled = colors.length <= min;
        const hex = make("input", "palette-hex");
        hex.type = "text";
        hex.maxLength = 24;
        hex.value = color;
        hex.setAttribute("aria-label", `${isInclude ? "Use" : "Avoid"} color hex ${index + 1}`);
        const error = make("span", "palette-hex-error");
        tile.addEventListener("input", () => {
          const parsed = parseColor(tile.value);
          if (!parsed) {
            error.textContent = "Not a color";
            hex.classList.add("bad");
            return;
          }
          error.textContent = "";
          hex.classList.remove("bad");
          hex.value = parsed;
          const base = draft();
          const next = [...(base[kind] || [])];
          next[index] = parsed;
          base[kind] = next;
          base.preset = "custom";
          state = normalizePalette(base);
          paintChips();
          emit();
        });
        hex.addEventListener("input", () => {
          const parsed = parseColor(hex.value);
          if (!parsed) {
            error.textContent = "Not a color";
            hex.classList.add("bad");
            return;
          }
          error.textContent = "";
          hex.classList.remove("bad");
          tile.value = parsed.toLowerCase();
          const base = draft();
          const next = [...(base[kind] || [])];
          next[index] = parsed;
          base[kind] = next;
          base.preset = "custom";
          state = normalizePalette(base);
          paintChips();
          emit();
        });
        hex.addEventListener("change", () => {
          const parsed = parseColor(hex.value);
          if (!parsed) {
            error.textContent = "Not a color";
            hex.classList.add("bad");
            return;
          }
          error.textContent = "";
          hex.classList.remove("bad");
          hex.value = parsed;
          tile.value = parsed.toLowerCase();
        });
        hex.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            hex.blur();
          }
        });
        remove.addEventListener("click", () => {
          applyList(kind, removeSwatch(colors, index, { min }));
        });
        cell.append(tile, remove, hex, error);
        entry.swatchesBox.appendChild(cell);
      }
      entry.addButton.disabled = colors.length >= max;
      entry.addButton.classList.toggle("hidden", colors.length >= max);
    }

    function paintLists() {
      paintList("include");
      paintList("avoid");
    }

    buildList("include");
    buildList("avoid");

    const strengthRow = make("div", "palette-row palette-strength-row");
    const strengthLabel = make("span", "palette-label", "Strength");
    const strengthInput = make("input", "palette-strength-input");
    strengthInput.type = "range";
    strengthInput.min = "0";
    strengthInput.max = "100";
    strengthInput.step = "5";
    strengthInput.setAttribute("aria-label", "Palette strength");
    const strengthValue = make("span", "palette-strength-value mono tiny");
    const applyLabel = make("span", "palette-label palette-apply-label", "Apply");
    const applySeg = make("div", "seg palette-apply");
    const applyButtons = new Map();
    for (const option of APPLY_OPTIONS) {
      const button = make("button", "", option.label);
      button.type = "button";
      button.dataset.apply = option.id;
      button.addEventListener("click", () => {
        const base = draft();
        base.apply = option.id;
        state = normalizePalette(base);
        paintControls();
        emit();
      });
      applyButtons.set(option.id, button);
      applySeg.appendChild(button);
    }
    strengthInput.addEventListener("input", () => {
      const base = draft();
      base.strength = Number(strengthInput.value);
      state = normalizePalette(base);
      strengthValue.textContent = `${state.strength}%`;
      emit();
    });
    strengthRow.append(
      strengthLabel,
      strengthInput,
      strengthValue,
      applyLabel,
      applySeg,
    );
    editor.appendChild(strengthRow);

    const help = make(
      "p",
      "tiny muted palette-help",
      "Prompt guides the model. Grade recolors the result. Originals are kept.",
    );
    root.appendChild(help);

    function paintControls() {
      const palette = draft();
      const strength = Number.isFinite(Number(palette.strength))
        ? Number(palette.strength)
        : DEFAULT_STRENGTH;
      strengthInput.value = String(strength);
      strengthValue.textContent = `${strength}%`;
      for (const [id, button] of applyButtons.entries()) {
        const active = id === palette.apply;
        button.classList.toggle("on", active);
        button.setAttribute("aria-pressed", String(active));
      }
    }

    paintChips();
    paintLists();
    paintControls();
  }

  const api = {
    parseColor,
    parseColorList,
    addSwatch,
    removeSwatch,
    fromPreset,
    summary,
    render,
  };
  const root = typeof window !== "undefined" ? window : globalThis;
  root.KiyoraColorPalette = api;
})();
