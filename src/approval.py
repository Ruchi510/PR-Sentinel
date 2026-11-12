import base64
import hmac
import json
import time
from hashlib import sha256

from config import ConfigError, Settings, get_settings


class ApprovalTokenError(Exception):
    """Raised when a token is absent, forged, expired, or meant for another pull request."""


def issue_approval_token(
    run_id: str,
    owner: str,
    repo: str,
    pr_number: int,
    *,
    settings: Settings | None = None,
    ttl_seconds: int | None = None,
) -> str:
    """Mint a token proving a human approved this run for this pull request."""
    settings = settings or get_settings()
    ttl = settings.approval_token_ttl_seconds if ttl_seconds is None else ttl_seconds
    payload = {
        "run": run_id,
        "owner": owner,
        "repo": repo,
        "pr": pr_number,
        "exp": int(time.time()) + ttl,
    }
    encoded = _encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    return f"{encoded}.{_encode(_sign(encoded, _secret(settings)))}"


def verify_approval_token(
    token: str,
    owner: str,
    repo: str,
    pr_number: int,
    *,
    settings: Settings | None = None,
) -> str:
    """Check a token against this pull request and return the run id it was issued for."""
    settings = settings or get_settings()
    secret = _secret(settings)

    encoded, _, signature = token.partition(".")
    if not encoded or not signature or "." in signature:
        raise ApprovalTokenError("Approval token is malformed.")

    try:
        expected = _encode(_sign(encoded, secret))
    except ValueError as error:
        raise ApprovalTokenError("Approval token is malformed.") from error
    if not hmac.compare_digest(expected, signature):
        raise ApprovalTokenError("Approval token signature does not match.")

    try:
        payload = json.loads(_decode(encoded))
    except (ValueError, UnicodeDecodeError) as error:
        raise ApprovalTokenError("Approval token payload is unreadable.") from error

    if payload.get("exp", 0) < time.time():
        raise ApprovalTokenError("Approval token has expired.")
    if (payload.get("owner"), payload.get("repo"), payload.get("pr")) != (owner, repo, pr_number):
        raise ApprovalTokenError("Approval token was issued for a different pull request.")
    return str(payload["run"])


def _secret(settings: Settings) -> bytes:
    if not settings.approval_token_secret:
        raise ConfigError("APPROVAL_TOKEN_SECRET is not set, so approvals cannot be verified.")
    return settings.approval_token_secret.encode("utf-8")


def _sign(encoded_payload: str, secret: bytes) -> bytes:
    return hmac.new(secret, encoded_payload.encode("ascii"), sha256).digest()


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
