from pathlib import Path
from string import Template

PROMPT_VERSIONS = {
    "planner": 1,
    "reviewer_security": 1,
    "reviewer_logic": 1,
    "reviewer_tests": 1,
    "aggregator": 1,
}

PROMPT_PLACEHOLDERS = {
    "planner": ("pr_title", "pr_body", "ci_state", "max_files", "files_block"),
    "reviewer_security": ("pr_title", "pr_body", "files_block", "existing_comments_block"),
    "reviewer_logic": ("pr_title", "pr_body", "files_block", "existing_comments_block"),
    "reviewer_tests": ("pr_title", "pr_body", "files_block", "existing_comments_block"),
    "aggregator": ("pr_title", "findings_block"),
}

_DIRECTORY = Path(__file__).parent


class PromptError(KeyError):
    """Raised when a prompt is asked for by a name that is not declared."""


def load_prompt(name: str) -> str:
    """Read a prompt template by name, raising rather than returning an empty string."""
    if name not in PROMPT_VERSIONS:
        raise PromptError(f"Unknown prompt {name!r}. Declared prompts: {sorted(PROMPT_VERSIONS)}.")
    return (_DIRECTORY / f"{name}.md").read_text(encoding="utf-8")


def render_prompt(name: str, **values: object) -> str:
    """Fill a prompt template, raising when a declared placeholder was not supplied."""
    return Template(load_prompt(name)).substitute(**values)


def prompt_version(name: str) -> int:
    if name not in PROMPT_VERSIONS:
        raise PromptError(f"Unknown prompt {name!r}.")
    return PROMPT_VERSIONS[name]
