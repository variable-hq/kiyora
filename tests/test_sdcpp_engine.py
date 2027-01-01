from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import stat
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import httpx
import pytest
from fastapi.testclient import TestClient

from app import config, db, engine_discovery, engine_setup, hardware
from app.engines import stable_diffusion_cpp as sdcpp
from app.engines import stable_diffusion_cpp_runtime as runtime
from app.model_catalog import load_catalog
from app.workflows import ProfileRegistry, engine_context


def _disk() -> dict:
    return {
        "destination_free_bytes": 20_000_000_000,
        "destination_writable": True,
        "staging_free_bytes": 20_000_000_000,
        "staging_writable": True,
    }


def _linux_facts(ram: int, *, cuda: str = "compatible", vulkan: str = "missing") -> dict:
    return {
        "os": "linux",
        "os_version": None,
        "arch": "x86_64",
        "ram_total_mib": ram,
        "wsl": True,
        "runtime": {
            "cuda": {"state": cuda},
            "vulkan": {"state": vulkan},
            "cpu": {"state": "compatible"},
        },
        "disk": _disk(),
    }


def _mac_facts(version: str, unified: int) -> dict:
    return {
        "os": "macos",
        "os_version": version,
        "arch": "arm64",
        "ram_total_mib": unified,
        "unified_memory_total_mib": unified,
        "runtime": {
            "mps": {"state": "unknown"},
            "metal": {"state": "unknown"},
            "cuda": {"state": "missing"},
            "cpu": {"state": "compatible"},
        },
        "disk": _disk(),
    }


def test_engine_selection_boundaries_and_warnings():
    catalog = load_catalog()
    cases = [
        (_linux_facts(7792), engine_setup.STABLE_DIFFUSION_CPP),
        (_linux_facts(7680), engine_setup.STABLE_DIFFUSION_CPP),
        (_mac_facts("26.1", 8 * 1024), engine_setup.STABLE_DIFFUSION_CPP),
        (_mac_facts("26.1", 16 * 1024), engine_setup.COMFYUI),
        (_mac_facts("26.1", 32 * 1024), engine_setup.COMFYUI),
    ]
    for facts, expected in cases:
        plan = engine_setup.evaluate_engines(facts, catalog=catalog)
        assert plan["suggested"] == expected, facts
        assert plan["no_default_warning"] is None

    low = engine_setup.evaluate_engines(_linux_facts(7679), catalog=catalog)
    assert low["suggested"] is None
    assert low["no_default_warning"] == engine_setup.NO_DEFAULT_WARNING
    assert low["engines"]["stable_diffusion_cpp"]["qualified"] is False
    assert low["engines"]["comfyui"]["qualified"] is False

    old_mac = engine_setup.evaluate_engines(
        _mac_facts("14.6", 8 * 1024), catalog=catalog
    )
    assert old_mac["suggested"] is None
    assert old_mac["no_default_warning"]
    assert old_mac["engines"]["stable_diffusion_cpp"]["selectable"] is False
    assert old_mac["engines"]["comfyui"]["requires_override"] is True

    unknown = engine_setup.evaluate_engines({}, catalog=catalog)
    assert unknown["suggested"] is None
    assert unknown["warning"] == engine_setup.NO_DEFAULT_WARNING
    assert unknown["detection_reliable"] is False
    for engine_id in engine_setup.ENGINE_IDS:
        assert unknown["engines"][engine_id]["verdict"] == "unknown"
        assert unknown["engines"][engine_id]["qualified"] is False
        assert engine_setup.ENGINE_TOOLTIPS[engine_id]
        assert engine_setup.requirements_table(
            engine_id, _linux_facts(8192)
        )["rows"]

    wsl = engine_setup.evaluate_engines(_linux_facts(7792), catalog=catalog)
    assert wsl["engines"]["stable_diffusion_cpp"]["selected_backend"] == "cpu"
    assert "cuda_requires_adopted_build" in {
        reason["code"] for reason in wsl["engines"]["stable_diffusion_cpp"]["reasons"]
    }


def test_hardware_marks_software_vulkan_as_cpu(monkeypatch):
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/vulkaninfo")

    llvmpipe = SimpleNamespace(
        returncode=0,
        stdout="Vulkan Instance Version: 1.3.0\ndevices:\ndeviceName = llvmpipe (LLVM)\n",
        stderr="",
    )
    monkeypatch.setattr(hardware.subprocess, "run", lambda *a, **k: llvmpipe)
    assert hardware._vulkan_runtime()["state"] == "cpu_only"

    gpu = SimpleNamespace(
        returncode=0,
        stdout=(
            "Vulkan Instance Version: 1.3.0\ndevices:\n"
            "deviceName = NVIDIA GeForce RTX 4060\n"
            "physical_device_type_discrete_gpu\n"
        ),
        stderr="",
    )
    monkeypatch.setattr(hardware.subprocess, "run", lambda *a, **k: gpu)
    assert hardware._vulkan_runtime()["state"] == "compatible"

    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    assert hardware._is_wsl() is True


def _asset(tmp_path: Path, payload: bytes) -> runtime.PinnedAsset:
    return runtime.PinnedAsset(
        id="linux-x86_64-cpu",
        platform="linux",
        arch="x86_64",
        backend="cpu",
        filename="sd.zip",
        url="https://example.invalid/sd.zip",
        sha256=hashlib.sha256(payload).hexdigest(),
        size_bytes=len(payload),
    )


def _archive(path: Path, files: dict[str, bytes], *, symlink: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFREG | 0o755) << 16
            bundle.writestr(info, data)
        if symlink:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(info, "../outside")
    return path


def test_runtime_archive_safety_install_and_asset_selection(tmp_path):
    payload = b"fake-sd-server-binary"
    archive = _archive(tmp_path / "sd.zip", {"sd-server": payload})
    asset = _asset(tmp_path, archive.read_bytes())

    with pytest.raises(runtime.RuntimeError_) as exc:
        runtime.verify_archive(archive, runtime.PinnedAsset(**{**asset.__dict__, "sha256": "0" * 64}))
    assert exc.value.code == "ARCHIVE_CHECKSUM_MISMATCH"

    installed = runtime.install_from_archive(archive, asset, root=tmp_path / "runtime")
    binary = Path(installed["binary"])
    assert binary.is_file()
    assert binary.stat().st_mode & stat.S_IXUSR
    assert (tmp_path / "runtime" / "current.json").is_file()
    assert runtime.installed_runtime(tmp_path / "runtime")["verified"] is True

    bad = _archive(tmp_path / "bad.zip", {"../evil": b"x"})
    with pytest.raises(runtime.RuntimeError_) as exc:
        runtime.extract_archive(bad, tmp_path / "out")
    assert exc.value.code == "ARCHIVE_UNSAFE_PATH"
    assert not (tmp_path / "evil").exists()

    link = _archive(tmp_path / "link.zip", {"sd-server": b"x"}, symlink="link")
    with pytest.raises(runtime.RuntimeError_) as exc:
        runtime.extract_archive(link, tmp_path / "out2")
    assert exc.value.code == "ARCHIVE_SYMLINK_REJECTED"

    dl_payload = b"downloaded"
    dl_asset = runtime.PinnedAsset(
        id="linux-x86_64-vulkan",
        platform="linux",
        arch="x86_64",
        backend="vulkan",
        filename="dl.zip",
        url="https://example.invalid/dl.zip",
        sha256=hashlib.sha256(dl_payload).hexdigest(),
        size_bytes=len(dl_payload),
    )
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=dl_payload)
    target = runtime.download_asset(
        dl_asset,
        destination=tmp_path / "downloads" / "dl.zip",
        transport=httpx.MockTransport(handler),
    )
    assert target.read_bytes() == dl_payload

    mac_old, mac_old_sel = runtime.asset_for_host(_mac_facts("14.0", 8192))
    assert mac_old is not None and mac_old_sel["ok"] is False
    mac_new, mac_new_sel = runtime.asset_for_host(_mac_facts("26.1", 8192))
    assert mac_new.id == "macos-arm64-metal" and mac_new_sel["ok"] is True
    wsl_asset, wsl_sel = runtime.asset_for_host(
        _linux_facts(7792, vulkan="compatible")
    )
    assert wsl_asset.id == "linux-x86_64-cpu" and wsl_sel["backend"] == "cpu"
    cpu_asset, _ = runtime.asset_for_host(_linux_facts(7792, vulkan="cpu_only"))
    assert cpu_asset.id == "linux-x86_64-cpu"
    vk_asset, _ = runtime.asset_for_host(_linux_facts(7792, vulkan="compatible") | {"wsl": False})
    assert vk_asset.id == "linux-x86_64-vulkan"

    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (models / "loras").symlink_to(outside, target_is_directory=True)
    bad_preflight = runtime.model_root_preflight([models])
    assert bad_preflight["ok"] is False
    assert bad_preflight["issues"][0]["code"] == "symlink_outside_source"
    good = runtime.model_root_preflight([models], extra_sources=[outside])
    assert good["ok"] is True

    command = runtime.launch_command(
        "/bin/true", [models], port=8368, api_key_file="/tmp/key", weight_ttl_seconds=60
    )
    assert command[:5] == [
        "/bin/true", "--listen-ip", "127.0.0.1", "--listen-port", "8368"
    ]
    assert "--api-key-file" in command and "--model-dir" in command
    with pytest.raises(runtime.RuntimeError_):
        runtime.launch_command("/bin/true", [models], host="0.0.0.0")


def test_native_client_contract_request_mapping_and_media(tmp_path):
    with pytest.raises(sdcpp.EngineContractError):
        sdcpp.validate_capabilities({})
    valid = {
        "supported_modes": ["img_gen", "vid_gen"],
        "defaults_by_mode": {"img_gen": {}, "vid_gen": {}},
        "features_by_mode": {"img_gen": [], "vid_gen": []},
        "samplers": ["euler"],
        "schedulers": ["discrete"],
    }
    assert sdcpp.validate_capabilities(valid)["supported_modes"] == ["img_gen", "vid_gen"]

    calls = []
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, request.headers.get("x-api-key"), request.content))
        if request.url.path == "/sdcpp/v1/capabilities":
            return httpx.Response(200, json=valid)
        if request.url.path == "/sdcpp/v1/img_gen":
            return httpx.Response(202, json={"id": "job-1", "status": "queued"})
        if request.url.path == "/sdcpp/v1/jobs/job-1":
            return httpx.Response(200, json={
                "id": "job-1", "status": "completed", "kind": "img_gen",
                "started": 10, "completed": 25,
                "result": {"images": [{"b64_json": base64.b64encode(png).decode()}], "output_format": "png"},
            })
        if request.url.path == "/sdcpp/v1/jobs/job-1/cancel":
            return httpx.Response(200, json={"id": "job-1", "status": "cancelled"})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    async def run_client():
        client = sdcpp.StableDiffusionCppClient(
            "http://127.0.0.1:8368",
            api_key="secret",
            transport=httpx.MockTransport(handler),
        )
        try:
            caps = await client.capabilities()
            assert caps["supported_modes"] == ["img_gen", "vid_gen"]
            submitted = await client.submit({"prompt": "x"}, "img_gen")
            assert submitted["id"] == "job-1"
            status = await client.wait("job-1", poll_interval=0.01)
            assert status["status"] == "completed"
            await client.cancel("job-1")
        finally:
            await client.close()
    asyncio.run(run_client())
    assert calls[0][2] == "secret"
    assert calls[1][:2] == ("POST", "/sdcpp/v1/img_gen")
    assert json.loads(calls[1][3])["prompt"] == "x"

    files, metadata = sdcpp.decode_media_result(
        {
            "status": "completed",
            "kind": "img_gen",
            "started": 10,
            "completed": 25,
            "result": {
                "images": [{"b64_json": base64.b64encode(png).decode()}],
                "output_format": "png",
            },
        },
        tmp_path / "decoded",
    )
    assert files[0].read_bytes() == png
    assert metadata["server_duration_ms"] == 15
    with pytest.raises(sdcpp.EngineContractError):
        sdcpp.decode_media_result({"status": "completed", "kind": "img_gen", "result": {"images": []}}, tmp_path / "x")

    profile = SimpleNamespace(
        id="demo",
        kind="image",
        defaults={"checkpoint": "checkpoints/model.gguf", "steps": 4, "seed": -1},
        lora_base={"node": "1"},
        public_fields=lambda: [
            {"key": "checkpoint", "type": "text"},
            {"key": "steps", "type": "int", "min": 1, "max": 100},
            {"key": "seed", "type": "int", "min": -1, "max": 2**63 - 1},
        ],
        input_kind=lambda: "image",
    )
    sidecar = {
        "mode": "img_gen",
        "recipe": "sdxl-checkpoint",
        "model_fields": {"checkpoint": "model"},
        "defaults": {"sample_params": {"scheduler": "discrete"}},
        "params": {"steps": "sample_params.sample_steps"},
        "input": {"field": "init_image", "kind": "image", "required": True, "max": 1},
        "supports_loras": True,
    }
    kind, payload = sdcpp.build_sdcpp_request(
        profile,
        sidecar,
        job_id="j1",
        prompt="cat",
        negative="dog",
        params={
            "steps": 5,
            "loras": [{"id": "l1", "file": "l1.safetensors", "weight": 0.7}],
        },
        input_data_urls=["data:image/png;base64,AAAA"],
    )
    assert kind == "img_gen"
    assert payload["model"]["models"]["model"] == "checkpoints/model.gguf"
    assert payload["sample_params"]["sample_steps"] == 5
    assert payload["init_image"] == "data:image/png;base64,AAAA"
    assert payload["lora"] == [{"path": "l1.safetensors", "multiplier": 0.7}]
    assert isinstance(payload["seed"], int)
    with pytest.raises(sdcpp.EngineError) as exc:
        sdcpp.build_sdcpp_request(
            profile, sidecar, job_id="j1", prompt="cat", negative="", params={}, input_data_urls=[]
        )
    assert exc.value.code == "missing_input"

    files_root = tmp_path / "models"
    (files_root / "checkpoints").mkdir(parents=True)
    approved = sdcpp.evidence_from_model_files(
        {"files": [{"path": "/x", "root": "opaque-root", "category": "checkpoints"}]},
        endpoint="http://127.0.0.1:8368",
        approved_roots=[files_root],
    )
    assert approved.state == "unsupported"
    ok_evidence = sdcpp.evidence_from_model_files(
        {"files": [{"path": str(files_root / "checkpoints" / "m.gguf"), "root": str(files_root)}]},
        endpoint="http://127.0.0.1:8368",
        approved_roots=[files_root],
    )
    assert ok_evidence.state == "ok"
    assert ok_evidence.folders["checkpoints"] == (str((files_root / "checkpoints").resolve()),)


