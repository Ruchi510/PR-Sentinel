# PR Sentinel, Phase 0 Scaffold Implementation Plan

**Goal:** Stand up the repo, toolchain, config module, style enforcement, and CI so every later phase has a green baseline to build on.

**Architecture:** uv-managed Python 3.12 project at `E:\agentic ai\pr-sentinel`, src layout exposing four top-level packages plus a single `config` module that is the only place env is read. The style rules from spec section 5 are enforced by a committed script, not by review discipline.

**Tech Stack:** Python 3.12, uv, ruff, pytest, pre-commit, pydantic, pydantic-settings, GitHub Actions.

**Spec:** the build prompt in this conversation, sections 3, 5, 6, and 7 (Phase 0).

## Global constraints

- Python 3.12 exactly. The system default here is 3.14, so uv fetches a 3.12 toolchain.
- `ANTHROPIC_MODEL` default is spec-locked. Never hardcode a model id outside `src/config.py`.
- No em dashes, no en dashes, no curly quotes, no emoji, in any file.
- A list of banned filler words applies to docs and comments. The list itself
  lives in `scripts/check_style.py`, which is the single source of truth.
- Comment lines under 10 percent per file. No section banners, no step-number comments, no TODO litter.
- No Co-Authored-By, no generated-by footer, no AI attribution in commits or files.
- Config only via `src/config.py` and env. No secrets committed.
- Ask before adding any dependency not named in the spec.

## Decisions taken without asking

1. Repo root is `E:\agentic ai\pr-sentinel` as a new git repo, matching the spec's layout block which shows `pr-sentinel/` as the top directory.
2. Import root is `src/`, giving top-level `agent`, `mcp_server`, `webhook`, and `observability` packages plus a top-level `config` module. This is forced by the spec's CLI contract `uv run python -m agent.run`. Logged as ADR-0001.
3. Style rules get a committed checker at `scripts/check_style.py`, wired into pre-commit and CI. Ruff cannot express "no em dash" or a banned-word list, and section 8 asks for a dedicated sweep. No new dependency.

---

### Task 1: uv project and toolchain

**Files:**
- Create: `pr-sentinel/.gitignore`, `pr-sentinel/pyproject.toml`, `pr-sentinel/.python-version`

**Interfaces:**
- Produces: a working `uv run`, and `[project.scripts] pr-sentinel-mcp` reserved for Phase 1.

- [ ] Step 1: `git init` in `pr-sentinel/`, default branch `main`.
- [ ] Step 2: `uv python install 3.12`, write `.python-version` containing `3.12`.
- [ ] Step 3: Write `pyproject.toml`:
  - `[project]` name `pr-sentinel`, `requires-python = ">=3.12,<3.13"`, runtime deps `pydantic>=2` and `pydantic-settings>=2`.
  - `[dependency-groups] dev` with `ruff`, `pytest`, `pre-commit`, plus whatever is approved from the open questions.
  - `[build-system]` hatchling. `[tool.hatch.build.targets.wheel] packages = ["src/agent", "src/mcp_server", "src/observability", "src/webhook"]` with a `force-include` mapping `src/config.py` to `config.py`.
  - `[tool.ruff]` `target-version = "py312"`, `line-length = 100`.
  - `[tool.ruff.lint]` select `E, W, F, I, UP, B, SIM, C4, RET, ARG, PTH, RUF`, with per-file ignores relaxing `ARG` under `tests/`.
  - `[tool.pytest.ini_options]` `testpaths = ["tests"]`, `pythonpath = ["src"]`, `addopts = "-q --strict-markers --strict-config"`.
- [ ] Step 4: `.gitignore` covering `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.ruff_cache/`, `.env`, `*.db`, `*.sqlite3`, `htmlcov/`, `.coverage`. Note that `evals/report.md` is deliberately not ignored, it is a committed artifact.
- [ ] Step 5: `uv sync`, then confirm `uv run python -c "import sys; print(sys.version)"` reports 3.12.
- [ ] Step 6: Commit `chore: initialize uv project with ruff and pytest`.

### Task 2: directory skeleton

