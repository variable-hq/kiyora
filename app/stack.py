from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import platform
import shlex
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from . import comfy_runtime, config, db, engine_setup, model_sources, processes, sysmon
from .engines import stable_diffusion_cpp_runtime as sdcpp_runtime
from .llm_runtime import LlmRuntimeError, LlmRuntimeManager

STATE_DIR = config.STATE_DIR / "services"


class StackError(RuntimeError):
    """A service could not be started or stopped."""


class StackCleanupError(StackError):
    """A failed service launch left a process group that could not be stopped."""


# Failed startup cleanup stays guarded in memory even when the on-disk marker
# cannot be written, so later start attempts cannot spawn a duplicate group.
_PENDING_CLEANUPS: dict[Path, int] = {}


@dataclass(frozen=True)
class Service:
    id: str
    label: str
    url: str
    health_path: str
    command: tuple[str, ...] | None
    working_dir: Path
    log_name: str
    start_timeout: int


SERVICES: dict[str, Service] = {
    "comfy": Service(
        id="comfy",
        label="ComfyUI",
        url=config.COMFY_URL,
        health_path="/system_stats",
        command=config.COMFY_COMMAND,
        working_dir=config.COMFY_WORKDIR,
        log_name="comfyui.log",
        start_timeout=180,
    ),
    "llm": Service(
        id="llm",
        label="LLM",
        url=config.LLM_URL,
        health_path="/health",
        command=config.LLM_COMMAND,
        working_dir=config.LLM_WORKDIR,
        log_name="llm.log",
        start_timeout=120,
    ),
    "stable_diffusion_cpp": Service(
        id="stable_diffusion_cpp",
        label="stable-diffusion.cpp",
        url=config.SDCPP_URL,
        health_path="/sdcpp/v1/capabilities",
        command=config.SDCPP_COMMAND,
        working_dir=config.SDCPP_WORKDIR,
        log_name="stable-diffusion.log",
        start_timeout=60,
    ),
}


def active_local_engine() -> str:
    return engine_setup.active_engine()


def active_service_ids() -> list[str]:
    engine_id = (
        "stable_diffusion_cpp"
        if active_local_engine() == engine_setup.STABLE_DIFFUSION_CPP
        else "comfy"
    )
    return [engine_id, "llm"]


def managed_runtime_spec_for_host() -> comfy_runtime.ManagedRuntimeSpec:
    if (
        platform.system().lower() == "darwin"
        and platform.machine().lower() == "arm64"
    ):
        return comfy_runtime.MACOS_MPS_RUNTIME_SPEC
    return comfy_runtime.DEFAULT_RUNTIME_SPEC


def managed_llm_runtime_for_host() -> LlmRuntimeManager | None:
    if (
        platform.system().lower() == "darwin"
        and platform.machine().lower() == "arm64"
    ):
        return LlmRuntimeManager()
    return None


def _pid_path(service: Service) -> Path:
    return STATE_DIR / f"{service.id}.pid"


def _identity_path(service: Service) -> Path:
    return STATE_DIR / f"{service.id}.json"


def _pending_cleanup_path(service: Service) -> Path:
    return STATE_DIR / f"{service.id}.cleanup.json"


