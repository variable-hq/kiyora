from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app import hardware, sysmon
from app.model_catalog import Bundle, Catalog, License, Requirements, Variant, load_catalog

FIXTURE = Path(__file__).parent / "fixtures" / "model_fit_contract.json"
CATALOG_PATH = Path(__file__).parents[1] / "models" / "catalog.json"


def _set_path(payload: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    target = payload
    for part in parts[:-1]:
        target = target[part]
    target[parts[-1]] = value


def _variant(
    identifier: str,
    requirement: dict[str, Any],
    fallbacks: tuple[str, ...] = (),
) -> Variant:
    return Variant(
        id=identifier,
        name="SDXL Lightning" if identifier == "starter-image-sdxl" else "SSD-1B Lite",
        default=True,
        repository="owner/project",
        revision="0" * 40,
        auth="none",
        gated=False,
        license=License("license", "License", "https://example.com/license"),
        source_bytes_total=requirement["source_bytes_total"],
        disk_bytes_total=requirement["disk_bytes_total"],
        requirements=Requirements(
            requirement["vram_min_mib"],
            requirement["vram_recommended_mib"],
            requirement["ram_min_mib"],
            requirement.get("ram_recommended_mib"),
            tuple(requirement["compatible_backends"]),
            ("linux",),
            ("x86_64",),
        ),
        artifacts=(),
        profiles=(),
        fallback_variant_ids=fallbacks,
        notes=None,
    )


def _synthetic_catalog(case: dict[str, Any], requirement: dict[str, Any]) -> Catalog:
    fallbacks: tuple[str, ...] = ()
    variants = []
    if case.get("fallback"):
        fallback = case["fallback"]
        fallback_requirement = {
            "source_bytes_total": fallback["source_bytes_total"],
            "disk_bytes_total": fallback["disk_bytes_total"],
            "vram_min_mib": fallback["vram_min_mib"],
            "vram_recommended_mib": fallback["vram_recommended_mib"],
            "ram_min_mib": fallback["ram_min_mib"],
            "ram_recommended_mib": fallback.get("ram_recommended_mib"),
            "compatible_backends": fallback["compatible_backends"],
        }
        fallbacks = (fallback["id"],)
        variants.append(_variant(fallback["id"], fallback_requirement))
    primary = _variant("starter-image-sdxl", requirement, fallbacks)
    variants.insert(0, primary)
    return Catalog(
        1,
        "2026-12-16T00:00:00Z",
        (Bundle("bundle", "Bundle", "image", True, "Synthetic", tuple(variants)),),
    )


def _fixture_case(case_id: str) -> tuple[dict[str, Any], dict[str, Any], Catalog]:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    case = next(case for case in fixture["cases"] if case["id"] == case_id)
    facts = deepcopy(fixture["hardware"])
    for dotted, value in case["override"].items():
        _set_path(facts, dotted, value)
    catalog = (
        load_catalog(CATALOG_PATH)
        if case_id == "catalog-sdxl-to-ssd1b-5gib"
        else _synthetic_catalog(case, deepcopy(fixture["requirement"]))
    )
    return case, facts, catalog


@pytest.mark.parametrize(
    "case_id",
    [
        "recommended",
        "minimum-vram",
        "minimum-ram",
        "below-minimum-ram-with-viable-fallback",
        "unknown-runtime-does-not-preselect",
        "confirmed-missing-backend",
        "destination-disk-hard-block",
        "inaccessible-target-hard-block",
        "catalog-sdxl-to-ssd1b-5gib",
    ],
)
def test_fit_evaluator_matches_pinned_contract(case_id: str):
    case, facts, catalog = _fixture_case(case_id)
    result = hardware.evaluate_fit(facts, case["evaluated_variant_id"], catalog=catalog)

    assert result["verdict"] == case["verdict"]
    assert result["evaluated_variant_id"] == case["evaluated_variant_id"]
    expected_selected = (
        None
        if case["verdict"] in {"unsupported", "exceeds_specs"}
        else case.get("selected_variant_id", case["evaluated_variant_id"])
    )
    assert result["selected_variant_id"] == expected_selected
    assert result["fallback_variant_ids"] == (
        list(catalog.variant(case["evaluated_variant_id"])[1].fallback_variant_ids)
    )
    expected_codes = list(case["reason_codes"])
    if case_id == "below-minimum-ram-with-viable-fallback":
        expected_codes.append({
            "code": "ram_below_recommended",
            "detected": 12288,
            "required": 16384,
            "blocking": False,
            "message": "RAM meets the minimum but not the comfortable target.",
        })
    elif case_id == "catalog-sdxl-to-ssd1b-5gib":
        expected_codes.append({
            "code": "vram_below_recommended",
            "detected": 5120,
            "required": 6144,
            "blocking": False,
            "message": "VRAM is below the recommended amount.",
        })
    assert [
        {
            key: reason[key]
            for key in ("code", "detected", "required", "blocking", "message")
        }
        for reason in result["reasons"]
    ] == expected_codes
    assert {
        "ram_total_mib",
        "ram_available_mib",
        "unified_memory_total_mib",
        "unified_memory_available_mib",
        "vram_total_mib",
        "vram_free_mib",
        "destination_free_bytes",
        "staging_free_bytes",
    } == result["metrics"].keys()


def test_real_catalog_fallback_order_is_preserved_at_five_gib():
    case, facts, catalog = _fixture_case("catalog-sdxl-to-ssd1b-5gib")

    result = hardware.evaluate_fit(facts, case["evaluated_variant_id"], catalog=catalog)

    assert result["verdict"] == "runs_slower"
    assert result["selected_variant_id"] == "starter-image-ssd-1b"
    assert result["fallback_variant_ids"] == ["starter-image-ssd-1b"]
    assert [reason["code"] for reason in result["reasons"]] == [
        "primary_below_minimum_vram",
        "fallback_selected",
        "vram_below_recommended",
    ]


@pytest.mark.parametrize(
    ("total_mib", "variant_id", "verdict"),
    [
        (8188, "starter-image-sdxl-4step", "recommended"),
        # Video 5B needs 8192 MiB minimum, so an 8 GB card must not need an override.
        (8188, "starter-video-wan22-ti2v-5b", "runs_slower"),
        (7680, "starter-image-sdxl-4step", "runs_slower"),
    ],
)
def test_vram_thresholds_allow_the_driver_reporting_gap(total_mib, variant_id, verdict):
    _, facts, _ = _fixture_case("catalog-sdxl-to-ssd1b-5gib")
    facts["runtime"]["cuda"]["vram_total_mib"] = total_mib
    facts["ram_total_mib"] = facts["ram_available_mib"] = 65536
    facts["disk"]["destination_free_bytes"] = facts["disk"]["staging_free_bytes"] = 10**12

    result = hardware.evaluate_fit(facts, variant_id, catalog=load_catalog(CATALOG_PATH))

    assert result["verdict"] == verdict


def test_available_memory_does_not_replace_total_capacity():
    _, facts, catalog = _fixture_case("recommended")
    facts["runtime"]["cuda"]["vram_free_mib"] = 1024
    facts["ram_available_mib"] = 1024

    result = hardware.evaluate_fit(facts, "starter-image-sdxl", catalog=catalog)

    assert result["verdict"] == "recommended"
    assert result["selected_variant_id"] == "starter-image-sdxl"
    assert [reason["code"] for reason in result["reasons"]] == []


def test_unknown_runtime_and_disk_are_nonblocking_uncertainty():
    _, facts, catalog = _fixture_case("recommended")
    facts["runtime"]["cuda"].update({
        "state": "unknown",
        "version": None,
        "gpu_name": None,
        "vram_total_mib": None,
        "vram_free_mib": None,
    })
    facts["disk"]["destination_free_bytes"] = None

    result = hardware.evaluate_fit(facts, "starter-image-sdxl", catalog=catalog)

    assert result["verdict"] == "exceeds_specs"
    assert result["selected_variant_id"] is None
    assert any(reason["code"] == "runtime_unknown" for reason in result["reasons"])
    assert any(reason["code"] == "destination_disk_unknown" for reason in result["reasons"])
    assert not any(reason["blocking"] for reason in result["reasons"])


def test_unknown_probe_dimensions_do_not_recommend():
    _, facts, catalog = _fixture_case("recommended")
    facts["os"] = None
    facts["arch"] = None
    facts["disk"]["destination_writable"] = None
    facts["disk"]["staging_free_bytes"] = None

    result = hardware.evaluate_fit(facts, "starter-image-sdxl", catalog=catalog)

    assert result["verdict"] == "exceeds_specs"
    assert result["selected_variant_id"] is None
    assert {
        "os_unknown",
        "architecture_unknown",
        "destination_writable_unknown",
        "staging_disk_unknown",
    } <= {reason["code"] for reason in result["reasons"]}
    assert not any(reason["blocking"] for reason in result["reasons"])


def test_probe_hardware_keeps_facts_separate_from_fit(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(hardware, "_macos_memory_snapshot", lambda: 32768)
    monkeypatch.setattr(hardware.sysmon, "gpu_snapshot", lambda: {
        "name": "GPU",
        "vram_total_mb": 8192,
        "vram_used_mb": 1024,
    })
    monkeypatch.setattr(hardware, "_rocm_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_vulkan_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_cuda_runtime", lambda: {
        "state": "compatible",
        "version": "12.6",
        "gpu_name": "GPU",
        "vram_total_mib": 8192,
        "vram_free_mib": 7168,
    })
    monkeypatch.setattr(hardware.sysmon, "disk_snapshot", lambda path: {
        "total_bytes": 50_000_000_000,
        "used_bytes": 10_000_000_000,
        "free_bytes": 40_000_000_000,
    })

    facts = hardware.probe_hardware(
        models_root=tmp_path / "models",
        staging_root=tmp_path / "cache",
    )

    assert facts["os"] == "macos"
    assert facts["arch"] == "arm64"
    assert facts["runtime"]["cuda"]["state"] == "compatible"
    assert facts["runtime"]["cuda"]["vram_total_mib"] == 8192
    assert facts["runtime"]["cuda"]["vram_free_mib"] == 7168
    assert facts["ram_total_mib"] == 32768
    assert facts["ram_available_mib"] is None
    assert facts["disk"]["destination_free_bytes"] == 40_000_000_000
    assert facts["disk"]["staging_writable"] is True
    assert "verdict" not in facts


def test_memory_probe_preserves_windows_zero_available(monkeypatch):
    monkeypatch.setattr(hardware.os, "name", "nt")

    class Kernel32:
        @staticmethod
        def GlobalMemoryStatusEx(pointer):
            pointer._obj.total_physical = 16384 * 1024 * 1024
            pointer._obj.available_physical = 0
            return 1

    monkeypatch.setattr(
        hardware.ctypes,
        "WinDLL",
        lambda _name: Kernel32(),
        raising=False,
    )

    memory = hardware._memory_probe()

    assert memory == {"total_mb": 16384, "available_mb": 0}


def test_memory_probe_reports_unavailable_legacy_zero_sample_as_unknown(monkeypatch):
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hardware.sysmon, "memory_snapshot", lambda: {
        "total_mb": 0,
        "available_mb": 0,
    })

    assert hardware._memory_probe() == {
        "total_mb": None,
        "available_mb": None,
    }


def test_memory_probe_preserves_measured_zero_available(monkeypatch):
    monkeypatch.setattr(hardware.os, "name", "posix")
    monkeypatch.setattr(hardware.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hardware.sysmon, "memory_snapshot", lambda: {
        "total_mb": 16384,
        "available_mb": 0,
    })

    assert hardware._memory_probe() == {
        "total_mb": 16384,
        "available_mb": 0,
    }


def test_path_facts_require_directory_and_search_access(monkeypatch, tmp_path):
    model_file = tmp_path / "models"
    model_file.write_text("not a directory", encoding="utf-8")
    assert hardware._path_facts(model_file)["destination_writable"] is False
    assert hardware._path_facts(model_file / "checkpoints")["destination_writable"] is False

    model_dir = tmp_path / "new" / "models"
    monkeypatch.setattr(hardware.sysmon, "disk_snapshot", lambda path: {
        "free_bytes": 1234,
    })
    monkeypatch.setattr(
        hardware.os,
        "access",
        lambda path, mode: path == tmp_path and mode == hardware.os.W_OK | hardware.os.X_OK,
    )
    facts = hardware._path_facts(model_dir)
    assert facts["destination_free_bytes"] == 1234
    assert facts["destination_writable"] is True


def test_probe_checks_destination_and_staging_independently(monkeypatch, tmp_path):
    monkeypatch.setattr(hardware, "_memory_probe", lambda: {
        "total_mb": 32768,
        "available_mb": 20480,
    })
    monkeypatch.setattr(hardware, "_cuda_runtime", lambda: {
        "state": "unknown",
        "version": None,
        "gpu_name": None,
        "vram_total_mib": None,
        "vram_free_mib": None,
    })
    monkeypatch.setattr(hardware, "_rocm_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    monkeypatch.setattr(hardware, "_vulkan_runtime", lambda: {
        "state": "unknown",
        "version": None,
    })
    roots = {
        "destination": tmp_path / "models",
        "staging": tmp_path / "staging",
    }

    def path_facts(path):
        if Path(path) == roots["destination"]:
            return {"destination_free_bytes": 10_000, "destination_writable": True}
        return {"destination_free_bytes": 9_000, "destination_writable": False}

    monkeypatch.setattr(hardware, "_path_facts", path_facts)
    facts = hardware.probe_hardware(
        models_root=roots["destination"],
        staging_root=roots["staging"],
    )

    assert facts["disk"]["destination_writable"] is True
    assert facts["disk"]["destination_free_bytes"] == 10_000
    assert facts["disk"]["staging_writable"] is False
    assert facts["disk"]["staging_free_bytes"] == 9_000


