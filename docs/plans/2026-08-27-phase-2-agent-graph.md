# PR Sentinel, Phase 2: the agent graph

**Goal:** A LangGraph agent that fetches a pull request through MCP, plans the review, fans out to three specialist reviewers in parallel, and aggregates their findings into a draft review that a CLI can print.

**Architecture:** Deterministic work happens in code, judgment happens in the model. The graph fetches and caps in Python, hands each reviewer only its assigned patches, and validates every finding against the diff before it can survive. The model never gets to decide whether a rule applies.

**Spec:** the build prompt, sections 4.2, 4.6, 5, 6, and Phase 2 in section 7.

## Library checks done before planning

Verified against the installed packages rather than memory, and one live end-to-end probe:

- LangGraph 1.2.11. `StateGraph`, `START`, `END`, `add_messages` from `langgraph.graph`. `Send`, `interrupt`, `Command`, `Interrupt`, `StateSnapshot` from `langgraph.types`. `compile(checkpointer=...)`.
- Ran a probe graph: `Send` fan-out to three parallel nodes, an `Annotated[list, operator.add]` reducer collecting all of their writes, the aggregator waiting for all three, `interrupt` pausing with a payload, `aget_state().next` reporting the paused node, and `Command(resume=...)` finishing the run. The full Phase 2 and Phase 3 skeleton works.
- langchain-anthropic 1.6.1. `temperature`, `top_p`, and `top_k` all default to `None` and are omitted from the request payload unless set. Confirmed by building the payload: keys were exactly `model`, `messages`, `max_tokens`. So ADR-0004's constraint is satisfied by not setting them, and there is nothing to work around.
- The same client exposes an `output_config` field that passes straight through as `{"effort": ...}`. That becomes the cost and quality lever in place of temperature.
- langchain-mcp-adapters 0.3.2. `MultiServerMCPClient(...).get_tools()` and `load_mcp_tools(session)`. Loaded all six of our tools from the real stdio server as LangChain tools, with our docstrings as descriptions and correct argument schemas, and invoked `get_pr_diff` live against `astral-sh/uv#21270`. The adapter returns tool output as a content-block list holding JSON text, not the structured dict.
- `AsyncSqliteSaver.from_conn_string(conn_string)` from `langgraph.checkpoint.sqlite.aio`, an async context manager. Phase 3 wires it; Phase 2 uses `InMemorySaver` for tests.

## Dependencies added this phase

`langgraph`, `langchain-anthropic`, `langchain-mcp-adapters` are all named in the spec. `langgraph-checkpoint-sqlite` is implied by "LangGraph checkpointer backed by SQLite for dev" and is added now so Phase 3 does not have to re-resolve the lock.

## New settings

`llm_effort` (default `high`) and `mcp_server_command` (default `uv run pr-sentinel-mcp`). The `.env.example` sync test from Phase 0 will fail until both are documented.

## Design decisions worth stating

**One MCP session, two views.** The graph opens a single `ClientSession` against our stdio server. Deterministic calls (metadata, diff, existing comments, CI) go through `session.call_tool(...)` and read `structuredContent`, so they arrive as typed data with no JSON re-parsing. The LLM-facing tool list comes from `load_mcp_tools(session)` on the same session and is bound only to reviewers, so they can call `get_file_contents` for surrounding context. Both paths go through MCP, so the rule that the agent never touches the GitHub API holds.

**Models are injected, not constructed in nodes.** Each node receives an already-configured `Runnable`, normally `ChatAnthropic(...).with_structured_output(Schema)`. Tests inject a `RunnableLambda` returning canned Pydantic objects. This avoids fighting fake chat model internals and keeps every node testable without a network or an API key.

**Caps and anchors are enforced in code after the model answers.** The planner may propose anything; Python then intersects with the real file list, drops anything the diff did not contain, and truncates to `max_files_per_review`. Reviewers may claim any line; Python then drops any finding whose line is not in that file's `addressable_lines`. A prompt asking nicely is not a guardrail.

**The graph is built once, in full.** Phase 2 wires fetch, planner, reviewers, aggregator, the approval gate, and the poster. The gate calls `interrupt`, and `--dry-run` stops before it. Phase 3 then only adds the checkpointer, the webhook, and the approval page, rather than performing surgery on a half-built graph.

