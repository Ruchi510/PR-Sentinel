import json

import pytest
from httpx import ASGITransport, AsyncClient

from tests.webhook.conftest import (
    pull_request_body,
    review_settings,
)
from tests.webhook.conftest import (
    signed_headers as headers,
)
from webhook.app import Services, create_app
from webhook.deliveries import DeliveryLog
from webhook.security import DELIVERY_HEADER, EVENT_HEADER


class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, int]] = []

    async def __call__(self, run_id: str, owner: str, repo: str, pr_number: int) -> None:
        self.calls.append((run_id, owner, repo, pr_number))


@pytest.fixture
async def service():
    runner = RecordingRunner()
    async with DeliveryLog.open(":memory:") as deliveries:
        app = create_app(
            services=Services(
                graph=None,
                deliveries=deliveries,
                settings=review_settings(),
                start_run=runner,
            )
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, runner


async def test_a_signed_pull_request_event_is_accepted_and_scheduled(service):
    client, runner = service
    body = pull_request_body()

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.status_code == 202
    assert len(runner.calls) == 1
    assert runner.calls[0][1:] == ("octocat", "hello-world", 7)


async def test_the_response_names_the_run_that_was_scheduled(service):
    client, runner = service
    body = pull_request_body()

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.json()["run_id"] == runner.calls[0][0]


async def test_a_forged_signature_is_rejected_and_nothing_runs(service):
    client, runner = service
    body = pull_request_body()

    response = await client.post(
        "/webhook/github", content=body, headers=headers(body, secret="wrong-secret")
    )

    assert response.status_code == 401
    assert runner.calls == []


async def test_a_missing_signature_is_rejected_and_nothing_runs(service):
    client, runner = service
    body = pull_request_body()
    unsigned = {EVENT_HEADER: "pull_request", DELIVERY_HEADER: "d-1"}

    response = await client.post("/webhook/github", content=body, headers=unsigned)

    assert response.status_code == 401
    assert runner.calls == []


async def test_a_tampered_body_is_rejected(service):
    client, runner = service
    signed_for = pull_request_body(number=7)

    response = await client.post(
        "/webhook/github", content=pull_request_body(number=8), headers=headers(signed_for)
    )

    assert response.status_code == 401
    assert runner.calls == []


async def test_a_redelivered_event_runs_only_once(service):
    client, runner = service
    body = pull_request_body()

    first = await client.post("/webhook/github", content=body, headers=headers(body))
    second = await client.post("/webhook/github", content=body, headers=headers(body))

    assert (first.status_code, second.status_code) == (202, 200)
    assert second.json()["status"] == "duplicate"
    assert len(runner.calls) == 1


async def test_two_different_deliveries_both_run(service):
    client, runner = service
    body = pull_request_body()

    await client.post("/webhook/github", content=body, headers=headers(body, delivery="d-1"))
    await client.post("/webhook/github", content=body, headers=headers(body, delivery="d-2"))

    assert len(runner.calls) == 2


@pytest.mark.parametrize("action", ["opened", "synchronize", "reopened"])
async def test_the_actions_worth_reviewing_are_handled(service, action):
    client, runner = service
    body = pull_request_body(action=action)

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.status_code == 202
    assert len(runner.calls) == 1


@pytest.mark.parametrize("action", ["closed", "labeled", "assigned", "edited"])
async def test_other_pull_request_actions_are_acknowledged_but_ignored(service, action):
    client, runner = service
    body = pull_request_body(action=action)

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    assert runner.calls == []


@pytest.mark.parametrize("event", ["issues", "push", "ping", "star"])
async def test_events_that_are_not_pull_requests_are_ignored(service, event):
    client, runner = service
    body = pull_request_body()

    response = await client.post(
        "/webhook/github", content=body, headers=headers(body, event=event)
    )

    assert response.status_code == 202
    assert runner.calls == []


async def test_a_body_that_is_not_json_is_a_bad_request(service):
    client, runner = service
    body = b"this is not json"

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.status_code == 400
    assert runner.calls == []


async def test_a_payload_without_a_repository_is_a_bad_request(service):
    client, runner = service
    body = json.dumps({"action": "opened", "number": 7}).encode()

    response = await client.post("/webhook/github", content=body, headers=headers(body))

    assert response.status_code == 400
    assert runner.calls == []


async def test_healthz_reports_the_service_is_up(service):
    client, _ = service

    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
