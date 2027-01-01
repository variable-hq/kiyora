from __future__ import annotations

import dataclasses
import json

import pytest

from app import config
from app.workflows import ProfileRegistry, WorkflowError, build_workflow


@pytest.fixture(scope="module")
def registry(tmp_path_factory):
    """Registry with every declared model stubbed out, so tests are hermetic."""
    models = tmp_path_factory.mktemp("models")
    for manifest in config.WORKFLOWS_DIR.glob("*/manifest.json"):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for rel in data.get("requires_models", []):
            path = models / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"stub")
    config.MODELS_DIR = models
    reg = ProfileRegistry()
    reg.reload()
    return reg


def test_profiles_load(registry):
    ids = set(registry.profiles)
    assert {"sdxl_fast", "sdxl_photo", "sdxl_edit",
            "flux3_klein", "flux3_edit",
            "wan_t2v", "wan_i2v", "wan_t2v_paid", "wan_i2v_paid", "vace_edit"} <= ids
    assert registry.get("sdxl_edit").category == "Edit"
    assert registry.get("sdxl_fast").category == "Image"
    assert registry.get("remove_bg").category == "Utility"


def test_profile_modes_follow_tier_and_manifest(tmp_path, monkeypatch):
    workflows = tmp_path / "workflows"
    manifests = {
        "local_only": {},
        "paid_only": {"tier": "premium"},
        "paid_tier": {"tier": "paid"},
        "both": {"modes": ["local", "paid"]},
        "weird": {"modes": ["bogus"]},
    }
    for name, extra in manifests.items():
        directory = workflows / name
        directory.mkdir(parents=True)
        manifest = {"id": name, "name": name, "utility": "remove_bg", **extra}
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(config, "WORKFLOWS_DIR", workflows)

    reg = ProfileRegistry()
    reg.reload()

    assert reg.profiles["local_only"].modes == ["local"]
    assert reg.profiles["paid_only"].modes == ["paid"]
    assert reg.profiles["paid_only"].tier == "paid"
    assert reg.profiles["paid_tier"].modes == ["paid"]
    assert reg.profiles["both"].modes == ["local", "paid"]
    assert reg.profiles["weird"].modes == ["local"]
    assert [item["id"] for item in reg.public_list(mode="paid")] == [
        "both", "paid_only", "paid_tier",
    ]
    assert [item["id"] for item in reg.public_list(mode="local")] == [
        "both", "local_only", "weird",
    ]


def test_sdxl_photo_build(registry):
    profile = registry.get("sdxl_photo")
    workflow, values = build_workflow(
        profile, "photo1", "a portrait", "",
        {"width": 832, "height": 1280, "steps": 30, "cfg": 5.0, "seed": 7}, None,
    )
    assert workflow["4"]["inputs"]["ckpt_name"] == "juggernautXL_ragnarok.safetensors"
    assert "10" not in workflow  # no Lightning LoRA in the photo profile
    assert workflow["3"]["inputs"]["model"] == ["4", 0]
    assert workflow["3"]["inputs"]["steps"] == 30
    assert workflow["6"]["inputs"]["clip"] == ["4", 1]
    assert values["checkpoint"] == "juggernautXL_ragnarok.safetensors"


def test_sdxl_edit_build_uses_img2img(registry):
    profile = registry.get("sdxl_edit")
    workflow, values = build_workflow(
        profile, "edit2", "restyle as gouache", "",
        {"denoise": 0.6, "steps": 5, "cfg": 1.0, "seed": 9}, "source.png",
    )
    assert workflow["45"]["class_type"] == "LoadImage"
    assert workflow["45"]["inputs"]["image"] == "source.png"
    assert workflow["46"]["class_type"] == "VAEEncode"
    assert workflow["46"]["inputs"]["pixels"] == ["45", 0]
    assert workflow["3"]["inputs"]["latent_image"] == ["46", 0]
    assert workflow["3"]["inputs"]["denoise"] == 0.6
    assert workflow["9"]["inputs"]["filename_prefix"] == "kiyora/edit2"
    assert values["denoise"] == 0.6


