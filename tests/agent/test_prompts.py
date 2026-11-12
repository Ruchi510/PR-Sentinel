from string import Template

import pytest

from agent.prompts import (
    PROMPT_PLACEHOLDERS,
    PROMPT_VERSIONS,
    PromptError,
    load_prompt,
    render_prompt,
)


@pytest.mark.parametrize("name", sorted(PROMPT_VERSIONS))
def test_every_declared_prompt_has_a_file_with_content(name):
    assert len(load_prompt(name).strip()) > 200


@pytest.mark.parametrize("name", sorted(PROMPT_VERSIONS))
def test_every_prompt_declares_exactly_the_placeholders_it_uses(name):
    used = set(Template(load_prompt(name)).get_identifiers())

    assert used == set(PROMPT_PLACEHOLDERS[name])


@pytest.mark.parametrize("name", sorted(PROMPT_VERSIONS))
def test_every_prompt_renders_when_given_its_placeholders(name):
    values = {key: f"<{key}>" for key in PROMPT_PLACEHOLDERS[name]}

    rendered = render_prompt(name, **values)

    assert all(f"<{key}>" in rendered for key in values)
    assert "$" not in rendered


def test_versions_and_placeholders_cover_the_same_prompts():
    assert set(PROMPT_VERSIONS) == set(PROMPT_PLACEHOLDERS)


def test_an_unknown_prompt_is_an_error():
    with pytest.raises(PromptError):
        load_prompt("reviewer_astrology")


def test_rendering_without_every_placeholder_is_an_error():
    with pytest.raises(KeyError):
        render_prompt("planner")


def test_reviewer_prompts_forbid_inventing_line_numbers():
    for name in ("reviewer_security", "reviewer_logic", "reviewer_tests"):
        assert "addressable_lines" in load_prompt(name)
