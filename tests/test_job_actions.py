from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient


def _job(job_id: str, *, status: str = "queued", **extra):
    from app import db

    payload = {
        "id": job_id,
        "profile": "sdxl_fast",
        "prompt": "a brass key",
        "status": status,
        "created_at": db.now_iso(),
        **extra,
    }
    job = db.create_job(payload)
    if extra.get("comfy_prompt_id"):
        db.update_job(job_id, comfy_prompt_id=extra["comfy_prompt_id"])
    return job


def test_delete_queued_job_removes_it(temp_db_for_api):
    from app import db
    from app.main import app

    with TestClient(app) as client:
        _job("q" * 32)
        response = client.delete("/api/jobs/" + "q" * 32)
        assert response.status_code == 200
        assert response.json()["deleted"] is True
        assert db.get_job("q" * 32) is None


def test_delete_running_job_is_rejected(temp_db_for_api):
    from app import db
    from app.main import app

    with TestClient(app) as client:
        _job("r" * 32, status="running")
        response = client.delete("/api/jobs/" + "r" * 32)
        assert response.status_code == 409
        assert "Stop the job first" in response.json()["detail"]
        assert db.get_job("r" * 32) is not None


def test_delete_finished_job_removes_outputs_and_artifacts(temp_db_for_api):
    from app import config, db
    from app.main import app

    job_id = "s" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        output = job_dir / "image.png"
        output.write_bytes(b"png")
        thumb = config.DATA_DIR / "thumbnails" / f"{job_id}.jpg"
        thumb.parent.mkdir(parents=True, exist_ok=True)
        thumb.write_bytes(b"jpg")
        error = config.LOG_DIR / "errors" / f"{job_id}.txt"
        error.parent.mkdir(parents=True, exist_ok=True)
        error.write_text("boom")
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])
        db.add_delivery(job_id, "discord", "failed")

        response = client.delete("/api/jobs/" + job_id)
        assert response.status_code == 200
        assert response.json()["files_removed"] == 3
        assert not job_dir.exists()
        assert not thumb.exists()
        assert not error.exists()
        assert db.get_job(job_id) is None


def test_delete_can_keep_files(temp_db_for_api):
    from app import config, db
    from app.main import app

    job_id = "k" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        output = job_dir / "image.png"
        output.write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])

        response = client.delete("/api/jobs/" + job_id + "?keep_files=true")
        assert response.status_code == 200
        assert response.json()["kept_files"] is True
        assert output.is_file()
        assert db.get_job(job_id) is None


def test_retry_with_revision_creates_new_job(temp_db_for_api, monkeypatch):
    from app import db
    from app.main import app, manager

    monkeypatch.setattr(manager, "wake", lambda: None)

    with TestClient(app) as client:
        original = _job(
            "o" * 32,
            status="succeeded",
            prompt="a fox in snow",
            session="coast",
            params={"seed": 7, "loras": [{"id": "sdxl-realism", "weight": 0.7}]},
        )
        response = client.post(
            f"/api/jobs/{original['id']}/retry",
            json={"revision": "at night, blue light"},
        )
        assert response.status_code == 200
        revised = response.json()
        assert revised["id"] != original["id"]
        assert "a fox in snow" in revised["prompt"]
        assert "Additional direction: at night, blue light" in revised["prompt"]
        assert revised["source"] == "revise"
        assert revised["rerun_streak"] == 1
        assert revised["title"].startswith("Revised · ")
        assert db.get_job(revised["id"])["session"] == "coast"


def test_retry_without_revision_is_exact_retry(temp_db_for_api, monkeypatch):
    from app.main import app, manager

    monkeypatch.setattr(manager, "wake", lambda: None)
    with TestClient(app) as client:
        original = _job("p" * 32, status="succeeded", prompt="a fox")
        response = client.post(f"/api/jobs/{original['id']}/retry")
        assert response.status_code == 200
        data = response.json()
        assert data["prompt"] == "a fox"
        assert data["source"] == "retry"
        assert data["rerun_streak"] == 1
        assert data["title"].startswith("Rerun · ")
        second = client.post(f"/api/jobs/{data['id']}/retry")
        assert second.status_code == 200
        assert second.json()["rerun_streak"] == 2


