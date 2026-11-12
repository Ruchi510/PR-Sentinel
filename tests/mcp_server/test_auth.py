import time
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from config import ConfigError, Settings
from mcp_server.github_client import AppTokenProvider, PatTokenProvider, build_token_provider

TOKEN_URL = "https://api.github.com/app/installations/456/access_tokens"


@pytest.fixture(scope="session")
def private_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def private_key_pem(private_key):
    return private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


@pytest.fixture(scope="session")
def public_key_pem(private_key):
    return (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )


@pytest.fixture
def app_settings(private_key_pem):
    return Settings(
        _env_file=None,
        github_app_id="123",
        github_app_installation_id="456",
        github_app_private_key=private_key_pem,
    )


def installation_token(token: str = "ghs_installation", minutes: int = 60) -> httpx.Response:
    expires = datetime.now(UTC) + timedelta(minutes=minutes)
    return httpx.Response(
        201,
        json={"token": token, "expires_at": expires.isoformat().replace("+00:00", "Z")},
    )


async def test_pat_mode_returns_the_configured_token_without_any_network_call():
    provider = build_token_provider(Settings(_env_file=None, github_token="ghp_example"))

    with respx.mock as router:
        assert await provider.token() == "ghp_example"
        assert router.calls.call_count == 0


def test_build_token_provider_prefers_app_credentials(app_settings):
    settings = app_settings.model_copy(update={"github_token": "ghp_example"})

    assert isinstance(build_token_provider(settings), AppTokenProvider)


def test_build_token_provider_falls_back_to_a_token(private_key_pem):
    settings = Settings(_env_file=None, github_token="ghp_example")

    assert isinstance(build_token_provider(settings), PatTokenProvider)


def test_build_token_provider_without_credentials_is_a_configuration_error():
    with pytest.raises(ConfigError):
        build_token_provider(Settings(_env_file=None))


@respx.mock
async def test_app_mode_exchanges_a_signed_jwt_for_an_installation_token(
    app_settings, public_key_pem
):
    route = respx.post(TOKEN_URL).mock(return_value=installation_token())

    assert await build_token_provider(app_settings).token() == "ghs_installation"

    presented = route.calls.last.request.headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(presented, public_key_pem, algorithms=["RS256"])
    assert claims["iss"] == "123"
    assert claims["iat"] <= int(time.time())
    assert claims["exp"] > time.time()


@respx.mock
async def test_app_mode_reuses_a_cached_token(app_settings):
    route = respx.post(TOKEN_URL).mock(return_value=installation_token())
    provider = build_token_provider(app_settings)

    assert await provider.token() == "ghs_installation"
    assert await provider.token() == "ghs_installation"
    assert route.call_count == 1


@respx.mock
async def test_app_mode_refreshes_a_token_that_is_about_to_expire(app_settings):
    route = respx.post(TOKEN_URL).mock(
        side_effect=[
            installation_token("ghs_first", minutes=0),
            installation_token("ghs_second", minutes=60),
        ]
    )
    provider = build_token_provider(app_settings)

    assert await provider.token() == "ghs_first"
    assert await provider.token() == "ghs_second"
    assert route.call_count == 2


@respx.mock
async def test_app_mode_reads_the_private_key_from_a_file(tmp_path, private_key_pem):
    pem_file = tmp_path / "app.pem"
    pem_file.write_text(private_key_pem, encoding="utf-8")
    settings = Settings(
        _env_file=None,
        github_app_id="123",
        github_app_installation_id="456",
        github_app_private_key_path=pem_file,
    )
    respx.post(TOKEN_URL).mock(return_value=installation_token())

    assert await build_token_provider(settings).token() == "ghs_installation"


@respx.mock
async def test_app_mode_accepts_a_private_key_with_escaped_newlines(private_key_pem):
    settings = Settings(
        _env_file=None,
        github_app_id="123",
        github_app_installation_id="456",
        github_app_private_key=private_key_pem.replace("\n", "\\n"),
    )
    respx.post(TOKEN_URL).mock(return_value=installation_token())

    assert await build_token_provider(settings).token() == "ghs_installation"


@respx.mock
async def test_a_failed_token_exchange_surfaces_the_github_error(app_settings):
    respx.post(TOKEN_URL).mock(
        return_value=httpx.Response(401, json={"message": "Bad credentials"})
    )

    with pytest.raises(Exception, match="Bad credentials"):
        await build_token_provider(app_settings).token()


def test_a_private_key_that_is_neither_inline_nor_on_disk_is_a_configuration_error():
    settings = Settings(_env_file=None, github_app_id="123", github_app_installation_id="456")

    with pytest.raises(ConfigError):
        build_token_provider(settings)
