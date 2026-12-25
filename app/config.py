from __future__ import annotations

import os
import re
import shlex
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app import __version__

BASE_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
PACKAGED_ASSETS_DIR = PACKAGE_DIR / "resources"


class ConfigError(RuntimeError):
    pass


def _xdg_dir(env_name: str, fallback: Path) -> Path:
    raw = os.getenv(env_name, "").strip()
    return Path(raw).expanduser() if raw else fallback


_HOME = Path.home()
_CONFIG_HOME = _xdg_dir("XDG_CONFIG_HOME", _HOME / ".config")
_DATA_HOME = _xdg_dir("XDG_DATA_HOME", _HOME / ".local" / "share")
_STATE_HOME = _xdg_dir("XDG_STATE_HOME", _HOME / ".local" / "state")
_CACHE_HOME = _xdg_dir("XDG_CACHE_HOME", _HOME / ".cache")


def _config_path() -> Path:
    raw = os.getenv("KIYORA_CONFIG", "").strip()
    path = Path(raw).expanduser() if raw else _CONFIG_HOME / "kiyora" / "kiyora.toml"
    return path if path.is_absolute() else (Path.cwd() / path).resolve()


CONFIG_FILE = _config_path()
CONFIG_DIR = CONFIG_FILE.parent


def _load_toml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with path.open("rb") as handle:
            value = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    return value


_TOML = _load_toml(CONFIG_FILE)
_PATH_PROVENANCE: dict[str, Path] = {}


def _toml_value(*keys: tuple[str, ...]) -> Any:
    for path in keys:
        value: Any = _TOML
        for part in path:
            if not isinstance(value, dict) or part not in value:
                break
            value = value[part]
        else:
            return value
    return None


def _value(
    env_name: str,
    *toml_keys: tuple[str, ...],
    default: Any,
) -> Any:
    raw = os.getenv(env_name)
    if raw is not None and raw.strip():
        return raw.strip()
    value = _toml_value(*toml_keys)
    return default if value is None else value


def _absolute_path_without_resolving(raw: Any, base: Path) -> Path:
    if not isinstance(raw, (str, Path)):
        raise ConfigError(f"path setting must be a string, got {type(raw).__name__}")
    path = Path(str(raw)).expanduser()
    return path if path.is_absolute() else (base / path).absolute()


def _resolve_path(raw: Any, base: Path) -> Path:
    if not isinstance(raw, (str, Path)):
        raise ConfigError(f"path setting must be a string, got {type(raw).__name__}")
    path = Path(str(raw)).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _path(
    env_name: str,
    *toml_keys: tuple[str, ...],
    default: Path,
) -> Path:
    raw = os.getenv(env_name)
    if raw is not None and raw.strip():
        source = _absolute_path_without_resolving(raw.strip(), Path.cwd())
        resolved = _resolve_path(raw.strip(), Path.cwd())
    else:
        value = _toml_value(*toml_keys)
        if value is None:
            source = Path(default).expanduser().absolute()
            resolved = default
        else:
            source = _absolute_path_without_resolving(value, CONFIG_DIR)
            resolved = _resolve_path(value, CONFIG_DIR)
    _PATH_PROVENANCE[env_name] = source
    return resolved


def _configured_path(
    *toml_keys: tuple[str, ...],
    default: Path,
) -> Path:
    value = _toml_value(*toml_keys)
    return _resolve_path(value, CONFIG_DIR) if value is not None else default


def path_from_environment(env_name: str) -> bool:
    return bool(os.getenv(env_name, "").strip())


def _integer(value: Any, setting: str) -> int:
    if isinstance(value, (bool, float)):
        raise ConfigError(f"{setting} must be an integer")
    if isinstance(value, str) and not re.fullmatch(r"[+-]?\d+", value.strip()):
        raise ConfigError(f"{setting} must be an integer")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{setting} must be an integer") from exc


