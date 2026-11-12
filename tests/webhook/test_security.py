import pytest

from webhook.security import SIGNATURE_HEADER, SignatureError, sign, verify_signature

SECRET = "a-shared-webhook-secret"
BODY = b'{"action":"opened","number":7}'


def test_a_signature_this_service_produced_verifies():
    verify_signature(BODY, sign(BODY, SECRET), SECRET)


def test_the_header_name_is_the_one_github_sends():
    assert SIGNATURE_HEADER.lower() == "x-hub-signature-256"


def test_the_signature_is_prefixed_the_way_github_prefixes_it():
    assert sign(BODY, SECRET).startswith("sha256=")


def test_a_body_that_was_altered_in_flight_is_rejected():
    header = sign(BODY, SECRET)

    with pytest.raises(SignatureError):
        verify_signature(b'{"action":"opened","number":8}', header, SECRET)


def test_a_signature_from_another_secret_is_rejected():
    with pytest.raises(SignatureError):
        verify_signature(BODY, sign(BODY, "someone-elses-secret"), SECRET)


@pytest.mark.parametrize("header", [None, "", "sha1=abc", "abc", "sha256=", "sha256=zzzz"])
def test_a_missing_or_malformed_header_is_rejected(header):
    with pytest.raises(SignatureError):
        verify_signature(BODY, header, SECRET)


@pytest.mark.parametrize("secret", [None, ""])
def test_an_unset_secret_refuses_everything_rather_than_accepting_it(secret):
    with pytest.raises(SignatureError):
        verify_signature(BODY, sign(BODY, SECRET), secret)


def test_an_empty_body_still_has_a_verifiable_signature():
    verify_signature(b"", sign(b"", SECRET), SECRET)


def test_signing_is_stable_for_the_same_input():
    assert sign(BODY, SECRET) == sign(BODY, SECRET)


def test_the_signature_covers_the_exact_bytes_not_the_parsed_json():
    spaced = b'{"action": "opened", "number": 7}'

    with pytest.raises(SignatureError):
        verify_signature(spaced, sign(BODY, SECRET), SECRET)
