from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain_core.runnables import Runnable

from agent.llm import unwrap
from agent.models import FileAssignment, ReviewPlan, SkippedFile
from agent.prompts import render_prompt
from agent.state import ReviewState
from config import Settings
from observability.metrics import record_tokens

PlannerNode = Callable[[ReviewState], Awaitable[dict[str, Any]]]


def build_planner(model: Runnable, settings: Settings) -> PlannerNode:
    """Wrap a plan-producing model in the checks that decide what the reviewers actually see."""

    async def plan_review(state: ReviewState) -> dict[str, Any]:
        diff = state["diff"]
        metadata = state["metadata"]
        reviewable = [entry for entry in diff["files"] if not entry["skipped"]]

        if diff["over_size_cap"]:
            return {"plan": _declined(diff)}
        if not reviewable:
            return {"plan": _nothing_to_review()}

        prompt = render_prompt(
            "planner",
            pr_title=metadata.get("title", ""),
            pr_body=metadata.get("body", "") or "(no description)",
            ci_state=state.get("ci", {}).get("state", "unknown"),
            max_files=settings.max_files_per_review,
            files_block=render_files_block(reviewable),
        )
        proposed, usage = unwrap(await model.ainvoke(prompt))
        record_tokens("planner", usage)
        return {
            "plan": _enforce(proposed, reviewable, settings),
            "token_usage": [{"node": "planner", **usage}] if usage else [],
        }

    return plan_review


def render_files_block(files: Sequence[dict[str, Any]]) -> str:
    """Render each reviewable file with its patch and the lines a comment may attach to."""
    blocks = []
    for entry in files:
        anchors = entry.get("addressable_lines") or []
        span = f"{min(anchors)} to {max(anchors)}" if anchors else "none, this file was deleted"
        blocks.append(
            f"### {entry['filename']} ({entry['status']})\n"
            f"addressable_lines: {span}\n"
            f"truncated: {entry.get('truncated', False)}\n\n"
            f"```\n{entry.get('numbered_patch') or entry.get('patch') or ''}\n```"
        )
    return "\n\n".join(blocks)


def _enforce(
    proposed: ReviewPlan, reviewable: Sequence[dict[str, Any]], settings: Settings
) -> ReviewPlan:
    known = {entry["filename"] for entry in reviewable}
    kept: list[FileAssignment] = []
    dropped: list[SkippedFile] = list(proposed.skipped)
    seen: set[str] = set()

    for assignment in proposed.assignments:
        if assignment.file in seen:
            continue
        seen.add(assignment.file)
        if assignment.file not in known:
            dropped.append(
                SkippedFile(file=assignment.file, reason="not a reviewable file in this diff")
            )
        elif not assignment.reviewers:
            dropped.append(
                SkippedFile(file=assignment.file, reason="no reviewer was assigned to it")
            )
        elif len(kept) >= settings.max_files_per_review:
            dropped.append(
                SkippedFile(file=assignment.file, reason="over the review file cap for one run")
            )
        else:
            kept.append(assignment)

    return ReviewPlan(assignments=kept, skipped=dropped, notes=proposed.notes)


def _declined(diff: dict[str, Any]) -> ReviewPlan:
    return ReviewPlan(
        declined=True,
        notes=(
            f"This pull request changes {diff['total_changed_files']} files, above the "
            f"{diff['size_cap']} file cap, so it was not reviewed."
        ),
    )


def _nothing_to_review() -> ReviewPlan:
    return ReviewPlan(
        declined=True,
        notes="Every changed file was excluded as generated, vendored, or binary.",
    )
