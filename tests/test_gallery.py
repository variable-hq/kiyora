from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

FIXTURE = Path(__file__).parent / "fixtures" / "gallery_api_contract.json"


def _registry_profile(main, profile_id: str):
    if profile_id not in main.registry.profiles:
        main.registry.reload()
    return main.registry.profiles[profile_id]


def _job(
    job_id: str,
    *,
    mode: str = "local",
    output_name: str = "out.png",
    profile: str = "sdxl_fast",
    **extra,
):
    from app import config, db

    db.create_job({
        "id": job_id,
        "profile": profile,
        "prompt": f"prompt for {job_id}",
        "status": "succeeded",
        "mode": mode,
        "backend": "local" if mode == "local" else "paid-gpu",
        **extra,
    })
    folder = config.OUTPUT_DIR / job_id
    folder.mkdir(parents=True)
    output = folder / output_name
    output.write_bytes(f"{job_id}-output".encode())
    db.update_job(job_id, outputs=[f"{job_id}/{output_name}"])
    return db.get_job(job_id)


def test_gallery_contract_fixture_declares_scoped_endpoints():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    assert fixture["contract"] == "kiyora-gallery-v1"
    assert fixture["scope"]["default"] == "local"
    assert fixture["scope"]["values"] == ["local", "paid", "all"]
    assert {
        (endpoint["method"], endpoint["path"])
        for endpoint in fixture["endpoints"]
    } >= {
        ("GET", "/api/gallery"),
        ("PATCH", "/api/gallery/{job_id}"),
        ("POST", "/api/gallery/{job_id}/trash"),
        ("POST", "/api/gallery/{job_id}/restore"),
        ("POST", "/api/jobs/{job_id}/favorite"),
        ("POST", "/api/gallery/bulk"),
        ("POST", "/api/jobs/{job_id}/use-as-input"),
    }
    assert fixture["reference_eligibility"]["success"]["method"] == "POST"


def test_gallery_contract_fixture_matches_representative_list_response(
    temp_db_for_api,
):
    import app.main as main
    from app import db

    _job(
        "fixture-card",
        title="Fixture Card",
        prompt="portrait in soft light",
        created_at="2026-01-01T00:00:00.000+00:00",
    )
    db.update_gallery_job(
        "fixture-card",
        mode="local",
        folder="Ideas",
        tags=["portrait", "hero"],
    )

    with TestClient(main.app) as client:
        response = client.get(
            "/api/gallery?mode=local&folder=Ideas&tag=portrait&limit=1&offset=0"
        )

    assert response.status_code == 200
    actual = response.json()
    assert actual["items"][0]["outputs"][0]["label"].startswith(
        "kiyora_v1.0_sdxl_fixture-card_"
    )
    actual["items"][0]["outputs"][0]["label"] = "<download-name>"
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert actual == fixture["responses"]["list"]


def test_gallery_metadata_migrates_without_backfill(temp_db):
    temp_db.create_job({"id": "legacy", "profile": "sdxl_fast", "prompt": "old"})

    with temp_db.connect() as conn:
        conn.execute("DROP INDEX IF EXISTS idx_jobs_gallery_trash_created")
        conn.execute("ALTER TABLE jobs DROP COLUMN gallery_trashed_at")
        conn.execute("ALTER TABLE jobs DROP COLUMN gallery_tags")
        conn.execute("ALTER TABLE jobs DROP COLUMN gallery_folder")
        conn.execute("ALTER TABLE jobs DROP COLUMN favorite")

    temp_db.init_db()
    legacy = temp_db.get_job("legacy")
    assert legacy["gallery_folder"] is None
    assert legacy["gallery_tags"] == []
    assert legacy["gallery_trashed_at"] is None
    assert not legacy["favorite"]

    with temp_db.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    assert {
        "gallery_folder",
        "gallery_tags",
        "gallery_trashed_at",
        "favorite",
    } <= columns


