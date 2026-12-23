from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import httpx

from . import config, db, media
from .logging_setup import event, log

BASE = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}"


async def _send(client: httpx.AsyncClient, chat_id, text: str) -> None:
    try:
        await client.post(f"{BASE}/sendMessage", data={"chat_id": chat_id, "text": text})
    except Exception as exc:
        log.warning("telegram_reply_failed error=%s", exc)


def _extract_file(message: dict) -> tuple[str, str, str] | None:
    if message.get("photo"):
        photo = message["photo"][-1]
        return photo["file_id"], "image", "telegram_photo.jpg"
    if message.get("video"):
        video = message["video"]
        return video["file_id"], "video", video.get("file_name") or "telegram_video.mp4"
    if message.get("animation"):
        animation = message["animation"]
        return animation["file_id"], "video", animation.get("file_name") or "telegram_animation.mp4"
    if message.get("document"):
        document = message["document"]
        name = document.get("file_name") or "telegram_document"
        mime = document.get("mime_type") or ""
        kind = media.classify(mime, name)
        return document["file_id"], kind, name
    return None


async def telegram_poller() -> None:
    offset = int(db.get_setting("telegram_offset", "0") or 0)
    log.info("telegram_poller_started offset=%s", offset)
    async with httpx.AsyncClient(timeout=45) as client:
        while True:
            try:
                response = await client.get(
                    f"{BASE}/getUpdates",
                    params={"offset": offset, "timeout": 25, "allowed_updates": '["message"]'},
                )
                payload = response.json()
                if not payload.get("ok"):
                    log.warning("telegram_getupdates_failed %s", payload)
                    await asyncio.sleep(5)
                    continue
                for update in payload.get("result", []):
                    offset = int(update["update_id"]) + 1
                    db.set_setting("telegram_offset", str(offset))
                    message = update.get("message") or {}
                    chat = message.get("chat") or {}
                    chat_id = chat.get("id")
                    if chat_id is None:
                        continue
                    if config.TELEGRAM_CHAT_ID and str(chat_id) != config.TELEGRAM_CHAT_ID:
                        continue
                    file_info = _extract_file(message)
                    if not file_info:
                        if message.get("text"):
                            await _send(client, chat_id,
                                        "Send an image or video with a caption. "
                                        "The caption becomes the prompt.")
                        continue

                    file_id, kind, name = file_info
                    file_response = await client.get(f"{BASE}/getFile", params={"file_id": file_id})
                    file_path = (file_response.json().get("result") or {}).get("file_path")
                    if not file_path:
                        await _send(client, chat_id, "Could not fetch that file from Telegram.")
                        continue
                    download = await client.get(
                        f"https://api.telegram.org/file/bot{config.TELEGRAM_BOT_TOKEN}/{file_path}"
                    )
                    if not download.is_success:
                        await _send(client, chat_id, "File download failed (Telegram limit is 20 MB).")
                        continue
                    upload_id = uuid.uuid4().hex
                    suffix = Path(name).suffix or (".jpg" if kind == "image" else ".mp4")
                    stored = f"{upload_id}{suffix}"
                    target = config.INPUT_DIR / stored
                    target.write_bytes(download.content)
                    db.create_upload({
                        "id": upload_id,
                        "original_name": media.safe_name(name),
                        "stored_name": stored,
                        "path": str(target),
                        "mime": media.guess_mime(name),
                        "size": target.stat().st_size,
                        "kind": kind,
                        "created_at": db.now_iso(),
                    })
                    event("telegram_media_received", upload_id=upload_id, chat_id=chat_id, kind=kind)

                    caption = (message.get("caption") or "").strip()
                    if not caption:
                        await _send(
                            client, chat_id,
                            "Media received and parked in Kiyora. "
                            "Send it again with a caption, or open the web UI to choose a profile.",
                        )
                        continue

                    settings = db.all_settings()
                    profile = settings.get("telegram_default_profile", "").strip()
                    if not profile:
                        profile = "flux3_edit" if kind == "image" else "wan_i2v"
                    from .main import _make_runtime_job  # local import avoids a circular import
                    from .schemas import JobCreate

                    try:
                        job = await _make_runtime_job(JobCreate(
                            profile=profile,
                            prompt=caption,
                            input_id=upload_id,
                            notify_discord=True,
                            notify_telegram=True,
                            source="telegram",
                        ))
                        await _send(client, chat_id,
                                    f"Queued {job['id'][:8]} · {profile}. "
                                    "The result will arrive here when ready.")
                    except Exception as exc:
                        log.warning("telegram_job_failed error=%s", exc)
                        await _send(client, chat_id, f"Could not queue job: {exc}")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("telegram_poll_error error=%s", exc)
                await asyncio.sleep(5)
