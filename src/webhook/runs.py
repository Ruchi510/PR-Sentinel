from dataclasses import dataclass
from typing import Any, Literal

from agent.graph import run_config
from agent.models import DraftReview, Finding

__all__ = ["RunView", "get_run", "list_runs", "run_config"]

RunStatus = Literal["awaiting_approval", "posted", "rejected", "running"]

LIST_LIMIT = 200


@dataclass(frozen=True)
class RunView:
    run_id: str
    owner: str
    repo: str
    pr_number: int
    status: RunStatus
    draft: DraftReview | None
    findings: list[Finding]
    reviewer_errors: list[str]
    approval: dict[str, Any] | None
    posted: dict[str, Any] | None
    created_at: str

    @property
    def pull_request(self) -> str:
        return f"{self.owner}/{self.repo}#{self.pr_number}"

    @property
    def is_awaiting_approval(self) -> bool:
        return self.status == "awaiting_approval"


async def get_run(graph: Any, run_id: str) -> RunView | None:
    snapshot = await graph.aget_state(run_config(run_id))
    if not snapshot.values:
        return None
    return _view(run_id, snapshot)


async def list_runs(graph: Any, limit: int = LIST_LIMIT) -> list[RunView]:
    """Every run the checkpointer knows about, newest first."""
    seen: list[str] = []
    async for checkpoint in graph.checkpointer.alist(None, limit=limit):
        run_id = checkpoint.config["configurable"]["thread_id"]
        if run_id not in seen:
            seen.append(run_id)
    views = [await get_run(graph, run_id) for run_id in seen]
    # Order on the checkpoint's own timestamp rather than trusting the saver to
    # interleave threads in any particular order.
    return sorted(
        (view for view in views if view is not None),
        key=lambda view: view.created_at,
        reverse=True,
    )


def _view(run_id: str, snapshot: Any) -> RunView:
    values = snapshot.values
    approval = values.get("approval")
    posted = values.get("posted")
    return RunView(
        run_id=run_id,
        owner=values.get("owner", ""),
        repo=values.get("repo", ""),
        pr_number=values.get("pr_number", 0),
        status=_status(snapshot.next, approval, posted),
        draft=values.get("draft"),
        findings=values.get("findings") or [],
        reviewer_errors=values.get("reviewer_errors") or [],
        approval=approval,
        posted=posted,
        created_at=snapshot.created_at or "",
    )


def _status(
    upcoming: tuple[str, ...], approval: dict[str, Any] | None, posted: dict[str, Any] | None
) -> RunStatus:
    if "gate" in upcoming:
        return "awaiting_approval"
    if posted:
        return "posted"
    if (approval or {}).get("status") == "rejected":
        return "rejected"
    return "running"
