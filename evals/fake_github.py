from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

from agent.mcp_toolbox import Toolbox
from config import Settings
from evals.cases import Case
from mcp_server.github_client import GitHubClient
from mcp_server.server import build_server

OWNER = "evals"
REPO = "dataset"
PR_NUMBER = 1
HEAD_SHA = "eva1000000000000000000000000000000000000"


class PostAttemptedError(RuntimeError):
    """Raised when an eval tries to post a review. Evals never write to anything."""


def metadata_for(case: Case) -> dict[str, Any]:
    return {
        "number": PR_NUMBER,
        "title": case.title,
        "body": case.body,
        "user": {"login": "eval-author"},
        "state": "open",
        "draft": False,
        "base": {"ref": "main"},
        "head": {"ref": case.slug, "sha": HEAD_SHA},
        "changed_files": len(case.files),
        "additions": sum(entry.get("additions", 0) for entry in case.files),
        "deletions": sum(entry.get("deletions", 0) for entry in case.files),
        "html_url": f"https://example.invalid/{OWNER}/{REPO}/pull/{PR_NUMBER}",
    }


def build_transport(case: Case) -> httpx.MockTransport:
    """Answer the calls a review makes, from a case on disk, and nothing else."""
    base = f"/repos/{OWNER}/{REPO}"
    routes = {
        f"{base}/pulls/{PR_NUMBER}": lambda: metadata_for(case),
        f"{base}/pulls/{PR_NUMBER}/files": lambda: case.files,
        f"{base}/pulls/{PR_NUMBER}/comments": list,
        f"{base}/commits/{HEAD_SHA}/check-runs": lambda: {"total_count": 0, "check_runs": []},
    }

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/reviews"):
            raise PostAttemptedError(
                "An eval tried to post a review. Evals score drafts and never write."
            )
        if path in routes and request.method == "GET":
            return httpx.Response(200, json=routes[path]())
        return httpx.Response(
            404, json={"message": f"the eval transport has no route for {request.method} {path}"}
        )

    return httpx.MockTransport(handle)


@asynccontextmanager
async def review_stack(case: Case, settings: Settings) -> AsyncIterator[Toolbox]:
    """The real client, the real MCP server, the real tools. Only the socket is replaced."""
    async with (
        httpx.AsyncClient(transport=build_transport(case)) as transport,
        GitHubClient(settings, client=transport) as github,
    ):
        server = build_server(client=github, settings=settings)
        async with create_connected_server_and_client_session(server) as session:
            yield Toolbox(settings, session)