class _Result:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_runtime_probes_require_device_and_driver_evidence(monkeypatch):
    monkeypatch.setattr(hardware.sysmon, "gpu_snapshot", lambda: {
        "name": "RTX 4060",
        "vram_total_mb": 8192,
        "vram_used_mb": 1024,
    })
    monkeypatch.setattr(hardware.shutil, "which", lambda command: f"/usr/bin/{command}")

    def run(args, **kwargs):
        if args[:2] == ["nvidia-smi", "-q"]:
            return _Result(
                stdout="<nvidia_smi_log><attached_gpus>1</attached_gpus>"
                "<cuda_version>12.6</cuda_version></nvidia_smi_log>",
            )
        if args[0] == "rocm-smi":
            return _Result(stdout="GPU[0] Card series: Radeon\nDriver version: 6.8")
        if args[0] == "vulkaninfo":
            return _Result(stdout="Vulkan Instance Version: 1.3.290\nDevices:\nGPU0:")
        raise AssertionError(args)

    monkeypatch.setattr(hardware.subprocess, "run", run)
    assert hardware._cuda_runtime()["state"] == "compatible"
    assert hardware._rocm_runtime()["state"] == "compatible"
    assert hardware._vulkan_runtime()["state"] == "compatible"

    monkeypatch.setattr(hardware.subprocess, "run", lambda args, **kwargs: _Result(
        returncode=0,
        stdout="utility version 1.0",
    ))
    assert hardware._cuda_runtime()["state"] == "unknown"
    assert hardware._rocm_runtime()["state"] == "unknown"
    assert hardware._vulkan_runtime()["state"] == "unknown"


