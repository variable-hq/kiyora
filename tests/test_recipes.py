from __future__ import annotations

import json

import pytest

from app import config, recipes


@pytest.fixture(autouse=True)
def temp_store(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RECIPES_FILE", tmp_path / "recipes.json")
    return tmp_path


def test_upsert_and_list():
    entry = recipes.upsert({
        "name": "Moody portrait",
        "profile": "sdxl_fast",
        "prompt": "A brass key resting on dark velvet",
        "presets": {"quality": "high", "aspect": "2:3"},
        "params": {"width": 900, "loras": [{"id": "x"}], "lora_mode": "manual"},
        "loras": [{"id": "sdxl-realism", "weight": 0.85}],
        "references": [
            {"kind": "image", "name": "pose.png"},
            {"kind": "image", "name": "lighting.png"},
        ],
        "lora_mode": "manual",
        "negative": "blurry",
    })
    assert entry["id"]
    assert entry["profile"] == "sdxl_fast"
    assert entry["prompt"] == "A brass key resting on dark velvet"
    # lora bookkeeping stays in `loras`, never duplicated into params
    assert "loras" not in entry["params"]
    assert entry["loras"] == [{"id": "sdxl-realism", "weight": 0.85}]
    assert entry["references"] == [
        {"kind": "image", "name": "pose.png"},
        {"kind": "image", "name": "lighting.png"},
    ]
    assert len(recipes.load()) == 1


def test_references_drop_malformed_entries_and_cap_length():
    entry = recipes.upsert({
        "name": "Many refs",
        "profile": "flux3_edit",
        "references": [{"kind": "image", "name": f"r{i}.png"} for i in range(15)]
        + ["not-a-dict", {"name": "kept"}],
    })
    refs = entry["references"]
    assert len(refs) == 16
    assert refs[0] == {"kind": "image", "name": "r0.png"}
    assert refs[-1] == {"kind": "image", "name": "kept"}


def test_references_keep_upload_pointer_and_drop_blank_ids():
    entry = recipes.upsert({
        "name": "Pointer refs",
        "profile": "flux3_edit",
        "references": [
            {"kind": "image", "name": "pose.png", "upload_id": "u1"},
            {"kind": "image", "name": "light.png", "upload_id": "  "},
        ],
    })
    assert entry["references"] == [
        {"kind": "image", "name": "pose.png", "upload_id": "u1"},
        {"kind": "image", "name": "light.png"},
    ]


def test_non_list_references_are_ignored():
    entry = recipes.upsert({"name": "Bad refs", "profile": "flux3_edit", "references": 7})
    assert entry["references"] == []


def test_update_by_id():
    first = recipes.upsert({"name": "A", "profile": "sdxl_fast"})
    again = recipes.upsert({"id": first["id"], "name": "B", "profile": "flux3_klein"})
    assert again["id"] == first["id"]
    assert again["name"] == "B"
    assert again["profile"] == "flux3_klein"
    assert len(recipes.load()) == 1


def test_delete():
    entry = recipes.upsert({"name": "A", "profile": "sdxl_fast"})
    assert recipes.delete(entry["id"]) is True
    assert recipes.delete(entry["id"]) is False
    assert recipes.load() == []


def test_requires_profile():
    with pytest.raises(ValueError):
        recipes.upsert({"name": "no profile"})


def test_prompt_is_capped():
    entry = recipes.upsert({
        "name": "Long prompt",
        "profile": "sdxl_fast",
        "prompt": "x" * 9000,
    })
    assert len(entry["prompt"]) == 8000


def test_style_fields_are_cleaned_and_capped():
    entry = recipes.upsert({
        "name": "Long style",
        "profile": "sdxl_fast",
        "style": "x" * 2100,
        "style_negative": "y" * 1100,
    })
    assert len(entry["style"]) == 2000
    assert len(entry["style_negative"]) == 1000
    assert "prompt_suffix" not in entry


def test_prompt_suffix_alias_maps_to_style():
    entry = recipes.upsert({"profile": "sdxl_fast", "prompt_suffix": "soft light"})
    assert entry["style"] == "soft light"
    assert "prompt_suffix" not in entry


def test_style_wins_over_prompt_suffix_alias():
    entry = recipes.upsert({
        "profile": "sdxl_fast",
        "style": "anime",
        "prompt_suffix": "soft light",
    })
    assert entry["style"] == "anime"


def test_legacy_prompt_suffix_reads_as_style():
    config.RECIPES_FILE.write_text(json.dumps({"recipes": [{
        "id": "a",
        "profile": "sdxl_fast",
        "prompt_suffix": "film grain",
    }]}), encoding="utf-8")
    entries = recipes.load()
    assert entries[0]["style"] == "film grain"
    assert "prompt_suffix" not in entries[0]


def test_public_recipe_adds_alias_without_mutating_stored_entry():
    entry = recipes.upsert({
        "name": "Alias",
        "profile": "sdxl_fast",
        "style": "soft light",
    })
    public = recipes.public_recipe(entry)
    assert public["style"] == "soft light"
    assert public["prompt_suffix"] == "soft light"
    assert "prompt_suffix" not in entry
    assert "prompt_suffix" not in recipes.load()[0]

    template = recipes.upsert({
        "name": "Template",
        "profile": "sdxl_fast",
        "style": "anime {prompt}",
    })
    public_template = recipes.public_recipe(template)
    assert public_template["style"] == "anime {prompt}"
    assert "prompt_suffix" not in public_template
    assert "prompt_suffix" not in template


def test_from_job_captures_style_and_user_prompt():
    entry = recipes.from_job({
        "id": "abcdef123456",
        "profile": "flux3_klein",
        "prompt": "a fox, anime",
        "negative": "blurry, photo",
        "params": {"style": {
            "text": "anime",
            "negative": "photo",
            "user_prompt": "a fox",
            "user_negative": "blurry",
        }},
    }, "Styled")
    assert entry["prompt"] == "a fox"
    assert entry["style"] == "anime"
    assert entry["style_negative"] == "photo"
    assert entry["negative"] == "blurry"
    assert "style" not in entry["params"]


def test_from_job_captures_lora_selection():
    job = {
        "id": "abcdef123456",
        "profile": "flux3_klein",
        "prompt": "a fox crossing a frozen creek",
        "negative": "text",
        "params": {
            "presets": {"quality": "standard"},
            "loras": [{"id": "qwen-realism", "weight": 0.9}],
            "lora_mode": "manual",
            "width": 1024,
        },
    }
    entry = recipes.from_job(job, "From job")
    assert entry["prompt"] == "a fox crossing a frozen creek"
    assert entry["presets"] == {"quality": "standard"}
    assert entry["loras"] == [{"id": "qwen-realism", "weight": 0.9}]
    assert entry["lora_mode"] == "manual"
    assert entry["params"].get("width") == 1024
    assert "presets" not in entry["params"]
    assert entry["references"] == []


def test_from_job_captures_ordered_references(temp_db):
    first = temp_db.create_upload({
        "id": "u1",
        "original_name": "pose.png",
        "stored_name": "u1_pose.png",
        "path": "/tmp/u1_pose.png",
        "mime": "image/png",
        "size": 10,
        "kind": "image",
        "created_at": "2026-01-02T03:04:05+00:00",
    })
    second = temp_db.create_upload({
        "id": "u2",
        "original_name": "lighting.png",
        "stored_name": "u2_lighting.png",
        "path": "/tmp/u2_lighting.png",
        "mime": "image/png",
        "size": 10,
        "kind": "image",
        "created_at": "2026-01-02T03:04:06+00:00",
    })
    entry = recipes.from_job({
        "id": "abcdef123456",
        "profile": "flux3_edit",
        "params": {},
        "inputs": [second["id"], first["id"]],
    }, "Two refs")
    assert entry["references"] == [
        {"kind": "image", "name": "lighting.png", "upload_id": second["id"]},
        {"kind": "image", "name": "pose.png", "upload_id": first["id"]},
    ]


def test_from_job_updates_existing_recipe_and_keeps_labels():
    existing = recipes.upsert({
        "name": "Portrait",
        "description": "Keep this description",
        "prompt": "old prompt",
        "prompt_suffix": "soft window light",
        "profile": "sdxl_fast",
        "presets": {"aspect": "1:1"},
    })
    entry = recipes.from_job({
        "id": "abcdef123456",
        "profile": "flux3_edit",
        "prompt": "new prompt from the job",
        "params": {"presets": {"aspect": "2:3"}, "width": 832},
        "negative": "blurry",
    }, recipe_id=existing["id"])
    assert entry["id"] == existing["id"]
    assert entry["name"] == "Portrait"
    assert entry["description"] == "Keep this description"
    assert entry["prompt"] == "new prompt from the job"
    assert entry["style"] == "soft window light"
    assert entry["profile"] == "flux3_edit"
    assert entry["presets"] == {"aspect": "2:3"}
    assert entry["params"]["width"] == 832
    assert len(recipes.load()) == 1


@pytest.mark.parametrize("sample", [
    "logo-recipe.json", "anatomy-recipe.json", "anime-restyle-recipe.json",
])
def test_sample_recipes_match_the_post_schema(sample):
    payload = json.loads((config.BASE_DIR / "samples" / sample).read_text(encoding="utf-8"))
    entry = recipes.upsert(payload)
    assert entry["id"]
    assert entry["name"] == payload["name"]
    assert entry["profile"] == payload["profile"]
    assert entry["presets"] == payload.get("presets", {})
    assert entry["loras"] == payload.get("loras", [])
    assert entry["style"] == payload.get("style", "")
