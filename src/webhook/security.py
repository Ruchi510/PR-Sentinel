import hmac
from hashlib import sha256

SIGNATURE_HEADER = "X-Hub-Signature-256"
DELIVERY_HEADER = "X-GitHub-Delivery"
EVENT_HEADER = "X-GitHub-Event"

PREFIX = "sha256="
DIGEST_LENGTH = 64


class SignatureError(Exception):
    """Raised when a delivery does not match the signature GitHub sent with it."""


def sign(body: bytes, secret: str) -> str:
    """Produce the header GitHub would send for this body. Used by tests and by local relays."""
    return PREFIX + hmac.new(secret.encode("utf-8"), body, sha256).hexdigest()


def verify_signature(body: bytes, header: str | None, secret: str | None) -> None:
    """Check a delivery against its signature, raising rather than returning a boolean to ignore."""
    if not secret:
        raise SignatureError("GITHUB_WEBHOOK_SECRET is not set, so no delivery can be trusted.")
    if not header or not header.startswith(PREFIX):
        raise SignatureError(f"Missing or malformed {SIGNATURE_HEADER} header.")
    if len(header) != len(PREFIX) + DIGEST_LENGTH:
        raise SignatureError(f"{SIGNATURE_HEADER} does not carry a sha256 digest.")
    if not hmac.compare_digest(sign(body, secret), header):
        raise SignatureError("Signature does not match the delivered body.")
