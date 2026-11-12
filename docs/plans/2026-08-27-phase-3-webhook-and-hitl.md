# PR Sentinel, Phase 3: the webhook service and the real approval gate

**Goal:** A GitHub webhook starts a review, the run pauses at the gate with its state on disk, a person opens a page and approves or rejects, and only an approval puts a review on GitHub.

**Architecture:** The checkpointer is the run database. A paused run already holds everything the approval page needs, so no second store is added for run state. The only new persistence is a delivery log for webhook idempotency.

**Spec:** the build prompt, sections 4.2 (gate and poster), 4.3, 4.6, 5, 6, and Phase 3 in section 7.

## Library checks done before planning

Ran a three-process probe against `AsyncSqliteSaver`, since everything here depends on it:

- Process one started a graph and hit `interrupt`. Process two, a fresh interpreter, opened the same database and read `next == ("gate",)`, the accumulated values including the draft, and the interrupt payload through `snapshot.tasks[].interrupts[].value`. Process three, another fresh interpreter, resumed with `Command(resume=...)` and ran to completion.
- `saver.alist(None)` enumerates threads, so runs are discoverable without a separate index.
- That settles the two risks: a paused run survives a restart, and the page can render the draft from the checkpoint alone.

`AsyncSqliteSaver.from_conn_string` is an async context manager, so the app holds it open for its lifetime through a FastAPI lifespan.

## Dependencies added this phase

`fastapi` is named in the spec. `uvicorn` is already installed as an MCP dependency. `jinja2` is new: the draft body is model-written text rendered into HTML, and autoescaping that is a safety property, not a convenience. The body is shown inside a `pre` block rather than rendered as Markdown, which avoids pulling in a Markdown renderer.

## Design decisions worth stating

**The checkpointer is the run database.** A paused run's `StateSnapshot` already carries owner, repo, pr number, the plan, the findings, and the draft. Adding a runs table would mean writing the same facts twice and keeping them in step. The one thing the checkpointer cannot answer is whether a webhook delivery was already handled, so that gets a small table of its own.

**The token is minted at the moment of approval, server side.** The person clicking Approve is the authority the token represents, so the handler calls `issue_approval_token(run_id, owner, repo, pr_number)` and passes it through `Command(resume=...)`. A token is never sent to the browser and never travels in a form field. That keeps the Phase 1 gate meaningful: the only way to get a valid token is for a human to have clicked.

**Signature verification reads the raw body.** The HMAC covers the exact bytes GitHub sent, so verification happens before any JSON parsing, and a mismatch is rejected before the payload is looked at.

**The webhook returns 202 and does the work afterwards.** GitHub times out deliveries, and a review takes tens of seconds. The handler validates, records the delivery, schedules the run, and returns.

---

### Task 1: signature verification and the delivery log

**Files:** create `src/webhook/security.py`, `src/webhook/deliveries.py`, `tests/webhook/test_security.py`, `tests/webhook/test_deliveries.py`.

```python
def verify_signature(body: bytes, header: str | None, secret: str) -> None   # raises SignatureError
class DeliveryLog:                     # aiosqlite, one table, one column
    async def seen(self, delivery_id: str) -> bool     # records and reports prior sighting
```

`seen` inserts and reports whether the row already existed, so the check and the record are one atomic step rather than a read followed by a write that a redelivery could race.

- [ ] Failing tests: a correct `sha256=` signature passes; a wrong digest raises; a missing header raises; an empty secret raises rather than passing everything; a valid digest over different bytes raises; comparison uses `compare_digest`. For the log: a new id reports unseen, the same id reports seen the second time, two different ids do not collide, and the table survives reopening the file.
- [ ] Implement. Run. Commit.

### Task 2: the run registry over the checkpointer

**Files:** create `src/webhook/runs.py`, `tests/webhook/test_runs.py`.

```python
@dataclass class RunView:  run_id, owner, repo, pr_number, status, draft, findings, error
async def list_runs(graph) -> list[RunView]
async def get_run(graph, run_id) -> RunView | None
```

`status` is derived, not stored: `awaiting_approval` when `next == ("gate",)`, `posted` when the state carries a posted review, `rejected` when the approval says so, `running` otherwise.