def _boolean(value: Any, setting: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return True
        if normalized in {"0", "false", "no", "off"}:
            return False
    raise ConfigError(f"{setting} must be a boolean")


def _command(
    env_name: str,
    *toml_keys: tuple[str, ...],
    default: tuple[str, ...] | None = None,
) -> tuple[str, ...] | None:
    raw_env = os.getenv(env_name)
    if raw_env is not None and raw_env.strip():
        command = tuple(shlex.split(raw_env))
        return command or default
    value = _toml_value(*toml_keys)
    if value is None:
        return default
    if isinstance(value, str):
        command = tuple(shlex.split(value))
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        command = tuple(value)
    else:
        raise ConfigError(f"{env_name} must be a string or an array of strings")
    return command or default


DATA_DIR = _path(
    "KIYORA_DATA_DIR",
    ("paths", "data_dir"),
    default=_DATA_HOME / "kiyora",
)
STATE_DIR = _path(
    "KIYORA_STATE_DIR",
    ("paths", "state_dir"),
    default=_STATE_HOME / "kiyora",
)
CACHE_DIR = _path(
    "KIYORA_CACHE_DIR",
    ("paths", "cache_dir"),
    default=_CACHE_HOME / "kiyora",
)
ASSETS_DIR = _path(
    "KIYORA_ASSETS_DIR",
    ("paths", "assets_dir"),
    default=PACKAGED_ASSETS_DIR if PACKAGED_ASSETS_DIR.is_dir() else BASE_DIR,
)

INPUT_DIR = _path(
    "KIYORA_INPUT_DIR",
    ("paths", "input_dir"),
    default=DATA_DIR / "inputs",
)
OUTPUT_DIR = _path(
    "KIYORA_OUTPUT_DIR",
    ("paths", "output_dir"),
    default=DATA_DIR / "outputs",
)
LOG_DIR = _path(
    "KIYORA_LOG_DIR",
    ("paths", "log_dir"),
    default=STATE_DIR / "logs",
)
DB_PATH = _path(
    "KIYORA_DB_PATH",
    ("paths", "db_path"),
    default=STATE_DIR / "kiyora.db",
)

WORKFLOWS_DIR = ASSETS_DIR / "workflows"
STUDIO_TEMPLATES_DIR = ASSETS_DIR / "studio" / "templates"
STUDIO_SAMPLES_DIR = ASSETS_DIR / "studio" / "samples"
TEMPLATES_DIR = ASSETS_DIR / "templates"
STATIC_DIR = ASSETS_DIR / "static"
LORA_REGISTRY_BASE = _configured_path(
    ("models", "lora_registry"),
    ("paths", "lora_registry"),
    default=ASSETS_DIR / "loras" / "registry.json",
)
LORA_REGISTRY = _path(
    "KIYORA_LORA_REGISTRY",
    ("models", "lora_registry"),
    ("paths", "lora_registry"),
    default=LORA_REGISTRY_BASE,
)
RECIPES_FILE = _path(
    "KIYORA_RECIPES",
    ("paths", "recipes_file"),
    default=DATA_DIR / "recipes.json",
)
MODEL_CATALOG_BASE = _configured_path(
    ("models", "catalog"),
    ("paths", "model_catalog"),
    default=ASSETS_DIR / "models" / "catalog.json",
)
MODEL_CATALOG = _path(
    "KIYORA_MODEL_CATALOG",
    ("models", "catalog"),
    ("paths", "model_catalog"),
    default=MODEL_CATALOG_BASE,
)
OVERLAY_ROOTS = tuple(
    Path(item.strip()).expanduser().resolve()
    for item in os.getenv("KIYORA_OVERLAYS", "").split(os.pathsep)
    if item.strip()
)

COMFY_URL = str(
    _value("KIYORA_COMFY_URL", ("comfyui", "url"), default="http://127.0.0.1:8188")
).rstrip("/")
COMFY_COMMAND = _command(
    "KIYORA_COMFY_COMMAND",
    ("comfyui", "command"),
)
COMFY_WORKDIR = _path(
    "KIYORA_COMFY_WORKDIR",
    ("comfyui", "working_dir"),
    default=DATA_DIR,
)
ENGINE = str(
    _value("KIYORA_ENGINE", ("engine", "id"), ("engine", "engine"), default="auto")
).strip().lower()
if ENGINE not in {"auto", "comfyui", "stable_diffusion_cpp"}:
    ENGINE = "auto"
SDCPP_URL = str(
    _value(
        "KIYORA_SDCPP_URL",
        ("stable_diffusion_cpp", "url"),
        default="http://127.0.0.1:8368",
    )
).rstrip("/")
_SDCPP_URL_HOST = (urlsplit(SDCPP_URL).hostname or "").lower()
if _SDCPP_URL_HOST not in {"127.0.0.1", "::1", "localhost"}:
    raise ConfigError(
        "KIYORA_SDCPP_URL must point to a loopback address; remote "
        "stable-diffusion.cpp servers are not supported."
    )


def _sdcpp_command() -> tuple[str, ...] | None:
    command = _command(
        "KIYORA_SDCPP_COMMAND",
        ("stable_diffusion_cpp", "command"),
    )
    if command:
        return command
    raw = os.getenv("KIYORA_SDCPP_BINARY", "").strip()
    if raw:
        return tuple(shlex.split(raw)) or (raw,)
    value = _toml_value(("stable_diffusion_cpp", "binary"))
    if value is None:
        return None
    if isinstance(value, str):
        command = tuple(shlex.split(value))
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        command = tuple(value)
    else:
        raise ConfigError(
            "KIYORA_SDCPP_BINARY must be a string or an array of strings"
        )
    return command or None


SDCPP_COMMAND = _sdcpp_command()
SDCPP_WORKDIR = _path(
    "KIYORA_SDCPP_WORKDIR",
    ("stable_diffusion_cpp", "working_dir"),
    default=DATA_DIR,
)
SDCPP_API_KEY_FILE = _path(
    "KIYORA_SDCPP_API_KEY_FILE",
    ("stable_diffusion_cpp", "api_key_file"),
    ("paths", "sdcpp_api_key_file"),
    default=STATE_DIR / "stable-diffusion-cpp" / "api-key",
)
COMFY_INPUT_DIR = _path(
    "KIYORA_COMFY_INPUT_DIR",
    ("comfyui", "input_dir"),
    ("paths", "comfy_input_dir"),
    default=_HOME / ".local" / "share" / "ai" / "inputs",
)
def _model_paths() -> tuple[Path, ...]:
    raw = os.getenv("KIYORA_MODEL_PATHS")
    if raw is not None and raw.strip():
        items = [item.strip() for item in raw.split(os.pathsep) if item.strip()]
        return tuple(_resolve_path(item, Path.cwd()) for item in items)
    value = _toml_value(("models", "paths"))
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError("models.paths must be an array of strings")
    return tuple(
        _resolve_path(item, CONFIG_DIR) for item in value if item.strip()
    )


MODELS_DIR = _path(
    "KIYORA_MODELS_DIR",
    ("models", "directory"),
    ("models", "models_dir"),
    ("paths", "models_dir"),
    default=DATA_DIR / "models",
)
MODEL_PATHS = _model_paths()
LLM_URL = str(
    _value("KIYORA_LLM_URL", ("llm", "url"), default="http://127.0.0.1:8080")
).rstrip("/")
LLM_COMMAND = _command(
    "KIYORA_LLM_COMMAND",
    ("llm", "command"),
)
LLM_WORKDIR = _path(
    "KIYORA_LLM_WORKDIR",
    ("llm", "working_dir"),
    default=DATA_DIR,
)

JOB_STALL_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_STALL_TIMEOUT_S",
        ("jobs", "stall_timeout_s"),
        default=180,
    ),
    "KIYORA_JOB_STALL_TIMEOUT_S",
)
JOB_STALL_VIDEO_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_STALL_VIDEO_TIMEOUT_S",
        ("jobs", "stall_video_timeout_s"),
        default=600,
    ),
    "KIYORA_JOB_STALL_VIDEO_TIMEOUT_S",
)
JOB_LOAD_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_LOAD_TIMEOUT_S",
        ("jobs", "load_timeout_s"),
        default=900,
    ),
    "KIYORA_JOB_LOAD_TIMEOUT_S",
)
JOB_QUEUE_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_QUEUE_TIMEOUT_S",
        ("jobs", "queue_timeout_s"),
        default=300,
    ),
    "KIYORA_JOB_QUEUE_TIMEOUT_S",
)
JOB_DECODE_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_DECODE_TIMEOUT_S",
        ("jobs", "decode_timeout_s"),
        default=1800,
    ),
    "KIYORA_JOB_DECODE_TIMEOUT_S",
)
JOB_FETCH_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_FETCH_TIMEOUT_S",
        ("jobs", "fetch_timeout_s"),
        default=120,
    ),
    "KIYORA_JOB_FETCH_TIMEOUT_S",
)
JOB_CANCEL_RECOVERY_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_CANCEL_RECOVERY_TIMEOUT_S",
        ("jobs", "cancel_recovery_timeout_s"),
        default=60,
    ),
    "KIYORA_JOB_CANCEL_RECOVERY_TIMEOUT_S",
)
JOB_INTERRUPT_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_INTERRUPT_TIMEOUT_S",
        ("jobs", "interrupt_timeout_s"),
        default=3,
    ),
    "KIYORA_JOB_INTERRUPT_TIMEOUT_S",
)
JOB_RAM_MIN_AVAILABLE_MB = _integer(
    _value(
        "KIYORA_JOB_RAM_MIN_AVAILABLE_MB",
        ("jobs", "ram_min_available_mb"),
        default=4096,
    ),
    "KIYORA_JOB_RAM_MIN_AVAILABLE_MB",
)
JOB_MAX_SWAP_USED_MB = _integer(
    _value(
        "KIYORA_JOB_MAX_SWAP_USED_MB",
        ("jobs", "max_swap_used_mb"),
        default=1024,
    ),
    "KIYORA_JOB_MAX_SWAP_USED_MB",
)
JOB_AUTO_RESTART_LIMIT = _integer(
    _value(
        "KIYORA_JOB_AUTO_RESTART_LIMIT",
        ("jobs", "auto_restart_limit"),
        default=2,
    ),
    "KIYORA_JOB_AUTO_RESTART_LIMIT",
)
JOB_AUTO_RESTART_WINDOW_S = _integer(
    _value(
        "KIYORA_JOB_AUTO_RESTART_WINDOW_S",
        ("jobs", "auto_restart_window_s"),
        default=600,
    ),
    "KIYORA_JOB_AUTO_RESTART_WINDOW_S",
)
JOB_COMFY_RESTART_TIMEOUT_S = _integer(
    _value(
        "KIYORA_JOB_COMFY_RESTART_TIMEOUT_S",
        ("jobs", "comfy_restart_timeout_s"),
        default=240,
    ),
    "KIYORA_JOB_COMFY_RESTART_TIMEOUT_S",
)
JOB_AUTO_RESTART_ENABLED = _boolean(
    _value(
        "KIYORA_JOB_AUTO_RESTART_ENABLED",
        ("jobs", "auto_restart_enabled"),
        default=True,
    ),
    "KIYORA_JOB_AUTO_RESTART_ENABLED",
)

