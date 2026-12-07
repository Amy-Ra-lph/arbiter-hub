import asyncio
import base64

import httpx
import pytest
from arbiter_hub_ctl.auth import AuthError, TokenProvider

IDP = "https://idp.example.test/idp"
TOKEN_URL = "https://idp.example.test/idp/oauth2/token"


def run(coro):
    return asyncio.run(coro)


def discovery_response():
    return httpx.Response(
        200,
        json={
            "issuer": IDP,
            "token_endpoint": TOKEN_URL,
            "authorization_endpoint": f"{IDP}/oauth2/auth",
        },
    )


def make_provider():
    return TokenProvider(
        idp_url=IDP,
        client_id="arbiter-hub",
        client_secret="s3cret",
        scopes=["openid", "attestation-admin"],
    )


def test_discovers_token_endpoint_and_uses_basic_auth(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        json=discovery_response().json(),
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        json={"access_token": "tok-1", "token_type": "Bearer"},
        status_code=200,
    )

    async def scenario():
        async with httpx.AsyncClient(verify=False) as client:
            return await make_provider().get_token(client)

    assert run(scenario()) == "tok-1"

    requests = httpx_mock.get_requests()
    token_request = requests[-1]
    expected = base64.b64encode(b"arbiter-hub:s3cret").decode()
    assert token_request.headers["authorization"] == f"Basic {expected}"
    body = token_request.content.decode()
    assert "grant_type=client_credentials" in body
    assert "scope=openid+attestation-admin" in body or "scope=openid%20attestation-admin" in body


def test_token_is_cached_between_calls(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        json=discovery_response().json(),
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        json={"access_token": "tok-1"},
        status_code=200,
    )

    async def scenario():
        provider = make_provider()
        async with httpx.AsyncClient(verify=False) as client:
            first = await provider.get_token(client)
            second = await provider.get_token(client)
        return first, second

    assert run(scenario()) == ("tok-1", "tok-1")
    assert len(httpx_mock.get_requests()) == 2


def test_invalidate_forces_new_token(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        json=discovery_response().json(),
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        json={"access_token": "tok-1"},
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        json={"access_token": "tok-2"},
        status_code=200,
    )

    async def scenario():
        provider = make_provider()
        async with httpx.AsyncClient(verify=False) as client:
            first = await provider.get_token(client)
            provider.invalidate()
            second = await provider.get_token(client)
        return first, second

    assert run(scenario()) == ("tok-1", "tok-2")


def test_bad_credentials_error_includes_status_and_body(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        json=discovery_response().json(),
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        status_code=401,
        json={"error": "invalid_client", "error_description": "bad secret"},
    )

    async def scenario():
        async with httpx.AsyncClient(verify=False) as client:
            await make_provider().get_token(client)

    with pytest.raises(AuthError) as excinfo:
        run(scenario())

    message = str(excinfo.value)
    assert "401" in message
    assert "invalid_client" in message


def test_discovery_failure_is_reported(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        status_code=503,
        text="unavailable",
    )

    async def scenario():
        async with httpx.AsyncClient(verify=False) as client:
            await make_provider().get_token(client)

    with pytest.raises(AuthError) as excinfo:
        run(scenario())

    assert "503" in str(excinfo.value)


def test_missing_token_in_response_is_reported(httpx_mock):
    httpx_mock.add_response(
        url=f"{IDP}/.well-known/openid-configuration",
        json=discovery_response().json(),
        status_code=200,
    )
    httpx_mock.add_response(
        url=TOKEN_URL,
        json={"token_type": "Bearer"},
        status_code=200,
    )

    async def scenario():
        async with httpx.AsyncClient(verify=False) as client:
            await make_provider().get_token(client)

    with pytest.raises(AuthError) as excinfo:
        run(scenario())

    assert "access_token" in str(excinfo.value)
