from typing import Literal

from pydantic import BaseModel, Field


class PullRequestMetadata(BaseModel):
    number: int
    title: str
    body: str
    author: str
    state: str
    draft: bool
    base_ref: str
    head_ref: str
    head_sha: str
    changed_files: int
    additions: int
    deletions: int
    html_url: str


class ChangedFile(BaseModel):
    filename: str
    status: str
    additions: int
    deletions: int
    patch: str | None = None
    numbered_patch: str | None = None
    truncated: bool = False
    skipped: bool = False
    skip_reason: str | None = None
    addressable_lines: list[int] = Field(default_factory=list)


class DiffPayload(BaseModel):
    total_changed_files: int
    reviewed: int
    skipped: int
    truncated: int
    over_size_cap: bool
    size_cap: int
    files: list[ChangedFile] = Field(default_factory=list)


class FileContents(BaseModel):
    path: str
    ref: str
    size: int
    text: str | None = None
    truncated: bool = False
    reason: str | None = None


class CheckRun(BaseModel):
    name: str
    status: str
    conclusion: str | None = None


class CheckRunSummary(BaseModel):
    ref: str
    total: int
    passed: int
    failed: int
    pending: int
    state: Literal["success", "failure", "pending", "none"]
    runs: list[CheckRun] = Field(default_factory=list)


class ReviewComment(BaseModel):
    id: int
    path: str
    line: int | None = None
    body: str
    author: str
    created_at: str


class InlineComment(BaseModel):
    path: str
    line: int = Field(ge=1)
    body: str
    side: Literal["RIGHT", "LEFT"] = "RIGHT"


class PostedReview(BaseModel):
    id: int
    state: str
    html_url: str
    comment_count: int


class ExistingComments(BaseModel):
    count: int
    comments: list[ReviewComment] = Field(default_factory=list)
