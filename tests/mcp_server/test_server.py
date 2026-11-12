import re
from contextlib import asynccontextmanager

import httpx
import pytest
import respx
from mcp.server.fastmcp.exceptions import ToolError

from approval import issue_approval_token
from config import Settings
from mcp_server.github_client import GitHubClient
from mcp_server.server import EXPECTED_TOOLS, build_server

REPO = "https://api.github.com/repos/octocat/hello-world"
COORDS = {"owner": "octocat", "repo": "hello-world", "pr_number": 7}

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
async def running_server(**overrides):
    settings = Settings(
        _env_file=None,
        github_token="ghp_example",
        approval_token_secret="unit-test-secret",
        **overrides,
    )
    async with GitHubClient(settings) as client:
        yield build_server(client=client, settings=settings), settings


def mock_pull_request():
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(return_value=httpx.Response(200, json=FILES_PAYLOAD))


def mock_review_post():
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


def approved(settings, owner="octocat", repo="hello-world", pr_number=7) -> str:
    return issue_approval_token("run-1", owner, repo, pr_number, settings=settings)


async def test_the_server_exposes_exactly_the_six_documented_tools():
    async with running_server() as (server, _):
        names = {tool.name for tool in await server.list_tools()}

    assert names == set(EXPECTED_TOOLS)


async def test_every_tool_carries_a_description_the_model_can_read():
    async with running_server() as (server, _):
        tools = await server.list_tools()

    assert all(tool.description and len(tool.description) > 40 for tool in tools)


async def test_only_post_review_is_marked_as_writing():
    async with running_server() as (server, _):
        annotations = {tool.name: tool.annotations for tool in await server.list_tools()}

    assert annotations["post_review"].readOnlyHint is False
    assert all(
        annotations[name].readOnlyHint is True for name in EXPECTED_TOOLS if name != "post_review"
    )


@respx.mock
async def test_get_pr_metadata_returns_structured_output():
    mock_pull_request()

    async with running_server() as (server, _):
        _, payload = await server.call_tool("get_pr_metadata", COORDS)

    assert payload["number"] == 7
    assert payload["head_sha"] == "abc123"


@respx.mock
async def test_get_pr_diff_reports_what_it_included():
    mock_pull_request()

    async with running_server() as (server, _):
        _, payload = await server.call_tool("get_pr_diff", COORDS)

    assert payload["reviewed"] == 1
    assert payload["files"][0]["addressable_lines"] == [1, 2, 3]


@respx.mock
async def test_get_file_contents_returns_decoded_text():
    respx.get(f"{REPO}/contents/src/app.py").mock(
        return_value=httpx.Response(
            200, json={"path": "src/app.py", "size": 2, "encoding": "base64", "content": "eA=="}
        )
    )

    async with running_server() as (server, _):
        _, payload = await server.call_tool(
            "get_file_contents",
            {"owner": "octocat", "repo": "hello-world", "path": "src/app.py", "ref": "abc123"},
        )

    assert payload["text"] == "x"


@respx.mock
async def test_get_ci_status_summarises_check_runs():
    respx.get(f"{REPO}/commits/abc123/check-runs").mock(
        return_value=httpx.Response(
            200,
            json={
                "total_count": 1,
                "check_runs": [{"name": "tests", "status": "completed", "conclusion": "failure"}],
            },
        )
    )

    async with running_server() as (server, _):
        _, payload = await server.call_tool(
            "get_ci_status", {"owner": "octocat", "repo": "hello-world", "ref": "abc123"}
        )

    assert payload["state"] == "failure"


@respx.mock
async def test_get_existing_review_comments_returns_a_counted_list():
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

    async with running_server() as (server, _):
        _, payload = await server.call_tool("get_existing_review_comments", COORDS)

    assert payload["count"] == 1
    assert payload["comments"][0]["body"] == "Existing note."


@respx.mock
async def test_posting_is_refused_when_the_environment_forbids_it():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=False) as (server, settings):
        with pytest.raises(ToolError, match="ALLOW_POSTING"):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "Looks risky.",
                    "event": "COMMENT",
                    "inline_comments": [],
                    "approval_token": approved(settings),
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_posting_is_refused_without_an_approval_token():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, _):
        with pytest.raises(ToolError, match="approval"):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "Looks risky.",
                    "event": "COMMENT",
                    "inline_comments": [],
                    "approval_token": "",
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_posting_is_refused_with_a_forged_approval_token():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, _):
        with pytest.raises(ToolError):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "Looks risky.",
                    "event": "COMMENT",
                    "inline_comments": [],
                    "approval_token": "forged.token",
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_an_approval_for_another_pull_request_cannot_be_replayed():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, settings):
        with pytest.raises(ToolError):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "Looks risky.",
                    "event": "COMMENT",
                    "inline_comments": [],
                    "approval_token": approved(settings, pr_number=8),
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_the_agent_may_never_approve_a_pull_request():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, settings):
        with pytest.raises(ToolError, match="never approves"):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "Looks good.",
                    "event": "APPROVE",
                    "inline_comments": [],
                    "approval_token": approved(settings),
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_a_comment_anchored_outside_the_diff_is_rejected_before_posting():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, settings):
        with pytest.raises(ToolError, match=re.escape("src/app.py")):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "One issue.",
                    "event": "COMMENT",
                    "inline_comments": [
                        {"path": "src/app.py", "line": 99, "body": "Out of range."}
                    ],
                    "approval_token": approved(settings),
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_a_comment_on_an_untouched_file_is_rejected_before_posting():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, settings):
        with pytest.raises(ToolError, match=re.escape("other.py")):
            await server.call_tool(
                "post_review",
                {
                    **COORDS,
                    "body": "One issue.",
                    "event": "COMMENT",
                    "inline_comments": [{"path": "other.py", "line": 1, "body": "Nope."}],
                    "approval_token": approved(settings),
                },
            )

    assert post.call_count == 0


@respx.mock
async def test_a_fully_approved_review_posts_once():
    mock_pull_request()
    post = mock_review_post()

    async with running_server(allow_posting=True) as (server, settings):
        _, payload = await server.call_tool(
            "post_review",
            {
                **COORDS,
                "body": "One issue worth a look.",
                "event": "COMMENT",
                "inline_comments": [{"path": "src/app.py", "line": 2, "body": "Guard this."}],
                "approval_token": approved(settings),
            },
        )

    assert post.call_count == 1
    assert payload["id"] == 99
    assert payload["comment_count"] == 1


@respx.mock
async def test_a_summary_only_review_posts_without_touching_the_diff():
    mock_pull_request()
    post = mock_review_post()
    files = respx.get(f"{REPO}/pulls/7/files")

    async with running_server(allow_posting=True) as (server, settings):
        _, payload = await server.call_tool(
            "post_review",
            {
                **COORDS,
                "body": "This pull request is too large to review in one pass.",
                "event": "COMMENT",
                "inline_comments": [],
                "approval_token": approved(settings),
            },
        )

    assert post.call_count == 1
    assert files.call_count == 0
    assert payload["comment_count"] == 0
