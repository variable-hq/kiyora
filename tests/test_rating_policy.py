from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.rating_policy import RatingPolicy, RatingPolicyError

FIXTURE = Path(__file__).parent / "fixtures" / "rating_policy_contract.json"


@pytest.mark.parametrize(
    "case",
    json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"],
)
def test_rating_policy_contract(case):
    policy = RatingPolicy(case["opt_in"])
    assert policy.allows(
        case["rating"],
        case["origin"],
        setup=case["setup"],
    ) is case["allowed"]


@dataclass
class Entry:
    rating: str
    origin: str


def test_rating_policy_require_never_admits_non_overlay_nsfw():
    policy = RatingPolicy(True)

    with pytest.raises(RatingPolicyError, match="cannot be enabled"):
        policy.require(Entry("nsfw", "core"), label="Profile")
    with pytest.raises(RatingPolicyError, match="cannot be enabled"):
        policy.require(Entry("nsfw", "environment"), label="Profile")


def test_rating_policy_setup_never_admits_rated_content():
    policy = RatingPolicy(True)

    with pytest.raises(RatingPolicyError, match="setup"):
        policy.require(
            Entry("nsfw", "overlay"),
            label="Model variant",
            setup=True,
        )


def test_upgrade_requires_new_explicit_overlay_consent(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    with TestClient(main.app) as client:
        profile = _rated_profile(main, "upgrade-overlay", "overlay")
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        db.set_setting("nsfw_enabled", "1")

        assert client.get("/api/settings").json()["nsfw_enabled"] is False
        denied = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "portrait"},
        )
        assert denied.status_code == 400
        assert not db.get_setting("rated_overlay_consent")

        cached_legacy_save = client.put(
            "/api/settings",
            json={"studio_notes": "cached edit", "nsfw_enabled": True},
        )
        assert cached_legacy_save.status_code == 200
        assert cached_legacy_save.json()["nsfw_enabled"] is False
        assert not db.get_setting("rated_overlay_consent")

        enabled = client.put(
            "/api/settings",
            json={"rated_overlay_consent": True},
        )
        assert enabled.status_code == 200
        assert enabled.json()["nsfw_enabled"] is True
        assert db.get_setting("rated_overlay_consent") == "1"
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        queued = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "portrait"},
        )
        assert queued.status_code == 200
        assert RatingPolicy(True).allows("nsfw", "overlay", setup=True) is False


def _rated_profile(main, identifier: str, origin: str):
    return replace(
        main.registry.profiles["sdxl_fast"],
        id=identifier,
        rating="nsfw",
        origin=origin,
        enabled=True,
        requires_models=[],
        modes=["local"],
    )


def test_overlay_opt_in_is_required_across_job_and_recipe_paths(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main
    from app import config, db

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")

    with TestClient(main.app) as client:
        profile = _rated_profile(main, "overlay-adult", "overlay")
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        recipe = {
            "name": "Overlay recipe",
            "profile": profile.id,
            "params": {},
            "loras": [],
        }
        db.set_setting("rated_overlay_consent", "0")
        denied = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "a portrait"},
        )
        assert denied.status_code == 400
        assert client.post("/api/recipes", json=recipe).status_code == 403
        assert client.get("/api/recipes").json()["recipes"] == []

        db.set_setting("rated_overlay_consent", "1")
        queued = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "a portrait"},
        )
        assert queued.status_code == 200
        assert client.post("/api/recipes", json=recipe).status_code == 200
        assert [item["profile"] for item in client.get("/api/recipes").json()["recipes"]] == [
            profile.id
        ]

        db.set_setting("rated_overlay_consent", "0")
        assert client.get(f"/api/jobs/{queued.json()['id']}").status_code == 404
        assert client.post(f"/api/jobs/{queued.json()['id']}/retry").status_code == 404
        main._write_chat_catalog()
        catalog = json.loads(
            (main.config.CHAT_DIR / "catalog.json").read_text(encoding="utf-8")
        )
        assert all(item["id"] != profile.id for item in catalog["profiles"])
        assert all(item["profile"] != profile.id for item in catalog["recipes"])