def test_runtime_specific_no_device_and_generic_failure_are_distinct(monkeypatch):
    monkeypatch.setattr(hardware.sysmon, "gpu_snapshot", lambda: {
        "name": "RTX 4060",
        "vram_total_mb": 8192,
        "vram_used_mb": 1024,
    })
    monkeypatch.setattr(hardware.shutil, "which", lambda command: f"/usr/bin/{command}")
    monkeypatch.setattr(hardware.subprocess, "run", lambda args, **kwargs: _Result(
        returncode=9,
        stderr="No devices were found",
    ))
    assert hardware._cuda_runtime()["state"] == "missing"
    assert hardware._rocm_runtime()["state"] == "unknown"
    assert hardware._vulkan_runtime()["state"] == "unknown"

    monkeypatch.setattr(hardware.subprocess, "run", lambda args, **kwargs: _Result(
        returncode=1,
        stderr="driver command failed",
    ))
    assert hardware._cuda_runtime()["state"] == "unknown"


def test_cuda_probe_checks_no_device_without_inventory(monkeypatch):
    monkeypatch.setattr(hardware.sysmon, "gpu_snapshot", lambda: None)
    monkeypatch.setattr(
        hardware.shutil,
        "which",
        lambda command: "/usr/bin/nvidia-smi" if command == "nvidia-smi" else None,
    )
    monkeypatch.setattr(
        hardware.subprocess,
        "run",
        lambda args, **kwargs: _Result(
            returncode=9,
            stderr="No devices were found",
        ),
    )

    result = hardware._cuda_runtime()

    assert result["state"] == "missing"
    assert result["gpu_name"] is None
    assert result["vram_total_mib"] is None


