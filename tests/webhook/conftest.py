import json
from contextlib import asynccontextmanager

import httpx
import pytest
import respx
from langchain_core.runnables import RunnableLambda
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
from config import Settings
from mcp_server.github_client import GitHubClient
from mcp_server.server import build_server
from webhook.security import (
    DELIVERY_HEADER,
    EVENT_HEADER,
    SIGNATURE_HEADER,
    sign,
)

REPO = "https://api.github.com/repos/octocat/hello-world"
WEBHOOK_SECRET = "a-shared-webhook-secret"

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


def register_github_routes(changed_files: int = 1):
    """Register every GitHub call a review makes, and return the review POST route."""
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


def a_finding(line: int = 2, description: str = "Something to fix.") -> Finding:
    return Finding(
        file="src/app.py",
        line=line,
        severity=Severity.major,
        category=Category.logic,
        description=description,
        suggested_fix="Fix it.",
        confidence=0.9,
    )


def stub_models(findings: list[Finding] | None = None) -> Models:
    plan = ReviewPlan(assignments=[FileAssignment(file="src/app.py", reviewers=[Category.logic])])
    reviewed = findings if findings is not None else [a_finding()]
    return Models(
        planner=RunnableLambda(lambda prompt: plan),
        security=RunnableLambda(lambda prompt: FindingList()),
        logic=RunnableLambda(lambda prompt: FindingList(findings=reviewed)),
        tests=RunnableLambda(lambda prompt: FindingList()),
        aggregator=RunnableLambda(lambda prompt: Summary(paragraph="A short summary.")),
    )


def review_settings(**overrides) -> Settings:
    return Settings(
        _env_file=None,
        github_token="ghp_example",
        github_webhook_secret=WEBHOOK_SECRET,
        approval_token_secret="unit-test-secret",
        **overrides,
    )


@pytest.fixture
def harness():
    """Build a real review graph over an in-process MCP server and a caller-supplied saver."""

    @asynccontextmanager
    async def build(saver, *, models=None, **setting_overrides):
        settings = review_settings(**setting_overrides)
        async with GitHubClient(settings) as github:
            server = build_server(client=github, settings=settings)
            async with create_connected_server_and_client_session(server) as session:
                toolbox = Toolbox(settings, session)
                graph = build_graph(
                    toolbox=toolbox,
                    models=models or stub_models(),
                    settings=settings,
                    checkpointer=saver,
                )
                yield graph, settings

    return build


def pull_request_body(action: str = "opened", number: int = 7) -> bytes:
    return json.dumps(
        {
            "action": action,
            "number": number,
            "pull_request": {"number": number},
            "repository": {"name": "hello-world", "owner": {"login": "octocat"}},
        }
    ).encode()


def signed_headers(
    body: bytes, *, event: str = "pull_request", delivery: str = "d-1", secret: str | None = None
) -> dict[str, str]:
    return {
        SIGNATURE_HEADER: sign(body, secret or WEBHOOK_SECRET),
        EVENT_HEADER: event,
        DELIVERY_HEADER: delivery,
        "content-type": "application/json",
    }