**Files:**
- Create: every directory in spec section 3, with `__init__.py` in each Python package and `.gitkeep` in `evals/dataset/` and `dashboards/grafana/`.

- [ ] Step 1: Create `src/{mcp_server,agent,webhook,observability}`, `src/agent/{nodes,prompts}`, `evals/dataset`, `tests/` mirroring `src/`, `dashboards/grafana`, `scripts/`, `.github/workflows/`.
- [ ] Step 2: Add empty `__init__.py` to each package directory under `src/` and `tests/`. No docstrings in them.
- [ ] Step 3: Commit `chore: add source and test directory skeleton`.

### Task 3: config module, test first

**Files:**
- Create: `tests/test_config.py`, then `src/config.py`

**Interfaces:**
- Produces: `Settings` (a pydantic-settings `BaseSettings`) and `get_settings() -> Settings`, cached. Every later module reads config only through `get_settings()`.
- Field groups: GitHub auth (`github_token`, `github_app_id`, `github_app_private_key`, `github_app_private_key_path`, `github_app_installation_id`, `github_api_url`, `github_webhook_secret`), model (`anthropic_api_key`, `anthropic_model`, `llm_max_tokens`, `llm_timeout_seconds`), review scope (`max_files_per_review`, `max_patch_bytes_per_file`, `max_changed_files`, `max_comments_per_pr`, `min_confidence`, `skip_globs`), safety (`allow_posting` default `False`, `dry_run` default `True`), persistence (`checkpointer_backend`, `sqlite_path`, `postgres_dsn`), observability (`langfuse_enabled`, `langfuse_public_key`, `langfuse_secret_key`, `langfuse_host`, `metrics_enabled`), service (`app_host`, `app_port`, `app_base_url`, `log_level`, `environment`), evals (`eval_recall_floor`).
- `github_auth_mode` returns `"app"` when App credentials are complete, `"pat"` when a token is set, and raises `ConfigError` when neither is usable.

- [ ] Step 1: Write the failing tests:

```python
def test_defaults_are_safe_when_env_is_empty():
    settings = Settings(_env_file=None)
    assert settings.allow_posting is False
    assert settings.dry_run is True
    assert settings.max_comments_per_pr == 10


def test_skip_globs_parse_from_comma_separated_env():
    settings = Settings(_env_file=None, skip_globs="*.lock, vendor/**")
    assert settings.skip_globs == ["*.lock", "vendor/**"]


def test_github_auth_mode_prefers_app_credentials():
    settings = Settings(
        _env_file=None,
        github_token="ghp_x",
        github_app_id="123",
        github_app_private_key="-----BEGIN-----",
        github_app_installation_id="456",
    )
    assert settings.github_auth_mode == "app"


def test_github_auth_mode_raises_without_any_credentials():
    settings = Settings(_env_file=None)
    with pytest.raises(ConfigError):
        _ = settings.github_auth_mode


def test_min_confidence_must_be_a_probability():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, min_confidence=1.5)


def test_get_settings_is_cached():
    assert get_settings() is get_settings()
```

- [ ] Step 2: Run `uv run pytest tests/test_config.py -v`. Expect a collection error because `config` does not exist.
- [ ] Step 3: Implement `src/config.py`. `SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")`. `skip_globs` uses a field validator that splits on commas. `min_confidence` uses `Field(ge=0.0, le=1.0)`. `ConfigError` is a module-level exception.
- [ ] Step 4: Run the tests. Expect pass.
- [ ] Step 5: Commit `feat: add settings module as the single env source`.

### Task 4: .env.example

**Files:**
- Create: `pr-sentinel/.env.example`
- Modify: `tests/test_config.py`

- [ ] Step 1: One entry per `Settings` field, grouped by the same sections, each with a one-line comment saying what it does and what the default is. Secrets appear with empty values.
- [ ] Step 2: Add `test_env_example_covers_every_setting`, which parses the keys out of `.env.example` and asserts they match `Settings.model_fields` uppercased. This is what keeps the file complete as later phases add fields.
- [ ] Step 3: Run tests, then commit `docs: add .env.example covering every setting`.

### Task 5: style checker and pre-commit

