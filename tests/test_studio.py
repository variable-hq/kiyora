from __future__ import annotations

import asyncio
import io
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, db, studio, studio_transfer


@pytest.fixture(autouse=True)
def _studio_profiles_ready():
    from app import main

    if not main.registry.profiles:
        main.registry.reload()


class FakeProfile:
    def __init__(self, profile_id: str = "sdxl_edit", max_inputs: int = 2,
                 input_kind: str = "image"):
        self.id = profile_id
        self._max_inputs = max_inputs
        self._input_kind = input_kind
        self.prompt_optional = False

    def max_inputs(self) -> int:
        return self._max_inputs

    def input_kind(self) -> str | None:
        return self._input_kind if self._max_inputs else None


def _upload(upload_id: str, kind: str = "image") -> dict:
    suffix = "png" if kind == "image" else "mp4"
    return db.create_upload({
        "id": upload_id,
        "original_name": f"{upload_id}.{suffix}",
        "stored_name": f"{upload_id}_{upload_id}.{suffix}",
        "path": f"/tmp/{upload_id}.{suffix}",
        "mime": "image/png" if kind == "image" else "video/mp4",
        "size": 10,
        "kind": kind,
        "created_at": db.now_iso(),
    })


def _anchor(**overrides):
    anchor = {
        "job_id": "a" * 32,
        "upload_id": "anchor-upload",
        "output": "a" * 32 + "/image.png",
        "media": "image",
        "prompt": "harbor at dusk",
        "negative": "blurry",
        "seed": 42,
        "profile": "sdxl_fast",
        "presets": {"quality": "standard"},
        "params": {"steps": 8, "cfg": 2},
        "loras": [{"id": "style-a", "weight": 0.7}],
        "lora_mode": "manual",
        "continuation": "edit",
        "locked_at": db.now_iso(),
    }
    anchor.update(overrides)
    return anchor


def test_project_crud_and_item_positions(temp_db):
    project = studio.create_project("Harbor Lights", "free")
    assert project["id"]
    assert project["stage"] == "draft"
    assert project["settings"]["draft_profile"] == "sdxl_fast"

    items = studio.add_items(project["id"], [
        {"kind": "panel", "label": "One", "prompt": "the pier"},
        {"kind": "panel", "label": "Two", "prompt": "the boat"},
    ])
    assert [item["position"] for item in items] == [0, 1]
    assert db.count_project_items(project["id"]) == 2

    updated = db.update_project(project["id"], name="Harbor", stage="locked")
    assert updated["name"] == "Harbor"
    assert updated["stage"] == "locked"

    asset = db.create_project_asset({
        "id": "cast" * 8,
        "project_id": project["id"],
        "name": "Mira",
        "role": "character",
        "prompt": "silver braid",
    })
    assert db.delete_project(project["id"]) is True
    assert db.get_project(project["id"]) is None
    assert db.list_project_items(project["id"]) == []
    assert db.get_project_asset(asset["id"]) is None


def test_lock_snapshots_anchor_and_stage(temp_db):
    project = studio.create_project("Lock me", "free")
    job = db.create_job({
        "id": "b" * 32,
        "profile": "sdxl_fast",
        "prompt": "brass lighthouse",
        "negative": "haze",
        "status": "succeeded",
        "params": {
            "seed": 7,
            "steps": 8,
            "presets": {"quality": "high"},
            "loras": [{"id": "style-b", "weight": 0.6}],
        },
        "outputs": ["b" * 32 + "/image.png"],
        "created_at": db.now_iso(),
    })
    upload = db.create_upload({
        "id": "u1",
        "original_name": "image.png",
        "stored_name": "u1_image.png",
        "path": "/tmp/u1_image.png",
        "mime": "image/png",
        "size": 10,
        "kind": "image",
        "created_at": db.now_iso(),
    })
    locked = studio.lock(project["id"], job, upload, "seed")
    assert locked["stage"] == "locked"
    assert locked["anchor"]["seed"] == 7
    assert locked["anchor"]["upload_id"] == "u1"
    assert locked["anchor"]["presets"] == {"quality": "high"}
    assert locked["anchor"]["loras"] == [{"id": "style-b", "weight": 0.6}]
    assert locked["anchor"]["lora_mode"] == "manual"
    assert locked["anchor"]["params"] == {"seed": 7, "steps": 8}
    assert locked["settings"]["continue_from"] == "seed"

    unlocked = studio.unlock(project["id"])
    assert unlocked["stage"] == "draft"
    assert unlocked["anchor"] == {}


def test_resolution_merges_and_orders_references(temp_db):
    _upload("anchor-upload")
    _upload("previous-upload")
    project = studio.create_project("Merge", "free", {
        "params": {"steps": 10},
        "presets": {"quality": "high"},
        "negative": "washed out",
        "loras": [{"id": "project-style", "weight": 0.5}],
        "reference_order": "anchor-first",
    })
    db.update_project(project["id"], anchor=_anchor())
    first = studio.add_items(project["id"], [{"kind": "panel", "prompt": "first"}])[0]
    db.update_project_item(first["id"], chosen_upload_id="previous-upload")
    second = studio.add_items(project["id"], [{
        "kind": "panel",
        "label": "second",
        "prompt": "a second panel",
        "params": {"steps": 14, "negative": "fog"},
    }])[0]

    project = db.get_project(project["id"])
    resolved = studio.resolve_generation(project, second, FakeProfile())
    assert resolved["profile"] == "sdxl_edit"
    assert resolved["prompt"] == "a second panel"
    assert resolved["negative"] == "fog"
    assert resolved["params"]["steps"] == 14
    assert resolved["params"]["cfg"] == 2
    assert resolved["params"]["seed"] == 42
    assert resolved["presets"] == {"quality": "high"}
    assert resolved["loras"] == [{"id": "project-style", "weight": 0.5}]
    assert resolved["lora_mode"] == "manual"
    assert resolved["reference_ids"] == ["anchor-upload", "previous-upload"]

    db.update_project(project["id"], settings={
        **project["settings"],
        "reference_order": "previous-first",
    })
    project = db.get_project(project["id"])
    resolved = studio.resolve_generation(project, second, FakeProfile())
    assert resolved["reference_ids"] == ["previous-upload", "anchor-upload"]


def test_resolution_inherits_anchor_presets_and_loras(temp_db):
    project = studio.create_project("Inherit", "free")
    db.update_project(project["id"], anchor=_anchor())
    item = studio.add_items(project["id"], [{"kind": "item", "prompt": "panel"}])[0]
    resolved = studio.resolve_generation(
        db.get_project(project["id"]),
        item,
        FakeProfile(max_inputs=0),
    )
    assert resolved["presets"] == {"quality": "standard"}
    assert resolved["loras"] == [{"id": "style-a", "weight": 0.7}]
    assert resolved["lora_mode"] == "manual"
    assert resolved["negative"] == "blurry"
    assert resolved["params"]["seed"] == 42


def test_resolution_respects_explicit_seed_and_random_mode(temp_db):
    project = studio.create_project("Seeds", "free")
    db.update_project(project["id"], anchor=_anchor())
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "panel",
        "params": {"seed": 99},
    }])[0]
    project = db.get_project(project["id"])
    assert studio.resolve_generation(project, item, FakeProfile(max_inputs=0))["params"]["seed"] == 99

    db.update_project(project["id"], settings={
        **project["settings"],
        "seed_mode": "random",
    })
    item = db.update_project_item(item["id"], params={})
    project = db.get_project(project["id"])
    assert studio.resolve_generation(project, item, FakeProfile(max_inputs=0))["params"]["seed"] == -1


def test_resolution_requires_a_reference_for_edit_profiles(temp_db):
    project = studio.create_project("No anchor", "free")
    item = studio.add_items(project["id"], [{"kind": "panel", "prompt": "panel"}])[0]
    try:
        studio.resolve_generation(project, item, FakeProfile(max_inputs=1))
    except studio.StudioError as exc:
        assert "needs a reference" in str(exc)
    else:  # pragma: no cover - guard
        raise AssertionError("expected StudioError")


def test_import_sessions_is_idempotent(temp_db):
    db.create_job({
        "id": "c" * 32,
        "profile": "sdxl_fast",
        "prompt": "clip one",
        "session": "coastline",
        "status": "succeeded",
        "created_at": db.now_iso(),
    })
    db.update_job("c" * 32, outputs=["c" * 32 + "/clip.mp4"])
    result = studio.import_sessions()
    imported = {entry["name"]: entry for entry in result["imported"]}
    assert "coastline" in imported
    project_id = imported["coastline"]["id"]
    assert db.get_job("c" * 32)["project_id"] == project_id
    imported_items = db.list_project_items(project_id)
    assert imported_items[0]["chosen_job_id"] == "c" * 32
    assert db.get_job("c" * 32)["item_id"] == imported_items[0]["id"]
    assert len(db.jobs_for_item(imported_items[0]["id"])) == 1
    assert db.get_project(project_id)["kind"] == "video"

    again = studio.import_sessions()
    assert again["imported"] == []
    assert "coastline" in again["skipped"]


def test_templates_are_loaded(temp_db):
    templates = {template["id"]: template for template in studio.load_templates()}
    assert set(templates) == {"single", "series", "edit", "clip", "clip_series"}
    assert {t["kind"] for t in templates.values() if t["id"] in {"clip", "clip_series"}} == {"video"}
    assert templates["single"]["items"] == [] and templates["clip"]["items"] == []
    assert all(t.get("draft_prompt") for k, t in templates.items() if k != "edit")
    for template_id in ("series", "clip_series"):
        assert all(item.get("prompt") for item in templates[template_id]["items"])
    assert all(t["samples"] == [] for t in templates.values())
    assert not any("rail_name" in t for k, t in templates.items() if k != "edit")


def test_legacy_template_ids_still_resolve(temp_db):
    for legacy, current in studio.LEGACY_TEMPLATE_IDS.items():
        assert studio.get_template(legacy)["id"] == current
    assert studio.get_template(studio.DEFAULT_TEMPLATE)["name"] == "Canvas"


def test_template_samples_only_expose_existing_files(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "present.png").write_bytes(b"png")
    nested = samples / "nested"
    nested.mkdir()
    (nested / "present.mp4").write_bytes(b"mp4")
    monkeypatch.setattr(config, "STUDIO_SAMPLES_DIR", samples)

    normalized = studio._normalize_samples([
        {"label": "Present", "file": "present.png"},
        {"label": "Missing", "file": "missing.png"},
        {
            "label": "Video",
            "media": "video",
            "file": "nested/present.mp4",
            "poster": "nested/missing.png",
        },
    ])

    assert normalized == [
        {
            "label": "Present",
            "media": "image",
            "url": "/studio-samples/present.png",
        },
        {
            "label": "Video",
            "media": "video",
            "url": "/studio-samples/nested/present.mp4",
        },
    ]


def test_template_samples_reject_outside_and_symlink_escapes(
    monkeypatch,
    tmp_path,
):
    samples = tmp_path / "samples"
    samples.mkdir()
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    (samples / "escape.png").symlink_to(outside)
    monkeypatch.setattr(config, "STUDIO_SAMPLES_DIR", samples)

    normalized = studio._normalize_samples([
        {"label": "Traversal", "file": "../outside.png"},
        {"label": "Symlink", "file": "escape.png"},
        {
            "label": "Poster",
            "file": "inside.png",
            "poster": "../outside.png",
        },
        {"label": "Absolute", "file": str(outside)},
    ])

    assert normalized == []


def test_template_samples_omit_only_invalid_poster(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "inside.png").write_bytes(b"inside")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"outside")
    monkeypatch.setattr(config, "STUDIO_SAMPLES_DIR", samples)

    normalized = studio._normalize_samples([{
        "label": "Inside",
        "file": "inside.png",
        "poster": "../outside.png",
    }])

    assert normalized == [{
        "label": "Inside",
        "media": "image",
        "url": "/studio-samples/inside.png",
    }]


def test_template_samples_omit_unresolvable_optional_refs(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "loop").symlink_to(samples / "loop")
    (samples / "valid.png").write_bytes(b"valid")
    monkeypatch.setattr(config, "STUDIO_SAMPLES_DIR", samples)

    normalized = studio._normalize_samples([
        {"label": "Loop", "file": "loop/image.png"},
        {"label": "NUL", "file": "bad\0name.png"},
        {
            "label": "Valid with bad poster",
            "file": "valid.png",
            "poster": "loop/poster.png",
        },
    ])

    assert normalized == [{
        "label": "Valid with bad poster",
        "media": "image",
        "url": "/studio-samples/valid.png",
    }]


def test_template_sample_urls_quote_reserved_path_components(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    reserved = samples / "nested #1"
    reserved.mkdir()
    (reserved / "front #1.png").write_bytes(b"reserved")
    monkeypatch.setattr(config, "STUDIO_SAMPLES_DIR", samples)

    normalized = studio._normalize_samples([{
        "label": "Reserved",
        "file": "nested #1/front #1.png",
    }])

    assert normalized == [{
        "label": "Reserved",
        "media": "image",
        "url": "/studio-samples/nested%20%231/front%20%231.png",
    }]


def test_starters_preserve_project_behavior(temp_db):
    character = studio.create_project("Character", "series")
    motion = studio.create_project("Motion", "clip_series")

    assert db.get_project(character["id"])["settings"]["description"]
    assert db.get_project(motion["id"])["settings"]["description"]
    assert len(db.list_project_items(character["id"])) == len(
        studio.get_template("series")["items"]
    )
    assert len(db.list_project_items(motion["id"])) == len(
        studio.get_template("clip_series")["items"]
    )


def test_new_project_templates_are_flat():
    source = (config.STATIC_DIR / "studio.js").read_text(encoding="utf-8")
    assert 'createElement("optgroup")' not in source
    assert 'ids: ["single", "series", "edit"]' in source
    assert 'ids: ["clip", "clip_series"]' in source
    assert "Create Your Own" not in source
    assert "renderStudioTemplates" not in source
    html = (config.TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    assert "studio-template-list" not in html
    assert "template?.samples || []" in source


def test_project_description_and_pins(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Pinned", "template": "series",
        }).json()
        assert project["settings"]["description"]
        assert project["pins"] == []

        upload = _upload("pin" + "0" * 29)
        pinned = client.post(f"/api/studio/projects/{project['id']}/pins", json={
            "upload_id": upload["id"],
        })
        assert pinned.status_code == 200, pinned.text
        assert [pin["id"] for pin in pinned.json()["pins"]] == [upload["id"]]

        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "view", "prompt": "front"}],
        }).json()["items"][0]
        job_id = "9" * 32
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "frame.png").write_bytes(b"frame")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "front",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/frame.png"])
        from_take = client.post(f"/api/studio/projects/{project['id']}/pins", json={
            "job_id": job_id,
        })
        assert from_take.status_code == 200, from_take.text
        pin_ids = [pin["id"] for pin in from_take.json()["pins"]]
        assert upload["id"] in pin_ids and len(pin_ids) == 2

        removed = client.delete(
            f"/api/studio/projects/{project['id']}/pins/{upload['id']}"
        )
        assert removed.status_code == 200
        assert [pin["id"] for pin in removed.json()["pins"]] != [upload["id"]]


def test_project_pins_fill_free_reference_slots(temp_db):
    project = studio.create_project("Pinned refs", "series")
    upload = _upload("pin" + "1" * 29)
    settings = dict(project["settings"])
    settings["pins"] = [upload["id"]]
    db.update_project(project["id"], settings=settings)
    project = db.get_project(project["id"])
    item = studio.add_items(project["id"], [{"kind": "view", "prompt": "front"}])[0]
    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=2), None)
    assert upload["id"] in resolved["reference_ids"]


def test_studio_api_round_trip(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        templates = client.get("/api/studio/templates").json()["templates"]
        assert {item["id"] for item in templates} >= {"single", "edit"}

        created = client.post("/api/studio/projects", json={
            "name": "Night Market",
            "template": "free",
        })
        assert created.status_code == 200
        project = created.json()
        assert project["name"] == "Night Market"

        added = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [
                {"kind": "panel", "label": "One", "prompt": "stalls"},
                {"kind": "panel", "label": "Two", "prompt": "lanterns"},
            ],
        }).json()
        assert [item["label"] for item in added["items"]] == ["One", "Two"]

        patched = client.patch(f"/api/studio/projects/{project['id']}", json={
            "name": "Night Market 2",
        }).json()
        assert patched["name"] == "Night Market 2"

        listed = client.get("/api/studio/projects").json()["projects"]
        assert listed[0]["item_count"] == 2

        deleted = client.delete(f"/api/studio/projects/{project['id']}").json()
        assert deleted["deleted"] == project["id"]
        assert client.get(f"/api/studio/projects/{project['id']}").status_code == 404


def test_studio_output_folder_follows_project_name(temp_db_for_api, monkeypatch):
    from app import main, media

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Night Market", "template": "free",
        }).json()
        drafted = client.post(f"/api/studio/projects/{project['id']}/draft", json={
            "prompt": "a lantern stall", "count": 1, "profile": "sdxl_fast",
        })
        assert drafted.status_code == 200, drafted.text
        job = drafted.json()["jobs"][0]
        row = db.get_job(job["id"])
        assert row["output_subdir"] == f"night-market-{job['id']}"

        folder = media.output_dir(job["id"], row["output_subdir"])
        assert folder.name == row["output_subdir"]
        (folder / "frame.png").write_bytes(b"frame")
        db.update_job(job["id"], outputs=[f"{row['output_subdir']}/frame.png"])

        assert main._job_output_dir(job["id"]) == folder
        served = client.get(f"/media/outputs/{row['output_subdir']}/frame.png")
        assert served.status_code == 200
        assert served.content == b"frame"


def test_studio_lock_and_accept_via_api(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Lock via API",
            "template": "free",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "panel", "label": "Panel", "prompt": "the dock"}],
        }).json()["items"][0]

        job_id = "d" * 32
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "image.png").write_bytes(b"png")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "the dock",
            "status": "succeeded",
            "params": {"seed": 11},
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])

        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": job_id,
            "continue_from": "edit",
        })
        assert locked.status_code == 200
        locked = locked.json()
        assert locked["stage"] == "locked"
        assert locked["anchor"]["seed"] == 11
        assert locked["anchor"]["upload_id"]
        assert locked["items"][0]["chosen_job_id"] == job_id

        accepted = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/accept",
            json={"job_id": job_id},
        )
        assert accepted.status_code == 200
        assert accepted.json()["stage"] == "producing"


def test_studio_rejects_foreign_take(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        first = client.post("/api/studio/projects", json={"name": "First"}).json()
        second = client.post("/api/studio/projects", json={"name": "Second"}).json()
        item = client.post(f"/api/studio/projects/{first['id']}/items", json={
            "items": [{"kind": "panel", "prompt": "panel"}],
        }).json()["items"][0]
        job_id = "e" * 32
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "panel",
            "status": "succeeded",
            "outputs": [f"{job_id}/image.png"],
            "project_id": second["id"],
            "created_at": db.now_iso(),
        })
        response = client.post(
            f"/api/studio/projects/{first['id']}/items/{item['id']}/accept",
            json={"job_id": job_id},
        )
        assert response.status_code == 404


def test_deleting_a_take_clears_the_chosen_reference(temp_db):
    project = studio.create_project("Deletes", "free")
    item = studio.add_items(project["id"], [{"kind": "item", "prompt": "panel"}])[0]
    job = db.create_job({
        "id": "5" * 32,
        "profile": "sdxl_fast",
        "prompt": "panel",
        "status": "succeeded",
        "project_id": project["id"],
        "item_id": item["id"],
        "created_at": db.now_iso(),
    })
    db.update_project_item(
        item["id"],
        chosen_job_id=job["id"],
        chosen_upload_id="upload-1",
    )
    assert db.delete_job(job["id"]) is True
    refreshed = db.get_project_item(item["id"])
    assert refreshed["chosen_job_id"] is None
    assert refreshed["chosen_upload_id"] is None


