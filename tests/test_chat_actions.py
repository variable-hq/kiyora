from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import actions


def _token(**kwargs) -> str:
    values = {
        "mode": "guide",
        "admin": False,
        "workspace": False,
        "session_id": "ses_test",
        "request_id": "req_test",
    }
    values.update(kwargs)
    return actions.issue(**values)


def test_action_token_is_bound_and_revocable():
    token = _token()
    context = actions.resolve(token)
    assert context is not None
    assert context.mode == "guide"
    assert context.request_id == "req_test"
    assert actions.allows(context, "start")
    assert not actions.allows(context, "stop")
    actions.revoke(token)
    assert actions.resolve(token) is None
    assert actions.resolve("nope") is None


def test_action_endpoint_rejects_a_missing_token(temp_db_for_api):
    import app.main as main

    with TestClient(main.app) as client:
        response = client.post("/api/chat/action", json={"op": "status"})
    assert response.status_code == 401


def test_action_endpoint_rejects_a_non_tool_op(temp_db_for_api):
    import app.main as main

    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "stop", "service": "comfy"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 403
    actions.revoke(token)


def test_action_endpoint_starts_a_service(temp_db_for_api, monkeypatch):
    import app.main as main

    started: list[str] = []

    async def fake_start(service_id: str):
        started.append(service_id)
        return {"id": service_id, "state": "starting", "ok": False}

    async def fake_status():
        return {
            "services": {
                "comfy": {"id": "comfy", "state": "starting", "ok": False},
                "llm": {"id": "llm", "state": "running", "ok": True},
            },
            "on": True,
            "ready": False,
            "summary": "starting",
        }

    monkeypatch.setattr(main.stack_manager, "start", fake_start)
    monkeypatch.setattr(main.stack_manager, "all_status", fake_status)
    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "start", "service": "comfy"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 200
    assert started == ["comfy"]
    assert response.json()["services"]["comfy"]["state"] == "starting"
    actions.revoke(token)


