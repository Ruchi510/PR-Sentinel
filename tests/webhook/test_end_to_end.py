from contextlib import asynccontextmanager

import respx
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from agent.runner import start_review
from tests.webhook.conftest import (
    pull_request_body,
    register_github_routes,
    signed_headers,
)
from webhook.app import Services, create_app
from webhook.deliveries import DeliveryLog
from webhook.runs import get_run


@asynccontextmanager
async def running_service(harness, checkpoint_path, delivery_path, **overrides):
    """The service wired the way it runs for real, minus the model and GitHub."""
    async with (
        AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver,
        DeliveryLog.open(str(delivery_path)) as deliveries,
        harness(saver, **overrides) as (graph, settings),
    ):

        async def start_run(run_id, owner, repo, pr_number):
            await start_review(graph, run_id, owner, repo, pr_number)

        app = create_app(
            services=Services(
                graph=graph,
                deliveries=deliveries,
                settings=settings,
                start_run=start_run,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            follow_redirects=True,
        ) as client:
            yield client, graph


@respx.mock
async def test_a_signed_webhook_becomes_a_review_only_after_a_person_approves(harness, tmp_path):
    post = register_github_routes()
    checkpoints = tmp_path / "checkpoints.sqlite3"
    deliveries = tmp_path / "deliveries.sqlite3"
    body = pull_request_body()

    async with running_service(harness, checkpoints, deliveries, allow_posting=True) as (
        client,
        graph,
    ):
        accepted = await client.post("/webhook/github", content=body, headers=signed_headers(body))
        run_id = accepted.json()["run_id"]

        assert accepted.status_code == 202
        assert post.call_count == 0, "nothing may reach GitHub before a person decides"

        waiting = await get_run(graph, run_id)
        assert waiting.status == "awaiting_approval"

        page = await client.get(f"/runs/{run_id}")
        assert "octocat/hello-world#7" in page.text
        assert "A short summary." in page.text
        assert "src/app.py" in page.text

        decided = await client.post(f"/runs/{run_id}/approve")

        assert decided.status_code == 200
        assert post.call_count == 1

        finished = await get_run(graph, run_id)
        assert finished.status == "posted"
        assert finished.posted["id"] == 99


@respx.mock
async def test_a_run_waiting_for_approval_survives_a_restart(harness, tmp_path):
    post = register_github_routes()
    checkpoints = tmp_path / "checkpoints.sqlite3"
    deliveries = tmp_path / "deliveries.sqlite3"
    body = pull_request_body()

    async with running_service(harness, checkpoints, deliveries, allow_posting=True) as (
        client,
        _,
    ):
        run_id = (
            await client.post("/webhook/github", content=body, headers=signed_headers(body))
        ).json()["run_id"]

    # Everything above is now closed. A second service opens the same files, which is
    # what a restart between the webhook and the approval actually looks like.
    async with running_service(harness, checkpoints, deliveries, allow_posting=True) as (
        client,
        graph,
    ):
        reopened = await get_run(graph, run_id)
        assert reopened.status == "awaiting_approval"
        assert "A short summary." in reopened.draft.body

        await client.post(f"/runs/{run_id}/approve")

    assert post.call_count == 1


@respx.mock
async def test_a_redelivery_after_a_restart_still_does_not_start_a_second_run(harness, tmp_path):
    register_github_routes()
    checkpoints = tmp_path / "checkpoints.sqlite3"
    deliveries = tmp_path / "deliveries.sqlite3"
    body = pull_request_body()

    async with running_service(harness, checkpoints, deliveries) as (client, _):
        await client.post("/webhook/github", content=body, headers=signed_headers(body))

    async with running_service(harness, checkpoints, deliveries) as (client, _graph):
        again = await client.post("/webhook/github", content=body, headers=signed_headers(body))

        assert again.status_code == 200
        assert again.json()["status"] == "duplicate"


@respx.mock
async def test_rejecting_leaves_the_pull_request_untouched(harness, tmp_path):
    post = register_github_routes()
    body = pull_request_body()

    async with running_service(
        harness, tmp_path / "c.sqlite3", tmp_path / "d.sqlite3", allow_posting=True
    ) as (client, graph):
        run_id = (
            await client.post("/webhook/github", content=body, headers=signed_headers(body))
        ).json()["run_id"]
        await client.post(f"/runs/{run_id}/reject", data={"reason": "not useful"})
        view = await get_run(graph, run_id)

    assert post.call_count == 0
    assert view.status == "rejected"
    assert view.approval["reason"] == "not useful"


@respx.mock
async def test_a_run_through_the_service_is_counted_at_both_ends(harness, tmp_path, metric):
    register_github_routes()
    started = metric("runs_total", status="started")
    waiting = metric("runs_total", status="awaiting_approval")
    posted = metric("runs_total", status="posted")
    body = pull_request_body()

    async with running_service(
        harness, tmp_path / "c.sqlite3", tmp_path / "d.sqlite3", allow_posting=True
    ) as (client, _graph):
        run_id = (
            await client.post("/webhook/github", content=body, headers=signed_headers(body))
        ).json()["run_id"]
        await client.post(f"/runs/{run_id}/approve")

    assert metric("runs_total", status="started") == started + 1
    assert metric("runs_total", status="awaiting_approval") == waiting + 1
    assert metric("runs_total", status="posted") == posted + 1


@respx.mock
async def test_a_rejected_run_is_counted_as_rejected(harness, tmp_path, metric):
    register_github_routes()
    before = metric("runs_total", status="rejected")
    body = pull_request_body()

    async with running_service(harness, tmp_path / "c.sqlite3", tmp_path / "d.sqlite3") as (
        client,
        _graph,
    ):
        run_id = (
            await client.post("/webhook/github", content=body, headers=signed_headers(body))
        ).json()["run_id"]
        await client.post(f"/runs/{run_id}/reject", data={"reason": "noisy"})

    assert metric("runs_total", status="rejected") == before + 1


@respx.mock
async def test_a_provider_that_reports_no_usage_records_no_tokens(harness, tmp_path, metric):
    register_github_routes()
    before = metric("llm_tokens_total", node="planner", type="input")
    body = pull_request_body()

    async with running_service(harness, tmp_path / "c.sqlite3", tmp_path / "d.sqlite3") as (
        client,
        _graph,
    ):
        await client.post("/webhook/github", content=body, headers=signed_headers(body))

    # The stub models report no usage, and that is the point: a token count is never
    # invented when the provider did not give one.
    assert metric("llm_tokens_total", node="planner", type="input") == before
