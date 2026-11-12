import argparse
import asyncio
import sys
from typing import Any
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import Models, build_graph
from agent.mcp_toolbox import Toolbox
from agent.runner import start_review
from agent.state import ReviewState
from config import get_settings
from observability.tracing import tracing_callbacks


def render_report(state: ReviewState) -> str:
    """Print a run the way a person reads it: what was planned, what was found, what would post."""
    metadata = state.get("metadata") or {}
    diff = state.get("diff") or {}
    lines = [
        f"PR #{metadata.get('number', '?')}  {metadata.get('title', '')}",
        f"  {diff.get('reviewed', 0)} files reviewed, {diff.get('skipped', 0)} skipped,"
        f" {diff.get('truncated', 0)} truncated, over_size_cap={diff.get('over_size_cap', False)}",
        "",
    ]

    plan = state.get("plan")
    if plan is not None:
        lines.append(f"plan: {len(plan.assignments)} files assigned, {len(plan.skipped)} skipped")
        lines += [
            f"  {entry.file} -> {', '.join(c.value for c in entry.reviewers)}"
            for entry in plan.assignments
        ]
        if plan.notes:
            lines.append(f"  note: {plan.notes}")
        lines.append("")

    findings = state.get("findings") or []
    lines.append(f"findings raised: {len(findings)}")
    lines += [
        f"  {f.severity.value:<8} {f.category.value:<8} {f.file}:{f.line}"
        f"  confidence {f.confidence:.2f}  {f.description}"
        for f in findings
    ]
    lines += [f"  reviewer error: {error}" for error in state.get("reviewer_errors") or []]
    lines.append("")

    draft = state.get("draft")
    if draft is None:
        lines.append("no draft was produced")
        return "\n".join(lines)

    lines.append(f"draft review, event {draft.event}, {len(draft.comments)} inline comments")
    lines += ["", *draft.body.splitlines(), ""]
    for comment in draft.comments:
        lines.append(f"  {comment.path}:{comment.line}")
        lines += [f"    {line}" for line in comment.body.splitlines()]

    usage = state.get("token_usage") or []
    if usage:
        spent_in = sum(entry.get("input_tokens", 0) for entry in usage)
        spent_out = sum(entry.get("output_tokens", 0) for entry in usage)
        lines += ["", f"tokens: {spent_in} in, {spent_out} out over {len(usage)} model calls"]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent.run", description="Review one pull request and print the draft."
    )
    parser.add_argument("--owner", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the draft and stop. Posting needs an approval from the approval service.",
    )
    parser.add_argument("--run-id", default=None)
    return parser


async def review_once(owner: str, repo: str, pr_number: int, run_id: str) -> dict[str, Any]:
    settings = get_settings()
    async with Toolbox.spawn(settings) as toolbox:
        graph = build_graph(
            toolbox=toolbox,
            models=Models.from_settings(settings),
            settings=settings,
            checkpointer=InMemorySaver(),
        )
        return await start_review(
            graph, run_id, owner, repo, pr_number, tracing_callbacks(settings)
        )


def flatten_error(error: BaseException) -> list[str]:
    """Async task groups nest failures, and a user wants the cause on one line."""
    if isinstance(error, BaseExceptionGroup):
        return [line for sub in error.exceptions for line in flatten_error(sub)]
    return [f"{type(error).__name__}: {error}"]


def main(argv: list[str] | None = None) -> int:
    # A Windows console defaults to cp1252 and cannot print everything a model writes.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    args = build_parser().parse_args(argv)
    run_id = args.run_id or f"cli-{uuid4().hex[:8]}"

    try:
        state = asyncio.run(review_once(args.owner, args.repo, args.pr, run_id))
    except Exception as error:
        for line in flatten_error(error):
            print(line, file=sys.stderr)
        return 1
    print(render_report(state))

    if not args.dry_run:
        print(
            "\nNothing was posted. The run is paused at the approval gate, and approving it "
            "happens in the approval service."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
