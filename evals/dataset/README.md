# Dataset

One directory per case, named `<number>-<slug>`.

`pr.json` holds the pull request as GitHub returns it: a title, a body, and the
changed files with their patches. The runner serves exactly this to the agent
through a transport that stands in for GitHub, so the diff travels the same path
a real one does.

`labels.json` lists the defects planted in that diff:

    [
      {
        "file": "src/api/users.py",
        "line": 19,
        "category": "security",
        "severity": "critical",
        "note": "why this is a defect, for whoever reads the dataset"
      }
    ]

`line` is a new-file line number, the same kind the agent has to anchor to. The
loader refuses a label on a line the patch does not expose, because a label the
agent could never reach would cost recall for a reason that has nothing to do
with the agent.

An empty `labels.json` makes a clean case. Those only ever contribute to
precision, and every finding on one counts against it. Keep several: they are
what catches a reviewer that invents findings to look busy.