def test_media_download_sets_friendly_content_disposition(temp_db_for_api):
    from app import config, db
    from app.main import app

    job_id = "m" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded", title="Harbour Dawn")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "file.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/file.png"])

        inline = client.get(f"/media/outputs/{job_id}/file.png")
        assert inline.status_code == 200
        assert inline.headers["content-type"] == "image/png"
        assert "content-disposition" not in inline.headers

        response = client.get(f"/media/outputs/{job_id}/file.png?download=1")
        assert response.status_code == 200
        disposition = response.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "kiyora_v1.0_sdxl_harbour-dawn_" in disposition
        assert disposition.endswith('.png"')


def test_revise_image_uses_output_as_input(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    captured = {}

    def fake_make(data):
        captured.update(data.model_dump())
        return {"id": "newjob", "status": "queued"}

    monkeypatch.setattr(main, "_make_job", fake_make)
    job_id = "v" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded", session="coast")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "still.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/still.png"])

        response = client.post(
            f"/api/jobs/{job_id}/revise",
            json={"revision": "make it night, neon reflections"},
        )
        assert response.status_code == 200
        assert captured["profile"] == "flux3_edit"
        assert captured["prompt"] == "make it night, neon reflections"
        assert captured["session"] == "coast"
        assert captured["source"] == "revise-image"
        assert captured["input_id"]


def test_revise_video_uses_vace(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    captured = {}
    monkeypatch.setattr(
        main, "_make_job", lambda data: captured.update(data.model_dump()) or {"id": "new"}
    )
    job_id = "w" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "clip.mp4").write_bytes(b"mp4")
        db.update_job(job_id, outputs=[f"{job_id}/clip.mp4"])

        response = client.post(f"/api/jobs/{job_id}/revise", json={"revision": "make it rain"})
        assert response.status_code == 200
        assert captured["profile"] == "vace_edit"
        assert captured["source"] == "revise-video"
        assert captured["parent_id"] == job_id
        assert len(captured["inputs"]) == 1


def test_revise_paid_video_uses_paid_vace(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    captured = {}
    monkeypatch.setattr(
        main,
        "_make_job",
        lambda data: captured.update(data.model_dump()) or {"id": "new"},
    )
    job_id = "x" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded", mode="paid", backend="paid-gpu")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "clip.mp4").write_bytes(b"mp4")
        db.update_job(job_id, outputs=[f"{job_id}/clip.mp4"])

        response = client.post(f"/api/jobs/{job_id}/revise", json={"revision": "make it rain"})
        assert response.status_code == 200
        assert captured["profile"] == "vace_edit_paid"
        assert captured["source"] == "revise-video"
        assert captured["parent_id"] == job_id


def test_revise_requires_text(temp_db_for_api):
    from app import config, db
    from app.main import app

    job_id = "u" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "still.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/still.png"])

        response = client.post(f"/api/jobs/{job_id}/revise", json={"revision": ""})
        assert response.status_code == 400
        assert "Type what to change" in response.json()["detail"]


def _upload(upload_id: str, name: str, kind: str = "image"):
    from app import config, db

    path = config.INPUT_DIR / name
    path.write_bytes(b"input")
    return db.create_upload(
        {
            "id": upload_id,
            "original_name": name,
            "stored_name": name,
            "path": str(path),
            "mime": "image/png" if kind == "image" else "video/mp4",
            "size": path.stat().st_size,
            "kind": kind,
            "created_at": db.now_iso(),
        }
    )


def test_revise_accepts_profile_and_references(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    captured = {}

    def fake_make(data):
        captured.update(data.model_dump())
        return {"id": "newjob", "status": "queued"}

    monkeypatch.setattr(main, "_make_job", fake_make)
    job_id = "r" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded", session="coast")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "still.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/still.png"])
        second = _upload("2" * 32, "second.png")

        response = client.post(
            f"/api/jobs/{job_id}/revise",
            json={
                "revision": "combine all three",
                "profile": "flux3_edit",
                "reference_ids": [second["id"]],
            },
        )
        assert response.status_code == 200, response.text

    assert captured["profile"] == "flux3_edit"
    assert captured["parent_id"] == job_id
    assert captured["source"] == "revise-image"
    assert captured["session"] == "coast"
    assert len(captured["inputs"]) == 2
    assert captured["inputs"][1:] == [second["id"]]
    assert captured["input_id"] == captured["inputs"][0]
    assert db.get_upload(captured["input_id"]) is not None


def test_revise_rejects_references_over_the_profile_cap(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    monkeypatch.setattr(main, "_make_job", lambda data: {"id": "new"})
    job_id = "s" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "still.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/still.png"])
        refs = [_upload(letter * 32, f"{letter}.png") for letter in "abc"]

        response = client.post(
            f"/api/jobs/{job_id}/revise",
            json={
                "revision": "combine four",
                "profile": "flux3_edit",
                "reference_ids": [ref["id"] for ref in refs],
            },
        )
        assert response.status_code == 400
        assert "including the original result" in response.json()["detail"]