def _read_pid(service: Service) -> int | None:
    path = _pid_path(service)
    try:
        pid = int(path.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def _process_argv(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        if raw:
            return [part.decode("utf-8", "replace") for part in raw.split(b"\x00") if part]
    except OSError:
        pass
    try:
        result = subprocess.run(
            ["ps", "-ww", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            check=False,
        )
        value = result.stdout.strip()
        return shlex.split(value) if result.returncode == 0 and value else None
    except (OSError, ValueError):
        return None


def _process_start_id(pid: int) -> str | None:
    stat = processes.linux_stat(pid)
    if stat is not None:
        return stat["start_id"]
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            check=False,
        )
        value = result.stdout.strip()
        return value if result.returncode == 0 and value else None
    except OSError:
        return None


def _process_cwd(pid: int) -> str | None:
    try:
        return str(Path(f"/proc/{pid}/cwd").resolve(strict=True))
    except OSError:
        try:
            result = subprocess.run(
                ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.startswith("n"):
                        return line[1:]
        except OSError:
            pass
    return None


def _process_identity(pid: int) -> dict | None:
    argv = _process_argv(pid)
    start_id = _process_start_id(pid)
    cwd = _process_cwd(pid)
    if not argv or start_id is None or cwd is None:
        return None
    executable = Path(argv[0]).resolve() if Path(argv[0]).is_absolute() else argv[0]
    session_id = None
    with contextlib.suppress(AttributeError, OSError):
        session_id = os.getsid(pid)
    return {
        "pid": pid,
        "argv": argv,
        "executable": str(executable),
        "start_id": start_id,
        "working_dir": cwd,
        "session_id": session_id,
    }


def _read_identity(service: Service) -> dict:
    try:
        value = json.loads(_identity_path(service).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _owned(service: Service, pid: int | None) -> bool:
    if not pid or not _alive(pid):
        return False
    identity = _read_identity(service)
    actual_identity = _process_identity(pid)
    expected_argv = identity.get("argv")
    expected_executable = identity.get("executable")
    if (
        actual_identity is None
        or identity.get("pid") != pid
        or not isinstance(expected_argv, list)
        or actual_identity.get("start_id") != identity.get("start_id")
    ):
        return False
    expected_session = identity.get("session_id")
    # Service start commands are often wrapper scripts that exec the real
    # server (and may cd first), changing argv and cwd while keeping the PID,
    # kernel start time and session we launched. Treat that same process as
    # ours; fall back to exact argv/cwd matching for older identity files.
    if (
        expected_session is not None
        and expected_session == pid
        and actual_identity.get("session_id") == expected_session
    ):
        return True
    return not (
        actual_identity.get("argv") != expected_argv
        or actual_identity.get("executable") != expected_executable
        or actual_identity.get("working_dir") != identity.get("working_dir")
    )


def _find_pids(service: Service) -> list[int]:
    """Return only an owned PID; external processes are not managed."""
    pid = _read_pid(service)
    return [pid] if _owned(service, pid) else []





def _alive(pid: int | None) -> bool:
    return processes.pid_alive(pid)


def _rss_mb(pid: int | None) -> int | None:
    if not pid:
        return None
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024)
    except (OSError, ValueError, IndexError):
        return None
    return None


async def _comfy_vram_free_mb(url: str) -> int | None:
    """Return the VRAM ComfyUI sees as free, in MiB (None if unreachable)."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url + "/system_stats")
            response.raise_for_status()
            devices = response.json().get("devices") or []
            if not devices:
                return None
            return round(int(devices[0]["vram_free"]) / (1024 * 1024))
    except Exception:
        return None


async def _post_comfy_free(url: str, *, timeout: float = 10.0) -> None:
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            url + "/free", json={"unload_models": True, "free_memory": True}
        )
        response.raise_for_status()


class StackManager:
    """Start, stop and report the local ComfyUI + LLM services.

    Starting is intentionally non-blocking: a cold ComfyUI can take a minute,
    so the API returns `starting` immediately and the UI polls until the health
    probe succeeds.
    """

    def __init__(
        self,
        *,
        runtime_manager: comfy_runtime.ComfyRuntimeManager | None = None,
        llm_runtime_manager: LlmRuntimeManager | None = None,
    ) -> None:
        self._locks = {key: asyncio.Lock() for key in SERVICES}
        self.comfy_runtime = runtime_manager or comfy_runtime.ComfyRuntimeManager(
            spec=managed_runtime_spec_for_host(),
        )
        self.llm_runtime = (
            llm_runtime_manager
            if llm_runtime_manager is not None
            else managed_llm_runtime_for_host()
        )

    @staticmethod
    def managed_process_recorded(service_id: str) -> bool:
        """Whether Kiyora has a PID record for a service it launched."""
        service = SERVICES.get(service_id)
        if service is None:
            return False
        return _pid_path(service).exists() or _identity_path(service).exists()

    @staticmethod
    def owned_service_exited(
        service_id: str,
        *,
        previously_owned: bool = False,
    ) -> bool:
        """Proof that Kiyora's owned service process is no longer running.

        An unrecorded endpoint is external and never counts as exited. Once a
        managed PID was recorded, a missing record after a verified stop or a
        dead/mismatched PID proves the owned process exited.
        """
        service = SERVICES.get(service_id)
        if service is None:
            return False
        pid = _read_pid(service)
        if pid is not None:
            return not _owned(service, pid)
        if previously_owned:
            return not _pid_path(service).exists() and not _identity_path(service).exists()
        return False

    async def comfy_runtime_status(self) -> dict:
        service = SERVICES["comfy"]
        pid = _read_pid(service)
        detected = await self.comfy_runtime.detect(
            managed_process_owned=(
                service.command is None and _owned(service, pid)
            ),
        )
        return detected.as_dict()

    async def _probe(self, service: Service) -> tuple[bool, str | None]:
        try:
            headers = {}
            if service.id == "stable_diffusion_cpp":
                # The managed server rejects unauthenticated probes with 401.
                key = sdcpp_runtime.api_key_value()
                if key:
                    headers["X-Api-Key"] = key
            async with httpx.AsyncClient(timeout=1.2) as client:
                response = await client.get(
                    service.url + service.health_path, headers=headers
                )
            if response.is_success:
                return True, None
            return False, f"HTTP {response.status_code}"
        except httpx.ConnectError:
            return False, "not accepting connections yet"
        except httpx.TimeoutException:
            return False, "health check timed out"
        except Exception:
            return False, "health check failed"

    def _status_sync(self, service: Service, pid: int | None) -> dict:
        pid = pid if _owned(service, pid) else None
        if pid is None:
            stale = _read_pid(service)
            if stale and not _owned(service, stale):
                for path in (_pid_path(service), _identity_path(service)):
                    with contextlib.suppress(OSError):
                        path.unlink()
        pid_path = _pid_path(service)
        started_at = None
        if pid_path.exists():
            try:
                started_at = pid_path.stat().st_mtime
            except OSError:
                started_at = None
        return {
            "id": service.id,
            "label": service.label,
            "url": service.url,
            "pid": pid,
            "started_at": started_at,
        }

    async def status(self, service_id: str) -> dict:
        service = SERVICES[service_id]
        if (
            service_id == "llm"
            and self.llm_runtime is not None
            and not self.llm_runtime.externally_configured
            and service.command is None
        ):
            try:
                runtime = (
                    await self.llm_runtime.status(integrity_mode="cached")
                ).as_dict()
            except LlmRuntimeError as exc:
                raise StackError(str(exc)) from exc
            ready = (
                runtime.get("state") == "ready"
                and runtime.get("completion_ready") is True
            )
            blocked = runtime.get("state") == "blocked"
            reason = next(iter(runtime.get("reasons") or []), {})
            return {
                "id": "llm",
                "label": service.label,
                "state": (
                    "running"
                    if ready
                    else "error"
                    if blocked
                    else "stopped"
                ),
                "ok": ready,
                "pid": None,
                "url": service.url,
                "uptime_s": None,
                "detail": (
                    reason.get("message")
                    if isinstance(reason, dict)
                    else str(reason)
                ),
                "start_timeout_s": service.start_timeout,
                "runtime": runtime,
            }
        pid = _read_pid(service)
        info = self._status_sync(service, pid)
        ok, detail = await self._probe(service)
        age = time.time() - info["started_at"] if info.get("started_at") else 0
        if ok:
            state = "running"
        elif info["pid"]:
            state = "starting" if age < service.start_timeout else "error"
            detail = detail or "not responding yet"
        else:
            state = "stopped"
        return {
            "id": service.id,
            "label": service.label,
            "state": state,
            "ok": ok,
            "pid": info["pid"],
            "url": service.url,
            "uptime_s": int(age) if ok and info.get("started_at") else None,
            "detail": None if ok else detail,
            "start_timeout_s": service.start_timeout,
        }

    async def all_status(self) -> dict:
        statuses = await asyncio.gather(
            *(self.status(key) for key in SERVICES), return_exceptions=True
        )
        services: dict[str, dict] = {}
        for key, status in zip(SERVICES, statuses, strict=False):
            if isinstance(status, Exception):
                services[key] = {
                    "id": key,
                    "label": SERVICES[key].label,
                    "state": "error",
                    "ok": False,
                    "detail": str(status),
                }
            else:
                services[key] = status
        active_keys = active_service_ids()
        active_services = [
            services[key] for key in active_keys if key in services
        ]
        any_running = any(
            s["state"] in {"running", "starting"} for s in active_services
        )
        states = [s["state"] for s in active_services]
        if all(state == "running" for state in states):
            summary = "ready"
        elif any(state == "starting" for state in states):
            summary = "starting"
        elif any(state == "running" for state in states):
            summary = "partial"
        elif any(state == "error" for state in states):
            summary = "error"
        else:
            summary = "off"
        return {
            "services": services,
            "on": any_running,
            "ready": summary == "ready",
            "summary": summary,
        }

    async def start(self, service_id: str) -> dict:
        if service_id not in SERVICES:
            raise StackError(f"unknown service: {service_id}")
        service = SERVICES[service_id]
        async with self._locks[service_id]:
            self._assert_no_unstopped_startup(service)
            current = await self.status(service_id)
            if current["state"] in {"running", "starting"}:
                return current
            if (
                service_id == "llm"
                and self.llm_runtime is not None
                and not self.llm_runtime.externally_configured
                and service.command is None
            ):
                try:
                    await self.llm_runtime.start()
                except LlmRuntimeError as exc:
                    raise StackError(str(exc)) from exc
                return await self.status(service_id)
            if service_id == "comfy" and service.command is None:
                try:
                    with self.comfy_runtime.launch_reservation():
                        managed_start = await asyncio.to_thread(
                            self.comfy_runtime.start_command,
                            reservation_held=True
                        )
                        if managed_start is not None:
                            command, working_dir = managed_start
                            managed_service = dataclasses.replace(
                                service,
                                command=command,
                                working_dir=working_dir,
                            )
                            return await self._start_service(
                                service_id,
                                managed_service,
                            )
                except comfy_runtime.ComfyRuntimeError as exc:
                    raise StackError(str(exc)) from exc
            if service_id == "stable_diffusion_cpp" and service.command is None:
                managed_service = self._sdcpp_launch_service(service)
                if managed_service is not None:
                    return await self._start_service(service_id, managed_service)
            if not service.command:
                raise StackError(
                    f"{service.label} start command is not configured. "
                    f"Set KIYORA_{service.id.upper()}_COMMAND or start an external service."
                )
            return await self._start_service(service_id, service)

    def _sdcpp_launch_service(self, service: Service) -> Service | None:
        settings = db.all_settings()
        runtime_status = sdcpp_runtime.status(settings=settings)
        ownership = str(runtime_status.get("ownership") or "none")
        if ownership == "adopted" and runtime_status.get("verified") is not True:
            raise StackError(
                "The adopted stable-diffusion.cpp binary has not passed a "
                "confirmed probe for this exact path and hash. Use Check in "
                "Settings → Models before starting it."
            )
        binary: Path | None = None
        if runtime_status.get("verified") is True and runtime_status.get("binary"):
            binary = Path(str(runtime_status["binary"]))
        if binary is None or not binary.is_file():
            return None
        preflight = sdcpp_runtime.model_root_preflight(
            [config.MODELS_DIR],
            extra_sources=[source.path for source in model_sources.list_sources()],
        )
        if not preflight["ok"]:
            detail = "; ".join(
                issue.get("message") or issue.get("code") or "invalid model root"
                for issue in preflight["issues"]
            )
            raise StackError(
                f"stable-diffusion.cpp model root preflight failed: {detail}"
            )
        host, port = sdcpp_runtime.parse_endpoint(service.url)
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise StackError("stable-diffusion.cpp must listen on loopback only.")
        try:
            api_key_file = sdcpp_runtime.ensure_api_key()
        except OSError as exc:
            raise StackError(
                f"Could not prepare the stable-diffusion.cpp API key file: {exc}"
            ) from exc
        command = sdcpp_runtime.launch_command(
            binary,
            preflight["launch_roots"],
            host=host,
            port=port,
            api_key_file=api_key_file,
        )
        return dataclasses.replace(
            service,
            command=tuple(command),
            working_dir=config.SDCPP_WORKDIR,
        )

    async def _start_service(self, service_id: str, service: Service) -> dict:
        if not service.command:
            raise StackError(f"{service.label} start command is not configured.")
        self._assert_no_unstopped_startup(service)
        service.working_dir.mkdir(parents=True, exist_ok=True)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        log_path = STATE_DIR / service.log_name
        with log_path.open("ab") as log_file:
            env = os.environ.copy()
            env.setdefault("PYTHONUNBUFFERED", "1")
            process = subprocess.Popen(
                list(service.command),
                cwd=str(service.working_dir),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
        try:
            identity = _process_identity(process.pid)
            if identity is None:
                raise StackError(
                    f"could not verify the spawned {service.label} process "
                    "identity"
                )
            _pid_path(service).write_text(str(process.pid))
            _identity_path(service).write_text(
                json.dumps(
                    identity,
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
            await asyncio.sleep(0.05)
            exit_code = self._process_poll(process)
            status: dict | None = None
            if exit_code is None:
                status = await self.status(service_id)
                exit_code = self._process_poll(process)
            if exit_code is not None:
                raise StackError(
                    f"{service.label} exited during startup with code "
                    f"{exit_code}"
                )
        except BaseException as exc:
            cleaned = await self._cleanup_spawned_process(process)
            if not cleaned:
                self._record_pending_cleanup(service, process.pid)
                raise StackCleanupError(
                    f"could not stop the failed {service.label} startup "
                    f"process group (pid {process.pid})"
                ) from exc
            self._clear_pending_cleanup(service)
            self._clear_service_records(service)
            raise
        return status

    @staticmethod
    def _process_poll(process: object) -> int | None:
        poll = getattr(process, "poll", None)
        return poll() if callable(poll) else None

    @staticmethod
    def _clear_service_records(service: Service) -> None:
        for path in (_pid_path(service), _identity_path(service)):
            with contextlib.suppress(OSError):
                path.unlink()

    @staticmethod
    def _clear_pending_cleanup(service: Service) -> None:
        path = _pending_cleanup_path(service)
        _PENDING_CLEANUPS.pop(path, None)
        with contextlib.suppress(OSError):
            path.unlink()

    @classmethod
    def _record_pending_cleanup(cls, service: Service, pid: int) -> None:
        path = _pending_cleanup_path(service)
        _PENDING_CLEANUPS[path] = int(pid)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"pid": int(pid)}) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            raise StackCleanupError(
                f"could not stop the failed {service.label} startup process "
                f"group (pid {pid}) and could not record it before a retry: "
                f"{exc}"
            ) from exc

    @classmethod
    def _assert_no_unstopped_startup(cls, service: Service) -> None:
        path = _pending_cleanup_path(service)
        pids: list[int] = []
        pending_pid = _PENDING_CLEANUPS.get(path)
        if pending_pid is not None:
            pids.append(pending_pid)
        if path.exists():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                pid = payload.get("pid") if isinstance(payload, dict) else None
            except (OSError, json.JSONDecodeError):
                pid = None
            if not isinstance(pid, int) or pid <= 0:
                if not pids:
                    raise StackCleanupError(
                        f"cannot start {service.label}: the failed startup cleanup "
                        "could not be verified. Confirm the old process group is gone "
                        f"before removing {path}."
                    )
            elif pid not in pids:
                pids.append(pid)
        if not pids:
            return
        for pid in pids:
            if not cls._group_gone(pid):
                raise StackCleanupError(
                    f"cannot start {service.label}: the process group from a "
                    f"failed startup (pid {pid}) could not be stopped. Stop it "
                    "manually before retrying."
                )
        cls._clear_pending_cleanup(service)
        cls._clear_service_records(service)

    @staticmethod
    def _group_gone(pid: int) -> bool:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    @staticmethod
    def _signal_spawned_group(pid: int, sig: int) -> None:
        # Spawned commands lead their own session (start_new_session=True).
        # Signal the group so wrapper children cannot survive a failed launch
        # and collide with a retry as unmanaged duplicates.
        with contextlib.suppress(OSError):
            os.killpg(pid, sig)

    @classmethod
    async def _cleanup_spawned_process(
        cls,
        process: subprocess.Popen,
    ) -> bool:
        cls._signal_spawned_group(process.pid, signal.SIGTERM)
        if await cls._wait_spawned_group_exit(process, timeout=2.0):
            return True
        cls._signal_spawned_group(process.pid, signal.SIGKILL)
        return await cls._wait_spawned_group_exit(process, timeout=2.0)

    @classmethod
    async def _wait_spawned_group_exit(
        cls,
        process: subprocess.Popen,
        *,
        timeout: float,
    ) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            if cls._spawned_group_gone(process):
                return True
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)

    @classmethod
    def _spawned_group_gone(cls, process: object) -> bool:
        if (
            callable(getattr(process, "poll", None))
            and cls._process_poll(process) is None
        ):
            return False
        return cls._group_gone(process.pid)

    async def start_all(self) -> dict:
        keys = active_service_ids()
        results = await asyncio.gather(
            *(self.start(key) for key in keys), return_exceptions=True
        )
        for result in results:
            if isinstance(result, Exception):
                raise result
        return await self.all_status()

    @staticmethod
    def _signal(pid: int, sig: int) -> None:
        # Only signal the process group when the service is its own group
        # leader (services we spawned with start_new_session). External
        # instances may share a terminal group; never take that whole group
        # down with them.
        try:
            is_leader = os.getpgid(pid) == pid
        except OSError:
            is_leader = False
        try:
            if is_leader:
                os.killpg(pid, sig)
            else:
                os.kill(pid, sig)
        except (OSError, ProcessLookupError):
            pass

    async def _terminate(self, service: Service, pid: int) -> None:
        if not _owned(service, pid):
            raise StackError(
                f"refusing to stop unverifiable {service.label} PID {pid}"
            )
        self._signal(pid, signal.SIGTERM)
        for _ in range(50):
            if not _alive(pid):
                return
            await asyncio.sleep(0.2)
        if not _owned(service, pid):
            raise StackError(
                f"refusing to escalate changed {service.label} PID {pid}"
            )
        self._signal(pid, signal.SIGKILL)
        for _ in range(25):
            if not _alive(pid):
                return
            await asyncio.sleep(0.2)
        raise StackError(f"{service.label} PID {pid} did not stop after SIGKILL")

    async def stop(self, service_id: str) -> dict:
        if service_id not in SERVICES:
            raise StackError(f"unknown service: {service_id}")
        service = SERVICES[service_id]
        async with self._locks[service_id]:
            if (
                service_id == "llm"
                and self.llm_runtime is not None
                and not self.llm_runtime.externally_configured
                and service.command is None
            ):
                try:
                    stopped = await self.llm_runtime.stop()
                except LlmRuntimeError as exc:
                    raise StackError(str(exc)) from exc
                result = await self.status(service_id)
                return {
                    **result,
                    "managed_stopped": bool(
                        stopped.get("managed_stopped")
                    ),
                }
            pids = []
            pid = _read_pid(service)
            if pid and _owned(service, pid):
                pids.append(pid)
            for item in pids:
                await self._terminate(service, item)
            managed_stopped = bool(pids) and not any(_alive(pid) for pid in pids)
            with contextlib.suppress(OSError):
                _pid_path(service).unlink()
            with contextlib.suppress(OSError):
                _identity_path(service).unlink()
            result = await self.status(service_id)
            return {**result, "managed_stopped": managed_stopped}

    async def stop_all(self) -> dict:
        keys = ["comfy", "llm"]
        if active_local_engine() == engine_setup.STABLE_DIFFUSION_CPP or _read_pid(
            SERVICES["stable_diffusion_cpp"]
        ):
            keys.append("stable_diffusion_cpp")
        await asyncio.gather(*(self.stop(key) for key in keys), return_exceptions=True)
        return await self.all_status()

    async def restart_all(self) -> dict:
        await self.stop_all()
        return await self.start_all()

    async def _free_sdcpp_memory(self, *, include_llm: bool = False) -> dict:
        from .engines.stable_diffusion_cpp import StableDiffusionCppClient

        service = SERVICES["stable_diffusion_cpp"]
        client = StableDiffusionCppClient(service.url)
        try:
            result = await client.free_memory()
        finally:
            await client.close()
        llm_stopped = False
        if include_llm:
            stopped = await self.stop("llm")
            llm_stopped = bool(stopped.get("managed_stopped"))
        return {
            "ok": bool(result.get("ok", True)),
            "unloaded": bool(result.get("released")),
            "llm_stopped": llm_stopped,
            "engine": engine_setup.STABLE_DIFFUSION_CPP,
            "engine_result": result,
            "reason": result.get("reason"),
            "message": result.get("message"),
        }

    async def free_memory(self, *, include_llm: bool = False) -> dict:
        """Unload ComfyUI's cached models and empty its CUDA cache.

        ComfyUI pins the models used by the last job in VRAM and system RAM.
        On an 8 GB card that is often 2 GB of VRAM and 8-12 GB of RAM sitting
        idle, which is exactly what the next run needs. The request is applied
        by ComfyUI's worker loop, so wait briefly for VRAM to come back.
        """
        service = SERVICES["comfy"]
        pid = _read_pid(service)
        comfy_pid = pid if _owned(service, pid) else None
        active_engine = active_local_engine()
        if active_engine == engine_setup.STABLE_DIFFUSION_CPP:
            return await self._free_sdcpp_memory(include_llm=include_llm)

        before = sysmon.snapshot(ttl=0)
        free_before = await _comfy_vram_free_mb(service.url)
        rss_before = _rss_mb(comfy_pid)
        try:
            await _post_comfy_free(service.url)
        except Exception as exc:
            raise StackError(
                f"ComfyUI did not accept the unload request ({service.url}): {exc}"
            ) from exc

        # Unloading is queued on ComfyUI's prompt worker, not done inline.
        free_after = free_before
        for _ in range(8):
            await asyncio.sleep(0.4)
            free_after = await _comfy_vram_free_mb(service.url)
            if free_before is None or free_after is None:
                break
            if free_after - free_before >= 128:
                break

        llm_stopped = False
        if include_llm:
            result = await self.stop("llm")
            llm_stopped = bool(result.get("managed_stopped"))

        after = sysmon.snapshot(ttl=0)
        vram_before = (before.get("gpu") or {}).get("vram_used_mb")
        vram_after = (after.get("gpu") or {}).get("vram_used_mb")
        ram_before = (before.get("ram") or {}).get("available_mb")
        ram_after = (after.get("ram") or {}).get("available_mb")
        vram_freed = (
            free_after - free_before
            if free_before is not None and free_after is not None
            else None
        )
        return {
            "ok": True,
            "unloaded": True,
            "llm_stopped": llm_stopped,
            "vram_free_before_mb": free_before,
            "vram_free_after_mb": free_after,
            "vram_freed_mb": vram_freed,
            "vram_used_before_mb": vram_before,
            "vram_used_after_mb": vram_after,
            "ram_available_before_mb": ram_before,
            "ram_available_after_mb": ram_after,
            "ram_freed_mb": (
                ram_after - ram_before
                if ram_before is not None and ram_after is not None
                else None
            ),
            "comfy_rss_before_mb": rss_before,
            "comfy_rss_after_mb": _rss_mb(comfy_pid),
        }
