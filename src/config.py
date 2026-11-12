from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class ConfigError(RuntimeError):
    """Raised when the environment cannot satisfy a configuration the caller needs."""


DEFAULT_SKIP_GLOBS = (
    "*.lock",
    "uv.lock",
    "poetry.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.lock",
    "go.sum",
    "vendor/**",
    "third_party/**",
    "node_modules/**",
    "**/generated/**",
    "**/*_pb2.py",
    "**/*_pb2_grpc.py",
    "**/*.generated.*",
    "**/*.min.js",
    "**/*.min.css",
    "**/*.map",
    "**/*.snap",
    "**/__snapshots__/**",
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.ico",
    "*.pdf",
    "*.zip",
    "*.gz",
    "*.woff",
    "*.woff2",
    "*.ttf",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    github_token: str | None = None
    github_app_id: str | None = None
    github_app_private_key: str | None = None
    github_app_private_key_path: Path | None = None
    github_app_installation_id: str | None = None
    github_api_url: str = "https://api.github.com"
    github_webhook_secret: str | None = None

    llm_provider: Literal["anthropic", "groq"] = "anthropic"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-opus-5"
    groq_api_key: str | None = None
    groq_model: str = "openai/gpt-oss-120b"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    llm_max_tokens: int = Field(default=8192, ge=1)
    llm_timeout_seconds: int = Field(default=120, ge=1)
    mcp_server_command: str = "uv run pr-sentinel-mcp"

    max_files_per_review: int = Field(default=40, ge=1)
    max_patch_bytes_per_file: int = Field(default=20_000, ge=1)
    max_changed_files: int = Field(default=100, ge=1)
    max_comments_per_pr: int = Field(default=10, ge=1)
    min_confidence: float = Field(default=0.6, ge=0.0, le=1.0)
    # NoDecode stops pydantic-settings from JSON-parsing the env value so the
    # validator below can accept a plain comma-separated list.
    skip_globs: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_SKIP_GLOBS)
    )

    allow_posting: bool = False
    dry_run: bool = True
    approval_token_secret: str | None = None
    approval_token_ttl_seconds: int = Field(default=3600, ge=1)

    checkpointer_backend: Literal["sqlite", "postgres"] = "sqlite"
    sqlite_path: Path = Path("checkpoints/pr_sentinel.sqlite3")
    postgres_dsn: str | None = None

    langfuse_enabled: bool = False
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"
    metrics_enabled: bool = True

    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    app_base_url: str = "http://127.0.0.1:8000"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    environment: str = "development"

    eval_recall_floor: float = Field(default=0.6, ge=0.0, le=1.0)

    @field_validator("skip_globs", mode="before")
    @classmethod
    def _split_comma_separated(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @property
    def github_auth_mode(self) -> Literal["app", "pat"]:
        has_private_key = bool(self.github_app_private_key or self.github_app_private_key_path)
        if self.github_app_id and self.github_app_installation_id and has_private_key:
            return "app"
        if self.github_token:
            return "pat"
        raise ConfigError(
            "No usable GitHub credentials. Set GITHUB_TOKEN, or all of GITHUB_APP_ID, "
            "GITHUB_APP_INSTALLATION_ID, and GITHUB_APP_PRIVATE_KEY "
            "(or GITHUB_APP_PRIVATE_KEY_PATH)."
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
