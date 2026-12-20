# Kiyora V1 qualification runbook

This runbook is the operator checklist for private V1 qualification. The
organization's final Apache-2.0 notice is a publication requirement, not a test
prerequisite. This runbook does not authorize a push, tag, `main` merge, or
publication.

## 1. Candidate and evidence rules

### 1.1 Required candidate inputs

The live run must use one exact, reviewed clean-history candidate. Do not
continue with placeholders for technical inputs:

| Value | Required source |
|---|---|
| `CANDIDATE_COMMIT` | Reviewed clean-history candidate commit |
| `CANDIDATE_TREE` | `git rev-parse "$CANDIDATE_COMMIT^{tree}"` |
| `CORE_VERSION` | `kiyora` package version from that commit |
| `CANDIDATE_ROOT` | Absolute clean candidate checkout |
| `APPROVED_COMMIT`, `APPROVED_TREE` | Reviewed candidate pins |
| `PYTHON` | Absolute independent evidence Python with Pillow |
| `SYSTEM_PY` | Absolute Python 3.12 for isolated venv creation |
| `BUILD_PY` | Absolute Python with preinstalled `build` and `hatchling`, only if preparing the package pair |
| `WHEELHOUSE` | Offline/local dependency wheelhouse for exact installs |
| `WHEEL_FILE` | Wheel built from that commit |
| `WHEEL_SHA256` | SHA-256 of that exact wheel |
| `SDIST_FILE` | sdist built from that commit |
| `SDIST_SHA256` | SHA-256 of that exact sdist |
| `APPROVED_WHEEL_SHA256` | Independently reviewed wheel hash |
| `APPROVED_SDIST_SHA256` | Independently reviewed sdist hash |
| `OVERLAY_COMMIT` | Owner-approved private overlay revision |
| `OVERLAY_TREE` | Private overlay `git rev-parse HEAD^{tree}` |
| `OVERLAY_CONTENT_SHA256` | Hash of the private overlay content manifest below |
| `APPROVED_OVERLAY_COMMIT` | Independently approved overlay commit |
| `APPROVED_OVERLAY_TREE` | Independently approved overlay tree |
| `APPROVED_OVERLAY_CONTENT_SHA256` | Independently approved overlay content hash |

Use the reviewed candidate commit/tree and artifact hashes supplied for this
run, not the integration branch HEAD or any earlier preparation commit. Bind
the clean-wheel, overlay, and live evidence to those exact pins. If the
publication tree or artifacts later change, audit the final versions and
rerun affected checks; do not report the private-run hashes as final ones.

### 1.2 External roots and sanitized evidence

The candidate checkout is read-only evidence input. Create two fresh roots
outside the checkout: private raw/scratch evidence and a separately reviewed
share root. The raw root may retain private operator-only paths for diagnosis,
but it is never copied or attached. The share root contains only explicitly
approved, redacted regular files.

Set these identities from the reviewer/owner record, not from `HEAD`:

<!-- literal-snippet: root-gate -->
```bash
set -euo pipefail
umask 077

export CANDIDATE_ROOT="${CANDIDATE_ROOT:?reviewed candidate worktree is required}"
export APPROVED_COMMIT="${APPROVED_COMMIT:?reviewed commit is required}"
export APPROVED_TREE="${APPROVED_TREE:?reviewed tree is required}"
export QUAL_RAW="${QUAL_RAW:-$(mktemp -d "${TMPDIR:-/tmp}/kiyora-v1-raw.XXXXXX")}"
export QUAL_SHARE="${QUAL_SHARE:-$(mktemp -d "${TMPDIR:-/tmp}/kiyora-v1-share.XXXXXX")}"

"${PYTHON:?candidate-independent Python is required}" - \
  "$CANDIDATE_ROOT" "$QUAL_RAW" "$QUAL_SHARE" <<'PY'
from __future__ import annotations
from pathlib import Path
import sys

candidate_input, raw_input, share_input = map(Path, sys.argv[1:4])
for label, original in (
    ("candidate", candidate_input),
    ("raw", raw_input),
    ("share", share_input),
):
    if original.is_symlink():
        raise SystemExit(f"{label} root may not be a symlink")

candidate = candidate_input.resolve(strict=True)
raw = raw_input.resolve(strict=True)
share = share_input.resolve(strict=True)
if raw == candidate or candidate in raw.parents or raw in candidate.parents:
    raise SystemExit("raw qualification root may not overlap the checkout")
if share == candidate or candidate in share.parents or share in candidate.parents:
    raise SystemExit("share qualification root may not overlap the checkout")
if raw == share or raw in share.parents or share in raw.parents:
    raise SystemExit("raw and share roots must be disjoint")
for path in (raw, share):
    if not path.is_dir():
        raise SystemExit("qualification roots must be real directories")
    if any(path.iterdir()):
        raise SystemExit("qualification roots must be freshly empty")
PY

mkdir -p "$QUAL_RAW"/{artifacts,logs,checks,records,shots,lanes}
mkdir -p "$QUAL_SHARE"/{checks,records,shots}
```

Before recording anything, assert the independently approved identity and a
clean candidate:

<!-- literal-snippet: identity-gate -->
```bash
set -euo pipefail
git -C "$CANDIDATE_ROOT" status --porcelain \
  > "$QUAL_RAW/checks/source-status.txt"
test ! -s "$QUAL_RAW/checks/source-status.txt"
ACTUAL_COMMIT="$(git -C "$CANDIDATE_ROOT" rev-parse HEAD)"
ACTUAL_TREE="$(git -C "$CANDIDATE_ROOT" rev-parse 'HEAD^{tree}')"
test "$ACTUAL_COMMIT" = "$APPROVED_COMMIT"
test "$ACTUAL_TREE" = "$APPROVED_TREE"

cat > "$QUAL_SHARE/records/candidate.txt" <<EOF
CANDIDATE_COMMIT=$APPROVED_COMMIT
CANDIDATE_TREE=$APPROVED_TREE
EOF
```

Never derive the approved identity from `HEAD`. **Stop immediately** if either
assertion differs.

Record commands without enabling shell tracing. Do not run `env`, dump
`kiyora.toml`, print the private overlay, or copy full application state.
Redirect raw output only into `$QUAL_RAW`. After manual review, promote one
explicit redacted file at a time. Do not use `cp -a "$QUAL_RAW" "$QUAL_SHARE"`.

Before hashing the share root, reject all links, devices, FIFOs, sockets, and
subdirectories not in the explicit `checks/records/shots` set:

<!-- literal-snippet: share-sanitizer -->
```bash
"$PYTHON" - "$QUAL_SHARE" <<'PY'
from __future__ import annotations
import hashlib
import json
import stat
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
allowed_roots = {"checks", "records", "shots"}
rows = []
for path in sorted(root.rglob("*")):
    relative = path.relative_to(root)
    if path.is_dir() and not path.is_symlink():
        if relative.parts and relative.parts[0] not in allowed_roots:
            raise SystemExit(f"unexpected share directory: {relative}")
        continue
    mode = path.lstat().st_mode
    if path.is_symlink() or not stat.S_ISREG(mode):
        raise SystemExit(f"non-regular share entry: {relative}")
    if not relative.parts or relative.parts[0] not in allowed_roots:
        raise SystemExit(f"unexpected share file: {relative}")
    rows.append({
        "path": relative.as_posix(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
    })
(root / "records" / "evidence-sha256.json").write_text(
    json.dumps(rows, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
PY
```

The overlay path, overlay per-file manifest, raw `doctor --overlay`, commands
containing credentials, and raw logs remain only
in `$QUAL_RAW`. Promote only a reviewed redaction plus the public candidate
identity.

### 1.3 Status vocabulary

Every row in the final report must be exactly one of:

- `PASS`: command/observation completed against the declared candidate and
  matches the expected result.
- `FAIL`: command exited incorrectly, output differed, data changed
  unexpectedly, or a stop condition fired.
- `UNRUN`: not attempted because the candidate, host, overlay, credentials,
  service, browser, or hardware prerequisite was absent.

Do not report the offline synthetic result as a live pass.

## 2. Offline preparation (no service or GPU)

This phase is executable now on the exact qualification candidate. It does not
start the UI, a renderer, an LLM, a browser, or use the network.

### 2.1 Command and syntax checks

From the clean candidate checkout:

