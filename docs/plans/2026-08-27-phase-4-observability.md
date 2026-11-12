# PR Sentinel, Phase 4: observability

**Goal:** Every run leaves a trace you can read and numbers you can graph, and `docker compose up` gives a working dashboard without any manual clicking.

**Architecture:** Metrics are recorded where the fact is already known, never inferred later. Tracing is a callback list that is empty when Langfuse is off, so nothing in the graph knows whether tracing exists.

**Spec:** the build prompt, sections 2, 4.3 (`/metrics`), 4.4, 5, 6, and Phase 4 in section 7.

## Library checks done before planning

- Langfuse is at 4.14.5, not the 2.x or 3.x most examples show. The client is `langfuse.Langfuse` plus `langfuse.get_client()`, and tracing is OpenTelemetry underneath.
- `langfuse.langchain.CallbackHandler` exists and is a real `BaseCallbackHandler`, so passing it in a LangGraph config's `callbacks` traces every node and model call without touching node code. Its constructor takes only `public_key` and `trace_context`; keys and host come from the environment or `Langfuse()`.
- That handler refuses to import without the `langchain` meta-package. `langchain-core` alone is not enough, tested directly: it raises `ModuleNotFoundError: Please install langchain`. See the dependency note below.
- `prometheus-client` is at 0.26.0.

## Dependencies added this phase

`prometheus-client` and `langfuse` are both named in the spec.

`langchain` (the meta-package, 1.3.17) is not, and is needed only because the Langfuse callback handler imports it. The alternatives are worse: hand-rolling spans around every node duplicates what the handler does for free, and dropping LangChain tracing loses the per-node view that is the point of the exercise. Flagged for approval rather than assumed.

## A limitation to decide up front

The spec offers self-hosted Langfuse via docker-compose. Langfuse 4 self-hosting is a five-container stack: the app, Postgres, ClickHouse, Redis, and MinIO. Putting that in this repo's compose file would more than triple its size and make `docker compose up` a heavy operation for a reviewer trying the project out.

So the compose file ships app, Prometheus, and Grafana by default, and Langfuse is configured by keys pointing at either Langfuse Cloud or a stack you already run. If you want the full self-hosted stack in-repo, it goes behind a compose profile that is off by default, and I will say plainly in the README that it is heavy.

---

### Task 1: the metrics module

**Files:** create `src/observability/metrics.py`, `tests/observability/test_metrics.py`.

Every metric the spec names, on a dedicated registry rather than the global default, so tests can read exact values and a re-import cannot raise a duplicate registration error.

```python
runs_total                    Counter,   labels: status
findings_total                Counter,   labels: severity
tool_call_duration_seconds    Histogram, labels: tool
llm_tokens_total              Counter,   labels: node, kind
run_duration_seconds          Histogram
```

Recording helpers so callers never touch a metric object directly: `record_run_started`, `record_run_finished(status, seconds)`, `record_findings(draft)`, `record_tokens(node, usage)`, and a `time_tool(name)` async context manager. Plus `render() -> tuple[bytes, str]` returning the exposition text and its content type.

- [ ] Failing tests: each counter starts at zero and increments by label; two statuses do not share a bucket; `record_tokens` splits input and output into separate label values and ignores a usage dict missing them; `record_findings` counts one per attached comment, by severity; `time_tool` records a duration under the tool's label and still records when the body raises; `render` returns parseable exposition text carrying every metric name; metrics are absent from the default registry, so importing twice cannot explode.
- [ ] Implement. Run. Commit.

### Task 2: recording the facts where they are known

**Files:** modify `src/agent/mcp_toolbox.py`, `src/agent/nodes/planner.py`, `src/agent/nodes/_reviewer.py`, `src/agent/nodes/aggregator.py`, `src/webhook/wiring.py`, `src/webhook/approval.py`, `src/agent/run.py`. Create `tests/observability/test_recording.py`.

Tool durations go in `Toolbox._call`, which is the single point every deterministic MCP call passes through. Token counts go where each node already builds its `token_usage` entry, so there is one source of truth for a number rather than two. Findings go in the aggregator once the draft is final. Run counts and duration go in a small `observed_run` helper that both the webhook runner and the CLI wrap their invocation in.

