from contextlib import asynccontextmanager

import httpx
import pytest
import respx
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from mcp.shared.memory import create_connected_server_and_client_session

from agent.graph import Models, build_graph
from agent.mcp_toolbox import Toolbox
from agent.models import (
    Category,
    FileAssignment,
    Finding,
    FindingList,
    ReviewPlan,
    Severity,
    Summary,
)
from agent.state import new_state
from approval import issue_approval_token
from config import Settings
from mcp_server.github_client import GitHubClient
from mcp_server.server import build_server

REPO = "https://api.github.com/repos/octocat/hello-world"

PR_PAYLOAD = {
    "number": 7,
    "title": "Add a cache layer",
    "body": "Speeds up repeated lookups.",
    "user": {"login": "octocat"},
    "state": "open",
    "draft": False,
    "base": {"ref": "main"},
    "head": {"ref": "feature/cache", "sha": "abc123"},
    "changed_files": 1,
    "additions": 2,
    "deletions": 0,
    "html_url": "https://github.com/octocat/hello-world/pull/7",
}

FILES_PAYLOAD = [
    {
        "filename": "src/app.py",
        "status": "modified",
        "additions": 1,
        "deletions": 0,
        "patch": "@@ -1,2 +1,3 @@\n a\n+b\n c\n",
    }
]


def mock_github(changed_files: int = 1):
    respx.get(f"{REPO}/pulls/7").mock(
        return_value=httpx.Response(200, json={**PR_PAYLOAD, "changed_files": changed_files})
    )
    respx.get(f"{REPO}/pulls/7/files").mock(return_value=httpx.Response(200, json=FILES_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/comments").mock(return_value=httpx.Response(200, json=[]))
    respx.get(f"{REPO}/commits/abc123/check-runs").mock(
        return_value=httpx.Response(200, json={"total_count": 0, "check_runs": []})
    )
    return respx.post(f"{REPO}/pulls/7/reviews").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 99,
                "state": "COMMENTED",
                "html_url": "https://github.com/octocat/hello-world/pull/7#review-99",
            },
        )
    )


def finding(line: int = 2, severity: Severity = Severity.major) -> Finding:
    return Finding(
        file="src/app.py",
        line=line,
        severity=severity,
        category=Category.logic,
        description="Something to fix.",
        suggested_fix="Fix it.",
        confidence=0.9,
    )


def plan_model(reviewers=None) -> RunnableLambda:
    chosen = reviewers if reviewers is not None else list(Category)
    plan = ReviewPlan(assignments=[FileAssignment(file="src/app.py", reviewers=chosen)])
    return RunnableLambda(lambda prompt: plan)


def reviewer_model(findings=None) -> RunnableLambda:
    return RunnableLambda(lambda prompt: FindingList(findings=findings or [finding()]))


def summary_model() -> RunnableLambda:
    return RunnableLambda(lambda prompt: Summary(paragraph="A short summary."))


def models(**overrides) -> Models:
    base = {
        "planner": plan_model(),
        "security": reviewer_model([finding(line=1)]),
        "logic": reviewer_model([finding(line=2)]),
        "tests": reviewer_model([finding(line=3)]),
        "aggregator": summary_model(),
    }
    base.update(overrides)
    return Models(**base)


@asynccontextmanager
async def running_graph(model_set=None, **setting_overrides):
    settings = Settings(
        _env_file=None,
        github_token="ghp_example",
        approval_token_secret="unit-test-secret",
        **setting_overrides,
    )
    async with GitHubClient(settings) as github:
        server = build_server(client=github, settings=settings)
        async with create_connected_server_and_client_session(server) as session:
            toolbox = Toolbox(settings, session)
            graph = build_graph(
                toolbox=toolbox,
                models=model_set or models(),
                settings=settings,
                checkpointer=InMemorySaver(),
            )
            yield graph, settings


def config(thread: str) -> dict:
    return {"configurable": {"thread_id": thread}}


@respx.mock
async def test_a_full_run_collects_findings_from_all_three_reviewers():
    mock_github()

    async with running_graph() as (graph, _):
        result = await graph.ainvoke(new_state("run-1", "octocat", "hello-world", 7), config("t1"))

    assert sorted(f.line for f in result["findings"]) == [1, 2, 3]
    assert result["draft"] is not None