```bash
.venv/bin/python -m app.cli --help > "$QUAL_RAW/checks/cli-help.txt"
.venv/bin/python -m app.cli setup --help > "$QUAL_RAW/checks/setup-help.txt"
.venv/bin/python -m app.cli models --help > "$QUAL_RAW/checks/models-help.txt"
.venv/bin/ruff check .
node --check static/app.js
node --check static/studio.js
```

Expected:

- exit zero;
- help lists `start`, `up`, `status`, `doctor`, `setup`, `models`, `ask`,
  `stop`, `restart`, `free`, and `logs`;
- `setup` lists `--plan`, `--yes`, `--json`, `--variant`, and
  `--override-exceeds-specs`;
- `models` lists `install`, `verify`, and `repair`.

Run the pure/synthetic contract suites:

```bash
.venv/bin/pytest -q \
  tests/test_config_t003.py \
  tests/test_overlays.py \
  tests/test_t018_frontend.py \
  tests/test_t004_frontend.py \
  tests/test_t006_studio_frontend.py \
  --deselect=tests/test_overlays.py::test_installed_wheel_doctor_validates_external_overlay
```

Expected: all selected tests pass. The explicitly deselected wheel-install test
can resolve package dependencies and belongs in final candidate clean-install
qualification, not this no-network preparation step. The remaining checks cover
the current executable overlay, keyboard/focus fixtures, T018 browser
callers, and token contrast. They are synthetic evidence only.

If a full-suite policy is required by Sol, use the project-wide command:

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Any environment-only optional dependency failure must be compared with the
reviewed base before it is classified as unrelated. Never mark a failing test
`PASS`.

### 2.2 Build and identify exact package artifacts

If you have the reviewed wheel and sdist, set `DIST` to the absolute directory
containing that pair and skip the build command. Verify the supplied hashes
below; do not rebuild the packages independently on each host.

To prepare a new pair for review, use an environment that already has the build
backend installed. `--no-isolation` keeps this command from downloading build
dependencies. `BUILD_PY` must be an operator-approved absolute interpreter
with `build` and `hatchling`.

```bash
export BUILD_PY="${BUILD_PY:?absolute preprovisioned build Python is required}"
export DIST="$QUAL_RAW/artifacts/dist"
test ! -e "$DIST"
test ! -L "$DIST"
mkdir -p "$DIST"
cd "$CANDIDATE_ROOT"
"$BUILD_PY" -m build \
  --no-isolation \
  --sdist \
  --wheel \
  --outdir "$DIST"
```

For either path, verify the exact package pair against its reviewed hashes:

```bash
test -d "${DIST:?directory containing the reviewed package pair is required}"
WHEELS=("$DIST"/*.whl)
SDISTS=("$DIST"/*.tar.gz)
test "${#WHEELS[@]}" -eq 1
test "${#SDISTS[@]}" -eq 1
test -f "${WHEELS[0]}"
test ! -L "${WHEELS[0]}"
test -f "${SDISTS[0]}"
test ! -L "${SDISTS[0]}"
export WHEEL_FILE="${WHEELS[0]}"
export SDIST_FILE="${SDISTS[0]}"

"$PYTHON" - \
  "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" \
  "$SDIST_FILE" "$APPROVED_SDIST_SHA256" \
  "$QUAL_RAW/records/artifacts.json" <<'PY'
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys

wheel, wheel_expected, sdist, sdist_expected, output = sys.argv[1:]
rows = []
for path_text, expected, kind in (
    (wheel, wheel_expected, "wheel"),
    (sdist, sdist_expected, "sdist"),
):
    path = Path(path_text)
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise SystemExit(f"{kind} hash differs from the reviewed value")
    rows.append({
        "kind": kind,
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": actual,
    })
Path(output).write_text(
    json.dumps(rows, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
PY
```

Install only the already-hashed wheel with dependencies disabled into an
external tooling venv, then use the installed candidate's landed
`release_preflight`:

<!-- literal-snippet: installed-preflight -->
```bash
export RELEASE_TOOLS="$QUAL_RAW/lanes/release-preflight"
test ! -e "$RELEASE_TOOLS"
test ! -L "$RELEASE_TOOLS"
mkdir -p "$RELEASE_TOOLS"
"$SYSTEM_PY" -m venv "$RELEASE_TOOLS/venv"
"$RELEASE_TOOLS/venv/bin/python" -m pip install --no-index --no-deps \
  "$WHEEL_FILE"

cd "$RELEASE_TOOLS"
"$RELEASE_TOOLS/venv/bin/python" -I -c \
  'import app, pathlib; print(pathlib.Path(app.__file__).resolve())' \
  > "$QUAL_RAW/records/release-preflight-module.txt"
"$PYTHON" - \
  "$QUAL_RAW/records/release-preflight-module.txt" \
  "$RELEASE_TOOLS/venv" \
  "$CANDIDATE_ROOT" <<'PY'
from pathlib import Path
import sys

module = Path(Path(sys.argv[1]).read_text().strip()).resolve()
venv = Path(sys.argv[2]).resolve()
candidate = Path(sys.argv[3]).resolve()
assert venv in module.parents
assert candidate not in module.parents
assert "site-packages" in module.parts
PY

"$RELEASE_TOOLS/venv/bin/python" -I -m app.release_preflight \
  --root "$CANDIDATE_ROOT" \
  --wheel "$WHEEL_FILE" \
  --sdist "$SDIST_FILE" \
  --history-ref "$APPROVED_COMMIT" \
  > "$QUAL_RAW/records/release-preflight.json"

"$PYTHON" - "$QUAL_RAW/records/release-preflight.json" <<'PY'
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
assert report["ok"] is True
assert report["qualified"] is True
assert report["evidence"]["wheel_files"] is not None
assert report["evidence"]["sdist_files"] is not None
assert not report["blockers"]
PY
```

`release_preflight` is the archive/history authority. Do not replace it with a
custom ZIP/tar name check: malformed ZIPs, truncated tar files, symlink
entries, duplicate surfaces, missing metadata, and history mismatches are
blockers it already reports. **Stop on every nonzero exit**; do not pipe the
report through a command that can mask that status.

Synthetic negative controls on the exact candidate:

```bash
EMPTY="$QUAL_RAW/checks/malformed.whl"
: > "$EMPTY"
set +e
"$RELEASE_TOOLS/venv/bin/python" -I -m app.release_preflight \
  --root "$CANDIDATE_ROOT" \
  --wheel "$EMPTY" \
  --sdist "$SDIST_FILE" \
  --history-ref "$APPROVED_COMMIT" \
  > "$QUAL_RAW/checks/malformed-wheel.json"
BAD_WHEEL_STATUS=$?
set -e
test "$BAD_WHEEL_STATUS" -ne 0
"$PYTHON" - "$QUAL_RAW/checks/malformed-wheel.json" <<'PY'
import json
from pathlib import Path
import sys
report = json.loads(Path(sys.argv[1]).read_text())
assert report["qualified"] is False
assert report["ok"] is False or report["blockers"]
PY
```

Expected:

- exactly one real wheel and one real sdist;
- both hashes match the independently approved values at point of use;
- release preflight exits zero and reports `qualified: true`;
- the malformed-wheel negative exits nonzero and is never qualified;
- T019's clean-history and sample-exclusion checks cover the candidate tree
  and both artifacts. The published licence notice is not needed here.

Do not substitute the T018 artifact hashes for the final candidate.

### 2.3 Confirm blockers before live qualification

The full live matrix needs the following inputs. The first three apply to
every lane:

1. exact reviewed clean-history candidate commit and tree;
2. wheel and sdist SHA-256 values from that candidate;
3. T019 clean-history and sample-exclusion evidence;
4. owner-selected private overlay commit/tree and local path;
5. a permitted, pinned local Qwen/OpenAI-compatible endpoint command and model;
6. available WSL2 RTX 4060 8 GB host;
7. separate native macOS host;
8. actual browser host and, if required, assistive technology owner;
9. sanitized disposable legacy state snapshot;
10. isolated external ComfyUI endpoint for the external-runtime test.

Run a lane once its own inputs and prerequisites are present. Mark dependent
rows `UNRUN`, not `PASS`, while a blocker remains; the full matrix is not
complete until all required lanes have evidence.

## 3. Candidate-pinned clean install and no-runtime boot

Run on a fresh local OS account or a containerized account with isolated XDG
roots. No checkout, personal scripts, nginx, renderer, or LLM may be used.

