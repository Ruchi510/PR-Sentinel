import operator
from typing import Annotated, Any, TypedDict

from agent.models import DraftReview, Finding, ReviewPlan


class ReviewState(TypedDict, total=False):
    run_id: str
    owner: str
    repo: str
    pr_number: int

    metadata: dict[str, Any]
    diff: dict[str, Any]
    existing_comments: list[dict[str, Any]]
    ci: dict[str, Any]

    plan: ReviewPlan | None

    # Three reviewers write these concurrently, so they need adding reducers.
    findings: Annotated[list[Finding], operator.add]
    reviewer_errors: Annotated[list[str], operator.add]
    token_usage: Annotated[list[dict[str, Any]], operator.add]

    draft: DraftReview | None
    approval: dict[str, Any] | None
    posted: dict[str, Any] | None


def new_state(run_id: str, owner: str, repo: str, pr_number: int) -> ReviewState:
    """Seed a run, with the accumulating channels started empty."""
    return ReviewState(
        run_id=run_id,
        owner=owner,
        repo=repo,
        pr_number=pr_number,
        findings=[],
        reviewer_errors=[],
        token_usage=[],
        plan=None,
        draft=None,
        approval=None,
        posted=None,
    )