def test_opt_in_never_admits_rated_core_or_environment_entries(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    with TestClient(main.app) as client:
        core = _rated_profile(main, "rated-core", "core")
        environment = _rated_profile(main, "rated-environment", "environment")
        monkeypatch.setitem(main.registry.profiles, core.id, core)
        monkeypatch.setitem(main.registry.profiles, environment.id, environment)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        db.set_setting("rated_overlay_consent", "1")
        for profile_id in (core.id, environment.id):
            response = client.post(
                "/api/jobs",
                json={"profile": profile_id, "prompt": "a portrait"},
            )
            assert response.status_code == 400


def test_lora_and_backend_policy_apply_to_direct_ids(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main
    from app import db
    from app.backends import Backend
    from app.loras import LoraEntry

    lora_path = tmp_path / "overlay.safetensors"
    lora_path.write_bytes(b"lora")
    lora = LoraEntry(
        id="overlay-lora",
        repo="",
        file=lora_path.name,
        profiles=["sdxl_fast"],
        enabled=True,
        builtin=True,
        path=lora_path,
        rating="nsfw",
        origin="overlay",
    )
    backend = Backend(
        id="rated-environment",
        label="Rated environment",
        url="http://127.0.0.1:9",
        rating="nsfw",
        origin="environment",
        nsfw_allowed=True,
    )
    with TestClient(main.app) as client:
        monkeypatch.setitem(main.lora_registry.entries, lora.id, lora)
        monkeypatch.setitem(main.backends.backends, backend.id, backend)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        db.set_setting("rated_overlay_consent", "0")
        assert all(
            item["id"] != lora.id
            for item in client.get("/api/loras?profile=sdxl_fast").json()["loras"]
        )
        assert all(
            item["id"] != backend.id
            for item in client.get("/api/backends").json()["backends"]
        )

        db.set_setting("rated_overlay_consent", "1")
        assert any(
            item["id"] == lora.id
            for item in client.get("/api/loras?profile=sdxl_fast").json()["loras"]
        )
        assert all(
            item["id"] != backend.id
            for item in client.get("/api/backends").json()["backends"]
        )
        denied = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "a portrait",
                "backend": backend.id,
            },
        )
        assert denied.status_code == 400


