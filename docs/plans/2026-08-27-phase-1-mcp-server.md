# PR Sentinel, Phase 1: GitHub client and MCP server

**Goal:** A working MCP server exposing six GitHub tools over stdio, backed by a typed GitHub client that handles both auth modes, rate limits, oversized diffs, and a hard posting gate.

**Architecture:** `github_client.py` owns auth and REST and knows nothing about MCP. `server.py` owns tool definitions and knows nothing about HTTP. A stdlib-only `approval.py` holds the signed-token contract that the posting gate checks and that Phase 3 will issue against.

**Spec:** the build prompt, sections 4.1, 4.6, 5, 6.

## Library reality check, done before planning

Introspected the actual packages rather than trusting memory:

- The MCP SDK is now 2.1.1, where `FastMCP` was renamed to `MCPServer` and moved to `mcp.server.mcpserver`. Importing `mcp.server.fastmcp` on 2.x raises with a migration message.
- `langchain-mcp-adapters` 0.3.2 declares `mcp<2.0.0,>=1.24.0`. The agent in Phase 2 consumes the server through that adapter, so the whole project has to stay on mcp 1.x.
- Therefore Phase 1 pins `mcp>=1.24,<2` and uses `FastMCP`, which matches the spec's wording. This is a constraint imposed by the adapter, not a preference. Logged as ADR-0005 with a note to revisit when the adapter supports 2.x.
- Good news for that future migration: `FastMCP.tool()` on 1.29.1 already has the same signature as `MCPServer.tool()` on 2.1.1, including `annotations` and `structured_output`. A migration is close to an import and class rename.
- Full future dependency set co-resolves cleanly: mcp 1.29.1, langgraph 1.2.11, langgraph-checkpoint-sqlite 3.1.1, langchain-anthropic 1.6.1, langchain-core 1.6.0, langchain-mcp-adapters 0.3.2, fastapi 0.141.1, httpx 0.28.1, pyjwt 2.13.0, cryptography 50.0.1.

## Dependencies added this phase

Runtime: `mcp>=1.24,<2`, `httpx>=0.28`, `pyjwt[crypto]>=2.9`.
Dev: `respx>=0.21`.

`pyjwt[crypto]` is the one not named in the spec. GitHub App auth requires an RS256-signed JWT to obtain an installation token, so implementing section 4.1's App mode needs a JWT library and an RSA backend. The alternative, pulling in a full GitHub SDK, is heavier and would hide the auth logic the spec asks to be written and tested.

## New settings

`approval_token_secret` and `approval_token_ttl_seconds` (default 3600). The `.env.example` sync test from Phase 0 will fail until both are documented, which is the intended forcing function.

---

### Task 1: signed approval tokens

**Files:** create `src/approval.py`, `tests/test_approval.py`. Modify `src/config.py`, `.env.example`.

The posting gate needs to verify a token that Phase 3 issues. Putting the token contract in a stdlib-only top-level module lets both `mcp_server` and `webhook` import it without the MCP server process pulling in FastAPI, and without a package cycle. This is a small deviation from the spec's file list, logged as ADR-0006.

**Interfaces:**

```python
def issue_approval_token(run_id: str, owner: str, repo: str, pr_number: int) -> str
def verify_approval_token(token: str, owner: str, repo: str, pr_number: int) -> str  # returns run_id
class ApprovalTokenError(Exception)
```

Payload is `run_id|owner|repo|pr_number|expires_at`, base64url encoded, with an HMAC-SHA256 tag over the payload keyed by `approval_token_secret`. Verification uses `hmac.compare_digest`, checks expiry, and checks that the PR coordinates in the token match the call. A token for one PR cannot post to another.

- [ ] Write failing tests: round trip returns the run id; a tampered payload raises; an altered signature raises; an expired token raises; a token minted for a different repo or pr number raises; a missing secret raises `ConfigError`.
- [ ] Run them, expect ImportError.
- [ ] Implement.
- [ ] Run them, expect pass. Commit.

### Task 2: authentication, both modes

**Files:** create `src/mcp_server/github_client.py` (auth portion), `tests/mcp_server/test_auth.py`.

**Interfaces:**

```python
class TokenProvider(Protocol):
    async def token(self) -> str

class PatTokenProvider:      # returns settings.github_token unchanged
class AppTokenProvider:      # mints JWT, exchanges for installation token, caches it

def build_token_provider(settings: Settings) -> TokenProvider   # dispatches on settings.github_auth_mode
```