def test_discovery_and_probe_safety_plus_api_rules(temp_db_for_api, tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    marker = tmp_path / "executed"
    script = bindir / "sd-server"
    script.write_text(
        "#!/bin/sh\n"
        f"echo executed >> {marker}\n"
        "if [ \"$1\" = '--version' ]; then echo 'stable-diffusion.cpp test'; exit 0; fi\n"
        "exit 1\n",
        encoding="utf-8",
    )
    script.chmod(0o755)

    found = engine_discovery.discover_stable_diffusion_cpp(
        path_env=str(bindir),
        home=tmp_path / "home",
        fixed_roots=(),
    )
    assert found["executed"] is False
    assert [item["binary"] for item in found["candidates"]] == [str(script.resolve())]
    assert not marker.exists()

    validated = engine_discovery.validate_manual_path(
        engine_setup.STABLE_DIFFUSION_CPP, str(script)
    )
    assert validated["requires_check"] is True
    assert validated["executed"] is False
    assert not marker.exists()

    with pytest.raises(engine_discovery.DiscoveryError) as exc:
        engine_discovery.probe_engine(
            engine_setup.STABLE_DIFFUSION_CPP, str(script), confirmed=False
        )
    assert exc.value.code == "CONFIRMATION_REQUIRED"
    assert not marker.exists()

    result = engine_discovery.probe_engine(
        engine_setup.STABLE_DIFFUSION_CPP,
        str(script),
        confirmed=True,
        probe_server=False,
    )
    assert result["ok"] is True
    assert "stable-diffusion.cpp test" in result["version"]
    assert result["ran_binary"] is True
    assert marker.exists()

    with pytest.raises(engine_discovery.DiscoveryError) as exc:
        engine_discovery.validate_manual_path(
            engine_setup.STABLE_DIFFUSION_CPP,
            "/mnt/c/models/sd-server",
        )
    assert exc.value.code == "SLOW_MOUNT_CONFIRM_REQUIRED"

    monkeypatch.setattr(runtime, "is_slow_path", lambda value: True)
    slow_ok = engine_discovery.validate_manual_path(
        engine_setup.STABLE_DIFFUSION_CPP,
        str(script),
        slow_mount_confirmed=True,
    )
    assert slow_ok["ok"] is True

    import app.main as main
    from app import actions, agent_tools

    monkeypatch.setattr(
        main.hardware,
        "probe_hardware",
        lambda **kwargs: _linux_facts(7792),
    )
    monkeypatch.setattr(
        engine_discovery,
        "discover_engines",
        lambda: {"automatic": True, "executed": False, "engines": {}},
    )
    async def empty_stack():
        return {
            "services": {
                "comfy": {"id": "comfy", "state": "stopped"},
                "llm": {"id": "llm", "state": "stopped"},
                "stable_diffusion_cpp": {"id": "stable_diffusion_cpp", "state": "stopped"},
            },
            "on": False,
            "ready": False,
            "summary": "off",
        }
    monkeypatch.setattr(main.stack_manager, "all_status", empty_stack)
    monkeypatch.setattr(
        main.sdcpp_runtime,
        "status",
        lambda *a, **k: {"ownership": "none", "state": "blocked", "reasons": []},
    )
    monkeypatch.setattr(
        engine_discovery,
        "probe_engine",
        lambda *a, **k: {"ok": True, "engine": "stable_diffusion_cpp", "path": args_path, "contract_compatible": True},
    )
    args_path = str(script)

    with TestClient(main.app) as client:
        listed = client.get("/api/engines")
        assert listed.status_code == 200
        body = listed.json()
        assert body["suggested"] == engine_setup.STABLE_DIFFUSION_CPP
        assert set(body["engines"]) == set(engine_setup.ENGINE_IDS)

        rejected = client.post(
            "/api/engines/probe",
            json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": False},
        )
        assert rejected.status_code == 409
        for value in ("true", "false", 1, None):
            bad = client.post(
                "/api/engines/probe",
                json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": value},
            )
            assert bad.status_code == 409, value

        cross = client.post(
            "/api/engines/probe",
            headers={"Origin": "https://evil.example"},
            json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": True},
        )
        assert cross.status_code == 403
        assert cross.json()["detail"]["code"] == "CROSS_ORIGIN_REJECTED"
        assert client.post(
            "/api/engines/probe",
            headers={"Referer": "http://evil.example/page"},
            json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": True},
        ).status_code == 403

        monkeypatch.setattr(config, "HOST", "0.0.0.0")
        monkeypatch.setattr(config, "UI_TOKEN", "")
        refused = client.post(
            "/api/engines/probe",
            json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": True},
        )
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "ENGINE_PROBE_REQUIRES_TOKEN"

        monkeypatch.setattr(config, "UI_TOKEN", "token")
        ok = client.post(
            "/api/engines/probe",
            headers={"X-Api-Token": "token"},
            json={"engine": "stable_diffusion_cpp", "path": args_path, "confirmed": True},
        )
        assert ok.status_code == 200
        assert ok.json()["ok"] is True

    tool_names = {tool.name for tool in agent_tools.tools(agent_tools.Settings(url=""))}
    kira_tools = {tool.name for tool in agent_tools.tools(agent_tools.Settings(url=""), kira=True)}
    assert not any("probe_engine" in name or "/api/engines/probe" in name for name in tool_names | kira_tools)
    assert "probe" not in actions.TOOL_OPS


def test_jobs_engine_column_and_profile_engine_gating(temp_db_for_api, tmp_path, monkeypatch):
    job = db.create_job({
        "id": "j-default-engine",
        "profile": "sdxl_fast",
        "prompt": "x",
        "params": {},
    })
    assert job["engine"] == "comfyui"
    db.update_job("j-default-engine", engine="stable_diffusion_cpp")
    assert db.get_job("j-default-engine")["engine"] == "stable_diffusion_cpp"

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    (tmp_path / "models").mkdir()
    registry = ProfileRegistry()
    registry.reload()
    assert set(registry.get("sdxl_fast", check_models=False).supported_engines()) == {
        "comfyui",
        "stable_diffusion_cpp",
    }
    assert registry.profiles["sdxl_inpaint"].supported_engines() == ["comfyui"]
    assert registry.get("upscale", check_models=False).supported_engines() == ["comfyui"]
    assert "stable_diffusion_cpp" in registry.get("remove_bg", check_models=False).supported_engines()

    with engine_context("stable_diffusion_cpp"):
        public = registry.get("sdxl_fast", check_models=False).public()
    assert public["engine"] == "stable_diffusion_cpp"
    assert public["supported"] is True
    assert "comfyui" in public["engines"]
    assert "stable_diffusion_cpp" in public["engines"]
    assert public["missing_models"]
    assert public["engine_availability"]["stable_diffusion_cpp"]["requires_models"]

    with engine_context("comfyui"):
        missing = registry.get("sdxl_fast", check_models=False).missing_models()
    assert "checkpoints/sd_xl_base_1.0.safetensors" in missing


@pytest.mark.asyncio
async def test_sdcpp_job_lifecycle_uses_native_adapter_and_saves_media(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager

    calls = []

    class FakeAdapterClient:
        async def capabilities(self, timeout=None):
            return {
                "supported_modes": ["img_gen", "vid_gen"],
                "defaults_by_mode": {},
                "features_by_mode": {},
            }

        async def submit(self, payload, kind):
            calls.append(("submit", kind, payload))
            return {"id": "engine-job-1", "status": "queued"}

        async def wait(self, job_id, *, on_progress=None, cancelled=None, **kwargs):
            if on_progress:
                on_progress({
                    "status": "running",
                    "progress": {"stage": "sampling", "completed": 2, "total": 4},
                })
            return {
                "id": job_id,
                "status": "completed",
                "kind": "img_gen",
                "started": 100,
                "completed": 250,
                "result": {
                    "images": [{"b64_json": base64.b64encode(b"png-data").decode()}],
                    "output_format": "png",
                },
            }

        async def cancel(self, job_id, **kwargs):
            calls.append(("cancel", job_id))

        async def close(self):
            calls.append(("close",))

    class FakeAdapter:
        id = "stable_diffusion_cpp"
        label = "stable-diffusion.cpp"

        def __init__(self):
            self._client = FakeAdapterClient()

        def client(self):
            return self._client

    class Backend:
        id = "local"
        url = "http://local"
        token = ""
        tier = "local"
        check_models = False
        enabled = True
        rating = "public"
        origin = "core"
        hourly_usd = 0.0
        is_local = True

        def client(self):
            return None

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            if backend_id not in {None, "local"}:
                raise KeyError(backend_id)
            return Backend()

    monkeypatch.setattr("app.jobs.StableDiffusionCppAdapter", FakeAdapter)

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    checkpoints = tmp_path / "models" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "sdxl_lightning_4step.q4_0.gguf").write_bytes(b"gguf")
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None)
    job = temp_db_for_api.create_job({
        "id": "sdcpp-job-1",
        "profile": "sdxl_fast",
        "prompt": "a quiet room",
        "params": {},
        "backend": "local",
        "engine": "stable_diffusion_cpp",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db_for_api.now_iso(),
    })

    await worker._run(job)

    saved = temp_db_for_api.get_job("sdcpp-job-1")
    assert saved["status"] == "succeeded", saved.get("error")
    assert saved["engine"] == "stable_diffusion_cpp"
    assert saved["metrics"]["engine"] == "stable_diffusion_cpp"
    assert saved["outputs"] and (config.OUTPUT_DIR / saved["outputs"][0]).read_bytes() == b"png-data"
    submit_kind, payload = calls[0][1], calls[0][2]
    assert submit_kind == "img_gen"
    assert payload["prompt"] == "a quiet room"
    assert payload["model"]["models"]["model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )
    assert payload["lora"] == []
    assert saved["metrics"]["engine_model"] == "checkpoints/sdxl_lightning_4step.q4_0.gguf"


def _sdcpp_area_source(temp_db_for_api, upload_id, size=(64, 48)):
    from PIL import Image

    path = config.INPUT_DIR / f"{upload_id}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (20, 90, 160)).save(path)
    return temp_db_for_api.create_upload({
        "id": upload_id,
        "original_name": "source.png",
        "stored_name": path.name,
        "path": str(path),
        "mime": "image/png",
        "size": path.stat().st_size,
        "kind": "image",
        "created_at": temp_db_for_api.now_iso(),
    })


async def _sdcpp_write_area(
    temp_db_for_api,
    monkeypatch,
    job_id,
    record,
    region,
    points=None,
):
    import io

    from PIL import Image

    from app import region_edit
    from app.jobs import JobManager

    prepared = region_edit.prepare(record["path"], region)
    plan = {"source_upload_id": record["id"], **prepared.plan}
    if points is not None:
        plan["region"] = {**region, "shape": "lasso", "points": points}
    temp_db_for_api.create_job({
        "id": job_id,
        "profile": "flux3_edit",
        "prompt": "x",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "backend": "local",
        "mode": "local",
        "params": {"region_edit": plan},
    })
    generated = io.BytesIO()
    Image.new("RGB", tuple(plan["crop_size"]), (250, 10, 10)).save(generated, "PNG")
    payload = generated.getvalue()

    def fake_decode(completed_job, directory):
        path = Path(directory) / "gen.png"
        path.write_bytes(payload)
        return [path], {}

    monkeypatch.setattr("app.jobs.decode_media_result", fake_decode)
    worker = JobManager(None, None, None)
    return await worker._write_sdcpp_outputs(job_id, {"status": "completed"})


@pytest.mark.asyncio
async def test_sdcpp_writer_composites_area_edit(temp_db_for_api, monkeypatch):
    from PIL import Image

    record = _sdcpp_area_source(temp_db_for_api, "sdcpp-area-src")
    outputs = await _sdcpp_write_area(
        temp_db_for_api,
        monkeypatch,
        "sdcpp-area-write",
        record,
        {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
    )
    assert outputs[0].endswith(".png")
    with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
        assert out.size == (64, 48)
        assert out.getpixel((2, 2)) == (20, 90, 160)
        assert out.getpixel((32, 24)) == (250, 10, 10)


@pytest.mark.asyncio
async def test_sdcpp_writer_composites_lasso_area_edit(temp_db_for_api, monkeypatch):
    from PIL import Image

    record = _sdcpp_area_source(temp_db_for_api, "sdcpp-lasso-src")
    outputs = await _sdcpp_write_area(
        temp_db_for_api,
        monkeypatch,
        "sdcpp-lasso-write",
        record,
        {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
        points=[[0.25, 0.25], [0.75, 0.25], [0.25, 0.75]],
    )
    assert outputs[0].endswith(".png")
    with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
        assert out.size == (64, 48)
        assert out.getpixel((40, 30)) == (20, 90, 160)
        assert out.getpixel((22, 18)) == (250, 10, 10)


@pytest.mark.asyncio
async def test_sdcpp_writer_area_edit_missing_source_fails_job(
    temp_db_for_api,
    monkeypatch,
):
    from app.comfy import ComfyError

    record = _sdcpp_area_source(temp_db_for_api, "sdcpp-area-gone")
    with temp_db_for_api.connect() as conn:
        conn.execute("DELETE FROM uploads WHERE id = ?", (record["id"],))
    with pytest.raises(ComfyError, match="Area edit source upload disappeared"):
        await _sdcpp_write_area(
            temp_db_for_api,
            monkeypatch,
            "sdcpp-area-missing",
            record,
            {"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5},
        )


def test_sdcpp_starter_gguf_variant_enables_profile_and_request(tmp_path, monkeypatch):
    catalog = load_catalog()
    found = catalog.variant("starter-image-sdxl-4step-sdcpp")
    assert found is not None
    _bundle, variant = found
    assert "sdxl_fast" in variant.profiles
    destinations = [artifact.destination for artifact in variant.artifacts]
    assert destinations == ["checkpoints/sdxl_lightning_4step.q4_0.gguf"]

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    for destination in destinations:
        path = tmp_path / "models" / destination
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"gguf")
    registry = ProfileRegistry()
    registry.reload()
    with engine_context(engine_setup.STABLE_DIFFUSION_CPP):
        profile = registry.get("sdxl_fast")
        assert profile.available() is True
        public = profile.public()
        assert public["experimental"] is True
        assert public["qualification"]["status"] == "experimental"
        assert (
            public["engine_availability"]["stable_diffusion_cpp"]["selected_option"]
            == "sdxl-lightning-gguf"
        )
        kind, payload = sdcpp.request_for_job(
            profile,
            {"id": "starter-job", "prompt": "a quiet harbour", "negative": "", "params": {}},
        )
    assert kind == "img_gen"
    assert payload["model"]["models"]["model"] == "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    assert payload["lora"] == []


def test_shipped_sdcpp_requests_never_send_img_cfg(tmp_path, monkeypatch):
    # The pinned engine rejects img_cfg unless the model is inpaint/edit capable.
    root = Path(__file__).resolve().parents[1] / "workflows"
    checked = []
    for sidecar_path in sorted(root.glob("*/stable_diffusion_cpp.json")):
        profile_id = sidecar_path.parent.name
        sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
        for index, option in enumerate(sidecar.get("model_options") or [sidecar]):
            models = tmp_path / profile_id / str(index)
            for requirement in option["requires_models"]:
                (models / requirement).parent.mkdir(parents=True, exist_ok=True)
                (models / requirement).write_bytes(b"x")
            monkeypatch.setattr(config, "MODELS_DIR", models)
            registry = ProfileRegistry()
            registry.reload()
            with engine_context(engine_setup.STABLE_DIFFUSION_CPP):
                _kind, payload = sdcpp.request_for_job(
                    registry.get(profile_id),
                    {"id": "j", "prompt": "a harbour", "negative": "", "params": {}},
                    ["data:image/png;base64,AAAA"],
                )
            assert "img_cfg" not in payload["sample_params"]["guidance"], (
                profile_id,
                option.get("id"),
            )
            checked.append(profile_id)
    assert checked.count("sdxl_fast") == 2
    assert {"sdxl_photo", "sdxl_edit"} <= set(checked)


@pytest.mark.parametrize("server_key", ["right-key", "other-key"])
def test_sdcpp_stack_probe_authenticates_with_the_api_key(
    temp_db_for_api, tmp_path, monkeypatch, server_key
):
    from app import stack

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.headers.get("X-Api-Key") == server_key
            valid = {"supported_modes": [], "defaults_by_mode": {}, "features_by_mode": {}}
            body = json.dumps(valid if ok else {"error": "unauthorized"}).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    key_file = tmp_path / "sdcpp.key"
    key_file.write_text("right-key\n", encoding="utf-8")
    monkeypatch.setattr(config, "SDCPP_API_KEY_FILE", key_file)
    monkeypatch.setattr(config, "SDCPP_URL", url)
    monkeypatch.setitem(
        stack.SERVICES,
        "stable_diffusion_cpp",
        dataclasses.replace(stack.SERVICES["stable_diffusion_cpp"], url=url),
    )
    db.set_setting("engine", engine_setup.STABLE_DIFFUSION_CPP)
    import app.main as main

    try:
        with TestClient(main.app) as client:
            responses = [client.get("/api/stack"), client.get("/api/health")]
    finally:
        server.shutdown()
        server.server_close()

    service = responses[0].json()["services"]["stable_diffusion_cpp"]
    health = responses[1].json()["stable_diffusion_cpp"]
    if server_key == "right-key":
        assert (service["state"], service["ok"], service["detail"]) == ("running", True, None)
        assert (health["ok"], health["detail"]) == (True, None)
    else:
        assert service["ok"] is False and service["detail"] == "HTTP 401"
        assert health["ok"] is False
    assert all("right-key" not in response.text for response in responses)


def test_sdcpp_capability_lora_lookup_and_required_lora_preservation():
    profile = SimpleNamespace(
        id="sdxl_fast",
        kind="image",
        defaults={},
        lora_base={"node": "1"},
        public_fields=lambda: [],
        input_kind=lambda: None,
    )
    sidecar = {
        "mode": "img_gen",
        "recipe": "sdxl-checkpoint",
        "defaults": {
            "model": {
                "recipe": "sdxl-checkpoint",
                "models": {"model": "checkpoints/base.safetensors"},
            },
            "lora": [{"path": "sdxl_lightning_4step_lora.safetensors", "multiplier": 1.0}],
        },
        "supports_loras": True,
    }
    capabilities = {
        "loras": [
            {
                "name": "sdxl_lightning_4step_lora",
                "path": "sdxl_lightning_4step_lora.safetensors",
                "display_path": "sdxl_lightning_4step_lora.safetensors",
            },
            {
                "name": "style",
                "path": "@0123456789abcdef/sub/style.safetensors",
                "display_path": "sub/style.safetensors",
            },
        ]
    }
    _kind, payload = sdcpp.build_sdcpp_request(
        profile,
        sidecar,
        job_id="lora-job",
        prompt="x",
        negative="",
        params={"loras": [{"id": "style", "file": "loras/sub/style.safetensors", "weight": 0.6}]},
        capabilities=capabilities,
    )
    assert payload["lora"] == [
        {"path": "sdxl_lightning_4step_lora.safetensors", "multiplier": 1.0},
        {"path": "@0123456789abcdef/sub/style.safetensors", "multiplier": 0.6},
    ]
    with pytest.raises(sdcpp.EngineError) as exc:
        sdcpp.build_sdcpp_request(
            profile,
            sidecar,
            job_id="lora-job",
            prompt="x",
            negative="",
            params={"loras": [{"id": "missing", "file": "missing.safetensors"}]},
            capabilities=capabilities,
        )
    assert exc.value.code == "lora_unavailable"


def test_sdcpp_cancellation_confirms_only_from_terminal_status_and_retries_polls():
    class FakeCancelClient:
        def __init__(self, statuses, *, cancel_error=None):
            self.statuses = list(statuses)
            self.cancel_calls = []
            self.cancel_error = cancel_error

        async def cancel(self, job_id, *, timeout=None):
            self.cancel_calls.append(job_id)
            if self.cancel_error is not None:
                raise self.cancel_error
            return {"id": job_id, "status": "running"}

        async def job(self, job_id, *, timeout=None):
            item = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            if isinstance(item, Exception):
                raise item
            return item

    slow = FakeCancelClient([{"status": "running"}])
    result = asyncio.run(
        sdcpp.confirm_cancellation(slow, "job-1", timeout=0.08, poll_interval=0.01)
    )
    assert result["confirmed"] is False
    assert result["state"] == "running"
    assert slow.cancel_calls == ["job-1"]

    accepted = FakeCancelClient([{"status": "running"}, {"status": "cancelled"}])
    result = asyncio.run(
        sdcpp.confirm_cancellation(accepted, "job-1", timeout=0.2, poll_interval=0.01)
    )
    assert result["confirmed"] is True
    assert result["state"] == "cancelled"
    assert result["running_interrupted"] is True

    transient = FakeCancelClient([sdcpp.EngineUnavailable("poll failed"), {"status": "cancelled"}])
    result = asyncio.run(
        sdcpp.confirm_cancellation(transient, "job-1", timeout=0.2, poll_interval=0.01)
    )
    assert result["confirmed"] is True
    assert result["state"] == "cancelled"

    polls = {"count": 0}

    def wait_handler(request: httpx.Request) -> httpx.Response:
        polls["count"] += 1
        if polls["count"] == 1:
            return httpx.Response(503, json={"error": {"code": "busy"}})
        return httpx.Response(
            200,
            json={
                "id": "job-1",
                "status": "completed",
                "kind": "img_gen",
                "result": {"images": [], "output_format": "png"},
            },
        )

    async def check_wait_retry():
        client = sdcpp.StableDiffusionCppClient(
            "http://127.0.0.1:8368",
            transport=httpx.MockTransport(wait_handler),
        )
        try:
            return await client.wait("job-1", poll_interval=0.01, timeout=0.5)
        finally:
            await client.close()

    completed = asyncio.run(check_wait_retry())
    assert completed["status"] == "completed"
    assert polls["count"] == 2

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/cancel"):
            return httpx.Response(409, json={"error": {"code": "job_running"}})
        return httpx.Response(200, json={"id": "job-1", "status": "running"})

    async def check_409():
        client = sdcpp.StableDiffusionCppClient(
            "http://127.0.0.1:8368",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await sdcpp.confirm_cancellation(
                client,
                "job-1",
                timeout=0.08,
                poll_interval=0.01,
            )
        finally:
            await client.close()

    result = asyncio.run(check_409())
    assert result["confirmed"] is False


@pytest.mark.asyncio
async def test_sdcpp_cancel_keeps_gpu_lease_until_terminal(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager

    class FakeClient:
        async def capabilities(self, timeout=None):
            return {
                "supported_modes": ["img_gen", "vid_gen"],
                "defaults_by_mode": {},
                "features_by_mode": {},
            }

        async def submit(self, payload, kind):
            return {"id": "engine-job-1", "status": "queued"}

        async def wait(self, job_id, *, cancelled=None, **kwargs):
            while not (cancelled and cancelled()):
                await asyncio.sleep(0.01)
            raise sdcpp.EngineError("cancel timeout", code="cancel_timeout")

        async def close(self):
            return None

    class FakeAdapter:
        id = "stable_diffusion_cpp"
        label = "stable-diffusion.cpp"

        def __init__(self):
            self._client = FakeClient()

        def client(self):
            return self._client

    class Backend:
        id = "local"
        url = "http://local"
        token = ""
        tier = "local"
        check_models = False
        enabled = True
        rating = "public"
        origin = "core"
        hourly_usd = 0.0
        is_local = True

        def client(self):
            return None

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            if backend_id not in {None, "local"}:
                raise KeyError(backend_id)
            return Backend()

    async def unconfirmed(*args, **kwargs):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": False,
            "reason": "job still running",
            "state": "running",
        }

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr("app.jobs.StableDiffusionCppAdapter", FakeAdapter)
    monkeypatch.setattr("app.jobs.confirm_cancellation", unconfirmed)
    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    checkpoints = tmp_path / "models" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "sdxl_lightning_4step.q4_0.gguf").write_bytes(b"gguf")
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None)
    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-cancel-lease",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "backend": "local",
            "engine": "stable_diffusion_cpp",
            "mode": "local",
            "status": "running",
            "policy_rating": "public",
            "policy_origin": "core",
            "started_at": temp_db_for_api.now_iso(),
        }
    )
    task = asyncio.create_task(worker._run(job))
    for _ in range(200):
        row = temp_db_for_api.get_job("sdcpp-cancel-lease") or {}
        if row.get("comfy_prompt_id") == "engine-job-1":
            break
        await asyncio.sleep(0.01)
    assert (temp_db_for_api.get_job("sdcpp-cancel-lease") or {}).get("comfy_prompt_id") == (
        "engine-job-1"
    )
    await worker.cancel("sdcpp-cancel-lease")
    await asyncio.wait_for(task, 2.0)
    assert worker._local_job_owner == "sdcpp-cancel-lease"
    saved = temp_db_for_api.get_job("sdcpp-cancel-lease")
    assert saved["status"] == "cancelled"
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert "sdcpp-cancel-lease" in worker._runtime_recoveries
    worker._stop.set()
    for recovery_task in list(worker._runtime_recovery_tasks.values()):
        recovery_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await recovery_task
    await worker._release_local_job("sdcpp-cancel-lease")


