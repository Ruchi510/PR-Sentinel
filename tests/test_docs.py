import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
README = (REPO / "README.md").read_text(encoding="utf-8")
SETUP = (REPO / "SETUP.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "heading",
    [
        "## How it works",
        "## Autonomy boundaries",
        "## Quickstart",
        "## How well it works",
        "## Screenshots",
        "## Limitations",
    ],
)
def test_the_readme_keeps_the_sections_the_spec_asks_for(heading):
    assert heading in README


def test_the_readme_carries_an_architecture_diagram():
    blocks = re.findall(r"```mermaid\n(.*?)```", README, re.S)

    assert len(blocks) == 1
    assert blocks[0].strip().startswith("flowchart")


def test_the_diagram_shows_the_approval_gate():
    """The gate is the point of the project, so it has to be visible in the picture."""
    diagram = re.findall(r"```mermaid\n(.*?)```", README, re.S)[0]

    assert "GATE" in diagram
    assert "interrupt" in diagram
    assert "MCP" in diagram or "mcp" in diagram


def test_the_diagram_is_balanced():
    diagram = re.findall(r"```mermaid\n(.*?)```", README, re.S)[0]

    assert diagram.count("subgraph") == len(re.findall(r"^\s*end\s*$", diagram, re.M))


def test_the_autonomy_section_names_what_needs_a_person():
    section = README.split("## Autonomy boundaries")[1].split("##")[0]

    assert "Posting any review" in section
    assert "never" in section


def test_the_eval_table_matches_the_generated_report():
    """The README quotes numbers. They have to be the ones the last run produced."""
    report = (REPO / "evals" / "report.md").read_text(encoding="utf-8")
    reported = dict(re.findall(r"\| (security|logic|tests) \| ([0-9.]+) \|", report))
    shown = dict(re.findall(r"\| (security|logic|tests) \| ([0-9.]+) \|", README))

    assert shown == reported


def test_the_readme_says_what_has_not_been_verified():
    limitations = README.split("## Limitations")[1]

    assert "CI does not score the agent" in limitations
    assert "docker compose" in limitations


def test_the_ci_caveat_matches_what_the_workflow_does():
    """If CI ever scores unconditionally, the README caveat above becomes a false claim."""
    workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "if: env.GROQ_API_KEY != ''" in workflow
    assert "GROQ_API_KEY" in README.split("## Limitations")[1]


def test_the_diff_only_caveat_matches_the_graph():
    """If a reviewer is ever handed a tool, the README caveat above becomes a false claim."""
    wiring = "".join(
        (REPO / "src" / "agent" / name).read_text(encoding="utf-8")
        for name in ("graph.py", "nodes/_reviewer.py")
    )

    assert "context_tools" not in wiring
    assert "bind_tools" not in wiring
    assert "Reviewers read only the diff" in README


def test_the_screenshot_guide_exists_for_every_placeholder():
    guide = (REPO / "docs" / "images" / "README.md").read_text(encoding="utf-8")

    for image in ("approval-page", "grafana-dashboard", "langfuse-trace"):
        assert image in guide


def test_setup_covers_the_three_ways_in():
    for step in ("command line", "browser", "real repository"):
        assert step in SETUP


def test_setup_documents_the_least_privilege_app_permissions():
    for permission in ("Pull requests", "Contents", "Checks"):
        assert permission in SETUP
