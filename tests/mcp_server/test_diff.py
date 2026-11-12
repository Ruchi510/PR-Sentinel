import pytest

from config import DEFAULT_SKIP_GLOBS
from mcp_server.diff import (
    PATCH_TRUNCATION_MARKER,
    addressable_lines,
    number_patch,
    should_skip,
    truncate_patch,
)


def patch(*lines: str) -> str:
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("uv.lock", "*.lock"),
        ("frontend/pnpm-lock.yaml", "pnpm-lock.yaml"),
        ("services/api/poetry.lock", "*.lock"),
        ("vendor/github.com/pkg/errors.go", "vendor/**"),
        ("node_modules/left-pad/index.js", "node_modules/**"),
        ("web/static/app.min.js", "**/*.min.js"),
        ("app.min.js", "**/*.min.js"),
        ("docs/architecture.png", "*.png"),
        ("api/schema_pb2.py", "**/*_pb2.py"),
    ],
)
def test_generated_and_vendored_files_are_skipped(filename, expected):
    assert should_skip(filename, DEFAULT_SKIP_GLOBS) == expected


@pytest.mark.parametrize(
    "filename",
    ["src/app.py", "tests/test_app.py", "README.md", "src/locks/manager.py", "web/app.js"],
)
def test_ordinary_source_files_are_reviewed(filename):
    assert should_skip(filename, DEFAULT_SKIP_GLOBS) is None


def test_the_matching_pattern_is_returned_so_the_caller_can_explain_itself():
    assert should_skip("build/out.js", ["*.py", "build/**", "*.js"]) == "build/**"


def test_an_empty_pattern_list_skips_nothing():
    assert should_skip("uv.lock", []) is None


def test_addressable_lines_covers_additions_and_context():
    text = patch(
        "@@ -1,4 +1,5 @@",
        " def foo():",
        "-    return 1",
        "+    return 2",
        "+    # extra",
        " ",
        " def bar():",
    )

    assert addressable_lines(text) == {1, 2, 3, 4, 5}


def test_addressable_lines_tracks_each_hunk_separately():
    text = patch(
        "@@ -1,2 +1,3 @@",
        " a",
        "+b",
        " c",
        "@@ -10,2 +11,2 @@",
        "-old",
        "+new",
    )

    assert addressable_lines(text) == {1, 2, 3, 11}


def test_addressable_lines_handles_a_brand_new_file():
    text = patch("@@ -0,0 +1,3 @@", "+one", "+two", "+three")

    assert addressable_lines(text) == {1, 2, 3}


def test_a_pure_deletion_offers_nothing_to_comment_on():
    text = patch("@@ -1,3 +0,0 @@", "-one", "-two", "-three")

    assert addressable_lines(text) == set()


def test_addressable_lines_accepts_a_hunk_header_without_counts():
    text = patch("@@ -1 +1 @@", "-a", "+b")

    assert addressable_lines(text) == {1}


def test_the_no_newline_marker_does_not_consume_a_line():
    text = patch("@@ -1,1 +1,1 @@", "-a", "+b", "\\ No newline at end of file")

    assert addressable_lines(text) == {1}


@pytest.mark.parametrize("text", ["", "not a patch at all", "@@ garbage @@\n+a\n"])
def test_unparseable_patches_yield_nothing_rather_than_raising(text):
    assert addressable_lines(text) == set()


def test_a_short_patch_is_left_alone():
    text = patch("@@ -1,1 +1,1 @@", "-a", "+b")

    assert truncate_patch(text, 10_000) == (text, False)


def test_an_oversized_patch_is_cut_and_flagged():
    text = patch("@@ -1,200 +1,200 @@", *[f"+line {index}" for index in range(200)])

    cut, truncated = truncate_patch(text, 200)

    assert truncated is True
    assert cut.endswith(PATCH_TRUNCATION_MARKER)
    assert len(cut) < len(text)


def test_truncation_prefers_a_hunk_boundary():
    first = ["@@ -1,2 +1,2 @@", "-a", "+b"]
    second = ["@@ -50,2 +50,2 @@", *[f"+padding {index}" for index in range(40)]]
    text = patch(*first, *second)

    cut, truncated = truncate_patch(text, len("\n".join(first)) + 30)

    assert truncated is True
    assert "@@ -50,2 +50,2 @@" not in cut
    assert "+b" in cut


def test_truncation_never_leaves_a_line_addressable_that_was_cut_away():
    text = patch("@@ -1,60 +1,60 @@", *[f"+line {index}" for index in range(60)])

    cut, _ = truncate_patch(text, 120)

    assert addressable_lines(cut) < addressable_lines(text)


def test_numbering_puts_the_new_file_line_beside_each_line():
    text = patch("@@ -12,2 +12,3 @@", " kept", "+added", " tail")

    numbered = number_patch(text)

    assert "    12  kept" in numbered
    assert "    13 +added" in numbered
    assert "    14  tail" in numbered


def test_a_removed_line_gets_no_number_because_it_has_none():
    text = patch("@@ -12,2 +12,1 @@", "-gone", " kept")

    lines = number_patch(text).splitlines()

    assert lines[1].strip() == "-gone"
    assert lines[1].startswith(" " * 6)
    assert "    12  kept" in lines[2]


def test_the_hunk_header_is_kept_but_not_numbered():
    numbered = number_patch(patch("@@ -12,1 +12,1 @@", " kept"))

    assert numbered.splitlines()[0].strip().startswith("@@")


def test_numbering_agrees_with_the_lines_a_comment_may_use():
    text = patch("@@ -12,2 +12,4 @@", " a", "+b", "+c", " d")

    numbered_lines = {
        int(line[:6]) for line in number_patch(text).splitlines() if line[:6].strip().isdigit()
    }

    assert numbered_lines == addressable_lines(text)


def test_numbering_survives_a_patch_it_cannot_parse():
    assert number_patch("not a patch") == "       not a patch"
