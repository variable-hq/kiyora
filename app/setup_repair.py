"""Detect incomplete Kiyora setup and execute confirmed repair actions.

Detection is read-only. Nothing is installed, downloaded or started until a
caller presents the exact plan token and confirms execution.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any, ClassVar

from . import config, db, engine_setup, model_sources, setup_guidance, stack
from .engines import stable_diffusion_cpp_runtime as sdcpp_runtime
from .model_catalog import load_catalog
from .model_setup import ModelSetupCoordinator, SetupModelError


class SetupRepairError(RuntimeError):
    def __init__(self, code: str, message: str, *, status_code: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.operations: list[dict[str, Any]] = []


class SetupRepairService:
    service_start_retry_timeout = 10.0
    service_start_retry_interval = 0.5

    def __init__(
        self,
        *,
        model_setup: ModelSetupCoordinator,
        stack_manager: stack.StackManager,
        catalog=None,
        registry=None,
    ) -> None:
        self.model_setup = model_setup
        self.stack_manager = stack_manager
        self.catalog = catalog or getattr(model_setup, "catalog", None) or load_catalog()
        self.registry = registry

    def _models_root(self) -> Path:
        runtime_manager = getattr(self.model_setup, "runtime_manager", None)
        root = getattr(runtime_manager, "models_root", None)
        return Path(root) if root is not None else config.MODELS_DIR

    def _artifact_paths(
        self,
        plan: dict[str, Any],
        destination: str,
    ) -> list[Path]:
        paths = [self._models_root() / destination]
        runtime = plan.get("runtime")
        folders = (
            runtime.get("model_folders")
            if isinstance(runtime, dict)
            else None
        )
        folder, separator, remainder = destination.partition("/")
        if isinstance(folders, dict):
            reported = folders.get(folder)
            if isinstance(reported, (list, tuple)):
                name = remainder if separator else folder
                for base in reported:
                    if isinstance(base, str) and base:
                        paths.append(Path(base) / name)
        return paths

    def _missing_models(self, plan: dict[str, Any]) -> list[dict[str, Any]]:
        missing: list[dict[str, Any]] = []
        for variant_id in plan.get("recommended") or []:
            found = self.catalog.variant(str(variant_id))
            if found is None:
                continue
            bundle, variant = found
            missing_paths: list[str] = []
            present = 0
            for artifact in variant.artifacts:
                candidates = self._artifact_paths(plan, artifact.destination)
                found_path = next(
                    (path for path in candidates if path.is_file()),
                    None,
                )
                if found_path is None:
                    missing_paths.append(artifact.destination)
                    continue
                present += 1
                try:
                    size = found_path.stat().st_size
                except OSError:
                    missing_paths.append(artifact.destination)
                    continue
                if artifact.source_bytes and size != artifact.source_bytes:
                    missing_paths.append(artifact.destination)
            if missing_paths:
                missing.append({
                    "bundle_id": bundle.id,
                    "variant": variant,
                    "paths": missing_paths,
                    "partial": present > 0,
                })
        return missing

    @staticmethod
    def _plan_renderer_evidence(plan: dict[str, Any]):
        runtime = plan.get("runtime")
        if not isinstance(runtime, dict):
            return None
        folders = runtime.get("model_folders")
        if not isinstance(folders, dict):
            return None
        state = runtime.get("folder_paths_state")
        if state not in {None, "ok"}:
            return None
        normalized = {
            str(category): tuple(
                str(path) for path in (values or ()) if str(path)
            )
            for category, values in folders.items()
            if isinstance(values, (list, tuple))
        }
        return model_sources.RendererEvidence(
            backend_id="local",
            endpoint=str(runtime.get("url") or ""),
            state="ok",
            folders=normalized,
            fetched_at=0.0,
        )

    def _has_usable_local_profile(self, plan: dict[str, Any]) -> bool:
        raw_profiles = getattr(self.registry, "profiles", None)
        if isinstance(raw_profiles, dict):
            profiles = list(raw_profiles.values())
        elif isinstance(raw_profiles, (list, tuple)):
            profiles = list(raw_profiles)
        else:
            profiles = []
        if not profiles:
            return False
        evidence = self._plan_renderer_evidence(plan)
        with model_sources.renderer_context(evidence):
            for profile in profiles:
                if isinstance(profile, dict):
                    enabled = bool(profile.get("enabled", True))
                    modes = profile.get("modes") or ["local"]
                    tier = str(profile.get("tier") or "standard").lower()
                    category = str(profile.get("category") or "").strip().lower()
                    utility = profile.get("utility")
                    missing = profile.get("missing_models") or []
                else:
                    enabled = bool(getattr(profile, "enabled", True))
                    modes = getattr(profile, "modes", None) or ["local"]
                    tier = str(getattr(profile, "tier", "standard") or "standard").lower()
                    category = str(
                        getattr(profile, "category", "") or ""
                    ).strip().lower()
                    utility = getattr(profile, "utility", None)
                    missing = getattr(profile, "missing_models", None)
                if (
                    not enabled
                    or utility
                    or category == "utility"
                    or tier == "paid"
                ):
                    continue
                if "local" not in [
                    str(mode).strip().lower() for mode in modes
                ]:
                    continue
                if callable(missing):
                    try:
                        missing = missing()
                    except Exception:
                        continue
                if missing:
                    continue
                return True
        return False

    @staticmethod
    def _issue(
        code: str,
        message: str,
        *,
        remediation: str | None = None,
        severity: str = "warn",
        source: str = "setup",
        fixable: bool = False,
        **extra: Any,
    ) -> dict[str, Any]:
        return {
            "code": code,
            "message": message,
            "remediation": remediation,
            "severity": severity,
            "source": source,
            "fixable": fixable,
            **extra,
        }

    @staticmethod
    def _action(
        action_id: str,
        title: str,
        description: str,
        *,
        steps: list[str],
        kind: str = "setup",
        command_hint: str | None = None,
        service: str | None = None,
    ) -> dict[str, Any]:
        return {
            "id": action_id,
            "kind": kind,
            "title": title,
            "description": description,
            "steps": steps,
            "command_hint": command_hint,
            "service": service,
        }

    @staticmethod
    def _runtime_snapshot(runtime: Any) -> dict[str, Any]:
        mapping = runtime if isinstance(runtime, dict) else {}
        keys = (
            "ready",
            "blocked",
            "install",
            "state",
            "action",
            "actions",
            "completion_ready",
            "runtime_id",
            "contract",
            "kind",
        )
        return {key: mapping.get(key) for key in keys}

    @staticmethod
    def _llm_snapshot(llm: Any) -> dict[str, Any] | None:
        if not isinstance(llm, dict):
            return None
        keys = (
            "ready",
            "blocked",
            "state",
            "action",
            "actions",
            "partial",
            "runtime_id",
            "contract",
            "kind",
            "completion_ready",
        )
        return {key: llm.get(key) for key in keys}

    @staticmethod
    def _engine_snapshot(setup_plan: dict[str, Any]) -> dict[str, Any]:
        engines = setup_plan.get("engines")
        engine_map = engines if isinstance(engines, dict) else {}
        active = setup_plan.get("active_engine") or setup_plan.get("engine")
        return {
            "active": active,
            "suggested": setup_plan.get("suggested_engine"),
            "selected": setup_plan.get("selected_engine"),
            "compatible": list(setup_plan.get("compatible_engines") or []),
            "verdicts": {
                engine_id: (evaluation or {}).get("verdict")
                for engine_id, evaluation in engine_map.items()
                if isinstance(evaluation, dict)
            },
            "paths": {
                engine_id: (evaluation or {}).get("adopted_path")
                for engine_id, evaluation in engine_map.items()
                if isinstance(evaluation, dict)
                and (evaluation or {}).get("adopted_path")
            },
        }

    @classmethod
    def _execution_snapshot(
        cls,
        plan: dict[str, Any],
        setup_plan: dict[str, Any],
    ) -> dict[str, Any]:
        return {
            "actions": [
                {
                    "id": action.get("id"),
                    "kind": action.get("kind"),
                    "service": action.get("service"),
                    "title": action.get("title"),
                    "steps": list(action.get("steps") or []),
                }
                for action in plan.get("actions") or []
            ],
            "issues": [
                {
                    "code": issue.get("code"),
                    "variant_id": issue.get("variant_id"),
                    "details": list(issue.get("details") or []),
                    "severity": issue.get("severity"),
                    "fixable": issue.get("fixable"),
                }
                for issue in plan.get("issues") or []
            ],
            "blocked": bool(plan.get("blocked")),
            "variant_ids": [
                str(item) for item in plan.get("variant_ids") or []
            ],
            "recommended": [
                str(item) for item in setup_plan.get("recommended") or []
            ],
            "runtime": cls._runtime_snapshot(setup_plan.get("runtime")),
            "llm": cls._llm_snapshot(setup_plan.get("llm")),
            "engine": cls._engine_snapshot(setup_plan),
        }

    @staticmethod
    def _digest(snapshot: dict[str, Any]) -> str:
        return hashlib.sha256(
            json.dumps(
                snapshot,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    async def _build_plan(
        self,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        setup_plan = await self.model_setup.plan()
        stack_state = await self.stack_manager.all_status()
        issues: list[dict[str, Any]] = []
        actions: list[dict[str, Any]] = []

        selected_variant_ids = [
            str(item) for item in setup_plan.get("recommended") or []
        ]
        comfy_command_configured = stack.SERVICES["comfy"].command is not None
        runtime = setup_plan.get("runtime") or {}
        llm = setup_plan.get("llm")
        llm_mapping = llm if isinstance(llm, dict) else None
        runtime_blocked = bool(runtime.get("blocked"))
        runtime_ready = (
            bool(runtime.get("ready"))
            or runtime.get("completion_ready") is True
        )
        runtime_action = runtime.get("action")
        llm_blocked = bool(llm_mapping and llm_mapping.get("blocked"))
        llm_ready = bool(llm_mapping and llm_mapping.get("ready"))
        llm_action = llm_mapping.get("action") if llm_mapping else None
        plan_blocked = bool(setup_plan.get("blocked"))
        active_engine = str(
            setup_plan.get("active_engine")
            or setup_plan.get("engine")
            or engine_setup.active_engine()
        ).strip().lower()
        selected_engine = str(
            setup_plan.get("selected_engine")
            or setup_plan.get("suggested_engine")
            or active_engine
        ).strip().lower()
        comfy_engine = selected_engine != engine_setup.STABLE_DIFFUSION_CPP
        sdcpp_needs_setup = False
        sdcpp_installed = False
        if not comfy_engine:
            hardware = (
                setup_plan.get("hardware")
                if isinstance(setup_plan.get("hardware"), dict)
                else {}
            )
            try:
                sdcpp_plan = sdcpp_runtime.run_plan(
                    hardware,
                    settings=db.all_settings(),
                )
            except Exception as exc:
                sdcpp_plan = {
                    "state": "blocked",
                    "blocked": True,
                    "ownership": "none",
                    "reasons": [{
                        "code": "sdcpp_runtime_status_failed",
                        "blocking": True,
                        "message": str(exc)[:300],
                    }],
                }
            adopted_error = sdcpp_plan.get("adopted_error")
            if isinstance(adopted_error, dict):
                issues.append(self._issue(
                    str(adopted_error.get("code") or "sdcpp_path_invalid"),
                    str(
                        adopted_error.get("message")
                        or "The configured stable-diffusion.cpp path is invalid."
                    ),
                    remediation=(
                        "Point to an existing sd-server binary or install "
                        "directory, or clear the adopted path."
                    ),
                    severity="error",
                    source="engine",
                ))
            ownership = str(sdcpp_plan.get("ownership") or "none")
            managed_verified = bool(
                (sdcpp_plan.get("managed") or {}).get("verified")
            )
            if ownership == "managed" and not managed_verified:
                issues.append(self._issue(
                    "sdcpp_runtime_stale",
                    "The managed stable-diffusion.cpp installation is stale or incomplete.",
                    remediation="Run setup to reinstall the pinned stable-diffusion.cpp runtime.",
                    severity="error",
                    source="engine",
                ))
            if sdcpp_plan.get("blocked"):
                reasons = [
                    reason for reason in (sdcpp_plan.get("reasons") or [])
                    if isinstance(reason, dict)
                ]
                message = (
                    "; ".join(
                        str(reason.get("message") or reason.get("code"))
                        for reason in reasons
                    )
                    or "stable-diffusion.cpp is blocked on this host."
                )
                issues.append(self._issue(
                    "sdcpp_runtime_blocked",
                    message,
                    remediation=(
                        "Review the stable-diffusion.cpp requirements in "
                        "Settings → Models or point to an adopted install."
                    ),
                    severity="error",
                    source="engine",
                ))
            else:
                ready = (
                    (ownership == "managed" and managed_verified)
                    or (
                        ownership == "adopted"
                        and sdcpp_plan.get("verified") is True
                    )
                )
                sdcpp_installed = ready
                sdcpp_needs_setup = not ready
                if not ready:
                    issues.append(self._issue(
                        "sdcpp_setup_needed",
                        "The stable-diffusion.cpp runtime is not installed.",
                        remediation=(
                            "Run setup to install the pinned stable-diffusion.cpp runtime."
                        ),
                        source="engine",
                    ))

        if comfy_engine:
            for reason in setup_guidance.runtime_blockers(setup_plan):
                issues.append(self._issue(
                    str(reason.get("code") or "runtime_blocked"),
                    str(reason.get("message") or "The ComfyUI runtime is blocked."),
                    remediation=reason.get("remediation"),
                    severity="error",
                    source="runtime",
                ))
        for reason in setup_guidance.llm_blockers(setup_plan):
            issues.append(self._issue(
                str(reason.get("code") or "llm_blocked"),
                str(reason.get("message") or "Local Qwen is blocked."),
                remediation=reason.get("remediation"),
                severity="error",
                source="llm",
            ))

        setup_complete = runtime_ready and (
            llm_mapping is None or llm_ready
        )
        missing_models = self._missing_models(setup_plan)
        if (
            setup_complete
            and missing_models
            and any(not item["partial"] for item in missing_models)
            and self._has_usable_local_profile(setup_plan)
        ):
            # A missing starter download is optional once setup can already
            # generate with another Local profile. Incomplete or mismatched
            # starter files still need the guided repair action.
            missing_models = [
                item for item in missing_models if item["partial"]
            ]
        for item in missing_models:
            variant = item["variant"]
            partial = item["partial"]
            issues.append(self._issue(
                "model_incomplete" if partial else "model_missing",
                (
                    f"{variant.name} has incomplete or mismatched files."
                    if partial
                    else f"{variant.name} is not installed."
                ),
                remediation=(
                    "Run setup to finish or repair the starter model download."
                    if partial
                    else "Run setup to download and verify the starter model."
                ),
                severity="error" if partial else "warn",
                source="models",
                variant_id=variant.id,
                details=item["paths"],
            ))

        runtime_needs_setup = (
            comfy_engine
            and not runtime_ready
            and not runtime_blocked
            and (
                bool(runtime.get("install"))
                or runtime_action in {
                    "install_managed",
                    "start_managed",
                    "reuse_managed",
                }
            )
        )
        # Linux/WSL plans report "start"; Mac plans report an action.
        runtime_starts = comfy_engine and (
            bool(runtime.get("start"))
            or runtime_action in {"install_managed", "start_managed"}
        )
        if runtime_needs_setup:
            installing = (
                bool(runtime.get("install"))
                or runtime_action == "install_managed"
            )
            if not selected_variant_ids:
                remediation = (
                    "Select a starter model in Settings → Models before "
                    "running setup to install the managed ComfyUI runtime."
                    if installing
                    else "Select a starter model in Settings → Models before "
                    "running setup to start the managed ComfyUI runtime."
                )
            elif installing and comfy_command_configured:
                remediation = (
                    "Run setup to install the managed ComfyUI runtime and "
                    "start ComfyUI using the configured command."
                )
            elif installing and runtime_starts:
                remediation = (
                    "Run setup to install and start the managed ComfyUI runtime."
                )
            elif installing:
                remediation = "Run setup to install the managed ComfyUI runtime."
            else:
                remediation = "Run setup to start the managed ComfyUI runtime."
            issues.append(self._issue(
                "runtime_setup_needed",
                (
                    "The ComfyUI runtime is not installed."
                    if installing
                    else "The ComfyUI runtime is not running."
                ),
                remediation=remediation,
                source="runtime",
            ))

        llm_needs_setup = (
            llm_mapping is not None
            and not llm_ready
            and not llm_blocked
            and llm_action in {"provision_managed", "start_managed"}
        )
        if llm_needs_setup:
            provisioning = llm_action == "provision_managed"
            issues.append(self._issue(
                "llm_setup_needed",
                (
                    "Local Qwen is not installed."
                    if provisioning
                    else "Local Qwen is not running."
                ),
                remediation=(
                    "Run setup to install and start Local Qwen."
                    if provisioning
                    else "Run setup to start Local Qwen."
                ),
                source="llm",
            ))

        runtime_installing = (
            bool(runtime.get("install"))
            or runtime_action == "install_managed"
        )
        run_setup_starts_comfy = (
            not plan_blocked
            and bool(selected_variant_ids)
            and runtime_starts
        )
        can_run_setup = (
            not plan_blocked
            and bool(selected_variant_ids)
            and (
                runtime_needs_setup
                or sdcpp_needs_setup
                or bool(missing_models)
            )
        )
        if can_run_setup:
            steps: list[str] = []
            if runtime_needs_setup and runtime_installing:
                if comfy_command_configured or not runtime_starts:
                    steps.append("Install the managed ComfyUI runtime")
                    if runtime_starts:
                        steps.append("Start ComfyUI (configured command)")
                else:
                    steps.append("Install and start the managed ComfyUI runtime")
            elif runtime_starts:
                source_label = (
                    "configured command"
                    if comfy_command_configured
                    else "managed runtime"
                )
                steps.append(f"Start ComfyUI ({source_label})")
            if sdcpp_needs_setup:
                steps.append("Install stable-diffusion.cpp runtime")
                steps.append("Start stable-diffusion.cpp")
            for variant_id in selected_variant_ids:
                found = self.catalog.variant(variant_id)
                name = found[1].name if found is not None else variant_id
                steps.append(f"Download or verify {name}")
            if llm_needs_setup:
                steps.append(
                    "Install and start Local Qwen"
                    if llm_action == "provision_managed"
                    else "Start Local Qwen"
                )
            repairing = (
                runtime_ready
                or sdcpp_installed
                or llm_ready
                or any(item["partial"] for item in missing_models)
            )
            actions.append(self._action(
                "run_setup",
                "Repair Kiyora setup" if repairing else "Run Kiyora setup",
                (
                    "Uses the existing Kiyora setup flow with the selected "
                    "recommended starter models."
                ),
                steps=steps,
                kind="repair" if repairing else "setup",
                command_hint="kiyora setup --yes",
            ))

        if llm_needs_setup and not any(
            action["id"] == "run_setup" for action in actions
        ):
            provisioning = llm_action == "provision_managed"
            title = (
                "Install and start Local Qwen"
                if provisioning
                else "Start Local Qwen"
            )
            actions.append(self._action(
                "llm_setup",
                title,
                "Uses the existing managed Local Qwen setup flow.",
                steps=[title],
                kind="setup",
                command_hint="kiyora setup",
            ))

        services = stack_state.get("services") or {}
        comfy_state = str(
            (services.get("comfy") or {}).get("state") or "stopped"
        )
        if comfy_engine and comfy_state not in {"running", "starting"}:
            covered_by_setup = (
                run_setup_starts_comfy
                and any(action["id"] == "run_setup" for action in actions)
            )
            managed_installed = (
                bool(runtime.get("installed"))
                or runtime_action in {"start_managed", "reuse_managed"}
            )
            can_start_comfy = comfy_command_configured or (
                not runtime_blocked and managed_installed
            )
            if can_start_comfy and not covered_by_setup:
                source_label = (
                    "configured command"
                    if comfy_command_configured
                    else "managed runtime"
                )
                actions.append(self._action(
                    "start_comfy",
                    "Start ComfyUI",
                    "Starts ComfyUI using its configured command or managed runtime.",
                    steps=[f"Start ComfyUI ({source_label})"],
                    kind="repair",
                    command_hint="kiyora up",
                    service="comfy",
                ))
            if not runtime_needs_setup and (
                not runtime_blocked or comfy_command_configured
            ):
                issues.append(self._issue(
                    "comfy_not_running",
                    "ComfyUI is not running.",
                    remediation=(
                        "Start ComfyUI using the configured command or managed runtime."
                        if can_start_comfy
                        else "Configure KIYORA_COMFY_COMMAND or run `kiyora up`."
                    ),
                    source="services",
                ))

        if not comfy_engine:
            sdcpp_state = str(
                (services.get("stable_diffusion_cpp") or {}).get("state")
                or "stopped"
            )
            if sdcpp_state not in {"running", "starting"}:
                covered_by_setup = (
                    sdcpp_needs_setup
                    and any(action["id"] == "run_setup" for action in actions)
                )
                if sdcpp_installed and not covered_by_setup:
                    actions.append(self._action(
                        "start_stable_diffusion_cpp",
                        "Start stable-diffusion.cpp",
                        "Starts the stable-diffusion.cpp service using its managed or adopted binary.",
                        steps=["Start stable-diffusion.cpp"],
                        kind="repair",
                        command_hint="kiyora up",
                        service="stable_diffusion_cpp",
                    ))
                if not covered_by_setup:
                    issues.append(self._issue(
                        "sdcpp_not_running",
                        "stable-diffusion.cpp is not running.",
                        remediation=(
                            "Start stable-diffusion.cpp with `kiyora up`."
                            if sdcpp_installed
                            else "Run setup to install stable-diffusion.cpp."
                        ),
                        source="services",
                    ))

        llm_state = str((services.get("llm") or {}).get("state") or "stopped")
        llm_command_configured = stack.SERVICES["llm"].command is not None
        if (
            llm_state not in {"running", "starting"}
            and llm_command_configured
        ):
            covered_by_setup = any(
                action["id"] in {"run_setup", "llm_setup"}
                for action in actions
            )
            if not covered_by_setup:
                actions.append(self._action(
                    "start_llm",
                    "Start LLM",
                    "Starts the configured local LLM service command.",
                    steps=["Start the configured LLM service"],
                    kind="repair",
                    command_hint="kiyora up",
                    service="llm",
                ))
            issues.append(self._issue(
                "llm_not_running",
                "The configured LLM service is not running.",
                remediation="Start the configured LLM command.",
                source="services",
            ))

        action_ids = {action["id"] for action in actions}
        for issue in issues:
            if issue["code"] == "runtime_setup_needed":
                issue["fixable"] = bool(
                    {"run_setup", "start_comfy"} & action_ids
                )
            elif issue["code"] == "sdcpp_setup_needed" or issue["code"] in {
                "model_missing",
                "model_incomplete",
            }:
                issue["fixable"] = "run_setup" in action_ids
            elif issue["code"] == "llm_setup_needed":
                issue["fixable"] = bool(
                    {"run_setup", "llm_setup"} & action_ids
                )
            elif issue["code"] in {"comfy_not_running", "llm_not_running"}:
                fixes = {"start_comfy", "start_llm"}
                if (
                    issue["code"] == "comfy_not_running"
                    and run_setup_starts_comfy
                ):
                    fixes.add("run_setup")
                issue["fixable"] = bool(fixes & action_ids)
            elif issue["code"] == "sdcpp_not_running":
                issue["fixable"] = bool(
                    {"run_setup", "start_stable_diffusion_cpp"} & action_ids
                )

        has_repair = (
            any(action["kind"] == "repair" for action in actions)
            or runtime_ready
            or llm_ready
        )
        label = "Repair" if has_repair else "Setup"
        needed = bool(issues or actions)
        if actions:
            summary = (
                f"Kiyora found {len(issues)} setup issue(s) with "
                f"{len(actions)} fix(es) available."
                if has_repair
                else "Kiyora setup is incomplete and can continue automatically."
            )
        elif issues:
            summary = (
                "Kiyora found setup issues, but no automatic fix is available."
            )
        else:
            summary = "Kiyora setup looks complete."

        plan = {
            "needed": needed,
            "label": label,
            "blocked": plan_blocked,
            "summary": summary,
            "confirm_label": "Run repair" if label == "Repair" else "Run setup",
            "variant_ids": selected_variant_ids,
            "engine": selected_engine,
            "active_engine": active_engine,
            "selected_engine": selected_engine,
            "suggested_engine": setup_plan.get("suggested_engine"),
            "engines": setup_plan.get("engines") or {},
            "no_default_warning": (
                setup_plan.get("no_default_warning")
                or setup_plan.get("warning")
            ),
            "issues": issues,
            "actions": actions,
        }
        snapshot = self._execution_snapshot(plan, setup_plan)
        return plan, snapshot

    async def plan(self) -> dict[str, Any]:
        plan, snapshot = await self._build_plan()
        plan["token"] = self._digest(snapshot)
        return plan

    async def execute(
        self,
        *,
        confirmed: bool,
        plan_token: str | None,
    ) -> dict[str, Any]:
        if confirmed is not True:
            raise SetupRepairError(
                "CONFIRMATION_REQUIRED",
                "Review and confirm the setup or repair plan before running it.",
            )
        plan, reviewed = await self._build_plan()
        if not plan_token or plan_token != self._digest(reviewed):
            raise SetupRepairError(
                "SETUP_REPAIR_PLAN_CHANGED",
                "The detected setup state changed; review the repair plan again.",
            )
        actions = list(plan["actions"])
        if not actions:
            raise SetupRepairError(
                "NO_REPAIR_ACTIONS",
                "There is no automatic setup or repair action to run.",
            )
        results: list[dict[str, Any]] = []
        started_services: set[str] = set()
        for action in actions:
            try:
                outcome = await self._execute_with_service_retry(
                    action,
                    plan=plan,
                    reviewed=reviewed,
                    started_services=started_services,
                )
                service_id = self._service_for_action(action)
                if service_id:
                    started_services.add(service_id)
                results.append({
                    "id": action["id"],
                    "title": action["title"],
                    "ok": True,
                    **outcome,
                })
            except (SetupModelError, stack.StackError, SetupRepairError) as exc:
                results.append({
                    "id": action["id"],
                    "title": action["title"],
                    "ok": False,
                    "message": getattr(exc, "message", None) or str(exc),
                    "operations": list(
                        getattr(exc, "operations", []) or []
                    ),
                })
            except Exception as exc:
                results.append({
                    "id": action["id"],
                    "title": action["title"],
                    "ok": False,
                    "message": (
                        "The action could not be completed "
                        f"({exc.__class__.__name__})."
                    ),
                    "operations": list(
                        getattr(exc, "operations", []) or []
                    ),
                })
        ok = all(result["ok"] for result in results)
        if ok:
            messages = [
                str(result["message"])
                for result in results
                if result.get("message")
            ]
            summary = " ".join(messages) or "Kiyora setup action completed."
        else:
            failed = [result for result in results if not result["ok"]]
            summary = (
                f"{len(failed)} setup action(s) failed: "
                f"{failed[0]['message']}"
            )
        refreshed = await self.plan()
        return {
            "ok": ok,
            "summary": summary,
            "results": results,
            "plan": refreshed,
        }

    SERVICE_ACTIONS: ClassVar[dict[str, str]] = {
        "start_comfy": "comfy",
        "start_llm": "llm",
        "start_stable_diffusion_cpp": "stable_diffusion_cpp",
    }

    @classmethod
    def _service_for_action(cls, action: dict[str, Any]) -> str | None:
        action_id = str(action.get("id") or "")
        default_service = cls.SERVICE_ACTIONS.get(action_id)
        if default_service is None:
            return None
        return str(action.get("service") or default_service)

    async def _peer_service_active(
        self,
        service_id: str,
        started_services: set[str],
    ) -> bool:
        peers = started_services - {service_id}
        if not peers:
            return False
        try:
            state = await self.stack_manager.all_status()
        except Exception:
            return False
        services = state.get("services") if isinstance(state, dict) else None
        if not isinstance(services, dict):
            return False
        return any(
            str((services.get(peer) or {}).get("state") or "")
            in {"starting", "running"}
            for peer in peers
        )

    async def _execute_with_service_retry(
        self,
        action: dict[str, Any],
        *,
        plan: dict[str, Any],
        reviewed: dict[str, Any],
        started_services: set[str],
    ) -> dict[str, Any]:
        service_id = self._service_for_action(action)
        loop = asyncio.get_running_loop()
        deadline: float | None = None
        pending_error: SetupRepairError | None = None
        while True:
            if pending_error is not None:
                remaining = (
                    deadline - loop.time()
                    if deadline is not None
                    else 0.0
                )
                if remaining <= 0:
                    raise pending_error
                await asyncio.sleep(
                    min(self.service_start_retry_interval, remaining)
                )
                if deadline is None or loop.time() >= deadline:
                    raise pending_error
                pending_error = None
            try:
                return await self._execute_action(
                    action,
                    plan=plan,
                    reviewed=reviewed,
                )
            except SetupRepairError as exc:
                if (
                    exc.code != "SERVICE_START_FAILED"
                    or service_id is None
                    or not await self._peer_service_active(
                        service_id,
                        started_services,
                    )
                ):
                    raise
                pending_error = exc
                if deadline is None:
                    deadline = loop.time() + self.service_start_retry_timeout

    async def _start_service(self, service_id: str) -> dict[str, Any]:
        service = stack.SERVICES.get(service_id)
        label = service.label if service is not None else service_id
        try:
            status = await self.stack_manager.start(service_id)
        except SetupRepairError:
            raise
        except stack.StackCleanupError as exc:
            raise SetupRepairError(
                "SERVICE_START_CLEANUP_FAILED",
                f"{label} startup failed and its process group could not "
                f"be stopped: {exc}",
                status_code=409,
            ) from exc
        except Exception as exc:
            detail = (
                getattr(exc, "message", None)
                or str(exc)
                or exc.__class__.__name__
            )
            message = f"{label} did not start: {detail}"
            if isinstance(exc, OSError):
                message += (
                    ". Check the configured start command and executable path."
                )
            raise SetupRepairError(
                "SERVICE_START_FAILED",
                message,
                status_code=409,
            ) from exc
        payload = status if isinstance(status, dict) else {}
        state = str(payload.get("state") or "unknown")
        if state not in {"running", "starting"}:
            detail = payload.get("detail") or payload.get("message")
            message = f"{label} did not start (state: {state})"
            if detail:
                message += f": {detail}"
            raise SetupRepairError(
                "SERVICE_START_FAILED",
                message,
                status_code=409,
            )
        return {"label": label, "state": state}

    def _verify_preview_matches_reviewed(
        self,
        preview: dict[str, Any],
        reviewed: dict[str, Any],
        reviewed_ids: list[str],
    ) -> list[str]:
        input_ids = [
            str(item) for item in preview.get("input_variant_ids") or []
        ]
        resolved_ids = [
            str(item) for item in preview.get("requested_variant_ids") or []
        ]
        if reviewed_ids:
            if input_ids and input_ids != reviewed_ids:
                raise SetupRepairError(
                    "SETUP_REPAIR_PLAN_CHANGED",
                    "The selected models changed after preview; review the "
                    "setup plan again.",
                )
            if resolved_ids and resolved_ids != reviewed_ids:
                raise SetupRepairError(
                    "SETUP_REPAIR_PLAN_CHANGED",
                    "The resolved models changed after preview; review the "
                    "setup plan again.",
                )
        if "runtime" in preview and self._runtime_snapshot(
            preview.get("runtime")
        ) != reviewed.get("runtime"):
            raise SetupRepairError(
                "SETUP_REPAIR_PLAN_CHANGED",
                "The ComfyUI runtime steps changed after preview; review "
                "the repair plan again.",
            )
        if "llm" in preview and self._llm_snapshot(
            preview.get("llm")
        ) != reviewed.get("llm"):
            raise SetupRepairError(
                "SETUP_REPAIR_PLAN_CHANGED",
                "The Local Qwen setup steps changed after preview; review "
                "the repair plan again.",
            )
        return resolved_ids or input_ids

    async def _confirm_llm_setup_reviewed(
        self,
        expected_action: str | None,
    ) -> dict[str, Any]:
        method = self.model_setup.confirm_llm_setup
        try:
            return await method(expected_action=expected_action)
        except TypeError as exc:
            if "unexpected keyword argument" not in str(exc):
                raise
            return await method()

    async def _execute_action(
        self,
        action: dict[str, Any],
        *,
        plan: dict[str, Any],
        reviewed: dict[str, Any],
    ) -> dict[str, Any]:
        action_id = str(action.get("id") or "")
        if action_id == "run_setup":
            reviewed_ids = [
                str(item) for item in plan.get("variant_ids") or []
            ]
            setup_engine = (
                engine_setup.STABLE_DIFFUSION_CPP
                if reviewed.get("engine") == engine_setup.STABLE_DIFFUSION_CPP
                else None
            )
            preview_kwargs: dict[str, Any] = {
                "variant_ids": reviewed_ids or None,
                "override_exceeds_specs": False,
            }
            if setup_engine is not None:
                preview_kwargs["engine"] = setup_engine
            preview = await self.model_setup.preview(**preview_kwargs)
            resolved = self._verify_preview_matches_reviewed(
                preview,
                reviewed,
                reviewed_ids,
            )
            selected = resolved or reviewed_ids or None
            confirm_kwargs: dict[str, Any] = {
                "variant_ids": list(selected) if selected else None,
                "override_exceeds_specs": bool(
                    preview.get("override_exceeds_specs")
                ),
                "preview_token": preview.get("token"),
            }
            if setup_engine is not None:
                confirm_kwargs["engine"] = setup_engine
            result = await self.model_setup.confirm(**confirm_kwargs)
            operations: list[dict[str, Any]] = []
            for operation in result.get("operations") or []:
                if (
                    isinstance(operation, dict)
                    and operation.get("operation_id")
                ):
                    operations.append({
                        "kind": "model",
                        "operation_id": str(operation["operation_id"]),
                        "variant_id": operation.get("variant_id"),
                    })
            llm = result.get("llm") or {}
            llm_operation = (
                llm.get("operation") if isinstance(llm, dict) else None
            )
            if (
                isinstance(llm_operation, dict)
                and llm_operation.get("operation_id")
            ):
                operations.append({
                    "kind": "llm_setup",
                    "operation_id": str(llm_operation["operation_id"]),
                })
            parts: list[str] = []
            renderer = result.get("renderer") or {}
            renderer_action = (
                renderer.get("action") if isinstance(renderer, dict) else None
            )
            if renderer_action:
                parts.append(
                    "ComfyUI runtime action "
                    + str(renderer_action).replace("_", " ")
                )
            if result.get("start"):
                parts.append("ComfyUI running")
            engine_runtime = result.get("engine_runtime")
            if result.get("engine") == engine_setup.STABLE_DIFFUSION_CPP:
                try:
                    started = await self._start_service("stable_diffusion_cpp")
                except Exception as exc:
                    if isinstance(exc, SetupRepairError):
                        error = exc
                    else:
                        error = SetupRepairError(
                            "SERVICE_START_FAILED",
                            getattr(exc, "message", None)
                            or str(exc)
                            or exc.__class__.__name__,
                            status_code=409,
                        )
                    error.operations = list(operations)
                    if error is exc:
                        raise
                    raise error from exc
                parts.append(
                    f"stable-diffusion.cpp start requested ({started['state']})"
                )
                if isinstance(engine_runtime, dict) and engine_runtime.get("action"):
                    parts.append(
                        "stable-diffusion.cpp runtime action "
                        + str(engine_runtime["action"]).replace("_", " ")
                    )
            model_operations = sum(
                1 for item in operations if item["kind"] == "model"
            )
            if model_operations:
                parts.append(
                    f"{model_operations} model setup operation(s)"
                )
            if any(item["kind"] == "llm_setup" for item in operations):
                parts.append("Local Qwen setup")
            if parts:
                message = "Kiyora setup started: " + ", ".join(parts) + "."
                if operations:
                    message += " Track progress in Settings → Models."
            else:
                message = "Kiyora setup is already complete."
            return {"message": message, "operations": operations}
        if action_id == "llm_setup":
            reviewed_llm = reviewed.get("llm")
            expected_action = (
                reviewed_llm.get("action")
                if isinstance(reviewed_llm, dict)
                else None
            )
            result = await self._confirm_llm_setup_reviewed(
                expected_action,
            )
            operation = result.get("operation") or {}
            operations = (
                [{
                    "kind": "llm_setup",
                    "operation_id": str(operation["operation_id"]),
                }]
                if isinstance(operation, dict) and operation.get("operation_id")
                else []
            )
            message = (
                "Local Qwen setup started. Track progress in Settings → Models."
                if operations
                else "Local Qwen is already ready."
            )
            return {"message": message, "operations": operations}
        if action_id in self.SERVICE_ACTIONS:
            service_id = self._service_for_action(action) or ""
            started = await self._start_service(service_id)
            return {
                "message": f"{started['label']} is {started['state']}.",
                "operations": [],
            }
        raise SetupRepairError(
            "UNKNOWN_REPAIR_ACTION",
            f"Unsupported setup action: {action_id}",
        )