def test_studio_view_is_wired(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="view-studio"' in html
        assert 'id="view-create"' in html
        assert 'id="create-panel-recipes"' in html
        assert 'id="recipes-tray"' not in html
        assert 'id="studio-modal"' not in html
        assert 'id="session"' not in html
        assert 'id="studio-project-list"' in html
        assert 'id="studio-project-media"' in html
        assert 'id="studio-template-samples"' in html
        assert 'id="studio-board"' in html
        assert 'id="studio-inspector-body"' in html
        assert 'id="view-switch"' in html
        assert 'id="view-studio-btn"' in html
        assert 'id="btn-studio"' not in html
        assert 'id="studio-legacy"' not in html
        assert 'id="studio-rename-project"' not in html
        assert 'id="btn-import-sessions"' not in html
        assert "/static/studio.js" in html
        assert client.get("/static/studio.js").status_code == 200
        assert client.get("/static/app.css").status_code == 200
        templates = client.get("/api/studio/templates").json()["templates"]
        starters = {
            item["id"]: item
            for item in templates
            if item["id"] in {"series", "clip_series"}
        }
        assert set(starters) == {"series", "clip_series"}
        assert all(item["samples"] == [] for item in starters.values())


def test_studio_draft_and_produce_jobs(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get

    def get_without_model_check(profile_id, check_models=True):
        return original_get(profile_id, check_models=False)

    monkeypatch.setattr(main.registry, "get", get_without_model_check)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Draft flow",
            "template": "free",
        }).json()
        drafted = client.post(f"/api/studio/projects/{project['id']}/draft", json={
            "prompt": "a brass lighthouse at dusk",
            "count": 2,
            "profile": "sdxl_fast",
        })
        assert drafted.status_code == 200
        payload = drafted.json()
        assert len(payload["jobs"]) == 2
        seeds = {job["params"]["seed"] for job in payload["jobs"]}
        assert len(seeds) == 2
        assert all(int(seed) >= 0 for seed in seeds)
        item_id = payload["item"]["id"]
        assert len(db.jobs_for_item(item_id)) == 2

        output_dir = config.OUTPUT_DIR / ("a" * 32)
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "image.png").write_bytes(b"png")
        anchor_id = "a" * 32
        db.create_job({
            "id": anchor_id,
            "profile": "sdxl_fast",
            "prompt": "a brass lighthouse at dusk",
            "status": "succeeded",
            "params": {"seed": 5},
            "project_id": project["id"],
            "item_id": item_id,
            "created_at": db.now_iso(),
        })
        db.update_job(anchor_id, outputs=[f"{anchor_id}/image.png"])
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": anchor_id,
        })
        assert locked.status_code == 200

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item_id}/generate",
            json={},
        )
        assert produced.status_code == 200
        job = produced.json()
        assert job["profile"] == "flux3_edit"
        assert [item["id"] for item in job["inputs"]]
        assert job["inputs"][0]["id"] == locked.json()["anchor"]["upload_id"]

        revised = client.post(
            f"/api/studio/projects/{project['id']}/items/{item_id}/revise",
            json={"revision": "warmer light"},
        )
        assert revised.status_code == 200
        assert "warmer light" in revised.json()["prompt"]


def test_studio_lock_rejects_video_takes_in_image_projects(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Video lock"}).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "item", "prompt": "clip"}],
        }).json()["items"][0]
        job_id = "1" * 32
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "clip.mp4").write_bytes(b"mp4")
        db.create_job({
            "id": job_id,
            "profile": "wan_t2v",
            "prompt": "clip",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/clip.mp4"])
        response = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": job_id,
        })
        assert response.status_code == 400
        assert "must be a still" in response.json()["detail"]


def _video_job(job_id: str, project_id: str, item_id: str, name: str = "clip.mp4",
               params: dict | None = None) -> None:
    output_dir = config.OUTPUT_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / name).write_bytes(b"mp4")
    db.create_job({
        "id": job_id,
        "profile": "wan_t2v",
        "prompt": "clip",
        "status": "succeeded",
        "params": params or {},
        "project_id": project_id,
        "item_id": item_id,
        "created_at": db.now_iso(),
    })
    db.update_job(job_id, outputs=[f"{job_id}/{name}"])


def test_video_project_drafts_locks_and_restyles(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Clip flow", "template": "clip",
        }).json()
        assert project["kind"] == "video"
        assert project["settings"]["draft_profile"] == "wan_t2v"
        assert project["output_media"] == "video"

        drafted = client.post(f"/api/studio/projects/{project['id']}/draft", json={
            "prompt": "a lantern swinging on a pier",
            "count": 1,
            "profile": "wan_t2v",
        })
        assert drafted.status_code == 200
        assert drafted.json()["jobs"][0]["profile"] == "wan_t2v"
        item_id = drafted.json()["item"]["id"]

        clip_id = "c" * 32
        _video_job(clip_id, project["id"], item_id)
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": clip_id,
        })
        assert locked.status_code == 200, locked.text
        anchor = locked.json()["anchor"]
        assert anchor["media"] == "video"
        assert anchor["output"].endswith("clip.mp4")

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item_id}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        job = produced.json()
        assert job["profile"] == "vace_edit"
        assert job["inputs"][0]["id"] == anchor["upload_id"]


def test_video_project_animates_a_locked_still(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Animate", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "the pier at dawn"}],
        }).json()["items"][0]
        still_id = "d" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "sdxl_fast",
            "prompt": "the pier at dawn",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id,
        })
        assert locked.status_code == 200, locked.text
        assert locked.json()["anchor"]["media"] == "image"

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        job = produced.json()
        assert job["profile"] == "wan_i2v"
        assert job["inputs"][0]["id"] == locked.json()["anchor"]["upload_id"]


def test_rekinded_image_project_animates_its_locked_still(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Grown into video", "template": "free",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "the pier at dawn"}],
        }).json()["items"][0]
        still_id = "f" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "sdxl_fast",
            "prompt": "the pier at dawn",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id,
        })
        assert locked.status_code == 200, locked.text
        rekinded = client.patch(f"/api/studio/projects/{project['id']}", json={
            "kind": "video",
        })
        assert rekinded.status_code == 200, rekinded.text
        assert rekinded.json()["output_media"] == "video"

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        job = produced.json()
        assert job["profile"] == "wan_i2v"
        assert job["inputs"][0]["id"] == locked.json()["anchor"]["upload_id"]


def test_video_project_seed_mode_reuses_the_prompt_and_seed(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Seed clips", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": ""}],
        }).json()["items"][0]
        clip_id = "e" * 32
        _video_job(clip_id, project["id"], item["id"], params={"seed": 21})
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": clip_id, "continue_from": "seed",
        })
        assert locked.status_code == 200, locked.text

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        job = produced.json()
        assert job["profile"] == "wan_t2v"
        assert job["params"]["seed"] == 21
        assert job["inputs"] == []


def test_studio_seed_mode_on_a_still_anchor_rerolls_text_to_video(
    temp_db_for_api, monkeypatch,
):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Seed still", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "the pier at dawn"}],
        }).json()["items"][0]
        still_id = "9" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "sdxl_fast",
            "prompt": "the pier at dawn",
            "status": "succeeded",
            "params": {"seed": 33},
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        locked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id, "continue_from": "seed",
        })
        assert locked.status_code == 200, locked.text

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        job = produced.json()
        assert job["profile"] == "wan_t2v"
        assert job["params"]["seed"] == 33
        assert job["inputs"] == []


def test_relocking_a_clip_after_an_animate_lock_falls_back_to_edit(
    temp_db_for_api,
):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Stale animate", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "pier"}],
        }).json()["items"][0]
        still_id = "7" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "sdxl_fast",
            "prompt": "pier",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        animated = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id, "continue_from": "animate",
        })
        assert animated.status_code == 200, animated.text
        assert client.post(
            f"/api/studio/projects/{project['id']}/unlock",
        ).status_code == 200

        clip_id = "8" * 32
        _video_job(clip_id, project["id"], item["id"])
        relocked = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": clip_id,
        })
        assert relocked.status_code == 200, relocked.text
        assert relocked.json()["anchor"]["continuation"] == "edit"


def test_anchor_geometry_outside_the_target_profile_is_dropped(
    temp_db_for_api, monkeypatch,
):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Big still", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "pier"}],
        }).json()["items"][0]
        still_id = "6" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "flux3_klein",
            "prompt": "pier",
            "status": "succeeded",
            "params": {"width": 1328, "height": 1328, "steps": 6, "cfg": 4.5, "seed": 5},
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        assert client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id,
        }).status_code == 200

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        params = produced.json()["params"]
        assert int(params["width"]) <= 1280
        assert int(params["height"]) <= 1280
        assert params["steps"] == 6
        assert params["cfg"] == 4.5
        assert params["seed"] == 5


def test_anchor_presets_without_a_target_option_are_dropped(
    temp_db_for_api, monkeypatch,
):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "High still", "template": "clip",
        }).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot", "prompt": "pier"}],
        }).json()["items"][0]
        still_id = "5" * 32
        output_dir = config.OUTPUT_DIR / still_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "still.png").write_bytes(b"png")
        db.create_job({
            "id": still_id,
            "profile": "sdxl_fast",
            "prompt": "pier",
            "status": "succeeded",
            "params": {"presets": {"quality": "high", "aspect": "16:9"}},
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(still_id, outputs=[f"{still_id}/still.png"])
        assert client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": still_id,
        }).status_code == 200

        produced = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate", json={},
        )
        assert produced.status_code == 200, produced.text
        presets = produced.json()["params"].get("presets") or {}
        assert presets.get("quality") != "high"
        assert presets.get("aspect") == "16:9"


def test_studio_stitch_joins_accepted_clips(temp_db_for_api, monkeypatch):
    from app import main

    async def fake_stitch(job_ids, *, fps=None):
        return {
            "id": "stitch1",
            "path": "stitched/stitch1.mp4",
            "url": "/media/outputs/stitched/stitch1.mp4",
            "clips": len(job_ids),
            "duration_s": 4.2,
            "width": 848,
            "height": 480,
            "bytes": 100,
            "source_jobs": list(job_ids),
        }

    monkeypatch.setattr(main.stitch, "stitch", fake_stitch)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Join", "template": "clip",
        }).json()
        items = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "shot"}, {"kind": "shot"}],
        }).json()["items"]
        for job_id, item in zip(("f" * 32, "g" * 32), items, strict=True):
            _video_job(job_id, project["id"], item["id"])
            accepted = client.post(
                f"/api/studio/projects/{project['id']}/items/{item['id']}/accept",
                json={"job_id": job_id},
            )
            assert accepted.status_code == 200

        result = client.post(f"/api/studio/projects/{project['id']}/stitch")
        assert result.status_code == 200, result.text
        payload = result.json()
        assert payload["stitch"]["clips"] == 2
        assert payload["stitch"]["source_jobs"] == ["f" * 32, "g" * 32]
        assert payload["project"]["stage"] == "done"
        assert payload["project"]["settings"]["last_stitch"]["url"].endswith(".mp4")


def test_studio_stitch_needs_two_clips(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Too short", "template": "clip",
        }).json()
        response = client.post(f"/api/studio/projects/{project['id']}/stitch")
        assert response.status_code == 400
        assert "two" in response.json()["detail"]


def test_resolution_skips_references_of_the_wrong_media(temp_db):
    _upload("anchor-upload", "video")
    project = studio.create_project("Clips", "video")
    db.update_project(project["id"], anchor=_anchor(
        media="video", output="a" * 32 + "/clip.mp4",
    ))
    item = studio.add_items(project["id"], [{"kind": "shot", "prompt": ""}])[0]
    project = db.get_project(project["id"])

    clip_profile = FakeProfile("vace_edit", max_inputs=1, input_kind="video")
    resolved = studio.resolve_generation(project, item, clip_profile)
    assert resolved["reference_ids"] == ["anchor-upload"]

    explicit = studio.resolve_generation(
        project, item, clip_profile, reference_ids=["anchor-upload"],
    )
    assert explicit["reference_ids"] == ["anchor-upload"]

    still_profile = FakeProfile("flux3_edit", max_inputs=2, input_kind="image")
    with pytest.raises(studio.StudioError):
        studio.resolve_generation(project, item, still_profile)

    with pytest.raises(studio.StudioError):
        studio.resolve_generation(
            project, item, clip_profile, reference_ids=["not-a-video"],
        )


def test_templates_ship_sequences():
    templates = {template["id"]: template for template in studio.load_templates()}
    assert {"single", "series", "clip_series"} <= set(templates)
    assert templates["series"]["kind"] == "image"
    assert templates["series"]["layout"] == "strip"
    assert templates["series"]["settings"]["reference_order"] == "previous-first"
    assert len(templates["series"]["items"]) >= 3
    assert templates["single"]["layout"] == "grid"
    assert templates["clip_series"]["kind"] == "video"
    assert templates["clip_series"]["layout"] == "shots"
    assert templates["clip_series"]["settings"]["draft_profile"] == "wan_t2v"
    for old in ("character_sheet", "environment", "storyboard"):
        assert studio.get_template(old)["id"] == "series"
    for old in ("shot_sequence", "motion_cycle"):
        assert studio.get_template(old)["id"] == "clip_series"


def test_create_from_template_materialises_items(temp_db):
    project = studio.create_project("Strip", "series")
    items = db.list_project_items(project["id"])
    assert project["kind"] == "image"
    assert items[0]["label"] == "Wide"
    assert items[0]["prompt"].startswith("the same subject")


def test_studio_batch_adds_items_and_takes(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Batch"}).json()
        added = client.post(f"/api/studio/projects/{project['id']}/batch", json={
            "prompts": "one\ntwo\n\n three ",
        })
        assert added.status_code == 200, added.text
        payload = added.json()
        assert [item["prompt"] for item in payload["items"]] == ["one", "two", "three"]
        assert payload["jobs"] == []

        generated = client.post(f"/api/studio/projects/{project['id']}/batch", json={
            "prompts": ["four", "five"],
            "generate": True,
        })
        assert generated.status_code == 200, generated.text
        jobs = generated.json()["jobs"]
        assert len(jobs) == 2
        assert {job["profile"] for job in jobs} == {"sdxl_fast"}
        for job in jobs:
            assert db.get_job(job["id"])["item_id"]

        empty = client.post(f"/api/studio/projects/{project['id']}/batch", json={
            "prompts": "  \n ",
        })
        assert empty.status_code == 400


def test_studio_exports_sheet_and_zip(temp_db_for_api):
    import zipfile

    from PIL import Image

    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Exports", "template": "series",
        }).json()
        items = project["items"][:2]
        for index, item in enumerate(items):
            job_id = str(index + 1) * 32
            output_dir = config.OUTPUT_DIR / job_id
            output_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (96, 48), (30 * (index + 1), 60, 90)).save(
                output_dir / "frame.png",
            )
            db.create_job({
                "id": job_id,
                "profile": "sdxl_fast",
                "prompt": item["prompt"] or "panel",
                "status": "succeeded",
                "project_id": project["id"],
                "item_id": item["id"],
                "created_at": db.now_iso(),
            })
            db.update_job(job_id, outputs=[f"{job_id}/frame.png"])
            accepted = client.post(
                f"/api/studio/projects/{project['id']}/items/{item['id']}/accept",
                json={"job_id": job_id},
            )
            assert accepted.status_code == 200

        sheet = client.post(f"/api/studio/projects/{project['id']}/export", json={
            "format": "sheet",
        })
        assert sheet.status_code == 200, sheet.text
        sheet_payload = sheet.json()
        assert sheet_payload["format"] == "sheet"
        assert sheet_payload["items"] == 2
        sheet_path = config.OUTPUT_DIR / sheet_payload["path"]
        with Image.open(sheet_path) as image:
            assert image.width >= 96
        kept = sheet_payload["project"]["settings"]["exports"]["sheet"]
        assert kept["path"] == sheet_payload["path"]

        again = client.post(f"/api/studio/projects/{project['id']}/export", json={
            "format": "sheet",
        })
        assert again.status_code == 200
        assert not sheet_path.exists(), "the previous sheet should be replaced"
        new_path = config.OUTPUT_DIR / again.json()["path"]
        assert new_path.is_file()

        bundle = client.post(f"/api/studio/projects/{project['id']}/export", json={
            "format": "zip",
        })
        assert bundle.status_code == 200, bundle.text
        zip_payload = bundle.json()
        assert zip_payload["items"] == 2
        with zipfile.ZipFile(config.OUTPUT_DIR / zip_payload["path"]) as archive_file:
            assert len(archive_file.namelist()) == 2

        deleted = client.delete(f"/api/studio/projects/{project['id']}")
        assert deleted.status_code == 200
        assert not new_path.exists(), "exports go away with their project"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is required")
def test_studio_slideshow_export(temp_db_for_api):
    from PIL import Image

    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Slides", "template": "series",
        }).json()
        for index, item in enumerate(project["items"][:2]):
            job_id = str(index + 3) * 32
            output_dir = config.OUTPUT_DIR / job_id
            output_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (64, 64), (40, 90 * (index + 1), 120)).save(
                output_dir / "frame.png",
            )
            db.create_job({
                "id": job_id,
                "profile": "sdxl_fast",
                "prompt": item["prompt"] or "panel",
                "status": "succeeded",
                "project_id": project["id"],
                "item_id": item["id"],
                "created_at": db.now_iso(),
            })
            db.update_job(job_id, outputs=[f"{job_id}/frame.png"])
            accepted = client.post(
                f"/api/studio/projects/{project['id']}/items/{item['id']}/accept",
                json={"job_id": job_id},
            )
            assert accepted.status_code == 200

        clip = client.post(f"/api/studio/projects/{project['id']}/export", json={
            "format": "mp4", "seconds": 0.3,
        })
        assert clip.status_code == 200, clip.text
        payload = clip.json()
        path = config.OUTPUT_DIR / payload["path"]
        assert path.is_file() and path.stat().st_size > 0
        assert payload["duration_s"] == 0.6
        assert payload["project"]["settings"]["exports"]["mp4"]["format"] == "mp4"


def test_studio_exports_need_accepted_takes(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Empty"}).json()
        for fmt in ("sheet", "zip", "mp4"):
            response = client.post(
                f"/api/studio/projects/{project['id']}/export", json={"format": fmt},
            )
            assert response.status_code == 400, fmt
        bad = client.post(
            f"/api/studio/projects/{project['id']}/export", json={"format": "pdf"},
        )
        assert bad.status_code == 400
        assert "format" in bad.json()["detail"]


def test_accept_without_anchor_keeps_draft(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "No anchor"}).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "item", "prompt": "panel"}],
        }).json()["items"][0]
        job_id = "2" * 32
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "image.png").write_bytes(b"png")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "panel",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])
        accepted = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/accept",
            json={"job_id": job_id},
        )
        assert accepted.status_code == 200
        assert accepted.json()["stage"] == "draft"


def test_relock_reuses_the_registered_upload(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Reuse"}).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "item", "prompt": "panel"}],
        }).json()["items"][0]
        job_id = "3" * 32
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "image.png").write_bytes(b"png")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "panel",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])
        first = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": job_id,
        }).json()
        second = client.post(f"/api/studio/projects/{project['id']}/lock", json={
            "job_id": job_id,
        }).json()
        assert first["anchor"]["upload_id"] == second["anchor"]["upload_id"]
        assert len(db.list_uploads(limit=10)) == 1


def test_item_update_rejects_bad_params(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Validate"}).json()
        item = client.post(f"/api/studio/projects/{project['id']}/items", json={
            "items": [{"kind": "item", "prompt": "panel"}],
        }).json()["items"][0]
        response = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}",
            json={"params": "not-an-object"},
        )
        assert response.status_code == 400


