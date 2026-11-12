from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from config import ConfigError, Settings

REQUIRED_KEYS = ("langfuse_public_key", "langfuse_secret_key")


def tracing_callbacks(settings: Settings) -> list[BaseCallbackHandler]:
    """The callbacks that trace a run, or an empty list when tracing is off.

    Returning callbacks rather than reaching into the graph keeps Langfuse out of every
    node, so turning tracing off changes nothing about how a review runs.
    """
    if not settings.langfuse_enabled:
        return []

    missing = [name.upper() for name in REQUIRED_KEYS if not getattr(settings, name)]
    if missing:
        raise ConfigError(
            f"LANGFUSE_ENABLED is true but {' and '.join(missing)} is not set. "
            "Set the keys or turn tracing off, rather than running half configured."
        )

    # Imported here so the package is only touched when tracing is actually wanted.
    from langfuse import Langfuse
    from langfuse.langchain import CallbackHandler

    Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
        environment=settings.environment,
    )
    return [CallbackHandler()]


def trace_metadata(run_id: str, owner: str, repo: str, pr_number: int) -> dict[str, Any]:
    """Tags that make a trace findable by the run and the pull request it belongs to."""
    return {
        "langfuse_session_id": run_id,
        "langfuse_tags": [f"{owner}/{repo}", f"pr-{pr_number}"],
        "run_id": run_id,
        "pull_request": f"{owner}/{repo}#{pr_number}",
    }