def test_flux3_klein_build(registry):
    profile = registry.get("flux3_klein")
    workflow, _ = build_workflow(
        profile, "f3a", "a lighthouse at dusk", "",
        {"width": 1024, "height": 1024, "seed": 9}, None,
    )
    assert workflow["20"]["inputs"]["type"] == "flux3"
    assert workflow["40"]["class_type"] == "EmptyFlux2LatentImage"
    assert workflow["50"]["inputs"]["steps"] == 16
    assert workflow["50"]["inputs"]["cfg"] == 1.0
    assert workflow["30"]["inputs"]["text"] == "a lighthouse at dusk"


def test_flux3_edit_uses_reference_latents(registry):
    profile = registry.get("flux3_edit")
    workflow, _ = build_workflow(
        profile, "f3b", "make it winter", "",
        {"seed": 4, "steps": 16}, "ref.png",
    )
    assert workflow["900"]["inputs"]["image"] == "ref.png"
    assert workflow["45"]["inputs"]["images.image0"] == ["900", 0]
    assert workflow["45"]["inputs"]["resolution"] == "resize"
    assert workflow["50"]["inputs"]["latent_image"] == ["45", 2]
    assert workflow["50"]["inputs"]["positive"] == ["45", 0]


def test_flux3_edit_accepts_multiple_references(registry):
    profile = registry.get("flux3_edit")
    workflow, _ = build_workflow(
        profile, "f3m", "make a collage", "", {}, ["a.png", "b.png"],
    )
    assert workflow["900"]["inputs"]["image"] == "a.png"
    assert workflow["901"]["inputs"]["image"] == "b.png"
    assert workflow["45"]["inputs"]["images.image0"] == ["900", 0]
    assert workflow["45"]["inputs"]["images.image1"] == ["901", 0]


def test_reference_count_is_capped(registry):
    profile = registry.get("flux3_edit")
    with pytest.raises(WorkflowError, match="up to 2"):
        build_workflow(profile, "j", "edit", "", {}, ["a", "b", "c", "d", "e"])


def test_current_profiles_advertise_loras(registry):
    for profile_id in ("sdxl_fast", "sdxl_photo",
                       "flux3_klein", "flux3_edit",
                       "wan_t2v", "wan_i2v", "vace_edit"):
        assert registry.profiles[profile_id].public()["supports_loras"] is True


def test_photo_profile_accepts_a_lora(registry):
    profile = registry.get("sdxl_photo")
    workflow, values = build_workflow(
        profile, "photo-lora", "a portrait", "",
        {
            "width": 832, "height": 1280, "seed": 1,
            "loras": [{"file": "sdxl-realism.safetensors", "weight": 0.7, "needs_clip": False}],
        },
        None,
    )
    assert "lora_0" in workflow
    assert workflow["lora_0"]["class_type"] == "LoraLoaderModelOnly"
    assert workflow["lora_0"]["inputs"]["model"] == ["4", 0]
    assert workflow["3"]["inputs"]["model"] == ["lora_0", 0]
    assert values["loras"][0]["file"] == "sdxl-realism.safetensors"


def test_sdxl_build(registry):
    profile = registry.get("sdxl_fast")
    workflow, values = build_workflow(
        profile, "job123", "a fox in snow", "blurry",
        {"width": 768, "height": 768, "steps": 4, "cfg": 1.0, "seed": -1}, None,
    )
    assert workflow["6"]["inputs"]["text"] == "a fox in snow"
    assert workflow["7"]["inputs"]["text"] == "blurry"
    assert workflow["5"]["inputs"]["width"] == 768
    assert workflow["9"]["inputs"]["filename_prefix"] == "kiyora/job123"
    assert values["seed"] != -1


def test_flux3_edit_requires_input(registry):
    profile = registry.get("flux3_edit")
    with pytest.raises(WorkflowError):
        build_workflow(profile, "j", "edit", "", {}, None)


def test_flux3_edit_with_input(registry):
    profile = registry.get("flux3_edit")
    workflow, _ = build_workflow(profile, "j", "change background", "", {}, "input.png")
    assert workflow["900"]["inputs"]["image"] == "input.png"


def test_unknown_profile(registry):
    with pytest.raises(WorkflowError):
        registry.get("nope")


