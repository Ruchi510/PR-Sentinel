import re
from collections.abc import Sequence
from fnmatch import fnmatch
from pathlib import PurePosixPath

PATCH_TRUNCATION_MARKER = "... patch truncated by PR Sentinel ..."

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,\d+)? @@")


def should_skip(filename: str, patterns: Sequence[str]) -> str | None:
    """Return the first skip pattern matching this file, or None when it should be reviewed."""
    name = PurePosixPath(filename).name
    for pattern in patterns:
        # fnmatch's star crosses directory separators, which is what these patterns want.
        # Retrying without a leading "**/" lets that form also catch a file at the repo root.
        candidates = (pattern, pattern[3:]) if pattern.startswith("**/") else (pattern,)
        if any(
            fnmatch(filename, candidate) or fnmatch(name, candidate) for candidate in candidates
        ):
            return pattern
    return None


def addressable_lines(patch: str) -> set[int]:
    """New-file line numbers a review comment may anchor to, which GitHub rejects otherwise."""
    lines: set[int] = set()
    cursor = 0
    inside_hunk = False
    for raw in patch.splitlines():
        header = HUNK_HEADER.match(raw)
        if header:
            cursor = int(header.group("start"))
            inside_hunk = True
        elif not inside_hunk or raw.startswith(("\\", "-")):
            continue
        elif raw.startswith(("+", " ")) or raw == "":
            lines.add(cursor)
            cursor += 1
        else:
            inside_hunk = False
    return lines


def truncate_patch(patch: str, limit: int) -> tuple[str, bool]:
    """Cut an oversized patch at a hunk boundary where possible, reporting whether it was cut."""
    if len(patch) <= limit:
        return patch, False
    window = patch[:limit]
    boundary = window.rfind("\n@@ ")
    if boundary <= 0:
        boundary = window.rfind("\n")
    cut = window[:boundary] if boundary > 0 else window
    return f"{cut}\n{PATCH_TRUNCATION_MARKER}", True


def number_patch(patch: str) -> str:
    """Put each line's new-file number beside it, so a reviewer reads the anchor off the line.

    Without this a model has to count hunk offsets itself to work out where a defect sits,
    which it does badly. An eval run showed a correctly identified injection anchored five
    lines away from the code it described.
    """
    numbered = []
    cursor = 0
    inside_hunk = False
    for raw in patch.splitlines():
        header = HUNK_HEADER.match(raw)
        if header:
            cursor = int(header.group("start"))
            inside_hunk = True
            numbered.append(f"{'':>6} {raw}")
        elif not inside_hunk or raw.startswith(("\\", "-")):
            numbered.append(f"{'':>6} {raw}")
        elif raw.startswith(("+", " ")) or raw == "":
            numbered.append(f"{cursor:>6} {raw}")
            cursor += 1
        else:
            inside_hunk = False
            numbered.append(f"{'':>6} {raw}")
    return "\n".join(numbered)
