import json
import re

import pytest
from evals.cases import CaseError, anchorable_lines, load_case, load_cases

from agent.models import Category, Severity

PATCH = (
    "\n".join(
        [
            "@@ -12,3 +12,6 @@ def get_user(user_id):",
            "     return row",
            " ",
            " ",
            "+def lookup(name):",
            '+    query = "SELECT 1"',
            "+    return query",
        ]
    )
    + "\n"
)


def write_case(root, slug, *, labels, patch=PATCH, filename="src/api/users.py"):
    directory = root / slug
    directory.mkdir(parents=True)
    (directory / "pr.json").write_text(
        json.dumps(
            {
                "title": "Add a lookup",
                "body": "Adds a lookup helper.",
                "files": [
                    {
                        "filename": filename,
                        "status": "modified",
                        "additions": 3,
                        "deletions": 0,
                        "patch": patch,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (directory / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    return directory


def a_label(**overrides):
    label = {
        "file": "src/api/users.py",
        "line": 16,
        "category": "security",
        "severity": "critical",
        "note": "Query built by concatenation.",
    }
    label.update(overrides)
    return label


def test_a_case_loads_with_its_files_and_labels(tmp_path):
    case = load_case(write_case(tmp_path, "001-example", labels=[a_label()]))

    assert case.slug == "001-example"
    assert case.title == "Add a lookup"
    assert len(case.files) == 1
    assert case.labels[0].category is Category.security
    assert case.labels[0].severity is Severity.critical


def test_a_case_with_no_labels_is_a_clean_case(tmp_path):
    case = load_case(write_case(tmp_path, "009-clean", labels=[]))

    assert case.labels == []
    assert case.is_clean is True


def test_a_case_with_labels_is_not_clean(tmp_path):
    assert load_case(write_case(tmp_path, "001-example", labels=[a_label()])).is_clean is False


def test_a_label_on_a_line_the_diff_never_shows_is_refused(tmp_path):
    directory = write_case(tmp_path, "003-bad-line", labels=[a_label(line=900)])

    with pytest.raises(CaseError, match="003-bad-line"):
        load_case(directory)


def test_a_label_on_a_file_the_diff_does_not_touch_is_refused(tmp_path):
    directory = write_case(tmp_path, "004-bad-file", labels=[a_label(file="src/other.py")])

    with pytest.raises(CaseError, match=re.escape("src/other.py")):
        load_case(directory)


def test_a_label_the_agent_could_never_produce_is_refused(tmp_path):
    directory = write_case(tmp_path, "005-bad-category", labels=[a_label(category="astrology")])

    with pytest.raises(CaseError, match="astrology"):
        load_case(directory)


def test_a_label_with_an_unknown_severity_is_refused(tmp_path):
    directory = write_case(tmp_path, "006-bad-severity", labels=[a_label(severity="urgent")])

    with pytest.raises(CaseError, match="urgent"):
        load_case(directory)


def test_a_case_missing_its_files_is_refused(tmp_path):
    directory = tmp_path / "007-empty"
    directory.mkdir()
    (directory / "pr.json").write_text(json.dumps({"title": "x", "body": "", "files": []}))
    (directory / "labels.json").write_text("[]")

    with pytest.raises(CaseError, match="007-empty"):
        load_case(directory)


def test_a_case_missing_its_labels_file_is_refused(tmp_path):
    directory = write_case(tmp_path, "008-no-labels", labels=[])
    (directory / "labels.json").unlink()

    with pytest.raises(CaseError, match=re.escape("labels.json")):
        load_case(directory)


def test_cases_load_in_slug_order(tmp_path):
    for slug in ("003-c", "001-a", "002-b"):
        write_case(tmp_path, slug, labels=[])

    assert [case.slug for case in load_cases(tmp_path)] == ["001-a", "002-b", "003-c"]


def test_anchorable_lines_come_from_the_patch_itself(tmp_path):
    case = load_case(write_case(tmp_path, "001-example", labels=[a_label()]))

    anchors = anchorable_lines(case.files)

    assert anchors["src/api/users.py"] == {12, 13, 14, 15, 16, 17}


def test_the_committed_dataset_loads():
    cases = load_cases()

    assert cases, "the dataset should not be empty"
    assert all(case.files for case in cases)
