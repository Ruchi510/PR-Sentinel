# Eval report

Generated 2026-08-27 17:41 UTC with model `openai/gpt-oss-120b`, over 14 cases.

## Overall

| Metric | Value |
| --- | --- |
| Precision | 0.47 |
| Recall | 0.67 |
| Planted defects | 12 |
| Findings reported | 17 |
| Findings that matched | 8 |

## By category

| Category | Precision | Recall | Planted | Reported |
| --- | --- | --- | --- | --- |
| security | 1.00 | 1.00 | 3 | 3 |
| logic | 0.80 | 0.67 | 6 | 5 |
| tests | 0.11 | 0.33 | 3 | 9 |

## By case

| Case | Planted | Found | Missed | Spurious |
| --- | --- | --- | --- | --- |
| 001-sql-injection | 1 | 1 | 0 | 4 |
| 002-committed-secret | 1 | 1 | 0 | 0 |
| 003-missing-none-check | 1 | 0 | 1 | 0 |
| 004-off-by-one | 1 | 1 | 0 | 0 |
| 005-race-condition | 1 | 1 | 0 | 1 |
| 006-swallowed-exception | 1 | 1 | 0 | 2 |
| 007-missing-test | 1 | 0 | 1 | 1 |
| 008-mock-assertion | 1 | 0 | 1 | 0 |
| 009-clean-rename | 0 | 0 | 0 | 0 |
| 010-clean-docstrings | 0 | 0 | 0 | 0 |
| 011-clean-version-bump | 0 | 0 | 0 | 0 |
| 012-deleted-file | 1 | 0 | 1 | 0 |
| 013-mixed-lockfile-and-binary | 1 | 1 | 0 | 0 |
| 014-two-defects-one-file | 2 | 2 | 0 | 1 |

## What this measures

Whether the agent finds defects deliberately planted in small synthetic diffs.
It does not measure how it behaves on a large real pull request, whether its
suggested fixes are correct, or whether a person would want to read the review.
Treat it as a smoke test with numbers attached rather than a benchmark.
