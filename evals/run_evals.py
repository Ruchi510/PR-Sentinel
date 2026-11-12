import argparse
import asyncio
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from agent.graph import Models, build_graph, run_config
from agent.state import new_state
from config import Settings, get_settings
from evals.cases import DATASET, Case, load_cases
from evals.fake_github import OWNER, PR_NUMBER, REPO, review_stack
from evals.scoring import CaseResult, Report, aggregate, failed_case, score_case

DEFAULT_REPORT = Path(__file__).parent / "report.md"
# One at a time by default. A free tier measured in tokens per minute failed a case
# outright at two, and a failed case fails the build.
DEFAULT_CONCURRENCY = 1

BuildModels = Callable[[Settings, Case], Models]


def default_models(settings: Settings, _case: Case) -> Models:
    return Models.from_settings(settings)


def model_name(settings: Settings) -> str:
    return settings.groq_model if settings.llm_provider == "groq" else settings.anthropic_model


async def run_case(case: Case, settings: Settings, build_models: BuildModels) -> CaseResult:
    """Review one case through the real graph. A failure is reported, never scored as zero."""
    try:
        async with review_stack(case, settings) as toolbox:
            graph = build_graph(
                toolbox=toolbox,
                models=build_models(settings, case),
                settings=settings,
                checkpointer=InMemorySaver(),
            )
            state = await graph.ainvoke(
                new_state(case.slug, OWNER, REPO, PR_NUMBER), run_config(case.slug)
            )
    except Exception as error:
        return failed_case(case, _cause(error))
    return score_case(case, state.get("findings") or [])


async def run_all(
    cases: Sequence[Case],
    settings: Settings,
    build_models: BuildModels = default_models,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> list[CaseResult]:
    # Kept small on purpose: a free tier measured in tokens per minute will refuse
    # fourteen reviews fired at once.
    gate = asyncio.Semaphore(concurrency)

    async def guarded(case: Case) -> CaseResult:
        async with gate:
            return await run_case(case, settings, build_models)

    return list(await asyncio.gather(*(guarded(case) for case in cases)))


def render_report(report: Report, *, model: str, generated_at: datetime) -> str:
    lines = [
        "# Eval report",
        "",
        f"Generated {generated_at.strftime('%Y-%m-%d %H:%M UTC')} with model `{model}`, "
        f"over {len(report.results)} cases.",
        "",
        "## Overall",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Precision | {report.overall.precision:.2f} |",
        f"| Recall | {report.overall.recall:.2f} |",
        f"| Planted defects | {report.overall.labels} |",
        f"| Findings reported | {report.overall.findings} |",
        f"| Findings that matched | {report.overall.matched} |",
        "",
        "## By category",
        "",
        "| Category | Precision | Recall | Planted | Reported |",
        "| --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {category.value} | {tally.precision:.2f} | {tally.recall:.2f} "
        f"| {tally.labels} | {tally.findings} |"
        for category, tally in report.by_category.items()
    ]

    lines += [
        "",
        "## By case",
        "",
        "| Case | Planted | Found | Missed | Spurious |",
        "| --- | --- | --- | --- | --- |",
    ]
    for result in report.results:
        if result.failure:
            lines.append(f"| {result.slug} | {result.labels} | failed | failed | failed |")
        else:
            lines.append(
                f"| {result.slug} | {result.labels} | {len(result.matched)} "
                f"| {len(result.missed)} | {len(result.spurious)} |"
            )

    if report.failures:
        lines += ["", "## Cases that did not run", ""]
        lines += [f"- {result.slug}: {result.failure}" for result in report.failures]

    lines += [
        "",
        "## What this measures",
        "",
        "Whether the agent finds defects deliberately planted in small synthetic diffs.",
        "It does not measure how it behaves on a large real pull request, whether its",
        "suggested fixes are correct, or whether a person would want to read the review.",
        "Treat it as a smoke test with numbers attached rather than a benchmark.",
        "",
    ]
    return "\n".join(lines)


def summarise(report: Report, floor: float) -> str:
    verdict = "above" if report.overall.recall >= floor else "below"
    return (
        f"precision {report.overall.precision:.2f}, recall {report.overall.recall:.2f} "
        f"({verdict} the {floor:.2f} floor), {len(report.failures)} cases failed to run"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_evals", description="Score the agent against the labelled dataset."
    )
    parser.add_argument("--case", default=None, help="run one case by slug")
    parser.add_argument(
        "--floor", type=float, default=None, help="recall below this exits non-zero"
    )
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    return parser


def main(
    argv: list[str] | None = None,
    build_models: BuildModels = default_models,
    settings: Settings | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Injectable so a test does not silently depend on whatever .env the developer has.
    settings = settings or get_settings()
    floor = args.floor if args.floor is not None else settings.eval_recall_floor

    cases = load_cases(args.dataset)
    if args.case:
        cases = [case for case in cases if case.slug == args.case]
        if not cases:
            print(f"No case named {args.case}.", file=sys.stderr)
            return 2

    results = asyncio.run(run_all(cases, settings, build_models, args.concurrency))
    report = aggregate(results)

    args.report.write_text(
        render_report(report, model=model_name(settings), generated_at=datetime.now(UTC)),
        encoding="utf-8",
    )
    print(summarise(report, floor))
    print(f"report written to {args.report}")

    if report.failures:
        return 1
    return 0 if report.overall.recall >= floor else 1


def _cause(error: BaseException) -> str:
    if isinstance(error, BaseExceptionGroup):
        return "; ".join(_cause(inner) for inner in error.exceptions)
    return f"{type(error).__name__}: {error}"


if __name__ == "__main__":
    sys.exit(main())
