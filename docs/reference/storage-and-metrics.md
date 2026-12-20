# Storage, metrics and logs

Where Kiyora keeps data, what it measures and how errors are logged.


## Metrics and logging

### Metrics

`GET /api/metrics`, the compact **Metrics** pane and the `/metrics` page show:

| Metric | Meaning |
|---|---|
| `total` | all jobs ever |
| `counts` | by status (queued/running/succeeded/failed/cancelled) |
| `success_rate` | succeeded ÷ finished |
| `avg_duration_ms`, `p95_duration_ms` | end-to-end job time |
| `by_profile` | volume per profile |
| `last_7_days` | daily counts |

Per job, `metrics` records `queue_wait_ms`, `submit_ms`, `total_ms`, `run_ms`
and output count, so GPU slowness is separated from queue/network overhead.

### Logs

```
~/.local/state/kiyora/logs/app.log
~/.local/state/kiyora/logs/events.jsonl
~/.local/state/kiyora/logs/errors/<job>.txt
```

Key events: `job_queued`, `job_started`, `job_submitted`, `job_succeeded`,
`job_failed`, `job_cancelled`, `job_interrupted`, `notify_failed`,
`upload_received`, `intake_received`, `stack_control`, `chat_message`.

```bash
tail -f ~/.local/state/kiyora/logs/app.log
tail -f ~/.local/state/kiyora/logs/events.jsonl | jq -c '{event, job_id, error}'
```

### Error handling

- Every failure is caught per job; one bad job never stops the queue.
- The error, error type and full traceback are stored. The UI links to
  **Open full error log**.
- `job.error_type` distinguishes `WorkflowError` (bad input/config),
  `ComfyError` (GPU/ComfyUI), `interrupted` (server restart) and `cancelled`.
- On restart, `running` jobs are marked failed/interrupted with an artifact.
- Notifier failures are logged and recorded in `deliveries`; they never fail the job.

## Storage

Mutable state uses XDG roots rather than the checkout:

```
~/.local/share/kiyora/
├── inputs/
├── outputs/<job>/
├── thumbnails/
└── recipes.json

~/.local/state/kiyora/
├── chat/
├── logs/
├── workspaces/
├── guide/
└── kiyora.db
```

Model weights stay under `KIYORA_MODELS_DIR` (default
`~/.local/share/kiyora/models`), outside the repo.

> **Do not move models to `/mnt/c` or `/mnt/e`.** Windows drives go through
> WSL's 9p layer: random mmap reads are ~112× slower than ext4, and
> `safetensors` memory-maps tensors, so loads go from seconds to minutes. Keep
> weights on the WSL ext4 disk or a dedicated ext4 VHDX block device. Never
> point the model path at `/mnt/*`.

Set paths in `kiyora.toml` or with canonical `KIYORA_*` environment variables:

```toml
[paths]
data_dir = "/mnt/fast/kiyora-data"
state_dir = "/mnt/fast/kiyora-state"
```

The **Settings** modal shows the resolved paths at runtime. Inputs are copied
into ComfyUI's `input/` directory under a unique name, so filenames can never
collide or escape the directory.

The complete TOML, environment, asset-root, migration and precedence contract is
in [docs/guides/configuration.md](../guides/configuration.md).
