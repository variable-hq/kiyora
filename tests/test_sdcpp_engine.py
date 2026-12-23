from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace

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
    assert payload["lora"] == [{"path": "loras/l1.safetensors", "multiplier": 0.7}]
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
    (tmp_path / "models").mkdir()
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
    assert payload["model"]["models"]["model"] == "checkpoints/sd_xl_base_1.0.safetensors"
