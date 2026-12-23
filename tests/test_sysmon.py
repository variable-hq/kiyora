from __future__ import annotations

from app import sysmon


def test_parse_gpu_line():
    row = sysmon.parse_gpu_line(
        "NVIDIA GeForce RTX 4060, 78 %, 7914 MiB, 8188 MiB, 54, [N/A], 2775 MHz"
    )
    assert row is not None
    assert row["name"] == "NVIDIA GeForce RTX 4060"
    assert row["util_pct"] == 78
    assert row["vram_used_mb"] == 7914
    assert row["vram_total_mb"] == 8188
    assert row["temp_c"] == 54
    assert row["power_w"] is None
    assert row["clock_mhz"] == 2775


def test_parse_gpu_line_rejects_noise():
    assert sysmon.parse_gpu_line("") is None
    assert sysmon.parse_gpu_line("not a gpu") is None


def test_memory_snapshot(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "\n".join(
            [
                "MemTotal:       20480000 kB",
                "MemFree:         1024000 kB",
                "MemAvailable:    5120000 kB",
                "SwapTotal:       8192000 kB",
                "SwapFree:        4096000 kB",
            ]
        ),
        encoding="utf-8",
    )
    ram = sysmon.memory_snapshot(meminfo)
    assert ram["total_mb"] == 20000
    assert ram["used_mb"] == 15000
    assert ram["available_mb"] == 5000
    assert ram["used_pct"] == 75.0
    assert ram["swap_total_mb"] == 8000
    assert ram["swap_used_mb"] == 4000


def test_snapshot_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(sysmon.shutil, "which", lambda _: None)
    monkeypatch.setattr(sysmon.os.path, "exists", lambda _: False)
    monkeypatch.setattr(sysmon, "memory_snapshot", lambda *a, **k: {
        "total_mb": 1000, "used_mb": 250, "available_mb": 750,
        "used_pct": 25.0, "swap_total_mb": 0, "swap_used_mb": 0,
    })
    data = sysmon.snapshot(ttl=0)
    assert data["gpu"] is None
    assert data["gpu_status"] == "absent"
    assert data["ram"]["used_mb"] == 250
    assert data["cpu"]["cores"] >= 1
    assert "sampled_at" in data


def test_snapshot_flags_a_gpu_that_should_be_readable(monkeypatch):
    monkeypatch.setattr(sysmon, "gpu_snapshot", lambda: None)
    monkeypatch.setattr(sysmon.shutil, "which", lambda _: "/usr/bin/nvidia-smi")
    assert sysmon.snapshot(ttl=0)["gpu_status"] == "error"


def test_memory_snapshot_on_macos(monkeypatch):
    outputs = {
        "hw.memsize": f"{16 * 1024**3}\n",
        "vm.swapusage": "total = 2048.00M  used = 512.00M  free = 1536.00M\n",
        "vm_stat": (
            "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
            "Pages free:                                1000.\n"
            "Pages wired down:                        131072.\n"
            '"Translation faults":                       999.\n'
            "Pages purgeable:                          65536.\n"
            "Anonymous pages:                         327680.\n"
            "Pages occupied by compressor:             65536.\n"
        ),
    }
    monkeypatch.setattr(sysmon.sys, "platform", "darwin")
    monkeypatch.setattr(sysmon, "_command_output", lambda *command: outputs[command[-1]])

    ram = sysmon.memory_snapshot()

    assert (ram["total_mb"], ram["used_mb"], ram["available_mb"]) == (16384, 7168, 9216)
    assert ram["used_pct"] == 43.8
    assert (ram["swap_total_mb"], ram["swap_used_mb"]) == (2048, 512)

    outputs["vm_stat"] = ""
    assert sysmon.memory_snapshot()["total_mb"] == 0


def test_command_output_is_not_localized(monkeypatch):
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")

    assert sysmon._command_output("sh", "-c", "echo $LC_ALL") == "C\n"


def test_system_endpoint(temp_db_for_api, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    monkeypatch.setattr(main.sysmon, "snapshot", lambda: {
        "gpu": {"name": "RTX 4060", "util_pct": 80, "vram_used_mb": 7000,
                "vram_total_mb": 8188, "temp_c": 60, "power_w": 100.0,
                "clock_mhz": 2700},
        "ram": {"total_mb": 20000, "used_mb": 15000, "available_mb": 5000,
                "used_pct": 75.0, "swap_total_mb": 0, "swap_used_mb": 0},
        "cpu": {"cores": 8, "load_1m": 1.2, "load_5m": 1.0, "load_15m": 0.9},
        "sampled_at": 0,
    })
    with TestClient(main.app) as client:
        response = client.get("/api/system")
    assert response.status_code == 200
    body = response.json()
    assert body["gpu"]["vram_used_mb"] == 7000
    assert body["ram"]["used_pct"] == 75.0
