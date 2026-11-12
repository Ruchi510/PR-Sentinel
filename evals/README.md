# Evals

A labelled dataset of pull requests with known defects, and a runner that scores
the agent against it.

## Running it

    uv run python -m evals.run_evals
    uv run python -m evals.run_evals --case 001-sql-injection
    uv run python -m evals.run_evals --floor 0.5 --concurrency 2

It writes `evals/report.md` and exits non-zero when overall recall falls below
the floor, or when any case failed to run at all. Those two are different
outcomes and the report keeps them apart: a case that could not reach the model
is reported as failed rather than quietly scored as a zero.

Concurrency stays low by default. Groq's free tier is measured in tokens per
minute, and fourteen reviews fired at once will spend the whole minute at the
first attempt.

## How a case reaches the agent

The agent asks an MCP tool for a diff, and that tool asks GitHub. An eval case is
a file on disk, so something has to bridge the two.

The runner hands the real `GitHubClient` an `httpx.MockTransport` that serves the
case, then wraps it in the real MCP server and drives the real graph. Every layer
runs except the socket. Swapping the toolbox for one that reads files would have
been simpler and would have skipped the diff parser, the skip globs, and the
anchor computation, which are the parts most likely to break.

A POST to the reviews endpoint raises. Evals score drafts and never write.

## Scoring

A finding matches a label when the file matches, the category matches, and the
line is within two of the label. Two is not arbitrary: it is imported from the
aggregator, which uses the same tolerance to collapse near-duplicates, so the
eval and the product agree on what counts as the same place.

Each label can be satisfied by at most one finding, so a single lucky comment
cannot cover two separate defects.

Precision is matched findings over all findings. Recall is matched labels over
all labels. Clean cases have no labels, so they contribute only to precision, and
every finding on one counts against it.

## Adding a case

See `dataset/README.md` for the format. The loader refuses a label on a line the
patch does not expose, so a case with a bad label fails loudly at load rather
than quietly depressing recall.

## What the numbers mean

They measure whether the agent finds defects deliberately planted in small
synthetic diffs. They do not measure behaviour on a large real pull request,
whether a suggested fix is correct, or whether a person would want to read the
review. Fourteen cases is a smoke test with numbers attached.
