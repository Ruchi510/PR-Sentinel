# CLAUDE.md

Working notes for PR Sentinel. Keep this current as the build progresses.

## Commands

    uv sync                                 install and lock dependencies
    uv run pytest                           full test suite
    uv run pytest --cov                     tests with coverage
    uv run ruff check --fix .               lint
    uv run ruff format .                    format
    uv run python scripts/check_style.py    prose rules across the repo
    uv run pre-commit run --all-files       everything CI runs, locally
    uv run pr-sentinel-mcp                  MCP server on stdio (needs credentials)
    uv run python -m agent.run --owner O --repo R --pr N --dry-run
                                            review one pull request and print the draft
    uv run python scripts/check_live.py O R N
                                            exercise the MCP tools against a real PR
    uv run uvicorn webhook.app:app --port 8000
                                            the webhook service and approval pages
    docker compose up --build               app, Prometheus, and a provisioned Grafana
    uv run python -m evals.run_evals        score the agent against the labelled dataset

## Layout

`src/` is the import root, not a package. The installed top-level names are
`agent`, `mcp_server`, `webhook`, `observability`, and the module `config`.
That is why the CLI is `uv run python -m agent.run` rather than
`python -m pr_sentinel.agent.run`. See DECISIONS.md ADR-0001.

`tests/` mirrors `src/`. `scripts/` is on the pytest path, so modules there are
importable from tests.

## Conventions

Read configuration through `config.get_settings()` and nothing else. No module
touches `os.environ` directly. Adding a setting means adding it to `Settings`
and to `.env.example`, and a test asserts those two stay in sync, so forgetting
the second half fails the build.

Posting to GitHub is off by default: `allow_posting` is False, `dry_run` is
True, and the poster additionally requires an approval token issued by the
human-in-the-loop flow. Do not add a code path that bypasses either gate.

The agent never calls the GitHub API directly. Every GitHub action goes through
an MCP tool.

## Prose rules

The rules and the banned word list live in `scripts/check_style.py`, which is
the single source of truth. It runs in pre-commit and in CI, so a violation
fails the build instead of surviving review.

Comment only where the reason is not obvious from the code. No section banners,
no step-number comments, no TODO litter. One-line docstrings on public
functions where the name alone is not enough, and nowhere else. MCP tool
docstrings and the prompt templates under `src/agent/prompts/` are the
exception, because the model reads them as specifications and needs the detail.

Commits use short imperative subjects, with a body only when the change needs
explaining. No AI attribution trailers of any kind.

## Gotchas

The host Python is 3.14 but the project pins 3.12, so uv supplies the
toolchain. Always go through `uv run` rather than a bare `python`.

`ANTHROPIC_MODEL` defaults to `claude-opus-5`, which rejects `temperature` and
`top_p` with a 400. Do not pass sampling parameters to `ChatAnthropic`. See
DECISIONS.md ADR-0004.

`scripts/check_style.py` and `tests/test_check_style.py` are exempt from the
banned word check, because they contain the word list itself.

pydantic-settings would try to JSON-parse a list field from the environment, so
`skip_globs` is annotated `NoDecode` and a validator splits it on commas.

The MCP server is not a REST service. It speaks the MCP protocol over stdin and
stdout, so running it in a terminal looks like it hangs. Drive it with an MCP
client, or in tests with `build_server(...)` plus `server.call_tool(name, args)`,
which returns a `(content_blocks, structured_payload)` tuple and raises
`ToolError` when a tool fails.

The MCP SDK is pinned below 2.0 because `langchain-mcp-adapters` requires it.
On 2.x the class is `MCPServer`, not `FastMCP`. See DECISIONS.md ADR-0005 before
upgrading anything in that family.

`post_review` has four gates: ALLOW_POSTING, a PR-bound approval token, an event
that is not an approval, and every comment anchored to a line the diff actually
contains. Anchor checking refetches the diff rather than trusting the caller,
because GitHub rejects the entire review if one comment points at a line outside
the patch. Do not add a path that skips any of the four.

Nodes never build a model. A factory takes an already-configured runnable, so
tests inject a `RunnableLambda` returning canned Pydantic objects and need no
key and no network. `Models.from_settings` is the only place a real client is
constructed. See DECISIONS.md ADR-0007.

Reviewers receive their files through `Send` with an explicit `ReviewerInput`
schema, so a reviewer cannot read state it was not given. The three reviewers
write to channels carrying `operator.add` reducers, which is what lets them run
in parallel without clobbering each other.

The model proposes and the code decides. Caps, file existence, comment anchors,
and the severity table are all enforced in Python after the model answers, never
by asking the prompt nicely. See DECISIONS.md ADR-0008.

The wheel maps the whole `src` tree. Do not go back to naming files with
`force-include`: that installs a copy, and because pytest puts `src` on the path
itself, the suite will keep passing while the CLI silently imports a stale
module. `tests/test_packaging.py` guards this with a subprocess. See
DECISIONS.md ADR-0009.

The webhook service holds one MCP subprocess for its whole lifetime, because a
run pauses at the gate and resumes from a later request, and resuming reaches
the poster. Per-run subprocesses would be gone by then. See DECISIONS.md
ADR-0013.

There is no runs table. `webhook/runs.py` reads paused runs out of the
checkpointer and derives status from `snapshot.next`. Order runs by the
checkpoint timestamp, not by the order the saver lists threads in. See
DECISIONS.md ADR-0011.

The approval token is minted inside the approve handler and passed straight to
`Command(resume=...)`. It must never reach a template, a form, or a response
body. A test asserts the word does not appear in either. See DECISIONS.md
ADR-0012.

Templates use Jinja autoescaping, which is load-bearing rather than incidental:
review comments are model-written text rendered into HTML. A test plants a
script tag in a comment body and asserts it comes back escaped.

Approve and reject use `await request.form()` rather than FastAPI's `Form()`,
because `Form()` pulls in python-multipart while Starlette parses urlencoded
bodies on its own. Do not swap it back without adding that dependency.

Metrics live on a registry of their own, not the process default, so tests read
exact values and a second import cannot collide. Record a number where the fact
is already known rather than reconstructing it later, and never invent one: a
usage report with no breakdown records nothing. See DECISIONS.md ADR-0014.

Tracing is a list of callbacks that is empty when Langfuse is off. No node
imports Langfuse. Enabling it without both keys is a configuration error, not a
silent no-op. See DECISIONS.md ADR-0015.

The runtime image overrides `MCP_SERVER_COMMAND` to `pr-sentinel-mcp`, because
uv builds the image and is not in it. A test guards that, since the failure
would otherwise appear only when a review ran. See DECISIONS.md ADR-0017.

`tests/observability/test_dashboard.py` ties the Grafana JSON to reality: every
panel must query a metric this project records, the panels must name the
provisioned datasource, and the compose mounts must line up with what
provisioning expects. Change a metric name and that test fails before the
dashboard silently goes blank.

Run the evals with `python -m evals.run_evals`, not `python evals/run_evals.py`.
Running the file directly puts `evals/` on the path instead of the repository
root, so the package imports fail. Tests do not catch this because pytest adds
the root itself.

The eval replaces GitHub's socket and nothing else: the real client, the real
MCP server, and the real graph all run. Do not swap the toolbox for something
that reads files, or the score stops covering the diff parser, the skip globs,
and the anchor computation. See DECISIONS.md ADR-0018.

The eval's line tolerance is imported from the aggregator rather than repeated,
so the eval and the product cannot disagree about what the same place means. A
case that failed to run is reported as failed, never scored as a zero. See
DECISIONS.md ADR-0019 and ADR-0020.
