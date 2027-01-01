const fs = require("fs");
const path = require("path");

const source = fs.readFileSync(path.join(__dirname, "..", "static", "studio.js"), "utf8");

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

const paramStart = source.indexOf("function collectStudioParams(item, profile)");
const paramEnd = source.indexOf("\nfunction studioReferenceCandidates", paramStart);
const collectStudioParams = new Function(
  "$",
  `${source.slice(paramStart, paramEnd)}; return collectStudioParams;`,
)((selector) => {
  if (selector !== "#studio-item-params") return null;
  return {
    querySelectorAll(query) {
      if (query === "[data-param]") {
        return [
          { dataset: { param: "steps" }, type: "number", value: "22" },
          { dataset: { param: "cfg" }, type: "number", value: "" },
        ];
      }
      if (query === "[data-preset]") {
        return [
          { dataset: { preset: "quality" }, value: "standard" },
          { dataset: { preset: "aspect" }, value: "1:1" },
        ];
      }
      return [];
    },
  };
});

const profile = { fields: [{ key: "steps" }, { key: "cfg" }] };
const item = {
  params: {
    steps: 99,
    cfg: 7,
    negative: "blurry",
    prompt_suffix: "soft window light",
    style: "anime {prompt}",
    style_negative: "photo",
    loras: [{ id: "style-a", weight: 0.8 }],
    lora_mode: "manual",
    presets: { quality: "standard", aspect: "1:1" },
    seed: 7,
    region: { shape: "rect", x: 0.1, y: 0.1, w: 0.4, h: 0.4, source: "upload:src" },
    palette: { preset: "neon", include: ["#FF2E88"], avoid: [], strength: 35, apply: "both" },
    stale_profile_key: "old",
  },
};
const collected = collectStudioParams(item, profile);
assert(collected.steps === 22, "profile param input was not collected");
assert(!("cfg" in collected), "blank profile param should be removed");
assert(!("stale_profile_key" in collected), "foreign profile key was not dropped");
assert(collected.negative === "blurry", "recipe negative was dropped");
assert(collected.prompt_suffix === "soft window light", "legacy recipe prompt suffix was dropped");
assert(collected.style === "anime {prompt}", "recipe style was dropped");
assert(collected.style_negative === "photo", "recipe style negative was dropped");
assert(Array.isArray(collected.loras) && collected.loras[0].id === "style-a", "recipe LoRAs were dropped");
assert(collected.lora_mode === "manual", "recipe LoRA mode was dropped");
assert(collected.seed === 7, "seed was dropped");
assert(collected.region && collected.region.source === "upload:src", "region was dropped");
assert(collected.palette && collected.palette.preset === "neon", "palette was dropped");
assert(collected.presets.quality === "standard" && collected.presets.aspect === "1:1", "presets were not collected");

const funcsStart = source.indexOf("function studioItemProfileChoice(item)");
const funcsEnd = source.indexOf("\nasync function acceptStudioTake", funcsStart);
const calls = [];
const fields = {
  "#studio-item-prompt": "the dock",
  "#studio-item-label": "Dock",
  "#studio-item-profile": "sdxl_fast",
};
const STUDIO = { project: { id: "project-1" }, itemProfiles: {} };
const state = { profiles: [{ id: "sdxl_fast", fields: [] }] };
const loadStudioControls = new Function(
  "$",
  "STUDIO",
  "state",
  "api",
  "collectStudioParams",
  "collectStudioReferences",
  "collectStudioCast",
  "studioProfile",
  "toast",
  "refreshStudioProject",
  `${source.slice(funcsStart, funcsEnd)}
   return { studioItemProfileChoice, saveStudioItem, generateStudioItem };`,
);
const controls = loadStudioControls(
  (selector) => (selector in fields ? { value: fields[selector] } : null),
  STUDIO,
  state,
  async (url, options = {}) => {
    calls.push({ url, body: options.json || null });
    return {};
  },
  () => ({ params: "collected" }),
  () => null,
  () => null,
  (id) => ({ id, fields: [] }),
  () => {},
  async () => {},
);

const itemRecord = { id: "item-1", prompt: "the dock", label: "Dock", params: {} };

(async () => {
  await controls.saveStudioItem(itemRecord);
  assert(calls.length === 1, "save did not call the API once");
  assert(!("profile" in calls[0].body), "unchanged default profile was stored as an override");
  assert(calls[0].body.params.params === "collected", "save did not collect params");

  calls.length = 0;
  STUDIO.itemProfiles["item-1"] = "sdxl_fast";
  await controls.saveStudioItem(itemRecord);
  assert(calls[0].body.profile === "sdxl_fast", "deliberate profile choice was not sent");
  assert(!("item-1" in STUDIO.itemProfiles), "deliberate choice should clear after save");

  calls.length = 0;
  STUDIO.itemProfiles["item-1"] = "sdxl_fast";
  await controls.generateStudioItem(itemRecord);
  assert(calls.length === 2, "generate did not save then queue");
  assert(calls[0].body.profile === "sdxl_fast", "generate save did not carry deliberate profile");
  assert(calls[1].body.profile === "sdxl_fast", "generate request did not carry deliberate profile");
  assert(calls[1].url.endsWith("/items/item-1/generate"), "generate posted to the wrong route");

  calls.length = 0;
  await controls.generateStudioItem(itemRecord);
  assert(!("profile" in calls[0].body), "generate save sent the inspector default");
  assert(!("profile" in calls[1].body), "generate request sent the inspector default");

  console.log("Studio recipe params and profile choice fixture: PASS");
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