def test_delete_project_can_remove_files(temp_db_for_api):
    from app import config as settings
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Remove"}).json()
        job_id = "4" * 32
        output_dir = settings.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / "image.png"
        output.write_bytes(b"png")
        thumb = settings.DATA_DIR / "thumbnails" / f"{job_id}.jpg"
        thumb.parent.mkdir(parents=True, exist_ok=True)
        thumb.write_bytes(b"jpg")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "panel",
            "status": "succeeded",
            "project_id": project["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/image.png"])

        response = client.delete(
            f"/api/studio/projects/{project['id']}?keep_jobs=false",
        )
        assert response.status_code == 200
        assert db.get_job(job_id) is None
        assert not output.exists()
        assert not thumb.exists()


def test_project_delete_keeps_jobs_by_default(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={"name": "Keep jobs"}).json()
        job_id = "f" * 32
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "kept",
            "status": "succeeded",
            "project_id": project["id"],
            "created_at": db.now_iso(),
        })
        client.delete(f"/api/studio/projects/{project['id']}")
        kept = db.get_job(job_id)
        assert kept is not None
        assert kept["project_id"] is None


def test_cast_prompts_and_references_merge_into_resolution(temp_db):
    project = studio.create_project("Cast", "free")
    _upload("anchor-upload")
    _upload("mira-upload")
    project = db.update_project(project["id"], anchor=_anchor())
    asset = db.create_project_asset({
        "id": "cast" * 8,
        "project_id": project["id"],
        "name": "Mira",
        "role": "character",
        "prompt": "silver braid, green coat",
        "negative": "hat",
        "upload_id": "mira-upload",
    })
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "on the pier",
        "asset_ids": [asset["id"]],
    }])[0]
    assert item["asset_ids"] == [asset["id"]]

    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=2))
    assert "on the pier" in resolved["prompt"]
    assert "silver braid, green coat" in resolved["prompt"]
    assert "blurry" in resolved["negative"] and "hat" in resolved["negative"]
    assert resolved["reference_ids"] == ["anchor-upload", "mira-upload"]

    # Asset references fill free slots only, and never outrank the anchor.
    tight = studio.resolve_generation(project, item, FakeProfile(max_inputs=1))
    assert tight["reference_ids"] == ["anchor-upload"]

    # A video profile ignores a still cast reference but still takes its prompt.
    _upload("clip-upload", "video")
    video_project = {
        **project,
        "anchor": {
            **_anchor(),
            "upload_id": "clip-upload",
            "output": "clip.mp4",
            "media": "video",
        },
    }
    clip = studio.resolve_generation(
        video_project,
        {**item, "asset_ids": [asset["id"]]},
        FakeProfile("vace_edit", max_inputs=1, input_kind="video"),
    )
    assert clip["reference_ids"] == ["clip-upload"]
    assert "silver braid" in clip["prompt"]


def test_deleting_an_asset_detaches_it_from_items(temp_db):
    project = studio.create_project("Cast cleanup", "free")
    asset = db.create_project_asset({
        "id": "cast" * 8,
        "project_id": project["id"],
        "name": "Style",
        "role": "style",
        "prompt": "ink wash",
    })
    item = studio.add_items(project["id"], [{
        "prompt": "temple",
        "asset_ids": [asset["id"]],
    }])[0]
    assert db.delete_project_asset(asset["id"]) is True
    assert db.get_project_asset(asset["id"]) is None
    assert db.get_project_item(item["id"])["asset_ids"] == []
    assert db.list_project_assets(project["id"]) == []


def test_asset_api_round_trip(temp_db_for_api):
    from app.main import app

    _upload("cast-upload")
    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Cast API", "template": "series",
        }).json()
        item = project["items"][0]
        created = client.post(f"/api/studio/projects/{project['id']}/assets", json={
            "name": "Mira",
            "role": "character",
            "prompt": "silver braid",
            "upload_id": "cast-upload",
        })
        assert created.status_code == 200, created.text
        detail = created.json()
        assert detail["assets"][0]["name"] == "Mira"
        asset_id = detail["assets"][0]["id"]

        updated = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}",
            json={"asset_ids": [asset_id]},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["asset_ids"] == [asset_id]

        renamed = client.post(
            f"/api/studio/projects/{project['id']}/assets/{asset_id}",
            json={"name": "Mira V2", "role": "style"},
        )
        assert renamed.status_code == 200
        assert renamed.json()["assets"][0]["name"] == "Mira V2"

        # A cast member cannot be borrowed from another project.
        other = client.post("/api/studio/projects", json={
            "name": "Other", "template": "series",
        }).json()
        foreign = client.post(
            f"/api/studio/projects/{other['id']}/items/{other['items'][0]['id']}",
            json={"asset_ids": [asset_id]},
        )
        assert foreign.status_code == 400

        dropped = client.delete(
            f"/api/studio/projects/{project['id']}/assets/{asset_id}",
        )
        assert dropped.status_code == 200
        assert dropped.json()["assets"] == []
        assert dropped.json()["items"][0]["asset_ids"] == []


def test_studio_ui_snapshot_describes_the_open_project(temp_db):
    from app import main

    project = studio.create_project("Snapshot", "comic")
    asset = db.create_project_asset({
        "id": "cast" * 8,
        "project_id": project["id"],
        "name": "Mira",
        "role": "character",
        "prompt": "silver braid",
        "upload_id": "mira-upload",
    })
    item = db.list_project_items(project["id"])[0]
    db.update_project_item(item["id"], asset_ids=[asset["id"]], chosen_job_id="abc")

    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["name"] == "Snapshot"
    assert snapshot["template"] == "series"
    assert snapshot["item_count"] == 4
    assert snapshot["accepted_count"] == 1
    assert snapshot["selected_item"]["id"] == item["id"]
    assert snapshot["selected_item"]["assets"] == ["Mira"]
    assert snapshot["assets"][0]["role"] == "character"
    assert len(snapshot["board"]) == 4
    assert "anchor" not in snapshot


def test_studio_ui_snapshot_reports_selected_area_without_points(temp_db):
    import json

    from app import main

    _file_upload("area-src", "area.png")
    project = studio.create_project("Area snapshot", "edit")
    item = studio.add_items(project["id"], [{
        "kind": "edit",
        "label": "Scene",
        "reference_ids": ["area-src"],
    }])[0]
    region = {
        "shape": "lasso",
        "points": [[0.2, 0.3], [0.7, 0.3], [0.2, 0.8]],
        "x": 0.2,
        "y": 0.3,
        "w": 0.5,
        "h": 0.5,
        "source": "upload:area-src",
    }
    db.update_project_item(item["id"], params={"region": region})
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["area"] == {
        "shape": "lasso",
        "w": 0.5,
        "h": 0.5,
        "stale": False,
    }
    assert "points" not in json.dumps(snapshot)


def test_studio_ui_snapshot_area_is_none_without_region(temp_db):
    from app import main

    project = studio.create_project("Plain snapshot", "comic")
    item = db.list_project_items(project["id"])[0]
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["area"] is None


def test_studio_ui_snapshot_flags_stale_area(temp_db):
    from app import main

    _file_upload("current-src", "current.png")
    _file_upload("old-src", "old.png")
    project = studio.create_project("Stale area", "edit")
    item = studio.add_items(project["id"], [{
        "kind": "edit",
        "label": "Scene",
        "reference_ids": ["current-src"],
    }])[0]
    region = {
        "shape": "rect",
        "x": 0.1,
        "y": 0.1,
        "w": 0.4,
        "h": 0.4,
        "source": "upload:old-src",
    }
    db.update_project_item(item["id"], params={"region": region})
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["area"]["stale"] is True


def test_studio_detail_area_source_follows_chosen_take(temp_db):
    from app import main

    _file_upload("drawn-source", "drawn.png")
    project = studio.create_project("Area source", "edit")
    item = studio.add_items(project["id"], [{
        "kind": "edit",
        "label": "Scene",
        "reference_ids": ["drawn-source"],
    }])[0]
    region = {
        "shape": "rect",
        "x": 0.1,
        "y": 0.1,
        "w": 0.4,
        "h": 0.4,
        "source": "upload:drawn-source",
    }
    db.update_project_item(item["id"], params={"region": region})

    detail = main._studio_detail(project["id"])
    assert detail["items"][0]["area_source"] == {
        "key": "upload:drawn-source",
        "url": "/media/inputs/drawn-source",
    }
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["area"]["stale"] is False

    take_id = "e" * 32
    db.create_job({
        "id": take_id,
        "profile": "sdxl_edit",
        "prompt": "take",
        "status": "succeeded",
        "backend": "local",
        "project_id": project["id"],
        "item_id": item["id"],
        "created_at": db.now_iso(),
    })
    db.update_job(take_id, outputs=[f"{take_id}/out.png"])
    db.update_project_item(item["id"], chosen_job_id=take_id)

    detail = main._studio_detail(project["id"])
    assert detail["items"][0]["area_source"] == {
        "key": f"job:{take_id}",
        "url": f"/media/outputs/{take_id}/out.png",
    }
    assert detail["items"][0]["area_source"]["key"] != region["source"]
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["area"]["stale"] is True


def test_studio_ui_snapshot_includes_selected_item_style(temp_db):
    from app import main

    project = studio.create_project("Styled snapshot", "free")
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "a lantern",
        "params": {"style": "anime {prompt}"},
    }])[0]
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["style"] == "anime {prompt}"


def test_studio_snapshot_includes_palette(temp_db):
    from app import main

    project = studio.create_project(
        "Palette snapshot", "single", {"palette": {"preset": "nordic"}},
    )
    item = studio.add_items(project["id"], [{"prompt": "a lantern"}])[0]
    expected = {
        "preset": "nordic",
        "include": studio.color_palette.PRESETS["nordic"]["include"],
        "avoid": studio.color_palette.PRESETS["nordic"]["avoid"],
        "strength": 35,
        "apply": "both",
    }
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["palette"] == expected
    assert snapshot["selected_item"]["palette"] == "project"

    db.update_project_item(item["id"], params={"palette": False})
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["palette"] == "none"

    db.update_project_item(
        item["id"], params={"palette": {"preset": "neon", "strength": 60}},
    )
    snapshot = main._studio_ui_snapshot({
        "project_id": project["id"],
        "item_id": item["id"],
    })
    assert snapshot["selected_item"]["palette"] == {
        "preset": "neon",
        "include": studio.color_palette.PRESETS["neon"]["include"],
        "avoid": studio.color_palette.PRESETS["neon"]["avoid"],
        "strength": 60,
        "apply": "both",
    }

    plain = studio.create_project("No palette", "single")
    plain_item = studio.add_items(plain["id"], [{"prompt": "a lantern"}])[0]
    snapshot = main._studio_ui_snapshot({
        "project_id": plain["id"],
        "item_id": plain_item["id"],
    })
    assert snapshot["palette"] is None
    assert snapshot["selected_item"]["palette"] == "project"

def test_studio_ui_snapshot_lists_recent_extractions(temp_db):
    from app import main

    project = studio.create_project("Extraction snapshot", "edit")
    _extraction_job(project["id"], "recent-extract", status="queued")
    snapshot = main._studio_ui_snapshot({"project_id": project["id"]})
    assert snapshot["extractions"][0] == {
        "target": "the red chair",
        "name": "Red chair",
        "status": "queued",
    }


def test_studio_ui_snapshot_falls_back_to_the_latest_project(temp_db):
    from app import main

    studio.create_project("First", "free")
    latest = studio.create_project("Latest", "hero")
    snapshot = main._studio_ui_snapshot({})
    assert snapshot["id"] == latest["id"]
    assert main._studio_ui_snapshot({"project_id": "missing"})["id"] == latest["id"]


def test_asset_saved_from_a_take_reuses_its_upload(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Cast from take", "template": "series",
        }).json()
        item = project["items"][0]
        job_id = "ab" * 16
        output_dir = config.OUTPUT_DIR / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "frame.png").write_bytes(b"\x89PNG\r\n\x1a\nframe")
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": "front view",
            "status": "succeeded",
            "project_id": project["id"],
            "item_id": item["id"],
            "created_at": db.now_iso(),
        })
        db.update_job(job_id, outputs=[f"{job_id}/frame.png"])

        first = client.post(f"/api/studio/projects/{project['id']}/assets", json={
            "name": "Mira", "role": "character", "job_id": job_id,
        })
        assert first.status_code == 200, first.text
        character = first.json()["assets"][0]
        assert character["upload_id"]
        assert character["source_job_id"] == job_id

        second = client.post(f"/api/studio/projects/{project['id']}/assets", json={
            "name": "House style", "role": "style", "job_id": job_id,
        })
        assert second.status_code == 200, second.text
        style = next(
            asset for asset in second.json()["assets"] if asset["name"] == "House style"
        )
        assert style["upload_id"] == character["upload_id"]
        assert len(db.list_uploads()) == 1

        missing = client.post(f"/api/studio/projects/{project['id']}/assets", json={
            "name": "Ghost", "role": "prop", "job_id": "cd" * 16,
        })
        assert missing.status_code == 404


def test_studio_ui_snapshot_only_claims_a_project_in_studio(temp_db):
    from app import main

    project = studio.create_project("Context", "comic")
    assert main._studio_ui_snapshot({"view": "create"}) is None
    assert main._studio_ui_snapshot({"view": "studio"}) is None
    assert main._studio_ui_snapshot({
        "view": "create",
        "project_id": project["id"],
    })["name"] == "Context"
    assert main._studio_ui_snapshot({
        "view": "studio",
        "project_id": project["id"],
    })["name"] == "Context"
    # The terminal `kiyora ask` path sends no browser state at all.
    assert main._studio_ui_snapshot({})["name"] == "Context"


def _file_upload(upload_id: str, name: str, kind: str = "image") -> dict:
    path = config.INPUT_DIR / f"{upload_id}_{name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n" + upload_id.encode())
    return db.create_upload({
        "id": upload_id,
        "original_name": name,
        "stored_name": path.name,
        "path": str(path),
        "mime": "image/png" if kind == "image" else "video/mp4",
        "size": path.stat().st_size,
        "kind": kind,
        "created_at": db.now_iso(),
    })


def test_batch_edit_makes_one_item_per_source_and_runs_the_edit_profile(
    temp_db_for_api, monkeypatch,
):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _file_upload("src-one", "harbor.png")
    _file_upload("src-two", "market.png")
    _file_upload("clip-one", "clip.mp4", kind="video")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Retouch", "template": "edit",
        }).json()
        assert project["settings"]["workflow"] == "edit"
        assert project["settings"]["produce_profile"] == "sdxl_edit"
        base = f"/api/studio/projects/{project['id']}"

        wrong = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["clip-one"], "prompt": "warm light",
        })
        assert wrong.status_code == 400
        assert "edits image" in wrong.json()["detail"]
        assert client.post(f"{base}/batch-edit", json={"upload_ids": []}).status_code == 400

        added = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["src-one", "src-two", "src-one"],
            "prompt": "warm golden-hour light",
            "generate": True,
        })
        assert added.status_code == 200, added.text
        payload = added.json()
        assert [item["label"] for item in payload["items"]] == ["harbor", "market"]
        assert [item["reference_ids"] for item in payload["items"]] == [["src-one"], ["src-two"]]
        assert {item["profile"] for item in payload["items"]} == {"sdxl_edit"}
        jobs = payload["jobs"]
        assert len(jobs) == 2
        assert {job["profile"] for job in jobs} == {"sdxl_edit"}
        assert [db.get_job(job["id"])["inputs"] for job in jobs] == [["src-one"], ["src-two"]]


def test_batch_edit_keeps_the_selected_profile_per_item_and_rejects_text_only(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    _file_upload("pick-one", "one.png")
    _file_upload("pick-two", "two.png")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Profile pick", "template": "edit",
        }).json()
        base = f"/api/studio/projects/{project['id']}"

        text_only = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["pick-one"],
            "prompt": "warm light",
            "profile": "sdxl_fast",
            "generate": True,
        })
        assert text_only.status_code == 400
        assert "edit profile" in text_only.json()["detail"]
        assert client.get(base).json()["items"] == []

        first = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["pick-one"],
            "prompt": "warm light",
            "profile": "sdxl_edit",
            "generate": True,
        })
        assert first.status_code == 200, first.text
        first_item = first.json()["items"][0]
        assert first_item["profile"] == "sdxl_edit"
        assert first.json()["jobs"][0]["profile"] == "sdxl_edit"

        second = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["pick-two"],
            "prompt": "cool light",
            "profile": "flux3_edit",
        })
        assert second.status_code == 200, second.text
        second_item = second.json()["items"][0]
        assert second_item["profile"] == "flux3_edit"

        # A later run follows each item's stored choice instead of a changed default.
        client.patch(base, json={"settings": {
            **client.get(base).json()["settings"], "produce_profile": "sdxl_edit",
        }})
        resumed = client.post(f"{base}/run-pending", json={
            "item_ids": [second_item["id"]],
        })
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["jobs"][0]["profile"] == "flux3_edit"


def _unlocked_profiles(monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )


def _fake_enqueue(monkeypatch, fail_on: int | None = None):
    """Replace job creation: the Nth call (1-based) fails like a renderer going away."""
    from app import main
    from app.workflows import WorkflowError

    calls = {"n": 0, "profiles": []}

    def make(data):
        calls["n"] += 1
        calls["profiles"].append(data.profile)
        if calls["n"] == fail_on:
            raise WorkflowError("Renderer is no longer ready")
        return db.create_job({
            "id": f"{calls['n']:032d}", "profile": data.profile, "prompt": data.prompt,
            "status": "queued", "project_id": data.project_id, "item_id": data.item_id,
            "created_at": db.now_iso(),
        })

    monkeypatch.setattr(main, "_make_job", make)
    return calls


def test_resume_keeps_the_default_profile_the_failed_batch_ran_on(temp_db_for_api, monkeypatch):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch, fail_on=2)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Defaulted"}).json()
        base = f"/api/studio/projects/{project['id']}"
        client.patch(base, json={"settings": {**project["settings"], "draft_profile": "sdxl_fast"}})
        failed = client.post(f"{base}/batch", json={"prompts": "one\ntwo", "generate": True})
        body = failed.json()
        assert failed.status_code == 400 and body["options"]["profile"] == "sdxl_fast"

        # The project's default changes before the user resumes.
        client.patch(base, json={"settings": {
            **client.get(base).json()["settings"], "draft_profile": "sdxl_photo",
        }})
        resumed = client.post(f"{base}/run-pending", json={
            **body["options"], "item_ids": [i["id"] for i in body["items"] if i["pending"]],
        })
        assert resumed.status_code == 200
    assert calls["profiles"] == ["sdxl_fast"] * 3


def test_batch_failing_after_some_takes_reports_them_and_resumes_without_repeating(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch, fail_on=2)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Batch"}).json()
        base = f"/api/studio/projects/{project['id']}"
        failed = client.post(f"{base}/batch", json={
            "prompts": "one\ntwo", "generate": True, "profile": "sdxl_photo",
        })
        body = failed.json()
        assert failed.status_code == 400 and body["partial"] is True
        assert "Renderer is no longer ready" in body["detail"]
        assert "1 of 2 queued" in body["detail"] and "stay on the board" in body["detail"]
        assert len(body["items"]) == 2 and len(body["jobs"]) == 1
        assert [i["pending"] for i in body["project"]["items"]] == [False, True]
        # The response echoes the profile the request ran with, so a resume cannot change it.
        assert body["options"]["profile"] == "sdxl_photo"

        resumed = client.post(f"{base}/run-pending", json={
            **body["options"], "item_ids": [i["id"] for i in body["items"] if i["pending"]],
        })
        assert resumed.status_code == 200 and len(resumed.json()["jobs"]) == 1
        board = client.get(base).json()["items"]
        assert len(board) == 2 and all(len(i["jobs"]) == 1 for i in board)
    assert calls["n"] == 3
    assert calls["profiles"] == ["sdxl_photo"] * 3