`AppTokenProvider` mints an RS256 JWT with `iat` backdated 60 seconds for clock skew, `exp` at 9 minutes, `iss` set to the app id, then calls `POST {api_url}/app/installations/{installation_id}/access_tokens`. It caches the returned token until `expires_at` minus a 60 second margin. The private key comes from `github_app_private_key` inline or `github_app_private_key_path`, whichever is set.

- [ ] Write failing tests, with respx mocking the token exchange and a test RSA key generated in a fixture: PAT mode returns the token and never calls the network; App mode mints a JWT whose claims decode correctly; App mode exchanges once and reuses the cached token on a second call; App mode refreshes after the cached token expires; a PEM path is read from disk; `build_token_provider` picks the right class; no credentials raises `ConfigError`.
- [ ] Run, expect failure. Implement. Run, expect pass. Commit.

### Task 3: HTTP layer, retries and rate limits

**Files:** modify `src/mcp_server/github_client.py`, create `tests/mcp_server/test_http.py`.

**Interfaces:**

```python
class GitHubError(Exception)
class GitHubNotFound(GitHubError)
class GitHubRateLimited(GitHubError)
class GitHubAPIError(GitHubError)          # carries status, message, documentation_url

class GitHubClient:
    def __init__(self, settings: Settings, token_provider: TokenProvider, client: httpx.AsyncClient | None = None)
    async def request(self, method: str, path: str, **kwargs) -> httpx.Response
    async def paginate(self, path: str, **kwargs) -> list[dict]
    async def aclose(self) -> None
```

Retry policy: on 429 or on 403 carrying `x-ratelimit-remaining: 0`, wait for `Retry-After` when present, otherwise until `x-ratelimit-reset`, capped, then retry. On 5xx, exponential backoff with jitter. Maximum attempts is bounded and a final failure raises `GitHubRateLimited` or `GitHubAPIError` with the status and the API's message. 404 raises `GitHubNotFound` immediately without retrying. Sleeping goes through an injectable async sleep so tests do not actually wait.

`paginate` follows `Link: rel="next"` until exhausted, with a page cap.

- [ ] Write failing tests: sends the `Authorization: Bearer` header and the `X-GitHub-Api-Version` header; 404 raises `GitHubNotFound` with no retry; 429 with `Retry-After: 2` sleeps 2 then succeeds; 403 with remaining 0 waits for reset then succeeds; 500 retries then succeeds; persistent 500 raises after the attempt cap; the attempt cap is honored exactly; `paginate` follows two Link pages and concatenates; a page cap stops a runaway.
- [ ] Run, expect failure. Implement. Run, expect pass. Commit.

### Task 4: diff handling, pure logic

**Files:** create `src/mcp_server/diff.py`, `tests/mcp_server/test_diff.py`.

Kept separate from the client because it is pure and heavily tested, and Phase 2's reviewers need `addressable_lines` to know where they may anchor a comment.

**Interfaces:**

```python
def should_skip(filename: str, patterns: Sequence[str]) -> str | None   # returns the matching pattern
def truncate_patch(patch: str, limit: int) -> tuple[str, bool]          # cuts at a hunk boundary when it can
def addressable_lines(patch: str) -> set[int]                            # new-file line numbers commentable on the RIGHT side
```

`should_skip` uses `fnmatch`, whose `*` also matches `/`. That is the behavior these patterns want, since `*.lock` should match a lockfile at any depth. Documented in a one-line comment.

`addressable_lines` parses `@@ -a,b +c,d @@` headers and walks each hunk, tracking the new-file line counter, collecting lines that are additions or context. GitHub rejects a review comment anchored outside the diff with a 422, so this set is what makes the difference between a review that posts and one that fails.

- [ ] Write failing tests: lockfiles, `vendor/**`, `node_modules/**`, and `**/*.min.js` all match; an ordinary source file does not; the matching pattern is returned so the caller can report why. Truncation leaves a short patch untouched, cuts a long one and reports True, and prefers a hunk boundary. `addressable_lines` handles a single hunk, several hunks, a pure addition, a pure deletion (which contributes nothing on the right side), and a malformed patch (returns empty rather than raising).
- [ ] Run, expect failure. Implement. Run, expect pass. Commit.

### Task 5: typed read methods and review creation

**Files:** modify `src/mcp_server/github_client.py`, create `src/mcp_server/models.py`, `tests/mcp_server/test_github_client.py`.

Pydantic models: `PullRequestMetadata`, `ChangedFile`, `DiffPayload`, `FileContents`, `CheckRunSummary`, `ReviewComment`, `PostedReview`.

