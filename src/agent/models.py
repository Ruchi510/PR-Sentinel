from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class Severity(StrEnum):
    critical = "critical"
    major = "major"
    minor = "minor"
    nit = "nit"


class Category(StrEnum):
    security = "security"
    logic = "logic"
    tests = "tests"


_SEVERITY_ORDER = {
    Severity.critical: 0,
    Severity.major: 1,
    Severity.minor: 2,
    Severity.nit: 3,
}

BLOCKING_SEVERITIES = frozenset({Severity.critical, Severity.major})


def severity_rank(severity: Severity) -> int:
    """Sort key placing the most severe first."""
    return _SEVERITY_ORDER[severity]


class Finding(BaseModel):
    file: str
    line: int = Field(ge=1)
    severity: Severity
    category: Category
    description: str
    suggested_fix: str = ""
    confidence: float = Field(ge=0.0, le=1.0)


class FindingList(BaseModel):
    findings: list[Finding] = Field(default_factory=list)


class FileAssignment(BaseModel):
    file: str
    reviewers: list[Category] = Field(default_factory=list)
    reason: str = ""


class SkippedFile(BaseModel):
    file: str
    reason: str


class ReviewPlan(BaseModel):
    assignments: list[FileAssignment] = Field(default_factory=list)
    skipped: list[SkippedFile] = Field(default_factory=list)
    notes: str = ""
    declined: bool = False

    def files_for(self, category: Category) -> list[str]:
        return [entry.file for entry in self.assignments if category in entry.reviewers]


class DraftComment(BaseModel):
    path: str
    line: int = Field(ge=1)
    body: str


class DraftReview(BaseModel):
    body: str
    event: Literal["COMMENT", "REQUEST_CHANGES"] = "COMMENT"
    comments: list[DraftComment] = Field(default_factory=list)
    severity_counts: dict[str, int] = Field(default_factory=dict)
    dropped: dict[str, int] = Field(default_factory=dict)


class Summary(BaseModel):
    """What the aggregator asks the model for, which is prose and nothing else."""

    paragraph: str
