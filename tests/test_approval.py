import pytest

from approval import ApprovalTokenError, issue_approval_token, verify_approval_token
from config import ConfigError, Settings


@pytest.fixture
def settings():
    return Settings(_env_file=None, approval_token_secret="unit-test-secret")


def test_a_freshly_issued_token_verifies_and_returns_its_run_id(settings):
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=settings)

    assert verify_approval_token(token, "octocat", "hello-world", 7, settings=settings) == "run-42"


def test_tokens_are_distinct_per_run(settings):
    first = issue_approval_token("run-1", "octocat", "hello-world", 7, settings=settings)
    second = issue_approval_token("run-2", "octocat", "hello-world", 7, settings=settings)

    assert first != second


def test_a_tampered_payload_is_rejected(settings):
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=settings)
    payload, signature = token.split(".")
    forged = payload[:-1] + ("A" if payload[-1] != "A" else "B") + "." + signature

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(forged, "octocat", "hello-world", 7, settings=settings)


def test_a_tampered_signature_is_rejected(settings):
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=settings)
    payload, signature = token.split(".")
    forged = payload + "." + signature[:-1] + ("A" if signature[-1] != "A" else "B")

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(forged, "octocat", "hello-world", 7, settings=settings)


def test_a_token_signed_with_another_secret_is_rejected(settings):
    other = Settings(_env_file=None, approval_token_secret="a-different-secret")
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=other)

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(token, "octocat", "hello-world", 7, settings=settings)


def test_an_expired_token_is_rejected(settings):
    token = issue_approval_token(
        "run-42", "octocat", "hello-world", 7, settings=settings, ttl_seconds=-1
    )

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(token, "octocat", "hello-world", 7, settings=settings)


@pytest.mark.parametrize(
    ("owner", "repo", "pr_number"),
    [
        ("someone-else", "hello-world", 7),
        ("octocat", "another-repo", 7),
        ("octocat", "hello-world", 8),
    ],
)
def test_a_token_cannot_be_replayed_against_a_different_pull_request(
    settings, owner, repo, pr_number
):
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=settings)

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(token, owner, repo, pr_number, settings=settings)


@pytest.mark.parametrize("token", ["", "not-a-token", "only-one-part", "a.b.c", "!!.??"])
def test_malformed_tokens_are_rejected(settings, token):
    with pytest.raises(ApprovalTokenError):
        verify_approval_token(token, "octocat", "hello-world", 7, settings=settings)


def test_issuing_without_a_configured_secret_is_a_configuration_error():
    with pytest.raises(ConfigError):
        issue_approval_token(
            "run-42", "octocat", "hello-world", 7, settings=Settings(_env_file=None)
        )


def test_verifying_without_a_configured_secret_is_a_configuration_error(settings):
    token = issue_approval_token("run-42", "octocat", "hello-world", 7, settings=settings)

    with pytest.raises(ConfigError):
        verify_approval_token(token, "octocat", "hello-world", 7, settings=Settings(_env_file=None))


def _forge(payload: bytes, secret: bytes) -> str:
    import base64
    import hmac
    from hashlib import sha256

    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")
    signature = hmac.new(secret, encoded.encode("ascii"), sha256).digest()
    return f"{encoded}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode('ascii')}"


def test_a_correctly_signed_payload_that_is_not_json_is_rejected(settings):
    token = _forge(b"this is not json", b"unit-test-secret")

    with pytest.raises(ApprovalTokenError):
        verify_approval_token(token, "octocat", "hello-world", 7, settings=settings)


def test_a_token_containing_non_ascii_characters_is_rejected(settings):
    with pytest.raises(ApprovalTokenError):
        verify_approval_token(
            "payl\u00f8ad.signature", "octocat", "hello-world", 7, settings=settings
        )
