# Interface details

The full behaviour of the Create view, result viewer, history, compare and metrics. The README has the overview.


**Header**

- **Command bar (⌘K / Ctrl+K)** — search, run a command or ask Kira. It shrinks
  between the brand and the right-hand controls as the window narrows, so it never
  overlaps the Create / Studio switch.
- **Create / Studio** — switches between the prompt workspace and the project
  workspace.
- **Status pill** — Ready, Starting, Partial, Offline or Error for the active local
  engine (ComfyUI or stable-diffusion.cpp) and the LLM; Generating while the queue
  is busy. Start and stop services in **Settings → Services**.
- **Kira** — opens the assistant panel. **Theme** switches Tide (dark) and Mist (light).
- **Docs** — the README rendered in-app, plus a **Paths** tab with runtime folders and service endpoints.
- **Paid** — there is no scope switch. Paid profiles sit under the Local ones in the
  profile picker with a gold coin chip, and Generate shows the estimate. Paid stays
  disabled until a remote backend is configured and Kiyora restarted.
- **Settings** — the global power toggle, free-memory and restart-Kiyora actions, live GPU/VRAM/RAM usage, the Custom models onboarding card and Model Manager, the assistant provider and studio notes, notifications, paid budget with backend health, recent ledger and confirm-to-spend (Paid scope), and the adult/NSFW policy.
- **Settings → Models → Local engine** — shows ComfyUI and stable-diffusion.cpp cards with accessible hover/focus tooltips, verdicts, detected values, reasons, requirement rows, override acknowledgments and the no-default warning when detection is unreliable or neither qualifies. **Point to an existing install** offers a path field and **Check path**; **Use checked path** saves the confirmed choice. See [local-engines.md](../reference/local-engines.md).
- **Settings → Models → Custom models** — shows the resolved models root, active-engine-reported folders with authority badges, warnings, missing profile requirements and a bounded read-only inventory. **Copy path**, **Open folder**, **Reload profiles**, **Read model guide** and **Review workflow import** work without a terminal, and failed operations offer **Ask Kira**. See [custom-models.md](custom-models.md).
- **Ask Kira handoff** — Ask Kira buttons prefill the chat input with context (never auto-send), and `/?chat=1&ask=<text>` opens Kira with the text prefilled while keeping other deep-link parameters.

**Create panel**

- **Profile** — what kind of job to run on the active local engine. Grouped
  **Image / Edit / Video / Utility**. Profiles without a
  `stable_diffusion_cpp.json` sidecar stay on ComfyUI and show a requires-ComfyUI
  explanation when stable-diffusion.cpp is active. If the selected profile's
  models are missing, the composer shows a structured **Missing models** warning
  with the exact engine-specific filenames and **Copy required filenames**,
  **Open models folder**, **Reload profiles** and **Ask Kira** actions. See
  [custom-models.md](custom-models.md) and
  [local-engines.md](../reference/local-engines.md).
- **Prompt / Negative** — the description and exclusions.
- **Enhance prompt** — rewrites a short prompt with the assistant provider chosen in Settings → Assistant → Provider (local Qwen by default), the same one Chat uses.
- **Drop zone** — image or video input for edit/animate profiles. It is hidden
  when the selected profile does not use an input. Attaching a reference from
  **Use as input** or the gallery never changes the selected profile: a
  compatible profile receives the reference normally, while an incompatible or
  text-only profile keeps its selection and stages the file with a prompt to
  choose a compatible profile.
- **Presets** — quality/effort, aspect, creativity (per profile).
- **Advanced** — raw steps, CFG, width, height, seed, LoRA mode/weights. Model
  filenames sit behind a **Weights · Default / Custom** switch: Default sends no
  overrides, Custom reveals the editable paths.
- **Recipes** — a compact tray above Prompt for saved configurations
  (Starter prompt, Style and Style negative included); apply, save, import or
  manage from the item's icon menu without leaving Create. Recipe rows show
  `ref: N` when references are saved; the active recipe chip shows its Style
  preview, and the Starter prompt appears as an editable field in the recipe
  form and view, not in the recipe row label. The prompt box holds only the
  user's text; the server composes the active Style when generating. Applying a recipe restores usable references in saved
  order and marks missing or unavailable slots **Needs replacement** with their
  Ref name. Each **Replace** button fills that Ref slot, and delayed uploads are
  ignored after a recipe change, profile change or profile reload.
- **Generate** — queues the job. `Ctrl/Cmd+Enter` works too. A reference staged
  while a text-only profile is selected stays visible in the Reference card with
  its remove button so it can be dropped or used after picking a compatible
  profile.

**Result panel**

Live progress, the output, and actions. The header keeps **Download**,
**Favorite**, **Open in folder**, **Delete** and **Re-run** as icons beside the
left/right result arrows. **Favorite** toggles a gold star for the whole result
job and matches the same control in the Outputs gallery. The left arrow walks
toward the latest result and the right arrow toward past results; while the
Result view is active (clicked or focused), **Left** and **Right** arrow keys
follow the same order. The arrows walk every saved result, independent
of the History tab's current page and page size. The output itself has the same zoom controls
as Compare (− / percentage / +, 25% to 500%): click and drag a zoomed image or
video to pan, and reset returns to 100% with pan cleared. On a zoomed video the
native control strip still takes clicks. **Use as input**, **Upscale ×2**, **Save as recipe** (or
**Update recipe** when the result was generated with a selected recipe),
compare and **Stop** (running) or **Remove from queue** (queued) sit centered
under the media. **Stop** interrupts the running ComfyUI prompt so the render
ends, then confirms cleanup; targeted interrupts need ComfyUI 0.3.57 or newer,
and older renderers fall back to leaving shared execution running. A selected recipe's name appears beside the Result
heading and in Details. Finished jobs get a folded **Revise** section.

