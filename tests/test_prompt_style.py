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