def test_gallery_list_is_scoped_and_reports_reference_eligibility(
    temp_db_for_api,
):
    import app.main as main

    _job("local-card")
    _job("paid-card", mode="paid")
    _job("not-media", output_name="manifest.txt")

    with TestClient(main.app) as client:
        local = client.get("/api/gallery?mode=local")
        paid = client.get("/api/gallery?mode=paid")
        invalid = client.get("/api/gallery?mode=other")

        assert local.status_code == 200
        assert local.json()["contract"] == "kiyora-gallery-v1"
        assert local.json()["mode"] == "local"
        assert [item["id"] for item in local.json()["items"]] == [
            "not-media",
            "local-card",
        ]
        refs = {item["id"]: item["reference"] for item in local.json()["items"]}
        assert refs["local-card"] == {
            "eligible": True,
            "kind": "image",
            "method": "POST",
            "url": "/api/jobs/local-card/use-as-input?mode=local",
        }
        assert refs["not-media"]["eligible"] is False
        assert refs["not-media"]["code"] == "OUTPUT_KIND_UNSUPPORTED"
        assert [item["id"] for item in paid.json()["items"]] == ["paid-card"]
        assert invalid.status_code == 400


def test_gallery_list_filters_trash_folder_and_tag(temp_db_for_api):
    import app.main as main
    from app import db

    _job("first")
    _job("second")
    with TestClient(main.app) as client:
        organized = client.patch(
            "/api/gallery/first?mode=local",
            json={
                "gallery_folder": "Campaign",
                "gallery_tags": ["Portrait", "Hero"],
            },
        )
        assert organized.status_code == 200
        trashed = client.post("/api/gallery/first/trash?mode=local")
        assert trashed.status_code == 200

        active = client.get("/api/gallery?mode=local")
        trash = client.get(
            "/api/gallery?mode=local&trashed=true&folder=Campaign&tag=portrait"
        )
        unfiled = client.get("/api/gallery?mode=local&folder=")
        gallery_page = client.get("/outputs?mode=local")

    assert [item["id"] for item in active.json()["items"]] == ["second"]
    assert [item["id"] for item in trash.json()["items"]] == ["first"]
    assert "/?job=first" not in gallery_page.text
    assert "/?job=second" in gallery_page.text
    assert [item["id"] for item in unfiled.json()["items"]] == ["second"]
    assert active.json()["folders"] == [
        {"name": None, "query": "", "count": 1},
    ]
    assert trash.json()["tags"] == [
        {"name": "Hero", "count": 1},
        {"name": "Portrait", "count": 1},
    ]
    assert db.get_job("first")["gallery_tags"] == ["Portrait", "Hero"]


def test_unfiled_query_does_not_collide_with_a_named_folder(temp_db_for_api):
    import app.main as main

    _job("actually-unfiled")
    _job("named-unfiled")
    with TestClient(main.app) as client:
        organized = client.patch(
            "/api/gallery/named-unfiled?mode=local",
            json={"gallery_folder": "Unfiled"},
        )
        unfiled = client.get("/api/gallery?mode=local&folder=")
        named = client.get("/api/gallery?mode=local&folder=Unfiled")

    assert organized.status_code == 200
    assert [item["id"] for item in unfiled.json()["items"]] == [
        "actually-unfiled",
    ]
    assert [item["id"] for item in named.json()["items"]] == ["named-unfiled"]
    assert unfiled.json()["folders"] == [
        {"name": None, "query": "", "count": 1},
        {"name": "Unfiled", "query": "Unfiled", "count": 1},
    ]


def test_outputs_excludes_trash_before_legacy_window(temp_db_for_api):
    import app.main as main
    from app import db

    active = _job(
        "older-active",
        created_at="2026-01-01T00:00:00.000+00:00",
    )
    for index in range(400):
        job_id = f"trashed-{index:03d}"
        db.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": job_id,
            "status": "succeeded",
            "created_at": f"2026-01-02T00:{index // 60:02d}:{index % 60:02d}.000+00:00",
        })
    with db.connect() as conn:
        conn.executemany(
            "UPDATE jobs SET gallery_trashed_at = ? WHERE id = ?",
            [
                ("2026-01-03T00:00:00.000+00:00", f"trashed-{index:03d}")
                for index in range(400)
            ],
        )

    with TestClient(main.app) as client:
        page = client.get("/outputs?mode=local")
        gallery = client.get("/api/gallery?mode=local")

    assert page.status_code == 200
    assert f"/?job={active['id']}" in page.text
    assert [item["id"] for item in gallery.json()["items"]] == ["older-active"]


