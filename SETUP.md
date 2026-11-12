# Setup

Three ways to run this, in increasing order of effort. Start at the top.

## 1. Review a pull request from the command line

    uv sync
    cp .env.example .env

Put a GitHub token in `.env`. For public repositories you need almost nothing:
create a classic token at https://github.com/settings/tokens/new with no scopes
selected at all. An unscoped token still authenticates, which is all reading a
public repository needs, and it can touch nothing private.

    GITHUB_TOKEN=ghp_your_token_here

Then a model. Either an Anthropic key:

    ANTHROPIC_API_KEY=sk-ant-your-key-here

or the free option, a Groq key from https://console.groq.com/keys, which needs
no card:

    LLM_PROVIDER=groq
    GROQ_API_KEY=gsk_your_key_here
    LLM_MAX_TOKENS=1400

That last line matters on Groq's free tier, which allows 8000 tokens per minute.
Leaving the default of 8192 makes a single request exceed the whole minute.

Now check the plumbing, then review something:

    uv run python scripts/check_live.py pallets flask 5000
    uv run python -m agent.run --owner psf --repo requests --pr 7589 --dry-run

## 2. Run the service and approve in a browser

The service needs two secrets of its own. Generate them:

    uv run python -c "import secrets; print('APPROVAL_TOKEN_SECRET=' + secrets.token_urlsafe(32))"
    uv run python -c "import secrets; print('GITHUB_WEBHOOK_SECRET=' + secrets.token_urlsafe(32))"

Paste both into `.env`, then start it:

    uv run uvicorn webhook.app:app --host 127.0.0.1 --port 8000

`GET /healthz` reports `{"status":"ok","graph":true}` once the checkpointer, the
delivery log, and the MCP subprocess are all up. `GET /runs` lists runs.

Posting stays off until you say otherwise. Approving a review with
`ALLOW_POSTING` unset returns 502 and explains why, which is the intended
behaviour rather than a bug. Set `ALLOW_POSTING=true` in `.env` only when you
want reviews to actually reach GitHub.

## 3. Take deliveries from a real repository

GitHub needs to reach your machine. `smee.io` relays for you:

1. Open https://smee.io and press Start a new channel. Copy the URL.
2. Run the relay, pointing it at your local service:

        npx smee-client --url https://smee.io/YOUR_CHANNEL --target http://127.0.0.1:8000/webhook/github

3. In your repository, go to Settings, Webhooks, Add webhook. Set the payload
   URL to the smee channel URL, the content type to `application/json`, and the
   secret to the same `GITHUB_WEBHOOK_SECRET` you put in `.env`. Under events,
   choose Let me select individual events and tick Pull requests only.

Open or update a pull request. The relay forwards the delivery, the service
returns 202, and a run appears at `http://127.0.0.1:8000/runs`. Open it, read the
draft, and approve or reject.

### Using a GitHub App instead of a token

A token is fine for one person on one machine. An App is the right shape for
anything shared: it gets its own identity, its own rate limit, and permissions
that stop at what it needs.

1. Go to https://github.com/settings/apps/new.
2. Name it, and set the webhook URL to your smee channel and the webhook secret
   to your `GITHUB_WEBHOOK_SECRET`.
3. Under Repository permissions, grant exactly three:
   - Pull requests: Read and write. Reading the pull request, and writing the
     review.
   - Contents: Read-only. Reading files for context around a diff.
   - Checks: Read-only. Reading CI results so the reviewer does not repeat them.
   Everything else stays at No access. The App never needs to push, merge, or
   administer anything.
4. Under Subscribe to events, tick Pull request.
5. Create the App, then Generate a private key and download the `.pem`.
6. Install the App on the repositories you want reviewed. The installation id is
   the number at the end of the URL after you install it.

Then in `.env`, replace `GITHUB_TOKEN` with:

    GITHUB_APP_ID=123456
    GITHUB_APP_INSTALLATION_ID=87654321
    GITHUB_APP_PRIVATE_KEY_PATH=./pr-sentinel.private-key.pem

The client signs a short-lived assertion with that key, exchanges it for an
installation token, and refreshes the token a minute before it expires. If you
would rather paste the key inline than keep a file, `GITHUB_APP_PRIVATE_KEY`
accepts the PEM with its newlines escaped.

## Settings worth knowing

`.env.example` documents every setting. The ones that change behaviour most:

    ALLOW_POSTING           false by default. Nothing reaches GitHub until true.
    MAX_CHANGED_FILES       above this, a pull request is declined, not reviewed.
    MAX_FILES_PER_REVIEW    how many files the reviewers may be given.
    MAX_COMMENTS_PER_PR     how many comments a review may carry, worst first.
    MIN_CONFIDENCE          findings below this are dropped.
    LLM_EFFORT              reasoning depth, and the main cost lever.

## 4. Score it against the dataset

    uv run python -m evals.run_evals

It writes `evals/report.md` and exits non-zero if recall falls below
`EVAL_RECALL_FLOOR` or any case failed to run. `--case SLUG` runs one.

## Metrics and traces

`GET /metrics` on the service returns Prometheus format and needs nothing
configured. `docker compose up --build` adds Prometheus scraping it and a Grafana
with the dashboard already provisioned at `http://localhost:3000`.

For traces, set `LANGFUSE_ENABLED=true` with `LANGFUSE_PUBLIC_KEY` and
`LANGFUSE_SECRET_KEY`, pointing at Langfuse Cloud or a stack you already run.
Enabling it without both keys is a startup error rather than a silent no-op.

## Troubleshooting

Every one of these was hit while building this.

**`Request too large for model ... tokens per minute (TPM): Limit 8000`**
Groq's free tier counts `max_tokens` toward the limit, so a default of 8192 blows
the whole minute before any prompt. Set `LLM_MAX_TOKENS=1400` and keep
`LLM_EFFORT=low`. If a whole eval run trips it, drop the concurrency to 1, which
is the default for this reason.

**`ModuleNotFoundError: No module named 'evals'`**
Run it as a module, `python -m evals.run_evals`, not `python evals/run_evals.py`.
Running the file directly puts `evals/` on the path instead of the repository
root.

**Approving returns 502 saying posting is disabled**
That is the gate working. Set `ALLOW_POSTING=true` in `.env` and restart, and
only when you actually want reviews to reach GitHub.

**Approving returns 502 about `APPROVAL_TOKEN_SECRET`**
The service needs its own signing secret before it can mint an approval. Generate
one as shown in step 2. Until it is set, nothing can post, which is the intended
failure direction.

**`GitHub returned 401: Bad credentials`**
The token in `.env` is wrong, expired, or has a stray newline. A classic token
with no scopes at all is enough to read public repositories.

**The CLI prints a mangled character or dies on an encoding error**
Reviews are model-written text and models reach for typographic punctuation. It
gets folded to ASCII on the way into a review, and the CLI forces UTF-8 output.
If you see this, you are on an older revision.

**`docker compose` cannot reach the daemon**
Docker Desktop is installed but its engine is not running. Open it and clear
whatever dialog it is showing. On the machine this was built on it never started,
which is why the compose stack is written and tested but not yet demonstrated.
