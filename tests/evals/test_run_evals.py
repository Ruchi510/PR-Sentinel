from datetime import UTC, datetime

import pytest
from evals.cases import Case, load_cases
from evals.run_evals import build_parser, main, model_name, render_report, run_all, summarise
from evals.scoring import aggregate, failed_case, score_case
from langchain_core.runnables import RunnableLambda

from agent.graph import Models
from agent.models import Category, FileAssignment, Finding, FindingList, ReviewPlan, Summary


def settings_for(**overrides):
    from config import Settings

    base = {
        "github_token": "eval-token",
        "approval_token_secret": "eval-secret",
        "llm_provider": "groq",
        "groq_api_key": "gsk-fake",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def plan_for(case: Case) -> ReviewPlan:
    reviewable = [
        entry["filename"]
        for entry in case.files
        if entry.get("patch") and not entry["filename"].endswith((".lock", ".png"))
    ]
    return ReviewPlan(
        assignments=[FileAssignment(file=name, reviewers=list(Category)) for name in reviewable]
    )


def perfect_models(settings, case: Case) -> Models:
    """A reviewer that reports exactly what was planted, so the harness itself is measurable.

    Each reviewer stamps findings with its own category, so a planted defect has to be
    handed to the specialist that owns it or the match will never land.
    """

    def for_category(category: Category) -> RunnableLambda:
        found = [
            Finding(
                file=label.file,
                line=label.line,
                severity=label.severity,
                category=label.category,
                description=label.note or "planted",
                confidence=0.95,
            )
            for label in case.labels
            if label.category is category
        ]
        return RunnableLambda(lambda prompt, found=found: FindingList(findings=found))

    plan = plan_for(case)
    return Models(
        planner=RunnableLambda(lambda prompt: plan),
        security=for_category(Category.security),
        logic=for_category(Category.logic),
        tests=for_category(Category.tests),
        aggregator=RunnableLambda(lambda prompt: Summary(paragraph="A short summary.")),
    )


def silent_models(settings, case: Case) -> Models:
    plan = plan_for(case)
    return Models(
        planner=RunnableLambda(lambda prompt: plan),
        security=RunnableLambda(lambda prompt: FindingList()),
        logic=RunnableLambda(lambda prompt: FindingList()),
        tests=RunnableLambda(lambda prompt: FindingList()),
        aggregator=RunnableLambda(lambda prompt: Summary(paragraph="Nothing to flag.")),
    )


def broken_models(settings, case: Case) -> Models:
    def explode(prompt):
        raise RuntimeError("the model was unreachable")

    return Models(
        planner=RunnableLambda(explode),
        security=RunnableLambda(explode),
        logic=RunnableLambda(explode),
        tests=RunnableLambda(explode),
        aggregator=RunnableLambda(explode),
    )


@pytest.fixture
def labelled_case():
    return next(case for case in load_cases() if case.labels and len(case.files) == 1)


@pytest.fixture
def clean_case():
    return next(case for case in load_cases() if case.is_clean)


async def test_a_reviewer_that_finds_the_planted_defect_scores_full_recall(labelled_case):
    results = await run_all([labelled_case], settings_for(), perfect_models, concurrency=1)

    assert aggregate(results).overall.recall == 1.0


async def test_a_reviewer_that_finds_nothing_scores_zero_recall(labelled_case):
    results = await run_all([labelled_case], settings_for(), silent_models, concurrency=1)

    assert aggregate(results).overall.recall == 0.0


async def test_a_reviewer_that_finds_nothing_on_a_clean_case_keeps_precision(clean_case):
    results = await run_all([clean_case], settings_for(), silent_models, concurrency=1)

    assert aggregate(results).overall.precision == 1.0


async def test_a_case_whose_model_fails_is_reported_not_scored(labelled_case):
    results = await run_all([labelled_case], settings_for(), broken_models, concurrency=1)
    report = aggregate(results)

    assert len(report.failures) == 1
    assert "unreachable" in report.failures[0].failure
    assert report.overall.labels == 0


async def test_nothing_is_ever_posted_during_an_eval(labelled_case):
    """The transport raises on a POST, so a run that tried would be reported as failed."""
    results = await run_all([labelled_case], settings_for(allow_posting=True), perfect_models, 1)

    assert aggregate(results).failures == []


def test_the_report_names_the_model_and_when_it_ran(labelled_case):
    report = aggregate([score_case(labelled_case, [])])

    text = render_report(
        report, model="openai/gpt-oss-120b", generated_at=datetime(2026, 8, 27, 9, 30, tzinfo=UTC)
    )

    assert "openai/gpt-oss-120b" in text
    assert "2026-08-27 09:30 UTC" in text


def test_the_report_carries_overall_and_per_category_tables(labelled_case):
    text = render_report(
        aggregate([score_case(labelled_case, [])]),
        model="m",
        generated_at=datetime.now(UTC),
    )

    assert "## Overall" in text
    assert "## By category" in text
    assert "## By case" in text
    for category in Category:
        assert f"| {category.value} |" in text


def test_the_report_says_what_it_does_not_measure(labelled_case):
    text = render_report(
        aggregate([score_case(labelled_case, [])]), model="m", generated_at=datetime.now(UTC)
    )

    assert "does not measure" in text


def test_the_report_lists_a_case_that_did_not_run(labelled_case):
    text = render_report(
        aggregate([failed_case(labelled_case, "rate limited")]),
        model="m",
        generated_at=datetime.now(UTC),
    )

    assert "did not run" in text
    assert "rate limited" in text


def test_the_summary_says_which_side_of_the_floor_it_landed(labelled_case):
    report = aggregate([score_case(labelled_case, [])])

    assert "below" in summarise(report, 0.6)
    assert "above" in summarise(report, 0.0)


def test_the_model_name_follows_the_configured_provider():
    assert model_name(settings_for()) == "openai/gpt-oss-120b"
    assert "claude" in model_name(settings_for(llm_provider="anthropic"))


def test_an_unknown_case_name_is_an_error(tmp_path):
    code = main(
        ["--case", "999-nope", "--report", str(tmp_path / "r.md")],
        silent_models,
        settings_for(),
    )

    assert code == 2


def test_running_one_case_writes_a_report_and_exits_clean(tmp_path, labelled_case):
    report_path = tmp_path / "report.md"

    code = main(
        ["--case", labelled_case.slug, "--floor", "0.5", "--report", str(report_path)],
        perfect_models,
        settings_for(),
    )

    assert code == 0
    assert report_path.exists()
    assert labelled_case.slug in report_path.read_text(encoding="utf-8")


def test_falling_below_the_floor_exits_non_zero(tmp_path, labelled_case):
    code = main(
        ["--case", labelled_case.slug, "--floor", "0.9", "--report", str(tmp_path / "r.md")],
        silent_models,
        settings_for(),
    )

    assert code == 1


def test_a_failed_case_exits_non_zero_even_above_the_floor(tmp_path, labelled_case):
    code = main(
        ["--case", labelled_case.slug, "--floor", "0.0", "--report", str(tmp_path / "r.md")],
        broken_models,
        settings_for(),
    )

    assert code == 1


def test_the_parser_defaults_to_the_committed_dataset_and_report():
    args = build_parser().parse_args([])

    assert args.report.name == "report.md"
    assert args.dataset.name == "dataset"


def test_the_runner_does_not_depend_on_a_developers_env_file(tmp_path, labelled_case, monkeypatch):
    """CI has no .env. A test that only passes with one is testing the machine."""
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    code = main(
        ["--case", labelled_case.slug, "--floor", "0.5", "--report", str(tmp_path / "r.md")],
        perfect_models,
        settings_for(),
    )

    assert code == 0