```bash
export SYSTEM_PY="${SYSTEM_PY:?absolute Python 3.12 interpreter is required}"
export WHEELHOUSE="${WHEELHOUSE:?offline dependency wheelhouse is required}"
export RUNTIME="$QUAL_RAW/lanes/clean-no-runtime"
test ! -e "$RUNTIME"
test ! -L "$RUNTIME"
export HOME="$RUNTIME/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export KIYORA_CONFIG="$XDG_CONFIG_HOME/kiyora/kiyora.toml"
export KIYORA_NO_BROWSER=1
unset KIYORA_COMFY_COMMAND KIYORA_LLM_COMMAND KIYORA_OVERLAYS
mkdir -p "$HOME" "$RUNTIME/cwd"
if test -L "$HOME"; then
  exit 1
fi
test -z "$(find "$HOME" -mindepth 1 -maxdepth 1 -print -quit)"

"$SYSTEM_PY" -m venv "$RUNTIME/venv"
export LANE_PY="$RUNTIME/venv/bin/python"
export LANE_CLI="$RUNTIME/venv/bin/kiyora"
export ACTIVE_CLI="$LANE_CLI"

"$PYTHON" - "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
from pathlib import Path
import sys
path = Path(sys.argv[1])
if hashlib.sha256(path.read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("wheel hash changed before clean install")
PY

"$LANE_PY" -m pip install --no-index \
  --find-links "$WHEELHOUSE" "$WHEEL_FILE" \
  > "$QUAL_RAW/logs/clean-install.txt" 2>&1

export CLEAN_PORT=17860
"$LANE_PY" - "$CLEAN_PORT" <<'PY'
import socket
import sys
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f"qualification port is not free: {exc}")
PY

cd "$RUNTIME/cwd"
"$LANE_CLI" doctor > "$QUAL_RAW/records/clean-doctor.json"
"$LANE_CLI" start --no-browser -p "$CLEAN_PORT" --json \
  > "$QUAL_RAW/records/no-runtime-start.json"

cleanup_clean_lane() {
  local original=$?
  local stop_status=0
  trap - EXIT
  "$LANE_CLI" stop --force > "$QUAL_RAW/logs/clean-stop.txt" 2>&1 \
    || stop_status=$?
  if (( original == 0 && stop_status != 0 )); then
    return "$stop_status"
  fi
  return "$original"
}
trap cleanup_clean_lane EXIT

"$LANE_PY" - > "$QUAL_RAW/checks/no-runtime-http.txt" <<'PY'
import json
import urllib.request
import os

base = f"http://127.0.0.1:{os.environ['CLEAN_PORT']}"
payloads = {}
for path in ("/", "/api/health", "/api/modes", "/api/profiles?mode=local"):
    with urllib.request.urlopen(base + path, timeout=10) as response:
        body = response.read()
        print(path, response.status, len(body))
        if response.status != 200:
            raise SystemExit(f"{path} returned {response.status}")
        if path != "/":
            payloads[path] = json.loads(body)
health = payloads["/api/health"]
assert health["app"] == "Kiyora"
assert health["stack"]["ready"] is False
assert health["comfy"]["ok"] is False
assert health["llm"]["ok"] is False
assert payloads["/api/modes"]["local"] is True
PY
```

Before ending this lane, run `trap - EXIT` and `"$LANE_CLI" stop --force`;
capture its exit code. Do not mark the lane clean if stop fails.

Do not remove or broaden this lane root with a recursive command. The lane is
fresh, owner-only, and retained for incident review. Only exact recorded logs
should be promoted into the share root after sanitization.

Expected:

- install reads the exact wheel only, outside the source checkout;
- `doctor` exits zero and reports `assets_present: true`;
- reported `assets_dir` is inside the installed `site-packages`, never the
  checkout;
- `/` and `/api/health` return 200;
- absent ComfyUI/LLM is reported as unavailable/stopped/partial, not a crash;
- no runtime command is invented or started;
- the exact installed `LANE_CLI stop --force` is the only cleanup needed for the
  UI, and its failure is a failed lane.

Capture `pip freeze` only in the local evidence if dependency versions are
required; redact index URLs and credential-bearing arguments.

For every later lane that starts the UI, define and install this trap
immediately after setting `ACTIVE_CLI` and `ACTIVE_LANE_NAME`:

```bash
cleanup_active_lane() {
  local original=$?
  local stop_status=0
  trap - EXIT
  "$ACTIVE_CLI" stop --force \
    > "$QUAL_RAW/logs/${ACTIVE_LANE_NAME}-stop.txt" 2>&1 \
    || stop_status=$?
  if (( original != 0 )); then
    exit "$original"
  fi
  if (( stop_status != 0 )); then
    exit "$stop_status"
  fi
}
trap cleanup_active_lane EXIT
```

End a successful lane with:

```bash
trap - EXIT
"$ACTIVE_CLI" stop --force
```

Neither form suppresses a stop failure. A failed cleanup is a failed lane.

## 4. WSL2 RTX 4060 8 GB: setup through first generation and local Kira

This is the primary V1 GPU qualification. Run once in WSL2 against the
candidate wheel in an isolated HOME/XDG directory.

### 4.1 Hardware and filesystem prerequisites

On Windows:

```powershell
wsl.exe -l -v
```

Inside WSL:

```bash
uname -a
nvidia-smi
"$SYSTEM_PY" --version
findmnt -T "${KIYORA_MODELS_DIR:-$XDG_DATA_HOME/kiyora/models}" \
  -o TARGET,SOURCE,FSTYPE,OPTIONS
```

Expected:

- WSL2 is selected;
- `nvidia-smi` reports an RTX 4060 with 8 GiB-class VRAM;
- the model root is on a native ext4 filesystem, not a `/mnt/c`,
  `/mnt/d`, or `/mnt/e` 9p path;
- free disk is sufficient for the exact selected bundle plus working headroom.

**Stop if** CUDA is unavailable, the model disk is on a 9p Windows mount,
the detected GPU is not the target, the renderer is untrusted, or disk
headroom cannot satisfy the selected bundle.

### 4.2 Plan and install

Create a fresh lane from the exact checked wheel. Do not reuse the clean
no-runtime lane's HOME or state:

```bash
export WSL_LANE="$QUAL_RAW/lanes/wsl-rtx4060"
test ! -e "$WSL_LANE"
test ! -L "$WSL_LANE"
mkdir -p "$WSL_LANE/home" "$WSL_LANE/cwd"
export HOME="$WSL_LANE/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export KIYORA_CONFIG="$XDG_CONFIG_HOME/kiyora/kiyora.toml"
export KIYORA_NO_BROWSER=1

"$PYTHON" - "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
from pathlib import Path
import sys
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("wheel hash changed before WSL lane install")
PY
"$SYSTEM_PY" -m venv "$WSL_LANE/venv"
export WSL_PY="$WSL_LANE/venv/bin/python"
export WSL_CLI="$WSL_LANE/venv/bin/kiyora"
export ACTIVE_CLI="$WSL_CLI"
export ACTIVE_LANE_NAME="wsl-rtx4060"
trap cleanup_active_lane EXIT
"$WSL_PY" -m pip install --no-index --find-links "$WHEELHOUSE" "$WHEEL_FILE" \
  > "$QUAL_RAW/logs/wsl-install.txt" 2>&1
export QUAL_PORT=17861
"$WSL_PY" - "$QUAL_PORT" <<'PY'
import socket
import sys
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f"qualification port is not free: {exc}")
PY
cd "$WSL_LANE/cwd"

run_bounded() {
  local output=$1
  local seconds=$2
  shift 2
  "$WSL_PY" - "$output" "$seconds" "$@" <<'PY'
from pathlib import Path
import subprocess
import sys

output, seconds, *command = sys.argv[1:]
result = subprocess.run(
    command,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    timeout=int(seconds),
    check=False,
)
Path(output).write_text(result.stdout, encoding="utf-8")
Path(output + ".stderr").write_text(result.stderr, encoding="utf-8")
if result.returncode != 0:
    raise SystemExit(result.returncode)
PY
}
```