@respx.mock
async def test_a_full_run_pauses_at_the_approval_gate():
    mock_github()

    async with running_graph() as (graph, _):
        result = await graph.ainvoke(new_state("run-2", "octocat", "hello-world", 7), config("t2"))
        snapshot = await graph.aget_state(config("t2"))

    assert "__interrupt__" in result
    assert snapshot.next == ("gate",)
    assert result["__interrupt__"][0].value["draft"]["comments"]


@respx.mock
async def test_the_gate_hands_the_draft_to_the_human():
    mock_github()

    async with running_graph() as (graph, _):
        result = await graph.ainvoke(new_state("run-3", "octocat", "hello-world", 7), config("t3"))

    payload = result["__interrupt__"][0].value
    assert payload["pr_number"] == 7
    assert payload["owner"] == "octocat"
    assert "A short summary." in payload["draft"]["body"]


@respx.mock
async def test_rejecting_the_draft_never_calls_the_poster():
    post = mock_github()

    async with running_graph() as (graph, _):
        await graph.ainvoke(new_state("run-4", "octocat", "hello-world", 7), config("t4"))
        resumed = await graph.ainvoke(
            Command(resume={"status": "rejected", "reason": "too noisy"}), config("t4")
        )

    assert post.call_count == 0
    assert resumed["posted"] is None
    assert resumed["approval"]["reason"] == "too noisy"


@respx.mock
async def test_approving_the_draft_posts_exactly_once():
    post = mock_github()

    async with running_graph(allow_posting=True) as (graph, settings):
        await graph.ainvoke(new_state("run-5", "octocat", "hello-world", 7), config("t5"))
        token = issue_approval_token("run-5", "octocat", "hello-world", 7, settings=settings)
        resumed = await graph.ainvoke(
            Command(resume={"status": "approved", "token": token}), config("t5")
        )

    assert post.call_count == 1
    assert resumed["posted"]["id"] == 99


@respx.mock
async def test_an_oversized_pull_request_declines_without_running_a_reviewer():
    mock_github(changed_files=500)
    calls: list[str] = []

    def counting(prompt):
        calls.append(prompt)
        return FindingList(findings=[])

    async with running_graph(
        models(
            security=RunnableLambda(counting),
            logic=RunnableLambda(counting),
            tests=RunnableLambda(counting),
        ),
        max_changed_files=100,
    ) as (graph, _):
        result = await graph.ainvoke(new_state("run-6", "octocat", "hello-world", 7), config("t6"))

    assert calls == []
    assert result["findings"] == []
    assert "not reviewed" in result["draft"].body


@respx.mock
async def test_a_reviewer_that_fails_does_not_stop_the_draft():
    mock_github()

    def explode(prompt):
        raise RuntimeError("model unavailable")

    async with running_graph(models(security=RunnableLambda(explode))) as (graph, _):
        result = await graph.ainvoke(new_state("run-7", "octocat", "hello-world", 7), config("t7"))

    assert result["draft"] is not None
    assert len(result["reviewer_errors"]) == 1
    assert sorted(f.line for f in result["findings"]) == [2, 3]


@respx.mock
async def test_only_the_assigned_reviewers_are_invoked():
    mock_github()
    calls: list[str] = []

    def counting(prompt):
        calls.append(prompt)
        return FindingList(findings=[])

    async with running_graph(
        models(planner=plan_model([Category.logic]), logic=RunnableLambda(counting))
    ) as (graph, _):
        result = await graph.ainvoke(new_state("run-8", "octocat", "hello-world", 7), config("t8"))

    assert len(calls) == 1
    assert result["findings"] == []


@respx.mock
async def test_the_run_fetches_metadata_diff_comments_and_ci():
    mock_github()

    async with running_graph() as (graph, _):
        result = await graph.ainvoke(new_state("run-9", "octocat", "hello-world", 7), config("t9"))

    assert result["metadata"]["head_sha"] == "abc123"
    assert result["diff"]["reviewed"] == 1
    assert result["existing_comments"] == []
    assert result["ci"]["state"] == "none"


@respx.mock
async def test_approving_without_a_token_surfaces_the_servers_refusal():
    post = mock_github()

    async with running_graph(allow_posting=True) as (graph, _):
        await graph.ainvoke(new_state("run-10", "octocat", "hello-world", 7), config("t10"))
        with pytest.raises(Exception, match="approval"):
            await graph.ainvoke(Command(resume={"status": "approved", "token": ""}), config("t10"))

    assert post.call_count == 0