def test_action_endpoint_retries_only_a_finished_job(temp_db_for_api, monkeypatch):
    import app.main as main

    called: list[str] = []

    async def fake_retry(job_id: str, payload=None):
        called.append(job_id)
        return {"id": "new_job", "status": "queued"}

    monkeypatch.setattr(main, "retry_job", fake_retry)
    token = _token()
    with TestClient(main.app) as client:
        monkeypatch.setattr(
            main.db, "get_job",
            lambda job_id: {
                "id": job_id,
                "status": "failed",
                "profile": "sdxl_fast",
                "backend": "local",
                "params": {},
            },
        )
        ok = client.post(
            "/api/chat/action",
            json={"op": "retry", "job_id": "job_1"},
            headers={"X-Kiyora-Chat-Token": token},
        )
        monkeypatch.setattr(
            main.db, "get_job",
            lambda job_id: {
                "id": job_id,
                "status": "running",
                "profile": "sdxl_fast",
                "backend": "local",
                "params": {},
            },
        )
        busy = client.post(
            "/api/chat/action",
            json={"op": "retry", "job_id": "job_2"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert ok.status_code == 200
    assert called == ["job_1"]
    assert busy.status_code == 409
    actions.revoke(token)


def test_action_endpoint_refuses_free_with_active_work(temp_db_for_api, monkeypatch):
    import app.main as main

    token = _token(mode="admin", admin=True)
    monkeypatch.setattr(
        main.db, "metrics_summary",
        lambda: {"counts": {"running": 1, "queued": 0}},
    )
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "free"},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 409
    actions.revoke(token)


def test_action_endpoint_does_not_expose_raw_service_logs(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main

    log = tmp_path / "comfyui.log"
    log.write_text("one\ntwo\nthree\n")
    monkeypatch.setattr(main.stack, "STATE_DIR", tmp_path)
    token = _token()
    with TestClient(main.app) as client:
        response = client.post(
            "/api/chat/action",
            json={"op": "logs", "service": "comfy", "lines": 2},
            headers={"X-Kiyora-Chat-Token": token},
        )
    assert response.status_code == 200
    assert response.json() == {
        "service": "comfy",
        "log_available": False,
        "detail": "Raw service logs are available only through the host operator CLI.",
    }
    actions.revoke(token)


@pytest.mark.parametrize("mode", ["guide", "admin"])
def test_every_mode_can_use_the_safe_ops(mode):
    token = _token(mode=mode, admin=mode == "admin", workspace=False)
    context = actions.resolve(token)
    assert context is not None
    for op in ("status", "doctor", "logs", "start", "free", "retry"):
        assert actions.allows(context, op)
    actions.revoke(token)


def _act(client, token: str, op: str, **args):
    return client.post(
        "/api/chat/action",
        json={"op": op, "args": args},
        headers={"X-Kiyora-Chat-Token": token},
    )


def test_studio_tools_are_allowed_in_both_modes_and_nothing_destructive():
    for mode in ("guide", "admin"):
        token = _token(mode=mode, admin=mode == "admin")
        context = actions.resolve(token)
        assert actions.allows(context, "kiyora_generate")
        assert actions.allows(context, "kiyora_studio_draft")
        assert not actions.allows(context, "kiyora_delete_job")
        assert not actions.allows(context, "kiyora_status")
        actions.revoke(token)
    assert not [op for op in actions.AGENT_OPS if "delete" in op or "stop" in op]


def test_studio_tool_list_needs_a_token_and_matches_the_ops(temp_db_for_api):
    import app.main as main

    token = _token()
    with TestClient(main.app) as client:
        assert client.get("/api/chat/action/tools").status_code == 401
        listed = client.get(
            "/api/chat/action/tools", headers={"X-Kiyora-Chat-Token": token},
        ).json()["tools"]
    assert {tool["name"] for tool in listed} == set(actions.AGENT_OPS)
    generate = next(tool for tool in listed if tool["name"] == "kiyora_generate")
    assert generate["input_schema"]["required"] == ["profile", "prompt"]
    assert generate["description"]
    actions.revoke(token)


def test_studio_tools_work_through_the_public_api(temp_db_for_api):
    import app.main as main

    token = _token()
    with TestClient(main.app) as client:
        created = _act(
            client, token, "kiyora_studio_create_project",
            name="Agent board", template="series",
        )
        assert created.status_code == 200, created.text
        project = created.json()
        assert [item["label"] for item in project["items"]][:2] == ["Wide", "Medium"]

        fetched = _act(client, token, "kiyora_studio_get_project", project_id=project["id"])
        assert fetched.json()["stage"] == "draft"
        listed = _act(client, token, "kiyora_studio_list_projects").json()
        assert [p["name"] for p in listed["projects"]] == ["Agent board"]
    actions.revoke(token)


def test_studio_tools_refuse_paid_profiles_and_bad_arguments(temp_db_for_api):
    import app.main as main

    token = _token()
    with TestClient(main.app) as client:
        paid = _act(client, token, "kiyora_generate", profile="wan_t2v_paid", prompt="x")
        missing = _act(client, token, "kiyora_generate", profile="sdxl_fast")
        extra = _act(client, token, "kiyora_get_job", job_id="x", force=True)
    assert paid.status_code == 409 and "paid backend" in paid.text
    assert missing.status_code == 422
    assert extra.status_code == 422
    actions.revoke(token)


def test_model_tools_work_through_the_chat_action_endpoint(
    temp_db_for_api,
    monkeypatch,
):
    import json
    from pathlib import Path
    from types import SimpleNamespace

    import app.main as main

    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "custom_models_inventory.json").read_text()
    )
    monkeypatch.setattr(
        main.model_inventory,
        "build_inventory",
        lambda **_kwargs: fixture,
    )

    async def managed():
        return False

    async def detect(*, managed_process_owned=False):
        return SimpleNamespace(
            reachable=False,
            model_folders={},
            filesystem_authority="unknown",
        )

    async def no_refresh():
        return None

    monkeypatch.setattr(main.model_setup, "_managed_process_owned", managed)
    monkeypatch.setattr(main.model_setup.runtime_manager, "detect", detect)
    monkeypatch.setattr(main.model_setup, "refresh_profile_gate", no_refresh)
    token = _token()
    with TestClient(main.app) as client:
        status = _act(client, token, "kiyora_models_status")
        requirements = _act(
            client, token, "kiyora_model_requirements", profile="sdxl_photo",
        )
        find = _act(
            client, token, "kiyora_find_model_file", query="juggernaut",
        )
        reloaded = _act(client, token, "kiyora_reload_profiles")
    assert status.status_code == 200, status.text
    assert status.json()["missing_profiles"][0]["profile_id"] == "sdxl_photo"
    assert requirements.status_code == 200, requirements.text
    assert requirements.json()["missing_models"] == [
        "checkpoints/juggernaut.safetensors"
    ]
    assert find.status_code == 200, find.text
    assert find.json()["candidates"]
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["reloaded"] is True
    actions.revoke(token)


def test_guide_permissions_and_plugin_cover_every_studio_tool():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    guide = (root / ".opencode/agents/kira-guide.md").read_text()
    plugin = (root / ".opencode/plugins/kiyora/index.ts").read_text()
    for op in actions.AGENT_OPS:
        assert f"- action: {op}\n" in guide, op
    assert "/tools" in plugin and "spec.input_schema" in plugin