def test_batch_checks_the_renderer_before_writing_anything(temp_db_for_api, monkeypatch):
    from app import main
    from app.workflows import WorkflowError

    _unlocked_profiles(monkeypatch)

    async def not_ready(profile):
        raise WorkflowError("Profile needs a verified renderer")

    monkeypatch.setattr(main, "_ensure_runtime_ready", not_ready)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Batch"}).json()
        base = f"/api/studio/projects/{project['id']}"
        refused = client.post(f"{base}/batch", json={"prompts": "one\ntwo", "generate": True})
        assert refused.status_code == 400 and "partial" not in refused.json()
        assert client.get(base).json()["items"] == []


async def test_overlapping_run_pending_requests_queue_one_take(temp_db_for_api, monkeypatch):
    import asyncio

    import httpx

    from app import main

    _unlocked_profiles(monkeypatch)
    gate = asyncio.Event()

    async def runtime_job(data):
        await gate.wait()
        return db.create_job({
            "id": f"{len(db.jobs_for_item(data.item_id)):032d}", "profile": data.profile,
            "prompt": data.prompt, "status": "queued", "project_id": data.project_id,
            "item_id": data.item_id, "created_at": db.now_iso(),
        })

    monkeypatch.setattr(main, "_make_runtime_job", runtime_job)
    async with main.app.router.lifespan_context(main.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://kiyora.test",
    ) as client:
        project = (await client.post("/api/studio/projects", json={"name": "Race"})).json()
        base = f"/api/studio/projects/{project['id']}"
        item = (await client.post(f"{base}/items", json={
            "items": [{"kind": "view", "prompt": "front"}],
        })).json()["items"][0]
        first = asyncio.create_task(client.post(f"{base}/run-pending", json={}))
        second = asyncio.create_task(client.post(f"{base}/run-pending", json={}))
        for _ in range(50):
            await asyncio.sleep(0)
        gate.set()
        results = await asyncio.gather(first, second)
    assert sorted(r.status_code for r in results) == [200, 400]
    assert len(db.jobs_for_item(item["id"])) == 1


async def test_a_running_batch_and_run_pending_cannot_both_queue_its_item(
    temp_db_for_api, monkeypatch,
):
    import asyncio

    import httpx

    from app import main

    _unlocked_profiles(monkeypatch)
    entered, gate = asyncio.Event(), asyncio.Event()

    async def runtime_job(data):
        entered.set()
        await gate.wait()
        return db.create_job({
            "id": f"{len(db.jobs_for_item(data.item_id)):032d}", "profile": data.profile,
            "prompt": data.prompt, "status": "queued", "project_id": data.project_id,
            "item_id": data.item_id, "created_at": db.now_iso(),
        })

    monkeypatch.setattr(main, "_make_runtime_job", runtime_job)
    async with main.app.router.lifespan_context(main.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://kiyora.test",
    ) as client:
        project = (await client.post("/api/studio/projects", json={"name": "Race"})).json()
        base = f"/api/studio/projects/{project['id']}"
        batch = asyncio.create_task(
            client.post(f"{base}/batch", json={"prompts": "one", "generate": True})
        )
        await entered.wait()  # the item is on the board; its first take is not queued yet
        pending = asyncio.create_task(client.post(f"{base}/run-pending", json={}))
        for _ in range(50):
            await asyncio.sleep(0)
        gate.set()
        results = await asyncio.gather(batch, pending)
    assert [r.status_code for r in results] == [200, 400]
    assert sum(len(db.jobs_for_item(i["id"])) for i in db.list_project_items(project["id"])) == 1


def test_draft_checks_the_renderer_before_writing_the_item(temp_db_for_api, monkeypatch):
    from app import main
    from app.workflows import WorkflowError

    _unlocked_profiles(monkeypatch)

    async def not_ready(profile):
        raise WorkflowError("Profile needs a verified renderer")

    monkeypatch.setattr(main, "_ensure_runtime_ready", not_ready)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Draft"}).json()
        base = f"/api/studio/projects/{project['id']}"
        refused = client.post(f"{base}/draft", json={"prompt": "a lamp", "count": 2})
        assert refused.status_code == 400 and "partial" not in refused.json()
        assert client.get(base).json()["items"] == []


def test_a_draft_that_fails_part_way_keeps_its_item_and_reports_the_takes(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    _fake_enqueue(monkeypatch, fail_on=2)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={"name": "Draft"}).json()
        base = f"/api/studio/projects/{project['id']}"
        failed = client.post(f"{base}/draft", json={"prompt": "a lamp", "count": 2})
        body = failed.json()
        assert failed.status_code == 400 and body["partial"] is True
        assert "1 of 2 takes queued" in body["detail"] and body["remaining"] == 1
        assert len(body["jobs"]) == 1 and body["item"]["id"]
        board = client.get(base).json()["items"]
        assert [i["id"] for i in board] == [body["item"]["id"]] and len(board[0]["jobs"]) == 1


def test_run_pending_skips_items_with_takes_in_flight(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _file_upload("src-a", "a.png")
    _file_upload("src-b", "b.png")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Pending", "template": "edit",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        assert client.post(f"{base}/run-pending", json={}).status_code == 400
        client.post(f"{base}/batch-edit", json={
            "upload_ids": ["src-a", "src-b"], "prompt": "cooler tones",
        })
        first = client.post(f"{base}/run-pending", json={})
        assert first.status_code == 200, first.text
        assert len(first.json()["jobs"]) == 2
        assert client.post(f"{base}/run-pending", json={}).status_code == 400


def test_pending_is_decided_by_the_server_across_all_visible_takes(temp_db_for_api):
    from app import main

    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Old take", "template": "single",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/items", json={
            "items": [{"kind": "view", "prompt": "front"}],
        }).json()["items"][0]
        # One running take, older than 41 failed ones: past the 40-take display cap.
        for index in range(42):
            db.create_job({
                "id": f"{index:032d}", "profile": "sdxl_fast", "prompt": "front",
                "status": "running" if index == 0 else "failed",
                "project_id": project["id"], "item_id": item["id"],
                "created_at": f"2026-01-01T00:{index // 60:02d}:{index % 60:02d}Z",
            })
        detail = client.get(base).json()
        assert detail["active"] == 1
        view = next(i for i in detail["items"] if i["id"] == item["id"])
        assert view["pending"] is False
        assert main._studio_pending_items(project["id"]) == []
        nothing = client.post(f"{base}/run-pending", json={})
        assert nothing.status_code == 400 and "Nothing is waiting" in nothing.text


def test_import_copies_cast_pins_and_look_between_projects(temp_db_for_api):
    from app.main import app

    _file_upload("ref-face", "face.png")
    with TestClient(app) as client:
        source = client.post("/api/studio/projects", json={"name": "Source"}).json()
        target = client.post("/api/studio/projects", json={"name": "Target"}).json()
        client.post(f"/api/studio/projects/{source['id']}/assets", json={
            "name": "Mira", "role": "character", "prompt": "silver braid",
            "upload_id": "ref-face",
        })
        client.patch(f"/api/studio/projects/{source['id']}", json={
            "settings": {**source["settings"], "negative": "blurry", "prompt_suffix": "film grain"},
        })
        client.post(f"/api/studio/projects/{source['id']}/pins", json={"upload_id": "ref-face"})

        base = f"/api/studio/projects/{target['id']}/import"
        same = client.post(base.replace(target["id"], source["id"]), json={
            "source_project_id": source["id"],
        })
        assert same.status_code == 400

        done = client.post(base, json={"source_project_id": source["id"], "look": True})
        assert done.status_code == 200, done.text
        body = done.json()
        assert body["counts"] == {"assets": 1, "pins": 1, "look": 1, "skipped": 0}
        assert [asset["name"] for asset in body["project"]["assets"]] == ["Mira"]
        assert body["project"]["assets"][0]["upload_id"] == "ref-face"
        assert [pin["id"] for pin in body["project"]["pins"]] == ["ref-face"]
        assert body["project"]["settings"]["negative"] == "blurry"
        assert body["project"]["settings"]["prompt_suffix"] == "film grain"

        again = client.post(base, json={"source_project_id": source["id"]}).json()
        assert again["counts"]["assets"] == 0
        assert again["counts"]["pins"] == 0
        assert len(again["project"]["assets"]) == 1


def test_bundle_round_trips_assets_into_another_project(temp_db_for_api):
    import io
    import json
    import zipfile

    from app.main import app

    _file_upload("ref-prop", "lantern.png")
    with TestClient(app) as client:
        source = client.post("/api/studio/projects", json={"name": "Lantern Club"}).json()
        target = client.post("/api/studio/projects", json={"name": "Elsewhere"}).json()
        client.post(f"/api/studio/projects/{source['id']}/assets", json={
            "name": "Lantern", "role": "prop", "prompt": "brass lantern",
            "upload_id": "ref-prop",
        })
        client.post(f"/api/studio/projects/{source['id']}/pins", json={"upload_id": "ref-prop"})

        exported = client.get(f"/api/studio/projects/{source['id']}/bundle")
        assert exported.status_code == 200
        assert "lantern-club-assets.zip" in exported.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(exported.content)) as bundle:
            manifest = json.loads(bundle.read("manifest.json"))
            assert manifest["format"] == "kiyora-studio-assets"
            assert len([n for n in bundle.namelist() if n.startswith("media/")]) == 1

        imported = client.post(
            f"/api/studio/projects/{target['id']}/import-bundle",
            files={"file": ("bundle.zip", exported.content, "application/zip")},
        )
        assert imported.status_code == 200, imported.text
        body = imported.json()
        assert body["counts"]["assets"] == 1
        assert body["counts"]["pins"] == 1
        asset = body["project"]["assets"][0]
        assert asset["name"] == "Lantern" and asset["role"] == "prop"
        copied = db.get_upload(asset["upload_id"])
        assert copied["id"] != "ref-prop"
        assert copied["kind"] == "image"

        bad = client.post(
            f"/api/studio/projects/{target['id']}/import-bundle",
            files={"file": ("nope.zip", b"not a zip", "application/zip")},
        )
        assert bad.status_code == 400


@pytest.mark.parametrize("late_failure", ["missing_file", "sqlite_error"])
def test_bundle_import_is_all_or_nothing(temp_db_for_api, late_failure):
    import io
    import json
    import zipfile

    project = db.create_project({
        "id": "target", "name": "Target",
        "settings": {"pins": ["keep"], "prompt_suffix": "old"},
    })
    manifest = {
        "format": "kiyora-studio-assets", "version": 1,
        "project": {"name": "Source", "look": {"prompt_suffix": "new"}},
        "assets": [
            {"name": "First", "role": "prop", "file": "media/000_a.png", "original_name": "a.png"},
            {"name": "Second", "role": "prop", "file": "media/001_b.png", "original_name": "b.png"},
        ],
        "pins": [{"file": "media/000_a.png", "original_name": "a.png"}],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        bundle.writestr("media/000_a.png", b"\x89PNG\r\n" + b"a")
        if late_failure == "sqlite_error":
            bundle.writestr("media/001_b.png", b"\x89PNG\r\n" + b"b")

    expected = studio_transfer.TransferError
    if late_failure == "sqlite_error":
        # A real failure after the uploads and cast rows are inserted.
        with db.connect() as conn:
            conn.execute(
                "CREATE TRIGGER fail_settings BEFORE UPDATE ON projects "
                "BEGIN SELECT RAISE(ABORT, 'settings write failed'); END"
            )
        expected = sqlite3.DatabaseError
    with pytest.raises(expected):
        studio_transfer.read_bundle(project["id"], buffer.getvalue(), look=True)

    assert db.get_project("target")["settings"] == project["settings"]
    assert db.list_project_assets("target") == []
    assert db.list_uploads() == []
    assert list(config.INPUT_DIR.iterdir()) == []


def test_bundle_import_holds_the_write_lock_while_merging_settings(temp_db_for_api):
    db.create_project({"id": "target", "name": "Target", "settings": {"prompt_suffix": "old"}})
    seen = {}

    def merge(settings):
        # A concurrent settings save must wait for the import, not be overwritten by it.
        other = sqlite3.connect(config.DB_PATH, timeout=0)
        try:
            other.execute("UPDATE projects SET name = 'edited' WHERE id = 'target'")
        except sqlite3.OperationalError as exc:
            seen["blocked"] = str(exc)
        finally:
            other.close()
        return settings

    db.import_project_bundle("target", uploads=[], assets=[], merge_settings=merge)
    assert "locked" in seen["blocked"]


def test_in_app_import_is_all_or_nothing(temp_db_for_api):
    db.create_project({"id": "source", "name": "Source", "settings": {
        "pins": ["p"], "prompt_suffix": "grain",
    }})
    db.create_project({"id": "target", "name": "Target", "settings": {"prompt_suffix": "old"}})
    for name in ("First", "Second"):
        db.create_project_asset({
            "id": f"a-{name}", "project_id": "source", "name": name, "role": "prop",
        })
    _file_upload("p", "p.png")
    with db.connect() as conn:
        conn.execute(
            "CREATE TRIGGER fail_second BEFORE INSERT ON project_assets WHEN NEW.name = 'Second' "
            "BEGIN SELECT RAISE(ABORT, 'insert failed'); END"
        )
    with pytest.raises(sqlite3.DatabaseError):
        studio_transfer.copy_between(
            "source", "target", look=True, allow=lambda upload: True,
        )
    assert db.list_project_assets("target") == []
    assert db.get_project("target")["settings"] == {"prompt_suffix": "old"}


def _sized_upload(upload_id: str, size: int) -> None:
    path = config.INPUT_DIR / f"{upload_id}.png"
    path.write_bytes(b"\x89PNG\r\n" + b"x" * (size - 6))
    db.create_upload({
        "id": upload_id, "original_name": path.name, "stored_name": path.name,
        "path": str(path), "mime": "image/png", "size": size, "kind": "image",
        "created_at": db.now_iso(),
    })


def test_export_refuses_what_import_would_reject_and_round_trips_at_the_boundary(
    temp_db_for_api, monkeypatch,
):
    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 8192)
    db.create_project({"id": "source", "name": "Source"})
    db.create_project({"id": "target", "name": "Target"})
    allow = lambda upload: True  # noqa: E731
    for index in range(6):
        _sized_upload(f"pin{index}", 7000)
    db.update_project("source", settings={"pins": [f"pin{index}" for index in range(3)]})
    bundle = studio_transfer.build_bundle("source", allow=allow)
    assert len(bundle) <= studio_transfer.max_bundle_bytes()
    assert studio_transfer.read_bundle("target", bundle)["pins"] == 3

    db.update_project("source", settings={"pins": [f"pin{index}" for index in range(6)]})
    with pytest.raises(studio_transfer.TransferError, match="at most"):
        studio_transfer.build_bundle("source", allow=allow)
    _sized_upload("big", 9000)
    db.update_project("source", settings={"pins": ["big"]})
    with pytest.raises(studio_transfer.TransferError, match="upload size limit"):
        studio_transfer.build_bundle("source", allow=allow)


def test_a_damaged_media_member_is_a_client_error_and_leaves_nothing_behind(temp_db_for_api):
    import io
    import json
    import zipfile

    db.create_project({"id": "target", "name": "Target"})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as bundle:
        bundle.writestr("manifest.json", json.dumps({
            "format": "kiyora-studio-assets", "version": 1,
            "assets": [{"name": "Lamp", "file": "media/000_a.png", "original_name": "a.png"}],
        }))
        bundle.writestr("media/000_a.png", b"\x89PNG\r\n" + b"PAYLOAD" * 40)
    damaged = bytearray(buffer.getvalue())
    damaged[damaged.index(b"PAYLOAD")] ^= 0xFF

    from app.main import app

    with TestClient(app) as client:
        response = client.post(
            "/api/studio/projects/target/import-bundle",
            files={"file": ("bundle.zip", bytes(damaged), "application/zip")},
        )
    assert response.status_code == 400 and "damaged" in response.text
    assert db.list_project_assets("target") == [] and db.list_uploads() == []
    assert list(config.INPUT_DIR.iterdir()) == []


@pytest.mark.parametrize("version", [[], "1", True, 0, "x"])
def test_bundle_manifest_version_must_be_a_positive_integer(temp_db_for_api, version):
    import io
    import json
    import zipfile

    db.create_project({"id": "target", "name": "Target"})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps({
            "format": "kiyora-studio-assets", "version": version,
        }))
    with pytest.raises(studio_transfer.TransferError):
        studio_transfer.read_bundle("target", buffer.getvalue())


def test_normalize_region_accepts_lasso_and_derives_bbox():
    region = studio.normalize_region({
        "shape": "lasso", "source": "job:abc", "x": 0.9, "w": 0.9,
        "points": [[0.1, 0.2], [0.5, 0.2], [0.30004, 0.6]],
    })
    assert region == {
        "shape": "lasso", "points": [[0.1, 0.2], [0.5, 0.2], [0.3, 0.6]],
        "x": 0.1, "y": 0.2, "w": 0.4, "h": 0.4, "source": "job:abc",
    }


def test_normalize_region_accepts_self_intersecting_lasso():
    figure8 = [[0.1, 0.1], [0.5, 0.5], [0.1, 0.5], [0.5, 0.1]]
    assert studio.normalize_region({"shape": "lasso", "points": figure8})["w"] == 0.4


@pytest.mark.parametrize("points", [
    [[0.1, 0.1], [0.2, 0.2]],
    [[0.1, 0.1], [0.2, 0.2], [1.2, 0.3]],
    [[0.1, 0.1], [0.2, "a"], [0.3, 0.3]],
    [[0.1, 0.1], [0.2, 0.2], [0.3, 0.3]],
    [[0.1, 0.1], [0.105, 0.1], [0.1, 0.105]],
    [[0.5, 0.5]] * 257,
    "nope",
])
def test_normalize_region_rejects_bad_lasso(points):
    with pytest.raises(studio.StudioError):
        studio.normalize_region({"shape": "lasso", "points": points})


def test_normalize_region_rejects_unknown_shape():
    with pytest.raises(studio.StudioError, match="rectangle or a free-drawn"):
        studio.normalize_region({"shape": "circle", "x": 0, "y": 0, "w": 0.5, "h": 0.5})


def test_normalize_region_rejects_rounded_straight_stroke():
    points = [
        [round((50 + 4 * index) / 600, 4), round((50 + 2 * index) / 600, 4)]
        for index in range(81)
    ]
    assert studio._polygon_area(points) >= studio.LASSO_MIN_AREA
    with pytest.raises(studio.StudioError, match="enclose an area"):
        studio.normalize_region({"shape": "lasso", "points": points})


def test_item_region_is_validated_stored_and_kept_out_of_generation(temp_db_for_api):
    from app import main

    with TestClient(main.app) as client:
        project = client.post(
            "/api/studio/projects", json={"name": "Area", "template": "series"}
        ).json()
        item = client.get(f"/api/studio/projects/{project['id']}").json()["items"][0]
        url = f"/api/studio/projects/{project['id']}/items/{item['id']}"

        region = {"shape": "rect", "x": 0.1, "y": 0.2, "w": 0.5, "h": 0.4, "source": "job:abc"}
        saved = client.post(url, json={"params": {"region": region}})
        assert saved.status_code == 200
        assert saved.json()["params"]["region"]["w"] == 0.5

        lasso = {
            "shape": "lasso",
            "points": [[0.2, 0.3], [0.7, 0.3], [0.2, 0.8]],
            "source": "job:abc",
        }
        saved_lasso = client.post(url, json={"params": {"region": lasso}})
        assert saved_lasso.status_code == 200
        assert saved_lasso.json()["params"]["region"]["shape"] == "lasso"

        for bad in (
            {"x": 0.8, "y": 0, "w": 0.5, "h": 0.5},
            {"x": 0, "y": 0, "w": 0.001, "h": 0.5},
            {"x": "a", "y": 0, "w": 0.5, "h": 0.5},
        ):
            assert client.post(url, json={"params": {"region": bad}}).status_code == 400

        cleared = client.post(url, json={"params": {"region": None}})
        assert "region" not in cleared.json()["params"]

    resolved = studio.resolve_generation(
        {"id": "p", "settings": {}, "anchor": {}},
        {"params": {"region": lasso}, "prompt": "x", "asset_ids": []},
        FakeProfile(max_inputs=0),
    )
    assert "region" not in resolved["params"]


