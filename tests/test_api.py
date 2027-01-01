from __future__ import annotations

import io
import json
from pathlib import Path

from fastapi.testclient import TestClient


def test_app_boots_and_profiles(temp_db_for_api, monkeypatch):
    from app.main import app

    with TestClient(app) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "Kiyora" in response.text
        assert 'Kiyora v' in response.text
        assert '/static/app.js?v=' in response.text
        assert 'id="view-switch"' in response.text
        assert 'id="mode-switch"' not in response.text
        assert 'id="mode-local"' not in response.text
        assert 'id="mode-paid"' not in response.text
        assert 'id="paid-backend-list"' in response.text
        assert 'id="paid-confirm"' in response.text
        assert 'id="paid-ledger"' in response.text

        profiles = client.get("/api/profiles").json()["profiles"]
        assert {p["id"] for p in profiles} >= {"sdxl_fast", "flux3_edit", "remove_bg", "upscale"}
        remove_bg = next(p for p in profiles if p["id"] == "remove_bg")
        assert remove_bg["utility"] == "remove_bg"
        assert remove_bg["prompt_optional"] is True
        assert remove_bg["requires_input"] == "image"
        upscale = next(p for p in profiles if p["id"] == "upscale")
        assert upscale["prompt_optional"] is True
        flux3_edit = next(p for p in profiles if p["id"] == "flux3_edit")
        assert flux3_edit["max_inputs"] == 2

        settings = client.get("/api/settings").json()
        assert "paths" in settings
        assert settings["paid_confirm"] is True

        response = client.post(
            "/api/uploads",
            files={"file": ("note.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        assert response.status_code == 200
        upload = response.json()
        assert upload["kind"] == "file"
        assert client.get(f"/media/inputs/{upload['id']}").status_code == 200
        detail = client.get(f"/api/uploads/{upload['id']}")
        assert detail.status_code == 200
        assert detail.json()["id"] == upload["id"]
        assert client.get("/api/uploads/missing").status_code == 404
        Path(detail.json()["path"]).unlink()
        assert client.get(f"/api/uploads/{upload['id']}").status_code == 404
        assert client.get(f"/media/inputs/{upload['id']}").status_code == 404


def test_compare_view_is_wired(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
        assert 'id="compare-modal"' in html
        assert 'id="compare-tray"' in html
        assert 'id="revise-profile"' in html
        assert 'id="revise-refs"' in html
        assert "/static/compare.js" in html
        assert client.get("/static/compare.js").status_code == 200


def test_missing_job_404(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        assert client.get("/api/jobs/nope").status_code == 404


def test_rated_overlay_setting_round_trip(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        settings = client.get("/api/settings").json()
        assert settings["nsfw_enabled"] is False
        assert settings["paid"]["monthly_usd"] == 10.0
        assert settings["paid"]["job_cap_usd"] == 1.0

        updated = client.put(
            "/api/settings",
            json={"rated_overlay_consent": True},
        )
        assert updated.status_code == 200
        assert updated.json()["nsfw_enabled"] is True
        assert client.get("/api/settings").json()["nsfw_enabled"] is True

        updated = client.put(
            "/api/settings",
            json={"rated_overlay_consent": False},
        )
        assert updated.json()["nsfw_enabled"] is False


def test_paid_budget_round_trip(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        updated = client.put("/api/settings", json={
            "paid_monthly_usd": 5.0,
            "paid_job_cap_usd": 0.5,
            "paid_confirm": False,
        })
        assert updated.status_code == 200
        assert updated.json()["paid_confirm"] is False
        paid = updated.json()["paid"]
        assert paid["monthly_usd"] == 5.0
        assert paid["job_cap_usd"] == 0.5
        assert paid["remaining_usd"] == 5.0

        current = client.get("/api/paid").json()
        assert current["monthly_usd"] == 5.0
        assert current["job_cap_usd"] == 0.5
        assert client.get("/api/settings").json()["paid_confirm"] is False


def test_backend_probe_reports_comfyui(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    class FakeClient:
        async def system_stats(self):
            return {
                "system": {"comfyui_version": "0.48.0"},
                "devices": [{
                    "name": "Fake GPU",
                    "vram_total": 24 * 1024**3,
                    "vram_free": 8 * 1024**3,
                }],
            }

    with TestClient(app) as client:
        monkeypatch.setattr(
            main.backends.backends["local"], "client", lambda: FakeClient()
        )
        response = client.get("/api/backends/local/probe")
        missing = client.get("/api/backends/nope/probe")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["version"] == "0.48.0"
    assert body["device"] == "Fake GPU"
    assert body["vram_total"] == 24 * 1024**3
    assert body["vram_free"] == 8 * 1024**3
    assert isinstance(body["latency_ms"], int)
    assert missing.status_code == 404


def test_backend_probe_reports_a_failure(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    class BrokenClient:
        async def system_stats(self):
            raise RuntimeError("tunnel down")

    with TestClient(app) as client:
        monkeypatch.setattr(
            main.backends.backends["local"], "client", lambda: BrokenClient()
        )
        response = client.get("/api/backends/local/probe")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "tunnel down" in body["error"]
    assert isinstance(body["latency_ms"], int)


def test_paid_profile_rejects_the_local_backend(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(app) as client:
        response = client.post(
            "/api/jobs",
            json={
                "profile": "wan_t2v_paid",
                "prompt": "a paid run",
                "backend": "local",
            },
        )

    assert response.status_code == 400
    assert "paid backend" in response.json()["detail"].lower()


def _write_backends(tmp_path, monkeypatch, backends):
    from app import config

    path = tmp_path / "backends.json"
    path.write_text(
        json.dumps({"default": backends[0]["id"], "backends": backends}),
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "BACKENDS_FILE", path)
    return path


def test_unmetered_remote_standard_profile_ignores_legacy_overlay_opt_in(
    temp_db_for_api, tmp_path, monkeypatch
):
    import app.main as main
    from app.main import app

    _write_backends(tmp_path, monkeypatch, [
        {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
        {
            "id": "remote", "label": "Remote", "kind": "remote",
            "url": "http://127.0.0.1:9", "check_models": False,
            "enabled": True, "nsfw_allowed": False,
        },
    ])
    with TestClient(app) as client:
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        client.put("/api/settings", json={"nsfw_enabled": True})
        response = client.post("/api/jobs", json={
            "profile": "sdxl_fast", "prompt": "adult scene", "backend": "remote",
        })

    assert response.status_code == 200


def test_local_profile_rejects_a_paid_backend(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app.main import app

    _write_backends(tmp_path, monkeypatch, [
        {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
        {
            "id": "paid-gpu", "label": "Paid", "kind": "remote",
            "url": "http://127.0.0.1:9", "check_models": False,
            "enabled": True, "tier": "paid",
        },
    ])
    with TestClient(app) as client:
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        response = client.post("/api/jobs", json={
            "profile": "sdxl_fast", "prompt": "x", "backend": "paid-gpu",
        })

    assert response.status_code == 400
    assert "local-only" in response.json()["detail"]


def test_disabled_paid_backend_leaves_paid_off(temp_db_for_api, tmp_path, monkeypatch):
    from app.main import app

    _write_backends(tmp_path, monkeypatch, [
        {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
        {
            "id": "paid-gpu", "label": "Paid", "kind": "remote",
            "url": "http://127.0.0.1:9", "check_models": False,
            "enabled": False, "tier": "paid",
        },
    ])
    with TestClient(app) as client:
        modes = client.get("/api/modes").json()
        profiles = client.get("/api/profiles?mode=paid").json()["profiles"]

    assert modes == {"local": True, "paid": False, "paid_backends": []}
    assert {"wan_t2v_paid", "wan_i2v_paid"} <= {
        profile["id"] for profile in profiles
    }


def test_retry_preserves_the_original_backend(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    temp_db_for_api.create_job({
        "id": "r" * 32, "profile": "wan_t2v_paid", "prompt": "x",
        "status": "failed", "backend": "paid-gpu", "mode": "paid",
    })
    seen = {}
    monkeypatch.setattr(
        main, "_make_job",
        lambda data: seen.update(data.model_dump()) or {"id": "new"},
    )
    with TestClient(app) as client:
        response = client.post(f"/api/jobs/{'r' * 32}/retry", json={})

    assert response.status_code == 200
    assert seen["backend"] == "paid-gpu"
    assert seen["profile"] == "wan_t2v_paid"


def test_paid_profile_falls_back_to_a_renamed_remote(
    temp_db_for_api, tmp_path, monkeypatch
):
    import app.main as main
    from app.main import app

    _write_backends(tmp_path, monkeypatch, [
        {"id": "local", "kind": "local", "url": "http://127.0.0.1:8188"},
        {
            "id": "remote", "label": "Remote", "kind": "remote",
            "url": "http://127.0.0.1:9", "check_models": False,
            "enabled": True,
        },
    ])
    with TestClient(app) as client:
        monkeypatch.setattr(main.manager, "wake", lambda: None)
        response = client.post("/api/jobs", json={
            "profile": "wan_t2v_paid", "prompt": "a paid run",
        })

    assert response.status_code == 200, response.text
    assert response.json()["backend"] == "remote"
    assert response.json()["mode"] == "paid"


def test_prompt_enhance_keeps_the_original_on_refusal(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.assistant_providers import (
        ProviderCapabilities,
        ProviderModel,
        ResolvedAssistantProvider,
    )

    class FakeRewriter:
        text = "<think}\n\n</think\n\na cinematic red fox in snow"

        provider_id = "qwen-local"

        async def rewrite(self, request):
            return self.text

        async def aclose(self):
            return None

    rewriter = FakeRewriter()
    caps = ProviderCapabilities(chat_stream=True, rewrite=True)
    model = ProviderModel(
        id="qwen3",
        name="Qwen3 Local",
        provider="qwen-local",
        context_limit=32_768,
        compact_at=24_576,
        capabilities=caps,
    )

    async def fake_resolve(selection):
        return ResolvedAssistantProvider(rewriter, selection, model, caps)

    monkeypatch.setattr(main, "_resolve_assistant", fake_resolve)
    with TestClient(main.app) as client:
        ok = client.post("/api/prompt/enhance", json={"prompt": "a fox"})
        assert ok.status_code == 200
        assert ok.json() == {
            "prompt": "a cinematic red fox in snow",
            "engine": "qwen-local",
            "provider": "qwen-local",
        }

        rewriter.text = "I'm sorry, I can't help with that."
        refused = client.post("/api/prompt/enhance", json={"prompt": "an explicit scene"})
        assert refused.status_code == 200
        assert refused.json()["prompt"] == "an explicit scene"
        assert refused.json()["fallback"] is True
        assert refused.json()["engine"] == "qwen-local"


def test_explicit_opencode_provider_can_enhance(temp_db_for_api, monkeypatch):
    import app.main as main

    async def fake_rewrite(prompt, style=None, *, model=None, request_id=None):
        assert prompt == "a fox"
        assert style == "noir"
        assert model
        return "a low-key noir fox"

    monkeypatch.setattr(main.chat_manager, "rewrite_prompt", fake_rewrite)
    monkeypatch.setattr(main.chat, "available", lambda: True)
    temp_db_for_api.set_setting("assistant_provider", "opencode")
    with TestClient(main.app) as client:
        saved = client.put(
            "/api/settings",
            json={"prompt_enhance_engine": "kira"},
        )
        assert saved.json()["prompt_enhance_engine"] == "kira"
        body = client.post(
            "/api/prompt/enhance", json={"prompt": "a fox", "style": "noir"}
        ).json()
    assert body == {
        "prompt": "a low-key noir fox",
        "engine": "opencode",
        "provider": "opencode",
    }


def test_invalid_enhance_engine_falls_back_to_qwen3(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        client.put("/api/settings", json={"prompt_enhance_engine": "bogus"})
        body = client.get("/api/settings").json()
    assert body["prompt_enhance_engine"] == "qwen3"


def test_resolve_previews_preset_dimensions(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        response = client.post(
            "/api/profiles/wan_i2v/resolve",
            json={"presets": {"quality": "draft", "aspect": "9:16"}},
        )
        assert response.status_code == 200
        params = response.json()["params"]
        assert (params["width"], params["height"]) == (480, 848)
        assert params["steps"] == 8


def test_result_panel_has_previous_and_next_navigation(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    assert 'id="btn-result-prev"' in html
    assert 'id="btn-result-next"' in html
    assert 'aria-label="Newer result (towards latest)"' in html
    assert 'aria-label="Older result (towards past)"' in html
    assert 'class="stagecol result" aria-label="Result" tabindex="0"' in html


def test_panes_use_decoupled_columns(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    assert html.count('class="pane ') == 2
    for element_id in (
        "profile",
        "result-media",
        "create-panel-history",
        "create-panel-metrics",
        "create-panel-recipes",
    ):
        assert f'id="{element_id}"' in html
    assert 'id="history-page-size"' in html
    assert 'id="create-workbench-tabs"' not in html
    assert (
        html.index('id="profile"')
        < html.index('id="prompt"')
        < html.index('class="stagecol result"')
        < html.index('id="create-panel-history"')
        < html.index('id="create-panel-metrics"')
        < html.index('id="create-panel-recipes"')
    )


def test_result_and_metrics_controls_are_compact(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    # Result header keeps the file actions as icons beside the navigation.
    for element_id in ("btn-download", "btn-open-folder", "btn-delete", "btn-retry"):
        assert f'id="{element_id}"' in html
    # The delete control is an icon button with its own danger modifier.
    assert 'class="ib danger hidden" id="btn-delete"' in html
    # Settings has three inline service pills; the header keeps a read-only
    # combined status instead of the old per-service toggle buttons.
    assert 'class="stack-controls"' in html
    assert 'class="ghost small warn" id="btn-restart-kiyora"' in html
    assert 'class="ghost small danger" id="btn-stop-kiyora"' in html
    assert 'id="kiyora-stopped"' in html
    assert (
        html.index('id="stack-toggle"')
        < html.index('id="comfy-svc"')
        < html.index('id="llm-svc"')
        < html.index('id="settings-service-status"')
    )
    assert html.index('id="settings-modal"') < html.index('id="comfy-svc"')
    assert 'id="kiyora-status"' in html
    assert 'id="kiyora-label">Ready' in html
    assert '<button class="svc"' not in html
    assert 'result-icon-group hidden"' in html
    # Revise lives in its own folded section with a plain Submit action.
    assert 'id="revise-block"' in html
    assert 'id="btn-revise-submit"' in html
    assert ">Submit</button>" in html
    assert ">Revise image</button>" not in html
    # Settings is an icon button; metrics links to its own page and shows the
    # live status pill plus resource meters instead of expanding in place.
    assert 'id="btn-settings"' in html
    assert 'aria-label="Settings"' in html
    assert 'id="btn-metrics-open"' in html
    assert 'data-token-link="/metrics"' in html
    assert 'id="btn-metrics-toggle"' not in html
    assert 'id="metrics-detail"' not in html
    assert '<span class="hint">live</span>' not in html
    assert 'id="metrics-resources"' in html
    assert 'id="metrics-panel-resources"' in html
    assert 'id="btn-free-memory"' in html
    assert 'class="badge status-chip" id="job-status"' in html
    assert 'id="settings-resources"' not in html
    assert 'id="history-pager"' in html
    assert "<summary>Details" in html
    assert 'class="prompt-box"' in html
    assert 'class="copy-icon" id="btn-copy-prompt"' in html
    assert 'class="copy-icon" id="btn-copy-negative"' in html
    assert 'id="btn-reuse"' in html
    assert ">Re-use</button>" in html
def test_jobs_api_paginates_with_total(temp_db_for_api):
    from app.main import app

    for index in range(3):
        temp_db_for_api.create_job({
            "id": f"pagejob{index}",
            "profile": "sdxl_fast",
            "prompt": f"page {index}",
            "status": "succeeded",
        })
    with TestClient(app) as client:
        page = client.get("/api/jobs?limit=2&offset=1").json()
    assert page["total"] == 3
    assert page["limit"] == 2
    assert page["offset"] == 1
    assert len(page["jobs"]) == 2
    assert page["complete"] is True


def test_jobs_api_pages_the_full_history_beyond_one_thousand(temp_db_for_api):
    from app.main import app

    for index in range(1005):
        temp_db_for_api.create_job({
            "id": f"capjob{index:04d}",
            "profile": "sdxl_fast",
            "prompt": f"cap {index}",
            "status": "succeeded",
        })
    with TestClient(app) as client:
        first = client.get("/api/jobs?limit=200&offset=0").json()
        beyond = client.get("/api/jobs?limit=200&offset=1000").json()
        filtered = client.get("/api/jobs?status=failed&limit=5").json()
    assert first["complete"] is True
    assert first["total"] == 1005
    assert len(first["jobs"]) == 200
    assert beyond["total"] == 1005
    assert [job["id"] for job in beyond["jobs"]] == [
        f"capjob{index:04d}" for index in range(4, -1, -1)
    ]
    assert filtered["total"] == 0
    assert filtered["jobs"] == []


def test_job_neighbors_walk_all_results_beyond_a_history_page(temp_db_for_api):
    from app.main import app

    for index in range(25):
        temp_db_for_api.create_job({
            "id": f"navjob{index:02d}",
            "profile": "sdxl_fast",
            "prompt": f"nav {index}",
            "status": "succeeded",
            "created_at": f"2026-01-01T00:00:{index:02d}+00:00",
        })
    with TestClient(app) as client:
        page = client.get("/api/jobs?limit=20&offset=0").json()
        assert [job["id"] for job in page["jobs"]] == [
            f"navjob{index:02d}" for index in range(24, 4, -1)
        ]
        mid = client.get("/api/jobs/navjob05/neighbors?mode=all").json()
        newest = client.get("/api/jobs/navjob24/neighbors?mode=all").json()
        oldest = client.get("/api/jobs/navjob00/neighbors?mode=all").json()
        missing = client.get("/api/jobs/no-such-job/neighbors?mode=all")
        bad_mode = client.get("/api/jobs/navjob05/neighbors?mode=bogus")

    assert mid["position"] == 20
    assert mid["total"] == 25
    assert mid["newer"]["id"] == "navjob06"
    assert mid["older"]["id"] == "navjob04"
    assert newest["position"] == 1
    assert newest["newer"] is None
    assert newest["older"]["id"] == "navjob23"
    assert oldest["position"] == 25
    assert oldest["newer"]["id"] == "navjob01"
    assert oldest["older"] is None
    assert missing.status_code == 404
    assert bad_mode.status_code == 400


def test_job_neighbors_respects_mode_scope(temp_db_for_api):
    from app.main import app

    temp_db_for_api.create_job({
        "id": "nav-local",
        "profile": "sdxl_fast",
        "prompt": "local",
        "status": "succeeded",
        "created_at": "2026-01-01T00:00:01+00:00",
    })
    temp_db_for_api.create_job({
        "id": "nav-paid",
        "profile": "sdxl_fast",
        "prompt": "paid",
        "status": "succeeded",
        "mode": "paid",
        "created_at": "2026-01-01T00:00:02+00:00",
    })
    with TestClient(app) as client:
        local = client.get("/api/jobs/nav-local/neighbors").json()
        all_jobs = client.get("/api/jobs/nav-local/neighbors?mode=all").json()
        out_of_scope = client.get("/api/jobs/nav-paid/neighbors?mode=local")

    assert local == {"newer": None, "older": None, "position": 1, "total": 1}
    assert all_jobs["total"] == 2
    assert all_jobs["position"] == 2
    assert all_jobs["newer"]["id"] == "nav-paid"
    assert all_jobs["older"] is None
    assert out_of_scope.status_code == 404


def test_job_neighbors_skip_results_hidden_by_policy(temp_db_for_api):
    from app.main import app

    temp_db_for_api.create_job({
        "id": "nav-visible-new",
        "profile": "sdxl_fast",
        "prompt": "new",
        "status": "succeeded",
        "created_at": "2026-01-01T00:00:03+00:00",
    })
    temp_db_for_api.create_job({
        "id": "nav-hidden",
        "profile": "sdxl_fast",
        "prompt": "hidden",
        "status": "succeeded",
        "policy_rating": "nsfw",
        "policy_origin": "overlay",
        "created_at": "2026-01-01T00:00:02+00:00",
    })
    temp_db_for_api.create_job({
        "id": "nav-visible-old",
        "profile": "sdxl_fast",
        "prompt": "old",
        "status": "succeeded",
        "created_at": "2026-01-01T00:00:01+00:00",
    })
    with TestClient(app) as client:
        newest = client.get(
            "/api/jobs/nav-visible-new/neighbors?mode=all"
        ).json()
        hidden = client.get("/api/jobs/nav-hidden/neighbors?mode=all")

    assert newest["position"] == 1
    assert newest["total"] == 2
    assert newest["newer"] is None
    assert newest["older"]["id"] == "nav-visible-old"
    assert hidden.status_code == 404


def test_metrics_page_renders_detailed_metrics(temp_db_for_api):
    from app.main import app

    temp_db_for_api.create_job({
        "id": "metricsjob",
        "profile": "sdxl_fast",
        "prompt": "metrics test",
        "title": "Metrics Run",
        "status": "succeeded",
        "outputs": ["metricsjob/frame.png"],
        "metrics": {"total_ms": 4200},
    })
    with TestClient(app) as client:
        page = client.get("/metrics")
    assert page.status_code == 200
    assert "Metrics Run" in page.text
    assert "By profile" in page.text
    assert "Last 7 days" in page.text
    assert "SDXL (Fast)" in page.text
    assert 'href="/?job=metricsjob"' in page.text
    assert 'aria-label="Local or Paid scope"' not in page.text
    assert '/static/metrics.css?v=' in page.text


def test_restart_route_spawns_detached_kiyora(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config
    from app.main import app

    calls = []
    monkeypatch.setattr(
        main,
        "_managed_cli_endpoint",
        lambda request: (["/usr/local/bin/kiyora"], "127.0.0.2", 80),
    )
    import app.cli as cli
    metadata = {"pid": 123, "boot_id": "boot", "host": "127.0.0.2", "port": 80}
    monkeypatch.setattr(cli, "_metadata", lambda: metadata)
    monkeypatch.setattr(
        cli,
        "restart_environment",
        lambda **kwargs: {"RESOLVED": "1"},
    )
    monkeypatch.setattr(
        main.subprocess,
        "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)) or object(),
    )
    with TestClient(app) as client:
        response = client.post("/api/restart", json={"force": True})
    assert response.status_code == 200
    assert response.json()["restarting"] is True
    command, kwargs = calls[0]
    assert command[:3] == ["sh", "-c", 'sleep 1; exec "$@"']
    # command[3] is the shell's $0; the rest is the detached restart call.
    assert command[4:] == [
        "/usr/local/bin/kiyora",
        "restart",
        "-p",
        "80",
        "--host",
        "127.0.0.2",
        "--expected-pid",
        "123",
        "--expected-boot-id",
        "boot",
        "--expected-host",
        "127.0.0.2",
        "--expected-port",
        "80",
        "--force",
    ]
    assert kwargs["start_new_session"] is True
    assert kwargs["cwd"] == str(config.STATE_DIR)
    assert kwargs["env"] == {"RESOLVED": "1"}


def test_restart_requires_force_while_jobs_are_active(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(
        main,
        "_managed_cli_endpoint",
        lambda request: (["/usr/local/bin/kiyora"], "127.0.0.1", 80),
    )
    import app.cli as cli
    monkeypatch.setattr(
        cli,
        "_metadata",
        lambda: {"pid": 123, "boot_id": "boot", "host": "127.0.0.1", "port": 80},
    )
    monkeypatch.setattr(cli, "restart_environment", lambda **kwargs: {})
    monkeypatch.setattr(
        main.subprocess,
        "Popen",
        lambda command, **kwargs: object(),
    )
    monkeypatch.setattr(main.db, "metrics_summary", lambda: {"counts": {"running": 1}})
    with TestClient(app) as client:
        blocked = client.post("/api/restart", json={})
        allowed = client.post("/api/restart", json={"force": True})
    assert blocked.status_code == 409
    assert "force=true" in blocked.json()["detail"]
    assert allowed.status_code == 200


def test_restart_refuses_an_unmanaged_process(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(main, "_managed_cli_endpoint", lambda request: None)
    with TestClient(app) as client:
        response = client.post("/api/restart", json={"force": True})
    assert response.status_code == 409


def test_stop_route_spawns_detached_kiyora(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config
    from app.main import app

    calls = []
    monkeypatch.setattr(
        main,
        "_managed_cli_endpoint",
        lambda request: (["/usr/local/bin/kiyora"], "127.0.0.1", 80),
    )
    import app.cli as cli
    metadata = {"pid": 123, "boot_id": "boot", "host": "127.0.0.1", "port": 80}
    monkeypatch.setattr(cli, "_metadata", lambda: metadata)
    monkeypatch.setattr(
        cli,
        "restart_environment",
        lambda **kwargs: {"RESOLVED": "1"},
    )
    monkeypatch.setattr(
        main.subprocess,
        "Popen",
        lambda command, **kwargs: calls.append((command, kwargs)) or object(),
    )
    with TestClient(app) as client:
        response = client.post("/api/stop", json={"force": True})
    assert response.status_code == 200
    assert response.json()["stopping"] is True
    command, kwargs = calls[0]
    assert command[:3] == ["sh", "-c", 'sleep 1; exec "$@"']
    assert command[4:] == [
        "/usr/local/bin/kiyora",
        "stop",
        "--expected-pid",
        "123",
        "--expected-boot-id",
        "boot",
        "--expected-host",
        "127.0.0.1",
        "--expected-port",
        "80",
        "--force",
    ]
    assert kwargs["start_new_session"] is True
    assert kwargs["cwd"] == str(config.STATE_DIR)
    assert kwargs["env"] == {"RESOLVED": "1"}


def test_stop_requires_force_while_jobs_are_active(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(
        main,
        "_managed_cli_endpoint",
        lambda request: (["/usr/local/bin/kiyora"], "127.0.0.1", 80),
    )
    import app.cli as cli
    monkeypatch.setattr(
        cli,
        "_metadata",
        lambda: {"pid": 123, "boot_id": "boot", "host": "127.0.0.1", "port": 80},
    )
    monkeypatch.setattr(cli, "restart_environment", lambda **kwargs: {})
    monkeypatch.setattr(
        main.subprocess,
        "Popen",
        lambda command, **kwargs: object(),
    )
    monkeypatch.setattr(main.db, "metrics_summary", lambda: {"counts": {"running": 1}})
    with TestClient(app) as client:
        blocked = client.post("/api/stop", json={})
        allowed = client.post("/api/stop", json={"force": True})
    assert blocked.status_code == 409
    assert "force=true" in blocked.json()["detail"]
    assert allowed.status_code == 200


def test_stop_refuses_an_unmanaged_process(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(main, "_managed_cli_endpoint", lambda request: None)
    with TestClient(app) as client:
        response = client.post("/api/stop", json={"force": True})
    assert response.status_code == 409


def test_kiyora_stopped_notice_and_browser_launch(temp_db_for_api):
    from app import config

    js = (config.BASE_DIR / "static" / "app.js").read_text()
    assert "function stopKiyora" in js
    assert "function showKiyoraStopped" in js
    assert 'api("/api/stop"' in js
    assert "stopKiyora" in js
    script = (config.BASE_DIR / "deploy" / "kiyora-wsl").read_text()
    assert "ui_open_browser()" in script
    assert "ui_start --open" in script
    assert "KIYORA_NO_BROWSER" in script
    assert "powershell.exe" in script


def test_chat_drawer_exposes_attachment_and_copy_controls(temp_db_for_api):
    from app import config
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    assert 'id="btn-chat-attach"' in html
    assert 'id="chat-file"' in html
    assert "Share Kiyora view" in html
    js = (config.BASE_DIR / "static/app.js").read_text()
    assert 'class="chat-copy"' in js
    assert "renderKiyoraView" in js
    assert "foreignObject" in js


def test_chat_catalog_is_written_for_kira(temp_db_for_api, tmp_path, monkeypatch):
    import json

    from app import config
    from app.main import app

    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(config, "CHAT_DIR", chat_dir)
    with TestClient(app) as client:
        client.get("/api/health")
    data = json.loads((chat_dir / "catalog.json").read_text())
    assert data["profiles"]
    assert data["profiles"][0]["id"]
    assert "fields" in data["profiles"][0]
    assert "loras" in data
    assert "recipes" in data
    assert data["studio_templates"]
    assert any(template["id"] == "series" for template in data["studio_templates"])
    assert "studio_projects" in data


def test_recipe_import_uses_the_post_body_schema(temp_db_for_api, tmp_path, monkeypatch):
    from app import config
    from app.main import app

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    payload = {
        "name": "Imported portrait",
        "description": "from a shared file",
        "profile": "sdxl_fast",
        "prompt": "A portrait in late window light",
        "presets": {"quality": "standard", "aspect": "2:3"},
        "params": {"width": 832, "height": 1216},
        "loras": [{"id": "sdxl-realism", "weight": 0.85}],
        "references": [{"kind": "image", "name": "pose.png", "upload_id": "pose-1"}],
        "lora_mode": "manual",
        "negative": "blurry",
        "prompt_suffix": "soft window light",
    }
    with TestClient(app) as client:
        response = client.post("/api/recipes", json=payload)
        assert response.status_code == 200
        entry = response.json()
        assert entry["name"] == payload["name"]
        assert entry["prompt"] == payload["prompt"]
        assert entry["loras"] == payload["loras"]
        assert entry["references"] == payload["references"]
        assert entry["style"] == "soft window light"
        assert entry["prompt_suffix"] == "soft window light"
        listed = client.get("/api/recipes").json()["recipes"]
        assert [item["id"] for item in listed] == [entry["id"]]
        assert listed[0]["style"] == "soft window light"
        assert listed[0]["prompt_suffix"] == "soft window light"
        stored = json.loads((tmp_path / "recipes.json").read_text())["recipes"]
        assert stored[0]["style"] == "soft window light"
        assert "prompt_suffix" not in stored[0]
        invalid = client.post("/api/recipes", json={"name": "No profile"})
        assert invalid.status_code == 400


def test_legacy_recipe_response_keeps_prompt_suffix_and_original_file(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import config
    from app.main import app

    path = tmp_path / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", path)
    original = json.dumps({"recipes": [{
        "id": "legacy-1",
        "name": "Legacy portrait",
        "profile": "sdxl_fast",
        "prompt": "a portrait",
        "prompt_suffix": "film grain",
    }]}, indent=2) + "\n"
    path.write_text(original, encoding="utf-8")

    with TestClient(app) as client:
        response = client.get("/api/recipes")

    assert response.status_code == 200
    recipe = response.json()["recipes"][0]
    assert recipe["id"] == "legacy-1"
    assert recipe["style"] == "film grain"
    assert recipe["style_negative"] == ""
    assert recipe["prompt_suffix"] == "film grain"
    assert path.read_text(encoding="utf-8") == original


def test_legacy_prompt_suffix_create_and_update_use_canonical_storage(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import config
    from app.main import app

    path = tmp_path / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", path)
    with TestClient(app) as client:
        created = client.post("/api/recipes", json={
            "name": "Legacy create",
            "profile": "sdxl_fast",
            "prompt": "a fox",
            "prompt_suffix": "soft light",
            "params": {"steps": 20, "prompt_suffix": "duplicate"},
        })
        assert created.status_code == 200, created.text
        entry = created.json()
        assert entry["style"] == "soft light"
        assert entry["style_negative"] == ""
        assert entry["prompt_suffix"] == "soft light"
        stored = json.loads(path.read_text())["recipes"]
        assert stored[0]["style"] == "soft light"
        assert "prompt_suffix" not in stored[0]
        assert stored[0]["params"] == {"steps": 20}

        updated = client.post("/api/recipes", json={
            "id": entry["id"],
            "name": "Legacy update",
            "profile": "sdxl_fast",
            "prompt": "a fox",
            "prompt_suffix": "film grain",
        })
        assert updated.status_code == 200, updated.text
        body = updated.json()
        assert body["style"] == "film grain"
        assert body["style_negative"] == ""
        assert body["prompt_suffix"] == "film grain"
        stored = json.loads(path.read_text())["recipes"]
        assert stored[0]["style"] == "film grain"
        assert "prompt_suffix" not in stored[0]


def test_recipe_style_and_prompt_suffix_precedence_and_clear(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import config
    from app.main import app

    path = tmp_path / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", path)
    with TestClient(app) as client:
        both = client.post("/api/recipes", json={
            "name": "Precedence",
            "profile": "sdxl_fast",
            "style": "anime",
            "style_negative": "photo",
            "prompt_suffix": "soft light",
        })
        assert both.status_code == 200, both.text
        entry = both.json()
        assert entry["style"] == "anime"
        assert entry["style_negative"] == "photo"
        assert entry["prompt_suffix"] == "anime"

        cleared = client.post("/api/recipes", json={
            "id": entry["id"],
            "name": "Precedence",
            "profile": "sdxl_fast",
            "style": "",
            "prompt_suffix": "soft light",
        })
        assert cleared.status_code == 200, cleared.text
        body = cleared.json()
        assert body["style"] == ""
        assert body["prompt_suffix"] == ""
        listed = client.get("/api/recipes").json()["recipes"]
        assert listed[0]["style"] == ""
        assert listed[0]["prompt_suffix"] == ""
        stored = json.loads(path.read_text())["recipes"]
        assert stored[0]["style"] == ""
        assert "prompt_suffix" not in stored[0]


def test_legacy_read_modify_write_does_not_restore_cleared_style(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import config
    from app.main import app

    path = tmp_path / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", path)
    path.write_text(json.dumps({"recipes": [{
        "id": "legacy-2",
        "name": "Legacy round trip",
        "description": "Keep this",
        "profile": "sdxl_fast",
        "prompt": "a fox",
        "presets": {"quality": "standard"},
        "params": {},
        "loras": [],
        "references": [],
        "lora_mode": "off",
        "negative": "blurry",
        "prompt_suffix": "film grain",
    }]}, indent=2) + "\n", encoding="utf-8")

    with TestClient(app) as client:
        recipe = client.get("/api/recipes").json()["recipes"][0]
        payload = {
            key: value for key, value in recipe.items()
            if key not in {"created_at", "updated_at"}
        }
        round_trip = client.post("/api/recipes", json=payload)
        assert round_trip.status_code == 200, round_trip.text
        assert round_trip.json()["style"] == "film grain"
        assert round_trip.json()["prompt_suffix"] == "film grain"

        payload["style"] = ""
        cleared = client.post("/api/recipes", json=payload)
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["style"] == ""
        assert cleared.json()["prompt_suffix"] == ""
        assert cleared.json()["description"] == "Keep this"
        stored = json.loads(path.read_text())["recipes"]
        assert stored[0]["style"] == ""
        assert "prompt_suffix" not in stored[0]


def test_template_style_response_omits_incompatible_prompt_suffix(
    temp_db_for_api,
    tmp_path,
    monkeypatch,
):
    from app import config
    from app.main import app

    path = tmp_path / "recipes.json"
    monkeypatch.setattr(config, "RECIPES_FILE", path)
    with TestClient(app) as client:
        created = client.post("/api/recipes", json={
            "name": "Template style",
            "profile": "sdxl_fast",
            "prompt": "a fox",
            "style": "anime {prompt}, cel shading",
            "style_negative": "photo",
        })
        assert created.status_code == 200, created.text
        entry = created.json()
        assert entry["style"] == "anime {prompt}, cel shading"
        assert entry["style_negative"] == "photo"
        assert "prompt_suffix" not in entry
        listed = client.get("/api/recipes").json()["recipes"]
        assert listed[0]["style"] == "anime {prompt}, cel shading"
        assert "prompt_suffix" not in listed[0]
        stored = json.loads(path.read_text())["recipes"]
        assert stored[0]["style"] == "anime {prompt}, cel shading"
        assert "prompt_suffix" not in stored[0]


def test_browser_state_resolves_active_recipe_style(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import config, recipes

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    main.registry.reload()
    recipes.upsert({
        "id": "r1",
        "name": "Anime-mize",
        "profile": "sdxl_fast",
        "style": "anime {prompt}",
    })
    state = main._assistant_browser_state({"recipe_id": "r1"})
    assert state["recipe"] == {
        "id": "r1",
        "name": "Anime-mize",
        "style": "anime {prompt}",
    }


def test_browser_state_drops_unknown_recipe(temp_db_for_api, tmp_path, monkeypatch):
    import app.main as main
    from app import config

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    state = main._assistant_browser_state({"recipe_id": "nope"})
    assert "recipe" not in state


def test_live_ui_state_lists_recipe_style(temp_db_for_api, tmp_path, monkeypatch):
    import asyncio

    import app.main as main
    from app import config, recipes

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    chat_dir = tmp_path / "chat"
    chat_dir.mkdir()
    monkeypatch.setattr(config, "CHAT_DIR", chat_dir)
    main.registry.reload()
    recipes.upsert({
        "name": "Anime",
        "profile": "sdxl_fast",
        "style": "anime",
        "style_negative": "photo",
    })

    async def all_status():
        return {
            "services": {}, "on": False, "ready": False, "summary": "stopped",
        }

    async def diagnostics(_stack_state):
        return {}

    monkeypatch.setattr(main.stack_manager, "all_status", all_status)
    monkeypatch.setattr(main, "_diagnostics", diagnostics)
    state = asyncio.run(main._live_ui_state({}, admin=False))

    assert state["recipes"][0]["style"] == "anime"
    assert state["recipes"][0]["style_negative"] == "photo"
    assert "prompt_suffix" not in state["recipes"][0]


def test_job_recipe_is_stored_and_reflected_in_snapshot(temp_db_for_api):
    from app import db, jobs
    from app.main import app

    db.create_job({
        "id": "r" * 32,
        "profile": "sdxl_fast",
        "prompt": "a brass key",
        "status": "succeeded",
        "recipe_id": "moody-abc123",
        "recipe_name": "Moody portrait",
        "created_at": db.now_iso(),
    })
    with TestClient(app) as client:
        payload = client.get(f"/api/jobs/{'r' * 32}").json()
    assert payload["recipe_id"] == "moody-abc123"
    assert payload["recipe_name"] == "Moody portrait"
    assert jobs.snapshot(db.get_job("r" * 32))["recipe_name"] == "Moody portrait"


def test_update_recipe_from_job_by_id(temp_db_for_api, tmp_path, monkeypatch):
    from app import config, db, recipes
    from app.main import app

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    existing = recipes.upsert({
        "name": "Portrait",
        "description": "Keep me",
        "prompt_suffix": "soft light",
        "profile": "sdxl_fast",
    })
    db.create_job({
        "id": "j" * 32,
        "profile": "sdxl_fast",
        "prompt": "a portrait",
        "negative": "blurry",
        "params": {"presets": {"aspect": "2:3"}, "width": 832, "height": 1216},
        "status": "succeeded",
        "created_at": db.now_iso(),
    })
    with TestClient(app) as client:
        updated = client.post(
            f"/api/recipes/from-job/{'j' * 32}",
            json={"id": existing["id"]},
        )
        missing = client.post(
            f"/api/recipes/from-job/{'j' * 32}",
            json={"id": "nope"},
        )
    assert updated.status_code == 200
    entry = updated.json()
    assert entry["id"] == existing["id"]
    assert entry["description"] == "Keep me"
    assert entry["prompt"] == "a portrait"
    assert entry["style"] == "soft light"
    assert entry["prompt_suffix"] == "soft light"
    assert entry["presets"] == {"aspect": "2:3"}
    assert entry["negative"] == "blurry"
    stored = json.loads((tmp_path / "recipes.json").read_text())["recipes"]
    assert stored[0]["style"] == "soft light"
    assert "prompt_suffix" not in stored[0]
    assert missing.status_code == 404


def test_recipe_from_job_accepts_supplied_prompt(temp_db_for_api, tmp_path, monkeypatch):
    from app import config, db
    from app.main import app

    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    db.create_job({
        "id": "k" * 32,
        "profile": "sdxl_fast",
        "prompt": "a prompt from the job",
        "params": {},
        "status": "succeeded",
        "created_at": db.now_iso(),
    })
    with TestClient(app) as client:
        response = client.post(
            f"/api/recipes/from-job/{'k' * 32}",
            json={"name": "Edited prompt recipe", "prompt": "an edited prompt"},
        )
    assert response.status_code == 200, response.text
    assert response.json()["prompt"] == "an edited prompt"


def test_enhance_and_result_controls_are_present(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    for element_id in (
        "enhance-engine",
        "assistant-provider",
        "assistant-model",
        "assistant-endpoint",
        "assistant-api-key-env",
        "btn-test-assistant",
        "assistant-status",
        "assistant-capabilities",
        "studio-notes",
        "btn-describe-prompt",
        "btn-result-prev",
        "btn-result-next",
        "btn-import-recipe",
        "recipe-import-modal",
        "recipe-import-json",
        "recipe-form-modal",
        "recipe-name",
        "chat-context-view",
        "btn-chat-compact",
        "chat-suggest",
        "result-recipe-badge",
    ):
        assert f'id="{element_id}"' in html
    assert (
        html.index('id="prompt"')
        < html.index('id="create-panel-history"')
        < html.index('id="create-panel-metrics"')
        < html.index('id="create-panel-recipes"')
    )


def test_studio_notes_round_trip(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        saved = client.put(
            "/api/settings",
            json={"studio_notes": "teal and brass, 16:9, no text"},
        )
        assert saved.json()["studio_notes"] == "teal and brass, 16:9, no text"
        body = client.get("/api/settings").json()
    assert body["studio_notes"] == "teal and brass, 16:9, no text"


def test_assistant_button_shows_status_effects(temp_db_for_api):
    from app import config

    css = (config.BASE_DIR / "static/app.css").read_text()
    js = (config.BASE_DIR / "static/app.js").read_text()
    for name in ("chat-working", "chat-done", "chat-error", "chat-caution"):
        assert name in css
        assert name in js
    for keyframes in ("kira-wave", "kira-beat", "kira-turn", "kira-shake", "kira-swell"):
        assert f"@keyframes {keyframes}" in css


def test_gpu_resource_meter_warns_when_fully_utilized(temp_db_for_api):
    from app import config

    js = (config.BASE_DIR / "static/app.js").read_text()
    assert '(gpuUtil ?? 0) >= 100 ? "fully busy"' in js


def test_profile_labels_follow_the_model_convention(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        profiles = {p["id"]: p for p in client.get("/api/profiles").json()["profiles"]}
    assert profiles["sdxl_fast"]["name"] == "SDXL (Fast)"
    assert profiles["sdxl_photo"]["name"] == "SDXL (Juggernaut)"
    assert profiles["sdxl_edit"]["name"] == "SDXL (Edit)"
    assert profiles["sdxl_edit"]["category"] == "Edit"
    assert profiles["sdxl_edit"]["requires_input"] == "image"
    assert profiles["flux3_klein"]["name"] == "Flux 3 Klein"
    assert profiles["remove_bg"]["category"] == "Utility"


def test_settings_markup_has_policy_and_no_paths(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        html = client.get("/").text
    assert 'id="docs-modal"' in html
    assert 'id="btn-docs"' in html
    assert 'id="btn-see-all"' in html
    assert 'href="/outputs"' in html
    assert 'id="btn-reveal-outputs"' in html
    assert 'id="path-list"' not in html
    assert '<h3>Policy</h3>' in html
    assert html.index("<h3>Notifications</h3>") < html.index("<h3>Workflows</h3>")
    assert html.index("<h3>Workflows</h3>") < html.index("<h3>Policy</h3>")
    assert 'id="settings-tab-workflows"' not in html
    assert 'id="settings-tab-policy"' not in html
    services_panel = html[
        html.index('id="settings-panel-services"'):
        html.index('id="settings-panel-models"')
    ]
    assert '<h3>Workflows</h3>' in services_panel
    assert '<h3>Policy</h3>' in services_panel
    assert 'id="settings-panel-paid"' in html


def test_docs_route_serves_readme_and_paths(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        data = client.get("/api/docs").json()
    assert data["readme"].startswith("# Kiyora")
    assert "output_dir" in data["paths"]
    assert "comfy_url" in data["paths"]


def test_docs_route_serves_only_shipped_markdown_pages(temp_db_for_api):
    from app.main import app

    with TestClient(app) as client:
        guide = client.get("/api/docs", params={"doc": "docs/guides/operations.md"})
        assert guide.status_code == 200
        assert guide.json()["doc"] == "docs/guides/operations.md"
        assert guide.json()["readme"].startswith("# Operations")
        for refused in (
            "docs/../AGENTS.md",
            "AGENTS.md",
            "docs/guides/missing.md",
            "docs/guides/operations.txt",
            "/etc/passwd",
            "docs\\guides\\operations.md",
        ):
            assert client.get("/api/docs", params={"doc": refused}).status_code == 404, refused


def test_outputs_gallery_lists_files_and_threads_the_token(temp_db_for_api, monkeypatch):
    from app import config
    from app.main import app

    job = temp_db_for_api.create_job({
        "id": "gallery1",
        "profile": "sdxl_fast",
        "prompt": "a green hill at dusk",
        "title": "Green hill",
        "status": "succeeded",
    })
    folder = config.OUTPUT_DIR / job["id"]
    folder.mkdir(parents=True)
    (folder / "frame.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (folder / "alt.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    temp_db_for_api.update_job(
        job["id"],
        status="succeeded",
        outputs=[f"{job['id']}/frame.png", f"{job['id']}/alt.png"],
    )

    with TestClient(app) as client:
        page = client.get("/outputs")

    assert page.status_code == 200
    assert "Green hill" in page.text
    assert "/media/outputs/gallery1/frame.png?view=1" in page.text
    assert "/media/outputs/gallery1/frame.png?download=1" in page.text
    assert "/media/thumbnails/gallery1.jpg" in page.text
    assert page.text.count('href="/?job=gallery1"') == 2
    assert 'data-scope-mode' not in page.text
    assert "id=\"outputs-filter\"" in page.text
    assert '/static/outputs.js?v=' in page.text
    assert 'data-folder="gallery1"' in page.text
    assert 'data-delete="gallery1"' not in page.text
    assert 'id="outputs-trash-toggle"' in page.text
    assert 'id="outputs-bulk-result"' in page.text

    monkeypatch.setattr(config, "UI_TOKEN", "secret")
    with TestClient(app) as client:
        token_page = client.get("/outputs?token=secret")
    assert "/media/outputs/gallery1/frame.png?view=1&amp;token=secret" in token_page.text
    assert "/media/outputs/gallery1/frame.png?download=1&amp;token=secret" in token_page.text
    assert 'href="/?job=gallery1&amp;token=secret"' in token_page.text


def test_folder_opener_uses_macos_open(monkeypatch):
    import app.main as main

    monkeypatch.setattr(main.sys, "platform", "darwin")
    monkeypatch.setattr(main.shutil, "which", lambda _name: None)
    assert main._folder_opener("/tmp/models") == ["/usr/bin/open", "/tmp/models"]


def test_output_folder_open_uses_the_folder_opener(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import config
    from app.main import app

    job = temp_db_for_api.create_job({
        "id": "folderjob",
        "profile": "sdxl_fast",
        "prompt": "folder test",
        "status": "succeeded",
    })
    (config.OUTPUT_DIR / job["id"]).mkdir(parents=True)

    calls = []
    monkeypatch.setattr(main, "_folder_opener", lambda path: ["echo", path])
    monkeypatch.setattr(
        main.subprocess, "Popen", lambda command, **_: calls.append(command)
    )
    with TestClient(app) as client:
        data = client.post(f"/api/outputs/{job['id']}/open").json()
        missing = client.post("/api/outputs/nope/open")

    assert data["opened"] is True
    assert data["path"].endswith(job["id"])
    assert calls and calls[0][-1] == data["path"]
    assert missing.status_code == 404


def test_outputs_open_delegates_to_the_folder_opener(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    calls = []
    monkeypatch.setattr(main, "_folder_opener", lambda path: ["echo", path])
    monkeypatch.setattr(
        main.subprocess, "Popen", lambda command, **_: calls.append(command)
    )
    with TestClient(app) as client:
        data = client.post("/api/outputs/open").json()
    assert data["opened"] is True
    assert calls and calls[0][-1] == data["path"]
    assert data["path"].endswith("outputs")


def test_mode_scoping_surfaces(temp_db_for_api):
    from app.main import app

    temp_db_for_api.create_job({
        "id": "localjob", "profile": "sdxl_fast", "prompt": "local",
        "title": "Local Run", "status": "succeeded",
    })
    temp_db_for_api.create_job({
        "id": "paidjob", "profile": "sdxl_fast", "prompt": "paid",
        "title": "Paid Run", "status": "succeeded", "mode": "paid",
    })

    with TestClient(app) as client:
        local = client.get("/api/jobs").json()
        paid = client.get("/api/jobs?mode=paid").json()
        bad = client.get("/api/jobs?mode=bogus")
        local_metrics = client.get("/api/metrics").json()
        paid_metrics = client.get("/api/metrics?mode=paid").json()
        modes = client.get("/api/modes").json()
        local_profiles = client.get("/api/profiles?mode=local").json()["profiles"]
        paid_profiles = client.get("/api/profiles?mode=paid").json()["profiles"]
        local_page = client.get("/metrics?mode=local")
        paid_page = client.get("/metrics?mode=paid")

    assert [job["id"] for job in local["jobs"]] == ["localjob"]
    assert local["total"] == 1
    assert [job["id"] for job in paid["jobs"]] == ["paidjob"]
    assert paid["total"] == 1
    assert local["jobs"][0]["mode"] == "local"
    assert paid["jobs"][0]["mode"] == "paid"
    assert bad.status_code == 400

    assert local_metrics["total"] == 1
    assert paid_metrics["total"] == 1

    assert modes["local"] is True
    assert isinstance(modes["paid"], bool)
    assert isinstance(modes["paid_backends"], list)

    assert any(profile["id"] == "sdxl_fast" for profile in local_profiles)
    assert all("modes" in profile for profile in local_profiles)
    assert all("paid" in profile["modes"] for profile in paid_profiles)
    assert any(profile["id"] == "wan_t2v_paid" for profile in paid_profiles)
    assert not any(profile["id"] == "wan_t2v_paid" for profile in local_profiles)

    assert "Local Run" in local_page.text
    assert "Paid Run" not in local_page.text
    assert "Paid Run" in paid_page.text
    assert "Local Run" not in paid_page.text
    # The pages no longer carry a scope switch; the query still filters.
    assert "mode-option" not in local_page.text
    assert "mode-option" not in paid_page.text


def test_session_actions_respect_mode(temp_db_for_api):
    from app.main import app

    temp_db_for_api.create_job({
        "id": "session-local", "profile": "sdxl_fast", "prompt": "x",
        "session": "film", "status": "succeeded",
    })
    temp_db_for_api.create_job({
        "id": "session-paid", "profile": "sdxl_fast", "prompt": "x",
        "session": "film", "status": "succeeded", "mode": "paid",
    })

    with TestClient(app) as client:
        renamed = client.patch(
            "/api/sessions/film?mode=local", json={"name": "local-film"}
        )
        cleared = client.delete("/api/sessions/film?mode=paid")
        local = client.get("/api/sessions?mode=local").json()["sessions"]
        paid = client.get("/api/sessions?mode=paid").json()["sessions"]

    assert renamed.status_code == 200
    assert renamed.json()["jobs"] == 1
    assert cleared.status_code == 200
    assert cleared.json()["jobs"] == 1
    assert [session["name"] for session in local] == ["local-film"]
    assert paid == []


def test_created_job_records_local_mode(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    monkeypatch.setattr(main.manager, "wake", lambda: None)
    with TestClient(app) as client:
        monkeypatch.setattr(main.backends.backends["local"], "check_models", False)
        response = client.post(
            "/api/jobs", json={"profile": "sdxl_fast", "prompt": "a brass key"}
        )

    assert response.status_code == 200, response.text
    assert response.json()["mode"] == "local"


def _post_job(client, main, monkeypatch, **payload):
    monkeypatch.setattr(main.manager, "wake", lambda: None)
    return client.post("/api/jobs", json=payload)


def test_job_style_composes_prompt_and_records_parts(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            style="anime {prompt}, cel shading",
        )

    assert response.status_code == 200, response.text
    job = response.json()
    assert job["prompt"] == "anime a fox, cel shading"
    assert job["params"]["style"]["user_prompt"] == "a fox"
    assert job["params"]["style"]["text"] == "anime {prompt}, cel shading"


def test_client_params_style_is_ignored(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    forged = {
        "text": "anime {prompt}",
        "negative": "photo",
        "user_prompt": "a fox",
        "user_negative": "",
    }
    with TestClient(app) as client:
        created = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            params={"style": forged},
        )
        assert created.status_code == 200, created.text
        original = created.json()
        assert "style" not in original["params"]
        assert original["prompt"] == "a fox"
        assert original["negative"] == ""
        retried = client.post(f"/api/jobs/{original['id']}/retry", json={})
        assert retried.status_code == 200, retried.text
        replay = retried.json()
        assert replay["prompt"] == "a fox"
        assert replay["negative"] == ""
        assert "style" not in replay["params"]


def test_emoji_only_prompt_is_allowed_without_style(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="🌸",
        )

    assert response.status_code == 200, response.text
    assert response.json()["prompt"] == "🌸"
    assert "style" not in response.json()["params"]


def test_job_style_negative_merges(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            negative="blurry",
            style="anime",
            style_negative="photo",
        )

    assert response.status_code == 200, response.text
    job = response.json()
    assert job["negative"] == "blurry, photo"
    assert job["params"]["style"]["user_negative"] == "blurry"


def test_empty_prompt_allowed_with_style(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="",
            style="anime key visual",
        )

    assert response.status_code == 200, response.text
    assert response.json()["prompt"] == "anime key visual"


def test_empty_prompt_rejected_without_style(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="",
        )

    assert response.status_code == 422


def test_style_that_composes_to_nothing_is_rejected(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    upload = temp_db_for_api.create_upload({
        "id": "style-blank-input",
        "original_name": "in.png",
        "stored_name": "style-blank-input.png",
        "path": "/tmp/style-blank-input.png",
        "mime": "image/png",
        "size": 10,
        "kind": "image",
        "created_at": temp_db_for_api.now_iso(),
    })
    with TestClient(app) as client:
        rejected = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="",
            style="{prompt}",
        )
        optional = _post_job(
            client, main, monkeypatch,
            profile="remove_bg",
            prompt="",
            style="{prompt}",
            input_id=upload["id"],
        )

    assert rejected.status_code == 400
    assert "no text of its own" in rejected.json()["detail"]
    assert optional.status_code == 200, optional.text


def test_composed_prompt_over_limit_rejected(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a" * 7990,
            style="{prompt} and more words",
        )

    assert response.status_code == 400
    assert "too long" in response.json()["detail"]


def test_job_without_style_has_no_style_record(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        response = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
        )

    assert response.status_code == 200, response.text
    assert "style" not in response.json()["params"]


def test_retry_applies_style_once(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        created = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            style="anime {prompt}",
            style_negative="photo",
        )
        assert created.status_code == 200, created.text
        original = created.json()
        retried = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt=original["params"]["style"]["user_prompt"],
            style=original["params"]["style"]["text"],
            style_negative=original["params"]["style"]["negative"],
            negative=original["params"]["style"]["user_negative"],
        )
        assert retried.status_code == 200, retried.text
        replays = client.post(f"/api/jobs/{original['id']}/retry", json={})
        assert replays.status_code == 200, replays.text
        for response in (retried, replays):
            job = response.json()
            assert job["prompt"] == original["prompt"]
            assert job["params"]["style"] == original["params"]["style"]


def test_recall_then_generate_composes_once(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        created = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            style="anime {prompt}, cel shading",
        )
        assert created.status_code == 200, created.text
        original = created.json()
        recalled = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt=original["params"]["style"]["user_prompt"],
            style=original["params"]["style"]["text"],
        )

    assert recalled.status_code == 200, recalled.text
    assert recalled.json()["prompt"] == original["prompt"]


def test_retry_revision_appends_to_user_prompt(temp_db_for_api, monkeypatch):
    import app.main as main
    from app.main import app

    with TestClient(app) as client:
        created = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a fox",
            style="anime {prompt}",
        )
        assert created.status_code == 200, created.text
        revision = client.post(
            f"/api/jobs/{created.json()['id']}/retry",
            json={"revision": "more neon"},
        )

    assert revision.status_code == 200, revision.text
    assert revision.json()["prompt"] == "anime a fox\n\nAdditional direction: more neon"


def test_styled_revision_over_user_prompt_limit_returns_400(temp_db_for_api, monkeypatch):
    import app.main as main
    from app import db
    from app.main import app

    with TestClient(app) as client:
        created = _post_job(
            client, main, monkeypatch,
            profile="sdxl_fast",
            prompt="a" * 7990,
            style="{prompt}",
        )
        assert created.status_code == 200, created.text
        before = db.count_jobs()
        revised = client.post(
            f"/api/jobs/{created.json()['id']}/retry",
            json={"revision": "more neon"},
        )
        after = db.count_jobs()

    assert revised.status_code == 400
    assert "too long" in revised.json()["detail"]
    assert after == before


def test_modes_and_pages_offer_paid_when_a_remote_backend_exists(
    temp_db_for_api, tmp_path, monkeypatch
):
    from app import config
    from app.main import app

    path = tmp_path / "backends.json"
    path.write_text(json.dumps({
        "default": "local",
        "backends": [
            {"id": "local", "label": "Local GPU", "kind": "local",
             "url": "http://127.0.0.1:8188"},
            {"id": "paid-gpu", "label": "Paid GPU", "kind": "remote",
             "url": "https://gpu.example", "tier": "paid"},
        ],
    }), encoding="utf-8")
    monkeypatch.setattr(config, "BACKENDS_FILE", path)

    with TestClient(app) as client:
        modes = client.get("/api/modes").json()
        outputs = client.get("/outputs?mode=paid")
        metrics = client.get("/metrics?mode=paid")

    assert modes == {
        "local": True,
        "paid": True,
        "paid_backends": ["paid-gpu"],
    }
    assert outputs.status_code == 200
    assert metrics.status_code == 200
    assert "mode-option" not in outputs.text
    assert "mode-option" not in metrics.text


def test_mode_all_lifts_the_scope_filter(temp_db_for_api, tmp_path):
    from app import config
    from app.main import app

    for job_id, mode in (("scope-local", "local"), ("scope-paid", "paid")):
        out = config.OUTPUT_DIR / job_id
        out.mkdir(parents=True, exist_ok=True)
        (out / "a.png").write_bytes(b"x")
        temp_db_for_api.create_job({
            "id": job_id,
            "profile": "sdxl_fast",
            "prompt": job_id,
            "status": "succeeded",
            "mode": mode,
        })
        temp_db_for_api.update_job(job_id, outputs=[f"{job_id}/a.png"])
    with TestClient(app) as client:
        def ids(path):
            return {job["id"] for job in client.get(path).json()["jobs"]}

        assert ids("/api/jobs") == {"scope-local"}
        assert ids("/api/jobs?mode=paid") == {"scope-paid"}
        assert ids("/api/jobs?mode=all") == {"scope-local", "scope-paid"}
        assert client.get("/api/metrics?mode=all").json()["total"] == 2
        assert client.get("/api/metrics").json()["total"] == 1
        assert client.get("/api/jobs?mode=nope").status_code == 400
        # Gallery edits work across scopes when no filter is applied.
        trashed = client.post("/api/gallery/scope-paid/trash?mode=all")
        assert trashed.status_code == 200
        assert trashed.json()["mode"] == "all"
        assert client.post("/api/gallery/scope-paid/restore").status_code == 404
        # The pages default to every job.
        assert "scope-local" in client.get("/outputs").text
        assert client.get("/metrics").status_code == 200
