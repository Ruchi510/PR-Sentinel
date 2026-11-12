from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_groq import ChatGroq
from pydantic import BaseModel

from config import ConfigError, Settings

# Groq's free tier caps tokens per minute, and a parallel fan-out will hit it.
# Retrying with the server's Retry-After rides out the window instead of failing.
GROQ_MAX_RETRIES = 6

# gpt-oss bills reasoning tokens as output, so effort is also a cost lever here.
GROQ_EFFORT = {"low": "low", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}


class ModelOutputError(RuntimeError):
    """Raised when a model reply could not be parsed into the schema a node asked for."""


def build_client(settings: Settings) -> BaseChatModel:
    """The chat model for the configured provider, with sampling set the way that provider wants."""
    if settings.llm_provider == "groq":
        return _groq(settings)
    return _anthropic(settings)


def build_model(settings: Settings, schema: type[BaseModel]) -> Runnable:
    """A structured-output runnable, wrapped so callers also get token usage back."""
    method = "function_calling" if settings.llm_provider == "anthropic" else "json_schema"
    return build_client(settings).with_structured_output(schema, method=method, include_raw=True)


def _anthropic(settings: Settings) -> ChatAnthropic:
    if not settings.anthropic_api_key:
        raise ConfigError("ANTHROPIC_API_KEY is not set, so the Anthropic provider cannot run.")
    # Opus 5 rejects temperature and top_p, and effort is the lever in their place.
    return ChatAnthropic(
        model=settings.anthropic_model,
        api_key=settings.anthropic_api_key,
        max_tokens=settings.llm_max_tokens,
        timeout=settings.llm_timeout_seconds,
        output_config={"effort": settings.llm_effort},
    )


def _groq(settings: Settings) -> ChatGroq:
    if not settings.groq_api_key:
        raise ConfigError("GROQ_API_KEY is not set, so the Groq provider cannot run.")
    return ChatGroq(
        model=settings.groq_model,
        api_key=settings.groq_api_key,
        temperature=0.0,
        max_tokens=settings.llm_max_tokens,
        timeout=settings.llm_timeout_seconds,
        max_retries=GROQ_MAX_RETRIES,
        reasoning_effort=GROQ_EFFORT[settings.llm_effort],
    )


def unwrap(result: Any) -> tuple[Any, dict[str, Any] | None]:
    """Take a parsed model or an include_raw envelope, reporting usage when it is present."""
    if not (isinstance(result, dict) and "parsed" in result):
        return result, None
    if result.get("parsing_error"):
        raise ModelOutputError(str(result["parsing_error"]))
    if result["parsed"] is None:
        raise ModelOutputError("The model returned no parsable structured output.")
    return result["parsed"], getattr(result.get("raw"), "usage_metadata", None)
