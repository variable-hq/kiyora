from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

from . import config

JSON_COLUMNS = {"params", "outputs", "metrics", "inputs", "gallery_tags"}

_MISSING = object()

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    profile TEXT NOT NULL,
    title TEXT,
    prompt TEXT NOT NULL,
    negative TEXT NOT NULL DEFAULT '',
    params TEXT NOT NULL DEFAULT '{}',
    input_id TEXT,
    inputs TEXT NOT NULL DEFAULT '[]',
    parent_id TEXT,
    rerun_streak INTEGER NOT NULL DEFAULT 0,
    backend TEXT NOT NULL DEFAULT 'local',
    engine TEXT NOT NULL DEFAULT 'comfyui',
    mode TEXT NOT NULL DEFAULT 'local',
    callback_url TEXT,
    session TEXT,
    recipe_id TEXT,
    recipe_name TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    progress_value INTEGER NOT NULL DEFAULT 0,
    progress_max INTEGER NOT NULL DEFAULT 0,
    queue_position INTEGER,
    comfy_prompt_id TEXT,
    outputs TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    error_type TEXT,
    output_subdir TEXT,
    metrics TEXT NOT NULL DEFAULT '{}',
    notify_discord INTEGER NOT NULL DEFAULT 0,
    notify_telegram INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'ui',
    policy_rating TEXT,
    policy_origin TEXT,
    gallery_folder TEXT,
    gallery_tags TEXT NOT NULL DEFAULT '[]',
    gallery_trashed_at TEXT,
    favorite INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    submitted_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    path TEXT NOT NULL,
    mime TEXT NOT NULL,
    size INTEGER NOT NULL,
    kind TEXT NOT NULL,
    source_job_id TEXT,
    source_policy_rating TEXT,
    source_policy_origin TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_uploads_created ON uploads(created_at DESC);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    status_code INTEGER,
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paid_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    backend TEXT NOT NULL,
    profile TEXT NOT NULL,
    estimated_usd REAL NOT NULL DEFAULT 0,
    actual_usd REAL,
    state TEXT NOT NULL DEFAULT 'reserved',
    created_at TEXT NOT NULL,
    settled_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_paid_created ON paid_ledger(created_at);
CREATE INDEX IF NOT EXISTS idx_paid_job ON paid_ledger(job_id);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'image',
    template TEXT NOT NULL DEFAULT 'free',
    stage TEXT NOT NULL DEFAULT 'draft',
    anchor TEXT NOT NULL DEFAULT '{}',
    settings TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_updated ON projects(updated_at DESC);

