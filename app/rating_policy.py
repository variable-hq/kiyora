from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

PUBLIC_RATINGS = frozenset({"public", "sfw"})
ALL_RATINGS = PUBLIC_RATINGS | {"nsfw"}
ALLOWED_OVERLAY_ORIGIN = "overlay"
CONSENT_SETTING = "rated_overlay_consent"


class RatingPolicyError(PermissionError):
    pass


@dataclass(frozen=True)
class RatingPolicy:
    overlay_opt_in: bool = False

    def allows(
        self,
        rating: Any,
        origin: Any,
        *,
        setup: bool = False,
    ) -> bool:
        if not isinstance(rating, str) or rating not in ALL_RATINGS:
            return False
        if rating in PUBLIC_RATINGS:
            return True
        return (
            not setup
            and self.overlay_opt_in
            and origin == ALLOWED_OVERLAY_ORIGIN
        )

    def require(
        self,
        entry: Any,
        *,
        label: str,
        setup: bool = False,
    ) -> Any:
        if not self.allows(
            getattr(entry, "rating", "public"),
            getattr(entry, "origin", "core"),
            setup=setup,
        ):
            rating = getattr(entry, "rating", "unknown")
            origin = getattr(entry, "origin", "unknown")
            if setup and rating not in PUBLIC_RATINGS:
                message = f"{label} is not available during setup."
            elif origin != ALLOWED_OVERLAY_ORIGIN:
                message = (
                    f"{label} is unavailable because rated core and caller-selected "
                    "entries cannot be enabled."
                )
            else:
                message = (
                    f"{label} requires explicit advanced opt-in for eligible "
                    "overlay content."
                )
            raise RatingPolicyError(message)
        return entry


def current() -> RatingPolicy:
    from . import db

    try:
        settings = db.all_settings()
    except sqlite3.OperationalError as exc:
        if "no such table: settings" not in str(exc):
            raise
        settings = {}
    return RatingPolicy(settings.get(CONSENT_SETTING, "0") == "1")


def public_entry(entry: Any, *, policy: RatingPolicy | None = None) -> bool:
    selected = policy or current()
    return selected.allows(
        getattr(entry, "rating", "public"),
        getattr(entry, "origin", "core"),
    )


def profile_params_allowed(profile: Any, params: Any) -> bool:
    if not isinstance(params, dict):
        return False
    getter = getattr(profile, "public_fields", None)
    if not callable(getter):
        return False
    field_maps: list[dict[str, dict[str, Any]]] = []
    engine_getter = getattr(profile, "supported_engines", None)
    engines = engine_getter() if callable(engine_getter) else [None]
    if not engines:
        engines = [None]
    from .workflows import engine_context

    for engine in engines:
        if engine is None:
            field_list = getter()
        else:
            with engine_context(str(engine)):
                field_list = getter()
        field_maps.append({
            str(field.get("key")): field
            for field in field_list
            if isinstance(field, dict) and field.get("key")
        })
    for key, value in params.items():
        matched = [
            fields[str(key)]
            for fields in field_maps
            if str(key) in fields
        ]
        if not matched:
            continue
        selects = [
            field for field in matched
            if field.get("type") == "select"
        ]
        if not selects:
            continue
        # A blank picker is an unset override, not an invalid option.
        if value in ("", None):
            continue
        allowed_values: set[str] = set()
        for field in selects:
            options = field.get("options") or []
            if not isinstance(options, (dict, list)):
                return False
            allowed_values.update(str(item) for item in options)
        if str(value) not in allowed_values:
            return False
    return True


def _stored_provenance(
    record: dict[str, Any],
    rating_key: str,
    origin_key: str,
    policy: RatingPolicy,
) -> tuple[bool, tuple[str, str] | None]:
    rating = record.get(rating_key)
    origin = record.get(origin_key)
    if rating is None and origin is None:
        return False, None
    if (
        not isinstance(rating, str)
        or not isinstance(origin, str)
        or not policy.allows(rating, origin)
    ):
        return True, None
    return True, (rating, origin)


def _stricter_provenance(
    policy: RatingPolicy,
    *entries: tuple[str, str],
) -> tuple[str, str] | None:
    if any(not policy.allows(rating, origin) for rating, origin in entries):
        return None
    for rating, origin in entries:
        if rating not in PUBLIC_RATINGS:
            return (rating, origin)
    return ("public", "core")


