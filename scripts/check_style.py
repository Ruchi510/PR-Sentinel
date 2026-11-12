"""Enforces the prose rules in CLAUDE.md: dashes, quotes, emoji, and filler words."""

import re
import sys
import tokenize
from collections.abc import Iterator
from dataclasses import dataclass
from io import StringIO
from pathlib import Path

BANNED_STEMS = (
    "seamless",
    "powerful",
    "robust",
    "comprehensive",
    "leverag",
    "streamlin",
    "cutting-edge",
    "blazing",
    "delv",
    "elevat",
    "empower",
)
BANNED_WORDS = re.compile(r"\b(?:" + "|".join(BANNED_STEMS) + r")\w*", re.IGNORECASE)

FORBIDDEN_CHARS = {
    "\u2012": "figure dash",
    "\u2013": "en dash",
    "\u2014": "em dash",
    "\u2015": "horizontal bar",
    "\u2018": "curly quote",
    "\u2019": "curly quote",
    "\u201c": "curly quote",
    "\u201d": "curly quote",
    "\u00a0": "non-breaking space",
    "\u200b": "zero-width space",
}

EMOJI = re.compile("[\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\U0001f000-\U0001faff]")

SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "htmlcov",
        "node_modules",
    }
)
SKIP_FILES = frozenset({"uv.lock"})

# These two files hold the rules as data, so scanning them for the words they
# ban would flag the list itself.
WORD_CHECK_EXEMPT = frozenset({"scripts/check_style.py", "tests/test_check_style.py"})


@dataclass(frozen=True)
class Violation:
    line: int
    rule: str
    detail: str


def find_violations(
    text: str, *, python: bool = False, check_words: bool = True
) -> list[Violation]:
    lines = list(enumerate(text.splitlines(), 1))
    violations = [
        Violation(number, "forbidden-character", name)
        for number, line in lines
        for char, name in FORBIDDEN_CHARS.items()
        if char in line
    ]
    violations += [
        Violation(number, "emoji", "emoji character")
        for number, line in lines
        if EMOJI.search(line)
    ]
    if check_words:
        chunks = _python_commentary(text) if python else lines
        violations += [
            Violation(number, "banned-word", match.group(0).lower())
            for number, chunk in chunks
            for match in BANNED_WORDS.finditer(chunk)
        ]
    return sorted(violations, key=lambda violation: violation.line)


def _python_commentary(text: str) -> list[tuple[int, str]]:
    try:
        tokens = list(tokenize.generate_tokens(StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return list(enumerate(text.splitlines(), 1))
    return [
        (token.start[0], token.string)
        for token in tokens
        if token.type in (tokenize.COMMENT, tokenize.STRING)
    ]


def iter_repo_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and not SKIP_DIRS & set(relative.parts) and path.name not in SKIP_FILES:
            yield path


def check_file(path: Path, root: Path) -> list[str]:
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        relative = path.as_posix()
    raw = path.read_bytes()
    if b"\0" in raw[:8192]:
        return []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [f"{relative}:0: encoding, file is not valid utf-8"]
    violations = find_violations(
        text,
        python=path.suffix == ".py",
        check_words=relative not in WORD_CHECK_EXEMPT,
    )
    return [f"{relative}:{v.line}: {v.rule}, {v.detail}" for v in violations]


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[1]
    paths = [Path(arg).resolve() for arg in argv] if argv else list(iter_repo_files(root))
    problems = [message for path in paths for message in check_file(path, root)]
    for message in problems:
        print(message)
    if problems:
        print(f"{len(problems)} style violations", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