CREATE TABLE IF NOT EXISTS project_items (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'item',
    label TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    params TEXT NOT NULL DEFAULT '{}',
    reference_ids TEXT NOT NULL DEFAULT '[]',
    asset_ids TEXT NOT NULL DEFAULT '[]',
    profile TEXT NOT NULL DEFAULT '',
    recipe_id TEXT,
    recipe_name TEXT,
    chosen_job_id TEXT,
    chosen_upload_id TEXT,
    status TEXT NOT NULL DEFAULT 'empty',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_project ON project_items(project_id, position);

CREATE TABLE IF NOT EXISTS project_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'character',
    prompt TEXT NOT NULL DEFAULT '',
    negative TEXT NOT NULL DEFAULT '',
    upload_id TEXT,
    source_job_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assets_project ON project_assets(project_id, created_at);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first release."""
    upload_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(uploads)")
    }
    if upload_columns and "source_job_id" not in upload_columns:
        conn.execute("ALTER TABLE uploads ADD COLUMN source_job_id TEXT")
    if upload_columns and "source_policy_rating" not in upload_columns:
        conn.execute("ALTER TABLE uploads ADD COLUMN source_policy_rating TEXT")
    if upload_columns and "source_policy_origin" not in upload_columns:
        conn.execute("ALTER TABLE uploads ADD COLUMN source_policy_origin TEXT")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    if "backend" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN backend TEXT NOT NULL DEFAULT 'local'")
    if "engine" not in columns:
        conn.execute(
            "ALTER TABLE jobs ADD COLUMN engine TEXT NOT NULL DEFAULT 'comfyui'"
        )
    if "callback_url" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN callback_url TEXT")
    if "title" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN title TEXT")
    if "session" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN session TEXT")
    if "recipe_id" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN recipe_id TEXT")
    if "recipe_name" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN recipe_name TEXT")
    if "inputs" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN inputs TEXT NOT NULL DEFAULT '[]'")
    if "parent_id" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN parent_id TEXT")
    if "rerun_streak" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN rerun_streak INTEGER NOT NULL DEFAULT 0")
    if "mode" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN mode TEXT NOT NULL DEFAULT 'local'")
    if "output_subdir" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN output_subdir TEXT")
    if "policy_rating" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN policy_rating TEXT")
    if "policy_origin" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN policy_origin TEXT")
    if "gallery_folder" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN gallery_folder TEXT")
    if "gallery_tags" not in columns:
        conn.execute(
            "ALTER TABLE jobs ADD COLUMN gallery_tags TEXT NOT NULL DEFAULT '[]'"
        )
    if "gallery_trashed_at" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN gallery_trashed_at TEXT")
    if "favorite" not in columns:
        conn.execute(
            "ALTER TABLE jobs ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0"
        )
    # Created here rather than in SCHEMA so an older database can gain the
    # column first; a SCHEMA-level index would reference a missing column.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_mode_created ON jobs(mode, created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_gallery_trash_created "
        "ON jobs(gallery_trashed_at, created_at DESC)"
    )
    if "project_id" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN project_id TEXT")
    if "item_id" not in columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN item_id TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_project ON jobs(project_id, created_at DESC)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_item ON jobs(item_id)")
    item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(project_items)")}
    if item_columns and "asset_ids" not in item_columns:
        conn.execute(
            "ALTER TABLE project_items ADD COLUMN asset_ids TEXT NOT NULL DEFAULT '[]'"
        )
    for column, definition in (
        ("profile", "TEXT NOT NULL DEFAULT ''"),
        ("recipe_id", "TEXT"),
        ("recipe_name", "TEXT"),
    ):
        if item_columns and column not in item_columns:
            conn.execute(
                f"ALTER TABLE project_items ADD COLUMN {column} {definition}"
            )


def _rename_legacy_ledger(conn: sqlite3.Connection) -> None:
    """Rename the pre-Paid ledger before SCHEMA creates the paid table.

    Older databases have ``premium_ledger``; ``paid_ledger`` is the only table
    name any current code reads. The rename keeps the rows and their ids.
    """
    tables = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "paid_ledger" in tables or "premium_ledger" not in tables:
        return
    conn.execute("ALTER TABLE premium_ledger RENAME TO paid_ledger")
    conn.execute("DROP INDEX IF EXISTS idx_premium_created")
    conn.execute("DROP INDEX IF EXISTS idx_premium_job")


def _migrate_settings(conn: sqlite3.Connection) -> None:
    """Carry the old premium_* budget keys over to paid_*."""
    for old, new in (
        ("premium_monthly_usd", "paid_monthly_usd"),
        ("premium_job_cap_usd", "paid_job_cap_usd"),
    ):
        if conn.execute("SELECT 1 FROM settings WHERE key = ?", (new,)).fetchone():
            continue
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (old,)
        ).fetchone()
        if row is None:
            continue
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?)", (new, row["value"])
        )
        conn.execute("DELETE FROM settings WHERE key = ?", (old,))


def init_db() -> None:
    with connect() as conn:
        _rename_legacy_ledger(conn)
        conn.executescript(SCHEMA)
        _migrate(conn)
        _migrate_settings(conn)


def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for key in JSON_COLUMNS:
        if key in data and isinstance(data[key], str):
            try:
                data[key] = json.loads(data[key])
            except json.JSONDecodeError:
                data[key] = {} if key in {"params", "metrics"} else []
    return data


def create_job(job: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "negative": "",
        "params": {},
        "status": "queued",
        "backend": "local",
        "engine": "comfyui",
        "mode": "local",
        "output_subdir": None,
        "inputs": [],
        "rerun_streak": 0,
        "notify_discord": 0,
        "notify_telegram": 0,
        "source": "ui",
        "created_at": now_iso(),
        **job,
    }
    mode = str(payload.get("mode") or "local").strip().lower()
    if mode not in {"local", "paid"}:
        raise ValueError(f"Unknown job mode: {payload.get('mode')}")
    payload["mode"] = mode
    for key in JSON_COLUMNS:
        if key in payload and not isinstance(payload[key], str):
            payload[key] = json.dumps(payload[key])
    payload["notify_discord"] = int(bool(payload.get("notify_discord")))
    payload["notify_telegram"] = int(bool(payload.get("notify_telegram")))
    columns = [
        "id", "profile", "title", "prompt", "negative", "params", "input_id", "inputs",
        "parent_id", "rerun_streak", "backend", "engine", "mode", "output_subdir",
        "callback_url", "session", "recipe_id", "recipe_name", "status",
        "notify_discord",
        "notify_telegram", "source", "created_at",
        "project_id", "item_id", "policy_rating", "policy_origin",
    ]
    values = [payload.get(c) for c in columns]
    with connect() as conn:
        conn.execute(
            f"INSERT INTO jobs ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
    return get_job(payload["id"])  # type: ignore[return-value]


def get_job(job_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _decode(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


def get_job_by_output_subdir(folder: str) -> dict[str, Any] | None:
    """A job that writes into a named output folder (Studio projects)."""
    if not folder:
        return None
    with connect() as conn:
        return _decode(
            conn.execute(
                "SELECT * FROM jobs WHERE output_subdir = ? ORDER BY created_at DESC LIMIT 1",
                (folder,),
            ).fetchone()
        )


def latest_job() -> dict[str, Any] | None:
    """Newest job, used for the assistant's job-derived suggestions."""
    with connect() as conn:
        return _decode(
            conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        )


def backfill_modes(remote_backends: Iterable[str]) -> int:
    """Label jobs that ran off this machine before ``mode`` existed.

    Older rows were added with the ``'local'`` default. The backend registry is
    the only authoritative record of location, so this runs on every boot: rows
    already labelled ``'paid'`` (or on any other backend) are untouched and the
    update is a no-op after the first pass.
    """
    ids = sorted({str(item) for item in remote_backends if str(item).strip()})
    if not ids:
        return 0
    placeholders = ", ".join("?" for _ in ids)
    with connect() as conn:
        cursor = conn.execute(
            f"UPDATE jobs SET mode = 'paid' WHERE mode = 'local' "
            f"AND backend IN ({placeholders})",
            ids,
        )
        return cursor.rowcount


def list_jobs(
    limit: int | None = 50,
    offset: int = 0,
    status: str | None = None,
    mode: str | None = None,
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM jobs"
    filters: list[str] = []
    params: list[Any] = []
    if status:
        filters.append("status = ?")
        params.append(status)
    if mode:
        filters.append("mode = ?")
        params.append(mode)
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY created_at DESC, id DESC"
    if limit is not None:
        sql += " LIMIT ? OFFSET ?"
        params.extend([limit, offset])
    elif offset:
        sql += " LIMIT -1 OFFSET ?"
        params.append(offset)
    with connect() as conn:
        return [_decode(r) for r in conn.execute(sql, params).fetchall()]  # type: ignore[misc]


def list_job_policy_rows(
    mode: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Jobs in history order with only the fields policy checks need."""
    sql = (
        "SELECT id, profile, params, backend, inputs, input_id, "
        "policy_rating, policy_origin, status FROM jobs"
    )
    filters: list[str] = []
    params: list[Any] = []
    if mode:
        filters.append("mode = ?")
        params.append(mode)
    if status:
        filters.append("status = ?")
        params.append(status)
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    sql += " ORDER BY created_at DESC, id DESC"
    with connect() as conn:
        return [_decode(row) for row in conn.execute(sql, params)]  # type: ignore[misc]


def list_gallery_jobs(
    *,
    mode: str | None,
    trashed: bool = False,
    folder: str | None = None,
    tag: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    sql = (
        "SELECT * FROM jobs WHERE gallery_trashed_at IS "
        + ("NOT NULL" if trashed else "NULL")
    )
    params: list[Any] = []
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    if folder is not None:
        sql += " AND gallery_folder = ?"
        params.append(folder)
    if tag is not None:
        sql += (
            " AND EXISTS ("
            "SELECT 1 FROM json_each("
            "CASE WHEN json_valid(gallery_tags) THEN gallery_tags ELSE '[]' END"
            ") WHERE value = ? COLLATE NOCASE"
            ")"
        )
        params.append(tag)
    sql += " ORDER BY created_at DESC, id DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(max(0, limit))
    with connect() as conn:
        return [_decode(row) for row in conn.execute(sql, params).fetchall()]  # type: ignore[misc]


def update_gallery_job(
    job_id: str,
    *,
    mode: str | None,
    folder: str | object | None = _MISSING,
    tags: list[str] | object = _MISSING,
    trashed: bool | object = _MISSING,
    favorite: bool | object = _MISSING,
) -> tuple[bool, dict[str, Any] | None]:
    """Atomically update gallery and favorite metadata for one scoped job."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        scope_sql = " AND mode = ?" if mode else ""
        scope_args = (mode,) if mode else ()
        row = conn.execute(
            "SELECT * FROM jobs WHERE id = ?" + scope_sql,
            (job_id, *scope_args),
        ).fetchone()
        if row is None:
            return False, None
        current = _decode(row)
        assert current is not None
        updates: dict[str, Any] = {}
        if folder is not _MISSING and current.get("gallery_folder") != folder:
            updates["gallery_folder"] = folder
        if tags is not _MISSING and current.get("gallery_tags") != tags:
            updates["gallery_tags"] = json.dumps(list(tags))
        if trashed is not _MISSING:
            target = now_iso() if trashed else None
            if bool(current.get("gallery_trashed_at")) != bool(trashed):
                updates["gallery_trashed_at"] = target
        if favorite is not _MISSING and bool(current.get("favorite")) != bool(favorite):
            updates["favorite"] = 1 if favorite else 0
        if not updates:
            return False, current
        assignments = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(
            f"UPDATE jobs SET {assignments} WHERE id = ?{scope_sql}",
            [*updates.values(), job_id, *scope_args],
        )
        updated = conn.execute(
            "SELECT * FROM jobs WHERE id = ?" + scope_sql,
            (job_id, *scope_args),
        ).fetchone()
        result = _decode(updated)
        return True, result


def count_jobs(status: str | None = None, mode: str | None = None) -> int:
    sql = "SELECT COUNT(*) AS n FROM jobs"
    filters: list[str] = []
    params: list[Any] = []
    if status:
        filters.append("status = ?")
        params.append(status)
    if mode:
        filters.append("mode = ?")
        params.append(mode)
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    with connect() as conn:
        return int(conn.execute(sql, params).fetchone()["n"])


def _paused_project_ids(conn: sqlite3.Connection) -> set[str]:
    """Projects whose queued Batch Edit takes are held by `batch_paused`."""
    rows = conn.execute("SELECT id, settings FROM projects").fetchall()
    paused: set[str] = set()
    for row in rows:
        settings = _load_json(row["settings"], {})
        if isinstance(settings, dict) and settings.get("batch_paused"):
            paused.add(str(row["id"]))
    return paused


def active_queue_counts() -> dict[str, int]:
    """Queued and running jobs across every scope: the one shared queue, cheaply.

    Held Batch Edit takes stay `queued` in the database but are excluded from the
    runnable queue depth, so they neither inflate positions nor use agent slots.
    """
    counts = {"queued": 0, "running": 0}
    with connect() as conn:
        paused = _paused_project_ids(conn)
        rows = conn.execute(
            "SELECT project_id, status FROM jobs "
            "WHERE status IN ('queued', 'running')"
        ).fetchall()
    for row in rows:
        if row["status"] == "queued" and row["project_id"] in paused:
            continue
        counts[row["status"]] += 1
    return counts


def active_counts_by_mode() -> dict[str, dict[str, int]]:
    """Queued/running counts per scope, for the header's cross-scope hint."""
    scopes: dict[str, dict[str, int]] = {
        "local": {"queued": 0, "running": 0},
        "paid": {"queued": 0, "running": 0},
    }
    with connect() as conn:
        paused = _paused_project_ids(conn)
        rows = conn.execute(
            "SELECT project_id, mode, status FROM jobs "
            "WHERE status IN ('queued', 'running')"
        ).fetchall()
    for row in rows:
        if row["status"] == "queued" and row["project_id"] in paused:
            continue
        bucket = scopes.setdefault(row["mode"], {"queued": 0, "running": 0})
        bucket[row["status"]] += 1
    return scopes


def recent_stage_metrics(
    profile: str, limit: int = 20, mode: str | None = None
) -> list[dict[str, Any]]:
    """Stage timings (setup / step / tail) of recent successful runs."""
    sql = (
        "SELECT metrics FROM jobs WHERE profile = ? AND status = 'succeeded' "
        "AND json_extract(metrics, '$.step_ms') IS NOT NULL"
    )
    params: list[Any] = [profile]
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    sql += " ORDER BY completed_at DESC LIMIT ?"
    params.append(limit)
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    samples: list[dict[str, Any]] = []
    for row in rows:
        try:
            metrics = json.loads(row["metrics"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(metrics, dict):
            samples.append(metrics)
    return samples


def update_job(job_id: str, **fields: Any) -> None:
    allowed = {
        "status", "title", "progress_value", "progress_max", "queue_position", "comfy_prompt_id",
        "outputs", "error", "error_type", "metrics", "started_at", "submitted_at",
        "completed_at", "input_id", "inputs", "parent_id", "notify_discord",
        "notify_telegram", "project_id", "item_id", "policy_rating", "policy_origin",
        "engine",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    for key in JSON_COLUMNS & updates.keys():
        if not isinstance(updates[key], str):
            updates[key] = json.dumps(updates[key])
    for key in ("notify_discord", "notify_telegram"):
        if key in updates:
            updates[key] = int(bool(updates[key]))
    assignments = ", ".join(f"{key} = ?" for key in updates)
    values = [*list(updates.values()), job_id]
    with connect() as conn:
        conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", values)


def delete_job(job_id: str, allowed_statuses: tuple[str, ...] | None = None) -> bool:
    """Delete a job row (and its delivery records).

    When `allowed_statuses` is set, the delete is conditional so a queued job
    that the worker claimed in the meantime is not removed underneath it.
    """
    sql = "DELETE FROM jobs WHERE id = ?"
    params: list[Any] = [job_id]
    if allowed_statuses:
        sql += f" AND status IN ({', '.join('?' for _ in allowed_statuses)})"
        params.extend(allowed_statuses)
    with connect() as conn:
        cursor = conn.execute(sql, params)
        deleted = cursor.rowcount > 0
        if deleted:
            conn.execute("DELETE FROM deliveries WHERE job_id = ?", (job_id,))
            conn.execute(
                "UPDATE project_items SET chosen_job_id = NULL, chosen_upload_id = NULL "
                "WHERE chosen_job_id = ?",
                (job_id,),
            )
        return deleted


def claim_next_job() -> dict[str, Any] | None:
    """Claim the next queued job, preferring one that reuses the loaded model.

    Switching profile usually means unloading one model and loading another
    (seconds to tens of seconds, plus OOM risk on a small card). When several
    compatible jobs are queued, draining them together is materially faster
    than strict FIFO. Order within a group is still oldest-first.
    """
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        last = conn.execute(
            "SELECT profile, backend FROM jobs "
            "WHERE status IN ('succeeded','failed','cancelled') "
            "ORDER BY COALESCE(completed_at, created_at) DESC LIMIT 1"
        ).fetchone()
        last_profile = last["profile"] if last else None
        last_backend = last["backend"] if last else None
        rows = conn.execute(
            "SELECT id, project_id FROM jobs WHERE status = 'queued' "
            "ORDER BY (profile = ? AND backend = ?) DESC, created_at ASC",
            (last_profile, last_backend),
        ).fetchall()
        paused_projects: dict[str, bool] = {}
        row = None
        for candidate in rows:
            project_id = candidate["project_id"]
            if project_id:
                if project_id not in paused_projects:
                    project_row = conn.execute(
                        "SELECT settings FROM projects WHERE id = ?",
                        (project_id,),
                    ).fetchone()
                    settings = (
                        _load_json(project_row["settings"], {})
                        if project_row is not None
                        else {}
                    )
                    paused_projects[project_id] = bool(
                        isinstance(settings, dict)
                        and settings.get("batch_paused")
                    )
                if paused_projects[project_id]:
                    continue
            row = candidate
            break
        if row is None:
            conn.rollback()
            return None
        conn.execute(
            "UPDATE jobs SET status = 'running', started_at = ? WHERE id = ? AND status = 'queued'",
            (now_iso(), row["id"]),
        )
        conn.commit()
    return get_job(row["id"])


def queue_position(job: dict[str, Any]) -> int:
    if job.get("status") != "queued":
        return 0
    with connect() as conn:
        paused = _paused_project_ids(conn)
        if job.get("project_id") in paused:
            return 0
        rows = conn.execute(
            "SELECT project_id FROM jobs WHERE status = 'queued' AND created_at < ?",
            (job["created_at"],),
        ).fetchall()
    ahead = sum(1 for row in rows if row["project_id"] not in paused)
    return ahead + 1


def recover_interrupted() -> list[dict[str, str]]:
    """Mark jobs left 'running' by a crash/restart as failed. Returns what changed."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, profile, backend, engine, comfy_prompt_id FROM jobs WHERE status = 'running'"
        ).fetchall()
        if not rows:
            return []
        conn.execute(
            "UPDATE jobs SET status = 'failed', error_type = 'interrupted', "
            "error = 'Server restarted before this job completed.', completed_at = ? "
            "WHERE status = 'running'",
            (now_iso(),),
        )
    return [
        {
            "id": row["id"],
            "profile": row["profile"],
            "backend": row["backend"] or "local",
            "engine": row["engine"] or "comfyui",
            "comfy_prompt_id": row["comfy_prompt_id"] or "",
        }
        for row in rows
    ]


def release_orphaned_paid() -> int:
    """Release ledger reservations whose job row never got created.

    The reservation is committed before the job insert, so a crash in that
    window would otherwise hold budget in ``reserved`` forever. This is safe at
    boot because no job is in flight yet.
    """
    with connect() as conn:
        cursor = conn.execute(
            "UPDATE paid_ledger SET state='released', settled_at=? "
            "WHERE state='reserved' AND job_id NOT IN (SELECT id FROM jobs)",
            (now_iso(),),
        )
        return cursor.rowcount


def create_upload(upload: dict[str, Any]) -> dict[str, Any]:
    columns = [
        "id", "original_name", "stored_name", "path", "mime", "size", "kind",
        "source_job_id", "source_policy_rating", "source_policy_origin", "created_at",
    ]
    values = [upload.get(c) for c in columns]
    with connect() as conn:
        conn.execute(
            f"INSERT INTO uploads ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
    return get_upload(upload["id"])  # type: ignore[return-value]


def get_upload(upload_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _decode(conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone())


def list_uploads(limit: int = 30) -> list[dict[str, Any]]:
    with connect() as conn:
        return [_decode(r) for r in conn.execute(  # type: ignore[misc]
            "SELECT * FROM uploads ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()]


def delete_upload(upload_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
        return cur.rowcount > 0


def get_setting(key: str, default: str = "") -> str:
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def set_settings(values: dict[str, str]) -> None:
    with connect() as conn:
        conn.executemany(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            values.items(),
        )


def all_settings() -> dict[str, str]:
    with connect() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def add_delivery(job_id: str | None, channel: str, status: str,
                 status_code: int | None = None, error: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO deliveries(job_id, channel, status, status_code, error, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (job_id, channel, status, status_code, error, now_iso()),
        )


def paid_insert(job_id: str, backend: str, profile: str, estimated_usd: float) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO paid_ledger(job_id, backend, profile, estimated_usd, state, created_at) "
            "VALUES(?, ?, ?, ?, 'reserved', ?)",
            (job_id, backend, profile, float(estimated_usd), now_iso()),
        )


def paid_settle(job_id: str, actual_usd: float | None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE paid_ledger SET state='settled', "
            "actual_usd=COALESCE(?, estimated_usd), settled_at=? "
            "WHERE job_id=? AND state='reserved'",
            (actual_usd, now_iso(), job_id),
        )


def paid_release(job_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE paid_ledger SET state='released', settled_at=? "
            "WHERE job_id=? AND state='reserved'",
            (now_iso(), job_id),
        )


def paid_summary(month: str) -> dict[str, float]:
    with connect() as conn:
        row = conn.execute(
            "SELECT "
            "COALESCE(SUM(CASE WHEN state='settled' THEN COALESCE(actual_usd, estimated_usd) ELSE 0 END), 0) AS settled, "
            "COALESCE(SUM(CASE WHEN state='reserved' THEN estimated_usd ELSE 0 END), 0) AS reserved "
            "FROM paid_ledger WHERE substr(created_at, 1, 7) = ? AND state != 'released'",
            (month,),
        ).fetchone()
    return {
        "settled_usd": round(float(row["settled"] or 0), 4),
        "reserved_usd": round(float(row["reserved"] or 0), 4),
    }


def paid_for_job(job_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM paid_ledger WHERE job_id=? ORDER BY id DESC LIMIT 1",
            (job_id,),
        ).fetchone()
    return dict(row) if row else None


def paid_recent(limit: int = 20) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM paid_ledger ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
    return [dict(row) for row in rows]


def _percentile(values: Iterable[float], pct: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    index = min(len(ordered) - 1, max(0, round((pct / 100) * (len(ordered) - 1))))
    return ordered[index]


def list_sessions(limit: int = 40, mode: str | None = None) -> list[dict[str, Any]]:
    """Group jobs by session tag for the Studio view."""
    scope = " AND mode = ?" if mode else ""
    scope_args: list[Any] = [mode] if mode else []
    with connect() as conn:
        rows = conn.execute(
            "SELECT session, COUNT(*) AS jobs, "
            "SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS succeeded, "
            "SUM(CASE WHEN status IN ('queued','running') THEN 1 ELSE 0 END) AS active, "
            "MIN(created_at) AS first_at, MAX(COALESCE(completed_at, created_at)) AS last_at "
            "FROM jobs WHERE session IS NOT NULL AND session != ''"
            + scope
            + " GROUP BY session ORDER BY last_at DESC LIMIT ?",
            [*scope_args, limit],
        ).fetchall()
        sessions = []
        for row in rows:
            data = dict(row)
            job_rows = conn.execute(
                "SELECT * FROM jobs WHERE session = ?" + scope + " ORDER BY created_at",
                [data["session"], *scope_args],
            ).fetchall()
            data["items"] = [_decode(r) for r in job_rows]
            sessions.append(data)
        return sessions


def rename_session(old: str, new: str, mode: str | None = None) -> int:
    """Move every job from one session tag to another. Returns jobs changed."""
    sql = "UPDATE jobs SET session = ? WHERE session = ?"
    params: list[Any] = [new, old]
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    with connect() as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


def clear_session(name: str, mode: str | None = None) -> int:
    """Drop the session tag from its jobs without deleting the jobs."""
    sql = "UPDATE jobs SET session = NULL WHERE session = ?"
    params: list[Any] = [name]
    if mode:
        sql += " AND mode = ?"
        params.append(mode)
    with connect() as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


# ---------- studio projects ----------

PROJECT_FIELDS = {"name", "kind", "template", "stage", "anchor", "settings"}
ITEM_FIELDS = {
    "position", "kind", "label", "prompt", "params", "reference_ids", "asset_ids",
    "profile", "recipe_id", "recipe_name",
    "chosen_job_id", "chosen_upload_id", "status",
}
ASSET_FIELDS = {"name", "role", "prompt", "negative", "upload_id", "source_job_id"}


def _load_json(value: Any, fallback: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    try:
        decoded = json.loads(value or "")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return decoded if isinstance(decoded, type(fallback)) else fallback


def _decode_project(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["anchor"] = _load_json(data.get("anchor"), {})
    data["settings"] = _load_json(data.get("settings"), {})
    return data


def _decode_item(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["params"] = _load_json(data.get("params"), {})
    data["reference_ids"] = _load_json(data.get("reference_ids"), [])
    data["asset_ids"] = _load_json(data.get("asset_ids"), [])
    return data


def create_project(project: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "kind": "image",
        "template": "single",
        "stage": "draft",
        "anchor": {},
        "settings": {},
        "created_at": now_iso(),
        "updated_at": now_iso(),
        **project,
    }
    for key in ("anchor", "settings"):
        if not isinstance(payload[key], str):
            payload[key] = json.dumps(payload[key])
    columns = [
        "id", "name", "kind", "template", "stage", "anchor", "settings",
        "created_at", "updated_at",
    ]
    with connect() as conn:
        conn.execute(
            f"INSERT INTO projects ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            [payload.get(c) for c in columns],
        )
    return get_project(payload["id"])  # type: ignore[return-value]


def get_project(project_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _decode_project(
            conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        )


def list_projects(limit: int = 100) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM projects ORDER BY updated_at DESC, created_at DESC, rowid DESC "
            "LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
    return [_decode_project(row) for row in rows]  # type: ignore[misc]


def update_project(project_id: str, **fields: Any) -> dict[str, Any] | None:
    updates = {k: v for k, v in fields.items() if k in PROJECT_FIELDS}
    if not updates:
        return get_project(project_id)
    for key in ("anchor", "settings"):
        if key in updates and not isinstance(updates[key], str):
            updates[key] = json.dumps(updates[key])
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE projects SET {assignments} WHERE id = ?",
            [*updates.values(), project_id],
        )
    return get_project(project_id)


def touch_project(project_id: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?", (now_iso(), project_id)
        )


def cancel_queued_project_jobs(project_id: str) -> list[str]:
    """Cancel queued jobs belonging to one project, returning their ids."""
    finished = now_iso()
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE project_id = ? AND status = 'queued'",
            (project_id,),
        ).fetchall()
        ids = [str(row["id"]) for row in rows]
        if ids:
            conn.execute(
                "UPDATE jobs SET status = 'cancelled', completed_at = ?, "
                "error = ?, error_type = 'cancelled' "
                "WHERE project_id = ? AND status = 'queued'",
                (finished, "Cancelled because its project was deleted.", project_id),
            )
    return ids


def delete_project(project_id: str) -> bool:
    """Delete a project and its items, detaching its jobs from the board."""
    with connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if not exists:
            return False
        conn.execute(
            "UPDATE jobs SET project_id = NULL, item_id = NULL WHERE project_id = ?",
            (project_id,),
        )
        conn.execute("DELETE FROM project_assets WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM project_items WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        return True


def create_project_item(item: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "position": 0,
        "kind": "item",
        "label": "",
        "prompt": "",
        "params": {},
        "reference_ids": [],
        "asset_ids": [],
        "profile": "",
        "recipe_id": None,
        "recipe_name": None,
        "status": "empty",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        **item,
    }
    for key in ("params", "reference_ids", "asset_ids"):
        if not isinstance(payload[key], str):
            payload[key] = json.dumps(payload[key])
    columns = [
        "id", "project_id", "position", "kind", "label", "prompt", "params",
        "reference_ids", "asset_ids", "profile", "recipe_id", "recipe_name",
        "chosen_job_id", "chosen_upload_id", "status",
        "created_at", "updated_at",
    ]
    with connect() as conn:
        conn.execute(
            f"INSERT INTO project_items ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            [payload.get(c) for c in columns],
        )
    return get_project_item(payload["id"])  # type: ignore[return-value]


def get_project_item(item_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _decode_item(
            conn.execute(
                "SELECT * FROM project_items WHERE id = ?", (item_id,)
            ).fetchone()
        )


def list_project_items(project_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM project_items WHERE project_id = ? ORDER BY position, created_at",
            (project_id,),
        ).fetchall()
    return [_decode_item(row) for row in rows]  # type: ignore[misc]


def count_project_items(project_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM project_items WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    return int(row["n"])


def count_chosen_items(project_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM project_items "
            "WHERE project_id = ? AND chosen_job_id IS NOT NULL AND chosen_job_id != ''",
            (project_id,),
        ).fetchone()
    return int(row["n"])


def count_project_jobs(project_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    return int(row["n"])


def count_active_project_jobs(project_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM jobs WHERE project_id = ? "
            "AND status IN ('queued', 'running')",
            (project_id,),
        ).fetchone()
    return int(row["n"])


def has_active_project_jobs(project_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM jobs WHERE project_id = ? "
            "AND status IN ('queued', 'running') LIMIT 1",
            (project_id,),
        ).fetchone()
    return row is not None


def project_job_ids(project_id: str) -> list[str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM jobs WHERE project_id = ?", (project_id,)
        ).fetchall()
    return [row["id"] for row in rows]


def project_jobs_by_source(
    project_id: str, source: str, limit: int = 20,
) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE project_id = ? AND source = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (project_id, source, max(1, min(int(limit), 200))),
        ).fetchall()
    return [_decode(row) for row in rows]  # type: ignore[misc]


def unfiled_extractions(project_id: str) -> list[dict[str, Any]]:
    """Every succeeded extraction of a project that is not recorded as filed."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE project_id = ? AND source = 'studio-extract' "
            "AND status = 'succeeded' "
            "AND json_extract(params, '$.extract.filed_asset_id') IS NULL "
            "ORDER BY created_at DESC, rowid DESC",
            (project_id,),
        ).fetchall()
    return [_decode(row) for row in rows]  # type: ignore[misc]


def file_extraction_once(
    project_id: str, job_id: str, **fields: Any,
) -> dict[str, Any] | None:
    """Insert an extraction's cast member and mark the job filed atomically."""
    now = now_iso()
    asset = {
        "id": str(fields.get("id") or uuid.uuid4().hex),
        "project_id": project_id,
        "name": str(fields.get("name") or ""),
        "role": str(fields.get("role") or "prop"),
        "prompt": str(fields.get("prompt") or ""),
        "negative": str(fields.get("negative") or ""),
        "upload_id": fields.get("upload_id"),
        "source_job_id": job_id,
        "created_at": now,
        "updated_at": now,
    }
    columns = [
        "id", "project_id", "name", "role", "prompt", "negative", "upload_id",
        "source_job_id", "created_at", "updated_at",
    ]
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        project = conn.execute(
            "SELECT 1 FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if project is None:
            raise LookupError(project_id)
        row = conn.execute(
            "SELECT params, project_id FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if row is None or row["project_id"] != project_id:
            raise LookupError(job_id)
        params = _load_json(row["params"], {})
        if not isinstance(params, dict):
            params = {}
        extract = params.get("extract")
        if not isinstance(extract, dict):
            extract = {}
        if extract.get("filed_asset_id"):
            return None
        conn.execute(
            f"INSERT INTO project_assets ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            [asset.get(column) for column in columns],
        )
        extract["filed_asset_id"] = asset["id"]
        extract["filed_at"] = now
        params["extract"] = extract
        conn.execute(
            "UPDATE jobs SET params = ? WHERE id = ?",
            (json.dumps(params), job_id),
        )
    return asset


def next_item_position(project_id: str) -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 AS n FROM project_items "
            "WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    return int(row["n"])


def update_project_item(item_id: str, **fields: Any) -> dict[str, Any] | None:
    updates = {k: v for k, v in fields.items() if k in ITEM_FIELDS}
    if not updates:
        return get_project_item(item_id)
    for key in ("params", "reference_ids", "asset_ids"):
        if key in updates and not isinstance(updates[key], str):
            updates[key] = json.dumps(updates[key])
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE project_items SET {assignments} WHERE id = ?",
            [*updates.values(), item_id],
        )
    return get_project_item(item_id)


def delete_project_item(item_id: str) -> bool:
    with connect() as conn:
        conn.execute("UPDATE jobs SET item_id = NULL WHERE item_id = ?", (item_id,))
        cur = conn.execute("DELETE FROM project_items WHERE id = ?", (item_id,))
        return cur.rowcount > 0


def active_jobs_for_item(item_id: str) -> list[dict[str, Any]]:
    """Every queued or running take of an item, however many newer takes it has."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE item_id = ? AND status IN ('queued', 'running')",
            (item_id,),
        ).fetchall()
    return [_decode(row) for row in rows]  # type: ignore[misc]


def jobs_for_item(item_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE item_id = ? ORDER BY created_at DESC LIMIT ?",
            (item_id, max(1, min(limit, 200))),
        ).fetchall()
    return [_decode(row) for row in rows]  # type: ignore[misc]


def _decode_asset(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def create_project_asset(asset: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "role": "character",
        "prompt": "",
        "negative": "",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        **asset,
    }
    columns = [
        "id", "project_id", "name", "role", "prompt", "negative", "upload_id",
        "source_job_id", "created_at", "updated_at",
    ]
    with connect() as conn:
        conn.execute(
            f"INSERT INTO project_assets ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            [payload.get(c) for c in columns],
        )
    return get_project_asset(payload["id"])  # type: ignore[return-value]


def import_project_bundle(
    project_id: str,
    *,
    uploads: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    merge_settings: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, int]:
    """Add imported uploads and cast members and update the project's settings in one commit.

    An asset already on the project (same name, role and upload) is skipped.
    """
    columns = [
        "id", "original_name", "stored_name", "path", "mime", "size", "kind", "created_at",
    ]
    asset_columns = [
        "id", "project_id", "name", "role", "prompt", "negative", "upload_id",
        "source_job_id", "created_at", "updated_at",
    ]
    now = now_iso()
    added = skipped = 0
    with connect() as conn:
        # Take the write lock before reading settings so a concurrent edit cannot be
        # overwritten by the merge below.
        conn.execute("BEGIN IMMEDIATE")
        project = conn.execute("SELECT settings FROM projects WHERE id = ?", (project_id,)).fetchone()
        if project is None:
            raise LookupError(project_id)
        for upload in uploads:
            conn.execute(
                f"INSERT INTO uploads ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                [upload.get(c) for c in columns],
            )
        known = {
            (row["name"], row["role"], row["upload_id"])
            for row in conn.execute(
                "SELECT name, role, upload_id FROM project_assets WHERE project_id = ?",
                (project_id,),
            )
        }
        for asset in assets:
            key = (asset["name"], asset["role"], asset.get("upload_id"))
            if key in known:
                skipped += 1
                continue
            known.add(key)
            payload = {"source_job_id": None, "created_at": now, "updated_at": now, **asset}
            conn.execute(
                f"INSERT INTO project_assets ({', '.join(asset_columns)}) "
                f"VALUES ({', '.join('?' for _ in asset_columns)})",
                [payload.get(c) for c in asset_columns],
            )
            added += 1
        settings = merge_settings(_load_json(project["settings"], {}))
        conn.execute(
            "UPDATE projects SET settings = ?, updated_at = ? WHERE id = ?",
            (json.dumps(settings), now, project_id),
        )
    return {"assets": added, "skipped": skipped}


def get_project_asset(asset_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        return _decode_asset(
            conn.execute(
                "SELECT * FROM project_assets WHERE id = ?", (asset_id,)
            ).fetchone()
        )


def list_project_assets(project_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM project_assets WHERE project_id = ? "
            "ORDER BY created_at, rowid",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def update_project_asset(asset_id: str, **fields: Any) -> dict[str, Any] | None:
    updates = {k: v for k, v in fields.items() if k in ASSET_FIELDS}
    if not updates:
        return get_project_asset(asset_id)
    updates["updated_at"] = now_iso()
    assignments = ", ".join(f"{key} = ?" for key in updates)
    with connect() as conn:
        conn.execute(
            f"UPDATE project_assets SET {assignments} WHERE id = ?",
            [*updates.values(), asset_id],
        )
    return get_project_asset(asset_id)


def delete_project_asset(asset_id: str) -> bool:
    """Delete an asset and remove it from every item that cast it."""
    asset = get_project_asset(asset_id)
    if not asset:
        return False
    with connect() as conn:
        for row in conn.execute(
            "SELECT id, asset_ids FROM project_items WHERE project_id = ?",
            (asset["project_id"],),
        ).fetchall():
            selected = _load_json(row["asset_ids"], [])
            if asset_id not in selected:
                continue
            conn.execute(
                "UPDATE project_items SET asset_ids = ?, updated_at = ? WHERE id = ?",
                (
                    json.dumps([ref for ref in selected if ref != asset_id]),
                    now_iso(),
                    row["id"],
                ),
            )
        cur = conn.execute("DELETE FROM project_assets WHERE id = ?", (asset_id,))
        return cur.rowcount > 0


def attach_session_jobs(session: str, project_id: str) -> int:
    """Point legacy session-tagged jobs at an imported project."""
    with connect() as conn:
        cur = conn.execute(
            "UPDATE jobs SET project_id = ?, item_id = NULL WHERE session = ? AND "
            "(project_id IS NULL OR project_id = '')",
            (project_id, session),
        )
        return cur.rowcount


def metrics_summary(mode: str | None = None) -> dict[str, Any]:
    where = " WHERE mode = ?" if mode else ""
    and_mode = " AND mode = ?" if mode else ""
    scope: list[Any] = [mode] if mode else []
    with connect() as conn:
        counts = {r["status"]: r["n"] for r in conn.execute(
            "SELECT status, COUNT(*) AS n FROM jobs" + where + " GROUP BY status", scope
        )}
        total = sum(counts.values())
        finished = counts.get("succeeded", 0) + counts.get("failed", 0) + counts.get("cancelled", 0)
        durations = [
            r["duration"] for r in conn.execute(
                "SELECT CAST(json_extract(metrics, '$.total_ms') AS INTEGER) AS duration "
                "FROM jobs WHERE status IN ('succeeded','failed','cancelled') "
                "AND json_extract(metrics, '$.total_ms') IS NOT NULL" + and_mode,
                scope,
            )
        ]
        by_profile = [
            dict(r) for r in conn.execute(
                "SELECT profile, COUNT(*) AS n, "
                "SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS succeeded, "
                "ROUND(AVG(CAST(json_extract(metrics, '$.total_ms') AS INTEGER))) AS avg_ms "
                "FROM jobs" + where + " GROUP BY profile ORDER BY n DESC",
                scope,
            )
        ]
        today_row = conn.execute(
            "SELECT COUNT(*) AS n, "
            "SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS succeeded "
            "FROM jobs WHERE date(created_at) = date('now')" + and_mode,
            scope,
        ).fetchone()
        today = today_row["n"]
        today_succeeded = today_row["succeeded"] or 0
        outputs = conn.execute(
            "SELECT COALESCE(SUM(json_array_length(outputs)), 0) AS n FROM jobs" + where,
            scope,
        ).fetchone()["n"]
        last_7 = [
            dict(r) for r in conn.execute(
                "SELECT date(created_at) AS day, COUNT(*) AS n FROM jobs "
                "WHERE created_at >= datetime('now', '-7 days')" + and_mode
                + " GROUP BY day ORDER BY day",
                scope,
            )
        ]
        recent = [_decode(r) for r in conn.execute(
            "SELECT * FROM jobs" + where + " ORDER BY created_at DESC LIMIT 8",
            scope,
        ).fetchall()]
    success_rate = (counts.get("succeeded", 0) / finished * 100) if finished else None
    today_rate = (today_succeeded / today * 100) if today else None
    return {
        "total": total,
        "counts": counts,
        "today": today,
        "today_succeeded": today_succeeded,
        "today_success_rate": round(today_rate, 1) if today_rate is not None else None,
        "outputs": int(outputs),
        "finished": finished,
        "active": counts.get("running", 0) + counts.get("queued", 0),
        "week_total": sum(row["n"] for row in last_7),
        "success_rate": round(success_rate, 1) if success_rate is not None else None,
        "avg_duration_ms": int(sum(durations) / len(durations)) if durations else None,
        "p95_duration_ms": int(_percentile(durations, 95)) if durations else None,
        "fastest_duration_ms": min(durations) if durations else None,
        "longest_duration_ms": max(durations) if durations else None,
        "by_profile": by_profile,
        "last_7_days": last_7,
        "recent": recent,
    }