def _real_png_upload(upload_id: str, size=(400, 300)) -> dict:
    from PIL import Image

    path = config.INPUT_DIR / f"{upload_id}_real.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (20, 90, 160)).save(path)
    return db.create_upload({
        "id": upload_id,
        "original_name": "real.png",
        "stored_name": path.name,
        "path": str(path),
        "mime": "image/png",
        "size": path.stat().st_size,
        "kind": "image",
        "created_at": db.now_iso(),
    })


def test_region_edit_crops_then_composites_only_inside_the_area(tmp_path):
    import io

    from PIL import Image

    from app import region_edit

    source = tmp_path / "src.png"
    Image.new("RGB", (400, 300), (20, 90, 160)).save(source)
    region = {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}
    prepared = region_edit.prepare(source, region)
    crop = Image.open(io.BytesIO(prepared.crop_png))
    assert max(crop.size) >= 768 and all(side % 16 == 0 for side in crop.size)
    assert prepared.plan["inner"] == [100, 75, 300, 225]

    generated = io.BytesIO()
    Image.new("RGB", crop.size, (250, 10, 10)).save(generated, "PNG")
    out = Image.open(io.BytesIO(region_edit.composite(source, prepared.plan, generated.getvalue())))
    assert out.size == (400, 300)
    assert out.getpixel((200, 150)) == (250, 10, 10)
    assert out.getpixel((5, 5)) == (20, 90, 160)
    assert out.getpixel((395, 295)) == (20, 90, 160)


RECT_COMPOSITE_SHA256 = "20af8e0336e62523a0ecd02a33cc38eb3e36621783474b0ac5340e64cff59d8e"


def test_region_edit_rect_composite_bytes_are_unchanged(tmp_path):
    import hashlib
    import io

    from PIL import Image

    from app import region_edit

    source = tmp_path / "src.png"
    gradient = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90).resize((400, 300))
    Image.merge("RGB", (gradient, gradient, gradient)).save(source)
    prepared = region_edit.prepare(source, {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
    generated = io.BytesIO()
    Image.new("RGB", tuple(prepared.plan["crop_size"]), (250, 10, 10)).save(generated, "PNG")
    out_bytes = region_edit.composite(source, prepared.plan, generated.getvalue())
    decoded = Image.open(io.BytesIO(out_bytes)).tobytes()
    assert hashlib.sha256(decoded).hexdigest() == RECT_COMPOSITE_SHA256


def _lasso_plan(source_path, region, points):
    from app import region_edit

    prepared = region_edit.prepare(source_path, region)
    plan = {
        **prepared.plan,
        "region": {**region, "shape": "lasso", "points": points},
    }
    return prepared, plan


def _solid_png(size, color):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", tuple(size), color).save(buffer, "PNG")
    return buffer.getvalue()


def _decoded_edit(source_path, plan, generated):
    import io

    from PIL import Image

    from app import region_edit

    out = region_edit.composite(source_path, plan, generated)
    return Image.open(io.BytesIO(out)).convert("RGB")


def test_region_edit_lasso_composites_only_inside_polygon(tmp_path):
    from PIL import Image

    source = tmp_path / "src.png"
    Image.new("RGB", (400, 300), (20, 90, 160)).save(source)
    region = {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}
    points = [[0.25, 0.25], [0.75, 0.25], [0.25, 0.75]]
    prepared, plan = _lasso_plan(source, region, points)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.size == (400, 300)
    assert out.getpixel((130, 100)) == (250, 10, 10)
    assert out.getpixel((280, 200)) == (20, 90, 160)
    assert out.getpixel((5, 5)) == (20, 90, 160)


def test_region_edit_lasso_touching_edge_reaches_border(tmp_path):
    from PIL import Image

    source = tmp_path / "src.png"
    Image.new("RGB", (400, 300), (20, 90, 160)).save(source)
    region = {"x": 0, "y": 0.2, "w": 0.5, "h": 0.6}
    points = [[0, 0.2], [0.5, 0.5], [0, 0.8]]
    prepared, plan = _lasso_plan(source, region, points)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.getpixel((0, 150)) == (250, 10, 10)


def test_region_edit_lasso_self_intersecting_does_not_crash(tmp_path):
    from PIL import Image

    source = tmp_path / "src.png"
    Image.new("RGB", (400, 300), (20, 90, 160)).save(source)
    region = {"x": 0.1, "y": 0.1, "w": 0.4, "h": 0.4}
    points = [[0.1, 0.1], [0.5, 0.5], [0.1, 0.5], [0.5, 0.1]]
    prepared, plan = _lasso_plan(source, region, points)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.size == (400, 300)
    assert out.getpixel((120, 60)) == (250, 10, 10)
    assert out.getpixel((120, 120)) == (250, 10, 10)
    assert out.getpixel((120, 90)) != (20, 90, 160)
    assert out.getpixel((60, 90)) == (20, 90, 160)
    assert out.getpixel((180, 90)) == (20, 90, 160)


def test_region_edit_lasso_feather_stays_inside_outline(tmp_path):
    from PIL import Image

    source = tmp_path / "src.png"
    Image.new("RGB", (200, 200), (20, 90, 160)).save(source)
    region = {"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.6}
    pentagon = [
        [0.3, 0.2], [0.7, 0.2], [0.8, 0.5], [0.5, 0.8], [0.2, 0.5],
    ]
    prepared, plan = _lasso_plan(source, region, pentagon)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.getpixel((100, 100)) == (250, 10, 10)
    for point in ((100, 39), (152, 70), (131, 131), (68, 132), (48, 70)):
        assert out.getpixel(point) == (20, 90, 160), point

    bar_region = {"x": 0.2, "y": 0.46, "w": 0.6, "h": 0.08}
    bar = [[0.2, 0.46], [0.8, 0.46], [0.8, 0.54], [0.2, 0.54]]
    prepared, plan = _lasso_plan(source, bar_region, bar)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.getpixel((100, 100)) == (250, 10, 10)
    for point in ((100, 91), (100, 109), (39, 100), (161, 100)):
        assert out.getpixel(point) == (20, 90, 160), point

    border_region = {"x": 0, "y": 0.25, "w": 0.4, "h": 0.5}
    border_shape = [[0, 0.25], [0.4, 0.25], [0.4, 0.75], [0, 0.75]]
    prepared, plan = _lasso_plan(source, border_region, border_shape)
    generated = _solid_png(prepared.plan["crop_size"], (250, 10, 10))
    out = _decoded_edit(source, plan, generated)
    assert out.getpixel((0, 100)) == (250, 10, 10)


def test_region_edit_lasso_border_vertex_does_not_move_sloping_edges(tmp_path):
    from PIL import Image

    source = tmp_path / "src.png"
    Image.new("RGB", (160, 200), (20, 90, 160)).save(source)
    generated = _solid_png((160, 200), (250, 10, 10))
    plan = {
        "source_size": [160, 200],
        "box": [0, 0, 160, 200],
        "inner": [0, 50, 100, 150],
        "crop_size": [160, 200],
        "region": {
            "shape": "lasso",
            "points": [[0, 0.5], [0.625, 0.25], [0.625, 0.75]],
            "x": 0,
            "y": 0.25,
            "w": 0.625,
            "h": 0.5,
        },
    }
    out = _decoded_edit(source, plan, generated)
    assert out.getpixel((10, 90)) == (20, 90, 160)
    assert out.getpixel((80, 100)) == (250, 10, 10)

    border_plan = {
        **plan,
        "inner": [0, 40, 60, 160],
        "region": {
            "shape": "lasso",
            "points": [[0, 0.2], [0.375, 0.2], [0.375, 0.8], [0, 0.8]],
            "x": 0,
            "y": 0.2,
            "w": 0.375,
            "h": 0.6,
        },
    }
    out = _decoded_edit(source, border_plan, generated)
    for y in range(50, 151):
        assert out.getpixel((0, y)) == (250, 10, 10), y


def test_studio_job_with_area_sends_crop_and_full_image_and_needs_an_edit_profile(
    temp_db_for_api, monkeypatch,
):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _real_png_upload("area-src")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Retouch", "template": "edit",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["area-src"], "prompt": "make the sky violet",
            "profile": "flux3_edit",
        }).json()["items"][0]
        region = {"x": 0.1, "y": 0.1, "w": 0.4, "h": 0.3, "source": "upload:area-src"}
        client.post(f"{base}/items/{item['id']}", json={"params": {"region": region}})

        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        crop_id, full_id = job["inputs"]
        assert full_id == "area-src" and crop_id != full_id
        assert job["params"]["region_edit"]["inner"] == [40, 30, 200, 120]
        assert job["params"]["region_edit"]["source_upload_id"] == full_id
        assert "second image" in job["prompt"]
        assert "region" not in job["params"]

        text_only = client.post(f"{base}/items/{item['id']}/generate", json={"profile": "sdxl_fast"})
        assert text_only.status_code == 400


def test_studio_job_with_lasso_area_keeps_points_in_plan(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _real_png_upload("lasso-src")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Lasso", "template": "edit",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["lasso-src"], "prompt": "make the sky violet",
            "profile": "flux3_edit",
        }).json()["items"][0]
        points = [[0.25, 0.25], [0.75, 0.25], [0.25, 0.75]]
        region = {
            "shape": "lasso",
            "points": points,
            "source": "upload:lasso-src",
        }
        saved = client.post(f"{base}/items/{item['id']}", json={"params": {"region": region}})
        assert saved.status_code == 200, saved.text

        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        assert job["params"]["region_edit"]["region"]["points"] == points
        assert job["params"]["region_edit"]["inner"] == [100, 75, 300, 225]
        assert "region" not in job["params"]


def test_studio_job_with_stale_lasso_source_is_rejected(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _real_png_upload("lasso-stale")
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Stale lasso", "template": "edit",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/batch-edit", json={
            "upload_ids": ["lasso-stale"], "prompt": "make the sky violet",
            "profile": "flux3_edit",
        }).json()["items"][0]
        region = {
            "shape": "lasso",
            "points": [[0.25, 0.25], [0.75, 0.25], [0.25, 0.75]],
            "source": "upload:missing",
        }
        saved = client.post(f"{base}/items/{item['id']}", json={"params": {"region": region}})
        assert saved.status_code == 200, saved.text

        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 400
        assert "select it again" in made.text


def test_studio_job_with_deleted_area_source_is_rejected(temp_db_for_api, monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )
    _real_png_upload("kept-src")
    _real_png_upload("deleted-src")
    project = studio.create_project("Deleted source", "edit")
    item = studio.add_items(project["id"], [{
        "kind": "edit",
        "label": "Scene",
        "prompt": "make the sky violet",
        "profile": "flux3_edit",
        "reference_ids": ["kept-src"],
    }])[0]
    region = {"x": 0.1, "y": 0.1, "w": 0.4, "h": 0.3, "source": "upload:deleted-src"}
    db.update_project_item(item["id"], params={"region": region})
    with db.connect() as conn:
        conn.execute("DELETE FROM uploads WHERE id = ?", ("deleted-src",))

    with TestClient(main.app) as client:
        made = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate",
            json={},
        )
        assert made.status_code == 400
        assert "select it again" in made.text


@pytest.mark.asyncio
async def test_save_outputs_pastes_area_edit_back_into_the_source(temp_db_for_api):
    import io

    from PIL import Image

    import app.main as main
    from app.jobs import JobManager

    record = _real_png_upload("paste-src")
    from app import region_edit

    plan = {
        "source_upload_id": record["id"],
        **region_edit.prepare(record["path"], {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}).plan,
    }
    job = db.create_job({
        "id": "area-job", "profile": "flux3_edit", "prompt": "x", "status": "running",
        "policy_rating": "public", "policy_origin": "core", "backend": "local",
        "mode": "local", "params": {"region_edit": plan},
    })
    generated = io.BytesIO()
    Image.new("RGB", tuple(plan["crop_size"]), (250, 10, 10)).save(generated, "PNG")

    class Client:
        async def view(self, filename, subfolder="", type_="output"):
            return generated.getvalue()

    class Backend:
        id = "local"
        is_local = True

        def client(self):
            return Client()

    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._owned_outputs[job["id"]] = set()
    entry = {"outputs": {"9": {"images": [
        {"filename": "gen.jpg", "subfolder": "", "type": "output"}
    ]}}}
    outputs = await worker._save_outputs(job["id"], entry, Backend())

    assert outputs[0].endswith(".png")
    with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
        assert out.size == (400, 300)
        assert out.getpixel((200, 150)) == (250, 10, 10)
        assert out.getpixel((2, 2)) == (20, 90, 160)


@pytest.mark.asyncio
async def test_save_outputs_area_edit_returns_source_dimensions(temp_db_for_api):
    import io

    from PIL import Image

    import app.main as main
    from app import region_edit
    from app.jobs import JobManager

    record = _real_png_upload("dims-src", size=(64, 48))
    region = {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5}
    base_plan = region_edit.prepare(record["path"], region).plan
    plans = {
        "rect-dims": {**base_plan},
        "lasso-dims": {
            **base_plan,
            "region": {
                **region,
                "shape": "lasso",
                "points": [[0.25, 0.25], [0.75, 0.25], [0.25, 0.75]],
            },
        },
    }
    worker = JobManager(main.registry, main.backends, main.lora_registry)

    class Client:
        def __init__(self, payload):
            self.payload = payload

        async def view(self, filename, subfolder="", type_="output"):
            return self.payload

    class Backend:
        id = "local"
        is_local = True

        def __init__(self, payload):
            self.payload = payload

        def client(self):
            return Client(self.payload)

    for suffix, plan in plans.items():
        job_id = f"area-{suffix}"
        db.create_job({
            "id": job_id, "profile": "flux3_edit", "prompt": "x", "status": "running",
            "policy_rating": "public", "policy_origin": "core", "backend": "local",
            "mode": "local", "params": {"region_edit": {**plan, "source_upload_id": record["id"]}},
        })
        generated = io.BytesIO()
        Image.new("RGB", tuple(plan["crop_size"]), (250, 10, 10)).save(generated, "PNG")
        payload = generated.getvalue()
        worker._owned_outputs[job_id] = set()
        entry = {"outputs": {"9": {"images": [
            {"filename": "gen.jpg", "subfolder": "", "type": "output"}
        ]}}}
        outputs = await worker._save_outputs(job_id, entry, Backend(payload))
        assert outputs[0].endswith(".png")
        with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
            assert out.size == (64, 48)


def test_studio_recipe_apply_copies_look_profile_and_generation_stamp(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import main

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    _unlocked_profiles(monkeypatch)
    with TestClient(main.app) as client:
        recipe = client.post(
            "/api/recipes",
            json={
                "name": "Portrait warm",
                "profile": "sdxl_photo",
                "prompt": "a lantern stall at golden hour",
                "presets": {"quality": "standard", "aspect": "1:1"},
                "params": {"steps": 22, "seed": 7},
                "loras": [],
                "lora_mode": "off",
                "negative": "blurry",
                "style": "soft window light",
            },
        )
        assert recipe.status_code == 200, recipe.text
        recipe = recipe.json()

        project = client.post(
            "/api/studio/projects",
            json={
                "name": "Recipes",
                "template": "single",
            },
        ).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(
            f"{base}/items",
            json={
                "items": [{"kind": "item", "label": "Panel", "prompt": "a lantern stall"}],
            },
        ).json()["items"][0]
        region = {
            "shape": "rect",
            "x": 0.1,
            "y": 0.1,
            "w": 0.4,
            "h": 0.4,
            "source": "upload:src",
        }
        assert (
            client.post(
                f"{base}/items/{item['id']}",
                json={
                    "params": {"region": region, "steps": 4, "negative": "haze"},
                },
            ).status_code
            == 200
        )

        applied = client.post(
            f"{base}/items/{item['id']}/recipe",
            json={
                "recipe_id": recipe["id"],
            },
        )
        assert applied.status_code == 200, applied.text
        updated = applied.json()
        assert updated["profile"] == "sdxl_photo"
        assert updated["prompt"] == "a lantern stall at golden hour"
        assert updated["recipe_id"] == recipe["id"]
        assert updated["recipe_name"] == "Portrait warm"
        assert updated["params"]["negative"] == "blurry"
        assert updated["params"]["style"] == "soft window light"
        assert "prompt_suffix" not in updated["params"]
        assert updated["params"]["steps"] == 22
        assert updated["params"]["seed"] == 7
        assert updated["params"]["presets"]["quality"] == "standard"
        assert updated["params"]["presets"]["aspect"] == "1:1"
        assert updated["params"]["region"] == region

        missing = client.post(
            f"{base}/items/{item['id']}/recipe",
            json={
                "recipe_id": "missing",
            },
        )
        assert missing.status_code == 404

        video_recipe = client.post(
            "/api/recipes",
            json={
                "name": "Clip",
                "profile": "wan_t2v",
            },
        )
        assert video_recipe.status_code == 200, video_recipe.text
        wrong_media = client.post(
            f"{base}/items/{item['id']}/recipe",
            json={
                "recipe_id": video_recipe.json()["id"],
            },
        )
        assert wrong_media.status_code == 400
        wrong_profile = client.post(
            f"{base}/items/{item['id']}", json={"profile": "wan_t2v"},
        )
        assert wrong_profile.status_code == 400

        # The area stays for image-edit profiles; this text-to-image recipe clears it
        # before generating so the ordinary profile can run the saved look.
        cleared_params = dict(updated["params"])
        cleared_params.pop("region", None)
        assert (
            client.post(
                f"{base}/items/{item['id']}",
                json={
                    "params": cleared_params,
                },
            ).status_code
            == 200
        )
        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        assert job["profile"] == "sdxl_photo"
        assert job["recipe_id"] == recipe["id"]
        assert job["recipe_name"] == "Portrait warm"
        assert job["negative"] == "blurry"
        assert job["prompt"].startswith("a lantern stall at golden hour")
        assert job["prompt"].endswith("soft window light")
        assert job["params"]["steps"] == 22
        assert job["params"]["seed"] == 7
        assert job["params"]["presets"]["quality"] == "standard"


def test_resolve_generation_returns_item_style_separately(temp_db):
    project = studio.create_project("Styled", "free")
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "a lantern",
        "params": {"style": "anime {prompt}", "style_negative": "photo"},
    }])[0]
    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=0))
    assert resolved["prompt"] == "a lantern"
    assert resolved["style"] == "anime {prompt}"
    assert resolved["style_negative"] == "photo"


def test_item_style_suppresses_project_suffix(temp_db):
    project = studio.create_project("Styled", "free", {"prompt_suffix": "film grain"})
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "a lantern",
        "params": {"style": "anime {prompt}"},
    }])[0]
    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=0))
    assert "film grain" not in resolved["prompt"]
    assert resolved["style"] == "anime {prompt}"


def test_legacy_item_prompt_suffix_still_applies(temp_db):
    project = studio.create_project("Legacy", "free")
    item = studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "a lantern",
        "params": {"prompt_suffix": "soft light"},
    }])[0]
    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=0))
    assert resolved["style"] == "soft light"
    assert resolved["prompt"] == "a lantern"


