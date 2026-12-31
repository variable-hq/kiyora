/* Studio area selection: a rectangle or free-drawn outline on an item's source
 * image. The region is stored as fractions of the image (x, y, w, h in 0..1,
 * plus polygon points for a lasso) so it survives resizing and different
 * output resolutions. */
(() => {
  "use strict";

  const MIN = 0.02;
  // Mirrors LASSO_MIN_AREA and LASSO_COLLINEAR_TOLERANCE in app/studio.py;
  // the server still validates.
  const LASSO_MIN_AREA = 0.0001;
  const LASSO_COLLINEAR_TOLERANCE = 0.0002;
  const NUDGE = 0.01;
  const HANDLES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
  const HINTS = {
    rect: "Drag a box. ← → ↑ ↓ move, Alt + arrows resize.",
    lasso: "Drag to trace the area to change. Pointer only; use Rectangle for keyboard.",
  };

  const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));
  const round = (value) => Math.round(value * 10000) / 10000;

  function describe(region, natural) {
    if (!region) return "Whole image";
    const prefix = region.shape === "lasso" ? "Free-drawn · " : "";
    const percent = `${Math.round(region.w * 100)}% × ${Math.round(region.h * 100)}%`;
    if (!natural || !natural.width) return `${prefix}${percent}`;
    const pixels = `${Math.round(region.w * natural.width)} × ${Math.round(region.h * natural.height)} px`;
    return `${prefix}${percent} · ${pixels}`;
  }

  function thinLassoPoints(points, minGap = 0.005, cap = 200) {
    const kept = [];
    for (const point of points || []) {
      const last = kept[kept.length - 1];
      if (!last || Math.hypot(point.x - last.x, point.y - last.y) + 1e-12 >= minGap) {
        kept.push(point);
      }
    }
    if (kept.length <= cap) return kept;
    const out = [];
    for (let i = 0; i < cap; i += 1) {
      out.push(kept[Math.floor((i * kept.length) / cap)]);
    }
    return out;
  }

  function lassoBounds(points) {
    if (!points || !points.length) return { x: 0, y: 0, w: 0, h: 0 };
    const xs = points.map((point) => point.x);
    const ys = points.map((point) => point.y);
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
  }

  function polygonArea(points) {
    if (!points || points.length < 3) return 0;
    const [x0, y0] = points[0];
    let total = 0;
    for (let i = 1; i < points.length - 1; i += 1) {
      const [x1, y1] = points[i];
      const [x2, y2] = points[i + 1];
      total += Math.abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) / 2;
    }
    return total;
  }

  function polygonIsCollinear(points) {
    if (!points || points.length < 3) return true;
    const count = points.length;
    let cx = 0;
    let cy = 0;
    for (const [x, y] of points) {
      cx += x;
      cy += y;
    }
    cx /= count;
    cy /= count;
    let sxx = 0;
    let syy = 0;
    let sxy = 0;
    for (const [x, y] of points) {
      sxx += (x - cx) ** 2;
      syy += (y - cy) ** 2;
      sxy += (x - cx) * (y - cy);
    }
    const angle = 0.5 * Math.atan2(2 * sxy, sxx - syy);
    const nx = -Math.sin(angle);
    const ny = Math.cos(angle);
    return points.every(
      ([x, y]) => Math.abs((x - cx) * nx + (y - cy) * ny) <= LASSO_COLLINEAR_TOLERANCE,
    );
  }

  function regionHint(mode) {
    return mode === "lasso" ? HINTS.lasso : HINTS.rect;
  }

  function lassoResult(points, source) {
    if (!Array.isArray(points) || points.length < 3) return null;
    const bounds = lassoBounds(points);
    if (bounds.w < MIN || bounds.h < MIN) return null;
    const rounded = points.map(({ x, y }) => [round(x), round(y)]);
    if (polygonArea(rounded) < LASSO_MIN_AREA || polygonIsCollinear(rounded)) return null;
    const snap = lassoBounds(rounded.map(([x, y]) => ({ x, y })));
    return {
      shape: "lasso",
      points: rounded,
      x: round(snap.x),
      y: round(snap.y),
      w: round(snap.w),
      h: round(snap.h),
      source: source || "",
    };
  }

  function place(element, region) {
    element.style.left = `${region.x * 100}%`;
    element.style.top = `${region.y * 100}%`;
    element.style.width = `${region.w * 100}%`;
    element.style.height = `${region.h * 100}%`;
  }

  function lassoPath(points) {
    if (!points || !points.length) return "";
    const outline = points
      .map(([x, y], index) => `${index ? "L" : "M"}${x} ${y}`)
      .join(" ") + " Z";
    return `M0 0H1V1H0Z ${outline}`;
  }

  let dialog = null;
  let frame = null;
  let image = null;
  let box = null;
  let lassoOverlay = null;
  let lassoDim = null;
  let lassoOutline = null;
  let modeRectButton = null;
  let modeLassoButton = null;
  let readout = null;
  let hint = null;
  let applyButton = null;
  let clearButton = null;
  let rect = null;
  let lasso = null;
  let mode = "rect";
  let session = null;
  let drag = null;

  function currentRegion() {
    if (mode === "lasso") {
      if (!lasso || lasso.length < 3) return null;
      return lassoResult(lasso, session?.source || "");
    }
    if (!rect) return null;
    return {
      shape: "rect",
      x: round(rect.x),
      y: round(rect.y),
      w: round(rect.w),
      h: round(rect.h),
      source: session?.source || "",
    };
  }

  function paintLasso() {
    const points = lasso || [];
    const visible = mode === "lasso" && points.length >= 2;
    lassoOverlay.classList.toggle("hidden", !visible);
    if (!visible) {
      lassoDim.setAttribute("d", "");
      lassoOutline.setAttribute("points", "");
      return;
    }
    const pairs = points.map(({ x, y }) => [round(x), round(y)]);
    lassoDim.setAttribute("d", lassoPath(pairs));
    lassoOutline.setAttribute("points", pairs.map(([x, y]) => `${x},${y}`).join(" "));
  }

  function paint() {
    modeRectButton.setAttribute("aria-pressed", String(mode === "rect"));
    modeLassoButton.setAttribute("aria-pressed", String(mode === "lasso"));
    if (mode === "lasso") {
      box.classList.add("hidden");
      paintLasso();
    } else {
      lassoOverlay.classList.add("hidden");
      box.classList.toggle("hidden", !rect);
      if (rect) place(box, rect);
    }
    hint.textContent = regionHint(mode);
    const region = currentRegion();
    readout.textContent = describe(region, {
      width: image.naturalWidth,
      height: image.naturalHeight,
    });
    applyButton.textContent = region ? "Use this area" : "Use whole image";
    clearButton.disabled = mode === "lasso" ? !lasso || !lasso.length : !rect;
  }

  function point(event) {
    const bounds = image.getBoundingClientRect();
    return {
      x: clamp((event.clientX - bounds.left) / bounds.width, 0, 1),
      y: clamp((event.clientY - bounds.top) / bounds.height, 0, 1),
    };
  }

  function normalise(a, b) {
    const x = Math.min(a.x, b.x);
    const y = Math.min(a.y, b.y);
    return { x, y, w: Math.abs(a.x - b.x), h: Math.abs(a.y - b.y) };
  }

  function resize(start, handle, now, origin) {
    let { x, y, w, h } = start;
    const right = x + w;
    const bottom = y + h;
    const dx = now.x - origin.x;
    const dy = now.y - origin.y;
    if (handle.includes("w")) {
      x = clamp(start.x + dx, 0, right - MIN);
      w = right - x;
    }
    if (handle.includes("e")) w = clamp(start.w + dx, MIN, 1 - start.x);
    if (handle.includes("n")) {
      y = clamp(start.y + dy, 0, bottom - MIN);
      h = bottom - y;
    }
    if (handle.includes("s")) h = clamp(start.h + dy, MIN, 1 - start.y);
    return { x, y, w, h };
  }

  function onDown(event) {
    if (event.button !== undefined && event.button !== 0) return;
    if (mode === "lasso") {
      frame.setPointerCapture(event.pointerId);
      drag = { mode: "lasso" };
      rect = null;
      lasso = [point(event)];
      event.preventDefault();
      paint();
      return;
    }
    const handle = event.target.dataset?.handle;
    const inside = event.target === box || box.contains(event.target);
    const origin = point(event);
    frame.setPointerCapture(event.pointerId);
    if (rect && handle) drag = { mode: "resize", handle, start: { ...rect }, origin };
    else if (rect && inside) drag = { mode: "move", start: { ...rect }, origin };
    else drag = { mode: "draw", origin };
    event.preventDefault();
  }

  function onMove(event) {
    if (!drag) return;
    if (drag.mode === "lasso") {
      lasso = [...(lasso || []), point(event)];
      paint();
      return;
    }
    const now = point(event);
    if (drag.mode === "draw") {
      const next = normalise(drag.origin, now);
      rect = next.w < 0.004 && next.h < 0.004 ? null : next;
    } else if (drag.mode === "move") {
      rect = {
        ...drag.start,
        x: clamp(drag.start.x + now.x - drag.origin.x, 0, 1 - drag.start.w),
        y: clamp(drag.start.y + now.y - drag.origin.y, 0, 1 - drag.start.h),
      };
    } else {
      rect = resize(drag.start, drag.handle, now, drag.origin);
    }
    paint();
  }

  function onUp() {
    if (!drag) return;
    if (drag.mode === "lasso") {
      drag = null;
      const thinned = thinLassoPoints(lasso || []);
      lasso = lassoResult(thinned, session?.source || "") ? thinned : null;
      paint();
      return;
    }
    drag = null;
    // A stray click leaves a sliver; drop anything below the minimum size.
    if (rect && (rect.w < MIN || rect.h < MIN)) rect = null;
    paint();
  }

  function onCancel() {
    if (drag?.mode === "lasso") {
      drag = null;
      lasso = null;
      paint();
      return;
    }
    onUp();
  }

  function onKey(event) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (mode !== "rect" || !rect || event.target !== frame) return;
    const step = event.shiftKey ? NUDGE * 5 : NUDGE;
    const dx = { ArrowLeft: -step, ArrowRight: step }[event.key] || 0;
    const dy = { ArrowUp: -step, ArrowDown: step }[event.key] || 0;
    if (!dx && !dy) return;
    event.preventDefault();
    if (event.altKey) {
      rect = {
        ...rect,
        w: clamp(rect.w + dx, MIN, 1 - rect.x),
        h: clamp(rect.h + dy, MIN, 1 - rect.y),
      };
    } else {
      rect = {
        ...rect,
        x: clamp(rect.x + dx, 0, 1 - rect.w),
        y: clamp(rect.y + dy, 0, 1 - rect.h),
      };
    }
    paint();
  }

  function setMode(next) {
    if (next !== "rect" && next !== "lasso") return;
    if (mode !== next) {
      mode = next;
      rect = null;
      lasso = null;
      drag = null;
    }
    paint();
    frame.focus();
  }

  function bind() {
    dialog = $("#studio-region-modal");
    frame = $("#region-frame");
    image = $("#region-image");
    box = $("#region-box");
    lassoOverlay = $("#region-lasso");
    lassoDim = lassoOverlay.querySelector(".dim");
    lassoOutline = lassoOverlay.querySelector(".outline");
    modeRectButton = $("#btn-region-mode-rect");
    modeLassoButton = $("#btn-region-mode-lasso");
    readout = $("#region-readout");
    hint = $("#region-hint");
    applyButton = $("#btn-region-apply");
    clearButton = $("#btn-region-clear");
    for (const name of HANDLES) {
      const handle = document.createElement("span");
      handle.className = `region-handle ${name}`;
      handle.dataset.handle = name;
      box.appendChild(handle);
    }
    frame.addEventListener("pointerdown", onDown);
    frame.addEventListener("pointermove", onMove);
    frame.addEventListener("pointerup", onUp);
    frame.addEventListener("pointercancel", onCancel);
    dialog.addEventListener("keydown", onKey);
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) close();
    });
    image.addEventListener("load", paint);
    $("#btn-close-studio-region").addEventListener("click", close);
    $("#btn-region-cancel").addEventListener("click", close);
    modeRectButton.addEventListener("click", () => setMode("rect"));
    modeLassoButton.addEventListener("click", () => setMode("lasso"));
    clearButton.addEventListener("click", () => {
      rect = null;
      lasso = null;
      drag = null;
      paint();
      frame.focus();
    });
    applyButton.addEventListener("click", () => {
      const done = session?.onApply;
      const result = currentRegion();
      close();
      if (done) done(result);
    });
  }

  function open({ url, source, region, onApply }) {
    if (!dialog) bind();
    session = { source, onApply };
    drag = null;
    mode = region?.shape === "lasso" ? "lasso" : "rect";
    if (mode === "lasso") {
      rect = null;
      lasso = Array.isArray(region?.points)
        ? region.points.map(([x, y]) => ({ x, y }))
        : null;
    } else {
      lasso = null;
      rect = region ? { x: region.x, y: region.y, w: region.w, h: region.h } : null;
    }
    image.src = url;
    paint();
    dialog.classList.remove("hidden");
    if (typeof openStudioNestedDialog === "function") openStudioNestedDialog(dialog);
    setTimeout(() => frame.focus(), 0);
  }

  function close() {
    if (!dialog || dialog.classList.contains("hidden")) return;
    dialog.classList.add("hidden");
    drag = null;
    session = null;
    if (typeof closeStudioNestedDialog === "function") closeStudioNestedDialog(dialog);
  }

  function mark(region, stale) {
    if (region?.shape === "lasso") {
      const ns = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", "0 0 1 1");
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("aria-hidden", "true");
      svg.classList.add("region-lasso", "region-mark-lasso");
      if (stale) svg.classList.add("stale");
      const points = (region.points || []).map(([x, y]) => [round(x), round(y)]);
      const dim = document.createElementNS(ns, "path");
      dim.setAttribute("class", "dim");
      dim.setAttribute("d", lassoPath(points));
      svg.appendChild(dim);
      const outline = document.createElementNS(ns, "polygon");
      outline.setAttribute("class", "outline");
      outline.setAttribute("points", points.map(([x, y]) => `${x},${y}`).join(" "));
      svg.appendChild(outline);
      return svg;
    }
    const element = document.createElement("span");
    element.className = "region-mark" + (stale ? " stale" : "");
    if (region) place(element, region);
    return element;
  }

  window.StudioRegion = { open, close, describe, place, mark };
})();
