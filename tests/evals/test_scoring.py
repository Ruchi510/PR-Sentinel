import pytest
from evals.cases import Case, Label
from evals.scoring import LINE_TOLERANCE, aggregate, failed_case, matches, score_case

from agent.models import Category, Finding, Severity


def label(line=20, category=Category.security, file="src/api/users.py") -> Label:
    return Label(file=file, line=line, category=category, severity=Severity.critical, note="")


def finding(line=20, category=Category.security, file="src/api/users.py") -> Finding:
    return Finding(
        file=file,
        line=line,
        severity=Severity.critical,
        category=category,
        description="Something is wrong.",
        confidence=0.9,
    )


def case(labels, slug="001-example") -> Case:
    return Case(
        slug=slug, title="t", body="b", files=[{"filename": "src/api/users.py"}], labels=labels
    )


def test_the_tolerance_is_the_one_the_product_uses():
    from agent.nodes.aggregator import NEARBY_LINES

    assert LINE_TOLERANCE == NEARBY_LINES


def test_an_exact_hit_matches():
    assert matches(label(20), finding(20))


@pytest.mark.parametrize("line", [18, 19, 21, 22])
def test_a_hit_within_the_tolerance_matches(line):
    assert matches(label(20), finding(line))


@pytest.mark.parametrize("line", [17, 23, 40])
def test_a_hit_outside_the_tolerance_does_not_match(line):
    assert not matches(label(20), finding(line))


def test_the_right_line_in_the_wrong_category_does_not_match():
    assert not matches(label(20, Category.security), finding(20, Category.tests))


def test_the_right_line_in_the_wrong_file_does_not_match():
    assert not matches(label(20, file="a.py"), finding(20, file="b.py"))


def test_a_found_defect_is_matched_and_nothing_is_spurious():
    result = score_case(case([label(20)]), [finding(20)])

    assert len(result.matched) == 1
    assert result.missed == []
    assert result.spurious == []
    assert (result.precision, result.recall) == (1.0, 1.0)


def test_a_missed_defect_costs_recall_not_precision():
    result = score_case(case([label(20)]), [])

    assert len(result.missed) == 1
    assert result.recall == 0.0
    assert result.precision == 1.0


def test_an_invented_finding_costs_precision_not_recall():
    result = score_case(case([label(20)]), [finding(20), finding(90)])

    assert len(result.spurious) == 1
    assert result.recall == 1.0
    assert result.precision == 0.5


def test_one_finding_cannot_satisfy_two_labels():
    result = score_case(case([label(20), label(21)]), [finding(20)])

    assert len(result.matched) == 1
    assert len(result.missed) == 1


def test_two_findings_can_satisfy_two_nearby_labels():
    result = score_case(case([label(20), label(21)]), [finding(20), finding(21)])

    assert len(result.matched) == 2
    assert result.spurious == []


def test_a_clean_case_with_nothing_reported_is_perfect():
    result = score_case(case([], slug="009-clean"), [])

    assert result.is_clean is True
    assert result.precision == 1.0
    assert result.spurious == []


def test_a_clean_case_with_a_finding_scores_zero_precision():
    result = score_case(case([], slug="009-clean"), [finding(20)])

    assert result.precision == 0.0
    assert len(result.spurious) == 1


def test_a_clean_case_adds_nothing_to_recall():
    report = aggregate([score_case(case([label(20)]), [finding(20)]), score_case(case([]), [])])

    assert report.overall.labels == 1
    assert report.overall.recall == 1.0


def test_the_overall_numbers_sum_across_cases():
    report = aggregate(
        [
            score_case(case([label(20)], "001"), [finding(20)]),
            score_case(case([label(30)], "002"), []),
        ]
    )

    assert report.overall.matched == 1
    assert report.overall.labels == 2
    assert report.overall.recall == 0.5


def test_per_category_numbers_only_count_that_category():
    report = aggregate(
        [
            score_case(
                case([label(20, Category.security), label(50, Category.logic)]),
                [finding(20, Category.security)],
            )
        ]
    )

    assert report.by_category[Category.security].recall == 1.0
    assert report.by_category[Category.logic].recall == 0.0
    assert report.by_category[Category.tests].labels == 0


def test_a_spurious_finding_lands_in_its_own_category():
    report = aggregate([score_case(case([]), [finding(20, Category.tests)])])

    assert report.by_category[Category.tests].precision == 0.0
    assert report.by_category[Category.security].precision == 1.0


def test_a_failed_case_is_reported_rather_than_scored_as_a_zero():
    report = aggregate([failed_case(case([label(20)]), "the model was unreachable")])

    assert len(report.failures) == 1
    assert report.overall.labels == 0
    assert report.overall.recall == 1.0


def test_a_failed_case_keeps_its_reason():
    result = failed_case(case([label(20)]), "rate limited")

    assert result.failure == "rate limited"
