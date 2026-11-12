from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Any

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram
from prometheus_client import generate_latest as _generate

# A registry of our own, so tests read exact values and importing this module twice
# cannot collide with anything already on the global default.
REGISTRY = CollectorRegistry()

runs_total = Counter(
    "runs_total",
    "Review runs, counted at each point their status is actually known.",
    ["status"],
    registry=REGISTRY,
)

findings_total = Counter(
    "findings_total",
    "Findings that survived filtering and were attached to a draft review.",
    ["severity"],
    registry=REGISTRY,
)

tool_call_duration_seconds = Histogram(
    "tool_call_duration_seconds",
    "Time spent in one MCP tool call the graph made deliberately.",
    ["tool"],
    registry=REGISTRY,
)

llm_tokens_total = Counter(
    "llm_tokens_total",
    "Tokens spent, split by the graph node that spent them.",
    ["node", "type"],
    registry=REGISTRY,
)

run_duration_seconds = Histogram(
    "run_duration_seconds",
    "Time from starting a review to the point it stopped for a person.",
    registry=REGISTRY,
)

TOKEN_FIELDS = {"input": "input_tokens", "output": "output_tokens"}


def record_run_started() -> None:
    runs_total.labels(status="started").inc()


def record_run_finished(status: str, seconds: float | None = None) -> None:
    runs_total.labels(status=status).inc()
    if seconds is not None:
        run_duration_seconds.observe(seconds)


def record_findings(severities: Iterable[str]) -> None:
    for severity in severities:
        findings_total.labels(severity=str(severity)).inc()


def record_tokens(node: str, usage: Mapping[str, Any] | None) -> None:
    """Record what a node spent. A usage report without a breakdown records nothing."""
    for kind, field in TOKEN_FIELDS.items():
        spent = (usage or {}).get(field)
        if spent:
            llm_tokens_total.labels(node=node, type=kind).inc(spent)


@asynccontextmanager
async def time_tool(tool: str) -> AsyncIterator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        tool_call_duration_seconds.labels(tool=tool).observe(perf_counter() - started)


@asynccontextmanager
async def observe_run(on_success: str = "awaiting_approval") -> AsyncIterator[None]:
    """Count a run at both ends, and say which end it reached rather than assuming."""
    record_run_started()
    started = perf_counter()
    try:
        yield
    except BaseException:
        record_run_finished("failed", perf_counter() - started)
        raise
    record_run_finished(on_success, perf_counter() - started)


def render() -> tuple[bytes, str]:
    return _generate(REGISTRY), CONTENT_TYPE_LATEST