def test_persisted_checkpoint_must_remain_publicly_selectable(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main
    from app import config, db, recipes

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    public_id = "public-checkpoint-job"
    rated_id = "rated-checkpoint-job"
    for job_id, checkpoint in (
        (public_id, "juggernautXL_ragnarok.safetensors"),
        (rated_id, "lustify.safetensors"),
    ):
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir()
        (output_dir / "out.png").write_bytes(f"{job_id}-bytes".encode())
        db.create_job({
            "id": job_id,
            "profile": "sdxl_photo",
            "prompt": "portrait",
            "params": {"checkpoint": checkpoint},
            "backend": "local",
            "status": "succeeded",
            "outputs": [f"{job_id}/out.png"],
        })
    recipes.save([
        {
            "id": "public-checkpoint",
            "name": "Public checkpoint",
            "profile": "sdxl_photo",
            "params": {"checkpoint": "juggernautXL_ragnarok.safetensors"},
            "loras": [],
        },
        {
            "id": "rated-checkpoint",
            "name": "Legacy rated checkpoint",
            "profile": "sdxl_photo",
            "params": {"checkpoint": "lustify.safetensors"},
            "loras": [],
        },
    ])

    with TestClient(main.app) as client:
        db.set_setting("rated_overlay_consent", "0")
        assert client.get(f"/api/jobs/{public_id}").status_code == 200
        assert client.get(f"/media/outputs/{public_id}/out.png").status_code == 200
        assert client.get(f"/api/jobs/{rated_id}").status_code == 404
        assert client.get(f"/media/outputs/{rated_id}/out.png").status_code == 404
        assert [
            item["id"] for item in client.get("/api/recipes").json()["recipes"]
        ] == ["public-checkpoint"]
        main._write_chat_catalog()
        catalog = json.loads(
            (config.CHAT_DIR / "catalog.json").read_text(encoding="utf-8")
        )
        assert [item["id"] for item in catalog["recipes"]] == ["public-checkpoint"]


def test_generated_upload_preserves_and_enforces_source_lineage(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import config, db, studio

    with TestClient(main.app) as client:
        profile = _rated_profile(main, "lineage-overlay", "overlay")
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        source_id = "lineage-source"
        output_dir = config.OUTPUT_DIR / source_id
        output_dir.mkdir()
        (output_dir / "out.png").write_bytes(b"rated-output")
        db.create_job({
            "id": source_id,
            "profile": profile.id,
            "prompt": "rated portrait",
            "backend": "local",
            "status": "succeeded",
        })
        db.update_job(source_id, outputs=[f"{source_id}/out.png"])
        ordinary_path = config.INPUT_DIR / "ordinary.png"
        ordinary_path.write_bytes(b"ordinary")
        ordinary = db.create_upload({
            "id": "ordinary-upload",
            "original_name": "ordinary.png",
            "stored_name": "ordinary.png",
            "path": str(ordinary_path),
            "mime": "image/png",
            "size": ordinary_path.stat().st_size,
            "kind": "image",
            "created_at": db.now_iso(),
        })
        project = db.create_project({
            "id": "lineage-project",
            "name": "Lineage project",
            "template": "free",
        })
        item = studio.add_items(project["id"], [{
            "kind": "panel",
            "label": "Reference",
            "prompt": "portrait",
        }])[0]

        db.set_setting("rated_overlay_consent", "1")
        response = client.post(f"/api/jobs/{source_id}/use-as-input")
        assert response.status_code == 200
        derived = response.json()
        upload = db.get_upload(derived["id"])
        assert upload["source_job_id"] == source_id
        assert upload["source_policy_rating"] == "nsfw"
        assert upload["source_policy_origin"] == "overlay"
        studio_upload = main._studio_output_upload(None, db.get_job(source_id))
        studio_record = db.get_upload(studio_upload["id"])
        assert studio_record["source_job_id"] == source_id
        assert studio_record["source_policy_rating"] == "nsfw"
        assert studio_record["source_policy_origin"] == "overlay"
        deleted = client.delete(f"/api/jobs/{source_id}?keep_files=true")
        assert deleted.status_code == 200
        assert client.get(f"/media/inputs/{derived['id']}").status_code == 200

        db.set_setting("rated_overlay_consent", "0")
        assert client.get(f"/media/outputs/{source_id}/out.png").status_code == 404
        assert client.get(f"/media/inputs/{derived['id']}").status_code == 404
        assert client.get(f"/media/inputs/{ordinary['id']}").status_code == 200
        assert [
            item["id"] for item in client.get("/api/uploads").json()["uploads"]
        ] == [ordinary["id"]]
        assert client.get(f"/api/uploads/{derived['id']}").status_code == 404
        assert client.get(f"/api/uploads/{ordinary['id']}").status_code == 200
        denied = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_edit",
                "prompt": "revise",
                "inputs": [derived["id"]],
            },
        )
        assert denied.status_code == 400
        assert (
            client.post(
                f"/api/studio/projects/{project['id']}/pins",
                json={"upload_id": derived["id"]},
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/api/studio/projects/{project['id']}/items/{item['id']}",
                json={"reference_ids": [derived["id"]]},
            ).status_code
            == 404
        )
        db.update_project_item(item["id"], reference_ids=[derived["id"]])
        assert client.get(f"/api/studio/projects/{project['id']}").status_code == 404
        public_job = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_edit",
                "prompt": "revise",
                "inputs": [ordinary["id"]],
            },
        )
        assert public_job.status_code == 200


def test_public_copied_reference_survives_deleted_source_history(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import config, db

    with TestClient(main.app) as client:
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        source_id = "public-source"
        output_dir = config.OUTPUT_DIR / source_id
        output_dir.mkdir()
        (output_dir / "out.png").write_bytes(b"public-output")
        db.create_job({
            "id": source_id,
            "profile": "sdxl_fast",
            "prompt": "lighthouse",
            "status": "succeeded",
            "backend": "local",
        })
        db.update_job(source_id, outputs=[f"{source_id}/out.png"])
        copied = client.post(f"/api/jobs/{source_id}/use-as-input").json()
        upload = db.get_upload(copied["id"])
        assert upload["source_policy_rating"] == "public"
        assert upload["source_policy_origin"] == "core"

        child = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_edit",
                "prompt": "add rain",
                "inputs": [copied["id"]],
            },
        )
        assert child.status_code == 200
        project = db.create_project({
            "id": "public-lineage",
            "name": "Public lineage",
            "template": "free",
            "settings": {"pins": [copied["id"]]},
        })
        deleted = client.delete(f"/api/jobs/{source_id}?keep_files=true")
        assert deleted.status_code == 200

        assert client.get(f"/media/inputs/{copied['id']}").status_code == 200
        assert copied["id"] in {
            item["id"] for item in client.get("/api/uploads").json()["uploads"]
        }
        assert client.get(f"/api/jobs/{child.json()['id']}").status_code == 200
        assert client.get(f"/api/studio/projects/{project['id']}").status_code == 200