def test_multi_target_param(registry):
    profile = registry.get("vace_edit")
    workflow, _ = build_workflow(
        profile, "j", "restyle", "", {"width": 640, "height": 480}, "clip.mp4"
    )
    assert workflow["60"]["inputs"]["width"] == 640
    assert workflow["50"]["inputs"]["custom_width"] == 640
    assert workflow["60"]["inputs"]["height"] == 480
    assert workflow["50"]["inputs"]["custom_height"] == 480
    assert workflow["50"]["inputs"]["video"] == "clip.mp4"


def test_validation_rejects_bad_width(registry):
    profile = registry.get("sdxl_fast")
    with pytest.raises(WorkflowError):
        build_workflow(profile, "j", "x", "", {"width": 10}, None)


def test_validate_request_fails_fast(registry):
    from app.jobs import validate_request

    profile = registry.get("sdxl_fast")
    validate_request(profile, "ok", "", {"width": 1024}, None)
    with pytest.raises(WorkflowError):
        validate_request(profile, "bad", "", {"width": 10}, None)
    with pytest.raises(WorkflowError):
        validate_request(registry.get("flux3_edit"), "x", "", {}, None)


def test_missing_models_mark_unavailable(tmp_path, monkeypatch):
    from app import config as cfg

    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setattr(cfg, "MODELS_DIR", empty)
    reg = ProfileRegistry()
    reg.reload()
    profile = reg.profiles["sdxl_fast"]
    assert profile.available() is False
    with pytest.raises(WorkflowError):
        reg.get("sdxl_fast")


def test_checkpoint_picker_offers_installed_files(registry):
    profile = registry.get("sdxl_fast")
    field = next(f for f in profile.public_fields() if f["key"] == "checkpoint")
    assert field["type"] == "select"
    assert "sd_xl_base_1.0.safetensors" in field["options"]
    assert field["default"] == "sd_xl_base_1.0.safetensors"


def test_checkpoint_picker_absent_without_mapping(registry):
    # flux3_klein maps no "checkpoint" param, so no picker is injected
    profile = registry.get("flux3_klein")
    assert all(f["key"] != "checkpoint" for f in profile.public_fields())


def test_unknown_checkpoint_rejected(registry):
    profile = registry.get("sdxl_fast")
    with pytest.raises(WorkflowError):
        build_workflow(profile, "j", "x", "", {"checkpoint": "missing.safetensors"}, None)


def test_blank_checkpoint_falls_back_to_graph_default(registry):
    profile = registry.get("sdxl_fast")
    workflow, values = build_workflow(profile, "j", "x", "", {"checkpoint": ""}, None)
    assert "checkpoint" not in values
    assert workflow["4"]["inputs"]["ckpt_name"] == "sd_xl_base_1.0.safetensors"


def test_unregistered_checkpoint_override_is_rejected(registry):
    profile = registry.get("sdxl_fast")
    extra = config.MODELS_DIR / "checkpoints" / "pony.safetensors"
    extra.write_bytes(b"stub")
    try:
        with pytest.raises(WorkflowError, match="must be one of"):
            build_workflow(
                profile, "j", "x", "", {"checkpoint": "pony.safetensors"}, None
            )
    finally:
        extra.unlink()


def test_eta_uses_measured_rate_and_excludes_setup():
    from app.jobs import estimate_eta

    # 5 s setup+first step, then 4 s per step; 3 of 8 done, tail 2 s
    eta, source = estimate_eta(
        value=3, maximum=8, first_progress_ms=5000, elapsed_ms=13000,
        prior={"step_ms": 9000, "tail_ms": 2000},
    )
    assert source == "measured"
    assert eta == 22  # 5 remaining * 4 s + 2 s


def test_eta_falls_back_to_prior_before_second_step():
    from app.jobs import estimate_eta

    eta, source = estimate_eta(
        value=1, maximum=20, first_progress_ms=6000, elapsed_ms=6000,
        prior={"step_ms": 9000, "tail_ms": 3000},
    )
    assert source == "prior"
    assert eta == 174  # 19 * 9 s + 3 s


def test_eta_is_none_without_data():
    from app.jobs import estimate_eta

    assert estimate_eta(value=1, maximum=8, first_progress_ms=None,
                        elapsed_ms=None, prior={}) == (None, None)
    assert estimate_eta(value=0, maximum=0, first_progress_ms=None,
                        elapsed_ms=None, prior={"step_ms": 100}) == (None, None)