---

### Task 1: dependencies, settings, and prompt loading

**Files:** modify `pyproject.toml`, `src/config.py`, `.env.example`. Create `src/agent/prompts/__init__.py`, `src/agent/prompts/*.md`, `tests/agent/test_prompts.py`.

`load_prompt(name) -> str` reads a Markdown file next to the loader. `PROMPT_VERSIONS: dict[str, int]` records the version of each, which later gets attached to traces so an eval regression can be tied to a prompt change.

- [ ] Write failing tests: every name in `PROMPT_VERSIONS` resolves to a file that exists and is not empty; an unknown name raises; each prompt contains its required placeholders.
- [ ] Add the dependencies, the two settings, and the `.env.example` entries. Implement the loader and stub prompt files.
- [ ] Run tests including the Phase 0 env sync test. Commit.

### Task 2: state and domain models

**Files:** create `src/agent/state.py`, `src/agent/models.py`, `tests/agent/test_state.py`.

```python
class Severity(StrEnum):        critical | major | minor | nit
class Category(StrEnum):        security | logic | tests
class Finding(BaseModel):       file, line, severity, category, description, suggested_fix, confidence (0..1), reviewer
class FileAssignment(BaseModel): file, reviewers: list[Category], reason
class ReviewPlan(BaseModel):    assignments, skipped: list[SkippedFile], notes
class DraftReview(BaseModel):   body, event, comments: list[InlineComment], severity_counts, dropped
```

`ReviewState` is a `TypedDict`, because partial updates and reducers are what LangGraph wants. Parallel channels carry reducers: `findings: Annotated[list[Finding], operator.add]`, `reviewer_errors`, `token_usage`. Everything else is a plain key.

- [ ] Write failing tests: three writes to `findings` from separate updates accumulate rather than overwrite; `confidence` outside 0 to 1 is rejected; `line` below 1 is rejected; a `Finding` round trips through JSON.
- [ ] Implement. Run. Commit.

### Task 3: the MCP toolbox

**Files:** create `src/agent/mcp_toolbox.py`, `tests/agent/test_mcp_toolbox.py`.

```python
class Toolbox:
    async def __aenter__/__aexit__          # owns the stdio session
    async def pull_request(owner, repo, n) -> dict
    async def diff(owner, repo, n) -> dict
    async def existing_comments(owner, repo, n) -> dict
    async def ci_status(owner, repo, ref) -> dict
    async def post(owner, repo, n, body, event, comments, token) -> dict
    def context_tools() -> list[BaseTool]   # get_file_contents only, for reviewers
```

Deterministic methods read `structuredContent` and raise `ToolboxError` when a call reports an error, so a failed fetch does not silently become an empty review.

- [ ] Write failing tests against an in-process server built by `build_server(client=..., settings=...)` from Phase 1, with respx mocking GitHub underneath. Each method returns the expected shape; a GitHub failure surfaces as `ToolboxError`; `context_tools()` exposes `get_file_contents` and does not expose `post_review`.
- [ ] Implement. Run. Commit.

### Task 4: the planner

**Files:** create `src/agent/nodes/planner.py`, `src/agent/prompts/planner.md`, `tests/agent/nodes/test_planner.py`.

Reads the diff from state, asks the model for a `ReviewPlan`, then enforces in code: drop assignments naming a file absent from the diff, drop files the diff already marked skipped, truncate to `max_files_per_review` keeping the model's ordering, and record every drop with a reason. When the diff reports `over_size_cap`, the planner short-circuits to a decline plan with no assignments and does not call the model at all.

- [ ] Write failing tests with a stub runnable: a normal plan passes through; an assignment for a file not in the diff is dropped and recorded; assignments beyond the cap are truncated and recorded; `over_size_cap` produces a decline plan and the stub is never invoked; a file assigned zero reviewers is dropped; the prompt receives the patch and the anchor list.
- [ ] Implement. Run. Commit.

### Task 5: the three reviewers

**Files:** create `src/agent/nodes/reviewer_security.py`, `reviewer_logic.py`, `reviewer_tests.py`, a shared `src/agent/nodes/_reviewer.py`, three prompt files, `tests/agent/nodes/test_reviewers.py`.