def test_revise_rejects_wrong_kind_and_profile(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    monkeypatch.setattr(main, "_make_job", lambda data: {"id": "new"})
    job_id = "t" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "still.png").write_bytes(b"png")
        db.update_job(job_id, outputs=[f"{job_id}/still.png"])
        video = _upload("9" * 32, "clip.mp4", kind="video")

        wrong_ref = client.post(
            f"/api/jobs/{job_id}/revise",
            json={
                "revision": "x",
                "reference_ids": [video["id"]],
            },
        )
        assert wrong_ref.status_code == 400
        assert "References must be image files" in wrong_ref.json()["detail"]

        for profile in ("sdxl_fast", "remove_bg", "wan_i2v"):
            response = client.post(
                f"/api/jobs/{job_id}/revise",
                json={
                    "revision": "x",
                    "profile": profile,
                },
            )
            assert response.status_code == 400, profile
            assert "cannot revise" in response.json()["detail"]


def test_revise_video_takes_only_the_original(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db
    from app.main import app

    monkeypatch.setattr(main, "_make_job", lambda data: {"id": "new"})
    job_id = "y" * 32
    with TestClient(app) as client:
        _job(job_id, status="succeeded")
        job_dir = config.OUTPUT_DIR / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "clip.mp4").write_bytes(b"mp4")
        db.update_job(job_id, outputs=[f"{job_id}/clip.mp4"])
        ref = _upload("8" * 32, "extra.mp4", kind="video")

        response = client.post(
            f"/api/jobs/{job_id}/revise",
            json={
                "revision": "x",
                "reference_ids": [ref["id"]],
            },
        )
        assert response.status_code == 400
        assert "including the original result" in response.json()["detail"]


def test_snapshot_reports_decode_stage(temp_db_for_api):
    from app import db
    from app.jobs import snapshot

    _job("w" * 32, status="running")
    db.update_job("w" * 32, progress_value=20, progress_max=20, started_at=db.now_iso())
    assert snapshot(db.get_job("w" * 32))["post_sampling_ms"] is None

    started = (datetime.now(UTC) - timedelta(minutes=6)).isoformat()
    db.update_job("w" * 32, metrics={"sampling_done_at": started})
    snap = snapshot(db.get_job("w" * 32))
    assert snap["stage"] == "decoding"
    assert snap["post_sampling_ms"] >= 6 * 60 * 1000 - 2000


def test_session_rename_and_clear(temp_db_for_api):
    from app.main import app

    _job("s" * 32, status="succeeded", session="old")
    _job("t" * 32, status="succeeded", session="old")
    with TestClient(app) as client:
        renamed = client.patch("/api/sessions/old", json={"name": "new"})
        assert renamed.status_code == 200
        assert renamed.json()["jobs"] == 2
        sessions = client.get("/api/sessions").json()["sessions"]
        assert [s["name"] for s in sessions] == ["new"]

        cleared = client.delete("/api/sessions/new")
        assert cleared.status_code == 200
        assert cleared.json()["jobs"] == 2
        assert client.get("/api/sessions").json()["sessions"] == []
        assert client.patch("/api/sessions/missing", json={"name": "x"}).status_code == 404


def test_recover_interrupted_reports_prompt_ids(temp_db_for_api):
    from app import db

    _job("r" * 32, status="running", comfy_prompt_id="pid-1")
    recovered = db.recover_interrupted()
    assert recovered == [
        {
            "id": "r" * 32,
            "profile": "sdxl_fast",
            "backend": "local",
            "engine": "comfyui",
            "comfy_prompt_id": "pid-1",
        }
    ]
    assert db.get_job("r" * 32)["error_type"] == "interrupted"


