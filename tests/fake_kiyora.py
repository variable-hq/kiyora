"""A stand-in for the Kiyora HTTP API, shared by the agent-tool and MCP tests."""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

INVENTORY = {
    "schema_version": 1,
    "generated_at": "2026-12-21T12:00:00Z",
    "models_root": {
        "path": "/mnt/ai/models", "exists": True, "writable": True,
        "source": "configured",
    },
    "folders": [{
        "name": "checkpoints", "path": "/mnt/ai/models/checkpoints",
        "sources": ["configured"], "authority": "verified_local",
        "exists": True, "writable": True, "file_count": 2, "truncated": False,
    }],
    "profiles": [
        {
            "id": "sdxl_fast", "name": "SDXL (Fast)", "kind": "image",
            "available": True, "requires_models": ["checkpoints/sdxl_fast.safetensors"],
            "missing_models": [],
        },
        {
            "id": "sdxl_photo", "name": "SDXL (Juggernaut)", "kind": "image",
            "available": False, "requires_models": ["checkpoints/juggernaut.safetensors"],
            "missing_models": ["checkpoints/juggernaut.safetensors"],
        },
    ],
    "files": [
        {
            "folder": "checkpoints", "name": "sdxl_fast.safetensors",
            "relative_path": "checkpoints/sdxl_fast.safetensors",
            "path": "/mnt/ai/models/checkpoints/sdxl_fast.safetensors",
            "source": "configured", "size_bytes": 123, "mtime": 1760000000,
            "referenced_by": ["sdxl_fast"], "orphan": False, "partial": False,
            "broken_symlink": False,
        },
        {
            "folder": "diffusion_models", "name": "juggernaut.safetensors",
            "relative_path": "diffusion_models/juggernaut.safetensors",
            "path": "/mnt/ai/models/diffusion_models/juggernaut.safetensors",
            "source": "configured", "size_bytes": 234, "mtime": 1760000100,
            "referenced_by": [], "orphan": True, "partial": False,
            "broken_symlink": False,
        },
    ],
    "near_misses": [{
        "expected": "checkpoints/juggernaut.safetensors",
        "found": "diffusion_models/juggernaut.safetensors",
        "reason": "wrong_folder",
        "suggestion": "Move or symlink it to models/checkpoints/juggernaut.safetensors.",
    }],
    "warnings": [{
        "code": "partial_file", "message": "A partial download file is present.",
        "path": "checkpoints/foo.safetensors.part",
    }],
    "operations": [{
        "operation_id": "op-1", "kind": "model", "variant_id": "starter-image",
        "state": "failed", "action": "install", "error_code": "DESTINATION_CONFLICT",
        "error_message": "A different file already exists.",
    }],
    "limits": {"max_files": 2000, "max_folders": 32, "truncated": False},
}

PROFILES = [
    {
        "id": "sdxl_fast", "name": "SDXL (Fast)", "kind": "image", "available": True,
        "enabled": True, "modes": ["local"],
        "presets": {"quality": {"default": "standard", "options": [{"value": "draft"}]}},
        "fields": [{"key": "seed", "type": "int", "default": -1}],
    },
    {
        "id": "qwen_image_paid", "name": "Qwen Image", "kind": "image", "available": True,
        "enabled": True, "modes": ["paid"], "estimate_usd": 0.05,
    },
]


def job(job_id: str = "j1", status: str = "queued", **extra: Any) -> dict[str, Any]:
    return {
        "id": job_id, "status": status, "profile": "sdxl_fast", "prompt": "a teapot",
        "progress_value": 5, "progress_max": 10, "outputs": [], **extra,
    }