BACKENDS_FILE_BASE = _configured_path(
    ("backends", "file"),
    ("paths", "backends_file"),
    default=ASSETS_DIR / "backends.json",
)
BACKENDS_FILE = _path(
    "KIYORA_BACKENDS_FILE",
    ("backends", "file"),
    ("paths", "backends_file"),
    default=BACKENDS_FILE_BASE,
)

HOST = str(_value("KIYORA_HOST", ("server", "host"), default="127.0.0.1"))
PORT = _integer(_value("KIYORA_PORT", ("server", "port"), default=7860), "KIYORA_PORT")
MAX_UPLOAD_BYTES = (
    _integer(
        _value(
            "KIYORA_MAX_UPLOAD_MB",
            ("server", "max_upload_mb"),
            default=500,
        ),
        "KIYORA_MAX_UPLOAD_MB",
    )
    * 1024
    * 1024
)
INTAKE_TOKEN = str(
    _value("KIYORA_INTAKE_TOKEN", ("security", "intake_token"), default="")
).strip()
UI_TOKEN = str(
    _value("KIYORA_UI_TOKEN", ("security", "ui_token"), default="")
).strip()

PUBLIC_URL = str(
    _value("KIYORA_PUBLIC_URL", ("server", "public_url"), default="")
).strip()
WEBHOOK_SECRET = str(
    _value("KIYORA_WEBHOOK_SECRET", ("security", "webhook_secret"), default="")
).strip()
ALLOW_PRIVATE_CALLBACKS = _boolean(
    _value(
        "KIYORA_ALLOW_PRIVATE_CALLBACKS",
        ("security", "allow_private_callbacks"),
        default=True,
    ),
    "KIYORA_ALLOW_PRIVATE_CALLBACKS",
)
ALLOW_OVERLAY_PLUGINS = _boolean(
    _value(
        "KIYORA_ALLOW_OVERLAY_PLUGINS",
        ("security", "allow_overlay_plugins"),
        default=False,
    ),
    "KIYORA_ALLOW_OVERLAY_PLUGINS",
)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
TELEGRAM_INBOUND = _boolean(
    _value(
        "KIYORA_TELEGRAM_INBOUND",
        ("features", "telegram_inbound"),
        default=False,
    ),
    "KIYORA_TELEGRAM_INBOUND",
)

