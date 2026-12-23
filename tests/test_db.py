from __future__ import annotations

import pytest


def test_job_lifecycle(temp_db):
    job = temp_db.create_job({
        "id": "abc",
        "profile": "sdxl_fast",
        "prompt": "a cat",
        "params": {"width": 512},
    })
    assert job["status"] == "queued"
    assert job["backend"] == "local"
    claimed = temp_db.claim_next_job()
    assert claimed["id"] == "abc"
    assert claimed["status"] == "running"
    temp_db.update_job("abc", status="succeeded", outputs=["abc/out.png"],
                       metrics={"total_ms": 1234})
    final = temp_db.get_job("abc")
    assert final["status"] == "succeeded"
    assert final["outputs"] == ["abc/out.png"]
    assert final["metrics"]["total_ms"] == 1234
    temp_db.create_job({"id": "nope", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.update_job("nope", status="failed")
    metrics = temp_db.metrics_summary()
    assert metrics["counts"]["succeeded"] == 1
    assert metrics["avg_duration_ms"] == 1234
    assert metrics["today"] == 2
    assert metrics["today_succeeded"] == 1
    assert metrics["today_success_rate"] == 50.0


def test_interrupted_recovery(temp_db):
    temp_db.create_job({"id": "run", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.claim_next_job()
    recovered = temp_db.recover_interrupted()
    assert [r["id"] for r in recovered] == ["run"]
    assert temp_db.recover_interrupted() == []
    assert temp_db.get_job("run")["status"] == "failed"
    assert temp_db.get_job("run")["error_type"] == "interrupted"


def test_upload_and_settings(temp_db):
    temp_db.create_upload({
        "id": "u1", "original_name": "a.png", "stored_name": "u1_a.png",
        "path": "/tmp/a.png", "mime": "image/png", "size": 10,
        "kind": "image", "source_job_id": "source-job",
        "created_at": temp_db.now_iso(),
    })
    assert temp_db.get_upload("u1")["original_name"] == "a.png"
    assert temp_db.get_upload("u1")["source_job_id"] == "source-job"
    assert temp_db.get_upload("u1")["source_policy_rating"] is None
    assert temp_db.get_upload("u1")["source_policy_origin"] is None
    job = temp_db.create_job({"id": "policy-job", "profile": "sdxl_fast", "prompt": "x"})
    assert job["policy_rating"] is None
    assert job["policy_origin"] is None
    temp_db.set_setting("discord_webhook", "https://discord.com/api/webhooks/x/y")
    assert temp_db.get_setting("discord_webhook").endswith("/x/y")


def test_rerun_streak_defaults_and_round_trips(temp_db):
    plain = temp_db.create_job({"id": "plain", "profile": "sdxl_fast", "prompt": "x"})
    assert plain["rerun_streak"] == 0
    rerun = temp_db.create_job({
        "id": "rerun",
        "profile": "sdxl_fast",
        "prompt": "x",
        "rerun_streak": 3,
        "created_at": "2099-01-01T00:00:00.000+00:00",
    })
    assert rerun["rerun_streak"] == 3
    assert temp_db.latest_job()["id"] == "rerun"


def test_mode_defaults_and_scoping(temp_db):
    temp_db.create_job({"id": "local-job", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.create_job(
        {"id": "paid-job", "profile": "sdxl_fast", "prompt": "x", "mode": "paid"}
    )

    assert temp_db.get_job("local-job")["mode"] == "local"
    assert temp_db.get_job("paid-job")["mode"] == "paid"

    assert [job["id"] for job in temp_db.list_jobs(mode="paid")] == ["paid-job"]
    assert [job["id"] for job in temp_db.list_jobs(mode="local")] == ["local-job"]
    assert len(temp_db.list_jobs()) == 2
    assert temp_db.count_jobs(mode="paid") == 1
    assert temp_db.count_jobs(status="queued", mode="local") == 1

    paid = temp_db.metrics_summary(mode="paid")
    assert paid["total"] == 1
    assert [row["profile"] for row in paid["by_profile"]] == ["sdxl_fast"]
    assert [job["id"] for job in paid["recent"]] == ["paid-job"]
    assert temp_db.metrics_summary()["total"] == 2


def test_session_scoping(temp_db):
    first = temp_db.now_iso()
    temp_db.create_job({
        "id": "local-clip", "profile": "sdxl_fast", "prompt": "x",
        "session": "film", "created_at": first,
    })
    temp_db.create_job({
        "id": "paid-clip", "profile": "sdxl_fast", "prompt": "x",
        "session": "film", "mode": "paid", "created_at": first,
    })

    local = temp_db.list_sessions(mode="local")
    assert local[0]["jobs"] == 1
    assert {job["id"] for job in local[0]["items"]} == {"local-clip"}
    paid = temp_db.list_sessions(mode="paid")
    assert paid[0]["jobs"] == 1
    assert {job["id"] for job in paid[0]["items"]} == {"paid-clip"}
    combined = temp_db.list_sessions()
    assert combined[0]["jobs"] == 2

    assert temp_db.rename_session("film", "local-film", mode="local") == 1
    assert temp_db.get_job("local-clip")["session"] == "local-film"
    assert temp_db.get_job("paid-clip")["session"] == "film"
    assert temp_db.clear_session("film", mode="paid") == 1
    assert temp_db.get_job("paid-clip")["session"] is None


def test_active_counts_by_mode_splits_the_queue(temp_db):
    temp_db.create_job({"id": "queued-local", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.create_job(
        {"id": "running-paid", "profile": "sdxl_fast", "prompt": "x", "mode": "paid"}
    )
    temp_db.update_job("running-paid", status="running")

    counts = temp_db.active_counts_by_mode()
    assert counts["local"] == {"queued": 1, "running": 0}
    assert counts["paid"] == {"queued": 0, "running": 1}


def test_paused_takes_are_excluded_from_queue_positions_and_agent_depth(temp_db):
    from app import studio

    project = studio.create_project("Paused counts", "edit")
    studio.set_batch_paused(project["id"], True)
    temp_db.create_job({
        "id": "held",
        "profile": "sdxl_edit",
        "prompt": "held",
        "project_id": project["id"],
        "created_at": "2026-01-01T00:00:01.000+00:00",
    })
    temp_db.create_job({
        "id": "next",
        "profile": "sdxl_fast",
        "prompt": "next",
        "created_at": "2026-01-01T00:00:02.000+00:00",
    })

    assert temp_db.queue_position(temp_db.get_job("held")) == 0
    assert temp_db.queue_position(temp_db.get_job("next")) == 1
    assert temp_db.active_queue_counts() == {"queued": 1, "running": 0}
    assert temp_db.active_counts_by_mode()["local"] == {"queued": 1, "running": 0}

    studio.set_batch_paused(project["id"], False)
    assert temp_db.queue_position(temp_db.get_job("held")) == 1
    assert temp_db.active_queue_counts()["queued"] == 2


def test_mode_migration_adds_column_and_index(temp_db):
    with temp_db.connect() as conn:
        conn.execute("DROP INDEX IF EXISTS idx_jobs_mode_created")
        conn.execute("ALTER TABLE jobs DROP COLUMN mode")

    temp_db.init_db()

    with temp_db.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(jobs)")}
    assert "mode" in columns
    assert "idx_jobs_mode_created" in indexes


def test_job_policy_provenance_migrates_as_unattributed(temp_db):
    legacy = temp_db.create_job({
        "id": "legacy-policy-job",
        "profile": "sdxl_fast",
        "prompt": "x",
    })
    with temp_db.connect() as conn:
        conn.execute("ALTER TABLE jobs DROP COLUMN policy_rating")
        conn.execute("ALTER TABLE jobs DROP COLUMN policy_origin")

    temp_db.init_db()

    migrated = temp_db.get_job(legacy["id"])
    assert migrated["policy_rating"] is None
    assert migrated["policy_origin"] is None


def test_upload_lineage_migrates_without_changing_legacy_rows(temp_db):
    with temp_db.connect() as conn:
        conn.execute("ALTER TABLE uploads RENAME TO uploads_old")
        conn.execute(
            "CREATE TABLE uploads ("
            "id TEXT PRIMARY KEY, original_name TEXT NOT NULL, "
            "stored_name TEXT NOT NULL, path TEXT NOT NULL, mime TEXT NOT NULL, "
            "size INTEGER NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO uploads VALUES "
            "('legacy', 'legacy.png', 'legacy.png', '/tmp/legacy.png', "
            "'image/png', 10, 'image', '2026-01-01T00:00:00+00:00')"
        )
        conn.execute("DROP TABLE uploads_old")

    temp_db.init_db()

    legacy = temp_db.get_upload("legacy")
    assert legacy["source_job_id"] is None
    with temp_db.connect() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(uploads)")}
    assert "source_job_id" in columns
    assert "source_policy_rating" in columns
    assert "source_policy_origin" in columns


def test_mode_backfill_labels_legacy_paid_jobs(temp_db):
    temp_db.create_job({
        "id": "legacy-paid", "profile": "sdxl_fast", "prompt": "x",
        "backend": "rented",
    })
    temp_db.create_job({"id": "legacy-local", "profile": "sdxl_fast", "prompt": "x"})
    assert temp_db.get_job("legacy-paid")["mode"] == "local"

    assert temp_db.backfill_modes(["rented"]) == 1
    assert temp_db.get_job("legacy-paid")["mode"] == "paid"
    assert temp_db.get_job("legacy-local")["mode"] == "local"

    assert temp_db.backfill_modes(["rented"]) == 0
    assert temp_db.backfill_modes([]) == 0


def test_release_orphaned_paid_reservations(temp_db):
    temp_db.create_job({"id": "kept", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.paid_insert("kept", "rented", "sdxl_fast", 0.4)
    temp_db.paid_insert("gone", "rented", "sdxl_fast", 0.4)

    assert temp_db.release_orphaned_paid() == 1
    assert temp_db.paid_for_job("kept")["state"] == "reserved"
    assert temp_db.paid_for_job("gone")["state"] == "released"
    assert temp_db.release_orphaned_paid() == 0


def test_create_job_rejects_unknown_mode(temp_db):
    with pytest.raises(ValueError, match="Unknown job mode"):
        temp_db.create_job({
            "id": "bad-mode", "profile": "sdxl_fast", "prompt": "x", "mode": "bogus",
        })


def test_legacy_premium_ledger_and_settings_migrate(temp_db):
    with temp_db.connect() as conn:
        conn.execute("ALTER TABLE paid_ledger RENAME TO premium_ledger")
        conn.execute("DROP INDEX IF EXISTS idx_paid_created")
        conn.execute("DROP INDEX IF EXISTS idx_paid_job")
        conn.execute("CREATE INDEX idx_premium_created ON premium_ledger(created_at)")
        conn.execute("CREATE INDEX idx_premium_job ON premium_ledger(job_id)")
        conn.execute(
            "INSERT INTO premium_ledger "
            "(job_id, backend, profile, estimated_usd, state, created_at) "
            "VALUES ('legacy-job', 'rented', 'sdxl_fast', 0.4, 'settled', "
            "'2026-01-01T00:00:00.000+00:00')"
        )
        conn.execute("INSERT INTO settings(key, value) VALUES ('premium_monthly_usd', '25')")
        conn.execute("INSERT INTO settings(key, value) VALUES ('premium_job_cap_usd', '2')")

    temp_db.init_db()

    assert temp_db.get_setting("paid_monthly_usd") == "25"
    assert temp_db.get_setting("paid_job_cap_usd") == "2"
    assert temp_db.get_setting("premium_monthly_usd") == ""

    with temp_db.connect() as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        rows = [dict(row) for row in conn.execute("SELECT * FROM paid_ledger")]
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(paid_ledger)")}
    assert "premium_ledger" not in tables
    assert "paid_ledger" in tables
    assert [row["job_id"] for row in rows] == ["legacy-job"]
    assert "idx_paid_created" in indexes


def test_stage_priors_scope_by_mode(temp_db, monkeypatch):
    from app import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "_PRIORS", {})
    created = temp_db.now_iso()
    temp_db.create_job({"id": "local-run", "profile": "sdxl_fast", "prompt": "x"})
    temp_db.create_job({"id": "paid-run", "profile": "sdxl_fast", "prompt": "x", "mode": "paid"})
    temp_db.update_job(
        "local-run", status="succeeded", metrics={"step_ms": 100}, completed_at=created
    )
    temp_db.update_job(
        "paid-run", status="succeeded", metrics={"step_ms": 900}, completed_at=created
    )

    assert jobs_module._profile_priors("sdxl_fast", "local")["step_ms"] == 100
    assert jobs_module._profile_priors("sdxl_fast", "paid")["step_ms"] == 900


def test_project_item_recipe_columns_migrate(temp_db):
    with temp_db.connect() as conn:
        conn.execute("DROP TABLE project_items")
        conn.execute(
            "CREATE TABLE project_items ("
            "id TEXT PRIMARY KEY, project_id TEXT NOT NULL, "
            "position INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL DEFAULT 'item', "
            "label TEXT NOT NULL DEFAULT '', prompt TEXT NOT NULL DEFAULT '', "
            "params TEXT NOT NULL DEFAULT '{}', reference_ids TEXT NOT NULL DEFAULT '[]', "
            "asset_ids TEXT NOT NULL DEFAULT '[]', chosen_job_id TEXT, "
            "chosen_upload_id TEXT, status TEXT NOT NULL DEFAULT 'empty', "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO project_items "
            "(id, project_id, label, params, created_at, updated_at) "
            "VALUES ('legacy', 'project', 'Legacy', '{\"steps\": 4}', "
            "'2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
        )

    temp_db.init_db()

    item = temp_db.get_project_item("legacy")
    assert item["label"] == "Legacy"
    assert item["params"] == {"steps": 4}
    assert item["profile"] == ""
    assert item["recipe_id"] is None
    assert item["recipe_name"] is None
    updated = temp_db.update_project_item(
        "legacy", profile="sdxl_photo", recipe_id="r1", recipe_name="Recipe",
    )
    assert updated["profile"] == "sdxl_photo"
    assert updated["recipe_id"] == "r1"
