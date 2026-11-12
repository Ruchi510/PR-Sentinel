import httpx
import pytest
from evals.cases import anchorable_lines, load_cases
from evals.fake_github import (
    HEAD_SHA,
    OWNER,
    PR_NUMBER,
    REPO,
    PostAttemptedError,
    build_transport,
    metadata_for,
    review_stack,
)

from config import Settings

BASE = f"https://api.github.com/repos/{OWNER}/{REPO}"


@pytest.fixture
def case():
    return load_cases()[0]


def eval_settings() -> Settings:
    return Settings(_env_file=None, github_token="eval-token", approval_token_secret="eval-secret")


async def get(transport, path):
    async with httpx.AsyncClient(transport=transport) as client:
        return await client.get(f"{BASE}{path}")


async def test_the_metadata_describes_the_case(case):
    response = await get(build_transport(case), f"/pulls/{PR_NUMBER}")

    assert response.status_code == 200
    assert response.json()["title"] == case.title
    assert response.json()["changed_files"] == len(case.files)


async def test_the_files_endpoint_returns_the_cases_patches(case):
    response = await get(build_transport(case), f"/pulls/{PR_NUMBER}/files")

    assert [entry["filename"] for entry in response.json()] == [
        entry["filename"] for entry in case.files
    ]


async def test_a_case_starts_with_no_review_comments(case):
    response = await get(build_transport(case), f"/pulls/{PR_NUMBER}/comments")

    assert response.json() == []


async def test_a_case_has_no_check_runs(case):
    response = await get(build_transport(case), f"/commits/{HEAD_SHA}/check-runs")

    assert response.json()["total_count"] == 0


async def test_an_unrouted_path_is_a_clear_404_rather_than_a_guess(case):
    response = await get(build_transport(case), "/pulls/1/merge")

    assert response.status_code == 404
    assert "no route" in response.json()["message"]


async def test_posting_a_review_from_an_eval_is_refused(case):
    async with httpx.AsyncClient(transport=build_transport(case)) as client:
        with pytest.raises(PostAttemptedError):
            await client.post(f"{BASE}/pulls/{PR_NUMBER}/reviews", json={})


def test_the_head_sha_looks_like_a_sha(case):
    assert len(metadata_for(case)["head"]["sha"]) == 40


async def test_the_real_tools_see_the_case_through_the_real_server(case):
    """The point of the harness: the diff travels the path a real one does."""
    async with review_stack(case, eval_settings()) as toolbox:
        diff = await toolbox.diff(OWNER, REPO, PR_NUMBER)

    reviewed = {entry["filename"]: entry for entry in diff["files"] if not entry["skipped"]}
    expected = anchorable_lines(case.files)

    assert reviewed
    for filename, entry in reviewed.items():
        assert set(entry["addressable_lines"]) == expected[filename]


async def test_the_metadata_reaches_the_agent_through_the_server(case):
    async with review_stack(case, eval_settings()) as toolbox:
        metadata = await toolbox.pull_request(OWNER, REPO, PR_NUMBER)

    assert metadata["title"] == case.title
    assert metadata["head_sha"] == HEAD_SHA


async def test_every_label_sits_on_a_line_the_agent_can_actually_reach(case):
    async with review_stack(case, eval_settings()) as toolbox:
        diff = await toolbox.diff(OWNER, REPO, PR_NUMBER)

    reachable = {
        entry["filename"]: set(entry["addressable_lines"])
        for entry in diff["files"]
        if not entry["skipped"]
    }
    for label in case.labels:
        assert label.line in reachable.get(label.file, set())