def test_stage_metrics_from_ws_marks():
    from app.jobs import stage_metrics

    out = stage_metrics({
        "start": 100.0, "first": 112.0, "first_value": 1,
        "last": 184.0, "last_value": 19, "end": 190.5,
    })
    assert out["setup_ms"] == 12000
    assert out["step_ms"] == 4000.0
    assert out["tail_ms"] == 6500
    assert stage_metrics({}) == {}


def test_paid_wan_profiles_are_paid_only(registry):
    paid_ids = (
        "wan_t2v_paid", "wan_i2v_paid",
        "wan_t2v_paid_fast", "wan_i2v_paid_fast",
    )
    for profile_id in paid_ids:
        profile = registry.get(profile_id)
        assert profile.modes == ["paid"]
        assert profile.tier == "paid"
        assert profile.default_backend == "paid-gpu"
        assert profile.requires_models == []
        assert profile.missing_models() == []
        assert profile.public()["supports_loras"] is (
            profile_id in {"wan_t2v_paid", "wan_i2v_paid"}
        )
    local = {item["id"] for item in registry.public_list(mode="local")}
    paid = {item["id"] for item in registry.public_list(mode="paid")}
    assert set(paid_ids) <= paid
    assert set(paid_ids).isdisjoint(local)


def test_paid_wan_splits_steps_across_two_samplers(registry):
    profile = registry.get("wan_t2v_paid")
    workflow, _ = build_workflow(
        profile,
        "wan-paid",
        "a storm over the sea",
        "static",
        {"steps": 20, "cfg": 4.0, "width": 1280, "height": 720, "length": 81, "seed": 5},
        None,
    )
    assert workflow["75"]["inputs"]["unet_name"] == (
        "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors"
    )
    assert workflow["76"]["inputs"]["unet_name"] == (
        "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"
    )
    assert workflow["81"]["inputs"]["steps"] == 20
    assert workflow["81"]["inputs"]["start_at_step"] == 0
    assert workflow["81"]["inputs"]["end_at_step"] == 10
    assert workflow["78"]["inputs"]["steps"] == 20
    assert workflow["78"]["inputs"]["start_at_step"] == 10
    assert workflow["78"]["inputs"]["end_at_step"] == 20
    assert workflow["81"]["inputs"]["cfg"] == workflow["78"]["inputs"]["cfg"] == 4.0
    assert workflow["81"]["inputs"]["latent_image"] == ["74", 0]
    assert workflow["78"]["inputs"]["latent_image"] == ["81", 0]
    assert workflow["89"]["inputs"]["text"] == "a storm over the sea"
    assert workflow["72"]["inputs"]["text"] == "static"
    assert workflow["115"]["inputs"]["filename_prefix"] == "kiyora/wan-paid"
    assert workflow["74"]["class_type"] == "EmptyHunyuanLatentVideo"
    assert workflow["73"]["inputs"]["vae_name"] == "wan_2.1_vae.safetensors"
    assert workflow["114"]["inputs"]["fps"] == 16


def test_paid_wan_i2v_wires_the_start_image(registry):
    profile = registry.get("wan_i2v_paid")
    workflow, _ = build_workflow(
        profile, "wan-i2v", "the subject turns", "", {"steps": 8, "seed": 1},
        "start.png",
    )
    assert workflow["190"]["class_type"] == "LoadImage"
    assert workflow["190"]["inputs"]["image"] == "start.png"
    assert workflow["98"]["inputs"]["start_image"] == ["190", 0]
    assert workflow["86"]["inputs"]["end_at_step"] == 4
    assert workflow["85"]["inputs"]["start_at_step"] == 4
    assert workflow["85"]["inputs"]["end_at_step"] == 8
    assert workflow["118"]["inputs"]["filename_prefix"] == "kiyora/wan-i2v"
    assert workflow["98"]["class_type"] == "WanImageToVideo"
    assert workflow["90"]["inputs"]["vae_name"] == "wan_2.1_vae.safetensors"
    assert workflow["117"]["inputs"]["fps"] == 16


