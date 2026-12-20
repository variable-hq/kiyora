from __future__ import annotations

import subprocess

from fastapi.testclient import TestClient


def test_assistant_settings_expose_environment_reference_controls(
    temp_db_for_api,
):
    import app.main as main

    with TestClient(main.app) as client:
        html = client.get("/").text

    for element_id in (
        "assistant-provider",
        "assistant-model",
        "assistant-endpoint",
        "assistant-api-key-env",
        "btn-test-assistant",
        "assistant-status",
        "assistant-capabilities",
    ):
        assert f'id="{element_id}"' in html
    assert "raw keys are never written or shown here" in html
    assert 'type="password" id="assistant' not in html


def test_chat_browser_preserves_provider_scope_and_capability_gates():
    from app import config

    source = (config.STATIC_DIR / "app.js").read_text(encoding="utf-8")

    assert "provider_scope: requestScope" in source
    assert "history," in source
    assert "CHAT_PROVIDER_STORAGE" in source
    assert "state.chat.capabilities?.vision" in source
    assert "state.chat.capabilities?.session_context" in source
    assert "capabilities.repository_tools" in source
    assert "chatModeCapabilityLabels" in source
    assert "chatModeSubText()" in source
    assert "Admin adds read-only repo access" not in source
    assert '"/api/chat/provider/probe"' in source
    assert source.count("applyChatStatus(info)") >= 2
    assert "KiyoraChatScope.reconcile(" in source
    assert "KiyoraChatScope.ownsTurn(" in source


def test_public_settings_and_status_keep_raw_key_out(
    temp_db_for_api,
    monkeypatch,
):
    import app.main as main

    monkeypatch.setenv("KIYORA_BROWSER_ASSISTANT_KEY", "raw-secret")
    with TestClient(main.app) as client:
        saved = client.put(
            "/api/settings",
            json={
                "assistant_provider": "openai-compatible",
                "assistant_model": "test-model",
                "assistant_endpoint": "https://assistant.example.test/v1",
                "assistant_api_key_env": "KIYORA_BROWSER_ASSISTANT_KEY",
            },
        )
        settings = client.get("/api/settings").json()
        status = client.get("/api/chat/status").json()

    assert saved.status_code == 200
    assert settings["assistant"]["api_key_env"] == ("KIYORA_BROWSER_ASSISTANT_KEY")
    assert settings["assistant"]["api_key_configured"] is True
    assert "raw-secret" not in repr(settings)
    assert "raw-secret" not in repr(status)


def test_browser_scope_harness_guards_same_kind_endpoint_changes_and_stale_turns():
    from app import config

    fixture = config.BASE_DIR / "tests" / "fixtures" / ("assistant-chat-scope-harness.js")
    result = subprocess.run(
        [
            "node",
            str(fixture),
            str(config.STATIC_DIR / "chat-scope.js"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "passed" in result.stdout


def test_real_chat_callers_hydrate_reconcile_and_keep_input_when_unavailable():
    from app import config

    fixture = config.BASE_DIR / "tests" / "fixtures" / ("assistant-chat-caller-harness.js")
    result = subprocess.run(
        [
            "node",
            str(fixture),
            str(config.STATIC_DIR / "chat-scope.js"),
            str(config.STATIC_DIR / "app.js"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "chat caller harness passed" in result.stdout
