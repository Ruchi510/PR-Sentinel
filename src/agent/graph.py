from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.runnables import Runnable, RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from agent.llm import build_model
from agent.mcp_toolbox import Toolbox
from agent.models import Category, FindingList, ReviewPlan, Summary
from agent.nodes.aggregator import build_aggregator
from agent.nodes.planner import build_planner
from agent.nodes.reviewer_logic import build_logic_reviewer
from agent.nodes.reviewer_security import build_security_reviewer
from agent.nodes.reviewer_tests import build_tests_reviewer
from agent.state import ReviewState
from config import Settings

REVIEWER_NODES = tuple(f"reviewer_{category.value}" for category in Category)


def run_config(run_id: str) -> RunnableConfig:
    """Address one run. The run id is the checkpointer thread id."""
    return {"configurable": {"thread_id": run_id}}


class ReviewerInput(TypedDict):
    """What a reviewer receives through Send, which is its own files and nothing else."""

    metadata: dict[str, Any]
    existing_comments: list[dict[str, Any]]
    assigned_files: list[dict[str, Any]]


@dataclass(frozen=True)
class Models:
    planner: Runnable
    security: Runnable
    logic: Runnable
    tests: Runnable
    aggregator: Runnable

    @classmethod
    def from_settings(cls, settings: Settings) -> "Models":
        return cls(
            planner=build_model(settings, ReviewPlan),
            security=build_model(settings, FindingList),
            logic=build_model(settings, FindingList),
            tests=build_model(settings, FindingList),
            aggregator=build_model(settings, Summary),
        )


def build_graph(
    *,
    toolbox: Toolbox,
    models: Models,
    settings: Settings,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Wire the review graph. The gate interrupts, so a caller must supply a checkpointer."""
    builder = StateGraph(ReviewState)

    builder.add_node("fetch_context", _build_fetch(toolbox))
    builder.add_node("planner", build_planner(models.planner, settings))
    builder.add_node(
        "reviewer_security", build_security_reviewer(models.security), input_schema=ReviewerInput
    )
    builder.add_node(
        "reviewer_logic", build_logic_reviewer(models.logic), input_schema=ReviewerInput
    )
    builder.add_node(
        "reviewer_tests", build_tests_reviewer(models.tests), input_schema=ReviewerInput
    )
    builder.add_node("aggregator", build_aggregator(models.aggregator, settings))
    builder.add_node("gate", _gate)
    builder.add_node("poster", _build_poster(toolbox))

    builder.add_edge(START, "fetch_context")
    builder.add_edge("fetch_context", "planner")
    builder.add_conditional_edges("planner", _fan_out, [*REVIEWER_NODES, "aggregator"])
    for node in REVIEWER_NODES:
        builder.add_edge(node, "aggregator")
    builder.add_edge("aggregator", "gate")
    builder.add_edge("gate", "poster")
    builder.add_edge("poster", END)

    return builder.compile(checkpointer=checkpointer)


def _build_fetch(toolbox: Toolbox):
    async def fetch_context(state: ReviewState) -> dict[str, Any]:
        owner, repo, number = state["owner"], state["repo"], state["pr_number"]
        metadata = await toolbox.pull_request(owner, repo, number)
        diff = await toolbox.diff(owner, repo, number)
        existing = await toolbox.existing_comments(owner, repo, number)
        ci = await toolbox.ci_status(owner, repo, metadata["head_sha"])
        return {
            "metadata": metadata,
            "diff": diff,
            "existing_comments": existing["comments"],
            "ci": ci,
        }

    return fetch_context


def _fan_out(state: ReviewState) -> list[Send] | list[str]:
    plan: ReviewPlan = state.get("plan") or ReviewPlan()
    by_name = {entry["filename"]: entry for entry in state["diff"]["files"]}

    sends = []
    for category in Category:
        assigned = [by_name[name] for name in plan.files_for(category) if name in by_name]
        if assigned:
            sends.append(
                Send(
                    f"reviewer_{category.value}",
                    ReviewerInput(
                        metadata=state["metadata"],
                        existing_comments=state["existing_comments"],
                        assigned_files=assigned,
                    ),
                )
            )
    return sends or ["aggregator"]


async def _gate(state: ReviewState) -> dict[str, Any]:
    draft = state["draft"]
    decision = interrupt(
        {
            "run_id": state["run_id"],
            "owner": state["owner"],
            "repo": state["repo"],
            "pr_number": state["pr_number"],
            "draft": draft.model_dump() if draft else None,
        }
    )
    return {"approval": decision if isinstance(decision, dict) else {"status": str(decision)}}


def _build_poster(toolbox: Toolbox):
    async def post(state: ReviewState) -> dict[str, Any]:
        approval = state.get("approval") or {}
        draft = state["draft"]
        if approval.get("status") != "approved" or draft is None:
            return {"posted": None}
        posted = await toolbox.post(
            state["owner"],
            state["repo"],
            state["pr_number"],
            body=draft.body,
            event=draft.event,
            comments=[comment.model_dump() for comment in draft.comments],
            approval_token=approval.get("token", ""),
        )
        return {"posted": posted}

    return post