def test_saved_rated_provenance_survives_live_metadata_relabel(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import config, db
    from app.jobs import JobManager

    with TestClient(main.app) as client:
        rated = _rated_profile(main, "mutable-overlay", "overlay")
        monkeypatch.setitem(main.registry.profiles, rated.id, rated)
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        db.set_setting("rated_overlay_consent", "1")

        queued = client.post(
            "/api/jobs",
            json={"profile": rated.id, "prompt": "rated portrait"},
        )
        assert queued.status_code == 200
        job_id = queued.json()["id"]
        admitted = db.get_job(job_id)
        assert admitted["policy_rating"] == "nsfw"
        assert admitted["policy_origin"] == "overlay"

        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir()
        (output_dir / "out.png").write_bytes(b"rated-output")
        db.update_job(
            job_id,
            status="succeeded",
            outputs=[f"{job_id}/out.png"],
        )
        copied = client.post(f"/api/jobs/{job_id}/use-as-input").json()
        upload = db.get_upload(copied["id"])
        assert upload["source_policy_rating"] == "nsfw"
        assert upload["source_policy_origin"] == "overlay"
        queued_again = client.post(
            "/api/jobs",
            json={"profile": rated.id, "prompt": "queued rated portrait"},
        ).json()
        queued_record = db.get_job(queued_again["id"])
        assert queued_record["policy_rating"] == "nsfw"
        assert queued_record["policy_origin"] == "overlay"

        monkeypatch.setitem(
            main.registry.profiles,
            rated.id,
            replace(rated, rating="public", origin="core"),
        )
        db.set_setting("rated_overlay_consent", "0")

        assert client.get(f"/api/jobs/{job_id}").status_code == 404
        assert client.get(f"/media/outputs/{job_id}/out.png").status_code == 404
        assert client.get(f"/media/inputs/{copied['id']}").status_code == 404
        assert copied["id"] not in {
            item["id"] for item in client.get("/api/uploads").json()["uploads"]
        }
        asyncio.run(
            JobManager(
                main.registry,
                main.backends,
                main.lora_registry,
            )._run(queued_record)
        )
        worker_failure = db.get_job(queued_again["id"])
        assert worker_failure["status"] == "failed"
        assert worker_failure["error_type"] == "RatingPolicyError"


@pytest.mark.parametrize("transition", ["before_execution", "before_submit"])
def test_worker_rejects_public_admission_escalated_to_rated(
    temp_db_for_api,
    monkeypatch,
    transition,
):
    import app.jobs as jobs
    import app.main as main
    from app import db
    from app.jobs import JobManager

    profile = replace(
        main.registry.profiles["sdxl_fast"],
        id=f"mutable-public-{transition}",
        rating="public",
        origin="core",
        enabled=True,
        requires_models=[],
    )
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(main.app) as client:
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        db.set_setting("rated_overlay_consent", "0")
        response = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "public at admission"},
        )
    job = db.get_job(response.json()["id"])
    assert job["policy_rating"] == "public"

    submitted = []

    class FakeClient:
        async def submit(self, workflow, client_id):
            submitted.append((workflow, client_id))
            return "unexpected"

    class FakeBackend:
        id = "local"
        url = "http://local"
        tier = "local"
        check_models = False
        is_local = True
        hourly_usd = 0.0

        def client(self):
            return FakeClient()

    resolves = []
    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: resolves.append(backend_id) or FakeBackend(),
    )

    def escalate():
        db.set_setting("rated_overlay_consent", "1")
        monkeypatch.setitem(
            main.registry.profiles,
            profile.id,
            replace(profile, rating="nsfw", origin="overlay"),
        )

    if transition == "before_execution":
        escalate()
    else:
        original_build = jobs.build_workflow

        def escalating_build(*args, **kwargs):
            workflow = original_build(*args, **kwargs)
            escalate()
            return workflow

        monkeypatch.setattr(jobs, "build_workflow", escalating_build)

    asyncio.run(JobManager(main.registry, main.backends, main.lora_registry)._run(job))

    failed = db.get_job(job["id"])
    assert failed["status"] == "failed"
    assert failed["error_type"] == "RatingPolicyError"
    assert failed["policy_rating"] == "public"
    assert failed["policy_origin"] == "core"
    assert submitted == []
    assert len(resolves) == (0 if transition == "before_execution" else 1)


