import pytest
from evals.cases import load_cases

from agent.models import Category, Severity
from config import DEFAULT_SKIP_GLOBS
from mcp_server.diff import should_skip

CASES = load_cases()
LABELS = [label for case in CASES for label in case.labels]


def test_the_dataset_is_large_enough_to_say_anything():
    assert len(CASES) >= 12


@pytest.mark.parametrize("category", list(Category))
def test_every_category_the_agent_produces_is_represented(category):
    assert any(label.category is category for label in LABELS)


@pytest.mark.parametrize("severity", list(Severity))
def test_every_severity_is_represented(severity):
    assert any(label.severity is severity for label in LABELS)


def test_there_are_enough_clean_cases_to_catch_invention():
    """Clean cases are what stop a reviewer scoring well by flagging everything."""
    assert sum(1 for case in CASES if case.is_clean) >= 3


def test_no_case_is_both_clean_and_labelled():
    for case in CASES:
        assert case.is_clean == (not case.labels)


def test_every_label_explains_itself():
    for label in LABELS:
        assert len(label.note) > 20, f"{label.file}:{label.line} has no useful note"


def test_every_case_has_a_title_and_a_body():
    for case in CASES:
        assert case.title.strip()
        assert case.body.strip()


def test_a_case_exercises_a_file_the_diff_logic_will_skip():
    skipped = [
        entry["filename"]
        for case in CASES
        for entry in case.files
        if should_skip(entry["filename"], DEFAULT_SKIP_GLOBS)
    ]

    assert skipped, "no case contains a lockfile, binary, or vendored file to skip"


def test_a_case_exercises_a_deleted_file_with_nothing_to_anchor_to():
    removed = [entry for case in CASES for entry in case.files if entry.get("status") == "removed"]

    assert removed


def test_a_case_carries_more_than_one_defect():
    assert any(len(case.labels) > 1 for case in CASES)


def test_slugs_are_unique_and_numbered():
    slugs = [case.slug for case in CASES]

    assert len(set(slugs)) == len(slugs)
    assert all(slug[:3].isdigit() for slug in slugs)