<!-- literal-snippet: setup-plan-compare -->
```bash
run_bounded "$QUAL_RAW/records/wsl-setup-plan.json" 120 \
  "$WSL_CLI" setup --plan \
  --variant "$VARIANT_ID" \
  --json

"$WSL_PY" - \
  "$QUAL_RAW/records/wsl-setup-plan.json" \
  "$VARIANT_ID" \
  "$EXPECTED_RESOLVED_VARIANT_ID" \
  "$QUAL_RAW/records/wsl-effective-selection.json" <<'PY'
import json
from pathlib import Path
import sys

wrapped = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
plan = wrapped["plan"]
input_id, expected_resolved, output = sys.argv[2:]
assert plan["blocked"] is False
assert plan["input_variant_ids"] == [input_id]
assert plan["requested_variant_ids"] == [expected_resolved]
assert len(plan["requested"]) == 1
assert plan["requested"][0]["variant_id"] == expected_resolved
Path(output).write_text(
    json.dumps({
        "input_variant_id": input_id,
        "resolved_variant_id": expected_resolved,
        "runtime": plan["runtime"],
        "fit": plan["requested"][0]["fit"],
    }, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
PY
```

Inspect and record, without editing the JSON:

- detected OS/architecture/GPU/VRAM/RAM;
- runtime ready/install/blocked state;
- exact requested/resolved bundle and variant IDs;
- fit label and reasons;
- explicit fallback/dedup result;
- disk and per-volume capacity result;
- denied/unsupported choices absent from public rows;
- token and selected model plan present;
- no rated setup entry.

Expected on the qualification host: a supported public image starter is
recommended or an explicit fitting fallback is selected. A 14B/over-spec
choice may not be silently substituted; selection must be explicit with
`--override-exceeds-specs`.

This first-run gate intentionally permits exactly one selected image variant.
It is not a multi-selection qualification. Repeating `--variant` is a product
capability, but a multi-variant live run must have a separately reviewed plan
and expected list. `VARIANT_ID` is the exact input ID and
`EXPECTED_RESOLVED_VARIANT_ID` is the fit/fallback result approved for this
host.

Do **not** use `--yes`. The interactive CLI performs its own fresh preview,
prints that effective plan on stderr, and asks for confirmation before model
I/O. The earlier `--plan` JSON is a review gate, while the visible current plan
is the consent surface. Compare both runtime intent and resolved ID; if the
interactive plan differs, answer anything except `y`/`yes`.

Only after the human plan review:

<!-- literal-snippet: setup-result-compare -->
```bash
timeout 3600s "$WSL_CLI" setup \
  --variant "$VARIANT_ID" \
  --json \
  > "$QUAL_RAW/records/wsl-setup-result.json"

"$WSL_PY" - \
  "$QUAL_RAW/records/wsl-setup-result.json" \
  "$EXPECTED_RESOLVED_VARIANT_ID" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text())
expected = sys.argv[2]
completed = result["completed_operations"]
assert completed
assert all(item["state"] == "completed" for item in completed)
assert all(item["variant_id"] == expected for item in completed)
PY
```

If `--variant` is required, use the exact value shown in the reviewed plan.
Expected:

- one explicit confirmation event for the resolved selection;
- every operation reaches `completed`/verified state;
- every operation reaches its terminal state within the bounded subprocess
  deadline; timeout is `FAIL`, not `UNRUN`;
- failed, paused, or stale-token operation leaves a nonzero result;
- checksums/sizes match catalog declarations;
- hard runtime/disk blocks do not bypass via override.

Record the exact selected IDs, then verify:

```bash
run_bounded "$QUAL_RAW/records/wsl-models.json" 120 \
  "$WSL_CLI" models list --json
run_bounded "$QUAL_RAW/records/wsl-model-verify.json" 1800 \
  "$WSL_CLI" models verify "$BUNDLE_ID" "$VARIANT_ID" --json
```

### 4.3 Start the isolated stack and local Kira

The command/model path for the local OpenAI-compatible Qwen endpoint must be
provided by the candidate/owner and point to pinned local files. Do not reuse a
personal abliterated model as evidence for the public candidate.

Configure an isolated TOML or XDG environment with:

- `comfyui.command` / `KIYORA_COMFY_COMMAND`;
- `comfyui.working_dir`;
- `llm.command` / `KIYORA_LLM_COMMAND`;
- `llm.url` / `KIYORA_LLM_URL`;
- model/input roots on the ext4 disk.

Then:

```bash
"$WSL_CLI" up --no-browser -p "$QUAL_PORT" --json \
  > "$QUAL_RAW/records/wsl-up.json"
"$WSL_CLI" status --json > "$QUAL_RAW/records/wsl-status.json"
curl -fsS "http://127.0.0.1:$QUAL_PORT/api/health" \
  > "$QUAL_RAW/records/wsl-health.json"
curl -fsS "http://127.0.0.1:$QUAL_PORT/api/chat/status" \
  > "$QUAL_RAW/records/wsl-kira-status.json"

"$WSL_PY" - \
  "$QUAL_RAW/records/wsl-health.json" \
  "$QUAL_RAW/records/wsl-kira-status.json" <<'PY'
import json
from pathlib import Path
import sys

health = json.loads(Path(sys.argv[1]).read_text())
kira = json.loads(Path(sys.argv[2]).read_text())
assert health["stack"]["ready"] is True
assert health["comfy"]["ok"] is True
assert health["llm"]["ok"] is True
assert kira["provider"] == "qwen-local"
PY
```

Expected:

- UI, ComfyUI and LLM are `running`/ready;
- Kira status selects provider `qwen-local`;
- Kira and Enhance advertise only capabilities the selected model supports;
- Kira remains explicit/unavailable when the endpoint is not reachable.

### 4.4 First generation, progress, cancel, preview, and maintenance

Use the browser at `http://127.0.0.1:17861` and the default Tide theme:

1. Open **Create** and select the first Local profile whose API response says
   it is available after setup.
2. Enter a short, non-sensitive SFW prompt.
3. Select the lowest-cost profile-supported presets.
4. Generate once.
5. Capture the job ID and monitor:
   - queued/running text;
   - numeric progress where the profile supplies it;
   - live preview if the workflow supports it;
   - truthful RAM/VRAM readings;
   - final output.
6. Queue a second inexpensive job, then stop it. Verify `cancelled` and
   terminal recovery transitions finish (`recovering` to `confirmed`, or a
   retryable `unconfirmed` with an exact owner). Do not close the stream or
   infer success from stale history.
7. Open History for the completed and cancelled jobs.
8. Open Settings -> Models; verify fit labels, progress/allowed controls,
   `Verify`, and `Repair` state for the selected variant.

Optional API evidence while the job is active:

```bash
curl -N -fsS \
  "http://127.0.0.1:17861/api/jobs/$JOB_ID/events" \
  > "$QUAL_RAW/records/wsl-job-$JOB_ID.sse"
```

Expected:

- one serial GPU job;
- the successful job has output;
- the cancelled job does not publish incomplete output as success;
- assistant unload/reload does not corrupt the queued job;
- no OOM if the recommended 8 GB plan is followed;
- if an OOM is intentionally exercised, its message is actionable and the
  qualification records it as an additional negative test, not the first-run
  success.

For Kira:

1. Open the Kira drawer.
2. Ask for a short SFW image prompt.
3. Verify streamed visible state and response.
4. Use **Enhance** on the same non-sensitive prompt.
5. Stop one in-flight Kira request and confirm the composer is usable again.

Expected: local `qwen-local` is the selected provider, no cloud account is
needed, and stopping Kira does not stop the UI or generation queue.

## 5. External ComfyUI adoption

Use an independently started, reachable ComfyUI. It must be pinned and isolated
for qualification. Set only the endpoint/input/model paths Kiyora is meant to
adopt; do not set `KIYORA_COMFY_COMMAND`.

