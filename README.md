# PR Sentinel

A GitHub pull request reviewer built as a LangGraph agent. When a pull request
opens, a planner decides which files are worth reviewing and by whom, three
specialist reviewers work in parallel, and an aggregator merges their findings
into a draft. The run then stops. A person reads the draft and approves or
rejects it, and only an approval puts anything on GitHub. Every GitHub action
goes through a custom MCP server rather than a direct API call.

## How it works

```mermaid
flowchart TB
    GH[GitHub]
    subgraph service [Webhook service]
        HOOK[POST /webhook/github<br/>verify signature, dedupe delivery]
        PAGE[GET /runs/id<br/>approval page]
    end
    subgraph graph [LangGraph agent]
        FETCH[fetch context]
        PLAN[planner]
        SEC[security reviewer]
        LOG[logic reviewer]
        TST[tests reviewer]
        AGG[aggregator]
        GATE{{approval gate<br/>interrupt}}
        POST[poster]
    end
    subgraph mcp [MCP server]
        TOOLS[six GitHub tools<br/>post_review is gated]
    end
    STORE[(SQLite checkpointer)]
    HUMAN([a person])

    GH -->|pull request event| HOOK
    HOOK --> FETCH
    FETCH --> PLAN
    PLAN -->|Send, only assigned files| SEC & LOG & TST
    SEC & LOG & TST --> AGG
    AGG --> GATE
    GATE -.->|run pauses, state on disk| STORE
    STORE --> PAGE
    PAGE --> HUMAN
    HUMAN -->|approve, token minted here| GATE
    HUMAN -->|reject| GATE
    GATE -->|approved only| POST
    POST --> TOOLS
    FETCH --> TOOLS
    TOOLS --> GH
```

The dotted line is the point. The run stops there, its state lives on disk, and
nothing continues until a person decides. Restarting the service between the
webhook and the approval loses nothing.

## Autonomy boundaries

| Runs unattended | Waits for a person |
| --- | --- |
| Verifying a webhook signature and deduping the delivery | Posting any review, always |
| Fetching the pull request, diff, existing comments, and CI | |
| Planning which files to review and by whom | |
| Running the three reviewers and aggregating a draft | |
| Declining a pull request that is over the size cap | |

It will never do these at all, approved or not: approve a pull request, merge
one, push code, close anything, or comment outside a review.

That is not a promise made in a prompt. `post_review` refuses unless four things
hold, checked in code: `ALLOW_POSTING` is true; the request carries an approval
token signed for that exact owner, repo, and pull request number; the event is
`COMMENT` or `REQUEST_CHANGES` rather than an approval; and every inline comment
sits on a line the diff actually contains. Each gate has its own test, and the
token can only be minted by the approve handler when a person clicks.

## Quickstart

    uv sync
    cp .env.example .env

Put a GitHub token in `.env`, plus either an `ANTHROPIC_API_KEY` or a free
`GROQ_API_KEY` with `LLM_PROVIDER=groq`. Then review a real pull request:

    uv run python -m agent.run --owner psf --repo requests --pr 7589 --dry-run

For the webhook service, the approval page, and the GitHub App walkthrough, see
SETUP.md. For the container stack, `docker compose up --build` brings up the app,
Prometheus, and a Grafana with the dashboard already provisioned.

## How well it works

Scored against 14 labelled cases with `openai/gpt-oss-120b`, 27 August 2026.
Regenerate with `uv run python -m evals.run_evals`; the numbers below come from
`evals/report.md`, which is written by a real run and never edited by hand.

| Category | Precision | Recall | Planted | Reported |
| --- | --- | --- | --- | --- |
| security | 1.00 | 1.00 | 3 | 3 |
| logic | 0.80 | 0.67 | 6 | 5 |
| tests | 0.11 | 0.33 | 3 | 9 |
| overall | 0.47 | 0.67 | 12 | 17 |

Read that honestly. Security and logic hold up. The tests reviewer does not: it
reported nine findings against three planted defects and matched one, which is
what drags overall precision to 0.47. It is the obvious next thing to work on.

The three clean cases produced no findings at all, which is the result worth
having. A reviewer that flags something on every diff is worse than no reviewer.

The eval also earned its keep on its first run. It scored zero on a case where
the agent had correctly identified a SQL injection, at critical severity with an
accurate description, because the comment was anchored five lines from the code
it described. The prompt was handing the model a raw patch and asking it to work
out line numbers by counting. Numbering every patch line lifted recall from 0.55
to 0.67 and took security to 1.00.

## Screenshots

Three would help and none are committed yet. `docs/images/README.md` says which
and how to take them: the approval page showing a draft, the Grafana dashboard
after a run, and a Langfuse trace of one review.

## Limitations

**The approval page has no authentication.** Anyone who can reach the service and
guess a run id can approve a review. That is fine behind a local relay and not
fine on the open internet.

**The tests reviewer is weak.** Precision 0.11. It is the one part of the agent
whose findings you should not trust yet.

**Fourteen synthetic cases is a smoke test, not a benchmark.** It measures
whether planted defects in small diffs get found. It says nothing about large
real pull requests, whether a suggested fix is correct, or whether a person would
want to read the review.

**The recall floor is thin.** It is set at 0.6 and recall is 0.67, over twelve
planted defects. One more miss fails CI. That is deliberate, and it is fragile at
this dataset size.

**Reviewers read only the diff.** Each reviewer is one structured-output call
over the patches it was assigned. The toolbox can load a read-only
`get_file_contents` tool through langchain-mcp-adapters, and a test covers that,
but no reviewer is given it yet. A defect that only shows with the rest of the
file in view is out of reach for now.

**Langfuse is keys-only.** Self-hosting Langfuse 4 is a five-container stack, so
compose ships the app, Prometheus, and Grafana, and tracing points at Langfuse
Cloud or a stack you already run.

**CI does not score the agent yet.** Every push runs lint, formatting, the style
checker, and the full test suite, and those pass. The eval job needs a
`GROQ_API_KEY` repository secret, and without one it says so in the log and skips
scoring rather than failing. So a green run here has not measured recall; the
table above comes from a local run.

**`docker compose up` has never been run.** The compose file parses, the image is
written and hardened, and a test ties every dashboard panel to a metric the code
actually records. But Docker Desktop would not start on the machine this was
built on, so the stack has not been brought up end to end.

## Development

See CLAUDE.md for commands and conventions, DECISIONS.md for the choices behind
the design and the deviations from the original spec, and `docs/plans/` for the
plan each phase was built against.

    uv run pytest                       the full suite
    uv run ruff check . && uv run ruff format --check .
    uv run python scripts/check_style.py    the prose rules, enforced not suggested
    uv run python -m evals.run_evals    score the agent against the dataset
