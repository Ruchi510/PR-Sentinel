import asyncio
import base64
import random
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from types import TracebackType
from typing import Any, Literal, Protocol, Self

import httpx
import jwt

from config import ConfigError, Settings
from mcp_server.diff import addressable_lines, number_patch, should_skip, truncate_patch
from mcp_server.models import (
    ChangedFile,
    CheckRun,
    CheckRunSummary,
    DiffPayload,
    FileContents,
    InlineComment,
    PostedReview,
    PullRequestMetadata,
    ReviewComment,
)

API_VERSION = "2022-11-28"
MAX_FILE_CONTENT_BYTES = 200_000
FAILING_CONCLUSIONS = frozenset(
    {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
)
JWT_LIFETIME_SECONDS = 540
JWT_BACKDATE_SECONDS = 60
TOKEN_REFRESH_MARGIN_SECONDS = 60
MAX_ATTEMPTS = 4
MAX_RETRY_WAIT_SECONDS = 60.0
MAX_PAGES = 20
REQUEST_TIMEOUT_SECONDS = 30.0

NEXT_LINK = re.compile(r'<(?P<url>[^>]+)>\s*;\s*rel="next"')


class GitHubError(Exception):
    """Base class for failures raised while talking to the GitHub API."""


class GitHubNotFoundError(GitHubError):
    """The resource does not exist, or the configured credentials cannot see it."""


class GitHubRateLimitedError(GitHubError):
    """GitHub kept rate limiting the request until the retry budget ran out."""


class GitHubAPIError(GitHubError):
    def __init__(
        self, status_code: int, message: str, documentation_url: str | None = None
    ) -> None:
        super().__init__(f"GitHub returned {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        self.documentation_url = documentation_url


class TokenProvider(Protocol):
    async def token(self) -> str: ...


class PatTokenProvider:
    def __init__(self, token: str) -> None:
        self._token = token

    async def token(self) -> str:
        return self._token


class AppTokenProvider:
    """Exchanges an app JWT for an installation token, cached until just before it expires."""

    def __init__(
        self,
        *,
        app_id: str,
        private_key: str,
        installation_id: str,
        api_url: str,
    ) -> None:
        self._app_id = app_id
        self._private_key = private_key
        self._installation_id = installation_id
        self._api_url = api_url.rstrip("/")
        self._token: str | None = None
        self._expires_at = 0.0

    async def token(self) -> str:
        if self._token and time.time() < self._expires_at - TOKEN_REFRESH_MARGIN_SECONDS:
            return self._token
        self._token, self._expires_at = await self._exchange()
        return self._token

    def _signed_assertion(self) -> str:
        now = int(time.time())
        return jwt.encode(
            {
                "iat": now - JWT_BACKDATE_SECONDS,
                "exp": now + JWT_LIFETIME_SECONDS,
                "iss": self._app_id,
            },
            self._private_key,
            algorithm="RS256",
        )

    async def _exchange(self) -> tuple[str, float]:
        url = f"{self._api_url}/app/installations/{self._installation_id}/access_tokens"
        headers = {
            "Authorization": f"Bearer {self._signed_assertion()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }
        async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS) as client:
            response = await client.post(url, headers=headers)

        if response.is_error:
            raise GitHubError(
                f"Installation token exchange failed with {response.status_code}: "
                f"{_error_message(response)}"
            )
        payload = response.json()
        return payload["token"], _expiry_timestamp(payload.get("expires_at"))


class GitHubClient:
    """GitHub REST access with retry, rate-limit, and pagination handling."""

    def __init__(
        self,
        settings: Settings,
        token_provider: TokenProvider | None = None,
        *,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._tokens = token_provider or build_token_provider(settings)
        self._client = client or httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)
        self._owns_client = client is None
        self._sleep = sleep

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = path if path.startswith("http") else f"{self._base_url}{path}"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            response = await self._client.request(
                method, url, headers=await self._headers(), **kwargs
            )
            if response.status_code == 404:
                raise GitHubNotFoundError(f"Not found: {method} {url}")
            if _is_rate_limited(response):
                if attempt == MAX_ATTEMPTS:
                    raise GitHubRateLimitedError(
                        f"Rate limited by GitHub after {MAX_ATTEMPTS} attempts: {method} {url}"
                    )
                await self._sleep(_rate_limit_delay(response))
                continue
            if response.status_code >= 500:
                if attempt == MAX_ATTEMPTS:
                    raise GitHubAPIError(response.status_code, _error_message(response))
                await self._sleep(_backoff(attempt))
                continue
            if response.is_error:
                raise GitHubAPIError(
                    response.status_code, _error_message(response), _documentation_url(response)
                )
            return response
        raise GitHubError(f"Exhausted retries for {method} {url}.")

    async def paginate(self, path: str, **kwargs: Any) -> list[dict[str, Any]]:
        params = dict(kwargs.pop("params", None) or {})
        params.setdefault("per_page", 100)
        url = path
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            response = await self.request("GET", url, params=params, **kwargs)
            payload = response.json()
            items.extend(payload if isinstance(payload, list) else [payload])
            following = _next_link(response.headers.get("link", ""))
            if not following:
                break
            url, params = following, {}
        return items

    async def get_pull_request(self, owner: str, repo: str, pr_number: int) -> PullRequestMetadata:
        payload = (await self.request("GET", f"/repos/{owner}/{repo}/pulls/{pr_number}")).json()
        head = payload.get("head") or {}
        return PullRequestMetadata(
            number=payload["number"],
            title=payload.get("title") or "",
            body=payload.get("body") or "",
            author=(payload.get("user") or {}).get("login", ""),
            state=payload.get("state", ""),
            draft=bool(payload.get("draft", False)),
            base_ref=(payload.get("base") or {}).get("ref", ""),
            head_ref=head.get("ref", ""),
            head_sha=head.get("sha", ""),
            changed_files=payload.get("changed_files", 0),
            additions=payload.get("additions", 0),
            deletions=payload.get("deletions", 0),
            html_url=payload.get("html_url", ""),
        )

    async def list_changed_files(self, owner: str, repo: str, pr_number: int) -> DiffPayload:
        pull = await self.get_pull_request(owner, repo, pr_number)
        cap = self._settings.max_changed_files
        if pull.changed_files > cap:
            return DiffPayload(
                total_changed_files=pull.changed_files,
                reviewed=0,
                skipped=0,
                truncated=0,
                over_size_cap=True,
                size_cap=cap,
            )

        raw = await self.paginate(f"/repos/{owner}/{repo}/pulls/{pr_number}/files")
        budget = self._settings.max_files_per_review
        files: list[ChangedFile] = []
        for entry in raw:
            described = self._describe_file(entry, has_budget=budget > 0)
            if not described.skipped:
                budget -= 1
            files.append(described)

        return DiffPayload(
            total_changed_files=pull.changed_files,
            reviewed=sum(1 for entry in files if not entry.skipped),
            skipped=sum(1 for entry in files if entry.skipped),
            truncated=sum(1 for entry in files if entry.truncated),
            over_size_cap=False,
            size_cap=cap,
            files=files,
        )

    async def get_file_contents(self, owner: str, repo: str, path: str, ref: str) -> FileContents:
        response = await self.request(
            "GET", f"/repos/{owner}/{repo}/contents/{path}", params={"ref": ref}
        )
        payload = response.json()
        size = int(payload.get("size", 0))
        encoding = payload.get("encoding")

        if size > MAX_FILE_CONTENT_BYTES:
            reason = f"File is {size} bytes, above the {MAX_FILE_CONTENT_BYTES} byte inline limit."
        elif encoding != "base64":
            reason = f"GitHub returned encoding {encoding!r}, which cannot be inlined."
        else:
            reason = None

        if reason:
            return FileContents(path=path, ref=ref, size=size, truncated=True, reason=reason)
        decoded = base64.b64decode(payload.get("content", ""))
        return FileContents(
            path=path, ref=ref, size=size, text=decoded.decode("utf-8", errors="replace")
        )

    async def get_check_runs(self, owner: str, repo: str, ref: str) -> CheckRunSummary:
        response = await self.request("GET", f"/repos/{owner}/{repo}/commits/{ref}/check-runs")
        payload = response.json()
        runs = [
            CheckRun(
                name=entry.get("name", ""),
                status=entry.get("status", ""),
                conclusion=entry.get("conclusion"),
            )
            for entry in payload.get("check_runs", [])
        ]
        pending = sum(1 for run in runs if run.status != "completed")
        failed = sum(1 for run in runs if run.conclusion in FAILING_CONCLUSIONS)
        return CheckRunSummary(
            ref=ref,
            total=payload.get("total_count", len(runs)),
            passed=len(runs) - pending - failed,
            failed=failed,
            pending=pending,
            state=_check_state(runs, failed=failed, pending=pending),
            runs=runs,
        )

    async def list_review_comments(
        self, owner: str, repo: str, pr_number: int
    ) -> list[ReviewComment]:
        raw = await self.paginate(f"/repos/{owner}/{repo}/pulls/{pr_number}/comments")
        return [
            ReviewComment(
                id=entry["id"],
                path=entry.get("path", ""),
                line=entry.get("line"),
                body=entry.get("body", ""),
                author=(entry.get("user") or {}).get("login", ""),
                created_at=entry.get("created_at", ""),
            )
            for entry in raw
        ]

    async def create_review(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        *,
        body: str,
        event: str,
        comments: Sequence[InlineComment],
    ) -> PostedReview:
        response = await self.request(
            "POST",
            f"/repos/{owner}/{repo}/pulls/{pr_number}/reviews",
            json={
                "body": body,
                "event": event,
                "comments": [comment.model_dump() for comment in comments],
            },
        )
        payload = response.json()
        return PostedReview(
            id=payload.get("id", 0),
            state=payload.get("state", ""),
            html_url=payload.get("html_url", ""),
            comment_count=len(comments),
        )

    def _describe_file(self, entry: dict[str, Any], *, has_budget: bool) -> ChangedFile:
        filename = entry["filename"]
        common = {
            "filename": filename,
            "status": entry.get("status", "modified"),
            "additions": entry.get("additions", 0),
            "deletions": entry.get("deletions", 0),
        }
        matched = should_skip(filename, self._settings.skip_globs)
        if matched:
            return ChangedFile(**common, skipped=True, skip_reason=matched)
        patch = entry.get("patch")
        if not patch:
            return ChangedFile(
                **common, skipped=True, skip_reason="no patch returned (binary or too large)"
            )
        if not has_budget:
            return ChangedFile(
                **common, skipped=True, skip_reason="file cap reached for this review"
            )
        text, truncated = truncate_patch(patch, self._settings.max_patch_bytes_per_file)
        return ChangedFile(
            **common,
            patch=text,
            numbered_patch=number_patch(text),
            truncated=truncated,
            addressable_lines=sorted(addressable_lines(text)),
        )

    @property
    def _base_url(self) -> str:
        return self._settings.github_api_url.rstrip("/")

    async def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {await self._tokens.token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }


def build_token_provider(settings: Settings) -> TokenProvider:
    """Pick the auth mode the environment is configured for, raising when neither is usable."""
    if settings.github_auth_mode == "pat":
        return PatTokenProvider(settings.github_token or "")
    return AppTokenProvider(
        app_id=str(settings.github_app_id),
        private_key=_private_key(settings),
        installation_id=str(settings.github_app_installation_id),
        api_url=settings.github_api_url,
    )


def _private_key(settings: Settings) -> str:
    if settings.github_app_private_key:
        # A PEM pasted into an env var usually arrives with its newlines escaped.
        return settings.github_app_private_key.replace("\\n", "\n")
    if settings.github_app_private_key_path:
        return settings.github_app_private_key_path.read_text(encoding="utf-8")
    raise ConfigError(
        "GitHub App auth needs GITHUB_APP_PRIVATE_KEY or GITHUB_APP_PRIVATE_KEY_PATH."
    )


def _expiry_timestamp(value: str | None) -> float:
    if not value:
        return time.time() + 3600
    return datetime.fromisoformat(value).timestamp()


def _next_link(header: str) -> str | None:
    match = NEXT_LINK.search(header)
    return match.group("url") if match else None


def _is_rate_limited(response: httpx.Response) -> bool:
    if response.status_code == 429:
        return True
    return response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"


def _rate_limit_delay(response: httpx.Response) -> float:
    for header, transform in (
        ("retry-after", float),
        ("x-ratelimit-reset", lambda value: float(value) - time.time()),
    ):
        raw = response.headers.get(header)
        if raw:
            try:
                return _clamp(transform(raw))
            except ValueError:
                continue
    return _clamp(1.0)


def _backoff(attempt: int) -> float:
    return _clamp(2.0 ** (attempt - 1) + random.uniform(0.0, 0.5))


def _clamp(delay: float) -> float:
    return max(0.0, min(delay, MAX_RETRY_WAIT_SECONDS))


def _payload(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error_message(response: httpx.Response) -> str:
    return str(_payload(response).get("message") or response.text or response.reason_phrase)


def _documentation_url(response: httpx.Response) -> str | None:
    url = _payload(response).get("documentation_url")
    return str(url) if url else None


def _check_state(
    runs: Sequence[CheckRun], *, failed: int, pending: int
) -> Literal["success", "failure", "pending", "none"]:
    if failed:
        return "failure"
    if pending:
        return "pending"
    return "success" if runs else "none"