@pytest.mark.asyncio
async def test_sdcpp_engine_switch_releases_both_directions(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.comfy import ComfyFreeResult
    from app.jobs import JobManager, JobRuntimeState

    calls: list[str] = []

    class ComfyClient:
        async def free_models(self, *, cancelled=None, **kwargs):
            calls.append("comfy:free")
            return ComfyFreeResult(
                outcome="released",
                accepted=True,
                vram_free_before=0,
                vram_free_after=1024,
                freed_bytes=1024,
            )

    class Backend:
        id = "local"
        url = "http://local"
        token = ""
        tier = "local"
        check_models = False
        enabled = True
        rating = "public"
        origin = "core"
        hourly_usd = 0.0
        is_local = True

        def __init__(self):
            self._client = ComfyClient()

        def client(self):
            return self._client

    backend = Backend()

    class Backends:
        default_id = "local"
        backends: ClassVar = {"local": backend}

        def resolve(self, backend_id):
            if backend_id not in {None, "local"}:
                raise KeyError(backend_id)
            return backend

    class FakeStack:
        async def stop(self, service_id):
            calls.append(f"stop:{service_id}")
            return {"managed_stopped": True, "state": "stopped"}

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    (tmp_path / "models").mkdir()
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None, stack_manager=FakeStack())
    profile = SimpleNamespace(utility=None)

    comfy_job = temp_db_for_api.create_job(
        {
            "id": "comfy-switch",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "status": "running",
            "policy_rating": "public",
            "policy_origin": "core",
            "started_at": temp_db_for_api.now_iso(),
        }
    )
    worker._last_local_engine = engine_setup.STABLE_DIFFUSION_CPP
    runtime = JobRuntimeState()
    await worker._prepare_runtime(
        comfy_job["id"],
        backend,
        backend.client(),
        profile,
        runtime,
    )
    assert "stop:stable_diffusion_cpp" in calls
    assert worker._last_local_engine == engine_setup.COMFYUI
    await worker._release_local_job(comfy_job["id"])

    sdcpp_job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-switch",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "engine": "stable_diffusion_cpp",
            "status": "running",
            "policy_rating": "public",
            "policy_origin": "core",
            "started_at": temp_db_for_api.now_iso(),
        }
    )
    calls.clear()
    worker._last_local_engine = engine_setup.COMFYUI
    runtime = JobRuntimeState()
    await worker._prepare_sdcpp_runtime(sdcpp_job["id"], profile, runtime)
    assert calls == ["comfy:free"]
    assert worker._last_local_engine == engine_setup.STABLE_DIFFUSION_CPP
    await worker._release_local_job(sdcpp_job["id"])