def test_anchor_from_styled_job_keeps_user_prompt():
    upload = {"id": "u1", "kind": "image"}
    job = {
        "id": "j1",
        "profile": "sdxl_fast",
        "prompt": "anime a fox",
        "negative": "blurry, photo",
        "outputs": ["j1/image.png"],
        "params": {
            "seed": 3,
            "style": {
                "text": "anime {prompt}",
                "negative": "photo",
                "user_prompt": "a fox",
                "user_negative": "blurry",
            },
        },
    }
    anchor = studio.anchor_from_job(job, upload, "edit")
    assert anchor["prompt"] == "a fox"


def test_anchor_from_styled_job_keeps_user_negative(temp_db):
    upload = {"id": "u1", "kind": "image"}
    job = {
        "id": "j1",
        "profile": "sdxl_fast",
        "prompt": "anime a fox",
        "negative": "blurry, photo",
        "outputs": ["j1/image.png"],
        "params": {
            "seed": 3,
            "style": {
                "text": "anime {prompt}",
                "negative": "photo",
                "user_prompt": "a fox",
                "user_negative": "blurry",
            },
        },
    }
    anchor = studio.anchor_from_job(job, upload, "edit")
    assert anchor["prompt"] == "a fox"
    assert anchor["negative"] == "blurry"
    assert "style" not in anchor["params"]

    project = studio.create_project("Styled anchor", "free")
    studio.add_items(project["id"], [{
        "kind": "panel",
        "prompt": "a lantern",
        "params": {"style": "anime {prompt}", "style_negative": ""},
    }])
    project = db.update_project(project["id"], anchor=anchor)
    item = db.list_project_items(project["id"])[0]
    resolved = studio.resolve_generation(project, item, FakeProfile(max_inputs=0))
    assert resolved["negative"] == "blurry"
    assert "photo" not in resolved["negative"]


def test_studio_generate_sends_style_to_job(temp_db_for_api, monkeypatch):
    from app import main

    _unlocked_profiles(monkeypatch)
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Styled item", "template": "single",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/items", json={
            "items": [{
                "kind": "item",
                "prompt": "a lantern",
                "params": {
                    "style": "anime {prompt}",
                    "style_negative": "photo",
                },
            }],
        }).json()["items"][0]
        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])

    assert job["prompt"] == "anime a lantern"
    assert job["negative"] == "photo"
    assert job["params"]["style"]["text"] == "anime {prompt}"
    assert job["params"]["style"]["user_prompt"] == "a lantern"


def test_studio_style_only_item_generates(temp_db_for_api, monkeypatch):
    from app import main

    _unlocked_profiles(monkeypatch)
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Style only", "template": "single",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        good = client.post(f"{base}/items", json={
            "items": [{
                "kind": "item",
                "prompt": "",
                "params": {"style": "anime key visual"},
            }],
        }).json()["items"][0]
        ok = client.post(f"{base}/items/{good['id']}/generate", json={})
        bad = client.post(f"{base}/items", json={
            "items": [{
                "kind": "item",
                "prompt": "",
                "params": {"style": "{prompt}"},
            }],
        }).json()["items"][-1]
        rejected = client.post(f"{base}/items/{bad['id']}/generate", json={})

    assert ok.status_code == 200, ok.text
    assert rejected.status_code == 400
    assert "prompt" in rejected.json()["detail"].lower()


def _anchor_output_job(job_id: str, project_id: str, item_id: str) -> None:
    output_dir = config.OUTPUT_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "image.png").write_bytes(b"png")
    db.create_job({
        "id": job_id,
        "profile": "sdxl_fast",
        "prompt": "anchor",
        "status": "succeeded",
        "params": {"seed": 11},
        "project_id": project_id,
        "item_id": item_id,
        "created_at": db.now_iso(),
    })
    db.update_job(job_id, outputs=[f"{job_id}/image.png"])


def test_locked_run_pending_ignores_a_saved_draft_default_profile(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Draft default", "template": "free",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        items = client.post(f"{base}/items", json={
            "items": [
                {"kind": "panel", "label": "Anchor", "prompt": "the dock"},
                {"kind": "panel", "label": "Pending", "prompt": "the pier"},
            ],
        }).json()["items"]
        anchor_item, pending_item = items
        saved = client.post(f"{base}/items/{pending_item['id']}", json={
            "profile": "sdxl_fast",
        })
        assert saved.status_code == 200, saved.text
        assert saved.json()["profile"] == ""
        _anchor_output_job("a" * 32, project["id"], anchor_item["id"])
        locked = client.post(f"{base}/lock", json={"job_id": "a" * 32})
        assert locked.status_code == 200, locked.text

        resumed = client.post(f"{base}/run-pending", json={
            "item_ids": [pending_item["id"]],
        })
        assert resumed.status_code == 200, resumed.text
        job = resumed.json()["jobs"][0]
        assert job["profile"] == "flux3_edit"
        assert calls["profiles"] == ["flux3_edit"]


def test_locked_item_generate_ignores_a_saved_draft_default_profile(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Draft generate", "template": "free",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/items", json={
            "items": [{"kind": "panel", "prompt": "the dock"}],
        }).json()["items"][0]
        assert client.post(f"{base}/items/{item['id']}", json={
            "profile": "sdxl_fast",
        }).json()["profile"] == ""
        _anchor_output_job("b" * 32, project["id"], item["id"])
        assert client.post(f"{base}/lock", json={
            "job_id": "b" * 32,
        }).status_code == 200

        made = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert made.status_code == 200, made.text
        assert made.json()["profile"] == "flux3_edit"
        assert calls["profiles"] == ["flux3_edit"]

        deliberate = client.post(f"{base}/items/{item['id']}", json={
            "profile": "sdxl_photo",
        })
        assert deliberate.status_code == 200
        assert deliberate.json()["profile"] == "sdxl_photo"


def test_run_pending_reports_stored_item_profile_precedence(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch)
    with TestClient(main.app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Stored profile", "template": "single",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        item = client.post(f"{base}/items", json={
            "items": [{"kind": "panel", "prompt": "the dock"}],
        }).json()["items"][0]
        stored = client.post(f"{base}/items/{item['id']}", json={
            "profile": "sdxl_photo",
        })
        assert stored.json()["profile"] == "sdxl_photo"

        resumed = client.post(f"{base}/run-pending", json={
            "profile": "sdxl_fast",
        })
        assert resumed.status_code == 200, resumed.text
        body = resumed.json()
        assert body["jobs"][0]["profile"] == "sdxl_photo"
        assert body["requested_profile"] == "sdxl_fast"
        assert body["profiles"] == ["sdxl_photo"]
        assert "stored profile takes precedence" in body["profile_notice"]
        assert calls["profiles"] == ["sdxl_photo"]


