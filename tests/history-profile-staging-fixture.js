const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const warnStart = source.indexOf("function renderProfileWarnings(profile)");
const warnEnd = source.indexOf("\nfunction renderProfileFields", warnStart);
const warningsEl = {
  textContent: "",
  classList: { hidden: false, toggle(name, on) { if (name === "hidden") this.hidden = on; } },
};
const state = { uploads: [{ id: "staged", kind: "image" }] };
const renderProfileWarnings = new Function(
  "state",
  "$",
  `${source.slice(warnStart, warnEnd)}; return renderProfileWarnings;`,
)(state, (selector) => (selector === "#profile-warnings" ? warningsEl : null));
renderProfileWarnings({
  available: true,
  max_inputs: 0,
  requires_input: null,
});
assert(
  warningsEl.textContent.includes("stays staged but is not sent with this profile"),
  "text-only profile did not explain the staged reference",
);
assert(warningsEl.classList.hidden === false, "staged reference warning stayed hidden");

console.log("Staged reference fixture: PASS");
