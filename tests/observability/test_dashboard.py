import json
import re
from pathlib import Path

import pytest
import yaml

from observability.metrics import render

REPO = Path(__file__).resolve().parents[2]
DASHBOARD = REPO / "dashboards" / "grafana" / "pr-sentinel.json"
PROVISIONING = REPO / "dashboards" / "provisioning"

DEFINED_METRICS = {
    "runs_total",
    "findings_total",
    "tool_call_duration_seconds",
    "llm_tokens_total",
    "run_duration_seconds",
}

SERIES_SUFFIXES = ("_bucket", "_sum", "_count")


def dashboard() -> dict:
    return json.loads(DASHBOARD.read_text(encoding="utf-8"))


def expressions() -> list[str]:
    return [
        target["expr"] for panel in dashboard()["panels"] for target in panel.get("targets", [])
    ]


def base_metric(name: str) -> str:
    for suffix in SERIES_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def test_the_dashboard_is_valid_json_with_panels():
    assert len(dashboard()["panels"]) >= 4


def test_every_metric_a_panel_queries_is_one_this_project_records():
    """A dashboard pointing at a metric nobody records is worse than no dashboard."""
    queried = set()
    for expr in expressions():
        found = re.findall(r"\b([a-z_][a-z0-9_]*_(?:total|seconds|bucket|sum|count))\b", expr)
        queried.update(base_metric(name) for name in found)

    assert queried
    assert queried <= DEFINED_METRICS, f"unknown metrics: {sorted(queried - DEFINED_METRICS)}"


@pytest.mark.parametrize("metric", sorted(DEFINED_METRICS))
def test_every_metric_the_spec_names_appears_on_the_dashboard(metric):
    assert any(metric in expr for expr in expressions())


@pytest.mark.parametrize("metric", sorted(DEFINED_METRICS))
def test_every_metric_the_dashboard_queries_is_actually_exposed(metric):
    assert metric.encode() in render()[0]


def test_every_panel_names_the_provisioned_datasource():
    uid = yaml.safe_load((PROVISIONING / "datasources" / "prometheus.yml").read_text())
    expected = uid["datasources"][0]["uid"]

    for panel in dashboard()["panels"]:
        assert panel["datasource"]["uid"] == expected


def test_the_dashboard_provider_points_at_where_compose_mounts_it():
    provider = yaml.safe_load((PROVISIONING / "dashboards" / "dashboards.yml").read_text())
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())

    mount_target = provider["providers"][0]["options"]["path"]
    grafana_mounts = compose["services"]["grafana"]["volumes"]

    assert any(mount.split(":")[1] == mount_target for mount in grafana_mounts)


def test_prometheus_scrapes_the_app_service_compose_defines():
    scrape = yaml.safe_load((REPO / "prometheus" / "prometheus.yml").read_text())
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())

    targets = scrape["scrape_configs"][0]["static_configs"][0]["targets"]
    service = targets[0].split(":")[0]

    assert service in compose["services"]


def test_the_image_does_not_start_the_mcp_server_through_a_build_tool():
    """uv builds the image but is not in the runtime layer, so the default would fail."""
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")

    assert 'MCP_SERVER_COMMAND="pr-sentinel-mcp"' in dockerfile