```bash
export EXTERNAL_LANE="$QUAL_RAW/lanes/external-comfy"
test ! -e "$EXTERNAL_LANE"
test ! -L "$EXTERNAL_LANE"
mkdir -p "$EXTERNAL_LANE/home" "$EXTERNAL_LANE/cwd"
export HOME="$EXTERNAL_LANE/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export KIYORA_CONFIG="$XDG_CONFIG_HOME/kiyora/kiyora.toml"
"$SYSTEM_PY" -m venv "$EXTERNAL_LANE/venv"
export EXTERNAL_PY="$EXTERNAL_LANE/venv/bin/python"
export EXTERNAL_CLI="$EXTERNAL_LANE/venv/bin/kiyora"
export ACTIVE_CLI="$EXTERNAL_CLI"
export ACTIVE_LANE_NAME="external-comfy"
trap cleanup_active_lane EXIT
"$PYTHON" - "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
from pathlib import Path
import sys
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("wheel hash changed before external lane install")
PY
"$EXTERNAL_PY" -m pip install --no-index \
  --find-links "$WHEELHOUSE" "$WHEEL_FILE" \
  > "$QUAL_RAW/logs/external-install.txt" 2>&1
export EXTERNAL_PORT=17862
"$EXTERNAL_PY" - "$EXTERNAL_PORT" <<'PY'
import socket
import sys
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f"qualification port is not free: {exc}")
PY
export KIYORA_COMFY_URL="http://127.0.0.1:8188"
unset KIYORA_COMFY_COMMAND KIYORA_LLM_COMMAND KIYORA_OVERLAYS
cd "$EXTERNAL_LANE/cwd"
"$EXTERNAL_CLI" start --no-browser -p "$EXTERNAL_PORT" --json \
  > "$QUAL_RAW/records/external-start.json"
curl -fsS "http://127.0.0.1:$EXTERNAL_PORT/api/backends/local/probe" \
  > "$QUAL_RAW/records/external-comfy-probe.json"
"$EXTERNAL_CLI" setup --plan --json \
  > "$QUAL_RAW/records/external-setup-plan.json"
"$EXTERNAL_PY" - \
  "$QUAL_RAW/records/external-comfy-probe.json" <<'PY'
import json
from pathlib import Path
import sys
probe = json.loads(Path(sys.argv[1]).read_text())
assert probe["ok"] is True
assert probe["id"] == "local"
PY
```

Expected:

- probe returns the expected ComfyUI version/device and `ok: true`;
- no external URL or token entered by a browser client is accepted for setup;
- the plan identifies the running external runtime and its actual model
  folder authority, or blocks with a safe explicit reason when the folder
  cannot be determined;
- generated jobs use the external renderer;
- stopping Kiyora leaves ComfyUI running.

Run one available profile end-to-end and record its job/SSE. Do not reroute
workflows to an untested backend.

## 6. Native macOS Apple Silicon renderer + local Qwen qualification

This replaces the earlier macOS no-CUDA smoke only for the owner-authorized
Apple Silicon lane. It does not replace WSL2 GPU qualification, and all live
provisioning/render rows remain `UNRUN` until a clean host run is explicitly
authorized. Run renderer qualification from a clean native macOS installation
of the exact reviewed wheel. The setup flow owns one explicit confirmation for
the renderer, exact checkpoint and the pinned local Qwen runtime. Each part
reports its own completion; a Qwen failure must leave the verified renderer and
checkpoint intact.

```bash
export MACOS_LANE="$QUAL_RAW/lanes/native-macos"
test ! -e "$MACOS_LANE"
test ! -L "$MACOS_LANE"
mkdir -p "$MACOS_LANE/home" "$MACOS_LANE/cwd"
export HOME="$MACOS_LANE/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export KIYORA_CONFIG="$XDG_CONFIG_HOME/kiyora/kiyora.toml"
"$SYSTEM_PY" -m venv "$MACOS_LANE/venv"
export MACOS_PY="$MACOS_LANE/venv/bin/python"
export MACOS_CLI="$MACOS_LANE/venv/bin/kiyora"
export ACTIVE_CLI="$MACOS_CLI"
export ACTIVE_LANE_NAME="native-macos"
trap cleanup_active_lane EXIT
"$PYTHON" - "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
from pathlib import Path
import sys
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("wheel hash changed before macOS lane install")
PY
"$MACOS_PY" -m pip install --no-index \
  --find-links "$WHEELHOUSE" "$WHEEL_FILE" \
  > "$QUAL_RAW/logs/macos-install.txt" 2>&1
export MACOS_PORT=17863
"$MACOS_PY" - "$MACOS_PORT" <<'PY'
import socket
import sys
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f"qualification port is not free: {exc}")
PY
uname -a
sw_vers
cd "$MACOS_LANE/cwd"
"$MACOS_PY" --version
"$MACOS_CLI" doctor > "$QUAL_RAW/records/macos-doctor.json"
"$MACOS_CLI" setup --plan --json \
  > "$QUAL_RAW/records/macos-setup-plan.json"
MAC_VARIANT="starter-image-sdxl-4step-mac"
"$MACOS_CLI" setup --plan --json --variant "$MAC_VARIANT" \
  > "$QUAL_RAW/records/macos-renderer-plan.json"
"$PYTHON" - "$QUAL_RAW/records/macos-renderer-plan.json" <<'PY'
import json
from pathlib import Path
import sys

document = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
plan = document["plan"]
runtime = plan["runtime"]
assert runtime["contract"] == "kiyora-comfy-runtime-plan-v1"
assert runtime["runtime_id"] == "macos-arm64-mps"
assert runtime["actions"] in (
    ["install_managed"],
    ["start_managed"],
    ["reuse_managed"],
)
assert runtime["blocked"] is False
llm = plan["llm"]
assert llm["contract"] == "kiyora-llm-runtime-v1"
assert llm["runtime_id"] == "macos-arm64-metal-qwen"
assert llm["provider_id"] == "qwen-local"
assert llm["wire_model_id"] == "qwen3"
assert llm["actions"] in (
    ["provision_managed"],
    ["start_managed"],
    ["reuse_managed"],
    ["reuse_external"],
    [],
)
if llm["actions"] == ["provision_managed"]:
    assert llm["source_bytes"] > 0
    assert llm["disk_bytes"] >= llm["source_bytes"]
else:
    assert llm["source_bytes"] == 0
    assert llm["disk_bytes"] == 0
assert llm["total_source_bytes"] > 0
assert llm["renderer_impact"] == "none"
assert plan["requested_variant_ids"] == [
    "starter-image-sdxl-4step-mac",
]
assert plan["hardware"]["unified_memory_total_mib"] is not None
PY
"$MACOS_CLI" start --no-browser -p "$MACOS_PORT" --json \
  > "$QUAL_RAW/records/macos-start.json"
"$MACOS_CLI" setup --yes --json --variant "$MAC_VARIANT" \
  > "$QUAL_RAW/records/macos-renderer-confirm.json"
```

The first setup command above is read-only. The later command is the sole
confirmation for managed ComfyUI install/start/reuse, the pinned all-in-one
checkpoint operation and only the selected local Qwen provision/start action.
No command may invoke a fallback CPU renderer, accept an unverified external
listener, expose `sdxl_lightning_mac`, or queue a direct job until the recorded
runtime is `verified_mps` and the checkpoint operation has completed its exact
size/SHA-256 verification. A configured external LLM is probed and reused only;
it is never provisioned, stopped or replaced.

Then stop and reopen the UI without stopping ComfyUI, produce a fresh setup
plan, and require the same exact wheel/model:

```bash
"$MACOS_CLI" stop
"$MACOS_CLI" start --no-browser -p "$MACOS_PORT" --json \
  > "$QUAL_RAW/records/macos-reopen.json"
"$MACOS_CLI" setup --plan --json --variant "$MAC_VARIANT" \
  > "$QUAL_RAW/records/macos-renderer-reopen-plan.json"
```

Require `reuse_managed` for the still-running owned endpoint, or
`start_managed` after an explicitly stopped managed process. A rerun must not
redownload a verified checkpoint or verified local Qwen install. Record the
wheel SHA-256, installed wheel
tree/hash, macOS/chip/unified-memory evidence, native Python/PyTorch pins,
renderer and LLM `as_dict()` records, model and LLM operation records and
interruption/retry evidence. Stop the managed LLM through Settings and
`kiyora free --llm`; require T031 ownership records, not a legacy stack PID,
to be used. Repeat with an explicitly configured external endpoint and verify
both controls leave it running. On the owner-authorized host only, queue one
benign 768×768 Draft
through Create → SSE → Outputs and retain the output, system stats, job and
pixel evidence. Do not report that row from a setup fixture or endpoint health
alone.

Expected renderer acceptance:

- UI and packaged assets start outside the checkout from the exact wheel;
- no NVIDIA/CUDA capability is fabricated and existing CUDA defaults remain
  unchanged on CUDA-capable hosts;
- the first plan is read-only and identifies install/start/reuse precisely;
- an external endpoint with no managed authority stays blocked and untouched;
- one confirmation verifies the native MPS renderer, exact checkpoint and
  model folder, then exposes the Mac profile;
- reopen/retry is recoverable and idempotent without duplicate checkpoint
  transfer;
- the same confirmation may provision/start local Qwen explicitly; a failed,
  unavailable or incompatible LLM remains a partial setup and does not stop
  or invalidate the renderer/checkpoint;
