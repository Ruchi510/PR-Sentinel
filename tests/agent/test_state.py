import operator

import pytest
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from agent.models import (
    Category,
    DraftComment,
    Finding,
    ReviewPlan,
    Severity,
    severity_rank,
)
from agent.state import ReviewState, new_state


def finding(**overrides) -> Finding:
    payload = {
        "file": "src/app.py",
        "line": 12,
        "severity": Severity.major,
        "category": Category.logic,
        "description": "Index can run past the end of the list.",
        "suggested_fix": "Guard the loop bound.",
        "confidence": 0.8,
    }
    payload.update(overrides)
    return Finding(**payload)


async def test_parallel_reviewers_accumulate_findings_rather_than_overwrite():
    async def fan_out_node(name: str):
        async def node(state: ReviewState) -> dict:
            return {"findings": [finding(file=f"{name}.py")], "reviewer_errors": []}

        return node

    builder = StateGraph(ReviewState)
    builder.add_node("start", lambda state: {})
    for name in ("security", "logic", "tests"):
        builder.add_node(name, await fan_out_node(name))
        builder.add_edge("start", name)
        builder.add_edge(name, "collect")
    builder.add_node("collect", lambda state: {})
    builder.add_edge(START, "start")
    builder.add_edge("collect", END)

    result = await builder.compile().ainvoke(new_state("run-1", "octocat", "hello-world", 7))

    assert sorted(entry.file for entry in result["findings"]) == [
        "logic.py",
        "security.py",
        "tests.py",
    ]


def test_new_state_starts_the_accumulating_channels_empty():
    state = new_state("run-1", "octocat", "hello-world", 7)

    assert state["findings"] == []
    assert state["reviewer_errors"] == []
    assert state["run_id"] == "run-1"
    assert state["pr_number"] == 7


def test_the_accumulating_channels_use_an_adding_reducer():
    hints = ReviewState.__annotations__

    for channel in ("findings", "reviewer_errors", "token_usage"):
        assert operator.add in hints[channel].__metadata__


@pytest.mark.parametrize("confidence", [-0.01, 1.01])
def test_confidence_must_be_a_probability(confidence):
    with pytest.raises(ValidationError):
        finding(confidence=confidence)


def test_a_finding_must_point_at_a_real_line():
    with pytest.raises(ValidationError):
        finding(line=0)


def test_findings_round_trip_through_json():
    original = finding()

    assert Finding.model_validate_json(original.model_dump_json()) == original


def test_severity_rank_orders_most_severe_first():
    order = sorted(
        [Severity.nit, Severity.critical, Severity.minor, Severity.major], key=severity_rank
    )

    assert order == [Severity.critical, Severity.major, Severity.minor, Severity.nit]


def test_a_plan_defaults_to_assigning_nothing():
    plan = ReviewPlan()

    assert plan.assignments == []
    assert plan.skipped == []


def test_a_draft_comment_carries_the_fields_github_needs():
    comment = DraftComment(path="src/app.py", line=12, body="Guard this.")

    assert comment.model_dump() == {"path": "src/app.py", "line": 12, "body": "Guard this."}
