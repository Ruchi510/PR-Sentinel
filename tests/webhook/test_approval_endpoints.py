from contextlib import asynccontextmanager

import pytest
import respx
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from agent.state import new_state
from approval import verify_approval_token
from tests.webhook.conftest import a_finding, register_github_routes, stub_models
from webhook.app import Services, create_app
from webhook.deliveries import DeliveryLog
from webhook.runs import get_run, run_config


@asynccontextmanager
async def service(harness, saver, *, findings=None, **overrides):
    models = stub_models(findings) if findings is not None else None
    async with (
        harness(saver, models=models, **overrides) as (graph, settings),
        DeliveryLog.open(":memory:") as deliveries,
    ):

        async def never_called(*args):
            raise AssertionError("the webhook runner should not fire in these tests")

        app = create_app(
            services=Services(
                graph=graph,
                deliveries=deliveries,
                settings=settings,
                start_run=never_called,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=True
        ) as client:
            yield client, graph, settings


async def pause_a_run(graph, run_id: str = "run-1"):
    await graph.ainvoke(new_state(run_id, "octocat", "hello-world", 7), run_config(run_id))


@respx.mock
async def test_the_run_page_shows_what_a_person_needs_to_judge(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver) as (client, graph, _):
        await pause_a_run(graph)
        page = await client.get("/runs/run-1")

    assert page.status_code == 200
    assert "octocat/hello-world#7" in page.text
    assert "A short summary." in page.text
    assert "src/app.py" in page.text
    assert "Approve" in page.text and "Reject" in page.text


@respx.mock
async def test_an_unknown_run_page_is_not_found(harness):
    saver = InMemorySaver()

    async with service(harness, saver) as (client, _, _s):
        assert (await client.get("/runs/never-existed")).status_code == 404


@respx.mock
async def test_the_page_escapes_a_comment_the_model_wrote(harness):
    register_github_routes()
    saver = InMemorySaver()
    nasty = [a_finding(description="<script>alert('xss')</script> is bad")]

    async with service(harness, saver, findings=nasty) as (client, graph, _):
        await pause_a_run(graph)
        page = await client.get("/runs/run-1")

    assert "<script>alert" not in page.text
    assert "&lt;script&gt;" in page.text


@respx.mock
async def test_approving_posts_the_review_once(harness):
    post = register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, _):
        await pause_a_run(graph)
        response = await client.post("/runs/run-1/approve")

    assert response.status_code == 200
    assert post.call_count == 1


@respx.mock
async def test_the_token_the_poster_receives_is_valid_for_that_pull_request(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, settings):
        await pause_a_run(graph)
        await client.post("/runs/run-1/approve")
        view = await get_run(graph, "run-1")

    assert (
        verify_approval_token(
            view.approval["token"], "octocat", "hello-world", 7, settings=settings
        )
        == "run-1"
    )


@respx.mock
async def test_a_token_never_reaches_the_browser(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, _):
        await pause_a_run(graph)
        page = await client.get("/runs/run-1")
        approved = await client.post("/runs/run-1/approve")

    assert "token" not in page.text.lower()
    assert "approval_token" not in approved.text


@respx.mock
async def test_approving_twice_does_not_post_twice(harness):
    post = register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, _):
        await pause_a_run(graph)
        await client.post("/runs/run-1/approve")
        second = await client.post("/runs/run-1/approve")

    assert second.status_code == 409
    assert post.call_count == 1


@respx.mock
async def test_rejecting_records_the_reason_and_posts_nothing(harness):
    post = register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, _):
        await pause_a_run(graph)
        await client.post("/runs/run-1/reject", data={"reason": "too noisy"})
        view = await get_run(graph, "run-1")

    assert post.call_count == 0
    assert view.status == "rejected"
    assert view.approval["reason"] == "too noisy"


@respx.mock
async def test_rejecting_without_a_reason_still_works(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver) as (client, graph, _):
        await pause_a_run(graph)
        await client.post("/runs/run-1/reject", data={})
        view = await get_run(graph, "run-1")

    assert view.status == "rejected"


@respx.mock
async def test_approving_a_run_that_does_not_exist_is_not_found(harness):
    saver = InMemorySaver()

    async with service(harness, saver) as (client, _, _s):
        assert (await client.post("/runs/nope/approve")).status_code == 404


@respx.mock
async def test_the_index_lists_a_waiting_run(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver) as (client, graph, _):
        await pause_a_run(graph)
        page = await client.get("/runs")

    assert page.status_code == 200
    assert "run-1" in page.text
    assert "awaiting_approval" in page.text


@respx.mock
async def test_approving_surfaces_a_posting_failure_rather_than_a_blank_error(harness):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=False) as (client, graph, _):
        await pause_a_run(graph)
        response = await client.post("/runs/run-1/approve")

    assert response.status_code == 502
    assert "ALLOW_POSTING" in response.text


@respx.mock
async def test_the_page_reports_what_the_aggregator_dropped(harness):
    register_github_routes()
    saver = InMemorySaver()
    many = [a_finding(line=2), a_finding(line=3, description="A near duplicate.")]

    async with service(harness, saver, findings=many) as (client, graph, _):
        await pause_a_run(graph)
        page = await client.get("/runs/run-1")

    assert "duplicates" in page.text


@pytest.mark.parametrize("path", ["/runs/run-1/approve", "/runs/run-1/reject"])
@respx.mock
async def test_a_decision_lands_back_on_the_run_page(harness, path):
    register_github_routes()
    saver = InMemorySaver()

    async with service(harness, saver, allow_posting=True) as (client, graph, _):
        await pause_a_run(graph)
        response = await client.post(path, data={"reason": "x"})

    assert response.status_code == 200
    assert "octocat/hello-world#7" in response.text
