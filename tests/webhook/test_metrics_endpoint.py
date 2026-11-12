import pytest
from httpx import ASGITransport, AsyncClient

from observability.metrics import record_findings, record_run_started
from tests.webhook.conftest import review_settings
from webhook.app import Services, create_app
from webhook.deliveries import DeliveryLog


@pytest.fixture
async def client():
    async with DeliveryLog.open(":memory:") as deliveries:
        app = create_app(
            services=Services(
                graph=None,
                deliveries=deliveries,
                settings=review_settings(),
                start_run=None,
            )
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as opened:
            yield opened


async def test_metrics_are_served_in_the_format_prometheus_expects(client):
    response = await client.get("/metrics")

    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]


@pytest.mark.parametrize(
    "name",
    [
        "runs_total",
        "findings_total",
        "tool_call_duration_seconds",
        "llm_tokens_total",
        "run_duration_seconds",
    ],
)
async def test_every_metric_the_spec_names_is_scrapeable(client, name):
    record_run_started()
    record_findings(["major"])

    assert name in (await client.get("/metrics")).text


async def test_a_recorded_run_shows_up_with_its_label(client):
    record_run_started()

    assert 'runs_total{status="started"}' in (await client.get("/metrics")).text


async def test_scraping_works_even_when_nothing_was_wired():
    """Prometheus must still get numbers from a service whose graph failed to start."""
    app = create_app(services=None)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as bare:
        response = await bare.get("/metrics")

    assert response.status_code == 200
    assert "runs_total" in response.text
