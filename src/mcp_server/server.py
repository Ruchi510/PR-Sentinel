from collections.abc import Sequence

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from approval import ApprovalTokenError, verify_approval_token
from config import Settings, get_settings
from mcp_server.github_client import GitHubClient
from mcp_server.models import (
    CheckRunSummary,
    DiffPayload,
    ExistingComments,
    FileContents,
    InlineComment,
    PostedReview,
    PullRequestMetadata,
)

EXPECTED_TOOLS = (
    "get_pr_metadata",
    "get_pr_diff",
    "get_file_contents",
    "get_ci_status",
    "get_existing_review_comments",
    "post_review",
)

ALLOWED_REVIEW_EVENTS = ("COMMENT", "REQUEST_CHANGES")

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
WRITES = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
)

INSTRUCTIONS = """
GitHub access for PR Sentinel. Read a pull request, its diff, its files, and its checks,
then submit one review through post_review. Posting is gated on a human approval that
happens outside this server, so treat every review as a draft until that gate passes.
""".strip()


class PostingRefusedError(Exception):
    """Raised when a safety gate stops a review from reaching GitHub."""


def build_server(
    *, client: GitHubClient | None = None, settings: Settings | None = None
) -> FastMCP:
    """Wire the six GitHub tools onto one FastMCP server sharing a single GitHub client."""
    settings = settings or get_settings()
    github = client or GitHubClient(settings)
    server = FastMCP("pr-sentinel", instructions=INSTRUCTIONS)

    @server.tool(annotations=READ_ONLY)
    async def get_pr_metadata(owner: str, repo: str, pr_number: int) -> PullRequestMetadata:
        """Fetch the title, description, author, branches, and change counts for one pull request.

        Call this first to learn what the pull request claims to do before reading its diff.
        The returned head_sha is the ref to pass to get_ci_status and get_file_contents.
        """
        return await github.get_pull_request(owner, repo, pr_number)

    @server.tool(annotations=READ_ONLY)
    async def get_pr_diff(owner: str, repo: str, pr_number: int) -> DiffPayload:
        """Fetch the changed files and their patches for one pull request.

        Lockfiles, vendored code, generated code, and binaries are excluded, and every excluded
        file reports the glob that excluded it in skip_reason. Oversized patches are cut and
        marked truncated, so a patch you receive may not be the whole change for that file.

        Each reviewable file carries addressable_lines: the exact new-file line numbers a review
        comment may anchor to. Anchoring anywhere else is refused before posting, so cite only
        lines from that list. When over_size_cap is true the pull request is too large to review
        and no files are returned, which means you should decline rather than review a fraction.

        A file with status "removed" has a patch you can read but an empty addressable_lines,
        because a deleted file has no lines left to comment on. Say what you think about a
        deletion in the review body rather than trying to anchor a comment to it.
        """
        return await github.list_changed_files(owner, repo, pr_number)

    @server.tool(annotations=READ_ONLY)
    async def get_file_contents(owner: str, repo: str, path: str, ref: str) -> FileContents:
        """Read one whole file at a given ref, for context the diff alone does not provide.

        Pass the head_sha from get_pr_metadata as ref to see the file as the pull request leaves
        it. A file above the inline size limit comes back with text set to null and a reason,
        rather than a silently shortened body.

        Reading a file does not make its lines commentable. Only the lines that get_pr_diff
        reported in addressable_lines may carry a review comment.
        """
        return await github.get_file_contents(owner, repo, path, ref)

    @server.tool(annotations=READ_ONLY)
    async def get_ci_status(owner: str, repo: str, ref: str) -> CheckRunSummary:
        """Summarise the check runs for a commit as passed, failed, and pending counts.

        Pass the head_sha from get_pr_metadata. state is failure when any check failed, pending
        when any check is still running, success when every check completed cleanly, and none
        when the commit has no checks at all. Use it to avoid repeating a problem CI already
        reports on its own.
        """
        return await github.get_check_runs(owner, repo, ref)

    @server.tool(annotations=READ_ONLY)
    async def get_existing_review_comments(
        owner: str, repo: str, pr_number: int
    ) -> ExistingComments:
        """List review comments already on the pull request so a re-review does not repeat them.

        Call this before drafting comments, especially when the pull request has been updated
        since an earlier review. Compare by file, line, and substance rather than exact wording,
        because an earlier comment may make the same point in different words.
        """
        comments = await github.list_review_comments(owner, repo, pr_number)
        return ExistingComments(count=len(comments), comments=comments)

    @server.tool(annotations=WRITES)
    async def post_review(
        owner: str,
        repo: str,
        pr_number: int,
        body: str,
        event: str,
        inline_comments: list[InlineComment],
        approval_token: str,
    ) -> PostedReview:
        """Submit a drafted review to GitHub. Refused unless a human has already approved it.

        Four gates must all pass, and any failure raises without creating a review:

        1. ALLOW_POSTING must be true in the environment.
        2. approval_token must be a token issued by the human approval flow for this exact
           owner, repo, and pull request. A token for another pull request is refused.
        3. event must be COMMENT or REQUEST_CHANGES. PR Sentinel never approves or merges.
        4. Every inline comment must anchor to a line that get_pr_diff listed in
           addressable_lines for that file.

        Each inline comment takes path, line, and body, where line is a new-file line number.
        Returns the created review's id, state, and URL.
        """
        if not settings.allow_posting:
            raise PostingRefusedError(
                "Posting is disabled. ALLOW_POSTING must be true before a review can reach GitHub."
            )
        try:
            verify_approval_token(approval_token, owner, repo, pr_number, settings=settings)
        except ApprovalTokenError as error:
            raise PostingRefusedError(
                f"No valid human approval for this review: {error}"
            ) from error
        if event not in ALLOWED_REVIEW_EVENTS:
            raise PostingRefusedError(
                f"PR Sentinel never approves or merges pull requests. "
                f"event must be one of {list(ALLOWED_REVIEW_EVENTS)}, not {event!r}."
            )
        await _refuse_unanchored_comments(github, owner, repo, pr_number, inline_comments)
        return await github.create_review(
            owner, repo, pr_number, body=body, event=event, comments=inline_comments
        )

    return server


async def _refuse_unanchored_comments(
    github: GitHubClient,
    owner: str,
    repo: str,
    pr_number: int,
    comments: Sequence[InlineComment],
) -> None:
    if not comments:
        return
    diff = await github.list_changed_files(owner, repo, pr_number)
    anchors = {
        entry.filename: set(entry.addressable_lines) for entry in diff.files if not entry.skipped
    }
    for comment in comments:
        if comment.line not in anchors.get(comment.path, set()):
            raise PostingRefusedError(
                f"Comment on {comment.path}:{comment.line} does not sit on a line in this "
                f"pull request's diff, and GitHub would reject the whole review."
            )


def main() -> None:
    build_server().run(transport="stdio")


if __name__ == "__main__":
    main()