class FakeKiyora:
    """Records the calls it receives and answers the few routes the tools use."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.headers: list[httpx.Headers] = []
        self.queue = {"queue_depth": 0, "running": 0}
        self.polls = 0
        self.polled: list[str] = []
        self.fail_reads = False
        self.agent_policy: int | None = 1
        self.queue_status: int | None = None  # force an HTTP error on /api/queue
        self.queue_unreachable = False
        self.draft_partial = False
        self.read_delay = 0.0
        self.inventory = INVENTORY
        self.reload_inventory = None
        self.recipes: list[dict[str, Any]] = []
        self.extract_jobs: dict[str, dict[str, Any]] = {}
        self.extract_status = "succeeded"
        self.asset_failures = 0
        self.already_filed = False
        self.empty_filing_detail = False
        self.filed_assets: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _cast_name(target: Any) -> str:
        words = [
            word for word in str(target).split()
            if word.lower() not in {"the", "a", "an"}
        ]
        raw = " ".join(words)
        return raw[:1].upper() + raw[1:]

    @property
    def posts(self) -> list[Any]:
        return [body for method, _, body in self.calls if method == "POST"]

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path
        self.calls.append((request.method, path, body))
        self.headers.append(request.headers)
        if path == "/api/health":
            return httpx.Response(200, json={
                "app": "Kiyora", "version": "1.0.0",
                "comfy": {"state": "ready", "ok": True, "pid": 1},
                "llm": {"state": "stopped", "ok": False},
            })
        if path == "/api/queue":
            if self.queue_unreachable:
                raise httpx.ConnectError("connection refused", request=request)
            if self.queue_status:
                return httpx.Response(self.queue_status, json={"detail": "nope"})
            if self.agent_policy is None:  # an older server without the route
                return httpx.Response(404, json={"detail": "Not Found"})
            return httpx.Response(200, json={
                "queued": self.queue["queue_depth"], "running": self.queue["running"],
                "agent_policy": self.agent_policy,
            })
        if path == "/api/metrics":
            return httpx.Response(200, json=self.queue)
        if path == "/api/models/inventory":
            return httpx.Response(200, json=self.inventory)
        if path == "/api/profiles":
            if request.url.params.get("mode") == "paid":
                return httpx.Response(200, json={"profiles": PROFILES[1:]})
            return httpx.Response(200, json={"profiles": PROFILES[:1]})
        if path == "/api/profiles/reload" and request.method == "POST":
            if self.reload_inventory is not None:
                self.inventory = self.reload_inventory
            return httpx.Response(200, json={"profiles": PROFILES})
        if path == "/api/jobs" and request.method == "POST":
            return httpx.Response(200, json=job())
        if path == "/api/studio/palettes/measure":
            return httpx.Response(200, json={
                "colors": [{"hex": "#2E3440", "share": 1.0, "name": "charcoal"}],
                "suggested_preset": "nordic",
            })
        if path == "/api/recipes" and request.method == "GET":
            return httpx.Response(200, json={"recipes": self.recipes})
        if path == "/api/recipes" and request.method == "POST":
            entry = dict(body or {})
            existing = next(
                (r for r in self.recipes if r.get("id") == entry.get("id")),
                None,
            )
            if existing is not None:
                existing.update(entry)
                entry = existing
            else:
                entry.setdefault("id", "recipe-1")
                self.recipes.append(entry)
            return httpx.Response(200, json=entry)
        if (
            path.startswith("/api/studio/projects/")
            and path.endswith("/recipe")
            and request.method == "POST"
        ):
            return httpx.Response(200, json={
                "id": "p1", "name": "Styled project", "kind": "image",
                "template": "single", "stage": "draft", "settings": {},
                "anchor": {},
                "items": [{
                    "id": "i1", "label": "Scene", "kind": "item",
                    "prompt": "a lantern", "state": "draft", "takes": [],
                }],
            })
        if path in {"/api/jobs/j1", "/api/jobs/j2"}:
            job_id = path.rsplit("/", 1)[1]
            if self.fail_reads:
                raise httpx.ReadTimeout("status read timed out", request=request)
            if self.read_delay:
                await asyncio.sleep(self.read_delay)
            self.polls += 1
            self.polled.append(job_id)
            done = self.polls >= 2
            return httpx.Response(200, json=job(
                job_id,
                status="succeeded" if done else "running",
                outputs=[{"path": f"{job_id}/a.png", "url": f"/media/outputs/{job_id}/a.png",
                          "kind": "image", "download_name": "kiyora_v1.0_x.png"}] if done else [],
            ))
        if path.startswith("/api/jobs/"):
            job_id = path.rsplit("/", 1)[1]
            if job_id in self.extract_jobs:
                if self.fail_reads:
                    raise httpx.ReadTimeout("status read timed out", request=request)
                if self.read_delay:
                    await asyncio.sleep(self.read_delay)
                entry = self.extract_jobs[job_id]
                return httpx.Response(200, json={
                    **job(job_id, status=entry["status"]),
                    "profile": "flux3_edit",
                    "source": "studio-extract",
                    "project_id": entry["project_id"],
                    "params": entry.get("params", {}),
                })
        if (
            path.startswith("/api/studio/projects/")
            and path.endswith("/extract")
            and request.method == "POST"
        ):
            parts = path.split("/")
            project_id = parts[4]
            job_id = f"ext{len(self.extract_jobs) + 1}"
            body = body or {}
            self.extract_jobs[job_id] = {
                "project_id": project_id,
                "status": self.extract_status,
                "target": body.get("target", ""),
                "name": body.get("name") or self._cast_name(body.get("target", "")),
            }
            return httpx.Response(200, json={
                **job(job_id, status=self.extract_status),
                "profile": "flux3_edit",
                "source": "studio-extract",
                "project_id": project_id,
            })
        if (
            path.startswith("/api/studio/projects/")
            and path.endswith("/assets")
            and request.method == "POST"
        ):
            if self.asset_failures:
                self.asset_failures -= 1
                return httpx.Response(500, json={"detail": "filing failed"})
            project_id = path.split("/")[4]
            job_id = (body or {}).get("job_id", "")
            if self.empty_filing_detail:
                return httpx.Response(200, json={
                    "id": project_id, "assets": [], "extractions": [],
                })
            entry = self.extract_jobs.get(job_id, {})
            if not self.already_filed and job_id not in self.filed_assets:
                self.filed_assets[job_id] = {
                    "id": f"asset-{len(self.filed_assets) + 1}",
                    "name": entry.get("name") or "Red chair",
                    "role": "prop",
                    "source_job_id": job_id,
                }
            assets = [] if self.already_filed else list(self.filed_assets.values())
            return httpx.Response(200, json={
                "id": project_id,
                "assets": assets,
                "extractions": [{
                    "job_id": job_id,
                    "status": "succeeded",
                    "filed": True,
                    "name": entry.get("name") or "Red chair",
                    "target": entry.get("target") or "the red chair",
                }],
            })
        if path == "/api/jobs/missing":
            return httpx.Response(404, json={"detail": "Job not found"})
        if path == "/api/studio/projects/p2/draft":
            if self.draft_partial:
                return httpx.Response(502, json={
                    "detail": "Renderer lost (1 of 2 takes queued; the draft item and its "
                              "queued takes stay on the board)",
                    "partial": True, "item": {"id": "i1"}, "jobs": [job("j1")], "remaining": 1,
                })
            return httpx.Response(200, json={
                "item": {"id": "i1"}, "jobs": [job("j1"), job("j2")],
            })
        return httpx.Response(404, json={"detail": f"unhandled {path}"})


def client(fake: FakeKiyora) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(fake), base_url="http://kiyora.test")
