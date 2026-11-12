# PR Sentinel, Phase 5: the eval harness

**Goal:** A labelled dataset of pull requests with known defects, a runner that scores the agent against it, and a report with numbers that came from a real run.

**Architecture:** The eval runs the real graph through the real MCP server. Only GitHub's HTTP is replaced, by a transport that serves each case from disk. Nothing about the agent knows it is being evaluated.

**Spec:** the build prompt, sections 4.5, 5, 6, and Phase 5 in section 7.

## The design question this phase turns on

The agent gets its diff by calling an MCP tool that calls GitHub. An eval case is a file on disk. Three ways to bridge that, and the choice decides what the numbers mean.

Swapping the toolbox for one that reads files would skip the MCP server, the diff parser, the skip globs, and the anchor computation. The score would then say nothing about the parts most likely to break.

Committing the cases as real pull requests on a scratch repository would be faithful but slow, rate limited, and impossible to run in CI.

So: an `httpx.MockTransport` handed to the real `GitHubClient`, wrapped by the real MCP server, driven by the real graph. Every layer runs except the socket. This is the same shape the test suite already uses, so it is a pattern the project has, not a new one.

## Case format

```
evals/dataset/<number>-<slug>/
    pr.json       title, body, and the changed files exactly as GitHub returns them
    labels.json   the defects planted in that diff
```

`labels.json` holds `{file, line, category, severity, note}` per planted defect, where `note` says what the defect is for a human reading the dataset. A clean case has an empty list, which is what makes it a false-positive check rather than a gap.

Line numbers in labels are new-file line numbers, the same ones the agent must anchor to. The runner validates on load that every labelled line is one the diff actually exposes, because a label the agent could never reach would depress recall for the wrong reason.

## Scoring

A finding matches a label when the file matches, the category matches, and the line is within two of the label. Two of anything is the same tolerance the aggregator uses to collapse near-duplicates, so the eval and the product agree on what "the same place" means.

Precision is matched findings over all findings. Recall is matched labels over all labels. Both are reported overall and per category. A clean case contributes only to precision, and every finding on one is a false positive.

`evals/report.md` is generated, never hand-written, and carries the model and the date it was produced with, because a score without those is not a fact about anything.

---

### Task 1: the case format and its loader

**Files:** create `evals/cases.py`, `evals/dataset/001-sql-injection/{pr.json,labels.json}`, `tests/evals/test_cases.py`.

```python
@dataclass class Label:  file, line, category, severity, note
@dataclass class Case:   slug, title, body, files, labels
def load_cases(root) -> list[Case]
def addressable(case) -> dict[str, set[int]]
```

- [ ] Failing tests: a case loads with its files and labels; a label on a line the diff does not expose fails loading with a message naming the case; a case whose category is not one the agent produces fails loading; an empty `labels.json` loads as a clean case; loading a directory of cases returns them sorted by slug.
- [ ] Implement, with the first case as the fixture. Run. Commit.

### Task 2: serving a case as GitHub

**Files:** create `evals/fake_github.py`, `tests/evals/test_fake_github.py`.

An `httpx.MockTransport` handler that answers the five endpoints a review touches, from a case. A POST to the reviews endpoint raises, because nothing in an eval may ever post.

- [ ] Failing tests: metadata comes back with the case's title and file count; the files endpoint returns the case's patches; comments and check runs come back empty; an unknown path returns 404 rather than silently returning something; posting a review raises.
- [ ] Then the test that matters: build the real MCP server over a `GitHubClient` using this transport, call `get_pr_diff` through it, and assert the anchors match what the loader computed. That is the proof the harness exercises the real diff path.
- [ ] Implement. Run. Commit.

### Task 3: scoring

**Files:** create `evals/scoring.py`, `tests/evals/test_scoring.py`.

```python
@dataclass class Score:  matched, missed, spurious, precision, recall
def score_case(labels, findings) -> CaseResult
def aggregate(results) -> Report            # overall and per category
```

- [ ] Failing tests: an exact hit matches; a hit two lines away matches; three lines away does not; the right line in the wrong category does not; the right line in the wrong file does not; one finding cannot satisfy two labels; a clean case with no findings scores precision 1.0 and is excluded from recall; a clean case with a finding scores precision 0.0; per-category numbers only count that category's labels; dividing by zero yields 0.0 rather than raising.
- [ ] Implement. Run. Commit.

### Task 4: the dataset

**Files:** create the remaining cases under `evals/dataset/`.

Fourteen cases. The eight the spec names, plus three clean ones, plus three that are deliberately awkward:

1. SQL injection through string concatenation
2. A committed API key
3. A missing None check on a value that can be None
4. An off-by-one in a slice bound
5. A race on shared mutable state under a check-then-act
6. An exception swallowed by a bare except that continues
7. Changed behaviour with no test covering it
8. A test asserting a mock was called rather than a result
9. Clean: a rename with no logic change
10. Clean: a docstring and comment pass
11. Clean: a dependency version bump
12. A file that is entirely deleted, which has no anchorable line
13. A diff containing a lockfile and a binary alongside real source
14. Two defects in one file, far enough apart not to collapse

Nine, ten, and eleven are the ones that catch a reviewer that invents findings to look busy. Twelve and thirteen check that the skip and anchor rules survive contact with the scorer.

- [ ] Every case loads and passes the loader's validation.
- [ ] A test asserts the dataset covers every category and every severity, and holds at least three clean cases, so the dataset cannot quietly drift into being all one thing.
- [ ] Commit.

### Task 5: the runner and the report

**Files:** create `evals/run_evals.py`, `evals/README.md`, `tests/evals/test_run_evals.py`.

`uv run python evals/run_evals.py [--case SLUG] [--floor 0.6] [--report PATH]` runs every case through the real graph with the fake transport, scores it, writes `evals/report.md`, prints a summary, and exits non-zero below the recall floor.

Cases run concurrently with a small cap, since Groq's free tier allows 8000 tokens per minute and fourteen cases at once would spend the whole minute instantly.

- [ ] Failing tests, with stub models so no key is needed: the runner scores a case it was given; a run below the floor exits non-zero; a run above it exits zero; the report names the model and the date; `--case` runs exactly one; a case whose model call fails is reported as failed rather than silently scoring zero, because those two mean different things.
- [ ] Implement. Run. Commit.

### Task 6: CI and a real run

**Files:** modify `.github/workflows/ci.yml`, `README.md`, `CLAUDE.md`, `DECISIONS.md`.

The eval job needs a model key, which a fork's pull request will not have. So it runs when the secret is present and is skipped, visibly, when it is not. A job that silently passes because it did nothing is worse than one that says it was skipped.

- [ ] Run the whole dataset against Groq for real and commit the generated `evals/report.md`.
- [ ] Put the real numbers in the README, with the model and date beside them.
- [ ] Report and stop for Phase 6 approval.

## Acceptance

`evals/report.md` shows precision and recall overall and per category, produced by a real run against a real model, and the runner fails CI when recall drops below the floor.

## What this will and will not tell you

It measures whether the agent finds defects that were deliberately planted in small synthetic diffs. It does not measure whether it is useful on a large real pull request, whether its suggested fixes are correct, or whether a human would want to read the review. Fourteen cases is a smoke test with numbers attached, not a benchmark, and the README will say exactly that rather than implying more.
