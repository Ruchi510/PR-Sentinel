from contextlib import asynccontextmanager

import httpx
import pytest
import respx
from mcp.shared.memory import create_connected_server_and_client_session

from agent.mcp_toolbox import CONTEXT_TOOL_NAMES, Toolbox, ToolboxError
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


@asynccontextmanager
async def toolbox(**overrides):
    settings = Settings(
        _env_file=None,
        github_token="ghp_example",
        approval_token_secret="unit-test-secret",
        **overrides,
    )
    async with GitHubClient(settings) as github:
        server = build_server(client=github, settings=settings)
        async with create_connected_server_and_client_session(server) as session:
            yield Toolbox(settings, session), settings


def mock_pull_request():
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(return_value=httpx.Response(200, json=FILES_PAYLOAD))


@respx.mock
async def test_pull_request_returns_the_typed_metadata():
    mock_pull_request()

    async with toolbox() as (box, _):
        meta = await box.pull_request("octocat", "hello-world", 7)

    assert meta["number"] == 7
    assert meta["head_sha"] == "abc123"


@respx.mock
async def test_diff_returns_the_files_with_their_anchors():
    mock_pull_request()

    async with toolbox() as (box, _):
        diff = await box.diff("octocat", "hello-world", 7)

    assert diff["reviewed"] == 1
    assert diff["files"][0]["addressable_lines"] == [1, 2, 3]


@respx.mock
async def test_existing_comments_returns_a_counted_list():
    respx.get(f"{REPO}/pulls/7/comments").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 1,
                    "path": "src/app.py",
                    "line": 2,
                    "body": "Existing note.",
                    "user": {"login": "reviewer"},
                    "created_at": "2026-08-01T10:00:00Z",
                }
            ],
        )
    )

    async with toolbox() as (box, _):
        existing = await box.existing_comments("octocat", "hello-world", 7)

    assert existing["count"] == 1


@respx.mock
async def test_ci_status_returns_the_summary():
    respx.get(f"{REPO}/commits/abc123/check-runs").mock(
        return_value=httpx.Response(
            200,
            json={
                "total_count": 1,
                "check_runs": [{"name": "tests", "status": "completed", "conclusion": "failure"}],
            },
        )
    )

    async with toolbox() as (box, _):
        ci = await box.ci_status("octocat", "hello-world", "abc123")

    assert ci["state"] == "failure"


@respx.mock
async def test_a_github_failure_surfaces_as_a_toolbox_error():
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(404, json={"message": "no"}))

    async with toolbox() as (box, _):
        with pytest.raises(ToolboxError, match="get_pr_metadata"):
            await box.pull_request("octocat", "hello-world", 7)


async def test_reviewers_only_get_the_context_tool():
    async with toolbox() as (box, _):
        names = {tool.name for tool in await box.context_tools()}

    assert names == set(CONTEXT_TOOL_NAMES)
    assert "post_review" not in names


async def test_the_context_tool_keeps_the_servers_description():
    async with toolbox() as (box, _):
        tool = next(t for t in await box.context_tools() if t.name == "get_file_contents")

    assert "addressable_lines" in tool.description


async def test_context_tools_are_loaded_once_and_reused():
    async with toolbox() as (box, _):
        first = await box.context_tools()
        second = await box.context_tools()

    assert first is second


@respx.mock
async def test_post_goes_through_the_servers_gates_and_returns_the_review():
    mock_pull_request()
    route = respx.post(f"{REPO}/pulls/7/reviews").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 99,
                "state": "COMMENTED",
                "html_url": "https://github.com/octocat/hello-world/pull/7#review-99",
            },
        )
    )

    async with toolbox(allow_posting=True) as (box, settings):
        token = issue_approval_token("run-1", "octocat", "hello-world", 7, settings=settings)
        posted = await box.post(
            "octocat",
            "hello-world",
            7,
            body="One issue.",
            event="COMMENT",
            comments=[{"path": "src/app.py", "line": 2, "body": "Guard this."}],
            approval_token=token,
        )

    assert route.call_count == 1
    assert posted["id"] == 99


@respx.mock
async def test_post_without_approval_raises_rather_than_returning_a_failure():
    mock_pull_request()
    route = respx.post(f"{REPO}/pulls/7/reviews")

    async with toolbox(allow_posting=True) as (box, _):
        with pytest.raises(ToolboxError):
            await box.post(
                "octocat",
                "hello-world",
                7,
                body="One issue.",
                event="COMMENT",
                comments=[],
                approval_token="",
            )

    assert route.call_count == 0


@respx.mock
async def test_a_deliberate_tool_call_is_timed(metric):
    mock_pull_request()
    before = metric("tool_call_duration_seconds_count", tool="get_pr_metadata")

    async with toolbox() as (box, _):
        await box.pull_request("octocat", "hello-world", 7)

    assert metric("tool_call_duration_seconds_count", tool="get_pr_metadata") == before + 1


@respx.mock
async def test_a_failing_tool_call_is_still_timed(metric):
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(404, json={"message": "no"}))
    before = metric("tool_call_duration_seconds_count", tool="get_pr_metadata")

    async with toolbox() as (box, _):
        with pytest.raises(ToolboxError):
            await box.pull_request("octocat", "hello-world", 7)

    assert metric("tool_call_duration_seconds_count", tool="get_pr_metadata") == before + 1
