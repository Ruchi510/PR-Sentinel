import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.models import Category, Severity
from mcp_server.diff import addressable_lines

DATASET = Path(__file__).parent / "dataset"


class CaseError(ValueError):
    """Raised when a case on disk does not describe something the agent could be scored against."""


@dataclass(frozen=True)
class Label:
    file: str
    line: int
    category: Category
    severity: Severity
    note: str = ""


@dataclass(frozen=True)
class Case:
    slug: str
    title: str
    body: str
    files: list[dict[str, Any]]
    labels: list[Label]

    @property
    def is_clean(self) -> bool:
        """A case with nothing planted, which only ever contributes to precision."""
        return not self.labels


def anchorable_lines(files: Sequence[dict[str, Any]]) -> dict[str, set[int]]:
    """The lines a comment could attach to, computed the same way the agent computes them."""
    return {entry["filename"]: addressable_lines(entry.get("patch") or "") for entry in files}


def load_case(directory: Path) -> Case:
    slug = directory.name
    pull = _read(directory / "pr.json", slug)
    labels = _read(directory / "labels.json", slug)

    files = pull.get("files") or []
    if not files:
        raise CaseError(f"{slug}: pr.json lists no changed files.")

    anchors = anchorable_lines(files)
    return Case(
        slug=slug,
        title=pull.get("title", ""),
        body=pull.get("body", ""),
        files=files,
        labels=[_label(entry, slug, anchors) for entry in labels],
    )


def load_cases(root: Path = DATASET) -> list[Case]:
    return [load_case(entry) for entry in sorted(root.iterdir()) if entry.is_dir()]


def _read(path: Path, slug: str) -> Any:
    if not path.exists():
        raise CaseError(f"{slug}: {path.name} is missing.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise CaseError(f"{slug}: {path.name} is not valid JSON. {error}") from error


def _label(entry: dict[str, Any], slug: str, anchors: dict[str, set[int]]) -> Label:
    category, severity = _enums(entry, slug)
    file, line = entry.get("file", ""), entry.get("line")

    if file not in anchors:
        raise CaseError(f"{slug}: label points at {file}, which this diff does not change.")
    # A label the agent could never anchor to would cost recall for a reason that has
    # nothing to do with the agent, so it is a broken case rather than a missed finding.
    if line not in anchors[file]:
        raise CaseError(
            f"{slug}: label on {file}:{line} is not a line this diff exposes. "
            f"Anchorable lines are {sorted(anchors[file])}."
        )
    return Label(
        file=file, line=int(line), category=category, severity=severity, note=entry.get("note", "")
    )


def _enums(entry: dict[str, Any], slug: str) -> tuple[Category, Severity]:
    try:
        category = Category(entry.get("category"))
    except ValueError as error:
        raise CaseError(
            f"{slug}: category {entry.get('category')!r} is not one the agent produces."
        ) from error
    try:
        severity = Severity(entry.get("severity"))
    except ValueError as error:
        raise CaseError(
            f"{slug}: severity {entry.get('severity')!r} is not one the agent produces."
        ) from error
    return category, severity
