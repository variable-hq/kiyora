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

console.log("docs renderer harness passed");