@pytest.mark.asyncio
async def test_restart_recovery_cancels_native_sdcpp_jobs(temp_db_for_api, monkeypatch):
    import app.main as main

    calls: list[str] = []

    async def fake_confirm(client, job_id, **kwargs):
        calls.append(job_id)
        return {
            "confirmed": True,
            "pending_removed": True,
            "running_interrupted": True,
            "verified": True,
            "reason": "cancelled",
        }

    class FakeClient:
        async def close(self):
            return None

    async def fail_comfy(*args, **kwargs):
        raise AssertionError("ComfyUI cleanup should not run for native jobs")

    monkeypatch.setattr(main.sdcpp_engine, "confirm_cancellation", fake_confirm)
    monkeypatch.setattr(
        main.sdcpp_engine,
        "StableDiffusionCppClient",
        lambda *args, **kwargs: FakeClient(),
    )
    monkeypatch.setattr(main, "_clean_orphaned_backend", fail_comfy)
    await main._stop_orphaned_prompts(
        [
            {
                "id": "job-1",
                "comfy_prompt_id": "native-job-1",
                "engine": "stable_diffusion_cpp",
                "backend": "local",
            }
        ]
    )
    assert calls == ["native-job-1"]


@pytest.mark.asyncio
async def test_studio_paid_profile_uses_comfyui_while_sdcpp_active_without_extra_sources(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main
    from app import studio

    monkeypatch.setattr(
        main.engine_setup,
        "active_engine",
        lambda *args, **kwargs: engine_setup.STABLE_DIFFUSION_CPP,
    )
    monkeypatch.setattr(main.model_sources, "has_extra_sources", lambda: False)
    paid_backend = SimpleNamespace(
        id="paid-gpu",
        tier="paid",
        is_local=False,
        check_models=False,
        enabled=True,
    )
    monkeypatch.setattr(
        main,
        "_resolve_job_backend",
        lambda profile, explicit: paid_backend,
    )
    captured: dict = {}

    async def fake_make_job(data):
        captured["data"] = data
        return {"id": "job-paid-1", "profile": data.profile, "engine": data.engine}

    monkeypatch.setattr(main, "_make_runtime_job", fake_make_job)
    project = studio.create_project(
        "Paid Video",
        "clip",
        {"draft_profile": "wan_t2v_paid", "output_media": "video"},
    )
    items = temp_db_for_api.list_project_items(project["id"])
    if not items:
        items = studio.add_items(project["id"], [{"kind": "item", "prompt": "drift"}])
    project = temp_db_for_api.get_project(project["id"])
    job = await main._studio_job(
        project,
        items[0],
        {"profile": "wan_t2v_paid"},
        produce=False,
    )
    assert captured["data"].engine == "comfyui"
    assert job["engine"] == "comfyui"


def test_sdcpp_sidecars_match_comfy_sampler_and_video_fps_differences():
    root = Path(__file__).resolve().parents[1] / "workflows"

    def values(node, key):
        found = []
        if isinstance(node, dict):
            for name, value in node.items():
                if name == key:
                    found.append(value)
                found.extend(values(value, key))
        elif isinstance(node, list):
            for item in node:
                found.extend(values(item, key))
        return found

    expected = {
        "sdxl_fast": ("euler", "sgm_uniform", None, None),
        "sdxl_edit": ("euler", "sgm_uniform", None, None),
        "sdxl_photo": ("dpm++2m_sde", "karras", None, None),
        "flux3_klein": ("er_sde", "simple", None, None),
        "flux3_edit": ("euler", "simple", None, None),
        "wan_t2v": ("euler", "simple", 24, 25),
        "wan_i2v": ("euler", "simple", 24, 25),
        "vace_edit": ("euler", "simple", 16, 33),
    }
    for profile_id, (sampler, scheduler, fps, frames) in expected.items():
        sidecar = json.loads(
            (root / profile_id / "stable_diffusion_cpp.json").read_text(encoding="utf-8")
        )
        sample = sidecar["defaults"]["sample_params"]
        assert sample["sample_method"] == sampler, profile_id
        assert sample["scheduler"] == scheduler, profile_id
        if fps is not None:
            assert sidecar["defaults"]["fps"] == fps, profile_id
            assert sidecar["defaults"]["video_frames"] == frames, profile_id
            workflow = json.loads((root / profile_id / "workflow.json").read_text(encoding="utf-8"))
            assert fps in values(workflow, "fps"), profile_id
            assert "intentional" in sidecar.get("notes", "").lower(), profile_id
        else:
            workflow = json.loads((root / profile_id / "workflow.json").read_text(encoding="utf-8"))
            comfy_sampler = values(workflow, "sampler_name")
            comfy_scheduler = values(workflow, "scheduler")
            if comfy_sampler:
                mapped = {
                    "dpmpp_2m_sde": "dpm++2m_sde",
                    "euler": "euler",
                    "er_sde": "er_sde",
                }.get(comfy_sampler[0], comfy_sampler[0])
                assert mapped == sampler, profile_id
            if comfy_scheduler:
                assert comfy_scheduler[0] == scheduler, profile_id


def test_adopted_binary_probe_path_hash_settings_setup_and_launch(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import stack
    from app.model_setup import ModelSetupCoordinator, SetupModelError

    script = tmp_path / "sd-server"
    script.write_text("#!/bin/sh\necho stable-diffusion.cpp test\n", encoding="utf-8")
    script.chmod(0o755)
    other = tmp_path / "other-sd-server"
    other.write_text("#!/bin/sh\necho other\n", encoding="utf-8")
    other.chmod(0o755)
    managed_binary = tmp_path / "managed" / "sd-server"
    managed_binary.parent.mkdir()
    managed_binary.write_bytes(b"managed")
    managed_binary.chmod(0o755)
    monkeypatch.setattr(
        runtime,
        "installed_runtime",
        lambda base=None: {
            "verified": True,
            "binary": str(managed_binary),
            "release_dir": str(managed_binary.parent),
            "asset": SimpleNamespace(backend="cpu", public=lambda: {"id": "managed"}),
        },
    )
    path = str(script.resolve())
    sha = hashlib.sha256(script.read_bytes()).hexdigest()
    other_sha = hashlib.sha256(other.read_bytes()).hexdigest()

    unverified = {"engine_path_stable_diffusion_cpp": path}
    status = runtime.status(_linux_facts(7792), settings=unverified)
    assert status["ownership"] == "adopted"
    assert status["verified"] is False
    assert runtime.run_plan(_linux_facts(7792), settings=unverified)["state"] == "blocked"

    verified = {
        **unverified,
        "engine_backend_stable_diffusion_cpp": "cpu",
        "engine_probe_verified_stable_diffusion_cpp": "1",
        "engine_probe_path": path,
        "engine_probe_binary": path,
        "engine_probe_sha256_stable_diffusion_cpp": sha,
        "engine_probe_contract_stable_diffusion_cpp": runtime.API_CONTRACT,
        "engine_probe_backend_stable_diffusion_cpp": "cpu",
    }
    assert runtime.status(_linux_facts(7792), settings=verified)["verified"] is True
    wrong_hash = {
        **verified,
        "engine_probe_sha256_stable_diffusion_cpp": "0" * 64,
    }
    assert runtime.status(_linux_facts(7792), settings=wrong_hash)["verified"] is False
    wrong_path = {
        **verified,
        "engine_probe_path": str(other.resolve()),
        "engine_probe_binary": str(other.resolve()),
        "engine_probe_sha256_stable_diffusion_cpp": other_sha,
    }
    assert runtime.status(_linux_facts(7792), settings=wrong_path)["verified"] is False
    changed_backend = {**verified, "engine_backend_stable_diffusion_cpp": "vulkan"}
    assert runtime.status(_linux_facts(7792), settings=changed_backend)["verified"] is False

    db.set_setting("engine_path_stable_diffusion_cpp", path)
    manager = stack.StackManager()
    with pytest.raises(stack.StackError):
        manager._sdcpp_launch_service(stack.SERVICES["stable_diffusion_cpp"])

    coordinator = ModelSetupCoordinator(catalog=load_catalog())
    with pytest.raises(SetupModelError) as exc:
        asyncio.run(
            coordinator._prepare_sdcpp_runtime(
                {"hardware": _linux_facts(7792)},
                path=path,
                backend="cpu",
            )
        )
    assert exc.value.code == "ENGINE_PROBE_REQUIRED"

    db.set_settings(verified)
    import app.main as main

    with TestClient(main.app) as client:
        changed = client.put(
            "/api/settings",
            json={"engine": "stable_diffusion_cpp", "engine_path": str(other)},
        )
        assert changed.status_code == 200
    assert db.all_settings().get("engine_probe_verified_stable_diffusion_cpp") in ("", None)

    db.set_settings(verified)
    with TestClient(main.app) as client:
        backend_changed = client.put(
            "/api/settings",
            json={"engine": "stable_diffusion_cpp", "engine_backend": "vulkan"},
        )
        assert backend_changed.status_code == 200
    assert db.all_settings().get("engine_probe_verified_stable_diffusion_cpp") in ("", None)


def test_sdcpp_sustained_poll_failure_raises_after_three_attempts():
    polls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        polls["count"] += 1
        return httpx.Response(503, json={"error": {"code": "busy"}})

    async def run():
        client = sdcpp.StableDiffusionCppClient(
            "http://127.0.0.1:8368",
            transport=httpx.MockTransport(handler),
        )
        try:
            await client.wait("job-1", poll_interval=0.01, timeout=0.5)
        finally:
            await client.close()

    with pytest.raises(sdcpp.EngineError):
        asyncio.run(run())
    assert polls["count"] == 3


@pytest.mark.asyncio
async def test_sdcpp_failed_wait_cancels_and_confirms_before_releasing_lease(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager

    state = {"cancel_calls": 0, "job_polls": 0}

    class FakeClient:
        async def capabilities(self, timeout=None):
            return {
                "supported_modes": ["img_gen", "vid_gen"],
                "defaults_by_mode": {},
                "features_by_mode": {},
            }

        async def submit(self, payload, kind):
            return {"id": "fail-job-1", "status": "queued"}

        async def wait(self, job_id, *, cancelled=None, **kwargs):
            raise sdcpp.EngineUnavailable("status polls exhausted")

        async def cancel(self, job_id, *, timeout=None):
            state["cancel_calls"] += 1
            return {"id": job_id, "status": "running"}

        async def job(self, job_id, *, timeout=None):
            state["job_polls"] += 1
            if state["job_polls"] == 1:
                return {"id": job_id, "status": "running"}
            return {"id": job_id, "status": "cancelled"}

        async def close(self):
            return None

    class FakeAdapter:
        id = "stable_diffusion_cpp"
        label = "stable-diffusion.cpp"

        def __init__(self):
            self._client = FakeClient()

        def client(self):
            return self._client

    class Backend:
        id = "local"
        url = "http://local"
        token = ""
        tier = "local"
        check_models = False
        enabled = True
        rating = "public"
        origin = "core"
        hourly_usd = 0.0
        is_local = True

        def client(self):
            return None

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            if backend_id not in {None, "local"}:
                raise KeyError(backend_id)
            return Backend()

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr("app.jobs.StableDiffusionCppAdapter", FakeAdapter)
    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    checkpoints = tmp_path / "models" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "sdxl_lightning_4step.q4_0.gguf").write_bytes(b"gguf")
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None)
    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-failed-wait",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "backend": "local",
            "engine": "stable_diffusion_cpp",
            "mode": "local",
            "status": "running",
            "policy_rating": "public",
            "policy_origin": "core",
            "started_at": temp_db_for_api.now_iso(),
        }
    )
    await worker._run(job)
    saved = temp_db_for_api.get_job("sdcpp-failed-wait")
    assert saved["status"] == "failed"
    assert state["cancel_calls"] == 1
    assert state["job_polls"] >= 2
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is True
    assert worker._local_job_owner is None
    assert "sdcpp-failed-wait" not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_404_ends_recovery_and_releases_lease(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    class GoneClient:
        async def cancel(self, job_id, *, timeout=None):
            return {}

        async def job(self, job_id, *, timeout=None):
            raise sdcpp.EngineError(
                "not found",
                code="not_found",
                status_code=404,
            )

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            raise KeyError(backend_id)

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    (tmp_path / "models").mkdir()
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None)
    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-gone-404",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "status": "cancelled",
            "engine": "stable_diffusion_cpp",
        }
    )
    worker._local_job_owner = job["id"]
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=GoneClient(),
        prompt_id="gone-job",
        runtime=JobRuntimeState(local_gpu_lease=True),
        engine=engine_setup.STABLE_DIFFUSION_CPP,
    )
    await asyncio.wait_for(
        worker._reconcile_runtime_recovery(job["id"]),
        timeout=2.0,
    )
    saved = temp_db_for_api.get_job(job["id"])
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is True
    assert "404" in saved["metrics"]["prompt_cancellation"]["reason"]
    assert worker._local_job_owner is None
    assert job["id"] not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_owned_server_exit_ends_recovery_and_releases_lease(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    exited = {"value": False}

    class RefusedClient:
        async def cancel(self, job_id, *, timeout=None):
            return {}

        async def job(self, job_id, *, timeout=None):
            raise sdcpp.EngineUnavailable("connection refused")

    class FakeStack:
        def managed_process_recorded(self, service_id):
            return True

        def owned_service_exited(self, service_id, *, previously_owned=False):
            return bool(exited["value"] and previously_owned)

        async def stop(self, service_id):
            return {"managed_stopped": True}

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            raise KeyError(backend_id)

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    (tmp_path / "models").mkdir()
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None, stack_manager=FakeStack())
    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-owned-exit",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "status": "cancelled",
            "engine": "stable_diffusion_cpp",
        }
    )
    worker._local_job_owner = job["id"]
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=RefusedClient(),
        prompt_id="owned-job",
        runtime=JobRuntimeState(local_gpu_lease=True),
        engine=engine_setup.STABLE_DIFFUSION_CPP,
        owned_server=True,
    )
    task = asyncio.create_task(worker._reconcile_runtime_recovery(job["id"]))
    for _ in range(100):
        row = temp_db_for_api.get_job(job["id"]) or {}
        if (
            (row.get("metrics") or {})
            .get("prompt_cancellation", {})
            .get("attempts", 0)
            >= 1
        ):
            break
        await asyncio.sleep(0.01)
    assert worker._local_job_owner == job["id"]
    exited["value"] = True
    await asyncio.wait_for(task, timeout=2.0)
    saved = temp_db_for_api.get_job(job["id"])
    cancellation = saved["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is True
    assert "owned" in cancellation["reason"]
    assert worker._local_job_owner is None
    assert job["id"] not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_unowned_recovery_has_confirmed_release_escape_hatch(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app.jobs import JobManager, JobRuntimeState, RuntimeRecovery

    class RefusedClient:
        async def cancel(self, job_id, *, timeout=None):
            return {}

        async def job(self, job_id, *, timeout=None):
            raise sdcpp.EngineUnavailable("connection refused")

    class FakeStack:
        def managed_process_recorded(self, service_id):
            return False

        def owned_service_exited(self, service_id, *, previously_owned=False):
            return False

        async def stop(self, service_id):
            return {"managed_stopped": False}

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            raise KeyError(backend_id)

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    (tmp_path / "models").mkdir()
    registry = ProfileRegistry()
    registry.reload()
    worker = JobManager(registry, Backends(), None, stack_manager=FakeStack())
    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-unowned-release",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "status": "cancelled",
            "engine": "stable_diffusion_cpp",
        }
    )
    worker._local_job_owner = job["id"]
    worker._runtime_recoveries[job["id"]] = RuntimeRecovery(
        job_id=job["id"],
        client=RefusedClient(),
        prompt_id="unowned-job",
        runtime=JobRuntimeState(local_gpu_lease=True),
        engine=engine_setup.STABLE_DIFFUSION_CPP,
        owned_server=False,
    )
    assert worker._start_runtime_recovery(job["id"]) is True
    for _ in range(100):
        row = temp_db_for_api.get_job(job["id"]) or {}
        if (
            (row.get("metrics") or {})
            .get("prompt_cancellation", {})
            .get("attempts", 0)
            >= 1
        ):
            break
        await asyncio.sleep(0.01)
    assert await worker.abandon_runtime_recovery(job["id"], confirmed=False) is False
    assert worker._local_job_owner == job["id"]
    assert await worker.abandon_runtime_recovery(job["id"], confirmed=True) is True
    saved = temp_db_for_api.get_job(job["id"])
    cancellation = saved["metrics"]["prompt_cancellation"]
    assert cancellation["confirmed"] is False
    assert cancellation["recovering"] is False
    assert "freed the queue" in cancellation["reason"]
    assert worker._local_job_owner is None
    assert job["id"] not in worker._runtime_recoveries