- [ ] Failing tests, driving a real graph against an in-memory saver: a paused run reports `awaiting_approval` and carries its draft; an unknown run id returns None; a resumed and posted run reports `posted`; a rejected run reports `rejected` and keeps the reason; listing returns every thread once, newest first.
- [ ] Implement. Run. Commit.

### Task 3: the FastAPI app and the webhook endpoint

**Files:** create `src/webhook/app.py`, `tests/webhook/test_webhook.py`.

`POST /webhook/github` verifies the signature, rejects with 401 on failure, returns 200 for a delivery already seen, ignores events other than `pull_request` with action `opened`, `synchronize`, or `reopened`, and otherwise schedules a run and returns 202 with the run id. `GET /healthz` reports the service and whether the checkpointer opened.

The lifespan opens the checkpointer and the delivery log once and closes them on shutdown. Runs are dispatched through an injectable runner so tests never start a real agent.

- [ ] Failing tests, driving the app through `httpx.ASGITransport`: a valid signature and a `pull_request.opened` payload returns 202 and schedules exactly one run; a bad signature returns 401 and schedules nothing; a missing signature header returns 401; a repeated delivery id returns 200 and schedules nothing the second time; a `pull_request.closed` payload returns 202 and schedules nothing; an `issues` event schedules nothing; the run id in the response matches the one handed to the runner; `healthz` returns 200.
- [ ] Implement. Run. Commit.

### Task 4: the approval page and the approve and reject endpoints

**Files:** create `src/webhook/approval.py`, `src/webhook/templates/run.html`, `src/webhook/templates/runs.html`, `tests/webhook/test_approval_endpoints.py`.

`GET /runs` lists runs. `GET /runs/{id}` renders the draft: the PR it belongs to, the summary body, every inline comment with its file and line, what was dropped and why, and Approve and Reject buttons. `POST /runs/{id}/approve` mints a token and resumes. `POST /runs/{id}/reject` resumes with the reason from the form.

- [ ] Failing tests: the page shows the PR number, the body, and each comment's file and line; a run id that does not exist returns 404; approving a paused run resumes it once and the poster receives a token that verifies for that run's pull request; approving a run that is not paused returns 409 rather than resuming twice; rejecting records the reason and never calls the poster; the page escapes HTML in a model-written comment body, proven with a comment containing a script tag; approve and reject redirect back to the run page.
- [ ] Implement. Run. Commit.

### Task 5: the loop end to end, in tests

**Files:** create `tests/webhook/test_end_to_end.py`.

One test that posts a signed webhook, waits for the scheduled run to pause, opens the run page, approves it, and asserts a review reached the mocked GitHub exactly once, with the graph state ending at `posted`. Stub models, mocked GitHub, real signature, real checkpointer on a temporary file, real resume.

- [ ] Failing test. Implement whatever wiring it exposes. Run. Commit.

### Task 6: running it for real

**Files:** modify `SETUP.md`, `README.md`, `CLAUDE.md`, `DECISIONS.md`, `.env.example`.

Document the GitHub App creation walk-through with its least-privilege permissions (pull requests read and write, contents read, checks read), the webhook secret, and the smee relay for local delivery. Add the commands to run the service.

- [ ] `uv run uvicorn webhook.app:app --reload` serves the app.
- [ ] Relay a real webhook from a scratch repository through smee, watch a run appear, approve it in the browser, and confirm the review lands on the pull request.
- [ ] Report and stop for Phase 4 approval.

## Acceptance

A webhook from a real repository starts a review, the run pauses with its state on disk, the approval page shows the draft, approving posts the review to GitHub, and rejecting posts nothing. Restarting the service between the webhook and the approval does not lose the run.

## Out of scope

Prometheus metrics and the `/metrics` endpoint, which arrive with the rest of the observability work in Phase 4 rather than as an empty stub here. Langfuse, the eval harness, and the Dockerfile.

## Known limitation to record

The approval page has no authentication. Anyone who can reach the service and guess a run id can approve a review. That is acceptable for local use behind smee, and it goes in the README's limitations section rather than being quietly ignored.
