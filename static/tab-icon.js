/* Browser-tab icon: pulses a glow around the Kiyora mark while the queue is
 * busy. Favicons cannot run CSS or SMIL animation reliably, so busy state swaps
 * pre-rendered SVG frames on a timer and restores the stock links when idle. */
(() => {
  "use strict";

  const FRAMES = 8;
  const INTERVAL_MS = 220;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let timer = 0;
  let step = 0;
  let stock = [];
  let link = null;

  const GRADIENTS = [
    ["top", 0, 20, 0, 85, "#67e8f9", "#5cdff2"],
    ["left", 0, 112, 0, 216, "#67e8f9", "#5cdff2"],
    ["bottom-left", 76, 220, 178, 270, "#5cdff2", "#4fd2e9"],
    ["topcap", 0, 56.9, 0, 137.4, "#67e8f9", "#4fd2e9"],
    ["stripe", 0, 114, 0, 150.4, "#4fd2e9", "#39bbd4"],
    ["leftdiamond", 0, 127.2, 0, 177.5, "#4fd2e9", "#1f89a2"],
    ["center", 0, 114.2, 0, 186.5, "#5cdff2", "#1f89a2"],
    ["ribbon", 0, 126.6, 0, 214, "#67e8f9", "#135a70"],
    ["bottomv", 0, 172, 0, 241.4, "#196c82", "#2494aa"],
  ];

  const SHAPES =
    '<path d="M 73.60 76.24 A 129.0 129.0 0 0 1 288.25 76.61 L 276.42 84.47 A 114.8 114.8 0 0 0 85.40 84.14 Z" fill="url(#m-top)"/>' +
    '<path d="M 72.00 217.31 A 129.0 129.0 0 0 1 57.14 111.25 L 74.59 116.44 A 110.8 110.8 0 0 0 87.35 207.53 Z" fill="url(#m-left)"/>' +
    '<path d="M 177.54 276.96 A 129.0 129.0 0 0 1 75.00 221.81 L 89.60 211.62 A 111.2 111.2 0 0 0 177.99 259.16 Z" fill="url(#m-bottom-left)"/>' +
    '<path d="M 307.47 123.61 A 129.0 129.0 0 0 1 184.18 276.96 L 183.74 260.16 A 112.2 112.2 0 0 0 290.98 126.78 Z" fill="#e7eef7"/>' +
    '<polygon points="180.8,56.9 227.9,110.3 204.2,136.5 180.8,111.7 157.4,137.4 133.6,110.3" fill="url(#m-topcap)"/>' +
    '<polygon points="130.2,114.0 155.1,141.9 149.5,150.4 123.7,123.6" fill="url(#m-stripe)"/>' +
    '<polygon points="119.4,127.2 144.4,155.0 125.7,177.5 101.3,148.8" fill="url(#m-leftdiamond)"/>' +
    '<polygon points="181.6,118.2 204.0,142.9 231.4,114.2 237.9,121.4 230.2,131.8 180.7,186.5 151.3,154.3" fill="url(#m-center)"/>' +
    '<polygon points="261.2,148.8 241.2,126.6 180.6,194.9 148.1,158.9 140.5,168.5 180.7,214.0 223.1,165.2 236.8,177.6" fill="url(#m-ribbon)"/>' +
    '<polygon points="223.6,172.0 232.5,181.8 180.6,241.4 129.0,182.5 137.3,173.3 180.6,222.3" fill="url(#m-bottomv)"/>';

  function markDefs() {
    return GRADIENTS.map(([id, x1, y1, x2, y2, from, to]) =>
      '<linearGradient id="m-' + id + '" gradientUnits="userSpaceOnUse" x1="' + x1 +
      '" y1="' + y1 + '" x2="' + x2 + '" y2="' + y2 + '">' +
      '<stop offset="0" stop-color="' + from + '"/><stop offset="1" stop-color="' + to + '"/>' +
      "</linearGradient>",
    ).join("");
  }

  const MARK_DEFS = markDefs();

  function frame(phase) {
    const wave = (1 - Math.cos(phase * Math.PI * 2)) / 2;
    const halo = (20 + wave * 12).toFixed(1);
    const glow = (0.22 + wave * 0.42).toFixed(2);
    const scale = (0.96 + wave * 0.05).toFixed(3);
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' +
      '<defs>' + MARK_DEFS +
      '<radialGradient id="g"><stop offset="0" stop-color="#6ee7b7" stop-opacity="' + glow + '"/>' +
      '<stop offset="1" stop-color="#67e8f9" stop-opacity="0"/></radialGradient></defs>' +
      '<rect width="64" height="64" rx="14" fill="#0a0e14"/>' +
      '<circle cx="32" cy="32" r="' + halo + '" fill="url(#g)"/>' +
      '<g transform="translate(32 32) scale(' + scale + ') translate(-32 -32)">' +
      '<g transform="translate(32 32) scale(0.192) translate(-140 -140)">' +
      '<g transform="translate(-40.8 -8.0)">' + SHAPES + "</g></g></g>" +
      "</svg>";
    return "data:image/svg+xml," + encodeURIComponent(svg);
  }

  const frames = Array.from({ length: FRAMES }, (_, index) => frame(index / FRAMES));

  function paint() {
    if (!link) return;
    // A fixed mid-glow frame when motion is reduced, so the tab still signals "busy".
    link.href = reduced.matches ? frames[Math.floor(FRAMES / 2)] : frames[step++ % FRAMES];
  }

  function start() {
    if (timer || link) return;
    stock = Array.from(document.querySelectorAll('link[rel~="icon"]'));
    link = document.createElement("link");
    link.rel = "icon";
    link.type = "image/svg+xml";
    stock.forEach((node) => node.remove());
    document.head.appendChild(link);
    paint();
    if (!reduced.matches) timer = window.setInterval(paint, INTERVAL_MS);
  }

  function stop() {
    if (timer) window.clearInterval(timer);
    timer = 0;
    step = 0;
    if (!link) return;
    link.remove();
    link = null;
    stock.forEach((node) => document.head.appendChild(node));
    stock = [];
  }

  window.KiyoraTabIcon = {
    setBusy(busy) {
      if (busy) start();
      else stop();
    },
  };
})();