def test_runtime_release_route_requires_confirmation(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    job = temp_db_for_api.create_job(
        {
            "id": "sdcpp-release-route",
            "profile": "sdxl_fast",
            "prompt": "x",
            "params": {},
            "status": "cancelled",
            "engine": "stable_diffusion_cpp",
        }
    )
    calls: list[tuple[str, bool]] = []

    async def abandon(job_id, *, confirmed=False):
        calls.append((job_id, confirmed))
        return confirmed

    monkeypatch.setattr(main.manager, "abandon_runtime_recovery", abandon)
    with TestClient(main.app) as client:
        refused = client.post(
            f"/api/jobs/{job['id']}/runtime/release",
            json={},
        )
        ok = client.post(
            f"/api/jobs/{job['id']}/runtime/release",
            json={"confirmed": True},
        )
    assert refused.status_code == 409
    assert ok.status_code == 200
    assert ok.json()["released"] is True
    assert calls == [(job["id"], True)]


@pytest.mark.asyncio
async def test_restart_recovery_stops_owned_server_when_cancel_unconfirmed(
    monkeypatch,
):
    import app.main as main

    async def fake_confirm(client, job_id, **kwargs):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": False,
            "reason": "timeout",
        }

    class FakeClient:
        async def close(self):
            return None

    stop_calls: list[str] = []

    class FakeStack:
        async def stop(self, service_id):
            stop_calls.append(service_id)
            return {"managed_stopped": True, "state": "stopped"}

    monkeypatch.setattr(main.sdcpp_engine, "confirm_cancellation", fake_confirm)
    monkeypatch.setattr(
        main.sdcpp_engine,
        "StableDiffusionCppClient",
        lambda *args, **kwargs: FakeClient(),
    )
    monkeypatch.setattr(main, "stack_manager", FakeStack())
    await main._stop_orphaned_prompts(
        [
            {
                "id": "job-unconfirmed",
                "comfy_prompt_id": "native-job-unconfirmed",
                "engine": "stable_diffusion_cpp",
                "backend": "local",
            }
        ]
    )
    assert stop_calls == ["stable_diffusion_cpp"]