`ChangedFile` carries `filename, status, additions, deletions, patch, truncated, skipped, skip_reason, addressable_lines`. `DiffPayload` carries the file list plus `total_changed_files, included, skipped, truncated_count, over_size_cap`, so truncation is explicit in the return value rather than silent.

Client methods, each returning a model:

```python
async def get_pull_request(owner, repo, pr_number) -> PullRequestMetadata
async def list_changed_files(owner, repo, pr_number) -> DiffPayload
async def get_file_contents(owner, repo, path, ref) -> FileContents
async def get_check_runs(owner, repo, ref) -> CheckRunSummary
async def list_review_comments(owner, repo, pr_number) -> list[ReviewComment]
async def create_review(owner, repo, pr_number, body, event, comments) -> PostedReview
```

`list_changed_files` paginates `/pulls/{n}/files`, applies `should_skip`, drops files GitHub returned without a patch (binary), truncates oversized patches, computes `addressable_lines`, and stops after `max_files_per_review`, recording what it left out. If the PR exceeds `max_changed_files`, it sets `over_size_cap` so the caller can decline politely rather than reviewing a fraction.

`get_file_contents` decodes base64 and refuses anything over a size limit rather than returning a huge blob.

`create_review` posts `{body, event, comments: [{path, line, side, body}]}`. Line-based anchoring, not the legacy `position` field.

- [ ] Write failing tests with respx fixtures built from realistic GitHub payloads: metadata maps correctly; a PR with a lockfile, a binary file, a huge file, and two normal files produces the right included and skipped counts with the right reasons; the file cap truncates the list and records it; `over_size_cap` trips above the threshold; contents decode from base64 and an oversize file is refused; check runs summarize into passed, failed, and pending counts; review comments come back typed and paginated; `create_review` sends the exact JSON body expected.
- [ ] Run, expect failure. Implement. Run, expect pass. Commit.

### Task 6: MCP tools and the posting gate

**Files:** create `src/mcp_server/server.py`, `tests/mcp_server/test_server.py`. Modify `pyproject.toml` for the console script.

Six tools on a `FastMCP` instance, stdio transport, one shared `GitHubClient` created in the lifespan and closed on shutdown. Tool docstrings stay detailed, per the spec's exception, because the model reads them as specifications. The five read tools carry `ToolAnnotations(readOnlyHint=True)`; `post_review` carries `readOnlyHint=False` and `openWorldHint=True`.

The gate on `post_review`, enforced in code and in this order:

1. `settings.allow_posting` must be True, else raise.
2. `approval_token` must verify against this exact owner, repo, and pr number, else raise.
3. `event` must be `COMMENT` or `REQUEST_CHANGES`. `APPROVE` is rejected unconditionally, since the spec forbids the agent approving a PR.
4. Every inline comment must anchor to a line in `addressable_lines` for its file, else raise before any network call.

Each failure raises a distinct message so the agent can tell the difference between "not allowed" and "malformed".

- [ ] Write failing tests: each read tool returns the expected structure through the in-process MCP client session; `post_review` raises with `allow_posting` False even when the token is valid; raises with a valid `allow_posting` but a missing token; raises on a tampered token; raises on a token minted for another PR; raises on `event="APPROVE"`; raises when a comment anchors to a line not in the patch, and makes no HTTP call in that case; succeeds and posts exactly once when every gate passes; the tool list contains exactly the six expected names.
- [ ] Run, expect failure. Implement. Run, expect pass.
- [ ] Add `[project.scripts] pr-sentinel-mcp = "mcp_server.server:main"`, confirm `uv run pr-sentinel-mcp` starts and speaks stdio.
- [ ] Commit.

### Task 7: verification and real-PR acceptance

- [ ] `uv run ruff check .`, `uv run ruff format --check .`, `uv run python scripts/check_style.py`, `uv run pytest --cov`, `uv run pre-commit run --all-files`, all clean.
- [ ] Update CLAUDE.md with the MCP commands and the mcp 1.x pin gotcha. Update DECISIONS.md with ADR-0005 and ADR-0006.
- [ ] With a PAT in `.env`, run `get_pr_diff` against a real public PR and show the output, including a case where skipping and truncation actually fire.
- [ ] Report and stop for Phase 2 approval.

## Acceptance

The MCP server runs locally over stdio, all six tools are callable, `get_pr_diff` returns a real public PR's diff with skip and truncation reported explicitly, and `post_review` provably cannot post without both gates. Every unit test mocks HTTP, no live calls.

## Out of scope

The LangGraph graph, the webhook service, token issuing (Phase 3 owns the issuer, this phase owns the verifier), Langfuse, Prometheus, and evals.
