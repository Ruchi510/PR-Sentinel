from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from langchain_core.runnables import Runnable

from agent.llm import unwrap
from agent.models import Category, Finding, FindingList
from agent.prompts import render_prompt
from observability.metrics import record_tokens

ReviewerNode = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def build_reviewer(category: Category, model: Runnable) -> ReviewerNode:
    """One specialist reviewer, whose findings are filtered against the diff before they count."""
    node_name = f"reviewer_{category.value}"

    async def review(payload: dict[str, Any]) -> dict[str, Any]:
        files = payload.get("assigned_files") or []
        if not files:
            return _empty()

        prompt = render_prompt(
            node_name,
            pr_title=payload["metadata"].get("title", ""),
            pr_body=payload["metadata"].get("body", "") or "(no description)",
            files_block=render_assigned_block(files),
            existing_comments_block=render_existing_block(payload.get("existing_comments") or []),
        )

        try:
            parsed, usage = unwrap(await model.ainvoke(prompt))
        except Exception as error:
            return _empty(errors=[f"{node_name} failed: {error}"])
        record_tokens(node_name, usage)

        anchors = {entry["filename"]: set(entry.get("addressable_lines") or []) for entry in files}
        kept = [
            finding.model_copy(update={"category": category})
            for finding in _findings_of(parsed)
            if finding.line in anchors.get(finding.file, set())
        ]
        return {
            "findings": kept,
            "reviewer_errors": [],
            "token_usage": [{"node": node_name, **usage}] if usage else [],
        }

    return review


def render_assigned_block(files: Sequence[dict[str, Any]]) -> str:
    blocks = []
    for entry in files:
        anchors = entry.get("addressable_lines") or []
        listed = ", ".join(str(line) for line in anchors) if anchors else "none"
        blocks.append(
            f"### {entry['filename']} ({entry['status']})\n"
            f"addressable_lines: {listed}\n"
            f"truncated: {entry.get('truncated', False)}\n\n"
            f"```\n{entry.get('numbered_patch') or entry.get('patch') or ''}\n```"
        )
    return "\n\n".join(blocks)


def render_existing_block(comments: Sequence[dict[str, Any]]) -> str:
    if not comments:
        return "There are none, so nothing has been said about this pull request yet."
    return "\n".join(
        f"- {entry.get('path')}:{entry.get('line')} by {entry.get('author')}: {entry.get('body')}"
        for entry in comments
    )


def _findings_of(parsed: Any) -> list[Finding]:
    if isinstance(parsed, FindingList):
        return parsed.findings
    return list(parsed or [])


def _empty(errors: list[str] | None = None) -> dict[str, Any]:
    return {"findings": [], "reviewer_errors": errors or [], "token_usage": []}