def test_comfy_client_uploads_inputs_to_remote(tmp_path):
    import asyncio

    import httpx

    from app.comfy import ComfyClient

    source = tmp_path / "ref.png"
    source.write_bytes(b"png-bytes")
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["content_type"] = request.headers.get("content-type", "")
        return httpx.Response(
            200,
            json={"name": "stored.png", "subfolder": "kiyora", "type": "input"},
        )

    async def run():
        client = ComfyClient(base_url="https://gpu.example")
        await client._client.aclose()
        client._client = httpx.AsyncClient(
            base_url="https://gpu.example",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await client.upload_image(source, "ref.png")
        finally:
            await client.close()

    stored = asyncio.run(run())
    assert seen["path"] == "/upload/image"
    assert seen["content_type"].startswith("multipart/form-data")
    assert stored == "kiyora/stored.png"


def test_startup_stops_orphaned_prompts(monkeypatch):
    import asyncio

    import app.main as main

    class FakeClient:
        def __init__(self):
            self.deleted = []
            self.interrupted = 0

        async def queue(self):
            return {
                "queue_running": [[1, "pid-run", {}, {}, []]],
                "queue_pending": [[2, "pid-wait", {}, {}, []]],
            }

        async def remove_from_queue(self, prompt_ids):
            self.deleted.extend(prompt_ids)

        async def interrupt(self):
            self.interrupted += 1

    class FakeBackend:
        def __init__(self, client):
            self._client = client

        def client(self):
            return self._client

    fake = FakeClient()
    monkeypatch.setattr(
        main.backends,
        "get",
        lambda backend_id: FakeBackend(fake) if backend_id == "local" else None,
    )
    monkeypatch.setattr(main.backends, "default", lambda: FakeBackend(fake))
    asyncio.run(
        main._stop_orphaned_prompts(
            [
                {"id": "a" * 32, "profile": "sdxl_fast", "comfy_prompt_id": "pid-run"},
                {"id": "b" * 32, "profile": "sdxl_fast", "comfy_prompt_id": "pid-wait"},
                {"id": "c" * 32, "profile": "sdxl_fast", "comfy_prompt_id": "pid-other-client"},
            ]
        )
    )
    assert fake.deleted == ["pid-wait"]
    assert fake.interrupted == 1


def test_cancel_interrupts_an_owned_running_prompt_without_global_interrupt(
    temp_db_for_api, monkeypatch
):
    import asyncio

    import app.main as main

    class FakeClient:
        def __init__(self):
            self.deleted = []
            self.interrupted = 0
            self.interrupted_prompts = []
            self.running = [[1, "pid-cancel", {}, {}, []]]

        async def remove_from_queue(self, prompt_ids):
            self.deleted.extend(prompt_ids)

        async def interrupt(self):
            self.interrupted += 1

        async def interrupt_prompt(self, prompt_id):
            self.interrupted_prompts.append(prompt_id)
            self.running = [
                row for row in self.running if row[1] != prompt_id
            ]

        async def queue(self, *, checked=False):
            return {
                "queue_running": list(self.running),
                "queue_pending": [],
            }

    class FakeBackend:
        def __init__(self, client):
            self._client = client

        def client(self):
            return self._client

    fake = FakeClient()
    monkeypatch.setattr(main.manager.backends, "resolve", lambda backend_id: FakeBackend(fake))
    job = _job("c" * 32, status="running", comfy_prompt_id="pid-cancel")

    cancelled = asyncio.run(main.manager.cancel(job["id"]))

    assert cancelled["status"] == "cancelled"
    assert fake.interrupted == 0
    assert fake.interrupted_prompts == ["pid-cancel"]
    assert fake.deleted == []
    cancellation = cancelled["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is True
    assert cancellation["running_interrupted"] is True


def test_paid_remote_job_uploads_references_and_settles(temp_db_for_api, tmp_path, monkeypatch):
    import asyncio

    from app import config, db
    from app.jobs import JobManager
    from app.main import registry

    class FakeClient:
        def __init__(self):
            self.uploaded = []
            self.workflow = None
            self.deleted = []

        async def upload_image(self, path, name):
            self.uploaded.append((str(path), name))
            return name

        async def submit(self, workflow, client_id):
            self.workflow = workflow
            return "pid-paid"

        async def history(self, prompt_id):
            return {
                "pid-paid": {
                    "status": {"status_str": "success"},
                    "outputs": {
                        "70": {
                            "images": [
                                {
                                    "filename": "out.png",
                                    "subfolder": "",
                                    "type": "output",
                                }
                            ]
                        }
                    },
                }
            }

        async def view(self, filename, subfolder, type_):
            return b"png-bytes"

        async def remove_from_queue(self, prompt_ids):
            self.deleted.extend(prompt_ids)

        async def interrupt(self):
            pass

    class FakeBackend:
        id = "fake-paid"
        url = "http://fake-paid"
        token = ""
        hourly_usd = 0.0
        max_usd = 0.0
        estimate_usd = 0.0
        check_models = False
        enabled = True
        tier = "paid"
        nsfw_allowed = True

        def __init__(self, client):
            self._client = client

        @property
        def is_local(self):
            return False

        def client(self):
            return self._client

    class FakeBackends:
        def __init__(self, backend):
            self.backend = backend

        def resolve(self, backend_id):
            return self.backend

    registry.reload()
    fake = FakeClient()
    manager = JobManager(registry, FakeBackends(FakeBackend(fake)))

    async def no_ws(*args, **kwargs):
        return

    monkeypatch.setattr(manager, "_ws_monitor", no_ws)

    source = tmp_path / "inputs" / "ref.png"
    source.write_bytes(b"ref")
    upload = db.create_upload(
        {
            "id": "u-paid",
            "original_name": "ref.png",
            "stored_name": "ref.png",
            "path": str(source),
            "mime": "image/png",
            "size": 3,
            "kind": "image",
            "created_at": db.now_iso(),
        }
    )
    job_id = "p" * 32
    db.create_job(
        {
            "id": job_id,
            "profile": "wan_i2v_paid",
            "prompt": "the subject turns",
            "status": "running",
            "backend": "fake-paid",
            "mode": "paid",
            "inputs": [upload["id"]],
            "params": {},
            "started_at": db.now_iso(),
        }
    )
    db.paid_insert(job_id, "fake-paid", "wan_i2v_paid", 0.6)

    asyncio.run(manager._run(db.get_job(job_id)))

    saved = db.get_job(job_id)
    assert saved["status"] == "succeeded"
    assert saved["outputs"] == [f"{job_id}/out.png"]
    assert (config.OUTPUT_DIR / job_id / "out.png").read_bytes() == b"png-bytes"
    assert fake.uploaded == [(str(source), "u-paid.png")]
    assert fake.workflow["190"]["inputs"]["image"] == "u-paid.png"
    assert db.paid_for_job(job_id)["state"] == "settled"


def test_orphan_cleanup_routes_each_prompt_to_its_backend(monkeypatch):
    import asyncio

    import app.main as main

    class FakeClient:
        def __init__(self):
            self.deleted = []
            self.interrupted = 0

        async def queue(self):
            return {
                "queue_running": [],
                "queue_pending": [
                    [1, "pid-local", {}, {}, []],
                    [2, "pid-paid", {}, {}, []],
                ],
            }

        async def remove_from_queue(self, prompt_ids):
            self.deleted.extend(prompt_ids)

        async def interrupt(self):
            self.interrupted += 1

    class FakeBackend:
        enabled = True

        def __init__(self, client):
            self._client = client

        def client(self):
            return self._client

    local = FakeClient()
    paid = FakeClient()
    backends = {"local": FakeBackend(local), "paid-gpu": FakeBackend(paid)}
    monkeypatch.setattr(main.backends, "get", lambda backend_id: backends.get(backend_id))

    asyncio.run(
        main._stop_orphaned_prompts(
            [
                {
                    "id": "a",
                    "profile": "sdxl_fast",
                    "backend": "local",
                    "comfy_prompt_id": "pid-local",
                },
                {
                    "id": "b",
                    "profile": "wan_t2v_paid",
                    "backend": "paid-gpu",
                    "comfy_prompt_id": "pid-paid",
                },
            ]
        )
    )

    assert local.deleted == ["pid-local"]
    assert paid.deleted == ["pid-paid"]


def test_archive_zips_selected_outputs_under_download_names(temp_db_for_api):
    import io
    import zipfile

    from app import config, db
    from app.main import app

    ids = ["a" * 32, "b" * 32]
    with TestClient(app) as client:
        for index, job_id in enumerate(ids):
            _job(job_id, status="succeeded", title=f"Take {index}")
            folder = config.OUTPUT_DIR / job_id
            folder.mkdir(parents=True)
            (folder / "out.png").write_bytes(b"png")
            db.update_job(job_id, outputs=[f"{job_id}/out.png"])

        response = client.post("/api/jobs/archive", json={"ids": [*ids, "missing"]})
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        assert response.headers["x-kiyora-files"] == "2"
        names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
        assert len(names) == 2
        assert all(name.startswith("kiyora_v1.0_sdxl_take-") for name in names)

        assert client.post("/api/jobs/archive", json={"ids": []}).status_code == 400
        assert client.post("/api/jobs/archive", json={"ids": ["nope"]}).status_code == 404
