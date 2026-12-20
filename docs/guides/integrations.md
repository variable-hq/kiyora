# Integrations

Webhooks, notifications and ways to send media into Kiyora.


## Webhooks for remote clients

Both delivery models are supported:

- **Pull** — poll `GET /api/jobs/{id}`, then download `/media/outputs/...`.
- **Push** — pass `callback_url` when creating a job.

```bash
curl -X POST http://127.0.0.1:7860/api/jobs \
  -H 'Content-Type: application/json' \
  -d '{"profile":"sdxl_fast","prompt":"a lighthouse",
       "callback_url":"https://example.com/hooks/kiyora"}'
```

The callback is `POST`ed as JSON when the job finishes (success **or** failure)
with absolute media URLs and byte sizes:

```json
{
  "event": "job.succeeded",
  "job": {
    "id": "...",
    "profile": "flux3_edit",
    "status": "succeeded",
    "inputs": [{"id": "u1", "kind": "image", "name": "pose.png", "url": "https://host/media/inputs/u1"}],
    "parent_id": null,
    "metrics": {"total_ms": 1021}
  },
  "outputs": [{"kind": "image", "path": "...", "url": "https://host/media/outputs/...", "bytes": 763752}],
  "media_token": null
}
```

- Signed with `X-Kiyora-Signature: sha256=<hmac>` when
  `KIYORA_WEBHOOK_SECRET` is set (HMAC-SHA256 over the raw body).
- `job.inputs` lists the ordered references (id, kind, original name, absolute
  URL) and `job.parent_id` links a revision to the result it came from.
- Retried at 1 s, 4 s, 12 s; every attempt is recorded in `deliveries`.
- Set `KIYORA_PUBLIC_URL` so URLs are reachable from the client.
- `POST /api/webhooks/test` fires a test payload and returns a clean `400` for an
  unreachable target.
- Private-address callbacks are allowed by default (single-user tool); set
  `KIYORA_ALLOW_PRIVATE_CALLBACKS=0` if you expose the app.

## Notifications

### Discord (no bot needed)

1. Discord → Server Settings → **Integrations** → **Webhooks** → **New Webhook**.
2. **Copy Webhook URL**.
3. Kiyora → **Settings** → paste → **Test Discord** → **Save**.

Outputs are attached directly (Discord cannot fetch `127.0.0.1`). Files over
~8 MB are replaced with a thumbnail plus a note. Only `discord.com` /
`discordapp.com` webhook URLs are accepted. Attachments use the same
`kiyora_v01_<title>_<timestamp>` download names as the UI and API, and captions
show the reference count when a job used more than one.

### Telegram (bot token)

1. Message **@BotFather** → `/newbot` → copy the token.
2. Send your bot any message.
3. Get the chat ID:
   ```bash
   curl -s "https://api.telegram.org/bot<TOKEN>/getUpdates" \
     | grep -o '"chat":{"id":[-0-9]*'
   ```
4. Kiyora → **Settings** → paste token + chat ID → **Test Telegram** → **Save**.

Limits: photos ≤10 MB, videos ≤50 MB. Larger outputs send a thumbnail.

### Per-job toggles

The composer has **Discord** / **Telegram** checkboxes. **Settings** holds the
defaults, applied when a job does not override them.

## Sending media in

Kiyora can receive images/videos from external bots and either **generate
immediately** or **park them in the inbox**.

### HTTP intake

The shared secret is `KIYORA_INTAKE_TOKEN` in the process environment or TOML.
Read it with `grep INTAKE .env`.

```bash
curl -X POST http://127.0.0.1:7860/api/intake \
  -H "X-Intake-Token: $KIYORA_INTAKE_TOKEN" \
  -F "file=@photo.jpg" \
  -F "prompt=change the background to a beach" \
  -F "profile=flux3_edit"
```

- With `prompt` → a job is queued (Discord + Telegram notify by default).
- Without `prompt` → `{"status": "inbox", ...}`; attach it later in the UI.
- `X-Intake-Token` must match `KIYORA_INTAKE_TOKEN`.

### Telegram inbound

Set in `.env`:

```ini
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
TELEGRAM_INBOUND=1
```

Then send your bot an image or video:

- **with a caption** → queued using `telegram_default_profile`
  (`flux3_edit` for images, `wan_i2v` for video by default)
- **without a caption** → parked in the inbox, with a reply explaining what to do

Telegram's Bot API downloads files up to **20 MB**, so inbound video should be
short. Use the web UI for large uploads.

The Telegram profile picker stays on Local profiles because an inbound caption
has no spend-confirmation step. Explicit API callers can name a Paid profile;
the pool and per-job cap still guard the run.
