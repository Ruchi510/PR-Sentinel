# Build plans

One plan per phase, written and approved before any code for that phase was
written. They record what was intended and why, including the library checks
done up front, so the reasoning survives past the conversation that produced it.

These are historical. Where a plan and the code disagree, the code and
DECISIONS.md win.

- `2026-08-27-phase-0-scaffold.md`, done
- `2026-08-27-phase-1-mcp-server.md`, done and verified against a live pull
  request (pallets/flask#5000)
- `2026-08-27-phase-2-agent-graph.md`, done and verified with a real model
  against psf/requests#7589
- `2026-08-27-phase-3-webhook-and-hitl.md`, done and verified end to end
  through the running service
- `2026-08-27-phase-4-observability.md`, done, with real metrics from a real
  review. The compose stack is written but not yet started on this machine
- `2026-08-27-phase-5-evals.md`, done, with numbers from a real run in
  evals/report.md
