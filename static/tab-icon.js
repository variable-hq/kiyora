/* Browser-tab icon: mirrors the header emblem while the queue is busy. The
 * white arc shows run progress, a highlight sweeps the ring every 2.4 s, a
 * finished job glints the diamond and a failed job turns the arc red.
 * Favicons cannot run CSS or SMIL animation reliably, so frames are rendered as
 * SVG data URIs on a timer, cached by phase, 2 % progress step, motion step and
 * glint position, and the stock links come back at rest. */
(() => {
  "use strict";

  const TICK_MS = 200;
  const SWEEP_MS = 2400;
  const SWEEP_STEPS = 12;
  const SCAN_MS = 1600;
  const PULSE_MS = 1200;
  const GLINT_MS = 800;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let timer = 0;
  let stock = [];
  let link = null;
  let current = null;
  let phaseStarted = 0;
  let sweepStarted = 0;
  let glintStarted = -1;
  const cache = new Map();

  function now() {
    return window.performance && typeof window.performance.now === "function"
      ? window.performance.now()
      : Date.now();
  }

  const GRADIENTS = [
    ["top", 0, 12, 0, 77, [["0", "#67e8f9"], ["1", "#5cdff2"]]],
    ["left", 0, 104, 0, 208, [["0", "#67e8f9"], ["1", "#5cdff2"]]],
    ["bottom-left", 35.2, 212, 137.2, 262, [["0", "#5cdff2"], ["1", "#4fd2e9"]]],
    ["topcap", 0, 48.9, 0, 129.4, [["0", "#67e8f9"], ["1", "#4fd2e9"]]],
    ["stripe", 0, 106, 0, 142.4, [["0", "#4fd2e9"], ["1", "#39bbd4"]]],
    ["leftdiamond", 0, 119.2, 0, 169.5, [["0", "#4fd2e9"], ["1", "#1f89a2"]]],
    ["center", 0, 106.2, 0, 178.5, [["0", "#5cdff2"], ["1", "#1f89a2"]]],
    ["ribbon", 0, 118.6, 0, 206, [["0", "#67e8f9"], ["1", "#135a70"]]],
    [
      "bottomv",
      0,
      164,
      0,
      233.4,
      [["0", "#196c82"], ["0.62", "#1e8096"], ["1", "#2494aa"]],
    ],
  ];

  const ARCS = [
    ["M 32.80 68.24 A 129.0 129.0 0 0 1 247.45 68.61 L 235.62 76.47 A 114.8 114.8 0 0 0 44.60 76.14 Z", "top"],
    ["M 31.20 209.31 A 129.0 129.0 0 0 1 16.34 103.25 L 33.79 108.44 A 110.8 110.8 0 0 0 46.55 199.53 Z", "left"],
    ["M 136.74 268.96 A 129.0 129.0 0 0 1 34.20 213.81 L 48.80 203.62 A 111.2 111.2 0 0 0 137.19 251.16 Z", "bottom-left"],
  ];
  const NEUTRAL = "M 266.67 115.61 A 129.0 129.0 0 0 1 143.38 268.96 L 142.94 252.16 A 112.2 112.2 0 0 0 250.18 118.78 Z";
  const NEUTRAL_LINE = "M 258.43 117.19 A 120.6 120.6 0 0 1 143.16 260.56";
  const RIBS = [
    ["140.0,48.9 187.1,102.3 163.4,128.5 140.0,103.7 116.6,129.4 92.8,102.3", "topcap"],
    ["89.4,106.0 114.3,133.9 108.7,142.4 82.9,115.6", "stripe"],
    ["78.6,119.2 103.6,147.0 84.9,169.5 60.5,140.8", "leftdiamond"],
    ["140.8,110.2 163.2,134.9 190.6,106.2 197.1,113.4 189.4,123.8 139.9,178.5 110.5,146.3", "center"],
    ["220.4,140.8 200.4,118.6 139.8,186.9 107.3,150.9 99.7,160.5 139.9,206.0 182.3,157.2 196.0,169.6", "ribbon"],
    ["182.8,164.0 191.7,173.8 139.8,233.4 88.2,174.5 96.5,165.3 139.8,214.3", "bottomv"],
  ];

  const MARK_DEFS = GRADIENTS.map(([id, x1, y1, x2, y2, stops]) =>
    '<linearGradient id="m-' + id + '" gradientUnits="userSpaceOnUse" x1="' + x1 +
    '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '">' +
    stops.map(([offset, color]) => '<stop offset="' + offset + '" stop-color="' + color + '"/>').join("") +
    "</linearGradient>",
  ).join("") +
    '<clipPath id="nc"><path d="' + NEUTRAL + '"/></clipPath>' +
    '<linearGradient id="w" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>' +
    '<stop offset="0.7" stop-color="#fff" stop-opacity="0.9"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>' +
    '<linearGradient id="b" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#fff" stop-opacity="0"/>' +
    '<stop offset="0.5" stop-color="#fff" stop-opacity="0.85"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>';

  const STATIC_SHAPES =
    ARCS.map(([d, id]) => '<path d="' + d + '" fill="url(#m-' + id + ')"/>').join("");
  const RIB_SHAPES =
    RIBS.map(([points, id]) => '<polygon points="' + points + '" fill="url(#m-' + id + ')"/>').join("");
  const GLINT_SHAPES =
    RIBS.map(([points]) => '<polygon points="' + points + '" fill="#fff"/>').join("");

  /* phase: "wait" | "run" | "final" | "fail", or null for the resting mark;
   * angle in degrees or null for no sweep; pulse is progress-arc opacity;
   * glint is 0–1 across the diamond or null for no light band. */
  function frame(phase, pct, angle, scan, pulse, glint) {
    const idle = phase === null;
    const fail = phase === "fail";
    const ink = fail ? "#fb7185" : "#e7eef7";
    let arc = "";
    if (idle) {
      arc = '<path d="' + NEUTRAL + '" fill="' + ink + '"/>';
    } else {
      arc =
        '<path d="' + NEUTRAL + '" fill="' + ink + '" opacity="0.26"/>' +
        '<path d="' + NEUTRAL_LINE + '" pathLength="100" fill="none" stroke="' + ink +
        '" stroke-width="22" stroke-dasharray="' + (phase === "wait" ? "18 200" : "100 200") +
        '" stroke-dashoffset="' + (phase === "wait" ? scan : 100 - pct) +
        '" opacity="' + pulse + '" clip-path="url(#nc)"/>';
    }
    let sweep = "";
    if (angle !== null) {
      sweep =
        '<mask id="s" maskUnits="userSpaceOnUse" x="-20" y="-20" width="320" height="320">' +
        '<g transform="rotate(' + angle + ' 140 140)"><path d="M140 140 L140 -30 A170 170 0 0 1 260 20 Z" ' +
        'fill="url(#w)" transform="rotate(-10 140 140)"/></g></mask>' +
        '<g mask="url(#s)" opacity="0.75">' +
        ARCS.map(([d]) => '<path d="' + d + '" fill="#fff"/>').join("") +
        '<path d="' + NEUTRAL + '" fill="#67e8f9"/></g>';
    }
    let glintSvg = "";
    if (glint !== null) {
      const gx = Math.round(-140 + glint * 500);
      glintSvg =
        '<mask id="gm" maskUnits="userSpaceOnUse" x="0" y="0" width="280" height="280">' +
        '<rect x="' + gx + '" y="-80" width="56" height="440" fill="url(#b)" transform="rotate(25 140 140)"/></mask>' +
        '<g mask="url(#gm)">' + GLINT_SHAPES + "</g>";
    }
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
      "<defs>" + MARK_DEFS + "</defs>" +
      '<rect width="64" height="64" rx="14" fill="#0a0e14"/>' +
      '<g transform="translate(32 32) scale(0.192) translate(-140 -140)">' +
      STATIC_SHAPES + arc + RIB_SHAPES + sweep + glintSvg +
      "</g></svg>";
    return "data:image/svg+xml," + encodeURIComponent(svg);
  }

  function cachedFrame(phase, pct, at, glint) {
    const still = reduced.matches || phase === "fail";
    const sweepElapsed = Math.max(0, at - sweepStarted);
    const sweepStep = Math.floor((sweepElapsed / SWEEP_MS) * SWEEP_STEPS) % SWEEP_STEPS;
    const angle = phase !== null && !still ? sweepStep * (360 / SWEEP_STEPS) : null;
    const bucket = Math.round(pct / 2) * 2;
    const phaseElapsed = Math.max(0, at - phaseStarted);
    let scan = 0;
    if (phase === "wait") {
      if (still) {
        scan = -32;
      } else {
        const cycle = (phaseElapsed % (SCAN_MS * 2)) / SCAN_MS;
        const wave = cycle <= 1 ? cycle : 2 - cycle;
        scan = Math.round(18 - wave * 100);
      }
    }
    let pulse = 1;
    if (phase === "final" && !reduced.matches) {
      const wave = (1 - Math.cos(((phaseElapsed % PULSE_MS) / PULSE_MS) * Math.PI * 2)) / 2;
      pulse = Math.round((1 - 0.45 * wave) * 100) / 100;
    }
    const glintBucket = glint === null ? null : Math.round(glint * 100) / 100;
    const key = phase + "|" + bucket + "|" + angle + "|" + scan + "|" + pulse + "|" + glintBucket;
    if (!cache.has(key)) cache.set(key, frame(phase, bucket, angle, scan, pulse, glintBucket));
    return cache.get(key);
  }

  function paint() {
    if (!link) return;
    const at = now();
    if (glintStarted >= 0 && (reduced.matches || at - glintStarted >= GLINT_MS)) glintStarted = -1;
    if (!current && glintStarted < 0) {
      stop();
      return;
    }
    const glint = glintStarted < 0 ? null : Math.min(1, Math.max(0, (at - glintStarted) / GLINT_MS));
    link.href = cachedFrame(current ? current.phase : null, current ? current.pct : 0, at, glint);
  }

  function ensureTimer() {
    if (!timer && !reduced.matches && (current || glintStarted >= 0)) {
      timer = window.setInterval(paint, TICK_MS);
    }
  }

  function start() {
    if (link) return;
    stock = Array.from(document.querySelectorAll('link[rel~="icon"]'));
    link = document.createElement("link");
    link.rel = "icon";
    link.type = "image/svg+xml";
    stock.forEach((node) => node.remove());
    document.head.appendChild(link);
  }

  function stop() {
    if (timer) window.clearInterval(timer);
    timer = 0;
    current = null;
    phaseStarted = 0;
    sweepStarted = 0;
    glintStarted = -1;
    if (!link) return;
    link.remove();
    link = null;
    stock.forEach((node) => document.head.appendChild(node));
    stock = [];
  }

  function onMotionPreferenceChange() {
    if (!link) return;
    if (reduced.matches) {
      if (timer) window.clearInterval(timer);
      timer = 0;
      glintStarted = -1;
      if (current) paint();
      else stop();
      return;
    }
    ensureTimer();
    paint();
  }

  if (reduced.addEventListener) reduced.addEventListener("change", onMotionPreferenceChange);
  else if (reduced.addListener) reduced.addListener(onMotionPreferenceChange);

  window.KiyoraTabIcon = {
    /* null clears busy progress and restores the stock icons once any glint ends;
     * otherwise {phase, pct} as for the header emblem */
    setProgress(progress) {
      if (!progress) {
        current = null;
        sweepStarted = 0;
        if (glintStarted >= 0) {
          paint();
          ensureTimer();
        } else {
          stop();
        }
        return;
      }
      const at = now();
      const phase = progress.phase;
      const pct = Math.max(0, Math.min(100, Number(progress.pct) || 0));
      const previous = current ? current.phase : null;
      if (!current) sweepStarted = at;
      if (phase === "fail") sweepStarted = 0;
      if (phase !== previous) {
        phaseStarted = at;
        if (previous === "fail" && phase !== "fail") sweepStarted = at;
      }
      current = { phase, pct };
      start();
      paint();
      ensureTimer();
    },
    /* one light band crosses the diamond after a job succeeds */
    glint() {
      if (reduced.matches) return;
      glintStarted = now();
      start();
      paint();
      ensureTimer();
    },
  };
})();
