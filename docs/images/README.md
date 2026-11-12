# Screenshots

Three images would make the README concrete. None are committed, because they
have to be taken from a running system rather than drawn.

## approval-page.png

Start the service, send a pull request event through it, and open
`http://127.0.0.1:8000/runs`. Click into a run that is awaiting approval. Capture
the whole page: the pull request it belongs to, the draft body, the inline
comments with their file and line, and the Approve and Reject buttons.

That is the image that shows the gate exists, so it is the one worth getting
right.

## grafana-dashboard.png

`docker compose up --build`, drive one review through the webhook, then open
`http://localhost:3000`. The PR Sentinel dashboard is provisioned already.
Capture it after at least one run, so the panels hold data rather than showing
the empty state.

## langfuse-trace.png

Set `LANGFUSE_ENABLED=true` with both keys, run one review, and open the trace.
Capture the span tree: the planner, the three reviewers side by side, and the
aggregator, with token counts.

The parallel reviewers are the part worth showing, since a flat list of calls
would not tell you the fan-out is real.
