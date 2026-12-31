from app import prompt_style as ps


def test_blank_style_returns_user_prompt():
    assert ps.compose_prompt("  a fox  ", "") == "a fox"


def test_append_without_placeholder():
    assert ps.compose_prompt("a fox,", "anime key visual") == "a fox, anime key visual"


def test_placeholder_replaced_everywhere():
    assert ps.compose_prompt("a fox", "anime {prompt}, cel shading, {prompt}") == \
        "anime a fox, cel shading, a fox"


def test_empty_user_prompt_with_placeholder_cleans_separators():
    assert ps.compose_prompt("", "anime key visual of {prompt}, cel shading") == \
        "anime key visual of, cel shading"


def test_empty_user_prompt_without_placeholder_is_style():
    assert ps.compose_prompt("", "anime key visual") == "anime key visual"


def test_compose_skips_style_already_present():
    assert ps.compose_prompt("a fox, Soft Window Light", "soft window light") == \
        "a fox, Soft Window Light"


def test_merge_negative_dedupes_and_joins():
    assert ps.merge_negative("blurry", "photo, 3d") == "blurry, photo, 3d"
    assert ps.merge_negative("blurry, photo, 3d", "photo, 3d") == "blurry, photo, 3d"
    assert ps.merge_negative("", "photo") == "photo"
    assert ps.merge_negative("blurry", "") == "blurry"


def test_placeholder_alone_composes_to_blank():
    assert ps.is_blank(ps.compose_prompt("", "{prompt}"))
    assert ps.is_blank(ps.compose_prompt("", "{prompt}, , ."))
    assert not ps.is_blank(ps.compose_prompt("", "anime key visual"))


def test_style_record_none_when_blank():
    assert ps.style_record("a", "b", " ", "") is None
    assert ps.style_record("a fox", "", "anime", "") == {
        "text": "anime", "negative": "", "user_prompt": "a fox", "user_negative": ""}


def test_user_parts_reads_a_styled_job():
    job = {
        "prompt": "anime a fox",
        "negative": "blurry, photo",
        "params": {"style": {
            "text": "anime {prompt}",
            "negative": "photo",
            "user_prompt": "a fox",
            "user_negative": "blurry",
        }},
    }
    assert ps.user_parts(job) == ("a fox", "blurry")


def test_user_parts_reads_an_unstyled_job():
    job = {"prompt": "a fox", "negative": "blurry", "params": {"seed": 7}}
    assert ps.user_parts(job) == ("a fox", "blurry")
    assert ps.user_parts({}) == ("", "")


def test_user_parts_falls_back_for_malformed_style():
    for style in (
        "anime",
        {},
        {"user_prompt": "a fox"},
        {"user_prompt": 4, "user_negative": "blurry"},
    ):
        job = {
            "prompt": "anime a fox",
            "negative": "blurry, photo",
            "params": {"style": style},
        }
        assert ps.user_parts(job) == ("anime a fox", "blurry, photo")
    assert ps.user_parts({
        "prompt": "a fox",
        "negative": "blurry",
        "params": "not-a-dict",
    }) == ("a fox", "blurry")
