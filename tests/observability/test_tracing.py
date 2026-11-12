import pytest
from langchain_core.callbacks import BaseCallbackHandler

from agent.runner import review_config
from config import ConfigError, Settings
from observability.tracing import trace_metadata, tracing_callbacks


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, github_token="ghp_example", **overrides)


def test_tracing_is_off_by_default():
    assert tracing_callbacks(settings()) == []


def test_disabled_tracing_builds_no_client_even_with_keys_present():
    disabled = settings(
        langfuse_enabled=False, langfuse_public_key="pk-x", langfuse_secret_key="sk-x"
    )

    assert tracing_callbacks(disabled) == []


@pytest.mark.parametrize(
    ("missing", "present"),
    [
        ("LANGFUSE_PUBLIC_KEY", {"langfuse_secret_key": "sk-x"}),
        ("LANGFUSE_SECRET_KEY", {"langfuse_public_key": "pk-x"}),
    ],
)
def test_enabling_tracing_without_its_keys_names_what_is_missing(missing, present):
    with pytest.raises(ConfigError, match=missing):
        tracing_callbacks(settings(langfuse_enabled=True, **present))


def test_enabling_tracing_with_no_keys_at_all_names_both():
    with pytest.raises(ConfigError, match="LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY"):
        tracing_callbacks(settings(langfuse_enabled=True))


def test_the_metadata_identifies_the_run_and_the_pull_request():
    metadata = trace_metadata("run-1", "octocat", "hello-world", 7)

    assert metadata["langfuse_session_id"] == "run-1"
    assert metadata["pull_request"] == "octocat/hello-world#7"
    assert "octocat/hello-world" in metadata["langfuse_tags"]
    assert "pr-7" in metadata["langfuse_tags"]


def test_a_config_without_tracing_carries_only_the_thread():
    config = review_config("run-1", "octocat", "hello-world", 7)

    assert config["configurable"]["thread_id"] == "run-1"
    assert "callbacks" not in config


def test_a_config_with_tracing_keeps_the_thread_and_adds_the_callbacks():
    handler = BaseCallbackHandler()

    config = review_config("run-1", "octocat", "hello-world", 7, [handler])

    assert config["configurable"]["thread_id"] == "run-1"
    assert config["callbacks"] == [handler]
    assert config["metadata"]["run_id"] == "run-1"


def test_enabled_tracing_produces_one_langchain_callback_handler():
    """The only test that touches Langfuse itself, so an import moving again is caught."""
    enabled = settings(
        langfuse_enabled=True,
        langfuse_public_key="pk-lf-test",
        langfuse_secret_key="sk-lf-test",
        langfuse_host="http://localhost:3000",
    )

    handlers = tracing_callbacks(enabled)

    assert len(handlers) == 1
    assert isinstance(handlers[0], BaseCallbackHandler)