- a fresh app instance binds `qwen-local` to the same verified manager evidence
  with wire model `qwen3`; no provider call provisions or downloads a runtime
  and no cloud/credential fallback is attempted;
- routine setup/health/provider observations use only a stable in-process
  integrity proof for unchanged regular files; fresh confirmation/start and
  changed, replaced, malformed or cold evidence perform full pinned digest
  verification before readiness;
- Settings Stop and `kiyora free --llm` use T031 ownership for a managed local
  Qwen process; explicit external and legacy command paths remain untouched;
- direct job requests, including any over-spec override, stay blocked until
  verified MPS and verified checkpoint evidence are both current;
- local Qwen/Metal provisioning, Kira and Enhance remain `UNRUN` on the live
  exact-wheel host until a separate authorized run supplies endpoint evidence.

Use the browser checks below on macOS only as an additional browser platform.
Do not install Linux/CUDA-only weights merely to turn this row green.

## 7. Actual browser, keyboard, focus, contrast, and reduced motion

Run in the two owner-selected supported browsers when possible. Browser-engine
qualification is real qualification, not the Node/fixture run above.

### 7.1 Keyboard and focus

For each browser, using keyboard only:

1. Navigate the header, Create/Studio switch, mode switch, Generate, result
   navigation, History tabs, and status chips.
2. Use the Create tabs with arrow keys; verify focus follows the active tab.
3. Open Settings with the keyboard. Reach Models and all service controls.
4. Open **Review workflow import**:
   - focus starts in the workflow text field;
   - Tab/Shift+Tab wraps inside the modal;
   - Escape closes it and returns focus to the opener.
5. Open the Kira drawer:
   - Tab remains in the drawer;
   - Escape closes it and restores focus;
   - visible Stop/Copy/Compact controls remain usable.
6. Open Studio and a Studio nested dialog/sheet:
   - focus is trapped;
   - close/accept returns to the originating control.
7. Trigger a job, error toast, recovery action, and workflow 503; verify the
   result is announced through the existing `role=status`/`aria-live` surfaces.

Expected:

- every visible control has a visible focus indicator;
- no keyboard trap outside an open modal;
- disabled controls are skipped;
- visible labels remain understandable without icon-only cues.

Save screenshots named by browser/platform for the successful focus ring on:
Generate, settings model control, workflow import, recovery action, Kira,
and Studio dialog.

### 7.2 Reduced motion

In browser developer tools, enable the OS/browser “Reduce motion” emulation,
reload, and verify:

```js
matchMedia("(prefers-reduced-motion: reduce)").matches
```

Expected `true`. Queue a job and observe status/progress:

- status text remains visible;
- the generating/recovery state is still understandable;
- animated movement is removed;
- preview video remains user-controlled.

Record a screenshot and the computed result:

```js
(() => {
  const visible = (node) => {
    for (let cursor = node; cursor; cursor = cursor.parentElement) {
      const style = getComputedStyle(cursor);
      if (
        style.display === "none"
        || style.visibility !== "visible"
        || Number(style.opacity) === 0
      ) return false;
    }
    const rect = node.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  const nodes = [
    ...document.querySelectorAll(
      ".kiyora-status.generating .status-icon,"
      + ".progress-bar.indeterminate,"
      + ".power.starting .power-ring,"
      + "#btn-chat.chat-working .kira-dot,"
      + "#btn-chat.chat-speaking .kira-ring"
    ),
  ].filter(visible);
  if (!nodes.length) throw new Error("no active reduced-motion control is visible");
  const rows = nodes.map((node) => ({
    class: node.className?.baseVal || node.className,
    animation: getComputedStyle(node).animationName,
    duration: getComputedStyle(node).animationDuration,
  }));
  console.table(rows);
  if (rows.some((row) => row.animation !== "none")) {
    throw new Error("active visible control still animates");
  }
})();
```

Expected animation names/durations resolve to no active animation where the
motion reduction rule applies.

### 7.3 Rendered contrast

Run first on Tide (default), then execute
`document.documentElement.dataset.theme = "light"` for the per-theme Mist
token check. This is a token-surface qualification; it does not claim the
post-V1 theme picker exists.

At 100% browser zoom, measure each state separately:

| State | Required visible setup | Required targets |
|---|---|---|
| `create` | Create view ready to generate | `#btn-generate` |
| `models` | Settings Models, with the reviewed selection visible | `#btn-review-model-setup` |
| `workflow-import` | open Review workflow import modal | `#workflow-import-backend`, `#btn-review-workflow-import` |
| `recovery` | retry-eligible terminal job selected | `#btn-retry-runtime-recovery`, `#job-recovery-text`, `#progress-label` |

Before each capture set:

```js
document.documentElement.dataset.qualContrastState = "create";
```

Replace `create` with each state name above. A hidden ancestor, offscreen target,
or unsupported/unmeasured state is a failed capture, never an omitted pass.
For each target, choose the label/padding arrangement so the generated
`background_samples` land on rendered background or clear padding, not glyph
strokes. Inspect the coordinates once with DevTools' pixel inspector; if one
lands on text, icons, a caret, or a focus halo, move/scroll the page to clear
padding or adjust the sampling coordinates before taking the screenshot. Edge
samples must be on the visible control border and the immediately adjacent
outside surface, both free of glyphs.

Paste the following into DevTools, then copy the console JSON into
`$QUAL_RAW/checks/<browser>-<theme>-<state>-contrast-controls.json`:

<!-- literal-snippet: contrast-state-capture -->
```js
(() => {
  const parseColor = (value) => {
    const match = value.match(/rgba?\(([^)]+)\)/);
    if (!match) throw new Error(`unsupported color ${value}`);
    const channels = match[1].split(",").map((part) => Number(part.trim()));
    return [
      channels[0],
      channels[1],
      channels[2],
      channels.length > 3 ? channels[3] : 1,
    ];
  };
  const effectiveOpacity = (node) => {
    let opacity = 1;
    for (let cursor = node; cursor; cursor = cursor.parentElement) {
      opacity *= Number(getComputedStyle(cursor).opacity);
    }
    return opacity;
  };
  const visible = (node) => {
    if (!node) return false;
    for (let cursor = node; cursor; cursor = cursor.parentElement) {
      const style = getComputedStyle(cursor);
      if (
        style.display === "none"
        || style.visibility !== "visible"
        || Number(style.opacity) === 0
        || cursor.hidden
      ) return false;
    }
    const rect = node.getBoundingClientRect();
    return rect.width > 0
      && rect.height > 0
      && rect.top >= 0
      && rect.left >= 0
      && rect.bottom <= innerHeight
      && rect.right <= innerWidth;
  };
  const state = document.documentElement.dataset.qualContrastState;
  const matrices = {
    create: [
      { selector: "#btn-generate", edge: true },
    ],
    models: [
      { selector: "#btn-review-model-setup", edge: true },
    ],
    "workflow-import": [
      { selector: "#workflow-import-backend", edge: true },
      { selector: "#btn-review-workflow-import", edge: true },
    ],
    recovery: [
      { selector: "#btn-retry-runtime-recovery", edge: true },
      { selector: "#job-recovery-text", edge: false },
      { selector: "#progress-label", edge: false },
    ],
  };
  if (!Object.hasOwn(matrices, state)) {
    throw new Error(`set a supported qualContrastState, got ${state}`);
  }
  const targets = matrices[state];
  const rows = [];
  for (const target of targets) {
    const selector = target.selector;
    const node = document.querySelector(selector);
    if (!visible(node)) throw new Error(`${selector} is hidden or unsupported`);
    const style = getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    const backgroundOwner = target.edge ? node : node.parentElement;
    if (!visible(backgroundOwner)) {
      throw new Error(`${selector} has no visible background surface`);
    }
    const backgroundRect = backgroundOwner.getBoundingClientRect();
    const row = {
      state,
      selector,
      viewport: [innerWidth, innerHeight, devicePixelRatio],
      foreground: parseColor(style.color),
      opacity: effectiveOpacity(node),
      rect: [rect.left, rect.top, rect.width, rect.height],
      background_samples: [0.2, 0.5, 0.8].map((fraction) => [
        Math.round(
          backgroundRect.left
          + Math.max(1, backgroundRect.width - 2) * fraction
        ),
        Math.floor(rect.top + rect.height / 2),
      ]),
      edge: target.edge,
    };
    if (target.edge) {
      row.border_sample = [
        Math.floor(rect.left + rect.width / 2),
        Math.ceil(rect.top),
      ];
      row.outside_sample = [
        Math.floor(rect.left + rect.width / 2),
        Math.max(0, Math.ceil(rect.top) - 1),
      ];
    }
    rows.push(row);
  }
  console.table(rows);
  copy(JSON.stringify(rows, null, 2));
})();
```

