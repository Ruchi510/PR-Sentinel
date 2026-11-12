import time

import httpx
import pytest
import respx

from config import Settings
from mcp_server.github_client import (
    API_VERSION,
    MAX_ATTEMPTS,
    MAX_PAGES,
    GitHubAPIError,
    GitHubClient,
    GitHubNotFoundError,
    GitHubRateLimitedError,
)

PULL_URL = "https://api.github.com/repos/octocat/hello-world/pulls/7"


@pytest.fixture
def sleeps():
    return []


@pytest.fixture
async def client(sleeps):
    async def record(delay: float) -> None:
        sleeps.append(delay)

    async with GitHubClient(
        Settings(_env_file=None, github_token="ghp_example"), sleep=record
    ) as opened:
        yield opened


@respx.mock
async def test_requests_carry_authentication_and_the_pinned_api_version(client):
    route = respx.get(PULL_URL).mock(return_value=httpx.Response(200, json={"number": 7}))

    await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer ghp_example"
    assert sent.headers["x-github-api-version"] == API_VERSION
    assert sent.headers["accept"] == "application/vnd.github+json"


@respx.mock
async def test_a_missing_resource_raises_immediately_without_retrying(client, sleeps):
    route = respx.get(PULL_URL).mock(
        return_value=httpx.Response(404, json={"message": "Not Found"})
    )

    with pytest.raises(GitHubNotFoundError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == 1
    assert sleeps == []


@respx.mock
async def test_a_client_error_reports_the_status_and_message(client):
    respx.get(PULL_URL).mock(
        return_value=httpx.Response(
            422,
            json={"message": "Validation Failed", "documentation_url": "https://docs.github.com"},
        )
    )

    with pytest.raises(GitHubAPIError, match="Validation Failed") as caught:
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert caught.value.status_code == 422
    assert caught.value.documentation_url == "https://docs.github.com"


@respx.mock
async def test_a_client_error_is_not_retried(client, sleeps):
    route = respx.get(PULL_URL).mock(return_value=httpx.Response(422, json={"message": "nope"}))

    with pytest.raises(GitHubAPIError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == 1
    assert sleeps == []


@respx.mock
async def test_a_429_waits_for_retry_after_then_succeeds(client, sleeps):
    route = respx.get(PULL_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "2"}, json={"message": "slow down"}),
            httpx.Response(200, json={"number": 7}),
        ]
    )

    response = await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert response.json() == {"number": 7}
    assert route.call_count == 2
    assert sleeps == [2.0]


@respx.mock
async def test_an_exhausted_rate_limit_waits_until_the_reset_time(client, sleeps):
    reset_at = int(time.time()) + 30
    route = respx.get(PULL_URL).mock(
        side_effect=[
            httpx.Response(
                403,
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset_at)},
                json={"message": "API rate limit exceeded"},
            ),
            httpx.Response(200, json={"number": 7}),
        ]
    )

    await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == 2
    assert 25 <= sleeps[0] <= 31


@respx.mock
async def test_a_forbidden_response_with_quota_left_is_not_a_rate_limit(client, sleeps):
    respx.get(PULL_URL).mock(
        return_value=httpx.Response(
            403, headers={"x-ratelimit-remaining": "4998"}, json={"message": "Forbidden"}
        )
    )

    with pytest.raises(GitHubAPIError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert sleeps == []


@respx.mock
async def test_persistent_rate_limiting_gives_up_after_the_attempt_cap(client, sleeps):
    route = respx.get(PULL_URL).mock(
        return_value=httpx.Response(429, headers={"retry-after": "1"}, json={"message": "slow"})
    )

    with pytest.raises(GitHubRateLimitedError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == MAX_ATTEMPTS
    assert len(sleeps) == MAX_ATTEMPTS - 1


@respx.mock
async def test_a_server_error_is_retried_with_backoff_then_succeeds(client, sleeps):
    route = respx.get(PULL_URL).mock(
        side_effect=[
            httpx.Response(502, text="bad gateway"),
            httpx.Response(200, json={"number": 7}),
        ]
    )

    await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == 2
    assert 1.0 <= sleeps[0] <= 2.0


@respx.mock
async def test_persistent_server_errors_give_up_after_the_attempt_cap(client):
    route = respx.get(PULL_URL).mock(return_value=httpx.Response(500, text="boom"))

    with pytest.raises(GitHubAPIError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert route.call_count == MAX_ATTEMPTS


@respx.mock
async def test_backoff_grows_between_attempts(client, sleeps):
    respx.get(PULL_URL).mock(return_value=httpx.Response(500, text="boom"))

    with pytest.raises(GitHubAPIError):
        await client.request("GET", "/repos/octocat/hello-world/pulls/7")

    assert sleeps[0] < sleeps[-1]


@respx.mock
async def test_paginate_follows_the_next_link_until_it_runs_out(client):
    respx.get(
        url__startswith="https://api.github.com/repos/octocat/hello-world/pulls/7/files"
    ).mock(
        side_effect=[
            httpx.Response(
                200,
                json=[{"filename": "a.py"}],
                headers={"link": f'<{PULL_URL}/files?page=2>; rel="next"'},
            ),
            httpx.Response(200, json=[{"filename": "b.py"}]),
        ]
    )

    items = await client.paginate("/repos/octocat/hello-world/pulls/7/files")

    assert [item["filename"] for item in items] == ["a.py", "b.py"]


@respx.mock
async def test_paginate_asks_for_full_pages(client):
    route = respx.get(url__startswith=PULL_URL).mock(return_value=httpx.Response(200, json=[]))

    await client.paginate("/repos/octocat/hello-world/pulls/7/files")

    assert route.calls.last.request.url.params["per_page"] == "100"


@respx.mock
async def test_paginate_stops_at_the_page_cap(client):
    respx.get(url__startswith=PULL_URL).mock(
        return_value=httpx.Response(
            200,
            json=[{"filename": "a.py"}],
            headers={"link": f'<{PULL_URL}/files?page=99>; rel="next"'},
        )
    )

    items = await client.paginate("/repos/octocat/hello-world/pulls/7/files")

    assert len(items) == MAX_PAGES