def test_derived_params_require_an_integer(registry):
    profile = dataclasses.replace(
        registry.get("wan_t2v_paid"),
        derived={"bogus": [{"node": "81", "input": "steps"}]},
    )
    with pytest.raises(WorkflowError, match="must be an integer"):
        build_workflow(profile, "j", "x", "", {"bogus": "x"}, None)


def test_derived_params_reject_a_zero_divisor(registry):
    profile = dataclasses.replace(
        registry.get("wan_t2v_paid"),
        derived={"steps": [{"node": "81", "input": "steps", "div": 0}]},
    )
    with pytest.raises(WorkflowError, match="div must be positive"):
        build_workflow(profile, "j", "x", "", {"steps": 8}, None)


def test_derived_targets_must_exist(registry):
    profile = dataclasses.replace(
        registry.get("wan_t2v_paid"),
        derived={"steps": [{"node": "818", "input": "steps"}]},
    )
    with pytest.raises(WorkflowError, match="missing"):
        build_workflow(profile, "j", "x", "", {"steps": 8}, None)


def _assert_graph_resolves(workflow):
    for node_id, node in workflow.items():
        assert node.get("class_type"), f"{node_id} has no class_type"
        for key, value in (node.get("inputs") or {}).items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                assert value[0] in workflow, f"{node_id}.{key} points at {value[0]}"


def test_paid_graphs_are_structurally_complete(registry):
    for profile_id, inputs in (
        ("wan_t2v_paid", None),
        ("wan_i2v_paid", "start.png"),
        ("wan_t2v_paid_fast", None),
        ("wan_i2v_paid_fast", "start.png"),
        ("vace_edit_paid", "clip.mp4"),
    ):
        workflow, _ = build_workflow(
            registry.get(profile_id), "j", "x", "", {}, inputs
        )
        _assert_graph_resolves(workflow)


def test_paid_wan_chains_loras_into_both_samplers(registry):
    profile = registry.get("wan_t2v_paid")
    chosen = [
        {"id": "style", "file": "style.safetensors", "weight": 0.7},
        {"id": "detail", "file": "detail.safetensors", "weight": 0.5},
    ]
    workflow, values = build_workflow(
        profile, "j", "x", "", {"loras": chosen, "steps": 10}, None
    )
    assert [item["id"] for item in values["loras"]] == ["style", "detail"]
    # Each base gets its own chain: 75 -> lora_0_0 -> lora_0_1, 76 -> lora_1_0 -> lora_1_1
    assert workflow["lora_0_0"]["inputs"]["model"] == ["75", 0]
    assert workflow["lora_0_1"]["inputs"]["model"] == ["lora_0_0", 0]
    assert workflow["lora_1_0"]["inputs"]["model"] == ["76", 0]
    assert workflow["lora_1_1"]["inputs"]["model"] == ["lora_1_0", 0]
    assert workflow["lora_0_0"]["inputs"]["lora_name"] == "style.safetensors"
    assert workflow["lora_1_0"]["inputs"]["lora_name"] == "style.safetensors"
    assert workflow["82"]["inputs"]["model"] == ["lora_0_1", 0]
    assert workflow["86"]["inputs"]["model"] == ["lora_1_1", 0]
    _assert_graph_resolves(workflow)


def test_paid_wan_fast_bakes_lightx2v_and_four_steps(registry):
    profile = registry.get("wan_t2v_paid_fast")
    workflow, _ = build_workflow(profile, "j", "x", "", {"seed": 3}, None)
    assert workflow["200"]["class_type"] == "LoraLoaderModelOnly"
    assert workflow["201"]["class_type"] == "LoraLoaderModelOnly"
    assert "lightx2v_4steps" in workflow["200"]["inputs"]["lora_name"]
    assert "high_noise" in workflow["200"]["inputs"]["lora_name"]
    assert "lightx2v_4steps" in workflow["201"]["inputs"]["lora_name"]
    assert "low_noise" in workflow["201"]["inputs"]["lora_name"]
    assert workflow["82"]["inputs"]["model"] == ["200", 0]
    assert workflow["86"]["inputs"]["model"] == ["201", 0]
    assert workflow["81"]["inputs"]["steps"] == 4
    assert workflow["81"]["inputs"]["end_at_step"] == 2
    assert workflow["78"]["inputs"]["start_at_step"] == 2
    assert workflow["78"]["inputs"]["end_at_step"] == 4
    assert workflow["81"]["inputs"]["cfg"] == workflow["78"]["inputs"]["cfg"] == 1.0
    # The fast profile hides the catalogue picker; the LightX2V pair is baked in.
    assert profile.public()["supports_loras"] is False
    _assert_graph_resolves(workflow)


