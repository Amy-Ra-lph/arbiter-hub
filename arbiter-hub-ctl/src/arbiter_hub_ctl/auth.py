"""OIDC client_credentials token acquisition with in-memory caching."""

from __future__ import annotations

import httpx


class AuthError(Exception):
    """Raised when token discovery or acquisition fails."""


class TokenProvider:
    def __init__(
        self,
        idp_url: str,
        client_id: str,
        client_secret: str,
        scopes: list[str],
        verify: bool = False,
    ) -> None:
        self.idp_url = idp_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes
        self.verify = verify
        self._token_endpoint: str | None = None
        self._token: str | None = None

    def invalidate(self) -> None:
        self._token = None

    async def get_token(self, client: httpx.AsyncClient) -> str:
        if self._token:
            return self._token

        endpoint = await self._discover(client)
        response = await client.post(
            endpoint,
            auth=httpx.BasicAuth(self.client_id, self.client_secret),
            data={
                "grant_type": "client_credentials",
                "scope": " ".join(self.scopes),
            },
        )
        if response.status_code != 200:
            raise AuthError(
                f"token request failed with HTTP {response.status_code}: {response.text}"
            )
        token = response.json().get("access_token")
        if not token:
            raise AuthError(f"token endpoint {endpoint} returned no access_token")
        self._token = token
        return token

    async def _discover(self, client: httpx.AsyncClient) -> str:
        if self._token_endpoint:
            return self._token_endpoint
        url = f"{self.idp_url}/.well-known/openid-configuration"
        response = await client.get(url)
        if response.status_code != 200:
            raise AuthError(
                f"OIDC discovery failed at {url} with HTTP {response.status_code}: {response.text}"
            )
        endpoint = response.json().get("token_endpoint")
        if not endpoint:
            raise AuthError(f"OIDC discovery document at {url} has no token_endpoint")
        self._token_endpoint = endpoint
        return endpoint
