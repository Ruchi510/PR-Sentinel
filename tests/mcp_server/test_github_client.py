import base64

import httpx
import pytest
import respx

from config import Settings
from mcp_server.diff import PATCH_TRUNCATION_MARKER
from mcp_server.github_client import GitHubClient
from mcp_server.models import InlineComment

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
    "changed_files": 4,
    "additions": 120,
    "deletions": 8,
    "html_url": "https://github.com/octocat/hello-world/pull/7",
}

SMALL_PATCH = "@@ -1,2 +1,3 @@\n a\n+b\n c\n"


def changed_file(filename: str, **overrides) -> dict:
    payload = {
        "filename": filename,
        "status": "modified",
        "additions": 1,
        "deletions": 0,
        "patch": SMALL_PATCH,
    }
    payload.update(overrides)
    return payload


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, github_token="ghp_example", **overrides)


@pytest.fixture
async def client():
    async with GitHubClient(settings()) as opened:
        yield opened


@respx.mock
async def test_pull_request_metadata_is_mapped_onto_a_typed_model(client):
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))

    pull = await client.get_pull_request("octocat", "hello-world", 7)

    assert pull.number == 7
    assert pull.title == "Add a cache layer"
    assert pull.author == "octocat"
    assert pull.base_ref == "main"
    assert pull.head_ref == "feature/cache"
    assert pull.head_sha == "abc123"
    assert pull.changed_files == 4


@respx.mock
async def test_a_missing_body_becomes_an_empty_string(client):
    respx.get(f"{REPO}/pulls/7").mock(
        return_value=httpx.Response(200, json={**PR_PAYLOAD, "body": None})
    )

    assert (await client.get_pull_request("octocat", "hello-world", 7)).body == ""


@respx.mock
async def test_the_diff_separates_reviewable_files_from_skipped_ones(client):
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(
        return_value=httpx.Response(
            200,
            json=[
                changed_file("src/app.py"),
                changed_file("uv.lock"),
                changed_file("docs/diagram.png", patch=None),
                changed_file("tests/test_app.py"),
            ],
        )
    )

    diff = await client.list_changed_files("octocat", "hello-world", 7)

    by_name = {entry.filename: entry for entry in diff.files}
    assert diff.reviewed == 2
    assert diff.skipped == 2
    assert by_name["src/app.py"].skipped is False
    assert by_name["uv.lock"].skip_reason == "*.lock"
    assert by_name["docs/diagram.png"].skipped is True
    assert by_name["src/app.py"].addressable_lines == [1, 2, 3]


@respx.mock
async def test_a_file_github_sent_without_a_patch_is_skipped_with_a_reason(client):
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(
        return_value=httpx.Response(200, json=[changed_file("assets/logo.bin", patch=None)])
    )

    diff = await client.list_changed_files("octocat", "hello-world", 7)

    assert diff.files[0].skipped is True
    assert "patch" in diff.files[0].skip_reason


@respx.mock
async def test_an_oversized_patch_is_truncated_and_counted():
    huge = "@@ -1,400 +1,400 @@\n" + "".join(f"+line {index}\n" for index in range(400))
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(
        return_value=httpx.Response(200, json=[changed_file("src/big.py", patch=huge)])
    )

    async with GitHubClient(settings(max_patch_bytes_per_file=300)) as client:
        diff = await client.list_changed_files("octocat", "hello-world", 7)

    assert diff.truncated == 1
    assert diff.files[0].truncated is True
    assert diff.files[0].patch.endswith(PATCH_TRUNCATION_MARKER)
    assert len(diff.files[0].addressable_lines) < 400


@respx.mock
async def test_the_file_cap_stops_review_and_records_what_it_dropped():
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(
        return_value=httpx.Response(
            200,
            json=[changed_file(f"src/module_{index}.py") for index in range(5)],
        )
    )

    async with GitHubClient(settings(max_files_per_review=2)) as client:
        diff = await client.list_changed_files("octocat", "hello-world", 7)

    assert diff.reviewed == 2
    assert diff.skipped == 3
    assert all("cap" in entry.skip_reason for entry in diff.files if entry.skipped)


@respx.mock
async def test_a_pull_request_over_the_size_cap_is_declined_without_fetching_the_diff():
    respx.get(f"{REPO}/pulls/7").mock(
        return_value=httpx.Response(200, json={**PR_PAYLOAD, "changed_files": 500})
    )
    files = respx.get(f"{REPO}/pulls/7/files").mock(return_value=httpx.Response(200, json=[]))

    async with GitHubClient(settings(max_changed_files=100)) as client:
        diff = await client.list_changed_files("octocat", "hello-world", 7)

    assert diff.over_size_cap is True
    assert diff.files == []
    assert files.call_count == 0


