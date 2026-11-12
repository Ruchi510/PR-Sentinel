import pytest

from agent.models import (
    Category,
    DraftComment,
    DraftReview,
    FileAssignment,
    Finding,
    ReviewPlan,
    Severity,
)
from agent.run import build_parser, render_report
from agent.state import new_state


def state_with(**overrides):
    state = new_state("run-1", "octocat", "hello-world", 7)
    state["metadata"] = {"number": 7, "title": "Add a cache layer"}
    state["diff"] = {"reviewed": 2, "skipped": 1, "truncated": 0, "over_size_cap": False}
    state["plan"] = ReviewPlan(
        assignments=[FileAssignment(file="src/app.py", reviewers=[Category.logic])]
    )
    state["findings"] = [
        Finding(
            file="src/app.py",
            line=12,
            severity=Severity.major,
            category=Category.logic,
            description="Index can run past the end.",
            confidence=0.85,
        )
    ]
    state["draft"] = DraftReview(
        body="A short summary.",
        event="REQUEST_CHANGES",
        comments=[DraftComment(path="src/app.py", line=12, body="**major (logic)** Fix this.")],
    )
    state.update(overrides)
    return state


def test_the_report_names_the_pull_request_and_its_scope():
    report = render_report(state_with())

    assert "PR #7" in report
    assert "Add a cache layer" in report
    assert "2 files reviewed, 1 skipped" in report


def test_the_report_shows_the_plan_and_who_was_assigned():
    report = render_report(state_with())

    assert "src/app.py -> logic" in report


def test_the_report_lists_findings_with_severity_and_confidence():
    report = render_report(state_with())

    assert "major" in report
    assert "src/app.py:12" in report
    assert "confidence 0.85" in report


def test_the_report_shows_the_draft_body_and_its_inline_comments():
    report = render_report(state_with())

    assert "event REQUEST_CHANGES" in report
    assert "A short summary." in report
    assert "**major (logic)** Fix this." in report


def test_the_report_admits_when_there_is_no_draft():
    report = render_report(state_with(draft=None))

    assert "no draft was produced" in report


def test_the_report_surfaces_reviewer_errors():
    report = render_report(state_with(reviewer_errors=["reviewer_security failed: timeout"]))

    assert "reviewer error: reviewer_security failed: timeout" in report


def test_the_report_totals_token_usage_when_it_was_recorded():
    usage = [
        {"node": "planner", "input_tokens": 100, "output_tokens": 20},
        {"node": "reviewer_logic", "input_tokens": 300, "output_tokens": 80},
    ]

    report = render_report(state_with(token_usage=usage))

    assert "tokens: 400 in, 100 out over 2 model calls" in report


def test_the_report_omits_the_token_line_when_nothing_was_recorded():
    assert "tokens:" not in render_report(state_with())


@pytest.mark.parametrize(
    "argv",
    [
        ["--repo", "hello-world", "--pr", "7"],
        ["--owner", "octocat", "--pr", "7"],
        ["--owner", "octocat", "--repo", "hello-world"],
    ],
)
def test_the_cli_refuses_an_incomplete_pull_request_reference(argv):
    with pytest.raises(SystemExit):
        build_parser().parse_args(argv)


def test_the_cli_accepts_a_full_pull_request_reference():
    args = build_parser().parse_args(
        ["--owner", "octocat", "--repo", "hello-world", "--pr", "7", "--dry-run"]
    )

    assert (args.owner, args.repo, args.pr, args.dry_run) == ("octocat", "hello-world", 7, True)


def test_the_pull_request_number_must_be_a_number():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--owner", "o", "--repo", "r", "--pr", "not-a-number"])


def test_a_nested_task_group_failure_is_flattened_to_its_causes():
    from agent.run import flatten_error

    inner = ExceptionGroup("task group", [ValueError("no api key"), KeyError("missing")])

    lines = flatten_error(ExceptionGroup("outer", [inner]))

    assert lines == ["ValueError: no api key", "KeyError: 'missing'"]


def test_a_plain_failure_reports_its_type_and_message():
    from agent.run import flatten_error

    assert flatten_error(RuntimeError("boom")) == ["RuntimeError: boom"]