def test_gallery_hydrates_only_the_requested_page_once(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    # Explicit timestamps: three jobs created back to back can share a millisecond.
    _job("page-one", created_at="2026-01-01T00:00:01.000+00:00")
    _job("page-two", created_at="2026-01-01T00:00:02.000+00:00")
    _job("page-three", created_at="2026-01-01T00:00:03.000+00:00")
    original_hydrate = main._gallery_item
    original_resolve = main._registered_output_path
    hydrated: list[str] = []
    resolved: list[str] = []

    def track_hydrate(job, **kwargs):
        hydrated.append(job["id"])
        return original_hydrate(job, **kwargs)

    def track_resolve(relative_path):
        resolved.append(relative_path)
        return original_resolve(relative_path)

    monkeypatch.setattr(main, "_gallery_item", track_hydrate)
    monkeypatch.setattr(main, "_registered_output_path", track_resolve)

    with TestClient(main.app) as client:
        response = client.get("/api/gallery?mode=local&limit=1")

    assert response.status_code == 200
    assert response.json()["total"] == 3
    assert len(response.json()["items"]) == 1
    assert hydrated == ["page-three"]
    assert len(resolved) == 3


def test_gallery_mutations_preserve_job_media_studio_and_accounting(
    temp_db_for_api,
):
    import app.main as main
    from app import config, db

    job_id = "retained"
    original = _job(
        job_id,
        project_id="project-1",
        item_id="item-1",
        parent_id="parent-1",
        policy_rating="public",
        policy_origin="core",
    )
    db.paid_insert(job_id, "paid-gpu", "sdxl_fast", 1.25)
    output = config.OUTPUT_DIR / job_id / "out.png"
    before = output.read_bytes()

    with TestClient(main.app) as client:
        trash = client.post(f"/api/gallery/{job_id}/trash?mode=local")
        assert trash.status_code == 200
        assert trash.json()["changed"] is True
        assert trash.json()["item"]["gallery_trashed_at"]
        repeated = client.post(f"/api/gallery/{job_id}/trash?mode=local")
        assert repeated.json()["changed"] is False
        assert client.get(f"/api/jobs/{job_id}").status_code == 200
        assert client.get(f"/media/outputs/{job_id}/out.png").status_code == 200
        restore = client.post(f"/api/gallery/{job_id}/restore?mode=local")
        assert restore.status_code == 200
        assert restore.json()["changed"] is True
        repeated_restore = client.post(
            f"/api/gallery/{job_id}/restore?mode=local"
        )
        assert repeated_restore.json()["changed"] is False

    current = db.get_job(job_id)
    for field in (
        "profile",
        "prompt",
        "outputs",
        "project_id",
        "item_id",
        "parent_id",
        "policy_rating",
        "policy_origin",
        "status",
    ):
        assert current[field] == original[field]
    assert output.read_bytes() == before
    with db.connect() as conn:
        ledger = conn.execute(
            "SELECT job_id, estimated_usd, state FROM paid_ledger WHERE job_id = ?",
            (job_id,),
        ).fetchone()
    assert dict(ledger) == {
        "job_id": job_id,
        "estimated_usd": 1.25,
        "state": "reserved",
    }


def test_gallery_patch_validates_metadata_and_reports_unchanged(
    temp_db_for_api,
):
    import app.main as main

    _job("organize")
    with TestClient(main.app) as client:
        invalid_folder = client.patch(
            "/api/gallery/organize?mode=local",
            json={"gallery_folder": "x" * 81},
        )
        invalid_tag = client.patch(
            "/api/gallery/organize?mode=local",
            json={"gallery_tags": ["portrait", "Portrait"]},
        )
        no_fields = client.patch("/api/gallery/organize?mode=local", json={})
        unknown = client.patch(
            "/api/gallery/organize?mode=local",
            json={"gallery_folder": "Ideas", "path": "/tmp/nope"},
        )
        changed = client.patch(
            "/api/gallery/organize?mode=local",
            json={"gallery_folder": "  Ideas  ", "gallery_tags": ["Hero"]},
        )
        unchanged = client.patch(
            "/api/gallery/organize?mode=local",
            json={"gallery_folder": "Ideas", "gallery_tags": ["Hero"]},
        )

    assert invalid_folder.status_code == 400
    assert invalid_tag.status_code == 400
    assert no_fields.status_code == 400
    assert unknown.status_code == 400
    assert changed.json()["changed"] is True
    assert changed.json()["item"]["gallery_folder"] == "Ideas"
    assert unchanged.json()["changed"] is False


def test_gallery_bulk_reports_partial_failures_without_crossing_scope(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import db

    rated = replace(
        _registry_profile(main, "sdxl_fast"),
        id="rated-gallery",
        rating="nsfw",
        origin="overlay",
        enabled=True,
        requires_models=[],
        modes=["local"],
    )
    monkeypatch.setitem(main.registry.profiles, rated.id, rated)
    db.set_setting("rated_overlay_consent", "0")
    _job("visible")
    _job("paid", mode="paid")
    _job(
        "policy-hidden",
        profile=rated.id,
        policy_rating="nsfw",
        policy_origin="overlay",
    )

    with TestClient(main.app) as client:
        foreign = client.post("/api/gallery/paid/trash?mode=local")
        policy_hidden = client.patch(
            "/api/gallery/policy-hidden?mode=local",
            json={"gallery_folder": "Private"},
        )
        bulk = client.post(
            "/api/gallery/bulk?mode=local",
            json={
                "action": "trash",
                "ids": ["visible", "missing", "paid", "policy-hidden"],
            },
        )
        duplicate = client.post(
            "/api/gallery/bulk?mode=local",
            json={"action": "restore", "ids": ["visible", "visible"]},
        )

    assert foreign.status_code == 404
    assert policy_hidden.status_code == 404
    assert bulk.status_code == 207
    body = bulk.json()
    assert body["requested"] == 4
    assert body["updated"] == ["visible"]
    assert body["unchanged"] == []
    assert {
        (item["id"], item["code"]) for item in body["failed"]
    } == {
        ("missing", "NOT_FOUND"),
        ("paid", "NOT_FOUND"),
        ("policy-hidden", "NOT_FOUND"),
    }
    assert duplicate.status_code == 400
    assert db.get_job("visible")["gallery_trashed_at"]
    assert db.get_job("paid")["gallery_trashed_at"] is None
    assert db.get_job("policy-hidden")["gallery_trashed_at"] is None


def test_gallery_bulk_organize_is_atomic_per_item_and_preserves_ids(
    temp_db_for_api,
):
    import app.main as main
    from app import db

    _job("one")
    _job("two")
    before_one = db.get_job("one")
    before_two = db.get_job("two")

    with TestClient(main.app) as client:
        response = client.post(
            "/api/gallery/bulk?mode=local",
            json={
                "action": "organize",
                "ids": ["one", "two"],
                "gallery_folder": "Selections",
                "gallery_tags": ["favorite", "v1"],
            },
        )
        repeated = client.post(
            "/api/gallery/bulk?mode=local",
            json={
                "action": "organize",
                "ids": ["one", "two"],
                "gallery_folder": "Selections",
                "gallery_tags": ["favorite", "v1"],
            },
        )

    assert response.status_code == 200
    assert response.json()["updated"] == ["one", "two"]
    assert response.json()["failed"] == []
    assert repeated.json()["unchanged"] == ["one", "two"]
    assert db.get_job("one")["outputs"] == before_one["outputs"]
    assert db.get_job("two")["outputs"] == before_two["outputs"]


def test_gallery_favorites_toggle_filter_bulk_scope_and_trash(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db

    rated = replace(
        _registry_profile(main, "sdxl_fast"),
        id="rated-favorites",
        rating="nsfw",
        origin="overlay",
        enabled=True,
        requires_models=[],
        modes=["local"],
    )
    monkeypatch.setitem(main.registry.profiles, rated.id, rated)
    db.set_setting("rated_overlay_consent", "0")
    _job("first")
    _job("second")
    _job("paid", mode="paid")
    _job(
        "policy-hidden",
        profile=rated.id,
        policy_rating="nsfw",
        policy_origin="overlay",
    )

    with TestClient(main.app) as client:
        invalid = client.post(
            "/api/jobs/first/favorite?mode=local",
            json={"favorite": "yes"},
        )
        unknown = client.post(
            "/api/jobs/first/favorite?mode=local",
            json={"favorite": True, "extra": 1},
        )
        foreign = client.post(
            "/api/jobs/paid/favorite?mode=local",
            json={"favorite": True},
        )
        hidden = client.post(
            "/api/jobs/policy-hidden/favorite?mode=local",
            json={"favorite": True},
        )
        missing = client.post(
            "/api/jobs/missing/favorite?mode=local",
            json={"favorite": True},
        )
        favorited = client.post(
            "/api/jobs/first/favorite?mode=local",
            json={"favorite": True},
        )
        repeated = client.post(
            "/api/jobs/first/favorite?mode=local",
            json={"favorite": True},
        )
        snapshot = client.get("/api/jobs/first")
        favorites = client.get("/api/gallery?mode=local&favorites=true")
        all_local = client.get("/api/gallery?mode=local")
        bulk = client.post(
            "/api/gallery/bulk?mode=local",
            json={
                "action": "favorite",
                "ids": ["first", "second", "paid", "missing"],
            },
        )
        bulk_unfavorite = client.post(
            "/api/gallery/bulk?mode=local",
            json={"action": "unfavorite", "ids": ["first"]},
        )
        trashed = client.post("/api/gallery/second/trash?mode=local")
        restored = client.post("/api/gallery/second/restore?mode=local")
        page = client.get("/outputs?mode=local&favorites=1")

    assert invalid.status_code == 400
    assert unknown.status_code == 400
    assert foreign.status_code == 404
    assert hidden.status_code == 404
    assert missing.status_code == 404
    assert favorited.status_code == 200
    assert favorited.json()["changed"] is True
    assert favorited.json()["item"]["favorite"] is True
    assert repeated.json()["changed"] is False
    assert snapshot.json()["favorite"] is True
    assert [item["id"] for item in favorites.json()["items"]] == ["first"]
    assert favorites.json()["favorite_count"] == 1
    assert favorites.json()["favorites"] is True
    assert favorites.json()["total"] == 1
    assert all_local.json()["favorite_count"] == 1
    assert all_local.json()["favorites"] is False
    assert [item["id"] for item in all_local.json()["items"]] == ["second", "first"]
    assert bulk.status_code == 207
    assert bulk.json()["updated"] == ["second"]
    assert bulk.json()["unchanged"] == ["first"]
    assert {item["id"] for item in bulk.json()["failed"]} == {"paid", "missing"}
    assert bulk_unfavorite.status_code == 200
    assert bulk_unfavorite.json()["updated"] == ["first"]
    assert trashed.json()["item"]["favorite"] is True
    assert restored.json()["item"]["favorite"] is True
    assert 'id="outputs-tab-favorites"' in page.text
    assert 'aria-selected="true"' in page.text
    assert 'data-favorite="second"' in page.text
    assert "job=second" in page.text
    assert "job=first" not in page.text


def test_gallery_favorite_rejects_missing_output_file(temp_db_for_api):
    import app.main as main
    from app import config

    _job("gone")
    (config.OUTPUT_DIR / "gone" / "out.png").unlink()

    with TestClient(main.app) as client:
        response = client.post(
            "/api/jobs/gone/favorite?mode=local",
            json={"favorite": True},
        )

    assert response.status_code == 404
    assert response.json()["detail"] == "Output file is missing"


def test_gallery_token_and_legacy_hard_delete_contract(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config, db

    _job("hard-delete")
    monkeypatch.setattr(config, "UI_TOKEN", "secret")
    with TestClient(main.app) as client:
        assert client.get("/api/gallery").status_code == 401
        authorized = client.get("/api/gallery", headers={"X-API-Token": "secret"})
        assert authorized.status_code == 200
        trashed = client.post(
            "/api/gallery/hard-delete/trash",
            headers={"X-API-Token": "secret"},
        )
        assert trashed.status_code == 200
        deleted = client.delete(
            "/api/jobs/hard-delete",
            headers={"X-API-Token": "secret"},
        )
        assert deleted.status_code == 200

    assert db.get_job("hard-delete") is None
    assert not (config.OUTPUT_DIR / "hard-delete").exists()


def test_gallery_reuse_uses_registered_output_and_selected_scope(
    temp_db_for_api,
):
    import app.main as main
    from app import config, db

    _job("reuse")
    caller_path = config.OUTPUT_DIR / "caller-controlled.png"
    caller_path.write_bytes(b"wrong")

    with TestClient(main.app) as client:
        wrong_scope = client.post("/api/jobs/reuse/use-as-input?mode=paid")
        reused = client.post(
            "/api/jobs/reuse/use-as-input?mode=local",
            json={"path": str(caller_path)},
        )

    assert wrong_scope.status_code == 404
    assert reused.status_code == 200
    upload = db.get_upload(reused.json()["id"])
    assert upload["source_job_id"] == "reuse"
    assert upload["original_name"] == "out.png"
    assert Path(upload["path"]).read_bytes() == b"reuse-output"
    assert upload["kind"] == "image"