OPENCODE_BIN = str(
    _path(
        "KIYORA_OPENCODE_BIN",
        ("assistant", "opencode_bin"),
        default=_HOME / ".opencode" / "bin" / "opencode",
    )
).strip()
CHAT_MODEL_GUIDE = str(
    _value(
        "KIYORA_CHAT_MODEL_GUIDE",
        ("assistant", "model_guide"),
        default="opencode/deepseek-v4.1-flash-free",
    )
).strip()
CHAT_MODEL_ADMIN = str(
    _value(
        "KIYORA_CHAT_MODEL_ADMIN",
        ("assistant", "model_admin"),
        ("assistant", "model"),
        default="opencode-go/deepseek-v4.1-flash",
    )
).strip()
CHAT_VISION_MODEL = str(
    _value("KIYORA_CHAT_VISION_MODEL", ("assistant", "vision_model"), default="")
).strip()

def resolve_configured_agent(env_name: str, default: str) -> str:
    suffix = env_name.removeprefix("KIYORA_").lower()
    value = str(
        _value(
            env_name,
            ("assistant", suffix),
            ("assistant", suffix.removeprefix("chat_")),
            default=default,
        )
    ).strip()
    return value


CHAT_AGENT_GUIDE = resolve_configured_agent("KIYORA_CHAT_AGENT_GUIDE", "kira-guide")
CHAT_AGENT_ADMIN = resolve_configured_agent("KIYORA_CHAT_AGENT_ADMIN", "kira-admin")
CHAT_AGENT_PROMPT = resolve_configured_agent("KIYORA_CHAT_AGENT_PROMPT", "kira-prompt")
CHAT_TIMEOUT_S = _integer(
    _value("KIYORA_CHAT_TIMEOUT_S", ("assistant", "timeout_s"), default=300),
    "KIYORA_CHAT_TIMEOUT_S",
)
CHAT_ADMIN_ENABLED = _boolean(
    _value("KIYORA_CHAT_ADMIN", ("assistant", "admin"), default=True),
    "KIYORA_CHAT_ADMIN",
)
CHAT_DIR = _path(
    "KIYORA_CHAT_DIR",
    ("assistant", "state_dir"),
    ("paths", "chat_dir"),
    default=STATE_DIR / "chat",
)

