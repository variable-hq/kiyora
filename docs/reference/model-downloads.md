# Model download service

`app/model_downloads.py` is an offline service for T016 wiring. It deliberately
does not start services, probe ComfyUI or expose routes.

The caller injects:

- the loaded starter catalog
- a `ModelFolderResolver` that returns verified local filesystem authority
- a `ModelTransfer` transport
- a capacity probe and clock for deterministic testing

Operations support `install`, `verify` and `repair`. Pause/resume keeps the same
attempt; retry keeps the stable `operation_id` but starts a new attempt and
increments `revision`. Snapshots contain only relative catalog destinations,
aggregate and per-file progress, allowed actions and structured errors.
Absolute paths, download URLs, credentials and source identities remain
internal.

`verify` never writes or transfers. `install` refuses a mismatched destination.
Only `repair` may replace a mismatched installed file, after the replacement
partial passes exact size and SHA-256 checks. Transfers are resumed with an
owned partial sidecar, matching opaque source identity and exact returned
start/end/total range. Invalid or unknown resume metadata requires a retry or
repair.

The selected folder is revalidated at operation time, staging stays on the
destination filesystem, and verified files are published atomically without
following path aliases.
Install publication is non-clobbering; only explicit repair may replace an
installed file. Final readiness re-verifies every required destination.
Cancelled partials retain their scoped ownership metadata until maintenance
cleanup. Retried partials and explicit model removal are moved into a scoped
`.kiyora-trash` directory rather than hard-deleted, with group preflight and
rollback if a move fails.

Filesystem I/O is serialized separately from operation-state controls, so
progress, pause and cancellation remain observable from another caller while a
transfer is blocked. A cancellation accepted before publication prevents that
file from becoming ready.
