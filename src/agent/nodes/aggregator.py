from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain_core.runnables import Runnable

from agent.llm import unwrap
from agent.models import (
    BLOCKING_SEVERITIES,
    DraftComment,
    DraftReview,
    Finding,
    ReviewPlan,
    Severity,
    severity_rank,
)
from agent.prompts import render_prompt
from agent.state import ReviewState
from agent.text import normalize_prose
from config import Settings
from observability.metrics import record_findings, record_tokens

AggregatorNode = Callable[[ReviewState], Awaitable[dict[str, Any]]]

NEARBY_LINES = 2


def build_aggregator(model: Runnable, settings: Settings) -> AggregatorNode:
    """Merge the reviewers' findings into one draft, deciding in code what survives."""

    async def aggregate(state: ReviewState) -> dict[str, Any]:
        plan: ReviewPlan = state.get("plan") or ReviewPlan()
        if plan.declined:
            return {"draft": _declined_draft(plan)}

        dropped = dict.fromkeys(
            ("low_confidence", "duplicates", "already_raised", "over_comment_cap"), 0
        )

        confident = [f for f in state["findings"] if f.confidence >= settings.min_confidence]
        dropped["low_confidence"] = len(state["findings"]) - len(confident)

        deduped = _collapse_near_duplicates(confident)
        dropped["duplicates"] = len(confident) - len(deduped)

        fresh = _drop_already_raised(deduped, state.get("existing_comments") or [])
        dropped["already_raised"] = len(deduped) - len(fresh)

        ordered = sorted(fresh, key=lambda f: (severity_rank(f.severity), -f.confidence, f.line))
        kept = ordered[: settings.max_comments_per_pr]
        dropped["over_comment_cap"] = len(ordered) - len(kept)

        parsed, usage = unwrap(
            await model.ainvoke(
                render_prompt(
                    "aggregator",
                    pr_title=state["metadata"].get("title", ""),
                    findings_block=render_findings_block(kept),
                )
            )
        )

        record_tokens("aggregator", usage)
        record_findings(finding.severity.value for finding in kept)

        counts = _severity_counts(kept)
        return {
            "draft": DraftReview(
                body=render_body(
                    paragraph=parsed.paragraph,
                    counts=counts,
                    dropped=dropped,
                    plan=plan,
                    reviewer_errors=state.get("reviewer_errors") or [],
                ),
                event="REQUEST_CHANGES" if _is_blocking(kept) else "COMMENT",
                comments=[_as_comment(f) for f in kept],
                severity_counts=counts,
                dropped=dropped,
            ),
            "token_usage": [{"node": "aggregator", **usage}] if usage else [],
        }

    return aggregate


def render_findings_block(findings: Sequence[Finding]) -> str:
    if not findings:
        return "No findings survived filtering."
    return "\n".join(
        f"- {f.severity.value} ({f.category.value}) {f.file}:{f.line} {f.description}"
        for f in findings
    )


def render_body(
    *,
    paragraph: str,
    counts: dict[str, int],
    dropped: dict[str, int],
    plan: ReviewPlan,
    reviewer_errors: Sequence[str],
) -> str:
    sections = [paragraph.strip()]

    if counts:
        rows = "\n".join(f"| {name} | {count} |" for name, count in counts.items())
        sections.append(f"| Severity | Count |\n| --- | --- |\n{rows}")

    notes = [f"{count} {label.replace('_', ' ')}" for label, count in dropped.items() if count]
    if notes:
        sections.append(f"Findings not shown: {', '.join(notes)}.")

    if plan.skipped:
        listed = ", ".join(f"{entry.file} ({entry.reason})" for entry in plan.skipped[:10])
        sections.append(f"Files not reviewed: {listed}.")

    if reviewer_errors:
        sections.append(f"Some reviewers did not finish: {'; '.join(reviewer_errors)}.")

    sections.append("Reviewed by PR Sentinel. A human approved this before it was posted.")
    # Every section above can carry model-written prose, so fold it all at one point.
    return normalize_prose("\n\n".join(sections))


def _collapse_near_duplicates(findings: Sequence[Finding]) -> list[Finding]:
    kept: list[Finding] = []
    for finding in sorted(findings, key=lambda f: (severity_rank(f.severity), -f.confidence)):
        if not any(_is_near(finding, other) for other in kept):
            kept.append(finding)
    return kept


def _is_near(left: Finding, right: Finding) -> bool:
    return (
        left.file == right.file
        and left.category == right.category
        and abs(left.line - right.line) <= NEARBY_LINES
    )


def _drop_already_raised(
    findings: Sequence[Finding], existing: Sequence[dict[str, Any]]
) -> list[Finding]:
    raised = [(entry.get("path"), entry.get("line")) for entry in existing if entry.get("line")]
    return [
        finding
        for finding in findings
        if not any(
            path == finding.file and abs(line - finding.line) <= NEARBY_LINES
            for path, line in raised
        )
    ]


def _severity_counts(findings: Sequence[Finding]) -> dict[str, int]:
    counts = {
        severity.value: sum(1 for f in findings if f.severity is severity) for severity in Severity
    }
    return {name: count for name, count in counts.items() if count}


def _is_blocking(findings: Sequence[Finding]) -> bool:
    return any(finding.severity in BLOCKING_SEVERITIES for finding in findings)


def _as_comment(finding: Finding) -> DraftComment:
    body = f"**{finding.severity.value} ({finding.category.value})** {finding.description}"
    if finding.suggested_fix:
        body += f"\n\nSuggested fix: {finding.suggested_fix}"
    return DraftComment(path=finding.file, line=finding.line, body=normalize_prose(body))


def _declined_draft(plan: ReviewPlan) -> DraftReview:
    return DraftReview(
        body=normalize_prose(f"{plan.notes}\n\nReviewed by PR Sentinel."),
        event="COMMENT",
        comments=[],
    )