CHAT_SANDBOX = str(
    _value("KIYORA_CHAT_SANDBOX", ("assistant", "sandbox"), default="auto")
).strip().lower()
if CHAT_SANDBOX not in {"auto", "strict", "off"}:
    CHAT_SANDBOX = "auto"
BWRAP_BIN = str(
    _value("KIYORA_BWRAP_BIN", ("assistant", "bwrap_bin"), default="bwrap")
).strip() or "bwrap"
CHAT_WORKSPACE = _boolean(
    _value("KIYORA_CHAT_WORKSPACE", ("assistant", "workspace"), default=False),
    "KIYORA_CHAT_WORKSPACE",
)
CHAT_WORKSPACE_DIR = _path(
    "KIYORA_CHAT_WORKSPACE_DIR",
    ("assistant", "workspace_dir"),
    ("paths", "chat_workspace_dir"),
    default=STATE_DIR / "workspaces",
)
CHAT_GUIDE_DIR = _path(
    "KIYORA_CHAT_GUIDE_DIR",
    ("assistant", "guide_dir"),
    ("paths", "chat_guide_dir"),
    default=STATE_DIR / "guide",
)
CHAT_MAX_IMAGE_BYTES = (
    _integer(
        _value(
            "KIYORA_CHAT_MAX_IMAGE_MB",
            ("assistant", "max_image_mb"),
            default=10,
        ),
        "KIYORA_CHAT_MAX_IMAGE_MB",
    )
    * 1024
    * 1024
)

ASSISTANT_PROVIDER = str(
    _value(
        "KIYORA_ASSISTANT_PROVIDER",
        ("assistant", "provider"),
        default="",
    )
).strip().lower()
ASSISTANT_MODEL = str(
    _value(
        "KIYORA_ASSISTANT_MODEL",
        ("assistant", "provider_model"),
        default="",
    )
).strip()
ASSISTANT_ENDPOINT = str(
    _value(
        "KIYORA_ASSISTANT_ENDPOINT",
        ("assistant", "provider_endpoint"),
        default="",
    )
).strip()
ASSISTANT_API_KEY_ENV = str(
    _value(
        "KIYORA_ASSISTANT_API_KEY_ENV",
        ("assistant", "provider_api_key_env"),
        default="",
    )
).strip()