def test_sdxl_fast_prefers_gguf_when_both_model_options_installed(
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    for relative in (
        "checkpoints/sd_xl_base_1.0.safetensors",
        "loras/sdxl_lightning_4step_lora.safetensors",
        "checkpoints/sdxl_lightning_4step.q4_0.gguf",
    ):
        path = tmp_path / "models" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"model")
    registry = ProfileRegistry()
    registry.reload()
    with engine_context(engine_setup.STABLE_DIFFUSION_CPP):
        profile = registry.get("sdxl_fast")
        assert profile.available() is True
        public = profile.public()
        assert public["selected_option"] == "sdxl-lightning-gguf"
        assert public["selected_model"] == "checkpoints/sdxl_lightning_4step.q4_0.gguf"
        assert public["defaults"]["checkpoint"] == "sdxl_lightning_4step.q4_0.gguf"
        checkpoint = next(
            field for field in public["fields"] if field["key"] == "checkpoint"
        )
        assert checkpoint["default"] == "sdxl_lightning_4step.q4_0.gguf"
        assert checkpoint["options"] == ["sdxl_lightning_4step.q4_0.gguf"]
        assert "checkpoints/sdxl_lightning_4step.q4_0.gguf" in checkpoint["help"]
        _kind, payload = sdcpp.request_for_job(
            profile,
            {"id": "both-installed", "prompt": "a quiet room", "negative": "", "params": {}},
        )
    assert payload["model"]["models"]["model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )
    assert payload["lora"] == []


@pytest.mark.asyncio
async def test_sdcpp_client_uses_finite_default_timeout_on_stalled_socket():
    async def handle(reader, writer):
        try:
            await reader.read(2048)
            await reader.read()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = sdcpp.StableDiffusionCppClient(
        f"http://127.0.0.1:{port}",
        timeout=0.2,
    )
    started = time.monotonic()
    try:
        with pytest.raises(sdcpp.EngineUnavailable) as exc:
            await asyncio.wait_for(
                client.submit({"prompt": "stalled"}, "img_gen"),
                timeout=2.0,
            )
        assert exc.value.code == "timeout"
        assert time.monotonic() - started < 2.0
    finally:
        await client.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_sdcpp_client_distinguishes_refused_from_unknown_submit_outcome():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    refused = sdcpp.StableDiffusionCppClient(
        "http://127.0.0.1:8368",
        timeout=1.0,
        transport=httpx.MockTransport(refuse),
    )
    try:
        with pytest.raises(sdcpp.EngineUnavailable) as exc:
            await refused.submit({"prompt": "x"}, "img_gen")
        assert getattr(exc.value, "connect_failed", False) is True
    finally:
        await refused.close()

    def read_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timed_out = sdcpp.StableDiffusionCppClient(
        "http://127.0.0.1:8368",
        timeout=1.0,
        transport=httpx.MockTransport(read_timeout),
    )
    try:
        with pytest.raises(sdcpp.EngineUnavailable) as exc:
            await timed_out.submit({"prompt": "x"}, "img_gen")
        assert exc.value.code == "timeout"
        assert getattr(exc.value, "connect_failed", False) is False
    finally:
        await timed_out.close()


def _native_test_worker(tmp_path, monkeypatch, *, stack_manager=None):
    from app.jobs import JobManager

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    checkpoints = tmp_path / "models" / "checkpoints"
    checkpoints.mkdir(parents=True, exist_ok=True)
    (checkpoints / "sdxl_lightning_4step.q4_0.gguf").write_bytes(b"gguf")
    registry = ProfileRegistry()
    registry.reload()

    class Backend:
        id = "local"
        url = "http://local"
        token = ""
        tier = "local"
        check_models = False
        enabled = True
        rating = "public"
        origin = "core"
        hourly_usd = 0.0
        is_local = True

        def client(self):
            return None

    class Backends:
        default_id = "local"

        def resolve(self, backend_id):
            if backend_id not in {None, "local"}:
                raise KeyError(backend_id)
            return Backend()

    async def no_delivery(*args, **kwargs):
        return None

    monkeypatch.setattr("app.jobs.notifiers.deliver", no_delivery)
    monkeypatch.setattr("app.jobs.webhooks.deliver", no_delivery)
    worker = JobManager(registry, Backends(), None, stack_manager=stack_manager)
    return registry, worker


def _stub_native_client(**overrides):
    class FakeClient:
        async def capabilities(self, timeout=None):
            return {
                "supported_modes": ["img_gen", "vid_gen"],
                "defaults_by_mode": {},
                "features_by_mode": {},
            }

        async def submit(self, payload, kind):
            return {"id": "native-job-1", "status": "queued"}

        async def wait(self, job_id, *, on_progress=None, cancelled=None, **kwargs):
            return {
                "id": job_id,
                "status": "completed",
                "kind": "img_gen",
                "started": 10,
                "completed": 25,
                "result": {
                    "images": [{"b64_json": base64.b64encode(b"png-data").decode()}],
                    "output_format": "png",
                },
            }

        async def cancel(self, job_id, *, timeout=None):
            return {"id": job_id, "status": "cancelled"}

        async def job(self, job_id, *, timeout=None):
            return {"id": job_id, "status": "completed"}

        async def close(self):
            return None

    for name, value in overrides.items():
        setattr(FakeClient, name, value)
    return FakeClient()


def _stub_native_adapter(client):
    class FakeAdapter:
        id = "stable_diffusion_cpp"
        label = "stable-diffusion.cpp"

        def client(self):
            return client

    return FakeAdapter()


@pytest.mark.asyncio
async def test_sdcpp_stalled_wait_registers_recovery_with_release_escape_hatch(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    _registry, worker = _native_test_worker(tmp_path, monkeypatch)

    async def stalled_wait(self, job_id, *, cancelled=None, **kwargs):
        while not (cancelled and cancelled()):
            await asyncio.sleep(0.01)
        raise sdcpp.EngineUnavailable(
            "stable-diffusion.cpp did not respond in time.",
            code="timeout",
        )

    async def unconfirmed(*args, **kwargs):
        return {
            "confirmed": False,
            "pending_removed": False,
            "running_interrupted": False,
            "verified": False,
            "reason": "status poll timed out",
            "state": "running",
        }

    client = _stub_native_client(wait=stalled_wait)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client),
    )
    monkeypatch.setattr("app.jobs.confirm_cancellation", unconfirmed)
    job = temp_db_for_api.create_job({
        "id": "sdcpp-stalled-wait",
        "profile": "sdxl_fast",
        "prompt": "x",
        "params": {},
        "backend": "local",
        "engine": "stable_diffusion_cpp",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db_for_api.now_iso(),
    })
    task = asyncio.create_task(worker._run(job))
    for _ in range(200):
        row = temp_db_for_api.get_job("sdcpp-stalled-wait") or {}
        if row.get("comfy_prompt_id") == "native-job-1":
            break
        await asyncio.sleep(0.01)
    assert temp_db_for_api.get_job("sdcpp-stalled-wait")["comfy_prompt_id"] == "native-job-1"
    await worker.cancel("sdcpp-stalled-wait")
    await asyncio.wait_for(task, 2.0)
    assert worker._local_job_owner == "sdcpp-stalled-wait"
    assert "sdcpp-stalled-wait" in worker._runtime_recoveries
    saved = temp_db_for_api.get_job("sdcpp-stalled-wait")
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert await worker.abandon_runtime_recovery(
        "sdcpp-stalled-wait",
        confirmed=True,
    ) is True
    assert worker._local_job_owner is None
    assert "sdcpp-stalled-wait" not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_unknown_submit_holds_lease_until_operator_frees_queue(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    _registry, worker = _native_test_worker(tmp_path, monkeypatch)

    async def unknown_submit(self, payload, kind):
        raise sdcpp.EngineUnavailable(
            "stable-diffusion.cpp did not respond in time.",
            code="timeout",
        )

    client = _stub_native_client(submit=unknown_submit)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client),
    )
    job = temp_db_for_api.create_job({
        "id": "sdcpp-unknown-submit",
        "profile": "sdxl_fast",
        "prompt": "x",
        "params": {},
        "backend": "local",
        "engine": "stable_diffusion_cpp",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db_for_api.now_iso(),
    })
    await worker._run(job)
    saved = temp_db_for_api.get_job("sdcpp-unknown-submit")
    assert saved["status"] == "failed"
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert worker._local_job_owner == "sdcpp-unknown-submit"
    recovery = worker._runtime_recoveries["sdcpp-unknown-submit"]
    assert recovery.unknown_submit is True
    for _ in range(100):
        row = temp_db_for_api.get_job("sdcpp-unknown-submit") or {}
        if (
            (row.get("metrics") or {})
            .get("prompt_cancellation", {})
            .get("attempts", 0)
            >= 1
        ):
            break
        await asyncio.sleep(0.01)
    assert worker._local_job_owner == "sdcpp-unknown-submit"
    assert await worker.abandon_runtime_recovery(
        "sdcpp-unknown-submit",
        confirmed=True,
    ) is True
    saved = temp_db_for_api.get_job("sdcpp-unknown-submit")
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is False
    assert "freed the queue" in saved["metrics"]["prompt_cancellation"]["reason"]
    assert worker._local_job_owner is None
    assert "sdcpp-unknown-submit" not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_refused_submit_releases_lease_immediately(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    _registry, worker = _native_test_worker(tmp_path, monkeypatch)

    async def refused_submit(self, payload, kind):
        error = sdcpp.EngineUnavailable("not reachable", code="unavailable")
        error.connect_failed = True
        raise error

    client = _stub_native_client(submit=refused_submit)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client),
    )
    job = temp_db_for_api.create_job({
        "id": "sdcpp-refused-submit",
        "profile": "sdxl_fast",
        "prompt": "x",
        "params": {},
        "backend": "local",
        "engine": "stable_diffusion_cpp",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db_for_api.now_iso(),
    })
    await worker._run(job)
    saved = temp_db_for_api.get_job("sdcpp-refused-submit")
    assert saved["status"] == "failed"
    assert worker._local_job_owner is None
    assert "sdcpp-refused-submit" not in worker._runtime_recoveries


@pytest.mark.asyncio
async def test_sdcpp_unknown_submit_stops_owned_server_and_releases_lease(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    stops: list[str] = []

    class OwnedStack:
        def managed_process_recorded(self, service_id):
            return True

        def owned_service_exited(self, service_id, *, previously_owned=False):
            return False

        async def stop(self, service_id):
            stops.append(service_id)
            return {"managed_stopped": True}

    _registry, worker = _native_test_worker(
        tmp_path,
        monkeypatch,
        stack_manager=OwnedStack(),
    )

    async def unknown_submit(self, payload, kind):
        raise sdcpp.EngineUnavailable(
            "stable-diffusion.cpp did not respond in time.",
            code="timeout",
        )

    client = _stub_native_client(submit=unknown_submit)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client),
    )
    job = temp_db_for_api.create_job({
        "id": "sdcpp-unknown-owned",
        "profile": "sdxl_fast",
        "prompt": "x",
        "params": {},
        "backend": "local",
        "engine": "stable_diffusion_cpp",
        "mode": "local",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "started_at": temp_db_for_api.now_iso(),
    })
    await worker._run(job)
    saved = temp_db_for_api.get_job("sdcpp-unknown-owned")
    assert saved["status"] == "failed"
    assert stops == ["stable_diffusion_cpp"]
    assert saved["metrics"]["prompt_cancellation"]["confirmed"] is True
    assert "owned" in saved["metrics"]["prompt_cancellation"]["reason"]
    assert worker._local_job_owner is None
    assert "sdcpp-unknown-owned" not in worker._runtime_recoveries


