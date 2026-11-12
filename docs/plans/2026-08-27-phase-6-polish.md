# PR Sentinel, Phase 6: polish

**Goal:** A stranger can clone this, configure it, and review their first pull request using only the documentation, and everything the spec's definition of done asks for is either true or written down as not true.

**Architecture:** No new behaviour. This phase hardens what runs, explains what exists, and verifies the claims already made.

**Spec:** the build prompt, sections 4.7, 5, 6, and 8, and Phase 6 in section 7.

## Where things actually stand

Every phase is done and verified against something real, with one exception. Phase 4's `docker compose up` has never run, because Docker Desktop has not started on this machine across five attempts spanning the session: its processes run, the Linux engine never answers. The compose file parses, the dashboard is tested against the metrics the code records, and the image is written, but none of it has been built or started.

That is the one open item, and the honest options are to keep trying, or to say so in the README. This plan does both: Task 1 attempts it again, and Task 6 records the outcome truthfully either way.

## The definition of done, checked one line at a time

Section 8 lists eight things. Four are already true and provable, and this phase is about the other four.

- All phase acceptance criteria met, CI green. Local checks pass; CI has never actually run, because there is no GitHub remote. Task 5 says so plainly rather than implying a green badge.
- Agent has zero direct GitHub API calls. True, and `tests/test_agent_isolation.py` proves it by parsing every module under `src/agent`.
- No review posted without human approval. True, proven by the four gate tests and verified live against the running service.
- Eval report from a real run, reflected in the README. True, `evals/report.md` is generated and the README table matches it.
- Grafana dashboard works out of the box. Unproven. Task 1 and Task 6.
- `.env.example` complete, no secrets in git history. The first half is enforced by a test. The second half has never been checked across the whole history, only per commit. Task 5.
- README diagram, autonomy boundaries, limitations. Task 2.
- Style sweep for dashes, emoji, banned words, commit trailers. Task 5, over the full history rather than the working tree.

---

### Task 1: harden the image and try the stack again

**Files:** modify `Dockerfile`, `docker-compose.yml`. Modify `tests/observability/test_dashboard.py`.

The image already runs as a non-root user with no build tooling in the runtime layer. What it lacks is the container-level restrictions that cost nothing here: `no-new-privileges`, all capabilities dropped, and a read-only root filesystem with a writable tmpfs, since the app writes only to its data volume.

Base images get pinned by digest as well as tag, so a rebuild six months from now produces the same thing rather than whatever `slim-bookworm` means then.

- [ ] Failing test first: assert the compose file sets `no-new-privileges`, drops capabilities, and mounts the root filesystem read-only for the app service, and that both base images in the Dockerfile are digest pinned. A hardening claim nobody checks decays.
- [ ] Apply. `docker compose config` parses.
- [ ] Attempt `docker compose up --build` again. If the engine answers, drive one review through it and confirm Grafana fills in. If it does not, record that and move on rather than pretending.

### Task 2: the README

**Files:** rewrite `README.md`.

It needs, in this order: a one-paragraph pitch, a Mermaid diagram, an autonomy boundaries section, a quickstart, the eval table that is already there, screenshot placeholders, and an honest limitations section.

The diagram has to show the gate, because the gate is the point. Webhook to graph to MCP to GitHub, with the interrupt drawn as the break it is, and the poster behind it.

Autonomy boundaries gets its own section near the top rather than being buried, because it is the strongest thing this project has to say:

| Runs unattended | Needs a person |
| --- | --- |
| Receiving and verifying a webhook | Posting any review |
| Fetching the pull request, diff, comments, and checks | Nothing else |
| Planning, reviewing, aggregating a draft | |
| Declining a pull request that is too large | |

And what it will never do at all, regardless of approval: approve a pull request, merge, push, close, or comment outside a review.

Limitations, written as facts rather than apologies: the approval page has no authentication; the tests reviewer has precision 0.11 and is the weak part; fourteen synthetic cases is a smoke test, not a benchmark; `tool_call_duration_seconds` misses reviewer-initiated file reads; Langfuse is keys-only rather than self-hosted; the recall floor is thin on a dataset this small; and whatever Task 1 concludes about compose.

- [ ] A test asserts the README contains the sections the spec names, so a future edit cannot quietly drop the autonomy boundaries.
- [ ] Verify the Mermaid parses.

### Task 3: SETUP.md and the screenshots

**Files:** modify `SETUP.md`, create `docs/images/README.md`.

SETUP.md is already a real walkthrough from Phase 3. It needs the eval and metrics commands, a troubleshooting section covering the failures actually hit during this build (Groq's tokens-per-minute limit, the module invocation, a missing approval secret), and pointers to where screenshots go.

Screenshots cannot be produced here, so `docs/images/` gets a short README saying exactly which three are wanted and how to take them, and the README links placeholders rather than broken images.

- [ ] Commit.

### Task 4: DECISIONS.md

**Files:** modify `DECISIONS.md`.

Twenty-one ADRs accumulated in order. They need an index at the top grouping them by what they are about, and a short preamble saying what an entry is for. No rewriting of the entries themselves: they are a record, and editing a record to look tidier defeats it.

- [ ] Commit.

### Task 5: verify the claims

**Files:** possibly none. Create `tests/test_repository.py`.

The sweep, run over the whole history rather than the working tree, because the working tree has been clean since Phase 0 and that proves nothing about what is in the commits.

- [ ] `gitleaks detect` over the full history, not just staged changes.
- [ ] Every blob ever committed checked for the forbidden characters, emoji, and banned words, not just the current files.
- [ ] Every commit message checked for an attribution trailer.
- [ ] `.env` confirmed absent from every commit.
- [ ] A test asserting the README documents every setting group and that `.env.example` still matches `Settings`.
- [ ] Report what CI would run and state plainly that it has never run, because there is no remote.

### Task 6: the final pass

- [ ] `uv run pytest`, ruff, the style checker, and pre-commit over all files, all clean.
- [ ] Regenerate `evals/report.md` if anything touched a prompt, since a stale report is a lie about the current code.
- [ ] Walk section 8 line by line in the final report, marking each item true, or not true and why.

## Acceptance

The documentation is enough to get a stranger from clone to first review. Every claim in the README is either verified or labelled as unverified. Nothing in the history contains a secret, a banned word, or an attribution trailer.

## What will still be unfinished

Whatever Task 1 concludes about Docker, CI having never run for want of a remote, and the tests reviewer being the weak part of the agent. All three go in the README rather than being left for someone to discover.