While a job runs, a live **GPU / VRAM / RAM** line sits under the progress bar.
After the sampler finishes, the bar switches to **decoding / finalizing** and
shows how long the decode has been running. If that phase passes five minutes,
an amber warning appears with a **Stop job** button — VAE decode has no progress
events of its own, so this is the only reliable signal that it is unusually
slow. The status bar across the bottom of Create shows **GPU**, **VRAM** and **RAM** meters.
A meter that is nearly full (VRAM or RAM at 90%), or a GPU that is at 100% or
80 °C, turns amber with a warning icon that says why. On a machine without an
NVIDIA GPU the bar shows **GPU not available**; on macOS it shows RAM.

**Remove BG** is now a **Remove BG** profile. **Upscale ×4** is
available in the **Upscale** profile; the Results pane keeps the
faster ×2 shortcut.

Below the actions, **Details** shows exactly what produced the selected
result: the full prompt with an icon **Copy** button inside its box, the
negative prompt with its own copy icon, profile, presets, size, steps,
CFG/guidance, seed, frames, LoRAs with weights, session, backend, source and
duration. **Re-use** loads that profile, prompt and settings into the Create
pane in one click. This works for any job opened from History, not just the
latest one.

Downloads use a readable name: `kiyora_<vX.Y>_<model>_<title>_<YYYYMMDD>_<HHMMSS>.<ext>`
(for example `kiyora_v1.0_flux3_lone-lighthouse-dusk_20261212_183500.png`; the
model tag comes from the profile, see `MODEL_SHORT` in `app/naming.py`). Multiple
outputs get `_01`, `_02`, … before the extension. Rerun/revised jobs carry that
marker in the filename too (for example `kiyora_v1.0_flux3_rerun-…`).

The folded **Revise** section has two paths:

- **Re-run** in the header adds the text to the prompt and generates a fresh result.
- **Submit** uses the current output as **Ref 1** and applies the text to it
  (image → `flux3_edit` by default, video → `vace_edit`; Paid video results
  default to `vace_edit_paid`). Pick another edit
  profile in **Revise with**; add extra references with **Add reference** (up to
  the profile cap). **Compare when done** opens the A/B view against the original
  on success. **Submit** stays disabled until you type a change.

Leave the change empty to re-run the exact same prompt.

**History** — **Select** turns each row into a checkbox for batch work:
**Download** zips the selected outputs under their download names
(`POST /api/jobs/archive`), **Compare** opens two selected images in the A/B
view, and **Delete** removes the selection (running jobs are skipped). A taller
list of 12 jobs per page with thumbnails and a short
AI-generated title (hover for the full prompt). **Newer** / **Older** move
between pages. Re-runs and revisions are marked in the title: **Rerun · …**,
**Revised · …**, **Revised image · …** or **Revised video · …**. Click a job to
load it into Result with its prompt and settings. Each row's action icons
download the result, add an image to the A/B comparison, or remove a queued job,
stop a running one, or delete a finished result (and its output files); deleting
the result currently open advances to the next available one. A queued row's
trash icon deletes the queued job from the queue entirely. With focus in the
History pane, **Up** and **Down** arrows browse to the next newer or older result
and move focus with the selected row. **See all** opens a browser gallery of
every output, with thumbnails and a filter box. Clicking a thumbnail reopens that
job in the Result pane; extra file chips open inline. Each card has download,
open-folder, reference, organize and delete icon actions in a footer at the
bottom of each card, below its details. A star inline with the card title
favorites the result. The **All** and **Favorites** tabs filter the gallery;
Favorites shows favorited outputs and respects **Show trash**. The selection bar
can also favorite or unfavorite the selected results.

**Compare** — hover any result image and click **Compare**, or use the ⇄ button
on a history row, to fill slots A and B. The modal switches between an overlay
with a draggable divider, side by side, and a difference blend, and lists the
prompt, seed, size, LoRA and duration rows that differ. **Compare with
reference** opens the same view against the image the job was built from.
Zoom in and out with the − / + icon CTAs (25% to 500%; the percentage resets
both zoom and pan), or click and drag an image zoomed above 100% to move it
within the frame. The divider still takes precedence in overlay mode.

**Metrics** — sits above Result with a clickable last-run chip (outcome and age,
or live progress while running; failures open their error log), four basics
(today's count plus success rate, average duration, queue, and P95 — Local only;
the Paid scope swaps P95 for the settled spend), live GPU/VRAM/RAM meters
and **Free memory**. Click the
**Metrics** heading to open `/metrics` for the full breakdown: success rate,
volume, per-profile success and duration, the last seven days, and recent jobs.

**Assistant** — guide/admin chat with optional screen capture. The model selector
lists OpenCode's currently available models; add providers in OpenCode with
`opencode auth login` or `/connect`. Press `Enter` to send, `Shift+Enter` for a
newline.
