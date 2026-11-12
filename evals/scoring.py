from collections.abc import Sequence
from dataclasses import dataclass, field

from agent.models import Category, Finding
from agent.nodes.aggregator import NEARBY_LINES
from evals.cases import Case, Label

# The same tolerance the aggregator uses to collapse near duplicates, imported rather
# than repeated, so the eval and the product agree on what "the same place" means.
LINE_TOLERANCE = NEARBY_LINES


def matches(label: Label, finding: Finding) -> bool:
    return (
        label.file == finding.file
        and label.category == finding.category
        and abs(label.line - finding.line) <= LINE_TOLERANCE
    )


@dataclass(frozen=True)
class CaseResult:
    slug: str
    is_clean: bool
    labels: int
    matched: list[tuple[Label, Finding]] = field(default_factory=list)
    missed: list[Label] = field(default_factory=list)
    spurious: list[Finding] = field(default_factory=list)
    failure: str | None = None

    @property
    def findings(self) -> int:
        return len(self.matched) + len(self.spurious)

    @property
    def precision(self) -> float:
        return ratio(len(self.matched), self.findings)

    @property
    def recall(self) -> float:
        return ratio(len(self.matched), self.labels)


@dataclass(frozen=True)
class Tally:
    matched: int = 0
    labels: int = 0
    findings: int = 0

    @property
    def precision(self) -> float:
        return ratio(self.matched, self.findings)

    @property
    def recall(self) -> float:
        return ratio(self.matched, self.labels)


@dataclass(frozen=True)
class Report:
    results: list[CaseResult]
    overall: Tally
    by_category: dict[Category, Tally]

    @property
    def failures(self) -> list[CaseResult]:
        return [result for result in self.results if result.failure]


def ratio(part: int, whole: int) -> float:
    """Saying nothing is not a mistake, so an empty denominator scores a clean 1.0."""
    return 1.0 if whole == 0 else part / whole


def score_case(case: Case, findings: Sequence[Finding]) -> CaseResult:
    """Pair each label with at most one finding, so one lucky finding cannot cover two defects."""
    remaining = list(findings)
    matched: list[tuple[Label, Finding]] = []
    missed: list[Label] = []

    for label in case.labels:
        hit = next((finding for finding in remaining if matches(label, finding)), None)
        if hit is None:
            missed.append(label)
        else:
            remaining.remove(hit)
            matched.append((label, hit))

    return CaseResult(
        slug=case.slug,
        is_clean=case.is_clean,
        labels=len(case.labels),
        matched=matched,
        missed=missed,
        spurious=remaining,
    )


def failed_case(case: Case, reason: str) -> CaseResult:
    """A case whose run blew up. Reported as failed, never scored as a zero."""
    return CaseResult(
        slug=case.slug, is_clean=case.is_clean, labels=len(case.labels), failure=reason
    )


def aggregate(results: Sequence[CaseResult]) -> Report:
    scored = [result for result in results if result.failure is None]
    overall = Tally(
        matched=sum(len(result.matched) for result in scored),
        labels=sum(result.labels for result in scored),
        findings=sum(result.findings for result in scored),
    )
    return Report(
        results=list(results),
        overall=overall,
        by_category={category: _tally(scored, category) for category in Category},
    )


def _tally(results: Sequence[CaseResult], category: Category) -> Tally:
    matched = sum(
        1 for result in results for label, _ in result.matched if label.category == category
    )
    labels = matched + sum(
        1 for result in results for label in result.missed if label.category == category
    )
    findings = matched + sum(
        1 for result in results for finding in result.spurious if finding.category == category
    )
    return Tally(matched=matched, labels=labels, findings=findings)
