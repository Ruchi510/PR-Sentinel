from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig

from agent.graph import run_config
from agent.state import new_state
from observability.metrics import observe_run
from observability.tracing import trace_metadata


def review_config(
    run_id: str,
    owner: str,
    repo: str,
    pr_number: int,
    callbacks: Sequence[BaseCallbackHandler] = (),
) -> RunnableConfig:
    """Address the run, and attach tracing only when there is something to trace with."""
    config = run_config(run_id)
    if callbacks:
        config = {
            **config,
            "callbacks": list(callbacks),
            "metadata": trace_metadata(run_id, owner, repo, pr_number),
        }
    return config


async def start_review(
    graph: Any,
    run_id: str,
    owner: str,
    repo: str,
    pr_number: int,
    callbacks: Sequence[BaseCallbackHandler] = (),
) -> dict[str, Any]:
    """Start one review and count it. Every caller comes through here, so runs count once."""
    async with observe_run():
        return await graph.ainvoke(
            new_state(run_id, owner, repo, pr_number),
            review_config(run_id, owner, repo, pr_number, callbacks),
        )