def test_changing_recipe_profile_to_default_follows_produce_after_lock(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch)
    monkeypatch.setattr(config, "RECIPES_FILE", temp_db_for_api.config.DATA_DIR / "recipes.json")
    with TestClient(main.app) as client:
        recipe = client.post("/api/recipes", json={
            "name": "Warm", "profile": "sdxl_photo",
        }).json()
        project = client.post("/api/studio/projects", json={
            "name": "Recipe switch", "template": "single",
        }).json()
        base = f"/api/studio/projects/{project['id']}"
        items = client.post(f"{base}/items", json={
            "items": [
                {"kind": "panel", "label": "Anchor", "prompt": "the dock"},
                {"kind": "panel", "label": "Pending", "prompt": "the pier"},
            ],
        }).json()["items"]
        anchor_item, pending_item = items
        applied = client.post(f"{base}/items/{pending_item['id']}/recipe", json={
            "recipe_id": recipe["id"],
        })
        assert applied.json()["recipe_id"] == recipe["id"]
        changed = client.post(f"{base}/items/{pending_item['id']}", json={
            "profile": "sdxl_fast",
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["profile"] == ""
        assert changed.json()["recipe_id"] is None
        assert changed.json()["recipe_name"] is None

        _anchor_output_job("c" * 32, project["id"], anchor_item["id"])
        assert client.post(f"{base}/lock", json={
            "job_id": "c" * 32,
        }).status_code == 200
        resumed = client.post(f"{base}/run-pending", json={
            "item_ids": [pending_item["id"]],
        })
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["jobs"][0]["profile"] == "flux3_edit"
        assert calls["profiles"] == ["flux3_edit"]


def test_deleting_paused_project_cancels_held_takes(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post("/api/studio/projects", json={
            "name": "Delete paused", "template": "edit",
        }).json()
        assert client.post(
            f"/api/studio/projects/{project['id']}/batch-pause",
            json={"paused": True},
        ).status_code == 200
        db.create_job({
            "id": "c" * 32,
            "profile": "sdxl_edit",
            "prompt": "held",
            "project_id": project["id"],
            "created_at": db.now_iso(),
        })
        deleted = client.delete(f"/api/studio/projects/{project['id']}")
        assert deleted.status_code == 200
        job = db.get_job("c" * 32)
        assert job["status"] == "cancelled"
        assert job["error_type"] == "cancelled"
        assert job["project_id"] is None


def test_batch_pause_endpoint_controls_only_batch_edit_projects(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post(
            "/api/studio/projects",
            json={
                "name": "Paused edit",
                "template": "edit",
            },
        ).json()
        base = f"/api/studio/projects/{project['id']}"
        paused = client.post(f"{base}/batch-pause", json={"paused": True})
        assert paused.status_code == 200, paused.text
        assert paused.json()["settings"]["batch_paused"] is True

        invalid = client.post(f"{base}/batch-pause", json={"paused": "yes"})
        assert invalid.status_code == 400

        resumed = client.post(f"{base}/batch-pause", json={"paused": False})
        assert resumed.status_code == 200
        assert resumed.json()["settings"]["batch_paused"] is False

        normal = client.post(
            "/api/studio/projects",
            json={
                "name": "Normal",
                "template": "single",
            },
        ).json()
        wrong = client.post(
            f"/api/studio/projects/{normal['id']}/batch-pause",
            json={"paused": True},
        )
        assert wrong.status_code == 400


def test_claim_next_job_skips_paused_batch_edit_project(temp_db):
    project = studio.create_project("Paused edit", "edit")
    studio.set_batch_paused(project["id"], True)
    temp_db.create_job(
        {
            "id": "active-job",
            "profile": "flux3_edit",
            "prompt": "active",
            "status": "running",
            "project_id": project["id"],
            "created_at": "2026-01-01T00:00:00.000+00:00",
        }
    )
    temp_db.create_job(
        {
            "id": "paused-job",
            "profile": "flux3_edit",
            "prompt": "paused",
            "project_id": project["id"],
            "created_at": "2026-01-01T00:00:01.000+00:00",
        }
    )
    temp_db.create_job(
        {
            "id": "other-job",
            "profile": "flux3_edit",
            "prompt": "other",
            "created_at": "2026-01-01T00:00:02.000+00:00",
        }
    )
    assert temp_db.get_job("active-job")["status"] == "running"
    assert temp_db.get_job("paused-job")["status"] == "queued"

    claimed = temp_db.claim_next_job()
    assert claimed["id"] == "other-job"
    assert temp_db.claim_next_job() is None
    assert temp_db.get_job("paused-job")["status"] == "queued"

    temp_db.update_job("other-job", status="succeeded")
    studio.set_batch_paused(project["id"], False)
    resumed = temp_db.claim_next_job()
    assert resumed["id"] == "paused-job"
    assert resumed["status"] == "running"



def test_resume_keeps_each_pending_items_own_profile(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _unlocked_profiles(monkeypatch)
    calls = _fake_enqueue(monkeypatch, fail_on=2)
    with TestClient(main.app) as client:
        project = client.post(
            "/api/studio/projects",
            json={"name": "Per-item profiles", "template": "single"},
        ).json()
        base = f"/api/studio/projects/{project['id']}"
        items = client.post(
            f"{base}/items",
            json={
                "items": [
                    {"kind": "item", "label": "One", "prompt": "one"},
                    {"kind": "item", "label": "Two", "prompt": "two"},
                    {"kind": "item", "label": "Three", "prompt": "three"},
                ],
            },
        ).json()["items"]
        for item, profile in zip(
            items, ("sdxl_fast", "sdxl_photo", "flux3_klein"), strict=True,
        ):
            assert client.post(
                f"{base}/items/{item['id']}", json={"profile": profile},
            ).status_code == 200

        failed = client.post(f"{base}/run-pending", json={})
        assert failed.status_code == 400, failed.text
        body = failed.json()
        assert body["partial"] is True
        assert body["options"]["profile"] == "sdxl_fast"
        pending = [entry["id"] for entry in body["items"] if entry["pending"]]
        assert len(pending) == 2

        resumed = client.post(
            f"{base}/run-pending", json={**body["options"], "item_ids": pending},
        )
        assert resumed.status_code == 200, resumed.text
    assert calls["profiles"] == [
        "sdxl_fast", "sdxl_photo", "sdxl_photo", "flux3_klein",
    ]


def test_project_palette_is_validated_and_stored(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        project = client.post(
            "/api/studio/projects", json={"name": "Palette", "template": "single"}
        ).json()
        url = f"/api/studio/projects/{project['id']}"
        saved = client.patch(url, json={
            "settings": {**project["settings"], "palette": {"preset": "rustic"}},
        })
        assert saved.status_code == 200, saved.text
        expected = {
            "preset": "rustic",
            "include": [
                "#F2E6D0", "#C66B3D", "#D98E32", "#6B4226", "#7A7A3A",
            ],
            "avoid": ["#00C2D1", "#39FF14"],
            "strength": 35,
            "apply": "both",
        }
        assert saved.json()["settings"]["palette"] == expected

        bad = client.patch(url, json={
            "settings": {
                **saved.json()["settings"],
                "palette": {"preset": "custom", "include": [f"#00000{i}" for i in range(6)]},
            },
        })
        assert bad.status_code == 400

        cleared = client.patch(url, json={
            "settings": {**saved.json()["settings"], "palette": None},
        })
        assert cleared.status_code == 200
        assert "palette" not in cleared.json()["settings"]


def test_item_palette_override_inherit_off_custom(temp_db_for_api):
    project = studio.create_project(
        "Palette precedence", "free", {"palette": {"preset": "nordic"}},
    )
    expected_project = {
        "preset": "nordic",
        "include": studio.color_palette.PRESETS["nordic"]["include"],
        "avoid": studio.color_palette.PRESETS["nordic"]["avoid"],
        "strength": 35,
        "apply": "both",
    }
    inherited = studio.add_items(project["id"], [{
        "kind": "item", "prompt": "inherit",
    }])[0]
    disabled = studio.add_items(project["id"], [{
        "kind": "item", "prompt": "off", "params": {"palette": False},
    }])[0]
    custom = studio.add_items(project["id"], [{
        "kind": "item", "prompt": "custom",
        "params": {"palette": {"preset": "neon", "strength": 60}},
    }])[0]
    current = db.get_project(project["id"])
    profile = FakeProfile(max_inputs=0)

    one = studio.resolve_generation(current, inherited, profile)
    assert one["palette"] == expected_project
    assert "palette" not in one["params"]

    two = studio.resolve_generation(current, disabled, profile)
    assert two["palette"] is None
    assert "palette" not in two["params"]

    three = studio.resolve_generation(current, custom, profile)
    assert three["palette"]["preset"] == "neon"
    assert three["palette"]["strength"] == 60
    assert "palette" not in three["params"]


def test_recipe_look_params_preserves_scene_palette_states():
    recipe = {
        "params": {
            "steps": 18,
            "palette": {"preset": "neon", "strength": 80},
            "palette_grade": {
                "include": ["#FF2E88"],
                "avoid": [],
                "strength": 35,
            },
        },
        "presets": {"quality": "standard"},
        "loras": [{"id": "style-a", "weight": 0.7}],
        "lora_mode": "manual",
        "negative": "blurry",
        "style": "soft window light",
        "style_negative": "plastic",
    }
    inherited = studio.recipe_look_params({"params": {}}, recipe)
    assert "palette" not in inherited
    assert "palette_grade" not in inherited
    assert inherited["steps"] == 18
    assert inherited["style"] == "soft window light"
    assert inherited["style_negative"] == "plastic"
    assert inherited["negative"] == "blurry"

    disabled = studio.recipe_look_params(
        {"params": {"palette": False}}, recipe,
    )
    assert disabled["palette"] is False
    assert "palette_grade" not in disabled
    assert disabled["style"] == "soft window light"

    custom = studio.recipe_look_params(
        {"params": {"palette": {"preset": "pastel", "strength": 60}}},
        recipe,
    )
    assert custom["palette"]["preset"] == "pastel"
    assert custom["palette"]["strength"] == 60
    assert custom["palette"]["include"] == (
        studio.color_palette.PRESETS["pastel"]["include"]
    )
    assert "palette_grade" not in custom
    assert custom["style"] == "soft window light"


def test_palette_travels_with_look(temp_db_for_api):
    project = studio.create_project(
        "Look source", "single", {"palette": {"preset": "pastel"}},
    )
    look = studio_transfer.look_of(db.get_project(project["id"]))
    assert look["palette"]["preset"] == "pastel"
    target = studio.create_project("Look target", "single")
    counts = studio_transfer.copy_between(
        project["id"], target["id"], look=True, allow=lambda upload: True,
    )
    assert counts["look"] == 1
    assert db.get_project(target["id"])["settings"]["palette"]["preset"] == "pastel"


def test_palette_presets_endpoint(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        response = client.get("/api/studio/palettes")
    assert response.status_code == 200
    body = response.json()
    assert [preset["id"] for preset in body["presets"]] == [
        "nordic", "rustic", "neon", "pastel",
    ]
    assert body["limits"] == {"include": 5, "avoid": 3}
    assert body["default_strength"] == 35
    assert body["presets"][0]["label"] == "Nordic"


def _palette_studio_profile(monkeypatch):
    from app import main

    original_get = main.registry.get
    monkeypatch.setattr(
        main.registry, "get",
        lambda profile_id, check_models=True: original_get(profile_id, check_models=False),
    )


def test_studio_take_carries_palette_prompt_negative_and_grade(
    temp_db_for_api, monkeypatch,
):
    from app import main

    _palette_studio_profile(monkeypatch)
    project = studio.create_project(
        "Palette take", "single",
        {"draft_profile": "sdxl_photo", "palette": {"preset": "nordic"}},
    )
    item = studio.add_items(project["id"], [{"prompt": "a harbour"}])[0]
    with TestClient(main.app) as client:
        made = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate",
            json={},
        )
    assert made.status_code == 200, made.text
    job = db.get_job(made.json()["id"])
    assert job["profile"] == "sdxl_photo"
    assert "color palette: snow white" in job["prompt"]
    assert "orange" in job["negative"]
    assert job["params"]["palette_grade"]["strength"] == 35
    assert job["params"]["palette_grade"]["include"] == studio.color_palette.PRESETS["nordic"]["include"]


def test_recipe_apply_preserves_palette_and_next_take_uses_it(
    temp_db_for_api, tmp_path, monkeypatch,
):
    from app import main

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    _palette_studio_profile(monkeypatch)
    with TestClient(main.app) as client:
        recipe_response = client.post(
            "/api/recipes",
            json={
                "name": "Lantern warmth",
                "profile": "sdxl_photo",
                "prompt": "a lantern stall at golden hour",
                "presets": {"quality": "standard", "aspect": "1:1"},
                "params": {
                    "steps": 22,
                    "palette": {"preset": "neon", "strength": 80},
                    "palette_grade": {
                        "include": ["#FF2E88"],
                        "avoid": [],
                        "strength": 35,
                    },
                },
                "loras": [],
                "lora_mode": "off",
                "negative": "blurry",
                "style": "soft window light",
                "style_negative": "plastic",
            },
        )
        assert recipe_response.status_code == 200, recipe_response.text
        recipe = recipe_response.json()

        project = client.post(
            "/api/studio/projects",
            json={"name": "Palette recipes", "template": "single"},
        ).json()
        base = f"/api/studio/projects/{project['id']}"
        patched = client.patch(base, json={
            "settings": {
                **project["settings"],
                "palette": {"preset": "nordic"},
            },
        })
        assert patched.status_code == 200, patched.text

        created = client.post(f"{base}/items", json={
            "items": [
                {"kind": "item", "label": "Inherited", "prompt": "first"},
                {
                    "kind": "item", "label": "Off", "prompt": "second",
                    "params": {"palette": False},
                },
                {
                    "kind": "item", "label": "Custom", "prompt": "third",
                    "params": {"palette": {"preset": "pastel", "strength": 60}},
                },
            ],
        })
        assert created.status_code == 200, created.text
        for item in created.json()["items"]:
            applied = client.post(
                f"{base}/items/{item['id']}/recipe",
                json={"recipe_id": recipe["id"]},
            )
            assert applied.status_code == 200, applied.text
            body = applied.json()
            assert body["params"]["steps"] == 22
            assert body["params"]["style"] == "soft window light"
            assert body["params"]["style_negative"] == "plastic"
            assert body["params"]["negative"] == "blurry"
            assert "palette_grade" not in body["params"]

        saved = client.get(base).json()
        items = {item["label"]: item for item in saved["items"]}
        assert "palette" not in items["Inherited"]["params"]
        assert items["Off"]["params"]["palette"] is False
        assert items["Custom"]["params"]["palette"]["preset"] == "pastel"
        assert items["Custom"]["params"]["palette"]["strength"] == 60
        assert items["Custom"]["params"]["palette"]["include"] == (
            studio.color_palette.PRESETS["pastel"]["include"]
        )

        jobs = {}
        for label, item in items.items():
            made = client.post(
                f"{base}/items/{item['id']}/generate", json={},
            )
            assert made.status_code == 200, made.text
            jobs[label] = db.get_job(made.json()["id"])

    inherited = jobs["Inherited"]
    assert "a lantern stall at golden hour" in inherited["prompt"]
    assert "soft window light" in inherited["prompt"]
    assert "color palette: snow white" in inherited["prompt"]
    assert "orange" in inherited["negative"]
    assert inherited["params"]["palette_grade"]["strength"] == 35
    assert inherited["params"]["palette_grade"]["include"] == (
        studio.color_palette.PRESETS["nordic"]["include"]
    )

    disabled = jobs["Off"]
    assert "a lantern stall at golden hour" in disabled["prompt"]
    assert "soft window light" in disabled["prompt"]
    assert "color palette" not in disabled["prompt"]
    assert "snow white" not in disabled["prompt"]
    assert "blurry" in disabled["negative"]
    assert "plastic" in disabled["negative"]
    for avoid in ("orange", "crimson red", "brown", "beige"):
        assert avoid not in disabled["negative"]
    assert "palette_grade" not in disabled["params"]

    custom = jobs["Custom"]
    assert "a lantern stall at golden hour" in custom["prompt"]
    assert "soft window light" in custom["prompt"]
    assert "color palette: blush pink" in custom["prompt"]
    assert "snow white" not in custom["prompt"]
    assert "hot pink" not in custom["prompt"]
    assert custom["params"]["palette_grade"]["strength"] == 60
    assert custom["params"]["palette_grade"]["include"] == (
        studio.color_palette.PRESETS["pastel"]["include"]
    )


def test_palette_prompt_follows_hex_flag(temp_db_for_api, monkeypatch):
    from dataclasses import replace

    from app import main

    _palette_studio_profile(monkeypatch)
    projects = {}
    for flag in (True, False):
        project = studio.create_project(
            "Hex flag", "single",
            {"draft_profile": "flux3_klein", "palette": {"preset": "nordic"}},
        )
        item = studio.add_items(project["id"], [{"prompt": "a harbour"}])[0]
        projects[flag] = (project, item)
    with TestClient(main.app) as client:
        base = main.registry.profiles["flux3_klein"]
        jobs = {}
        for flag, (project, item) in projects.items():
            monkeypatch.setitem(
                main.registry.profiles,
                "flux3_klein",
                replace(base, prompt_hex_colors=flag),
            )
            made = client.post(
                f"/api/studio/projects/{project['id']}/items/{item['id']}/generate",
                json={"profile": "flux3_klein"},
            )
            assert made.status_code == 200, made.text
            jobs[flag] = db.get_job(made.json()["id"])

    with_hex = jobs[True]
    assert "(#F4F6F8)" in with_hex["prompt"]
    assert "orange" not in with_hex["negative"]

    without_hex = jobs[False]
    assert "snow white" in without_hex["prompt"]
    assert "#" not in without_hex["prompt"]
    assert "orange" not in without_hex["negative"]


def test_area_edit_take_gets_prompt_but_no_grade(temp_db_for_api, monkeypatch):
    from app import main

    _palette_studio_profile(monkeypatch)
    _real_png_upload("area-palette-src")
    project = studio.create_project(
        "Area palette", "edit",
        {"draft_profile": "flux3_edit", "palette": {"preset": "nordic"}},
    )
    item = studio.add_items(project["id"], [{
        "kind": "edit",
        "prompt": "make the sky violet",
        "profile": "flux3_edit",
        "reference_ids": ["area-palette-src"],
        "params": {
            "region": {
                "x": 0.1, "y": 0.1, "w": 0.4, "h": 0.3,
                "source": "upload:area-palette-src",
            },
        },
    }])[0]
    with TestClient(main.app) as client:
        made = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate",
            json={},
        )
    assert made.status_code == 200, made.text
    job = db.get_job(made.json()["id"])
    assert "color palette: snow white" in job["prompt"]
    assert "palette_grade" not in job["params"]


def test_apply_prompt_only_has_no_grade_plan():
    from app import color_palette
    from app.workflows import ProfileRegistry

    registry = ProfileRegistry()
    registry.reload()
    profile = registry.profiles["sdxl_photo"]
    palette = color_palette.normalize({"preset": "nordic", "apply": "prompt"})
    prompt, negative, grade = color_palette.apply_to_generation(
        palette,
        prompt="a harbour",
        negative="",
        profile=profile,
        params={},
        area_edit=False,
    )
    assert "color palette: snow white" in prompt
    assert "orange" in negative
    assert grade is None

def _extract_plan(size=(400, 300)):
    from app import region_edit

    path = config.INPUT_DIR / "extract-source.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    from PIL import Image

    Image.new("RGB", size, (20, 90, 160)).save(path)
    prepared = region_edit.prepare(path, {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
    return {**prepared.plan, "source_upload_id": "extract-source"}


def _extract_png(plan):
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", tuple(plan["crop_size"]), (200, 200, 200)).save(buffer, "PNG")
    return buffer.getvalue()


class _ExtractClient:
    def __init__(self, payload):
        self.payload = payload

    async def view(self, filename, subfolder="", type_="output"):
        return self.payload


class _ExtractBackend:
    id = "local"
    is_local = True

    def __init__(self, payload):
        self.payload = payload

    def client(self):
        return _ExtractClient(self.payload)


@pytest.mark.asyncio
async def test_save_outputs_writes_extraction_cut_out(temp_db_for_api, monkeypatch):
    from PIL import Image

    import app.main as main
    from app import postprocess
    from app.jobs import JobManager

    plan = _extract_plan()
    job = db.create_job({
        "id": "extract-save", "profile": "flux3_edit", "prompt": "x", "status": "running",
        "policy_rating": "public", "policy_origin": "core", "backend": "local",
        "mode": "local",
        "params": {
            "region_edit": plan,
            "extract": {"target": "x", "name": "X", "item_id": "i"},
        },
    })
    monkeypatch.setattr(
        postprocess, "cut_out_image",
        lambda image: Image.new("RGBA", image.size, (10, 20, 30, 255)),
    )
    monkeypatch.setattr(
        main.region_edit, "composite",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("composite called")),
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._owned_outputs[job["id"]] = set()
    entry = {"outputs": {"9": {"images": [
        {"filename": "gen.jpg", "subfolder": "", "type": "output"}
    ]}}}
    outputs = await worker._save_outputs(job["id"], entry, _ExtractBackend(_extract_png(plan)))
    assert outputs[0].endswith(".png")
    with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
        assert out.mode == "RGBA"
        expected = (plan["box"][2] - plan["box"][0], plan["box"][3] - plan["box"][1])
        assert out.size == expected
        assert out.width * out.height < plan["source_size"][0] * plan["source_size"][1]


@pytest.mark.asyncio
async def test_save_outputs_fails_extraction_when_nothing_isolated(temp_db_for_api, monkeypatch):
    from PIL import Image

    import app.main as main
    from app import postprocess, studio_extract
    from app.jobs import JobManager

    plan = _extract_plan()
    job = db.create_job({
        "id": "extract-empty", "profile": "flux3_edit", "prompt": "x", "status": "running",
        "policy_rating": "public", "policy_origin": "core", "backend": "local",
        "mode": "local",
        "params": {
            "region_edit": plan,
            "extract": {"target": "x", "name": "X", "item_id": "i"},
        },
    })
    monkeypatch.setattr(
        postprocess, "cut_out_image",
        lambda image: Image.new("RGBA", image.size, (0, 0, 0, 0)),
    )
    worker = JobManager(main.registry, main.backends, main.lora_registry)
    worker._owned_outputs[job["id"]] = set()
    entry = {"outputs": {"9": {"images": [
        {"filename": "gen.jpg", "subfolder": "", "type": "output"}
    ]}}}
    with pytest.raises(studio_extract.ExtractError, match="Nothing was isolated"):
        await worker._save_outputs(job["id"], entry, _ExtractBackend(_extract_png(plan)))
    output_dir = config.OUTPUT_DIR / job["id"]
    assert not list(output_dir.rglob("*")) if output_dir.exists() else True


@pytest.mark.asyncio
async def test_extract_output_requires_area_plan(temp_db_for_api):
    import app.main as main
    from app import studio_extract
    from app.jobs import JobManager

    worker = JobManager(main.registry, main.backends, main.lora_registry)
    with pytest.raises(studio_extract.ExtractError, match="lost its area plan"):
        await worker._extract_output({"params": {"extract": {"target": "x"}}}, b"")


def _extract_case(client, monkeypatch, *, profile="flux3_edit", region=True,
                  name="area-src", params=None):
    from app import main

    _unlocked_profiles(monkeypatch)
    monkeypatch.setattr(main.postprocess, "ensure_background_removal", lambda: None)
    _real_png_upload(name)
    project = client.post("/api/studio/projects", json={
        "name": "Extract", "template": "edit",
    }).json()
    base = f"/api/studio/projects/{project['id']}"
    item_payload = {
        "upload_ids": [name],
        "prompt": "a red chair on a rug",
        "profile": profile,
        "params": params or {},
    }
    item = client.post(f"{base}/batch-edit", json=item_payload).json()["items"][0]
    if region:
        current = db.get_project_item(item["id"])["params"]
        saved = client.post(f"{base}/items/{item['id']}", json={"params": {
            **current,
            "region": {
                "shape": "rect", "x": 0.1, "y": 0.1, "w": 0.4, "h": 0.4,
                "source": f"upload:{name}",
            },
        }})
        assert saved.status_code == 200, saved.text
    return project, item, base


def test_extract_queues_project_job_with_extract_params(temp_db_for_api, monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        project, item, base = _extract_case(client, monkeypatch)
        studio.set_batch_paused(project["id"], True)
        made = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        assert job["source"] == "studio-extract"
        assert job["item_id"] is None
        assert job["project_id"] == project["id"]
        assert job["params"]["extract"]["name"] == "Red chair"
        assert job["params"]["extract"]["target"] == "the red chair"
        assert job["params"]["extract"]["item_id"] == item["id"]
        assert job["params"]["region_edit"]
        assert job["params"]["loras"] == []
        assert job["params"]["lora_mode"] == "off"
        assert "Isolate the red chair" in job["prompt"]
        assert "a red chair on a rug" not in job["prompt"]
        assert "Work only from the first image" in job["prompt"]

        detail = client.get(base).json()
        assert detail["extractions"][0]["job_id"] == job["id"]
        assert detail["extractions"][0]["status"] == "queued"
        assert detail["extractions"][0]["target"] == "the red chair"
        assert detail["extractions"][0]["name"] == "Red chair"
        assert detail["extractions"][0]["item_id"] == item["id"]
        assert detail["extractions"][0]["asset_id"] is None
        assert detail["extractions"][0]["filed"] is False


def test_extract_job_leaves_the_item_untouched(temp_db_for_api, monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        _project, item, base = _extract_case(client, monkeypatch)
        before = db.get_project_item(item["id"])
        made = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert made.status_code == 200, made.text
        after = db.get_project_item(item["id"])
        for key in ("status", "chosen_job_id", "chosen_upload_id"):
            assert after[key] == before[key]
        assert after["params"] == before["params"]
        assert db.jobs_for_item(item["id"]) == []


def test_extract_refuses_without_background_removal(temp_db_for_api, monkeypatch):
    from app import main
    from app.main import app

    with TestClient(app) as client:
        _project, item, base = _extract_case(client, monkeypatch)
        before = db.count_jobs()
        monkeypatch.setattr(
            main.postprocess, "ensure_background_removal",
            lambda: (_ for _ in ()).throw(main.postprocess.BackgroundRemovalMissing("missing")),
        )
        missing = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert missing.status_code == 400
        assert "Install the optional postprocess extra" in missing.text
        assert db.count_jobs() == before

        monkeypatch.setattr(
            main.postprocess, "ensure_background_removal",
            lambda: (_ for _ in ()).throw(
                main.postprocess.PostprocessError("download failed")
            ),
        )
        unready = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert unready.status_code == 400
        assert "Background removal could not start: download failed" in unready.text
        assert db.count_jobs() == before


def test_extract_job_ignores_item_style_seed_and_palette(temp_db_for_api, monkeypatch):
    from app.main import app

    params = {
        "seed": 7,
        "negative": "blurry",
        "style": "noir",
        "style_negative": "soft focus",
        "palette": {"preset": "nordic"},
        "palette_grade": {"lut": "warm"},
        "loras": [{"id": "style-a", "weight": 0.7}],
        "lora_mode": "manual",
    }
    with TestClient(app) as client:
        project, item, base = _extract_case(client, monkeypatch, params=params)
        patched = client.patch(base, json={
            "settings": {
                **project["settings"],
                "palette": {"preset": "neon"},
            },
        })
        assert patched.status_code == 200, patched.text
        made = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        assert job["prompt"].startswith("Isolate the red chair")
        assert "a red chair on a rug" not in job["prompt"]
        assert "color palette" not in job["prompt"]
        assert "snow white" not in job["prompt"]
        assert "hot pink" not in job["prompt"]
        assert job["negative"] == "blurry"
        assert job["params"]["seed"] != 7
        assert "style" not in job["params"]
        assert "style_negative" not in job["params"]
        assert "palette" not in job["params"]
        assert "palette_grade" not in job["params"]
        assert job["params"]["loras"] == []
        assert job["params"]["lora_mode"] == "off"
        assert db.get_project_item(item["id"])["params"]["seed"] == 7


def test_styled_area_item_keeps_style_on_edit_and_omits_it_on_extract(
    temp_db_for_api, monkeypatch,
):
    from app.main import app

    params = {
        "style": "moody noir {prompt}",
        "style_negative": "soft focus, plastic",
    }
    with TestClient(app) as client:
        project, item, base = _extract_case(client, monkeypatch, params=params)
        studio.set_batch_paused(project["id"], True)
        area_edit = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert area_edit.status_code == 200, area_edit.text
        edit_job = db.get_job(area_edit.json()["id"])
        assert "moody noir" in edit_job["prompt"]
        assert "a red chair on a rug" in edit_job["prompt"]
        assert edit_job["params"]["style"]["text"] == "moody noir {prompt}"
        assert "soft focus" in edit_job["negative"]

        extracted = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert extracted.status_code == 200, extracted.text
        extract_job = db.get_job(extracted.json()["id"])
        assert extract_job["prompt"].startswith("Isolate the red chair")
        assert "moody noir" not in extract_job["prompt"]
        assert "style" not in extract_job["params"]
        assert "style_negative" not in extract_job["params"]
        assert "soft focus" not in extract_job["negative"]


def test_palette_project_area_edit_steers_prompt_and_extract_skips_palette(
    temp_db_for_api, monkeypatch,
):
    from app.main import app

    with TestClient(app) as client:
        project, item, base = _extract_case(
            client, monkeypatch, profile="sdxl_edit",
            params={"negative": "blurry", "cfg": 5.0},
        )
        patched = client.patch(base, json={
            "settings": {
                **project["settings"],
                "palette": {"preset": "nordic"},
            },
        })
        assert patched.status_code == 200, patched.text
        studio.set_batch_paused(project["id"], True)

        area_edit = client.post(f"{base}/items/{item['id']}/generate", json={})
        assert area_edit.status_code == 200, area_edit.text
        edit_job = db.get_job(area_edit.json()["id"])
        assert edit_job["profile"] == "sdxl_edit"
        assert "color palette: snow white" in edit_job["prompt"]
        assert "orange" in edit_job["negative"]
        assert "palette_grade" not in edit_job["params"]

        extracted = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert extracted.status_code == 200, extracted.text
        extract_job = db.get_job(extracted.json()["id"])
        assert extract_job["prompt"].startswith("Isolate the red chair")
        assert "color palette" not in extract_job["prompt"]
        assert "snow white" not in extract_job["prompt"]
        assert extract_job["negative"] == "blurry"
        assert "palette" not in extract_job["params"]
        assert "palette_grade" not in extract_job["params"]


@pytest.mark.parametrize("revision", ["", "warmer light"], ids=["retry", "revise"])
def test_retry_extraction_keeps_plan_and_files_once_under_new_job(
    temp_db_for_api, monkeypatch, revision,
):
    from app.main import app

    with TestClient(app) as client:
        project, item, base = _extract_case(client, monkeypatch)
        studio.set_batch_paused(project["id"], True)
        queued = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert queued.status_code == 200, queued.text
        original_id = queued.json()["id"]
        _complete_extraction_job(original_id)
        filed = client.post(f"{base}/assets", json={"job_id": original_id})
        assert filed.status_code == 200, filed.text
        original_asset = next(
            asset for asset in filed.json()["assets"]
            if asset["source_job_id"] == original_id
        )
        original_before = db.get_job(original_id)

        retried = client.post(
            f"/api/jobs/{original_id}/retry",
            json={"revision": revision} if revision else {},
        )
        assert retried.status_code == 200, retried.text
        new_id = retried.json()["id"]
        new_job = db.get_job(new_id)
        assert new_job["source"] == "studio-extract"
        assert new_job["project_id"] == project["id"] and new_job["item_id"] is None
        assert new_job["profile"] == "flux3_edit" and new_job["backend"] == "local"
        assert (
            new_job["params"]["region_edit"]
            == original_before["params"]["region_edit"]
        )
        extract = new_job["params"]["extract"]
        assert extract["target"] == "the red chair"
        assert extract["name"] == "Red chair" and extract["item_id"] == item["id"]
        assert "filed_asset_id" not in extract and "filed_at" not in extract
        assert "style" not in new_job["params"]
        if revision:
            assert f"Additional direction: {revision}" in new_job["prompt"]
        else:
            assert new_job["prompt"] == original_before["prompt"]
        original_after = db.get_job(original_id)
        assert (
            original_after["params"]["extract"]
            == original_before["params"]["extract"]
        )
        assert (
            original_after["params"]["extract"]["filed_asset_id"]
            == original_asset["id"]
        )

        detail = client.get(base).json()
        assert detail["extractions"][0]["job_id"] == new_id
        assert detail["extractions"][0]["filed"] is False

        _complete_extraction_job(new_id)
        new_filed = client.post(f"{base}/assets", json={"job_id": new_id})
        assert new_filed.status_code == 200, new_filed.text
        new_assets = [
            asset for asset in new_filed.json()["assets"]
            if asset["source_job_id"] == new_id
        ]
        assert len(new_assets) == 1 and new_assets[0]["name"] == "Red chair 2"
        again = client.post(f"{base}/assets", json={"job_id": new_id})
        assert again.status_code == 200
        assert len([
            asset for asset in again.json()["assets"]
            if asset["source_job_id"] == new_id
        ]) == 1
        assert client.delete(
            f"{base}/assets/{new_assets[0]['id']}",
        ).status_code == 200
        after_delete = client.post(f"{base}/assets", json={"job_id": new_id})
        assert after_delete.status_code == 200
        assert [
            asset["id"] for asset in after_delete.json()["assets"]
        ] == [original_asset["id"]]
        assert db.unfiled_extractions(project["id"]) == []


def test_retry_extraction_refuses_non_local_backend(temp_db_for_api, monkeypatch):
    from app import main
    from app.backends import Backend
    from app.main import app

    _unlocked_profiles(monkeypatch)
    project = studio.create_project("Retry remote extraction", "edit")
    job = _extraction_job(
        project["id"], "retry-remote-extract", backend="remote-std",
    )
    before = db.count_jobs()
    with TestClient(app) as client:
        remote = Backend(
            id="remote-std", label="remote", url="http://127.0.0.1:9999",
            kind="remote", tier="standard", enabled=True, check_models=False,
            rating="public", origin="core",
        )
        monkeypatch.setitem(main.backends.backends, "remote-std", remote)
        refused = client.post(f"/api/jobs/{job['id']}/retry", json={})
    assert refused.status_code == 400
    assert "Extract runs on local backends only." in refused.text
    assert db.count_jobs() == before
    assert db.get_job(job["id"])["params"]["extract"] == job["params"]["extract"]


LOCAL_ONLY = {"X-Kiyora-Agent-Scope": "local"}


@pytest.mark.parametrize("headers", [None, LOCAL_ONLY], ids=["ui", "agent"])
def test_extract_refuses_non_local_targets(temp_db_for_api, monkeypatch, headers):
    import copy

    from app import main
    from app.backends import Backend
    from app.main import app

    with TestClient(app) as client:
        _project, item, base = _extract_case(client, monkeypatch)
        before = db.count_jobs()
        path = f"{base}/items/{item['id']}/extract"

        paid_profile = copy.copy(main.registry.profiles["flux3_edit"])
        paid_profile.id = "flux3_edit_paid_test"
        paid_profile.tier = "paid"
        paid_profile.default_backend = None
        monkeypatch.setitem(main.registry.profiles, paid_profile.id, paid_profile)
        refused = client.post(path, json={
            "target": "the red chair", "profile": paid_profile.id,
        }, headers=headers)
        assert refused.status_code == 400
        assert "Extract runs on local backends only." in refused.text
        assert db.count_jobs() == before
        assert db.paid_recent(10) == []

        for backend_id, tier in (("remote-paid", "paid"), ("remote-std", "standard")):
            remote = Backend(
                id=backend_id, label=backend_id, url="http://127.0.0.1:9999",
                kind="remote", tier=tier, enabled=True, check_models=False,
                rating="public", origin="core",
            )
            monkeypatch.setitem(main.backends.backends, backend_id, remote)
            monkeypatch.setattr(main.backends, "default_id", backend_id)
            refused = client.post(path, json={"target": "the red chair"}, headers=headers)
            assert refused.status_code == 400
            assert "Extract runs on local backends only." in refused.text
            assert db.count_jobs() == before
            assert db.paid_recent(10) == []

        monkeypatch.setattr(main.backends, "default_id", "local")
        allowed = client.post(path, json={"target": "the red chair"}, headers=headers)
        assert allowed.status_code == 200, allowed.text
        job = db.get_job(allowed.json()["id"])
        assert job["backend"] == "local" and job["mode"] == "local"
        assert db.count_jobs() == before + 1


def test_extract_backend_is_pinned_after_readiness_wait(temp_db_for_api, monkeypatch):
    from app import main
    from app.backends import Backend
    from app.main import app
    from app.schemas import JobCreate
    from app.workflows import WorkflowError

    with TestClient(app) as client:
        _project, item, base = _extract_case(client, monkeypatch)
        remote = Backend(
            id="remote-std", label="remote", url="http://127.0.0.1:9999",
            kind="remote", tier="standard", enabled=True, check_models=False,
            rating="public", origin="core",
        )
        monkeypatch.setitem(main.backends.backends, "remote-std", remote)

        def switch_default():
            main.backends.default_id = "remote-std"

        monkeypatch.setattr(
            main.postprocess, "ensure_background_removal", switch_default,
        )
        made = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert made.status_code == 200, made.text
        job = db.get_job(made.json()["id"])
        assert job["backend"] == "local"
        assert main.backends.default_id == "remote-std"

        before = db.count_jobs()
        with pytest.raises(WorkflowError, match="Extract runs on local backends only"):
            main._make_job(JobCreate(
                profile="flux3_edit",
                prompt="Isolate x",
                params={"extract": {"target": "x", "name": "X", "item_id": "i"}},
                backend="remote-std",
            ))
        assert db.count_jobs() == before


def test_extraction_follows_batch_pause_and_cancel(temp_db_for_api, monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        project, item, base = _extract_case(client, monkeypatch)
        studio.set_batch_paused(project["id"], True)
        first = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        assert first.status_code == 200, first.text
        first_id = first.json()["id"]
        assert db.count_active_project_jobs(project["id"]) == 1
        assert db.claim_next_job() is None
        assert db.get_job(first_id)["status"] == "queued"

        studio.set_batch_paused(project["id"], False)
        claimed = db.claim_next_job()
        assert claimed and claimed["id"] == first_id
        assert claimed["status"] == "running"

        studio.set_batch_paused(project["id"], True)
        second = client.post(f"{base}/items/{item['id']}/extract", json={
            "target": "the red chair",
        })
        second_id = second.json()["id"]
        assert db.count_active_project_jobs(project["id"]) == 2
        cancelled = db.cancel_queued_project_jobs(project["id"])
        assert cancelled == [second_id]
        assert db.get_job(second_id)["status"] == "cancelled"
        assert db.get_job(first_id)["status"] == "running"
        assert db.count_active_project_jobs(project["id"]) == 1


def test_project_detail_lists_every_unfiled_extraction(temp_db_for_api):
    from app import main

    project = studio.create_project("Extraction archive", "edit")
    base_time = "2026-01-01T00:"
    for index in range(25):
        job_id = f"new{index:02d}" + "0" * 27
        db.create_job({
            "id": job_id,
            "profile": "flux3_edit",
            "prompt": "Isolate x",
            "status": "succeeded",
            "source": "studio-extract",
            "project_id": project["id"],
            "params": {"extract": {
                "target": f"new {index}", "name": f"New {index}", "item_id": "item",
                "filed_asset_id": f"asset-{index}",
            }},
            "created_at": f"{base_time}{index:02d}:00.000+00:00",
        })
    older_id = "older-unfiled" + "0" * 19
    db.create_job({
        "id": older_id,
        "profile": "flux3_edit",
        "prompt": "Isolate x",
        "status": "succeeded",
        "source": "studio-extract",
        "project_id": project["id"],
        "params": {"extract": {
            "target": "older", "name": "Older", "item_id": "item",
        }},
        "created_at": "2025-01-01T00:00:00.000+00:00",
    })
    db.update_job(older_id, outputs=[f"{older_id}/cut.png"])
    filed_id = "older-filed" + "0" * 21
    db.create_job({
        "id": filed_id,
        "profile": "flux3_edit",
        "prompt": "Isolate x",
        "status": "succeeded",
        "source": "studio-extract",
        "project_id": project["id"],
        "params": {"extract": {
            "target": "filed", "name": "Filed", "item_id": "item",
            "filed_asset_id": "asset-1",
        }},
        "created_at": "2024-01-01T00:00:00.000+00:00",
    })

    entries = main._studio_detail(project["id"])["extractions"]
    by_id = {entry["job_id"]: entry for entry in entries}
    assert len(entries) == 21
    assert by_id[older_id]["filed"] is False
    assert by_id[older_id]["output_url"] == f"/media/outputs/{older_id}/cut.png"
    assert filed_id not in by_id
    assert [job["id"] for job in db.unfiled_extractions(project["id"])] == [older_id]


def test_extract_needs_target_area_and_edit_profile(temp_db_for_api, monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        _project, item, base = _extract_case(client, monkeypatch, region=False)
        path = f"{base}/items/{item['id']}/extract"
        blank = client.post(path, json={"target": "   "})
        assert blank.status_code == 400
        assert blank.json()["detail"] == (
            'Name what to extract, for example "the red chair".'
        )
        no_area = client.post(path, json={"target": "the red chair"})
        assert no_area.status_code == 400
        assert "Mark an area around what to extract first." in no_area.text

        saved = client.post(f"{base}/items/{item['id']}", json={"params": {
            "region": {
                "shape": "rect", "x": 0.1, "y": 0.1, "w": 0.4, "h": 0.4,
                "source": "upload:area-src",
            },
        }})
        assert saved.status_code == 200
        wrong_profile = client.post(path, json={
            "target": "the red chair", "profile": "sdxl_fast",
        })
        assert wrong_profile.status_code == 400
        assert "image-edit profile" in wrong_profile.text
        assert db.count_jobs() == 0


def _extraction_job(
    project_id: str,
    job_id: str,
    *,
    target: str = "the red chair",
    name: str = "Red chair",
    status: str = "succeeded",
    output: bytes | None = None,
    created_at: str | None = None,
    backend: str = "local",
):
    from app import config

    db.create_job({
        "id": job_id,
        "profile": "flux3_edit",
        "prompt": "Isolate the red chair",
        "status": status,
        "source": "studio-extract",
        "project_id": project_id,
        "backend": backend,
        "mode": "local",
        "policy_rating": "public",
        "policy_origin": "core",
        "params": {"extract": {"target": target, "name": name, "item_id": "item-1"}},
        "created_at": created_at or db.now_iso(),
    })
    if status == "succeeded":
        if output is None:
            from PIL import Image

            buffer = io.BytesIO()
            Image.new("RGBA", (16, 16), (200, 0, 0, 255)).save(buffer, "PNG")
            output = buffer.getvalue()
        folder = config.OUTPUT_DIR / job_id
        folder.mkdir(parents=True, exist_ok=True)
        relative = f"{job_id}/cut.png"
        (config.OUTPUT_DIR / relative).write_bytes(output)
        db.update_job(job_id, outputs=[relative])
    return db.get_job(job_id)


def _complete_extraction_job(job_id: str) -> None:
    from PIL import Image

    folder = config.OUTPUT_DIR / job_id
    folder.mkdir(parents=True, exist_ok=True)
    relative = f"{job_id}/cut.png"
    buffer = io.BytesIO()
    Image.new("RGBA", (16, 16), (200, 0, 0, 255)).save(buffer, "PNG")
    (config.OUTPUT_DIR / relative).write_bytes(buffer.getvalue())
    db.update_job(job_id, status="succeeded", outputs=[relative])


def test_filing_extraction_creates_prop_cast_member(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Filed props", "edit")
    job = _extraction_job(project["id"], "filed-prop-job")
    with TestClient(app) as client:
        response = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
    assert response.status_code == 200, response.text
    detail = response.json()
    assert len(detail["assets"]) == 1
    asset = detail["assets"][0]
    assert asset["role"] == "prop"
    assert asset["name"] == "Red chair"
    assert asset["prompt"] == "the red chair"
    assert asset["source_job_id"] == job["id"]
    assert asset["upload_id"]
    upload = db.get_upload(asset["upload_id"])
    from PIL import Image

    with Image.open(upload["path"]) as image:
        assert image.mode == "RGBA"
    refreshed = db.get_job(job["id"])
    assert refreshed["params"]["extract"]["filed_asset_id"] == asset["id"]
    assert refreshed["params"]["extract"]["filed_at"]
    entry = detail["extractions"][0]
    assert entry["filed"] is True and entry["asset_id"] == asset["id"]


def test_filing_extraction_twice_is_a_no_op(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Filed once", "edit")
    job = _extraction_job(project["id"], "filed-once-job")
    with TestClient(app) as client:
        first = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
        assert first.status_code == 200
        uploads = len(db.list_uploads())
        second = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
    assert second.status_code == 200
    assert len(second.json()["assets"]) == 1
    assert len(db.list_uploads()) == uploads


@pytest.mark.asyncio
async def test_concurrent_filing_creates_one_asset(temp_db_for_api):
    import httpx

    from app import main

    project = studio.create_project("Concurrent filing", "edit")
    job = _extraction_job(project["id"], "concurrent-job")
    async with (
        main.app.router.lifespan_context(main.app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app),
            base_url="http://kiyora.test",
        ) as client,
    ):
        responses = await asyncio.gather(
            client.post(
                f"/api/studio/projects/{project['id']}/assets",
                json={"job_id": job["id"]},
            ),
            client.post(
                f"/api/studio/projects/{project['id']}/assets",
                json={"job_id": job["id"]},
            ),
        )
    assert all(response.status_code == 200 for response in responses)
    assert len(db.list_project_assets(project["id"])) == 1
    assert len(db.list_uploads()) == 1
    assert len(list(config.INPUT_DIR.iterdir())) == 1


def test_removed_cast_member_is_not_refiled(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Removed extraction", "edit")
    job = _extraction_job(project["id"], "removed-job")
    with TestClient(app) as client:
        filed = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        ).json()
        asset_id = filed["assets"][0]["id"]
        assert client.delete(
            f"/api/studio/projects/{project['id']}/assets/{asset_id}",
        ).status_code == 200
        for _ in range(2):
            detail = client.get(f"/api/studio/projects/{project['id']}").json()
            assert detail["assets"] == []
            entry = detail["extractions"][0]
            assert entry["filed"] is True and entry["asset_id"] is None
        again = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
        assert again.status_code == 200
        assert again.json()["assets"] == []
        assert db.unfiled_extractions(project["id"]) == []

    older = studio.create_project("Removed old extraction", "edit")
    old_job = _extraction_job(older["id"], "removed-old-job")
    with TestClient(app) as client:
        filed = client.post(
            f"/api/studio/projects/{older['id']}/assets", json={"job_id": old_job["id"]},
        ).json()
        asset_id = filed["assets"][0]["id"]
        for index in range(25):
            _extraction_job(
                older["id"], f"newer-{index:02d}" + "0" * 21,
                status="failed",
                created_at=f"2026-01-01T00:{index:02d}:00.000+00:00",
            )
        assert client.delete(
            f"/api/studio/projects/{older['id']}/assets/{asset_id}",
        ).status_code == 200
        detail = client.get(f"/api/studio/projects/{older['id']}").json()
        assert detail["assets"] == []
        again = client.post(
            f"/api/studio/projects/{older['id']}/assets", json={"job_id": old_job["id"]},
        )
        assert again.status_code == 200
        assert again.json()["assets"] == []
        assert db.unfiled_extractions(older["id"]) == []


def test_old_unfiled_extraction_files_once(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Old unfiled", "edit")
    old_job = _extraction_job(
        project["id"], "old-unfiled-job",
        created_at="2025-01-01T00:00:00.000+00:00",
    )
    for index in range(25):
        _extraction_job(
            project["id"], f"newer-{index:02d}" + "0" * 21,
            created_at=f"2026-01-01T00:{index:02d}:00.000+00:00",
        )
    with TestClient(app) as client:
        first = client.post(
            f"/api/studio/projects/{project['id']}/assets",
            json={"job_id": old_job["id"]},
        )
        assert first.status_code == 200, first.text
        assert len(first.json()["assets"]) == 1
        second = client.post(
            f"/api/studio/projects/{project['id']}/assets",
            json={"job_id": old_job["id"]},
        )
        assert second.status_code == 200
        client.get(f"/api/studio/projects/{project['id']}")
    assert len(db.list_project_assets(project["id"])) == 1


def test_failed_filing_can_retry(temp_db_for_api, monkeypatch):
    from app import main
    from app.main import app

    project = studio.create_project("Retry filing", "edit")
    job = _extraction_job(project["id"], "retry-filing-job")
    original = main._register_output_as_upload
    attempts = {"n": 0}

    def flaky(job_id, source):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("upload registration failed")
        return original(job_id, source)

    monkeypatch.setattr(main, "_register_output_as_upload", flaky)
    jobs_before = db.count_jobs()
    with TestClient(app, raise_server_exceptions=False) as client:
        failed = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
        assert failed.status_code == 500
        assert db.get_job(job["id"])["status"] == "succeeded"
        assert "filed_asset_id" not in db.get_job(job["id"])["params"]["extract"]
        assert [entry["id"] for entry in db.unfiled_extractions(project["id"])] == [job["id"]]
        retried = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
        assert retried.status_code == 200, retried.text
        assert len(retried.json()["assets"]) == 1
    assert db.count_jobs() == jobs_before


def test_second_extraction_of_same_target_gets_unique_name(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Unique cast names", "edit")
    first_job = _extraction_job(project["id"], "unique-first")
    second_job = _extraction_job(project["id"], "unique-second")
    with TestClient(app) as client:
        client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": first_job["id"]},
        )
        result = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": second_job["id"]},
        )
    assert result.status_code == 200
    names = sorted(asset["name"] for asset in result.json()["assets"])
    assert names == ["Red chair", "Red chair 2"]


def test_filing_extraction_of_deleted_project_is_404(temp_db_for_api):
    from app.main import app

    project = studio.create_project("Deleted filing", "edit")
    job = _extraction_job(project["id"], "deleted-filing-job")
    with TestClient(app) as client:
        assert client.delete(f"/api/studio/projects/{project['id']}").status_code == 200
        response = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
    assert response.status_code == 404
    assert db.get_job(job["id"]) is not None


def test_filed_cut_out_keeps_grey_under_zero_alpha(temp_db_for_api):
    import io

    from PIL import Image

    from app import config, studio_extract
    from app.main import app

    plan = {
        "box": [0, 0, 20, 20],
        "inner": [5, 5, 15, 15],
        "crop_size": [40, 40],
        "source_size": [20, 20],
    }

    def remove(image):
        out = Image.new("RGBA", image.size, (0, 0, 0, 0))
        out.paste((200, 0, 0, 255), (4, 4, 16, 16))
        return out

    buffer = io.BytesIO()
    Image.new("RGB", (40, 40), (240, 240, 240)).save(buffer, "PNG")
    cut = studio_extract.cut_out(buffer.getvalue(), plan, remove=remove)
    project = studio.create_project("Grey matte", "edit")
    job = _extraction_job(project["id"], "grey-matte-job", output=cut)
    source_path = config.OUTPUT_DIR / job["outputs"][0]
    with TestClient(app) as client:
        response = client.post(
            f"/api/studio/projects/{project['id']}/assets", json={"job_id": job["id"]},
        )
    assert response.status_code == 200, response.text
    upload = db.get_upload(response.json()["assets"][0]["upload_id"])
    with Image.open(upload["path"]) as image:
        rgba = image.convert("RGBA")
        assert rgba.getpixel((0, 0)) == (128, 128, 128, 0)
        assert any(pixel[3] > 0 for pixel in rgba.get_flattened_data())
    assert Path(upload["path"]).read_bytes() == source_path.read_bytes()
