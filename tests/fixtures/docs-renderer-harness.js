"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.resolve(process.argv[2]), "utf8");
const start = source.indexOf("function docsSlug");
const end = source.indexOf("function renderDocsPaths");
assert.ok(start > 0 && end > start, "docs renderer not found in app.js");
const escapeHtml = (text) =>
  String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const context = vm.createContext({ escapeHtml });
vm.runInContext(
  source.slice(source.indexOf("// The page being rendered"), end) +
    source.slice(start, source.indexOf("// The page being rendered")) +
    "\nthis.render = (text, base) => { docsBase = base; return renderDocsMarkdown(text); };",
  context,
);
const render = context.render;

// Escaped pipes stay inside their cell.
const table = render("| Cmd | What |\n|---|---|\n| `kiyora logs [ui\\|comfy]` | Show a log |", "README.md");
assert.equal((table.match(/<th>/g) || []).length, 2);
assert.equal((table.match(/<td>/g) || []).length, 2);
assert.ok(table.includes("[ui|comfy]"));

// Recipe compatibility notes stay outside the API reference table rows.
const apiDoc = fs.readFileSync(
  path.resolve(path.dirname(path.resolve(process.argv[2])), "..", "docs", "reference", "api.md"),
  "utf8",
);
const apiHtml = render(apiDoc, "docs/reference/api.md");
for (const row of [
  "<tr><td>GET</td><td><code>/api/sessions</code></td>",
  "<tr><td>PATCH</td><td><code>/api/sessions/{name}</code></td>",
  "<tr><td>DELETE</td><td><code>/api/sessions/{name}</code></td>",
  "<tr><td>POST</td><td><code>/api/sessions/{name}/stitch</code></td>",
  "<tr><td>POST</td><td><code>/api/stitch</code></td>",
]) {
  assert.ok(apiHtml.includes(row), `API reference row did not render as a table row: ${row}`);
}

// Relative guide links become in-panel links, resolved against the current page.
const fromReadme = render("[ops](docs/guides/operations.md#host)", "README.md");
assert.ok(fromReadme.includes('data-doc="docs/guides/operations.md" data-anchor="host"'));
const fromGuide = render("[api](../reference/api.md) [here](kira.md)", "docs/guides/mcp.md");
assert.ok(fromGuide.includes('data-doc="docs/reference/api.md"'));
assert.ok(fromGuide.includes('data-doc="docs/guides/kira.md"'));
const fromIndex = render("[ops](guides/operations.md)", "docs/README.md");
assert.ok(fromIndex.includes('data-doc="docs/guides/operations.md"'));

// Anything outside the shipped docs, or not Markdown, stays plain text.
for (const href of ["CONTRIBUTING.md", "../../outside.md", "docs/x.txt", "/etc/passwd.md"]) {
  const html = render(`[label](${href})`, "README.md");
  assert.ok(!html.includes("data-doc"), href);
  assert.ok(html.includes("label"));
}
assert.ok(render("[site](https://example.com/a.md)", "README.md").includes('target="_blank"'));

// Bold may wrap across source lines, and an indented line continues its list item.
assert.ok(render("so **every restart starts\na fresh session**. **Stop** calls", "README.md").includes("<strong>every restart starts a fresh session</strong>"));
const list = render("- first item\n  continues here with `code`\n- second", "README.md");
assert.equal((list.match(/<li>/g) || []).length, 2);
assert.ok(list.includes("first item continues here with <code>code</code>"));
assert.ok(!list.includes("</li><p>"));

// A slower response for an earlier selection never replaces the newer page.
const loadStart = source.indexOf("async function loadDocs");
const loadEnd = source.indexOf("async function openDocPage");
assert.ok(loadStart > 0 && loadEnd > loadStart, "loadDocs not found in app.js");
const pending = {};
const panel = { innerHTML: "" };
const loader = vm.createContext({
  docsBase: "README.md",
  docsRequest: 0,
  renderDocsMarkdown: (text) => text,
  renderDocsPaths: () => {},
  $: (selector) => (selector === "#docs-guide" ? panel : null),
  document: { getElementById: () => null },
  api: (url) => new Promise((resolve, reject) => { pending[url] = { resolve, reject }; }),
});
vm.runInContext(source.slice(loadStart, loadEnd) + "\nthis.loadDocs = loadDocs;", loader);
(async () => {
  const slow = loader.loadDocs("docs/guides/operations.md");
  const fast = loader.loadDocs("docs/guides/configuration.md");
  pending["/api/docs?doc=docs%2Fguides%2Fconfiguration.md"].resolve({ readme: "CONFIG" });
  await fast;
  pending["/api/docs?doc=docs%2Fguides%2Foperations.md"].resolve({ readme: "OPS" });
  await slow;
  assert.ok(panel.innerHTML.includes("CONFIG") && !panel.innerHTML.includes("OPS"));

  const failing = loader.loadDocs("docs/guides/kira.md");
  const latest = loader.loadDocs("docs/guides/mcp.md");
  pending["/api/docs?doc=docs%2Fguides%2Fmcp.md"].resolve({ readme: "MCP" });
  await latest;
  pending["/api/docs?doc=docs%2Fguides%2Fkira.md"].reject(new Error("late failure"));
  await failing;
  assert.ok(panel.innerHTML.includes("MCP"));
  console.log("docs renderer harness passed");
})().catch((error) => { console.error(error); process.exit(1); });
