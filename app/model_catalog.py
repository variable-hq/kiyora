from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import config, overlays

SCHEMA_VERSION = 1
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REVISION = re.compile(r"^[0-9a-f]{40,64}$")
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ENGINES = {"comfyui", "stable_diffusion_cpp"}
_ARTIFACT_KEYS = {
    "id",
    "role",
    "repository",
    "revision",
    "source",
    "destination",
    "url",
    "source_bytes",
    "disk_bytes",
    "sha256",
    "auth",
}
_LICENSE_KEYS = {"id", "name", "url"}
_REQUIREMENT_KEYS = {
    "vram_min_mib",
    "vram_recommended_mib",
    "ram_min_mib",
    "ram_recommended_mib",
    "backends",
    "os",
    "architectures",
}
_OPTIONAL_REQUIREMENT_KEYS = {
    "os_min_version",
    "unified_memory_min_mib",
    "unified_memory_recommended_mib",
}
_VARIANT_KEYS = {
    "id",
    "name",
    "default",
    "repository",
    "revision",
    "auth",
    "gated",
    "license",
    "source_bytes_total",
    "disk_bytes_total",
    "requirements",
    "artifacts",
    "profiles",
    "fallback_variant_ids",
    "notes",
    "rating",
    "engines",
}
_BUNDLE_KEYS = {"id", "name", "kind", "default", "description", "variants"}
_ROOT_KEYS = {"schema_version", "generated_at", "bundles"}
_BACKENDS = {"cuda", "rocm", "vulkan", "mps", "metal", "cpu"}
_ROLES = {"checkpoint", "diffusion", "text_encoder", "vae", "lora", "controlnet"}


class CatalogError(RuntimeError):
    pass


@dataclass(frozen=True)
class Artifact:
    id: str
    role: str
    repository: str
    revision: str
    source: str
    destination: str
    url: str
    source_bytes: int
    disk_bytes: int
    sha256: str
    auth: str


@dataclass(frozen=True)
class License:
    id: str
    name: str
    url: str


@dataclass(frozen=True)
class Requirements:
    vram_min_mib: int | None
    vram_recommended_mib: int | None
    ram_min_mib: int | None
    ram_recommended_mib: int | None
    backends: tuple[str, ...]
    os: tuple[str, ...]
    architectures: tuple[str, ...]
    os_min_version: str | None = None
    unified_memory_min_mib: int | None = None
    unified_memory_recommended_mib: int | None = None


@dataclass(frozen=True)
class Variant:
    id: str
    name: str
    default: bool
    repository: str
    revision: str
    auth: str
    gated: bool
    license: License
    source_bytes_total: int
    disk_bytes_total: int
    requirements: Requirements
    artifacts: tuple[Artifact, ...]
    profiles: tuple[str, ...]
    fallback_variant_ids: tuple[str, ...]
    notes: str | None
    rating: str = "public"
    origin: str = "core"
    engines: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return self.rating in {"public", "sfw"}

    @property
    def required_artifacts(self) -> tuple[Artifact, ...]:
        return self.artifacts


@dataclass(frozen=True)
class Bundle:
    id: str
    name: str
    kind: str
    default: bool
    description: str
    variants: tuple[Variant, ...]

    def default_variant(self) -> Variant | None:
        return next((variant for variant in self.variants if variant.default), None)


@dataclass(frozen=True)
class Catalog:
    schema_version: int
    generated_at: str
    bundles: tuple[Bundle, ...]

    def bundle(self, bundle_id: str) -> Bundle | None:
        return next((bundle for bundle in self.bundles if bundle.id == bundle_id), None)

    def variant(self, variant_id: str) -> tuple[Bundle, Variant] | None:
        for bundle in self.bundles:
            for variant in bundle.variants:
                if variant.id == variant_id:
                    return bundle, variant
        return None

    def defaults(self) -> dict[str, Bundle]:
        return {bundle.kind: bundle for bundle in self.bundles if bundle.default}