TITLE_LLM = _boolean(
    _value("KIYORA_TITLE_LLM", ("features", "title_llm"), default=True),
    "KIYORA_TITLE_LLM",
)

APP_NAME = "Kiyora"
VERSION = __version__
OUTPUT_PREFIX = "kiyora"


def resolved_path_environment() -> dict[str, str]:
    paths = {
        "KIYORA_CONFIG": CONFIG_FILE,
        "KIYORA_DATA_DIR": DATA_DIR,
        "KIYORA_STATE_DIR": STATE_DIR,
        "KIYORA_CACHE_DIR": CACHE_DIR,
        "KIYORA_ASSETS_DIR": ASSETS_DIR,
        "KIYORA_INPUT_DIR": INPUT_DIR,
        "KIYORA_OUTPUT_DIR": OUTPUT_DIR,
        "KIYORA_LOG_DIR": LOG_DIR,
        "KIYORA_DB_PATH": DB_PATH,
        "KIYORA_MODELS_DIR": MODELS_DIR,
        "KIYORA_OVERLAYS": OVERLAY_ROOTS,
        "KIYORA_COMFY_WORKDIR": COMFY_WORKDIR,
        "KIYORA_COMFY_INPUT_DIR": COMFY_INPUT_DIR,
        "KIYORA_LLM_WORKDIR": LLM_WORKDIR,
        "KIYORA_SDCPP_WORKDIR": SDCPP_WORKDIR,
        "KIYORA_SDCPP_API_KEY_FILE": SDCPP_API_KEY_FILE,
        "KIYORA_CHAT_DIR": CHAT_DIR,
        "KIYORA_CHAT_WORKSPACE_DIR": CHAT_WORKSPACE_DIR,
        "KIYORA_CHAT_GUIDE_DIR": CHAT_GUIDE_DIR,
        "KIYORA_RECIPES": RECIPES_FILE,
        "KIYORA_OPENCODE_BIN": Path(OPENCODE_BIN),
    }
    result = {
        key: str(value.expanduser().resolve())
        for key, value in paths.items()
        if not isinstance(value, tuple)
    }
    result["KIYORA_OVERLAYS"] = os.pathsep.join(str(path) for path in OVERLAY_ROOTS)
    for env_name, selected in (
        ("KIYORA_MODEL_CATALOG", MODEL_CATALOG),
        ("KIYORA_BACKENDS_FILE", BACKENDS_FILE),
        ("KIYORA_LORA_REGISTRY", LORA_REGISTRY),
    ):
        if path_from_environment(env_name):
            result[env_name] = str(selected.expanduser().resolve())
    return result


def application_path_candidates() -> tuple[tuple[str, Path], ...]:
    names = (
        "DATA_DIR",
        "STATE_DIR",
        "CACHE_DIR",
        "ASSETS_DIR",
        "INPUT_DIR",
        "OUTPUT_DIR",
        "LOG_DIR",
        "DB_PATH",
        "LORA_REGISTRY",
        "RECIPES_FILE",
        "MODEL_CATALOG",
        "COMFY_WORKDIR",
        "COMFY_INPUT_DIR",
        "MODELS_DIR",
        "LLM_WORKDIR",
        "SDCPP_WORKDIR",
        "SDCPP_API_KEY_FILE",
        "BACKENDS_FILE",
        "CHAT_DIR",
        "CHAT_WORKSPACE_DIR",
        "CHAT_GUIDE_DIR",
    )
    candidates = [
        (name.lower(), Path(globals()[name]).expanduser().absolute())
        for name in names
    ]
    candidates.extend(
        (env_name.lower(), path.absolute())
        for env_name, path in _PATH_PROVENANCE.items()
    )
    return tuple(candidates)

for directory in (
    DATA_DIR,
    STATE_DIR,
    CACHE_DIR,
    INPUT_DIR,
    OUTPUT_DIR,
    LOG_DIR,
    COMFY_INPUT_DIR,
    SDCPP_WORKDIR,
    SDCPP_API_KEY_FILE.parent,
    CHAT_DIR,
):
    directory.mkdir(parents=True, exist_ok=True)
(LOG_DIR / "errors").mkdir(parents=True, exist_ok=True)
(CHAT_DIR / "screens").mkdir(parents=True, exist_ok=True)