def test_paid_wan_fast_i2v_wires_start_image(registry):
    profile = registry.get("wan_i2v_paid_fast")
    workflow, _ = build_workflow(profile, "j", "x", "", {}, "start.png")
    assert workflow["190"]["inputs"]["image"] == "start.png"
    assert workflow["98"]["inputs"]["start_image"] == ["190", 0]
    assert workflow["104"]["inputs"]["model"] == ["200", 0]
    assert workflow["103"]["inputs"]["model"] == ["201", 0]
    assert workflow["86"]["inputs"]["end_at_step"] == 2
    assert workflow["85"]["inputs"]["start_at_step"] == 2
    _assert_graph_resolves(workflow)


def test_vace_paid_is_a_paid_video_edit(registry):
    profile = registry.get("vace_edit_paid")
    assert profile.modes == ["paid"]
    assert profile.tier == "paid"
    assert profile.kind == "video"
    assert profile.input_kind() == "video"
    workflow, _ = build_workflow(
        profile, "j", "make it rain", "", {"seed": 4, "strength": 0.8}, "clip.mp4"
    )
    assert workflow["50"]["inputs"]["video"] == "clip.mp4"
    assert workflow["37"]["inputs"]["unet_name"] == (
        "wan2.1_vace_14B_fp16.safetensors"
    )
    assert workflow["60"]["inputs"]["control_video"] == ["50", 0]
    assert workflow["60"]["inputs"]["strength"] == 0.8
    assert workflow["60"]["inputs"]["length"] == 49
    assert workflow["6"]["inputs"]["text"] == "make it rain"
    assert workflow["58"]["inputs"]["filename_prefix"] == "kiyora/j"
    assert workflow["57"]["inputs"]["fps"] == 16
    _assert_graph_resolves(workflow)


def test_paid_filename_fields_fall_back_when_blank(registry):
    profile = registry.get("wan_t2v_paid")
    workflow, _ = build_workflow(
        profile, "j", "x", "", {"vae_name": "", "unet_low": ""}, None
    )
    assert workflow["73"]["inputs"]["vae_name"] == "wan_2.1_vae.safetensors"
    assert workflow["76"]["inputs"]["unet_name"] == (
        "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors"
    )


def test_paid_profiles_sort_cheapest_first(registry):
    paid = registry.public_list(mode="paid")
    estimates = [profile["estimate_usd"] for profile in paid]
    assert estimates == sorted(estimates)
    video = [profile["id"] for profile in paid if profile["category"] == "Video"]
    assert video.index("wan_t2v_paid_fast") < video.index("wan_t2v_paid")
    edited = [profile["id"] for profile in paid if profile["category"] == "Edit"]
    assert edited == ["vace_edit_paid"]
    local = [registry.get(item["id"], check_models=False) for item in registry.public_list(mode="local")]
    assert [profile.order for profile in local] == sorted(
        profile.order for profile in local
    )


HEX_PROFILES_WITH_EVIDENCE: tuple[str, ...] = ()


def test_hex_palette_flag_defaults_off_and_loads(registry, tmp_path, monkeypatch):
    workflows = tmp_path / "workflows"
    for name, extra in {
        "with_hex": {"prompt_hex_colors": True},
        "without_hex": {},
    }.items():
        directory = workflows / name
        directory.mkdir(parents=True)
        manifest = {"id": name, "name": name, "utility": "remove_bg", **extra}
        (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(config, "WORKFLOWS_DIR", workflows)
    reg = ProfileRegistry()
    reg.reload()
    assert reg.profiles["with_hex"].prompt_hex_colors is True
    assert reg.profiles["without_hex"].prompt_hex_colors is False

    enabled = tuple(sorted(
        profile_id
        for profile_id, profile in registry.profiles.items()
        if profile.prompt_hex_colors
    ))
    assert enabled == HEX_PROFILES_WITH_EVIDENCE