def _fail(path: str, message: str) -> CatalogError:
    return CatalogError(f"{path}: {message}")


def _object(
    value: Any,
    path: str,
    keys: set[str],
    *,
    optional: set[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _fail(path, "must be an object")
    optional = optional or set()
    missing = keys - optional - value.keys()
    unknown = value.keys() - keys
    if missing:
        raise _fail(path, f"missing fields: {', '.join(sorted(missing))}")
    if unknown:
        raise _fail(path, f"unknown fields: {', '.join(sorted(unknown))}")
    return value


def _string(value: Any, path: str, *, optional: bool = False) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _fail(path, "must be a non-empty string")
    return value.strip()


def _identifier(value: Any, path: str) -> str:
    text = _string(value, path)
    assert text is not None
    if not _ID.fullmatch(text):
        raise _fail(path, "must contain only lowercase letters, digits, '.', '_' or '-'")
    return text


def _positive_int(value: Any, path: str, *, nullable: bool = False) -> int | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _fail(path, "must be a positive integer")
    return value


def _repository(value: Any, path: str) -> str:
    text = _string(value, path)
    assert text is not None
    if not _REPOSITORY.fullmatch(text):
        raise _fail(path, "must be an owner/repository Hugging Face id")
    return text


def _revision(value: Any, path: str) -> str:
    text = _string(value, path)
    assert text is not None
    if not _REVISION.fullmatch(text):
        raise _fail(path, "must be a pinned lowercase commit id")
    return text


def _boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise _fail(path, "must be a boolean")
    return value


def _strings(value: Any, path: str, *, unique: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise _fail(path, "must be an array")
    result: list[str] = []
    for index, item in enumerate(value):
        text = _string(item, f"{path}[{index}]")
        assert text is not None
        result.append(text)
    if unique and len(result) != len(set(result)):
        raise _fail(path, "must not contain duplicates")
    return tuple(result)


def _safe_relative(value: Any, path: str) -> str:
    text = _string(value, path)
    assert text is not None
    candidate = Path(text)
    reserved = {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{number}" for number in range(1, 10)),
        *(f"LPT{number}" for number in range(1, 10)),
    }
    normalized = candidate.as_posix()
    parts = text.split("/")
    invalid_chars = set('<>:"|?*')
    invalid_parts = any(
        part.endswith((" ", "."))
        or part.split(".", 1)[0].upper() in reserved
        or any(char in invalid_chars for char in part)
        for part in parts
    )
    if (
        candidate.is_absolute()
        or len(parts) < 1
        or ".." in candidate.parts
        or "\\" in text
        or ":" in text
        or text != normalized
        or text in {"", ".", ".."}
        or text.endswith("/")
        or any(part in {"", ".", ".."} for part in parts)
        or invalid_parts
        or any(ord(char) < 32 for char in text)
    ):
        raise _fail(path, "must be a canonical safe relative file path")
    return normalized


def _https_url(value: Any, path: str) -> str:
    text = _string(value, path)
    assert text is not None
    parsed = urlparse(text)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise _fail(path, "must be a credential-free HTTPS URL")
    return text


def _license(value: Any, path: str) -> License:
    data = _object(value, path, _LICENSE_KEYS)
    identifier = _identifier(data["id"], f"{path}.id")
    name = _string(data["name"], f"{path}.name")
    url = _https_url(data["url"], f"{path}.url")
    assert name is not None
    return License(identifier, name, url)


def _requirements(value: Any, path: str) -> Requirements:
    data = _object(
        value,
        path,
        _REQUIREMENT_KEYS | _OPTIONAL_REQUIREMENT_KEYS,
        optional=_OPTIONAL_REQUIREMENT_KEYS,
    )
    vram_min = _positive_int(data["vram_min_mib"], f"{path}.vram_min_mib", nullable=True)
    vram_recommended = _positive_int(
        data["vram_recommended_mib"], f"{path}.vram_recommended_mib", nullable=True
    )
    ram_min = _positive_int(data["ram_min_mib"], f"{path}.ram_min_mib", nullable=True)
    ram_recommended = _positive_int(
        data["ram_recommended_mib"], f"{path}.ram_recommended_mib", nullable=True
    )
    unified_min = _positive_int(
        data.get("unified_memory_min_mib"),
        f"{path}.unified_memory_min_mib",
        nullable=True,
    )
    unified_recommended = _positive_int(
        data.get("unified_memory_recommended_mib"),
        f"{path}.unified_memory_recommended_mib",
        nullable=True,
    )
    os_min_version = _string(
        data.get("os_min_version"),
        f"{path}.os_min_version",
        optional=True,
    )
    if os_min_version is not None and not re.fullmatch(
        r"\d+(?:\.\d+){1,3}",
        os_min_version,
    ):
        raise _fail(path, "os_min_version must contain a dotted numeric version")
    backends = _strings(data["backends"], f"{path}.backends")
    os_names = _strings(data["os"], f"{path}.os")
    architectures = _strings(data["architectures"], f"{path}.architectures")
    unknown = set(backends) - _BACKENDS
    if unknown:
        raise _fail(f"{path}.backends", f"unknown backends: {', '.join(sorted(unknown))}")
    if not backends or not os_names or not architectures:
        raise _fail(path, "backends, os and architectures must not be empty")
    if vram_min is not None and vram_recommended is not None and vram_recommended < vram_min:
        raise _fail(path, "vram_recommended_mib must be at least vram_min_mib")
    if ram_min is not None and ram_recommended is not None and ram_recommended < ram_min:
        raise _fail(path, "ram_recommended_mib must be at least ram_min_mib")
    if (
        unified_min is not None
        and unified_recommended is not None
        and unified_recommended < unified_min
    ):
        raise _fail(
            path,
            "unified_memory_recommended_mib must be at least unified_memory_min_mib",
        )
    return Requirements(
        vram_min,
        vram_recommended,
        ram_min,
        ram_recommended,
        backends,
        os_names,
        architectures,
        os_min_version,
        unified_min,
        unified_recommended,
    )


def _artifact(value: Any, path: str) -> Artifact:
    data = _object(value, path, _ARTIFACT_KEYS)
    identifier = _identifier(data["id"], f"{path}.id")
    role = _string(data["role"], f"{path}.role")
    assert role is not None
    if role not in _ROLES:
        raise _fail(f"{path}.role", f"must be one of {', '.join(sorted(_ROLES))}")
    repository = _repository(data["repository"], f"{path}.repository")
    revision = _revision(data["revision"], f"{path}.revision")
    source = _safe_relative(data["source"], f"{path}.source")
    destination = _safe_relative(data["destination"], f"{path}.destination")
    url = _https_url(data["url"], f"{path}.url")
    source_bytes = _positive_int(data["source_bytes"], f"{path}.source_bytes")
    disk_bytes = _positive_int(data["disk_bytes"], f"{path}.disk_bytes")
    sha256 = _string(data["sha256"], f"{path}.sha256")
    auth = _string(data["auth"], f"{path}.auth")
    assert all(value is not None for value in (
        repository, revision, source_bytes, disk_bytes, sha256, auth
    ))
    if not _SHA256.fullmatch(sha256):
        raise _fail(f"{path}.sha256", "must be 64 lowercase hexadecimal characters")
    if auth != "none":
        raise _fail(f"{path}.auth", "starter catalog artifacts must not require auth")
    expected_url = f"https://huggingface.co/{repository}/resolve/{revision}/{source}"
    if url != expected_url:
        raise _fail(f"{path}.url", f"must be {expected_url}")
    return Artifact(
        identifier,
        role,
        repository,
        revision,
        source,
        destination,
        url,
        source_bytes,
        disk_bytes,
        sha256,
        auth,
    )


def _variant(value: Any, path: str, *, origin: str = "external") -> Variant:
    data = _object(value, path, _VARIANT_KEYS, optional={"rating", "engines"})
    identifier = _identifier(data["id"], f"{path}.id")
    name = _string(data["name"], f"{path}.name")
    repository = _repository(data["repository"], f"{path}.repository")
    revision = _revision(data["revision"], f"{path}.revision")
    auth = _string(data["auth"], f"{path}.auth")
    gated = _boolean(data["gated"], f"{path}.gated")
    assert name is not None and repository is not None and revision is not None
    assert auth is not None
    if auth != "none" or gated:
        raise _fail(path, "starter variants must be ungated and require no auth")
    source_total = _positive_int(
        data["source_bytes_total"], f"{path}.source_bytes_total"
    )
    disk_total = _positive_int(data["disk_bytes_total"], f"{path}.disk_bytes_total")
    license_value = _license(data["license"], f"{path}.license")
    requirements = _requirements(data["requirements"], f"{path}.requirements")
    if not isinstance(data["artifacts"], list) or not data["artifacts"]:
        raise _fail(f"{path}.artifacts", "must be a non-empty array")
    artifacts = tuple(
        _artifact(item, f"{path}.artifacts[{index}]")
        for index, item in enumerate(data["artifacts"])
    )
    if len({item.id for item in artifacts}) != len(artifacts):
        raise _fail(f"{path}.artifacts", "artifact ids must be unique")
    if len({item.destination for item in artifacts}) != len(artifacts):
        raise _fail(f"{path}.artifacts", "artifact destinations must be unique")
    for artifact in artifacts:
        if artifact.repository != repository or artifact.revision != revision:
            raise _fail(
                f"{path}.artifacts",
                "artifact repository and revision must match the variant",
            )
    if sum(item.source_bytes for item in artifacts) != source_total:
        raise _fail(f"{path}.source_bytes_total", "must equal artifact source bytes")
    if sum(item.disk_bytes for item in artifacts) != disk_total:
        raise _fail(f"{path}.disk_bytes_total", "must equal artifact disk bytes")
    if not any(item.role in {"checkpoint", "diffusion"} for item in artifacts):
        raise _fail(f"{path}.artifacts", "must contain a checkpoint or diffusion artifact")
    profiles = _strings(data["profiles"], f"{path}.profiles")
    fallbacks = tuple(
        _identifier(item, f"{path}.fallback_variant_ids[{index}]")
        for index, item in enumerate(
            data["fallback_variant_ids"]
            if isinstance(data["fallback_variant_ids"], list)
            else []
        )
    )
    if not isinstance(data["fallback_variant_ids"], list):
        raise _fail(f"{path}.fallback_variant_ids", "must be an array")
    if len(fallbacks) != len(set(fallbacks)):
        raise _fail(f"{path}.fallback_variant_ids", "must not contain duplicates")
    notes = _string(data["notes"], f"{path}.notes", optional=True)
    rating = (
        _string(data["rating"], f"{path}.rating")
        if "rating" in data
        else "public"
    )
    assert rating is not None
    if rating not in {"public", "sfw", "nsfw"}:
        raise _fail(f"{path}.rating", "must be public, sfw or nsfw")
    engines = _strings(data.get("engines", []), f"{path}.engines")
    unknown_engines = set(engines) - _ENGINES
    if unknown_engines:
        raise _fail(
            f"{path}.engines",
            f"unknown engines: {', '.join(sorted(unknown_engines))}",
        )
    assert source_total is not None and disk_total is not None
    return Variant(
        identifier,
        name,
        _boolean(data["default"], f"{path}.default"),
        repository,
        revision,
        auth,
        gated,
        license_value,
        source_total,
        disk_total,
        requirements,
        artifacts,
        profiles,
        fallbacks,
        notes,
        rating,
        origin,
        engines,
    )


def _bundle(
    value: Any,
    path: str,
    *,
    require_variant_default: bool = True,
    origin: str = "external",
    variant_origins: dict[str, str] | None = None,
) -> Bundle:
    data = _object(value, path, _BUNDLE_KEYS)
    identifier = _identifier(data["id"], f"{path}.id")
    name = _string(data["name"], f"{path}.name")
    kind = _string(data["kind"], f"{path}.kind")
    description = _string(data["description"], f"{path}.description")
    assert name is not None and kind is not None and description is not None
    if kind not in {"image", "video"}:
        raise _fail(f"{path}.kind", "must be 'image' or 'video'")
    if not isinstance(data["variants"], list) or not data["variants"]:
        raise _fail(f"{path}.variants", "must be a non-empty array")
    variants = tuple(
        _variant(
            item,
            f"{path}.variants[{index}]",
            origin=(variant_origins or {}).get(
                str(item.get("id") if isinstance(item, dict) else ""),
                origin,
            ),
        )
        for index, item in enumerate(data["variants"])
    )
    if len({variant.id for variant in variants}) != len(variants):
        raise _fail(f"{path}.variants", "variant ids must be unique")
    if require_variant_default and sum(variant.default for variant in variants) != 1:
        raise _fail(f"{path}.variants", "exactly one variant must be default")
    return Bundle(
        identifier,
        name,
        kind,
        _boolean(data["default"], f"{path}.default"),
        description,
        variants,
    )


def _validate_graph(catalog: Catalog) -> Catalog:
    variant_ids = {variant.id for bundle in catalog.bundles for variant in bundle.variants}
    for bundle in catalog.bundles:
        local_ids = {variant.id for variant in bundle.variants}
        for variant in bundle.variants:
            if variant.id in variant.fallback_variant_ids:
                raise _fail(f"bundle[{bundle.id}].variant[{variant.id}]", "cannot fall back to itself")
            for fallback in variant.fallback_variant_ids:
                if fallback not in variant_ids:
                    raise _fail(
                        f"bundle[{bundle.id}].variant[{variant.id}].fallback_variant_ids",
                        f"unknown variant: {fallback}",
                    )
                if fallback not in local_ids:
                    raise _fail(
                        f"bundle[{bundle.id}].variant[{variant.id}].fallback_variant_ids",
                        "fallbacks must remain in the same bundle",
                    )
    def visit(
        bundle: Bundle,
        variant_id: str,
        visiting: set[str],
        visited: set[str],
    ) -> None:
        if variant_id in visiting:
            raise CatalogError(f"bundle[{bundle.id}]: fallback graph contains a cycle")
        if variant_id in visited:
            return
        visiting.add(variant_id)
        variant = next(item for item in bundle.variants if item.id == variant_id)
        for fallback in variant.fallback_variant_ids:
            visit(bundle, fallback, visiting, visited)
        visiting.remove(variant_id)
        visited.add(variant_id)

    for bundle in catalog.bundles:
        visiting: set[str] = set()
        visited: set[str] = set()
        for item in bundle.variants:
            visit(bundle, item.id, visiting, visited)
    return catalog


def _parse_catalog(
    payload: Any,
    catalog_path: Path,
    *,
    require_defaults: bool = True,
    origin: str = "external",
    variant_origins: dict[str, str] | None = None,
) -> Catalog:
    root = f"{catalog_path}: catalog"
    data = _object(payload, root, _ROOT_KEYS)
    version = data["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        raise _fail(f"{root}.schema_version", f"must be integer {SCHEMA_VERSION}")
    generated_at = _string(data["generated_at"], f"{root}.generated_at")
    assert generated_at is not None
    try:
        parsed_generated_at = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _fail(f"{root}.generated_at", "must be an ISO-8601 timestamp") from exc
    if parsed_generated_at.tzinfo is None:
        raise _fail(f"{root}.generated_at", "must include a time zone")
    if not isinstance(data["bundles"], list) or not data["bundles"]:
        raise _fail(f"{root}.bundles", "must be a non-empty array")
    bundles = tuple(
        _bundle(
            item,
            f"{root}.bundles[{index}]",
            require_variant_default=require_defaults,
            origin=origin,
            variant_origins=variant_origins,
        )
        for index, item in enumerate(data["bundles"])
    )
    if len({bundle.id for bundle in bundles}) != len(bundles):
        raise _fail(f"{root}.bundles", "bundle ids must be unique")
    variant_ids = [variant.id for bundle in bundles for variant in bundle.variants]
    if len(variant_ids) != len(set(variant_ids)):
        raise _fail(f"{root}.bundles", "variant ids must be globally unique")
    if require_defaults:
        for kind in ("image", "video"):
            defaults = [bundle for bundle in bundles if bundle.kind == kind and bundle.default]
            if len(defaults) != 1:
                raise _fail(
                    f"{root}.bundles",
                    f"exactly one default {kind} bundle is required",
                )
    parsed = Catalog(SCHEMA_VERSION, generated_at, bundles)
    try:
        return _validate_graph(parsed) if require_defaults else parsed
    except CatalogError as exc:
        raise CatalogError(f"{catalog_path}: {exc}") from exc


def _read_payload(catalog_path: Path) -> Any:
    try:
        return json.loads(catalog_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CatalogError(f"{catalog_path}: catalog not found") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{catalog_path}:{exc.lineno}: invalid JSON: {exc.msg}") from exc


def load_catalog(path: str | Path | None = None) -> Catalog:
    catalog_path = (
        Path(path).expanduser().resolve()
        if path is not None
        else config.MODEL_CATALOG.resolve()
    )
    if path is not None:
        return _parse_catalog(_read_payload(catalog_path), catalog_path)

    plan = overlays.load_plan()
    overlays.validate_resource(plan, "models")
    model_roots = list(plan.roots("models"))
    env_selected = config.path_from_environment("KIYORA_MODEL_CATALOG")
    if env_selected and not model_roots:
        return _parse_catalog(_read_payload(catalog_path), catalog_path)

    base_path = (
        config.MODEL_CATALOG_BASE
        if env_selected
        else catalog_path
    ).resolve()
    payload = _read_payload(base_path)
    _parse_catalog(payload, base_path)
    layers = model_roots
    if env_selected:
        layers.append(catalog_path)

    merged = json.loads(json.dumps(payload))
    bundle_by_id = {bundle["id"]: bundle for bundle in merged["bundles"]}
    variant_origins = {
        variant["id"]: "core"
        for bundle in merged["bundles"]
        for variant in bundle["variants"]
    }
    for raw_path in layers:
        layer_path = raw_path if raw_path.is_file() else raw_path / "catalog.json"
        layer_payload = _read_payload(layer_path)
        layer_origin = "overlay" if raw_path in model_roots else "environment"
        _parse_catalog(
            layer_payload,
            layer_path,
            require_defaults=False,
            origin=layer_origin,
        )
        for bundle in layer_payload["bundles"]:
            for variant in bundle["variants"]:
                variant_origins[str(variant["id"])] = layer_origin
            existing = bundle_by_id.get(bundle["id"])
            if existing is None:
                bundle_by_id[bundle["id"]] = bundle
                continue
            variants = {item["id"]: item for item in existing["variants"]}
            for variant in bundle["variants"]:
                variants[variant["id"]] = variant
            bundle_by_id[bundle["id"]] = {
                **existing,
                **bundle,
                "variants": list(variants.values()),
            }
    merged["bundles"] = list(bundle_by_id.values())
    return _parse_catalog(
        merged,
        catalog_path,
        origin="core",
        variant_origins=variant_origins,
    )


def catalog_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
