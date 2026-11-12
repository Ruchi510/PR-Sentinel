import pytest

from observability.metrics import (
    REGISTRY,
    observe_run,
    record_findings,
    record_run_finished,
    record_run_started,
    record_tokens,
    render,
    time_tool,
)


def value(name: str, **labels: str) -> float:
    """Counters accumulate across a session, so every test here measures a delta."""
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


def test_a_started_run_is_counted():
    before = value("runs_total", status="started")

    record_run_started()

    assert value("runs_total", status="started") == before + 1


def test_each_status_is_counted_separately():
    before = (value("runs_total", status="posted"), value("runs_total", status="rejected"))

    record_run_finished("posted")
    record_run_finished("rejected")
    record_run_finished("rejected")

    assert value("runs_total", status="posted") == before[0] + 1
    assert value("runs_total", status="rejected") == before[1] + 2


def test_a_finished_run_records_how_long_it_took():
    before = value("run_duration_seconds_count")

    record_run_finished("awaiting_approval", 4.5)

    assert value("run_duration_seconds_count") == before + 1
    assert value("run_duration_seconds_sum") >= 4.5


def test_a_run_with_no_duration_is_counted_but_not_timed():
    before = value("run_duration_seconds_count")

    record_run_finished("failed")

    assert value("run_duration_seconds_count") == before


def test_findings_are_counted_by_severity():
    before = value("findings_total", severity="major")

    record_findings(["major", "major", "nit"])

    assert value("findings_total", severity="major") == before + 2
    assert value("findings_total", severity="nit") >= 1


def test_a_review_with_no_findings_counts_nothing():
    before = value("findings_total", severity="critical")

    record_findings([])

    assert value("findings_total", severity="critical") == before


def test_tokens_are_split_into_input_and_output_per_node():
    before = value("llm_tokens_total", node="planner", type="input")

    record_tokens("planner", {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120})

    assert value("llm_tokens_total", node="planner", type="input") == before + 100
    assert value("llm_tokens_total", node="planner", type="output") >= 20


def test_nodes_do_not_share_a_token_bucket():
    before = value("llm_tokens_total", node="reviewer_logic", type="input")

    record_tokens("reviewer_security", {"input_tokens": 50, "output_tokens": 5})

    assert value("llm_tokens_total", node="reviewer_logic", type="input") == before


@pytest.mark.parametrize("usage", [None, {}, {"total_tokens": 9}])
def test_usage_without_a_breakdown_records_nothing_rather_than_guessing(usage):
    before = value("llm_tokens_total", node="aggregator", type="input")

    record_tokens("aggregator", usage)

    assert value("llm_tokens_total", node="aggregator", type="input") == before


async def test_a_tool_call_is_timed_under_its_own_name():
    before = value("tool_call_duration_seconds_count", tool="get_pr_diff")

    async with time_tool("get_pr_diff"):
        pass

    assert value("tool_call_duration_seconds_count", tool="get_pr_diff") == before + 1


async def test_a_tool_call_that_fails_is_still_timed():
    before = value("tool_call_duration_seconds_count", tool="post_review")

    with pytest.raises(RuntimeError):
        async with time_tool("post_review"):
            raise RuntimeError("github said no")

    assert value("tool_call_duration_seconds_count", tool="post_review") == before + 1


async def test_an_observed_run_counts_a_start_and_a_finish():
    started = value("runs_total", status="started")
    finished = value("runs_total", status="awaiting_approval")

    async with observe_run():
        pass

    assert value("runs_total", status="started") == started + 1
    assert value("runs_total", status="awaiting_approval") == finished + 1


async def test_an_observed_run_that_raises_is_counted_as_failed():
    before = value("runs_total", status="failed")

    with pytest.raises(ValueError):
        async with observe_run():
            raise ValueError("the model was unreachable")

    assert value("runs_total", status="failed") == before + 1


async def test_an_observed_run_can_name_the_status_it_reached():
    before = value("runs_total", status="posted")

    async with observe_run(on_success="posted"):
        pass

    assert value("runs_total", status="posted") == before + 1


def test_render_returns_prometheus_exposition_text():
    body, content_type = render()

    assert b"runs_total" in body
    assert "text/plain" in content_type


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
def test_every_metric_the_spec_names_is_exposed(name):
    record_run_started()

    assert name.encode() in render()[0]


def test_the_metrics_stay_off_the_default_registry():
    from prometheus_client import REGISTRY as DEFAULT

    assert DEFAULT.get_sample_value("runs_total", {"status": "started"}) is None
