from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator

from . import prompt_style


class JobCreate(BaseModel):
    profile: str
    prompt: str = Field(default="", max_length=8000)
    style: str = Field(default="", max_length=2000)
    style_negative: str = Field(default="", max_length=1000)
    contract: str | None = None
    negative: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    editor: dict[str, Any] | None = None
    input_id: str | None = None
    inputs: list[str] = Field(default_factory=list)
    parent_id: str | None = None
    rerun_streak: int = Field(default=0, ge=0)
    backend: str | None = None
    engine: str | None = None
    session: str | None = None
    presets: dict[str, str] = Field(default_factory=dict)
    callback_url: str | None = None
    lora_mode: str = "off"
    loras: list[dict[str, Any]] = Field(default_factory=list)
    notify_discord: bool = False
    notify_telegram: bool = False
    source: str = "ui"
    project_id: str | None = None
    item_id: str | None = None
    recipe_id: str | None = None
    recipe_name: str | None = None

    @model_validator(mode="after")
    def _require_prompt_or_style(self):
        if prompt_style.is_blank(self.prompt) and prompt_style.is_blank(self.style):
            raise ValueError("prompt is required")
        return self


class StudioProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    template: str = "single"
    settings: dict[str, Any] = Field(default_factory=dict)


class StudioProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    kind: str | None = None
    stage: str | None = None
    settings: dict[str, Any] | None = None


class StudioDraftRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    count: int = Field(default=4, ge=1, le=8)
    profile: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class StudioLockRequest(BaseModel):
    job_id: str
    continue_from: str | None = None


class PromptEnhance(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    style: str = ""


class SettingsUpdate(BaseModel):
    discord_webhook: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    default_notify_discord: bool | None = None
    default_notify_telegram: bool | None = None
    prompt_enhance_default: bool | None = None
    prompt_enhance_engine: str | None = None
    assistant_provider: str | None = None
    assistant_model: str | None = Field(default=None, max_length=200)
    assistant_endpoint: str | None = Field(default=None, max_length=1000)
    assistant_api_key_env: str | None = Field(default=None, max_length=100)
    studio_notes: str | None = Field(default=None, max_length=4000)
    telegram_default_profile: str | None = None
    nsfw_enabled: bool | None = None
    rated_overlay_consent: bool | None = None
    chat_workspace: bool | None = None
    paid_confirm: bool | None = None
    paid_monthly_usd: float | None = None
    paid_job_cap_usd: float | None = None
    engine: str | None = None
    engine_path: str | None = Field(default=None, max_length=2000)
    engine_backend: str | None = Field(default=None, max_length=32)


class ModelSetupRequest(BaseModel):
    variant_ids: list[str] | None = None
    override_exceeds_specs: bool = False
    preview_token: str | None = None
    engine: str | None = None
    engine_path: str | None = Field(default=None, max_length=2000)
    engine_backend: str | None = Field(default=None, max_length=32)


class EngineProbeRequest(BaseModel):
    engine: str = Field(min_length=1, max_length=32)
    path: str = Field(min_length=1, max_length=2000)
    confirmed: Any = False
    timeout: float = Field(default=3.0, ge=0.2, le=15.0)
    slow_mount_confirmed: bool = False


class ModelOperationRequest(BaseModel):
    bundle_id: str
    variant_id: str
    action: str = "install"
    override_exceeds_specs: bool = False


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)
    session_id: str | None = None
    model: str | None = None
    request_id: str | None = None
    provider_scope: str | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)
    admin: bool = False
    workspace: bool | None = None
    image: dict[str, Any] | None = None
    ui: dict[str, Any] | None = None


class ChatCancelRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=64)


class ChatActionRequest(BaseModel):
    op: str = Field(min_length=1, max_length=32)
    service: str | None = Field(default=None, max_length=32)
    job_id: str | None = Field(default=None, max_length=64)
    lines: int = Field(default=80, ge=1, le=400)
    args: dict[str, Any] = Field(default_factory=dict)


class ChatCompactRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    model: str | None = None


class WorkflowImportRequest(BaseModel):
    workflow: dict[str, Any]
    backend: str | None = None
    profile_id: str | None = None
    name: str = "Imported workflow"
    kind: str = "image"
    description: str = ""
    rating: str = "public"