@pytest.mark.parametrize(
    ("attached_count", "cuda_version", "expected"),
    [
        (0, "12.6", "missing"),
        (1, "N/A", "unknown"),
    ],
)
def test_cuda_probe_requires_positive_device_count_and_numeric_version(
    monkeypatch,
    attached_count,
    cuda_version,
    expected,
):
    monkeypatch.setattr(hardware.sysmon, "gpu_snapshot", lambda: None)
    monkeypatch.setattr(hardware.shutil, "which", lambda command: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(
        hardware.subprocess,
        "run",
        lambda args, **kwargs: _Result(
            stdout=(
                "<nvidia_smi_log>"
                f"<attached_gpus>{attached_count}</attached_gpus>"
                f"<cuda_version>{cuda_version}</cuda_version>"
                "</nvidia_smi_log>"
            ),
        ),
    )

    result = hardware._cuda_runtime()

    assert result["state"] == expected
    assert result["version"] is None


def test_incompatible_is_confirmed_unavailable_backend():
    _, facts, catalog = _fixture_case("recommended")
    facts["runtime"]["cuda"]["state"] = "incompatible"

    result = hardware.evaluate_fit(facts, "starter-image-sdxl", catalog=catalog)

    assert result["verdict"] == "unsupported"
    assert result["selected_variant_id"] is None
    assert result["reasons"] == [{
        "code": "no_compatible_backend",
        "detected": "none",
        "required": ["cuda"],
        "blocking": True,
        "message": "No compatible backend is available.",
    }]


def test_real_disk_shortfall_selects_declared_fallback():
    _, facts, catalog = _fixture_case("catalog-sdxl-to-ssd1b-5gib")
    facts["runtime"]["cuda"].update({
        "vram_total_mib": 8192,
        "vram_free_mib": 7168,
    })
    facts["disk"].update({
        "destination_free_bytes": 5_000_000_000,
        "staging_free_bytes": 5_000_000_000,
    })

    result = hardware.evaluate_fit(
        facts,
        "starter-image-sdxl-4step",
        catalog=catalog,
    )
    _, primary = catalog.variant("starter-image-sdxl-4step")
    primary_result = hardware._variant_result(facts, primary)

    assert result["verdict"] == "recommended"
    assert result["selected_variant_id"] == "starter-image-ssd-1b"
    assert [reason["code"] for reason in result["reasons"]] == [
        "insufficient_destination_disk",
        "fallback_selected",
    ]
    assert all(not reason["blocking"] for reason in result["reasons"])
    assert primary_result["verdict"] == "unsupported"
    assert primary_result["reasons"] == [{
        "code": "insufficient_destination_disk",
        "detected": 5_000_000_000,
        "required": 6_938_040_682,
        "blocking": True,
        "message": "Fresh installed files do not fit on the destination.",
    }]


def test_shared_writability_block_prevents_disk_fallback():
    _, facts, catalog = _fixture_case("catalog-sdxl-to-ssd1b-5gib")
    facts["runtime"]["cuda"].update({
        "vram_total_mib": 8192,
        "vram_free_mib": 7168,
    })
    facts["disk"].update({
        "destination_free_bytes": 5_000_000_000,
        "staging_free_bytes": 5_000_000_000,
        "destination_writable": False,
    })

    result = hardware.evaluate_fit(
        facts,
        "starter-image-sdxl-4step",
        catalog=catalog,
    )

    assert result["verdict"] == "unsupported"
    assert result["selected_variant_id"] is None
    assert [reason["code"] for reason in result["reasons"]] == [
        "destination_not_writable",
        "insufficient_destination_disk",
    ]


def test_disk_fallback_preserves_selected_slowdown_warning():
    _, facts, catalog = _fixture_case("catalog-sdxl-to-ssd1b-5gib")
    facts["runtime"]["cuda"].update({
        "vram_total_mib": 5120,
        "vram_free_mib": 4608,
    })
    facts["disk"].update({
        "destination_free_bytes": 5_000_000_000,
        "staging_free_bytes": 5_000_000_000,
    })

    result = hardware.evaluate_fit(
        facts,
        "starter-image-sdxl-4step",
        catalog=catalog,
    )

    assert result["verdict"] == "runs_slower"
    assert result["selected_variant_id"] == "starter-image-ssd-1b"
    assert [reason["code"] for reason in result["reasons"]] == [
        "insufficient_destination_disk",
        "fallback_selected",
        "vram_below_recommended",
    ]


def test_missing_plus_unknown_backends_stays_uncertain():
    _, facts, catalog = _fixture_case("recommended")
    _, primary = catalog.variant("starter-image-sdxl")
    primary = replace(
        primary,
        requirements=replace(primary.requirements, backends=("cuda", "rocm")),
    )
    multi = Catalog(
        catalog.schema_version,
        catalog.generated_at,
        (
            Bundle(
                "bundle",
                "Bundle",
                "image",
                True,
                "Synthetic",
                (primary,),
            ),
        ),
    )
    facts["runtime"]["cuda"]["state"] = "missing"
    facts["runtime"]["rocm"]["state"] = "unknown"

    result = hardware.evaluate_fit(facts, "starter-image-sdxl", catalog=multi)

    assert result["verdict"] == "exceeds_specs"
    assert result["selected_variant_id"] is None
    assert [reason["code"] for reason in result["reasons"]] == ["runtime_unknown"]


@pytest.mark.parametrize(
    ("ram_total_mib", "fits"), [(98304, True), (24576, False), (None, None)]
)
def test_cpu_offload_plan_reports_ram_need_when_vram_is_too_small(ram_total_mib, fits):
    _, facts, _ = _fixture_case("recommended")
    catalog = load_catalog(CATALOG_PATH)
    facts["runtime"]["cuda"]["vram_total_mib"] = 8192
    facts["ram_total_mib"] = ram_total_mib
    facts["disk"]["destination_free_bytes"] = 10**12
    facts["disk"]["staging_free_bytes"] = 10**12
    wan = catalog.variant("starter-video-wan22-t2v-14b")[1]
    wan = replace(wan, fallback_variant_ids=())

    result = hardware.evaluate_fit(facts, wan, catalog=catalog)

    plan = result["cpu_offload"]
    assert result["verdict"] == "exceeds_specs"
    assert plan["fits"] is fits
    expected = -(-wan.disk_bytes_total // 2**20) * hardware.CPU_WEIGHT_RAM_FACTOR
    assert plan["estimated_ram_mib"] == expected + hardware.CPU_RAM_HEADROOM_MIB


def test_cpu_offload_plan_is_absent_when_gpu_fits_or_fallback_is_selected():
    _, facts, _ = _fixture_case("recommended")
    catalog = load_catalog(CATALOG_PATH)
    assert hardware.evaluate_fit(
        facts, "starter-image-sdxl-4step", catalog=catalog
    )["cpu_offload"] is None

    _, facts, catalog = _fixture_case("catalog-sdxl-to-ssd1b-5gib")
    result = hardware.evaluate_fit(facts, "starter-image-sdxl-4step", catalog=catalog)
    assert result["selected_variant_id"] == "starter-image-ssd-1b"
    assert result["cpu_offload"] is None


def test_sysmon_disk_snapshot_and_existing_snapshot_shape(tmp_path, monkeypatch):
    path = tmp_path / "disk"
    path.mkdir()
    disk = sysmon.disk_snapshot(path)
    assert disk is not None
    assert {"total_bytes", "used_bytes", "free_bytes"} == disk.keys()

    monkeypatch.setattr(sysmon, "gpu_snapshot", lambda: None)
    monkeypatch.setattr(sysmon, "memory_snapshot", lambda: {"total_mb": 1})
    snapshot = sysmon.snapshot(ttl=0)
    assert set(snapshot) == {"gpu", "gpu_status", "ram", "cpu", "sampled_at"}
    assert "hardware" not in snapshot