@respx.mock
async def test_file_contents_are_decoded_from_base64(client):
    respx.get(f"{REPO}/contents/src/app.py").mock(
        return_value=httpx.Response(
            200,
            json={
                "path": "src/app.py",
                "size": 11,
                "encoding": "base64",
                "content": base64.b64encode(b"print(1)\n").decode(),
            },
        )
    )

    contents = await client.get_file_contents("octocat", "hello-world", "src/app.py", "abc123")

    assert contents.text == "print(1)\n"
    assert contents.truncated is False
    assert contents.ref == "abc123"


@respx.mock
async def test_file_contents_are_requested_at_the_given_ref(client):
    route = respx.get(f"{REPO}/contents/src/app.py").mock(
        return_value=httpx.Response(
            200, json={"path": "src/app.py", "size": 1, "encoding": "base64", "content": "eA=="}
        )
    )

    await client.get_file_contents("octocat", "hello-world", "src/app.py", "abc123")

    assert route.calls.last.request.url.params["ref"] == "abc123"


@respx.mock
async def test_a_file_too_large_to_inline_is_refused_rather_than_returned(client):
    respx.get(f"{REPO}/contents/data/dump.json").mock(
        return_value=httpx.Response(
            200,
            json={"path": "data/dump.json", "size": 5_000_000, "encoding": "none", "content": ""},
        )
    )

    contents = await client.get_file_contents("octocat", "hello-world", "data/dump.json", "abc123")

    assert contents.text is None
    assert contents.truncated is True
    assert contents.reason


@respx.mock
async def test_check_runs_are_summarised_by_outcome(client):
    respx.get(f"{REPO}/commits/abc123/check-runs").mock(
        return_value=httpx.Response(
            200,
            json={
                "total_count": 4,
                "check_runs": [
                    {"name": "lint", "status": "completed", "conclusion": "success"},
                    {"name": "tests", "status": "completed", "conclusion": "failure"},
                    {"name": "typecheck", "status": "completed", "conclusion": "skipped"},
                    {"name": "build", "status": "in_progress", "conclusion": None},
                ],
            },
        )
    )

    summary = await client.get_check_runs("octocat", "hello-world", "abc123")

    assert (summary.passed, summary.failed, summary.pending) == (2, 1, 1)
    assert summary.state == "failure"


@respx.mock
async def test_a_commit_with_no_checks_reports_none(client):
    respx.get(f"{REPO}/commits/abc123/check-runs").mock(
        return_value=httpx.Response(200, json={"total_count": 0, "check_runs": []})
    )

    assert (await client.get_check_runs("octocat", "hello-world", "abc123")).state == "none"


@respx.mock
async def test_existing_review_comments_come_back_typed(client):
    respx.get(f"{REPO}/pulls/7/comments").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": 1,
                    "path": "src/app.py",
                    "line": 12,
                    "body": "This leaks a connection.",
                    "user": {"login": "reviewer"},
                    "created_at": "2026-08-01T10:00:00Z",
                }
            ],
        )
    )

    comments = await client.list_review_comments("octocat", "hello-world", 7)

    assert comments[0].path == "src/app.py"
    assert comments[0].line == 12
    assert comments[0].author == "reviewer"


@respx.mock
async def test_creating_a_review_sends_line_anchored_comments(client):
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

    posted = await client.create_review(
        "octocat",
        "hello-world",
        7,
        body="Two things to fix.",
        event="COMMENT",
        comments=[InlineComment(path="src/app.py", line=12, body="Guard against None here.")],
    )

    sent = route.calls.last.request.read().decode()
    assert '"line":12' in sent.replace(" ", "")
    assert '"side":"RIGHT"' in sent.replace(" ", "")
    assert posted.id == 99
    assert posted.comment_count == 1


@respx.mock
async def test_a_deleted_file_is_readable_but_offers_no_line_to_comment_on(client):
    deletion = "@@ -1,3 +0,0 @@\n-one\n-two\n-three\n"
    respx.get(f"{REPO}/pulls/7").mock(return_value=httpx.Response(200, json=PR_PAYLOAD))
    respx.get(f"{REPO}/pulls/7/files").mock(
        return_value=httpx.Response(
            200,
            json=[
                changed_file(
                    "ci/tests.yaml", status="removed", additions=0, deletions=3, patch=deletion
                )
            ],
        )
    )

    diff = await client.list_changed_files("octocat", "hello-world", 7)

    assert diff.reviewed == 1
    assert diff.files[0].status == "removed"
    assert diff.files[0].patch == deletion
    assert diff.files[0].addressable_lines == []