A run is counted at each point its status is actually known: `started` when it begins, `awaiting_approval` or `failed` when the first invocation returns, and `posted` or `rejected` when a person decides. Nothing is guessed.

One honest gap to record: `tool_call_duration_seconds` covers the calls the graph makes deliberately. A reviewer calling `get_file_contents` goes through the LangChain adapter instead, so it appears in the Langfuse trace but not in this histogram. The README says so rather than implying full coverage.

- [ ] Failing tests: a toolbox call records a duration under its tool name; a failing toolbox call still records one; a planner run with usage records input and output tokens under `planner`; each reviewer records under its own node name; the aggregator records one finding per attached comment and none for dropped ones; a completed run records `started` then `awaiting_approval`; a run that raises records `failed`; approving records `posted` and rejecting records `rejected`.
- [ ] Implement. Run. Commit.

### Task 3: the metrics endpoint

**Files:** modify `src/webhook/app.py`. Create `tests/webhook/test_metrics_endpoint.py`.

`GET /metrics` returns the exposition format with the content type Prometheus expects.

- [ ] Failing tests: the endpoint returns 200 and the Prometheus content type; the body names every metric from the spec; a run recorded beforehand appears in the body with its label; the endpoint needs no services wired, so scraping works even when the graph failed to start.
- [ ] Implement. Run. Commit.

### Task 4: tracing

**Files:** create `src/observability/tracing.py`, `tests/observability/test_tracing.py`. Modify the two places that invoke the graph.

```python
def tracing_callbacks(settings) -> list[BaseCallbackHandler]   # empty when disabled
def trace_metadata(run_id, owner, repo, pr_number) -> dict     # tags for the trace
```

Callbacks and metadata ride in the LangGraph config, so no node imports Langfuse and turning tracing off changes nothing about how the graph runs. Tracing is off unless `LANGFUSE_ENABLED` is true and both keys are set, and a missing key is a configuration error rather than a silent no-op.

- [ ] Failing tests: disabled settings produce an empty list and build no client; enabled settings with both keys produce one handler; enabled with a key missing raises `ConfigError` naming the missing one; the metadata carries the run id and the pull request; the config helper merges callbacks with the thread id rather than replacing it; a graph invoked with the callbacks still runs when tracing is off.
- [ ] Implement. Run. Commit.

### Task 5: the container stack

**Files:** create `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `prometheus/prometheus.yml`, `dashboards/grafana/pr-sentinel.json`, `dashboards/grafana/provisioning/datasources/prometheus.yml`, `dashboards/grafana/provisioning/dashboards/dashboards.yml`. Modify `.env.example`.

The Dockerfile is a plain multi-stage uv build here; Phase 6 hardens it. Compose brings up the app, Prometheus scraping `app:8000/metrics`, and Grafana with the datasource and dashboard provisioned from files, so the dashboard is there on first load with nothing to import by hand.

The dashboard carries the four panels the spec asks for: runs over time by status, findings by severity, p50 and p95 tool latency, and tokens per run.

- [ ] `docker compose config` parses.
- [ ] The dashboard JSON parses and every panel's query names a metric that `metrics.py` actually defines. A test asserts that, because a dashboard referencing a metric nobody records is worse than no dashboard.
- [ ] Commit.

### Task 6: seeing it work

- [ ] `docker compose up`, drive one review through the webhook, and confirm Grafana shows it with no manual setup.
- [ ] Update README, CLAUDE.md, and DECISIONS.md. Screenshot placeholders become real notes about what the dashboard shows.
- [ ] Report and stop for Phase 5 approval.

## Acceptance

`docker compose up` gives a Grafana dashboard that fills in after a review runs, `/metrics` exposes every metric the spec names, and a run appears in Langfuse when keys are configured. No metric is invented, and anything not covered is written down.

## Out of scope

The eval harness, the README rewrite, and Dockerfile hardening, which are Phases 5 and 6.