One shared implementation parameterised by category and prompt, with three thin modules so the spec's file layout holds and each has its own prompt. Each reviewer receives only its assigned files, returns findings validated against the shared schema, and then Python drops any finding whose `(file, line)` is not in that file's `addressable_lines`, or whose file was not assigned to it.

- [ ] Write failing tests: a finding on an anchorable line survives; a finding on a line outside the anchors is dropped and counted; a finding on an unassigned file is dropped; a malformed finding fails schema validation without killing the run; a reviewer that raises records a `reviewer_error` and returns no findings, so one dead reviewer cannot fail the whole review; the reviewer's category is stamped on each finding regardless of what the model claimed.
- [ ] Implement. Run. Commit.

### Task 6: the aggregator

**Files:** create `src/agent/nodes/aggregator.py`, `src/agent/prompts/aggregator.md`, `tests/agent/nodes/test_aggregator.py`.

In order: drop findings below `min_confidence`; dedupe among findings, treating same file, same category, and lines within two of each other as one, keeping the most severe and then the most confident; dedupe against existing GitHub comments on the same rule; sort by severity then confidence; cap at `max_comments_per_pr`; build the body.

The body is assembled in Python from a template, not generated, so the counts in the severity table cannot disagree with the comments actually attached. The model is used only for a short summary paragraph. `event` is `REQUEST_CHANGES` when a critical or major finding survives, otherwise `COMMENT`.

- [ ] Write failing tests: below-threshold findings are dropped; two findings on the same file and category two lines apart collapse to the more severe one; a finding matching an existing GitHub comment is dropped; more findings than the cap keeps the most severe; ordering is severity then confidence; the severity table counts match the attached comments exactly; a critical finding yields `REQUEST_CHANGES` and a nit-only review yields `COMMENT`; a review with nothing left still produces a body saying so.
- [ ] Implement. Run. Commit.

### Task 7: graph wiring, gate, and poster

**Files:** create `src/agent/graph.py`, `src/agent/nodes/poster.py`, `tests/agent/test_graph.py`.

`fetch_context` to `planner`, conditional edges returning `Send` per assigned reviewer, each reviewer to `aggregator`, `aggregator` to `gate`, `gate` to `poster`, `poster` to `END`. The gate calls `interrupt` with the draft. The poster calls the toolbox, which calls the MCP tool, which applies the Phase 1 gates again.

- [ ] Write failing tests, stub models and mocked GitHub throughout: an end-to-end run produces a draft with findings from all three reviewers; a run with `over_size_cap` reaches a decline draft without invoking any reviewer; the graph pauses at the gate and `aget_state().next` reports it; resuming with a rejection records the reason and never calls the poster; resuming with an approval calls the poster once; a reviewer raising does not prevent a draft.
- [ ] Implement. Run. Commit.

### Task 8: the CLI, the isolation check, and a real-model smoke run

**Files:** create `src/agent/run.py`, `tests/agent/test_run.py`, `tests/test_agent_isolation.py`.

`uv run python -m agent.run --owner X --repo Y --pr N --dry-run` prints the plan, the findings by reviewer, and the rendered draft, and exits without touching the gate.

`tests/test_agent_isolation.py` walks every module under `src/agent/` with the `ast` module and asserts none of them import `httpx`, `mcp_server.github_client`, or anything else that would reach GitHub directly. This is spec section 8's requirement made executable rather than a promise.

- [ ] Write failing tests: the CLI exits non-zero on a missing argument; `--dry-run` prints a draft and never calls the poster; the isolation check passes for the current tree and fails when handed a module that imports `httpx`.
- [ ] Implement. Run.
- [ ] Then a real-model smoke run against one small public pull request, with the output pasted into the phase report. Verify the review is anchored to real lines and reads like something worth reading.
- [ ] Update CLAUDE.md and DECISIONS.md. Commit.

## Acceptance

`uv run python -m agent.run --owner X --repo Y --pr N --dry-run` prints a structured draft review for a real pull request, built by a real model, with every comment anchored to a line the diff contains. The full suite is green, lint and the style checker are clean, and no module under `src/agent/` can reach GitHub without going through MCP.

## Out of scope

The webhook service, the approval page, resuming from a SQLite checkpointer across a process restart, Langfuse, Prometheus, and the eval harness. Phase 2 proves the graph; Phase 3 makes the gate real.
