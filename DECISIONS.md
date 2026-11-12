# Decisions

Short log of choices that are not obvious from the code, newest last. Each
entry says what was chosen and why, and several record a deliberate deviation
from the original build spec. They are a record: where an entry and the code
disagree the code wins, but the entry is not edited to match.

## Index

**Layout and packaging**

- [ADR-0001: `src/` is the import root, not a package](#adr-0001-src-is-the-import-root-not-a-package)
- [ADR-0002: Python 3.12, supplied by uv](#adr-0002-python-312-supplied-by-uv)
- [ADR-0006: approval tokens live in a top-level module](#adr-0006-approval-tokens-live-in-a-top-level-module)
- [ADR-0009: the wheel maps the whole src tree](#adr-0009-the-wheel-maps-the-whole-src-tree)

**Process and style**

- [ADR-0003: prose rules are enforced by a committed script](#adr-0003-prose-rules-are-enforced-by-a-committed-script)

**Models and providers**

- [ADR-0004: the default model is `claude-opus-5`](#adr-0004-the-default-model-is-claude-opus-5)
- [ADR-0007: models are injected into nodes, never constructed inside them](#adr-0007-models-are-injected-into-nodes-never-constructed-inside-them)
- [ADR-0010: the model provider is configurable, with Groq as the free path](#adr-0010-the-model-provider-is-configurable-with-groq-as-the-free-path)

**The MCP server and GitHub**

- [ADR-0005: the MCP SDK is pinned below 2.0](#adr-0005-the-mcp-sdk-is-pinned-below-20)

**Safety and the approval gate**

- [ADR-0008: the model proposes, the code decides](#adr-0008-the-model-proposes-the-code-decides)
- [ADR-0012: the approval token is minted at the moment of approval](#adr-0012-the-approval-token-is-minted-at-the-moment-of-approval)

**The service**

- [ADR-0011: the checkpointer is the run database](#adr-0011-the-checkpointer-is-the-run-database)
- [ADR-0013: one MCP subprocess for the service lifetime](#adr-0013-one-mcp-subprocess-for-the-service-lifetime)

**Observability**

- [ADR-0014: metrics live on their own registry and are recorded where facts are known](#adr-0014-metrics-live-on-their-own-registry-and-are-recorded-where-facts-are-known)
- [ADR-0015: tracing is a list of callbacks the graph never knows about](#adr-0015-tracing-is-a-list-of-callbacks-the-graph-never-knows-about)
- [ADR-0016: Langfuse is configured by keys, not self-hosted in compose](#adr-0016-langfuse-is-configured-by-keys-not-self-hosted-in-compose)
- [ADR-0017: the runtime image starts the MCP server directly](#adr-0017-the-runtime-image-starts-the-mcp-server-directly)

**Evals**

- [ADR-0018: the eval replaces the socket and nothing else](#adr-0018-the-eval-replaces-the-socket-and-nothing-else)
- [ADR-0019: the eval and the product share one definition of the same place](#adr-0019-the-eval-and-the-product-share-one-definition-of-the-same-place)
- [ADR-0020: a case that could not run is reported, never scored as zero](#adr-0020-a-case-that-could-not-run-is-reported-never-scored-as-zero)
- [ADR-0021: the eval job in CI is skipped visibly](#adr-0021-the-eval-job-in-ci-is-skipped-visibly)
## ADR-0001: `src/` is the import root, not a package

The build spec fixes the CLI entry point at `uv run python -m agent.run`, which
means `agent` has to be a top-level importable name. So `src/` holds four
top-level packages (`agent`, `mcp_server`, `webhook`, `observability`) plus a
top-level `config` module, and hatchling maps them into the wheel individually.

The cost is that `config` is a generic name to occupy at top level. That is
acceptable for an application that is never installed as a library alongside
other packages, and it keeps every import in the codebase short. The
alternative, a single `pr_sentinel` package, would have meant contradicting the
documented CLI.

## ADR-0002: Python 3.12, supplied by uv

The spec pins 3.12. The development host runs 3.14 as its default interpreter,
so the version is pinned in `.python-version` and `requires-python`, and uv
fetches its own 3.12 toolchain. Every command goes through `uv run` as a
result. CI installs the same way, so local and CI agree.

## ADR-0003: prose rules are enforced by a committed script

The spec bans several typographic characters and a list of filler words across
all files. Ruff cannot express either rule. Rather than rely on review, the
rules live in `scripts/check_style.py`, which runs as a pre-commit hook and as
a CI step. It is unit tested, including a case proving it fails on bad input.

The script and its test are exempt from the word check, since they contain the
word list as data. Everything else in the repository is checked, including
Markdown and configuration files.

## ADR-0004: the default model is `claude-opus-5`

The spec named `claude-sonnet-4-6` as the default for `ANTHROPIC_MODEL`. That
id is valid and current, but the project owner chose Opus 5 instead for review
quality. Recorded here because it is a deliberate deviation from the spec.

This has an API consequence that later phases must respect. Opus 5 removed the
sampling parameters: sending `temperature` or `top_p` returns a 400. Thinking
is on by default and depth is controlled through effort rather than a token
budget. So the `ChatAnthropic` client must be constructed without sampling
parameters, and any prompt tuning has to work through the prompt and effort
rather than temperature.

## ADR-0005: the MCP SDK is pinned below 2.0

The spec called for the official Python MCP SDK in FastMCP style. Checking the
packages rather than trusting memory turned up a rename: the SDK is now at
2.1.1, where `FastMCP` became `MCPServer` and moved to `mcp.server.mcpserver`.
Importing the old path on 2.x raises with a migration message.

The agent consumes this server through `langchain-mcp-adapters`, which declares
`mcp<2.0.0,>=1.24.0`. One project cannot hold both, so the pin is `mcp>=1.24,<2`
and the server uses `FastMCP`. The constraint comes from the adapter, not from
preference.

The migration cost later is small. On 1.29.1 `FastMCP.tool()` already has the
same signature as `MCPServer.tool()` on 2.1.1, including `annotations` and
`structured_output`, so moving is close to an import and a class rename. Revisit
when `langchain-mcp-adapters` supports 2.x.

One visible side effect: `FastMCP` on 1.x has no `version` parameter, so the
server reports the SDK version rather than the project version in its handshake.

## ADR-0006: approval tokens live in a top-level module

The spec puts the human-in-the-loop code in `src/webhook/approval.py`. The
posting gate in the MCP server has to verify the same token the webhook issues,
and importing the webhook module would pull FastAPI into the MCP server process
and create a package cycle.

So the token contract lives in `src/approval.py`, which imports nothing beyond
the standard library and `config`. Both `mcp_server` and `webhook` depend on it,
and `webhook/approval.py` still holds the HTTP endpoints and the approval page
as the spec describes.

The token payload binds a run id to an owner, repo, and pull request number, and
is signed with HMAC-SHA256. Verification is constant time, checks expiry, and
checks that the coordinates match the call, so an approval granted for one pull
request cannot be replayed against another.

## ADR-0007: models are injected into nodes, never constructed inside them

Every node is built by a factory that takes an already-configured runnable, so
tests pass a `RunnableLambda` returning canned Pydantic objects. Nothing under
`src/agent` constructs a model except `Models.from_settings`, which the CLI and
the graph builder call.

The alternative, building the client inside each node, would have meant either a
network call in every test or a fake chat model that has to imitate structured
output and tool calling. This way the node tests need no key, no network, and no
imitation of a model's internals.

## ADR-0008: the model proposes, the code decides

The planner may assign any file it likes, and Python then intersects that with
the real diff, drops files the diff already excluded, and truncates to the file
cap, recording a reason for every drop. Reviewers may cite any line, and Python
then drops findings whose line is not in that file's `addressable_lines`, and
stamps each finding with the reviewer's own category rather than the one the
model claimed. The aggregator builds the severity table from the comments that
survived, so the table cannot disagree with what is attached.

Every one of those rules could have been a sentence in a prompt. None of them
are, because a prompt is a request and this is a guarantee. The prompts still
explain the rules, so the model does not waste output on findings that will be
discarded, but the enforcement does not depend on it complying.

## ADR-0009: the wheel maps the whole src tree

The first packaging setup named the four packages explicitly and pulled in
`src/config.py` with `force-include`. That installed a physical copy of
`config.py` into site-packages. Because pytest puts `src` on `sys.path` itself,
the suite kept passing against the working copy while anything run outside
pytest, including the CLI and the MCP server, imported a months-old snapshot
that silently lacked every setting added since the first install.

The build now sets `sources = ["src"]` with `only-include`, so an editable
install points at the working copy for all of it. `tests/test_packaging.py`
runs a subprocess without pytest's path setup and asserts every top-level module
resolves under `src`, which is the only way to catch this class of bug from
inside the suite.

## ADR-0010: the model provider is configurable, with Groq as the free path

The spec fixes the agent on `langchain-anthropic`. That is still the default and
still the tested path, because it is what the project is meant to demonstrate.
But developing against Opus 5 costs real money on every run, and the machine this
was built on has a 6GB GPU, which caps a local model at roughly 7B parameters and
produces reviews too weak to tell whether the pipeline works.

So `LLM_PROVIDER` selects between `anthropic` and `groq`, and `build_client`
dispatches. Groq serves open-weights models, `openai/gpt-oss-120b` by default, on
a free tier that needs no card. A 120B model is far beyond what this hardware
could host locally, which makes it a better development target than Ollama here.

The two providers need opposite sampling treatment, which the code encodes rather
than leaving to a comment. Anthropic gets no `temperature` or `top_p` at all,
because Opus 5 rejects them, and depth comes from `output_config.effort` instead.
Groq gets an explicit near-zero temperature for repeatable reviews. Note that
langchain-groq rewrites a literal zero to 1e-08, since the Groq API refuses
exactly zero.

Structured output also differs: Anthropic goes through `function_calling` and
Groq through `json_schema`. Both are wrapped with `include_raw=True` so token
usage comes back alongside the parsed object.

## ADR-0011: the checkpointer is the run database

A paused run's `StateSnapshot` already carries the owner, the repository, the
pull request number, the plan, the findings, and the draft. Adding a runs table
would mean writing those facts twice and keeping the copies in step, so
`webhook/runs.py` reads them straight from the checkpointer and derives status
from `snapshot.next` rather than storing it.

A three-process probe settled that this works before anything was built on it.
One process started a graph and hit the gate, a second read back the paused
state and the interrupt payload, and a third resumed it to completion. That is
also the restart guarantee, and two tests reopen the same SQLite files in a
fresh service to hold it.

Runs are ordered by the checkpoint's own timestamp, not by the order the saver
happens to list threads in. The first version trusted the saver and a test
caught it.

The one question the checkpointer cannot answer is whether a webhook delivery
was already handled, so that gets its own small table.

## ADR-0012: the approval token is minted at the moment of approval

Phase 1 built a lock: `post_review` refuses without a token bound to that exact
pull request. This phase is the only thing holding a key.

`POST /runs/{id}/approve` calls `issue_approval_token` server side and passes it
straight into `Command(resume=...)`. The token never reaches the browser, never
sits in a form field, and never appears in a page. A test asserts the string
"token" is absent from both the run page and the approve response.

So the only way a valid token exists is that a person looked at a draft and
clicked. That is what makes the gate a guarantee rather than a convention.

## ADR-0013: one MCP subprocess for the service lifetime

The obvious design starts an MCP server per run and stops it when the run
finishes. That does not work here, because a run pauses at the gate and resumes
later from a different request, and resuming reaches the poster, which needs a
live toolbox.

So `build_services` spawns one MCP subprocess and holds it for the life of the
service. `GET /healthz` reports whether it came up. If it dies the service is
unhealthy, which is honest, and restarting is cheap because paused runs are on
disk rather than in memory.

## ADR-0014: metrics live on their own registry and are recorded where facts are known

`observability/metrics.py` builds a `CollectorRegistry` of its own rather than
using the process-wide default. Tests can then read exact sample values, and
importing the module twice cannot raise a duplicate registration error.

Every number is recorded at the point it is already known, never reconstructed
later. Tool durations sit in `Toolbox._call`, the one path every deliberate MCP
call goes through. Token counts sit where each node already builds its
`token_usage` entry, so a number has one source rather than two that can
disagree. Findings are counted in the aggregator once the draft is final, so the
counter matches the comments a person will actually see.

A run is counted at each point its status is genuinely known: `started`, then
`awaiting_approval` or `failed`, then `posted` or `rejected` once a person
decides. The approval endpoint counts what actually happened rather than what
was asked for, since an approval the poster refused is not a posted review.

One gap, recorded rather than papered over: `tool_call_duration_seconds` covers
the calls the graph makes deliberately. A reviewer calling `get_file_contents`
goes through the LangChain adapter instead, so it appears in the Langfuse trace
and not in this histogram.

`record_tokens` ignores a usage report with no breakdown rather than guessing a
number, and a test holds that.

## ADR-0015: tracing is a list of callbacks the graph never knows about

`tracing_callbacks(settings)` returns an empty list when tracing is off and one
`CallbackHandler` when it is on. The callbacks ride in the LangGraph config, so
no node imports Langfuse and turning tracing off changes nothing about how a
review runs.

Enabling tracing without both keys raises `ConfigError` naming the one that is
missing, rather than silently doing nothing. Half-configured observability is
worse than none, because it looks like it is working.

This costs one dependency the spec does not name. `langfuse.langchain` refuses
to import without the `langchain` meta-package; `langchain-core` alone is not
enough, which was tested directly before deciding. Hand-rolling spans around
every node would duplicate what the handler does for free, so the package is the
cheaper of the two.

## ADR-0016: Langfuse is configured by keys, not self-hosted in compose

The spec offers self-hosted Langfuse in docker-compose. Langfuse 4 self-hosting
is a five-container stack: the app, Postgres, ClickHouse, Redis, and MinIO.
Adding that here would more than triple the compose file and make
`docker compose up` a heavy operation for someone trying the project out.

So compose ships the app, Prometheus, and Grafana, and Langfuse is pointed at
either Langfuse Cloud or a stack you already run, through
`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_HOST`. Tracing is
off unless those are set.

## ADR-0017: the runtime image starts the MCP server directly

`MCP_SERVER_COMMAND` defaults to `uv run pr-sentinel-mcp`, which is right for a
checkout and wrong inside the image: uv builds the image and is not in the
runtime layer, so the default would fail at the first review.

The Dockerfile puts the virtual environment on `PATH` and overrides the setting
to `pr-sentinel-mcp`. A test asserts that override is present, because the
failure would only appear when a review actually ran rather than at startup.

## ADR-0018: the eval replaces the socket and nothing else

An eval case is a file on disk, and the agent gets its diff by calling an MCP
tool that calls GitHub. Bridging that gap decides what the score means.

Swapping the toolbox for one that reads files would have been the easy option,
and it would have skipped the MCP server, the diff parser, the skip globs, and
the anchor computation. Those are the parts most likely to break, so a number
that excluded them would be close to meaningless.

So the runner hands the real `GitHubClient` an `httpx.MockTransport` serving the
case, wraps it in the real MCP server, and drives the real graph. One test
asserts the anchors the agent sees through the server match what the case loader
computed independently, which is the proof the harness is not taking a shortcut.
A POST to the reviews endpoint raises, because an eval scores drafts and never
writes.

Running the cases as real pull requests on a scratch repository would have been
more faithful still, and would have been slow, rate limited, and impossible in
CI.

## ADR-0019: the eval and the product share one definition of the same place

A finding matches a label when the file and category agree and the line is within
two. That tolerance is imported from the aggregator, which uses the same number
to collapse near-duplicates, rather than written down twice. If one moves, both
move, and a test asserts they are equal.

Each label can be satisfied by at most one finding, so a single comment that
happens to sit between two defects cannot claim both.

## ADR-0020: a case that could not run is reported, never scored as zero

A model that times out and a reviewer that found nothing are different outcomes,
and averaging them together would hide outages behind a plausible-looking recall
number. `failed_case` records the reason, the report lists those cases in their
own section, and the runner exits non-zero when any case failed even if recall
cleared the floor.

For the same reason `record_tokens` and the eval both refuse to invent a number:
an empty denominator scores 1.0 because saying nothing is not a mistake, but a
run that never happened is not a score at all.

## ADR-0021: the eval job in CI is skipped visibly

Scoring needs a model key, and a pull request from a fork does not get secrets.
The job therefore checks for the key and prints why it is not scoring when there
is none, rather than passing quietly having done nothing. A green job that did
no work is worse than a job that says it was skipped.
