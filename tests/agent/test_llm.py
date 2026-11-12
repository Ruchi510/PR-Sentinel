import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import AIMessage, HumanMessage
from langchain_groq import ChatGroq

from agent.llm import ModelOutputError, build_client, build_model, unwrap
from agent.models import FindingList
from config import ConfigError, Settings


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, github_token="ghp_example", **overrides)


def test_the_default_provider_is_anthropic():
    assert isinstance(build_client(settings(anthropic_api_key="sk-fake")), ChatAnthropic)


def test_choosing_groq_builds_a_groq_client():
    client = build_client(settings(llm_provider="groq", groq_api_key="gsk-fake"))

    assert isinstance(client, ChatGroq)
    assert client.model_name == "openai/gpt-oss-120b"


def test_groq_without_a_key_is_a_configuration_error():
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        build_client(settings(llm_provider="groq"))


def test_anthropic_without_a_key_is_a_configuration_error():
    with pytest.raises(ConfigError, match="ANTHROPIC_API_KEY"):
        build_client(settings(llm_provider="anthropic"))


def test_the_anthropic_request_carries_no_sampling_parameters():
    client = build_client(settings(anthropic_api_key="sk-fake"))

    payload = client._get_request_payload([HumanMessage("hi")])

    assert "temperature" not in payload
    assert "top_p" not in payload
    assert payload["output_config"] == {"effort": "high"}


def test_groq_is_pinned_to_a_deterministic_temperature():
    client = build_client(settings(llm_provider="groq", groq_api_key="gsk-fake"))

    # langchain-groq rewrites a literal zero, because the Groq API rejects it.
    assert client.temperature < 1e-6


def test_the_effort_setting_reaches_the_anthropic_request():
    client = build_client(settings(anthropic_api_key="sk-fake", llm_effort="low"))

    assert client._get_request_payload([HumanMessage("hi")])["output_config"] == {"effort": "low"}


@pytest.mark.parametrize(
    ("provider", "key"),
    [("anthropic", {"anthropic_api_key": "sk-fake"}), ("groq", {"groq_api_key": "gsk-fake"})],
)
def test_both_providers_produce_a_structured_output_runnable(provider, key):
    model = build_model(settings(llm_provider=provider, **key), FindingList)

    assert hasattr(model, "ainvoke")


def test_unwrap_returns_a_bare_model_untouched():
    findings = FindingList()

    assert unwrap(findings) == (findings, None)


def test_unwrap_reads_usage_from_the_envelope():
    parsed = FindingList()
    envelope = {
        "raw": AIMessage(
            content="", usage_metadata={"input_tokens": 5, "output_tokens": 7, "total_tokens": 12}
        ),
        "parsed": parsed,
        "parsing_error": None,
    }

    value, usage = unwrap(envelope)

    assert value is parsed
    assert usage["total_tokens"] == 12


def test_unwrap_raises_when_the_model_reply_could_not_be_parsed():
    with pytest.raises(ModelOutputError):
        unwrap({"raw": AIMessage(content=""), "parsed": None, "parsing_error": "bad json"})


def test_unwrap_raises_when_nothing_was_parsed_and_no_error_was_given():
    with pytest.raises(ModelOutputError):
        unwrap({"raw": AIMessage(content=""), "parsed": None, "parsing_error": None})


def test_groq_rides_out_the_free_tier_rate_limit():
    from agent.llm import GROQ_MAX_RETRIES

    client = build_client(settings(llm_provider="groq", groq_api_key="gsk-fake"))

    assert client.max_retries == GROQ_MAX_RETRIES >= 5


@pytest.mark.parametrize(
    ("effort", "expected"),
    [("low", "low"), ("medium", "medium"), ("high", "high"), ("xhigh", "high"), ("max", "high")],
)
def test_effort_maps_onto_the_levels_groq_accepts(effort, expected):
    client = build_client(settings(llm_provider="groq", groq_api_key="gsk-fake", llm_effort=effort))

    assert client.reasoning_effort == expected