**Files:**
- Create: `scripts/check_style.py`, `tests/test_check_style.py`, `.pre-commit-config.yaml`

**Interfaces:**
- Produces: `python scripts/check_style.py [paths...]`, exit 0 when clean, exit 1 with `path:line: reason` lines otherwise.
- `find_violations(text: str) -> list[Violation]` is the testable core, the CLI wraps it.

A filler word in prose is flagged. An emoji is flagged. A plain ASCII sentence
is clean. An identifier that merely contains a banned stem is not flagged, so the
matcher needs word boundaries and has to ignore code identifiers.
- [ ] Step 2: Run the tests, expect an import failure.
- [ ] Step 3: Implement the checker. It scans text files, skips `.git`, `.venv`, `uv.lock`, `dashboards/grafana/*.json`, and anything binary. It detects em dash U+2014, en dash U+2013, curly quotes U+2018, U+2019, U+201C, U+201D, emoji by unicode range, and the banned word list case-insensitively on word boundaries.
- [ ] Step 4: Run the tests, expect pass.
- [ ] Step 5: Write `.pre-commit-config.yaml` with `pre-commit-hooks` (trailing-whitespace, end-of-file-fixer, check-yaml, check-toml, check-added-large-files, check-merge-conflict, detect-private-key), `ruff-pre-commit` (`ruff-check --fix` and `ruff-format`), a `repo: local` hook running the style checker, and the secret scanner chosen in the open questions.
- [ ] Step 6: `uv run pre-commit install`, then `uv run pre-commit run --all-files` until clean.
- [ ] Step 7: Commit `chore: enforce style rules with a checker and pre-commit hooks`.

### Task 6: CI workflow

**Files:**
- Create: `.github/workflows/ci.yml`

- [ ] Step 1: A single `checks` job on `ubuntu-latest`, triggered on push and pull_request. Steps: checkout, `astral-sh/setup-uv` with caching on, `uv python install 3.12`, `uv sync --locked --all-groups`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run python scripts/check_style.py`, `uv run pytest`.
- [ ] Step 2: Add `permissions: contents: read` and pin actions to major version tags.
- [ ] Step 3: Commit `ci: run lint, style check, and tests on every push`.

### Task 7: documentation seeds

**Files:**
- Create: `CLAUDE.md`, `DECISIONS.md`, `README.md`, `SETUP.md`

- [ ] Step 1: `CLAUDE.md` with the command table (`uv sync`, `uv run pytest`, `uv run ruff check .`, `uv run python scripts/check_style.py`, `uv run pre-commit run --all-files`), the import-root convention, the rule that config is read only through `get_settings()`, the style rules in condensed form, and the gotcha that the host Python is 3.14 so uv must supply 3.12.
- [ ] Step 2: `DECISIONS.md` with ADR-0001 import root and src layout, ADR-0002 the Python 3.12 pin on a 3.14 host, ADR-0003 the style checker, ADR-0004 the model default and the reason for it.
- [ ] Step 3: `README.md` and `SETUP.md` as short honest stubs saying the project is under construction. The real versions land in Phase 6.
- [ ] Step 4: Commit `docs: seed CLAUDE.md, DECISIONS.md, README, and SETUP`.

### Task 8: verification gate

- [ ] Step 1: `uv run ruff check .` clean.
- [ ] Step 2: `uv run ruff format --check .` clean.
- [ ] Step 3: `uv run python scripts/check_style.py` clean across the whole repo.
- [ ] Step 4: `uv run pytest` green.
- [ ] Step 5: `uv run pre-commit run --all-files` clean.
- [ ] Step 6: `git log --oneline` shows atomic commits with no attribution trailers.
- [ ] Step 7: Report results and stop for Phase 1 approval.

## Acceptance for Phase 0

`uv run pytest` is green on real tests, the config module and the style checker rather than a placeholder. Ruff and the style checker are clean. Pre-commit is installed and passing. CI is defined. No GitHub calls, no LLM calls, no MCP code yet.

## Out of scope for Phase 0

GitHub client, MCP server, LangGraph graph, FastAPI service, Langfuse, Prometheus, Grafana, Dockerfile, docker-compose, and evals. Each lands in its own phase.
