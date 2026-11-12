import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from config import ConfigError, Settings, get_settings


def test_defaults_are_safe_when_env_is_empty():
    settings = Settings(_env_file=None)

    assert settings.allow_posting is False
    assert settings.dry_run is True
    assert settings.max_comments_per_pr == 10
    assert settings.min_confidence == 0.6


def test_default_model_is_opus_5():
    assert Settings(_env_file=None).anthropic_model == "claude-opus-5"


def test_env_overrides_defaults(monkeypatch):
    monkeypatch.setenv("MAX_COMMENTS_PER_PR", "3")
    monkeypatch.setenv("ALLOW_POSTING", "true")

    settings = Settings(_env_file=None)

    assert settings.max_comments_per_pr == 3
    assert settings.allow_posting is True


def test_skip_globs_parse_from_comma_separated_env(monkeypatch):
    monkeypatch.setenv("SKIP_GLOBS", "*.lock, vendor/**  ,  *.min.js")

    assert Settings(_env_file=None).skip_globs == ["*.lock", "vendor/**", "*.min.js"]


def test_skip_globs_have_a_useful_default():
    globs = Settings(_env_file=None).skip_globs

    assert "uv.lock" in globs
    assert "node_modules/**" in globs


def test_github_auth_mode_prefers_app_credentials():
    settings = Settings(
        _env_file=None,
        github_token="ghp_example",
        github_app_id="123",
        github_app_private_key="pem-material",
        github_app_installation_id="456",
    )

    assert settings.github_auth_mode == "app"


def test_github_auth_mode_falls_back_to_pat():
    settings = Settings(_env_file=None, github_token="ghp_example")

    assert settings.github_auth_mode == "pat"


def test_partial_app_credentials_do_not_count_as_app_mode():
    settings = Settings(_env_file=None, github_app_id="123", github_token="ghp_example")

    assert settings.github_auth_mode == "pat"


def test_github_auth_mode_raises_without_any_credentials():
    settings = Settings(_env_file=None)

    with pytest.raises(ConfigError):
        _ = settings.github_auth_mode


@pytest.mark.parametrize("value", [-0.1, 1.5])
def test_min_confidence_must_be_a_probability(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, min_confidence=value)


def test_max_comments_per_pr_must_be_positive():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, max_comments_per_pr=0)


def test_checkpointer_backend_rejects_unknown_values():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, checkpointer_backend="redis")


def test_get_settings_is_cached():
    assert get_settings() is get_settings()


def test_env_example_documents_every_setting():
    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))

    assert documented == {name.upper() for name in Settings.model_fields}