def test_worker_executes_unchanged_public_admission(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db
    from app.jobs import JobManager

    profile = replace(
        main.registry.profiles["sdxl_fast"],
        id="unchanged-public-worker",
        rating="public",
        origin="core",
        enabled=True,
        requires_models=[],
    )
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(main.app) as client:
        monkeypatch.setitem(main.registry.profiles, profile.id, profile)
        response = client.post(
            "/api/jobs",
            json={"profile": profile.id, "prompt": "still public"},
        )
    job = db.get_job(response.json()["id"])

    submitted = []

    class FakeClient:
        async def submit(self, workflow, client_id):
            submitted.append((workflow, client_id))
            return "public-prompt"

    class FakeBackend:
        id = "local"
        url = "http://local"
        tier = "local"
        check_models = False
        is_local = True
        hourly_usd = 0.0

        def client(self):
            return FakeClient()

    monkeypatch.setattr(main.backends, "resolve", lambda backend_id: FakeBackend())
    worker = JobManager(main.registry, main.backends, main.lora_registry)

    async def monitor(*args, **kwargs):
        return {}, {}

    async def save_outputs(*args, **kwargs):
        return [f"{job['id']}/out.png"]

    monkeypatch.setattr(worker, "_monitor", monitor)
    monkeypatch.setattr(worker, "_save_outputs", save_outputs)
    asyncio.run(worker._run(job))

    succeeded = db.get_job(job["id"])
    assert succeeded["status"] == "succeeded"
    assert succeeded["policy_rating"] == "public"
    assert succeeded["policy_origin"] == "core"
    assert len(submitted) == 1


def test_assistant_context_rebuilds_and_gates_policy_linked_text(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main
    from app import config, db, studio

    async def stack_status():
        return {
            "on": False,
            "ready": False,
            "services": {
                "comfy": {"state": "stopped"},
                "llm": {"state": "stopped"},
            },
        }

    monkeypatch.setattr(main.stack_manager, "all_status", stack_status)
    monkeypatch.setattr(main.sysmon, "snapshot", lambda: {"ram": 1})
    overlay = _rated_profile(main, "assistant-denied", "overlay")
    monkeypatch.setitem(main.registry.profiles, overlay.id, overlay)
    denied_id = "denied-assistant-job"
    public_id = "public-assistant-job"
    for job_id, profile, message in (
        (public_id, "sdxl_fast", "public error"),
        (denied_id, overlay.id, "denied rated error"),
    ):
        db.create_job({
            "id": job_id,
            "profile": profile,
            "prompt": message,
            "backend": "local",
            "status": "failed",
            "error": message,
        })
    (config.LOG_DIR / "errors").mkdir(exist_ok=True)
    (config.LOG_DIR / "errors" / f"{public_id}.txt").write_text(
        "public operational detail",
        encoding="utf-8",
    )
    denied_path = config.LOG_DIR / "errors" / f"{denied_id}.txt"
    denied_path.write_text("denied rated error", encoding="utf-8")
    denied_path.touch()
    monkeypatch.setattr(main.stack, "STATE_DIR", tmp_path)
    (tmp_path / "comfyui.log").write_text(
        "service failure for denied rated fixture",
        encoding="utf-8",
    )
    denied_project = db.create_project({
        "id": "denied-project",
        "name": "Denied project",
        "template": "free",
        "settings": {"draft_profile": overlay.id},
    })
    public_project = studio.create_project("Public project", "free")
    db.set_setting("nsfw_enabled", "1")
    db.set_setting("rated_overlay_consent", "0")

    state = asyncio.run(main._live_ui_state({
        "view": "studio",
        "project_id": denied_project["id"],
        "project": denied_project["name"],
        "profile": overlay.id,
        "profile_name": overlay.name,
        "current_job": {
            "id": denied_id,
            "status": "failed",
            "profile": overlay.id,
            "error": "denied rated error",
        },
        "visible_text": "denied rated error in rendered browser content",
        "elements": [{
            "id": "job-error",
            "label": "denied rated error",
            "value": "denied rated error",
            "disabled": False,
            "tag": "div",
            "panel": "main",
        }],
        "prompt": "user-authored safe prompt",
    }, False))

    serialized = json.dumps(state)
    assert "denied rated error" not in serialized
    assert "denied-assistant-job" not in serialized
    assert "service failure for denied rated fixture" not in serialized
    assert "logs" not in state["diagnostics"]
    assert state["browser"]["prompt"] == "user-authored safe prompt"
    assert "current_job" not in state["browser"]
    assert "project_id" not in state["browser"]
    assert "profile" not in state["browser"]
    assert "visible_text" not in state["browser"]
    assert state["browser"]["elements"][0]["id"] == "job-error"
    assert "label" not in state["browser"]["elements"][0]
    assert "value" not in state["browser"]["elements"][0]
    assert state["diagnostics"]["last_error"]["path"].endswith(
        f"{public_id}.txt"
    )
    assert [item["id"] for item in state["recent_jobs"]] == [public_id]

    public_state = asyncio.run(main._live_ui_state({
        "view": "studio",
        "project_id": public_project["id"],
        "project": public_project["name"],
        "profile": "sdxl_fast",
        "profile_name": "SDXL",
        "current_job": {"id": public_id, "status": "failed"},
    }, False))
    assert public_state["browser"]["profile"] == "sdxl_fast"
    assert public_state["browser"]["project_id"] == public_project["id"]
    assert public_state["browser"]["current_job"]["id"] == public_id


def test_worker_rechecks_policy_before_any_upload_or_submit(
    temp_db_for_api,
    monkeypatch,
    tmp_path,
):
    import app.main as main
    from app import db
    from app.jobs import JobManager
    from app.loras import LoraEntry

    lora_path = tmp_path / "rated.safetensors"
    lora_path.write_bytes(b"rated-lora")
    lora = LoraEntry(
        id="queued-rated-lora",
        repo="",
        file=lora_path.name,
        profiles=["sdxl_fast"],
        enabled=True,
        builtin=True,
        path=lora_path,
        rating="nsfw",
        origin="overlay",
    )
    monkeypatch.setitem(main.lora_registry.entries, lora.id, lora)
    db.set_setting("rated_overlay_consent", "0")
    job = db.create_job({
        "id": "revoked-queued-job",
        "profile": "sdxl_fast",
        "prompt": "portrait",
        "params": {"loras": [{"id": lora.id, "weight": 0.8}]},
        "backend": "local",
        "status": "queued",
    })
    monkeypatch.setattr(
        main.backends,
        "resolve",
        lambda backend_id: (_ for _ in ()).throw(
            AssertionError("backend resolution must not run for a denied job")
        ),
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)

    asyncio.run(worker._run(job))

    failed = db.get_job(job["id"])
    assert failed["status"] == "failed"
    assert failed["error_type"] == "RatingPolicyError"
    assert "active content policy" in failed["error"]


def test_shipped_assets_keep_only_standard_profiles_and_models():
    from app import config
    from app.model_catalog import load_catalog
    from app.workflows import ProfileRegistry

    registry = ProfileRegistry()
    registry.reload()
    removed = {
        "flux2_klein",
        "qwen_turbo",
        "qwen_turbo_edit",
        "qwen_image_paid",
        "qwen_image_paid_edit",
        "qwen_image_paid_full",
    }
    assert removed.isdisjoint(registry.profiles)
    assert all(
        profile.rating in {"public", "sfw"}
        for profile in registry.profiles.values()
    )
    assert all(
        variant.rating in {"public", "sfw"}
        for bundle in load_catalog().bundles
        for variant in bundle.variants
    )

    shipped = [
        *(config.WORKFLOWS_DIR.glob("*/manifest.json")),
        config.ASSETS_DIR / "loras" / "registry.json",
    ]
    text = "\n".join(path.read_text(encoding="utf-8") for path in shipped).lower()
    for forbidden in ("lustify", "uncensored", "heretic", "no filter"):
        assert forbidden not in text