@pytest.mark.parametrize(
    "installed",
    [
        ("checkpoints/sdxl_lightning_4step.q4_0.gguf",),
        (
            "checkpoints/sdxl_lightning_4step.q4_0.gguf",
            "checkpoints/sd_xl_base_1.0.safetensors",
            "loras/sdxl_lightning_4step_lora.safetensors",
        ),
    ],
)
def test_sdxl_fast_profile_defaults_round_trip_to_native_payload(
    installed,
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app.workflows import build_workflow

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    for relative in installed:
        path = tmp_path / "models" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"model")
    registry = ProfileRegistry()
    registry.reload()
    monkeypatch.setattr(main, "registry", registry)
    monkeypatch.setattr(
        main.engine_setup,
        "active_engine",
        lambda *args, **kwargs: engine_setup.STABLE_DIFFUSION_CPP,
    )
    monkeypatch.setattr(main.model_sources, "has_extra_sources", lambda: False)
    async def no_evidence(*args, **kwargs):
        return None
    async def no_refresh(*args, **kwargs):
        return None
    async def no_start(*args, **kwargs):
        return None
    async def no_stop(*args, **kwargs):
        return None
    monkeypatch.setattr(main.sdcpp_engine, "renderer_evidence", no_evidence)
    monkeypatch.setattr(main.model_setup, "refresh_profile_gate", no_refresh)
    monkeypatch.setattr(main.manager, "start", no_start)
    monkeypatch.setattr(main.manager, "stop", no_stop)
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    with TestClient(main.app) as client:
        listed = client.get("/api/profiles?engine=stable_diffusion_cpp")
        assert listed.status_code == 200, listed.text
        profile = next(
            item for item in listed.json()["profiles"] if item["id"] == "sdxl_fast"
        )
        assert profile["selected_model"] == "checkpoints/sdxl_lightning_4step.q4_0.gguf"
        checkpoint = next(
            field for field in profile["fields"] if field["key"] == "checkpoint"
        )
        assert checkpoint["default"] == "sdxl_lightning_4step.q4_0.gguf"
        assert checkpoint["options"] == ["sdxl_lightning_4step.q4_0.gguf"]
        params = {}
        for field in profile["fields"]:
            key = field["key"]
            value = profile["defaults"].get(key, field.get("default"))
            if field.get("type") == "int" and value is not None:
                value = int(value)
            elif field.get("type") == "float" and value is not None:
                value = float(value)
            params[key] = value
        created = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "a quiet harbour",
                "params": params,
            },
        )
        assert created.status_code == 200, created.text
        native_job_id = created.json()["id"]
        row = temp_db_for_api.get_job(native_job_id)
        assert row["engine"] == "stable_diffusion_cpp"
        assert row["params"]["checkpoint"] == "sdxl_lightning_4step.q4_0.gguf"

        comfy_created = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "rerun on comfy",
                "engine": "comfyui",
                "params": dict(params),
            },
        )
        assert comfy_created.status_code == 200, comfy_created.text
        comfy_row = temp_db_for_api.get_job(comfy_created.json()["id"])
        assert comfy_row["engine"] == "comfyui"
        assert comfy_row["params"].get("checkpoint") != (
            "sdxl_lightning_4step.q4_0.gguf"
        )

    submitted: list[tuple[str, str, dict]] = []

    async def submit(self, payload, kind):
        submitted.append((self.__class__.__name__, kind, payload))
        return {"id": "roundtrip-job", "status": "queued"}

    client_stub = _stub_native_client(submit=submit)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client_stub),
    )
    worker = main.JobManager(
        registry,
        main.backends,
        None,
    )
    asyncio.run(worker._run(temp_db_for_api.get_job(native_job_id)))
    saved = temp_db_for_api.get_job(native_job_id)
    assert saved["status"] == "succeeded", saved.get("error")
    assert submitted
    _name, kind, payload = submitted[0]
    assert kind == "img_gen"
    assert payload["model"]["models"]["model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )
    assert payload["lora"] == []
    assert saved["metrics"]["engine_model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )

    with engine_context(engine_setup.COMFYUI):
        profile_obj = registry.get("sdxl_fast", check_models=False)
        graph, values = build_workflow(
            profile_obj,
            "comfy-rerun",
            "a quiet harbour",
            "",
            {"checkpoint": "sdxl_lightning_4step.q4_0.gguf"},
            None,
        )
    assert graph["4"]["inputs"]["ckpt_name"] == "sd_xl_base_1.0.safetensors"
    assert values.get("checkpoint") != "sdxl_lightning_4step.q4_0.gguf"


@pytest.mark.parametrize(
    "installed",
    [
        ("checkpoints/sdxl_lightning_4step.q4_0.gguf",),
        (
            "checkpoints/sdxl_lightning_4step.q4_0.gguf",
            "checkpoints/sd_xl_base_1.0.safetensors",
            "loras/sdxl_lightning_4step_lora.safetensors",
        ),
    ],
)
def test_sdxl_fast_reuse_recipe_and_studio_switch_engines(
    installed,
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    import app.main as main
    from app.workflows import build_workflow

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    for relative in installed:
        path = tmp_path / "models" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"model")
    registry = ProfileRegistry()
    registry.reload()
    monkeypatch.setattr(main, "registry", registry)
    active = {"engine": engine_setup.STABLE_DIFFUSION_CPP}
    monkeypatch.setattr(
        main.engine_setup,
        "active_engine",
        lambda *args, **kwargs: active["engine"],
    )
    monkeypatch.setattr(main.model_sources, "has_extra_sources", lambda: False)

    async def no_evidence(*args, **kwargs):
        return None

    async def no_refresh(*args, **kwargs):
        return None

    async def no_start(*args, **kwargs):
        return None

    async def no_stop(*args, **kwargs):
        return None

    monkeypatch.setattr(main.sdcpp_engine, "renderer_evidence", no_evidence)
    monkeypatch.setattr(main.model_setup, "refresh_profile_gate", no_refresh)
    monkeypatch.setattr(main.manager, "start", no_start)
    monkeypatch.setattr(main.manager, "stop", no_stop)
    monkeypatch.setattr(main.manager, "wake", lambda: None)

    gguf = "sdxl_lightning_4step.q4_0.gguf"
    base = "sd_xl_base_1.0.safetensors"
    native_job_id = None
    comfy_job_id = None
    with TestClient(main.app) as client:
        for stale in (base, ""):
            created = client.post(
                "/api/jobs",
                json={
                    "profile": "sdxl_fast",
                    "prompt": "reused recipe on native",
                    "params": {"checkpoint": stale},
                },
            )
            assert created.status_code == 200, created.text
            if native_job_id is None:
                native_job_id = created.json()["id"]
            row = temp_db_for_api.get_job(created.json()["id"])
            assert row["engine"] == "stable_diffusion_cpp"
            assert row["params"]["checkpoint"] == gguf

        unknown = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "bad checkpoint",
                "params": {"checkpoint": "not-a-checkpoint.safetensors"},
            },
        )
        assert unknown.status_code == 400
        assert "checkpoint must be one of" in unknown.text

        project = client.post(
            "/api/studio/projects",
            json={"name": "Engine switch"},
        ).json()
        item = client.post(
            f"/api/studio/projects/{project['id']}/items",
            json={
                "items": [{
                    "kind": "item",
                    "prompt": "studio item after switch",
                    "params": {"checkpoint": base},
                }]
            },
        ).json()["items"][0]
        made = client.post(
            f"/api/studio/projects/{project['id']}/items/{item['id']}/generate",
            json={"profile": "sdxl_fast"},
        )
        assert made.status_code == 200, made.text
        studio_row = temp_db_for_api.get_job(made.json()["id"])
        assert studio_row["engine"] == "stable_diffusion_cpp"
        assert studio_row["params"]["checkpoint"] == gguf

        active["engine"] = engine_setup.COMFYUI
        for stale in (gguf, ""):
            created = client.post(
                "/api/jobs",
                json={
                    "profile": "sdxl_fast",
                    "prompt": "reused recipe on comfy",
                    "params": {"checkpoint": stale},
                },
            )
            assert created.status_code == 200, created.text
            if comfy_job_id is None:
                comfy_job_id = created.json()["id"]
            row = temp_db_for_api.get_job(created.json()["id"])
            assert row["engine"] == "comfyui"
            assert row["params"]["checkpoint"] == base

        unknown_comfy = client.post(
            "/api/jobs",
            json={
                "profile": "sdxl_fast",
                "prompt": "bad checkpoint",
                "params": {"checkpoint": "not-a-checkpoint.safetensors"},
            },
        )
        assert unknown_comfy.status_code == 400
        assert "checkpoint must be one of" in unknown_comfy.text

    with engine_context(engine_setup.COMFYUI):
        comfy_profile = registry.get("sdxl_fast", check_models=False)
        graph, _values = build_workflow(
            comfy_profile,
            "switch-comfy",
            "a quiet harbour",
            "",
            temp_db_for_api.get_job(comfy_job_id)["params"],
            None,
        )
    assert graph["4"]["inputs"]["ckpt_name"] == base

    with engine_context(engine_setup.STABLE_DIFFUSION_CPP):
        native_profile = registry.get("sdxl_fast")
        _kind, direct = sdcpp.request_for_job(
            native_profile,
            {
                "id": "direct-switch",
                "prompt": "a quiet harbour",
                "negative": "",
                "params": {"checkpoint": base},
            },
        )
    assert direct["model"]["models"]["model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )

    submitted = []

    async def submit(self, payload, kind):
        submitted.append((kind, payload))
        return {"id": "switched-native-job", "status": "queued"}

    client_stub = _stub_native_client(submit=submit)
    monkeypatch.setattr(
        "app.jobs.StableDiffusionCppAdapter",
        lambda: _stub_native_adapter(client_stub),
    )
    worker = main.JobManager(registry, main.backends, None)
    asyncio.run(worker._run(temp_db_for_api.get_job(native_job_id)))
    assert submitted
    _kind, payload = submitted[0]
    assert payload["model"]["models"]["model"] == (
        "checkpoints/sdxl_lightning_4step.q4_0.gguf"
    )
    assert payload["lora"] == []


def test_stack_owned_service_exit_proof(tmp_path, monkeypatch):
    from app import stack

    monkeypatch.setattr(stack, "STATE_DIR", tmp_path)
    manager = stack.StackManager()
    service = stack.SERVICES["stable_diffusion_cpp"]
    assert manager.managed_process_recorded("stable_diffusion_cpp") is False
    assert manager.owned_service_exited("stable_diffusion_cpp") is False
    stack._pid_path(service).write_text("99999999")
    assert manager.managed_process_recorded("stable_diffusion_cpp") is True
    assert manager.owned_service_exited("stable_diffusion_cpp") is True
    stack._pid_path(service).unlink()
    assert manager.owned_service_exited("stable_diffusion_cpp") is False
    assert manager.owned_service_exited(
        "stable_diffusion_cpp",
        previously_owned=True,
    ) is True


@pytest.mark.parametrize("how", ["saved", "requested"])
def test_chosen_sdcpp_gets_its_starter_on_a_mac_where_comfyui_is_suggested(
    how, temp_db_for_api, tmp_path, capsys,
):
    from test_t030b_mac_setup import FakeMacRuntime

    from app import cli
    from app.model_setup import ModelSetupCoordinator

    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=FakeMacRuntime(
            tmp_path, action="install_managed", installed=False, running=False,
        ),
        hardware_probe=lambda **_: _mac_facts("26.1", 64 * 1024),
    )
    engine = engine_setup.STABLE_DIFFUSION_CPP
    kwargs = {}
    if how == "saved":
        engine_setup.set_engine_selection(engine)
    else:
        kwargs["engine"] = engine

    preview = asyncio.run(coordinator.preview(**kwargs))

    assert preview["suggested_engine"] == engine_setup.COMFYUI
    assert preview["selected_engine"] == engine
    assert preview["requested_variant_ids"] == ["starter-image-sdxl-4step-sdcpp"]
    cli._print_setup_plan(preview)
    printed = capsys.readouterr().out
    assert "build macos-arm64-metal" in printed
    assert "Model transfer: 2584858432 bytes" in printed
    assert "ComfyUI: managed install" not in printed


def test_python_alternative_is_shown_once_only_when_sdcpp_fits():
    from app.model_setup import ModelSetupCoordinator

    reasons = [
        {
            "code": "python_unavailable",
            "blocking": True,
            "message": "Python 3.12 is missing for managed ComfyUI.",
        },
        {
            "code": "mps_python_unverified",
            "blocking": True,
            "message": "The selected interpreter could not be verified.",
        },
    ]
    fitting = {
        "engines": {
            engine_setup.STABLE_DIFFUSION_CPP: {
                "verdict": "runs_slower",
                "starter_variant_id": "starter-image-sdxl-4step-sdcpp",
                "starter_fit": {"verdict": "recommended"},
            }
        }
    }

    shown = ModelSetupCoordinator._python_reasons_for_engine(
        reasons,
        selected_engine=engine_setup.COMFYUI,
        engine_plan=fitting,
    )
    messages = " ".join(reason["message"] for reason in shown)
    assert messages.count("Or choose stable-diffusion.cpp") == 1
    assert "--engine stable_diffusion_cpp" in messages
    assert "Settings → Models → Local engine" in messages

    for verdict in ("unsupported", "exceeds_specs", "unknown"):
        not_fitting = {
            "engines": {
                engine_setup.STABLE_DIFFUSION_CPP: {
                    "verdict": verdict,
                    "starter_variant_id": "starter-image-sdxl-4step-sdcpp",
                    "starter_fit": {"verdict": "recommended"},
                }
            }
        }
        hidden = ModelSetupCoordinator._python_reasons_for_engine(
            reasons,
            selected_engine=engine_setup.COMFYUI,
            engine_plan=not_fitting,
        )
        assert "Or choose stable-diffusion.cpp" not in " ".join(
            reason["message"] for reason in hidden
        )

    starter_unfit = {
        "engines": {
            engine_setup.STABLE_DIFFUSION_CPP: {
                "verdict": "recommended",
                "starter_variant_id": "starter-image-sdxl-4step-sdcpp",
                "starter_fit": {"verdict": "unsupported"},
            }
        }
    }
    assert "Or choose stable-diffusion.cpp" not in " ".join(
        reason["message"]
        for reason in ModelSetupCoordinator._python_reasons_for_engine(
            reasons,
            selected_engine=engine_setup.COMFYUI,
            engine_plan=starter_unfit,
        )
    )


@pytest.mark.asyncio
async def test_python_uv_alternative_reaches_catalog_cli_and_repair(
    temp_db_for_api,
    tmp_path,
    capsys,
):
    from test_setup_repair import FakeStackManager
    from test_t030b_mac_setup import FakeMacRuntime, _Payload

    from app import cli
    from app.model_setup import ModelSetupCoordinator
    from app.setup_repair import SetupRepairService

    manager = FakeMacRuntime(
        tmp_path,
        action="install_managed",
        installed=False,
        running=False,
    )
    base_plan = manager.plan

    async def missing_python_plan(**kwargs):
        payload = (await base_plan(**kwargs)).as_dict()
        payload["reasons"] = [{
            "code": "mps_python_uv_download_planned",
            "blocking": False,
            "message": "Setup will download Python 3.12 with uv for ComfyUI only.",
        }]
        payload["preflight"]["reasons"] = payload["reasons"]
        return _Payload(payload)

    manager.plan = missing_python_plan
    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=manager,
        hardware_probe=lambda **_: _mac_facts("26.1", 64 * 1024),
    )

    catalog = await coordinator.catalog_public()
    preview = await coordinator.preview()
    for plan in (catalog, preview):
        messages = [
            reason["message"]
            for reason in plan["runtime"]["reasons"]
            if reason["code"] == "mps_python_uv_download_planned"
        ]
        assert len(messages) == 1
        assert "Or choose stable-diffusion.cpp" in messages[0]

    external_coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=manager,
        hardware_probe=lambda **_: _mac_facts("26.1", 64 * 1024),
        external_renderer_configured=True,
    )
    external_plan = await external_coordinator.plan()
    assert external_plan["runtime"]["blocked"] is True
    assert "mps_python_uv_download_planned" not in {
        reason["code"] for reason in external_plan["runtime"]["reasons"]
    }
    assert "mps_python_uv_download_planned" not in {
        reason["code"]
        for reason in external_plan["runtime"]["preflight"]["reasons"]
    }

    cli._print_setup_plan(preview)
    assert "--engine stable_diffusion_cpp" in capsys.readouterr().out

    repair = await SetupRepairService(
        model_setup=coordinator,
        stack_manager=FakeStackManager(),
    ).plan()
    issue = next(
        item
        for item in repair["issues"]
        if item["code"] == "mps_python_uv_download_planned"
    )
    assert "Or choose stable-diffusion.cpp" in issue["message"]