def _palette_png(path, color):
    from PIL import Image

    Image.new("RGB", (8, 8), color).save(path)
    return path


def test_chat_action_image_palette_reads_turn_attachment(temp_db_for_api, tmp_path):
    import app.main as main

    image = _palette_png(tmp_path / "red.png", (255, 0, 0))
    with_token = _token(attachments=(str(image),))
    without = _token()
    with TestClient(main.app) as client:
        ok = _act(client, with_token, "kiyora_image_palette", source="chat:latest")
        missing = _act(client, without, "kiyora_image_palette", source="chat:latest")
    assert ok.status_code == 200, ok.text
    assert ok.json()["colors"][0]["hex"] == "#FF0000"
    assert missing.status_code == 400
    assert missing.json()["detail"] == "No image in this message"
    actions.revoke(with_token)
    actions.revoke(without)


def test_chat_latest_is_bound_to_its_own_turn(temp_db_for_api, tmp_path):
    import app.main as main

    red = _palette_png(tmp_path / "red.png", (255, 0, 0))
    blue = _palette_png(tmp_path / "blue.png", (0, 0, 255))
    token_a = _token(attachments=(str(red),))
    token_b = _token(attachments=(str(blue),))
    with TestClient(main.app) as client:
        response_b = _act(client, token_b, "kiyora_image_palette", source="chat:latest")
        response_a = _act(client, token_a, "kiyora_image_palette", source="chat:latest")
    assert response_a.status_code == 200, response_a.text
    assert response_b.status_code == 200, response_b.text
    assert response_a.json()["colors"][0]["hex"] == "#FF0000"
    assert response_b.json()["colors"][0]["hex"] == "#0000FF"
    actions.revoke(token_a)
    actions.revoke(token_b)


def test_chat_latest_pruned_file_is_410(temp_db_for_api, tmp_path):
    import app.main as main

    red = _palette_png(tmp_path / "red.png", (255, 0, 0))
    blue = _palette_png(tmp_path / "blue.png", (0, 0, 255))
    token_a = _token(attachments=(str(red),))
    token_b = _token(attachments=(str(blue),))
    red.unlink()
    with TestClient(main.app) as client:
        pruned = _act(client, token_a, "kiyora_image_palette", source="chat:latest")
        other = _act(client, token_b, "kiyora_image_palette", source="chat:latest")
    assert pruned.status_code == 410
    assert pruned.json()["detail"] == "That image is no longer available. Attach it again."
    assert "#0000FF" not in pruned.text
    assert other.status_code == 200, other.text
    assert other.json()["colors"][0]["hex"] == "#0000FF"
    actions.revoke(token_a)
    actions.revoke(token_b)


def _failed_job(job_id: str, profile: str, **extra):
    from app import db

    return db.create_job({
        "id": job_id, "profile": profile, "prompt": "x", "status": "failed",
        "created_at": db.now_iso(), **extra,
    })


def test_kira_retry_is_bound_by_her_scope_and_the_shared_queue(temp_db_for_api):
    import app.main as main
    from app import db

    _failed_job("p" * 32, "wan_t2v_paid", mode="paid", backend="paid-gpu")
    _failed_job("l" * 32, "sdxl_fast")
    token = _token()

    def retry(client, job_id):
        return client.post(
            "/api/chat/action", json={"op": "retry", "job_id": job_id},
            headers={"X-Kiyora-Chat-Token": token},
        )

    with TestClient(main.app) as client:
        paid = retry(client, "p" * 32)
        assert paid.status_code == 400 and "paid backend" in paid.text
        assert db.count_jobs("queued") == 0

        assert retry(client, "l" * 32).status_code == 200
        assert db.count_jobs("queued") == 1

        for index in range(actions.KIRA_TOOL_SETTINGS.max_queue):
            db.create_job({
                "id": f"q{index}".ljust(32, "0"), "profile": "sdxl_fast", "prompt": "x",
                "status": "queued", "mode": "paid" if index % 2 else "local",
                "created_at": db.now_iso(),
            })
        full = retry(client, "l" * 32)
        assert full.status_code == 429 and "limit for agents" in full.text

        # The operator's own retry is not an agent request: no scope or queue limit applies.
        seen = []
        main_make = main._make_job
        main._make_job = lambda data: seen.append(data.profile) or {"id": "op"}
        try:
            operator = client.post(f"/api/jobs/{'p' * 32}/retry")
        finally:
            main._make_job = main_make
        assert operator.status_code == 200 and seen == ["wan_t2v_paid"]
    actions.revoke(token)
