import ast
from pathlib import Path

import pytest

AGENT_ROOT = Path(__file__).resolve().parents[1] / "src" / "agent"

# The agent reaches GitHub only through MCP tools, so none of these may appear
# anywhere under src/agent. mcp_server is the server package, which the agent
# talks to over the protocol rather than importing.
FORBIDDEN_ROOTS = frozenset(
    {"httpx", "requests", "urllib", "urllib3", "aiohttp", "github", "mcp_server"}
)


def imported_roots(source: str) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def agent_modules() -> list[Path]:
    return sorted(AGENT_ROOT.rglob("*.py"))


def test_there_are_agent_modules_to_check():
    assert len(agent_modules()) >= 8


@pytest.mark.parametrize("module", agent_modules(), ids=lambda path: path.name)
def test_no_agent_module_can_reach_github_directly(module):
    offenders = imported_roots(module.read_text(encoding="utf-8")) & FORBIDDEN_ROOTS

    assert not offenders, f"{module.name} imports {sorted(offenders)}, which bypasses MCP"


def test_the_check_catches_a_module_that_bypasses_mcp():
    offending = (
        "import httpx\n\nasync def fetch():\n    return await httpx.get('https://api.github.com')\n"
    )

    assert imported_roots(offending) & FORBIDDEN_ROOTS == {"httpx"}


def test_the_check_catches_a_from_import_too():
    assert imported_roots("from mcp_server.github_client import GitHubClient\n") & FORBIDDEN_ROOTS


def test_the_check_allows_the_mcp_protocol_client():
    allowed = "from mcp import ClientSession\nfrom langchain_core.runnables import Runnable\n"

    assert not imported_roots(allowed) & FORBIDDEN_ROOTS