Use the browser DevTools **Capture screenshot** action for that exact viewport
without scrolling between JSON capture and screenshot. Save it as
`$QUAL_RAW/shots/<browser>-<theme>-<state>-contrast.png`. The screenshot
dimensions must equal `viewport[0..1] * devicePixelRatio`; otherwise repeat.

Run this rendered-pixel check. It first self-checks the alpha case that must
not be mistaken for 21:1. Repeat the command for each state:

<!-- literal-snippet: contrast-pixel-check -->
```bash
"$PYTHON" - \
  "$QUAL_RAW/checks/firefox-tide-create-contrast-result.json" <<'PY'
from pathlib import Path
import sys

Path(sys.argv[1]).unlink(missing_ok=True)
PY

"$PYTHON" - \
  "$QUAL_RAW/shots/firefox-tide-create-contrast.png" \
  "$QUAL_RAW/checks/firefox-tide-create-contrast-controls.json" \
  "$QUAL_RAW/checks/firefox-tide-create-contrast-result.json" \
  "$APPROVED_COMMIT" \
  "$APPROVED_TREE" \
  "$APPROVED_WHEEL_SHA256" <<'PY'
from __future__ import annotations
from pathlib import Path
import hashlib
import json
import sys

from PIL import Image


def composite(fg, bg):
    alpha = max(0.0, min(1.0, fg[3]))
    return tuple(
        fg[index] * alpha + bg[index] * (1 - alpha)
        for index in range(3)
    )


def luminance(rgb):
    linear = []
    for value in rgb:
        channel = value / 255
        linear.append(
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
        )
    return (
        0.2126 * linear[0]
        + 0.7152 * linear[1]
        + 0.0722 * linear[2]
    )


def contrast(first, second):
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


alpha_negative = composite((255, 255, 255, 0.05), (0, 0, 0))
assert contrast((0, 0, 0), alpha_negative) < 1.1

image = Image.open(sys.argv[1]).convert("RGB")
capture_path = Path(sys.argv[1])
controls_path = Path(sys.argv[2])
controls = json.loads(controls_path.read_text(encoding="utf-8"))
assert controls
assert len({row["state"] for row in controls}) == 1
state = controls[0]["state"]
capture_sha256 = hashlib.sha256(capture_path.read_bytes()).hexdigest()
controls_sha256 = hashlib.sha256(controls_path.read_bytes()).hexdigest()
results = []
for row in controls:
    width, height, scale = row["viewport"]
    if image.size != (round(width * scale), round(height * scale)):
        raise SystemExit(f"{row['selector']}: screenshot/viewport mismatch")
    if row["opacity"] <= 0:
        raise SystemExit(f"{row['selector']}: hidden")

    def sample(css_point):
        x = max(0, min(image.width - 1, round(css_point[0] * scale)))
        y = max(0, min(image.height - 1, round(css_point[1] * scale)))
        return image.getpixel((x, y))

    foreground = list(row["foreground"])
    foreground[3] *= row["opacity"]
    backgrounds = [sample(point) for point in row["background_samples"]]
    text_ratio = min(
        contrast(composite(foreground, background), background)
        for background in backgrounds
    )
    if text_ratio < 4.5:
        raise SystemExit(
            f"{row['selector']}: text {text_ratio:.8f} < 4.5"
        )
    if row["edge"]:
        edge = sample(row["border_sample"])
        outside = sample(row["outside_sample"])
        edge_ratio = contrast(edge, outside)
        if edge_ratio < 3.0:
            raise SystemExit(
                f"{row['selector']}: edge {edge_ratio:.8f} < 3"
            )
    result = {
        "state": state,
        "selector": row["selector"],
        "text": text_ratio,
    }
    if row["edge"]:
        result["edge"] = edge_ratio
    results.append(result)
output = {
    "verdict": "PASS",
    "candidate_commit": sys.argv[4],
    "candidate_tree": sys.argv[5],
    "wheel_sha256": sys.argv[6],
    "screenshot_path": capture_path.name,
    "screenshot_sha256": capture_sha256,
    "controls_path": controls_path.name,
    "controls_sha256": controls_sha256,
    "state": state,
    "selectors": [item["selector"] for item in results],
    "results": results,
}
target = Path(sys.argv[3])
temporary = target.with_name(f".{target.name}.tmp")
temporary.write_text(
    json.dumps(output, indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
temporary.replace(target)
PY
```

Repeat for `models`, `workflow-import`, and `recovery`, and for every
browser/theme. Then require complete state coverage:

<!-- literal-snippet: contrast-state-coverage -->
```bash
"$PYTHON" - \
 "$QUAL_RAW/checks" "firefox" "tide" \
 "$APPROVED_COMMIT" "$APPROVED_TREE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
import json
import math
from pathlib import Path
import sys

root, browser, theme = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
approved_commit, approved_tree, approved_wheel = sys.argv[4:]
expected = {
    "create": {"#btn-generate": True},
    "models": {"#btn-review-model-setup": True},
    "workflow-import": {
        "#workflow-import-backend": True,
        "#btn-review-workflow-import": True,
    },
    "recovery": {
        "#btn-retry-runtime-recovery": True,
        "#job-recovery-text": False,
        "#progress-label": False,
    },
}
for state, contract in expected.items():
    controls_path = root / (
        f"{browser}-{theme}-{state}-contrast-controls.json"
    )
    result_path = root / f"{browser}-{theme}-{state}-contrast-result.json"
    rows = json.loads(controls_path.read_text(encoding="utf-8"))
    assert rows
    assert {row["state"] for row in rows} == {state}
    assert {row["selector"]: row["edge"] for row in rows} == contract
    result = json.loads(result_path.read_text(encoding="utf-8"))
    screenshot_path = root.parent / "shots" / result["screenshot_path"]
    assert result["verdict"] == "PASS"
    assert result["candidate_commit"] == approved_commit
    assert result["candidate_tree"] == approved_tree
    assert result["wheel_sha256"] == approved_wheel
    assert result["state"] == state
    assert set(result["selectors"]) == set(contract)
    assert len(result["results"]) == len(contract)
    assert {item["state"] for item in result["results"]} == {state}
    assert {item["selector"] for item in result["results"]} == set(contract)
    assert result["controls_path"] == controls_path.name
    assert result["controls_sha256"] == hashlib.sha256(
        controls_path.read_bytes()
    ).hexdigest()
    assert screenshot_path.is_file()
    assert result["screenshot_sha256"] == hashlib.sha256(
        screenshot_path.read_bytes()
    ).hexdigest()
    for item in result["results"]:
        text = float(item["text"])
        assert math.isfinite(text) and text >= 4.5
        needs_edge = contract[item["selector"]]
        if needs_edge:
            edge = float(item["edge"])
            assert math.isfinite(edge) and edge >= 3.0
        else:
            assert "edge" not in item
PY
```

Verify thresholds before the printed rounding. If any required selector is
hidden, unsupported, clipped, lacks a clear background/edge sample, or its
screenshot differs from the measured viewport, mark that state `UNRUN` and
not `PASS`.

Pass:

- all normal measured text is at least 4.5:1;
- meaningful control edges are at least 3:1;
- each required recovery/error/import state was visible while measured;
- gradients, alpha, ancestor opacity and adjacent rendered edges came from the
  captured pixels, not from a token declaration alone.

Record `controls.json`, screenshot, raw output, browser/OS versions, zoom and
display scaling. Use existing offline evidence only as preflight, not as
browser evidence.

## 8. Private overlay and doctor compatibility

The private overlay is out of the public evidence and is never copied into the
candidate. Pin a local checkout and record only identifiers/hashes:

