"""Agent limits enforced by the server on the real execution target and the shared queue.

MCP and Kira send these as request headers (see `AgentAPI`); the checks live in the
routes so they hold for defaults (revise, Studio profiles) and overlapping requests.
"""
from __future__ import annotations

import asyncio
import uuid

import httpx
from fastapi.testclient import TestClient

from app import config, db

LOCAL_ONLY = {"X-Kiyora-Agent-Scope": "local"}


def _job(status: str = "queued", **extra):
    return db.create_job({
        "id": uuid.uuid4().hex, "profile": "sdxl_fast", "prompt": "x", "status": status,
        "created_at": db.now_iso(), **extra,
    })


def _paid_video(job_id: str = "x" * 32):
    _job_row = db.create_job({
        "id": job_id, "profile": "wan_t2v_paid", "prompt": "x", "status": "succeeded",
        "mode": "paid", "backend": "paid-gpu", "created_at": db.now_iso(),
    })
    out = config.OUTPUT_DIR / job_id
    out.mkdir(parents=True)
    (out / "clip.mp4").write_bytes(b"mp4")
    db.update_job(job_id, outputs=[f"{job_id}/clip.mp4"])
    return _job_row


def test_revise_default_profile_is_checked_against_the_agents_scope(temp_db_for_api, monkeypatch):
    from app import main

    made = []
    monkeypatch.setattr(main, "_make_job", lambda data: made.append(data.profile) or {"id": "n"})
    job = _paid_video()
    url = f"/api/jobs/{job['id']}/revise"
    with TestClient(main.app) as client:
        refused = client.post(url, json={"revision": "rain"}, headers=LOCAL_ONLY)
        assert refused.status_code == 400 and "paid backend" in refused.text
        assert made == []

        # An explicitly local revision is still allowed for the same agent.
        local = client.post(url, json={"revision": "rain", "profile": "vace_edit"}, headers=LOCAL_ONLY)
        assert local.status_code == 200 and made == ["vace_edit"]

        # Paid opt-in (no scope header) and the regular UI keep the paid default.
        opted_in = client.post(url, json={"revision": "rain"})
        assert opted_in.status_code == 200 and made[-1] == "vace_edit_paid"


def test_studio_profiles_are_checked_against_the_agents_scope(temp_db_for_api):
    from app import main

    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Paid defaults", "template": "clip",
        }).json()
        client.patch(f"/api/studio/projects/{project['id']}", json={
            "settings": {
                **project["settings"],
                "draft_profile": "wan_t2v_paid", "produce_profile": "wan_t2v_paid",
            },
        })
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "view", "prompt": "front"}],
        }).json()["items"][0]
        base = f"/api/studio/projects/{project['id']}"
        draft = client.post(f"{base}/draft", json={"prompt": "x", "count": 1}, headers=LOCAL_ONLY)
        generate = client.post(f"{base}/items/{item['id']}/generate", json={}, headers=LOCAL_ONLY)
    assert draft.status_code == 400 and "paid backend" in draft.text
    assert generate.status_code == 400 and "paid backend" in generate.text
    assert db.count_jobs() == 0


def test_queue_limit_counts_every_scope_and_the_whole_draft(temp_db_for_api, monkeypatch):
    from app import main

    for mode in ("local", "local", "paid", "paid", "paid"):
        _job(mode=mode)

    async def fake_job(data):
        return _job()

    monkeypatch.setattr(main, "_make_runtime_job", fake_job)
    body = {"profile": "sdxl_fast", "prompt": "x"}
    with TestClient(main.app) as client:
        full = client.post("/api/jobs", json=body, headers={"X-Kiyora-Agent-Queue-Limit": "5"})
        assert full.status_code == 429 and "holds 5 job(s)" in full.text
        assert client.post(
            "/api/jobs", json=body, headers={"X-Kiyora-Agent-Queue-Limit": "6"},
        ).status_code == 200

        project = client.post("/api/studio/projects", json={"name": "Draft"}).json()
        base = f"/api/studio/projects/{project['id']}"
        too_many = client.post(
            f"{base}/draft", json={"prompt": "x", "count": 3},
            headers={"X-Kiyora-Agent-Queue-Limit": "7"},
        )
        assert too_many.status_code == 429
        assert client.get(base).json()["items"] == []
        assert client.get("/api/queue").json()["depth"] == 6


def test_agent_queue_limit_excludes_held_batch_takes(temp_db_for_api, monkeypatch):
    from app import main, studio

    async def fake_job(data):
        return _job()

    monkeypatch.setattr(main, "_make_runtime_job", fake_job)
    project = studio.create_project("Held batch", "edit")
    studio.set_batch_paused(project["id"], True)
    _job(project_id=project["id"], item_id="scene")
    with TestClient(main.app) as client:
        allowed = client.post(
            "/api/jobs",
            json={"profile": "sdxl_fast", "prompt": "x"},
            headers={"X-Kiyora-Agent-Queue-Limit": "1"},
        )
        assert allowed.status_code == 200, allowed.text
        assert client.get("/api/queue").json()["depth"] == 1


async def test_overlapping_agent_requests_cannot_both_take_the_last_slot(
    temp_db_for_api, monkeypatch,
):
    from app import main

    gate = asyncio.Event()

    async def fake_job(data):
        await gate.wait()
        return _job()

    monkeypatch.setattr(main, "_make_runtime_job", fake_job)
    request = {
        "json": {"profile": "sdxl_fast", "prompt": "x"},
        "headers": {"X-Kiyora-Agent-Queue-Limit": "1"},
    }
    async with main.app.router.lifespan_context(main.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://kiyora.test",
    ) as client:
        first = asyncio.create_task(client.post("/api/jobs", **request))
        second = asyncio.create_task(client.post("/api/jobs", **request))
        for _ in range(50):
            await asyncio.sleep(0)
        gate.set()
        results = await asyncio.gather(first, second)
    assert sorted(r.status_code for r in results) == [200, 429]
    assert db.count_jobs("queued") == 1