def upload_provenance(
    upload: dict[str, Any],
    profiles: Any,
    backends: Any,
    loras: Any,
    *,
    policy: RatingPolicy | None = None,
    seen_jobs: set[str] | None = None,
) -> tuple[str, str] | None:
    source_job_id = str(upload.get("source_job_id") or "").strip()
    selected = policy or current()
    has_saved, saved = _stored_provenance(
        upload,
        "source_policy_rating",
        "source_policy_origin",
        selected,
    )
    if has_saved and saved is None:
        return None
    if not source_job_id:
        if has_saved:
            return saved
        return ("public", "core")
    if not has_saved:
        return None

    from . import db

    source = db.get_job(source_job_id)
    live = (
        job_provenance(
            source,
            profiles,
            backends,
            loras,
            policy=selected,
            seen_jobs=seen_jobs,
        )
        if source is not None
        else None
    )
    if source is not None and live is None:
        return None
    return _stricter_provenance(
        selected,
        saved,
        *([live] if live is not None else []),
    )


def upload_allowed(
    upload: dict[str, Any],
    profiles: Any,
    backends: Any,
    loras: Any,
    *,
    policy: RatingPolicy | None = None,
    seen_jobs: set[str] | None = None,
) -> bool:
    return upload_provenance(
        upload,
        profiles,
        backends,
        loras,
        policy=policy,
        seen_jobs=seen_jobs,
    ) is not None


def job_provenance(
    job: dict[str, Any],
    profiles: Any,
    backends: Any,
    loras: Any,
    *,
    policy: RatingPolicy | None = None,
    seen_jobs: set[str] | None = None,
) -> tuple[str, str] | None:
    selected = policy or current()
    job_id = str(job.get("id") or "").strip()
    visited = set(seen_jobs or ())
    if job_id and job_id in visited:
        return None
    if job_id:
        visited.add(job_id)
    has_saved, saved = _stored_provenance(
        job,
        "policy_rating",
        "policy_origin",
        selected,
    )
    if has_saved and saved is None:
        return None
    entries: list[tuple[Any, Any]] = []
    if saved is not None:
        entries.append(saved)
    try:
        try:
            profile = profiles.get(
                job["profile"],
                check_models=False,
                policy=selected,
            )
        except TypeError as exc:
            if "unexpected keyword argument 'policy'" not in str(exc):
                raise
            profile = profiles.get(job["profile"], check_models=False)
        selected.require(profile, label=f"Profile {profile.id}")
        if not profile_params_allowed(profile, job.get("params") or {}):
            return None
        entries.append((profile.rating, profile.origin))

        default_backend = getattr(backends, "default_id", None)
        backend_id = str(job.get("backend") or default_backend or "local").strip()
        get_backend = getattr(backends, "get", None)
        backend = (
            get_backend(backend_id)
            if callable(get_backend)
            else backends.resolve(backend_id)
        )
        if backend is not None:
            if not getattr(backend, "enabled", True):
                return None
            selected.require(backend, label=f"Backend {backend.id}")
            entries.append((
                getattr(backend, "rating", "public"),
                getattr(backend, "origin", "core"),
            ))

        for item in job.get("params", {}).get("loras") or []:
            lora_id = str(item.get("id") or "").strip()
            if not lora_id or loras is None:
                return None
            lora = loras.get(lora_id, policy=selected)
            if lora is None:
                return None
            entries.append((lora.rating, lora.origin))

        from . import db

        input_ids = list(job.get("inputs") or [])
        if not input_ids and job.get("input_id"):
            input_ids = [job["input_id"]]
        for upload_id in input_ids:
            upload = db.get_upload(str(upload_id))
            if upload is None:
                return None
            provenance = upload_provenance(
                upload,
                profiles,
                backends,
                loras,
                policy=selected,
                seen_jobs=visited,
            )
            if provenance is None:
                return None
            entries.append(provenance)
    except (AttributeError, KeyError, TypeError, ValueError, RatingPolicyError):
        return None
    return _stricter_provenance(
        selected,
        *((str(rating), str(origin)) for rating, origin in entries),
    )


def job_allowed(
    job: dict[str, Any],
    profiles: Any,
    backends: Any,
    loras: Any,
    *,
    policy: RatingPolicy | None = None,
    seen_jobs: set[str] | None = None,
) -> bool:
    return job_provenance(
        job,
        profiles,
        backends,
        loras,
        policy=policy,
        seen_jobs=seen_jobs,
    ) is not None


def job_execution_provenance(
    job: dict[str, Any],
    profiles: Any,
    backends: Any,
    loras: Any,
    *,
    policy: RatingPolicy | None = None,
    seen_jobs: set[str] | None = None,
) -> tuple[str, str] | None:
    selected = policy or current()
    provenance = job_provenance(
        job,
        profiles,
        backends,
        loras,
        policy=selected,
        seen_jobs=seen_jobs,
    )
    if provenance is None:
        return None
    has_saved, saved = _stored_provenance(
        job,
        "policy_rating",
        "policy_origin",
        selected,
    )
    if not has_saved:
        return provenance
    if saved is None:
        return None
    if saved[0] in PUBLIC_RATINGS and provenance[0] not in PUBLIC_RATINGS:
        return None
    return provenance
