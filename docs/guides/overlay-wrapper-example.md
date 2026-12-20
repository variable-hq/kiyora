# Pinned private wrapper example

This operator example keeps a private wrapper outside the Kiyora checkout and
invokes the pinned installed `kiyora` command. It does not provide or publish an
overlay, model, credential, URL or media.

## Layout

```text
wrapper/
  kiyo.sh
  kiyora.toml
  overlays/
    <private-overlay>/
      overlay.json
      workflows/
      loras/
      studio/
      models/
      backends/
```

Keep permissions owner-only. The wrapper file may contain only local paths;
credentials remain in environment variables referenced by name.

## Wrapper

<!-- wrapper:start -->
```sh
#!/bin/sh
set -eu

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
: "${KIYORA_EXECUTABLE:?set KIYORA_EXECUTABLE to the reviewed absolute kiyora path}"
case "$KIYORA_EXECUTABLE" in
  /*) ;;
  *) printf '%s\n' "KIYORA_EXECUTABLE must be an absolute path" >&2; exit 2 ;;
esac
export KIYORA_CONFIG="${KIYORA_CONFIG:-$HERE/kiyora.toml}"
export KIYORA_OVERLAYS="${KIYORA_OVERLAYS:-$HERE/overlays/operator}"
export XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HERE/state/config}"
export XDG_DATA_HOME="${XDG_DATA_HOME:-$HERE/state/data}"
export XDG_STATE_HOME="${XDG_STATE_HOME:-$HERE/state/state}"
export XDG_CACHE_HOME="${XDG_CACHE_HOME:-$HERE/state/cache}"

exec "$KIYORA_EXECUTABLE" "$@"
```
<!-- wrapper:end -->

Install a reviewed wheel into a dedicated virtual environment and place that
environment's reviewed absolute `bin/kiyora` path as `KIYORA_EXECUTABLE`.
The wrapper deliberately does not search `PATH`. Do not run from the Kiyora
source checkout.

## Config

```toml
[paths]
data_dir = "state/data"
state_dir = "state/state"
cache_dir = "state/cache"

[server]
host = "127.0.0.1"
port = 7860

[security]
allow_private_callbacks = false
```

Relative TOML paths resolve from the config file's directory. A wrapper can
override the installed core through `KIYORA_CONFIG` and overlays through
`KIYORA_OVERLAYS`; later overlay roots have higher stable-ID precedence.
Direct registry environment overrides, when deliberately set, are applied last.
Rated overlay entries remain disabled until explicit server-side opt-in and never
make core or environment-selected entries rated.

## Offline verification

Build and install the reviewed wheel into a disposable virtual environment,
then run from outside the checkout:

```sh
HERE="/absolute/path/to/wrapper"
KIYORA_EXECUTABLE="/absolute/path/to/reviewed-venv/bin/kiyora"
KIYORA_CONFIG="$HERE/kiyora.toml"
KIYORA_OVERLAYS="$HERE/overlays/operator"
XDG_CONFIG_HOME="$HERE/state/config"
XDG_DATA_HOME="$HERE/state/data"
XDG_STATE_HOME="$HERE/state/state"
XDG_CACHE_HOME="$HERE/state/cache"
export KIYORA_EXECUTABLE KIYORA_CONFIG KIYORA_OVERLAYS
export XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME
"$HERE/kiyo.sh" doctor --overlay
```

The result must show the installed package under `site-packages`, exactly the
intended synthetic/real overlay IDs and `assets_present: true`. This command
does not start services or download models.

Do not put runtime data in this wrapper repository.

Rights and provenance remain separate from operator wiring. A preflight pass
does not approve sample rights, model installation, publication or a release
candidate.