@pytest.mark.asyncio
async def test_selected_sdcpp_hides_python_notice_and_uv_action(
    temp_db_for_api,
    tmp_path,
):
    from test_setup_repair import FakeStackManager
    from test_t030b_mac_setup import FakeMacRuntime, _Payload

    from app.model_setup import ModelSetupCoordinator
    from app.setup_repair import SetupRepairService

    manager = FakeMacRuntime(
        tmp_path,
        action="install_managed",
        installed=False,
        running=False,
    )
    base_plan = manager.plan

    async def missing_python_plan(**kwargs):
        payload = (await base_plan(**kwargs)).as_dict()
        payload["reasons"] = [{
            "code": "mps_python_uv_download_planned",
            "blocking": False,
            "message": "Setup will download Python 3.12 with uv for ComfyUI only.",
        }]
        payload["preflight"]["reasons"] = payload["reasons"]
        return _Payload(payload)

    manager.plan = missing_python_plan
    engine_setup.set_engine_selection(engine_setup.STABLE_DIFFUSION_CPP)
    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=manager,
        hardware_probe=lambda **_: _mac_facts("26.1", 64 * 1024),
    )

    catalog = await coordinator.catalog_public()
    preview = await coordinator.preview()
    assert all(
        reason["code"] != "mps_python_uv_download_planned"
        for plan in (catalog, preview)
        for reason in plan["runtime"]["reasons"]
    )

    repair = await SetupRepairService(
        model_setup=coordinator,
        stack_manager=FakeStackManager(),
    ).plan()
    assert not any("Python 3.12" in issue["message"] for issue in repair["issues"])
    assert not any(
        "Python 3.12" in step
        for action in repair["actions"]
        for step in action["steps"]
    )


SDCPP_STARTER = ("starter-image-sdxl", "starter-image-sdxl-4step-sdcpp")


def _comfy_blocked_coordinator(tmp_path, monkeypatch, *, host: str, free=20_000_000_000):
    """A coordinator on a host where only ComfyUI cannot be set up."""
    from test_model_setup import FakeRuntime
    from test_t030b_mac_setup import FakeMacRuntime

    from app.comfy_runtime import PreflightReason, RuntimePreflight
    from app.model_downloads import CapacityStatus
    from app.model_setup import ModelSetupCoordinator

    if host == "linux":
        manager = FakeRuntime(tmp_path, installed=False)
        manager.preflight = lambda **_: RuntimePreflight(
            ok=False,
            available_bytes=10_000,
            required_bytes=100,
            reasons=(PreflightReason("git_unavailable", True, "Git is required."),),
        )
        facts = _linux_facts(32768)
    else:
        manager = FakeMacRuntime(
            tmp_path, action=None, installed=False, running=False, external=True,
        )
        facts = _mac_facts("26.1", 8 * 1024)
    facts["disk"]["destination_free_bytes"] = free
    facts["disk"]["staging_free_bytes"] = free
    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=manager,
        hardware_probe=lambda **_: facts,
    )
    coordinator.downloads.capacity_probe = (
        lambda path, required: CapacityStatus(required + 100, True)
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    return coordinator


@pytest.mark.parametrize("host", ["linux", "mac"])
def test_comfyui_only_checks_do_not_block_sdcpp_setup(
    host, temp_db_for_api, tmp_path, monkeypatch, capsys,
):
    from test_setup_repair import FakeStackManager

    from app import cli, setup_guidance
    from app.setup_repair import SetupRepairService

    coordinator = _comfy_blocked_coordinator(tmp_path, monkeypatch, host=host)
    engine = engine_setup.STABLE_DIFFUSION_CPP
    engine_setup.set_engine_selection(engine)
    prepared = []

    async def fake_prepare(plan, **_kwargs):
        prepared.append(engine)
        return {"engine": engine, "state": "ready", "action": "reuse_managed"}

    monkeypatch.setattr(coordinator, "_prepare_sdcpp_runtime", fake_prepare)

    preview = asyncio.run(coordinator.preview())

    assert preview["runtime"]["blocked"] is True
    assert preview["blocked"] is False
    assert setup_guidance.runtime_blockers(preview) == []
    cli._print_setup_plan(preview)
    assert "ComfyUI: blocked" not in capsys.readouterr().out

    repair = asyncio.run(SetupRepairService(
        model_setup=coordinator, stack_manager=FakeStackManager(),
    ).plan())
    assert "run_setup" in [action["id"] for action in repair["actions"]]
    assert "git_unavailable" not in {issue["code"] for issue in repair["issues"]}

    asyncio.run(coordinator.confirm(preview_token=preview["token"]))
    assert prepared

    result = asyncio.run(coordinator.operation("install", *SDCPP_STARTER))
    assert result["operation_id"]


def test_sdcpp_setup_does_not_start_comfyui(temp_db_for_api, tmp_path, monkeypatch):
    from test_model_setup import FakeRenderer, FakeRuntime

    from app.model_downloads import CapacityStatus
    from app.model_setup import ModelSetupCoordinator

    facts = _linux_facts(32768)
    facts["disk"]["destination_free_bytes"] = 20_000_000_000
    facts["disk"]["staging_free_bytes"] = 20_000_000_000
    renderer = FakeRenderer("stopped", "running")
    coordinator = ModelSetupCoordinator(
        catalog=load_catalog(),
        runtime_manager=FakeRuntime(tmp_path, installed=True, reachable=False),
        hardware_probe=lambda **_: facts,
        renderer_starter=renderer.start,
        renderer_status=renderer.status,
    )
    coordinator.downloads.capacity_probe = (
        lambda path, required: CapacityStatus(required + 100, True)
    )
    monkeypatch.setattr(coordinator, "_schedule", lambda operation_id: None)
    engine_setup.set_engine_selection(engine_setup.STABLE_DIFFUSION_CPP)

    async def fake_prepare(plan, **_kwargs):
        return {"engine": engine_setup.STABLE_DIFFUSION_CPP, "state": "ready"}

    monkeypatch.setattr(coordinator, "_prepare_sdcpp_runtime", fake_prepare)

    preview = asyncio.run(coordinator.preview())
    assert preview["runtime"]["start"] is True

    result = asyncio.run(coordinator.confirm(preview_token=preview["token"]))

    assert renderer.start_calls == 0
    assert result["start"] is None


def test_model_disk_still_blocks_sdcpp_setup(temp_db_for_api, tmp_path, monkeypatch):
    from app.model_setup import SetupModelError

    coordinator = _comfy_blocked_coordinator(
        tmp_path, monkeypatch, host="linux", free=1_000,
    )
    engine_setup.set_engine_selection(engine_setup.STABLE_DIFFUSION_CPP)

    assert asyncio.run(coordinator.plan())["blocked"] is True
    with pytest.raises(SetupModelError):
        asyncio.run(coordinator.operation("install", *SDCPP_STARTER))


def test_comfyui_checks_still_block_comfyui_setup(
    temp_db_for_api, tmp_path, monkeypatch,
):
    from app.model_setup import SetupModelError

    coordinator = _comfy_blocked_coordinator(
        tmp_path, monkeypatch, host="linux", free=10**12,
    )
    monkeypatch.setattr(
        coordinator,
        "_fit",
        lambda facts, variant: {
            "verdict": "recommended",
            "selected_variant_id": variant.id,
            "fallback_variant_ids": [],
            "reasons": [],
            "metrics": {},
            "evaluated_variant_id": variant.id,
        },
    )

    preview = asyncio.run(coordinator.preview(engine=engine_setup.COMFYUI))
    assert preview["blocked"] is True
    with pytest.raises(SetupModelError) as confirmed:
        asyncio.run(coordinator.confirm(
            engine=engine_setup.COMFYUI, preview_token=preview["token"],
        ))
    assert confirmed.value.code == "SETUP_BLOCKED"
    with pytest.raises(SetupModelError) as installed:
        asyncio.run(coordinator.operation(
            "install", "starter-image-sdxl", "starter-image-sdxl-4step",
        ))
    assert installed.value.code == "RUNTIME_BLOCKED"


def test_cli_setup_plan_for_sdcpp_works_before_the_database_exists(
    temp_db_for_api, tmp_path, monkeypatch, capsys,
):
    from app import cli

    coordinator = _comfy_blocked_coordinator(tmp_path, monkeypatch, host="linux")
    monkeypatch.setattr(cli, "_model_coordinator", lambda: coordinator)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "fresh.db")

    code = cli.main(["setup", "--plan", "--engine", "stable_diffusion_cpp"])

    assert code == 0
    assert "stable-diffusion.cpp: managed install" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["saved", "requested"])
@pytest.mark.parametrize(
    ("engine", "variant_id"),
    [
        (engine_setup.COMFYUI, "starter-image-sdxl-4step-sdcpp"),
        (engine_setup.STABLE_DIFFUSION_CPP, "starter-image-sdxl-4step"),
    ],
)
def test_setup_rejects_a_model_for_another_engine(
    how, engine, variant_id, temp_db_for_api, tmp_path, monkeypatch,
):
    from app.model_setup import SetupModelError

    coordinator = _comfy_blocked_coordinator(tmp_path, monkeypatch, host="linux")
    kwargs = {"variant_ids": [variant_id]}
    if how == "saved":
        engine_setup.set_engine_selection(engine)
    else:
        kwargs["engine"] = engine

    for call in (coordinator.preview, coordinator.confirm):
        with pytest.raises(SetupModelError) as exc:
            asyncio.run(call(**kwargs))
        assert exc.value.code == "VARIANT_ENGINE_UNSUPPORTED"


async def _sdcpp_write_extract(temp_db_for_api, monkeypatch, job_id, plan, payload):
    from app.jobs import JobManager

    temp_db_for_api.create_job({
        "id": job_id,
        "profile": "flux3_edit",
        "prompt": "x",
        "status": "running",
        "policy_rating": "public",
        "policy_origin": "core",
        "backend": "local",
        "mode": "local",
        "params": {
            "region_edit": plan,
            "extract": {"target": "x", "name": "X", "item_id": "i"},
        },
    })

    def fake_decode(completed_job, directory):
        path = Path(directory) / "gen.png"
        path.write_bytes(payload)
        return [path], {}

    monkeypatch.setattr("app.jobs.decode_media_result", fake_decode)
    worker = JobManager(None, None, None)
    return await worker._write_sdcpp_outputs(job_id, {"status": "completed"})


@pytest.mark.asyncio
async def test_sdcpp_writer_applies_extraction_cut_out(temp_db_for_api, monkeypatch):
    import io

    from PIL import Image

    from app import postprocess
    from app import region_edit as edit_module

    plan = {
        "source_upload_id": "unused",
        "box": [0, 0, 100, 80],
        "inner": [10, 10, 90, 70],
        "crop_size": [200, 160],
        "source_size": [400, 300],
    }
    buffer = io.BytesIO()
    Image.new("RGB", tuple(plan["crop_size"]), (200, 200, 200)).save(buffer, "PNG")
    monkeypatch.setattr(
        postprocess, "cut_out_image",
        lambda image: Image.new("RGBA", image.size, (10, 20, 30, 255)),
    )
    monkeypatch.setattr(
        edit_module, "composite",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("composite called")),
    )
    outputs = await _sdcpp_write_extract(
        temp_db_for_api, monkeypatch, "sdcpp-extract", plan, buffer.getvalue()
    )
    assert outputs[0].endswith(".png")
    with Image.open(config.OUTPUT_DIR / outputs[0]) as out:
        assert out.mode == "RGBA"
        assert out.size == (100, 80)
        assert out.width * out.height < plan["source_size"][0] * plan["source_size"][1]


@pytest.mark.asyncio
async def test_sdcpp_writer_fails_extraction_when_nothing_isolated(
    temp_db_for_api, monkeypatch,
):
    import io

    from PIL import Image

    from app import postprocess, studio_extract

    plan = {
        "source_upload_id": "unused",
        "box": [0, 0, 100, 80],
        "inner": [10, 10, 90, 70],
        "crop_size": [200, 160],
        "source_size": [400, 300],
    }
    buffer = io.BytesIO()
    Image.new("RGB", tuple(plan["crop_size"]), (200, 200, 200)).save(buffer, "PNG")
    monkeypatch.setattr(
        postprocess, "cut_out_image",
        lambda image: Image.new("RGBA", image.size, (0, 0, 0, 0)),
    )
    with pytest.raises(studio_extract.ExtractError, match="Nothing was isolated"):
        await _sdcpp_write_extract(
            temp_db_for_api, monkeypatch, "sdcpp-extract-empty", plan, buffer.getvalue()
        )
    output_dir = config.OUTPUT_DIR / "sdcpp-extract-empty"
    assert not list(output_dir.rglob("*")) if output_dir.exists() else True