```bash
export PRIVATE_OVERLAY="${PRIVATE_OVERLAY:?approved private overlay path is required}"
git -C "$PRIVATE_OVERLAY" status --porcelain \
  > "$QUAL_RAW/checks/private-overlay-status.txt"
test ! -s "$QUAL_RAW/checks/private-overlay-status.txt"
test "$(git -C "$PRIVATE_OVERLAY" rev-parse HEAD)" = "$APPROVED_OVERLAY_COMMIT"
test "$(git -C "$PRIVATE_OVERLAY" rev-parse 'HEAD^{tree}')" = "$APPROVED_OVERLAY_TREE"

"$PYTHON" - \
  "$PRIVATE_OVERLAY" \
  "$QUAL_RAW/records/private-overlay-content.json" \
  "$APPROVED_OVERLAY_CONTENT_SHA256" <<'PY'
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1]).resolve()
rows = []
for path in sorted(root.rglob("*")):
    if not path.is_file() or ".git" in path.parts:
        continue
    if path.is_symlink():
        raise SystemExit(f"unexpected symlink in private overlay: {path.name}")
    rows.append({
        "path": path.relative_to(root).as_posix(),
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    })
manifest = json.dumps(rows, separators=(",", ":"), sort_keys=True).encode()
content_sha = hashlib.sha256(manifest).hexdigest()
if content_sha != sys.argv[3]:
    raise SystemExit("private overlay content hash differs from approval")
print(content_sha)
Path(sys.argv[2]).write_text(
    json.dumps(
        {
            "commit": __import__("subprocess").check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"],
                text=True,
            ).strip(),
            "tree": __import__("subprocess").check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD^{tree}"],
                text=True,
            ).strip(),
            "content_sha256": content_sha,
            "files": rows,
        },
        indent=2,
        sort_keys=True,
    ) + "\n",
    encoding="utf-8",
)
PY

export OVERLAY_LANE="$QUAL_RAW/lanes/private-overlay"
test ! -e "$OVERLAY_LANE"
test ! -L "$OVERLAY_LANE"
mkdir -p "$OVERLAY_LANE/home" "$OVERLAY_LANE/cwd"
export HOME="$OVERLAY_LANE/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_STATE_HOME="$HOME/.local/state"
export XDG_CACHE_HOME="$HOME/.cache"
export KIYORA_CONFIG="$XDG_CONFIG_HOME/kiyora/kiyora.toml"
"$SYSTEM_PY" -m venv "$OVERLAY_LANE/venv"
export OVERLAY_PY="$OVERLAY_LANE/venv/bin/python"
export OVERLAY_CLI="$OVERLAY_LANE/venv/bin/kiyora"
export ACTIVE_CLI="$OVERLAY_CLI"
export ACTIVE_LANE_NAME="private-overlay"
trap cleanup_active_lane EXIT
"$PYTHON" - "$WHEEL_FILE" "$APPROVED_WHEEL_SHA256" <<'PY'
import hashlib
from pathlib import Path
import sys
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("wheel hash changed before overlay lane install")
PY
"$OVERLAY_PY" -m pip install --no-index \
  --find-links "$WHEELHOUSE" "$WHEEL_FILE" \
  > "$QUAL_RAW/logs/overlay-install.txt" 2>&1
export KIYORA_OVERLAYS="$PRIVATE_OVERLAY"
export OVERLAY_PORT=17864
"$OVERLAY_PY" - "$OVERLAY_PORT" <<'PY'
import socket
import sys
with socket.socket() as sock:
    try:
        sock.bind(("127.0.0.1", int(sys.argv[1])))
    except OSError as exc:
        raise SystemExit(f"qualification port is not free: {exc}")
PY
cd "$OVERLAY_LANE/cwd"
"$OVERLAY_CLI" doctor --overlay \
  > "$QUAL_RAW/records/private-overlay-doctor.json"
"$OVERLAY_CLI" start --no-browser -p "$OVERLAY_PORT" --json \
  > "$QUAL_RAW/records/private-overlay-start.json"
```

Expected:

- overlay doctor exits zero and does not contact a network/service;
- `overlays.count`, ID, name, and version match the approved private overlay;
- `requires_core` is compatible with the candidate `CORE_VERSION`;
- later overlay precedence and collision handling match the plan;
- a rated overlay entry remains unavailable until explicit advanced opt-in;
- overlay-owned LoRA/model/workflow/backend content cannot be overwritten by
  core maintenance;
- no private workflow/model/backend URL, credential, name, or path appears in
  shared qualification output.

Use a sanitized allowlist when summarizing `/api/backends`, `/api/profiles`,
and Model Manager. Never attach raw `private-overlay-doctor.json` or
`private-overlay-content.json`; retain them only in `$QUAL_RAW` and attach a
redacted result to `$QUAL_SHARE`.

## 9. Failure, stop, and cleanup rules

Stop the complete qualification and mark `FAIL` if any of these occur:

- candidate commit/tree or artifact checksum differs from the reviewed value;
- package build is dirty or contains unapproved private/legacy/secret content;
- wheel doctor cannot find packaged assets;
- the UI requires nginx, a personal script, repository checkout, or personal
  config to boot;
- setup silently substitutes a model, bypasses a hard blocker, or writes to an
  unverified model directory;
- a generation reports success without output or cancellation publishes a
  partial output as success;
- Kira selects a remote/provider path when local Qwen is required;
- external ComfyUI is unexpectedly stopped when Kiyora stops;
- overlay doctor reaches the network or exposes rated entries without
  explicit opt-in;
- browser keyboard focus becomes trapped or invisible; measured text is below
  4.5:1 or a meaningful edge is below 3:1;
- evidence contains credentials, tokens, private model URLs, or unredacted
  user state.

After each host:

```bash
"${ACTIVE_CLI:?the current installed lane CLI is required}" stop --force
```

Stop an owned LLM/ComfyUI only through the explicit qualification owner.
Preserve failure logs until the evidence manifest is hashed. Remove only the
isolated venv/runtime/model scratch paths created for this run. Never recursively
delete a home, repository, model library, or private overlay.

## 10. Final evidence template

Copy this table into the qualification report and fill every row.

| ID | Area | Candidate/host | Status | Command/evidence | Expected | Actual / notes |
|---|---|---|---|---|---|---|
| Q-01 | Candidate identity | clean-history commit/tree | UNRUN | `records/candidate.txt` | reviewed exact pair | |
| Q-02 | Wheel/sdist | exact artifacts | UNRUN | `records/release-preflight.json` | one actual pair, exact SHA-256, qualified | |
| Q-03 | Tests/lint/JS | exact candidate | UNRUN | logs | all pass or documented base comparison | |
| Q-04 | Clean install | no runtime | UNRUN | `clean-doctor.json` | wheel assets only, outside checkout | |
| Q-05 | Clean no-runtime UI | no renderer/LLM | UNRUN | HTTP/log records | UI 200, unavailable state truthful | |
| Q-06 | WSL2 RTX 4060 | 8 GB | UNRUN | setup plan/result | fitting explicit public setup | |
| Q-07 | Model verify/repair | WSL2 | UNRUN | operation JSON | verified/repair safe | |
| Q-08 | First generation | WSL2 | UNRUN | job/SSE/output | one successful output | |
| Q-09 | Cancel/recovery | WSL2 | UNRUN | job SSE | clean terminal settlement | |
| Q-10 | Local Kira/Enhance | WSL2 | UNRUN | chat/provider records | `qwen-local`, no cloud account | |
| Q-11 | External ComfyUI | adopted endpoint | UNRUN | probe/job/SSE | reachable, leaves renderer running | |
| Q-12 | Native macOS renderer | exact wheel + Apple Silicon | UNRUN | doctor/setup/start/job/SSE/output | verified MPS, exact checkpoint, reopen reuse, Draft output | |
| Q-13 | Browser keyboard/focus | browser matrix | UNRUN | screenshots/notes | no trap, visible focus | |
| Q-14 | Reduced motion | browser matrix | UNRUN | computed/screenshot | visible state, no motion | |
| Q-15 | Text/control contrast | Tide + Mist tokens | UNRUN | console/screenshot | >=4.5:1 / >=3:1 | |
| Q-16 | Private overlay | pinned revision | UNRUN | redacted doctor | compatible, private, policy-safe | |
| Q-17 | Evidence integrity | sanitized bundle | UNRUN | `records/evidence-sha256.json` | complete, sanitized, stable | |

Final qualification summary:

```text
Candidate commit:
Candidate tree:
Wheel SHA-256:
sdist SHA-256:
Private overlay commit:
Operator:
Date/time zone:
WSL2 host:
macOS host:
Browser matrix:
PASS rows:
FAIL rows:
UNRUN rows:
Overall verdict:
Owner release approval: separate / not covered by this report
```

T020 cannot be marked complete from offline preparation alone.
